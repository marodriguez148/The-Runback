"""Console output: rich tables for each command and a rich `ProgressReporter` (SPEC §12).

API-supplied text (tags, tournament names, reasons) goes into `Text` objects or table
cells with markup off, so a `[` in a name is shown as-is rather than read as markup.
"""

from datetime import datetime
from zoneinfo import ZoneInfo

from rich.console import Console
from rich.progress import (
    BarColumn,
    MofNCompleteColumn,
    Progress,
    SpinnerColumn,
    TaskID,
    TextColumn,
    TimeElapsedColumn,
)
from rich.table import Table
from rich.text import Text

from runback.core.models import (
    Candidate,
    DiscoveryResult,
    Leaderboard,
    LeaderboardRow,
    Period,
    Player,
)

DEFAULT_PERIOD_NOTE = "No period given: using the year to date (set --from/--to or --season)."

_STATUS_LABELS = {
    "include": ("included", "green"),
    "uncertain": ("needs review", "yellow"),
    "exclude": ("excluded", "dim"),
}


def local_day(ts: datetime, timezone: str) -> str:
    """`ts` as a YYYY-MM-DD date in `timezone`."""
    return ts.astimezone(ZoneInfo(timezone)).date().isoformat()


def period_text(period: Period) -> str:
    return f"{period.start} to {period.end} ({period.timezone})"


def win_rate_text(win_rate: float | None) -> str:
    return "-" if win_rate is None else f"{win_rate * 100:.2f}%"


_ORDINAL_SUFFIXES = {1: "st", 2: "nd", 3: "rd"}


def ordinal(n: int) -> str:
    """1st, 2nd, 3rd, 4th, ...; 11th-13th (and 111th-113th, ...) take "th"."""
    if 10 <= n % 100 <= 20:
        return f"{n}th"
    return f"{n}{_ORDINAL_SUFFIXES.get(n % 10, 'th')}"


def _plural(n: int, word: str) -> str:
    return f"{n} {word}" if n == 1 else f"{n} {word}s"


def _header(console: Console, title: str, lines: list[str], default_period: bool) -> None:
    console.print(Text(title, style="bold"))
    for line in lines:
        console.print(Text(line))
    if default_period:
        console.print(Text(DEFAULT_PERIOD_NOTE, style="dim"))


# --- leaderboard --------------------------------------------------------------------


def print_leaderboard(
    console: Console, lb: Leaderboard, display_name: str, *, default_period: bool
) -> None:
    """Header (series, period, tournament count), the standings table, then the
    excluded / needs-review tournaments when there are any."""
    summary = f"{period_text(lb.period)} · {_plural(len(lb.tournaments), 'tournament')}"
    _header(console, f"{display_name} leaderboard", [summary], default_period)
    console.print()

    if lb.standings:
        table = Table(header_style="bold")
        table.add_column("Rank", justify="right")
        table.add_column("Player")
        for name in ("Points", "Events", "Best", "W-L", "Win%"):
            table.add_column(name, justify="right")
        for row in lb.standings:
            table.add_row(
                row.rank_display,
                Text(row.tag),
                f"{row.points:.2f}",
                str(row.events),
                ordinal(row.best_placement),
                f"{row.sets_won}-{row.sets_lost}",
                win_rate_text(row.win_rate),
            )
        console.print(table)
    else:
        console.print(Text("No results in this period.", style="dim"))

    _listed(console, "Excluded tournaments", lb.excluded)
    _listed(console, "Needs review (not scored)", lb.needs_review)


def _listed(console: Console, title: str, entries: list[dict[str, str]]) -> None:
    if not entries:
        return
    console.print()
    console.print(Text(f"{title} ({len(entries)}):", style="bold"))
    for entry in entries:
        console.print(Text(f"  {entry['slug']}: {entry['reason']}"))


# --- player ---------------------------------------------------------------------------


def print_player(
    console: Console,
    row: LeaderboardRow,
    display_name: str,
    period: Period,
    *,
    default_period: bool,
) -> None:
    """One player's rank, totals and W-L, then a row per event."""
    totals = (
        f"Rank {row.rank_display} · {row.points:.2f} points · "
        f"{_plural(row.events, 'event')} · best {ordinal(row.best_placement)} · "
        f"W-L {row.sets_won}-{row.sets_lost} ({win_rate_text(row.win_rate)})"
    )
    _header(
        console,
        f"{row.tag} (ID {row.player_id}) · {display_name}",
        [period_text(period), totals],
        default_period,
    )
    console.print()

    table = Table(header_style="bold")
    table.add_column("Date")
    table.add_column("Tournament")
    for name in ("Place", "Entrants", "Base", "Mult.", "Points"):
        table.add_column(name, justify="right")
    for result in row.results:
        table.add_row(
            result.date.isoformat(),
            Text(result.tournament_name),
            str(result.placement),
            str(result.num_entrants),
            f"{result.base_points:.2f}",
            f"{result.multiplier:.2f}",
            f"{result.points:.2f}",
        )
    console.print(table)


