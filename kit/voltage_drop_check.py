#!/usr/bin/env python3
"""voltage_drop_check.py — DC voltage drop along a power trace (ESTIMATE).

Reads the "power_nets" section of a spec JSON file:

    {"power_nets": [
      {"name": "+5V", "rail_v": 5.0, "current_a": 2.0,
       "length_mm": 50, "width_mm": 2.0, "copper_oz": 1,
       "temp_c": 40, "max_drop_pct": 5, "return_same_as_feed": true}]}

  rail_v / current_a / length_mm / width_mm   required, never assumed
  copper_oz            default 1 (1 oz = 35 um)
  temp_c               copper temperature, default 20 (stated in the
                       output; declare the real operating temperature
                       for a hot board — resistance rises ~0.39%/C)
  max_drop_pct         allowed drop as % of rail_v (default 5, from
                       config.json calculators.voltage_drop_max_pct)
  return_same_as_feed  true when the return current flows back through
                       an identical trace (drop counts twice); false
                       (default, stated) when it returns through a
                       plane/pour whose drop you neglect

Model: R = rho * L / A * (1 + 0.00393 * (T - 20)), rho = 1.68e-8
ohm*m (copper at 20 C), A = width * copper thickness. Drop = I * R
(doubled with return_same_as_feed), power loss = I^2 * R_total.

This is an ESTIMATE for a straight uniform trace: vias, connectors,
neck-downs, plane spreading resistance and skin effect (DC only) are
not included. It catches the classic failure — a long thin trace
starving the load — it does not replace measuring the real board.
Trace WIDTH for a current (heating) is trace_width.py; this script is
about the voltage left at the far end. Both must pass.

If the spec has no "power_nets" section the check prints NOTE + SKIP
and exits 0. A present section with a missing/invalid required input
is an ERROR (exit 1) with UNKNOWN wording — never assumed.

Exit codes: 0 = pass / skipped (warnings allowed), 1 = fail (drop
over max_drop_pct, or a required input missing/invalid), 2 = setup
missing (file not found, invalid JSON syntax, bad config).

Standard library only. Works on Windows, macOS and Linux.
"""

import argparse
import hashlib
import json
import math
import sys
from datetime import datetime, timezone
from pathlib import Path

VERSION = "1.4.0"
SCRIPT = "voltage_drop_check"
CREDIT = "Made by PTS6845 — https://battingchart300.github.io"
SECTION = "power_nets"

def is_number(value):
    """True for a finite int/float. bool is NOT a number here (True == 1
    would silently become 1 A / 1 W), NaN/inf are rejected too."""
    return (isinstance(value, (int, float))
            and not isinstance(value, bool)
            and math.isfinite(value))


def _num(entry, field, label, findings, hint, required=True,
         default=None, default_note=None, allow_zero=False):
    """Read a numeric field, recording UNKNOWN/ERROR findings instead of
    assuming or crashing. Returns float or None."""
    if field not in entry or entry[field] is None:
        if required:
            findings.append({
                "severity": "error", "check": "unknown-input",
                "message": f"UNKNOWN — declare {field} for {label}: {hint}",
                "location": label})
            return None
        if default_note:
            findings.append({
                "severity": "note", "check": "default-used",
                "message": f"{label}: {field} not declared, using "
                           f"default {default} ({default_note})",
                "location": label})
        return default
    value = entry[field]
    if not is_number(value):
        findings.append({
            "severity": "error", "check": "bad-input",
            "message": f"{label}: {field} must be a finite number "
                       f"(not true/false, text, NaN or inf), got "
                       f"{value!r} — fix {field} in the spec",
            "location": label})
        return None
    value = float(value)
    if value < 0 or (value == 0 and not allow_zero):
        findings.append({
            "severity": "error", "check": "bad-input",
            "message": f"{label}: {field} must be "
                       f"{'zero or greater' if allow_zero else 'greater than zero'}, "
                       f"got {value} — fix {field} in the spec",
            "location": label})
        return None
    return value


class SetupError(Exception):
    pass


