"""run_leaderboard end to end: fixtures → respx-mocked client → in-memory repo → exports.

Discovery outcome for SERIES over 2026 (search returns all three fixture tournaments):
- 1001 `anon-weekly-1`: owner + name regex + location + game → auto-included.
- 1101 `anon-monthly-1`: owner + location + game, no regex → uncertain (prompted).
- 1201 `anon-weekly-2`: name regex + game → uncertain (prompted); its only event is
  ACTIVE, so once accepted it's excluded for having no completed event.
"""

from collections.abc import Callable, Iterator
from datetime import UTC, date, datetime

import pytest
import respx

from runback.core.api.client import ENDPOINT, StartGGClient
from runback.core.config import AppConfig, Location, SeriesConfig
from runback.core.errors import ConfigError
from runback.core.export.csv_export import to_csv, to_detail_csv
from runback.core.export.json_export import to_json
from runback.core.fetch import DataService, PageSizes
from runback.core.models import Leaderboard, Period
from runback.core.progress import NullProgress, Prompter
from runback.core.service import load_event_data, run_leaderboard
from runback.core.storage.repo import Repository
from tests.helpers import FakeClock, Router, ScriptedPrompter

SERIES = "anon-weekly"
CONFIG = AppConfig(
    series={
        SERIES: SeriesConfig(
            display_name="Anon Weekly",
            videogame_id=1386,
            search_terms=["Anon"],
            name_regex="^Anon Weekly",
            owner_ids=[9001],
            expected_location=Location(city="Austin", state="TX"),
        )
    }
)
YEAR_2026 = Period(start=date(2026, 1, 1), end=date(2026, 12, 31), timezone="America/New_York")
GENERATED_AT = datetime(2026, 12, 8, 12, 0, tzinfo=UTC)
LARGE_SLUG = "tournament/anon-monthly-1"
LARGE_EVENT = 2101


@pytest.fixture
def router(respx_mock: respx.MockRouter) -> Router:
    r = Router("small", "large", "in_progress", "search")
    respx_mock.post(ENDPOINT).mock(side_effect=r)
    return r


@pytest.fixture
def client() -> Iterator[StartGGClient]:
    fake = FakeClock()
    with StartGGClient("tok-test", sleep=fake.sleep, clock=fake) as c:
        yield c


@pytest.fixture
def repo() -> Iterator[Repository]:
    with Repository(":memory:") as r:
        yield r


def cache_large_event(client: StartGGClient, repo: Repository) -> None:
    """Fetch the `large` event into the cache before the run.

    `large` was recorded with page sizes 4/5 and `small` with the defaults, but one
    DataService uses one set of page sizes. `large` is COMPLETED, so the run serves it
    from the cache without asking the API.
    """
    data = DataService(client, repo, page_sizes=PageSizes(standings=4, sets=5))
    tournament = data.tournament_by_slug(LARGE_SLUG)
    assert tournament is not None
    event = next(e for e in data.get_events(tournament.id) if e.id == LARGE_EVENT)
    data.get_event_data(tournament, event)


def run(client: StartGGClient, repo: Repository, prompter: Prompter | None) -> Leaderboard:
    data = DataService(client, repo, page_sizes=PageSizes(tournaments=2))
    return run_leaderboard(
        CONFIG, SERIES, YEAR_2026, data, repo, prompter, NullProgress(), clock=lambda: GENERATED_AT
    )


def test_golden_exports(
    router: Router,
    client: StartGGClient,
    repo: Repository,
    golden: Callable[[str, str], None],
) -> None:
    cache_large_event(client, repo)
    warmup_calls = len(router.calls)
    prompter = ScriptedPrompter(candidates=["accept", "accept"])

    lb = run(client, repo, prompter)

    asked = [c.tournament.slug for name, (c, *_) in prompter.calls if name == "confirm_candidate"]
    assert asked == ["tournament/anon-monthly-1", "tournament/anon-weekly-2"]
    assert prompter.unused() == {"confirm_candidate": 0, "choose_event": 0, "choose_player": 0}
    assert [t.slug for t in lb.tournaments] == ["tournament/anon-weekly-1", LARGE_SLUG]
    assert [e["slug"] for e in lb.excluded] == ["tournament/anon-weekly-2"]
    assert lb.needs_review == []
    # The cached event wasn't fetched again.
    run_events = {v.get("eventId") for _, v in router.calls[warmup_calls:]}
    assert LARGE_EVENT not in run_events

    golden("leaderboard.json", to_json(lb))
    golden("leaderboard.csv", to_csv(lb))
    golden("leaderboard_detail.csv", to_detail_csv(lb))


def test_no_input_sends_uncertain_tournaments_to_needs_review(
    router: Router, client: StartGGClient, repo: Repository
) -> None:
    lb = run(client, repo, prompter=None)

    assert [t.slug for t in lb.tournaments] == ["tournament/anon-weekly-1"]
    assert [e["slug"] for e in lb.needs_review] == [LARGE_SLUG, "tournament/anon-weekly-2"]
    assert lb.excluded == []
    # Only the included tournament's event was fetched.
    fetched = {v["eventId"] for op, v in router.calls if op in ("EventStandings", "EventSets")}
    assert fetched == {2001}
    assert {row.player_id for row in lb.standings} <= {4001, 4002, 4003, 4004}


def test_load_event_data_moves_tournaments_without_a_usable_event(
    router: Router, client: StartGGClient, repo: Repository
) -> None:
    data = DataService(client, repo, page_sizes=PageSizes(tournaments=2))
    prompter = ScriptedPrompter(candidates=["reject", "accept"])

    events, found = load_event_data(CONFIG, SERIES, YEAR_2026, data, repo, prompter, NullProgress())

    assert [ed.event.id for ed in events] == [2001]
    assert [c.tournament.id for c in found.included] == [1001]
    # Rejected by the user (discovery), then no completed event (event selection).
    assert [c.tournament.id for c in found.excluded] == [1101, 1201]
    no_event = found.excluded[1]
    assert no_event.status == "exclude"
    assert no_event.reasons[0].startswith("no completed singles event for game")
    assert found.needs_review == []


def test_excluded_reason_lists_reasons_and_confidence(
    router: Router, client: StartGGClient, repo: Repository
) -> None:
    lb = run(client, repo, ScriptedPrompter(candidates=["reject", "skip"]))

    rejected, skipped = lb.excluded[0], lb.needs_review[0]
    assert rejected["slug"] == LARGE_SLUG
    assert rejected["reason"].startswith("rejected by user; ")
    assert rejected["reason"].endswith(")")
    assert "(confidence " in rejected["reason"]
    assert skipped["slug"] == "tournament/anon-weekly-2"


def test_unknown_series(client: StartGGClient, repo: Repository) -> None:
    data = DataService(client, repo)
    with pytest.raises(ConfigError, match="unknown series 'nope'"):
        run_leaderboard(CONFIG, "nope", YEAR_2026, data, repo, None, NullProgress())


def test_alias_conflict_fails_before_any_request(
    router: Router, client: StartGGClient, repo: Repository
) -> None:
    cfg = CONFIG.model_copy(update={"aliases": {4001: [4001]}})
    data = DataService(client, repo)
    with pytest.raises(ConfigError):
        run_leaderboard(cfg, SERIES, YEAR_2026, data, repo, None, NullProgress())
    assert router.calls == []
