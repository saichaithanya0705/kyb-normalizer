"""Public data model.

Two layers:

* ``CompanyQuery`` is what a caller sends.
* ``UnifiedProfile`` is what every vendor response is mapped into.

Every value in the profile is a ``Sourced[T]``: the value plus the vendor it
came from. A compliance reviewer must always be able to answer "where did this
come from?", so provenance is part of the type, not an afterthought.
"""

from __future__ import annotations

from datetime import date
from enum import StrEnum
from typing import Generic, Literal, TypeVar

from pydantic import BaseModel, Field, model_validator

T = TypeVar("T")


class CompanyQuery(BaseModel):
    name: str | None = Field(None, description="Legal or trading name")
    country: str = Field(..., min_length=2, max_length=2, description="ISO 3166-1 alpha-2")
    registration_number: str | None = Field(None, description="Local registry number")
    lei: str | None = Field(None, min_length=20, max_length=20, description="Legal Entity Identifier")

    @model_validator(mode="after")
    def _needs_an_identifier(self) -> CompanyQuery:
        if not (self.name or self.registration_number or self.lei):
            raise ValueError("send at least one of name, registration_number or lei")
        self.country = self.country.upper()
        if self.lei:
            self.lei = self.lei.upper()
        return self


class EntityStatus(StrEnum):
    active = "active"
    inactive = "inactive"
    dissolved = "dissolved"
    insolvency = "insolvency"  # liquidation, administration, receivership...
    unknown = "unknown"


class Sourced(BaseModel, Generic[T]):
    value: T
    source: str


class Address(BaseModel):
    lines: list[str] = []
    city: str | None = None
    region: str | None = None
    postal_code: str | None = None
    country: str | None = None

    def one_line(self) -> str:
        parts = [*self.lines, self.city, self.postal_code, self.country]
        return ", ".join(p for p in parts if p)


class Person(BaseModel):
    name: str  # always "First Last" after normalisation
    role: str  # director, secretary, ubo, ...
    source: str
    appointed_on: date | None = None
    nationality: str | None = None
    ownership: list[str] = []  # natures of control, for UBOs


class ScreeningHit(BaseModel):
    """A screening match against a sanctions / PEP / watchlist source."""

    subject: str  # who we screened: the company or a named person
    subject_type: Literal["company", "person"]
    relation: Literal["entity", "officer", "owner"]  # how the subject relates to the checked company
    matched_name: str
    score: float
    topics: list[str]  # e.g. "sanction", "role.pep", "crime"
    datasets: list[str]  # e.g. "us_ofac_sdn"
    entity_id: str
    source: str


class Conflict(BaseModel):
    field: str
    values: list[Sourced[str]]
    resolution: str  # which value we kept and why


class UnifiedProfile(BaseModel):
    legal_name: Sourced[str] | None = None
    status: Sourced[EntityStatus] | None = None
    jurisdiction: Sourced[str] | None = None
    registration_number: Sourced[str] | None = None
    lei: Sourced[str] | None = None
    incorporation_date: Sourced[date] | None = None
    registered_address: Sourced[Address] | None = None
    industry_codes: Sourced[list[str]] | None = None
    officers: list[Person] = []
    beneficial_owners: list[Person] = []
    screening_hits: list[ScreeningHit] = []
    conflicts: list[Conflict] = []
    flags: list[Sourced[str]] = []  # vendor-reported red flags, e.g. "lei_lapsed"


class VendorStatus(StrEnum):
    ok = "ok"
    no_match = "no_match"
    skipped = "skipped"  # not applicable or not configured
    failed = "failed"


class VendorReport(BaseModel):
    vendor: str
    status: VendorStatus
    attempts: int = 0
    latency_ms: int = 0
    detail: str | None = None


class RiskBand(StrEnum):
    low = "low"
    medium = "medium"
    high = "high"


class RiskReason(BaseModel):
    code: str
    points: int
    detail: str
    source: str | None = None


class RiskAssessment(BaseModel):
    score: int = Field(..., ge=0, le=100)
    band: RiskBand
    reasons: list[RiskReason]
    hard_stop: bool = False  # true when a rule alone forces manual review
    complete: bool = True  # false when a vendor we needed failed


class KybResult(BaseModel):
    query: CompanyQuery
    profile: UnifiedProfile
    risk: RiskAssessment
    vendors: list[VendorReport]
