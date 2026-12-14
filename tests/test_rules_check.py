"""Regression tests for rules_check.py (v1.2.7 audit fixes).

Each test loads a negative fixture from kit/examples/regression_*.json
and asserts it FAILS with exactly one error of the expected check.
The fixtures are documented in kit/README.md ("Regression fixtures").
"""
import json
import subprocess
import sys
from pathlib import Path

from rules_check import check_spec

ROOT = Path(__file__).resolve().parent.parent
KIT = ROOT / "kit"
CONFIG = json.loads((KIT / "config.json").read_text(encoding="utf-8"))


def load_fixture(name):
    return json.loads((KIT / "examples" / name).read_text(encoding="utf-8"))


def errors_for(spec):
    findings, _stats, _skipped = check_spec(spec, CONFIG)
    return [f for f in findings if f["severity"] == "error"]


def test_power_pins_int_fails():
    """Audit P0: power_pins: 42 (a bare int) used to PASS."""
    errors = errors_for(load_fixture("regression_power_pins_int.json"))
    assert [f["check"] for f in errors] == ["power_pins-not-a-list"]


def test_object_pin_fails():
    """Audit P0: a net pin given as an object used to PASS."""
    errors = errors_for(load_fixture("regression_object_pin.json"))
    assert [f["check"] for f in errors] == ["net-pin-not-a-string"]


def test_no_connect_unknown_pin_fails():
    """Audit P1: no_connect with a nonexistent pin (Z99.1) used to PASS."""
    errors = errors_for(load_fixture("regression_no_connect_unknown.json"))
    assert [f["check"] for f in errors] == ["unknown-reference"]


def test_footprint_unverified_fails():
    """Audit P1: a footprint of UNVERIFIED used to PASS (BOM rule)."""
    errors = errors_for(load_fixture("regression_footprint_unverified.json"))
    assert [f["check"] for f in errors] == ["part-missing-footprint"]


def test_clean_spec_passes():
    """The same shape without any defect must still PASS."""
    spec = load_fixture("regression_footprint_unverified.json")
    spec["parts"][0]["footprint"] = "QFN-56"
    findings, _stats, _skipped = check_spec(spec, CONFIG)
    assert findings == []


def test_pins_int_fails_once():
    """pins: 42 fails once (pins-not-a-list), not twice via check 13."""
    spec = load_fixture("regression_footprint_unverified.json")
    spec["parts"][0]["footprint"] = "QFN-56"
    spec["parts"][0]["pins"] = 42
    errors = errors_for(spec)
    assert [f["check"] for f in errors] == ["pins-not-a-list"]


def test_footprint_unverified_case_insensitive():
    """UNVERIFIED is matched case-insensitively, like the BOM rule."""
    spec = load_fixture("regression_footprint_unverified.json")
    spec["parts"][0]["footprint"] = "unverified"
    errors = errors_for(spec)
    assert [f["check"] for f in errors] == ["part-missing-footprint"]


def test_footprint_unverified_prefix_fails():
    """A footprint starting with UNVERIFIED is not a real footprint."""
    spec = load_fixture("regression_footprint_unverified.json")
    spec["parts"][0]["footprint"] = "UNVERIFIED - TBD"
    errors = errors_for(spec)
    assert [f["check"] for f in errors] == ["part-missing-footprint"]


def test_no_connect_unknown_pin_number_still_fails():
    """no_connect U1.99 (part exists, pin does not) stays unknown-pin."""
    spec = load_fixture("regression_no_connect_unknown.json")
    spec["no_connect"] = ["U1.99"]
    errors = errors_for(spec)
    assert [f["check"] for f in errors] == ["unknown-pin"]


def test_no_connect_malformed_string_fails():
    """no_connect "invalid" (no dot, not a pin ref) is malformed-pin."""
    spec = load_fixture("regression_no_connect_unknown.json")
    spec["no_connect"] = ["invalid"]
    errors = errors_for(spec)
    assert [f["check"] for f in errors] == ["malformed-pin"]


def test_power_pins_int_cli_exit_code():
    """End to end: the CLI exits 1 on the power_pins: 42 fixture."""
    result = subprocess.run(
        [sys.executable, str(KIT / "rules_check.py"),
         str(KIT / "examples" / "regression_power_pins_int.json")],
        capture_output=True, text=True)
    assert result.returncode == 1
    assert "power_pins-not-a-list" in result.stdout


