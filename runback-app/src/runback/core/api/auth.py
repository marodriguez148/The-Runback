"""Load the start.gg API token (SPEC §4). The token is never logged, cached or printed."""

import os
from collections.abc import Mapping
from pathlib import Path

from loguru import logger

from runback.core.errors import AuthError

TOKEN_VAR = "STARTGG_TOKEN"

MISSING_TOKEN_MESSAGE = (
    f"No start.gg API token found. Create one at https://start.gg/admin/profile/developer "
    f"(Developer Settings > Personal Access Tokens), then set the {TOKEN_VAR} environment "
    f"variable or add `{TOKEN_VAR}=<token>` to a .env file in the current directory."
)


def get_token(
    env_file: Path | None = None,
    environ: Mapping[str, str] | None = None,
) -> str:
    """Return the token from the environment, falling back to a `.env` file.

    `env_file` defaults to `.env` in the current directory; `environ` defaults to
    `os.environ`. Both are parameters so tests don't depend on the real environment.
    """
    env = os.environ if environ is None else environ
    token = env.get(TOKEN_VAR, "").strip()
    if token:
        logger.debug("Using the start.gg token from the {} environment variable", TOKEN_VAR)
        return token

    path = Path.cwd() / ".env" if env_file is None else env_file
    if path.is_file():
        token = _read_env_file(path).get(TOKEN_VAR, "").strip()
        if token:
            logger.debug("Using the start.gg token from {}", path)
            return token

    raise AuthError(MISSING_TOKEN_MESSAGE)


def _read_env_file(path: Path) -> dict[str, str]:
    """Parse simple `KEY=value` lines; `#` comments, `export ` and quotes are allowed."""
    values: dict[str, str] = {}
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip().removeprefix("export ").strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        values[key] = value
    return values
