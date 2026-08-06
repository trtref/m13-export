#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""tools/check_catalog_control_completeness.py — J-CAT-CONTROL.1-CONTRACT-GATE.

CATALOG_CONTROL_COMPLETENESS_PLAN.md Phase 1 + Phase 5 — the catalog control
completeness gate. For every rocket whose
``rocket_properties.yaml`` carries a ``recommended_gnc`` block:

  * validates the ``control_tuning_contract`` (controller-scoped, Rule #104:
    only ``pid-cascade`` has a required field set today; LQR/H∞/INDI/
    passthrough legally omit ``control_tuning`` ⇒ C++ defaults),
  * enforces ``completeness: full`` — every operator-facing pid-cascade
    field is either written in ``control_tuning`` (``catalog``), covered by
    a broadcast triple, or DECLARED in ``inherits_cpp_default``; every
    expert family is ``pinned_zero`` or ``expert_excluded`` with a reason.
    An undeclared absence is an ``implicit-default-gap`` → violation naming
    the rocket + the field (Rule #13 fail-loud),
  * classifies every rocket for the Phase 5 rollout report:
    ``full | partial | reference_defaulted | fail | not_applicable``.

Blocking policy (plan Phase 1 item 3): rockets that DECLARE a contract are
enforced strictly; rockets without a contract are report-only (classified,
never blocking) until the write-path materializer (Phase 5) rolls the
contract out catalog-wide.

The contract semantics live in
``py_glue/m13_py/server/control_contract.py`` (pure stdlib, imported by file
path — same pattern as ``write_recommended_gnc.py``'s ``_guidance_program``).

Usage::

    python3 tools/check_catalog_control_completeness.py            # blocking
    python3 tools/check_catalog_control_completeness.py --report   # advisory
    python3 tools/check_catalog_control_completeness.py --json
    python3 tools/check_catalog_control_completeness.py --base /tmp/sandbox
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import sys
from pathlib import Path
from typing import Any

import yaml

_PREFIX = "[check_catalog_control_completeness.py]"
ROOT = Path(__file__).resolve().parents[1]


def _load_contract_module():
    """Import control_contract.py by file path (pure stdlib, no package init)."""
    path = ROOT / "py_glue" / "m13_py" / "server" / "control_contract.py"
    spec = importlib.util.spec_from_file_location("_jihad_control_contract", path)
    if spec is None or spec.loader is None:  # pragma: no cover - defensive
        raise ImportError(f"cannot import {path}")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


contract_mod = _load_contract_module()


def rocket_models_dir(base: Path) -> Path:
    return base / "web" / "public" / "data" / "rocket_models"


def iter_rocket_yamls(base: Path):
    models = rocket_models_dir(base)
    for yml in sorted(models.glob("*/rocket_properties.yaml")):
        yield yml.parent.name, yml


def evaluate_catalog(base: Path) -> dict[str, Any]:
    """Evaluate every catalog rocket. Returns the full report structure."""
    violations: list[str] = []
    warnings: list[str] = []
    classified: dict[str, dict[str, Any]] = {}

    for rocket_id, yml in iter_rocket_yamls(base):
        raw = yaml.safe_load(yml.read_text(encoding="utf-8")) or {}
        block = raw.get("recommended_gnc")
        if not isinstance(block, dict):
            continue
        v, w, classification = contract_mod.evaluate_contract(block, rocket_id)
        has_contract = isinstance(block.get("control_tuning_contract"), dict)
        # Blocking policy: strict where a contract is declared; report-only
        # otherwise (Phase 1 item 3 → Phase 5 flips the whole catalog).
        if has_contract:
            violations.extend(v)
        else:
            warnings.extend(v)
        warnings.extend(w)
        sources = contract_mod.classify_sources(block.get("control_tuning"))
        missing = sorted(
            f for f in contract_mod.PID_CASCADE_OPERATOR_FIELDS
            if sources.get(f) == "cpp_default"
        ) if block.get("control") in contract_mod.CONTRACTED_CONTROLLERS else []
        classified[rocket_id] = {
            "controller": block.get("control"),
            "status": block.get("status"),
            "classification": classification,
            "has_contract": has_contract,
            "missing_fields": missing,
        }

    return {
        "violations": violations,
        "warnings": warnings,
        "rockets": classified,
    }


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        description="Catalog control-tuning completeness gate (Rule #13/#98/#104)."
    )
    ap.add_argument("--check", action="store_true",
                    help="blocking mode (default): exit 1 on any violation")
    ap.add_argument("--report", action="store_true",
                    help="advisory mode: print everything, always exit 0")
    ap.add_argument("--json", action="store_true", help="machine-readable report")
    ap.add_argument("--base", type=Path, default=ROOT,
                    help="repo root override (tests)")
    args = ap.parse_args(argv)

    report = evaluate_catalog(args.base)
    failed = bool(report["violations"]) and not args.report

    if args.json:
        print(json.dumps(report, indent=2, ensure_ascii=False))
        return 1 if failed else 0

    counts: dict[str, int] = {}
    for rid, info in sorted(report["rockets"].items()):
        cls = info["classification"]
        counts[cls] = counts.get(cls, 0) + 1
        gaps = len(info["missing_fields"])
        gap_note = f" ({gaps} undeclared default field(s))" if gaps else ""
        contract_note = "contract" if info["has_contract"] else "no-contract"
        print(f"  {rid:36s} {info['controller'] or '-':18s} "
              f"{cls:20s} [{contract_note}]{gap_note}")

    for msg in report["warnings"]:
        print(f"{_PREFIX} WARN: {msg}")
    for msg in report["violations"]:
        print(f"{_PREFIX} VIOLATION: {msg}")

    summary = ", ".join(f"{k}={v}" for k, v in sorted(counts.items()))
    print(f"\n{_PREFIX} {len(report['rockets'])} rocket(s): {summary}; "
          f"{len(report['violations'])} violation(s), "
          f"{len(report['warnings'])} warning(s).")
    if failed:
        print(f"{_PREFIX} FAIL — completeness contract violated (Rule #13).")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
