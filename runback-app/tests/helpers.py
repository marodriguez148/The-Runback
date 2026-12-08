"""Test doubles shared across test modules."""

from collections import deque
from collections.abc import Iterable
from typing import Any, Literal

from runback.core.models import Candidate, Event, Player, Tournament

CandidateAnswer = Literal["accept", "reject", "skip"]


class ScriptedPrompter:
    """A `Prompter` that returns queued answers and records every call.

    Each method has its own queue. Running out of answers fails the test loudly, so an
    unexpected prompt can't pass silently.
    """

    def __init__(
        self,
        *,
        candidates: Iterable[CandidateAnswer] = (),
        events: Iterable[Event | None] = (),
        players: Iterable[Player | None] = (),
    ) -> None:
        self._candidates = deque(candidates)
        self._events = deque(events)
        self._players = deque(players)
        # (method name, arguments) in call order.
        self.calls: list[tuple[str, tuple[Any, ...]]] = []

    def confirm_candidate(self, c: Candidate) -> CandidateAnswer:
        self.calls.append(("confirm_candidate", (c,)))
        return _next(self._candidates, "confirm_candidate")

    def choose_event(self, t: Tournament, events: list[Event]) -> Event | None:
        self.calls.append(("choose_event", (t, events)))
        return _next(self._events, "choose_event")

    def choose_player(self, query: str, matches: list[Player]) -> Player | None:
        self.calls.append(("choose_player", (query, matches)))
        return _next(self._players, "choose_player")

    def unused(self) -> dict[str, int]:
        """Answers still queued, by method; handy for asserting every answer was used."""
        return {
            "confirm_candidate": len(self._candidates),
            "choose_event": len(self._events),
            "choose_player": len(self._players),
        }


def _next[T](queue: deque[T], method: str) -> T:
    if not queue:
        raise AssertionError(f"ScriptedPrompter.{method} called with no queued answer")
    return queue.popleft()


class FakeClock:
    """A monotonic clock plus a `sleep` that advances it instantly and records each call."""

    def __init__(self, start: float = 0.0) -> None:
        self.now = start
        self.sleeps: list[float] = []

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds
