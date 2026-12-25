"""OpenSanctions -- sanctions, PEP and watchlist screening.

Runs in the *screening* stage: it screens the company **and** every officer
and beneficial owner the registry stage found, in one batched ``/match`` call.
Screening only the company name is a classic KYB gap: the company is clean,
its director is not.

Hosted API: https://api.opensanctions.org, needs an API key
(``Authorization: ApiKey <key>``; free keys exist for public-interest work,
commercial use is paid). The same API can be self-hosted with the open-source
``yente`` server, which needs no key -- point ``OPENSANCTIONS_BASE_URL`` at it.
"""

from __future__ import annotations

from typing import Any

import httpx

from kyb.schemas import CompanyQuery, ScreeningHit, UnifiedProfile
from kyb.vendors.base import NotApplicable, VendorAdapter

HOSTED = "https://api.opensanctions.org"


class OpenSanctionsAdapter(VendorAdapter):
    name = "opensanctions"
    stage = "screening"

    def __init__(
        self,
        api_key: str | None,
        base_url: str = HOSTED,
        dataset: str = "default",
        min_score: float = 0.7,
    ) -> None:
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")
        self.dataset = dataset
        self.min_score = min_score

    def check_applicable(self, query: CompanyQuery) -> None:
        if self.base_url == HOSTED and not self.api_key:
            raise NotApplicable("no OPENSANCTIONS_API_KEY set (or self-host yente)")

    def headers(self) -> dict[str, str]:
        return {"Authorization": f"ApiKey {self.api_key}"} if self.api_key else {}

    @staticmethod
    def subjects(query: CompanyQuery, so_far: UnifiedProfile) -> dict[str, dict[str, str]]:
        """Everyone we should screen, de-duplicated, keyed for the batch call."""
        company = so_far.legal_name.value if so_far.legal_name else query.name
        found: list[tuple[str, str, str]] = []
        if company:
            found.append(("company", company, "entity"))
        for p in so_far.officers:
            found.append(("person", p.name, "officer"))
        for p in so_far.beneficial_owners:
            found.append(("company" if p.role == "corporate_owner" else "person", p.name, "owner"))

        out: dict[str, dict[str, str]] = {}
        seen: set[tuple[str, str]] = set()
        for kind, name, relation in found:
            if (kind, name.casefold()) in seen:  # a director who is also the UBO is screened once
                continue
            seen.add((kind, name.casefold()))
            out[f"q{len(out)}"] = {"type": kind, "name": name, "relation": relation}
        return out

    async def fetch(self, client: httpx.AsyncClient, query: CompanyQuery, so_far: UnifiedProfile) -> dict[str, Any]:
        subjects = self.subjects(query, so_far)
        if not subjects:
            raise NotApplicable("no names to screen: registries found nothing and no name was sent")

        queries = {}
        for key, subj in subjects.items():
            props: dict[str, list[str]] = {"name": [subj["name"]]}
            if subj["type"] == "company":
                props["jurisdiction"] = [query.country.lower()]
            queries[key] = {
                "schema": "Company" if subj["type"] == "company" else "Person",
                "properties": props,
            }
        resp = await client.post(f"{self.base_url}/match/{self.dataset}", json={"queries": queries})
        resp.raise_for_status()
        return {"subjects": subjects, "response": resp.json()}

    def normalize(self, raw: dict[str, Any]) -> UnifiedProfile:
        profile = UnifiedProfile()
        for key, subj in raw["subjects"].items():
            answer = raw["response"].get("responses", {}).get(key, {})
            for r in answer.get("results", []):
                if not r.get("match") and r.get("score", 0) < self.min_score:
                    continue
                profile.screening_hits.append(
                    ScreeningHit(
                        subject=subj["name"],
                        subject_type=subj["type"],
                        relation=subj["relation"],
                        matched_name=r.get("caption", ""),
                        score=round(float(r.get("score", 0)), 3),
                        topics=r.get("properties", {}).get("topics", []),
                        datasets=r.get("datasets", []),
                        entity_id=r.get("id", ""),
                        source=self.name,
                    )
                )
        return profile
