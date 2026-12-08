"""Pick the one singles event for the series' game in each tournament (SPEC §6).

Eligible = the series' game, singles, passes `event_name_include`/`event_name_exclude`
(`re.search`, case-insensitive) and COMPLETED. When several are eligible, a saved choice
wins, otherwise the `Prompter` picks (and the pick is saved); with no prompter
(`--no-input`) or no pick, the tournament goes to "needs review".
"""

import re
from typing import Literal, Self

from loguru import logger
from pydantic import BaseModel, ConfigDict, model_validator

from runback.core.config import SeriesConfig
from runback.core.fetch import COMPLETED
from runback.core.models import Event, Tournament
from runback.core.progress import Prompter
from runback.core.storage.repo import Repository

# Skip reasons, from the first filter that leaves nothing.
NO_GAME_EVENT = "no event for game"
NO_SINGLES_EVENT = "no singles event for game"
NO_NAME_MATCH = "no singles event for game passes the event name filters"
NO_COMPLETED_EVENT = "no completed singles event for game"
# Needs-review reasons.
MULTIPLE_EVENTS = "multiple eligible events"
MULTIPLE_EVENTS_SKIPPED = "multiple eligible events, none chosen"


class EventSelection(BaseModel):
    """What `select_event` decided for one tournament.

    - "selected": `event` is the event to score.
    - "skipped": nothing is eligible; `reason` says which filter left nothing.
    - "needs_review": several are eligible and none was chosen (`--no-input`, or the
      user skipped); the caller reports the tournament.
    """

    model_config = ConfigDict(frozen=True)

    status: Literal["selected", "skipped", "needs_review"]
    event: Event | None = None
    reason: str | None = None

    @model_validator(mode="after")
    def _event_iff_selected(self) -> Self:
        if (self.status == "selected") != (self.event is not None):
            raise ValueError("event must be set exactly when status is 'selected'")
        return self


def eligible_events(events: list[Event], series: SeriesConfig) -> list[Event]:
    """The events that could be the series' event, in the given order."""
    return [e for e in _passes_name_filters(_singles_for_game(events, series), series) if _done(e)]


def select_event(
    series_name: str,
    t: Tournament,
    events: list[Event],
    series: SeriesConfig,
    repo: Repository,
    prompter: Prompter | None,
) -> EventSelection:
    """Choose the tournament's event for the series (see the module docstring).

    A saved choice that is no longer eligible is ignored and the user is asked again. A
    prompter answer that isn't one of the eligible events raises `ValueError`.
    """
    eligible = eligible_events(events, series)
    if not eligible:
        reason = _skip_reason(events, series)
        logger.debug("{} {}: skipped ({})", series_name, t.slug, reason)
        return EventSelection(status="skipped", reason=reason)
    if len(eligible) == 1:
        return _selected(series_name, t, eligible[0], "only eligible event")

    by_id = {e.id: e for e in eligible}
    saved = repo.get_event_choices(series_name).get(t.id)
    if saved in by_id:
        return _selected(series_name, t, by_id[saved], "saved choice")
    if saved is not None:
        logger.debug("{} {}: saved event {} is no longer eligible", series_name, t.slug, saved)

    if prompter is None:
        logger.debug("{} {}: needs review ({})", series_name, t.slug, MULTIPLE_EVENTS)
        return EventSelection(status="needs_review", reason=MULTIPLE_EVENTS)
    chosen = prompter.choose_event(t, eligible)
    if chosen is None:
        logger.debug("{} {}: needs review ({})", series_name, t.slug, MULTIPLE_EVENTS_SKIPPED)
        return EventSelection(status="needs_review", reason=MULTIPLE_EVENTS_SKIPPED)
    if chosen.id not in by_id:
        raise ValueError(
            f"choose_event must return one of the eligible events "
            f"{sorted(by_id)}, got event {chosen.id}"
        )
    repo.save_event_choice(series_name, t.id, chosen.id)
    return _selected(series_name, t, by_id[chosen.id], "chosen by user")


def _singles_for_game(events: list[Event], series: SeriesConfig) -> list[Event]:
    return [e for e in events if e.videogame_id == series.videogame_id and e.is_singles]


def _passes_name_filters(events: list[Event], series: SeriesConfig) -> list[Event]:
    include, exclude = series.event_name_include, series.event_name_exclude
    return [
        e
        for e in events
        if (include is None or re.search(include, e.name, re.IGNORECASE))
        and (exclude is None or not re.search(exclude, e.name, re.IGNORECASE))
    ]


def _done(event: Event) -> bool:
    return event.state == COMPLETED


def _skip_reason(events: list[Event], series: SeriesConfig) -> str:
    """Why nothing is eligible: the first filter that leaves no events.

    Unfinished events are named with their state, so the report shows what's pending
    (SPEC §6: skip in-progress/unstarted events and report them).
    """
    if not any(e.videogame_id == series.videogame_id for e in events):
        return NO_GAME_EVENT
    singles = _singles_for_game(events, series)
    if not singles:
        return NO_SINGLES_EVENT
    named = _passes_name_filters(singles, series)
    if not named:
        return NO_NAME_MATCH
    pending = ", ".join(f"{e.name} ({e.state})" for e in named)
    return f"{NO_COMPLETED_EVENT} (not completed: {pending})"


def _selected(series_name: str, t: Tournament, event: Event, how: str) -> EventSelection:
    logger.debug("{} {}: event {} {!r} ({})", series_name, t.slug, event.id, event.name, how)
    return EventSelection(status="selected", event=event)
