"""Per-event scoring: multiplier, placement points, fully DQ'd players."""

import pytest

from runback.core.config import ScoringConfig
from runback.core.models import SetResult
from runback.core.scoring.points import base_points, full_dq_player_ids, multiplier
from tests.factories import make_event_data, make_set

DEFAULTS = ScoringConfig()

# --- multiplier --------------------------------------------------------------


@pytest.mark.parametrize(
    ("num_entrants", "expected"),
    [
        (4, 0.5),
        (9, 0.75),
        (16, 1.0),
        (25, 1.25),
        (36, 1.5),
        (64, 2.0),
        (200, 2.0),  # sqrt(12.5) ≈ 3.54, clamped to max
        (1, 0.5),  # 0.25, clamped to min
        (0, 0.5),
    ],
)
def test_multiplier_defaults(num_entrants: int, expected: float) -> None:
    assert multiplier(num_entrants, DEFAULTS) == pytest.approx(expected)


def test_multiplier_is_unrounded() -> None:
    assert multiplier(20, DEFAULTS) == pytest.approx((20 / 16) ** 0.5, abs=1e-15)


@pytest.mark.parametrize(
    ("num_entrants", "expected"),
    [(4, 0.8), (16, 1.0), (36, 1.2)],
)
def test_multiplier_custom_clamps(num_entrants: int, expected: float) -> None:
    cfg = ScoringConfig(min_multiplier=0.8, max_multiplier=1.2)
    assert multiplier(num_entrants, cfg) == pytest.approx(expected)


def test_multiplier_custom_reference_and_exponent() -> None:
    cfg = ScoringConfig(reference_entrants=8, exponent=1.0, max_multiplier=3.0)
    assert multiplier(12, cfg) == pytest.approx(1.5)
    assert multiplier(32, cfg) == pytest.approx(3.0)


def test_multiplier_exponent_zero_is_flat() -> None:
    cfg = ScoringConfig(exponent=0.0)
    assert multiplier(4, cfg) == 1.0
    assert multiplier(500, cfg) == 1.0


# --- base_points -------------------------------------------------------------


@pytest.mark.parametrize(
    ("placement", "expected"),
    [(1, 100), (2, 80), (3, 65), (4, 55), (5, 45), (7, 35), (9, 25), (13, 18), (17, 12), (25, 8)],
)
def test_base_points_table_rows(placement: int, expected: float) -> None:
    assert base_points(placement, DEFAULTS) == expected


@pytest.mark.parametrize(
    ("placement", "expected"),
    [
        (6, 35),  # between 5 and 7 → 7's points
        (8, 25),
        (10, 18),
        (12, 18),
        (14, 12),
        (16, 12),
        (18, 8),
        (24, 8),
    ],
)
def test_base_points_gap_uses_next_worse_row(placement: int, expected: float) -> None:
    assert base_points(placement, DEFAULTS) == expected


@pytest.mark.parametrize("placement", [26, 33, 49, 1000])
def test_base_points_past_last_row_is_participation(placement: int) -> None:
    assert base_points(placement, DEFAULTS) == 5


def test_participation_zero_turns_it_off() -> None:
    cfg = ScoringConfig(participation_points=0)
    assert base_points(33, cfg) == 0
    assert base_points(25, cfg) == 8


def test_base_points_custom_table() -> None:
    cfg = ScoringConfig(points={3: 50, 8: 10}, participation_points=1)
    assert base_points(1, cfg) == 50  # no row for 1 → nearest worse row (3)
    assert base_points(3, cfg) == 50
    assert base_points(4, cfg) == 10
    assert base_points(9, cfg) == 1


def test_base_points_rejects_placement_below_one() -> None:
    with pytest.raises(ValueError, match="at least 1"):
        base_points(0, DEFAULTS)


# --- full_dq_player_ids --------------------------------------------------------


def dq_set(set_id: int, a: int, b: int, winner: int | None) -> SetResult:
    return make_set(
        id=set_id, player_a_id=a, player_b_id=b, winner_player_id=winner, is_dq=True,
        display_score="DQ", player_a_score=None, player_b_score=None,
    )  # fmt: skip


def played(set_id: int, winner: int, loser: int) -> SetResult:
    return make_set(id=set_id, player_a_id=winner, player_b_id=loser, winner_player_id=winner)


@pytest.mark.parametrize(
    ("sets", "expected"),
    [
        pytest.param([], set(), id="no sets: nobody DQ'd"),
        pytest.param([dq_set(1, 101, 102, 101)], {102}, id="DQ'd from only set"),
        pytest.param(
            [dq_set(1, 101, 102, 101), dq_set(2, 103, 102, 103)], {102}, id="DQ'd from both sets"
        ),
        pytest.param(
            [played(1, 101, 102), dq_set(2, 103, 102, 103)], set(), id="played one, DQ'd one"
        ),
        pytest.param(
            [dq_set(1, 101, 102, 101), dq_set(2, 101, 103, 103)],
            {102},
            id="won by DQ then DQ'd: not fully DQ'd",
        ),
        pytest.param([dq_set(1, 101, 102, None)], {101, 102}, id="DQ with no winner: both"),
    ],
)
def test_full_dq_player_ids(sets: list[SetResult], expected: set[int]) -> None:
    ed = make_event_data(sets=sets)
    assert full_dq_player_ids(ed) == expected