def load_defaults(config_arg, builtin):
    """Calculator defaults from config.json next to this script (or
    --config). A missing default config is fine (built-in defaults,
    stated in the output); a bad explicit config is a setup error."""
    defaults = dict(builtin)
    script_dir = Path(__file__).resolve().parent
    config_path = Path(config_arg) if config_arg else script_dir / "config.json"
    if not config_path.is_file():
        if config_arg:
            raise SetupError(f"config file not found: {config_path}")
        return defaults, None
    try:
        config = json.loads(config_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise SetupError(f"config is not valid JSON: {exc}")
    if not isinstance(config, dict):
        raise SetupError("config must be a JSON object")
    calc = config.get("calculators", {})
    if not isinstance(calc, dict):
        raise SetupError("config 'calculators' section must be an object")
    for key in defaults:
        if key in calc:
            if not is_number(calc[key]) or calc[key] <= 0:
                raise SetupError(
                    f"config calculators.{key} must be a finite number "
                    f"greater than zero, got {calc[key]!r}")
            defaults[key] = float(calc[key])
    return defaults, config_path


def sha256_of(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def print_audit(started, input_desc, config_path, method, rows,
                errors, warnings, exit_override=None):
    # Audit log goes to STDERR, never stdout: with --json, stdout must
    # be parseable JSON only (kit convention since v1.2.3).
    print("--- AUDIT LOG ---", file=sys.stderr)
    print(f"script: {SCRIPT} v{VERSION}", file=sys.stderr)
    print(f"started: {started} UTC", file=sys.stderr)
    print(f"input: {input_desc}", file=sys.stderr)
    print(f"config: {config_path if config_path else 'none (built-in defaults)'}",
          file=sys.stderr)
    print(f"method: {method}", file=sys.stderr)
    for row in rows:
        print(f"  - {row}", file=sys.stderr)
    print(f"findings: {errors} error(s), {warnings} warning(s)",
          file=sys.stderr)
    if exit_override is not None:
        print(f"result: SETUP ERROR (exit {exit_override})",
              file=sys.stderr)
    else:
        print(f"result: {'FAIL' if errors else 'PASS'} "
              f"(exit {1 if errors else 0})", file=sys.stderr)
    print(CREDIT, file=sys.stderr)


def run_spec(args, defaults, config_path, started, check_fn, report_fn,
             method, skip_hint):
    """Shared spec-file flow: setup errors exit 2, absent section is
    NOTE + SKIP exit 0, present-but-bad section exits 1."""
    spec_path = Path(args.spec)
    try:
        if not spec_path.is_file():
            raise SetupError(f"spec file not found: {spec_path}")
        try:
            spec = json.loads(spec_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            raise SetupError(f"spec is not valid JSON: {exc}")
    except SetupError as exc:
        print(f"SETUP ERROR: {exc}", file=sys.stderr)
        print_audit(started, f"{spec_path} (not read)", config_path,
                    method, ["setup failed"], 1, 0, exit_override=2)
        return 2
    input_desc = f"{spec_path} (sha256 {sha256_of(spec_path)[:16]}...)"
    if not isinstance(spec, dict):
        findings = [{"severity": "error", "check": "spec-not-an-object",
                     "message": "spec must be a JSON object; declare a "
                                f'"{SECTION}" section in it',
                     "location": ""}]
        errors, warnings = report_fn([], findings, args.json)
        print_audit(started, input_desc, config_path, method,
                    ["spec not an object"], errors, warnings)
        return 1
    if SECTION not in spec:
        note = (f'NOTE: no "{SECTION}" section in {spec_path} — '
                f"not checked. {skip_hint} SKIP")
        findings = [{"severity": "note", "check": "section-absent",
                     "message": note, "location": SECTION}]
        if args.json:
            report_fn([], findings, True, skipped=True)
        else:
            print(note)
        print_audit(started, input_desc, config_path, method,
                    [f"SKIP: no {SECTION} section"], 0, 0)
        return 0
    results, findings = check_fn(spec[SECTION], defaults)
    errors, warnings = report_fn(results, findings, args.json)
    print_audit(started, input_desc, config_path, method,
                [f"{r.get('name') or r.get('ref') or '(unnamed)'}: "
                 f"{r['verdict']}" for r in results],
                errors, warnings)
    return 1 if errors else 0


RHO_OHM_M = 1.68e-8       # copper resistivity at 20 C
ALPHA_PER_C = 0.00393      # copper temperature coefficient
OZ_UM = 35.0               # 1 oz copper = 35 um


def check_nets(nets, defaults):
    """Check the power_nets list. Returns (results, findings)."""
    results, findings = [], []
    if not isinstance(nets, list):
        findings.append({
            "severity": "error", "check": "section-not-a-list",
            "message": f'"{SECTION}" must be a list of power-net '
                       f"objects, got {type(nets).__name__} — fix the "
                       "section in the spec (see kit/README.md)",
            "location": SECTION})
        return results, findings
    if not nets:
        findings.append({
            "severity": "error", "check": "section-empty",
            "message": f'"{SECTION}" is present but empty — nothing '
                       "to check; declare at least one power net or "
                       "remove the section",
            "location": SECTION})
        return results, findings

    for index, entry in enumerate(nets):
        if not isinstance(entry, dict):
            findings.append({
                "severity": "error", "check": "entry-not-an-object",
                "message": f"{SECTION}[{index}] must be an object with "
                           "name/rail_v/current_a/length_mm/width_mm, "
                           f"got {entry!r}",
                "location": f"{SECTION}[{index}]"})
            continue
        name = entry.get("name")
        label = (f"net '{name}'" if isinstance(name, str) and name.strip()
                 else f"{SECTION}[{index}]")
        before = len([f for f in findings if f["severity"] == "error"])

        rail_v = _num(entry, "rail_v", label, findings,
                      "the rail voltage at the source, in volts")
        current = _num(entry, "current_a", label, findings,
                       "the steady-state load current, in amps")
        length = _num(entry, "length_mm", label, findings,
                      "the routed trace length source-to-load, in mm")
        width = _num(entry, "width_mm", label, findings,
                     "the trace (or pour neck) width, in mm")
        copper_oz = _num(entry, "copper_oz", label, findings, "",
                         required=False,
                         default=defaults["default_copper_oz"],
                         default_note="1 oz = 35 um")
        temp_c = _num(entry, "temp_c", label, findings, "",
                      required=False, allow_zero=True,
                      default=defaults["voltage_drop_temp_c"],
                      default_note="room temperature; declare the real "
                                   "copper temperature for a hot board")
        if temp_c is not None and not (-50 <= temp_c <= 250):
            findings.append({
                "severity": "error", "check": "bad-input",
                "message": f"{label}: temp_c {temp_c} is outside the "
                           "plausible range -50..250 C — declare the "
                           "real copper temperature",
                "location": label})
            temp_c = None
        max_drop = _num(entry, "max_drop_pct", label, findings, "",
                        required=False,
                        default=defaults["voltage_drop_max_pct"],
                        default_note="config/built-in calculators."
                                     "voltage_drop_max_pct")
        if max_drop is not None and max_drop >= 100:
            findings.append({
                "severity": "error", "check": "bad-input",
                "message": f"{label}: max_drop_pct must be below 100, "
                           f"got {max_drop}",
                "location": label})
            max_drop = None
        return_same = entry.get("return_same_as_feed", False)
        if not isinstance(return_same, bool):
            findings.append({
                "severity": "error", "check": "bad-input",
                "message": f"{label}: return_same_as_feed must be true "
                           f"or false, got {return_same!r} — true when "
                           "the return current uses an identical trace "
                           "(drop counts twice), false for a plane "
                           "return",
                "location": label})
            return_same = None
        elif "return_same_as_feed" not in entry:
            findings.append({
                "severity": "note", "check": "default-used",
                "message": f"{label}: return_same_as_feed not declared, "
                           "assuming false (return through a plane/pour, "
                           "its drop neglected) — declare true if the "
                           "return is an identical trace",
                "location": label})

        if len([f for f in findings if f["severity"] == "error"]) > before:
            results.append({"name": name if isinstance(name, str) else None,
                            "verdict": "ERROR"})
            continue

        area_m2 = (width / 1000.0) * (copper_oz * OZ_UM * 1e-6)
        resistance = (RHO_OHM_M * (length / 1000.0) / area_m2
                      * (1.0 + ALPHA_PER_C * (temp_c - 20.0)))
        total_r = resistance * (2.0 if return_same else 1.0)
        drop_v = current * total_r
        drop_pct = drop_v / rail_v * 100.0
        power_w = current * current * total_r
        # Width that would just meet max_drop (drop is ~1/width).
        width_needed = width * drop_pct / max_drop if drop_pct > 0 else width
        result = {
            "name": name, "rail_v": rail_v, "current_a": current,
            "length_mm": length, "width_mm": width,
            "copper_oz": copper_oz, "temp_c": temp_c,
            "max_drop_pct": max_drop,
            "return_same_as_feed": return_same,
            "resistance_ohm": round(total_r, 5),
            "drop_v": round(drop_v, 4), "drop_pct": round(drop_pct, 2),
            "voltage_at_load_v": round(rail_v - drop_v, 4),
            "power_loss_w": round(power_w, 4),
            "width_needed_mm": round(width_needed, 3),
        }
        if drop_pct > max_drop:
            result["verdict"] = "FAIL"
            findings.append({
                "severity": "error", "check": "voltage-drop-too-high",
                "message": f"{label}: ESTIMATE drop {drop_v:.3f} V "
                           f"({drop_pct:.2f}% of {rail_v:g} V) exceeds "
                           f"max {max_drop:g}% — widen to "
                           f"~{width_needed:.2f} mm, shorten the run, "
                           "use heavier copper or a pour/plane, or move "
                           "the regulator closer to the load",
                "location": label})
        elif drop_pct > max_drop / 2.0:
            result["verdict"] = "WARN"
            findings.append({
                "severity": "warning", "check": "voltage-drop-near-limit",
                "message": f"{label}: ESTIMATE drop {drop_v:.3f} V "
                           f"({drop_pct:.2f}% of {rail_v:g} V) is past "
                           f"half the {max_drop:g}% budget — vias and "
                           "connectors (not modelled) eat the rest; "
                           f"~{width_needed:.2f} mm would just meet the "
                           "budget, go wider for margin",
                "location": label})
        else:
            result["verdict"] = "PASS"
        results.append(result)
    return results, findings


def report(results, findings, as_json, skipped=False):
    errors = sum(1 for f in findings if f["severity"] == "error")
    warnings = sum(1 for f in findings if f["severity"] == "warning")
    if as_json:
        print(json.dumps({
            "script": SCRIPT, "version": VERSION, "section": SECTION,
            "skipped": skipped, "estimate": True,
            "results": results, "findings": findings,
            "errors": errors, "warnings": warnings,
        }, indent=2))
        return errors, warnings
    print("ESTIMATE (DC, straight uniform trace): vias, connectors and "
          "neck-downs not included. Width-for-heating is "
          "trace_width.py — both checks must pass.")
    for r in results:
        if r.get("drop_v") is not None:
            print(f"{r['verdict']:4} {r.get('name') or '(unnamed)'}: "
                  f"drop ~{r['drop_v']:.3f} V ({r['drop_pct']:.2f}% of "
                  f"{r['rail_v']:g} V, max {r['max_drop_pct']:g}%), "
                  f"{r['voltage_at_load_v']:.3f} V at load, "
                  f"R ~{r['resistance_ohm']:.4f} ohm, loss "
                  f"~{r['power_loss_w']:.3f} W "
                  f"({r['current_a']:g} A, {r['length_mm']:g} mm x "
                  f"{r['width_mm']:g} mm, {r['copper_oz']:g} oz, "
                  f"{r['temp_c']:g} C"
                  f"{', return trace included' if r['return_same_as_feed'] else ''})")
    for f in findings:
        print(f"{f['severity'].upper():7} {f['check']}: {f['message']}")
    print()
    print(f"Result: {errors} error(s), {warnings} warning(s).")
    return errors, warnings


def main(argv=None):
    ap = argparse.ArgumentParser(
        description="DC voltage-drop estimate for power traces from a "
                    "spec JSON 'power_nets' section.")
    ap.add_argument("spec", help="path to the spec JSON file")
    ap.add_argument("--config", default=None,
                    help="path to config.json (default: config.json "
                         "next to this script)")
    ap.add_argument("--json", action="store_true",
                    help="print results as JSON")
    args = ap.parse_args(argv)
    started = datetime.now(timezone.utc).isoformat()
    method = "R = rho*L/A*(1+0.00393*(T-20)), rho=1.68e-8 (ESTIMATE)"
    try:
        defaults, config_path = load_defaults(args.config, {
            "default_copper_oz": 1.0, "voltage_drop_temp_c": 20.0,
            "voltage_drop_max_pct": 5.0})
    except SetupError as exc:
        print(f"SETUP ERROR: {exc}", file=sys.stderr)
        print_audit(started, args.spec, args.config, method,
                    ["setup failed"], 1, 0, exit_override=2)
        return 2
    return run_spec(args, defaults, config_path, started, check_nets,
                    report, method,
                    "Declare power_nets (name, rail_v, current_a, "
                    "length_mm, width_mm) to enable this check.")


if __name__ == "__main__":
    sys.exit(main())
