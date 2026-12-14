"""The v1 commands through Typer's CliRunner, backed by the fixture stack (respx-mocked
client, on-disk cache in tmp_path). See `tests/test_service.py` for the discovery outcome:
`anon-weekly-1` is auto-included; `anon-monthly-1` (large) and `anon-weekly-2` are
uncertain, and `anon-weekly-2` has no completed event.
"""

import io
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx
import pytest
import respx
from rich.console import Console
from typer.testing import CliRunner

from runback.cli import context
from runback.cli.app import app
from runback.cli.render import DEFAULT_PERIOD_NOTE, RichProgress, ordinal, print_duplicates
from runback.core.api.client import ENDPOINT, StartGGClient
from runback.core.config import AppConfig
from runback.core.fetch import DataService, PageSizes
from runback.core.storage.db import default_db_path
from tests.conftest import GOLDEN_DIR
from tests.factories import make_player
from tests.helpers import FakeClock, Router

SERIES = "anon-weekly"
PERIOD = ["--from", "2026-01-01", "--to", "2026-12-31"]
CONFIG_TOML = """\
[series.anon-weekly]
display_name = "Anon Weekly"
videogame_id = 1386
search_terms = ["Anon"]
name_regex = "^Anon Weekly"
owner_ids = [9001]
expected_location = { city = "Austin", state = "TX" }
"""
LARGE_SLUG = "tournament/anon-monthly-1"
LARGE_EVENT = 2101
COLUMNS = ["Rank", "Player", "Points", "Events", "Best", "W-L", "Win%"]

runner = CliRunner()


@dataclass
class Env:
    config_dir: Path
    cache: Path
    router: Router
    route: respx.Route

    @property
    def db(self) -> Path:
        return default_db_path(self.cache)


def fake_client(cfg: AppConfig | None = None) -> StartGGClient:
    clock = FakeClock()
    return StartGGClient("tok-test", sleep=clock.sleep, clock=clock)


@pytest.fixture
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, respx_mock: respx.MockRouter) -> Env:
    config_dir = tmp_path / "configs"
    config_dir.mkdir()
    (config_dir / f"{SERIES}.toml").write_text(CONFIG_TOML, encoding="utf-8")
    router = Router("small", "large", "in_progress", "search")
    route = respx_mock.post(ENDPOINT).mock(side_effect=router)
    monkeypatch.setattr(context, "make_client", fake_client)
    monkeypatch.setattr(context, "PAGE_SIZES", PageSizes(tournaments=2))
    e = Env(config_dir=config_dir, cache=tmp_path / "cache", router=router, route=route)

    # `large` was recorded with other page sizes than the search fixture, so cache it
    # first; it's COMPLETED, so the CLI run serves it from the cache.
    with fake_client() as client, context.open_repo(e.db) as repo:
        data = DataService(client, repo, page_sizes=PageSizes(standings=4, sets=5))
        tournament = data.tournament_by_slug(LARGE_SLUG)
        assert tournament is not None
        event = next(ev for ev in data.get_events(tournament.id) if ev.id == LARGE_EVENT)
        data.get_event_data(tournament, event)
    router.calls.clear()
    return e


def invoke(env: Env, *args: str, input: str | None = None) -> Any:
    return runner.invoke(
        app,
        ["--config-dir", str(env.config_dir), "--cache-dir", str(env.cache), *args],
        input=input,
        env={"COLUMNS": "200"},
    )


def without_generated_at(text: str) -> dict[str, Any]:
    doc: dict[str, Any] = json.loads(text)
    doc.pop("generated_at")
    return doc


# --- leaderboard ----------------------------------------------------------------------


def test_leaderboard_table_with_no_input(env: Env) -> None:
    result = invoke(env, "leaderboard", SERIES, *PERIOD, "--no-input")

    assert result.exit_code == 0, result.output
    out = result.stdout
    assert "Anon Weekly leaderboard" in out
    assert "2026-01-01 to 2026-12-31 (America/New_York) · 1 tournament" in out
    header = next(line for line in out.splitlines() if "Rank" in line)
    assert all(column in header for column in COLUMNS)
    assert "Player1 " in out
    player1 = next(line for line in out.splitlines() if "Player1 " in line)
    assert "│  1st │" in player1  # Best, as an ordinal
    assert "Needs review (not scored) (2):" in out
    assert LARGE_SLUG in out and "tournament/anon-weekly-2" in out
    assert DEFAULT_PERIOD_NOTE not in out
    # No prompt was shown.
    assert "Uncertain match" not in result.stderr


