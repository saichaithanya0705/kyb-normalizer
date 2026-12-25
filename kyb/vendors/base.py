"""The contract every vendor adapter implements.

An adapter has two jobs, kept apart on purpose:

1. ``fetch``     -- talk HTTP to the vendor and return its raw JSON.
2. ``normalize`` -- a *pure* function from that raw JSON to a ``UnifiedProfile``
                   fragment. No I/O, so it is trivially unit-testable against
                   recorded fixtures.

Adding vendor number 81 means writing one new class; the orchestrator, merge
and risk code do not change.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any, ClassVar, Literal

import httpx

from kyb.schemas import CompanyQuery, UnifiedProfile


class NoMatch(Exception):
    """The vendor answered correctly but has no record for this company."""


class NotApplicable(Exception):
    """The vendor does not cover this query (wrong country, missing key...)."""


class VendorAdapter(ABC):
    name: ClassVar[str]
    # Registry adapters run first, in parallel. Screening adapters run after,
    # because they need the names (company + officers + owners) the
    # registries discovered.
    stage: ClassVar[Literal["registry", "screening"]]
    base_url: str

    def check_applicable(self, query: CompanyQuery) -> None:  # noqa: B027 -- optional hook
        """Raise ``NotApplicable`` with a reason if this vendor should be skipped."""

    def auth(self) -> httpx.Auth | None:
        return None

    def headers(self) -> dict[str, str]:
        return {}

    @abstractmethod
    async def fetch(self, client: httpx.AsyncClient, query: CompanyQuery, so_far: UnifiedProfile) -> dict[str, Any]:
        """Call the vendor. Raise ``NoMatch`` when it has no record."""

    @abstractmethod
    def normalize(self, raw: dict[str, Any]) -> UnifiedProfile:
        """Map the vendor's raw response to the unified schema."""
