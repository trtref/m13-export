#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""tools/check_wizard_cg_full_formula.py — F-2 / Rule #18 + #74 lexical gate.

Verifies that the wizard's two clone-path composers
(`web/src/composers/specToDraft.ts` + `web/src/composers/familyDefaults.ts`)
keep computing the **vehicle CG at the wet (full-tank) instant** via
the mass-weighted formula
``(m_dry * cg_dry + m_prop * cg_propellant) / (m_dry + m_prop)``, NOT
by piping ``spec.cg_propellant_body_m[0]`` straight into
``MassPropertiesSpec.wet.cg_x_m``.

Founding instance F-2 (J-F2.WIZARD-CG-FULL-SEMANTIC, 2026-06-05):

Pre-fix both composers assigned ``cg_x_m: cgPropellant`` inside the
``wet:`` block — the propellant CENTROID, not the vehicle CG. The
Stage 1.2 stability badge therefore reported SM_wet ≈ 2.17 cal for
Qabthah1 while the catalog's own cached ``stability.static_margin_calibers``
(derived by ``tools/compute_rocket_stability.py``) said 2.287 cal —
0.117 cal of drift, > the Rule #18 ±0.05 cal threshold. The existing
``tools/check_stability_parity.py`` could not detect this because it
only compared cached YAML vs the Python tool; the wizard was a third
corner of the triangle with its own math.

Contract enforced here
----------------------

Per file in scope:
  1. ``massWeightedCgFullVehicle`` from ``@/composers/_massWeightedCg``
     MUST be imported.
  2. The function MUST be invoked at least once with the four
     positional arguments ``(dryMass, propellantMass, cgDry,
     cgPropellant)`` (or close variants — we just require all four
     identifier tokens to appear on the same invocation line range).
  3. The literal anti-pattern ``cg_x_m: cgPropellant,`` (the exact
     pre-fix text) MUST NOT appear anywhere.
  4. The shared helper module ``_massWeightedCg.ts`` MUST itself
     contain the mass-weighted formula so a refactor that empties
     the helper still fails (defence in depth).

Exit codes
----------

  0  every file in scope satisfies the contract
  1  ≥ 1 violation (CI mode, ``--check``)

This gate is the LEXICAL sibling of the Python parity test in
``py_glue/tests/test_wizard_static_margin_parity.py``. The parity test
proves the numbers agree across 38 rockets; this gate stops the kind
of well-meaning refactor that swaps the formula back inside the helper
or bypasses the helper entirely — long before the numeric drift
reaches a parity run.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

REPO_ROOT = Path(__file__).resolve().parents[1]

# Files in the F-2 scope. New consumers of `MassPropertiesSpec.wet` in
# the wizard should be added here so the lexical guard keeps pace with
# the codebase — the parity test covers behavior, this list covers
# code provenance.
COMPOSER_FILES: list[Path] = [
    REPO_ROOT / "web" / "src" / "composers" / "specToDraft.ts",
    REPO_ROOT / "web" / "src" / "composers" / "familyDefaults.ts",
]

# The shared helper itself — checked separately so a refactor that
# silently empties the helper still fails (defence in depth).
SHARED_HELPER_FILE: Path = (
    REPO_ROOT / "web" / "src" / "composers" / "_massWeightedCg.ts"
)

HELPER_FN_NAME = "massWeightedCgFullVehicle"
HELPER_IMPORT_FRAGMENT = "_massWeightedCg"

# The F-2 anti-pattern verbatim. Any reappearance in the wizard
# composers means the formula was ripped back out. The lookahead is
# permissive about what follows (comma, `}`, newline, semicolon)
# because the trailing punctuation depends on whether the field is
# followed by siblings — the smell is the assignment itself, not the
# punctuation.
ANTI_PATTERN = re.compile(r"cg_x_m\s*:\s*cgPropellant\b\s*(?=[,}\s;])")

