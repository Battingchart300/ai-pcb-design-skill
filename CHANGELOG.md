# Changelog — ai-pcb-design-skill

## v1.4.0 — 2026-12-13

Four new calculators in `kit/` (SKILL.md §5.6–§5.9), ESTIMATE-labelled:

- `impedance_check.py` — IPC-2141 differential impedance (microstrip +
  stripline), suggested width, CLI calculator mode; `er` required,
  never defaulted.
- `voltage_drop_check.py` — DC drop + power loss along a power trace;
  default max drop 5% of rail (config `calculators`).
- `thermal_check.py` — `TJ = TA + P·θJA`; θJA/`tj_max_c` from the
  datasheet, never invented; JEDEC-board caveat.
- `crystal_check.py` — load-capacitance check + equal-cap sizing;
  `stray_pf` required, never assumed.
- Absent section = NOTE + SKIP (exit 0); present section missing a
  required input = UNKNOWN error (exit 1). `run_all.py` runs all
  eight checks (`--calc-spec`); examples: 4/8 pass, exit 1.

4 new regression fixtures; pytest suite now 50 tests.

## v1.3.0 — 2026-12-13

Silent-pass audit of `rules_check.py` — inputs that used to PASS now FAIL:

- Two disjoint nets sharing one name → `duplicate-net-name`; a net with no name → `net-missing-name`; a pin listed twice in one net → `duplicate-pin-in-net`.
- A value of `UNVERIFIED` → `part-missing-value`; a part with no MPN → `part-missing-mpn` (config `bom.require_mpn`); a bad `outline_mm` → `board-bad-outline`; an unknown fab name warns (`unknown-fab`, config `known_fabs`).
- Decoupling check tightened: with declared `power_pins`, the capacitor must share a net with a power pin.
- Capacitance parser accepts `10µF`, `4.7u`, `100n`, `10mF`.
- New SKILL.md §6.5 placement priorities P0–P7 and §10 bring-up plan.

6 new regression fixtures; pytest suite now 22 tests. Example results unchanged.

## v1.2.7 — 2026-11-27

4-skill audit fixes in `rules_check.py` — four inputs that used to PASS now FAIL:

- `power_pins: 42` (a bare int, not a list) → `power_pins-not-a-list`.
- A net pin given as an object instead of a string label → `net-pin-not-a-string`.
- `no_connect` with a nonexistent pin (e.g. `Z99.1`) → `unknown-reference`.
- A footprint of `UNVERIFIED` → `part-missing-footprint` (same rule as the BOM MPN check, case-insensitive).

New regression fixtures in `kit/examples/` and a pytest suite in `tests/` (11 tests). Example results unchanged.

## v1.2.6 — 2026-11-25

Wave-2 Codex audit fixes: `bom_check.py` no longer skips the MPN check when the BOM has no MPN column, and `UNVERIFIED` in the MPN or Footprint column counts as missing; `rules_check.py` strict completeness (check 13); `trace_width.py` rejects inf/NaN/zero/negative numeric inputs and a header-only CSV now FAILs; credit line "Made by PTS6845" added.
