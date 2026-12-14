"""Load and validate config files (SPEC §10, §20) and resolve the time period (SPEC §7)."""

import json
import re
import tomllib
from datetime import date
from pathlib import Path
from string import Template
from typing import Any, Self
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

from runback.core.errors import ConfigError
from runback.core.models import Period

DEFAULT_TIMEZONE = "America/New_York"  # ASSUMPTION (SPEC §7)

DEFAULT_CONFIG_DIR = Path("configs")
SLUG_PATTERN = r"^[a-z0-9]+(-[a-z0-9]+)*$"

DEFAULT_POINTS: dict[int, float] = {
    1: 100,
    2: 80,
    3: 65,
    4: 55,
    5: 45,
    7: 35,
    9: 25,
    13: 18,
    17: 12,
    25: 8,
}


class _Strict(BaseModel):
    # Unknown keys are errors so typos in the config don't silently fall back to defaults.
    model_config = ConfigDict(extra="forbid", frozen=True)


def _check_regex(value: str | None) -> str | None:
    if value is None or value == "":
        return None
    try:
        re.compile(value)
    except re.error as exc:
        raise ValueError(f"invalid regex {value!r}: {exc}") from exc
    return value


def _int_keys(value: Any, what: str) -> Any:
    """TOML table keys are always strings; turn the numeric ones into ints."""
    if not isinstance(value, dict):
        return value  # let pydantic report the type error
    converted: dict[int, Any] = {}
    for key, item in value.items():
        if isinstance(key, int) and not isinstance(key, bool):
            number = key
        else:
            text = str(key).strip()
            if not re.fullmatch(r"\d+", text):
                raise ValueError(f"{what} key {key!r} must be a whole number")
            number = int(text)
        if number < 1:
            raise ValueError(f"{what} key {key!r} must be 1 or more")
        converted[number] = item
    return converted


class Location(_Strict):
    city: str | None = None
    state: str | None = None


class SeasonConfig(_Strict):
    model_config = ConfigDict(extra="forbid", frozen=True, populate_by_name=True)

    from_: date = Field(alias="from")
    to: date

    @model_validator(mode="after")
    def _ordered(self) -> Self:
        if self.from_ > self.to:
            raise ValueError(f"season 'from' ({self.from_}) is after 'to' ({self.to})")
        return self


class SeriesConfig(_Strict):
    display_name: str
    videogame_id: int = Field(gt=0)  # the template writes 0 when it has to be filled in
    search_terms: list[str] = Field(default_factory=list)
    name_regex: str | None = None
    owner_ids: list[int] = Field(default_factory=list)
    league_slug: str = ""
    include_slugs: list[str] = Field(default_factory=list)
    exclude_slugs: list[str] = Field(default_factory=list)
    expected_location: Location | None = None
    online: bool | None = None
    event_name_include: str | None = None
    event_name_exclude: str | None = None
    seasons: dict[str, SeasonConfig] = Field(default_factory=dict)

    @field_validator("name_regex", "event_name_include", "event_name_exclude")
    @classmethod
    def _valid_regex(cls, value: str | None) -> str | None:
        return _check_regex(value)

    @model_validator(mode="after")
    def _has_source(self) -> Self:
        if not (self.search_terms or self.owner_ids or self.league_slug or self.include_slugs):
            raise ValueError(
                "series has no way to find tournaments: "
                "set search_terms, owner_ids, league_slug or include_slugs"
            )
        return self


class DiscoveryWeights(_Strict):
    league: int = 60
    owner: int = 50
    name_regex: int = 35
    keyword_only: int = 10
    location: int = 10
    game_present: int = 5
    wrong_game: int = -100


class DiscoveryConfig(_Strict):
    auto_include_threshold: int = Field(default=70, ge=0, le=100)
    uncertain_threshold: int = Field(default=40, ge=0, le=100)
    weights: DiscoveryWeights = Field(default_factory=DiscoveryWeights)

    @model_validator(mode="after")
    def _thresholds(self) -> Self:
        if self.uncertain_threshold >= self.auto_include_threshold:
            raise ValueError(
                f"uncertain_threshold ({self.uncertain_threshold}) must be below "
                f"auto_include_threshold ({self.auto_include_threshold})"
            )
        return self


class ScoringConfig(_Strict):
    participation_points: float = Field(default=5, ge=0)
    reference_entrants: int = Field(default=16, ge=1)
    exponent: float = Field(default=0.5, ge=0)
    min_multiplier: float = Field(default=0.5, gt=0)
    max_multiplier: float = Field(default=2.0, gt=0)
    head_to_head_tiebreak: bool = True
    points: dict[int, float] = Field(default_factory=lambda: dict(DEFAULT_POINTS))

    @field_validator("points", mode="before")
    @classmethod
    def _point_keys(cls, value: Any) -> Any:
        return _int_keys(value, "placement")

    @field_validator("points")
    @classmethod
    def _point_values(cls, value: dict[int, float]) -> dict[int, float]:
        if not value:
            raise ValueError("needs at least one placement")
        for placement, points in value.items():
            if points < 0:
                raise ValueError(f"points for placement {placement} must not be negative")
        return value

    @model_validator(mode="after")
    def _multiplier_range(self) -> Self:
        if self.min_multiplier > self.max_multiplier:
            raise ValueError(
                f"min_multiplier ({self.min_multiplier}) is above "
                f"max_multiplier ({self.max_multiplier})"
            )
        return self


