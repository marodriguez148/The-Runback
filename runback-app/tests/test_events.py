"""Event selection: each eligibility filter, skip reasons, saved/prompted choices, no-input."""

from collections.abc import Iterator
from typing import Any

import pytest
from pydantic import ValidationError

from runback.core.config import SeriesConfig
from runback.core.discovery.events import (
    MULTIPLE_EVENTS,
    MULTIPLE_EVENTS_SKIPPED,
    NO_COMPLETED_EVENT,
    NO_GAME_EVENT,
    NO_NAME_MATCH,
    NO_SINGLES_EVENT,
    EventSelection,
    eligible_events,
    select_event,
)
from runback.core.models import Event
from runback.core.storage.db import MEMORY
from runback.core.storage.repo import Repository
from tests.factories import make_event, make_tournament
from tests.helpers import ScriptedPrompter

GAME = 1386
OTHER_GAME = 1
SERIES = "weekly"
T = make_tournament()


def series(**overrides: Any) -> SeriesConfig:
    fields: dict[str, Any] = {
        "display_name": "Weekly",
        "videogame_id": GAME,
        "search_terms": ["Weekly"],
    }
    return SeriesConfig(**(fields | overrides))


def event(eid: int, name: str = "Ultimate Singles", **overrides: Any) -> Event:
    return make_event(id=eid, name=name, slug=f"tournament/weekly-1/event/e{eid}", **overrides)


@pytest.fixture
def repo() -> Iterator[Repository]:
    with Repository(MEMORY) as r:
        yield r


def ids(events: list[Event]) -> list[int]:
    return [e.id for e in events]


# --- eligible_events ------------------------------------------------------------------


def test_keeps_only_the_series_game() -> None:
    events = [event(1), event(2, videogame_id=OTHER_GAME)]
    assert ids(eligible_events(events, series())) == [1]


def test_keeps_only_singles() -> None:
    events = [event(1), event(2, "Ultimate Doubles", is_singles=False)]
    assert ids(eligible_events(events, series())) == [1]


@pytest.mark.parametrize("state", ["ACTIVE", "CREATED", "QUEUED", "INVALID"])
def test_skips_unfinished_events(state: str) -> None:
    events = [event(1, state=state), event(2, "Singles Bracket")]
    assert ids(eligible_events(events, series())) == [2]


def test_exclude_regex_is_case_insensitive_search() -> None:
    events = [event(1), event(2, "Ultimate REDEMPTION Bracket"), event(3, "Amateur Singles")]
    s = series(event_name_exclude="Redemption|Amateur")
    assert ids(eligible_events(events, s)) == [1]


def test_include_regex_is_case_insensitive_search() -> None:
    events = [event(1, "Main SINGLES"), event(2, "Side bracket"), event(3, "Pro Singles")]
    assert ids(eligible_events(events, series(event_name_include="singles"))) == [1, 3]


def test_include_and_exclude_combine() -> None:
    events = [event(1), event(2, "Amateur Singles"), event(3, "Ladder")]
    s = series(event_name_include="Singles", event_name_exclude="^Amateur")
    assert ids(eligible_events(events, s)) == [1]


def test_empty_name_filters_mean_no_filter() -> None:
    s = series(event_name_include="", event_name_exclude="")
    assert s.event_name_include is None and s.event_name_exclude is None
    assert ids(eligible_events([event(1, "Anything")], s)) == [1]


def test_invalid_include_regex_is_a_config_error() -> None:
    with pytest.raises(ValidationError, match="invalid regex"):
        series(event_name_include="(unclosed")


def test_keeps_input_order() -> None:
    events = [event(3), event(1, "Pro Singles"), event(2, "Singles B")]
    assert ids(eligible_events(events, series())) == [3, 1, 2]


# --- select_event: zero or one eligible -------------------------------------------------


def test_single_eligible_event_is_selected_without_prompting(repo: Repository) -> None:
    prompter = ScriptedPrompter()
    events = [event(1), event(2, "Ultimate Doubles", is_singles=False)]
    result = select_event(SERIES, T, events, series(), repo, prompter)
    assert result == EventSelection(status="selected", event=events[0])
    assert prompter.calls == []
    assert repo.get_event_choices(SERIES) == {}


@pytest.mark.parametrize(
    ("events", "overrides", "reason"),
    [
        ([], {}, NO_GAME_EVENT),
        ([event(1, videogame_id=OTHER_GAME)], {}, NO_GAME_EVENT),
        ([event(1, "Doubles", is_singles=False)], {}, NO_SINGLES_EVENT),
        ([event(1, "Amateur Singles")], {"event_name_exclude": "Amateur"}, NO_NAME_MATCH),
        ([event(1, "Side Bracket")], {"event_name_include": "Singles"}, NO_NAME_MATCH),
    ],
)
def test_nothing_eligible_is_skipped_with_reason(
    repo: Repository, events: list[Event], overrides: dict[str, Any], reason: str
) -> None:
    result = select_event(SERIES, T, events, series(**overrides), repo, ScriptedPrompter())
    assert result == EventSelection(status="skipped", reason=reason)


