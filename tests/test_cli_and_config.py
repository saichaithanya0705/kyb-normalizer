import pytest

from kyb.cli import main
from kyb.config import Settings, build_orchestrator
from kyb.risk import assess
from kyb.schemas import RiskBand, UnifiedProfile, VendorReport, VendorStatus


def test_vendor_subset():
    orch = build_orchestrator(Settings(vendors={"gleif"}))
    assert [a.name for a in orch.adapters] == ["gleif"]


def test_unknown_vendor_and_mode_rejected():
    with pytest.raises(ValueError, match="unknown vendor"):
        build_orchestrator(Settings(vendors={"gleif", "typo"}))
    with pytest.raises(ValueError, match="KYB_MODE"):
        build_orchestrator(Settings(mode="Live"))


def test_screening_not_enabled_is_incomplete_not_low():
    risk = assess(UnifiedProfile(), [VendorReport(vendor="gleif", status=VendorStatus.ok)], "GB")
    assert risk.complete is False and risk.band is RiskBand.medium
    assert "not enabled" in risk.reasons[0].detail


def test_cli_summary(capsys):
    assert main(["--name", "Northwind Analytics Ltd", "--country", "GB"]) == 0
    out = capsys.readouterr().out
    assert "mode=fixtures vendors=gleif,companies_house,opensanctions" in out
    assert "984500DEMO0NORTHW001   [from gleif]" in out
    assert "Risk: low (score 0" in out


def test_cli_gleif_only_with_raw(capsys):
    assert main(["--reg", "09876543", "--country", "GB", "--vendors", "gleif", "--show-raw"]) == 0
    out = capsys.readouterr().out
    assert "mode=fixtures vendors=gleif" in out
    assert "--- GET https://api.gleif.org/api/v1/lei-records?" in out
    assert '"registeredAs": "09876543"' in out
    assert "complete=False" in out


def test_cli_bad_input(capsys):
    assert main(["--country", "GB"]) == 2
    assert "send at least one of" in capsys.readouterr().err
