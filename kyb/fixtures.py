"""Offline vendor simulator.

``FixtureTransport`` is an ``httpx`` transport that answers GLEIF, Companies
House and OpenSanctions requests from the JSON files in ``fixtures/``. The
adapters run exactly the same code as in live mode -- only the transport
under the HTTP client changes. That is what makes the tests meaningful: they
exercise the real request building and the real response mapping.

The fixture data is synthetic (fictional companies and people) but follows
each vendor's documented response shape.

``fail`` lets a demo or test make a vendor return 503s, to show retries and
partial results.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import httpx

from kyb.normalize import company_key, person_key

DEFAULT_DIR = Path(os.environ.get("KYB_FIXTURES_DIR", Path(__file__).resolve().parent.parent / "fixtures"))


class FixtureTransport(httpx.MockTransport):
    def __init__(self, root: Path = DEFAULT_DIR, fail: set[str] | None = None) -> None:
        self.root = root
        self.fail = fail or set()
        self.calls: list[str] = []  # host+path of every request, for tests
        self._gleif = json.loads((root / "gleif" / "lei_records.json").read_text(encoding="utf-8"))["data"]
        self._ch = {
            p.stem: json.loads(p.read_text(encoding="utf-8")) for p in (root / "companies_house").glob("*.json")
        }
        self._os = json.loads((root / "opensanctions" / "entities.json").read_text(encoding="utf-8"))["entities"]
        super().__init__(self._handle)

    def _handle(self, request: httpx.Request) -> httpx.Response:
        host, path = request.url.host, request.url.path
        self.calls.append(f"{host}{path}")
        vendor = {
            "api.gleif.org": "gleif",
            "api.company-information.service.gov.uk": "companies_house",
            "api.opensanctions.org": "opensanctions",
        }.get(host)
        if vendor in self.fail:
            return httpx.Response(503, json={"error": "simulated outage"})
        if vendor == "gleif":
            return self._gleif_route(request)
        if vendor == "companies_house":
            return self._ch_route(request)
        if vendor == "opensanctions":
            return self._os_route(request)
        return httpx.Response(404, json={"error": f"no fixture for host {host}"})

    # --- GLEIF ---------------------------------------------------------------
    def _gleif_route(self, request: httpx.Request) -> httpx.Response:
        path, q = request.url.path, request.url.params
        if path.startswith("/api/v1/lei-records/"):
            lei = path.rsplit("/", 1)[-1]
            rec = next((r for r in self._gleif if r["id"] == lei), None)
            return httpx.Response(200, json={"data": rec}) if rec else httpx.Response(404, json={"errors": []})
        if path == "/api/v1/lei-records":
            country = q.get("filter[entity.legalAddress.country]")
            recs = [
                r for r in self._gleif if not country or r["attributes"]["entity"]["legalAddress"]["country"] == country
            ]
            if "filter[entity.registeredAs]" in q:
                recs = [
                    r for r in recs if r["attributes"]["entity"]["registeredAs"] == q["filter[entity.registeredAs]"]
                ]
            if "filter[entity.legalName]" in q:
                # The real API is a loose text match; mimic with "contains".
                key = company_key(q["filter[entity.legalName]"])
                recs = [r for r in recs if key in company_key(r["attributes"]["entity"]["legalName"]["name"])]
            return httpx.Response(200, json={"meta": {"pagination": {"total": len(recs)}}, "data": recs})
        return httpx.Response(404)

    # --- Companies House -----------------------------------------------------
    def _ch_route(self, request: httpx.Request) -> httpx.Response:
        if not request.headers.get("Authorization", "").startswith("Basic "):
            return httpx.Response(401, json={"error": "Invalid Authorization"})
        parts = request.url.path.strip("/").split("/")
        if parts == ["search", "companies"]:
            key = company_key(request.url.params.get("q", ""))
            items = [
                {
                    "title": c["profile"]["company_name"],
                    "company_number": n,
                    "company_status": c["profile"]["company_status"],
                    "kind": "searchresults#company",
                }
                for n, c in self._ch.items()
                if key and key in company_key(c["profile"]["company_name"])
            ]
            return httpx.Response(200, json={"items": items, "total_results": len(items), "kind": "search#companies"})
        if len(parts) >= 2 and parts[0] == "company" and parts[1] in self._ch:
            c = self._ch[parts[1]]
            if len(parts) == 2:
                return httpx.Response(200, json=c["profile"])
            if parts[2:] == ["officers"]:
                return httpx.Response(200, json=c["officers"])
            if parts[2:] == ["persons-with-significant-control"]:
                return httpx.Response(200, json=c["pscs"]) if c["pscs"]["items"] else httpx.Response(404)
        return httpx.Response(404, json={"errors": [{"error": "company-profile-not-found"}]})

    # --- OpenSanctions -------------------------------------------------------
    def _os_route(self, request: httpx.Request) -> httpx.Response:
        if not request.url.path.startswith("/match/"):
            return httpx.Response(404)
        body = json.loads(request.content)
        responses = {}
        for key, query in body["queries"].items():
            name = query["properties"]["name"][0]
            match_key = company_key if query["schema"] == "Company" else person_key
            results = []
            for e in self._os:
                if e["schema"] != query["schema"]:
                    continue
                if any(match_key(n) == match_key(name) for n in e["properties"]["name"]):
                    results.append({**e, "score": 0.97, "match": True, "target": True})
            responses[key] = {"status": 200, "results": results, "total": {"value": len(results), "relation": "eq"}}
        return httpx.Response(200, json={"responses": responses, "limit": 5})
