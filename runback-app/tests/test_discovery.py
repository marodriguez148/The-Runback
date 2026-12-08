"""Series discovery: each signal, combined scores and thresholds, precedence, prompting."""

from collections.abc import Iterator
from datetime import UTC, date, datetime
from typing import Any, cast

import pytest

from runback.core.config import DiscoveryConfig, DiscoveryWeights, Location, SeriesConfig
from runback.core.discovery import signals
from runback.core.discovery.matcher import discover, score_candidate
from runback.core.errors import ConfigError
from runback.core.fetch import DataService
from runback.core.models import Event, Period, Tournament
from runback.core.storage.db import MEMORY
from runback.core.storage.repo import Repository
from tests.factories import make_event, make_tournament
from tests.helpers import ScriptedPrompter

YEAR_2026 = Period(start=date(2026, 1, 1), end=date(2026, 12, 31), timezone="America/New_York")
GAME = 1386
OWNER = 9000
W = DiscoveryWeights()
CFG = DiscoveryConfig()


def series(**overrides: Any) -> SeriesConfig:
    fields: dict[str, Any] = {
        "display_name": "Weekly",
        "videogame_id": GAME,
        "search_terms": ["Weekly"],
    }
    return SeriesConfig(**(fields | overrides))


def tournament(tid: int, **overrides: Any) -> Tournament:
    fields: dict[str, Any] = {
        "id": tid,
        "slug": f"tournament/weekly-{tid}",
        "name": f"Weekly #{tid}",
        "start_at": datetime(2026, 1, tid, 23, 0, tzinfo=UTC),
        "owner_id": OWNER,
    }
    return make_tournament(**(fields | overrides))


def game_event(tid: int, videogame_id: int = GAME) -> Event:
    return make_event(id=tid * 10, tournament_id=tid, videogame_id=videogame_id)


class FakeData:
    """Stands in for `DataService`: canned lookups, every call recorded.

    Search results are filtered by the period like the real service. A tournament's events
    default to one event for `GAME`.
    """

    def __init__(
        self,
        *,
        search: dict[str, list[Tournament]] | None = None,
        owners: dict[int, list[Tournament]] | None = None,
        league: list[Tournament] | None = None,
        slugs: dict[str, Tournament] | None = None,
        events: dict[int, list[Event]] | None = None,
    ) -> None:
        self.search = search or {}
        self.owners = owners or {}
        self.league = league or []
        self.slugs = slugs or {}
        self.events = events or {}
        self.calls: list[tuple[Any, ...]] = []

    def search_tournaments(
        self,
        *,
        name: str | None = None,
        owner_id: int | None = None,
        videogame_id: int | None,
        period: Period,
    ) -> list[Tournament]:
        self.calls.append(("search", name, owner_id, videogame_id))
        found = self.search.get(name, []) if name is not None else self.owners.get(owner_id, [])
        return [t for t in found if period.contains(t.start_at)]

    def league_tournaments(self, league_slug: str, period: Period) -> list[Tournament]:
        self.calls.append(("league", league_slug))
        return [t for t in self.league if period.contains(t.start_at)]

    def tournament_by_slug(self, slug: str) -> Tournament | None:
        self.calls.append(("slug", slug))
        return self.slugs.get(slug)

    def get_events(self, tournament_id: int) -> list[Event]:
        self.calls.append(("events", tournament_id))
        return self.events.get(tournament_id, [game_event(tournament_id)])


@pytest.fixture
def repo() -> Iterator[Repository]:
    with Repository(MEMORY) as r:
        yield r


def run(
    s: SeriesConfig,
    data: FakeData,
    repo: Repository,
    prompter: ScriptedPrompter | None = None,
    cfg: DiscoveryConfig = CFG,
    period: Period = YEAR_2026,
) -> Any:
    return discover("weekly", s, cfg, period, cast(DataService, data), repo, prompter)


def ids(candidates: list[Any]) -> list[int]:
    return [c.tournament.id for c in candidates]


# --- each signal alone ----------------------------------------------------------------


def test_league_signal() -> None:
    s = series(league_slug="league/weekly")
    assert signals.league_signal({"league"}, s, W) == (60, "in league league/weekly")
    assert signals.league_signal({"search"}, s, W) == (0, None)
    assert signals.league_signal({"league"}, series(), W) == (0, None)


def test_owner_signal_checks_the_tournament_owner() -> None:
    s = series(owner_ids=[OWNER, 1])
    assert signals.owner_signal(tournament(1), s, W) == (50, f"owner match (id {OWNER})")
    assert signals.owner_signal(tournament(1, owner_id=2), s, W) == (0, None)
    assert signals.owner_signal(tournament(1, owner_id=None), s, W) == (0, None)


