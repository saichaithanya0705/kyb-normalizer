"""Settings from environment variables. No secrets in code or in the repo."""

from __future__ import annotations

import os
from dataclasses import dataclass, field

import httpx

from kyb.fixtures import FixtureTransport
from kyb.orchestrator import Orchestrator, RetryPolicy
from kyb.vendors.base import VendorAdapter
from kyb.vendors.companies_house import CompaniesHouseAdapter
from kyb.vendors.gleif import GleifAdapter
from kyb.vendors.opensanctions import HOSTED, OpenSanctionsAdapter


@dataclass
class Settings:
    # "fixtures" (default): offline, synthetic data, works with zero setup.
    # "live": real HTTP calls to the vendors.
    mode: str = "fixtures"
    companies_house_api_key: str | None = None
    opensanctions_api_key: str | None = None
    opensanctions_base_url: str = HOSTED
    timeout_s: float = 8.0
    retries: int = 2
    fixture_fail: set[str] = field(default_factory=set)

    @classmethod
    def from_env(cls) -> Settings:
        e = os.environ.get
        return cls(
            mode=e("KYB_MODE", "fixtures"),
            companies_house_api_key=e("COMPANIES_HOUSE_API_KEY") or None,
            opensanctions_api_key=e("OPENSANCTIONS_API_KEY") or None,
            opensanctions_base_url=e("OPENSANCTIONS_BASE_URL", HOSTED),
            timeout_s=float(e("KYB_TIMEOUT_S", "8")),
            retries=int(e("KYB_RETRIES", "2")),
            fixture_fail={v for v in e("KYB_FIXTURE_FAIL", "").split(",") if v},
        )


def build_orchestrator(settings: Settings) -> Orchestrator:
    transport: httpx.AsyncBaseTransport | None = None
    ch_key, os_key = settings.companies_house_api_key, settings.opensanctions_api_key
    if settings.mode == "fixtures":
        transport = FixtureTransport(fail=settings.fixture_fail)
        # The simulator accepts any key, so every vendor runs offline.
        ch_key, os_key = ch_key or "fixture-key", os_key or "fixture-key"

    adapters: list[VendorAdapter] = [
        GleifAdapter(),
        CompaniesHouseAdapter(api_key=ch_key),
        OpenSanctionsAdapter(api_key=os_key, base_url=settings.opensanctions_base_url),
    ]
    policy = RetryPolicy(timeout_s=settings.timeout_s, retries=settings.retries)
    return Orchestrator(adapters, transport=transport, policy=policy)