class ApiConfig(_Strict):
    requests_per_minute: int = Field(default=70, ge=1)


class AppConfig(_Strict):
    timezone: str = DEFAULT_TIMEZONE
    series: dict[str, SeriesConfig] = Field(default_factory=dict, validate_default=True)
    discovery: DiscoveryConfig = Field(default_factory=DiscoveryConfig)
    scoring: ScoringConfig = Field(default_factory=ScoringConfig)
    aliases: dict[int, list[int]] = Field(default_factory=dict)  # canonical id -> other ids
    api: ApiConfig = Field(default_factory=ApiConfig)

    @field_validator("timezone")
    @classmethod
    def _valid_timezone(cls, value: str) -> str:
        try:
            ZoneInfo(value)
        except (ZoneInfoNotFoundError, ValueError) as exc:
            raise ValueError(
                f"unknown timezone {value!r} (use an IANA name like {DEFAULT_TIMEZONE!r})"
            ) from exc
        return value

    @field_validator("series")
    @classmethod
    def _has_series(cls, value: dict[str, SeriesConfig]) -> dict[str, SeriesConfig]:
        if not value:
            raise ValueError("at least one [series.<name>] table is required")
        return value

    @field_validator("aliases", mode="before")
    @classmethod
    def _alias_keys(cls, value: Any) -> Any:
        return _int_keys(value, "player ID")


# --- loading -----------------------------------------------------------------

_KEY_PART = r"""(?:"(?:[^"\\]|\\.)*"|'[^']*'|[A-Za-z0-9_-]+)"""
_HEADER_RE = re.compile(rf"^\s*\[\[?\s*({_KEY_PART}(?:\s*\.\s*{_KEY_PART})*)\s*\]\]?")
_KEY_RE = re.compile(rf"^\s*({_KEY_PART}(?:\s*\.\s*{_KEY_PART})*)\s*=")
_PART_RE = re.compile(_KEY_PART)


def _split_key(dotted: str) -> tuple[str, ...]:
    return tuple(part.strip("\"'") for part in _PART_RE.findall(dotted))


def _key_lines(text: str) -> dict[tuple[str, ...], int]:
    """Map each table/key path in the TOML text to the line it's defined on (best effort)."""
    lines: dict[tuple[str, ...], int] = {}
    table: tuple[str, ...] = ()
    for number, line in enumerate(text.splitlines(), start=1):
        if header := _HEADER_RE.match(line):
            table = _split_key(header.group(1))
            lines.setdefault(table, number)
        elif key := _KEY_RE.match(line):
            lines.setdefault(table + _split_key(key.group(1)), number)
    return lines


def _format_errors(path: Path, exc: ValidationError, text: str) -> str:
    lines = _key_lines(text)
    out = [f"invalid config {path}:"]
    for err in exc.errors():
        loc = tuple(str(part) for part in err["loc"])
        where = ".".join(loc) or "(top level)"
        line = next((lines[loc[:n]] for n in range(len(loc), 0, -1) if loc[:n] in lines), None)
        if line is not None:
            where += f" (line {line})"
        message = err["msg"].removeprefix("Value error, ")
        out.append(f"  - {where}: {message}")
    return "\n".join(out)


def load_config(path: Path) -> AppConfig:
    """Read and validate a config file. Raises ConfigError naming the key and line."""
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError as exc:
        raise ConfigError(
            f"config file not found: {path} (run `runback init SERIES GAME`)"
        ) from exc
    except OSError as exc:
        raise ConfigError(f"cannot read config {path}: {exc}") from exc
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(f"invalid TOML in {path}: {exc}") from exc
    try:
        return AppConfig.model_validate(data)
    except ValidationError as exc:
        raise ConfigError(_format_errors(path, exc, text)) from exc


# --- configs by name (SPEC §20) ------------------------------------------------


def config_name(series: str, game: str) -> str:
    """`<series>-<game>`, the name of a config. Raises ConfigError if either slug is bad."""
    for what, slug in (("series", series), ("game", game)):
        if not re.fullmatch(SLUG_PATTERN, slug):
            raise ConfigError(
                f"invalid {what} {slug!r}: use lowercase letters, digits and single hyphens"
            )
    return f"{series}-{game}"


def config_path(config_dir: Path, name: str) -> Path:
    return config_dir / f"{name}.toml"


def list_configs(config_dir: Path) -> list[str]:
    """Names of the configs in `config_dir`, sorted; empty if the folder doesn't exist."""
    return sorted(p.stem for p in config_dir.glob("*.toml") if p.is_file())