def test_name_regex_signal() -> None:
    s = series(name_regex=r"^Weekly #\d+")
    assert signals.name_regex_signal(tournament(1), s, W) == (35, "name regex matched")
    assert signals.name_regex_signal(tournament(1, name="The Weekly #1"), s, W) == (0, None)
    assert signals.name_regex_signal(tournament(1), series(), W) == (0, None)


def test_keyword_signal_only_without_a_stronger_identity() -> None:
    assert signals.keyword_signal({"search"}, False, W) == (10, "name search only")
    assert signals.keyword_signal({"search"}, True, W) == (0, None)
    assert signals.keyword_signal({"owner"}, False, W) == (0, None)


@pytest.mark.parametrize(
    ("city", "state", "expected"),
    [
        ("New York", "NY", (10, "location match (New York, NY)")),
        (" new york ", "ny", (10, "location match (new york, ny)")),
        ("Boston", "MA", (0, "location mismatch (Boston, MA)")),
        ("Brooklyn", "NY", (0, "location mismatch (Brooklyn, NY)")),
        (None, "NY", (10, "location match (NY)")),
        (None, None, (0, None)),
    ],
)
def test_location_signal(city: str | None, state: str | None, expected: object) -> None:
    s = series(expected_location=Location(city="New York", state="NY"))
    assert signals.location_signal(tournament(1, city=city, state=state), s, W) == expected


def test_location_signal_without_expected_location() -> None:
    t = tournament(1, city="New York", state="NY")
    assert signals.location_signal(t, series(), W) == (0, None)


@pytest.mark.parametrize(
    ("configured", "actual", "expected"),
    [
        (False, True, (-10, "expected offline, tournament is online")),
        (True, False, (-10, "expected online, tournament is offline")),
        (False, False, (0, None)),
        (True, True, (0, None)),
        (None, True, (0, None)),
        (False, None, (0, None)),
    ],
)
def test_online_signal(configured: bool | None, actual: bool | None, expected: object) -> None:
    t = tournament(1, is_online=actual)
    assert signals.online_signal(t, series(online=configured), W) == expected


def test_game_signal() -> None:
    s = series()
    other = game_event(1, videogame_id=1)
    assert signals.game_signal([other, game_event(1)], s, W) == (5, f"has an event for game {GAME}")
    assert signals.game_signal([other], s, W) == (-100, f"no event for game {GAME}")
    assert signals.game_signal([], s, W) == (0, "no events listed")


# --- combined scores ------------------------------------------------------------------


def test_reasons_are_listed_in_signal_order() -> None:
    s = series(owner_ids=[OWNER], name_regex=r"^Weekly")
    c = score_candidate(tournament(1), [game_event(1)], s, CFG, {"search", "owner"})
    assert c.reasons == [
        f"owner match (id {OWNER})",
        "name regex matched",
        f"has an event for game {GAME}",
    ]
    assert (c.confidence, c.status) == (90, "include")


@pytest.mark.parametrize(
    ("owner_weight", "status"),
    [(65, "include"), (64, "uncertain"), (35, "uncertain"), (34, "exclude")],
)
def test_thresholds_are_inclusive_lower_bounds(owner_weight: int, status: str) -> None:
    # owner + game_present (5) lands on 70, 69, 40 and 39.
    cfg = DiscoveryConfig(weights=DiscoveryWeights(owner=owner_weight))
    c = score_candidate(tournament(1), [game_event(1)], series(owner_ids=[OWNER]), cfg, {"owner"})
    assert (c.confidence, c.status) == (owner_weight + 5, status)


def test_thresholds_come_from_the_config() -> None:
    cfg = DiscoveryConfig(auto_include_threshold=50, uncertain_threshold=20)
    s = series(owner_ids=[OWNER])
    assert score_candidate(tournament(1), [game_event(1)], s, cfg, {"owner"}).status == "include"
    keyword = score_candidate(tournament(1, owner_id=1), [game_event(1)], s, cfg, {"search"})
    assert (keyword.confidence, keyword.status) == (15, "exclude")


def test_typical_combinations() -> None:
    s = series(owner_ids=[OWNER], name_regex=r"^Weekly", online=False)
    events = [game_event(1)]
    owner_only = score_candidate(tournament(1, name="Other"), events, s, CFG, {"owner"})
    assert (owner_only.confidence, owner_only.status) == (55, "uncertain")
    keyword_only = score_candidate(tournament(1, name="x", owner_id=1), events, s, CFG, {"search"})
    assert (keyword_only.confidence, keyword_only.status) == (15, "exclude")
    assert keyword_only.reasons == ["name search only", f"has an event for game {GAME}"]
    online = score_candidate(tournament(1, owner_id=1, is_online=True), events, s, CFG, {"search"})
    assert (online.confidence, online.status) == (30, "exclude")