# --- discovery -------------------------------------------------------------------------


def print_discovery(
    console: Console,
    found: DiscoveryResult,
    display_name: str,
    period: Period,
    *,
    default_period: bool,
) -> None:
    """Every candidate with its status, confidence and reasons: included first, then
    needs review, then excluded."""
    counts = (
        f"{len(found.included)} included · {len(found.needs_review)} needs review · "
        f"{len(found.excluded)} excluded"
    )
    _header(
        console,
        f"{display_name} discovery",
        [period_text(period), counts],
        default_period,
    )
    console.print()

    candidates = [*found.included, *found.needs_review, *found.excluded]
    if not candidates:
        console.print(Text("No tournaments found in this period.", style="dim"))
        return

    table = Table(header_style="bold")
    table.add_column("Status")
    table.add_column("Date")
    table.add_column("Tournament")
    table.add_column("Conf.", justify="right")
    table.add_column("Reasons")
    for c in candidates:
        table.add_row(*_candidate_cells(c, period.timezone))
    console.print(table)


def _candidate_cells(c: Candidate, timezone: str) -> tuple[Text, str, Text, str, Text]:
    label, style = _STATUS_LABELS[c.status]
    tournament = Text(c.tournament.name)
    tournament.append(f"\n{c.tournament.slug}", style="dim")
    return (
        Text(label, style=style),
        local_day(c.tournament.start_at, timezone),
        tournament,
        str(c.confidence),
        Text("\n".join(c.reasons) or "no signals"),
    )


# --- duplicates ------------------------------------------------------------------------


def print_duplicates(console: Console, groups: list[list[Player]]) -> None:
    """Possible duplicate identities, one table section per normalized tag."""
    if not groups:
        console.print(Text("No possible duplicates found.", style="dim"))
        return

    table = Table(header_style="bold")
    table.add_column("Group", justify="right")
    table.add_column("Tag")
    table.add_column("Player ID", justify="right")
    table.add_column("Prefix")
    table.add_column("Account")
    for number, group in enumerate(groups, 1):
        for i, p in enumerate(group):
            table.add_row(
                str(number) if i == 0 else "",
                Text(p.tag),
                str(p.id),
                Text(p.prefix or ""),
                Text(p.user_slug or "guest"),
            )
        if number < len(groups):
            table.add_section()
    console.print(table)

    # Guests sort first in a group, so the last member is the best canonical guess.
    first = groups[0]
    others = ", ".join(str(p.id) for p in first[:-1])
    console.print()
    console.print(
        Text(
            "If these are the same person, merge them under [aliases] in the config, "
            f"e.g. {first[-1].id} = [{others}]",
            style="dim",
        )
    )


# --- progress --------------------------------------------------------------------------


class RichProgress:
    """A `ProgressReporter` drawing one transient bar per fetch on `console`.

    `quiet` silences bars and messages. Bars are only drawn on a terminal; elsewhere
    (pipes, CI logs) only messages are printed.
    """

    def __init__(self, console: Console, *, quiet: bool = False) -> None:
        self._console = console
        self._quiet = quiet
        self._progress: Progress | None = None
        self._task: TaskID | None = None

    def start(self, label: str, total: int | None = None) -> None:
        self.finish()
        if self._quiet:
            return
        self._progress = Progress(
            SpinnerColumn(),
            TextColumn("{task.description}"),
            BarColumn(),
            MofNCompleteColumn(),
            TimeElapsedColumn(),
            console=self._console,
            transient=True,
            disable=not self._console.is_terminal,
        )
        self._progress.start()
        self._task = self._progress.add_task(label, total=total)

    def advance(self, n: int = 1) -> None:
        if self._progress is not None and self._task is not None:
            self._progress.advance(self._task, n)

    def finish(self) -> None:
        if self._progress is not None:
            self._progress.stop()
        self._progress = None
        self._task = None

    def message(self, text: str) -> None:
        if not self._quiet:
            self._console.print(Text(text, style="dim"))