def test_leaderboard_prompts_and_saves_decisions(env: Env) -> None:
    result = invoke(env, "leaderboard", SERIES, *PERIOD, input="a\na\n")

    assert result.exit_code == 0, result.output
    assert result.stderr.count("Uncertain match") == 2
    assert "· 2 tournaments" in result.stdout
    assert "Excluded tournaments (1):" in result.stdout

    listed = invoke(env, "decisions", "list", SERIES)
    assert listed.exit_code == 0, listed.output
    assert "1101" in listed.stdout and "1201" in listed.stdout
    assert listed.stdout.count("accept") == 2

    # Saved answers are reused: no prompts and no stdin needed the second time.
    again = invoke(env, "leaderboard", SERIES, *PERIOD)
    assert again.exit_code == 0, again.output
    assert "Uncertain match" not in again.stderr
    assert "· 2 tournaments" in again.stdout


def test_exports_match_the_golden_files(env: Env, tmp_path: Path) -> None:
    out_json = tmp_path / "board.json"
    result = invoke(
        env, "leaderboard", SERIES, *PERIOD, "--format", "json", "--output", str(out_json),
        input="a\na\n",
    )  # fmt: skip
    assert result.exit_code == 0, result.output
    assert result.stdout == ""
    assert f"Wrote {out_json}" in result.stderr
    golden_json = (GOLDEN_DIR / "leaderboard.json").read_text(encoding="utf-8")
    assert without_generated_at(out_json.read_text(encoding="utf-8")) == without_generated_at(
        golden_json
    )

    out_csv = tmp_path / "board.csv"
    result = invoke(
        env, "leaderboard", SERIES, *PERIOD, "--format", "csv", "--output", str(out_csv),
        "--detail",
    )  # fmt: skip
    assert result.exit_code == 0, result.output
    detail = tmp_path / "board_detail.csv"
    # Byte comparison: line endings must stay "\n" on Windows too.
    assert out_csv.read_bytes() == (GOLDEN_DIR / "leaderboard.csv").read_bytes()
    assert detail.read_bytes() == (GOLDEN_DIR / "leaderboard_detail.csv").read_bytes()


def test_json_goes_to_stdout_without_output(env: Env) -> None:
    result = invoke(env, "leaderboard", SERIES, *PERIOD, "--format", "json", "--no-input")

    assert result.exit_code == 0, result.output
    doc = json.loads(result.stdout)
    assert doc["series"] == SERIES
    assert [t["slug"] for t in doc["tournaments"]] == ["tournament/anon-weekly-1"]


def test_csv_goes_to_stdout_without_output(env: Env) -> None:
    result = invoke(env, "leaderboard", SERIES, *PERIOD, "--format", "csv", "--no-input")

    assert result.exit_code == 0, result.output
    assert result.stdout.splitlines()[0] == "Rank,Player,Points,Events,Best,W-L,Win%,player_id"


def test_top_keeps_players_ranked_n_or_better(env: Env) -> None:
    full = invoke(env, "leaderboard", SERIES, *PERIOD, "--format", "json", "--no-input")
    top = invoke(
        env, "leaderboard", SERIES, *PERIOD, "--format", "json", "--no-input", "--top", "2"
    )

    assert top.exit_code == 0, top.output
    all_rows = json.loads(full.stdout)["standings"]
    top_rows = json.loads(top.stdout)["standings"]
    assert len(all_rows) > 2
    assert top_rows == [row for row in all_rows if row["rank"] <= 2]


def test_top_applies_to_the_table(env: Env) -> None:
    result = invoke(env, "leaderboard", SERIES, *PERIOD, "--no-input", "--top", "1")

    assert result.exit_code == 0, result.output
    assert "Player1 " in result.stdout
    assert "Player2 " not in result.stdout


