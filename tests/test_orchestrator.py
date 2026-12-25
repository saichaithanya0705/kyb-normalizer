"""End-to-end through the real adapters, with the HTTP layer simulated."""

import asyncio
import json

import httpx
import pytest

from conftest import FAST, make_orchestrator
from kyb.fixtures import FixtureTransport
from kyb.orchestrator import RetryPolicy
from kyb.schemas import CompanyQuery, RiskBand, VendorStatus

pytestmark = pytest.mark.anyio


def statuses(result):
    return {v.vendor: v.status for v in result.vendors}


async def test_clean_company_end_to_end(orch):
    r = await orch.run(CompanyQuery(name="Northwind Analytics Ltd", country="GB"))
    assert set(statuses(r).values()) == {VendorStatus.ok}
    assert r.profile.lei.value == "984500DEMO0NORTHW001"  # from GLEIF
    assert r.profile.legal_name.source == "companies_house"  # registry of record wins
    assert r.profile.conflicts == []
    assert r.risk.band is RiskBand.low


async def test_sanctioned_director_and_owner_found_via_registry_data(orch):
    r = await orch.run(CompanyQuery(name="Borealis Trade Solutions", country="GB"))
    assert r.risk.hard_stop and r.risk.band is RiskBand.high
    hits = {(h.relation, h.subject) for h in r.profile.screening_hits}
    assert hits == {("officer", "Igor Petrovich Volkov"), ("owner", "Borealis Holdings (Cyprus) Limited")}
    assert [c.field for c in r.profile.conflicts] == ["registered_address"]


async def test_stale_gleif_status_is_a_conflict(orch):
    r = await orch.run(CompanyQuery(registration_number="07001122", country="GB"))
    assert r.profile.status.value.value == "dissolved"
    assert "status" in [c.field for c in r.profile.conflicts]
    assert r.risk.hard_stop


async def test_screening_request_contains_officers():
    seen = {}

    class Spy(FixtureTransport):
        def _os_route(self, request):
            seen["body"] = json.loads(request.content)
            return super()._os_route(request)

    await make_orchestrator(Spy()).run(CompanyQuery(name="Northwind Analytics Ltd", country="GB"))
    names = [q["properties"]["name"][0] for q in seen["body"]["queries"].values()]
    assert names == ["NORTHWIND ANALYTICS LTD", "Anika Patel", "Daniel Chukwuemeka Okafor"]


async def test_vendor_outage_gives_partial_result_not_an_error():
    r = await make_orchestrator(FixtureTransport(fail={"opensanctions"})).run(
        CompanyQuery(name="Northwind Analytics Ltd", country="GB")
    )
    report = next(v for v in r.vendors if v.vendor == "opensanctions")
    assert report.status is VendorStatus.failed
    assert report.attempts == FAST.retries + 1
    assert report.detail == "HTTP 503"
    assert r.profile.legal_name is not None  # registry data still there
    assert r.risk.complete is False and r.risk.band is not RiskBand.low


async def test_transient_error_is_retried_then_succeeds():
    inner = FixtureTransport()
    failures = {"left": 2}

    def flaky(request):
        if request.url.host == "api.gleif.org" and failures["left"]:
            failures["left"] -= 1
            return httpx.Response(502)
        return inner.handle_request(request)

    r = await make_orchestrator(httpx.MockTransport(flaky)).run(
        CompanyQuery(name="Northwind Analytics Ltd", country="GB")
    )
    gleif = next(v for v in r.vendors if v.vendor == "gleif")
    assert (gleif.status, gleif.attempts) == (VendorStatus.ok, 3)


async def test_auth_error_is_not_retried():
    def unauthorized(request):
        return httpx.Response(401)

    r = await make_orchestrator(httpx.MockTransport(unauthorized)).run(CompanyQuery(name="X Ltd", country="GB"))
    ch = next(v for v in r.vendors if v.vendor == "companies_house")
    assert (ch.status, ch.attempts, ch.detail) == (VendorStatus.failed, 1, "HTTP 401")


async def test_slow_vendor_times_out():
    inner = FixtureTransport()

    class Slow(httpx.AsyncBaseTransport):
        async def handle_async_request(self, request):
            if request.url.host == "api.gleif.org":
                await asyncio.sleep(5)
            return inner.handle_request(request)

    policy = RetryPolicy(timeout_s=0.05, retries=1, backoff_base_s=0.001)
    r = await make_orchestrator(Slow(), policy=policy).run(CompanyQuery(name="Northwind Analytics Ltd", country="GB"))
    gleif = next(v for v in r.vendors if v.vendor == "gleif")
    assert (gleif.status, gleif.detail, gleif.attempts) == (VendorStatus.failed, "timeout", 2)
    assert statuses(r)["companies_house"] is VendorStatus.ok


async def test_vendor_routing_by_country_and_missing_keys():
    r = await make_orchestrator(ch_key=None).run(CompanyQuery(name="Northwind Analytics Ltd", country="GB"))
    assert statuses(r)["companies_house"] is VendorStatus.skipped

    r = await make_orchestrator().run(CompanyQuery(name="Some GmbH", country="DE"))
    ch = next(v for v in r.vendors if v.vendor == "companies_house")
    assert ch.status is VendorStatus.skipped and "GB" in ch.detail


async def test_vendor_schema_change_fails_that_vendor_only():
    inner = FixtureTransport()

    def broken_gleif(request):
        if request.url.host == "api.gleif.org":
            return httpx.Response(
                200, json={"data": [{"attributes": {"entity": {"legalName": {"name": "Northwind Analytics Ltd"}}}}]}
            )
        return inner.handle_request(request)

    r = await make_orchestrator(httpx.MockTransport(broken_gleif)).run(
        CompanyQuery(name="Northwind Analytics Ltd", country="GB")
    )
    gleif = next(v for v in r.vendors if v.vendor == "gleif")
    assert gleif.status is VendorStatus.failed and gleif.attempts == 1 and "KeyError" in gleif.detail
    assert statuses(r)["companies_house"] is VendorStatus.ok


async def test_unknown_company_is_no_match_not_failure(orch):
    r = await orch.run(CompanyQuery(name="Nobody Ever Ltd", country="GB"))
    assert statuses(r)["gleif"] is VendorStatus.no_match
    assert statuses(r)["companies_house"] is VendorStatus.no_match
