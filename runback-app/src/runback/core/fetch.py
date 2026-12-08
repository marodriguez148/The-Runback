"""Cache-first access to start.gg data (SPEC §13, §18.3).

`DataService` is the one place that decides between the SQLite cache and the API:

- A COMPLETED event's standings and sets are fetched once and then served from the cache
  for good (zero API calls). Events that aren't completed are re-fetched every time.
- Tournament lookups (search, league, by slug, a tournament's event list) are cached for
  `search_ttl` (default 12 hours) under a key built from their arguments.
- `refresh=True` bypasses both, but each lookup is still fetched at most once per
  `DataService`, so one run doesn't fetch the same thing twice.
"""

import json
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from loguru import logger

from runback.core.api import queries
from runback.core.api.client import StartGGClient
from runback.core.api.parse import (
    is_placeholder_set,
    parse_event,
    parse_set,
    parse_standing,
    parse_tournament,
)
from runback.core.errors import ParseError
from runback.core.models import Event, EventData, Period, Player, Standing, Tournament
from runback.core.progress import NullProgress, ProgressReporter
from runback.core.storage.repo import Repository

DEFAULT_SEARCH_TTL = timedelta(hours=12)

# The event state start.gg reports for a finished event (confirmed live, PROGRESS.md).
COMPLETED = "COMPLETED"

# start.gg's date filters ignore timezones, so the API query is widened by this much on
# each side and the exact period is applied afterwards with `Period.contains`.
_DATE_FILTER_PADDING = timedelta(days=1)

# Shared default; `NullProgress` keeps no state.
_NULL_PROGRESS = NullProgress()


@dataclass(frozen=True)
class PageSizes:
    """Starting page sizes for the paginated queries (tests use the fixtures' sizes)."""

    standings: int = queries.STANDINGS_PER_PAGE
    sets: int = queries.SETS_PER_PAGE
    tournaments: int = queries.TOURNAMENTS_PER_PAGE
    league_events: int = queries.LEAGUE_EVENTS_PER_PAGE


