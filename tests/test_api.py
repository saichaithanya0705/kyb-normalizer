"""API tests through httpx's ASGI transport.

Starlette's TestClient now wants the separate ``httpx2`` package and warns
when it falls back to ``httpx``. Calling the ASGI app directly with the
``httpx`` we already depend on avoids the extra package and the warning.
ASGITransport does not run the lifespan, so the tests enter it themselves.
"""

from contextlib import asynccontextmanager

import httpx
import pytest

from kyb.main import app

pytestmark = pytest.mark.anyio


@asynccontextmanager
async def client():
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
            yield c


async def test_check_endpoint():
    async with client() as c:
        r = await c.post("/v1/kyb/check", json={"name": "Borealis Trade Solutions", "country": "gb"})
    assert r.status_code == 200
    body = r.json()
    assert body["query"]["country"] == "GB"
    assert body["risk"]["band"] == "high" and body["risk"]["hard_stop"] is True
    assert {v["vendor"] for v in body["vendors"]} == {"gleif", "companies_house", "opensanctions"}
    assert body["profile"]["legal_name"] == {"value": "BOREALIS TRADE SOLUTIONS LIMITED", "source": "companies_house"}


async def test_query_needs_an_identifier():
    async with client() as c:
        r = await c.post("/v1/kyb/check", json={"country": "GB"})
    assert r.status_code == 422


async def test_vendors_and_health():
    async with client() as c:
        assert (await c.get("/healthz")).json() == {"ok": True, "mode": "fixtures"}
        vendors = (await c.get("/v1/vendors")).json()
    assert [v["vendor"] for v in vendors] == ["gleif", "companies_house", "opensanctions"]
    assert all(v["status"] == "configured" for v in vendors)