# --- v1.3.0: net identity, placeholder completeness, decoupling, parser ---

def test_duplicate_net_name_fails():
    """Two disjoint nets both called GND used to PASS (two islands)."""
    errors = errors_for(load_fixture("regression_duplicate_net_name.json"))
    assert [f["check"] for f in errors] == ["duplicate-net-name"]


def test_net_without_name_fails():
    """A net with an empty name used to PASS."""
    errors = errors_for(load_fixture("regression_net_no_name.json"))
    assert [f["check"] for f in errors] == ["net-missing-name"]


def test_duplicate_pin_in_net_fails_once_with_right_message():
    """U1.2 twice in GND used to report a fake 'pin on two nets'."""
    errors = errors_for(load_fixture("regression_duplicate_pin_in_net.json"))
    assert [f["check"] for f in errors] == ["duplicate-pin-in-net"]


def test_value_unverified_fails():
    """value: UNVERIFIED used to PASS while footprint: UNVERIFIED failed."""
    errors = errors_for(load_fixture("regression_value_unverified.json"))
    assert [f["check"] for f in errors] == ["part-missing-value"]


def test_missing_mpn_fails():
    """A part without an MPN used to PASS gate 0 (Stage 1 requires it)."""
    errors = errors_for(load_fixture("regression_missing_mpn.json"))
    assert [f["check"] for f in errors] == ["part-missing-mpn"]


def test_missing_mpn_allowed_when_config_off():
    """config bom.require_mpn=false turns the MPN check off."""
    spec = load_fixture("regression_missing_mpn.json")
    config = json.loads(json.dumps(CONFIG))
    config["bom"]["require_mpn"] = False
    findings, _stats, _skipped = check_spec(spec, config)
    assert [f for f in findings if f["severity"] == "error"] == []


def test_bad_outline_fails():
    """outline_mm [-50, 0] used to PASS and explode later in geometry."""
    errors = errors_for(load_fixture("regression_bad_outline.json"))
    assert [f["check"] for f in errors] == ["board-bad-outline"]


def test_unknown_fab_warns_not_errors():
    """fab: banana used to PASS silently; now a warning, not an error."""
    spec = load_fixture("regression_footprint_unverified.json")
    spec["parts"][0]["footprint"] = "QFN-56"
    spec["board"]["fab"] = "banana"
    findings, _stats, _skipped = check_spec(spec, CONFIG)
    assert [f["check"] for f in findings] == ["unknown-fab"]
    assert findings[0]["severity"] == "warning"


def test_cap_on_signal_net_is_not_decoupling():
    """A cap sharing only a signal net with the IC used to satisfy the
    decoupling check while the power pins had nothing."""
    spec = load_fixture("regression_footprint_unverified.json")
    spec["parts"][0]["footprint"] = "QFN-56"
    spec["parts"][0]["power_pins"] = ["1", "2"]
    spec["nets"] = [
        {"name": "+3V3", "pins": ["U1.1"]},
        {"name": "GND", "pins": ["U1.2"]},
        {"name": "SIG", "pins": ["U1.3", "C1.1"]},
        {"name": "SIG2", "pins": ["U1.4", "C1.2"]},
    ]
    spec["no_connect"] = ["U1.5", "U1.6", "U1.7", "U1.8"]
    findings, _stats, _skipped = check_spec(spec, CONFIG)
    assert "no-decoupling" in [f["check"] for f in findings]


def test_capacitance_parser_units():
    """µ, optional F and mF parse; a bare number does not."""
    from rules_check import parse_capacitance_uf
    assert parse_capacitance_uf("10uF") == 10.0
    assert parse_capacitance_uf("10µF") == 10.0
    assert parse_capacitance_uf("10μF") == 10.0
    assert parse_capacitance_uf("4.7u") == 4.7
    assert parse_capacitance_uf("100n") == 0.1
    assert parse_capacitance_uf("100nF") == 0.1
    assert parse_capacitance_uf("10mF") == 10000.0
    assert parse_capacitance_uf("10") is None
    assert parse_capacitance_uf("10k") is None


def test_bulk_cap_with_micro_sign_passes():
    """A 10µF bulk cap used to trigger a false no-bulk-cap warning."""
    spec = load_fixture("regression_footprint_unverified.json")
    spec["parts"][0]["footprint"] = "QFN-56"
    spec["parts"][1]["value"] = "10µF"
    findings, _stats, _skipped = check_spec(spec, CONFIG)
    assert findings == []
