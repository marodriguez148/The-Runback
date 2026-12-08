# Step 04 — Queries, parsing, fixtures

**Goal:** the real GraphQL queries, raw → model parsers, and recorded fixtures every later test can use.

**Read:** §4, §6 (only the singles-detection note), §8 (player ID / guest), §9.4 (DQ detection), §13 last bullet (full set data), §18.1 models, §18.3 `core/api/parse.py`.

**Depends on:** step 02 (models), step 03 (client).

## Build
- `core/api/queries.py`, with queries for:
  - tournaments search (filter: `name`, `ownerId`, `afterDate`, `beforeDate`, `videogameIds`, `past`), paginated, with the fields `Tournament` needs (including owner, city/state, isOnline, numAttendees);
  - tournament by slug, with its events (id, name, slug, videogame id, state, numEntrants, startAt, plus whatever field identifies singles);
  - league events/tournaments by league slug;
  - event standings (placement, entrant id, participant → player id/gamerTag/prefix, user slug), paginated;
  - event sets (id, completedAt, fullRoundText, winnerId, displayScore, slots → entrant → participants → player id, slot standing → game score), paginated.
- `core/api/parse.py`: the four parsers in §18.3. Map entrant IDs to player IDs (singles = one participant). Work out `is_singles` and `is_dq` using the rules in §6/§9.4.
- `scripts/record_fixtures.py`: given a token and tournament slugs, saves raw responses to `tests/fixtures/<name>/*.json`. It must **anonymize** the data: replace tags with `Player<N>`, drop user slugs and other personal fields, and keep the IDs consistent.
- `tests/fixtures/README.md` listing each fixture and what it covers.

## Verify the schema
Check every field against the live schema (introspection or the start.gg API explorer). Record what you confirm in `PROGRESS.md` under "Confirmed start.gg schema facts" (for example the event state enum values, how singles is detected, how DQ shows up). **If there's no token in this session**, write the queries from the docs, ask the user to run `scripts/record_fixtures.py`, and hand-write minimal fixtures that match the documented shapes for now. Note this in `PROGRESS.md`.

## Fixtures required (§14)
A small tournament, a large one (multi-page standings/sets), a guest entrant, a DQ set, a non-singles event, and an unfinished set.

## Tests
Each parser against the fixtures: types, singles detection, DQ detection, guest detection, the entrant → player mapping, scores. Paginated queries run through a respx-mocked client against the fixture pages.

## Done when
The parsers turn every fixture into valid models, and the confirmed schema facts are recorded.

## Out of scope
Caching and orchestration.

## Handoff
Run the end-of-session checklist in `CLAUDE.md`: all checks pass, `PROGRESS.md` updated (set **Next step** to 05), SPEC §18 updated if a contract changed, commit `step 04-queries-parsing-fixtures: ...`, then stop.
