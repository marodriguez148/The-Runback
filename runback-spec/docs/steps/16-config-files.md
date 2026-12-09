# Step 16 — Config files per series and game

**Goal:** one config file per series and game, `configs/<series>-<game>.toml`, chosen by name on the command line (SPEC §20).

**Read:** §20 (all of it), §10, §11, the config part of §18 (`load_config`, config models), and `PROGRESS.md` step 12 notes on the CLI layout (`State`, `open_session`).

**Depends on:** v1 complete (steps 01–13). Built before the head-to-head steps (14–15), so `h2h` gets the new config lookup for free.

## Build
- `core/config.py`: `DEFAULT_CONFIG_DIR`, `SLUG_PATTERN`, `config_name`, `config_path`, `list_configs`, `load_named_config` and the new `write_template(path, name, *, display_name, videogame_id)` per §20.5. `SeriesConfig.videogame_id` must be `> 0`. `load_config(path)` stays as is.
- Template: the §10 template with one `[series.<name>]` table, `display_name` and `videogame_id` filled in (or `videogame_id = 0` with a "set this" comment). Drop the sample `1386`.
- CLI (`cli/app.py`, `cli/context.py`): global `--config-dir` (default `configs`); `--config` becomes optional (`Path | None`, no default) and, when given, wins (§20.3). `open_session` loads with `load_named_config` otherwise. `init SERIES GAME [--videogame-id N] [--display-name TEXT] [--force]` per §20.4; remove `--path`.
- `runback-app/.gitignore`: add `configs/`.
- README: config section around `runback init SERIES GAME`; run everything from `runback-app/` with `.env` there; exports to `output/`; migration note for an existing `runback.toml` (§20.6).
- Update §10, §11 and §18 to match (§20.6), and set §20's status to "done".

## Requirements
- Error messages: missing config lists the available names (or "none yet") and the `runback init` hint; a file whose series table count or name is wrong names the file and what was found.
- `decisions` and `cache` commands stay config-free.
- No change to the cache schema or to how decisions are keyed (they're keyed by the series name, which is now the config name).

## Tests
§20.8. Existing CLI tests keep working: either through `--config` or by moving their config into a `configs/` dir in `tmp_path`; keep at least one test on each path.

## Done when
`runback init up-the-block sf6 --videogame-id 43868` writes `configs/up-the-block-sf6.toml`, `runback leaderboard up-the-block-sf6` loads it without `--config`, `--config` still works, and all checks pass.

## Handoff
Run the end-of-session checklist in `CLAUDE.md`: all checks pass, `PROGRESS.md` updated (set **Next step** to 14, a future feature: confirm with the user before starting), SPEC §18 updated, commit `step 16-config-files: ...`, then stop.

The user's own config (`Runback/runback.toml`, gitignored, not part of the commit) still uses the old layout. Offer to move it to `runback-app/configs/up-the-block-sf6.toml` and rename its table to `[series.up-the-block-sf6]`; ask before doing it.
