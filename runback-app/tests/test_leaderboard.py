"""build_leaderboard: aggregation, DQs, aliases, W-L, and a hand-calculated example."""

from datetime import UTC, date, datetime

import pytest

from runback.core.config import ScoringConfig
from runback.core.identity import IdentityResolver
from runback.core.models import EventData, LeaderboardRow, Player, SetResult
from runback.core.scoring.leaderboard import build_leaderboard
from tests.factories import (
    make_event,
    make_event_data,
    make_player,
    make_set,
    make_standing,
    make_tournament,
)

NO_ALIASES = IdentityResolver({})
DEFAULTS = ScoringConfig()


def event(
    n: int,
    placements: dict[Player, int],
    sets: list[SetResult] | None = None,
    *,
    start: datetime | None = None,
) -> EventData:
    """Event `n` (ID n*10, tournament n) with the given players and placements."""
    start = start or datetime(2026, 1, 3 + 7 * n, 23, tzinfo=UTC)
    tournament = make_tournament(
        id=n, slug=f"tournament/weekly-{n}", name=f"Weekly #{n}", start_at=start
    )
    ev = make_event(id=n * 10, tournament_id=n, start_at=start, num_entrants=len(placements))
    standings = [
        make_standing(event_id=ev.id, player_id=p.id, placement=place)
        for p, place in placements.items()
    ]
    return make_event_data(
        tournament=tournament,
        event=ev,
        players=list(placements),
        standings=standings,
        sets=[s.model_copy(update={"event_id": ev.id}) for s in sets or []],
    )


def won(set_id: int, winner: Player, loser: Player, *, dq: bool = False) -> SetResult:
    return make_set(
        id=set_id,
        player_a_id=winner.id,
        player_b_id=loser.id,
        winner_player_id=winner.id,
        is_dq=dq,
        display_score="DQ" if dq else None,
    )


def by_id(rows: list[LeaderboardRow]) -> dict[int, LeaderboardRow]:
    return {r.player_id: r for r in rows}


A, B, C, D = (
    make_player(id=101 + i, tag=t) for i, t in enumerate(["Alpha", "Bravo", "Cee", "Dee"])
)


def test_no_events() -> None:
    assert build_leaderboard([], DEFAULTS, NO_ALIASES) == []


def test_single_event_results() -> None:
    rows = build_leaderboard([event(1, {A: 1, B: 2, C: 3, D: 4})], DEFAULTS, NO_ALIASES)
    assert [(r.rank_display, r.tag, r.points) for r in rows] == [
        ("1", "Alpha", 50.0),  # 4 entrants → 0.5
        ("2", "Bravo", 40.0),
        ("3", "Cee", 32.5),
        ("4", "Dee", 27.5),
    ]
    result = rows[0].results[0]
    assert result.model_dump() == {
        "event_id": 10,
        "tournament_slug": "tournament/weekly-1",
        "tournament_name": "Weekly #1",
        "date": date(2026, 1, 10),
        "placement": 1,
        "num_entrants": 4,
        "base_points": 100,
        "multiplier": 0.5,
        "points": 50.0,
    }
    assert (rows[0].events, rows[0].best_placement) == (1, 1)
    assert (rows[0].sets_won, rows[0].sets_lost, rows[0].win_rate) == (0, 0, None)


def test_points_keep_full_precision() -> None:
    players = [make_player(id=200 + i) for i in range(20)]
    rows = build_leaderboard(
        [event(1, {p: i + 1 for i, p in enumerate(players)})], DEFAULTS, NO_ALIASES
    )
    assert rows[0].points == 100 * (20 / 16) ** 0.5  # 111.80339887498948..., not 111.8


def test_result_date_is_local_to_timezone() -> None:
    late = datetime(2026, 1, 11, 2, 30, tzinfo=UTC)  # 21:30 on Jan 10 in New York
    ed = event(1, {A: 1, B: 2}, start=late)
    ny = build_leaderboard([ed], DEFAULTS, NO_ALIASES)
    utc = build_leaderboard([ed], DEFAULTS, NO_ALIASES, timezone="UTC")
    assert ny[0].results[0].date == date(2026, 1, 10)
    assert utc[0].results[0].date == date(2026, 1, 11)


def test_event_start_falls_back_to_tournament_start() -> None:
    ed = event(1, {A: 1})
    ed = ed.model_copy(update={"event": ed.event.model_copy(update={"start_at": None})})
    rows = build_leaderboard([ed], DEFAULTS, NO_ALIASES)
    assert rows[0].results[0].date == date(2026, 1, 10)


def test_results_sorted_by_event_time() -> None:
    events = [event(3, {A: 1}), event(1, {A: 2}), event(2, {A: 3})]
    rows = build_leaderboard(events, DEFAULTS, NO_ALIASES)
    assert [r.event_id for r in rows[0].results] == [10, 20, 30]


def test_same_event_twice_is_an_error() -> None:
    ed = event(1, {A: 1})
    with pytest.raises(ValueError, match="event 10 is listed twice"):
        build_leaderboard([ed, ed], DEFAULTS, NO_ALIASES)


