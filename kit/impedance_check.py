#!/usr/bin/env python3
"""impedance_check.py — differential-pair impedance ESTIMATE (IPC-2141).

Reads the "diff_pairs" section of a spec JSON file:

    {"diff_pairs": [
      {"name": "USB_DP_DM", "type": "microstrip", "target_ohm": 90,
       "tolerance_pct": 10, "width_mm": 0.25, "spacing_mm": 0.15,
       "height_mm": 0.21, "copper_oz": 1, "er": 4.3},
      {"name": "PCIE", "type": "stripline", "target_ohm": 85,
       "width_mm": 0.13, "spacing_mm": 0.15, "height_mm": 0.40,
       "thickness_um": 35, "er": 4.3}]}

  type        "microstrip" (outer layer over a plane) or "stripline"
              (inner layer between two planes)
  height_mm   microstrip: dielectric height from trace to the plane;
              stripline: plane-to-plane distance b
  spacing_mm  edge-to-edge spacing between the two traces
  copper_oz   copper weight (default 1 oz = 35 um), or thickness_um
              to give the copper thickness directly (wins if both given)
  er          dielectric constant of YOUR stackup material — REQUIRED.
              It is never defaulted: FR-4 is roughly 4.2-4.7 depending
              on resin/glass and frequency, and a silently assumed 4.3
              makes the whole estimate fiction. Declare the value from
              your fab's stackup document.
  tolerance_pct  allowed deviation from target (default 10, from
              config.json calculators.impedance_tolerance_pct)

Formulas (IPC-2141 closed forms, t = copper thickness):
    microstrip  Z0 = 87/sqrt(er+1.41) * ln(5.98h / (0.8w + t))
                Zdiff = 2*Z0 * (1 - 0.48*exp(-0.96*s/h))
    stripline   Z0 = 60/sqrt(er) * ln(1.9b / (0.8w + t))
                Zdiff = 2*Z0 * (1 - 0.347*exp(-2.9*s/b))

This is an ESTIMATE, not a field solver: no solder mask, no etch
trapezoid, no glass weave, no frequency dispersion. Expect roughly
+/-5-10% against a 2D solver or the fab's impedance coupon. Use it to
catch gross errors (wrong width, wrong layer, wrong stackup height)
before ordering; for controlled impedance, give the fab the target
and let them adjust geometry to their real stackup.

CLI calculator mode (no spec file; --er is required here too):

    python impedance_check.py --type microstrip --target 90 \\
        --width 0.25 --spacing 0.15 --height 0.21 --er 4.3

If the spec has no "diff_pairs" section the check prints NOTE + SKIP
and exits 0 (nothing declared, nothing checked — say so, never a
silent pass). A section that is present but missing a required input
is an ERROR (exit 1) with UNKNOWN wording: the value must be declared,
never assumed.

Exit codes: 0 = pass / skipped (warnings allowed), 1 = fail (out of
tolerance, or a required input missing/invalid), 2 = setup missing
(file not found, invalid JSON syntax, bad config, bad CLI flags).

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
SCRIPT = "impedance_check"
CREDIT = "Made by PTS6845 — https://battingchart300.github.io"
SECTION = "diff_pairs"
OZ_UM = 35.0  # 1 oz copper = 35 um


def is_number(value):
    """True for a finite int/float. bool is NOT a number here (True == 1
    would silently become a 1 mm width), NaN/inf are rejected too."""
    return (isinstance(value, (int, float))
            and not isinstance(value, bool)
            and math.isfinite(value))


def z_diff(pair_type, width_mm, spacing_mm, height_mm, thickness_mm, er):
    """IPC-2141 differential impedance. Returns (z0, zdiff) or None when
    the geometry is outside the formula (log argument <= 1)."""
    if pair_type == "microstrip":
        arg = 5.98 * height_mm / (0.8 * width_mm + thickness_mm)
        if arg <= 1:
            return None
        z0 = 87.0 / math.sqrt(er + 1.41) * math.log(arg)
        coupling = 1.0 - 0.48 * math.exp(-0.96 * spacing_mm / height_mm)
    else:  # stripline
        arg = 1.9 * height_mm / (0.8 * width_mm + thickness_mm)
        if arg <= 1:
            return None
        z0 = 60.0 / math.sqrt(er) * math.log(arg)
        coupling = 1.0 - 0.347 * math.exp(-2.9 * spacing_mm / height_mm)
    return z0, 2.0 * z0 * coupling


def suggested_width(pair_type, target, spacing_mm, height_mm,
                    thickness_mm, er):
    """Width that hits the target at the same spacing (bisection;
    Zdiff falls monotonically as width grows). None if unreachable."""
    # Widest width the closed form still describes (log argument > 1).
    if pair_type == "microstrip":
        w_max = (5.98 * height_mm - thickness_mm) / 0.8
    else:
        w_max = (1.9 * height_mm - thickness_mm) / 0.8
    lo, hi = 0.01, min(10.0, 0.99 * w_max)
    if hi <= lo:
        return None
    z_lo = z_diff(pair_type, lo, spacing_mm, height_mm, thickness_mm, er)
    z_hi = z_diff(pair_type, hi, spacing_mm, height_mm, thickness_mm, er)
    if z_lo is None or z_hi is None:
        return None
    if not (z_hi[1] <= target <= z_lo[1]):
        return None
    for _ in range(80):
        mid = (lo + hi) / 2.0
        z_mid = z_diff(pair_type, mid, spacing_mm, height_mm,
                       thickness_mm, er)[1]
        if z_mid > target:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2.0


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
            "message": f"{label}: {field} must be greater than zero, "
                       f"got {value} — fix {field} in the spec",
            "location": label})
        return None
    return value


def check_pairs(pairs, defaults):
    """Check the diff_pairs list. Returns (results, findings)."""
    results, findings = [], []
    if not isinstance(pairs, list):
        findings.append({
            "severity": "error", "check": "section-not-a-list",
            "message": f'"{SECTION}" must be a list of pair objects, '
                       f"got {type(pairs).__name__} — fix the section "
                       "in the spec (see kit/README.md)",
            "location": SECTION})
        return results, findings
    if not pairs:
        findings.append({
            "severity": "error", "check": "section-empty",
            "message": f'"{SECTION}" is present but empty — nothing to '
                       "check; declare at least one pair or remove "
                       "the section",
            "location": SECTION})
        return results, findings

    for index, entry in enumerate(pairs):
        if not isinstance(entry, dict):
            findings.append({
                "severity": "error", "check": "entry-not-an-object",
                "message": f"{SECTION}[{index}] must be an object with "
                           f"name/type/target_ohm/width_mm/spacing_mm/"
                           f"height_mm/er, got {entry!r}",
                "location": f"{SECTION}[{index}]"})
            continue
        name = entry.get("name")
        label = (f"pair '{name}'" if isinstance(name, str) and name.strip()
                 else f"{SECTION}[{index}]")
        before = len([f for f in findings if f["severity"] == "error"])

        pair_type = entry.get("type")
        if pair_type not in ("microstrip", "stripline"):
            findings.append({
                "severity": "error", "check": "unknown-input",
                "message": f"UNKNOWN — declare type for {label}: "
                           f"'microstrip' (outer layer over a plane) or "
                           f"'stripline' (inner layer between planes), "
                           f"got {pair_type!r}",
                "location": label})
            pair_type = None
        target = _num(entry, "target_ohm", label, findings,
                      "the required differential impedance, e.g. 90 "
                      "for USB, 100 for LVDS/Ethernet, 120 for CAN")
        width = _num(entry, "width_mm", label, findings,
                     "the routed trace width of one leg, in mm")
        spacing = _num(entry, "spacing_mm", label, findings,
                       "the edge-to-edge spacing between the legs, in mm")
        height = _num(entry, "height_mm", label, findings,
                      "microstrip: dielectric height to the reference "
                      "plane; stripline: plane-to-plane distance b — "
                      "from your fab stackup, in mm")
        er = _num(entry, "er", label, findings,
                  "the dielectric constant of your stackup material "
                  "from the fab stackup document (never assumed; "
                  "FR-4 is roughly 4.2-4.7)")
        if er is not None and er < 1:
            findings.append({
                "severity": "error", "check": "bad-input",
                "message": f"{label}: er must be at least 1 (vacuum), "
                           f"got {er} — declare the real dielectric "
                           "constant from the fab stackup",
                "location": label})
            er = None
        tolerance = _num(entry, "tolerance_pct", label, findings, "",
                         required=False,
                         default=defaults["impedance_tolerance_pct"],
                         default_note="config/built-in calculators."
                                      "impedance_tolerance_pct")
        if tolerance is not None and tolerance >= 100:
            findings.append({
                "severity": "error", "check": "bad-input",
                "message": f"{label}: tolerance_pct must be below 100, "
                           f"got {tolerance}",
                "location": label})
            tolerance = None
        # Copper: thickness_um wins over copper_oz when both are given.
        if "thickness_um" in entry and entry["thickness_um"] is not None:
            thickness_um = _num(entry, "thickness_um", label, findings,
                                "copper thickness in um (1 oz = 35 um)")
            if "copper_oz" in entry:
                findings.append({
                    "severity": "note", "check": "default-used",
                    "message": f"{label}: both thickness_um and "
                               "copper_oz declared — using thickness_um",
                    "location": label})
        else:
            copper_oz = _num(entry, "copper_oz", label, findings, "",
                             required=False,
                             default=defaults["default_copper_oz"],
                             default_note="1 oz = 35 um; declare "
                                          "copper_oz or thickness_um "
                                          "for other copper")
            thickness_um = copper_oz * OZ_UM if copper_oz else None

        if len([f for f in findings if f["severity"] == "error"]) > before:
            results.append({"name": name if isinstance(name, str) else None,
                            "verdict": "ERROR"})
            continue

        thickness_mm = thickness_um / 1000.0
        computed = z_diff(pair_type, width, spacing, height,
                          thickness_mm, er)
        if computed is None:
            findings.append({
                "severity": "error", "check": "geometry-outside-formula",
                "message": f"{label}: geometry is outside the IPC-2141 "
                           f"closed form (trace too wide for the "
                           f"dielectric height: width {width} mm, "
                           f"height {height} mm) — declare the real "
                           "stackup height or narrow the trace",
                "location": label})
            results.append({"name": name, "verdict": "ERROR"})
            continue
        z0, zdiff = computed
        deviation_pct = (zdiff - target) / target * 100.0
        suggest = suggested_width(pair_type, target, spacing, height,
                                  thickness_mm, er)
        result = {
            "name": name, "type": pair_type, "target_ohm": target,
            "tolerance_pct": tolerance, "width_mm": width,
            "spacing_mm": spacing, "height_mm": height, "er": er,
            "thickness_um": round(thickness_um, 1),
            "z0_ohm": round(z0, 1), "zdiff_ohm": round(zdiff, 1),
            "deviation_pct": round(deviation_pct, 1),
            "suggested_width_mm": (round(suggest, 3)
                                   if suggest is not None else None),
        }
        if abs(deviation_pct) > tolerance:
            result["verdict"] = "FAIL"
            fix = (f"try width ~{suggest:.3f} mm at the same spacing"
                   if suggest is not None else
                   "no width reaches the target at this spacing/height "
                   "— change the stackup height or spacing")
            findings.append({
                "severity": "error", "check": "impedance-out-of-tolerance",
                "message": f"{label}: ESTIMATE Zdiff {zdiff:.1f} ohm vs "
                           f"target {target:g} ohm "
                           f"({deviation_pct:+.1f}%, tolerance "
                           f"+/-{tolerance:g}%) — {fix}",
                "location": label})
        elif abs(deviation_pct) > tolerance / 2.0:
            result["verdict"] = "WARN"
            findings.append({
                "severity": "warning", "check": "impedance-near-limit",
                "message": f"{label}: ESTIMATE Zdiff {zdiff:.1f} ohm vs "
                           f"target {target:g} ohm "
                           f"({deviation_pct:+.1f}%) — inside tolerance "
                           f"+/-{tolerance:g}% but past half of it; the "
                           "estimate itself is only good to ~+/-5-10%, "
                           "so treat this as marginal"
                           + (f"; width ~{suggest:.3f} mm would centre it"
                              if suggest is not None else ""),
                "location": label})
        else:
            result["verdict"] = "PASS"
        if pair_type == "microstrip" and not (0.1 <= width / height <= 2.0):
            findings.append({
                "severity": "warning", "check": "geometry-outside-fit",
                "message": f"{label}: width/height = {width/height:.2f} "
                           "is outside the IPC-2141 microstrip fit "
                           "validity range 0.1-2 — the estimate is "
                           "unreliable here; use a field solver or the "
                           "fab's impedance calculator",
                "location": label})
            if result["verdict"] == "PASS":
                result["verdict"] = "WARN"
        results.append(result)
    return results, findings


def load_defaults(config_arg):
    """Calculator defaults from config.json next to this script (or
    --config). A missing default config is fine (built-in defaults,
    stated in the output); a bad explicit config is a setup error."""
    defaults = {"impedance_tolerance_pct": 10.0, "default_copper_oz": 1.0}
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


class SetupError(Exception):
    pass


def sha256_of(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def print_audit(started, input_desc, config_path, rows, errors, warnings,
                exit_override=None):
    # Audit log goes to STDERR, never stdout: with --json, stdout must
    # be parseable JSON only (kit convention since v1.2.3).
    print("--- AUDIT LOG ---", file=sys.stderr)
    print(f"script: {SCRIPT} v{VERSION}", file=sys.stderr)
    print(f"started: {started} UTC", file=sys.stderr)
    print(f"input: {input_desc}", file=sys.stderr)
    print(f"config: {config_path if config_path else 'none (built-in defaults)'}",
          file=sys.stderr)
    print("method: IPC-2141 closed forms (ESTIMATE, ~+/-5-10%)",
          file=sys.stderr)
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
    print("ESTIMATE (IPC-2141 closed forms): no solder mask / etch "
          "trapezoid / weave; expect ~+/-5-10% vs a field solver or "
          "the fab coupon. Controlled impedance: give the fab the "
          "target, they adjust geometry to their real stackup.")
    for r in results:
        if r.get("zdiff_ohm") is not None:
            suggest = (f", suggested width ~{r['suggested_width_mm']:.3f} mm"
                       if r.get("suggested_width_mm") is not None else
                       ", no width reaches target at this spacing/height")
            print(f"{r['verdict']:4} {r.get('name') or '(unnamed)'} "
                  f"({r['type']}): Zdiff ~{r['zdiff_ohm']:.1f} ohm "
                  f"(Z0 ~{r['z0_ohm']:.1f}) vs target "
                  f"{r['target_ohm']:g} ohm +/-{r['tolerance_pct']:g}% "
                  f"({r['deviation_pct']:+.1f}%), width {r['width_mm']:g} "
                  f"mm, spacing {r['spacing_mm']:g} mm, height "
                  f"{r['height_mm']:g} mm, er {r['er']:g}{suggest}")
    for f in findings:
        print(f"{f['severity'].upper():7} {f['check']}: {f['message']}")
    print()
    print(f"Result: {errors} error(s), {warnings} warning(s).")
    return errors, warnings


def main(argv=None):
    ap = argparse.ArgumentParser(
        description="Differential-pair impedance estimate (IPC-2141) "
                    "from a spec JSON 'diff_pairs' section, or CLI flags.")
    ap.add_argument("spec", nargs="?", default=None,
                    help="path to the spec JSON file")
    ap.add_argument("--config", default=None,
                    help="path to config.json (default: config.json "
                         "next to this script)")
    ap.add_argument("--json", action="store_true",
                    help="print results as JSON")
    ap.add_argument("--type", choices=["microstrip", "stripline"],
                    default=None, help="CLI mode: pair type")
    ap.add_argument("--target", type=float, default=None,
                    help="CLI mode: target differential impedance, ohm")
    ap.add_argument("--width", type=float, default=None,
                    help="CLI mode: trace width of one leg, mm")
    ap.add_argument("--spacing", type=float, default=None,
                    help="CLI mode: edge-to-edge spacing, mm")
    ap.add_argument("--height", type=float, default=None,
                    help="CLI mode: dielectric height (microstrip) or "
                         "plane-to-plane b (stripline), mm")
    ap.add_argument("--er", type=float, default=None,
                    help="CLI mode: dielectric constant from your fab "
                         "stackup (required, never defaulted)")
    ap.add_argument("--copper-oz", type=float, default=None,
                    help="CLI mode: copper weight in oz (default 1)")
    ap.add_argument("--thickness-um", type=float, default=None,
                    help="CLI mode: copper thickness in um (wins over "
                         "--copper-oz)")
    ap.add_argument("--tolerance", type=float, default=None,
                    help="CLI mode: tolerance in percent (default 10)")
    args = ap.parse_args(argv)
    started = datetime.now(timezone.utc).isoformat()

    cli_values = {"--type": args.type, "--target": args.target,
                  "--width": args.width, "--spacing": args.spacing,
                  "--height": args.height, "--er": args.er}
    cli_mode = any(v is not None for v in cli_values.values()) or \
        args.copper_oz is not None or args.thickness_um is not None \
        or args.tolerance is not None
    if cli_mode and args.spec:
        ap.error("give either a spec file or CLI calculator flags, not both")
    if not cli_mode and not args.spec:
        ap.error("give a spec file, or CLI flags (--type/--target/"
                 "--width/--spacing/--height/--er)")

    try:
        defaults, config_path = load_defaults(args.config)
    except SetupError as exc:
        print(f"SETUP ERROR: {exc}", file=sys.stderr)
        print_audit(started, args.spec or "CLI flags", args.config,
                    ["setup failed"], 1, 0, exit_override=2)
        return 2

    if cli_mode:
        missing = [flag for flag, value in cli_values.items()
                   if value is None]
        if missing:
            print(f"SETUP ERROR: CLI mode is missing {', '.join(missing)} "
                  "— all of --type/--target/--width/--spacing/--height/"
                  "--er are required (er is never defaulted; declare it "
                  "from your fab stackup)", file=sys.stderr)
            print_audit(started, "CLI flags", config_path,
                        ["setup failed: missing CLI flags"], 1, 0, exit_override=2)
            return 2
        for flag in ("--target", "--width", "--spacing", "--height",
                     "--er", "--copper-oz", "--thickness-um",
                     "--tolerance"):
            value = getattr(args, flag[2:].replace("-", "_"))
            if value is not None and (not math.isfinite(value)
                                      or value <= 0):
                print(f"SETUP ERROR: {flag} must be a finite number "
                      f"greater than zero, got {value}", file=sys.stderr)
                print_audit(started, "CLI flags", config_path,
                            ["setup failed: bad CLI value"], 1, 0, exit_override=2)
                return 2
        entry = {"name": "CLI", "type": args.type,
                 "target_ohm": args.target, "width_mm": args.width,
                 "spacing_mm": args.spacing, "height_mm": args.height,
                 "er": args.er}
        if args.thickness_um is not None:
            entry["thickness_um"] = args.thickness_um
        if args.copper_oz is not None:
            entry["copper_oz"] = args.copper_oz
        if args.tolerance is not None:
            entry["tolerance_pct"] = args.tolerance
        results, findings = check_pairs([entry], defaults)
        errors, warnings = report(results, findings, args.json)
        print_audit(started, "CLI flags", config_path,
                    [f"{r.get('name')}: {r['verdict']}" for r in results],
                    errors, warnings)
        return 1 if errors else 0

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
                    ["setup failed"], 1, 0, exit_override=2)
        return 2

    if not isinstance(spec, dict):
        findings = [{"severity": "error", "check": "spec-not-an-object",
                     "message": "spec must be a JSON object; declare a "
                                f'"{SECTION}" section in it',
                     "location": ""}]
        errors, warnings = report([], findings, args.json)
        print_audit(started, f"{spec_path} (sha256 "
                             f"{sha256_of(spec_path)[:16]}...)",
                    config_path, ["spec not an object"], errors, warnings)
        return 1

    if SECTION not in spec:
        note = (f'NOTE: no "{SECTION}" section in {spec_path} — '
                "impedance not checked. Declare diff_pairs (name, type, "
                "target_ohm, width_mm, spacing_mm, height_mm, er) to "
                "enable this check. SKIP")
        findings = [{"severity": "note", "check": "section-absent",
                     "message": note, "location": SECTION}]
        if args.json:
            report([], findings, True, skipped=True)
        else:
            print(note)
        print_audit(started, f"{spec_path} (sha256 "
                             f"{sha256_of(spec_path)[:16]}...)",
                    config_path, [f"SKIP: no {SECTION} section"], 0, 0)
        return 0

    results, findings = check_pairs(spec[SECTION], defaults)
    errors, warnings = report(results, findings, args.json)
    print_audit(started, f"{spec_path} (sha256 "
                         f"{sha256_of(spec_path)[:16]}...)",
                config_path,
                [f"{r.get('name') or '(unnamed)'}: {r['verdict']}"
                 for r in results],
                errors, warnings)
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
