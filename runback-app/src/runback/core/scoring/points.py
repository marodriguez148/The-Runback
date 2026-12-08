"""Per-event scoring (SPEC §9.1, §9.2, §9.4): placement points, entrant-size multiplier, DQs."""

from collections import defaultdict

from runback.core.config import ScoringConfig
from runback.core.models import EventData


def multiplier(num_entrants: int, cfg: ScoringConfig) -> float:
    """`clamp((num_entrants / reference_entrants) ** exponent, min, max)`, unrounded."""
    raw = float((num_entrants / cfg.reference_entrants) ** cfg.exponent)
    return min(max(raw, cfg.min_multiplier), cfg.max_multiplier)


def base_points(placement: int, cfg: ScoringConfig) -> float:
    """Points for a placement before the multiplier.

    A placement in the table gets its own row. One that isn't gets the row of the
    nearest worse placement listed (6 in a table with 5 and 7 → 7's points). A
    placement worse than every row gets `participation_points`.
    """
    if placement < 1:
        raise ValueError(f"placement must be at least 1, got {placement}")
    worse_or_equal = [row for row in cfg.points if row >= placement]
    if not worse_or_equal:
        return cfg.participation_points
    return cfg.points[min(worse_or_equal)]


def full_dq_player_ids(ed: EventData) -> set[int]:
    """Players DQ'd from every set they had in the event (SPEC §9.4).

    A player is DQ'd from a set when the set is a DQ and they didn't win it; a DQ set
    with no winner counts against both players. Players with no sets at all aren't
    DQ'd, and a player who advanced through an opponent's DQ wasn't DQ'd from that set.
    """
    dq_sets: dict[int, int] = defaultdict(int)
    all_sets: dict[int, int] = defaultdict(int)
    for s in ed.sets:
        for player_id in (s.player_a_id, s.player_b_id):
            all_sets[player_id] += 1
            if s.is_dq and s.winner_player_id != player_id:
                dq_sets[player_id] += 1
    return {player_id for player_id, count in dq_sets.items() if count == all_sets[player_id]}


def scored_entrants(ed: EventData) -> int:
    """Entrants that count for the multiplier: distinct placed players minus the fully DQ'd.

    The API's `Event.num_entrants` is ignored so DQ'd no-shows don't inflate the event.
    """
    return len({s.player_id for s in ed.standings} - full_dq_player_ids(ed))
