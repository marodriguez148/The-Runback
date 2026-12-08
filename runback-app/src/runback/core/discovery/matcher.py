"""Find a series' tournaments in a period and decide which belong to it (SPEC §5).

Precedence, strongest first: exclude slug > include slug > saved decision > score.
Config slugs and saved decisions set the status directly; otherwise the clamped score is
compared with the thresholds, and uncertain candidates go to the `Prompter` (or to
"needs review" when there is none, i.e. `--no-input`).
"""

from collections.abc import Iterable
from typing import Literal

from loguru import logger

from runback.core.config import DiscoveryConfig, SeriesConfig
from runback.core.discovery import signals
from runback.core.errors import ConfigError
from runback.core.fetch import DataService
from runback.core.models import Candidate, DiscoveryResult, Event, Period, Tournament
from runback.core.progress import Prompter
from runback.core.storage.repo import Repository

Status = Literal["include", "uncertain", "exclude"]

_TOURNAMENT_PREFIX = "tournament/"


def score_candidate(
    t: Tournament,
    events: list[Event],
    series: SeriesConfig,
    weights: DiscoveryConfig,
    sources: set[str],
) -> Candidate:
    """Score one tournament against the series. Saved decisions aren't applied here."""
    w = weights.weights
    identity = [
        signals.league_signal(sources, series, w),
        signals.owner_signal(t, series, w),
        signals.name_regex_signal(t, series, w),
    ]
    has_identity = any(reason is not None for _, reason in identity)
    found = [
        *identity,
        signals.keyword_signal(sources, has_identity, w),
        signals.location_signal(t, series, w),
        signals.online_signal(t, series, w),
        signals.game_signal(events, series, w),
    ]
    confidence = max(0, min(100, sum(points for points, _ in found)))
    reasons = [reason for _, reason in found if reason is not None]

    override = _config_override(t, series)
    if override is not None:
        status, reason = override
        reasons.insert(0, reason)
    else:
        status = _status_for(confidence, weights)
    return Candidate(tournament=t, confidence=confidence, reasons=reasons, status=status)


def discover(
    series_name: str,
    series: SeriesConfig,
    cfg: DiscoveryConfig,
    period: Period,
    data: DataService,
    repo: Repository,
    prompter: Prompter | None,
) -> DiscoveryResult:
    """Gather, score and classify the series' tournaments in `period`.

    With a `prompter`, each uncertain candidate is confirmed in start order; accept/reject
    answers are saved for the series and skips go to `needs_review`. Without one
    (`--no-input`), every uncertain candidate goes to `needs_review`. Each list is sorted
    by start time.
    """
    tournaments, sources = _gather(series, period, data)
    decisions = repo.get_decisions(series_name)

    buckets: dict[Status, list[Candidate]] = {"include": [], "uncertain": [], "exclude": []}
    for t in _by_start(tournaments.values()):
        candidate = score_candidate(t, data.get_events(t.id), series, cfg, sources[t.id])
        if _config_override(t, series) is None and t.id in decisions:
            candidate = _decided(candidate, decisions[t.id], "earlier (saved decision)")
        elif candidate.status == "uncertain" and prompter is not None:
            answer = prompter.confirm_candidate(candidate)
            if answer == "accept" or answer == "reject":
                repo.save_decision(series_name, t.id, answer)
                candidate = _decided(candidate, answer, "by user")
            elif answer != "skip":
                raise ValueError(
                    f"confirm_candidate must return accept/reject/skip, got {answer!r}"
                )
        logger.debug(
            "{} {}: {} (confidence {}; {})",
            series_name,
            t.slug,
            candidate.status,
            candidate.confidence,
            "; ".join(candidate.reasons) or "no signals",
        )
        buckets[candidate.status].append(candidate)

    return DiscoveryResult(
        included=buckets["include"],
        excluded=buckets["exclude"],
        needs_review=buckets["uncertain"],
    )


def _gather(
    series: SeriesConfig, period: Period, data: DataService
) -> tuple[dict[int, Tournament], dict[int, set[str]]]:
    """Every candidate in the period, by ID, and how each one was found (SPEC §5.2)."""
    tournaments: dict[int, Tournament] = {}
    sources: dict[int, set[str]] = {}

    def add(found: Iterable[Tournament], source: str) -> None:
        for t in found:
            tournaments[t.id] = t
            sources.setdefault(t.id, set()).add(source)

    game = series.videogame_id
    for term in series.search_terms:
        add(
            data.search_tournaments(name=term, videogame_id=game, period=period),
            signals.SOURCE_SEARCH,
        )
    for owner_id in series.owner_ids:
        add(
            data.search_tournaments(owner_id=owner_id, videogame_id=game, period=period),
            signals.SOURCE_OWNER,
        )
    if series.league_slug:
        add(data.league_tournaments(series.league_slug, period), signals.SOURCE_LEAGUE)
    for slug in series.include_slugs:
        t = data.tournament_by_slug(slug)
        if t is None:
            raise ConfigError(
                f"include_slugs: start.gg has no tournament {slug!r}; fix or remove it"
            )
        # Includes are still limited to the period (SPEC §5.1).
        if period.contains(t.start_at):
            add([t], signals.SOURCE_INCLUDE)
    return tournaments, sources


def _config_override(t: Tournament, series: SeriesConfig) -> tuple[Status, str] | None:
    """Exclude/include slugs, exclude first; None when neither lists the tournament."""
    slug = _slug_key(t.slug)
    if slug in {_slug_key(s) for s in series.exclude_slugs}:
        return "exclude", "excluded by config"
    if slug in {_slug_key(s) for s in series.include_slugs}:
        return "include", "included by config"
    return None


def _slug_key(slug: str) -> str:
    """Compare slugs with or without the `tournament/` prefix, ignoring case."""
    key = slug.strip().lower()
    return key.removeprefix(_TOURNAMENT_PREFIX)


def _status_for(confidence: int, cfg: DiscoveryConfig) -> Status:
    if confidence >= cfg.auto_include_threshold:
        return "include"
    if confidence >= cfg.uncertain_threshold:
        return "uncertain"
    return "exclude"


def _decided(candidate: Candidate, decision: str, how: str) -> Candidate:
    """The candidate with an accept/reject decision applied and explained first."""
    if decision == "accept":
        status: Status = "include"
        reason = f"accepted {how}"
    elif decision == "reject":
        status = "exclude"
        reason = f"rejected {how}"
    else:
        raise ValueError(f"unknown discovery decision {decision!r}")
    return candidate.model_copy(update={"status": status, "reasons": [reason, *candidate.reasons]})


def _by_start(tournaments: Iterable[Tournament]) -> list[Tournament]:
    return sorted(tournaments, key=lambda t: (t.start_at, t.id))
