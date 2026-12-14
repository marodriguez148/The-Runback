"""Typer entry point. A thin layer over `runback.core` (SPEC §11)."""

from datetime import date, datetime
from enum import StrEnum
from pathlib import Path
from typing import Annotated

import typer
from rich.table import Table
from rich.text import Text

from runback.cli.context import PeriodArgs, State, open_repo, open_session
from runback.cli.errors import RunbackGroup, UsageError, exit_on_error
from runback.cli.log import setup_logging
from runback.cli.render import (
    DEFAULT_PERIOD_NOTE,
    print_discovery,
    print_duplicates,
    print_leaderboard,
    print_player,
)
from runback.core.config import DEFAULT_CONFIG_DIR, config_name, config_path, write_template
from runback.core.discovery import matcher
from runback.core.export.csv_export import to_csv, to_detail_csv
from runback.core.export.json_export import to_json
from runback.core.identity import IdentityResolver, find_duplicates, find_players
from runback.core.models import Leaderboard, Player
from runback.core.progress import Prompter
from runback.core.scoring.leaderboard import build_leaderboard
from runback.core.service import load_event_data, run_leaderboard

app = typer.Typer(cls=RunbackGroup, no_args_is_help=True, add_completion=False)
players_app = typer.Typer(no_args_is_help=True, help="Player identity tools.")
decisions_app = typer.Typer(no_args_is_help=True, help="Saved discovery and event choices.")
cache_app = typer.Typer(no_args_is_help=True, help="The local start.gg data cache.")
app.add_typer(players_app, name="players")
app.add_typer(decisions_app, name="decisions")
app.add_typer(cache_app, name="cache")


class OutputFormat(StrEnum):
    table = "table"
    csv = "csv"
    json = "json"


# --- shared options -------------------------------------------------------------------

SeriesArg = Annotated[str, typer.Argument(help="Config name, like up-the-block-sf6.")]
FromOpt = Annotated[
    datetime | None,
    typer.Option("--from", formats=["%Y-%m-%d"], help="First day, inclusive (YYYY-MM-DD)."),
]
ToOpt = Annotated[
    datetime | None,
    typer.Option("--to", formats=["%Y-%m-%d"], help="Last day, inclusive (YYYY-MM-DD)."),
]
SeasonOpt = Annotated[str | None, typer.Option(help="A season defined in the config.")]
NoInputOpt = Annotated[
    bool,
    typer.Option("--no-input", help="Never prompt; uncertain matches go to needs review."),
]


def _period_args(from_: datetime | None, to: datetime | None, season: str | None) -> PeriodArgs:
    def day(value: datetime | None) -> date | None:
        return None if value is None else value.date()

    return PeriodArgs(from_=day(from_), to=day(to), season=season)


def _state(ctx: typer.Context) -> State:
    state = ctx.obj
    assert isinstance(state, State), "the app callback sets ctx.obj"
    return state


@app.callback()
def main(
    ctx: typer.Context,
    config: Annotated[
        Path | None,
        typer.Option(help="Use this config file instead of looking SERIES up in --config-dir."),
    ] = None,
    config_dir: Annotated[
        Path, typer.Option(help="Folder with the <series>-<game>.toml configs.")
    ] = DEFAULT_CONFIG_DIR,
    cache_dir: Annotated[
        Path | None, typer.Option(help="Cache folder (default: the user cache dir).")
    ] = None,
    verbose: Annotated[
        bool,
        typer.Option("--verbose", "-v", help="Log details to stderr; show tracebacks on errors."),
    ] = False,
    quiet: Annotated[
        bool, typer.Option("--quiet", "-q", help="No progress bars or status messages.")
    ] = False,
) -> None:
    """Points leaderboard for a start.gg tournament series."""
    setup_logging(verbose)
    ctx.obj = State(
        config_path=config,
        config_dir=config_dir,
        cache_dir=cache_dir,
        verbose=verbose,
        quiet=quiet,
    )


@app.command()
def init(
    ctx: typer.Context,
    series: Annotated[str, typer.Argument(help="Series slug, like up-the-block.")],
    game: Annotated[str, typer.Argument(help="Short game code of your choice, like sf6.")],
    videogame_id: Annotated[
        int | None, typer.Option(min=1, help="The game's start.gg videogame ID.")
    ] = None,
    display_name: Annotated[
        str | None, typer.Option(help="Title for output (default: from SERIES and GAME).")
    ] = None,
    force: Annotated[bool, typer.Option(help="Overwrite an existing file.")] = False,
) -> None:
    """Write a commented config for one series and game: <config-dir>/SERIES-GAME.toml."""
    state = _state(ctx)
    with exit_on_error(state.err, verbose=state.verbose):
        name = config_name(series, game)
        path = config_path(state.config_dir, name)
        if path.exists() and not force:
            raise UsageError(f"{path} already exists; pass --force to overwrite it")
        if display_name is None:
            words = [word.capitalize() for word in series.split("-")]
            display_name = " ".join([*words, game.upper()])
        try:
            write_template(path, name, display_name=display_name, videogame_id=videogame_id)
        except OSError as exc:
            raise UsageError(f"cannot write {path}: {exc}") from exc
    typer.echo(f"Wrote {path}. Edit it, then: runback discover {name}")