# Token quadruple we require near every invocation. The order matches
# the helper signature `(massDry, massPropellant, cgDry, cgPropellant)`
# but the gate is order-agnostic — we just want all four nearby so a
# call that obviously drops one of them stands out.
INVOCATION_TOKENS = (
    re.compile(r"\bdryMass\b"),
    re.compile(r"\bpropellantMass\b"),
    re.compile(r"\bcgDry\b"),
    re.compile(r"\bcgPropellant\b"),
)

# The helper itself must implement the mass-weighted math. We accept
# either inline `(massDry + massPropellant)` in the denominator OR a
# local `total = massDry + massPropellant` hoist (the canonical
# implementation today) — a future tightening shouldn't false-flag a
# perfectly correct rewrite, so the denominator pattern is permissive.
HELPER_FORMULA_PATTERNS = (
    re.compile(r"massDry\s*\*\s*cgDry"),
    re.compile(r"massPropellant\s*\*\s*cgPropellant"),
    re.compile(r"massDry\s*\+\s*massPropellant"),
)


@dataclass(frozen=True)
class Violation:
    file: Path
    rule: str
    detail: str


def _rel(p: Path) -> str:
    try:
        return str(p.relative_to(REPO_ROOT))
    except ValueError:
        return str(p)


def _read(p: Path) -> str:
    return p.read_text(encoding="utf-8")


def _check_composer_file(path: Path) -> list[Violation]:
    """Run the 3-condition contract on one wizard composer file."""
    out: list[Violation] = []
    if not path.is_file():
        out.append(Violation(path, "missing", f"composer file not on disk"))
        return out
    src = _read(path)

    # (1) Import the shared helper.
    if HELPER_IMPORT_FRAGMENT not in src or HELPER_FN_NAME not in src:
        out.append(
            Violation(
                path,
                "missing_import",
                (
                    f"file does not import `{HELPER_FN_NAME}` from "
                    f"`{HELPER_IMPORT_FRAGMENT}`. The wet vehicle CG MUST come "
                    f"from the shared helper so the wizard cannot drift from "
                    f"`tools/compute_rocket_stability.py`'s mass-weighted formula."
                ),
            )
        )

    # (2) Invoke the helper with all four identifier tokens nearby.
    #
    # We look for a call to `massWeightedCgFullVehicle(...)` and then
    # require each of the four identifier tokens to appear within the
    # next ~6 lines (the call is multi-line in the live source).
    call_idx = src.find(f"{HELPER_FN_NAME}(")
    if call_idx < 0:
        out.append(
            Violation(
                path,
                "no_invocation",
                (
                    f"file imports `{HELPER_FN_NAME}` but never calls it; "
                    f"`MassPropertiesSpec.wet.cg_x_m` must be sourced from the helper."
                ),
            )
        )
    else:
        # Take ~600 chars after the call site — generous slack for any
        # legitimate line-wrapping style; the call itself is ~5 lines.
        window = src[call_idx : call_idx + 600]
        missing = [
            tok.pattern
            for tok in INVOCATION_TOKENS
            if tok.search(window) is None
        ]
        if missing:
            out.append(
                Violation(
                    path,
                    "incomplete_invocation",
                    (
                        f"`{HELPER_FN_NAME}(...)` is invoked but does not pass "
                        f"the expected identifier(s) {missing} within the call window. "
                        f"Make sure all four (dryMass, propellantMass, cgDry, cgPropellant) "
                        f"flow into the helper so the mass-weighted formula receives "
                        f"every input it needs."
                    ),
                )
            )

    # (3) The F-2 anti-pattern verbatim — never again.
    if ANTI_PATTERN.search(src) is not None:
        out.append(
            Violation(
                path,
                "anti_pattern_present",
                (
                    "the F-2 anti-pattern `cg_x_m: cgPropellant,` is back. "
                    "Piping the propellant centroid directly into the wet "
                    "vehicle CG drifts ~0.12 cal of static margin off the "
                    "catalog tool's cached value on Qabthah1 — Rule #18 "
                    "± 0.05 cal parity violation."
                ),
            )
        )

    return out


