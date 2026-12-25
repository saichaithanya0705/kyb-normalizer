from datetime import date

from kyb.merge import merge
from kyb.risk import assess
from kyb.schemas import (
    Address,
    EntityStatus,
    RiskBand,
    ScreeningHit,
    Sourced,
    UnifiedProfile,
    VendorReport,
    VendorStatus,
)


def frag(source, **fields):
    return UnifiedProfile(**{k: Sourced(value=v, source=source) for k, v in fields.items()})


def ok(*names):
    return [VendorReport(vendor=n, status=VendorStatus.ok) for n in names]


def test_formatting_differences_are_not_conflicts():
    merged = merge(
        [
            frag("gleif", legal_name="Northwind Analytics Limited", registered_address=Address(postal_code="EC2A 4NE")),
            frag(
                "companies_house",
                legal_name="NORTHWIND ANALYTICS LTD",
                registered_address=Address(postal_code="ec2a4ne"),
            ),
        ]
    )
    assert merged.conflicts == []
    # Registry of record wins regardless of the order fragments arrive in.
    assert merged.legal_name.source == "companies_house"


def test_real_disagreement_is_recorded_with_both_values():
    merged = merge(
        [
            frag("companies_house", status=EntityStatus.dissolved),
            frag("gleif", status=EntityStatus.active),
        ]
    )
    assert merged.status.value is EntityStatus.dissolved
    (c,) = merged.conflicts
    assert c.field == "status"
    assert [(v.source, v.value) for v in c.values] == [("companies_house", "dissolved"), ("gleif", "active")]


def test_insolvency_vs_active_is_expected_not_a_conflict():
    merged = merge([frag("companies_house", status=EntityStatus.insolvency), frag("gleif", status=EntityStatus.active)])
    assert merged.conflicts == []


def test_clean_company_is_low():
    risk = assess(UnifiedProfile(), ok("gleif", "opensanctions"), "GB")
    assert (risk.score, risk.band, risk.hard_stop, risk.complete) == (0, RiskBand.low, False, True)


def test_sanctioned_officer_is_a_hard_stop():
    profile = UnifiedProfile(
        screening_hits=[
            ScreeningHit(
                subject="Jane Doe",
                subject_type="person",
                relation="officer",
                matched_name="Jane Doe",
                score=0.95,
                topics=["sanction"],
                datasets=["us_ofac_sdn"],
                entity_id="x",
                source="opensanctions",
            )
        ]
    )
    risk = assess(profile, ok("opensanctions"), "GB")
    assert risk.hard_stop and risk.band is RiskBand.high
    assert risk.reasons[0].code == "sanctions_related"
    assert "us_ofac_sdn" in risk.reasons[0].detail


def test_could_not_screen_is_never_low():
    vendors = [VendorReport(vendor="opensanctions", status=VendorStatus.failed, detail="HTTP 503")]
    risk = assess(UnifiedProfile(), vendors, "GB")
    assert risk.score == 0
    assert risk.complete is False
    assert risk.band is RiskBand.medium
    assert risk.reasons[0].code == "incomplete"


def test_recent_incorporation_and_missing_ubo():
    profile = frag("companies_house", incorporation_date=date(2026, 8, 3))
    risk = assess(profile, ok("companies_house", "opensanctions"), "GB", today=date(2026, 12, 25))
    assert {r.code for r in risk.reasons} == {"recently_incorporated", "no_beneficial_owner"}
    assert risk.score == 20 and risk.band is RiskBand.low


def test_score_is_capped_at_100():
    hits = [
        ScreeningHit(
            subject=f"p{i}",
            subject_type="person",
            relation="officer",
            matched_name=f"p{i}",
            score=0.9,
            topics=["sanction"],
            datasets=[],
            entity_id=str(i),
            source="opensanctions",
        )
        for i in range(5)
    ]
    assert assess(UnifiedProfile(screening_hits=hits), ok("opensanctions"), "GB").score == 100
