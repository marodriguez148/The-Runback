# PROGRESS

**Next step:** 02 — `docs/steps/02-models-protocols.md`

## Status
| Step | Status | Commit |
|---|---|---|
| 01 Scaffold + config | done | |
| 02 Models + protocols | todo | |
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
- step 01: mypy `strict = true` is global (mypy can't set strict per-module); the required check is still `mypy src/runback/core`. `pydantic.mypy` plugin enabled.

## Contract changes (also reflected in SPEC §18)
<!-- "step NN: Module.function signature changed to ..." -->
- step 01 (addition, no signature change): config helper models `SeasonConfig` (`from_`, alias `from`), `Location`, `DiscoveryWeights`; constants `DEFAULT_TIMEZONE`, `DEFAULT_POINTS`, `TEMPLATE` in `core/config.py`.

## Confirmed start.gg schema facts
<!-- Field names, enum values, IDs verified against the live API -->

## Known gaps / notes for later
- `resolve_period` doesn't record whether the default (year-to-date) period was used; the CLI (step 12) must say so in output (SPEC §7) by checking that no period flags were passed.
- `runback init` is the only command; global flags (`--config`, `-v`, `-q`) and exit-code mapping come in step 12. `init` exits 1 when the file exists without `--force`.
- Aliases are only type-checked (int keys, list of ints); duplicate/self-referencing alias validation is left to identity (step 09).
- Config error line numbers come from a best-effort TOML line scan (`_key_lines`); missing keys point at their table header.