def load_named_config(config_dir: Path, name: str) -> AppConfig:
    """Load `<config_dir>/<name>.toml`, which must hold exactly the series table `name`."""
    available = list_configs(config_dir)
    # Checked against the listing, not the path, so a name only matches with its exact case
    # (Windows paths ignore case) and can't point outside the folder.
    if name not in available:
        raise ConfigError(
            f"no config named {name!r} in {config_dir.as_posix()}/; "
            f"available: {', '.join(available) or 'none yet'}; "
            "create one with: runback init SERIES GAME"
        )
    path = config_path(config_dir, name)
    cfg = load_config(path)
    if list(cfg.series) != [name]:
        found = ", ".join(f"[series.{key}]" for key in cfg.series)
        raise ConfigError(
            f"{path} must hold exactly one series table, [series.{name}]; found: {found}"
        )
    return cfg


def resolve_period(
    cfg: AppConfig,
    series: str,
    from_: date | None,
    to: date | None,
    season: str | None,
    today: date,
) -> Period:
    """Turn CLI period options into a Period in the configured timezone.

    Precedence: --season, else --from/--to, else Jan 1 of `today`'s year through `today`.
    A lone --from runs to `today`; a lone --to starts on Jan 1 of its own year.
    """
    if series not in cfg.series:
        known = ", ".join(sorted(cfg.series))
        raise ConfigError(f"unknown series {series!r}; configured series: {known}")

    if season is not None:
        if from_ is not None or to is not None:
            raise ConfigError("use either --season or --from/--to, not both")
        seasons = cfg.series[series].seasons
        if season not in seasons:
            valid = ", ".join(sorted(seasons)) or "none defined"
            raise ConfigError(f"unknown season {season!r} for series {series!r}; valid: {valid}")
        chosen = seasons[season]
        return Period(start=chosen.from_, end=chosen.to, timezone=cfg.timezone)

    end = to if to is not None else today
    start = from_ if from_ is not None else date(end.year, 1, 1)
    if start > end:
        raise ConfigError(f"--from ({start}) is after --to ({end})")
    return Period(start=start, end=end, timezone=cfg.timezone)


# --- template ----------------------------------------------------------------

# The `$` placeholders are filled in by `render_template`.
TEMPLATE = Template(
    r"""# Runback config. The start.gg API token never goes here: set STARTGG_TOKEN instead.

# Timezone used to read --from/--to dates and season ranges (IANA name).
timezone = "America/New_York"

# Exactly one series per file. Its name must match the file name, and it's what you pass on
# the command line. The search terms, IDs, location and seasons below are examples: replace them.
[series.$name]
display_name = $display_name
videogame_id = $videogame_id
search_terms = ["Weekly Smash"]      # tournament-name searches
name_regex = "^Weekly Smash #\\d+"   # strong signal when a tournament name matches
owner_ids = [161429]                 # start.gg user IDs of the organizers
league_slug = ""                     # optional start.gg league slug
include_slugs = []                   # tournament slugs to always include
exclude_slugs = []                   # tournament slugs to always exclude
expected_location = { city = "New York", state = "NY" }   # optional
online = false                       # optional
event_name_exclude = "Redemption|Amateur"   # regex for side events to skip

# Named date ranges for --season (both ends inclusive).
[series.$name.seasons]
"2026-S1" = { from = "2026-01-01", to = "2026-06-30" }
"2026-S2" = { from = "2026-07-01", to = "2026-12-31" }

[discovery]
auto_include_threshold = 70          # confidence at or above this: included automatically
uncertain_threshold = 40             # between this and auto: ask (must be below auto)
[discovery.weights]
league = 60
owner = 50
name_regex = 35
keyword_only = 10
location = 10
game_present = 5
wrong_game = -100

[scoring]
participation_points = 5
reference_entrants = 16              # entrant count that gets a 1.0 multiplier
exponent = 0.5
min_multiplier = 0.5
max_multiplier = 2.0
head_to_head_tiebreak = true
[scoring.points]
# placement = points
1 = 100
2 = 80
3 = 65
4 = 55
5 = 45
7 = 35
9 = 25
13 = 18
17 = 12
25 = 8

[aliases]
# canonical_player_id = [other_ids...]
# 123456 = [987654]

[api]
requests_per_minute = 70
"""
)


def render_template(name: str, *, display_name: str, videogame_id: int | None) -> str:
    """The commented template for config `name`. Without a game ID, loading it fails until
    the user sets one, rather than scoring some other game.
    """
    if videogame_id is None:
        game = "0                     # SET THIS: your game's start.gg videogame ID"
    else:
        game = f"{videogame_id}  # start.gg videogame ID"
    return TEMPLATE.substitute(
        name=name,
        # A JSON string is also a valid TOML one, so quotes and backslashes are escaped.
        display_name=json.dumps(display_name, ensure_ascii=False),
        videogame_id=game,
    )


def write_template(path: Path, name: str, *, display_name: str, videogame_id: int | None) -> None:
    """Write the template for config `name`, creating its folder if needed.

    Overwrites; callers decide whether that's allowed.
    """
    text = render_template(name, display_name=display_name, videogame_id=videogame_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
