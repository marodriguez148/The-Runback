"""Ranking and tiebreakers (SPEC §9.5).

In order: total points, set win rate, sets won, head-to-head (only for a two-way
tie, if enabled), best placement. Players still tied share the rank (`T-k`) and are
listed by tag so the output is stable.
"""

from collections.abc import Mapping
from itertools import groupby

from runback.core.identity import normalize_tag
from runback.core.models import LeaderboardRow

# Totals are sums of floats, so two players with equal results can differ in the last
# bits. Comparing at this many decimals treats those as ties without rounding the
# stored totals.
POINTS_PRECISION = 9

SetWins = Mapping[tuple[int, int], int]
"""`(winner_id, loser_id) -> sets won`, by canonical player ID (DQs excluded)."""


def primary_key(row: LeaderboardRow) -> tuple[float, float, int]:
    """Tiebreakers 1-3 as an ascending sort key (better players first).
    A player with no sets counts as a 0% win rate.
    """
    return (-round(row.points, POINTS_PRECISION), -(row.win_rate or 0.0), -row.sets_won)


def rank_rows(
    rows: list[LeaderboardRow], set_wins: SetWins, *, head_to_head: bool
) -> list[LeaderboardRow]:
    """`rows` ordered best first, with `rank` and `rank_display` filled in.

    Tied players share rank `k` (shown as `T-k`) and the next rank is `k` plus the
    size of the tie.
    """
    ranked: list[LeaderboardRow] = []
    for _, group in groupby(sorted(rows, key=primary_key), key=primary_key):
        for tied in _break_ties(list(group), set_wins, head_to_head=head_to_head):
            rank = len(ranked) + 1
            display = f"T-{rank}" if len(tied) > 1 else str(rank)
            ranked.extend(
                row.model_copy(update={"rank": rank, "rank_display": display})
                for row in sorted(tied, key=_tag_key)
            )
    return ranked


def _break_ties(
    group: list[LeaderboardRow], set_wins: SetWins, *, head_to_head: bool
) -> list[list[LeaderboardRow]]:
    """Tiebreakers 4-5 for players tied on 1-3: the group split into ordered
    sub-groups, each one still tied.
    """
    if head_to_head and len(group) == 2:
        first, second = group
        first_wins = set_wins.get((first.player_id, second.player_id), 0)
        second_wins = set_wins.get((second.player_id, first.player_id), 0)
        if first_wins > second_wins:
            return [[first], [second]]
        if second_wins > first_wins:
            return [[second], [first]]

    def best(row: LeaderboardRow) -> int:
        return row.best_placement

    return [list(tied) for _, tied in groupby(sorted(group, key=best), key=best)]


def _tag_key(row: LeaderboardRow) -> tuple[str, str, int]:
    return (normalize_tag(row.tag), row.tag, row.player_id)
