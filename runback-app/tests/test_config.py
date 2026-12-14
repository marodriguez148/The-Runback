from datetime import date
from pathlib import Path

import pytest

from runback.core.config import (
    DEFAULT_POINTS,
    AppConfig,
    config_name,
    config_path,
    list_configs,
    load_config,
    load_named_config,
    render_template,
    resolve_period,
    write_template,
)
from runback.core.errors import ConfigError

TEMPLATE = render_template("weekly-smash", display_name="Weekly Smash", videogame_id=1386)
MINIMAL_SERIES = '[series.{name}]\ndisplay_name = "S"\nvideogame_id = 1\nowner_ids = [1]\n'


def _write(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "runback.toml"
    path.write_text(text, encoding="utf-8")
    return path


def _template_with(old: str, new: str) -> str:
    assert old in TEMPLATE, f"template no longer contains {old!r}"
    return TEMPLATE.replace(old, new, 1)


def _line_of(text: str, needle: str) -> int:
    return next(n for n, line in enumerate(text.splitlines(), start=1) if needle in line)


# --- template round-trip -------------------------------------------------------


def test_template_round_trip(tmp_path: Path) -> None:
    path = tmp_path / "runback.toml"
    write_template(path, "weekly-smash", display_name="Weekly Smash", videogame_id=1386)
    cfg = load_config(path)

    assert cfg.timezone == "America/New_York"
    series = cfg.series["weekly-smash"]
    assert series.display_name == "Weekly Smash"
    assert series.videogame_id == 1386
    assert series.name_regex == r"^Weekly Smash #\d+"
    assert series.owner_ids == [161429]
    assert series.expected_location is not None
    assert series.expected_location.city == "New York"
    assert series.seasons["2026-S1"].from_ == date(2026, 1, 1)
    assert series.seasons["2026-S2"].to == date(2026, 12, 31)
    assert cfg.discovery.auto_include_threshold == 70
    assert cfg.discovery.weights.wrong_game == -100
    assert cfg.scoring.points == DEFAULT_POINTS
    assert all(isinstance(k, int) for k in cfg.scoring.points)
    assert cfg.aliases == {}
    assert cfg.api.requests_per_minute == 70


def test_minimal_config_uses_defaults(tmp_path: Path) -> None:
    path = _write(
        tmp_path,
        '[series.s]\ndisplay_name = "S"\nvideogame_id = 1\nsearch_terms = ["S"]\n',
    )
    cfg = load_config(path)
    assert cfg.timezone == "America/New_York"
    assert cfg.scoring.points == DEFAULT_POINTS
    assert cfg.discovery.uncertain_threshold == 40


def test_aliases_keys_become_ints(tmp_path: Path) -> None:
    text = _template_with("# 123456 = [987654]", "123456 = [987654, 555]")
    cfg = load_config(_write(tmp_path, text))
    assert cfg.aliases == {123456: [987654, 555]}


def test_native_toml_dates_in_seasons(tmp_path: Path) -> None:
    text = _template_with('from = "2026-01-01"', "from = 2026-01-01")
    cfg = load_config(_write(tmp_path, text))
    assert cfg.series["weekly-smash"].seasons["2026-S1"].from_ == date(2026, 1, 1)


def test_template_escapes_the_display_name(tmp_path: Path) -> None:
    display_name = 'Pokémon "$name" \\ Weekly'
    path = tmp_path / "s-g.toml"
    write_template(path, "s-g", display_name=display_name, videogame_id=1)
    assert load_config(path).series["s-g"].display_name == display_name


def test_template_without_a_game_id_fails_to_load(tmp_path: Path) -> None:
    path = tmp_path / "new" / "s-g.toml"  # the folder is created
    write_template(path, "s-g", display_name="S", videogame_id=None)
    line = _line_of(path.read_text(encoding="utf-8"), "videogame_id =")
    with pytest.raises(ConfigError) as info:
        load_config(path)
    assert f"series.s-g.videogame_id (line {line}): Input should be greater than 0" in str(
        info.value
    )


# --- configs by name -------------------------------------------------------------


@pytest.mark.parametrize(
    ("series", "game", "name"),
    [
        ("up-the-block", "sf6", "up-the-block-sf6"),
        ("weekly", "t8", "weekly-t8"),
        ("2xko", "2xko", "2xko-2xko"),
    ],
)
def test_config_name(series: str, game: str, name: str) -> None:
    assert config_name(series, game) == name


@pytest.mark.parametrize(
    "bad", ["Weekly", "up the block", "", "-a", "a-", "a--b", "a_b", "../a", "a\n"]
)
def test_config_name_rejects_bad_slugs(bad: str) -> None:
    with pytest.raises(ConfigError, match="invalid series"):
        config_name(bad, "sf6")
    with pytest.raises(ConfigError, match="invalid game"):
        config_name("weekly", bad)


def _write_named(config_dir: Path, name: str, *tables: str) -> Path:
    config_dir.mkdir(exist_ok=True)
    path = config_path(config_dir, name)
    path.write_text("".join(MINIMAL_SERIES.format(name=t) for t in tables), encoding="utf-8")
    return path


def test_list_configs(tmp_path: Path) -> None:
    _write_named(tmp_path, "b-sf6", "b-sf6")
    _write_named(tmp_path, "a-t8", "a-t8")
    (tmp_path / "notes.txt").write_text("", encoding="utf-8")
    (tmp_path / "folder.toml").mkdir()
    assert list_configs(tmp_path) == ["a-t8", "b-sf6"]


def test_list_configs_missing_dir(tmp_path: Path) -> None:
    assert list_configs(tmp_path / "nope") == []


def test_load_named_config(tmp_path: Path) -> None:
    _write_named(tmp_path, "a-sf6", "a-sf6")
    assert list(load_named_config(tmp_path, "a-sf6").series) == ["a-sf6"]


def test_load_named_config_missing_lists_the_available_ones(tmp_path: Path) -> None:
    _write_named(tmp_path, "b-sf6", "b-sf6")
    _write_named(tmp_path, "a-t8", "a-t8")
    with pytest.raises(ConfigError) as info:
        load_named_config(tmp_path, "nope")
    assert str(info.value) == (
        f"no config named 'nope' in {tmp_path.as_posix()}/; available: a-t8, b-sf6; "
        "create one with: runback init SERIES GAME"
    )


@pytest.mark.parametrize("folder", [".", "nope"])
def test_load_named_config_with_none_yet(tmp_path: Path, folder: str) -> None:
    with pytest.raises(ConfigError, match="available: none yet"):
        load_named_config(tmp_path / folder, "a-sf6")


@pytest.mark.parametrize("name", ["A-SF6", "../a-sf6"])
def test_load_named_config_needs_the_exact_name(tmp_path: Path, name: str) -> None:
    # "A-SF6" would open a-sf6.toml on Windows; "../a-sf6" would leave the folder.
    _write_named(tmp_path, "a-sf6", "a-sf6")
    _write_named(tmp_path / "configs", "a-sf6", "a-sf6")
    with pytest.raises(ConfigError, match="no config named"):
        load_named_config(tmp_path / "configs", name)


@pytest.mark.parametrize("tables", [("other",), ("a-sf6", "other")])
def test_load_named_config_wrong_tables(tmp_path: Path, tables: tuple[str, ...]) -> None:
    path = _write_named(tmp_path, "a-sf6", *tables)
    found = ", ".join(f"[series.{t}]" for t in tables)
    with pytest.raises(ConfigError) as info:
        load_named_config(tmp_path, "a-sf6")
    assert str(info.value) == (
        f"{path} must hold exactly one series table, [series.a-sf6]; found: {found}"
    )


def test_load_named_config_without_a_series(tmp_path: Path) -> None:
    path = _write_named(tmp_path, "a-sf6")
    with pytest.raises(ConfigError) as info:
        load_named_config(tmp_path, "a-sf6")
    assert str(path) in str(info.value)
    assert "at least one [series.<name>] table is required" in str(info.value)


def test_load_named_config_keeps_line_errors(tmp_path: Path) -> None:
    path = _write_named(tmp_path, "a-sf6", "a-sf6")
    path.write_text(path.read_text(encoding="utf-8") + 'name_regex = "("\n', encoding="utf-8")
    with pytest.raises(ConfigError, match=r"series.a-sf6.name_regex \(line 5\): invalid regex"):
        load_named_config(tmp_path, "a-sf6")


# --- validation errors ---------------------------------------------------------


def test_missing_file(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="not found"):
        load_config(tmp_path / "nope.toml")


def test_invalid_toml_reports_line(tmp_path: Path) -> None:
    path = _write(tmp_path, 'timezone = "UTC"\n[series.s\n')
    with pytest.raises(ConfigError, match=r"invalid TOML.*line 2"):
        load_config(path)


def test_missing_series(tmp_path: Path) -> None:
    path = _write(tmp_path, 'timezone = "UTC"\n')
    with pytest.raises(ConfigError, match=r"series: at least one \[series.<name>\] table"):
        load_config(path)


def test_series_missing_required_key(tmp_path: Path) -> None:
    text = _template_with('display_name = "Weekly Smash"\n', "")
    with pytest.raises(ConfigError) as info:
        load_config(_write(tmp_path, text))
    header_line = _line_of(text, "[series.weekly-smash]")
    assert f"series.weekly-smash.display_name (line {header_line}): Field required" in str(
        info.value
    )


def test_series_without_any_source(tmp_path: Path) -> None:
    path = _write(tmp_path, '[series.s]\ndisplay_name = "S"\nvideogame_id = 1\n')
    with pytest.raises(ConfigError, match="no way to find tournaments"):
        load_config(path)


def test_bad_regex_names_key_and_line(tmp_path: Path) -> None:
    text = _template_with(r'name_regex = "^Weekly Smash #\\d+"', 'name_regex = "(unclosed"')
    with pytest.raises(ConfigError) as info:
        load_config(_write(tmp_path, text))
    line = _line_of(text, "name_regex =")
    assert f"series.weekly-smash.name_regex (line {line}): invalid regex" in str(info.value)


def test_bad_event_exclude_regex(tmp_path: Path) -> None:
    text = _template_with('"Redemption|Amateur"', '"[bad"')
    with pytest.raises(ConfigError, match=r"event_name_exclude \(line \d+\): invalid regex"):
        load_config(_write(tmp_path, text))


@pytest.mark.parametrize(("uncertain", "auto"), [(70, 70), (80, 70)])
def test_bad_thresholds(tmp_path: Path, uncertain: int, auto: int) -> None:
    text = _template_with("uncertain_threshold = 40", f"uncertain_threshold = {uncertain}")
    text = text.replace("auto_include_threshold = 70", f"auto_include_threshold = {auto}", 1)
    with pytest.raises(ConfigError) as info:
        load_config(_write(tmp_path, text))
    line = _line_of(text, "[discovery]")
    assert f"discovery (line {line}): uncertain_threshold ({uncertain}) must be below" in str(
        info.value
    )


def test_threshold_out_of_range(tmp_path: Path) -> None:
    text = _template_with("auto_include_threshold = 70", "auto_include_threshold = 150")
    with pytest.raises(ConfigError, match=r"discovery.auto_include_threshold \(line \d+\)"):
        load_config(_write(tmp_path, text))


def test_non_numeric_point_key(tmp_path: Path) -> None:
    text = _template_with("25 = 8", "first = 8")
    with pytest.raises(ConfigError) as info:
        load_config(_write(tmp_path, text))
    line = _line_of(text, "[scoring.points]")
    assert f"scoring.points (line {line}): placement key 'first' must be a whole number" in str(
        info.value
    )


def test_zero_point_key(tmp_path: Path) -> None:
    text = _template_with("25 = 8", "0 = 8")
    with pytest.raises(ConfigError, match="placement key '0' must be 1 or more"):
        load_config(_write(tmp_path, text))


def test_negative_points(tmp_path: Path) -> None:
    text = _template_with("25 = 8", "25 = -1")
    with pytest.raises(ConfigError, match="placement 25 must not be negative"):
        load_config(_write(tmp_path, text))


def test_non_numeric_alias_key(tmp_path: Path) -> None:
    text = _template_with("# 123456 = [987654]", "someone = [987654]")
    with pytest.raises(ConfigError, match="player ID key 'someone' must be a whole number"):
        load_config(_write(tmp_path, text))


def test_bad_timezone(tmp_path: Path) -> None:
    text = _template_with('timezone = "America/New_York"', 'timezone = "Mars/Olympus"')
    with pytest.raises(ConfigError) as info:
        load_config(_write(tmp_path, text))
    line = _line_of(text, "timezone =")
    assert f"timezone (line {line}): unknown timezone 'Mars/Olympus'" in str(info.value)


def test_unknown_key_is_rejected(tmp_path: Path) -> None:
    text = _template_with("requests_per_minute = 70", "requests_per_minit = 70")
    with pytest.raises(ConfigError, match=r"api.requests_per_minit \(line \d+\): Extra inputs"):
        load_config(_write(tmp_path, text))


def test_season_from_after_to(tmp_path: Path) -> None:
    text = _template_with('to = "2026-06-30"', 'to = "2025-06-30"')
    with pytest.raises(ConfigError) as info:
        load_config(_write(tmp_path, text))
    line = _line_of(text, '"2026-S1" =')
    assert f"series.weekly-smash.seasons.2026-S1 (line {line}): season 'from'" in str(info.value)


def test_min_multiplier_above_max(tmp_path: Path) -> None:
    text = _template_with("min_multiplier = 0.5", "min_multiplier = 3.0")
    with pytest.raises(ConfigError, match=r"min_multiplier \(3.0\) is above max_multiplier"):
        load_config(_write(tmp_path, text))


def test_reports_every_error_at_once(tmp_path: Path) -> None:
    text = _template_with('timezone = "America/New_York"', 'timezone = "Nowhere"')
    text = text.replace("25 = 8", "x = 8", 1)
    with pytest.raises(ConfigError) as info:
        load_config(_write(tmp_path, text))
    assert "unknown timezone" in str(info.value)
    assert "placement key 'x'" in str(info.value)


# --- resolve_period ------------------------------------------------------------


@pytest.fixture
def cfg(tmp_path: Path) -> AppConfig:
    path = tmp_path / "runback.toml"
    path.write_text(TEMPLATE, encoding="utf-8")
    return load_config(path)


TODAY = date(2026, 12, 8)


def test_period_default_is_year_to_date(cfg: AppConfig) -> None:
    p = resolve_period(cfg, "weekly-smash", None, None, None, TODAY)
    assert (p.start, p.end, p.timezone) == (date(2026, 1, 1), TODAY, "America/New_York")


def test_period_from_and_to(cfg: AppConfig) -> None:
    p = resolve_period(cfg, "weekly-smash", date(2025, 3, 1), date(2025, 4, 1), None, TODAY)
    assert (p.start, p.end) == (date(2025, 3, 1), date(2025, 4, 1))


def test_period_same_day_is_allowed(cfg: AppConfig) -> None:
    p = resolve_period(cfg, "weekly-smash", date(2025, 3, 1), date(2025, 3, 1), None, TODAY)
    assert p.start == p.end


def test_period_only_from_runs_to_today(cfg: AppConfig) -> None:
    p = resolve_period(cfg, "weekly-smash", date(2025, 3, 1), None, None, TODAY)
    assert (p.start, p.end) == (date(2025, 3, 1), TODAY)


def test_period_only_to_starts_jan_1_of_that_year(cfg: AppConfig) -> None:
    p = resolve_period(cfg, "weekly-smash", None, date(2025, 5, 1), None, TODAY)
    assert (p.start, p.end) == (date(2025, 1, 1), date(2025, 5, 1))


def test_period_from_after_to(cfg: AppConfig) -> None:
    with pytest.raises(ConfigError, match="is after"):
        resolve_period(cfg, "weekly-smash", date(2025, 5, 2), date(2025, 5, 1), None, TODAY)


def test_period_from_after_today_without_to(cfg: AppConfig) -> None:
    with pytest.raises(ConfigError, match="is after"):
        resolve_period(cfg, "weekly-smash", date(2027, 1, 1), None, None, TODAY)


def test_period_season(cfg: AppConfig) -> None:
    p = resolve_period(cfg, "weekly-smash", None, None, "2026-S2", TODAY)
    assert (p.start, p.end) == (date(2026, 7, 1), date(2026, 12, 31))


@pytest.mark.parametrize(
    ("from_", "to"), [(date(2026, 1, 1), None), (None, date(2026, 2, 1)), (TODAY, TODAY)]
)
def test_period_season_with_dates_is_rejected(
    cfg: AppConfig, from_: date | None, to: date | None
) -> None:
    with pytest.raises(ConfigError, match="not both"):
        resolve_period(cfg, "weekly-smash", from_, to, "2026-S1", TODAY)


def test_period_unknown_season_lists_valid(cfg: AppConfig) -> None:
    with pytest.raises(ConfigError, match=r"unknown season '2099'.*valid: 2026-S1, 2026-S2"):
        resolve_period(cfg, "weekly-smash", None, None, "2099", TODAY)


def test_period_unknown_season_when_none_defined(tmp_path: Path) -> None:
    path = _write(tmp_path, '[series.s]\ndisplay_name = "S"\nvideogame_id = 1\nowner_ids = [1]\n')
    with pytest.raises(ConfigError, match="valid: none defined"):
        resolve_period(load_config(path), "s", None, None, "S1", TODAY)


def test_period_unknown_series(cfg: AppConfig) -> None:
    with pytest.raises(ConfigError, match=r"unknown series 'other'.*weekly-smash"):
        resolve_period(cfg, "other", None, None, None, TODAY)
