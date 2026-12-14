#!/usr/bin/env python3
"""thermal_check.py — junction-temperature ESTIMATE from theta-JA.

Reads the "thermal" section of a spec JSON file:

    {"thermal": {"ambient_c": 40, "parts": [
      {"ref": "U1", "power_w": 1.5, "theta_ja_c_per_w": 40,
       "tj_max_c": 125, "margin_c": 10}]}}

  ambient_c          air temperature inside the enclosure, REQUIRED
  power_w            worst-case dissipation of the part, REQUIRED
  theta_ja_c_per_w   junction-to-ambient thermal resistance from the
                     DATASHEET for your package/board — REQUIRED,
                     never invented by this script
  tj_max_c           maximum junction temperature from the DATASHEET
                     — REQUIRED, never invented
  margin_c           warning margin below tj_max_c (default 10, from
                     config.json calculators.thermal_margin_c)

Model: TJ = TA + P * theta_JA. FAIL at TJ >= tj_max_c, WARN when TJ
is within margin_c of tj_max_c.

JEDEC-board caveat: datasheet theta_JA is measured on a standard
JEDEC test board (defined copper area, still air, no enclosure). Your
board is not that board: less copper / a closed box makes TJ higher,
a big ground pour / airflow makes it lower. Treat the result as a
sanity estimate with wide error bars, keep the margin, and measure
the real board (thermocouple / IR) before trusting it. theta_JC with
a heatsink calculation is a different model — not this script.

If the spec has no "thermal" section the check prints NOTE + SKIP
and exits 0. A present section missing theta_ja / tj_max / ambient /
power is an ERROR (exit 1) with UNKNOWN wording: declare it from the
datasheet, it is never invented.

Exit codes: 0 = pass / skipped (warnings allowed), 1 = fail (TJ at or
over tj_max_c, or a required input missing/invalid), 2 = setup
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
SCRIPT = "thermal_check"
CREDIT = "Made by PTS6845 — https://battingchart300.github.io"
SECTION = "thermal"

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


def check_thermal(section, defaults):
    """Check the thermal section. Returns (results, findings)."""
    results, findings = [], []
    if not isinstance(section, dict):
        findings.append({
            "severity": "error", "check": "section-not-an-object",
            "message": f'"{SECTION}" must be an object '
                       '{"ambient_c": ..., "parts": [...]}, got '
                       f"{type(section).__name__} — fix the section "
                       "in the spec (see kit/README.md)",
            "location": SECTION})
        return results, findings
    ambient = _num(section, "ambient_c", "thermal section", findings,
                   "the air temperature inside the enclosure at worst "
                   "case, in C (not room temperature if the box is "
                   "closed)", allow_zero=True)
    if ambient is not None and not (-50 <= ambient <= 150):
        findings.append({
            "severity": "error", "check": "bad-input",
            "message": f"thermal section: ambient_c {ambient} is "
                       "outside the plausible range -50..150 C",
            "location": SECTION})
        ambient = None
    parts = section.get("parts")
    if not isinstance(parts, list) or not parts:
        findings.append({
            "severity": "error", "check": "unknown-input",
            "message": "UNKNOWN — declare thermal.parts: a non-empty "
                       "list of {ref, power_w, theta_ja_c_per_w, "
                       "tj_max_c} entries, or remove the thermal "
                       "section",
            "location": SECTION})
        return results, findings

    for index, entry in enumerate(parts):
        if not isinstance(entry, dict):
            findings.append({
                "severity": "error", "check": "entry-not-an-object",
                "message": f"thermal.parts[{index}] must be an object "
                           "with ref/power_w/theta_ja_c_per_w/"
                           f"tj_max_c, got {entry!r}",
                "location": f"thermal.parts[{index}]"})
            continue
        ref = entry.get("ref")
        label = (f"part '{ref}'" if isinstance(ref, str) and ref.strip()
                 else f"thermal.parts[{index}]")
        before = len([f for f in findings if f["severity"] == "error"])

        power = _num(entry, "power_w", label, findings,
                     "worst-case dissipation in watts, e.g. for an LDO "
                     "(Vin - Vout) * Iout; from your power budget, "
                     "never guessed", allow_zero=True)
        theta = _num(entry, "theta_ja_c_per_w", label, findings,
                     "junction-to-ambient thermal resistance from the "
                     "datasheet for this package (declare from "
                     "datasheet, never invented)")
        tj_max = _num(entry, "tj_max_c", label, findings,
                      "maximum junction temperature from the datasheet "
                      "absolute-maximum / operating table (declare "
                      "from datasheet, never invented)")
        margin = _num(entry, "margin_c", label, findings, "",
                      required=False, allow_zero=True,
                      default=defaults["thermal_margin_c"],
                      default_note="config/built-in calculators.thermal_margin_c")

        if ambient is None or \
                len([f for f in findings if f["severity"] == "error"]) > before:
            results.append({"ref": ref if isinstance(ref, str) else None,
                            "verdict": "ERROR"})
            continue

        tj = ambient + power * theta
        headroom = tj_max - tj
        max_power = (tj_max - margin - ambient) / theta
        result = {
            "ref": ref, "ambient_c": ambient, "power_w": power,
            "theta_ja_c_per_w": theta, "tj_max_c": tj_max,
            "margin_c": margin, "tj_c": round(tj, 1),
            "headroom_c": round(headroom, 1),
            "max_power_w_with_margin": round(max_power, 3),
        }
        if tj >= tj_max:
            result["verdict"] = "FAIL"
            findings.append({
                "severity": "error", "check": "junction-too-hot",
                "message": f"{label}: ESTIMATE TJ {tj:.1f} C >= tj_max "
                           f"{tj_max:g} C (ambient {ambient:g} C + "
                           f"{power:g} W x {theta:g} C/W) — cut the "
                           f"dissipation to <= {max_power:.2f} W for a "
                           f"{margin:g} C margin, add copper pour / "
                           "thermal vias / heatsink / airflow, or pick "
                           "a cooler part (e.g. buck instead of LDO)",
                "location": label})
        elif headroom <= margin:
            result["verdict"] = "WARN"
            findings.append({
                "severity": "warning", "check": "junction-near-limit",
                "message": f"{label}: ESTIMATE TJ {tj:.1f} C is within "
                           f"the {margin:g} C margin of tj_max "
                           f"{tj_max:g} C (headroom {headroom:.1f} C) — "
                           "theta_JA is a JEDEC-board number, your "
                           "board/box can be worse; add copper/heatsink "
                           f"or cut power (<= {max_power:.2f} W keeps "
                           "the margin)",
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
    print("ESTIMATE (TJ = TA + P * theta_JA). JEDEC-board caveat: "
          "datasheet theta_JA assumes a standard test board in still "
          "air — your copper area and enclosure change the real TJ. "
          "Keep the margin and measure the real board.")
    for r in results:
        if r.get("tj_c") is not None:
            print(f"{r['verdict']:4} {r.get('ref') or '(unnamed)'}: "
                  f"TJ ~{r['tj_c']:.1f} C (max {r['tj_max_c']:g} C, "
                  f"headroom {r['headroom_c']:.1f} C) = ambient "
                  f"{r['ambient_c']:g} C + {r['power_w']:g} W x "
                  f"{r['theta_ja_c_per_w']:g} C/W")
    for f in findings:
        print(f"{f['severity'].upper():7} {f['check']}: {f['message']}")
    print()
    print(f"Result: {errors} error(s), {warnings} warning(s).")
    return errors, warnings


def main(argv=None):
    ap = argparse.ArgumentParser(
        description="Junction-temperature estimate (theta-JA) from a "
                    "spec JSON 'thermal' section.")
    ap.add_argument("spec", help="path to the spec JSON file")
    ap.add_argument("--config", default=None,
                    help="path to config.json (default: config.json "
                         "next to this script)")
    ap.add_argument("--json", action="store_true",
                    help="print results as JSON")
    args = ap.parse_args(argv)
    started = datetime.now(timezone.utc).isoformat()
    method = "TJ = TA + P*theta_JA, JEDEC-board caveat (ESTIMATE)"
    try:
        defaults, config_path = load_defaults(args.config, {
            "thermal_margin_c": 10.0})
    except SetupError as exc:
        print(f"SETUP ERROR: {exc}", file=sys.stderr)
        print_audit(started, args.spec, args.config, method,
                    ["setup failed"], 1, 0, exit_override=2)
        return 2
    return run_spec(args, defaults, config_path, started, check_thermal,
                    report, method,
                    "Declare thermal {ambient_c, parts:[{ref, power_w, "
                    "theta_ja_c_per_w, tj_max_c}]} to enable this check.")


if __name__ == "__main__":
    sys.exit(main())
