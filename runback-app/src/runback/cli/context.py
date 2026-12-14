"""Shared CLI plumbing: global options, and config → period → client → repo → data service."""

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from rich.console import Console
from rich.text import Text

from runback.cli.prompts import TerminalPrompter
from runback.cli.render import RichProgress
from runback.core.api.auth import get_token
from runback.core.api.client import StartGGClient
from runback.core.config import (
    AppConfig,
    SeriesConfig,
    load_config,
    load_named_config,
    resolve_period,
)
from runback.core.fetch import DataService, PageSizes
from runback.core.models import Period
from runback.core.storage.db import default_db_path
from runback.core.storage.repo import Repository

# Starting page sizes for DataService; tests swap in their fixtures' sizes.
PAGE_SIZES = PageSizes()


@dataclass
class State:
    """Global options (set by the app callback) and the two consoles."""

    config_path: Path | None  # --config: an explicit file, used instead of config_dir
    config_dir: Path
    cache_dir: Path | None
    verbose: bool
    quiet: bool
    out: Console = field(default_factory=Console)
    err: Console = field(default_factory=lambda: Console(stderr=True))

    @property
    def db_path(self) -> Path:
        return default_db_path(self.cache_dir)

    def note(self, text: str) -> None:
        """A status line on stderr, unless `--quiet`."""
        if not self.quiet:
            self.err.print(Text(text, style="dim"))


@dataclass(frozen=True)
class PeriodArgs:
    from_: date | None = None
    to: date | None = None
    season: str | None = None

    @property
    def is_default(self) -> bool:
        """No period flags: the year-to-date default applies (SPEC §7 says to say so)."""
        return self.from_ is None and self.to is None and self.season is None


@dataclass
class Session:
    cfg: AppConfig
    series: str
    period: Period
    default_period: bool
    repo: Repository
    data: DataService
    progress: RichProgress
    prompter: TerminalPrompter | None

    @property
    def series_cfg(self) -> SeriesConfig:
        return self.cfg.series[self.series]


def make_client(cfg: AppConfig) -> StartGGClient:
    """A start.gg client using the token from the environment (raises `AuthError`)."""
    return StartGGClient(get_token(), cfg.api.requests_per_minute)


@contextmanager
def open_repo(path: Path) -> Iterator[Repository]:
    path.parent.mkdir(parents=True, exist_ok=True)
    with Repository(path) as repo:
        yield repo


@contextmanager
def open_session(
    state: State,
    series: str,
    period_args: PeriodArgs,
    *,
    no_input: bool,
    refresh: bool = False,
) -> Iterator[Session]:
    """Load the config, resolve the period, then open the client, cache and data service.

    Config, series and period errors come first, then the token, so nothing is opened or
    fetched for a run that can't succeed.
    """
    if state.config_path is not None:
        cfg = load_config(state.config_path)
    else:
        cfg = load_named_config(state.config_dir, series)
    today = datetime.now(ZoneInfo(cfg.timezone)).date()
    period = resolve_period(
        cfg, series, period_args.from_, period_args.to, period_args.season, today
    )
    progress = RichProgress(state.err, quiet=state.quiet)
    prompter = None if no_input else TerminalPrompter(state.err, cfg.timezone)
    with make_client(cfg) as client, open_repo(state.db_path) as repo:
        data = DataService(client, repo, progress, refresh, page_sizes=PAGE_SIZES)
        try:
            yield Session(
                cfg=cfg,
                series=series,
                period=period,
                default_period=period_args.is_default,
                repo=repo,
                data=data,
                progress=progress,
                prompter=prompter,
            )
        finally:
            progress.finish()
