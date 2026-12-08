"""Runback: start.gg series leaderboard."""

from loguru import logger

# Library code logs through loguru but stays silent until a front end opts in (the CLI does
# with `-v`), so `runback.core` never writes output on its own.
logger.disable("runback")
