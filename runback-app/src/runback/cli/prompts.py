"""`TerminalPrompter`: the interactive `Prompter` (SPEC §5.4, §18.2).

Questions and details go to the given console (stderr in the CLI), so piped stdout
output (`--format json`) stays clean. Answers are read from stdin.
"""

from typing import Literal

from rich.console import Console
from rich.prompt import Prompt
from rich.table import Table
from rich.text import Text

from runback.cli.errors import UsageError
from runback.cli.render import local_day
from runback.core.models import Candidate, Event, Player, Tournament

_CANDIDATE_ANSWERS: dict[str, Literal["accept", "reject", "skip"]] = {
    "a": "accept",
    "r": "reject",
    "s": "skip",
}


class TerminalPrompter:
    def __init__(self, console: Console, timezone: str) -> None:
        self._console = console
        self._timezone = timezone

    def confirm_candidate(self, c: Candidate) -> Literal["accept", "reject", "skip"]:
        t = c.tournament
        self._console.print()
        self._console.print(Text.assemble(("Uncertain match: ", "bold yellow"), (t.name, "bold")))
        details = Table.grid(padding=(0, 2))
        details.add_column(style="dim")
        details.add_column()
        details.add_row("Slug", t.slug)
        details.add_row("Date", local_day(t.start_at, self._timezone))
        details.add_row("Organizer", "unknown" if t.owner_id is None else f"user {t.owner_id}")
        details.add_row("Location", _location(t))
        details.add_row("Entrants", "unknown" if t.num_attendees is None else str(t.num_attendees))
        details.add_row("Confidence", str(c.confidence))
        details.add_row("Reasons", "\n".join(c.reasons) or "no signals")
        self._console.print(details)
        answer = self._ask("Include it? [a]ccept, [r]eject, [s]kip for now", ["a", "r", "s"], "s")
        return _CANDIDATE_ANSWERS[answer]

    def choose_event(self, t: Tournament, events: list[Event]) -> Event | None:
        self._console.print()
        self._console.print(Text.assemble("Several events in ", (t.name, "bold"), " could count:"))
        for i, e in enumerate(events, 1):
            self._console.print(Text(f"  {i}. {e.name} ({e.num_entrants} entrants, {e.state})"))
        index = self._pick("Event to score (0 to skip)", len(events))
        return None if index is None else events[index]

    def choose_player(self, query: str, matches: list[Player]) -> Player | None:
        self._console.print()
        self._console.print(Text(f"Several players match {query!r}:"))
        for i, p in enumerate(matches, 1):
            prefix = f"{p.prefix} | " if p.prefix else ""
            linked = "guest" if p.is_guest else p.user_slug
            self._console.print(Text(f"  {i}. {prefix}{p.tag} (ID {p.id}, {linked})"))
        index = self._pick("Player (0 to skip)", len(matches))
        return None if index is None else matches[index]

    def _pick(self, question: str, count: int) -> int | None:
        """Ask for a 1-based number up to `count`; 0 means skip. Returns a 0-based index."""
        answer = int(self._ask(question, [str(i) for i in range(count + 1)], "0"))
        return None if answer == 0 else answer - 1

    def _ask(self, question: str, choices: list[str], default: str) -> str:
        try:
            # Text, not a str: "[a]ccept" would otherwise be read as rich markup.
            return Prompt.ask(
                Text(question),
                console=self._console,
                choices=choices,
                default=default,
                show_choices=False,
            )
        except EOFError as exc:
            # stdin closed (e.g. piped or CI) while a question was pending.
            raise UsageError("no answer on stdin; pass --no-input to run without prompts") from exc


def _location(t: Tournament) -> str:
    if t.is_online:
        return "online"
    place = ", ".join(part for part in (t.city, t.state) if part)
    return place or "unknown"
