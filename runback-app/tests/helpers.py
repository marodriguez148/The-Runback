"""Test doubles shared across test modules."""

import json
import re
from collections import deque
from collections.abc import Iterable
from pathlib import Path
from typing import Any, Literal

import httpx

from runback.core.models import Candidate, Event, Player, Tournament

FIXTURES_DIR = Path(__file__).parent / "fixtures"

CandidateAnswer = Literal["accept", "reject", "skip"]


class ScriptedPrompter:
    """A `Prompter` that returns queued answers and records every call.

    Each method has its own queue. Running out of answers fails the test loudly, so an
    unexpected prompt can't pass silently.
    """

    def __init__(
        self,
        *,
        candidates: Iterable[CandidateAnswer] = (),
        events: Iterable[Event | None] = (),
        players: Iterable[Player | None] = (),
    ) -> None:
        self._candidates = deque(candidates)
        self._events = deque(events)
        self._players = deque(players)
        # (method name, arguments) in call order.
        self.calls: list[tuple[str, tuple[Any, ...]]] = []

    def confirm_candidate(self, c: Candidate) -> CandidateAnswer:
        self.calls.append(("confirm_candidate", (c,)))
        return _next(self._candidates, "confirm_candidate")

    def choose_event(self, t: Tournament, events: list[Event]) -> Event | None:
        self.calls.append(("choose_event", (t, events)))
        return _next(self._events, "choose_event")

    def choose_player(self, query: str, matches: list[Player]) -> Player | None:
        self.calls.append(("choose_player", (query, matches)))
        return _next(self._players, "choose_player")

    def unused(self) -> dict[str, int]:
        """Answers still queued, by method; handy for asserting every answer was used."""
        return {
            "confirm_candidate": len(self._candidates),
            "choose_event": len(self._events),
            "choose_player": len(self._players),
        }


def _next[T](queue: deque[T], method: str) -> T:
    if not queue:
        raise AssertionError(f"ScriptedPrompter.{method} called with no queued answer")
    return queue.popleft()


class FakeClock:
    """A monotonic clock plus a `sleep` that advances it instantly and records each call."""

    def __init__(self, start: float = 0.0) -> None:
        self.now = start
        self.sleeps: list[float] = []

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds


def load_fixture(name: str, filename: str) -> dict[str, Any]:
    """One recorded response body (or meta.json) from tests/fixtures/<name>/."""
    data: dict[str, Any] = json.loads((FIXTURES_DIR / name / filename).read_text("utf-8"))
    return data


def fixture_nodes(name: str, prefix: str) -> list[dict[str, Any]]:
    """Every node across the pages `<prefix>_p<N>.json` of a fixture, in page order."""
    nodes: list[dict[str, Any]] = []
    page = 1
    while (FIXTURES_DIR / name / f"{prefix}_p{page}.json").exists():
        body = load_fixture(name, f"{prefix}_p{page}.json")
        connection: Any = body["data"]
        while "nodes" not in connection:  # walk down to the paginated object
            (connection,) = (v for v in connection.values() if isinstance(v, dict))
        nodes.extend(connection["nodes"])
        page += 1
    return nodes


_OPERATION = re.compile(r"\bquery\s+(\w+)")


class FixtureServer:
    """respx side effect that answers start.gg queries from tests/fixtures/<name>/.

    Dispatches on the query's operation name and variables (see `queries.py` and
    `scripts/record_fixtures.py` for the file layout). A request with no matching file gets
    a GraphQL error, so a test asking for the wrong thing fails loudly. Paginated requests
    must use the page size the fixture was recorded with, or the pages wouldn't line up.
    """

    def __init__(self, name: str) -> None:
        self.name = name
        self.meta = load_fixture(name, "meta.json")
        self.requests: list[tuple[str, dict[str, Any]]] = []  # (operation, variables)

    def __call__(self, request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        match = _OPERATION.search(payload["query"])
        if match is None:
            raise AssertionError("FixtureServer got a query with no operation name")
        operation, variables = match.group(1), payload.get("variables") or {}
        self.requests.append((operation, variables))
        filename = self._filename(operation, variables)
        path = FIXTURES_DIR / self.name / filename
        if not path.exists():
            error = {"message": f"no fixture {self.name}/{filename}"}
            return httpx.Response(200, json={"errors": [error]})
        return httpx.Response(200, content=path.read_bytes())

    def _filename(self, operation: str, variables: dict[str, Any]) -> str:
        page = variables.get("page")
        if operation == "TournamentBySlug":
            return "tournament.json"
        if operation in ("EventStandings", "EventSets"):
            kind = "standings" if operation == "EventStandings" else "sets"
            event_id = int(variables["eventId"])
            self._check_page_size(variables, self._event_meta(event_id)[f"{kind}_per_page"])
            return f"{kind}_{event_id}_p{page}.json"
        if operation == "TournamentSearch":
            self._check_page_size(variables, self.meta["per_page"])
            return f"search_p{page}.json"
        if operation == "LeagueEvents":
            self._check_page_size(variables, self.meta["per_page"])
            return f"league_events_p{page}.json"
        raise AssertionError(f"FixtureServer doesn't know operation {operation!r}")

    def _event_meta(self, event_id: int) -> dict[str, Any]:
        for event in self.meta.get("events", []):
            if event["id"] == event_id:
                return dict(event)
        raise AssertionError(f"fixture {self.name!r} has no event {event_id}")

    def _check_page_size(self, variables: dict[str, Any], expected: int) -> None:
        if variables.get("perPage") != expected:
            raise AssertionError(
                f"fixture {self.name!r} was recorded with perPage={expected}, "
                f"request used {variables.get('perPage')}"
            )


class Router:
    """Sends each request to the fixture that holds it; records (operation, variables)."""

    def __init__(self, *names: str) -> None:
        self.servers = {name: FixtureServer(name) for name in names}
        self.by_slug: dict[str, str] = {}
        self.by_event: dict[int, str] = {}
        for name, server in self.servers.items():
            if "tournament_slug" in server.meta:
                self.by_slug[server.meta["tournament_slug"]] = name
            for event in server.meta.get("events", []):
                self.by_event[event["id"]] = name
        self.calls: list[tuple[str, dict[str, Any]]] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        operation = payload["query"].split("query ", 1)[1].split("(", 1)[0]
        variables = payload["variables"]
        self.calls.append((operation, variables))
        if operation in ("EventStandings", "EventSets"):
            name = self.by_event[int(variables["eventId"])]
        elif operation == "TournamentBySlug":
            name = self.by_slug[variables["slug"]]
        elif operation == "TournamentSearch":
            name = "search"
        else:
            name = "league"
        return self.servers[name](request)

    def operations(self) -> list[str]:
        return [operation for operation, _ in self.calls]
