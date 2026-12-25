# kyb-normalizer

A small FastAPI service that runs one KYB (know-your-business) check across
several data vendors, maps their very different responses into **one business
profile with per-field provenance**, flags where the vendors disagree, and
returns an **explainable risk score**.

> Independent demo project. Not affiliated with, or endorsed by, any KYB/AML
> platform or data vendor. The bundled sample data is synthetic: the companies
> and people in `fixtures/` are fictional.

```bash
pip install -e ".[dev]"
uvicorn kyb.main:app --reload        # offline mode, no keys needed
curl -s localhost:8000/v1/kyb/check -H 'content-type: application/json' \
     -d '{"name": "Borealis Trade Solutions", "country": "GB"}'
```

## Why this problem

A compliance orchestration platform sits between its customers and dozens of
vendors: company registries, LEI data, sanctions and PEP lists, adverse media.
Every vendor has its own request format, field names, status vocabulary,
name formatting, error behaviour and rate limits. The hard engineering is not
calling one API, it is:

1. **Mapping** messy, inconsistent responses into one schema without losing
   where each value came from.
2. **Reconciling** vendors that disagree, without drowning analysts in false
   "conflicts" that are just formatting (`ACME LTD` vs `Acme Limited`).
3. **Orchestrating** many calls with timeouts, retries and partial failure, so
   one slow vendor never blocks or crashes a check.
4. **Explaining** the decision, because every risk point has to stand up in an
   audit.

This repo is a deliberately small, tested version of that core loop with three
real public sources.

## What one check does

```mermaid
flowchart LR
    Q[POST /v1/kyb/check<br/>name, country,<br/>reg no. or LEI] --> R

    subgraph R[Registry stage - parallel]
      G[GLEIF adapter]
      C[Companies House adapter<br/>GB only]
    end

    R --> M1[merge<br/>profile so far]
    M1 -->|company + officers<br/>+ owners| S

    subgraph S[Screening stage]
      O[OpenSanctions adapter<br/>one batched /match call]
    end

    S --> M2[merge all fragments<br/>provenance + conflicts]
    M2 --> K[risk.assess<br/>score, band, reasons,<br/>hard_stop, complete]
    K --> A[KybResult JSON]
```

* **Two stages.** Screening only the company name is a classic gap: the
  company is clean, its director is not. So registries run first, and the
  names they discover (officers, beneficial owners, corporate parents) are all
  screened in one batched call.
* **Adapters** (`kyb/vendors/`) each implement `fetch` (HTTP) and `normalize`
  (a pure mapping function). Adding a vendor is one new class.
* **Merge** (`kyb/merge.py`) keeps the value from the highest-priority source
  (registry of record > aggregator), compares the rest with field-specific
  equality, and records real disagreements as `conflicts` with every value
  and its source.
* **Risk** (`kyb/risk.py`) is rule-based on purpose: every point carries a
  reason and a source. A sanctions match or a dissolved company is a
  `hard_stop`. If screening did not run, the result is `complete: false` and
  can never come out `low`.

## Data sources

