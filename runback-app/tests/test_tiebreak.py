"""Ranking: each tiebreaker on its own, head-to-head rules, shared ranks."""

from runback.core.models import LeaderboardRow
from runback.core.scoring.tiebreak import SetWins, rank_rows


def row(
    player_id: int,
    points: float,
    *,
    won: int = 0,
    lost: int = 0,
    best: int = 1,
    tag: str | None = None,
) -> LeaderboardRow:
    return LeaderboardRow(
        rank=0,
        rank_display="",
        player_id=player_id,
        tag=tag or f"P{player_id}",
        points=points,
        events=1,
        best_placement=best,
        sets_won=won,
        sets_lost=lost,
        win_rate=won / (won + lost) if won + lost else None,
        results=[],
    )


def ranking(
    rows: list[LeaderboardRow], set_wins: SetWins | None = None, *, h2h: bool = True
) -> list[tuple[str, int]]:
    """`(rank_display, player_id)` in output order."""
    ranked = rank_rows(rows, set_wins or {}, head_to_head=h2h)
    return [(r.rank_display, r.player_id) for r in ranked]


def test_empty() -> None:
    assert rank_rows([], {}, head_to_head=True) == []


def test_points_decide_first() -> None:
    rows = [row(1, 50, won=9), row(2, 80), row(3, 65, won=5, lost=5)]
    assert ranking(rows) == [("1", 2), ("2", 3), ("3", 1)]


def test_rank_fields_are_set() -> None:
    ranked = rank_rows([row(1, 10)], {}, head_to_head=True)
    assert (ranked[0].rank, ranked[0].rank_display) == (1, "1")


def test_win_rate_breaks_points_tie() -> None:
    rows = [row(1, 100, won=1, lost=3), row(2, 100, won=3, lost=1)]
    assert ranking(rows) == [("1", 2), ("2", 1)]


def test_no_sets_counts_as_zero_win_rate() -> None:
    rows = [row(1, 100), row(2, 100, won=1, lost=4), row(3, 100, won=0, lost=2, best=9)]
    # 2 has a better win rate than both; 1 (no sets) and 3 (0%) tie on win rate and
    # sets won, so best placement decides.
    assert ranking(rows, h2h=False) == [("1", 2), ("2", 1), ("3", 3)]


def test_sets_won_breaks_win_rate_tie() -> None:
    rows = [row(1, 100, won=1, lost=1), row(2, 100, won=2, lost=2)]
    assert ranking(rows) == [("1", 2), ("2", 1)]


def test_head_to_head_breaks_two_way_tie() -> None:
    rows = [row(1, 100, won=2, lost=2, best=1), row(2, 100, won=2, lost=2, best=3)]
    # 2 has the worse best placement but won their sets against 1.
    assert ranking(rows, {(2, 1): 2, (1, 2): 1}) == [("1", 2), ("2", 1)]


def test_head_to_head_off_falls_through_to_best_placement() -> None:
    rows = [row(1, 100, won=2, lost=2, best=1), row(2, 100, won=2, lost=2, best=3)]
    assert ranking(rows, {(2, 1): 2}, h2h=False) == [("1", 1), ("2", 2)]


def test_even_head_to_head_falls_through_to_best_placement() -> None:
    rows = [row(1, 100, won=2, lost=2, best=3), row(2, 100, won=2, lost=2, best=1)]
    assert ranking(rows, {(1, 2): 1, (2, 1): 1}) == [("1", 2), ("2", 1)]


def test_best_placement_breaks_tie() -> None:
    rows = [row(1, 100, best=5), row(2, 100, best=2)]
    assert ranking(rows) == [("1", 2), ("2", 1)]


def test_three_way_tie_skips_head_to_head() -> None:
    rows = [
        row(1, 100, won=2, lost=2, best=1),
        row(2, 100, won=2, lost=2, best=2),
        row(3, 100, won=2, lost=2, best=3),
    ]
    # 3 beat both others head-to-head, which must be ignored in a three-way tie.
    set_wins = {(3, 1): 2, (3, 2): 2}
    assert ranking(rows, set_wins) == [("1", 1), ("2", 2), ("3", 3)]


def test_three_way_tie_left_as_pair_does_not_reapply_head_to_head() -> None:
    rows = [
        row(1, 100, best=1),
        row(2, 100, best=3, tag="Bravo"),
        row(3, 100, best=3, tag="Alpha"),
    ]
    # After best placement 2 and 3 are still tied; 2's head-to-head win doesn't count.
    assert ranking(rows, {(2, 3): 1}) == [("1", 1), ("T-2", 3), ("T-2", 2)]


def test_shared_rank_and_next_rank() -> None:
    rows = [
        row(1, 200),
        row(2, 100, tag="charlie"),
        row(3, 100, tag="Alpha"),
        row(4, 100, tag="bravo"),
        row(5, 50),
    ]
    ranked = rank_rows(rows, {}, head_to_head=True)
    assert [(r.rank, r.rank_display, r.tag) for r in ranked] == [
        (1, "1", "P1"),
        (2, "T-2", "Alpha"),  # tied players are listed by tag, case-insensitively
        (2, "T-2", "bravo"),
        (2, "T-2", "charlie"),
        (5, "5", "P5"),
    ]


def test_two_way_tie_with_no_head_to_head_shares_rank() -> None:
    rows = [row(1, 100, tag="Zed"), row(2, 100, tag="Amy")]
    assert ranking(rows) == [("T-1", 2), ("T-1", 1)]


def test_float_noise_still_ties() -> None:
    rows = [row(1, 0.1 + 0.2, tag="B"), row(2, 0.3, tag="A")]
    assert ranking(rows) == [("T-1", 2), ("T-1", 1)]


def test_input_order_does_not_matter() -> None:
    rows = [row(1, 100, tag="B"), row(2, 100, tag="A"), row(3, 300), row(4, 100, best=2)]
    assert ranking(rows) == ranking(list(reversed(rows)))