def test_unfinished_event_is_skipped_and_named(repo: Repository) -> None:
    events = [event(1, state="ACTIVE"), event(2, "Pro Singles", state="CREATED")]
    result = select_event(SERIES, T, events, series(), repo, None)
    assert result.status == "skipped"
    assert result.event is None
    assert result.reason == (
        f"{NO_COMPLETED_EVENT} (not completed: Ultimate Singles (ACTIVE), Pro Singles (CREATED))"
    )


def test_unfinished_reason_lists_only_events_passing_name_filters(repo: Repository) -> None:
    events = [event(1, state="ACTIVE"), event(2, "Amateur Singles", state="ACTIVE")]
    result = select_event(SERIES, T, events, series(event_name_exclude="Amateur"), repo, None)
    assert result.reason == f"{NO_COMPLETED_EVENT} (not completed: Ultimate Singles (ACTIVE))"


# --- select_event: several eligible -----------------------------------------------------

TWO = [event(1), event(2, "Pro Singles")]


def test_multiple_eligible_prompts_and_saves_the_choice(repo: Repository) -> None:
    prompter = ScriptedPrompter(events=[TWO[1]])
    result = select_event(SERIES, T, TWO, series(), repo, prompter)
    assert result == EventSelection(status="selected", event=TWO[1])
    assert prompter.calls == [("choose_event", (T, TWO))]
    assert repo.get_event_choices(SERIES) == {T.id: 2}


def test_saved_choice_is_reused_without_prompting(repo: Repository) -> None:
    select_event(SERIES, T, TWO, series(), repo, ScriptedPrompter(events=[TWO[1]]))
    prompter = ScriptedPrompter()
    result = select_event(SERIES, T, TWO, series(), repo, prompter)
    assert result == EventSelection(status="selected", event=TWO[1])
    assert prompter.calls == []


def test_saved_choice_applies_with_no_input(repo: Repository) -> None:
    repo.save_event_choice(SERIES, T.id, 2)
    result = select_event(SERIES, T, TWO, series(), repo, None)
    assert result == EventSelection(status="selected", event=TWO[1])


def test_saved_choice_is_per_series(repo: Repository) -> None:
    repo.save_event_choice("other-series", T.id, 2)
    result = select_event(SERIES, T, TWO, series(), repo, None)
    assert result == EventSelection(status="needs_review", reason=MULTIPLE_EVENTS)


def test_saved_choice_no_longer_eligible_prompts_again(repo: Repository) -> None:
    repo.save_event_choice(SERIES, T.id, 99)
    prompter = ScriptedPrompter(events=[TWO[0]])
    result = select_event(SERIES, T, TWO, series(), repo, prompter)
    assert result == EventSelection(status="selected", event=TWO[0])
    assert repo.get_event_choices(SERIES) == {T.id: 1}


def test_multiple_eligible_with_no_input_needs_review(repo: Repository) -> None:
    result = select_event(SERIES, T, TWO, series(), repo, None)
    assert result == EventSelection(status="needs_review", reason=MULTIPLE_EVENTS)
    assert repo.get_event_choices(SERIES) == {}


def test_user_skipping_the_choice_needs_review_and_saves_nothing(repo: Repository) -> None:
    prompter = ScriptedPrompter(events=[None])
    result = select_event(SERIES, T, TWO, series(), repo, prompter)
    assert result == EventSelection(status="needs_review", reason=MULTIPLE_EVENTS_SKIPPED)
    assert repo.get_event_choices(SERIES) == {}


def test_prompter_returning_an_ineligible_event_raises(repo: Repository) -> None:
    prompter = ScriptedPrompter(events=[event(3, "Doubles", is_singles=False)])
    with pytest.raises(ValueError, match="one of the eligible events"):
        select_event(SERIES, T, TWO, series(), repo, prompter)
    assert repo.get_event_choices(SERIES) == {}


def test_prompt_only_offers_eligible_events(repo: Repository) -> None:
    events = [*TWO, event(3, "Ultimate Doubles", is_singles=False), event(4, state="ACTIVE")]
    prompter = ScriptedPrompter(events=[TWO[0]])
    select_event(SERIES, T, events, series(), repo, prompter)
    assert prompter.calls == [("choose_event", (T, TWO))]


# --- EventSelection -------------------------------------------------------------------


@pytest.mark.parametrize(
    "fields",
    [
        {"status": "selected"},
        {"status": "skipped", "event": event(1)},
        {"status": "needs_review", "event": event(1)},
    ],
)
def test_event_selection_has_an_event_exactly_when_selected(fields: dict[str, Any]) -> None:
    with pytest.raises(ValidationError, match="exactly when status is 'selected'"):
        EventSelection(**fields)
