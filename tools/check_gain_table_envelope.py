#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""tools/check_gain_table_envelope.py — J-GS.2.5 / Rule #32 axis envelope gate.

For every rocket gain-table sidecar, every Mach and altitude anchor value
MUST sit inside the project-wide envelope declared in
``docs/system/PHYSICAL_ENVELOPE.yaml``.

The two envelope entries this gate consults — to be added by the J-GS.2.7
session per ``GAIN_SCHEDULING_PLAN.md`` Phase 2 — are::

    - id: gain-schedule-mach-axis
      min: 0.0
      max: <archetype-dependent, see registry>
    - id: gain-schedule-altitude-axis
      min: <archetype-dependent>
      max: <archetype-dependent>

Until J-GS.2.7 lands the registry entries, the gate runs in **documented-skip**
mode: it prints a one-line warning naming the missing entry id(s) and exits
0. This is the Rule #38 honest-emptiness pattern — a false-green here would
silently let an out-of-envelope anchor sneak into a future schedule build.

After J-GS.2.7: the gate enforces strict bounds (anchor must satisfy
``min <= value <= max``) and a violation lists the rocket, the axis, the
offending value, and which envelope key gated it.

The gate is intentionally narrower than ``check_physical_envelope.py``:
that gate audits the *registry itself* (schema completeness, bound
monotonicity, live-bound parity with Vue / Pydantic / C++). This gate audits
the *consumer side* — i.e. cached gain-table anchors that ride the wire to
the runtime scheduler — so the two are complementary, not redundant.

