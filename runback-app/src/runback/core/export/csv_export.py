"""CSV exports (SPEC §12): the leaderboard, and a detail sheet with one row per result."""

import csv
import io
from collections.abc import Iterable, Sequence

from runback.core.export.rounding import round_points, round_win_rate
from runback.core.models import Leaderboard

# The console table's columns (§12), plus player_id.
COLUMNS = ("Rank", "Player", "Points", "Events", "Best", "W-L", "Win%", "player_id")
DETAIL_COLUMNS = (
    "rank",
    "player_id",
    "tag",
    "event_id",
    "tournament_slug",
    "tournament_name",
    "date",
    "placement",
    "num_entrants",
    "base_points",
    "multiplier",
    "points",
)


def to_csv(lb: Leaderboard) -> str:
    """One row per player, in rank order. Win% is a percentage; blank with no sets."""
    rows = (
        (
            row.rank_display,
            row.tag,
            _number(row.points),
            row.events,
            row.best_placement,
            f"{row.sets_won}-{row.sets_lost}",
            _percent(row.win_rate),
            row.player_id,
        )
        for row in lb.standings
    )
    return _write(COLUMNS, rows)


def to_detail_csv(lb: Leaderboard) -> str:
    """One row per player per event: players in rank order, their events in date order."""
    rows = (
        (
            row.rank_display,
            row.player_id,
            row.tag,
            result.event_id,
            result.tournament_slug,
            result.tournament_name,
            result.date.isoformat(),
            result.placement,
            result.num_entrants,
            _number(result.base_points),
            _number(result.multiplier),
            _number(result.points),
        )
        for row in lb.standings
        for result in row.results
    )
    return _write(DETAIL_COLUMNS, rows)


def _number(value: float) -> str:
    return f"{round_points(value):.2f}"


def _percent(win_rate: float | None) -> str:
    rounded = round_win_rate(win_rate)
    return "" if rounded is None else f"{rounded * 100:.2f}"


def _write(header: Sequence[str], rows: Iterable[Sequence[object]]) -> str:
    out = io.StringIO()
    # "\n" rather than csv's default "\r\n" so the output is the same on every OS.
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(header)
    writer.writerows(rows)
    return out.getvalue()
