#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""tools/check_recommended_mission_validated.py — recommended_mission honesty gate (J-MIS.2.5).

Rule #38 (Full-Stack Honesty) sibling of ``check_recommended_mission_parity.py``:
a saved mission is only allowed in the catalog if it is in-envelope and carries
its *honest* verification result. This gate asserts that every rocket which HAS
a ``recommended_mission:`` block in its
``web/public/data/rocket_models/<id>/rocket_properties.yaml`` also carries an
``acceptance:`` sub-block with

  * a valid ``metric`` in {intercept, cep},
  * a finite ``success_radius_m`` (the campaign's honest grading radius —
    acceptance criteria M4/M6, graded by ``tools/mission_design_campaign.py``;
    historical context: ``PENDING_PLAN.md::J-MIS`` umbrella row), and
  * ``within_envelope == true`` — a saved *recommended* mission must actually be
    inside the rocket's derived envelope. An out-of-envelope mission may still
    be recorded honestly (parity-valid with ``within_envelope: false``), but it
    must never be presented as the rocket's recommended default (Rule #38).

A block without an honest, in-envelope acceptance result is a Rule #38
violation: it would present an *unverified* or *unreachable* mission as the
rocket's recommended default. Rockets with no ``recommended_mission`` block are
skipped (the block lands incrementally in J-MIS.2.4) — an absent block is a PASS.

The rocket-discovery + YAML loading + acceptance metric enum are reused from
``check_recommended_mission_parity.py`` (Rule #23 — single source, no copy).

Exit status (Rule #13 fail-loud):
  * default / ``--check`` : exit 1 on any violation (CI / blocking mode).
  * ``--report``         : print every violation but always exit 0 (advisory).

Usage::

    python3 tools/check_recommended_mission_validated.py            # blocking
    python3 tools/check_recommended_mission_validated.py --check    # blocking (explicit)
    python3 tools/check_recommended_mission_validated.py --report   # advisory
    python3 tools/check_recommended_mission_validated.py --base /tmp/sandbox   # tests

@req SR-DSN-MIS-CAMPAIGN-001 — every saved recommended_mission is in-envelope + carries its acceptance result
"""
from __future__ import annotations

import argparse
import importlib.util
import sys
from pathlib import Path
from typing import Any

_PREFIX = "[check_recommended_mission_validated.py]"


def _load_parity_module():
    """Import the parity gate by file path to share its helpers (Rule #23 DRY).

    File-path import avoids both PYTHONPATH assumptions and any sys.path
    pollution — the two gates live side by side in ``tools/``.
    """
    parity_path = Path(__file__).resolve().parent / "check_recommended_mission_parity.py"
    spec = importlib.util.spec_from_file_location("check_recommended_mission_parity", parity_path)
    if spec is None or spec.loader is None:  # pragma: no cover - defensive
        raise ImportError(f"cannot import {parity_path}")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


_parity = _load_parity_module()
ACCEPTANCE_METRIC_ENUM = _parity.ACCEPTANCE_METRIC_ENUM
iter_rocket_yamls = _parity.iter_rocket_yamls
rocket_models_dir = _parity.rocket_models_dir
repo_root = _parity.repo_root
_load_yaml = _parity._load_yaml
_is_finite_number = _parity._is_finite_number


def validate_acceptance(rocket_id: str, block: Any) -> list[str]:
    """Assert ``block`` carries an honest, in-envelope acceptance result.

    Returns a list of human-readable violation strings (empty == OK).
    """
    if not isinstance(block, dict):
        return [f"{rocket_id}: recommended_mission must be a mapping, got {type(block).__name__}"]

    acceptance = block.get("acceptance")
    if not isinstance(acceptance, dict):
        return [
            f"{rocket_id}: recommended_mission has no acceptance block — a saved mission "
            f"must carry its honest verification result (Rule #38)"
        ]

    errors: list[str] = []

    metric = acceptance.get("metric")
    if metric not in ACCEPTANCE_METRIC_ENUM:
        errors.append(
            f"{rocket_id}: acceptance.metric={metric!r} not in {sorted(ACCEPTANCE_METRIC_ENUM)}"
        )

    radius = acceptance.get("success_radius_m")
    if not _is_finite_number(radius):
        errors.append(
            f"{rocket_id}: acceptance.success_radius_m must be a finite number, got {radius!r}"
        )

    within = acceptance.get("within_envelope")
    if within is not True:
        errors.append(
            f"{rocket_id}: acceptance.within_envelope must be true — a saved recommended "
            f"mission must be inside the rocket's envelope (Rule #38), got {within!r}"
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
        block = spec.get("recommended_mission")
        if block is None:
            continue  # skip-when-absent
        checked += 1
        violations.extend(validate_acceptance(rocket_id, block))
    return checked, violations


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="check_recommended_mission_validated.py",
        description=(
            "Assert every saved recommended_mission block is in-envelope and "
            "carries an honest acceptance result (metric + finite success_radius_m "
            "+ within_envelope == true). Skip-when-absent. (J-MIS.2.5, Rule #38)"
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

    print(f"{_PREFIX} === recommended_mission validated gate ===")
    print(f"{_PREFIX} scan root: {rocket_models_dir(base)}")
    print(f"{_PREFIX} recommended_mission blocks checked: {checked}")

    if violations:
        print(f"{_PREFIX} \u274c {len(violations)} violation(s):")
        for line in violations:
            print(f"{_PREFIX}   - {line}")
        return 0 if args.report else 1

    if checked == 0:
        print(f"{_PREFIX} \u2705 no recommended_mission blocks yet (skip-when-absent) — PASS")
    else:
        print(
            f"{_PREFIX} \u2705 all {checked} recommended_mission block(s) "
            f"in-envelope + carry an acceptance result"
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
