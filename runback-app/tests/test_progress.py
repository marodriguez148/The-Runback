import pytest

from runback.core.models import Candidate
from runback.core.progress import NullProgress, ProgressReporter, Prompter
from tests.factories import make_event, make_player, make_tournament
from tests.helpers import ScriptedPrompter


def test_null_progress_is_a_progress_reporter() -> None:
    progress: ProgressReporter = NullProgress()
    progress.start("fetching", total=3)
    progress.advance()
    progress.advance(2)
    progress.message("hello")
    progress.finish()


def test_scripted_prompter_returns_queued_answers_and_records_calls() -> None:
    t = make_tournament()
    event = make_event()
    player = make_player()
    cand = Candidate(tournament=t, confidence=50, reasons=[], status="uncertain")
    prompter: Prompter = ScriptedPrompter(
        candidates=["accept", "skip"], events=[event], players=[None]
    )

    assert prompter.confirm_candidate(cand) == "accept"
    assert prompter.choose_event(t, [event]) == event
    assert prompter.choose_player("alpha", [player]) is None
    assert prompter.confirm_candidate(cand) == "skip"

    assert isinstance(prompter, ScriptedPrompter)
    assert [name for name, _ in prompter.calls] == [
        "confirm_candidate",
        "choose_event",
        "choose_player",
        "confirm_candidate",
    ]
    assert prompter.calls[2] == ("choose_player", ("alpha", [player]))
    assert prompter.unused() == {"confirm_candidate": 0, "choose_event": 0, "choose_player": 0}


def test_scripted_prompter_fails_loudly_when_out_of_answers() -> None:
    with pytest.raises(AssertionError, match="choose_event"):
        ScriptedPrompter().choose_event(make_tournament(), [])