# --- W-L and DQs -------------------------------------------------------------


def test_win_loss_counts_completed_non_dq_sets() -> None:
    no_winner = make_set(id=4, player_a_id=A.id, player_b_id=C.id, winner_player_id=None)
    sets = [won(1, A, B), won(2, A, C), won(3, C, A), no_winner, won(5, D, B, dq=True)]
    rows = by_id(
        build_leaderboard([event(1, {A: 1, B: 2, C: 3, D: 4}, sets)], DEFAULTS, NO_ALIASES)
    )
    assert (rows[A.id].sets_won, rows[A.id].sets_lost) == (2, 1)
    assert rows[A.id].win_rate == pytest.approx(2 / 3)
    assert (rows[B.id].sets_won, rows[B.id].sets_lost) == (0, 1)  # DQ loss not counted
    assert (rows[C.id].sets_won, rows[C.id].sets_lost) == (1, 1)
    assert (rows[D.id].sets_won, rows[D.id].sets_lost) == (0, 0)  # DQ win not counted


def test_fully_dqd_player_gets_nothing_and_shrinks_entrants() -> None:
    players = [make_player(id=200 + i) for i in range(17)]
    dropped = players[-1]
    placements = {p: i + 1 for i, p in enumerate(players)}
    sets = [won(1, players[0], dropped, dq=True)]
    rows = by_id(build_leaderboard([event(1, placements, sets)], DEFAULTS, NO_ALIASES))
    assert dropped.id not in rows
    assert len(rows) == 16
    first = rows[players[0].id]
    assert first.results[0].num_entrants == 16
    assert first.results[0].multiplier == 1.0
    assert first.points == 100
    assert (first.sets_won, first.sets_lost) == (0, 0)


def test_fully_dqd_at_one_event_keeps_other_results() -> None:
    e1 = event(1, {A: 1, B: 2, C: 3, D: 4})
    e2 = event(2, {A: 1, B: 2, C: 3, D: 4}, [won(1, A, D, dq=True)])
    rows = by_id(build_leaderboard([e1, e2], DEFAULTS, NO_ALIASES))
    assert rows[D.id].events == 1
    assert [r.event_id for r in rows[D.id].results] == [10]
    # e2 has 3 entrants left: sqrt(3/16) ≈ 0.433 → clamped to 0.5.
    assert rows[A.id].results[1].num_entrants == 3


def test_partly_dqd_player_still_scores() -> None:
    sets = [won(1, C, A), won(2, B, A, dq=True)]
    rows = by_id(build_leaderboard([event(1, {A: 3, B: 1, C: 2}, sets)], DEFAULTS, NO_ALIASES))
    assert rows[A.id].events == 1
    assert rows[A.id].results[0].num_entrants == 3


# --- aliases -----------------------------------------------------------------


def test_aliases_merge_results_tags_and_sets() -> None:
    old = make_player(id=900, tag="OldTag", user_slug=None)
    resolver = IdentityResolver({A.id: [old.id]})
    e1 = event(1, {old: 1, B: 2}, [won(1, old, B)])
    e2 = event(2, {A: 2, B: 1}, [won(2, B, A)])
    rows = by_id(build_leaderboard([e1, e2], DEFAULTS, resolver))
    assert old.id not in rows
    merged = rows[A.id]
    assert merged.tag == "Alpha"  # latest tag
    assert merged.events == 2
    assert merged.points == 50 + 40
    assert merged.best_placement == 1
    assert (merged.sets_won, merged.sets_lost) == (1, 1)


def test_latest_tag_wins_even_from_alias() -> None:
    renamed = make_player(id=900, tag="NewTag")
    resolver = IdentityResolver({A.id: [renamed.id]})
    rows = build_leaderboard([event(1, {A: 1}), event(2, {renamed: 1})], DEFAULTS, resolver)
    assert (rows[0].player_id, rows[0].tag) == (A.id, "NewTag")


def test_two_aliases_at_one_event_count_once() -> None:
    alt = make_player(id=900, tag="Alt")
    resolver = IdentityResolver({A.id: [alt.id]})
    sets = [won(1, A, alt)]  # a set between aliases isn't a real record
    rows = by_id(build_leaderboard([event(1, {A: 2, alt: 1, B: 3}, sets)], DEFAULTS, resolver))
    merged = rows[A.id]
    assert merged.events == 1
    assert merged.results[0].placement == 1
    assert merged.results[0].num_entrants == 3
    assert (merged.sets_won, merged.sets_lost) == (0, 0)


