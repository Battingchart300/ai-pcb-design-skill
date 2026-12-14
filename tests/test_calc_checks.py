"""Tests for the v1.4.0 calculators: impedance_check, voltage_drop_check,
thermal_check, crystal_check.

Each calculator: good example PASSes, its regression fixture FAILs,
a missing required input is an UNKNOWN error (never assumed, never a
silent pass), bool/NaN inputs are rejected cleanly, and an absent
section is NOTE + SKIP exit 0. Impedance also covers CLI mode.
"""
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
KIT = ROOT / "kit"
EXAMPLES = KIT / "examples"


def run(script, *args):
    return subprocess.run([sys.executable, str(KIT / script), *args],
                          capture_output=True, text=True)


def run_spec(tmp_path, script, spec):
    path = tmp_path / "spec.json"
    path.write_text(json.dumps(spec), encoding="utf-8")
    return run(script, str(path))


# --- impedance_check ---------------------------------------------------

GOOD_PAIR = {"name": "USB", "type": "microstrip", "target_ohm": 90,
             "width_mm": 0.25, "spacing_mm": 0.15, "height_mm": 0.21,
             "copper_oz": 1, "er": 4.3}


def test_impedance_good_example_passes():
    result = run("impedance_check.py", str(EXAMPLES / "calc_spec.json"))
    assert result.returncode == 0
    assert "PASS USB_DP_DM" in result.stdout
    assert "PASS PCIE_TX" in result.stdout  # stripline too


def test_impedance_regression_fixture_fails():
    result = run("impedance_check.py",
                 str(EXAMPLES / "regression_calc_impedance.json"))
    assert result.returncode == 1
    assert "impedance-out-of-tolerance" in result.stdout
    assert "suggested width" in result.stdout


def test_impedance_missing_er_is_unknown(tmp_path):
    pair = {k: v for k, v in GOOD_PAIR.items() if k != "er"}
    result = run_spec(tmp_path, "impedance_check.py",
                      {"diff_pairs": [pair]})
    assert result.returncode == 1
    assert "UNKNOWN — declare er" in result.stdout


def test_impedance_bool_width_rejected(tmp_path):
    result = run_spec(tmp_path, "impedance_check.py",
                      {"diff_pairs": [dict(GOOD_PAIR, width_mm=True)]})
    assert result.returncode == 1
    assert "width_mm must be a finite number" in result.stdout
    assert "Traceback" not in result.stderr


def test_impedance_nan_rejected(tmp_path):
    path = tmp_path / "spec.json"
    path.write_text('{"diff_pairs": [{"name": "USB", "type": '
                    '"microstrip", "target_ohm": 90, "width_mm": NaN, '
                    '"spacing_mm": 0.15, "height_mm": 0.21, "er": 4.3}]}',
                    encoding="utf-8")
    result = run("impedance_check.py", str(path))
    assert result.returncode == 1
    assert "width_mm must be a finite number" in result.stdout


def test_impedance_absent_section_skips(tmp_path):
    result = run_spec(tmp_path, "impedance_check.py", {"board": {}})
    assert result.returncode == 0
    assert "SKIP" in result.stdout


def test_impedance_cli_mode_passes():
    result = run("impedance_check.py", "--type", "microstrip",
                 "--target", "90", "--width", "0.25", "--spacing",
                 "0.15", "--height", "0.21", "--er", "4.3")
    assert result.returncode == 0
    assert "PASS CLI" in result.stdout
    assert "92.5" in result.stdout


def test_impedance_cli_mode_requires_er():
    result = run("impedance_check.py", "--type", "microstrip",
                 "--target", "90", "--width", "0.25", "--spacing",
                 "0.15", "--height", "0.21")
    assert result.returncode == 2
    assert "--er" in result.stderr


def test_impedance_json_output_parses():
    result = run("impedance_check.py", "--json",
                 str(EXAMPLES / "calc_spec.json"))
    assert result.returncode == 0
    data = json.loads(result.stdout)
    assert data["errors"] == 0
    assert data["results"][0]["zdiff_ohm"] == 92.5


# --- voltage_drop_check ------------------------------------------------

GOOD_NET = {"name": "+5V", "rail_v": 5.0, "current_a": 2.0,
            "length_mm": 50, "width_mm": 2.0,
            "return_same_as_feed": True}


def test_voltage_drop_good_example_passes():
    result = run("voltage_drop_check.py", str(EXAMPLES / "calc_spec.json"))
    assert result.returncode == 0
    assert "PASS +5V" in result.stdout


def test_voltage_drop_regression_fixture_fails():
    result = run("voltage_drop_check.py",
                 str(EXAMPLES / "regression_calc_voltage_drop.json"))
    assert result.returncode == 1
    assert "voltage-drop-too-high" in result.stdout
    assert "widen to" in result.stdout


def test_voltage_drop_missing_current_is_unknown(tmp_path):
    net = {k: v for k, v in GOOD_NET.items() if k != "current_a"}
    result = run_spec(tmp_path, "voltage_drop_check.py",
                      {"power_nets": [net]})
    assert result.returncode == 1
    assert "UNKNOWN — declare current_a" in result.stdout


