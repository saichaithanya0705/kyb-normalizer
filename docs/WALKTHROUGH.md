# Walkthrough

This doc is for reading the code in order and being able to defend every
choice in it. Read it with the code open.

## 1. Reading order

1. `kyb/schemas.py` – the data model. Everything else produces or consumes these types.
2. `kyb/vendors/base.py` – the adapter contract.
3. `kyb/vendors/gleif.py` – the simplest adapter.
4. `kyb/vendors/companies_house.py` – multi-call adapter, messy names.
5. `kyb/normalize.py` – why "conflicts" are mostly formatting.
6. `kyb/merge.py` – how fragments become one profile.
7. `kyb/vendors/opensanctions.py` – the screening stage.
8. `kyb/risk.py` – the score.
9. `kyb/orchestrator.py` – the part that ties it together and survives failure.
10. `kyb/fixtures.py` and `tests/test_orchestrator.py` – how it is tested offline.

## 2. Trace one request

`POST /v1/kyb/check {"name": "Borealis Trade Solutions", "country": "gb"}`

1. **Validation** (`CompanyQuery`). Pydantic checks `country` is 2 letters and
   uppercases it. The `model_validator` rejects a query with no name, number
   or LEI (422). Validation lives in the model so every entry point (HTTP,
   a future queue consumer) gets it for free.

2. **Registry stage** (`Orchestrator._stage("registry")`). GLEIF and Companies
   House run concurrently via `asyncio.gather`. Each goes through `_call`:
   * `check_applicable` – Companies House raises `NotApplicable` for non-GB or
     no key → `skipped`. Skipped is not failed: the vendor was never expected.
   * `fetch` inside `asyncio.wait_for` (per-attempt timeout).
   * GLEIF: no LEI or number given, so it searches by name + country and only
     accepts a record whose *normalised* name equals the query. Zero or several
     exact candidates → `NoMatch`. It never guesses.
   * Companies House: search → pick the exact match → `/company/11223344`, then
     `/officers` and `/persons-with-significant-control` **concurrently**.
     A 404 on PSC means "none on file", not an error.

3. **Normalize.** Each adapter's `normalize` turns raw JSON into a
   `UnifiedProfile` fragment where every value is `Sourced(value, source)`.
   Companies House officer `"VOLKOV, Igor Petrovich"` becomes
   `"Igor Petrovich Volkov"`; GLEIF's `registration.status = "LAPSED"` becomes
   the flag `lei_lapsed`.

4. **First merge.** The registry fragments are merged into "profile so far".
   This is what the screening stage reads.

5. **Screening stage.** `OpenSanctionsAdapter.subjects()` builds the list to
   screen: the company itself (`entity`), each officer (`officer`), each owner
   (`owner`), de-duplicated (a director who is also the UBO is screened once).
   One batched `POST /match/default` with `queries: {q0: ..., q1: ...}`.

6. **Final merge.** All fragments merged. For `registered_address`, Companies
   House says `E14 5AB`, GLEIF says `M1 1AE` → a `Conflict` with both values,
   Companies House kept because it is the registry of record. The legal names
   (`BOREALIS TRADE SOLUTIONS LIMITED` vs `Borealis Trade Solutions Ltd`) are
   *not* a conflict: same `company_key`.

7. **Risk.** Two sanctions matches (officer, owner) → `hard_stop`, plus the
   address conflict, lapsed LEI and overdue accounts. Score capped at 100, band
   `high`. Each reason names its source.

8. **Response.** `KybResult` = query + profile + risk + one `VendorReport` per
   vendor (status, attempts, latency, detail).

## 3. Design choices and why

**Adapter pattern with `fetch` / `normalize` split.** `normalize` is pure, so
mapping (the part most likely to break when a vendor changes its payload) is
unit-tested against recorded JSON without any HTTP. `fetch` stays thin.
*Alternative:* one function per vendor that does both – harder to test, and
retries would re-run mapping.

**Provenance in the type (`Sourced[T]`).** A reviewer must always see where a
value came from, and the merge needs it to apply source priority. Putting it in
the type means you cannot forget it. *Cost:* slightly noisier JSON.

**Source priority over "majority vote".** With 2–3 sources, voting is
meaningless, and sources are not equal: Companies House is the legal record,
GLEIF is self-reported and renewed yearly. Priority is explicit and easy to
explain. *When it breaks:* for non-GB companies there is no registry of record
here, so GLEIF wins by default.

**Field-specific equality (`_SAME` in merge.py).** Without it, every check
would report "conflicts" for `LTD` vs `Limited` and analysts would learn to
ignore the conflict list, which is worse than not having one. Postcodes
compare after removing spaces; statuses compare by group, because GLEIF keeps
a company in liquidation `ACTIVE` until it is dissolved.

