#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""tools/check_gain_table_parity.py — J-GS.2.4 (Rule #14) cross-format parity gate.

For every rocket under ``web/public/data/rocket_models/<id>/`` that carries a
``gain_table.json`` sidecar, verify that the sidecar's *self-described shape*
agrees with the on-disk binary and that the axis bookkeeping is internally
consistent:

  1. ``sidecar["sha256"]`` equals ``hashlib.sha256(gain_table.bin).hexdigest()``
     — catches a stale binary, a stale sidecar, or a mid-flight commit that
     forgot to regenerate one side after editing the other (the J-GS.2.4
     founding instance).
  2. ``len(mach_axis)        == mach_count``.
  3. ``len(altitude_axis_m)  == altitude_count``.
  4. ``len(anchors)          == anchor_count``.
  5. ``anchor_count          == mach_count * altitude_count`` — the row-major
     grid invariant ``anchors[i_mach * altitude_count + i_alt]`` (see
     ``core_cpp/include/jihad/control/gain_table.hpp`` for the on-disk layout
     this mirrors).

The gate is the JSON-sidecar sibling of the C++ ``GainTableLoadResult::BadCrc``
/ ``BadAnchorCount`` checks. The runtime CRC32 validates the binary in
isolation; this gate validates the *metadata* the wizard / endpoint / loader
all rely on — Rule #14 cross-language schema parity, applied to a binary ↔
JSON contract instead of a TS ↔ Pydantic one.

