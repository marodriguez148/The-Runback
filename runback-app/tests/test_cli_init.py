from pathlib import Path

from typer.testing import CliRunner

from runback.cli.app import app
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


def test_init_force_overwrites(tmp_path: Path) -> None:
    path = tmp_path / "runback.toml"
    path.write_text("old", encoding="utf-8")
    result = runner.invoke(app, ["init", "--path", str(path), "--force"])
    assert result.exit_code == 0, result.output
    assert path.read_text(encoding="utf-8") == TEMPLATE