class DataService:
    def __init__(
        self,
        client: StartGGClient,
        repo: Repository,
        progress: ProgressReporter = _NULL_PROGRESS,
        refresh: bool = False,
        *,
        search_ttl: timedelta = DEFAULT_SEARCH_TTL,
        page_sizes: PageSizes | None = None,
    ) -> None:
        self._client = client
        self._repo = repo
        self._progress = progress
        self._refresh = refresh
        self._search_ttl = search_ttl
        self._pages = page_sizes if page_sizes is not None else PageSizes()
        # Cache keys and event IDs fetched by this instance; with `refresh`, these are
        # served from the cache rather than fetched again.
        self._fetched_keys: set[str] = set()
        self._fetched_events: set[int] = set()

    # --- tournaments ------------------------------------------------------------------

    def search_tournaments(
        self,
        *,
        name: str | None = None,
        owner_id: int | None = None,
        videogame_id: int | None,
        period: Period,
    ) -> list[Tournament]:
        """Tournaments matching the filters whose start falls in `period`, by start time."""
        key = _cache_key(
            "search",
            name=name,
            owner_id=owner_id,
            videogame_id=videogame_id,
            period=_period_key(period),
        )
        cached = self._cached_tournaments(key)
        if cached is not None:
            return cached

        api_filter: dict[str, Any] = _date_filter(period)
        if name is not None:
            api_filter["name"] = name
        if owner_id is not None:
            api_filter["ownerId"] = owner_id
        if videogame_id is not None:
            api_filter["videogameIds"] = [videogame_id]

        found: list[Tournament] = []
        raws: list[dict[str, Any]] = []
        nodes = self._client.paginate(
            queries.TOURNAMENT_SEARCH,
            {"filter": api_filter},
            queries.TOURNAMENT_SEARCH_PATH,
            self._pages.tournaments,
        )
        for raw in self._track(f"Searching tournaments ({_describe(name, owner_id)})", nodes):
            tournament = parse_tournament(raw)
            if period.contains(tournament.start_at):
                found.append(tournament)
                raws.append(raw)

        self._repo.upsert_tournaments(found, raws)
        found = _by_start(found)
        self._store_key(key, [t.id for t in found])
        return found

    def league_tournaments(self, league_slug: str, period: Period) -> list[Tournament]:
        """Tournaments with an event in the league whose start falls in `period`."""
        key = _cache_key("league", slug=league_slug, period=_period_key(period))
        cached = self._cached_tournaments(key)
        if cached is not None:
            return cached

        tournaments: dict[int, tuple[Tournament, dict[str, Any]]] = {}
        events: list[tuple[Event, dict[str, Any]]] = []
        nodes = self._client.paginate(
            queries.LEAGUE_EVENTS,
            {"slug": league_slug},
            queries.LEAGUE_EVENTS_PATH,
            self._pages.league_events,
        )
        for raw in self._track(f"Fetching league {league_slug}", nodes):
            raw_event = {k: v for k, v in raw.items() if k != "tournament"}
            raw_tournament = raw.get("tournament")
            if not isinstance(raw_tournament, dict):
                raise ParseError(f"start.gg league event {raw.get('id')} has no tournament")
            tournament = parse_tournament(raw_tournament)
            if not period.contains(tournament.start_at):
                continue
            tournaments[tournament.id] = (tournament, raw_tournament)
            events.append((parse_event(raw_event, tournament.id), raw_event))

        # Only the league's events are stored here, not the tournament's full event list,
        # so no `events:` cache key is written.
        self._repo.upsert_tournaments(
            [t for t, _ in tournaments.values()], [r for _, r in tournaments.values()]
        )
        self._repo.upsert_events([e for e, _ in events], [r for _, r in events])
        found = _by_start([t for t, _ in tournaments.values()])
        self._store_key(key, [t.id for t in found])
        return found

    def tournament_by_slug(self, slug: str) -> Tournament | None:
        """The tournament, or None if start.gg has no tournament with that slug."""
        key = _cache_key("slug", slug=slug)
        cached = self._cached_tournaments(key)
        if cached is not None:
            return cached[0] if cached else None
        fetched = self._fetch_tournament(slug)
        return None if fetched is None else fetched[0]

    def get_events(self, tournament_id: int) -> list[Event]:
        """All of the tournament's events, by ID.

        The tournament must already be known (from a search, league or slug lookup):
        start.gg is queried by slug, which comes from the cache.
        """
        key = _cache_key("events", tournament_id=tournament_id)
        ids = self._cached_ids(key)
        if ids is not None:
            by_id = {e.id: e for e in self._repo.get_events(tournament_id)}
            if all(i in by_id for i in ids):
                return [by_id[i] for i in sorted(ids)]

        tournament = self._repo.get_tournament(tournament_id)
        if tournament is None:
            raise ValueError(
                f"tournament {tournament_id} isn't cached; look it up by search, league or "
                "slug before asking for its events"
            )
        fetched = self._fetch_tournament(tournament.slug)
        if fetched is None:
            self._progress.message(f"start.gg no longer has tournament {tournament.slug}")
            return []
        return sorted(fetched[1], key=lambda e: e.id)

    # --- event results ----------------------------------------------------------------

    def get_event_data(self, tournament: Tournament, event: Event) -> EventData:
        """Standings, sets and players for one event.

        A final (COMPLETED and cached) event comes from the cache with zero API calls.
        Anything else is fetched; it's saved as final only if the event is COMPLETED.
        """
        use_cache = not self._refresh or event.id in self._fetched_events
        if use_cache and self._repo.is_event_final(event.id):
            logger.debug("Event {} ({}): final, served from the cache", event.id, event.name)
            return self._cached_event_data(tournament, event)
        logger.debug("Event {} ({}, {}): fetching from start.gg", event.id, event.name, event.state)
        return self._fetch_event_data(tournament, event)

    def _cached_event_data(self, tournament: Tournament, event: Event) -> EventData:
        standings = self._repo.get_standings(event.id)
        sets = self._repo.get_sets(event.id)
        ids = {s.player_id for s in standings}
        ids.update(i for s in sets for i in (s.player_a_id, s.player_b_id))
        return EventData(
            tournament=tournament,
            event=event,
            standings=standings,
            sets=sets,
            players=self._repo.get_players(ids),
        )

    def _fetch_event_data(self, tournament: Tournament, event: Event) -> EventData:
        label = f"{tournament.name} / {event.name}"
        variables = {"eventId": event.id}

        # Fetch and parse everything before touching the cache, so a failure part-way
        # through leaves the previously cached data as it was. Standings are parsed
        # before sets are fetched, so a team event fails without fetching its sets.
        raw_standings = list(
            self._track(
                f"{label}: standings",
                self._client.paginate(
                    queries.EVENT_STANDINGS,
                    variables,
                    queries.EVENT_STANDINGS_PATH,
                    self._pages.standings,
                ),
                total=event.num_entrants or None,
            )
        )
        standings: list[Standing] = []
        players: dict[int, Player] = {}
        raw_players: dict[int, dict[str, Any]] = {}  # the participant each player came from
        for raw in raw_standings:
            standing, player = parse_standing(raw, event.id)
            standings.append(standing)
            players[player.id] = player
            raw_players[player.id] = raw["entrant"]["participants"][0]

        all_raw_sets = list(
            self._track(
                f"{label}: sets",
                self._client.paginate(
                    queries.EVENT_SETS, variables, queries.EVENT_SETS_PATH, self._pages.sets
                ),
            )
        )
        # Preview sets and byes aren't matches; unstarted/active brackets have them.
        raw_sets = [raw for raw in all_raw_sets if not is_placeholder_set(raw)]
        if len(raw_sets) < len(all_raw_sets):
            logger.debug(
                "Event {}: skipped {} placeholder sets", event.id, len(all_raw_sets) - len(raw_sets)
            )
        sets = [parse_set(raw, event.id) for raw in raw_sets]

        self._ensure_cached(tournament, event)
        self._repo.delete_event_results(event.id)
        self._repo.upsert_players(list(players.values()), list(raw_players.values()))
        self._repo.upsert_standings(standings, raw_standings)
        self._repo.upsert_sets(sets, raw_sets)
        if event.state == COMPLETED:
            self._repo.mark_event_final(event.id)
        self._fetched_events.add(event.id)
        logger.debug(
            "Event {}: stored {} standings and {} sets{}",
            event.id,
            len(standings),
            len(sets),
            " (final)" if event.state == COMPLETED else "",
        )

        # Set players normally all have standings; fall back to the cache for any that don't.
        missing = {i for s in sets for i in (s.player_a_id, s.player_b_id)} - players.keys()
        players.update(self._repo.get_players(missing))
        return EventData(
            tournament=tournament, event=event, standings=standings, sets=sets, players=players
        )

    def _ensure_cached(self, tournament: Tournament, event: Event) -> None:
        """Make sure the event and its tournament are cached (the results' parent rows)
        and match what the caller passed, without overwriting stored raw JSON needlessly."""
        if self._repo.get_tournament(tournament.id) is None:
            self._repo.upsert_tournaments([tournament])
        cached = {e.id: e for e in self._repo.get_events(tournament.id)}
        if cached.get(event.id) != event:
            self._repo.upsert_events([event])

    # --- helpers ----------------------------------------------------------------------

    def _fetch_tournament(self, slug: str) -> tuple[Tournament, list[Event]] | None:
        """Fetch and cache a tournament with all its events; None if start.gg has none."""
        self._progress.message(f"Fetching tournament {slug}")
        data = self._client.execute(queries.TOURNAMENT_BY_SLUG, {"slug": slug})
        raw = data.get("tournament")
        if not isinstance(raw, dict):
            return None
        raw_tournament = {k: v for k, v in raw.items() if k != "events"}
        raw_events = [e for e in raw.get("events") or [] if isinstance(e, dict)]
        tournament = parse_tournament(raw_tournament)
        events = [parse_event(e, tournament.id) for e in raw_events]

        self._repo.upsert_tournaments([tournament], [raw_tournament])
        self._repo.upsert_events(events, raw_events)
        self._store_key(_cache_key("slug", slug=slug), [tournament.id])
        self._store_key(
            _cache_key("events", tournament_id=tournament.id), sorted(e.id for e in events)
        )
        return tournament, events

    def _cached_ids(self, key: str) -> list[int] | None:
        """IDs stored under `key`, unless expired or bypassed by `refresh`."""
        if self._refresh and key not in self._fetched_keys:
            logger.debug("Lookup cache bypassed (refresh): {}", key)
            return None
        ids = self._repo.get_search_cache(key, self._search_ttl)
        logger.debug("Lookup cache {}: {}", "miss" if ids is None else "hit", key)
        return ids

    def _cached_tournaments(self, key: str) -> list[Tournament] | None:
        """The tournaments stored under `key`, or None to fetch (also if any is missing,
        e.g. after `runback cache clear`)."""
        ids = self._cached_ids(key)
        if ids is None:
            return None
        tournaments = [self._repo.get_tournament(i) for i in ids]
        if any(t is None for t in tournaments):
            logger.debug("Lookup cache hit has tournaments no longer cached; refetching: {}", key)
            return None
        return [t for t in tournaments if t is not None]

    def _store_key(self, key: str, ids: list[int]) -> None:
        self._repo.put_search_cache(key, ids)
        self._fetched_keys.add(key)

    def _track(
        self, label: str, nodes: Iterator[dict[str, Any]], total: int | None = None
    ) -> Iterator[dict[str, Any]]:
        """Yield `nodes`, reporting each one as progress under `label`."""
        self._progress.start(label, total)
        try:
            for node in nodes:
                yield node
                self._progress.advance()
        finally:
            self._progress.finish()