def test_voltage_drop_bool_current_rejected(tmp_path):
    result = run_spec(tmp_path, "voltage_drop_check.py",
                      {"power_nets": [dict(GOOD_NET, current_a=True)]})
    assert result.returncode == 1
    assert "current_a must be a finite number" in result.stdout


def test_voltage_drop_defaults_are_stated(tmp_path):
    result = run_spec(tmp_path, "voltage_drop_check.py",
                      {"power_nets": [GOOD_NET]})
    assert result.returncode == 0
    assert "temp_c not declared, using default 20" in result.stdout
    assert "max_drop_pct not declared, using default 5" in result.stdout


def test_voltage_drop_absent_section_skips(tmp_path):
    result = run_spec(tmp_path, "voltage_drop_check.py", {})
    assert result.returncode == 0
    assert "SKIP" in result.stdout


# --- thermal_check -----------------------------------------------------

GOOD_THERMAL = {"ambient_c": 40, "parts": [
    {"ref": "U1", "power_w": 1.5, "theta_ja_c_per_w": 40,
     "tj_max_c": 125}]}


def test_thermal_good_example_passes():
    result = run("thermal_check.py", str(EXAMPLES / "calc_spec.json"))
    assert result.returncode == 0
    assert "PASS U1" in result.stdout
    assert "JEDEC" in result.stdout


def test_thermal_regression_fixture_fails():
    result = run("thermal_check.py",
                 str(EXAMPLES / "regression_calc_thermal.json"))
    assert result.returncode == 1
    assert "junction-too-hot" in result.stdout


def test_thermal_missing_theta_is_unknown(tmp_path):
    part = {"ref": "U1", "power_w": 1.5, "tj_max_c": 125}
    result = run_spec(tmp_path, "thermal_check.py",
                      {"thermal": {"ambient_c": 40, "parts": [part]}})
    assert result.returncode == 1
    assert "UNKNOWN — declare theta_ja_c_per_w" in result.stdout
    assert "never invented" in result.stdout


def test_thermal_missing_tj_max_is_unknown(tmp_path):
    part = {"ref": "U1", "power_w": 1.5, "theta_ja_c_per_w": 40}
    result = run_spec(tmp_path, "thermal_check.py",
                      {"thermal": {"ambient_c": 40, "parts": [part]}})
    assert result.returncode == 1
    assert "UNKNOWN — declare tj_max_c" in result.stdout


def test_thermal_bool_power_rejected(tmp_path):
    part = dict(GOOD_THERMAL["parts"][0], power_w=True)
    result = run_spec(tmp_path, "thermal_check.py",
                      {"thermal": {"ambient_c": 40, "parts": [part]}})
    assert result.returncode == 1
    assert "power_w must be a finite number" in result.stdout


def test_thermal_absent_section_skips(tmp_path):
    result = run_spec(tmp_path, "thermal_check.py", {})
    assert result.returncode == 0
    assert "SKIP" in result.stdout


# --- crystal_check -----------------------------------------------------

GOOD_CRYSTAL = {"ref": "Y1", "cl_pf": 12.5, "c1_pf": 18, "c2_pf": 18,
                "stray_pf": 3.5}


def test_crystal_good_example_passes():
    result = run("crystal_check.py", str(EXAMPLES / "calc_spec.json"))
    assert result.returncode == 0
    assert "PASS Y1" in result.stdout
    assert "PASS Y2" in result.stdout  # sizing mode


def test_crystal_regression_fixture_fails():
    result = run("crystal_check.py",
                 str(EXAMPLES / "regression_calc_crystal.json"))
    assert result.returncode == 1
    assert "load-cap-out-of-tolerance" in result.stdout


def test_crystal_missing_stray_is_unknown(tmp_path):
    crystal = {k: v for k, v in GOOD_CRYSTAL.items() if k != "stray_pf"}
    result = run_spec(tmp_path, "crystal_check.py",
                      {"crystals": [crystal]})
    assert result.returncode == 1
    assert "UNKNOWN — declare stray_pf" in result.stdout
    assert "2-7 pF" in result.stdout


def test_crystal_sizing_mode_prints_required_caps(tmp_path):
    result = run_spec(tmp_path, "crystal_check.py",
                      {"crystals": [{"ref": "Y1", "cl_pf": 18,
                                     "stray_pf": 4}]})
    assert result.returncode == 0
    assert "28.00 pF" in result.stdout


def test_crystal_stray_exceeds_cl_fails(tmp_path):
    result = run_spec(tmp_path, "crystal_check.py",
                      {"crystals": [{"ref": "Y1", "cl_pf": 8,
                                     "stray_pf": 9}]})
    assert result.returncode == 1
    assert "stray-exceeds-cl" in result.stdout


def test_crystal_bool_cap_rejected(tmp_path):
    result = run_spec(tmp_path, "crystal_check.py",
                      {"crystals": [dict(GOOD_CRYSTAL, c1_pf=True)]})
    assert result.returncode == 1
    assert "c1_pf must be a finite number" in result.stdout


def test_crystal_absent_section_skips(tmp_path):
    result = run_spec(tmp_path, "crystal_check.py", {})
    assert result.returncode == 0
    assert "SKIP" in result.stdout
