# Step 06 — Data service (cache-first fetching)

**Goal:** `DataService`, the one place that decides between the cache and the API.

**Read:** §13 freshness rules, §18.3 `core/fetch.py` (and the signatures of `StartGGClient`, the parsers and `Repository`; read signatures only).

**Depends on:** steps 03, 04, 05.

## Build
`core/fetch.py` with `DataService` exactly as in §18.3.

## Requirements
- `search_tournaments`: the cache key is built from the filter arguments plus the period; on a hit younger than the TTL (default 12h), return tournaments from the cache. Otherwise page through the API, upsert the results and store the key. `refresh=True` skips the cache.
- `get_event_data`: if `repo.is_event_final(event.id)` and not refreshing, build `EventData` from the cache with **zero API calls**. Otherwise fetch standings and sets and upsert them; only if `event.state == "COMPLETED"` (or the confirmed enum value), call `mark_event_final`.
- Report progress through the injected `ProgressReporter`.
- Filter the period on the client side as well (`Period.contains`), since the API's date filters aren't timezone-aware.

## Tests (respx-mocked client against fixtures + an in-memory repo)
First call hits the API and the second makes zero HTTP calls (assert the respx call count); search cache expiry; refresh bypasses the cache; an unfinished event is re-fetched every time; `EventData.players` is filled in.

## Done when
The "second run makes zero API calls for completed events" check passes.

## Out of scope
Discovery scoring and event selection.

## Handoff
Run the end-of-session checklist in `CLAUDE.md`: all checks pass, `PROGRESS.md` updated (set **Next step** to 07), SPEC §18 updated if a contract changed, commit `step 06-data-service: ...`, then stop.
