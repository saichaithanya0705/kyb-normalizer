"""Each adapter's normalize() against the recorded fixture shapes."""

import json
from datetime import date
from pathlib import Path

from kyb.schemas import CompanyQuery, EntityStatus, Person, Sourced, UnifiedProfile
from kyb.vendors.companies_house import CompaniesHouseAdapter
from kyb.vendors.gleif import GleifAdapter
from kyb.vendors.opensanctions import OpenSanctionsAdapter

FIX = Path(__file__).resolve().parent.parent / "fixtures"


def gleif_record(lei):
    data = json.loads((FIX / "gleif" / "lei_records.json").read_text(encoding="utf-8"))["data"]
    return next(r for r in data if r["id"] == lei)


def ch_raw(number):
    return json.loads((FIX / "companies_house" / f"{number}.json").read_text(encoding="utf-8"))


def test_gleif_maps_core_fields():
    p = GleifAdapter().normalize(gleif_record("984500DEMO0NORTHW001"))
    assert p.legal_name.value == "Northwind Analytics Limited"
    assert p.legal_name.source == "gleif"
    assert p.lei.value == "984500DEMO0NORTHW001"
    assert p.registration_number.value == "09876543"
    assert p.status.value is EntityStatus.active
    assert p.incorporation_date.value == date(2016, 5, 12)
    assert p.registered_address.value.postal_code == "EC2A 4NE"
    assert p.flags == []


def test_gleif_lapsed_registration_is_a_flag():
    p = GleifAdapter().normalize(gleif_record("984500DEMO0BOREAL002"))
    assert [f.value for f in p.flags] == ["lei_lapsed"]


def test_companies_house_maps_people_and_flags():
    p = CompaniesHouseAdapter(api_key="k").normalize(ch_raw("09876543"))
    assert p.legal_name.value == "NORTHWIND ANALYTICS LTD"
    assert p.industry_codes.value == ["SIC:62020"]
    # Resigned director Thomas Brown is excluded; names are normalised.
    assert [o.name for o in p.officers] == ["Anika Patel", "Daniel Chukwuemeka Okafor"]
    assert [(u.name, u.role) for u in p.beneficial_owners] == [("Anika Patel", "ubo")]
    assert "ownership-of-shares-50-to-75-percent" in p.beneficial_owners[0].ownership


def test_companies_house_status_and_corporate_owner():
    raw = ch_raw("11223344")
    p = CompaniesHouseAdapter(api_key="k").normalize(raw)
    assert [f.value for f in p.flags] == ["accounts_overdue"]
    assert p.beneficial_owners[0].role == "corporate_owner"
    assert p.beneficial_owners[0].name == "Borealis Holdings (Cyprus) Limited"

    dissolved = CompaniesHouseAdapter(api_key="k").normalize(ch_raw("07001122"))
    assert dissolved.status.value is EntityStatus.dissolved


def test_companies_house_unknown_status_does_not_crash():
    raw = ch_raw("09876543")
    raw["profile"]["company_status"] = "some-new-status"
    p = CompaniesHouseAdapter(api_key="k").normalize(raw)
    assert p.status.value is EntityStatus.unknown


def test_opensanctions_screens_company_officers_and_owners_once_each():
    so_far = UnifiedProfile(
        legal_name=Sourced(value="Acme Ltd", source="companies_house"),
        officers=[Person(name="Jane Doe", role="director", source="companies_house")],
        beneficial_owners=[
            Person(name="Jane Doe", role="ubo", source="companies_house"),
            Person(name="Acme Holdings SA", role="corporate_owner", source="companies_house"),
        ],
    )
    subjects = OpenSanctionsAdapter(api_key="k").subjects(CompanyQuery(name="acme", country="GB"), so_far)
    assert [(s["type"], s["name"], s["relation"]) for s in subjects.values()] == [
        ("company", "Acme Ltd", "entity"),
        ("person", "Jane Doe", "officer"),
        ("company", "Acme Holdings SA", "owner"),
    ]


def test_opensanctions_drops_weak_non_matches():
    adapter = OpenSanctionsAdapter(api_key="k", min_score=0.7)
    raw = {
        "subjects": {"q0": {"type": "person", "name": "Jane Doe", "relation": "officer"}},
        "response": {
            "responses": {
                "q0": {
                    "results": [
                        {
                            "id": "a",
                            "caption": "Jane Doe",
                            "score": 0.91,
                            "match": True,
                            "datasets": ["x"],
                            "properties": {"topics": ["sanction"]},
                        },
                        {
                            "id": "b",
                            "caption": "Jane Dough",
                            "score": 0.41,
                            "match": False,
                            "datasets": ["y"],
                            "properties": {"topics": ["role.pep"]},
                        },
                    ]
                }
            }
        },
    }
    hits = adapter.normalize(raw).screening_hits
    assert [h.entity_id for h in hits] == ["a"]
    assert hits[0].relation == "officer"
