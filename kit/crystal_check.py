#!/usr/bin/env python3
"""crystal_check.py — crystal load-capacitance check / sizing (ESTIMATE).

Reads the "crystals" section of a spec JSON file:

    {"crystals": [
      {"ref": "Y1", "cl_pf": 12.5, "c1_pf": 18, "c2_pf": 18,
       "stray_pf": 3.5, "tolerance_pct": 10},
      {"ref": "Y2", "cl_pf": 18, "stray_pf": 4}]}

  cl_pf          the crystal's specified load capacitance from its
                 datasheet, REQUIRED
  stray_pf       stray capacitance of pads/traces/MCU pins — REQUIRED,
                 estimated by the DESIGNER (typical total stray is
                 roughly 2-7 pF, but this script never assumes it:
                 a silently assumed stray is how a board ends up
                 off-frequency or not starting)
  c1_pf / c2_pf  the two load capacitors you fitted. Both declared:
                 check mode. Neither declared: sizing mode, the
                 script prints the required equal caps
                 C = 2 * (CL - stray). Only one declared: ERROR.
  tolerance_pct  allowed deviation of effective CL from cl_pf
                 (default 10, from config calculators.
                 crystal_tolerance_pct)

Model: CL_eff = C1*C2/(C1+C2) + stray. FAIL when CL_eff is off cl_pf
by more than tolerance_pct, WARN past half the tolerance. Sizing
mode FAILs when stray >= CL (no positive capacitor can fix that —
pick a crystal with higher CL or cut the stray).

ESTIMATE limits: stray is the dominant unknown, capacitor tolerance
and the MCU's internal pin capacitance move the result, and this
script says nothing about drive level, ESR / negative resistance or
startup margin — check those against the MCU + crystal datasheets
(AN2867-style calculation) for anything that must start reliably.

If the spec has no "crystals" section the check prints NOTE + SKIP
and exits 0. A present section missing cl_pf or stray_pf is an ERROR
(exit 1) with UNKNOWN wording — never assumed.

Exit codes: 0 = pass / skipped (warnings allowed), 1 = fail (CL_eff
out of tolerance, stray >= CL, or a required input missing/invalid),
2 = setup missing (file not found, invalid JSON syntax, bad config).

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
SCRIPT = "crystal_check"
CREDIT = "Made by PTS6845 — https://battingchart300.github.io"
SECTION = "crystals"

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


def check_crystals(crystals, defaults):
    """Check the crystals list. Returns (results, findings)."""
    results, findings = [], []
    if not isinstance(crystals, list):
        findings.append({
            "severity": "error", "check": "section-not-a-list",
            "message": f'"{SECTION}" must be a list of crystal '
                       f"objects, got {type(crystals).__name__} — fix "
                       "the section in the spec (see kit/README.md)",
            "location": SECTION})
        return results, findings
    if not crystals:
        findings.append({
            "severity": "error", "check": "section-empty",
            "message": f'"{SECTION}" is present but empty — nothing '
                       "to check; declare at least one crystal or "
                       "remove the section",
            "location": SECTION})
        return results, findings

    for index, entry in enumerate(crystals):
        if not isinstance(entry, dict):
            findings.append({
                "severity": "error", "check": "entry-not-an-object",
                "message": f"{SECTION}[{index}] must be an object with "
                           f"ref/cl_pf/stray_pf (and c1_pf/c2_pf), got "
                           f"{entry!r}",
                "location": f"{SECTION}[{index}]"})
            continue
        ref = entry.get("ref")
        label = (f"crystal '{ref}'" if isinstance(ref, str) and ref.strip()
                 else f"{SECTION}[{index}]")
        before = len([f for f in findings if f["severity"] == "error"])

        cl = _num(entry, "cl_pf", label, findings,
                  "the crystal's specified load capacitance from its "
                  "datasheet, in pF")
        stray = _num(entry, "stray_pf", label, findings,
                     "your estimate of pad/trace/pin stray capacitance "
                     "in pF (typical total stray is roughly 2-7 pF, "
                     "but it must be estimated by the designer — this "
                     "script never assumes it)", allow_zero=True)
        tolerance = _num(entry, "tolerance_pct", label, findings, "",
                         required=False,
                         default=defaults["crystal_tolerance_pct"],
                         default_note="config/built-in calculators."
                                      "crystal_tolerance_pct")
        if tolerance is not None and tolerance >= 100:
            findings.append({
                "severity": "error", "check": "bad-input",
                "message": f"{label}: tolerance_pct must be below 100, "
                           f"got {tolerance}",
                "location": label})
            tolerance = None
        has_c1 = "c1_pf" in entry and entry["c1_pf"] is not None
        has_c2 = "c2_pf" in entry and entry["c2_pf"] is not None
        c1 = c2 = None
        if has_c1 and has_c2:
            c1 = _num(entry, "c1_pf", label, findings,
                      "fitted load capacitor C1, in pF")
            c2 = _num(entry, "c2_pf", label, findings,
                      "fitted load capacitor C2, in pF")
        elif has_c1 != has_c2:
            missing = "c2_pf" if has_c1 else "c1_pf"
            findings.append({
                "severity": "error", "check": "unknown-input",
                "message": f"UNKNOWN — declare {missing} for {label}: "
                           "declare both c1_pf and c2_pf to check the "
                           "fitted caps, or neither to get the required "
                           "equal-cap value",
                "location": label})

        if len([f for f in findings if f["severity"] == "error"]) > before:
            results.append({"ref": ref if isinstance(ref, str) else None,
                            "verdict": "ERROR"})
            continue

        required_equal = 2.0 * (cl - stray)
        if not has_c1:
            # Sizing mode: print the required equal caps.
            result = {"ref": ref, "mode": "sizing", "cl_pf": cl,
                      "stray_pf": stray, "tolerance_pct": tolerance,
                      "required_equal_cap_pf": round(required_equal, 2)}
            if stray >= cl:
                result["verdict"] = "FAIL"
                findings.append({
                    "severity": "error", "check": "stray-exceeds-cl",
                    "message": f"{label}: stray {stray:g} pF >= CL "
                               f"{cl:g} pF — no positive load capacitor "
                               "can hit this CL; pick a crystal with a "
                               "higher specified CL or cut the stray "
                               "(shorter traces, smaller pads, no ground "
                               "pour under the crystal if the datasheet "
                               "says so)",
                    "location": label})
            else:
                result["verdict"] = "PASS"
                findings.append({
                    "severity": "note", "check": "required-caps",
                    "message": f"{label}: required equal load caps "
                               f"C1 = C2 = 2*(CL - stray) = "
                               f"{required_equal:.2f} pF — pick the "
                               "nearest standard value, then declare "
                               "c1_pf/c2_pf and re-run to check the "
                               "fitted values",
                    "location": label})
                if required_equal < 2.0:
                    findings.append({
                        "severity": "warning",
                        "check": "caps-dominated-by-stray",
                        "message": f"{label}: required caps are only "
                                   f"{required_equal:.2f} pF, comparable "
                                   "to the stray estimate itself — the "
                                   "result is dominated by the stray "
                                   "guess; consider a higher-CL crystal",
                        "location": label})
                    result["verdict"] = "WARN"
            results.append(result)
            continue

        cl_eff = c1 * c2 / (c1 + c2) + stray
        deviation_pct = (cl_eff - cl) / cl * 100.0
        result = {"ref": ref, "mode": "check", "cl_pf": cl,
                  "c1_pf": c1, "c2_pf": c2, "stray_pf": stray,
                  "tolerance_pct": tolerance,
                  "cl_eff_pf": round(cl_eff, 2),
                  "deviation_pct": round(deviation_pct, 1),
                  "required_equal_cap_pf": (round(required_equal, 2)
                                            if required_equal > 0
                                            else None)}
        if abs(deviation_pct) > tolerance:
            result["verdict"] = "FAIL"
            fix = (f"equal caps of ~{required_equal:.2f} pF would hit "
                   "the target" if required_equal > 0 else
                   "stray alone already exceeds CL — pick a higher-CL "
                   "crystal or cut the stray")
            findings.append({
                "severity": "error", "check": "load-cap-out-of-tolerance",
                "message": f"{label}: ESTIMATE CL_eff {cl_eff:.2f} pF "
                           f"vs specified CL {cl:g} pF "
                           f"({deviation_pct:+.1f}%, tolerance "
                           f"+/-{tolerance:g}%) — {fix}; off-CL pulls "
                           "the frequency and can hurt startup",
                "location": label})
        elif abs(deviation_pct) > tolerance / 2.0:
            result["verdict"] = "WARN"
            findings.append({
                "severity": "warning", "check": "load-cap-near-limit",
                "message": f"{label}: ESTIMATE CL_eff {cl_eff:.2f} pF "
                           f"vs specified CL {cl:g} pF "
                           f"({deviation_pct:+.1f}%) — inside tolerance "
                           f"+/-{tolerance:g}% but past half of it, and "
                           "the stray estimate dominates the error; "
                           + (f"equal caps ~{required_equal:.2f} pF "
                              "would centre it"
                              if required_equal > 0 else
                              "stray alone exceeds CL"),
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
    print("ESTIMATE (CL_eff = C1*C2/(C1+C2) + stray): stray dominates "
          "the error; drive level / ESR / startup margin are NOT "
          "checked — see the MCU + crystal datasheets.")
    for r in results:
        if r.get("mode") == "check":
            print(f"{r['verdict']:4} {r.get('ref') or '(unnamed)'}: "
                  f"CL_eff ~{r['cl_eff_pf']:.2f} pF vs CL {r['cl_pf']:g} "
                  f"pF +/-{r['tolerance_pct']:g}% "
                  f"({r['deviation_pct']:+.1f}%), C1 {r['c1_pf']:g} pF, "
                  f"C2 {r['c2_pf']:g} pF, stray {r['stray_pf']:g} pF")
        elif r.get("mode") == "sizing":
            print(f"{r['verdict']:4} {r.get('ref') or '(unnamed)'}: "
                  f"sizing for CL {r['cl_pf']:g} pF, stray "
                  f"{r['stray_pf']:g} pF -> required equal caps "
                  f"~{r['required_equal_cap_pf']:.2f} pF each")
    for f in findings:
        print(f"{f['severity'].upper():7} {f['check']}: {f['message']}")
    print()
    print(f"Result: {errors} error(s), {warnings} warning(s).")
    return errors, warnings


def main(argv=None):
    ap = argparse.ArgumentParser(
        description="Crystal load-capacitance check/sizing from a "
                    "spec JSON 'crystals' section.")
    ap.add_argument("spec", help="path to the spec JSON file")
    ap.add_argument("--config", default=None,
                    help="path to config.json (default: config.json "
                         "next to this script)")
    ap.add_argument("--json", action="store_true",
                    help="print results as JSON")
    args = ap.parse_args(argv)
    started = datetime.now(timezone.utc).isoformat()
    method = "CL_eff = C1*C2/(C1+C2) + stray (ESTIMATE)"
    try:
        defaults, config_path = load_defaults(args.config, {
            "crystal_tolerance_pct": 10.0})
    except SetupError as exc:
        print(f"SETUP ERROR: {exc}", file=sys.stderr)
        print_audit(started, args.spec, args.config, method,
                    ["setup failed"], 1, 0, exit_override=2)
        return 2
    return run_spec(args, defaults, config_path, started,
                    check_crystals, report, method,
                    "Declare crystals [{ref, cl_pf, stray_pf, "
                    "c1_pf, c2_pf}] to enable this check.")


if __name__ == "__main__":
    sys.exit(main())