def test_head_to_head_uses_canonical_ids() -> None:
    alt = make_player(id=900, tag="Alt")
    resolver = IdentityResolver({A.id: [alt.id]})
    # A and B tie on points (3 × 100 × 0.5 each), win rate and sets won (2-2 each).
    # A (twice as their alias) beat B twice; B beat A once, so A ranks first.
    e1 = event(1, {B: 1, alt: 2}, [won(1, alt, B)])
    e2 = event(2, {A: 1, B: 2, alt: 3}, [won(2, B, A), won(3, alt, B)])
    e3 = event(3, {B: 1, A: 2, C: 3}, [won(4, C, A), won(5, B, C)])
    cfg = ScoringConfig(points={1: 100, 2: 100, 3: 0}, participation_points=0)
    rows = build_leaderboard([e1, e2, e3], cfg, resolver)
    assert [(r.rank_display, r.player_id) for r in rows] == [
        ("1", A.id),
        ("2", B.id),
        ("3", C.id),
    ]
    assert [(r.points, r.sets_won, r.sets_lost) for r in rows[:2]] == [(150, 2, 2), (150, 2, 2)]

    no_h2h = cfg.model_copy(update={"head_to_head_tiebreak": False})
    shared = build_leaderboard([e1, e2, e3], no_h2h, resolver)
    assert [r.rank_display for r in shared[:2]] == ["T-1", "T-1"]


# --- worked example ------------------------------------------------------------


def test_worked_example() -> None:
    """3 events × 6 players, totals worked out by hand.

    Config: reference 4, exponent 1 → multiplier = entrants / 4 (clamped 0.5-2.0),
    default points table. Foxtrot plays event 3 under alias ID 107 with tag "Foxy".

    Event 1 (6 entrants, ×1.5):
        Alpha 1 → 150, Bravo 2 → 120, Charlie 3 → 97.5, Delta 4 → 82.5,
        Echo 5 → 67.5, Foxtrot 5 → 67.5
    Event 2 (5 standings, Foxtrot fully DQ'd → 4 entrants, ×1.0):
        Bravo 1 → 100, Alpha 2 → 80, Delta 3 → 65, Charlie 4 → 55, Foxtrot → nothing
    Event 3 (5 entrants, ×1.25):
        Charlie 1 → 125, Delta 2 → 100, Bravo 3 → 81.25, Echo 5 → 56.25, Foxy 5 → 56.25

    Totals: Bravo 301.25, Charlie 277.5, Delta 247.5, Alpha 230,
            Foxtrot 123.75 (W-L 1-1), Echo 123.75 (W-L 1-2) → win rate puts Foxtrot 5th.
    Sets: e1 Alpha>Bravo, Echo>Foxtrot; e2 Bravo>Alpha, Delta>Foxtrot by DQ,
          Delta>Charlie; e3 Charlie>Delta, Foxy>Echo, Bravo>Echo.
    """
    alpha, bravo, charlie, delta, echo, foxtrot = (
        make_player(id=101 + i, tag=tag)
        for i, tag in enumerate(["Alpha", "Bravo", "Charlie", "Delta", "Echo", "Foxtrot"])
    )
    foxy = make_player(id=107, tag="Foxy")
    resolver = IdentityResolver({106: [107]})
    cfg = ScoringConfig(reference_entrants=4, exponent=1.0)

    events = [
        event(
            1,
            {alpha: 1, bravo: 2, charlie: 3, delta: 4, echo: 5, foxtrot: 5},
            [won(1, alpha, bravo), won(2, echo, foxtrot)],
        ),
        event(
            2,
            {bravo: 1, alpha: 2, delta: 3, charlie: 4, foxtrot: 5},
            [won(3, bravo, alpha), won(4, delta, foxtrot, dq=True), won(5, delta, charlie)],
        ),
        event(
            3,
            {charlie: 1, delta: 2, bravo: 3, echo: 5, foxy: 5},
            [won(6, charlie, delta), won(7, foxy, echo), won(8, bravo, echo)],
        ),
    ]
    rows = build_leaderboard(events, cfg, resolver)

    summary = [
        (r.rank_display, r.player_id, r.tag, r.points, r.events, r.best_placement,
         r.sets_won, r.sets_lost)
        for r in rows
    ]  # fmt: skip
    assert summary == [
        ("1", 102, "Bravo", 301.25, 3, 1, 2, 1),
        ("2", 103, "Charlie", 277.5, 3, 1, 1, 1),
        ("3", 104, "Delta", 247.5, 3, 2, 1, 1),
        ("4", 101, "Alpha", 230.0, 2, 1, 1, 1),
        ("5", 106, "Foxy", 123.75, 2, 5, 1, 1),
        ("6", 105, "Echo", 123.75, 2, 5, 1, 2),
    ]
    foxtrot_row = rows[4]
    assert [(r.event_id, r.num_entrants, r.multiplier, r.points) for r in foxtrot_row.results] == [
        (10, 6, 1.5, 67.5),
        (30, 5, 1.25, 56.25),
    ]
    assert by_id(rows)[101].results[1].num_entrants == 4  # event 2 after Foxtrot's DQ


def test_standing_rows_are_independent_of_event_order() -> None:
    e1 = event(1, {A: 1, B: 2, C: 3})
    e2 = event(2, {C: 1, B: 2, A: 3})
    forward = build_leaderboard([e1, e2], DEFAULTS, NO_ALIASES)
    backward = build_leaderboard([e2, e1], DEFAULTS, NO_ALIASES)
    assert forward == backward
