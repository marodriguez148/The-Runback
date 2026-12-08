"""Leaderboard aggregation (SPEC §9.3): every result in the period counts."""

import math
from collections import Counter, defaultdict
from datetime import datetime
from zoneinfo import ZoneInfo

from runback.core.config import DEFAULT_TIMEZONE, ScoringConfig
from runback.core.identity import IdentityResolver
from runback.core.models import EventData, EventResult, LeaderboardRow, Player
from runback.core.scoring.points import (
    base_points,
    full_dq_player_ids,
    multiplier,
    scored_entrants,
)
from runback.core.scoring.tiebreak import rank_rows


def build_leaderboard(
    events: list[EventData],
    cfg: ScoringConfig,
    resolver: IdentityResolver,
    *,
    timezone: str = DEFAULT_TIMEZONE,
) -> list[LeaderboardRow]:
    """Ranked rows for every player with a scoring result, merged by canonical ID.

    Fully DQ'd players get no result at that event and don't count toward its
    entrants. W-L counts sets with a winner that aren't DQs. `EventResult.date` is the
    event's local date in `timezone`. If two aliased IDs both placed at one event,
    only the better placement counts. Points keep full precision.
    """
    zone = ZoneInfo(timezone)
    seen_events: set[int] = set()
    event_time: dict[int, datetime] = {}
    sightings: list[tuple[datetime, Player]] = []
    results: dict[int, dict[int, EventResult]] = defaultdict(dict)
    sets_won: Counter[int] = Counter()
    sets_lost: Counter[int] = Counter()
    set_wins: Counter[tuple[int, int]] = Counter()

    for ed in events:
        event_id = ed.event.id
        if event_id in seen_events:
            raise ValueError(f"event {event_id} is listed twice")
        seen_events.add(event_id)
        when = ed.event.start_at or ed.tournament.start_at
        event_time[event_id] = when
        sightings.extend((when, player) for player in ed.players.values())

        disqualified = full_dq_player_ids(ed)
        scored = [s for s in ed.standings if s.player_id not in disqualified]
        num_entrants = scored_entrants(ed)
        event_multiplier = multiplier(num_entrants, cfg)
        for standing in scored:
            base = base_points(standing.placement, cfg)
            result = EventResult(
                event_id=event_id,
                tournament_slug=ed.tournament.slug,
                tournament_name=ed.tournament.name,
                date=when.astimezone(zone).date(),
                placement=standing.placement,
                num_entrants=num_entrants,
                base_points=base,
                multiplier=event_multiplier,
                points=base * event_multiplier,
            )
            by_event = results[resolver.canonical(standing.player_id)]
            current = by_event.get(event_id)
            if current is None or result.placement < current.placement:
                by_event[event_id] = result

        for s in ed.sets:
            loser_id = s.loser_player_id()
            if s.is_dq or s.winner_player_id is None or loser_id is None:
                continue
            winner = resolver.canonical(s.winner_player_id)
            loser = resolver.canonical(loser_id)
            if winner == loser:
                continue  # two aliases of one player; not a real set record
            sets_won[winner] += 1
            sets_lost[loser] += 1
            set_wins[(winner, loser)] += 1

    rows: list[LeaderboardRow] = []
    for player_id, by_event in results.items():
        player_results = sorted(
            by_event.values(), key=lambda r: (event_time[r.event_id], r.event_id)
        )
        won, lost = sets_won[player_id], sets_lost[player_id]
        rows.append(
            LeaderboardRow(
                rank=0,  # set by rank_rows
                rank_display="",
                player_id=player_id,
                tag=resolver.display_tag(player_id, sightings),
                points=math.fsum(r.points for r in player_results),
                events=len(player_results),
                best_placement=min(r.placement for r in player_results),
                sets_won=won,
                sets_lost=lost,
                win_rate=won / (won + lost) if won + lost else None,
                results=player_results,
            )
        )
    return rank_rows(rows, set_wins, head_to_head=cfg.head_to_head_tiebreak)
