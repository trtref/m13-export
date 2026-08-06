# SPDX-License-Identifier: Apache-2.0
"""Contract tests for ``tools/check_approximation_contract.py`` (Rule #34).

Covers the J-R7.CH1.B addition of **contract #7** — the Zarchan Ch.1
«halve h and compare» rule (page 5, "Numerical Integration of
Differential Equations"): every registry entry whose ``integrator`` is
non-null AND does NOT start with ``none`` (case-insensitive) MUST carry
a non-null ``convergence_test`` OR a ``convergence_test_waiver``.

Pattern mirrors ``tools/tests/test_check_gain_table_gates.py``: the gate
script lives in ``tools/`` and is not a package, so it is loaded by file
path. Each test materialises a fake
``docs/system/APPROXIMATION_REGISTRY.yaml`` inside ``tmp_path`` and
invokes ``scan(tmp_path)`` directly (no cwd dance — the gate's ``scan``
function takes the root as a parameter).

The 6 tests pin (a) the positive case for algebraic ``integrator: none``
entries, (b) two negative cases (Forward Euler + RK4) with the
Ch.1-citing error message verification, (c) the new
``convergence_test_waiver`` escape hatch, (d) the converse — that the
pre-existing ``contract_waiver`` (which covers contracts #3-#4) does
NOT bypass contract #7, and (e) a live-registry regression-guard
asserting that ``thermal_preview`` keeps its ``convergence_test`` field
populated (PROMOTED in Wave 3 after J-R7.CH1.A.1 closed the founding
GAP A — see ``test_live_registry_thermal_preview_has_convergence_test``).

@req J-R7.CH1.B (Zarchan Ch.1 dt-halving enforcement gap closure)
@req J-R7.CH1.A.1 (thermal_preview convergence-test landed; promoted
regression-lock to regression-guard in Wave 3)
@req Rule #34 (Approximation Fidelity Contract)
@req Rule #11 (Session Closure Discipline — closed gaps don't regress)
"""
from __future__ import annotations

import importlib.util
from pathlib import Path
from typing import Any

import pytest
import yaml

_REPO_ROOT = Path(__file__).resolve().parents[2]
_TOOLS = _REPO_ROOT / "tools"


