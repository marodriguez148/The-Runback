"""User-interaction protocols (SPEC §18.2).

Core never prints or reads stdin; it asks a `Prompter` and reports to a `ProgressReporter`.
The CLI supplies interactive implementations; `NullProgress` is the silent default.
"""

from typing import Literal, Protocol

from runback.core.models import Candidate, Event, Player, Tournament


class Prompter(Protocol):
    def confirm_candidate(self, c: Candidate) -> Literal["accept", "reject", "skip"]: ...

    def choose_event(self, t: Tournament, events: list[Event]) -> Event | None: ...

    def choose_player(self, query: str, matches: list[Player]) -> Player | None: ...


class ProgressReporter(Protocol):
    def start(self, label: str, total: int | None = None) -> None: ...

    def advance(self, n: int = 1) -> None: ...

    def finish(self) -> None: ...

    def message(self, text: str) -> None: ...


class NullProgress:
    """A `ProgressReporter` that does nothing; the default everywhere."""

    def start(self, label: str, total: int | None = None) -> None:
        pass

    def advance(self, n: int = 1) -> None:
        pass

    def finish(self) -> None:
        pass

    def message(self, text: str) -> None:
        pass
