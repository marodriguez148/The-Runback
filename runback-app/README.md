# Runback

A command-line tool that builds a points leaderboard for a [start.gg](https://www.start.gg)
tournament series (for example a weekly) over a time period.

You describe the series once in a config file. Runback then:

1. **finds** the series' tournaments in the period, using several signals (organizer, name
   pattern, league, location, game) and asking you about the ones it isn't sure of;
2. **picks** the singles event for your game at each tournament;
3. **fetches** standings and sets (cached locally, so reruns are fast);
4. **scores** every player: placement points × an entrant-size multiplier, summed over the
   period, with W-L records and tiebreakers;
5. prints a **table** or exports **CSV / JSON**.

The full design is in `../runback-spec/docs/SPEC.md`.

## Install

Needs [uv](https://docs.astral.sh/uv/) (it installs Python 3.12+ for you if needed).

```
cd runback-app
uv sync
uv run runback --help
```

Run every command below from `runback-app/` with `uv run runback ...`. Runback looks for your
configs (`configs/`) and your token (`.env`) in the folder you run it from.

## start.gg API token

1. Sign in to start.gg, open **Settings → Developer Settings**
   (<https://start.gg/admin/profile/developer>) and create a personal access token.
2. Give it to Runback in one of two ways:
   - set the `STARTGG_TOKEN` environment variable, e.g. in PowerShell
     `$env:STARTGG_TOKEN = "<your token>"`, or in bash `export STARTGG_TOKEN=<your token>`;
   - or put the line `STARTGG_TOKEN=<your token>` in `runback-app/.env` (see
     `.env.example`). `.env` is gitignored.

The token never goes in the config file, and Runback never logs, prints or caches it.
A missing or rejected token exits with code 2.

## Writing a series config

There's one config file per series **and** game, so you can keep several side by side:

```
uv run runback init austin-weekly ssbu --videogame-id 1386   # writes configs/austin-weekly-ssbu.toml
```

`austin-weekly` and `ssbu` are names you choose (lowercase letters, digits and single
hyphens). Together they make the config's name, `austin-weekly-ssbu`, which is what you pass
to the other commands. Without `--videogame-id` the file gets `videogame_id = 0`, and
Runback refuses to load it until you set the real ID. `configs/` is gitignored.

Then edit the file. The template is commented, and its search terms, IDs, location and
seasons are examples to replace. The file holds exactly one `[series.<name>]` table, and
`<name>` must match the file name. A minimal config:

```toml
timezone = "America/Chicago"         # how --from/--to dates are read

[series.austin-weekly-ssbu]
display_name = "Austin Weekly"
videogame_id = 1386                  # Super Smash Bros. Ultimate
search_terms = ["Austin Weekly"]     # names to search for
name_regex = "^Austin Weekly #\\d+"  # strong signal when the name matches
owner_ids = [123456]                 # organizer user IDs: the strongest common signal
expected_location = { city = "Austin", state = "TX" }
event_name_exclude = "Redemption|Amateur|Ladder"

[series.austin-weekly-ssbu.seasons]
"2026-S1" = { from = "2026-01-01", to = "2026-06-30" }
```

A series needs `display_name`, `videogame_id` and at least one way to find tournaments:
`search_terms`, `owner_ids`, `league_slug` or `include_slugs`. Unknown keys are errors
(typos don't pass silently), and errors point at the line in the file.

### Finding the IDs and slugs

- **Tournament slug**: from the tournament's URL. `https://www.start.gg/tournament/austin-weekly-42/details`
  → `tournament/austin-weekly-42` (the `tournament/` prefix is optional in the config).
  Use these in `include_slugs` / `exclude_slugs` to force a tournament in or out.
- **Organizer IDs (`owner_ids`)** and **`videogame_id`**: start.gg doesn't show these on
  the site. Open the API explorer at <https://developer.start.gg> (sign in, use your token)
  and run this for one of the series' tournaments (or send it to
  `https://api.start.gg/gql/alpha` with your token as a Bearer header):

  ```graphql
  query {
    tournament(slug: "tournament/austin-weekly-42") {
      owner { id }
      events { name videogame { id } }
    }
  }
  ```

  `owner.id` goes in `owner_ids`; the singles event's `videogame.id` is the
  `videogame_id` (Smash Ultimate is `1386`). If the series has had several organizers,
  list them all.
  Without owner IDs you can still start with `search_terms` + `name_regex`: when
  Runback asks you about an uncertain tournament, the prompt shows its organizer's ID.
- **`league_slug`**: only if the series runs as a start.gg League; the slug from the
  league's URL.

### Other config sections

Each config file has its own copy of these:

- `[discovery]`: confidence thresholds and signal weights (see below).
- `[scoring]`: the points table, participation points, multiplier curve and whether
  head-to-head breaks two-way ties (see below).
- `[aliases]`: merge player IDs that are the same person, `canonical_id = [other_ids]`.
  `runback players dupes SERIES` lists likely duplicates (same tag, different IDs; guest
  entries are common culprits).
- `[api]`: `requests_per_minute` (default 70; start.gg allows about 80).

### Moving from an older `runback.toml`

Runback used to read `./runback.toml`; it no longer does. To move yours:

1. Move it to `configs/<series>-<game>.toml`, for example `configs/austin-weekly-ssbu.toml`.
   If it has several series, make one file for each.
2. Rename its tables to match the file name: `[series.austin-weekly]` becomes
   `[series.austin-weekly-ssbu]`, and `[series.austin-weekly.seasons]` becomes
   `[series.austin-weekly-ssbu.seasons]`.
3. Saved answers (accepted/rejected tournaments, event choices) belong to the old name and
   aren't carried over, so Runback asks again. `uv run runback decisions clear austin-weekly`
   deletes the old ones.

Or leave the file as it is and pass it explicitly: `--config path/to/runback.toml`.

## Usage

```
uv run runback discover austin-weekly-ssbu --season 2026-S1      # which tournaments count, and why
uv run runback leaderboard austin-weekly-ssbu --season 2026-S1   # the leaderboard

# export it to a file; output/ is there for this, and its contents are gitignored
uv run runback leaderboard austin-weekly-ssbu --season 2026-S1 --format csv --output output/austin-2026-S1.csv
```

Period options, on every series command: `--from YYYY-MM-DD --to YYYY-MM-DD` (both
inclusive, read in the config's `timezone`) or `--season NAME`. With neither, the period
is the current year to date, and the output says so. A tournament counts if it *starts*
in the period.

Example `leaderboard` output:

```
Anon Weekly leaderboard
2026-01-01 to 2026-12-31 (America/New_York) · 1 tournament

┌──────┬─────────┬────────┬────────┬──────┬─────┬─────────┐
│ Rank │ Player  │ Points │ Events │ Best │ W-L │    Win% │
├──────┼─────────┼────────┼────────┼──────┼─────┼─────────┤
│    1 │ Player1 │  50.00 │      1 │    1 │ 3-0 │ 100.00% │
│    2 │ Player2 │  40.00 │      1 │    2 │ 2-2 │  50.00% │
│    3 │ Player3 │  32.50 │      1 │    3 │ 0-2 │   0.00% │
│    4 │ Player4 │  27.50 │      1 │    4 │ 0-1 │   0.00% │
└──────┴─────────┴────────┴────────┴──────┴─────┴─────────┘

Needs review (not scored) (2):
  tournament/anon-monthly-1: owner match (id 9001); location match (Austin, TX); has an event for game 1386 (confidence 65)
  tournament/anon-weekly-2: name regex matched; has an event for game 1386 (confidence 40)
```

(That run used `--no-input`, so the two uncertain tournaments were listed instead of
asked about.)

### Commands

`SERIES` is a config name, like `austin-weekly-ssbu` (for `init`, just the series part).

| Command | What it does |
|---|---|
| `runback init SERIES GAME [--videogame-id N] [--display-name TEXT] [--force]` | Write a commented config to `configs/SERIES-GAME.toml`. |
| `runback discover SERIES` | Show every candidate tournament with its confidence and reasons; ask about uncertain ones. |
| `runback leaderboard SERIES` | Build the leaderboard. |
| `runback player SERIES TAG_OR_ID` | One player's results: each event, placement, entrants, multiplier, points. |
| `runback players dupes SERIES` | Possible duplicate identities, to fix with `[aliases]`. |
| `runback decisions list\|clear SERIES` | Show or reset your saved accept/reject and event choices. |
| `runback cache info\|clear` | Cache location and size; delete cached start.gg data (keeps decisions). |

`leaderboard` options:

- `--format table|csv|json` (default `table`), `--output PATH` to write CSV/JSON to a file;
- `--detail` (with `--format csv --output out.csv`): also writes `out_detail.csv`, one
  row per player per event;
- `--top N`: only ranks 1–N (players tied at the cut stay);
- `--refresh`: ignore the cache and fetch everything again;
- `--no-input`: never prompt (for scripts). Uncertain tournaments and tournaments with
  several possible events are left out and listed under "needs review"; the exit code
  is still 0.

Global options go before the command: `--config-dir PATH` (default `configs`),
`--config PATH` (use this exact file instead; it can have any name and hold several series,
and `SERIES` picks one), `--cache-dir PATH`, `-v` (debug log and tracebacks on stderr), `-q` (no progress or
status messages). Tables, CSV and JSON go to stdout; prompts, progress and messages go to
stderr, so `runback leaderboard s --format csv > out.csv` works.

Exit codes: `0` success, `1` config or usage error, `2` missing or rejected token,
`3` start.gg API failure (after retries), `130` interrupted with Ctrl-C.

## How discovery works

Runback gathers candidates from every `search_terms` name search, every `owner_ids`
organizer, the league (if set) and `include_slugs`, keeping only tournaments that start
in the period. Each candidate then gets a confidence score from its signals:

| Signal | Default weight |
|---|---|
| In the configured league | +60 |
| Organized by one of `owner_ids` | +50 |
| Name matches `name_regex` | +35 |
| Found only by a name search, nothing else matched | +10 |
| City/state match `expected_location` | +10 |
| `online` is set and the tournament's online flag differs | −10 |
| Has an event for `videogame_id` | +5 |
| Has events, but none for your game | −100 |

The total is clamped to 0–100. **70 or more**: included automatically. **40–69**:
uncertain, so Runback asks you (accept / reject / skip for now) and remembers accept and
reject for next time. **Below 40**: excluded. Thresholds and weights are configurable in
`[discovery]`. Some things override the score: `exclude_slugs` and `include_slugs`
always win, then your saved answers.

Every candidate keeps its reasons (shown by `discover` and stored in the JSON export), so
you can see why something was or wasn't counted. If a real tournament keeps landing in
"needs review", add the missing signal to the config (usually the organizer's ID) or its
slug to `include_slugs`.

Within each included tournament, Runback keeps the events for your game that are singles,
pass `event_name_include` / `event_name_exclude`, and are **completed**. Unfinished
events are reported and skipped. If several events qualify it asks which one counts and
remembers the answer.

## How scoring works

**Placement points** come from the `[scoring.points]` table, keyed by start.gg's tied
placements:

| Placement | 1 | 2 | 3 | 4 | 5 | 7 | 9 | 13 | 17 | 25 | worse |
|---|---|---|---|---|---|---|---|---|---|---|---|
| Points | 100 | 80 | 65 | 55 | 45 | 35 | 25 | 18 | 12 | 8 | 5 (`participation_points`) |

**Entrant multiplier**: bigger events are worth more.
`multiplier = clamp((entrants / 16) ** 0.5, 0.5, 2.0)`, so 4 entrants → ×0.5, 16 → ×1.0,
36 → ×1.5, 64 or more → ×2.0. (`reference_entrants`, `exponent`, `min_multiplier`,
`max_multiplier`.)

**Event points** = placement points × multiplier. **Every** event in the period counts
(no best-N); a player's total is the sum.

**DQs**: a player DQ'd from every set they had at an event gets nothing for it and isn't
counted as an entrant (so they don't inflate the multiplier). DQ'd sets never count in
W-L.

**Ties** are broken in order by: points → set win rate → sets won → head-to-head record
(only when exactly two players are tied; `head_to_head_tiebreak = false` turns it off)
→ best single placement. Players still tied share a rank, shown as `T-5`.

Players are identified by their start.gg player ID, not their tag, and shown under the
most recent tag they used in the period (without sponsor prefix). Totals are kept at full
precision and rounded to 2 decimals only for display and export.

## Cache

Fetched data lives in a SQLite file in your user cache folder (`runback cache info`
shows where; `--cache-dir` moves it). Completed events never change, so they're served
from the cache after the first fetch; tournament searches are reused for 12 hours.
`--refresh` refetches. `runback cache clear` deletes the start.gg data but keeps your
saved decisions; `runback decisions clear SERIES` resets those.

## Development

```
uv run pytest -q                    # tests: no network, uses recorded fixtures
uv run ruff check .
uv run ruff format --check .
uv run mypy src/runback/core
uv run pytest --cov=runback.core --cov-report=term-missing
uv run pre-commit install           # one-time: run ruff, mypy and pytest before each commit
```

**Live tests** call the real start.gg API. They're excluded by default and need a token:

```
uv run pytest -m live               # with STARTGG_TOKEN set or in ./.env
```

**Fixtures** in `tests/fixtures/` are anonymized start.gg responses. To record new
ones with your token:

```
uv run python scripts/record_fixtures.py small=tournament/some-weekly-12 --videogame-id 1386
```

Code layout: `src/runback/core/` is the library (API client, cache, discovery, scoring,
exports) and never prints or prompts; `src/runback/cli/` is the Typer command line on
top of it.
