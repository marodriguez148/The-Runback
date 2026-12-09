"""CLI errors and the error → exit code mapping (SPEC §11)."""

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import typer
from rich.console import Console
from rich.text import Text

# Typer vendors click as a private package (there's no `click` dependency to import),
# and doesn't re-export its UsageError or base Context.
from typer._click.core import Context
from typer._click.exceptions import UsageError as ClickUsageError
from typer.core import TyperGroup

from runback.core.errors import ApiError, AuthError, RunbackError


class UsageError(RunbackError):
    """A bad combination of CLI options or answers (exit 1), found by the CLI itself."""


@contextmanager
def _usage_errors_exit_1() -> Iterator[None]:
    try:
        yield
    except ClickUsageError as exc:
        exc.exit_code = 1
        raise


class RunbackGroup(TyperGroup):
    """Root command group whose click usage errors exit 1, not click's 2.

    Unknown options, missing arguments, bad values and unknown commands are user errors;
    exit 2 is reserved for token problems (SPEC §11). Subcommands parse their arguments
    inside the root group's `invoke`, so wrapping the root's `make_context` and `invoke`
    covers every level.
    """

    def make_context(
        self,
        info_name: str | None,
        args: list[str],
        parent: Context | None = None,
        **extra: Any,
    ) -> Context:
        with _usage_errors_exit_1():
            return super().make_context(info_name, args, parent, **extra)

    def invoke(self, ctx: Context) -> Any:
        with _usage_errors_exit_1():
            return super().invoke(ctx)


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
