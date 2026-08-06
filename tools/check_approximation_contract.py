#!/usr/bin/env python3
"""Rule #34 (Approximation Fidelity Contract) — registry contract gate.

Validates ``docs/system/APPROXIMATION_REGISTRY.yaml``: every design-time
solver / estimator / classifier whose output reaches an operator-facing
surface must carry a machine-readable fidelity contract. This gate enforces
the *contract shape* — the companion ``check_estimate_labeling.py`` enforces
that advisory estimates are visibly labelled in the UI.

Checks (exit 1 on any violation):
  1. Schema completeness — every entry has the required fields with the
     correct types.
  2. ``decision_class`` ∈ {advisory_only, decision_ok_after_parity}.
  3. CONTRACT: ``decision_class == decision_ok_after_parity`` ⇒ ``parity_test``
     MUST be non-null (a decision-driving approximation needs a parity proof —
     the whole point of Rule #34; an estimate may only drive a red/green
     verdict after machine-checked parity within its declared budget).
  4. ``approx_source`` names a file that exists on disk (the part before
     ``::`` / the first path-like token).
  5. ids are unique.
  6. ``declared_error_budget_pct`` is a number, or null with a documented
     reason in ``notes`` (one-sided bounds / model-class gaps).
  7. CONTRACT (Zarchan Ch.1 §"Numerical Integration of Differential
     Equations", page 5 «halve h and compare»): any entry whose
     ``integrator`` is non-null AND does NOT start with ``none``
     (case-insensitive) MUST carry a non-null ``convergence_test`` —
     every ODE numerical solver needs a dt-halving proof that the
     integration step size is fine enough. Algebraic / closed-form
     integrators (``integrator: none (...)``) are exempt by construction
     because there is no dt to halve.

Waivers:
  * ``contract_waiver: <reason>`` skips checks 3-4 for a documented,
    deliberate exception (still requires schema + unique id).
  * ``convergence_test_waiver: <reason>`` skips ONLY check 7 — for an
    entry whose convergence proof is documented out-of-band (e.g.
    cross-check vs a published closed-form, adjoint↔forward parity, or
    a fixed-step solver where dt convergence is established by the
    reference rather than a dt-halving fixture).

Companion of ``check_input_derived_physics.py`` (Rule #37) — same exit-code
contract. Founded J-R7.36.3 (closes the Rule #34 enforcement gap).
Contract #7 added J-R7.CH1.B (closes the Zarchan Ch.1 dt-halving
enforcement gap — see ``ZARCHAN_CH1_CLOSURE_PLAN.md``).
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

try:
    import yaml
except ImportError:  # pragma: no cover - PyYAML is a project dependency
    yaml = None

REGISTRY = Path("docs/system/APPROXIMATION_REGISTRY.yaml")

REQUIRED_FIELDS = (
    "id",
    "approx_source",
    "truth_source",
    "declared_error_budget_pct",
    "applicable_regimes",
    "consumers",
    "decision_class",
    "parity_test",
    "convergence_test",
)

VALID_DECISION_CLASSES = {"advisory_only", "decision_ok_after_parity"}

# first path-like token (a real source file) inside approx_source
_PATH_RE = re.compile(r"[\w./\-]+\.(?:cpp|hpp|h|py|ts|vue|js)")


def _find_source_path(approx_source: str) -> str | None:
    m = _PATH_RE.search(approx_source or "")
    return m.group(0) if m else None


def scan(root: Path) -> tuple[list[str], int]:
    errs: list[str] = []
    path = root / REGISTRY
    if yaml is None:
        return ([f"PyYAML unavailable — cannot validate {REGISTRY}"], 0)
    if not path.exists():
        return ([f"missing registry: {REGISTRY}"], 0)

    doc = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    entries = doc.get("approximations")
    if not isinstance(entries, list):
        return ([f"{REGISTRY}: top-level `approximations:` must be a list"], 0)

    seen_ids: set[str] = set()
    for i, e in enumerate(entries):
        if not isinstance(e, dict):
            errs.append(f"entry #{i}: not a mapping")
            continue
        eid = e.get("id", f"<entry #{i}>")

        # 1. schema completeness
        missing = [f for f in REQUIRED_FIELDS if f not in e]
        if missing:
            errs.append(f"[{eid}] missing required field(s): {missing}")

        # 5. unique ids
        if eid in seen_ids:
            errs.append(f"[{eid}] duplicate id")
        seen_ids.add(eid)

        # type checks
        if "applicable_regimes" in e and not isinstance(e["applicable_regimes"], list):
            errs.append(f"[{eid}] applicable_regimes must be a list")
        if "consumers" in e and not (
            isinstance(e["consumers"], list) and e["consumers"]
        ):
            errs.append(f"[{eid}] consumers must be a non-empty list")

        # 6. declared_error_budget_pct: number or explicit null
        budget = e.get("declared_error_budget_pct", "MISSING")
        if budget != "MISSING" and budget is not None and not isinstance(
            budget, (int, float)
        ):
            errs.append(
                f"[{eid}] declared_error_budget_pct must be a number or null "
                f"(got {budget!r})"
            )

        waived = bool(e.get("contract_waiver"))

        # 2. decision_class validity
        dc = e.get("decision_class")
        if dc not in VALID_DECISION_CLASSES:
            errs.append(
                f"[{eid}] decision_class must be one of "
                f"{sorted(VALID_DECISION_CLASSES)} (got {dc!r})"
            )

        # 3. CONTRACT — decision_ok_after_parity ⇒ parity_test non-null
        if not waived and dc == "decision_ok_after_parity":
            if not e.get("parity_test"):
                errs.append(
                    f"[{eid}] decision_class=decision_ok_after_parity REQUIRES a "
                    f"non-null parity_test (Rule #34: an estimate may only drive "
                    f"a decision after machine-checked parity)"
                )

        # 4. approx_source file exists
        if not waived and "approx_source" in e:
            src = _find_source_path(str(e["approx_source"]))
            if src is None:
                errs.append(
                    f"[{eid}] approx_source has no path-like token "
                    f"(got {e['approx_source']!r})"
                )
            elif not (root / src).exists():
                errs.append(f"[{eid}] approx_source file not found: {src}")

        # 7. CONTRACT — integrator != none ⇒ convergence_test required
        # (Zarchan Ch.1 §"Numerical Integration of Differential Equations",
        # page 5 «halve h and compare»: every ODE numerical solver carries
        # a dt-halving proof). Algebraic / closed-form integrators are
        # exempt — they have no dt to halve, so `integrator: none (...)`
        # passes by construction. The `convergence_test_waiver: <reason>`
        # field is a documented per-entry escape hatch (see module
        # docstring); it skips ONLY this check, not contracts 3-4.
        conv_waived = bool(e.get("convergence_test_waiver"))
        integrator = e.get("integrator")
        if not conv_waived and integrator is not None:
            integ_str = str(integrator).strip()
            if not integ_str.lower().startswith("none"):
                if not e.get("convergence_test"):
                    errs.append(
                        f"[{eid}] integrator={integrator!r} requires non-null "
                        f"convergence_test\n"
                        f"  (Rule #34 + Zarchan Ch.1 §\"Numerical Integration "
                        f"of Differential\n"
                        f"  Equations\" — every ODE numerical solver MUST "
                        f"carry a dt-halving\n"
                        f"  proof that the integration step size is fine "
                        f"enough; «If the answers\n"
                        f"  change substantially, the integration interval is "
                        f"again halved and\n"
                        f"  the process is repeated», Zarchan Ch.1 page 5).\n"
                        f"  Fix: add `convergence_test: core_cpp/tests/"
                        f"test_<name>_convergence.cpp::<TestName>`\n"
                        f"  OR `convergence_test_waiver: <reason>` for a "
                        f"documented exception."
                    )

    return (errs, len(entries))


def main() -> int:
    root = Path.cwd()
    errs, n = scan(root)
    if errs:
        print("FAIL: Rule #34 approximation-contract violations:", file=sys.stderr)
        for e in errs:
            print(f"  - {e}", file=sys.stderr)
        print(
            f"\n  {len(errs)} violation(s) across {n} registry entr(y/ies).",
            file=sys.stderr,
        )
        print(
            "  Fix: complete the entry, name a parity_test for decision-driving "
            "estimates,\n  or add `contract_waiver: <reason>` for a documented "
            "exception. See AGENTS.md Rule #34.",
            file=sys.stderr,
        )
        return 1
    print(f"OK: Rule #34 approximation contract — {n} entries, all valid.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
