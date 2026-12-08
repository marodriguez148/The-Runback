# Step 03 — API client

**Goal:** a robust GraphQL transport for start.gg.

**Read:** §4 (API facts + client requirements), §18.3 `core/api/client.py` and `core/errors.py`.

**Depends on:** step 01 (errors). No queries yet; tests use made-up query strings.

## Build
- `core/api/ratelimit.py`: a token bucket built on an injected `clock` and `sleep`.
- `core/api/client.py`: an `HttpxTransport` implementing `Transport`, and `StartGGClient` with `execute` and `paginate`.
- `core/api/auth.py` (or similar): `get_token()` reads `STARTGG_TOKEN` from the environment or `.env`; raises `AuthError` with setup instructions.

## Requirements
- Sends `Authorization: Bearer <token>`; the token never appears in exceptions, logs or `repr`.
- Classifies responses: HTTP 401/403 → `AuthError`; 429, or a body message containing "Rate limit exceeded" → `RateLimitError` (retried); a message containing "complexity" → `ComplexityError` (not retried by `execute`); 5xx/network → retried; any other GraphQL `errors` → `ApiError` with the messages. Check for errors even on HTTP 200, including the `{"success": false, "message": ...}` form.
- Retries: up to 5 attempts, exponential backoff with jitter, using the injected `sleep`.
- `paginate(query, variables, path, per_page)`: injects `page` and `perPage`; `path` is a dotted path to the paginated object inside `data` (for example `"event.standings"`); reads `pageInfo.totalPages`; yields `nodes`. On `ComplexityError` it halves `per_page` (minimum 1) and retries the same page; once that page succeeds, it keeps the smaller size.

## Tests (respx + a fake clock/sleep; no real network)
Auth header; missing token; 401; error returned with HTTP 200; `success:false`; rate-limit retry then success; retries exhausted → `RateLimitError`; 5xx retry; the limiter actually waits once the bucket is empty; pagination over 3 pages; complexity → halved page size; token never shows up in the exception text.

## Done when
All client tests pass. If `STARTGG_TOKEN` is set, a `@pytest.mark.live` smoke test runs a trivial query (for example the current user or one tournament by slug).

## Out of scope
Real queries and parsing (step 04).

## Handoff
Run the end-of-session checklist in `CLAUDE.md`: all checks pass, `PROGRESS.md` updated (set **Next step** to 04), SPEC §18 updated if a contract changed, commit `step 03-api-client: ...`, then stop.