def test_confidence_is_clamped_to_0_100() -> None:
    s = series(
        league_slug="league/weekly",
        owner_ids=[OWNER],
        name_regex=r"^Weekly",
        expected_location=Location(city="New York"),
    )
    t = tournament(1, city="New York")
    high = score_candidate(t, [game_event(1)], s, CFG, {"league", "owner", "search"})
    assert high.confidence == 100
    low = score_candidate(t, [game_event(1, videogame_id=1)], series(), CFG, {"search"})
    assert (low.confidence, low.status) == (0, "exclude")


def test_wrong_game_excludes_even_a_strong_match() -> None:
    s = series(owner_ids=[OWNER], name_regex=r"^Weekly")
    c = score_candidate(tournament(1), [game_event(1, videogame_id=1)], s, CFG, {"owner"})
    assert (c.confidence, c.status) == (0, "exclude")
    assert f"no event for game {GAME}" in c.reasons


def test_include_slug_overrides_the_score() -> None:
    s = series(include_slugs=["Weekly-1"])  # without prefix, different case
    c = score_candidate(tournament(1), [game_event(1, videogame_id=1)], s, CFG, {"include"})
    assert (c.confidence, c.status) == (0, "include")
    assert c.reasons[0] == "included by config"


def test_exclude_beats_include() -> None:
    s = series(owner_ids=[OWNER], include_slugs=["weekly-1"], exclude_slugs=["tournament/weekly-1"])
    c = score_candidate(tournament(1), [game_event(1)], s, CFG, {"owner", "include"})
    assert c.status == "exclude"
    assert c.reasons[0] == "excluded by config"


# --- discover: gathering ----------------------------------------------------------------


def test_gathers_from_every_source_with_the_game_filter(repo: Repository) -> None:
    s = series(
        search_terms=["Weekly", "Wkly"],
        owner_ids=[OWNER, 1],
        league_slug="league/weekly",
        include_slugs=["tournament/weekly-9"],
    )
    data = FakeData(slugs={"tournament/weekly-9": tournament(9)})
    run(s, data, repo)
    lookups = [c for c in data.calls if c[0] != "events"]
    assert lookups == [
        ("search", "Weekly", None, GAME),
        ("search", "Wkly", None, GAME),
        ("search", None, OWNER, GAME),
        ("search", None, 1, GAME),
        ("league", "league/weekly"),
        ("slug", "tournament/weekly-9"),
    ]


def test_duplicates_across_sources_become_one_candidate(repo: Repository) -> None:
    t = tournament(1)
    s = series(owner_ids=[OWNER], league_slug="league/weekly", include_slugs=["weekly-1"])
    data = FakeData(search={"Weekly": [t]}, owners={OWNER: [t]}, league=[t], slugs={"weekly-1": t})
    result = run(s, data, repo)
    assert ids(result.included) == [1]
    assert result.included[0].reasons == [
        "included by config",
        "in league league/weekly",
        f"owner match (id {OWNER})",
        f"has an event for game {GAME}",
    ]
    assert data.calls.count(("events", 1)) == 1


def test_include_slugs_are_limited_to_the_period(repo: Repository) -> None:
    late = tournament(1, start_at=datetime(2027, 1, 5, tzinfo=UTC))
    s = series(include_slugs=["weekly-1"])
    result = run(s, FakeData(slugs={"weekly-1": late}), repo)
    assert (result.included, result.excluded, result.needs_review) == ([], [], [])


def test_unknown_include_slug_is_a_config_error(repo: Repository) -> None:
    with pytest.raises(ConfigError, match="include_slugs.*'weekly-404'"):
        run(series(include_slugs=["weekly-404"]), FakeData(), repo)


def test_results_are_sorted_by_start(repo: Repository) -> None:
    s = series(owner_ids=[OWNER], name_regex=r"^Weekly")
    late, early = tournament(20), tournament(3)
    excluded = tournament(5, owner_id=1, name="x")
    data = FakeData(search={"Weekly": [excluded]}, owners={OWNER: [late, early]})
    result = run(s, data, repo)
    assert ids(result.included) == [3, 20]
    assert ids(result.excluded) == [5]


