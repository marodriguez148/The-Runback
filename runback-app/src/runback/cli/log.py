"""Logging setup for the CLI. `runback.core` logs through loguru; this decides where it goes."""

import sys

from loguru import logger

LOG_FORMAT = "<dim>{time:HH:mm:ss}</dim> <level>{level: <7}</level> <cyan>{name}</cyan> {message}"


def _to_stderr(message: str) -> None:
    # Look sys.stderr up on every write: while a rich progress bar is live, rich swaps
    # it for a proxy that prints above the bar. A stream bound once at setup would
    # write straight through and garble the bar.
    sys.stderr.write(message)


def setup_logging(verbose: bool) -> None:
    """Send Runback's logs to stderr at DEBUG with `verbose`; otherwise log nothing."""
    # Drop loguru's default stderr handler so only the handler below can write.
    logger.remove()
    if not verbose:
        logger.disable("runback")
        return
    logger.enable("runback")
    logger.add(_to_stderr, level="DEBUG", format=LOG_FORMAT, colorize=sys.stderr.isatty())
