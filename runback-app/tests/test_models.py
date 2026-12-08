import json
from datetime import UTC, date, datetime, timedelta, timezone

import pytest
from pydantic import ValidationError

from runback.core.models import (
    Candidate,
    DiscoveryResult,
    EventResult,
    IncludedTournament,
    Leaderboard,
    LeaderboardRow,
    Period,
)
from tests.factories import (
    make_event,
    make_event_data,
    make_player,
    make_set,
    make_standing,
    make_tournament,
)

NAIVE = datetime(2026, 1, 10, 18, 0)


# --- timestamps -------------------------------------------------------------------------


@pytest.mark.parametrize(
    "build",
    [
        lambda: make_tournament(start_at=NAIVE),
        lambda: make_tournament(end_at=NAIVE),
        lambda: make_event(start_at=NAIVE),
        lambda: make_set(completed_at=NAIVE),
    ],
)
def test_naive_datetime_rejected(build: object) -> None:
    with pytest.raises(ValidationError, match="timezone"):
        build()  # type: ignore[operator]


def test_aware_datetime_normalised_to_utc() -> None:
    est = timezone(timedelta(hours=-5))
    t = make_tournament(start_at=datetime(2026, 1, 10, 18, 0, tzinfo=est))
    assert t.start_at == datetime(2026, 1, 10, 23, 0, tzinfo=UTC)
    assert t.start_at.tzinfo == UTC


def test_optional_datetimes_accept_none() -> None:
    assert make_event(start_at=None).start_at is None
    assert make_set(completed_at=None).completed_at is None


def test_models_are_frozen() -> None:
    t = make_tournament()
    with pytest.raises(ValidationError):
        t.name = "changed"  # type: ignore[misc]


# --- trivial methods --------------------------------------------------------------------


def test_is_guest() -> None:
    assert make_player(user_slug=None).is_guest
    assert not make_player(user_slug="user/abc").is_guest


def test_loser_player_id() -> None:
    assert make_set(player_a_id=1, player_b_id=2, winner_player_id=1).loser_player_id() == 2
    assert make_set(player_a_id=1, player_b_id=2, winner_player_id=2).loser_player_id() == 1


def test_loser_player_id_none_without_winner() -> None:
    assert make_set(winner_player_id=None).loser_player_id() is None


def test_loser_player_id_rejects_winner_not_in_set() -> None:
    with pytest.raises(ValueError, match="neither"):
        make_set(player_a_id=1, player_b_id=2, winner_player_id=3).loser_player_id()


def test_candidate_status_is_restricted() -> None:
    with pytest.raises(ValidationError):
        Candidate(tournament=make_tournament(), confidence=50, reasons=[], status="maybe")


# --- factories --------------------------------------------------------------------------


def test_factories_defaults_are_consistent() -> None:
    data = make_event_data()
    assert data.event.tournament_id == data.tournament.id
    assert data.event.num_entrants == 4
    assert [s.placement for s in data.standings] == [1, 2, 3, 4]
    assert {s.player_id for s in data.standings} == set(data.players)
    assert all(s.event_id == data.event.id for s in data.standings)
    assert data.sets == []


def test_make_event_data_derives_players_from_standings() -> None:
    standings = [make_standing(player_id=7, placement=1), make_standing(player_id=8, placement=2)]
    data = make_event_data(standings=standings)
    assert set(data.players) == {7, 8}
    assert data.event.num_entrants == 2


def test_factory_overrides_apply() -> None:
    p = make_player(id=55)
    assert (p.id, p.tag, p.user_slug) == (55, "Player55", "user/55")
    s = make_set(player_a_id=5)
    assert s.winner_player_id == 5
    assert make_standing(player_id=9).entrant_id == 1009


# --- Leaderboard JSON (SPEC §12) --------------------------------------------------------


def _leaderboard() -> Leaderboard:
    return Leaderboard(
        generated_at=datetime(2026, 7, 1, 12, 0, tzinfo=UTC),
        series="weekly-smash",
        period=Period(start=date(2026, 1, 1), end=date(2026, 6, 30), timezone="America/New_York"),
        scoring_config={"points": {"1": 100.0}, "min_events": 1},
        tournaments=[
            IncludedTournament(
                id=1,
                slug="tournament/weekly-1",
                name="Weekly #1",
                start_at=datetime(2026, 1, 10, 23, 0, tzinfo=UTC),
                event_id=10,
                num_entrants=16,
                multiplier=1.0,
                confidence=85,
                reasons=["owner match"],
            )
        ],
        excluded=[{"slug": "tournament/other", "reason": "wrong game"}],
        needs_review=[],
        standings=[
            LeaderboardRow(
                rank=1,
                rank_display="1",
                player_id=101,
                tag="Alpha",
                points=100.0,
                events=1,
                best_placement=1,
                sets_won=3,
                sets_lost=0,
                win_rate=1.0,
                results=[
                    EventResult(
                        event_id=10,
                        tournament_slug="tournament/weekly-1",
                        tournament_name="Weekly #1",
                        date=date(2026, 1, 10),
                        placement=1,
                        num_entrants=16,
                        base_points=100,
                        multiplier=1.0,
                        points=100.0,
                    )
                ],
            )
        ],
    )


def test_leaderboard_json_shape() -> None:
    data = json.loads(_leaderboard().model_dump_json())
    assert list(data) == [
        "schema_version",
        "generated_at",
        "series",
        "period",
        "scoring_config",
        "tournaments",
        "excluded",
        "needs_review",
        "standings",
    ]
    assert data["schema_version"] == 1
    assert data["generated_at"] == "2026-07-01T12:00:00Z"
    assert data["period"] == {
        "from": "2026-01-01",
        "to": "2026-06-30",
        "timezone": "America/New_York",
    }
    assert data["tournaments"][0]["start_at"] == "2026-01-10T23:00:00Z"
    assert data["standings"][0]["results"][0]["date"] == "2026-01-10"
    row_keys = {"rank", "rank_display", "player_id", "tag", "points", "events", "best_placement",
                "sets_won", "sets_lost", "win_rate", "results"}  # fmt: skip
    assert set(data["standings"][0]) == row_keys
    result_keys = {"event_id", "placement", "base_points", "multiplier", "points"}
    assert result_keys <= set(data["standings"][0]["results"][0])


def test_leaderboard_json_round_trip() -> None:
    board = _leaderboard()
    assert Leaderboard.model_validate_json(board.model_dump_json()) == board


def test_leaderboard_accepts_period_model() -> None:
    board = _leaderboard()
    assert board.period.start == date(2026, 1, 1)


def test_event_data_and_discovery_round_trip() -> None:
    data = make_event_data(sets=[make_set()])
    assert type(data).model_validate_json(data.model_dump_json()) == data
    cand = Candidate(tournament=make_tournament(), confidence=90, reasons=["x"], status="include")
    result = DiscoveryResult(included=[cand], excluded=[], needs_review=[])
    assert DiscoveryResult.model_validate_json(result.model_dump_json()) == result
