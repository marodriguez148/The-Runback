# Runback — start.gg Series Leaderboard — Project Spec (v1)

> This spec is written for Claude Code. **Don't read it all at once.** The build is split into small steps in `docs/steps/`, and each step file names the sections of this spec it needs. Follow the session workflow in `CLAUDE.md`. §18 (Contracts) is the shared interface every step builds against, so later steps can rely on it instead of reading earlier code. Where a detail is marked **ASSUMPTION**, use it as the default but keep it configurable. Don't trust the GraphQL field names below without checking: verify each query against the live schema (API explorer or introspection) before you build on it.

---

## 1. Summary

A Python command-line tool that:

1. finds every tournament in a named **tournament series** on start.gg (for example, a weekly local) within a **time period**,
2. pulls the **singles** results for **one game** from each of those tournaments,
3. scores players with **placement points scaled by bracket size**, breaking ties on **set win/loss record**,
4. prints a **leaderboard** to the console (the default) or exports it as **CSV** or **JSON**.

v1 is CLI only. A GUI is planned for later, so the core logic must be a library with no CLI dependencies (§3).

## 2. Goals and non-goals

**Goals (v1)**
- Find the tournaments in a series reliably by combining several signals, ranked by how much each one can be trusted (§5).
- Ask the user to confirm uncertain matches, and remember the answers between runs.
- Scoring is deterministic and configurable, and every number can be explained (a per-player breakdown).
- Cache data locally in SQLite so repeat runs are fast and stay within the API rate limit.
- Output to console (default), CSV and JSON.
- High test coverage, with no live API calls in the default test run.

**Non-goals (v1)**
- GUI (but the architecture must make one easy to add).
- Doubles or team events, more than one game per leaderboard, or Elo/Glicko ratings.
- Writing anything back to start.gg (read-only).
- Hosting the leaderboard on the web.

## 3. Tech stack and architecture

| Concern | Choice |
|---|---|
| Python | 3.12+ |
| Packaging / env | `uv`, `pyproject.toml`, src layout |
| CLI | Typer |
| HTTP | `httpx` (sync is fine for v1; keep the client behind an interface so async can come later) |
| Models / validation | Pydantic v2 |
| Console output | `rich` |
| Config | TOML (stdlib `tomllib`) |
| Cache | SQLite (stdlib `sqlite3`) |
| Data dir | `platformdirs` |
| Testing | `pytest`, `respx` (httpx mocking), `pytest-cov` |
| Lint / types | `ruff`, `mypy` (strict on the core package) |

**Package layout**

```
src/runback/
  core/                 # NO typer/rich imports anywhere in core
    config.py           # load + validate TOML into Pydantic models
    models.py           # Tournament, Event, Entrant, Player, SetResult, Standing, LeaderboardRow...
    api/
      client.py         # GraphQL transport, auth, rate limiter, retries, pagination
      queries.py        # .graphql strings or constants
      ratelimit.py
      parse.py          # raw GraphQL dicts -> models
    discovery/
      signals.py        # one class per signal (§5)
      matcher.py        # combine signals -> confidence + reasons
      decisions.py      # saved accept/reject decisions
    fetch.py            # orchestrates API + cache for events, standings, sets
    storage/
      db.py             # SQLite connection, schema, migrations
      repo.py           # read/write functions
    scoring/
      points.py         # placement table + entrant multiplier
      tiebreak.py
      leaderboard.py    # build ranked rows + per-player breakdown
    identity.py         # player ID resolution, aliases, duplicate detection
    service.py          # orchestration: run_leaderboard(...) used by the CLI (and a future GUI)
    h2h.py              # FUTURE (§19): head-to-head stats
    export/
      csv_export.py
      json_export.py
    progress.py         # callback protocol for progress/prompt events (GUI-friendly)
  cli/
    app.py              # Typer commands; thin layer over core
    render.py           # rich tables
    prompts.py          # interactive confirmation
tests/
```

**Rules that keep a future GUI possible**
- Core functions return data models and never print or read stdin.
- Anything that needs the user (such as confirming a match) goes through a `Prompter` protocol that core receives as an argument. The CLI implements it with terminal prompts; a GUI would implement it with dialogs; tests implement it with a stub.
- Long operations report progress through a `ProgressReporter` protocol (start/advance/finish/message).
- Keep functions pure where you can (scoring especially) so they're easy to test.

## 4. start.gg API facts to build around

