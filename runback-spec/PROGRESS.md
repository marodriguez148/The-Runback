# PROGRESS

**Next step:** 14 — `docs/steps/14-h2h-core.md` (a future feature: confirm with the user before starting it)

## Status
| Step | Status | Commit |
|---|---|---|
| 01 Scaffold + config | done | |
| 02 Models + protocols | done | |
| 03 API client | done | |
| 04 Queries, parsing, fixtures | done | |
| 05 Cache | done | |
| 06 Data service | done | |
| 07 Discovery | done | |
| 08 Event selection | done | |
| 09 Identity | done | |
| 10 Scoring | done | |
| 11 Service + exports | done | |
| 12 CLI | done | |
| 13 Polish | done | |
| 14 H2H core (future) | todo | |
| 15 H2H CLI (future) | todo | |
| 16 Config files per series/game | done | |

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
- step 04: queries written from the schema reference, then verified live (see below). **All fixtures are hand-written** (`tests/fixtures/README.md`), matching the verified shapes.
- step 04 (updated after step 13): the token is in `runback-app/.env` (moved from the repo root so every command runs from `runback-app/`; SPEC §20.2). `runback` and `get_token()` pick it up from there with no wrapper. Never read or print `.env`.
- step 04: `parse_standing` uses the participant's `gamerTag`/`prefix` (tag at that tournament), falling back to the player's; blank prefix → `None`. `user_slug` comes from `participant.user.slug` (null → guest).
- step 04: `is_singles` = not (`teamRosterSize.maxPlayers > 1`) and `type == 1`; with neither field set it's `True` and the entrant check is the fallback (`parse_standing`/`parse_set` raise `ParseError` on entrants with ≠ 1 participant).
- step 04: `is_dq` = `displayScore` is "DQ" (case/space-insensitive) **or** a slot game score is -1. Negative scores become `None`. Slot 0 = player A, slot 1 = player B.
- step 04: `TournamentSearch` takes the whole `$filter: TournamentPageFilter!` as a variable (callers send only the keys they use), sorted `"startAt asc"`.
- step 04: fixture recorder anonymizes user slugs to `user/anon<N>` instead of dropping them, so linked vs guest is preserved.
- step 05: `clear()` (`runback cache clear`) deletes cached API data only; saved decisions and event choices survive. `clear_decisions(series)` (`runback decisions clear`) clears both decisions and event choices for that series (SPEC §11 says it resets "discovery/event choices").
- step 05: the final flag lives in `fetch_log(event_id, final, fetched_at)`. `mark_event_final` raises `ValueError` unless the event is cached with state COMPLETED (enforces §13 in storage).
- step 05: foreign keys only on cached data: events→tournaments, entrants/standings/sets/fetch_log→events (`ON DELETE CASCADE`). None to players, none on decision tables. Upserts use `ON CONFLICT DO UPDATE` (not `INSERT OR REPLACE`, which would cascade-delete children).
- step 05: timestamps stored as ISO-8601 UTC text, bools as 0/1; table columns are named after model fields. Search-cache entries at exactly `max_age` still count as fresh.
- step 05: `upsert_standings` also writes the `entrants` table (id, event_id, player_id; raw = `raw_standing["entrant"]`).
- step 05: `.gitignore` also ignores `*.db-wal` / `*.db-shm` (WAL side files).
- step 06: tournament lookups are cached in `search_cache` under `<kind>:<sorted JSON of args>` keys: `search` (filters + period), `league` (slug + period), `slug`, `events` (tournament_id → all its event IDs). TTL `DEFAULT_SEARCH_TTL` = 12h, keyword `search_ttl` (not yet a config key). Only period-filtered IDs are stored. A hit whose tournaments/events are no longer cached (e.g. after `cache clear`) counts as a miss; "slug not found" is never cached.
- step 06: API date filter is local midnight of `period.start` − 1 day to local midnight after `period.end` + 1 day (Unix s); the exact period is then applied with `Period.contains(start_at)`. Out-of-period tournaments aren't stored.
- step 06: `refresh=True` bypasses the caches, but each lookup key / event is fetched at most once per `DataService` instance (later calls use what that instance just stored).
- step 06: `get_events(tid)` needs the tournament already cached (it queries by slug); `ValueError` otherwise. `league_tournaments` stores the league's events but doesn't write the `events` key (it's a partial list), so `get_events` still fetches the full list.
- step 06: `get_event_data` fetch path: standings fetched and parsed first (team events raise `ParseError` before sets are fetched), placeholder sets skipped (`is_placeholder_set`), then `delete_event_results` → upsert players/standings/sets → `mark_event_final` if `event.state == "COMPLETED"`. The caller's tournament/event are upserted (without raw) only if not cached or different. Player `raw_json` = the standing's participant object.
- step 07: signals (`core/discovery/signals.py`) score as follows. Owner: `t.owner_id in owner_ids` (checked on the tournament, not the source). Name regex: `re.search` (users anchor with `^`, `(?i)` for case). Keyword-only: found by search **and** no league/owner/regex signal fired. Location: compare only configured `city`/`state` fields the tournament also has (case/space-insensitive); all must match → +location, else 0 with a "location mismatch (...)" reason. Game: any event with the series' game → +game_present; events but none for the game → wrong_game; no events → 0, "no events listed".
- step 07: ASSUMPTION: `online` has no weight of its own; a mismatch with the tournament's `is_online` costs `-weights.location`, a match adds nothing. No new config key.
- step 07: thresholds are inclusive lower bounds (`>= auto_include` → include, `>= uncertain` → uncertain). Overrides keep the computed confidence and put their reason first: "excluded by config", "included by config", "accepted/rejected earlier (saved decision)", "accepted/rejected by user".
- step 07: slugs in `include_slugs`/`exclude_slugs` are compared case-insensitively with or without the `tournament/` prefix. An include slug start.gg doesn't know raises `ConfigError`; one outside the period is silently dropped.
- step 07: saved decisions apply to any candidate not listed in config slugs (they also override auto-include/exclude scores). `discover` calls `data.get_events` for every candidate (needed for the game signal), including config-excluded ones. A prompter answer other than accept/reject/skip raises `ValueError`.
- step 08: added `SeriesConfig.event_name_include` (§6 lists it but step 01 only had `event_name_exclude`); same validation, not in the `init` template. Both filters use `re.search` with `re.IGNORECASE`; include must match, exclude must not.
- step 08: `select_event` returns `EventSelection` (see contract changes). Filter order for the skip reason: game → singles → name filters → COMPLETED; the first filter that leaves nothing names the reason. Unfinished events are listed in the reason with their state.
- step 08: a saved event choice that's no longer eligible is ignored (prompt again, or needs review). A user skip (`choose_event` → `None`) saves nothing. A `choose_event` answer outside the eligible list raises `ValueError`.
- step 08: the §6 singles fallback (every entrant has one participant) isn't applied here: `select_event` only sees `Event`s. `parse_event` already treats events with no `type`/`teamRosterSize` as singles, and `parse_standing` raises `ParseError` on multi-participant entrants, so a mislabelled team event fails at fetch time.
- step 09: alias chains resolve to the root (`A=[B]`, `B=[C]` → C and B map to A). `ConfigError` for an ID under two canonicals, a self-alias, or a cycle; the same ID repeated in one list is allowed. Validation happens in `IdentityResolver.__init__`, not config loading.
- step 09: `display_tag` uses `Player.tag` of the latest `(time, Player)` entry whose ID shares the canonical ID; ties → later list entry; no matching entry → `ValueError`.
- step 09: tag comparison (`normalize_tag`) uses `casefold`, trim, whitespace collapse, for both `find_duplicates` and `find_players`. Both dedupe players by ID (first wins). `find_players`: ASCII-digit query → ID match only; blank query → `[]`. Duplicate groups are ordered by normalized tag; members guests first, then by ID.
- step 10: `base_points` for a placement not in the table uses the nearest **worse** listed placement (6 → 7's points); worse than every row → `participation_points`; placement < 1 → `ValueError`.
- step 10: fully DQ'd = had at least one set and was DQ'd from all of them. A player is DQ'd from a DQ set unless they won it; a DQ set with no winner counts against both. Advancing through an opponent's DQ isn't being DQ'd. `num_entrants` = distinct standings players minus fully DQ'd (the API's `Event.num_entrants` is ignored).
- step 10: W-L counts sets with a winner and `is_dq` false, by canonical ID; a set between two aliases of one player is skipped. If two aliases both placed at one event, only the better placement counts (one result, one attendance).
- step 10: tiebreak details: no sets (`win_rate None`) compares as 0%; points compare at 9 decimals (`tiebreak.POINTS_PRECISION`) so float-sum noise still ties (stored totals stay unrounded, summed with `math.fsum`). Head-to-head applies only to a group of exactly two after steps 1-3; a three-way tie split by best placement doesn't re-apply it. Shared ranks list players by `(normalize_tag(tag), tag, player_id)`.
- step 10: event time = `event.start_at`, falling back to `tournament.start_at`; used for `EventResult.date` (local date), result order within a row, and `display_tag`. Passing the same event twice raises `ValueError`.
- step 11: event-selection outcomes: "skipped" → `excluded`, "needs_review" → `needs_review`; the candidate's status changes to match and the selection reason goes first in its `reasons`. Lists stay in start order.
- step 11: `Leaderboard.excluded` / `needs_review` entries are `{"slug", "reason"}`, reason = `"; ".join(reasons) + " (confidence N)"` (`"no signals"` when empty). `excluded` includes every discovery-excluded candidate (low score, config, user/saved reject).
- step 11: `IncludedTournament.num_entrants`/`multiplier` use the scored entrant count (minus fully DQ'd), same as the per-player results. `scoring_config` = `cfg.scoring.model_dump(mode="json")` (points keys become strings).
- step 11: export rounding (`core/export/rounding.py`): points, base points and multipliers to 2 places; `win_rate` stays a fraction rounded to **4** places (= 2 decimals of a percent). CSV writes numbers as `%.2f`, `Win%` as a percentage (`66.67`), blank when the player has no sets. Line endings are `\n`.
- step 11: CSV header: `Rank,Player,Points,Events,Best,W-L,Win%,player_id` (Rank = `rank_display`). Detail CSV: `rank,player_id,tag,event_id,tournament_slug,tournament_name,date,placement,num_entrants,base_points,multiplier,points`, players in rank order, results in date order.
- step 11: a `ParseError` from fetching one tournament's event (e.g. a mislabelled team event) still aborts the whole run; it isn't turned into needs-review.
- step 12: CLI layout: `cli/app.py` (commands), `cli/context.py` (`State` = global options + `out`/`err` rich consoles; `PeriodArgs`; `open_session(state, series, period_args, *, no_input, refresh)` → `Session(cfg, series, period, default_period, repo, data, progress, prompter)`; `make_client(cfg)`; `open_repo(path)`; module `PAGE_SIZES`), `cli/errors.py` (`UsageError(RunbackError)`, `exit_code`, `exit_on_error`), `cli/prompts.py` (`TerminalPrompter`), `cli/render.py` (tables, `RichProgress`). Tests patch `context.make_client` and `context.PAGE_SIZES`.
- step 12: global flags `--config` (default `runback.toml`), `--cache-dir`, `-v`, `-q`. Exit codes: `AuthError` 2, `ApiError` (incl. `ParseError`) 3, any other `RunbackError` (`ConfigError`, `CacheError`, CLI `UsageError`) 1. Message `Error: ...` in red on stderr; traceback only with `-v`. Non-Runback exceptions are bugs and propagate.
- step 12: prompts, progress and status notes go to **stderr**; stdout carries only the table / CSV / JSON. Progress bars are transient, one per paginated fetch, and drawn only when stderr is a terminal. `-q` hides bars, messages and notes (not errors or prompts). A prompt hitting EOF on stdin → exit 1 "pass --no-input".
- step 12: `leaderboard`: `--output` needs csv/json; `--detail` needs `--format csv --output PATH` and writes `<stem>_detail.csv` beside it; output folder must exist. All checked before fetching (exit 1). Files are written with `
` line endings. `--top N` keeps rows with `rank <= N` (ties at the cut stay), applied to every format. Default period → note in the table header, or on stderr for csv/json.
- step 12: `discover` shows discovery only (no event selection), included → needs review → excluded. `player` and `players dupes` accept `--no-input` too (not in §11). `player` runs `load_event_data` + `build_leaderboard` itself (not `run_leaderboard`, which would prompt again for skipped candidates); matches are merged by canonical ID, the newest event's tag wins; ambiguous + `--no-input` → exit 1; a found player with no scored results → message, exit 0. `decisions`/`cache` commands don't read the config and don't create a cache that doesn't exist.
- step 12: loguru's `-v` sink looks up `sys.stderr` on every write, so rich's live-display redirect prints logs above the progress bar instead of through it.
- step 13: click usage errors (unknown option/command, missing argument, bad value, bare `runback` / `runback players` showing help) exit **1**, not click's 2, so 2 stays token-only (§11). Done by `cli/errors.py::RunbackGroup` (root `typer.Typer(cls=...)`), which sets `exit_code = 1` on any click `UsageError` from its `make_context`/`invoke`. Typer 0.29 vendors click as private `typer._click` (no `click` package installed), so `UsageError`/`Context` are imported from there; recheck on Typer upgrades.
- step 13: Ctrl-C needed no code: Typer 0.29 turns `KeyboardInterrupt` into exit **130** with no traceback (`test_ctrl_c_exits_130_without_traceback`).
- step 13: README rewritten for users (token, config walkthrough incl. finding `owner_ids`/`videogame_id` via a `tournament(slug){ owner{id} events{name videogame{id}} }` query, commands, discovery, scoring, cache, dev/live tests). Added `Runback/.github/workflows/ci.yml` (uv, Python 3.12: ruff, format check, mypy core, pytest with `--cov-fail-under=90`). Core coverage was already 98% before this step; tests and mypy core also pass on 3.12 locally.
- step 16: `load_named_config` matches the name against `list_configs`, not the path, so names are case-sensitive on Windows too and can't leave the folder. A file with no series table gives `load_config`'s own "at least one [series.<name>] table" error.
- step 16: the template's other sample values (search terms, name regex, owner ID, location, seasons) are kept as in §10, with a comment saying to replace them; only the table name, `display_name` and `videogame_id` are filled in. `display_name` is written escaped.
- step 16: `init` now reports errors like the other commands (`Error: ...` via `exit_on_error`; unwritable folder → exit 1), and `--videogame-id` must be ≥ 1. It ignores `--config`. `load_config`'s missing-file hint now says `runback init SERIES GAME`.
- step 01: mypy `strict = true` is global (mypy can't set strict per-module); the required check is still `mypy src/runback/core`. `pydantic.mypy` plugin enabled.

## Contract changes (also reflected in SPEC §18)
<!-- "step NN: Module.function signature changed to ..." -->
- step 01 (addition, no signature change): config helper models `SeasonConfig` (`from_`, alias `from`), `Location`, `DiscoveryWeights`; constants `DEFAULT_TIMEZONE`, `DEFAULT_POINTS`, `TEMPLATE` in `core/config.py`.

- step 02 (addition): `UtcDatetime` type alias in `core/models.py`. Test helpers: `tests/helpers.py::ScriptedPrompter(candidates=, events=, players=)` (per-method answer queues, `.calls`, `.unused()`, raises `AssertionError` when out of answers); `tests/factories.py`: `make_tournament/make_event/make_player/make_players(n, start_id=101)/make_standing/make_set/make_event_data` (fixed default IDs: tournament 1, event 10, players 101+, entrant = player+1000, set 500). Import as `from tests.factories import ...`.

- step 04 (addition): `errors.ParseError(ApiError)` (raw object can't become a model; exit 3). `core/api/parse.py` also exports `is_singles_event(raw) -> bool`, `entrant_player_ids(entrant) -> list[int]`, `SINGLES_EVENT_TYPE = 1`. Parsers take `dict[str, Any]`. `core/api/queries.py`: `TOURNAMENT_SEARCH` (vars `filter`), `TOURNAMENT_BY_SLUG` (`slug`), `LEAGUE_EVENTS` (`slug`), `EVENT_STANDINGS` / `EVENT_SETS` (`eventId`), each paginated one with a `*_PATH` for `paginate`, and default page sizes `STANDINGS_PER_PAGE=100`, `SETS_PER_PAGE=40`, `TOURNAMENTS_PER_PAGE=50`, `LEAGUE_EVENTS_PER_PAGE=50`.

- step 05: `Repository` details (SPEC §18.3 updated): every upsert is `(models: Sequence, raw: Sequence[dict] | None = None)` (raw was required for tournaments in the spec; now optional everywhere, length must match → `ValueError`); `get_players(ids: Iterable[int]) -> dict[int, Player]` (missing IDs omitted); keyword-only `clock: Callable[[], datetime]` (aware UTC) for search-cache tests; `close()` / context manager; `info()` → `{"path", "size_bytes", "counts": {table: rows}}`. New `core/storage/db.py`: `MEMORY`, `default_db_path(cache_dir=None)`, `connect`, `transaction`, `migrate`, `schema_version`, `MIGRATIONS` (append-only list of statement lists). New `errors.CacheError(RunbackError)` (db schema newer than code).

- step 06: `DataService.__init__` gains keyword-only `search_ttl: timedelta = DEFAULT_SEARCH_TTL` and `page_sizes: PageSizes | None = None` (`fetch.PageSizes(standings, sets, tournaments, league_events)`, defaults from `queries`); `progress` defaults to a shared `NullProgress`. `fetch.COMPLETED = "COMPLETED"`. New `parse.is_placeholder_set(raw) -> bool` and `Repository.delete_event_results(event_id)` (drops standings, entrants, sets and the final flag). Test helpers live in `tests/test_fetch.py` (`Router` serves several fixtures at once by slug/eventId; `RecordingProgress`).

- step 07 (addition, no signature change): `core/discovery/signals.py` with one function per signal returning `Signal = tuple[int, str | None]` and source constants `SOURCE_SEARCH/OWNER/LEAGUE/INCLUDE` (`"search"`, `"owner"`, `"league"`, `"include"`). `discover` raises `ConfigError` for an unknown include slug. Test helper: `tests/test_discovery.py::FakeData` (stub `DataService`, records calls).

- step 08: `select_event(...) -> EventSelection` (was `Event | None`). `core/discovery/events.py::EventSelection(status: "selected"|"skipped"|"needs_review", event: Event | None, reason: str | None)`, frozen, `event` set exactly when selected. Reason constants `NO_GAME_EVENT`, `NO_SINGLES_EVENT`, `NO_NAME_MATCH`, `NO_COMPLETED_EVENT`, `MULTIPLE_EVENTS`, `MULTIPLE_EVENTS_SKIPPED`. Step 11 should report "skipped" tournaments as skipped (with reason) and "needs_review" ones under needs review.

- step 09: `find_duplicates(players, *, resolver: IdentityResolver | None = None)`: the resolver supplies canonical IDs (without it, each ID is its own), so groups already merged by aliases drop out. New `identity.normalize_tag(tag) -> str`.

- step 10: `build_leaderboard` gains keyword-only `timezone: str = DEFAULT_TIMEZONE` (for `EventResult.date`); step 11 must pass `cfg.timezone`. New `core/scoring/tiebreak.py`: `rank_rows(rows, set_wins, *, head_to_head)`, `primary_key(row)`, `SetWins`, `POINTS_PRECISION`. Tests: `tests/test_points.py`, `tests/test_tiebreak.py` (`row(...)` helper builds unranked `LeaderboardRow`s), `tests/test_leaderboard.py` (`event(n, {player: placement}, sets)` helper; worked example).

- step 11: `run_leaderboard` gains keyword-only `clock: Callable[[], datetime]` (aware UTC; sets `generated_at`). It builds `IdentityResolver(cfg.aliases)` before any fetching. `load_event_data(cfg, series, period, data, repo, prompter, progress)` returns event data aligned 1:1 with the returned `DiscoveryResult.included`; unknown series → `ConfigError`; it only calls `progress.message` (one line per tournament moved out of included). New `scoring.points.scored_entrants(ed) -> int`. New `core/export/rounding.py` (`round_points`, `round_win_rate`) and `csv_export.COLUMNS` / `DETAIL_COLUMNS`. Tests: `tests/helpers.py::Router` (moved from `test_fetch.py`); `tests/conftest.py` adds `pytest --update-golden` and a `golden(name, text)` fixture; golden files in `tests/golden/`.

- step 03 (addition): `errors.ServerError(ApiError)` (5xx after retries) and `errors.NetworkError(ApiError)` (no response after retries); both exit 3 like `ApiError`. `StartGGClient` gains keyword-only `max_attempts=5`, `rng: random.Random | None`, plus `close()` / context manager. `core/api/client.py`: `ENDPOINT`, `HttpxTransport(token, *, url=ENDPOINT, timeout=30.0)` (raises `NetworkError` on transport failure). `core/api/auth.py`: `get_token(env_file: Path | None = None, environ: Mapping[str, str] | None = None) -> str` (raises `AuthError`). `core/api/ratelimit.py`: `TokenBucket(requests_per_minute, *, clock, sleep, burst=5).acquire()`. Test helper `tests/helpers.py::FakeClock` (callable clock; `.sleep` advances it and records `.sleeps`).

- step 16: `core/config.py` gains `DEFAULT_CONFIG_DIR`, `SLUG_PATTERN`, `config_name`, `config_path`, `list_configs`, `load_named_config`, and `render_template(name, *, display_name, videogame_id) -> str` (not in §20.5; the text `write_template` writes). `write_template(path, name, *, display_name, videogame_id)` replaces `write_template(path)`. `TEMPLATE` is now a `string.Template`, not a `str`. CLI `State`: `config_path: Path | None`, new `config_dir: Path`. `tests/test_cli.py::Env` has `config_dir` instead of `config`.

## Confirmed start.gg schema facts
<!-- Field names, enum values, IDs verified against the live API -->
Verified live on 2026-12-08 (step 04: schema introspection of every type/field the queries use, plus `uv run pytest -m live` and a probe over 25 past Ultimate "weekly" tournaments):
- All fields in `queries.py` exist: `Tournament id slug name startAt endAt city addrState isOnline numAttendees owner{id} events`; `Event id name slug state numEntrants startAt type teamRosterSize{minPlayers maxPlayers} videogame{id} standings sets`; `Participant gamerTag prefix player user`; `User slug`; `Standing placement entrant stats{score{value}}`; `Set id state completedAt fullRoundText winnerId displayScore slots{entrant standing}`; `League id events(query: LeagueEventsQuery)`; `TournamentPageFilter name ownerId afterDate beforeDate videogameIds past`. All five queries run without GraphQL errors (`LeagueEvents` only checked with a nonexistent slug → `league: null`).
- `currentUser { id }` works with an API token.
- `Event.type`: singles = 1 (`teamRosterSize` null); doubles/teams = 5 with `teamRosterSize.maxPlayers` 2. 45 singles / 8 type-5 events seen, no exceptions.
- `ActivityState` values seen: `CREATED`, `ACTIVE`, `COMPLETED` (docs also list `QUEUED CALLED READY INVALID`).
- DQ: 25 of 344 sets; every one had both `displayScore == "DQ"` and the DQ'd slot's score `-1`. No other negative scores.
- `Set.state` is 3 for completed sets. `event.sets` on COMPLETED events returned no byes/placeholder slots and no preview IDs; every singles entrant had exactly 1 participant.
- Timestamps are Unix seconds. IDs come back as ints.
- Not yet seen live: preview sets (`preview_...` IDs) in unstarted/active events, and a populated league.

## Known gaps / notes for later
- The README's example `leaderboard` table still shows Best as `1`, `2`; the console now prints `1st`, `2nd`.
- step 12: the prompt shows `Tournament.num_attendees` as "Entrants" (`Candidate` has no event entrant count). Box-drawing tables rendered fine when stdout was redirected in PowerShell; not tested on a legacy cp1252 console.
- step 03: the live smoke test now passes (run in step 04 via the token wrapper above).
- Logging (added outside the step plan): core logs through loguru (`from loguru import logger`); `runback/__init__.py` disables the `runback` namespace so core stays silent by default. `runback -v` (`cli/log.py::setup_logging`) enables it at DEBUG to stderr. Logged: each API request (operation + variables, never the token), retries with backoff, page-size cuts, lookup-cache hit/miss, event cache vs fetch, migrations, token source, each discovery decision. Tests: `tests/conftest.py` `logs` fixture collects `"LEVEL message"` strings; an autouse fixture resets loguru after each test. Step 12 added `-q`, tracebacks on `-v`, and the progress-safe log sink.
- Aliases are only type-checked at config load; conflicts/cycles raise `ConfigError` when `IdentityResolver` is built (step 09). Step 11/12 should build it early so the error surfaces before any fetching.
- step 04: fixtures are still hand-written; recording real ones (`scripts/record_fixtures.py`) is optional. `LeagueEvents` hasn't been run against a real league.
- step 04: `parse_set` raises `ParseError` for preview sets (non-numeric ID), byes/placeholders (≠ 2 slot entrants) and team entrants. The data service (step 06) must skip/handle those rather than crash; unfinished events can contain preview sets.
- step 04: the singles fallback (every entrant has one participant) is not applied by `parse_event`; step 08 can use `parse.entrant_player_ids(entrant)` on standings.
- step 04: test helpers: `tests/helpers.py::FIXTURES_DIR`, `load_fixture(name, file)`, `fixture_nodes(name, prefix)`, `FixtureServer(name)` (respx side effect; `.requests` records `(operation, variables)`).
- step 05: upserts never delete stale rows, so `get_standings`/`get_sets` for a non-final event may include rows from an earlier fetch (e.g. dropped entrants). Step 06 should serve only final events from the cache and always refetch others.
- step 06: cached `EventData.players` carry each player's latest-fetched tag (the `players` table is global), while a fresh fetch carries the tag used at that event. If step 09's `display_tag` needs per-event tags for cached events, re-read them from `standings.raw_json` (`entrant.participants[0].gamerTag`/`prefix`).
- step 06: the search TTL isn't in the config file yet (step 12 didn't add one); a later step could add a key and pass `search_ttl`.
- step 07: `DiscoveryResult` has no "include slug not found" or per-candidate source list; the CLI (step 12) shows `Candidate.reasons` only. Prompted candidates lack event/entrant counts in `Candidate`; step 12's prompt may want to look them up (SPEC §5.4 asks for entrants).
- step 11: `to_json`/`to_csv`/`to_detail_csv` return strings; the CLI writes the files (step 12). The `small`/`large` fixtures need different page sizes, so `tests/test_service.py` caches `large` first with its own `DataService`.
- Config error line numbers come from a best-effort TOML line scan (`_key_lines`); missing keys point at their table header.
