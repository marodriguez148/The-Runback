"""Record anonymized start.gg responses as test fixtures (SPEC §14).

Usage (from runback-app/, with STARTGG_TOKEN set or in ./.env):

    uv run python scripts/record_fixtures.py small=tournament/some-weekly-12 \\
        large=tournament/some-major --videogame-id 1386

Each NAME=SLUG pair is written to tests/fixtures/NAME/:
    tournament.json              TournamentBySlug response
    standings_<event>_p<N>.json  EventStandings pages
    sets_<event>_p<N>.json       EventSets pages
    meta.json                    slug, events and page sizes the pages were recorded with

Every file holds the whole response body ({"data": ...}), so tests can replay it.
Anonymizing: gamer tags become Player<N>, prefixes are dropped, user slugs become
user/anon<N> (null stays null, so guests still look like guests), and set display scores
are rebuilt from the anonymized tags. IDs are kept so references stay consistent; aliases
are consistent across all pairs in one run, not across separate runs.
"""

import argparse
import json
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from runback.core.api import queries
from runback.core.api.auth import get_token
from runback.core.api.client import StartGGClient
from runback.core.errors import ComplexityError, RunbackError

FIXTURES_DIR = Path(__file__).resolve().parent.parent / "tests" / "fixtures"
DQ = "DQ"


class Anonymizer:
    """Replaces personal fields in recorded responses, in place."""

    def __init__(self) -> None:
        self._numbers: dict[int, int] = {}  # player ID -> N in Player<N>

    def number(self, player_id: int) -> int:
        if player_id not in self._numbers:
            self._numbers[player_id] = len(self._numbers) + 1
        return self._numbers[player_id]

    def alias(self, player_id: int) -> str:
        return f"Player{self.number(player_id)}"

    def standings_page(self, body: dict[str, Any]) -> None:
        for node in _nodes(body, queries.EVENT_STANDINGS_PATH):
            entrant = node.get("entrant")
            if isinstance(entrant, dict):
                self._entrant(entrant)

    def sets_page(self, body: dict[str, Any]) -> None:
        for node in _nodes(body, queries.EVENT_SETS_PATH):
            sides: list[str] = []
            for slot in node.get("slots") or []:
                entrant = slot.get("entrant") if isinstance(slot, dict) else None
                if not isinstance(entrant, dict):
                    continue
                self._entrant(entrant)
                names = [
                    self.alias(int(p["player"]["id"]))
                    for p in entrant.get("participants") or []
                    if isinstance(p, dict) and isinstance(p.get("player"), dict)
                ]
                score = _slot_score(slot)
                side = " / ".join(names)
                sides.append(side if score is None else f"{side} {score}")
            # The display score embeds real tags ("Tag 3 - Tag 1"), so rebuild it.
            if node.get("displayScore") not in (None, DQ):
                node["displayScore"] = " - ".join(sides) if len(sides) == 2 else None

    def _entrant(self, entrant: dict[str, Any]) -> None:
        if "name" in entrant:  # entrant names are tags (or team names)
            entrant["name"] = None
        for participant in entrant.get("participants") or []:
            if not isinstance(participant, dict):
                continue
            player = participant.get("player")
            if not isinstance(player, dict) or player.get("id") is None:
                continue
            number = self.number(int(player["id"]))
            alias = f"Player{number}"
            if "gamerTag" in player:
                player["gamerTag"] = alias
            if "prefix" in player:
                player["prefix"] = None
            if "gamerTag" in participant:
                participant["gamerTag"] = alias
            if "prefix" in participant:
                participant["prefix"] = None
            if isinstance(participant.get("user"), dict):
                participant["user"] = {"slug": f"user/anon{number}"}


def _nodes(body: dict[str, Any], path: str) -> list[dict[str, Any]]:
    current: Any = body.get("data")
    for key in path.split("."):
        current = current.get(key) if isinstance(current, dict) else None
    nodes = current.get("nodes") if isinstance(current, dict) else None
    return [n for n in nodes or [] if isinstance(n, dict)]


def _slot_score(slot: dict[str, Any]) -> int | None:
    try:
        value = slot["standing"]["stats"]["score"]["value"]
    except (KeyError, TypeError):
        return None
    return int(value) if isinstance(value, int | float) else None