def test_excluded_by_config_goes_to_excluded(repo: Repository) -> None:
    s = series(owner_ids=[OWNER], name_regex=r"^Weekly", exclude_slugs=["weekly-1"])
    result = run(s, FakeData(owners={OWNER: [tournament(1), tournament(2)]}), repo)
    assert ids(result.included) == [2]
    assert ids(result.excluded) == [1]
    assert result.excluded[0].reasons[0] == "excluded by config"


def test_each_decision_is_logged_with_its_reasons(repo: Repository, logs: list[str]) -> None:
    s = series(owner_ids=[OWNER], exclude_slugs=["weekly-1"])
    run(s, FakeData(owners={OWNER: [tournament(1)]}), repo)
    assert logs == [
        "DEBUG weekly tournament/weekly-1: exclude (confidence 55; excluded by config; "
        f"owner match (id {OWNER}); has an event for game {GAME})"
    ]


# --- discover: uncertain candidates and saved decisions --------------------------------

# Owner match + game present = 55: uncertain with the default thresholds.
UNCERTAIN_SERIES = series(owner_ids=[OWNER])


def uncertain_data(*tids: int) -> FakeData:
    return FakeData(owners={OWNER: [tournament(t) for t in tids]})


def test_accept_and_reject_are_saved_and_skip_is_not(repo: Repository) -> None:
    prompter = ScriptedPrompter(candidates=["accept", "reject", "skip"])
    result = run(UNCERTAIN_SERIES, uncertain_data(1, 2, 3), repo, prompter)

    assert ids(result.included) == [1]
    assert result.included[0].reasons[0] == "accepted by user"
    assert ids(result.excluded) == [2]
    assert result.excluded[0].reasons[0] == "rejected by user"
    assert ids(result.needs_review) == [3]
    assert result.needs_review[0].status == "uncertain"
    assert repo.get_decisions("weekly") == {1: "accept", 2: "reject"}


def test_prompts_in_start_order_with_the_uncertain_candidate(repo: Repository) -> None:
    prompter = ScriptedPrompter(candidates=["skip", "skip"])
    run(UNCERTAIN_SERIES, uncertain_data(7, 2), repo, prompter)
    prompted = [args[0] for _, args in prompter.calls]
    assert [c.tournament.id for c in prompted] == [2, 7]
    assert all(c.status == "uncertain" and c.confidence == 55 for c in prompted)


def test_no_prompter_sends_uncertain_to_review_without_saving(repo: Repository) -> None:
    result = run(UNCERTAIN_SERIES, uncertain_data(1, 2), repo, prompter=None)
    assert ids(result.needs_review) == [1, 2]
    assert (result.included, result.excluded) == ([], [])
    assert repo.get_decisions("weekly") == {}


def test_saved_decisions_short_circuit_the_prompt(repo: Repository) -> None:
    repo.save_decision("weekly", 1, "accept")
    repo.save_decision("weekly", 2, "reject")
    prompter = ScriptedPrompter()  # any prompt would fail the test
    result = run(UNCERTAIN_SERIES, uncertain_data(1, 2), repo, prompter)
    assert prompter.calls == []
    assert ids(result.included) == [1]
    assert result.included[0].reasons[0] == "accepted earlier (saved decision)"
    assert ids(result.excluded) == [2]
    assert result.excluded[0].reasons[0] == "rejected earlier (saved decision)"


def test_saved_decision_beats_the_score(repo: Repository) -> None:
    repo.save_decision("weekly", 1, "reject")
    s = series(owner_ids=[OWNER], name_regex=r"^Weekly")  # 90: auto-include
    result = run(s, uncertain_data(1), repo)
    assert ids(result.excluded) == [1]


def test_config_slugs_beat_saved_decisions(repo: Repository) -> None:
    repo.save_decision("weekly", 1, "reject")
    repo.save_decision("weekly", 2, "accept")
    s = series(owner_ids=[OWNER], include_slugs=["weekly-1"], exclude_slugs=["weekly-2"])
    data = FakeData(
        owners={OWNER: [tournament(1), tournament(2)]}, slugs={"weekly-1": tournament(1)}
    )
    result = run(s, data, repo)
    assert ids(result.included) == [1]
    assert ids(result.excluded) == [2]


def test_decisions_are_per_series(repo: Repository) -> None:
    repo.save_decision("monthly", 1, "accept")
    result = run(UNCERTAIN_SERIES, uncertain_data(1), repo)
    assert ids(result.needs_review) == [1]


def test_invalid_prompt_answer_fails_loudly(repo: Repository) -> None:
    prompter = ScriptedPrompter(candidates=cast(Any, ["maybe"]))
    with pytest.raises(ValueError, match="accept/reject/skip"):
        run(UNCERTAIN_SERIES, uncertain_data(1), repo, prompter)