def _check_shared_helper() -> list[Violation]:
    """Validate the helper module still implements the mass-weighted math."""
    out: list[Violation] = []
    if not SHARED_HELPER_FILE.is_file():
        out.append(
            Violation(
                SHARED_HELPER_FILE,
                "missing_helper",
                "shared helper module missing — wizard composers cannot import it.",
            )
        )
        return out
    src = _read(SHARED_HELPER_FILE)
    if f"export function {HELPER_FN_NAME}" not in src:
        out.append(
            Violation(
                SHARED_HELPER_FILE,
                "missing_export",
                f"helper module does not export `{HELPER_FN_NAME}`.",
            )
        )
    for pat in HELPER_FORMULA_PATTERNS:
        if pat.search(src) is None:
            out.append(
                Violation(
                    SHARED_HELPER_FILE,
                    "formula_drift",
                    (
                        f"helper module no longer contains the mass-weighted "
                        f"expression `{pat.pattern}` — the formula is gone or "
                        f"was simplified away. Without this fragment the helper "
                        f"silently regresses to piping the propellant centroid."
                    ),
                )
            )
    return out


def discover_violations() -> list[Violation]:
    out: list[Violation] = []
    out.extend(_check_shared_helper())
    for path in COMPOSER_FILES:
        out.extend(_check_composer_file(path))
    return out


def _format(v: Violation) -> str:
    return f"  [{v.rule:>22s}] {_rel(v.file)}\n      {v.detail}"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    g = parser.add_mutually_exclusive_group(required=True)
    g.add_argument(
        "--check",
        action="store_true",
        help="CI mode: exit 1 on any violation",
    )
    g.add_argument(
        "--report",
        action="store_true",
        help="print violations without failing (exit 0 always)",
    )
    g.add_argument(
        "--json",
        action="store_true",
        help="machine-readable JSON output (advisory)",
    )
    args = parser.parse_args(argv)

    violations = discover_violations()

    if args.json:
        print(
            json.dumps(
                {
                    "violations_total": len(violations),
                    "violations": [
                        {
                            "file": _rel(v.file),
                            "rule": v.rule,
                            "detail": v.detail,
                        }
                        for v in violations
                    ],
                },
                indent=2,
            )
        )
        return 1 if violations and not args.report else 0

    if not violations:
        print(
            f"[check_wizard_cg_full_formula] OK — "
            f"{len(COMPOSER_FILES)} wizard composer(s) keep the "
            f"mass-weighted vehicle CG contract intact."
        )
        return 0

    out = sys.stderr if args.check else sys.stdout
    print(
        f"[check_wizard_cg_full_formula] {len(violations)} violation(s):",
        file=out,
    )
    for v in violations:
        print(_format(v), file=out)

    if args.report:
        return 0

    print(
        "\n  Rule #18 (physics-architecture parity) + Rule #74 (cross-field semantic "
        "consistency) block: the wizard's MassPropertiesSpec.wet.cg_x_m mapping is "
        "drifting from the mass-weighted vehicle-CG formula.\n"
        "  Resolve:\n"
        "    (a) Restore `massWeightedCgFullVehicle(dryMass, propellantMass, cgDry, "
        "cgPropellant)` from `@/composers/_massWeightedCg` and assign the result to "
        "`wet.cg_x_m`.\n"
        "    (b) Run `cd web && npx vitest run src/composers/__tests__/_massWeightedCg.spec.ts "
        "src/composers/__tests__/familyDefaults.spec.ts` to confirm the TS unit tests are green.\n"
        "    (c) Run `PYTHONPATH=py_glue python3 -m pytest "
        "py_glue/tests/test_wizard_static_margin_parity.py` so the wire-level parity "
        "across 38 rockets agrees with cached `stability.static_margin_calibers`.",
        file=sys.stderr,
    )
    return 1


if __name__ == "__main__":
    sys.exit(main())