Skip-when-absent is the founding state (no rocket has a gain table yet —
Rule #38 honest emptiness): a clean tree exits 0 with a clear "0 rockets to
check" message, not a silent success.

Exit codes (Rule #13 fail-loud):
  * default / ``--check`` : 1 on any violation, 2 on CLI usage error
  * ``--report``         : 0 always; violations printed for triage

Usage::

    python3 tools/check_gain_table_parity.py                       # blocking
    python3 tools/check_gain_table_parity.py --check               # blocking (explicit)
    python3 tools/check_gain_table_parity.py --report              # advisory
    python3 tools/check_gain_table_parity.py --catalog-root /tmp   # tests

@req SR-DSN-GAIN-SCHEDULE-PARITY-001 — gain_table sidecar ↔ binary cross-format parity
"""
from __future__ import annotations

import argparse
import hashlib
import sys
from pathlib import Path

# Sibling helper module — same `tools/` directory, no PYTHONPATH dance.
sys.path.insert(0, str(Path(__file__).resolve().parent))
from _gain_table_loader import (  # noqa: E402
    DEFAULT_CATALOG_ROOT,
    RocketGainTable,
    iter_rockets_with_gain_table,
    load_sidecar,
)

_PREFIX = "[check_gain_table_parity.py]"

# Required top-level scalar/list keys (anchors validated separately so the
# shape error is its own diagnostic line).
#
# ``sha256`` is deliberately NOT in this list — it is conditionally required
# only when the on-disk binary artifact exists. The LQR JGTB writer
# (tools/build_gain_schedule.py CLI) produces a gain_table.bin alongside the
# sidecar; the three-loop / h-infinity JTLS-format binary writers are
# scheduled for J-GS.1.9 and the sidecars they produce do not (yet) carry a
# hash. Hard-requiring sha256 here would fail the parity gate on a perfectly
# well-formed three-loop sidecar, which is the J-GS.VERIFY.F2 failure mode.
# The SHA256 block below applies the conditional contract (binary present →
# sha256 required; binary absent → sha256 must NOT be present, otherwise the
# cache is lying about an artifact it cannot prove).
_REQUIRED_KEYS = (
    "mach_axis",
    "altitude_axis_m",
    "mach_count",
    "altitude_count",
    "anchor_count",
    "anchors",
)


def _is_positive_int(v: object) -> bool:
    """True for a real positive int (bool excluded — ``True`` is not a count)."""
    return isinstance(v, int) and not isinstance(v, bool) and v >= 0


def _is_float_list(v: object) -> bool:
    """True for a list of finite-looking numbers (bool excluded)."""
    if not isinstance(v, list):
        return False
    for x in v:
        if isinstance(x, bool) or not isinstance(x, (int, float)):
            return False
    return True


def check_rocket(rocket: RocketGainTable) -> list[str]:
    """Return a list of human-readable violations for ``rocket`` (empty == OK)."""
    errors: list[str] = []
    sidecar = load_sidecar(rocket.sidecar_path)
    if sidecar is None:
        return [
            f"{rocket.rocket_id}: could not parse sidecar JSON at {rocket.sidecar_path}"
        ]

    # 0. Required-key presence (so the downstream type checks have something to read).
    missing = [k for k in _REQUIRED_KEYS if k not in sidecar]
    if missing:
        errors.append(
            f"{rocket.rocket_id}: sidecar missing required keys: {missing}"
        )
        # Continue: report all the OTHER drift we can still detect.

    # 1. SHA256 binary↔sidecar parity (J-GS.VERIFY.F2 — conditional contract).
    #
    # The contract depends on (a) whether the binary artifact exists and
    # (b) the controller_kind, because the LQR family has a JGTB binary writer
    # today but the three-loop / h-infinity JTLS writers are J-GS.1.9 scope.
    #   binary present + sha256 present + match    → PASS
    #   binary present + sha256 present + mismatch → VIOLATION (stale binary or sidecar)
    #   binary present + sha256 absent             → VIOLATION (artifact unverified)
    #   binary absent  + LQR                       → VIOLATION (writer should have produced it)
    #   binary absent  + non-LQR + sha256 absent   → PASS  (vacuous — writer is J-GS.1.9)
    #   binary absent  + non-LQR + sha256 present  → VIOLATION (sidecar lies about an absent artifact)
    expected_sha = sidecar.get("sha256")
    controller_kind = sidecar.get("controller_kind", "lqr")
    if not isinstance(controller_kind, str):
        controller_kind = "lqr"
    controller_kind_lc = controller_kind.lower()
    binary_exists = rocket.binary_path.is_file()

    if not binary_exists:
        if controller_kind_lc == "lqr":
            errors.append(
                f"{rocket.rocket_id}: gain_table.bin missing at "
                f"{rocket.binary_path} (controller_kind={controller_kind!r} — "
                f"the LQR JGTB binary writer should have produced it; re-run "
                f"tools/build_gain_schedule.py to regenerate the artifact)"
            )
        else:
            # three-loop / h-infinity: binary writer deferred to J-GS.1.9.
            # Vacuously pass the hash check, but the sidecar must NOT carry
            # a sha256 it cannot prove (Rule #13 / #34 — no fabricated hash).
            if expected_sha:
                errors.append(
                    f"{rocket.rocket_id}: sidecar carries sha256="
                    f"{expected_sha!r} but binary is missing at "
                    f"{rocket.binary_path} (controller_kind="
                    f"{controller_kind!r} — JTLS binary writer deferred to "
                    f"J-GS.1.9; the hash field must be omitted until then)"
                )
    elif not expected_sha:
        errors.append(
            f"{rocket.rocket_id}: sidecar missing 'sha256' but binary exists "
            f"at {rocket.binary_path} — the artifact is unverified. Re-run "
            f"the generator to populate the hash."
        )
    else:
        actual = hashlib.sha256(rocket.binary_path.read_bytes()).hexdigest()
        if not isinstance(expected_sha, str) or expected_sha.lower() != actual.lower():
            errors.append(
                f"{rocket.rocket_id}: sha256 mismatch — sidecar={expected_sha!r} "
                f"actual={actual!r} (binary: {rocket.binary_path.name}). "
                f"Either the binary was edited without regenerating the "
                f"sidecar, or the sidecar was hand-edited."
            )

    # 2. mach_axis length ↔ mach_count.
    mach_axis = sidecar.get("mach_axis")
    mach_count = sidecar.get("mach_count")
    if mach_axis is not None and not _is_float_list(mach_axis):
        errors.append(
            f"{rocket.rocket_id}: mach_axis must be a list of numbers "
            f"(got {type(mach_axis).__name__})"
        )
    if mach_count is not None and not _is_positive_int(mach_count):
        errors.append(
            f"{rocket.rocket_id}: mach_count must be a non-negative int "
            f"(got {mach_count!r})"
        )
    if _is_float_list(mach_axis) and _is_positive_int(mach_count):
        if len(mach_axis) != mach_count:
            errors.append(
                f"{rocket.rocket_id}: len(mach_axis)={len(mach_axis)} != "
                f"mach_count={mach_count}"
            )

    # 3. altitude_axis_m length ↔ altitude_count.
    alt_axis = sidecar.get("altitude_axis_m")
    alt_count = sidecar.get("altitude_count")
    if alt_axis is not None and not _is_float_list(alt_axis):
        errors.append(
            f"{rocket.rocket_id}: altitude_axis_m must be a list of numbers "
            f"(got {type(alt_axis).__name__})"
        )
    if alt_count is not None and not _is_positive_int(alt_count):
        errors.append(
            f"{rocket.rocket_id}: altitude_count must be a non-negative int "
            f"(got {alt_count!r})"
        )
    if _is_float_list(alt_axis) and _is_positive_int(alt_count):
        if len(alt_axis) != alt_count:
            errors.append(
                f"{rocket.rocket_id}: len(altitude_axis_m)={len(alt_axis)} != "
                f"altitude_count={alt_count}"
            )

    # 4. anchor list length ↔ anchor_count.
    anchors = sidecar.get("anchors")
    anchor_count = sidecar.get("anchor_count")
    if anchors is not None and not isinstance(anchors, list):
        errors.append(
            f"{rocket.rocket_id}: anchors must be a list (got "
            f"{type(anchors).__name__})"
        )
    if anchor_count is not None and not _is_positive_int(anchor_count):
        errors.append(
            f"{rocket.rocket_id}: anchor_count must be a non-negative int "
            f"(got {anchor_count!r})"
        )
    if isinstance(anchors, list) and _is_positive_int(anchor_count):
        if len(anchors) != anchor_count:
            errors.append(
                f"{rocket.rocket_id}: len(anchors)={len(anchors)} != "
                f"anchor_count={anchor_count}"
            )

    # 5. anchor_count == mach_count * altitude_count (grid invariant).
    if (
        _is_positive_int(mach_count)
        and _is_positive_int(alt_count)
        and _is_positive_int(anchor_count)
    ):
        expected = mach_count * alt_count
        if anchor_count != expected:
            errors.append(
                f"{rocket.rocket_id}: anchor_count={anchor_count} != "
                f"mach_count * altitude_count = {mach_count}*{alt_count}={expected} "
                f"(row-major grid invariant violated)"
            )

    return errors


def run(catalog_root: Path) -> tuple[int, list[str]]:
    """Scan ``catalog_root``. Returns ``(rockets_checked, violations)``."""
    violations: list[str] = []
    checked = 0
    for rocket in iter_rockets_with_gain_table(catalog_root):
        checked += 1
        violations.extend(check_rocket(rocket))
    return checked, violations


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="check_gain_table_parity.py",
        description=(
            "Verify every gain_table.json sidecar agrees with its on-disk "
            "binary (SHA256) and is internally consistent (axis counts + "
            "row-major anchor invariant). J-GS.2.4, Rule #14 cross-format "
            "parity."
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
        help=(
            "Override the rocket catalog root. Defaults to "
            "web/public/data/rocket_models. Used by tests."
        ),
    )
    args = parser.parse_args(argv)

    catalog_root = (
        args.catalog_root.resolve()
        if args.catalog_root is not None
        else DEFAULT_CATALOG_ROOT
    )

    print(f"{_PREFIX} === gain_table parity gate (J-GS.2.4) ===")
    print(f"{_PREFIX} catalog root: {catalog_root}")

    checked, violations = run(catalog_root)
    print(f"{_PREFIX} rockets with gain_table.json: {checked}")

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
    else:
        print(
            f"{_PREFIX} \u2705 all {checked} rocket(s) pass sha256 + axis-count parity"
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
