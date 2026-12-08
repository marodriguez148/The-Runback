# PROGRESS

**Next step:** 03 — `docs/steps/03-api-client.md` (05 and 09 also only need 02)

## Status
| Step | Status | Commit |
|---|---|---|
| 01 Scaffold + config | done | |
| 02 Models + protocols | done | |
| 03 API client | todo | |
| 04 Queries, parsing, fixtures | todo | |
| 05 Cache | todo | |
| 06 Data service | todo | |
| 07 Discovery | todo | |
| 08 Event selection | todo | |
| 09 Identity | todo | |
| 10 Scoring | todo | |
| 11 Service + exports | todo | |
| 12 CLI | todo | |
| 13 Polish | todo | |
| 14 H2H core (future) | todo | |
| 15 H2H CLI (future) | todo | |

## Decisions and deviations from the spec
<!-- One line each: "step NN: what changed and why" -->
- step 01: code lives in `Runback/runback-app/` (uv project root), spec in `Runback/runback-spec/`; git repo root is `Runback/`. Run all `uv` commands from `runback-app/`.
- step 01: added `tzdata` dependency: Windows has no system IANA tz database, so `zoneinfo` needs it.
- step 01: all config models use `extra="forbid"` (typos are errors) and are frozen.
- step 01: `SeriesConfig` requires `display_name`, `videogame_id`, and at least one of `search_terms`/`owner_ids`/`league_slug`/`include_slugs`.
- step 01: `resolve_period` partial dates: only `--from` → runs to `today`; only `--to` → starts Jan 1 of `to`'s year. All period/series option errors raise `ConfigError` (CLI exit 1). Unknown series lists configured ones.
- step 01: `Period.contains` raises `ValueError` on naive datetimes.
- step 02: all timestamp fields use `UtcDatetime` (`AwareDatetime` + convert to UTC): naive values are rejected, other zones are normalised to UTC.
- step 02: `Leaderboard` serializes `period` as `{"from","to","timezone"}` (§12) and accepts that shape (or a `Period`) on validation; `Period` itself keeps `start`/`end`.
- step 02: `SetResult.loser_player_id()` raises `ValueError` if the winner is neither player.
- step 01: mypy `strict = true` is global (mypy can't set strict per-module); the required check is still `mypy src/runback/core`. `pydantic.mypy` plugin enabled.

## Contract changes (also reflected in SPEC §18)
<!-- "step NN: Module.function signature changed to ..." -->
- step 01 (addition, no signature change): config helper models `SeasonConfig` (`from_`, alias `from`), `Location`, `DiscoveryWeights`; constants `DEFAULT_TIMEZONE`, `DEFAULT_POINTS`, `TEMPLATE` in `core/config.py`.

- step 02 (addition): `UtcDatetime` type alias in `core/models.py`. Test helpers: `tests/helpers.py::ScriptedPrompter(candidates=, events=, players=)` (per-method answer queues, `.calls`, `.unused()`, raises `AssertionError` when out of answers); `tests/factories.py`: `make_tournament/make_event/make_player/make_players(n, start_id=101)/make_standing/make_set/make_event_data` (fixed default IDs: tournament 1, event 10, players 101+, entrant = player+1000, set 500). Import as `from tests.factories import ...`.

## Confirmed start.gg schema facts
<!-- Field names, enum values, IDs verified against the live API -->

## Known gaps / notes for later
- `resolve_period` doesn't record whether the default (year-to-date) period was used; the CLI (step 12) must say so in output (SPEC §7) by checking that no period flags were passed.
- `runback init` is the only command; global flags (`--config`, `-v`, `-q`) and exit-code mapping come in step 12. `init` exits 1 when the file exists without `--force`.
- Aliases are only type-checked (int keys, list of ints); duplicate/self-referencing alias validation is left to identity (step 09).
- Config error line numbers come from a best-effort TOML line scan (`_key_lines`); missing keys point at their table header.