def _cache_key(kind: str, **args: Any) -> str:
    """A stable search-cache key, e.g. `search:{"name": "Weekly", ...}`."""
    return f"{kind}:{json.dumps(args, sort_keys=True)}"


def _period_key(period: Period) -> dict[str, str]:
    return {
        "from": period.start.isoformat(),
        "to": period.end.isoformat(),
        "timezone": period.timezone,
    }


def _date_filter(period: Period) -> dict[str, int]:
    """`afterDate`/`beforeDate` (Unix seconds) covering the period, padded on both sides."""
    zone = ZoneInfo(period.timezone)
    start = datetime.combine(period.start, time.min, zone) - _DATE_FILTER_PADDING
    end = datetime.combine(period.end + timedelta(days=1), time.min, zone) + _DATE_FILTER_PADDING
    return {"afterDate": int(start.timestamp()), "beforeDate": int(end.timestamp())}


def _describe(name: str | None, owner_id: int | None) -> str:
    parts = ([f'"{name}"'] if name is not None else []) + (
        [f"owner {owner_id}"] if owner_id is not None else []
    )
    return ", ".join(parts) or "all"


def _by_start(tournaments: list[Tournament]) -> list[Tournament]:
    return sorted(tournaments, key=lambda t: (t.start_at, t.id))
