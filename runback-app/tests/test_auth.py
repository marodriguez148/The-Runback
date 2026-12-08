from pathlib import Path

import pytest

from runback.core.api.auth import get_token
from runback.core.errors import AuthError


def test_reads_token_from_environment(tmp_path: Path) -> None:
    assert get_token(tmp_path / ".env", {"STARTGG_TOKEN": "  abc123 \n"}) == "abc123"


def test_token_source_is_logged_but_not_the_token(tmp_path: Path, logs: list[str]) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text("STARTGG_TOKEN=from-file\n", encoding="utf-8")
    get_token(env_file, {"STARTGG_TOKEN": "from-env"})
    get_token(env_file, {})
    assert logs == [
        "DEBUG Using the start.gg token from the STARTGG_TOKEN environment variable",
        f"DEBUG Using the start.gg token from {env_file}",
    ]


def test_environment_wins_over_env_file(tmp_path: Path) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text("STARTGG_TOKEN=from-file\n", encoding="utf-8")
    assert get_token(env_file, {"STARTGG_TOKEN": "from-env"}) == "from-env"


@pytest.mark.parametrize(
    "line",
    [
        "STARTGG_TOKEN=from-file",
        'STARTGG_TOKEN="from-file"',
        "export STARTGG_TOKEN='from-file'",
        "  STARTGG_TOKEN = from-file  ",
    ],
)
def test_falls_back_to_env_file(tmp_path: Path, line: str) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text(f"# comment\nOTHER=1\n\n{line}\n", encoding="utf-8")
    assert get_token(env_file, {}) == "from-file"


def test_default_env_file_is_in_current_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / ".env").write_text("STARTGG_TOKEN=cwd-token\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    assert get_token(environ={}) == "cwd-token"


@pytest.mark.parametrize("file_text", [None, "OTHER=1\n", "STARTGG_TOKEN=\n"])
def test_missing_token_explains_setup(tmp_path: Path, file_text: str | None) -> None:
    env_file = tmp_path / ".env"
    if file_text is not None:
        env_file.write_text(file_text, encoding="utf-8")
    with pytest.raises(AuthError) as excinfo:
        get_token(env_file, {"STARTGG_TOKEN": "   "})
    message = str(excinfo.value)
    assert "STARTGG_TOKEN" in message
    assert "developer" in message.lower()
    assert ".env" in message