def _load_tool(name: str):
    """Import a ``tools/<name>.py`` module by file path."""
    path = _TOOLS / f"{name}.py"
    spec = importlib.util.spec_from_file_location(f"_test_{name}", path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


gate = _load_tool("check_approximation_contract")


# ---------------------------------------------------------------------------
# Fixture helpers — build a minimal valid registry under ``tmp_path`` and
# point ``scan()`` at it.
#
# The gate's required schema (REQUIRED_FIELDS in the gate source) is
# strict, so every entry must carry the full field set or contract #1
# (schema completeness) will fire alongside #7 and obscure the test.
# The ``approx_source`` file is materialised on disk so contract #4
# (file exists) passes regardless of integrator wording.
# ---------------------------------------------------------------------------
def _make_entry(**overrides: Any) -> dict[str, Any]:
    """Return a schema-complete entry, with ``overrides`` merged on top."""
    base: dict[str, Any] = {
        "id": "test_entry",
        "approx_source": "fake/source.cpp",
        "truth_source": "fake/truth.cpp::truth",
        "declared_error_budget_pct": 5,
        "applicable_regimes": ["test regime"],
        "consumers": ["test/consumer.cpp"],
        "decision_class": "advisory_only",
        "parity_test": None,
        "convergence_test": None,
        "integrator": "none (algebraic)",
    }
    base.update(overrides)
    return base


def _write_registry(tmp_path: Path, entries: list[dict[str, Any]]) -> None:
    """Author ``docs/system/APPROXIMATION_REGISTRY.yaml`` + materialise the
    ``approx_source`` file for every entry so the file-exists contract
    (#4) is satisfied. Returns nothing — the gate reads the registry
    from ``tmp_path / docs/system/APPROXIMATION_REGISTRY.yaml``.
    """
    reg_dir = tmp_path / "docs" / "system"
    reg_dir.mkdir(parents=True, exist_ok=True)
    (reg_dir / "APPROXIMATION_REGISTRY.yaml").write_text(
        yaml.safe_dump({"approximations": entries}, sort_keys=False),
        encoding="utf-8",
    )
    # Materialise each entry's approx_source file so contract #4 passes.
    for e in entries:
        src = e.get("approx_source", "")
        # Strip any ``::symbol`` tail and resolve relative to tmp_path.
        path_part = str(src).split("::", 1)[0].strip()
        if not path_part:
            continue
        target = tmp_path / path_part
        target.parent.mkdir(parents=True, exist_ok=True)
        if not target.exists():
            target.write_text("// fake source for test\n", encoding="utf-8")


# ───────────────────────────────────────────────────────────────────────────
# Contract #7 happy path — algebraic integrators are exempt
# ───────────────────────────────────────────────────────────────────────────
def test_integrator_none_passes_without_convergence_test(tmp_path: Path) -> None:
    """An entry whose ``integrator`` starts with ``none`` (case-insensitive)
    is exempt from contract #7 — no dt to halve.
    """
    _write_registry(tmp_path, [
        _make_entry(
            id="algebraic_estimator",
            integrator="none (closed-form Tsiolkovsky + boost-efficiency factor)",
            convergence_test=None,
        ),
    ])
    errs, n = gate.scan(tmp_path)
    assert n == 1
    # No contract-#7 violation should mention this entry.
    contract7_errs = [e for e in errs if "requires non-null convergence_test" in e]
    assert contract7_errs == [], (
        f"algebraic integrator must not fire contract #7; got: {contract7_errs}"
    )


# ───────────────────────────────────────────────────────────────────────────
# Contract #7 negative cases — numerical integrators need a convergence test
# ───────────────────────────────────────────────────────────────────────────
def test_integrator_rk4_requires_convergence_test(tmp_path: Path) -> None:
    """RK4 integrator + null ``convergence_test`` → fires contract #7 with
    the Ch.1-citing error message."""
    _write_registry(tmp_path, [
        _make_entry(
            id="rk4_solver",
            integrator="Classical 4th-order Runge-Kutta (O(h^4))",
            convergence_test=None,
        ),
    ])
    errs, n = gate.scan(tmp_path)
    contract7_errs = [e for e in errs if "rk4_solver" in e and "requires non-null convergence_test" in e]
    assert len(contract7_errs) == 1, (
        f"expected exactly one contract #7 violation for rk4_solver; got {len(contract7_errs)}"
    )
    msg = contract7_errs[0]
    # The error message MUST cite the rule + the Ch.1 page reference + the
    # exact Zarchan quote, and MUST tell the user both fix options.
    assert "Rule #34" in msg
    assert "Zarchan Ch.1" in msg
    assert "page 5" in msg
    assert "halved" in msg  # the «halve h and compare» quote
    assert "convergence_test:" in msg  # fix option 1
    assert "convergence_test_waiver:" in msg  # fix option 2


def test_integrator_forward_euler_requires_convergence_test(tmp_path: Path) -> None:
    """Forward Euler integrator + null ``convergence_test`` → fires
    contract #7 (the founding GAP A pattern). Mirrors the live
    ``thermal_preview`` / ``payload_trajectory_euler`` /
    ``mission_awareness_impact`` registry entries."""
    _write_registry(tmp_path, [
        _make_entry(
            id="forward_euler_solver",
            integrator="Forward Euler (O(h), dt=0.05)",
            convergence_test=None,
        ),
    ])
    errs, n = gate.scan(tmp_path)
    contract7_errs = [
        e for e in errs
        if "forward_euler_solver" in e and "requires non-null convergence_test" in e
    ]
    assert len(contract7_errs) == 1
    msg = contract7_errs[0]
    assert "Forward Euler" in msg
    # Same Ch.1 anchoring as the RK4 case — the message wording is
    # integrator-independent (the rule is universal per Ch.1 page 5).
    assert "Zarchan Ch.1" in msg
    assert "page 5" in msg


# ───────────────────────────────────────────────────────────────────────────
# Convergence-test waiver — the new escape hatch
# ───────────────────────────────────────────────────────────────────────────
def test_convergence_test_waiver_bypasses_contract_7(tmp_path: Path) -> None:
    """``convergence_test_waiver: <reason>`` (the new field added by
    J-R7.CH1.B) lets a documented exception pass contract #7 — for
    entries whose convergence proof lives out-of-band (e.g. published
    closed-form cross-check, fixed-step solver where dt convergence is
    established by the reference rather than a dt-halving fixture).
    """
    _write_registry(tmp_path, [
        _make_entry(
            id="waived_solver",
            integrator="RK2 (Heun) backward-time adjoint of the order-5 binomial loop",
            convergence_test=None,
            convergence_test_waiver=(
                "Fixed RK2 step H=0.01; convergence established by "
                "adjoint↔closed-form parity (Zarchan Ch.3 §3.1)."
            ),
        ),
    ])
    errs, n = gate.scan(tmp_path)
    contract7_errs = [e for e in errs if "waived_solver" in e and "requires non-null convergence_test" in e]
    assert contract7_errs == [], (
        f"convergence_test_waiver must skip contract #7; got: {contract7_errs}"
    )


def test_existing_contract_waiver_does_not_cover_contract_7(tmp_path: Path) -> None:
    """The pre-existing ``contract_waiver`` field skips contracts #3 +
    #4 (parity_test for decision-driving + approx_source file exists)
    by design — it MUST NOT also bypass contract #7. The two waivers
    are deliberately disjoint: ``contract_waiver`` is a coarse parity
    exception, ``convergence_test_waiver`` is a narrow Ch.1-rule
    exception.
    """
    _write_registry(tmp_path, [
        _make_entry(
            id="coarsely_waived_solver",
            integrator="Forward Euler (O(h))",
            convergence_test=None,
            contract_waiver=(
                "Documented exception for the parity test (contract #3) — "
                "the truth source is not yet wired."
            ),
        ),
    ])
    errs, n = gate.scan(tmp_path)
    contract7_errs = [
        e for e in errs
        if "coarsely_waived_solver" in e and "requires non-null convergence_test" in e
    ]
    assert len(contract7_errs) == 1, (
        "contract_waiver MUST NOT bypass contract #7 — the two waivers "
        "are disjoint by design (the convergence proof is a separate "
        "fidelity contract from the parity proof)"
    )


# ───────────────────────────────────────────────────────────────────────────
# Live-registry regression lock — pins the J-R7.CH1.A.1 closure invariant
# ───────────────────────────────────────────────────────────────────────────
def test_live_registry_thermal_preview_has_convergence_test() -> None:
    """Regression guard: ``thermal_preview`` must keep its
    ``convergence_test`` field populated (Rule #11 — closed gaps don't
    regress).

    This test was written in Wave 1 (J-R7.CH1.B) as a regression-LOCK on
    the GAP A state (gate must flag thermal_preview); it was PROMOTED to
    its current form in Wave 3 after J-R7.CH1.A.1 closed the gap by
    landing ``test_thermal_model_convergence.cpp`` + filling
    ``APPROXIMATION_REGISTRY.yaml::thermal_preview.convergence_test``.

    The invariant flipped from «must be flagged» to «must NOT be flagged»
    — both phrasings serve the same purpose: make sure the
    ``thermal_preview`` entry stays at its expected fidelity-contract
    posture across future edits.
    """
    with open(_REPO_ROOT / "docs/system/APPROXIMATION_REGISTRY.yaml") as f:
        doc = yaml.safe_load(f)
    entries = {e["id"]: e for e in doc["approximations"]}
    assert "thermal_preview" in entries, (
        "thermal_preview entry missing from live registry — was it "
        "deleted? Expected since J-R7.CH1.A.1 closure."
    )
    ct = entries["thermal_preview"].get("convergence_test")
    assert ct is not None and "test_thermal_model_convergence" in str(ct), (
        f"thermal_preview must keep a convergence_test pointing at "
        f"test_thermal_model_convergence (J-R7.CH1.A.1 closure of "
        f"MOCK_DEBT::approximation-thermal-convergence-test-missing); "
        f"got {ct!r}"
    )


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(pytest.main([__file__, "-q"]))
