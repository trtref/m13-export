#!/usr/bin/env python3
"""check_algorithm_applicability.py — Rule #18 enforcement gate.

Rule #18 (Physics-Architecture Coupling) mandates that every controller /
estimator / guidance algorithm DECLARE which vehicle stability classes it is
valid for, via `applicable_classifications` (+ `applicable_response_types`) in
its `.deps.yaml`. The rule was written long ago but its enforcement was only
"scheduled (J-R7.10.2)" and never built — so NO algorithm declared the field
(only the calibrated_imu sensor adapter), and the policy had no teeth.

This gate gives Rule #18 its teeth on the ALGORITHM side: for every
`.deps.yaml` under `core_cpp/src/{gnc,nav}/` whose `kind` is one of
{controller, guidance, estimator} and whose `category` is not `design_only`,
it requires:
  * `applicable_classifications` — non-empty list ⊆ {stable, marginal, unstable}
  * `applicable_response_types`  — non-empty list ⊆ {minimum_phase, non_minimum_phase}

NOTE (honest scope — Rule #38): this closes the algorithm-DECLARATION half of
Rule #18. The vehicle-side `stability` derivation (Barrowman → rocket
classification), the wizard filtering, and the endpoint 422 guard are a
separate vertical slice (they need per-rocket stability blocks that do not yet
exist) — tracked as staged in AGENTS.md Rule #18 + PENDING_PLAN.

Exit codes:
    0 — all in-scope algorithms declare valid classifications (or --report)
    1 — one or more missing/invalid (default blocking, or --strict)

Usage:
    python3 tools/check_algorithm_applicability.py          # blocking (CI)
    python3 tools/check_algorithm_applicability.py --report  # advisory
    python3 tools/check_algorithm_applicability.py --json
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

try:
    import yaml
except ImportError:  # pragma: no cover
    yaml = None

SCOPE_DIRS = ["core_cpp/src/gnc", "core_cpp/src/nav"]
IN_SCOPE_KINDS = frozenset({"controller", "guidance", "estimator"})
VALID_CLASSIFICATIONS = frozenset({"stable", "marginal", "unstable"})
VALID_RESPONSE_TYPES = frozenset({"minimum_phase", "non_minimum_phase"})


def _check_list(value, valid: frozenset, field: str, name: str) -> list[str]:
    errs: list[str] = []
    if value is None:
        errs.append(f"[{name}] missing `{field}` (Rule #18 — declare the "
                    f"vehicle stability classes this algorithm is valid for)")
        return errs
    if not isinstance(value, list) or not value:
        errs.append(f"[{name}] `{field}` must be a non-empty list; got {value!r}")
        return errs
    bad = [v for v in value if v not in valid]
    if bad:
        errs.append(f"[{name}] `{field}` has invalid value(s) {bad}; "
                    f"allowed: {sorted(valid)}")
    return errs


def scan(root: Path) -> tuple[list[str], int]:
    if yaml is None:
        return (["PyYAML not available — cannot parse .deps.yaml"], 0)
    errs: list[str] = []
    checked = 0
    for d in SCOPE_DIRS:
        base = root / d
        if not base.is_dir():
            continue
        for path in sorted(base.glob("*.deps.yaml")):
            try:
                data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
            except yaml.YAMLError as exc:
                errs.append(f"[{path.name}] YAML parse error: {exc}")
                continue
            kind = str(data.get("kind", "")).lower()
            category = str(data.get("category", "")).lower()
            if kind not in IN_SCOPE_KINDS or category == "design_only":
                continue
            checked += 1
            name = data.get("algorithm", path.name)
            errs.extend(_check_list(data.get("applicable_classifications"),
                                    VALID_CLASSIFICATIONS,
                                    "applicable_classifications", name))
            errs.extend(_check_list(data.get("applicable_response_types"),
                                    VALID_RESPONSE_TYPES,
                                    "applicable_response_types", name))
    return (errs, checked)


def main() -> int:
    ap = argparse.ArgumentParser(description="Rule #18 applicability gate")
    ap.add_argument("root", nargs="?", default=".")
    ap.add_argument("--report", action="store_true", help="advisory (exit 0)")
    ap.add_argument("--strict", action="store_true", help="blocking (default)")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()

    root = Path(args.root).resolve()
    errs, checked = scan(root)

    if args.json:
        import json
        print(json.dumps({"errors": errs, "in_scope_checked": checked},
                         indent=2, ensure_ascii=False))
    elif errs:
        print(f"\n{'=' * 70}")
        print(f"  Rule #18 Algorithm Applicability — {len(errs)} issue(s)")
        print(f"{'=' * 70}\n")
        for e in errs:
            print(f"  ✗ {e}")
        print(f"\n  Fix: add `applicable_classifications` + "
              f"`applicable_response_types` to the algorithm's .deps.yaml.")
        print()
    else:
        print(f"✅ Rule #18 algorithm applicability: {checked} controller/"
              f"guidance/estimator algorithms declare valid classifications.")

    if errs and not args.report:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