**Two-stage orchestration.** Screening depends on names the registries find.
Running stages in sequence and vendors within a stage in parallel gives the
dependency without serialising everything. Latency ≈ slowest registry +
screening.

**What gets retried.** Only errors that can succeed on a second try: timeouts,
connection errors, 429, 5xx. A 401 means a bad key; retrying it burns rate
limit and delays the answer. Backoff is exponential with jitter (so many
workers don't retry in lockstep) and honours `Retry-After`.

**Catch-all per vendor.** `_call` catches every `Exception` and marks that
vendor failed. This is the one place a broad `except` is right: a `KeyError`
because a vendor renamed a field must not turn the whole check into a 500.
`asyncio.CancelledError` is a `BaseException`, so cancellation still works.

**Rule-based risk, not ML.** Auditors and customers ask "why was this
flagged?". Rules give a reason per point and are tunable in one table
(`WEIGHTS`). ML can come later for ranking fuzzy matches, not for the decision.

**`hard_stop` and `complete`.** A score can hide a single critical finding, so
some findings force review regardless of total. And "the sanctions vendor was
down" must never look like "screened and clean": an incomplete result can't be
`low`.

**Fixture transport instead of mocking functions.** `FixtureTransport` sits
under `httpx`, so tests run the real URL building, auth headers, query
parameters, status handling and mapping. Mocking `adapter.fetch` would test
almost nothing.

## 4. Questions you are likely to get

**How would you add vendor #81?** New `VendorAdapter` subclass, add to the
priority list, record a fixture, write mapping tests. Orchestrator, merge and
risk are untouched. (Show `vendors/base.py`.)

**A vendor takes 30 s. What happens?** Per-attempt timeout (default 8 s), then
retries, then `failed`. Other vendors are unaffected because they run
concurrently. Next step for real traffic: a circuit breaker per vendor so we
stop calling it for a while after N failures, and an async job API that
returns partial results and sends a callback when the slow vendor finishes.

**How do you avoid retry storms?** Retry only retryable errors, cap attempts,
exponential backoff with jitter, honour `Retry-After`. At scale add a
per-vendor rate limiter (token bucket) shared across workers, e.g. in Redis.

**How do you know a vendor changed its response format?** Mapping errors show
up as `failed` with the exception in `detail` for that vendor only. In
production: alert on per-vendor failure rate, and contract tests that run
the adapters against the live sandbox nightly.

**Two vendors disagree on status. Which is right?** We keep the registry of
record and surface the conflict with both values; the conflict itself adds
risk points. The system does not hide disagreements, it routes them to a human.

**Why not screen just the company?** Sanctioned people hide behind clean
companies. Screening officers and owners is the point of doing KYB on a
business, and it is why screening runs after the registries.

**How is name matching done, and what are its limits?** Lookups require an
exact match after normalisation (case, accents, punctuation, legal suffixes).
That avoids false positives but misses typos and transliterations. For
screening, OpenSanctions does fuzzy matching and returns a score; we accept
`match: true` or score ≥ 0.7. A real system would tune that threshold
against labelled data and send borderline scores to review.

**How would you make this idempotent and scalable?** Hash the normalised
query + vendor + date into a cache key; cache vendor responses with a TTL per
vendor (registries change slowly, sanctions lists daily). Put checks on a
queue, run vendor calls in workers, store the result and fire a callback.

**What about PII?** Officer names and dates of birth are personal data. Don't
log payloads (we log only vendor, attempt count and error class), encrypt
stored results, and set retention by customer agreement.

**What would you test next?** Property-based tests for `company_key` and
`person_name`; contract tests against the real APIs; load tests on the
orchestrator with a slow fake vendor.

## 5. Exercises to own the code

Do these yourself; each takes under an hour and each is a good interview story.

1. **Circuit breaker.** In `orchestrator.py`, track consecutive failures per
   vendor; after 5, return `skipped` with `detail="circuit open"` for 30 s.
   Write a test with a transport that always returns 503.
2. **Fourth vendor.** Add an adapter for another free registry, with a fixture
   and mapping tests, and confirm nothing else changed.
3. **Caching.** Add an in-memory TTL cache in `_call` keyed by
   `(vendor, normalised query)`. Test that a second identical check makes no
   HTTP calls (`FixtureTransport.calls`).
4. **Explain a reason.** Change a weight in `risk.WEIGHTS`, run the tests, and
   explain which ones fail and why.
5. **Trace it live.** Run `KYB_MODE=live uvicorn kyb.main:app` with no keys:
   GLEIF runs for real, the other two report `skipped`. Query a real company's
   LEI and compare the mapped profile with the raw GLEIF JSON.
