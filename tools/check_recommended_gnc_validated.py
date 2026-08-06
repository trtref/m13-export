#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""tools/check_recommended_gnc_validated.py — recommended_gnc honesty gate (J-GNC.2.5).

Rule #38 (Full-Stack Honesty) sibling of ``check_recommended_gnc_parity.py``:
a saved GNC combo is only allowed in the catalog if it carries its *honest*
verification result. This gate asserts that every rocket which HAS a
``recommended_gnc:`` block in its
``web/public/data/rocket_models/<id>/rocket_properties.yaml`` also carries an
``acceptance:`` sub-block with

  * a valid ``intercept`` status in {pass, partial, fail}, and
  * a finite ``min_range_m`` (the campaign's honest closest-approach metric —
    acceptance criterion C1, graded by ``tools/gnc_design_campaign.py``;
    historical context: ``PENDING_PLAN.md::J-GNC`` umbrella row).

A block without an honest acceptance result is a Rule #38 violation: it would
present an *unverified* combo as the rocket's recommended default. Rockets with
no ``recommended_gnc`` block are skipped (the block lands incrementally in
J-GNC.2.4) — an absent block is a PASS.

The rocket-discovery + YAML loading + status enum are reused from
``check_recommended_gnc_parity.py`` (Rule #23 — single source, no copy).

Exit status (Rule #13 fail-loud):
  * default / ``--check`` : exit 1 on any violation (CI / blocking mode).
  * ``--report``         : print every violation but always exit 0 (advisory).

Usage::

    python3 tools/check_recommended_gnc_validated.py            # blocking
    python3 tools/check_recommended_gnc_validated.py --check    # blocking (explicit)
    python3 tools/check_recommended_gnc_validated.py --report   # advisory
    python3 tools/check_recommended_gnc_validated.py --base /tmp/sandbox   # tests

@req SR-DSN-GNC-CAMPAIGN-001 — every saved recommended_gnc carries its acceptance result
"""
from __future__ import annotations

import argparse
import importlib.util
import math
import sys
from pathlib import Path
from typing import Any

_PREFIX = "[check_recommended_gnc_validated.py]"


def _load_parity_module():
    """Import the parity gate by file path to share its helpers (Rule #23 DRY).

    File-path import avoids both PYTHONPATH assumptions and any sys.path
    pollution — the two gates live side by side in ``tools/``.
    """
    parity_path = Path(__file__).resolve().parent / "check_recommended_gnc_parity.py"
    spec = importlib.util.spec_from_file_location("check_recommended_gnc_parity", parity_path)
    if spec is None or spec.loader is None:  # pragma: no cover - defensive
        raise ImportError(f"cannot import {parity_path}")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


_parity = _load_parity_module()
STATUS_ENUM = _parity.STATUS_ENUM
iter_rocket_yamls = _parity.iter_rocket_yamls
rocket_models_dir = _parity.rocket_models_dir
repo_root = _parity.repo_root
_load_yaml = _parity._load_yaml
_is_number = _parity._is_number


def validate_acceptance(rocket_id: str, block: Any) -> list[str]:
    """Assert ``block`` carries an honest acceptance result. Returns violations."""
    if not isinstance(block, dict):
        return [f"{rocket_id}: recommended_gnc must be a mapping, got {type(block).__name__}"]

    errors: list[str] = []
    acceptance = block.get("acceptance")
    if not isinstance(acceptance, dict):
        return [
            f"{rocket_id}: recommended_gnc has no acceptance block — a saved combo "
            f"must carry its honest verification result (Rule #38)"
        ]

    intercept = acceptance.get("intercept")
    if intercept not in STATUS_ENUM:
        errors.append(
            f"{rocket_id}: acceptance.intercept={intercept!r} not in {sorted(STATUS_ENUM)}"
        )

    # F-7 closure (J-F7.ACCEPTANCE-MISS-RENAME, 2026-06-05) — the
    # acceptance block carries the C1 intercept closest-approach miss
    # under `miss_m` (matches `recommended_mission.acceptance.miss_m`).
    # Pre-F-7 the same scalar was misnamed `min_range_m` (engagement-
    # mechanics term for closest approach during the trajectory), which
    # read in the wizard's review card as a min-range envelope
    # capability. The validator accepts only the post-F-7 name to
    # prevent silent regression — any catalog YAML still carrying the
    # legacy field name fails CI loudly with the rename hint below.
    miss = acceptance.get("miss_m")
    if not (_is_number(miss) and math.isfinite(miss)):
        if "min_range_m" in acceptance:
            errors.append(
                f"{rocket_id}: acceptance.miss_m missing but legacy "
                f"acceptance.min_range_m = {acceptance['min_range_m']!r} present. "
                f"Regenerate via `python3 tools/write_recommended_gnc.py --write` "
                f"to rename the field (F-7 closure J-F7.ACCEPTANCE-MISS-RENAME)."
            )
        else:
            errors.append(
                f"{rocket_id}: acceptance.miss_m must be a finite number, got {miss!r}"
            )

    return errors


def run(base: Path) -> tuple[int, list[str]]:
    """Scan every rocket under ``base``. Returns ``(blocks_checked, violations)``."""
    violations: list[str] = []
    checked = 0
    for rocket_id, yaml_path in iter_rocket_yamls(base):
        try:
            spec = _load_yaml(yaml_path)
        except Exception as exc:  # allow-silent-except: parse failure surfaced as an honest violation entry, returned to the consumer
            violations.append(f"{rocket_id}: could not parse YAML: {type(exc).__name__}: {exc}")
            continue
        block = spec.get("recommended_gnc")
        if block is None:
            continue  # skip-when-absent
        checked += 1
        violations.extend(validate_acceptance(rocket_id, block))
    return checked, violations


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="check_recommended_gnc_validated.py",
        description=(
            "Assert every saved recommended_gnc block carries an honest "
            "acceptance result (intercept status + finite min_range_m). "
            "Skip-when-absent. (J-GNC.2.5, Rule #38)"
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
        "--base", type=Path, default=None,
        help="Override the scan root (defaults to the repo root). Used by tests.",
    )
    args = parser.parse_args(argv)

    base = args.base.resolve() if args.base is not None else repo_root()
    checked, violations = run(base)

    print(f"{_PREFIX} === recommended_gnc validated gate ===")
    print(f"{_PREFIX} scan root: {rocket_models_dir(base)}")
    print(f"{_PREFIX} recommended_gnc blocks checked: {checked}")

    if violations:
        print(f"{_PREFIX} \u274c {len(violations)} violation(s):")
        for line in violations:
            print(f"{_PREFIX}   - {line}")
        return 0 if args.report else 1

    if checked == 0:
        print(f"{_PREFIX} \u2705 no recommended_gnc blocks yet (skip-when-absent) — PASS")
    else:
        print(f"{_PREFIX} \u2705 all {checked} recommended_gnc block(s) carry an acceptance result")
    return 0


if __name__ == "__main__":
    sys.exit(main())
