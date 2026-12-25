from fastapi.testclient import TestClient

from kyb.main import app


def test_check_endpoint():
    with TestClient(app) as client:
        r = client.post("/v1/kyb/check", json={"name": "Borealis Trade Solutions", "country": "gb"})
    assert r.status_code == 200
    body = r.json()
    assert body["query"]["country"] == "GB"
    assert body["risk"]["band"] == "high" and body["risk"]["hard_stop"] is True
    assert {v["vendor"] for v in body["vendors"]} == {"gleif", "companies_house", "opensanctions"}
    assert body["profile"]["legal_name"] == {"value": "BOREALIS TRADE SOLUTIONS LIMITED", "source": "companies_house"}


def test_query_needs_an_identifier():
    with TestClient(app) as client:
        r = client.post("/v1/kyb/check", json={"country": "GB"})
    assert r.status_code == 422


def test_vendors_and_health():
    with TestClient(app) as client:
        assert client.get("/healthz").json() == {"ok": True, "mode": "fixtures"}
        vendors = client.get("/v1/vendors").json()
    assert [v["vendor"] for v in vendors] == ["gleif", "companies_house", "opensanctions"]
    assert all(v["status"] == "configured" for v in vendors)
