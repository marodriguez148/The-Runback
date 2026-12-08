"""Shared pytest fixtures."""

from collections.abc import Iterator

import pytest
from loguru import logger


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
