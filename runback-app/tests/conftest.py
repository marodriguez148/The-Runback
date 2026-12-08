"""Shared pytest fixtures."""

from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
from loguru import logger

GOLDEN_DIR = Path(__file__).parent / "golden"


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addoption(
        "--update-golden",
        action="store_true",
        help="rewrite tests/golden/ from the current output instead of comparing with it",
    )


@pytest.fixture(autouse=True)
def _reset_logging() -> Iterator[None]:
    """Undo any logging setup a test did (e.g. `runback -v`), so sinks pointing at a
    finished test's streams don't leak into the next test."""
    yield
    logger.remove()
    logger.disable("runback")


@pytest.fixture
def logs() -> Iterator[list[str]]:
    """Turn on Runback's logs and collect them as `LEVEL message` strings."""
    messages: list[str] = []
    logger.enable("runback")
    logger.add(lambda m: messages.append(f"{m.record['level'].name} {m.record['message']}"))
    yield messages


@pytest.fixture
def golden(request: pytest.FixtureRequest) -> Callable[[str, str], None]:
    """`golden(name, text)` compares `text` with tests/golden/<name>.

    With `--update-golden` it writes the file instead (review the diff before committing).
    Line endings are ignored, so a CRLF checkout still matches.
    """
    update = bool(request.config.getoption("--update-golden"))

    def check(name: str, text: str) -> None:
        path = GOLDEN_DIR / name
        if update:
            path.parent.mkdir(exist_ok=True)
            path.write_text(text, encoding="utf-8", newline="\n")
            return
        if not path.exists():
            pytest.fail(f"no golden file {path}; run pytest with --update-golden to create it")
        assert text == path.read_text(encoding="utf-8"), (
            f"output differs from {path}; if the change is intended, rerun with --update-golden"
        )

    return check
