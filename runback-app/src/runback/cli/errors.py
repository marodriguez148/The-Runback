"""CLI errors and the error → exit code mapping (SPEC §11)."""

from collections.abc import Iterator
from contextlib import contextmanager

import typer
from rich.console import Console
from rich.text import Text

from runback.core.errors import ApiError, AuthError, RunbackError


class UsageError(RunbackError):
    """A bad combination of CLI options or answers (exit 1), found by the CLI itself."""


def exit_code(exc: RunbackError) -> int:
    """1 for user/config errors, 2 for a missing or rejected token, 3 for API failures."""
    if isinstance(exc, AuthError):
        return 2
    if isinstance(exc, ApiError):
        return 3
    return 1


@contextmanager
def exit_on_error(console: Console, *, verbose: bool) -> Iterator[None]:
    """Turn a `RunbackError` into a red one-line message and its exit code.

    The traceback is shown only with `verbose`. Other exceptions are bugs and propagate.
    """
    try:
        yield
    except RunbackError as exc:
        if verbose:
            console.print_exception()
        console.print(Text(f"Error: {exc}", style="red"))
        raise typer.Exit(code=exit_code(exc)) from exc
