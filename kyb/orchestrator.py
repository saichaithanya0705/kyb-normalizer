"""Fan a check out to every vendor, survive the ones that misbehave.

Flow for one ``CompanyQuery``::

    registry stage   GLEIF ──┐            (parallel)
                     Companies House ──┤
                                       ▼
                              merge -> profile so far
                                       ▼
    screening stage  OpenSanctions(company + officers + owners)
                                       ▼
                     merge all -> UnifiedProfile -> risk.assess()

Per vendor call:

* skipped if ``check_applicable`` says so (wrong country, no API key);
* per-attempt timeout;
* retries with exponential backoff + jitter, but only for errors that can
  succeed on retry (timeouts, connection errors, 429, 5xx). A 401 or 400 is
  not retried -- retrying a bad key just burns rate limit;
* any other exception, including a mapping bug when a vendor changes its
  response shape, marks *that vendor* failed. The check still returns a
  partial result instead of a 500.
"""

from __future__ import annotations

import asyncio
import logging
import random
import time
from dataclasses import dataclass

import httpx

from kyb.merge import merge
from kyb.risk import assess
from kyb.schemas import CompanyQuery, KybResult, UnifiedProfile, VendorReport, VendorStatus
from kyb.vendors.base import NoMatch, NotApplicable, VendorAdapter

log = logging.getLogger("kyb")

_RETRY_STATUS = {429, 500, 502, 503, 504}


@dataclass
class RetryPolicy:
    timeout_s: float = 8.0
    retries: int = 2  # extra attempts after the first
    backoff_base_s: float = 0.25
    backoff_max_s: float = 4.0


def _retryable(exc: BaseException) -> bool:
    if isinstance(exc, (asyncio.TimeoutError, httpx.TimeoutException, httpx.TransportError)):
        return True
    return isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code in _RETRY_STATUS


def _describe(exc: BaseException) -> str:
    if isinstance(exc, httpx.HTTPStatusError):
        return f"HTTP {exc.response.status_code}"
    if isinstance(exc, (asyncio.TimeoutError, httpx.TimeoutException)):
        return "timeout"
    return f"{type(exc).__name__}: {exc}"


class Orchestrator:
    def __init__(
        self,
        adapters: list[VendorAdapter],
        transport: httpx.AsyncBaseTransport | None = None,
        policy: RetryPolicy | None = None,
    ) -> None:
        self.adapters = adapters
        self.transport = transport
        self.policy = policy or RetryPolicy()

    async def _call(
        self, adapter: VendorAdapter, query: CompanyQuery, so_far: UnifiedProfile
    ) -> tuple[VendorReport, UnifiedProfile | None]:
        p = self.policy
        start = time.monotonic()

        def report(status: VendorStatus, attempts: int, detail: str | None = None) -> VendorReport:
            return VendorReport(
                vendor=adapter.name,
                status=status,
                attempts=attempts,
                latency_ms=int((time.monotonic() - start) * 1000),
                detail=detail,
            )

        try:
            adapter.check_applicable(query)
        except NotApplicable as e:
            return report(VendorStatus.skipped, 0, str(e)), None

        async with httpx.AsyncClient(
            transport=self.transport,
            auth=adapter.auth(),
            headers={"User-Agent": "kyb-normalizer/0.1", **adapter.headers()},
            timeout=p.timeout_s,
        ) as client:
            for attempt in range(1, p.retries + 2):
                try:
                    raw = await asyncio.wait_for(adapter.fetch(client, query, so_far), p.timeout_s)
                    return report(VendorStatus.ok, attempt), adapter.normalize(raw)
                except NoMatch as e:
                    return report(VendorStatus.no_match, attempt, str(e)), None
                except NotApplicable as e:
                    return report(VendorStatus.skipped, attempt, str(e)), None
                except Exception as e:  # noqa: BLE001 -- one vendor must never sink the check
                    if not _retryable(e) or attempt > p.retries:
                        log.warning("vendor %s failed after %d attempt(s): %s", adapter.name, attempt, _describe(e))
                        return report(VendorStatus.failed, attempt, _describe(e)), None
                    delay = min(p.backoff_max_s, p.backoff_base_s * 2 ** (attempt - 1))
                    if isinstance(e, httpx.HTTPStatusError) and e.response.headers.get("Retry-After", "").isdigit():
                        delay = min(p.backoff_max_s, float(e.response.headers["Retry-After"]))
                    await asyncio.sleep(delay * random.uniform(0.5, 1.0))
        raise AssertionError("unreachable")

    async def _stage(
        self, stage: str, query: CompanyQuery, so_far: UnifiedProfile
    ) -> list[tuple[VendorReport, UnifiedProfile | None]]:
        adapters = [a for a in self.adapters if a.stage == stage]
        return list(await asyncio.gather(*(self._call(a, query, so_far) for a in adapters)))

    async def run(self, query: CompanyQuery) -> KybResult:
        registry = await self._stage("registry", query, UnifiedProfile())
        so_far = merge([f for _, f in registry if f])

        screening = await self._stage("screening", query, so_far)
        all_results = registry + screening

        profile = merge([f for _, f in all_results if f])
        reports = [r for r, _ in all_results]
        risk = assess(profile, reports, query.country)
        return KybResult(query=query, profile=profile, risk=risk, vendors=reports)
