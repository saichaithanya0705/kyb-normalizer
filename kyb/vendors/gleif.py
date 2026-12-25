"""GLEIF -- the global Legal Entity Identifier index.

Free, no API key: https://api.gleif.org/api/v1
Docs: the "GLEIF API" page on gleif.org

Lookup order: by LEI if given, else by registration number + country, else by
legal name + country. A name search can return several records; we only accept
one whose normalised name equals the query's, and otherwise report no match
rather than guess.
"""

from __future__ import annotations

from datetime import date
from typing import Any

import httpx

from kyb.normalize import company_key
from kyb.schemas import (
    Address,
    CompanyQuery,
    EntityStatus,
    Sourced,
    UnifiedProfile,
)
from kyb.vendors.base import NoMatch, VendorAdapter

# GLEIF registration authority code for UK Companies House.
_RA_COMPANIES_HOUSE = "RA000585"


class GleifAdapter(VendorAdapter):
    name = "gleif"
    stage = "registry"

    def __init__(self, base_url: str = "https://api.gleif.org/api/v1") -> None:
        self.base_url = base_url

    async def fetch(self, client: httpx.AsyncClient, query: CompanyQuery, so_far: UnifiedProfile) -> dict[str, Any]:
        if query.lei:
            resp = await client.get(f"{self.base_url}/lei-records/{query.lei}")
            if resp.status_code == 404:
                raise NoMatch(f"no LEI record {query.lei}")
            resp.raise_for_status()
            return resp.json()["data"]

        if query.registration_number:
            params = {
                "filter[entity.registeredAs]": query.registration_number,
                "filter[entity.legalAddress.country]": query.country,
            }
        else:
            params = {
                "filter[entity.legalName]": query.name or "",
                "filter[entity.legalAddress.country]": query.country,
            }
        resp = await client.get(f"{self.base_url}/lei-records", params={**params, "page[size]": 10})
        resp.raise_for_status()
        records = resp.json().get("data", [])

        if query.registration_number:
            candidates = records
        else:
            wanted = company_key(query.name or "")
            candidates = [r for r in records if company_key(r["attributes"]["entity"]["legalName"]["name"]) == wanted]
        if len(candidates) != 1:
            raise NoMatch(f"{len(candidates)} exact candidates in {len(records)} results")
        return candidates[0]

    def normalize(self, raw: dict[str, Any]) -> UnifiedProfile:
        attrs = raw["attributes"]
        entity = attrs["entity"]
        reg = attrs["registration"]
        src = self.name

        def s(v):
            return Sourced(value=v, source=src)

        legal = entity.get("legalAddress") or {}
        address = Address(
            lines=[line for line in legal.get("addressLines", []) if line],
            city=legal.get("city"),
            region=legal.get("region"),
            postal_code=legal.get("postalCode"),
            country=legal.get("country"),
        )

        profile = UnifiedProfile(
            legal_name=s(entity["legalName"]["name"]),
            status=s(EntityStatus.active if entity.get("status") == "ACTIVE" else EntityStatus.inactive),
            jurisdiction=s(entity.get("jurisdiction")) if entity.get("jurisdiction") else None,
            lei=s(attrs["lei"]),
            registered_address=s(address),
        )
        if entity.get("registeredAs"):
            profile.registration_number = s(entity["registeredAs"])
        if entity.get("creationDate"):
            profile.incorporation_date = s(date.fromisoformat(entity["creationDate"][:10]))

        # GLEIF-specific red flags. A LAPSED LEI means the entity stopped
        # renewing its reference data, which is a data-quality signal.
        if reg.get("status") and reg["status"] != "ISSUED":
            profile.flags.append(s(f"lei_{reg['status'].lower()}"))
        if reg.get("corroborationLevel") not in (None, "FULLY_CORROBORATED"):
            profile.flags.append(s(f"lei_corroboration_{reg['corroborationLevel'].lower()}"))
        ra = (entity.get("registeredAt") or {}).get("id")
        if ra and ra != _RA_COMPANIES_HOUSE and address.country == "GB":
            profile.flags.append(s("lei_registration_authority_not_companies_house"))
        return profile