Skip-when-absent (Rule #38): a clean rocket tree → exit 0 + "0 rockets to
check". A missing envelope entry → exit 0 + warning naming the missing id
(documented gap, not silent green).

Exit codes (Rule #13 fail-loud):
  * default / ``--check`` : 1 on any violation, 2 on CLI usage error
  * ``--report``         : 0 always; violations printed for triage

Usage::

    python3 tools/check_gain_table_envelope.py
    python3 tools/check_gain_table_envelope.py --check
    python3 tools/check_gain_table_envelope.py --report
    python3 tools/check_gain_table_envelope.py --catalog-root /tmp/sandbox

@req SR-DSN-GAIN-SCHEDULE-ENVELOPE-001 — gain_table anchors stay inside the
       Rule #32 physical envelope for Mach + altitude
"""
from __future__ import annotations

import argparse
import math
import sys
from pathlib import Path
from typing import Any

try:
    import yaml
except ImportError as exc:  # pragma: no cover — PyYAML is a project dep
    print(
        "ERROR: PyYAML is required for this gate "
        "(`pip install pyyaml`).",
        file=sys.stderr,
    )
    raise SystemExit(2) from exc

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _gain_table_loader import (  # noqa: E402
    DEFAULT_CATALOG_ROOT,
    REPO_ROOT,
    RocketGainTable,
    iter_rockets_with_gain_table,
    load_sidecar,
)

_PREFIX = "[check_gain_table_envelope.py]"

DEFAULT_ENVELOPE_PATH = REPO_ROOT / "docs" / "system" / "PHYSICAL_ENVELOPE.yaml"
MACH_ENTRY_ID = "gain-schedule-mach-axis"
ALT_ENTRY_ID = "gain-schedule-altitude-axis"


def _load_envelope_entries(envelope_path: Path) -> dict[str, dict[str, Any]]:
    """Return ``{entry_id: entry_dict}`` from PHYSICAL_ENVELOPE.yaml.

    Returns an empty dict if the file is absent or malformed — the caller
    decides how to handle missing entries (current policy: warn + exit 0
    until J-GS.2.7 adds the entries).
    """
    if not envelope_path.is_file():
        return {}
    try:
        doc = yaml.safe_load(envelope_path.read_text(encoding="utf-8"))
    except yaml.YAMLError:
        return {}
    if not isinstance(doc, dict):
        return {}
    entries = doc.get("entries", [])
    if not isinstance(entries, list):
        return {}
    out: dict[str, dict[str, Any]] = {}
    for entry in entries:
        if isinstance(entry, dict) and isinstance(entry.get("id"), str):
            out[entry["id"]] = entry
    return out


def _extract_bounds(entry: dict[str, Any]) -> tuple[float, float] | None:
    """Return ``(min, max)`` floats from an envelope entry, or ``None`` if
    the bounds are missing / non-finite / inverted (entry malformed)."""
    lo = entry.get("min")
    hi = entry.get("max")
    if (
        isinstance(lo, bool)
        or isinstance(hi, bool)
        or not isinstance(lo, (int, float))
        or not isinstance(hi, (int, float))
    ):
        return None
    lo_f = float(lo)
    hi_f = float(hi)
    if not (math.isfinite(lo_f) and math.isfinite(hi_f)) or lo_f >= hi_f:
        return None
    return (lo_f, hi_f)


def check_rocket(
    rocket: RocketGainTable,
    *,
    mach_bounds: tuple[float, float] | None,
    alt_bounds: tuple[float, float] | None,
) -> list[str]:
    """Return envelope violations for ``rocket`` (empty == OK).

    ``*_bounds = None`` means the registry entry is missing; the caller will
    have already warned about that — this function silently skips that axis
    so a single missing registry entry doesn't mask everything.
    """
    errors: list[str] = []
    sidecar = load_sidecar(rocket.sidecar_path)
    if sidecar is None:
        return [
            f"{rocket.rocket_id}: could not parse sidecar JSON at {rocket.sidecar_path}"
        ]

    mach_axis = sidecar.get("mach_axis")
    alt_axis = sidecar.get("altitude_axis_m")

    if mach_bounds is not None:
        lo, hi = mach_bounds
        if not isinstance(mach_axis, list) or not mach_axis:
            errors.append(
                f"{rocket.rocket_id}: mach_axis missing or empty — cannot "
                f"verify envelope [{lo}, {hi}]"
            )
        else:
            for idx, value in enumerate(mach_axis):
                if (
                    isinstance(value, bool)
                    or not isinstance(value, (int, float))
                    or not math.isfinite(float(value))
                ):
                    errors.append(
                        f"{rocket.rocket_id}: mach_axis[{idx}]={value!r} is "
                        f"not a finite number"
                    )
                    continue
                v = float(value)
                if v < lo or v > hi:
                    errors.append(
                        f"{rocket.rocket_id}: mach_axis[{idx}]={v} is outside "
                        f"PHYSICAL_ENVELOPE::{MACH_ENTRY_ID} bounds "
                        f"[{lo}, {hi}]"
                    )

    if alt_bounds is not None:
        lo, hi = alt_bounds
        if not isinstance(alt_axis, list) or not alt_axis:
            errors.append(
                f"{rocket.rocket_id}: altitude_axis_m missing or empty — "
                f"cannot verify envelope [{lo}, {hi}]"
            )
        else:
            for idx, value in enumerate(alt_axis):
                if (
                    isinstance(value, bool)
                    or not isinstance(value, (int, float))
                    or not math.isfinite(float(value))
                ):
                    errors.append(
                        f"{rocket.rocket_id}: altitude_axis_m[{idx}]={value!r} "
                        f"is not a finite number"
                    )
                    continue
                v = float(value)
                if v < lo or v > hi:
                    errors.append(
                        f"{rocket.rocket_id}: altitude_axis_m[{idx}]={v} is "
                        f"outside PHYSICAL_ENVELOPE::{ALT_ENTRY_ID} bounds "
                        f"[{lo}, {hi}]"
                    )

    return errors


def run(
    catalog_root: Path,
    envelope_path: Path,
) -> tuple[int, list[str], list[str]]:
    """Scan ``catalog_root``.

    Returns ``(rockets_checked, violations, warnings)``. Warnings are
    advisory diagnostics (e.g. missing PHYSICAL_ENVELOPE entries) that
    never fail the gate; violations are real envelope breaches.
    """
    warnings: list[str] = []
    violations: list[str] = []
    checked = 0

    envelope = _load_envelope_entries(envelope_path)

    mach_bounds: tuple[float, float] | None = None
    alt_bounds: tuple[float, float] | None = None

    mach_entry = envelope.get(MACH_ENTRY_ID)
    alt_entry = envelope.get(ALT_ENTRY_ID)

    if mach_entry is None:
        warnings.append(
            f"PHYSICAL_ENVELOPE::{MACH_ENTRY_ID} entry is absent — Mach "
            f"axis bounds check SKIPPED (documented gap, will be wired in "
            f"J-GS.2.7 per GAIN_SCHEDULING_PLAN.md)"
        )
    else:
        mach_bounds = _extract_bounds(mach_entry)
        if mach_bounds is None:
            warnings.append(
                f"PHYSICAL_ENVELOPE::{MACH_ENTRY_ID} entry is malformed "
                f"(min/max missing or non-finite or inverted) — Mach axis "
                f"bounds check SKIPPED"
            )

    if alt_entry is None:
        warnings.append(
            f"PHYSICAL_ENVELOPE::{ALT_ENTRY_ID} entry is absent — altitude "
            f"axis bounds check SKIPPED (documented gap, will be wired in "
            f"J-GS.2.7 per GAIN_SCHEDULING_PLAN.md)"
        )
    else:
        alt_bounds = _extract_bounds(alt_entry)
        if alt_bounds is None:
            warnings.append(
                f"PHYSICAL_ENVELOPE::{ALT_ENTRY_ID} entry is malformed "
                f"(min/max missing or non-finite or inverted) — altitude "
                f"axis bounds check SKIPPED"
            )

    for rocket in iter_rockets_with_gain_table(catalog_root):
        checked += 1
        violations.extend(check_rocket(
            rocket,
            mach_bounds=mach_bounds,
            alt_bounds=alt_bounds,
        ))

    return checked, violations, warnings


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="check_gain_table_envelope.py",
        description=(
            "Verify every gain_table.json sidecar's Mach + altitude anchors "
            "lie inside the PHYSICAL_ENVELOPE.yaml bounds for the "
            "gain-schedule axes (Rule #32 consumer-side audit). J-GS.2.5."
        ),
    )
    parser.add_argument(
        "--check", action="store_true",
        help="CI mode (default): exit 1 on any violation.",
    )
    parser.add_argument(
        "--report", action="store_true",
        help="Advisory mode: print violations but always exit 0.",
    )
    parser.add_argument(
        "--catalog-root", type=Path, default=None,
        help="Override the rocket catalog root. Used by tests.",
    )
    parser.add_argument(
        "--envelope-path", type=Path, default=None,
        help=(
            "Override the PHYSICAL_ENVELOPE.yaml path. Defaults to "
            "docs/system/PHYSICAL_ENVELOPE.yaml. Used by tests."
        ),
    )
    args = parser.parse_args(argv)

    catalog_root = (
        args.catalog_root.resolve()
        if args.catalog_root is not None
        else DEFAULT_CATALOG_ROOT
    )
    envelope_path = (
        args.envelope_path.resolve()
        if args.envelope_path is not None
        else DEFAULT_ENVELOPE_PATH
    )

    print(f"{_PREFIX} === gain_table envelope gate (J-GS.2.5 / Rule #32) ===")
    print(f"{_PREFIX} catalog root: {catalog_root}")
    print(f"{_PREFIX} envelope:     {envelope_path}")

    checked, violations, warnings = run(catalog_root, envelope_path)
    print(f"{_PREFIX} rockets with gain_table.json: {checked}")

    for w in warnings:
        print(f"{_PREFIX} \u26a0  {w}")

    if violations:
        print(f"{_PREFIX} \u274c {len(violations)} violation(s):")
        for line in violations:
            print(f"{_PREFIX}   - {line}")
        return 0 if args.report else 1

    if checked == 0:
        print(
            f"{_PREFIX} \u2705 0 rockets to check (no gain_table.json sidecars "
            f"yet) — vacuous PASS (Rule #38 honest emptiness)"
        )
    elif warnings:
        # Rule #38: a skipped envelope is documented, not silent green.
        print(
            f"{_PREFIX} \u2705 all {checked} rocket(s) pass for the axes the "
            f"registry currently bounds (see warnings above for gaps)"
        )
    else:
        print(
            f"{_PREFIX} \u2705 all {checked} rocket(s) pass both Mach + "
            f"altitude envelope bounds"
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