def record_pages(
    client: StartGGClient, query: str, variables: dict[str, Any], path: str, per_page: int
) -> tuple[list[dict[str, Any]], int]:
    """Fetch every page as a full response body. Returns (bodies, page size used).

    On a complexity error the page size is halved and recording restarts from page 1,
    so all saved pages share one page size.
    """
    while True:
        bodies: list[dict[str, Any]] = []
        try:
            page = 1
            while True:
                data = client.execute(query, {**variables, "page": page, "perPage": per_page})
                bodies.append({"data": data})
                total_pages = _total_pages(data, path)
                if page >= total_pages:
                    return bodies, per_page
                page += 1
        except ComplexityError:
            if per_page == 1:
                raise
            per_page //= 2
            print(f"  complexity limit hit; retrying with perPage={per_page}")


def _total_pages(data: dict[str, Any], path: str) -> int:
    current: Any = data
    for key in path.split("."):
        current = current.get(key) if isinstance(current, dict) else None
    page_info = current.get("pageInfo") if isinstance(current, dict) else None
    total = page_info.get("totalPages") if isinstance(page_info, dict) else None
    return int(total or 0)


def record_tournament(
    client: StartGGClient,
    anonymizer: Anonymizer,
    name: str,
    slug: str,
    *,
    event_ids: set[int],
    videogame_id: int | None,
    standings_per_page: int,
    sets_per_page: int,
    out_dir: Path,
) -> None:
    print(f"{name}: {slug}")
    files: dict[str, dict[str, Any]] = {}
    tournament_data = client.execute(queries.TOURNAMENT_BY_SLUG, {"slug": slug})
    tournament = tournament_data.get("tournament")
    if not isinstance(tournament, dict):
        raise SystemExit(f"No tournament found for slug {slug!r}")
    files["tournament.json"] = {"data": tournament_data}

    events = [e for e in tournament.get("events") or [] if isinstance(e, dict)]
    if event_ids:
        events = [e for e in events if int(e["id"]) in event_ids]
    if videogame_id is not None:
        events = [
            e for e in events if int((e.get("videogame") or {}).get("id", -1)) == videogame_id
        ]

    recorded: list[dict[str, Any]] = []
    for event in events:
        eid = int(event["id"])
        print(f"  event {eid}: {event.get('name')}")
        standings, standings_size = record_pages(
            client,
            queries.EVENT_STANDINGS,
            {"eventId": eid},
            queries.EVENT_STANDINGS_PATH,
            standings_per_page,
        )
        sets, sets_size = record_pages(
            client, queries.EVENT_SETS, {"eventId": eid}, queries.EVENT_SETS_PATH, sets_per_page
        )
        # Standings first, so Player<N> numbering follows final placement.
        for n, body in enumerate(standings, start=1):
            anonymizer.standings_page(body)
            files[f"standings_{eid}_p{n}.json"] = body
        for n, body in enumerate(sets, start=1):
            anonymizer.sets_page(body)
            files[f"sets_{eid}_p{n}.json"] = body
        recorded.append(
            {
                "id": eid,
                "standings_pages": len(standings),
                "sets_pages": len(sets),
                "standings_per_page": standings_size,
                "sets_per_page": sets_size,
            }
        )

    files["meta.json"] = {
        "source": "recorded",
        "recorded_at": datetime.now(UTC).date().isoformat(),
        "tournament_slug": slug,
        "events": recorded,
    }
    target = out_dir / name
    target.mkdir(parents=True, exist_ok=True)
    for filename, body in files.items():
        (target / filename).write_text(json.dumps(body, indent=2) + "\n", encoding="utf-8")
    print(f"  wrote {len(files)} files to {target}")


def _pair(text: str) -> tuple[str, str]:
    name, sep, slug = text.partition("=")
    if not sep or not name or not slug:
        raise argparse.ArgumentTypeError(f"expected NAME=SLUG, got {text!r}")
    return name, slug


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument("pairs", nargs="+", type=_pair, metavar="NAME=SLUG")
    parser.add_argument("--event", type=int, action="append", default=[], help="event ID to keep")
    parser.add_argument("--videogame-id", type=int, help="keep only events for this game")
    parser.add_argument("--standings-per-page", type=int, default=queries.STANDINGS_PER_PAGE)
    parser.add_argument("--sets-per-page", type=int, default=queries.SETS_PER_PAGE)
    parser.add_argument("--env-file", type=Path, help=".env file to read STARTGG_TOKEN from")
    parser.add_argument("--out", type=Path, default=FIXTURES_DIR)
    args = parser.parse_args(argv)

    try:
        token = get_token(args.env_file)
        anonymizer = Anonymizer()
        with StartGGClient(token) as client:
            for name, slug in args.pairs:
                record_tournament(
                    client,
                    anonymizer,
                    name,
                    slug,
                    event_ids=set(args.event),
                    videogame_id=args.videogame_id,
                    standings_per_page=args.standings_per_page,
                    sets_per_page=args.sets_per_page,
                    out_dir=args.out,
                )
    except RunbackError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
