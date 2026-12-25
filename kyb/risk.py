"""Explainable, rule-based risk score.

Deliberately not a model: in compliance every point has to be justified to an
auditor, so each rule adds points *and* a human-readable reason with its
source. Weights live in one table so a compliance team can tune them.

Two rules matter more than the score:

* ``hard_stop`` -- some findings (a sanctions match, a dissolved company)
  force manual review no matter what the total is.
* ``complete``  -- if a vendor we needed failed or was skipped, the result is
  marked incomplete and can never come out as ``low``. "We could not screen"
  must never look the same as "we screened and found nothing".
"""

from __future__ import annotations

from datetime import date

from kyb.schemas import (
    EntityStatus,
    RiskAssessment,
    RiskBand,
    RiskReason,
    UnifiedProfile,
    VendorReport,
    VendorStatus,
)

WEIGHTS = {
    "sanctions_entity": 60,
    "sanctions_related": 45,
    "pep_person": 20,
    "watchlist_other": 25,
    "status_dissolved": 40,
    "status_insolvency": 30,
    "conflict_status": 15,
    "conflict_legal_name": 10,
    "conflict_other": 5,
    "recently_incorporated": 10,
    "no_beneficial_owner": 10,
    "high_risk_jurisdiction": 25,
    "flag": 5,
}

FLAG_WEIGHTS = {
    "insolvency_history": 10,
    "accounts_overdue": 10,
    "registered_office_in_dispute": 10,
    "confirmation_statement_overdue": 5,
    "lei_lapsed": 5,
}

# Example only. Load the current FATF "call for action" list in production.
HIGH_RISK_JURISDICTIONS = {"KP", "IR", "MM"}

# Vendors whose absence makes a result incomplete.
REQUIRED_STAGES = {"opensanctions": "sanctions screening"}

LOW_BELOW, MEDIUM_BELOW = 30, 60


def assess(
    profile: UnifiedProfile,
    vendors: list[VendorReport],
    country: str,
    today: date | None = None,
) -> RiskAssessment:
    today = today or date.today()
    reasons: list[RiskReason] = []
    hard_stop = False

    def add(code: str, detail: str, source: str | None = None, points: int | None = None) -> None:
        reasons.append(
            RiskReason(code=code, points=WEIGHTS[code] if points is None else points, detail=detail, source=source)
        )

    # 1. Screening hits
    for hit in profile.screening_hits:
        lists = ", ".join(hit.datasets[:3]) or "unknown list"
        who = f"{hit.relation} '{hit.subject}' matched '{hit.matched_name}' (score {hit.score})"
        if "sanction" in hit.topics:
            add(
                "sanctions_entity" if hit.relation == "entity" else "sanctions_related",
                f"Sanctions match: {who} on {lists}",
                hit.source,
            )
            hard_stop = True
        elif any(t.startswith("role.pep") for t in hit.topics):
            add("pep_person", f"PEP match: {who}", hit.source)
        else:
            add("watchlist_other", f"Watchlist match ({', '.join(hit.topics) or 'unspecified'}): {who}", hit.source)

    # 2. Registry status
    if profile.status:
        if profile.status.value in (EntityStatus.dissolved, EntityStatus.inactive):
            add("status_dissolved", f"Company status is {profile.status.value.value}", profile.status.source)
            hard_stop = True
        elif profile.status.value == EntityStatus.insolvency:
            add("status_insolvency", "Company is in an insolvency process", profile.status.source)

    # 3. Disagreements between vendors
    for c in profile.conflicts:
        code = {"status": "conflict_status", "legal_name": "conflict_legal_name"}.get(c.field, "conflict_other")
        shown = "; ".join(f"{v.source}: {v.value}" for v in c.values)
        add(code, f"Sources disagree on {c.field} ({shown})")

    # 4. Vendor-reported flags
    for f in profile.flags:
        add("flag", f"Flag: {f.value}", f.source, points=FLAG_WEIGHTS.get(f.value, WEIGHTS["flag"]))

    # 5. Structural signals
    if profile.incorporation_date and (today - profile.incorporation_date.value).days < 365:
        add(
            "recently_incorporated",
            f"Incorporated on {profile.incorporation_date.value}, under a year ago",
            profile.incorporation_date.source,
        )

    registry_ok = any(v.vendor == "companies_house" and v.status == VendorStatus.ok for v in vendors)
    if registry_ok and not profile.beneficial_owners:
        add("no_beneficial_owner", "Registry lists no person with significant control", "companies_house")

    jurisdiction = (profile.jurisdiction.value if profile.jurisdiction else country)[:2].upper()
    if jurisdiction in HIGH_RISK_JURISDICTIONS:
        add("high_risk_jurisdiction", f"Jurisdiction {jurisdiction} is on the high-risk list")

    # 6. Completeness
    complete = True
    by_name = {v.vendor: v for v in vendors}
    for name, what in REQUIRED_STAGES.items():
        v = by_name.get(name)
        if v is None:
            why = "not enabled"
        elif v.status in (VendorStatus.failed, VendorStatus.skipped):
            why = f"{v.status.value}: {v.detail}"
        else:
            continue
        complete = False
        reasons.append(
            RiskReason(
                code="incomplete",
                points=0,
                detail=f"{what} did not run ({why}); result cannot be low risk",
                source=name,
            )
        )

    score = min(100, sum(r.points for r in reasons))
    if hard_stop or score >= MEDIUM_BELOW:
        band = RiskBand.high
    elif score >= LOW_BELOW or not complete:
        band = RiskBand.medium
    else:
        band = RiskBand.low
    return RiskAssessment(score=score, band=band, reasons=reasons, hard_stop=hard_stop, complete=complete)
