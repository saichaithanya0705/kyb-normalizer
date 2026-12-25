import pytest

from kyb.config import Settings, build_orchestrator
from kyb.fixtures import FixtureTransport
from kyb.orchestrator import Orchestrator, RetryPolicy
from kyb.vendors.companies_house import CompaniesHouseAdapter
from kyb.vendors.gleif import GleifAdapter
from kyb.vendors.opensanctions import OpenSanctionsAdapter

FAST = RetryPolicy(timeout_s=1.0, retries=2, backoff_base_s=0.001, backoff_max_s=0.01)


@pytest.fixture
def anyio_backend():
    return "asyncio"


def make_orchestrator(transport=None, policy=FAST, ch_key="k", os_key="k") -> Orchestrator:
    return Orchestrator(
        [GleifAdapter(), CompaniesHouseAdapter(api_key=ch_key), OpenSanctionsAdapter(api_key=os_key)],
        transport=transport or FixtureTransport(),
        policy=policy,
    )


@pytest.fixture
def orch():
    return make_orchestrator()


@pytest.fixture
def default_orch():
    return build_orchestrator(Settings())
