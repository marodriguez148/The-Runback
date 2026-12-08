"""Logging setup for the CLI. `runback.core` logs through loguru; this decides where it goes."""

import sys

from loguru import logger

LOG_FORMAT = "<dim>{time:HH:mm:ss}</dim> <level>{level: <7}</level> <cyan>{name}</cyan> {message}"


def setup_logging(verbose: bool) -> None:
    """Send Runback's logs to stderr at DEBUG with `verbose`; otherwise log nothing."""
    # Drop loguru's default stderr handler so only the handler below can write.
    logger.remove()
    if not verbose:
        logger.disable("runback")
        return
    logger.enable("runback")
    logger.add(sys.stderr, level="DEBUG", format=LOG_FORMAT)