# --- discover / leaderboard -------------------------------------------------------------


@app.command()
def discover(
    ctx: typer.Context,
    series: SeriesArg,
    from_: FromOpt = None,
    to: ToOpt = None,
    season: SeasonOpt = None,
    no_input: NoInputOpt = False,
) -> None:
    """Show candidate tournaments with confidence and reasons; prompt on uncertain ones."""
    state = _state(ctx)
    with (
        exit_on_error(state.err, verbose=state.verbose),
        open_session(state, series, _period_args(from_, to, season), no_input=no_input) as s,
    ):
        found = matcher.discover(
            series, s.series_cfg, s.cfg.discovery, s.period, s.data, s.repo, s.prompter
        )
        print_discovery(
            state.out,
            found,
            s.series_cfg.display_name,
            s.period,
            default_period=s.default_period,
        )


@app.command()
def leaderboard(
    ctx: typer.Context,
    series: SeriesArg,
    from_: FromOpt = None,
    to: ToOpt = None,
    season: SeasonOpt = None,
    output_format: Annotated[
        OutputFormat, typer.Option("--format", help="table prints to the console.")
    ] = OutputFormat.table,
    output: Annotated[
        Path | None, typer.Option(help="File for csv/json output (default: stdout).")
    ] = None,
    top: Annotated[
        int | None, typer.Option(min=1, help="Only players ranked N or better (ties kept).")
    ] = None,
    detail: Annotated[
        bool, typer.Option(help="With csv: also write <name>_detail.csv, one row per event.")
    ] = False,
    no_input: NoInputOpt = False,
    refresh: Annotated[bool, typer.Option(help="Ignore cached data and refetch.")] = False,
) -> None:
    """Build the series leaderboard (the main command)."""
    state = _state(ctx)
    with exit_on_error(state.err, verbose=state.verbose):
        # Checked before anything is fetched.
        if detail and (output_format is not OutputFormat.csv or output is None):
            raise UsageError("--detail needs --format csv and --output PATH")
        if output is not None and output_format is OutputFormat.table:
            raise UsageError("--output needs --format csv or json")
        if output is not None and not output.parent.is_dir():
            raise UsageError(f"folder {output.parent} doesn't exist")

        period_args = _period_args(from_, to, season)
        with open_session(state, series, period_args, no_input=no_input, refresh=refresh) as s:
            lb = run_leaderboard(s.cfg, series, s.period, s.data, s.repo, s.prompter, s.progress)
            display_name = s.series_cfg.display_name
        if top is not None:
            lb = _top(lb, top)

        if output_format is OutputFormat.table:
            print_leaderboard(state.out, lb, display_name, default_period=period_args.is_default)
            return
        if period_args.is_default:
            state.note(DEFAULT_PERIOD_NOTE)
        text = to_json(lb) if output_format is OutputFormat.json else to_csv(lb)
        if output is None:
            typer.echo(text, nl=False)
            return
        _write(output, text)
        state.note(f"Wrote {output}")
        if detail:
            detail_path = output.with_name(f"{output.stem}_detail.csv")
            _write(detail_path, to_detail_csv(lb))
            state.note(f"Wrote {detail_path}")


def _top(lb: Leaderboard, top: int) -> Leaderboard:
    """Players ranked `top` or better; everyone tied at the cut stays in."""
    return lb.model_copy(update={"standings": [r for r in lb.standings if r.rank <= top]})


def _write(path: Path, text: str) -> None:
    try:
        # newline="" keeps the exporters' "\n" line endings on Windows too.
        path.write_text(text, encoding="utf-8", newline="")
    except OSError as exc:
        raise UsageError(f"cannot write {path}: {exc}") from exc


# --- players ---------------------------------------------------------------------------


@app.command()
def player(
    ctx: typer.Context,
    series: SeriesArg,
    tag_or_id: Annotated[str, typer.Argument(help="A player's tag or start.gg player ID.")],
    from_: FromOpt = None,
    to: ToOpt = None,
    season: SeasonOpt = None,
    no_input: NoInputOpt = False,
) -> None:
    """One player's events, placements, multipliers, points and W-L."""
    state = _state(ctx)
    with (
        exit_on_error(state.err, verbose=state.verbose),
        open_session(state, series, _period_args(from_, to, season), no_input=no_input) as s,
    ):
        # Built first so an alias conflict fails before anything is fetched.
        resolver = IdentityResolver(s.cfg.aliases)
        event_data, _ = load_event_data(
            s.cfg, series, s.period, s.data, s.repo, s.prompter, s.progress
        )
        rows = build_leaderboard(event_data, s.cfg.scoring, resolver, timezone=s.cfg.timezone)
        # Newest event first, so a player's latest tag is the one matched and shown.
        players = [p for ed in reversed(event_data) for p in ed.players.values()]
        chosen = _pick_player(tag_or_id, players, resolver, s.prompter)
        if chosen is None:
            state.note("No player chosen.")
            return
        canonical = resolver.canonical(chosen.id)
        row = next((r for r in rows if r.player_id == canonical), None)
        if row is None:
            state.out.print(
                Text(f"{chosen.tag} (ID {chosen.id}) has no scored results in this period.")
            )
            return
        print_player(
            state.out, row, s.series_cfg.display_name, s.period, default_period=s.default_period
        )


