# PROGRESS

**Next step:** 04 — `docs/steps/04-queries-parsing-fixtures.md` (05 and 09 also only need 02)

## Status
| Step | Status | Commit |
|---|---|---|
| 01 Scaffold + config | done | |
| 02 Models + protocols | done | |
| 03 API client | done | |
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
- step 03: limiter burst defaults to 5 (`ratelimit.DEFAULT_BURST`, ASSUMPTION): a token bucket allows `burst + rate` per 60 s window, so 70/min + 5 = 75 stays under start.gg's ~80.
- step 03: backoff = equal jitter in [d/2, d], d = min(60, 2·2^(attempt-1)) s → 1-2, 2-4, 4-8, 8-16 s across 5 attempts.
- step 03: `paginate` tracks how many nodes it has yielded and derives `page`/skip from that, so halving `per_page` mid-run (even from an odd size) neither skips nor repeats nodes. It raises `ApiError` if `path` is missing/null in the response (e.g. `event: null`), and treats `totalPages: null` / `nodes: null` as empty.
- step 03: `get_token` reads `.env` from the current directory only (no parent search, no python-dotenv dependency; small built-in parser).
- step 01: mypy `strict = true` is global (mypy can't set strict per-module); the required check is still `mypy src/runback/core`. `pydantic.mypy` plugin enabled.

## Contract changes (also reflected in SPEC §18)
<!-- "step NN: Module.function signature changed to ..." -->
- step 01 (addition, no signature change): config helper models `SeasonConfig` (`from_`, alias `from`), `Location`, `DiscoveryWeights`; constants `DEFAULT_TIMEZONE`, `DEFAULT_POINTS`, `TEMPLATE` in `core/config.py`.

- step 02 (addition): `UtcDatetime` type alias in `core/models.py`. Test helpers: `tests/helpers.py::ScriptedPrompter(candidates=, events=, players=)` (per-method answer queues, `.calls`, `.unused()`, raises `AssertionError` when out of answers); `tests/factories.py`: `make_tournament/make_event/make_player/make_players(n, start_id=101)/make_standing/make_set/make_event_data` (fixed default IDs: tournament 1, event 10, players 101+, entrant = player+1000, set 500). Import as `from tests.factories import ...`.

- step 03 (addition): `errors.ServerError(ApiError)` (5xx after retries) and `errors.NetworkError(ApiError)` (no response after retries); both exit 3 like `ApiError`. `StartGGClient` gains keyword-only `max_attempts=5`, `rng: random.Random | None`, plus `close()` / context manager. `core/api/client.py`: `ENDPOINT`, `HttpxTransport(token, *, url=ENDPOINT, timeout=30.0)` (raises `NetworkError` on transport failure). `core/api/auth.py`: `get_token(env_file: Path | None = None, environ: Mapping[str, str] | None = None) -> str` (raises `AuthError`). `core/api/ratelimit.py`: `TokenBucket(requests_per_minute, *, clock, sleep, burst=5).acquire()`. Test helper `tests/helpers.py::FakeClock` (callable clock; `.sleep` advances it and records `.sleeps`).

## Confirmed start.gg schema facts
<!-- Field names, enum values, IDs verified against the live API -->

## Known gaps / notes for later
- `resolve_period` doesn't record whether the default (year-to-date) period was used; the CLI (step 12) must say so in output (SPEC §7) by checking that no period flags were passed.
- `runback init` is the only command; global flags (`--config`, `-v`, `-q`) and exit-code mapping come in step 12. `init` exits 1 when the file exists without `--force`.
- step 03: the live smoke test (`uv run pytest -m live`, query `currentUser { id }`) hasn't been run yet: no `STARTGG_TOKEN` in the env and `get_token` only looks at `.env` in the cwd (`runback-app/`). `currentUser` with an API token is unverified.
- step 03: the client doesn't log retries; step 12's `-v` may want a hook (e.g. an optional callback) to report them.
- Aliases are only type-checked (int keys, list of ints); duplicate/self-referencing alias validation is left to identity (step 09).
- Config error line numbers come from a best-effort TOML line scan (`_key_lines`); missing keys point at their table header.
