# Test fixtures

Recorded (or hand-written) start.gg response bodies. Each file is a whole response
(`{"data": ...}`) for one query page, so tests can replay them through a respx-mocked
`StartGGClient` with `tests.helpers.FixtureServer(name)`. Load single files with
`load_fixture(name, file)` or every node of a paginated query with `fixture_nodes(name, prefix)`.

**All current fixtures are hand-written**, matching the shapes verified against the live API
in step 04 (see `runback-spec/PROGRESS.md`). Replace or add to them with
`scripts/record_fixtures.py` (see its docstring); recorded fixtures use the same layout.

## Layout

| File | Query |
|---|---|
| `tournament.json` | `TournamentBySlug` |
| `standings_<event>_p<N>.json` | `EventStandings`, page N |
| `sets_<event>_p<N>.json` | `EventSets`, page N |
| `search_p<N>.json` | `TournamentSearch`, page N |
| `league_events_p<N>.json` | `LeagueEvents`, page N |
| `meta.json` | slug, events, and the page sizes the pages were made with |

Requests must use the page size in `meta.json`, or the pages wouldn't line up;
`FixtureServer` fails the test if they don't.

## Fixtures

All players are `Player<N>` with player ID `4000 + N`; guests have `user: null`.
Videogame 1386 (Ultimate), owner 9001.

| Name | Covers |
|---|---|
| `small` | Tournament 1001, 2026-03-07. Event 2001: 4-player singles, COMPLETED, 6 sets. Player4 is a **guest**; set 5004 is a **DQ** (`displayScore "DQ"`, loser score -1). Event 2002: **doubles** (type 5, roster 2), standings only, entrants with 2 participants. |
| `large` | Tournament 1101, 2026-04-11. Event 2101: 10-player singles, COMPLETED. **Multi-page**: standings 3 pages of 4, sets 3 pages of 5 (12 sets). Player1 and Player3 also played `small`. |
| `in_progress` | Tournament 1201, 2026-12-05, online, no owner/city/attendees. Event 2201: **ACTIVE**. Sets: 5201 finished, 5202 **unfinished** (no winner, no scores), `preview_2201_1` a **preview set** (non-numeric ID, empty slots). |
| `search` | `TournamentSearch`: tournaments 1001, 1101, 1201 over 2 pages of 2. |
| `league` | `LeagueEvents` for `anon-league`: events 2001 and 2101 with their tournaments, 1 page. |