| Vendor | What it gives | Key needed | In this repo |
|---|---|---|---|
| [GLEIF](https://www.gleif.org) | LEI, legal name, addresses, registration status | No | Live adapter + sample data |
| UK Companies House | Registry of record for GB: status, officers, PSCs (beneficial owners), filing flags | Free key (developer hub sign-up) | Live adapter + sample data |
| [OpenSanctions](https://www.opensanctions.org) | Sanctions, PEP and watchlist matching | Hosted API needs a key; or self-host the open-source `yente` with no key | Live adapter + sample data |

**Modes.** `KYB_MODE=fixtures` (default) serves every vendor from `fixtures/`
through an `httpx` transport, so the *same adapter code* runs offline and the
tests are meaningful. `KYB_MODE=live` makes real calls; set the keys in `.env`
(see `.env.example`). A vendor without a key reports `skipped`, it does not fail.
`KYB_VENDORS` limits which vendors run, e.g. `KYB_VENDORS=gleif` for a keyless live check.

## Verified live against GLEIF

On Dec 25, 2026 the GLEIF adapter was run against the real GLEIF API from a
Windows PC, with only GLEIF enabled (no API keys):

```bash
python -m kyb.cli --reg 00445790 --country GB --live --vendors gleif
```

Result: `gleif` returned `ok` and the mapped profile showed TESCO PLC with
status `active`. Risk came out `medium` with `complete: false` and
`hard_stop: false`, as designed: sanctions screening was not enabled, so the
service will not call the company low risk. Companies House and
OpenSanctions have not yet been run live (they need API keys).

## Sample scenarios (synthetic)

| Query | What happens | Result |
|---|---|---|
| `Northwind Analytics Ltd` | All three vendors agree; name formatting differs but is not a conflict | `low`, score 0 |
| `Borealis Trade Solutions` | Director and corporate owner match sanctions lists; GLEIF address is stale; LEI lapsed; accounts overdue | `high`, hard stop |
| reg no. `07001122` | Companies House says dissolved, GLEIF still says active | `high`, hard stop, status conflict |
| `Kestrel Robotics Ltd` | No LEI; incorporated this year; no beneficial owner on file; director is a PEP | `medium` |
| any query with `KYB_FIXTURE_FAIL=opensanctions` | Screening vendor returns 503s, is retried, then marked failed | partial profile, `complete: false`, never `low` |

Abridged response for Borealis:

```json
{
  "risk": {
    "score": 100, "band": "high", "hard_stop": true, "complete": true,
    "reasons": [
      {"code": "sanctions_related", "points": 45, "source": "opensanctions",
       "detail": "Sanctions match: officer 'Igor Petrovich Volkov' matched 'Igor Petrovich Volkov' (score 0.97) on gb_hmt_sanctions, eu_fsf"},
      {"code": "sanctions_related", "points": 45, "source": "opensanctions",
       "detail": "Sanctions match: owner 'Borealis Holdings (Cyprus) Limited' matched ... on gb_hmt_sanctions"},
      {"code": "conflict_other", "points": 5,
       "detail": "Sources disagree on registered_address (companies_house: Unit 7, 40 Bank Street, London, E14 5AB, GB; gleif: 4 Portland Street, MANCHESTER, M1 1AE, GB)"},
      {"code": "flag", "points": 5, "detail": "Flag: lei_lapsed", "source": "gleif"},
      {"code": "flag", "points": 10, "detail": "Flag: accounts_overdue", "source": "companies_house"}
    ]
  },
  "profile": {
    "legal_name": {"value": "BOREALIS TRADE SOLUTIONS LIMITED", "source": "companies_house"},
    "conflicts": [{"field": "registered_address", "resolution": "kept companies_house (higher source priority)", "values": ["..."]}]
  },
  "vendors": [
    {"vendor": "gleif", "status": "ok", "attempts": 1},
    {"vendor": "companies_house", "status": "ok", "attempts": 1},
    {"vendor": "opensanctions", "status": "ok", "attempts": 1}
  ]
}
```

## Reliability behaviour

Per vendor call (`kyb/orchestrator.py`):

* skipped when not applicable (Companies House for a non-GB company) or not configured;
* per-attempt timeout;
* exponential backoff with jitter, honouring `Retry-After`, **only** for
  timeouts, connection errors, 429 and 5xx. A 401/400 is not retried;
* any other exception, including a mapping bug after a vendor changes its
  response shape, fails *that vendor only*. The check still returns.

Each vendor's outcome is in the response (`status`, `attempts`, `latency_ms`,
`detail`), so callers and dashboards can see which vendor is degraded.

## Project layout

```
kyb/
  schemas.py          request/response models, Sourced[T] provenance wrapper
  vendors/base.py     adapter contract: check_applicable, fetch, normalize
  vendors/gleif.py
  vendors/companies_house.py
  vendors/opensanctions.py
  normalize.py        name / postcode / person-name comparison helpers
  merge.py            source priority, field-level conflict detection
  risk.py             weighted rules, hard stops, completeness
  orchestrator.py     two-stage fan-out, timeouts, retries, partial results
  fixtures.py         offline vendor simulator (httpx transport)
  main.py             FastAPI app
  cli.py              run one check from the terminal, no server
fixtures/             synthetic responses in each vendor's documented shape
tests/                45 tests: mappings, merge, risk, orchestration, API
docs/WALKTHROUGH.md   design notes, trade-offs, likely questions
```

## Run it

```bash
pip install -e ".[dev]"
pytest -q                      # 45 tests, offline
ruff check . && ruff format --check .

docker build -t kyb-normalizer .
docker run -p 8000:8000 kyb-normalizer                  # fixtures mode
docker run -p 8000:8000 --env-file .env kyb-normalizer  # live mode
```

OpenAPI docs: `http://localhost:8000/docs`.

Tests run locally with pytest: 45 passing, offline, on Python 3.11 to 3.13.
A ready GitHub Actions workflow (lint, tests on 3.11/3.12/3.13, Docker build
and container smoke test) is in `docs/github-actions-ci.yml`; copy it to
`.github/workflows/ci.yml` to switch CI on.

Without a server, from the terminal:

```bash
python -m kyb.cli --name "Borealis Trade Solutions" --country GB          # sample data
python -m kyb.cli --reg 00445790 --country GB --live --vendors gleif      # real GLEIF, no key
python -m kyb.cli --reg 00445790 --country GB --live --vendors gleif --show-raw
```

`KYB_VENDORS=gleif` (or `--vendors gleif`) runs only the named vendors. A
check that skips sanctions screening is always reported `complete: false` and
never `low`. Step-by-step Windows instructions: `docs/RUN_LOCALLY_WINDOWS.md`.

## Adding a vendor

1. Create `kyb/vendors/<name>.py` with a `VendorAdapter` subclass: set `name`
   and `stage`, implement `fetch` and `normalize`, and `check_applicable` if
   it only covers some countries or needs a key.
2. Add its name to `DEFAULT_PRIORITY` in `merge.py` where it ranks.
3. Record a fixture response and add mapping tests.

Nothing in the orchestrator, merge or risk code changes.

## Limitations and next steps

* The GLEIF adapter has been checked against the live API (see above). The
  Companies House and OpenSanctions adapters were written from each vendor's
  published documentation and are exercised only through the simulator so far.
* Name matching for company lookups is exact after normalisation; a real
  system needs fuzzy candidate ranking and an analyst review queue.
* Natural next steps: async job API with callbacks for slow vendors, caching
  per vendor with TTLs, per-vendor circuit breakers and rate limits, ongoing
  monitoring (re-screen on list updates), and OpenTelemetry tracing per vendor.