def _pick_player(
    query: str, players: list[Player], resolver: IdentityResolver, prompter: Prompter | None
) -> Player | None:
    """The one player `query` means; asks when several (after merging aliases) match."""
    matches: dict[int, Player] = {}
    for p in find_players(query, players):
        matches.setdefault(resolver.canonical(p.id), p)
    if not matches:
        raise UsageError(f"no player matches {query!r} in this period")
    if len(matches) == 1:
        return next(iter(matches.values()))
    if prompter is None:
        listed = ", ".join(f"{p.tag} ({p.id})" for p in matches.values())
        raise UsageError(f"{query!r} matches several players: {listed}; use a player ID")
    return prompter.choose_player(query, list(matches.values()))


@players_app.command("dupes")
def players_dupes(
    ctx: typer.Context,
    series: SeriesArg,
    from_: FromOpt = None,
    to: ToOpt = None,
    season: SeasonOpt = None,
    no_input: NoInputOpt = False,
) -> None:
    """List players whose tags match but whose IDs differ (possible duplicates)."""
    state = _state(ctx)
    with (
        exit_on_error(state.err, verbose=state.verbose),
        open_session(state, series, _period_args(from_, to, season), no_input=no_input) as s,
    ):
        resolver = IdentityResolver(s.cfg.aliases)
        event_data, _ = load_event_data(
            s.cfg, series, s.period, s.data, s.repo, s.prompter, s.progress
        )
        players = [p for ed in reversed(event_data) for p in ed.players.values()]
        print_duplicates(state.out, find_duplicates(players, resolver=resolver))


# --- decisions / cache ------------------------------------------------------------------


@decisions_app.command("list")
def decisions_list(ctx: typer.Context, series: SeriesArg) -> None:
    """Show the series' saved accept/reject decisions and event choices."""
    state = _state(ctx)
    with exit_on_error(state.err, verbose=state.verbose):
        if not state.db_path.exists():
            state.out.print(Text(f"No saved decisions for {series}."))
            return
        with open_repo(state.db_path) as repo:
            decisions = repo.get_decisions(series)
            choices = repo.get_event_choices(series)
            if not decisions and not choices:
                state.out.print(Text(f"No saved decisions for {series}."))
                return
            table = Table(header_style="bold")
            table.add_column("Tournament ID", justify="right")
            table.add_column("Tournament")
            table.add_column("Saved")
            for tid in sorted(decisions.keys() | choices.keys()):
                t = repo.get_tournament(tid)
                saved = []
                if tid in decisions:
                    saved.append(decisions[tid])
                if tid in choices:
                    saved.append(f"event {choices[tid]}")
                table.add_row(str(tid), Text(t.slug if t else "(not cached)"), ", ".join(saved))
            state.out.print(table)


@decisions_app.command("clear")
def decisions_clear(ctx: typer.Context, series: SeriesArg) -> None:
    """Forget the series' saved decisions and event choices."""
    state = _state(ctx)
    with exit_on_error(state.err, verbose=state.verbose):
        if not state.db_path.exists():
            state.out.print(Text(f"No saved decisions for {series}."))
            return
        with open_repo(state.db_path) as repo:
            decisions = len(repo.get_decisions(series))
            choices = len(repo.get_event_choices(series))
            repo.clear_decisions(series)
        state.out.print(
            Text(f"Cleared {decisions} decision(s) and {choices} event choice(s) for {series}.")
        )


@cache_app.command("info")
def cache_info(ctx: typer.Context) -> None:
    """Show where the cache is, its size and row counts."""
    state = _state(ctx)
    with exit_on_error(state.err, verbose=state.verbose):
        if not state.db_path.exists():
            state.out.print(Text(f"No cache yet at {state.db_path}"))
            return
        with open_repo(state.db_path) as repo:
            info = repo.info()
        state.out.print(Text(f"Cache: {info['path']}"))
        state.out.print(Text(f"Size: {info['size_bytes'] / 1024:.1f} KiB"))
        table = Table(header_style="bold")
        table.add_column("Table")
        table.add_column("Rows", justify="right")
        for name, count in info["counts"].items():
            table.add_row(name, str(count))
        state.out.print(table)


@cache_app.command("clear")
def cache_clear(ctx: typer.Context) -> None:
    """Delete cached start.gg data (saved decisions are kept)."""
    state = _state(ctx)
    with exit_on_error(state.err, verbose=state.verbose):
        if not state.db_path.exists():
            state.out.print(Text(f"No cache at {state.db_path}; nothing to clear."))
            return
        with open_repo(state.db_path) as repo:
            repo.clear()
        state.out.print(
            Text(
                f"Cleared cached data in {state.db_path}. Saved decisions are kept; "
                "`runback decisions clear SERIES` resets those."
            )
        )
