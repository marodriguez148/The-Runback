"""DataService: a respx-mocked client against the fixtures plus an in-memory repository."""

import json
from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from typing import Any

import httpx
import pytest
import respx

from runback.core.api.client import ENDPOINT, StartGGClient
from runback.core.errors import ParseError
from runback.core.fetch import DEFAULT_SEARCH_TTL, DataService, PageSizes
from runback.core.models import Event, Period, Tournament
from runback.core.storage.repo import Repository
from tests.factories import make_set, make_standing
from tests.helpers import FakeClock, FixtureServer

YEAR_2026 = Period(start=date(2026, 1, 1), end=date(2026, 12, 31), timezone="America/New_York")
SMALL_SLUG = "tournament/anon-weekly-1"
LARGE_SLUG = "tournament/anon-monthly-1"
IN_PROGRESS_SLUG = "tournament/anon-weekly-2"
LARGE_PAGES = PageSizes(standings=4, sets=5)
SEARCH_PAGES = PageSizes(tournaments=2)


class Clock:
    """The repository's wall clock (search-cache ages)."""

    def __init__(self) -> None:
        self.now = datetime(2026, 12, 8, 12, 0, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self.now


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


class RecordingProgress:
    def __init__(self) -> None:
        self.calls: list[tuple[Any, ...]] = []

    def start(self, label: str, total: int | None = None) -> None:
        self.calls.append(("start", label, total))

    def advance(self, n: int = 1) -> None:
        self.calls.append(("advance", n))

    def finish(self) -> None:
        self.calls.append(("finish",))

    def message(self, text: str) -> None:
        self.calls.append(("message", text))


@pytest.fixture
def client() -> Iterator[StartGGClient]:
    fake = FakeClock()
    with StartGGClient("tok-test", sleep=fake.sleep, clock=fake) as c:
        yield c


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def repo(clock: Clock) -> Iterator[Repository]:
    with Repository(":memory:", clock=clock) as r:
        yield r


@pytest.fixture
def router(respx_mock: respx.MockRouter) -> Router:
    r = Router("small", "large", "in_progress", "search", "league")
    respx_mock.post(ENDPOINT).mock(side_effect=r)
    return r


def load_event(data: DataService, slug: str, event_id: int) -> tuple[Tournament, Event]:
    tournament = data.tournament_by_slug(slug)
    assert tournament is not None
    event = next(e for e in data.get_events(tournament.id) if e.id == event_id)
    return tournament, event


# --- event data -------------------------------------------------------------------------


def test_completed_event_second_run_makes_zero_api_calls(
    respx_mock: respx.MockRouter, router: Router, client: StartGGClient, repo: Repository
) -> None:
    first = DataService(client, repo)
    tournament, event = load_event(first, SMALL_SLUG, 2001)
    fetched = first.get_event_data(tournament, event)
    assert router.operations() == ["TournamentBySlug", "EventStandings", "EventSets"]
    assert repo.is_event_final(2001)

    # A new run against the same cache: lookups and results all come from the cache.
    calls_before = respx_mock.calls.call_count
    second = DataService(client, repo)
    tournament2, event2 = load_event(second, SMALL_SLUG, 2001)
    cached = second.get_event_data(tournament2, event2)
    assert respx_mock.calls.call_count == calls_before

    assert cached == fetched
    assert len(cached.standings) == 4 and len(cached.sets) == 6


def test_cache_decisions_are_logged(
    router: Router, client: StartGGClient, repo: Repository, logs: list[str]
) -> None:
    first = DataService(client, repo)
    tournament, event = load_event(first, SMALL_SLUG, 2001)
    first.get_event_data(tournament, event)
    second = DataService(client, repo)
    second.get_event_data(*load_event(second, SMALL_SLUG, 2001))

    events = [m for m in logs if m.startswith("DEBUG Event 2001")]
    assert events[0].endswith("COMPLETED): fetching from start.gg")
    assert events[1] == "DEBUG Event 2001: stored 4 standings and 6 sets (final)"
    assert events[2].endswith("final, served from the cache")
    lookups = [m.split(":")[0] for m in logs if m.startswith("DEBUG Lookup cache")]
    assert lookups[0] == "DEBUG Lookup cache miss"  # first run, slug lookup
    assert "DEBUG Lookup cache hit" in lookups  # second run


def test_event_data_players_are_filled_in(
    router: Router, client: StartGGClient, repo: Repository
) -> None:
    data = DataService(client, repo)
    tournament, event = load_event(data, SMALL_SLUG, 2001)
    for ed in (data.get_event_data(tournament, event), data.get_event_data(tournament, event)):
        player_ids = {s.player_id for s in ed.standings}
        player_ids |= {i for s in ed.sets for i in (s.player_a_id, s.player_b_id)}
        assert set(ed.players) == player_ids == {4001, 4002, 4003, 4004}
        assert ed.players[4001].tag == "Player1"
        assert ed.players[4004].is_guest
        assert any(s.is_dq for s in ed.sets)


def test_multi_page_event(router: Router, client: StartGGClient, repo: Repository) -> None:
    data = DataService(client, repo, page_sizes=LARGE_PAGES)
    tournament, event = load_event(data, LARGE_SLUG, 2101)
    ed = data.get_event_data(tournament, event)
    assert len(ed.standings) == 10 and len(ed.sets) == 12 and len(ed.players) == 10
    assert router.operations().count("EventStandings") == 3
    assert router.operations().count("EventSets") == 3
    assert repo.is_event_final(2101)
    assert repo.get_standings(2101) == ed.standings and repo.get_sets(2101) == ed.sets


def test_unfinished_event_is_refetched_every_time(
    router: Router, client: StartGGClient, repo: Repository
) -> None:
    data = DataService(client, repo)
    tournament, event = load_event(data, IN_PROGRESS_SLUG, 2201)
    assert event.state == "ACTIVE"

    first = data.get_event_data(tournament, event)
    second = DataService(client, repo).get_event_data(tournament, event)

    assert router.operations().count("EventStandings") == 2
    assert router.operations().count("EventSets") == 2
    assert not repo.is_event_final(2201)
    assert first == second
    # The preview set is skipped; the unfinished one is kept with no winner.
    assert [s.id for s in first.sets] == [5201, 5202]
    assert first.sets[1].winner_player_id is None


def test_refetch_drops_stale_rows(router: Router, client: StartGGClient, repo: Repository) -> None:
    data = DataService(client, repo)
    tournament, event = load_event(data, SMALL_SLUG, 2001)
    # Left over from an earlier fetch while the event was still running.
    repo.upsert_standings([make_standing(event_id=2001, entrant_id=9999, player_id=4999)])
    repo.upsert_sets([make_set(id=9999, event_id=2001, player_a_id=4001, player_b_id=4999)])

    ed = data.get_event_data(tournament, event)

    assert 9999 not in {s.entrant_id for s in repo.get_standings(2001)}
    assert 9999 not in {s.id for s in repo.get_sets(2001)}
    assert repo.get_standings(2001) == ed.standings and repo.get_sets(2001) == ed.sets


def test_event_and_tournament_not_from_the_service_are_cached(
    router: Router, client: StartGGClient, repo: Repository
) -> None:
    # Fetch the parent rows with a throwaway repo, so `repo` has never seen them.
    with Repository(":memory:") as other:
        tournament, event = load_event(DataService(client, other), SMALL_SLUG, 2001)

    DataService(client, repo).get_event_data(tournament, event)

    assert repo.get_tournament(1001) == tournament
    assert repo.get_events(1001) == [event]
    assert repo.is_event_final(2001)


def test_refresh_refetches_final_event_once_per_service(
    router: Router, client: StartGGClient, repo: Repository
) -> None:
    data = DataService(client, repo)
    tournament, event = load_event(data, SMALL_SLUG, 2001)
    data.get_event_data(tournament, event)

    refreshing = DataService(client, repo, refresh=True)
    refreshing.get_event_data(tournament, event)
    refreshing.get_event_data(tournament, event)

    assert router.operations().count("EventStandings") == 2
    assert repo.is_event_final(2001)


def test_team_event_raises_parse_error(
    router: Router, client: StartGGClient, repo: Repository
) -> None:
    data = DataService(client, repo)
    tournament, doubles = load_event(data, SMALL_SLUG, 2002)
    with pytest.raises(ParseError, match="participants"):
        data.get_event_data(tournament, doubles)
    assert not repo.is_event_final(2002)
    assert "EventSets" not in router.operations()


def test_progress_is_reported(router: Router, client: StartGGClient, repo: Repository) -> None:
    progress = RecordingProgress()
    data = DataService(client, repo, progress)
    tournament, event = load_event(data, SMALL_SLUG, 2001)
    progress.calls.clear()

    data.get_event_data(tournament, event)

    label = f"{tournament.name} / {event.name}"
    starts = [c for c in progress.calls if c[0] == "start"]
    assert [c[1] for c in starts] == [f"{label}: standings", f"{label}: sets"]
    assert starts[0][2] == event.num_entrants
    assert progress.calls.count(("advance", 1)) == 4 + 6
    assert progress.calls.count(("finish",)) == 2


# --- tournament lookups ---------------------------------------------------------------


def test_search_filters_period_on_the_client(
    router: Router, client: StartGGClient, repo: Repository
) -> None:
    period = Period(start=date(2026, 3, 1), end=date(2026, 4, 30), timezone="America/New_York")
    data = DataService(client, repo, page_sizes=SEARCH_PAGES)

    found = data.search_tournaments(name="anon", owner_id=9001, videogame_id=1386, period=period)

    # The fixture serves all three tournaments; 1201 (December) is outside the period.
    assert [t.id for t in found] == [1001, 1101]
    assert repo.get_tournament(1201) is None
    _, variables = router.calls[0]
    api_filter = variables["filter"]
    assert api_filter["name"] == "anon" and api_filter["ownerId"] == 9001
    assert api_filter["videogameIds"] == [1386]
    # Local midnight of each end of the period, padded by a day for the API's UTC filter.
    assert api_filter["afterDate"] == int(datetime(2026, 2, 28, 5, tzinfo=UTC).timestamp())
    assert api_filter["beforeDate"] == int(datetime(2026, 5, 2, 4, tzinfo=UTC).timestamp())


def test_search_period_uses_local_dates(
    router: Router, client: StartGGClient, repo: Repository
) -> None:
    # Tournament 1001 starts 2026-03-07 18:00 UTC, which is already 03-08 at UTC+14.
    kiritimati = Period(start=date(2026, 3, 1), end=date(2026, 3, 7), timezone="Pacific/Kiritimati")
    utc = Period(start=date(2026, 3, 1), end=date(2026, 3, 7), timezone="UTC")
    data = DataService(client, repo, page_sizes=SEARCH_PAGES)
    assert data.search_tournaments(videogame_id=None, period=kiritimati) == []
    assert [t.id for t in data.search_tournaments(videogame_id=None, period=utc)] == [1001]


def test_search_cache_hit_and_expiry(
    router: Router, client: StartGGClient, repo: Repository, clock: Clock
) -> None:
    data = DataService(client, repo, page_sizes=SEARCH_PAGES)
    first = data.search_tournaments(name="anon", videogame_id=1386, period=YEAR_2026)
    assert [t.id for t in first] == [1001, 1101, 1201]
    assert len(router.calls) == 2  # two pages

    clock.now += DEFAULT_SEARCH_TTL  # exactly at the TTL still counts as fresh
    again = DataService(client, repo, page_sizes=SEARCH_PAGES)
    assert again.search_tournaments(name="anon", videogame_id=1386, period=YEAR_2026) == first
    assert len(router.calls) == 2

    clock.now += timedelta(seconds=1)
    expired = DataService(client, repo, page_sizes=SEARCH_PAGES)
    assert expired.search_tournaments(name="anon", videogame_id=1386, period=YEAR_2026) == first
    assert len(router.calls) == 4


def test_search_ttl_is_configurable(
    router: Router, client: StartGGClient, repo: Repository, clock: Clock
) -> None:
    data = DataService(client, repo, page_sizes=SEARCH_PAGES, search_ttl=timedelta(minutes=5))
    data.search_tournaments(videogame_id=1386, period=YEAR_2026)
    clock.now += timedelta(minutes=6)
    DataService(
        client, repo, page_sizes=SEARCH_PAGES, search_ttl=timedelta(minutes=5)
    ).search_tournaments(videogame_id=1386, period=YEAR_2026)
    assert len(router.calls) == 4


def test_search_cache_key_covers_every_argument(
    router: Router, client: StartGGClient, repo: Repository
) -> None:
    data = DataService(client, repo, page_sizes=SEARCH_PAGES)
    data.search_tournaments(name="anon", videogame_id=1386, period=YEAR_2026)
    data.search_tournaments(name="anon", videogame_id=1386, period=YEAR_2026)
    assert len(router.calls) == 2
    data.search_tournaments(name="other", videogame_id=1386, period=YEAR_2026)
    data.search_tournaments(name="anon", owner_id=9001, videogame_id=1386, period=YEAR_2026)
    data.search_tournaments(name="anon", videogame_id=None, period=YEAR_2026)
    data.search_tournaments(
        name="anon", videogame_id=1386, period=YEAR_2026.model_copy(update={"timezone": "UTC"})
    )
    assert len(router.calls) == 2 + 4 * 2


def test_search_refetches_when_cached_tournaments_are_gone(
    router: Router, client: StartGGClient, repo: Repository
) -> None:
    data = DataService(client, repo, page_sizes=SEARCH_PAGES)
    data.search_tournaments(videogame_id=1386, period=YEAR_2026)
    repo.clear()
    found = DataService(client, repo, page_sizes=SEARCH_PAGES).search_tournaments(
        videogame_id=1386, period=YEAR_2026
    )
    assert len(found) == 3 and len(router.calls) == 4


def test_refresh_bypasses_search_cache_once_per_service(
    router: Router, client: StartGGClient, repo: Repository
) -> None:
    DataService(client, repo, page_sizes=SEARCH_PAGES).search_tournaments(
        videogame_id=1386, period=YEAR_2026
    )
    refreshing = DataService(client, repo, refresh=True, page_sizes=SEARCH_PAGES)
    refreshing.search_tournaments(videogame_id=1386, period=YEAR_2026)
    refreshing.search_tournaments(videogame_id=1386, period=YEAR_2026)
    assert len(router.calls) == 4


def test_league_tournaments(router: Router, client: StartGGClient, repo: Repository) -> None:
    data = DataService(client, repo)
    found = data.league_tournaments("anon-league", YEAR_2026)
    assert [t.id for t in found] == [1001, 1101]
    assert [e.id for e in repo.get_events(1001)] == [2001]
    assert router.operations() == ["LeagueEvents"]

    again = DataService(client, repo).league_tournaments("anon-league", YEAR_2026)
    assert again == found and len(router.calls) == 1

    april = Period(start=date(2026, 4, 1), end=date(2026, 4, 30), timezone="America/New_York")
    assert [t.id for t in data.league_tournaments("anon-league", april)] == [1101]


def test_league_events_dont_count_as_the_full_event_list(
    router: Router, client: StartGGClient, repo: Repository
) -> None:
    data = DataService(client, repo)
    data.league_tournaments("anon-league", YEAR_2026)
    # Tournament 1001 has a doubles event the league doesn't list, so ask start.gg.
    assert [e.id for e in data.get_events(1001)] == [2001, 2002]
    assert router.operations() == ["LeagueEvents", "TournamentBySlug"]


def test_tournament_by_slug_and_events_are_cached(
    router: Router, client: StartGGClient, repo: Repository, clock: Clock
) -> None:
    data = DataService(client, repo)
    tournament = data.tournament_by_slug(SMALL_SLUG)
    assert tournament is not None and tournament.id == 1001
    assert [e.id for e in data.get_events(1001)] == [2001, 2002]
    assert len(router.calls) == 1

    again = DataService(client, repo)
    assert again.tournament_by_slug(SMALL_SLUG) == tournament
    assert [e.id for e in again.get_events(1001)] == [2001, 2002]
    assert len(router.calls) == 1

    clock.now += DEFAULT_SEARCH_TTL + timedelta(seconds=1)
    assert [e.id for e in DataService(client, repo).get_events(1001)] == [2001, 2002]
    assert router.operations() == ["TournamentBySlug", "TournamentBySlug"]


def test_get_events_of_a_searched_tournament_fetches_by_slug(
    router: Router, client: StartGGClient, repo: Repository
) -> None:
    data = DataService(client, repo, page_sizes=SEARCH_PAGES)
    data.search_tournaments(videogame_id=1386, period=YEAR_2026)
    events = data.get_events(1201)
    assert [(e.id, e.state) for e in events] == [(2201, "ACTIVE")]
    assert router.calls[-1] == ("TournamentBySlug", {"slug": IN_PROGRESS_SLUG})


def test_get_events_of_unknown_tournament(
    router: Router, client: StartGGClient, repo: Repository
) -> None:
    with pytest.raises(ValueError, match="isn't cached"):
        DataService(client, repo).get_events(1001)
    assert router.calls == []


def test_tournament_by_slug_not_found(
    respx_mock: respx.MockRouter, client: StartGGClient, repo: Repository
) -> None:
    respx_mock.post(ENDPOINT).respond(200, json={"data": {"tournament": None}})
    data = DataService(client, repo)
    assert data.tournament_by_slug("tournament/nope") is None
    assert data.tournament_by_slug("tournament/nope") is None
    assert respx_mock.calls.call_count == 2  # misses aren't cached