def test_quiet_hides_status_messages(env: Env, tmp_path: Path) -> None:
    out = tmp_path / "board.json"
    result = invoke(
        env, "-q", "leaderboard", SERIES, *PERIOD, "--format", "json", "--output", str(out),
        "--no-input",
    )  # fmt: skip

    assert result.exit_code == 0, result.output
    assert result.stderr == ""
    assert out.exists()


def test_default_period_is_announced(env: Env) -> None:
    result = invoke(env, "leaderboard", SERIES, "--no-input")

    assert result.exit_code == 0, result.output
    assert DEFAULT_PERIOD_NOTE in result.stdout


@pytest.mark.parametrize(
    ("args", "message"),
    [
        (["--detail"], "--detail needs --format csv"),
        (["--format", "json", "--detail", "--output", "x.json"], "--detail needs --format csv"),
        (["--output", "x.txt"], "--output needs --format csv or json"),
        (["--format", "csv", "--output", "missing/x.csv"], "doesn't exist"),
    ],
)
def test_bad_output_options_fail_before_fetching(
    env: Env, args: list[str], message: str, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.chdir(tmp_path)
    result = invoke(env, "leaderboard", SERIES, *PERIOD, "--no-input", *args)

    assert result.exit_code == 1
    assert message in result.stderr
    assert env.router.calls == []


# --- exit codes -----------------------------------------------------------------------


def test_missing_config_exits_1(env: Env, tmp_path: Path) -> None:
    result = runner.invoke(
        app, ["--config", str(tmp_path / "nope.toml"), "leaderboard", SERIES, "--no-input"]
    )

    assert result.exit_code == 1
    assert "Error: config file not found" in result.stderr
    assert "Traceback" not in result.output


def test_unknown_config_name_exits_1_and_lists_the_others(env: Env) -> None:
    result = invoke(env, "leaderboard", "nope", "--no-input")

    assert result.exit_code == 1
    error = " ".join(result.stderr.split())  # undo console wrapping
    assert "no config named 'nope' in" in error
    assert f"available: {SERIES}; create one with: runback init SERIES GAME" in error
    assert env.router.calls == []


def test_config_dir_defaults_to_configs(env: Env, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(env.config_dir.parent)
    result = runner.invoke(
        app, ["--cache-dir", str(env.cache), "leaderboard", SERIES, *PERIOD, "--no-input"]
    )

    assert result.exit_code == 0, result.output
    assert "Anon Weekly leaderboard" in result.stdout


def test_explicit_config_file_wins_over_config_dir(env: Env, tmp_path: Path) -> None:
    # Any file name, several series: both only allowed with --config.
    config = tmp_path / "mine.toml"
    text = CONFIG_TOML.replace('Anon Weekly"', 'From File"', 1)
    other = CONFIG_TOML.replace("anon-weekly", "other")
    config.write_text(text + other, encoding="utf-8")

    result = invoke(env, "--config", str(config), "leaderboard", SERIES, *PERIOD, "--no-input")
    assert result.exit_code == 0, result.output
    assert "From File leaderboard" in result.stdout

    result = invoke(env, "--config", str(config), "leaderboard", "nope", "--no-input")
    assert result.exit_code == 1
    assert "unknown series 'nope'; configured series: anon-weekly, other" in result.stderr


def test_bad_period_exits_1(env: Env) -> None:
    result = invoke(env, "leaderboard", SERIES, "--from", "2026-05-01", "--to", "2026-04-01")

    assert result.exit_code == 1
    assert "is after --to" in result.stderr


@pytest.mark.parametrize(
    "args",
    [
        ["leaderboard", SERIES, "--bogus"],  # unknown option
        ["leaderboard"],  # missing argument
        ["leaderboard", SERIES, "--from", "2026-13-01"],  # bad date
        ["leaderboard", SERIES, "--format", "xml"],  # bad choice
        ["nope"],  # unknown command
        ["players", "nope"],  # unknown subcommand
        [],  # no command: help, as a usage error
    ],
)
def test_usage_errors_exit_1_not_2(env: Env, args: list[str]) -> None:
    # Exit 2 means a token problem (§11), so click's usage errors are remapped.
    result = invoke(env, *args)

    assert result.exit_code == 1
    assert env.router.calls == []


def test_ctrl_c_exits_130_without_traceback(env: Env, monkeypatch: pytest.MonkeyPatch) -> None:
    def interrupt(cfg: AppConfig) -> StartGGClient:
        raise KeyboardInterrupt

    monkeypatch.setattr(context, "make_client", interrupt)

    result = invoke(env, "leaderboard", SERIES, *PERIOD, "--no-input")

    assert result.exit_code == 130
    assert "Traceback" not in result.output


def test_missing_token_exits_2(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, respx_mock: respx.MockRouter
) -> None:
    config = tmp_path / "runback.toml"
    config.write_text(CONFIG_TOML, encoding="utf-8")
    monkeypatch.delenv("STARTGG_TOKEN", raising=False)
    monkeypatch.chdir(tmp_path)  # no .env here
    route = respx_mock.post(ENDPOINT)

    result = runner.invoke(
        app, ["--config", str(config), "--cache-dir", str(tmp_path), "discover", SERIES]
    )

    assert result.exit_code == 2
    assert "STARTGG_TOKEN" in result.stderr
    assert not route.called


def test_rejected_token_exits_2(env: Env) -> None:
    env.route.mock(return_value=httpx.Response(401, json={}))

    result = invoke(env, "leaderboard", SERIES, *PERIOD, "--no-input")

    assert result.exit_code == 2
    assert "rejected the API token" in result.stderr


def test_api_error_exits_3_without_traceback(env: Env) -> None:
    env.route.mock(return_value=httpx.Response(200, json={"errors": [{"message": "boom"}]}))

    result = invoke(env, "leaderboard", SERIES, *PERIOD, "--no-input")

    assert result.exit_code == 3
    assert "Error: start.gg API error: boom" in result.stderr
    assert "Traceback" not in result.output


def test_verbose_shows_the_traceback(env: Env) -> None:
    env.route.mock(return_value=httpx.Response(200, json={"errors": [{"message": "boom"}]}))

    result = invoke(env, "-v", "leaderboard", SERIES, *PERIOD, "--no-input")

    assert result.exit_code == 3
    assert "Traceback" in result.stderr
    assert "Error: start.gg API error: boom" in result.stderr


def test_prompt_with_closed_stdin_exits_1(env: Env) -> None:
    result = invoke(env, "leaderboard", SERIES, *PERIOD, input="")

    assert result.exit_code == 1
    assert "pass --no-input" in result.stderr


# --- discover / decisions ---------------------------------------------------------------


def test_discover_lists_every_candidate(env: Env) -> None:
    result = invoke(env, "discover", SERIES, *PERIOD, "--no-input")

    assert result.exit_code == 0, result.output
    out = result.stdout
    assert "1 included · 2 needs review · 0 excluded" in out
    for slug in ("tournament/anon-weekly-1", LARGE_SLUG, "tournament/anon-weekly-2"):
        assert slug in out
    assert "owner match" in out
    # Discovery only: no event data is fetched.
    assert not {"EventStandings", "EventSets"} & set(env.router.operations())


def test_discover_prompts_and_decisions_clear_resets(env: Env) -> None:
    result = invoke(env, "discover", SERIES, *PERIOD, input="r\ns\n")

    assert result.exit_code == 0, result.output
    assert "1 included · 1 needs review · 1 excluded" in result.stdout
    listed = invoke(env, "decisions", "list", SERIES)
    assert "1101" in listed.stdout and "reject" in listed.stdout
    assert "1201" not in listed.stdout  # skipped: not saved

    cleared = invoke(env, "decisions", "clear", SERIES)
    assert cleared.exit_code == 0, cleared.output
    assert "Cleared 1 decision(s) and 0 event choice(s)" in cleared.stdout
    assert "No saved decisions" in invoke(env, "decisions", "list", SERIES).stdout


def test_decisions_without_a_cache(tmp_path: Path) -> None:
    args = ["--cache-dir", str(tmp_path / "none"), "decisions"]
    assert "No saved decisions" in runner.invoke(app, [*args, "list", SERIES]).stdout
    assert "No saved decisions" in runner.invoke(app, [*args, "clear", SERIES]).stdout
    assert not (tmp_path / "none").exists()


# --- player / players dupes --------------------------------------------------------------


@pytest.mark.parametrize("query", ["player1", "4001"])
def test_player_breakdown(env: Env, query: str) -> None:
    result = invoke(env, "player", SERIES, query, *PERIOD, "--no-input")

    assert result.exit_code == 0, result.output
    out = result.stdout
    assert "Player1 (ID 4001) · Anon Weekly" in out
    assert "best 1st" in out
    assert "W-L" in out
    for column in ("Date", "Tournament", "Place", "Entrants", "Mult.", "Points"):
        assert column in out
    assert "Anon Weekly" in out


def test_ambiguous_player_without_input_exits_1(env: Env) -> None:
    # Only anon-weekly-1 is scored without input; its four players all contain "player".
    result = invoke(env, "player", SERIES, "player", *PERIOD, "--no-input")

    assert result.exit_code == 1
    assert "matches several players" in result.stderr


def test_ambiguous_player_prompts(env: Env) -> None:
    # Two discovery prompts (skip both), then pick the first matching player.
    result = invoke(env, "player", SERIES, "player", *PERIOD, input="s\ns\n1\n")

    assert result.exit_code == 0, result.output
    assert "Several players match 'player'" in result.stderr
    assert "[a]ccept, [r]eject, [s]kip" in result.stderr
    assert "(ID 40" in result.stdout


def test_unknown_player_exits_1(env: Env) -> None:
    result = invoke(env, "player", SERIES, "nobody", *PERIOD, "--no-input")

    assert result.exit_code == 1
    assert "no player matches 'nobody'" in result.stderr


def test_players_dupes_with_none(env: Env) -> None:
    result = invoke(env, "players", "dupes", SERIES, *PERIOD, "--no-input")

    assert result.exit_code == 0, result.output
    assert "No possible duplicates found." in result.stdout


@pytest.mark.parametrize(
    ("n", "text"),
    [
        (1, "1st"),
        (2, "2nd"),
        (3, "3rd"),
        (4, "4th"),
        (9, "9th"),
        (11, "11th"),
        (12, "12th"),
        (13, "13th"),
        (21, "21st"),
        (22, "22nd"),
        (23, "23rd"),
        (25, "25th"),
        (101, "101st"),
        (111, "111th"),
        (112, "112th"),
        (113, "113th"),
    ],
)
def test_ordinal(n: int, text: str) -> None:
    assert ordinal(n) == text


def test_duplicates_table() -> None:
    console = Console(file=io.StringIO(), width=200)
    groups = [[make_player(id=7, tag="Ace", user_slug=None), make_player(id=3, tag="ace")]]

    print_duplicates(console, groups)

    out = console.file.getvalue()  # type: ignore[attr-defined]
    assert "Ace" in out and "guest" in out and "user/3" in out
    assert "3 = [7]" in out


# --- cache ------------------------------------------------------------------------------


def test_cache_info_and_clear(env: Env) -> None:
    info = invoke(env, "cache", "info")
    assert info.exit_code == 0, info.output
    assert str(env.db) in info.stdout
    assert "tournaments" in info.stdout

    cleared = invoke(env, "cache", "clear")
    assert cleared.exit_code == 0, cleared.output
    assert "Saved decisions are kept" in cleared.stdout


def test_cache_commands_without_a_cache(tmp_path: Path) -> None:
    args = ["--cache-dir", str(tmp_path / "none"), "cache"]
    assert "No cache yet" in runner.invoke(app, [*args, "info"]).stdout
    assert "nothing to clear" in runner.invoke(app, [*args, "clear"]).stdout


# --- progress ---------------------------------------------------------------------------


def test_rich_progress_messages_and_quiet() -> None:
    console = Console(file=io.StringIO())
    progress = RichProgress(console)
    progress.start("Fetching sets", total=2)
    progress.advance()
    progress.message("Fetching tournament tournament/x [1]")
    progress.finish()
    assert "Fetching tournament tournament/x [1]" in console.file.getvalue()  # type: ignore[attr-defined]

    quiet_console = Console(file=io.StringIO())
    quiet = RichProgress(quiet_console, quiet=True)
    quiet.start("Fetching sets")
    quiet.advance()
    quiet.message("hidden")
    quiet.finish()
    assert quiet_console.file.getvalue() == ""  # type: ignore[attr-defined]
