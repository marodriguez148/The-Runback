"""Smoke test against the real start.gg API. Run with `uv run pytest -m live`."""

import pytest

from runback.core.api.auth import get_token
from runback.core.api.client import StartGGClient
from runback.core.errors import AuthError

pytestmark = pytest.mark.live


@pytest.fixture
def token() -> str:
    try:
        return get_token()
    except AuthError:
        pytest.skip("STARTGG_TOKEN is not set")


def test_current_user_query(token: str) -> None:
    with StartGGClient(token) as client:
        data = client.execute("query { currentUser { id } }", {})
    assert isinstance(data["currentUser"]["id"], int)
