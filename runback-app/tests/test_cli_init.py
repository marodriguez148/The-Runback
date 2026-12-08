from pathlib import Path

import pytest
from typer.testing import CliRunner

from runback.cli.app import app
from runback.cli.log import setup_logging
from runback.core.api.auth import get_token
from runback.core.config import TEMPLATE, load_config

runner = CliRunner()


def test_init_creates_loadable_file(tmp_path: Path) -> None:
    path = tmp_path / "runback.toml"
    result = runner.invoke(app, ["init", "--path", str(path)])
    assert result.exit_code == 0, result.output
    assert path.read_text(encoding="utf-8") == TEMPLATE
    load_config(path)


def test_init_refuses_to_overwrite(tmp_path: Path) -> None:
    path = tmp_path / "runback.toml"
    path.write_text("keep me", encoding="utf-8")
    result = runner.invoke(app, ["init", "--path", str(path)])
    assert result.exit_code == 1
    assert "--force" in result.output
    assert path.read_text(encoding="utf-8") == "keep me"


def test_verbose_logs_to_stderr_and_default_is_silent(
    capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    env = {"STARTGG_TOKEN": "tok-SECRET"}
    setup_logging(verbose=True)
    get_token(tmp_path / ".env", env)
    err = capsys.readouterr().err
    assert "DEBUG" in err and "STARTGG_TOKEN environment variable" in err
    assert "tok-SECRET" not in err

    setup_logging(verbose=False)
    get_token(tmp_path / ".env", env)
    assert capsys.readouterr().err == ""


def test_verbose_flag_is_accepted(tmp_path: Path) -> None:
    result = runner.invoke(app, ["-v", "init", "--path", str(tmp_path / "runback.toml")])
    assert result.exit_code == 0, result.output


def test_init_force_overwrites(tmp_path: Path) -> None:
    path = tmp_path / "runback.toml"
    path.write_text("old", encoding="utf-8")
    result = runner.invoke(app, ["init", "--path", str(path), "--force"])
    assert result.exit_code == 0, result.output
    assert path.read_text(encoding="utf-8") == TEMPLATE
