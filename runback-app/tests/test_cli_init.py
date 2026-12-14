from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from runback.cli.app import app
from runback.cli.log import setup_logging
from runback.core.api.auth import get_token
from runback.core.config import load_named_config
from runback.core.errors import ConfigError

runner = CliRunner()

NAME = "up-the-block-sf6"
INIT = ["init", "up-the-block", "sf6"]
WITH_ID = [*INIT, "--videogame-id", "43868"]


@pytest.fixture(autouse=True)
def cwd(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.chdir(tmp_path)
    return tmp_path


def invoke(*args: str) -> Any:
    return runner.invoke(app, list(args), env={"COLUMNS": "200"})


def test_init_writes_a_config_that_loads(cwd: Path) -> None:
    result = invoke(*WITH_ID)

    assert result.exit_code == 0, result.output
    path = Path("configs") / f"{NAME}.toml"
    assert f"Wrote {path}. Edit it, then: runback discover {NAME}" in result.stdout
    series = load_named_config(cwd / "configs", NAME).series[NAME]
    assert series.display_name == "Up The Block SF6"
    assert series.videogame_id == 43868


def test_init_without_a_game_id_needs_an_edit(cwd: Path) -> None:
    result = invoke(*INIT)

    assert result.exit_code == 0, result.output
    with pytest.raises(ConfigError, match=r"videogame_id \(line \d+\)"):
        load_named_config(cwd / "configs", NAME)


def test_init_display_name(cwd: Path) -> None:
    result = invoke(*WITH_ID, "--display-name", "UTB: Street Fighter")

    assert result.exit_code == 0, result.output
    cfg = load_named_config(cwd / "configs", NAME)
    assert cfg.series[NAME].display_name == "UTB: Street Fighter"


def test_init_config_dir(cwd: Path) -> None:
    result = invoke("--config-dir", "a/b", *WITH_ID)

    assert result.exit_code == 0, result.output
    assert (cwd / "a" / "b" / f"{NAME}.toml").is_file()
    assert not (cwd / "configs").exists()


def test_init_overwrites_only_with_force(cwd: Path) -> None:
    path = cwd / "configs" / f"{NAME}.toml"
    path.parent.mkdir()
    path.write_text("keep me", encoding="utf-8")

    result = invoke(*WITH_ID)
    assert result.exit_code == 1
    assert "--force" in result.stderr
    assert path.read_text(encoding="utf-8") == "keep me"

    result = invoke(*WITH_ID, "--force")
    assert result.exit_code == 0, result.output
    load_named_config(path.parent, NAME)


@pytest.mark.parametrize(
    ("args", "message"),
    [
        (["init", "Up The Block", "sf6"], "invalid series"),
        (["init", "up-the-block", "SF6"], "invalid game"),
        ([*INIT, "--videogame-id", "0"], "Invalid value"),
        (["init"], "Missing argument"),
    ],
)
def test_init_bad_arguments_exit_1(cwd: Path, args: list[str], message: str) -> None:
    result = invoke(*args)

    assert result.exit_code == 1
    assert message in result.stderr
    assert not (cwd / "configs").exists()


def test_init_unwritable_config_dir_exits_1(cwd: Path) -> None:
    (cwd / "configs").write_text("a file, not a folder", encoding="utf-8")
    result = invoke(*WITH_ID)

    assert result.exit_code == 1
    assert "Error: cannot write" in result.stderr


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


def test_verbose_flag_is_accepted() -> None:
    result = invoke("-v", *WITH_ID)
    assert result.exit_code == 0, result.output