- GraphQL endpoint: `POST https://api.start.gg/gql/alpha`, auth `Authorization: Bearer <token>`.
- Rate limit: about **80 requests per 60 seconds** per token. Over the limit, the body carries the message `Rate limit exceeded - api-token`.
- Complexity limit: no more than **1000 objects** per response. Over it, you get an error like `Query complexity too high...`.
- Errors can come back with HTTP 200, so always check the GraphQL `errors` array and the `success: false` form as well as HTTP status.
- The `tournaments(query: {filter: {...}})` filter supports (verify): `name`, `ownerId`, `afterDate`, `beforeDate`, `videogameIds`, `past`, plus pagination (`page`, `perPage`).
- `ownerId` only returns tournaments that user **created**, not ones they were just an admin on. So the owner signal can miss events made by a co-organizer (that's why `owner_ids` is a list).
- Placements come from `event.standings`. Set results come from `event.sets` (paginated).
- Tokens are created in the start.gg developer settings and expire.

**Client requirements**
- Token from the `STARTGG_TOKEN` env var (allow a `.env` file). Never log it or write it to the cache or output. Fail with a clear message if it's missing.
- Client-side token-bucket limiter, default **70 requests/60 s** (configurable) to leave headroom.
- Retry with exponential backoff and jitter on rate-limit errors, 429, 5xx and network errors (max 5 attempts). Never retry other GraphQL errors.
- **Adaptive page size**: if you hit a complexity error, halve `perPage` and retry that page. Start with sensible defaults (for example standings 100, sets 40) and tune them.
- A generic paginator that follows `pageInfo.totalPages`.

## 5. Series discovery (multi-signal, ranked)

The user asked for *every* identification method, ranked by reliability, combined to find the series accurately. Each signal returns a score contribution plus a human-readable reason.

### 5.1 Signals, from strongest to weakest

| Rank | Signal | Config key | Effect |
|---|---|---|---|
| 1 | **Explicit exclude** | `exclude_slugs` | Always excluded. Overrides everything. |
| 2 | **Explicit include** | `include_slugs` | Always included (still filtered by date range). |
| 3 | **Saved user decision** | (cache) | A previously confirmed accept or reject is reused. |
| 4 | **League membership** | `league_slug` | Tournament/event belongs to the configured start.gg League → high confidence. |
| 5 | **Owner match** | `owner_ids` (list) | Created by a known organizer account → high confidence. |
| 6 | **Name pattern** | `name_regex` | Regex on the tournament name (for example `^Weekly Smash #\d+`) → medium. |
| 7 | **Name search keyword** | `search_terms` (list) | Used to *find* candidates through the API's fuzzy `name` filter; a match alone is weak. |
| 8 | **Supporting signals** | `expected_location`, `online`, `videogame_id` | Venue city/address match, online flag, has an event for the right game → small boosts or penalties. |

### 5.2 Candidate gathering
Combine the results of: each `search_terms` entry through the `name` filter, each `owner_ids` entry, league events (if set) and `include_slugs`. Always apply the date window and `videogameIds`. Remove duplicates by tournament ID.

### 5.3 Confidence
- Each signal adds weighted points. **ASSUMPTION** for the default weights: league 60, owner 50, name regex 35, keyword-only 10, location match 10, game present 5, wrong game −100. Clamp the total to 0–100.
- `≥ 70` → **auto-include**. `40–69` → **uncertain**. `< 40` → **auto-exclude**. Thresholds are configurable.
- Each candidate keeps a list of reasons (for example `owner match (id 161429)`, `name regex matched`, `name search only`), shown in the CLI and saved in the JSON output.

### 5.4 Uncertain matches
- By default the CLI **prompts** for each uncertain candidate (name, date, organizer, entrants, reasons) and asks to accept, reject or skip-for-now.
- Accept/reject answers are saved in the cache (per series) and reused next time (signal 3). Add a command to list and clear them.
- `--no-input` (for scripts/CI): uncertain candidates are **excluded** and listed in a "needs review" section of the output, and the exit code is still 0.

## 6. Event selection within a tournament

- Keep only events for the configured `videogame_id`.
- Keep only **singles**. Check the right field in the schema (for example the event `type` or `teamRosterSize`). As a fallback, treat an event as singles when every entrant has exactly one participant.
- Optional `event_name_include` / `event_name_exclude` regexes (for example exclude `Redemption|Amateur|Ladder`).
- Keep only events whose state is **COMPLETED**. Skip events that are in progress or haven't started, and report them.
- If more than one event qualifies in a tournament, prompt to pick one (save the choice like a discovery decision). With `--no-input`, skip that tournament and report it.

## 7. Time period

- `--from YYYY-MM-DD` and `--to YYYY-MM-DD`, both **inclusive**, read in the configured `timezone` (**ASSUMPTION**: default `America/New_York`).
- Or `--season NAME` to use a named range from the config.
- A tournament falls in the period based on its `startAt`.
- Without either, default to the current calendar year to date, and say so in the output.

## 8. Player identity

- Key players by **start.gg player ID** (`participant.player.id`). Also store the user slug/discriminator when there is one.
- Display name = the player's **most recent** gamer tag in the period, without the sponsor prefix.
- Guest/unlinked entrants still get counted under their player ID, but flag them because they're likely duplicates.
- **Aliases**: in the config's `[aliases]` table, list player IDs to merge into one canonical player (for example, someone who entered as a guest once).
- A `players dupes` command lists likely duplicates (the same tag after lowercasing and trimming, but different IDs) so the user can add aliases.

## 9. Scoring

### 9.1 Placement points
- A configurable table keyed by start.gg placement. start.gg uses tied placements (1, 2, 3, 4, 5, 7, 9, 13, 17, 25, 33, 49, ...), so the table should use those values.
- **ASSUMPTION** default table:

  | Placement | 1 | 2 | 3 | 4 | 5 | 7 | 9 | 13 | 17 | 25 | 33+ |
  |---|---|---|---|---|---|---|---|---|---|---|---|
  | Points | 100 | 80 | 65 | 55 | 45 | 35 | 25 | 18 | 12 | 8 | 5 |

- Placements worse than the last row get `participation_points` (default 5, configurable; 0 turns it off).

### 9.2 Entrant-size multiplier
- `multiplier = clamp((num_entrants / reference_entrants) ** exponent, min_mult, max_mult)`
- **ASSUMPTION** defaults: `reference_entrants = 16`, `exponent = 0.5`, `min_mult = 0.5`, `max_mult = 2.0`.
  - Examples: 4 entrants → 0.5, 16 → 1.0, 36 → 1.5, 64+ → 2.0.
- `num_entrants` excludes entrants who were fully DQ'd (§9.4).
- Event points = `base_points × multiplier`. Keep full precision internally; round to 2 decimal places only for display/export.

### 9.3 Aggregation
- **Every result in the period counts** (no best-N). A player's total = the sum of their event points.
- Store attendance (number of events) and best placement for display and tiebreaks.

### 9.4 DQs
- An entrant who was DQ'd from **every** set they had in an event gets no points, doesn't count as having attended, and isn't counted in `num_entrants`.
- DQ'd sets are left out of the win/loss records completely. Detect them from the set's DQ marker (check `displayScore == "DQ"` or the equivalent field).

### 9.5 Tiebreakers (in order)
1. Total points (higher wins)
2. **Set win rate** over the period, excluding DQs (higher wins)
3. **Sets won** (more wins)
4. Head-to-head set record between tied players, only when exactly two players are tied (**ASSUMPTION**, can be turned off in config)
5. Best single placement (lower wins)
6. Still tied → the players share the rank (for example `T-5`), sorted by tag only so the output stays stable.

Store each player's W-L. Set records count only sets from the included events.

## 10. Configuration file

One file per series and game: `configs/<series>-<game>.toml` (§20), or any file passed with `--config`. `runback init SERIES GAME` writes a commented template.

```toml
timezone = "America/New_York"

[series.weekly-smash-ssbu]            # exactly one; matches the file name
display_name = "Weekly Smash"
videogame_id = 1386                  # must be > 0; verify ID for the target game
search_terms = ["Weekly Smash"]
name_regex = "^Weekly Smash #\\d+"
owner_ids = [161429]
league_slug = ""                     # optional
include_slugs = []
exclude_slugs = []
expected_location = { city = "New York", state = "NY" }   # optional
online = false                       # optional
event_name_exclude = "Redemption|Amateur"

[series.weekly-smash-ssbu.seasons]
"2026-S1" = { from = "2026-01-01", to = "2026-06-30" }
"2026-S2" = { from = "2026-07-01", to = "2026-12-31" }

[discovery]
auto_include_threshold = 70
uncertain_threshold = 40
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
reference_entrants = 16
exponent = 0.5
min_multiplier = 0.5
max_multiplier = 2.0
head_to_head_tiebreak = true
[scoring.points]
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
```

Validate the config with Pydantic and give clear, line-specific error messages. The token **never** goes in this file.

## 11. CLI

Command name: `runback`.

| Command | Purpose |
|---|---|
| `runback init SERIES GAME [--videogame-id N] [--display-name TEXT] [--force]` | Write a config template to `<config-dir>/SERIES-GAME.toml` (§20.4). |
| `runback discover SERIES [--from --to / --season] [--no-input]` | Show candidates with confidence and reasons; prompt on uncertain ones. |
| `runback leaderboard SERIES [--from --to / --season] [--format table\|csv\|json] [--output PATH] [--top N] [--detail] [--no-input] [--refresh]` | Main command. Default format `table` printed to the console. |
| `runback player SERIES TAG_OR_ID [period flags]` | Per-player breakdown: each event, placement, entrants, multiplier, points, W-L. |
| `runback players dupes SERIES [period flags]` | List possible duplicate identities. |
| `runback decisions list\|clear SERIES` | View or reset saved discovery/event choices. |
| `runback cache info\|clear` | Cache size and location; clear it. |

`SERIES` is a config name, `<series>-<game>` (§20.1), everywhere except in `init`.

**Global flags**: `--config-dir PATH` (default `configs`; `SERIES` is looked up there), `--config PATH` (explicit file, overrides the lookup, §20.3), `--cache-dir PATH`, `--verbose/-v`, `--quiet/-q`.

**Exit codes**: 0 success; 1 user/config error; 2 missing/invalid token; 3 API failure after retries.

**Leaderboard flow**: load config → discovery (with prompts) → event selection → fetch standings + sets (cache first) → resolve identities → score → render/export. Show a progress bar for fetching.

## 12. Output formats

**Console (default)**: a `rich` table with columns `Rank | Player | Points | Events | Best | W-L | Win%`. `Best` is shown as an ordinal (`1st`, `2nd`, `3rd`, `4th`, `11th`, `21st`, ...); CSV and JSON keep it a plain number. A header shows the series, period and tournament count. The footer lists excluded and needs-review tournaments when there are any.

**CSV**: one row per player with the same columns, plus `player_id`. `--detail` writes a second CSV (`<name>_detail.csv`) with one row per player per event.

**JSON** (stable, versioned; the future GUI will use it):
```json
{
  "schema_version": 1,
  "generated_at": "ISO-8601",
  "series": "weekly-smash-ssbu",
  "period": {"from": "2026-01-01", "to": "2026-06-30", "timezone": "America/New_York"},
  "scoring_config": { "...": "the resolved scoring settings" },
  "tournaments": [
    {"id": 0, "slug": "", "name": "", "start_at": "", "event_id": 0, "num_entrants": 0,
     "multiplier": 1.0, "confidence": 85, "reasons": ["owner match"]}
  ],
  "excluded": [{"slug": "", "reason": ""}],
  "needs_review": [],
  "standings": [
    {"rank": 1, "rank_display": "1", "player_id": 0, "tag": "", "points": 0.0,
     "events": 0, "best_placement": 1, "sets_won": 0, "sets_lost": 0, "win_rate": 0.0,
     "results": [{"event_id": 0, "placement": 1, "base_points": 100, "multiplier": 1.0, "points": 100.0}]}
  ]
}
```

## 13. Cache (SQLite)

- Location: `platformdirs.user_cache_dir("runback")/cache.db` (override with `--cache-dir`).
- Tables (at minimum): `schema_meta`, `tournaments`, `events`, `players`, `entrants`, `standings`, `sets`, `discovery_decisions`, `event_choices`, `fetch_log`.
- Store the raw JSON for each fetched object next to the normalized columns, so parsing bugs can be fixed without fetching again.
- **Freshness rules**
  - A COMPLETED event's standings and sets are cached for good (unless `--refresh`).
  - Events that aren't completed are never saved as final.
  - Tournament search/discovery results expire after 12 hours (configurable).
- Simple numbered migrations, run on startup.
- **Store full set data from v1 on**, even though v1 scoring only needs winners and losers: both players' IDs, the winner, game scores, DQ flag, round text and completion time (see `SetResult` in §18). The head-to-head feature (§19) depends on this, and it saves re-fetching every event later.

## 14. Testing (important)

- **Unit**: scoring (table-driven: placements, multiplier edges and clamps, participation points, DQ handling), each tiebreaker on its own plus combined, date-window boundaries across timezones, discovery confidence per signal and combined, alias merging, duplicate detection, config validation errors.
- **API client**: `respx`-mocked tests for auth header, pagination, rate-limit retries/backoff (inject a fake clock/sleep), GraphQL errors returned with HTTP 200, adaptive page size after a complexity error, missing token.
- **Fixtures**: recorded, anonymized start.gg responses in `tests/fixtures/` for at least one small and one large tournament, a guest entrant, a DQ, and a non-singles event. Add a script to record new fixtures with a real token.
- **Integration**: the full `leaderboard` flow against fixtures, using a stub `Prompter`, an in-memory/temp SQLite and golden-file comparisons for table, CSV and JSON.
- **CLI**: Typer `CliRunner` tests for flags, exit codes and `--no-input`.
- **Live**: tests marked `@pytest.mark.live` run only when `STARTGG_TOKEN` is set and `-m live` is passed. Never in the default run.
- Coverage target: **≥ 90%** for `core/`. `ruff` and `mypy --strict` (core) must pass.
- Optional: a GitHub Actions workflow that runs lint, types and tests on 3.12.

## 15. Build plan

The build is split into small steps, each sized to fit one agent session. The step files in `docs/steps/` hold the details; `PROGRESS.md` records which step is next.

| Step | File | Builds | Depends on |
|---|---|---|---|
| 01 | `01-scaffold-config.md` | uv project, tooling, config models + loading, period resolution, `runback init` | — |
| 02 | `02-models-protocols.md` | All §18 models and protocols in code | 01 |
| 03 | `03-api-client.md` | Transport, auth, rate limiter, retries, paginator, adaptive page size | 02 |
| 04 | `04-queries-parsing-fixtures.md` | GraphQL queries, raw → model parsers, fixture recorder, fixtures | 03 |
| 05 | `05-cache.md` | SQLite schema, migrations, repository, freshness rules | 02 |
| 06 | `06-data-service.md` | `DataService`: cache-first fetching | 04, 05 |
| 07 | `07-discovery.md` | Signals, confidence, saved decisions, `discover()` | 06 |
| 08 | `08-event-selection.md` | Singles/game/name filtering, event choice | 06 |
| 09 | `09-identity.md` | Aliases, canonical IDs, display tags, duplicates | 02 |
| 10 | `10-scoring.md` | Points, multiplier, DQs, tiebreakers, `build_leaderboard()` | 09 |
| 11 | `11-service-exports.md` | `run_leaderboard()` orchestration, JSON/CSV export | 07, 08, 10 |
| 12 | `12-cli.md` | All v1 commands, rich rendering, prompts, exit codes | 11 |
| 13 | `13-polish.md` | README, error messages, coverage, CI | 12 |
| 14 | `14-h2h-core.md` | **Future**: head-to-head stats in core (§19) | 13 |
| 15 | `15-h2h-cli.md` | **Future**: `runback h2h` command + outputs | 14 |
| 16 | `16-config-files.md` | One config file per series and game, picked by name (§20). Build before 14 | 13 |

Steps 05 and 09 only depend on 02, so they can be done in any order after it. Commit at the end of every step.

## 16. Open decisions (defaults above; confirm or change)

- Default points table and multiplier curve (§9.1–9.2).
- Default discovery weights and thresholds (§5.3).
- Whether head-to-head should be a tiebreaker (§9.5).
- Default timezone (§7).
- Head-to-head (§19): what "top rank" means for notable wins (default: top 10 of the leaderboard for the same period), and whether notable wins should be distinct opponents (default: yes).
- Target game and its `videogame_id`, series name, organizer IDs: supply when setting up the first real config.

## 17. Future (not v1, but don't block it)

- **Head-to-head stats between two players**: fully specified in §19, built in steps 14–15.
- GUI (for example a desktop app or a local web UI) built on `core/` and the JSON schema.
- Best-N counting and minimum-attendance cutoffs.
- Doubles, multiple games, Elo/Glicko.
- Publishing as Markdown/HTML for Discord or a website.
- Async client for faster first-time fetches.

## 18. Contracts (shared interfaces)

Every step builds against these signatures. Step 02 puts the models and protocols into code; later steps implement the functions. A later step should **import and use these contracts, not read the earlier implementation**. If a step has to change a contract, it updates this section and records the change in `PROGRESS.md`.

All models are Pydantic v2 `BaseModel`s and frozen where practical. All datetimes are timezone-aware UTC. Datetime fields use `UtcDatetime` (`core/models.py`): naive values are rejected, aware values are converted to UTC.

### 18.1 Domain models (`core/models.py`)

```python
class Period(BaseModel):
    start: date            # inclusive, local to `timezone`
    end: date              # inclusive
    timezone: str
    def contains(self, ts: datetime) -> bool: ...

class Tournament(BaseModel):
    id: int; slug: str; name: str
    start_at: datetime; end_at: datetime | None
    owner_id: int | None
    city: str | None; state: str | None; is_online: bool | None
    num_attendees: int | None

class Event(BaseModel):
    id: int; tournament_id: int; name: str; slug: str
    videogame_id: int
    state: str                       # "COMPLETED", "ACTIVE", "CREATED", ...
    num_entrants: int
    is_singles: bool
    start_at: datetime | None

class Player(BaseModel):
    id: int; tag: str; prefix: str | None
    user_slug: str | None            # None => guest/unlinked
    @property
    def is_guest(self) -> bool: ...

class Standing(BaseModel):
    event_id: int; entrant_id: int; player_id: int; placement: int

class SetResult(BaseModel):
    id: int; event_id: int
    completed_at: datetime | None
    round_text: str | None           # e.g. "Winners Semi-Final"
    player_a_id: int; player_b_id: int
    winner_player_id: int | None     # None => unfinished/no result
    player_a_score: int | None; player_b_score: int | None
    is_dq: bool
    display_score: str | None
    def loser_player_id(self) -> int | None: ...   # ValueError if winner is neither player

class EventData(BaseModel):          # everything scoring needs for one event
    tournament: Tournament; event: Event
    standings: list[Standing]; sets: list[SetResult]; players: dict[int, Player]

class Candidate(BaseModel):
    tournament: Tournament
    confidence: int                  # 0-100
    reasons: list[str]
    status: Literal["include", "uncertain", "exclude"]

class DiscoveryResult(BaseModel):
    included: list[Candidate]; excluded: list[Candidate]; needs_review: list[Candidate]

class EventResult(BaseModel):        # one player's result at one event
    event_id: int; tournament_slug: str; tournament_name: str; date: date
    placement: int; num_entrants: int
    base_points: float; multiplier: float; points: float

class LeaderboardRow(BaseModel):
    rank: int; rank_display: str     # "5" or "T-5"
    player_id: int; tag: str
    points: float; events: int; best_placement: int
    sets_won: int; sets_lost: int; win_rate: float | None
    results: list[EventResult]

class IncludedTournament(BaseModel):
    id: int; slug: str; name: str; start_at: datetime; event_id: int
    num_entrants: int; multiplier: float; confidence: int; reasons: list[str]

class Leaderboard(BaseModel):        # serializes to the §12 JSON (period as from/to/timezone)
    schema_version: int = 1
    generated_at: datetime; series: str; period: Period
    scoring_config: dict[str, Any]
    tournaments: list[IncludedTournament]
    excluded: list[dict[str, str]]; needs_review: list[dict[str, str]]
    standings: list[LeaderboardRow]
```

Config models (`core/config.py`): `AppConfig`, `SeriesConfig`, `DiscoveryConfig`, `ScoringConfig`, `ApiConfig`, mirroring §10. `AppConfig.aliases: dict[int, list[int]]`. Helpers: `SeriesConfig.seasons: dict[str, SeasonConfig]` (`SeasonConfig.from_` / `.to`, TOML key `from`), `SeriesConfig.expected_location: Location | None` (`city`, `state`), `DiscoveryConfig.weights: DiscoveryWeights`, `ScoringConfig.points: dict[int, float]`. `SeriesConfig.event_name_include` / `event_name_exclude` (optional regexes, §6). Empty `name_regex` / `event_name_include` / `event_name_exclude` become `None`.

### 18.2 Protocols (`core/progress.py`)

```python
class Prompter(Protocol):
    def confirm_candidate(self, c: Candidate) -> Literal["accept", "reject", "skip"]: ...
    def choose_event(self, t: Tournament, events: list[Event]) -> Event | None: ...
    def choose_player(self, query: str, matches: list[Player]) -> Player | None: ...

class ProgressReporter(Protocol):
    def start(self, label: str, total: int | None = None) -> None: ...
    def advance(self, n: int = 1) -> None: ...
    def finish(self) -> None: ...
    def message(self, text: str) -> None: ...

class NullProgress:  # no-op implementation, the default everywhere
    ...
```

### 18.3 Function signatures by module

```python
# core/config.py
def load_config(path: Path) -> AppConfig                     # raises ConfigError with line-specific messages
def resolve_period(cfg: AppConfig, series: str, from_: date | None, to: date | None,
                   season: str | None, today: date) -> Period
DEFAULT_CONFIG_DIR = Path("configs"); SLUG_PATTERN: str
def config_name(series: str, game: str) -> str               # "<series>-<game>"; ConfigError on a bad slug
def config_path(config_dir: Path, name: str) -> Path         # <config_dir>/<name>.toml
def list_configs(config_dir: Path) -> list[str]              # sorted names; [] if the dir is missing
def load_named_config(config_dir: Path, name: str) -> AppConfig   # ConfigError if missing or not exactly one table `name`
def render_template(name: str, *, display_name: str, videogame_id: int | None) -> str
def write_template(path: Path, name: str, *, display_name: str, videogame_id: int | None) -> None   # creates the folder

# core/errors.py
class RunbackError(Exception); class ConfigError(RunbackError); class AuthError(RunbackError)
class ApiError(RunbackError); class RateLimitError(ApiError); class ComplexityError(ApiError)
class ServerError(ApiError); class NetworkError(ApiError)          # 5xx / no response, after retries
class ParseError(ApiError)                                          # raw object can't become a model
class CacheError(RunbackError)                                      # cache unusable (schema newer than code)

# core/api/auth.py
def get_token(env_file: Path | None = None, environ: Mapping[str, str] | None = None) -> str  # env, then ./.env; raises AuthError

# core/api/ratelimit.py
class TokenBucket:
    def __init__(self, requests_per_minute: int, *, clock: Callable[[], float],
                 sleep: Callable[[float], None], burst: int = 5): ...
    def acquire(self) -> None

# core/api/client.py
class Transport(Protocol):
    def post(self, payload: dict[str, Any]) -> tuple[int, dict[str, Any]]: ...   # raises NetworkError
class HttpxTransport:   # Transport over httpx; ENDPOINT = "https://api.start.gg/gql/alpha"
    def __init__(self, token: str, *, url: str = ENDPOINT, timeout: float = 30.0): ...
class StartGGClient:
    def __init__(self, token: str, requests_per_minute: int = 70, transport: Transport | None = None,
                 sleep: Callable[[float], None] = time.sleep, clock: Callable[[], float] = time.monotonic,
                 *, max_attempts: int = 5, rng: random.Random | None = None): ...   # also close() / context manager
    def execute(self, query: str, variables: dict[str, Any]) -> dict[str, Any]   # returns `data`
    def paginate(self, query: str, variables: dict[str, Any], path: str,
                 per_page: int) -> Iterator[dict[str, Any]]                     # yields nodes; halves per_page on ComplexityError

# core/api/queries.py
TOURNAMENT_SEARCH (vars: filter: TournamentPageFilter), TOURNAMENT_BY_SLUG (slug), LEAGUE_EVENTS (slug),
EVENT_STANDINGS (eventId), EVENT_SETS (eventId); paginated ones have a *_PATH for paginate();
STANDINGS_PER_PAGE = 100, SETS_PER_PAGE = 40, TOURNAMENTS_PER_PAGE = 50, LEAGUE_EVENTS_PER_PAGE = 50

# core/api/parse.py  (all raise ParseError on data they can't represent)
def parse_tournament(raw: dict) -> Tournament
def parse_event(raw: dict, tournament_id: int) -> Event
def parse_standing(raw: dict, event_id: int) -> tuple[Standing, Player]   # ParseError if entrant has != 1 participant
def parse_set(raw: dict, event_id: int) -> SetResult                      # ParseError for preview/bye/team sets
def is_singles_event(raw: dict) -> bool
def entrant_player_ids(entrant: dict) -> list[int]
def is_placeholder_set(raw: dict) -> bool                                 # preview set or bye; callers skip these

# core/storage/db.py
MEMORY = ":memory:"
def default_db_path(cache_dir: Path | None = None) -> Path    # <cache_dir or user_cache_dir("runback")>/cache.db
def connect(db_path: Path | str) -> sqlite3.Connection        # FKs on, WAL for files, migrates; autocommit
def transaction(conn) -> ContextManager[None]                 # BEGIN/COMMIT, ROLLBACK on error
def migrate(conn) -> None; def schema_version(conn) -> int    # CacheError if db is newer than MIGRATIONS

# core/storage/repo.py
class Repository:                                         # also close() and context manager
    def __init__(self, db_path: Path | str, *, clock: Callable[[], datetime] = utc_now): ...
                                                          # ":memory:" allowed; runs migrations
    # Every upsert: (models: Sequence[Model], raw: Sequence[dict] | None = None) -> None.
    # raw lines up 1:1 with models (ValueError otherwise) and goes into raw_json.
    # Parents first: tournaments -> events -> standings/sets (sqlite3.IntegrityError otherwise).
    def upsert_tournaments(self, ts, raw=None) -> None
    def get_tournament(self, tid: int) -> Tournament | None
    def upsert_events(self, events, raw=None); def get_events(self, tournament_id: int) -> list[Event]  # by id
    def upsert_standings(self, standings, raw=None)       # also writes entrants (raw: standing["entrant"])
    def get_standings(self, event_id: int) -> list[Standing]                # by placement, entrant_id
    def upsert_sets(self, sets, raw=None); def get_sets(self, event_id: int) -> list[SetResult]   # by id
    def upsert_players(self, players, raw=None)
    def get_players(self, ids: Iterable[int]) -> dict[int, Player]          # missing IDs left out
    def delete_event_results(self, event_id: int) -> None # standings, entrants, sets, final flag
    def is_event_final(self, event_id: int) -> bool
    def mark_event_final(self, event_id: int) -> None     # ValueError unless cached and COMPLETED
    def get_search_cache(self, key: str, max_age: timedelta) -> list[int] | None
    def put_search_cache(self, key: str, tournament_ids: list[int]) -> None
    def save_decision(self, series: str, tournament_id: int, decision: Literal["accept","reject"]) -> None
    def get_decisions(self, series: str) -> dict[int, str]
    def clear_decisions(self, series: str) -> None        # decisions AND event choices for the series
    def save_event_choice(self, series: str, tournament_id: int, event_id: int) -> None
    def get_event_choices(self, series: str) -> dict[int, int]
    def clear(self) -> None                               # cached API data only; keeps decisions/choices
    def info(self) -> dict[str, Any]                      # {"path", "size_bytes", "counts": {table: rows}}

# core/fetch.py
DEFAULT_SEARCH_TTL = timedelta(hours=12); COMPLETED = "COMPLETED"
@dataclass(frozen=True)
class PageSizes: standings: int = 100; sets: int = 40; tournaments: int = 50; league_events: int = 50
class DataService:
    def __init__(self, client: StartGGClient, repo: Repository, progress: ProgressReporter = NullProgress(),
                 refresh: bool = False, *, search_ttl: timedelta = DEFAULT_SEARCH_TTL,
                 page_sizes: PageSizes | None = None): ...
    def search_tournaments(self, *, name: str | None = None, owner_id: int | None = None,
                           videogame_id: int | None, period: Period) -> list[Tournament]
    def league_tournaments(self, league_slug: str, period: Period) -> list[Tournament]
    def tournament_by_slug(self, slug: str) -> Tournament | None
    def get_events(self, tournament_id: int) -> list[Event]
    def get_event_data(self, tournament: Tournament, event: Event) -> EventData
    # get_events needs the tournament already cached (ValueError otherwise). refresh=True bypasses
    # the caches, but fetches each lookup/event at most once per DataService.

# core/discovery/matcher.py
def score_candidate(t: Tournament, events: list[Event], series: SeriesConfig,
                    weights: DiscoveryConfig, sources: set[str]) -> Candidate
def discover(series_name: str, series: SeriesConfig, cfg: DiscoveryConfig, period: Period,
             data: DataService, repo: Repository, prompter: Prompter | None) -> DiscoveryResult
             # prompter None => --no-input behaviour; ConfigError if an include slug isn't on start.gg
# core/discovery/signals.py: one function per §5.1 signal -> Signal = tuple[int, str | None]
#   (points, human-readable reason or None); SOURCE_SEARCH/OWNER/LEAGUE/INCLUDE name the sources

# core/discovery/events.py
def eligible_events(events: list[Event], series: SeriesConfig) -> list[Event]
def select_event(series_name: str, t: Tournament, events: list[Event], series: SeriesConfig,
                 repo: Repository, prompter: Prompter | None) -> EventSelection
class EventSelection(BaseModel):   # frozen; event is set exactly when status == "selected"
    status: Literal["selected", "skipped", "needs_review"]
    event: Event | None; reason: str | None
# skipped = nothing eligible (reason: NO_GAME_EVENT / NO_SINGLES_EVENT / NO_NAME_MATCH /
#   NO_COMPLETED_EVENT + " (not completed: <name> (<state>), ...)");
# needs_review = several eligible, no saved choice, and prompter None (MULTIPLE_EVENTS)
#   or the prompter returned None (MULTIPLE_EVENTS_SKIPPED)

# core/identity.py
class IdentityResolver:
    def __init__(self, aliases: dict[int, list[int]]): ...
    def canonical(self, player_id: int) -> int
    def display_tag(self, player_id: int, players_by_event: list[tuple[datetime, Player]]) -> str
def find_duplicates(players: list[Player], *, resolver: IdentityResolver | None = None
                    ) -> list[list[Player]]            # groups by normalize_tag; >1 canonical ID; guests first
def find_players(query: str, players: list[Player]) -> list[Player]        # tag (case-insensitive) or numeric ID
def normalize_tag(tag: str) -> str                                         # casefold, trim, collapse whitespace

# core/scoring/points.py
def multiplier(num_entrants: int, cfg: ScoringConfig) -> float
def base_points(placement: int, cfg: ScoringConfig) -> float
def full_dq_player_ids(ed: EventData) -> set[int]
def scored_entrants(ed: EventData) -> int            # distinct placed players minus fully DQ'd

# core/scoring/tiebreak.py
SetWins = Mapping[tuple[int, int], int]          # (winner_id, loser_id) -> sets won, canonical IDs, no DQs
def primary_key(row: LeaderboardRow) -> tuple[float, float, int]   # tiebreakers 1-3 as a sort key
def rank_rows(rows: list[LeaderboardRow], set_wins: SetWins, *, head_to_head: bool
              ) -> list[LeaderboardRow]           # ordered, rank/rank_display filled in

# core/scoring/leaderboard.py
def build_leaderboard(events: list[EventData], cfg: ScoringConfig,
                      resolver: IdentityResolver, *, timezone: str = DEFAULT_TIMEZONE
                      ) -> list[LeaderboardRow]  # timezone sets EventResult.date

# core/service.py
def run_leaderboard(cfg: AppConfig, series: str, period: Period, data: DataService, repo: Repository,
                    prompter: Prompter | None, progress: ProgressReporter, *,
                    clock: Callable[[], datetime] = utc_now) -> Leaderboard   # clock -> generated_at
def load_event_data(cfg: AppConfig, series: str, period: Period, data: DataService, repo: Repository,
                    prompter: Prompter | None, progress: ProgressReporter
                    ) -> tuple[list[EventData], DiscoveryResult]          # shared with h2h
# EventData lines up 1:1 with the returned DiscoveryResult.included. Included tournaments with no
# usable event move to excluded (selection "skipped") or needs_review, selection reason first.

# core/export/*.py
def to_json(lb: Leaderboard) -> str
def to_csv(lb: Leaderboard) -> str
def to_detail_csv(lb: Leaderboard) -> str
# rounding only here (core/export/rounding.py): points/multipliers 2 places, win_rate 4 places
```

## 19. Future feature: head-to-head stats

Built after v1 (steps 14–15). v1 must not block it: v1 already stores full set data (§13) and exposes `load_event_data` and `build_leaderboard`.

### 19.1 Command

```
runback h2h SERIES PLAYER_A PLAYER_B [--from --to | --season] [--top-rank N] [--format table|json] [--output PATH] [--no-input]
```
- `PLAYER_A` / `PLAYER_B` accept a tag (case-insensitive) or a player ID. If a tag matches more than one player, call `Prompter.choose_player`. With `--no-input`, exit with code 1 and list the matching IDs.
- Aliases apply, so merged identities count as one player.
- Uses the same discovery, event selection and period rules as `leaderboard`.

### 19.2 What it reports

For **each** of the two players:
1. **Overall series record**: set W-L and win rate across every included event in the period (DQs excluded), plus events attended and leaderboard rank/points.
2. **Best placements**: their top 3 placements in the period, with tournament name, date, entrant count and start.gg URL. Rank by placement (lower is better); break ties by larger bracket, then most recent.
3. **Top 3 notable wins**: set wins against opponents ranked within the **top N** of the leaderboard for the same period (`--top-rank`, **ASSUMPTION** default 10). Order by the opponent's rank (best first), then most recent. **ASSUMPTION**: each opponent appears once (their most recent win over that opponent). Show opponent tag, opponent rank, tournament, date, round and score. Show fewer than 3 if there aren't enough.

Between the two players:

4. **Head-to-head record**: set W-L between them and each player's win rate against the other (DQs excluded; show the DQ count separately). Include game totals when scores are available.
5. **Set history**: every set they've played against each other in the period, newest first: date, tournament, round, score, winner.

If they've never played each other, still show sections 1–3, and say so in section 4.

### 19.3 Model (`core/h2h.py`)

```python
class NotableWin(BaseModel):
    opponent_id: int; opponent_tag: str; opponent_rank: int
    tournament_name: str; tournament_slug: str; date: date
    round_text: str | None; score: str | None

class PlayerSummary(BaseModel):
    player_id: int; tag: str
    leaderboard_rank: int | None; points: float
    events: int; sets_won: int; sets_lost: int; win_rate: float | None
    best_placements: list[EventResult]            # up to 3
    notable_wins: list[NotableWin]                # up to 3

class H2HSet(BaseModel):
    date: date; tournament_name: str; round_text: str | None
    winner_id: int; score: str | None; is_dq: bool

class HeadToHead(BaseModel):
    schema_version: int = 1
    series: str; period: Period; top_rank: int
    player_a: PlayerSummary; player_b: PlayerSummary
    a_wins: int; b_wins: int; dq_sets: int
    a_win_rate: float | None; b_win_rate: float | None
    a_games: int | None; b_games: int | None
    sets: list[H2HSet]

def build_h2h(a_id: int, b_id: int, events: list[EventData], leaderboard: list[LeaderboardRow],
              resolver: IdentityResolver, top_rank: int) -> HeadToHead
```

### 19.4 Output
- **Table (default)**: two summary panels side by side, a head-to-head record line, then the set history table.
- **JSON**: `HeadToHead.model_dump_json()`, versioned like §12.

## 20. Config files per series and game

**Status: done (step 16).** One config file per series *and* game, named after both, so a user can keep several side by side (another series, or another game at the same series) and pick one by name.

### 20.1 Config name
- A config is identified by its **name**: `<series>-<game>`, for example `up-the-block-sf6` or `up-the-block-t8`.
- `<series>` and `<game>` are user-chosen slugs: lowercase letters, digits and single hyphens (`^[a-z0-9]+(-[a-z0-9]+)*$`). `<game>` is a short code of the user's choosing (`sf6`, `ssbu`, `t8`); it's only a label, and `videogame_id` stays the source of truth for the game.
- The name is used everywhere the series name is used today: the `SERIES` CLI argument, the `[series.<name>]` table key, saved decisions and event choices in the cache, and `series` in the JSON export.

### 20.2 Where config files live
- `<config-dir>/<name>.toml`. `--config-dir PATH` is a new global flag; the default is `./configs`, relative to the working directory like the old `./runback.toml`.
- **Working-directory convention:** Runback is run from `runback-app/`, so the defaults put configs in `runback-app/configs/`, exports in `runback-app/output/` (passed with `--output`), and the token's `.env` in `runback-app/.env` (`get_token` reads `./.env`; unchanged).
- Each file holds **exactly one** `[series.<name>]` table, and `<name>` must match the file name (without `.toml`). Anything else is a `ConfigError` naming the file. The other sections (`timezone`, `[discovery]`, `[scoring]`, `[aliases]`, `[api]`) stay in the same file, so each config is self-contained. Two configs for the same community each keep their own `[aliases]` (see §20.7).
- `configs/` is gitignored in `runback-app/.gitignore` (configs are local, like `runback.toml` today).

### 20.3 Choosing the config
For every series command (`discover`, `leaderboard`, `player`, `players dupes`, and `h2h` later):
1. `--config PATH` given → load that file and look up `SERIES` in it, as v1 does. The file may have any name and hold several series (an escape hatch, and backward compatible).
2. Otherwise → load `<config-dir>/<SERIES>.toml`.
3. Not found → `ConfigError` (exit 1): `no config named 'X' in configs/`, followed by the config names that do exist there (or "none yet") and a hint: `create one with: runback init SERIES GAME`.

There's no fallback to `./runback.toml`. Existing users move their file (§20.6).

`decisions` and `cache` commands don't read configs and are unchanged. Cached start.gg data stays shared between configs, so two configs over the same tournaments don't fetch them twice. Saved decisions are keyed by config name, so they're separate per game.

### 20.4 `runback init`
```
runback init SERIES GAME [--videogame-id N] [--display-name TEXT] [--force]
```
- Validates both slugs (§20.1) and writes `<config-dir>/<SERIES>-<GAME>.toml`, creating `<config-dir>` if needed. It refuses to overwrite without `--force` (exit 1).
- The template is the §10 template with one `[series.<SERIES>-<GAME>]` table. `display_name` defaults to the series slug in title case plus the game code in upper case (`up-the-block` + `sf6` → `"Up The Block SF6"`).
- `--videogame-id` fills in `videogame_id`. Without it the file gets `videogame_id = 0` and a comment telling the user to set it. `SeriesConfig.videogame_id` must be `> 0`, so a forgotten placeholder fails loudly instead of silently scoring another game (the v1 template's sample `1386` can do exactly that).
- `--path` is removed (use `--config-dir`).
- Prints the path it wrote and the next step (`edit it, then: runback discover <name>`).

### 20.5 Contracts (additions to §18, `core/config.py`)
```python
DEFAULT_CONFIG_DIR = Path("configs")
SLUG_PATTERN: str                                        # §20.1 regex
def config_name(series: str, game: str) -> str           # "<series>-<game>"; ConfigError on a bad slug
def config_path(config_dir: Path, name: str) -> Path     # <config_dir>/<name>.toml
def list_configs(config_dir: Path) -> list[str]          # names of *.toml files, sorted; [] if the dir is missing
def load_named_config(config_dir: Path, name: str) -> AppConfig
    # ConfigError if the file is missing (message lists list_configs), or it doesn't hold
    # exactly one series table named `name`
def write_template(path: Path, name: str, *, display_name: str, videogame_id: int | None) -> None
    # replaces write_template(path)
```
`load_config(path)` is unchanged and still used for `--config`. The CLI's `State` gains `config_dir: Path` and `config_path` becomes `Path | None`. `open_session` picks the loader by §20.3.

### 20.6 Changes elsewhere
- §10: default location becomes `configs/<name>.toml`; the example uses one series table named `<series>-<game>`; `videogame_id` must be positive.
- §11: `init` signature from §20.4; new global flag `--config-dir`; `--config` described as the explicit-file override.
- README: config section rewritten around `runback init SERIES GAME`; migration note: move `runback.toml` to `configs/<series>-<game>.toml`, rename its `[series.X]` table to match, and optionally `runback decisions clear <old-name>`, since saved decisions under the old name aren't carried over.
- `runback-app/.gitignore`: add `configs/`.
- README: say to run every command from `runback-app/` and keep `.env` there; show exports going to `output/`.

### 20.7 Not in scope (possible follow-ups)
- Looking up `videogame_id` by game name, or seeding a config from a tournament slug (owner ID, name pattern, location), in `init`.
- A `runback configs` command listing configs with their display name and game (the "not found" error already lists names).
- A shared aliases file for several configs of one community (start.gg player IDs are the same across games).
- Default export file names in an output folder based on the config name.

### 20.8 Tests
- `config_name`: valid pairs; bad slugs (uppercase, spaces, empty, leading/trailing/double hyphen) → `ConfigError`.
- `load_named_config`: found; missing file (message lists available names, and says "none yet" for an empty or missing dir); file with zero, two, or a differently-named series table; invalid content still gives the line-specific errors from `load_config`.
- `list_configs`: ignores non-`.toml` files; sorted; missing dir → `[]`.
- `videogame_id = 0` → `ConfigError`.
- CLI: `init up-the-block sf6` writes `configs/up-the-block-sf6.toml` that loads; with `--videogame-id` the file loads as is; without it loading fails on `videogame_id`; existing file without `--force` → exit 1; bad slug → exit 1; `--config-dir` honoured. `leaderboard NAME` loads `configs/NAME.toml`; `--config` still works; unknown name → exit 1 listing available configs. Existing CLI tests move to the config-dir layout (or keep using `--config`).
