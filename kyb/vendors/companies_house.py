"""UK Companies House public data API -- the registry of record for GB.

Needs a free API key (register an application on the Companies House
developer hub). The key is sent as the HTTP Basic username with an empty
password. Without a key the adapter reports ``skipped``, it does not fail.

One company check is four calls: search (if no number), profile, officers,
persons with significant control (PSC = beneficial owners). Officers and PSCs
are fetched concurrently.
"""

from __future__ import annotations

import asyncio
from datetime import date
from typing import Any

import httpx

from kyb.normalize import company_key, person_name
from kyb.schemas import (
    Address,
    CompanyQuery,
    EntityStatus,
    Person,
    Sourced,
    UnifiedProfile,
)
from kyb.vendors.base import NoMatch, NotApplicable, VendorAdapter

_STATUS_MAP = {
    "active": EntityStatus.active,
    "open": EntityStatus.active,
    "registered": EntityStatus.active,
    "dissolved": EntityStatus.dissolved,
    "closed": EntityStatus.dissolved,
    "converted-closed": EntityStatus.dissolved,
    "removed": EntityStatus.dissolved,
    "liquidation": EntityStatus.insolvency,
    "receivership": EntityStatus.insolvency,
    "administration": EntityStatus.insolvency,
    "voluntary-arrangement": EntityStatus.insolvency,
    "insolvency-proceedings": EntityStatus.insolvency,
}


class CompaniesHouseAdapter(VendorAdapter):
    name = "companies_house"
    stage = "registry"

    def __init__(
        self,
        api_key: str | None,
        base_url: str = "https://api.company-information.service.gov.uk",
    ) -> None:
        self.api_key = api_key
        self.base_url = base_url

    def check_applicable(self, query: CompanyQuery) -> None:
        if query.country != "GB":
            raise NotApplicable("covers GB companies only")
        if not self.api_key:
            raise NotApplicable("no COMPANIES_HOUSE_API_KEY set")

    def auth(self) -> httpx.Auth | None:
        return httpx.BasicAuth(self.api_key or "", "")

    async def _get(self, client: httpx.AsyncClient, path: str, **params) -> dict[str, Any]:
        resp = await client.get(f"{self.base_url}{path}", params=params or None)
        if resp.status_code == 404:
            raise NoMatch(path)
        resp.raise_for_status()
        return resp.json()

    async def fetch(self, client: httpx.AsyncClient, query: CompanyQuery, so_far: UnifiedProfile) -> dict[str, Any]:
        number = query.registration_number
        if not number:
            found = await self._get(client, "/search/companies", q=query.name, items_per_page=10)
            wanted = company_key(query.name or "")
            exact = [i for i in found.get("items", []) if company_key(i["title"]) == wanted]
            if len(exact) != 1:
                raise NoMatch(f"{len(exact)} exact name matches")
            number = exact[0]["company_number"]

        profile = await self._get(client, f"/company/{number}")

        async def optional(path: str) -> dict[str, Any]:
            # A company with no officers or PSCs on file returns 404; that is
            # an empty list, not a failed check.
            try:
                return await self._get(client, path)
            except NoMatch:
                return {"items": []}

        officers, pscs = await asyncio.gather(
            optional(f"/company/{number}/officers"),
            optional(f"/company/{number}/persons-with-significant-control"),
        )
        return {"profile": profile, "officers": officers, "pscs": pscs}

    def normalize(self, raw: dict[str, Any]) -> UnifiedProfile:
        p = raw["profile"]
        src = self.name

        def s(v):
            return Sourced(value=v, source=src)

        roa = p.get("registered_office_address") or {}
        address = Address(
            lines=[x for x in (roa.get("address_line_1"), roa.get("address_line_2")) if x],
            city=roa.get("locality"),
            region=roa.get("region"),
            postal_code=roa.get("postal_code"),
            # Companies House writes countries as words ("England", "Wales").
            country="GB",
        )

        profile = UnifiedProfile(
            legal_name=s(p["company_name"]),
            status=s(_STATUS_MAP.get(p.get("company_status", ""), EntityStatus.unknown)),
            jurisdiction=s("GB"),
            registration_number=s(p["company_number"]),
            registered_address=s(address),
        )
        if p.get("date_of_creation"):
            profile.incorporation_date = s(date.fromisoformat(p["date_of_creation"]))
        if p.get("sic_codes"):
            profile.industry_codes = s([f"SIC:{c}" for c in p["sic_codes"]])

        if p.get("has_insolvency_history"):
            profile.flags.append(s("insolvency_history"))
        if (p.get("accounts") or {}).get("overdue"):
            profile.flags.append(s("accounts_overdue"))
        if (p.get("confirmation_statement") or {}).get("overdue"):
            profile.flags.append(s("confirmation_statement_overdue"))
        if p.get("registered_office_is_in_dispute"):
            profile.flags.append(s("registered_office_in_dispute"))

        for o in raw["officers"].get("items", []):
            if o.get("resigned_on"):
                continue  # current officers only
            profile.officers.append(
                Person(
                    name=person_name(o["name"]),
                    role=o.get("officer_role", "officer"),
                    source=src,
                    appointed_on=date.fromisoformat(o["appointed_on"]) if o.get("appointed_on") else None,
                    nationality=o.get("nationality"),
                )
            )

        for psc in raw["pscs"].get("items", []):
            if psc.get("ceased_on"):
                continue
            kind = psc.get("kind", "")
            profile.beneficial_owners.append(
                Person(
                    name=person_name(psc["name"]) if "individual" in kind else psc["name"],
                    role="ubo" if "individual" in kind else "corporate_owner",
                    source=src,
                    nationality=psc.get("nationality"),
                    ownership=psc.get("natures_of_control", []),
                )
            )
        return profile
