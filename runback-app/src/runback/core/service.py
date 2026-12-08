"""One call from config to `Leaderboard`; the CLI (and a future GUI) go through here.

`load_event_data` runs discovery, picks each included tournament's event and fetches it;
`run_leaderboard` scores the result and assembles the SPEC §12 `Leaderboard`.
"""

from collections.abc import Callable
from datetime import UTC, datetime

from loguru import logger

from runback.core.config import AppConfig
from runback.core.discovery.events import select_event
from runback.core.discovery.matcher import discover
from runback.core.errors import ConfigError
from runback.core.fetch import DataService
from runback.core.identity import IdentityResolver
from runback.core.models import (
    Candidate,
    DiscoveryResult,
    EventData,
    IncludedTournament,
    Leaderboard,
    Period,
)
from runback.core.progress import ProgressReporter, Prompter
from runback.core.scoring.leaderboard import build_leaderboard
from runback.core.scoring.points import multiplier, scored_entrants
from runback.core.storage.repo import Repository


def _utc_now() -> datetime:
    return datetime.now(UTC)


def load_event_data(
    cfg: AppConfig,
    series: str,
    period: Period,
    data: DataService,
    repo: Repository,
    prompter: Prompter | None,
    progress: ProgressReporter,
) -> tuple[list[EventData], DiscoveryResult]:
    """Discover the series' tournaments, pick each one's event and fetch its data.

    An included tournament with no usable event moves out of `included`: to `excluded`
    when nothing is eligible, to `needs_review` when several are and none was chosen.
    Its event-selection reason goes first in `Candidate.reasons`. The returned event data
    lines up 1:1 with the returned `included`, both in start order.
    """
    series_cfg = cfg.series.get(series)
    if series_cfg is None:
        known = ", ".join(sorted(cfg.series))
        raise ConfigError(f"unknown series {series!r}; configured series: {known}")

    found = discover(series, series_cfg, cfg.discovery, period, data, repo, prompter)
    included: list[Candidate] = []
    excluded = list(found.excluded)
    needs_review = list(found.needs_review)
    event_data: list[EventData] = []

    for candidate in found.included:
        t = candidate.tournament
        selection = select_event(series, t, data.get_events(t.id), series_cfg, repo, prompter)
        if selection.event is None:
            reason = selection.reason or selection.status
            moved = candidate.model_copy(
                update={
                    "status": "exclude" if selection.status == "skipped" else "uncertain",
                    "reasons": [reason, *candidate.reasons],
                }
            )
            target = excluded if selection.status == "skipped" else needs_review
            target.append(moved)
            progress.message(f"{t.slug}: {reason}")
            continue
        logger.debug("{} {}: scoring event {}", series, t.slug, selection.event.slug)
        event_data.append(data.get_event_data(t, selection.event))
        included.append(candidate)

    # Keep each list in start order, as `discover` returns them.
    def by_start(c: Candidate) -> tuple[datetime, int]:
        return c.tournament.start_at, c.tournament.id

    result = DiscoveryResult(
        included=included,
        excluded=sorted(excluded, key=by_start),
        needs_review=sorted(needs_review, key=by_start),
    )
    return event_data, result


def run_leaderboard(
    cfg: AppConfig,
    series: str,
    period: Period,
    data: DataService,
    repo: Repository,
    prompter: Prompter | None,
    progress: ProgressReporter,
    *,
    clock: Callable[[], datetime] = _utc_now,
) -> Leaderboard:
    """Build the series leaderboard for `period` (`clock` sets `generated_at`)."""
    # Built first so an alias conflict fails before anything is fetched.
    resolver = IdentityResolver(cfg.aliases)
    event_data, found = load_event_data(cfg, series, period, data, repo, prompter, progress)
    rows = build_leaderboard(event_data, cfg.scoring, resolver, timezone=cfg.timezone)

    tournaments = []
    for candidate, ed in zip(found.included, event_data, strict=True):
        entrants = scored_entrants(ed)
        tournaments.append(
            IncludedTournament(
                id=ed.tournament.id,
                slug=ed.tournament.slug,
                name=ed.tournament.name,
                start_at=ed.tournament.start_at,
                event_id=ed.event.id,
                num_entrants=entrants,
                multiplier=multiplier(entrants, cfg.scoring),
                confidence=candidate.confidence,
                reasons=candidate.reasons,
            )
        )

    return Leaderboard(
        generated_at=clock(),
        series=series,
        period=period,
        scoring_config=cfg.scoring.model_dump(mode="json"),
        tournaments=tournaments,
        excluded=[_listed(c) for c in found.excluded],
        needs_review=[_listed(c) for c in found.needs_review],
        standings=rows,
    )


def _listed(c: Candidate) -> dict[str, str]:
    """An excluded / needs-review entry: its slug and every reason, strongest first."""
    reasons = "; ".join(c.reasons) or "no signals"
    return {"slug": c.tournament.slug, "reason": f"{reasons} (confidence {c.confidence})"}
