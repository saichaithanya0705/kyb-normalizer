import pytest

from kyb.normalize import company_key, person_key, person_name, postcode_key


@pytest.mark.parametrize(
    "a,b",
    [
        ("NORTHWIND ANALYTICS LTD", "Northwind Analytics Limited"),
        ("Acme & Sons plc", "ACME AND SONS P.L.C."),
        ("Café Société SA", "cafe societe"),
    ],
)
def test_company_names_that_mean_the_same_thing(a, b):
    assert company_key(a) == company_key(b)


def test_different_companies_stay_different():
    assert company_key("Northwind Analytics Ltd") != company_key("Northwind Logistics Ltd")


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("PATEL, Anika", "Anika Patel"),  # Companies House officer format
        ("Ms Anika Patel", "Anika Patel"),  # Companies House PSC format
        ("VOLKOV, Igor Petrovich", "Igor Petrovich Volkov"),
        ("SMITH-JONES, mary", "Mary Smith-Jones"),
    ],
)
def test_person_name(raw, expected):
    assert person_name(raw) == expected


def test_person_key_ignores_order_and_honorific():
    assert person_key("PATEL, Anika") == person_key("Mrs Anika Patel")


def test_postcode_key():
    assert postcode_key(" ec2a 4ne ") == postcode_key("EC2A4NE") == "EC2A4NE"
    assert postcode_key(None) is None
