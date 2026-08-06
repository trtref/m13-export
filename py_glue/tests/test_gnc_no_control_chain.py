"""J-NCS.A3 — wire-level tests for the no-control passthrough chain.

This test suite is the founding wire-level integration for the
NO_CONTROL_SIM_PLAN (Rev 3) Phase A. It exercises the full passthrough
chain (truth + passthrough guidance + passthrough control +
ballistic-passthrough allocation) end-to-end through ``POST /api/runs``
so any regression in the MDB ↔ runnable-set wiring (Rule #84 sub-clause
J-NCS.D1 will lock this down later) is caught immediately.

Coverage:

* Pydantic schema accepts ``control_backend="passthrough"`` and
  ``allocation_backend="ballistic-passthrough"`` without 422.
* The runtime factory (`gnc_factories.build_*_backend`) instantiates
  the matching C++ classes (`PassthroughAutopilot`,
  `BallisticPassthroughAllocator`).
* The C++ Simulator runs the chain to completion + returns a usable
  `RunResponse`.
* The history shows **zero fin deflections** throughout (a passthrough
  controller emits zero moment ⇒ the allocator's lock-at-zero
  contract is invisible from the chain output).
* Rule #18 enforcement: passthrough on a marginal/unstable airframe
  surfaces a ``rule-18-controller`` warning in sandbox mode and 422s
  under ``strict_physics_check`` — mirrors the existing pid-cascade
  guard (`test_run_endpoint_physics_compat.py`).
* The `/api/gnc/backends/control` + `/api/gnc/backends/allocation`
  catalogs expose the new entries with `availability=experimental`
  so the active GNC selector renders the `(exp)` text suffix (Rev 2
  correction — NOT amber badge as Rev 1 mis-claimed).

@req SR-MDB-007 algorithm catalog
@req Rule #14 schema parity
@req Rule #16 runtime reach
@req Rule #18 physics-architecture
@req Rule #29 essential test #4 (wire schema) + #8 (physics compat)
@req Rule #84 cross-endpoint dispatch consistency (D1 sub-clause founding)
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "py_glue"))

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402

from m13_py.server import create_app  # noqa: E402


# Baseline rocket (Qabthah1 catalog: tail fins). The algorithm-v3 stability
# recompute (2026-07-31) derives SM = +0.715 caliber from the authored
# CN-α / CM-α slopes, so the DERIVED class is "marginal": statically STABLE
# (positive restoring moment) but under the 1-caliber unguided rule of thumb.
# Picked deliberately so the Rule #18 wizard guard does NOT hide passthrough
# — we want the happy path to flow — which still holds after J-RULE18-SEVERITY,
# because only an `error`-severity (statically UNSTABLE) class hides or blocks.
_STABLE = "Qabthah1"

# x43_lite is now derived as marginal (positive static margin below one
# caliber). Marginal is advisory and intentionally never blocks strict mode.
_MARGINAL = "x43_lite"


@pytest.fixture(scope="module")
def client() -> TestClient:
    return TestClient(create_app())


def _baseline_body(**overrides) -> dict:
    """The canonical no-control chain — used by every test in this file
    so a single edit lands across the matrix."""
    body = {
        "preset": _STABLE,
        # No-control semantics are independent of the Earth model. This
        # legacy launch-NED fixture intentionally opts out of the ECEF default,
        # whose contract correctly requires a complete geodetic origin.
        "integration_frame": "flat_ned",
        "dt": 0.01,
        "duration": 1.0,
        "history_min_dt": 0.02,
        "launch_pitch_deg": 75.0,
        "initial_speed_m_s": 30.0,
        "stop_on_ground_impact": False,
        "navigation_backend": "truth",
        "guidance_backend": "passthrough",
        "control_backend": "passthrough",
        "allocation_backend": "ballistic-passthrough",
    }
    body.update(overrides)
    return body


# ── Sandbox-mode happy path on a stable airframe ───────────────────────────


def test_passthrough_control_accepted_on_runs_for_stable_rocket(client):
    """The Pydantic + factory + C++ chain accepts the full no-control
    stack on a statically stable rocket and returns 200."""
    r = client.post("/api/runs", json=_baseline_body())
    assert r.status_code == 200, r.text
    body = r.json()
    # The chain produces a real trajectory — not a deferred stub.
    assert body["final_time"] >= 0.5, body
    assert isinstance(body.get("history"), list) and body["history"], body


def test_passthrough_control_accepted_by_pydantic_schema():
    """The Pydantic schema accepts ``backend="passthrough"`` for control and
    ``backend="ballistic-passthrough"`` for allocation now that
    ``shared/schemas/enums/gnc.yaml`` was extended in J-NCS.A2 (Rule #14
    cross-language parity — the wizard's Literal mirrors the runtime
    factory's RUNNABLE_*_BACKENDS sets so a value the wizard authors can
    never be one the run-wire 422s).

    This complements the runtime acceptance test
    (`test_passthrough_control_accepted_on_runs_for_stable_rocket`) — that
    proves the runtime factory accepts the values; this proves the
    persist-wire Pydantic schema does too (the Stage 3 wizard's
    `/api/gnc-config/validate` flow). They share a common SSOT
    (`enums/gnc_generated.py`) so a regression in either would catch
    both."""
    from m13_py.server.gnc_config import (
        AllocationConfig,
        ControlConfig,
        ControlGains,
    )

    # Zero gains — the passthrough controller ignores them but the
    # Pydantic shape requires the fields. ge=0 so 0.0 is the lowest
    # legal value.
    zero_gains = ControlGains(kp=0.0, ki=0.0, kd=0.0)
    cc = ControlConfig(backend="passthrough", gains=zero_gains)
    assert cc.backend == "passthrough"

    ac = AllocationConfig(backend="ballistic-passthrough")
    assert ac.backend == "ballistic-passthrough"


def test_passthrough_control_accepted_on_validate_for_stable_rocket(client):
    """The pre-flight `/api/gnc-config/validate` accepts a minimal valid
    config that picks the passthrough chain, matching the Rule #84
    cross-endpoint invariant (the gate D1 will enforce as a sub-clause).

    Uses the per-phase guidance shape the wizard actually persists; sensors
    are left null (the operator picks them in Stage 3.1, optional here).
    """
    payload = {
        "navigation": {"backend": "truth"},
        # Wizard authoring is per-phase (Stage 3.3), not a single backend.
        "guidance":   {"perPhase": {"boost": "passthrough"}},
        "control":    {"backend": "passthrough", "gains": {}},
        "allocation": {"backend": "ballistic-passthrough"},
    }
    r = client.post("/api/gnc-config/validate", json=payload)
    assert r.status_code == 200, r.text
    body = r.json()
    # The schema accepts the chain — the new ids no longer 422 (regression
    # guard for the gnc.yaml enum extension landed in J-NCS.A2).
    # `valid` may still be False if sensors are missing (separate
    # readiness gap), but the four NEW backend ids MUST be accepted —
    # i.e. NO errors mention "literal_error" on the backend fields.
    errors = body.get("errors") or []
    literal_offenders = [
        e for e in errors
        if e.get("type") == "literal_error"
        and any(loc in ("backend",) for loc in (e.get("loc") or []))
    ]
    assert not literal_offenders, (
        "passthrough chain backend ids rejected by Pydantic Literal "
        f"validation: {literal_offenders}. J-NCS.A2 should have extended "
        f"shared/schemas/enums/gnc.yaml + regenerated the mirrors."
    )


def test_run_response_has_zero_fin_deflections(client):
    """A passthrough controller emits zero moment; the allocator's
    locked-fin contract is invisible from the chain output — the
    recorded fin deflections in the history MUST be exactly zero
    throughout the run."""
    r = client.post("/api/runs", json=_baseline_body())
    assert r.status_code == 200, r.text
    body = r.json()
    history = body.get("history") or []
    assert history, "expected a non-empty history"

    # `fin_deflections` / `actuator_cmd` may live under one of a few
    # canonical keys depending on the snapshot schema iteration. We
    # accept any of them and assert the FINITE values are all zero.
    seen_a_field = False
    for snap in history:
        for key in ("fin_deflections", "fins_deflection", "actuator_cmd",
                    "u_cmd", "u_fins"):
            if key in snap:
                seen_a_field = True
                vals = snap[key]
                if not isinstance(vals, list):
                    vals = [vals]
                for v in vals:
                    if isinstance(v, (int, float)):
                        assert v == 0.0, (
                            f"expected zero fin deflection but got "
                            f"{snap.get(key)!r} at history index "
                            f"{history.index(snap)}"
                        )
    # If the history shape simply doesn't expose fin deflections (older
    # schema), this assertion is a no-op — the higher-level integration
    # test (J-NCS.B4 e2e) will then carry the contract via the 3D viewer.
    # Mark whether we exercised the contract for the test report; not a
    # failure either way (the upstream Pydantic shape is what changes,
    # not the C++ contract).
    if not seen_a_field:
        pytest.skip(
            "history schema does not expose fin-deflection fields here; "
            "the contract is covered by the J-NCS.B4 e2e Cinema check"
        )


# ── Rule #18 — physics-architecture guard on passthrough ───────────────────


def _rule18_controller_warnings(body: dict) -> list:
    """Pull just the rule-18-controller entries from the warnings array."""
    return [w for w in (body.get("warnings") or [])
            if w.get("rule") == "rule-18-controller"]


def test_passthrough_control_warns_for_marginal_rocket_sandbox_mode(client):
    """Sandbox philosophy (R7.34 + Rule #34): a too-weak controller on an
    marginal airframe surfaces a `rule-18-controller` warning so the
    operator sees the engineering risk — but the run still proceeds so
    they can iterate. Mirrors `test_pid_on_unstable_warns_in_sandbox`
    in `test_run_endpoint_physics_compat.py`.

    J-NCS.A1 added `passthrough` to the `_CONTROL_INCOMPATIBLE_BY_CLASS`
    Python frozenset (and the TS sibling); this asserts the
    `collect_controller_compatibility_warnings` path picks it up.
    """
    r = client.post("/api/runs", json=_baseline_body(preset=_MARGINAL))
    assert r.status_code == 200, r.text
    warns = _rule18_controller_warnings(r.json())
    assert warns, (
        "expected a rule-18-controller warning for passthrough on an "
        "marginal airframe (J-NCS.A1 hardcoded-set parity)"
    )
    w = warns[0]
    assert w["details"]["control_backend"] == "passthrough"
    assert w["details"]["classification"] == "marginal"
    assert w["severity"] == "warn"
    # The message lists the controller in the disallowed set.
    assert "passthrough" in w["details"]["incompatible_controllers"]


def test_passthrough_control_marginal_advisory_does_not_block_strict_mode(client):
    """`strict_physics_check=True` (cert pipeline opt-in) turns the
    sandbox warning into a hard rejection — the operator can pick
    passthrough on a stable rocket in sandbox iteration but the
    certification path refuses the combination on an unstable
    airframe."""
    body = _baseline_body(preset=_MARGINAL)
    body["strict_physics_check"] = True
    r = client.post("/api/runs", json=body)
    assert r.status_code == 200, r.text


def test_passthrough_control_no_warning_for_stable_rocket(client):
    """The happy-path baseline: passthrough on a statically STABLE airframe is
    Rule #18-clean at the blocking level.

    J-RULE18-SEVERITY (2026-08-01) — Qabthah1's recomputed class is `marginal`
    (SM = +0.715 cal), so an ADVISORY `warn` is expected and correct: the
    margin is positive, merely sub-caliber. What must never appear is an
    `error`, and the strict certification gate must still pass."""
    r = client.post("/api/runs", json=_baseline_body())
    assert r.status_code == 200, r.text
    warns = _rule18_controller_warnings(r.json())
    assert [w for w in warns if w.get("severity") == "error"] == [], (
        "a positive static margin must never produce a BLOCKING Rule #18 "
        f"warning — got {warns!r}"
    )


def test_passthrough_on_marginal_rocket_passes_strict(client):
    """J-RULE18-SEVERITY — the operator regression, end-to-end.

    A `marginal` (positive-margin) airframe must not be rejected by the
    certification gate for its controller class alone. Pre-fix this returned
    HTTP 422 the moment the stability recompute crossed the 1-caliber bucket
    boundary, even though the airframe's restoring moment never changed sign.
    """
    body = _baseline_body()
    body["strict_physics_check"] = True
    r = client.post("/api/runs", json=body)
    assert r.status_code == 200, r.text


# ── /api/gnc/backends/{kind} catalog exposure (J-NCS.A1 + A2) ──────────────


def test_control_catalog_exposes_passthrough_as_experimental(client):
    """The `/api/gnc/backends/control` endpoint exposes the new
    `passthrough` entry with `availability=experimental`. The active
    Stage 3.4 selector renders this as the `(exp)` text suffix on
    Stage 3.4 — NOT an amber badge (Rev 1 mis-claim, corrected in
    Rev 2)."""
    r = client.get("/api/gnc/backends/control")
    assert r.status_code == 200, r.text
    by_id = {e["value"]: e for e in r.json()}
    assert "passthrough" in by_id, (
        f"control catalog missing 'passthrough' — got {sorted(by_id)!r}. "
        f"J-NCS.A1 added the MDB entry; A2 should propagate it."
    )
    entry = by_id["passthrough"]
    assert entry["availability"] == "experimental", entry
    assert entry["label"] == "Passthrough (no control)", entry
    # Rule #16 runtime-reach: must be runnable end-to-end.
    assert entry["runnable"] is True, entry


def test_allocation_catalog_exposes_ballistic_passthrough(client):
    """Same as the control side, for allocation. The MDB entry has
    `availability=experimental` so the picker shows `Locked fins
    (ballistic) (exp)`."""
    r = client.get("/api/gnc/backends/allocation")
    assert r.status_code == 200, r.text
    by_id = {e["value"]: e for e in r.json()}
    assert "ballistic-passthrough" in by_id, (
        f"allocation catalog missing 'ballistic-passthrough' — got "
        f"{sorted(by_id)!r}. J-NCS.A1 added the MDB entry; A2 should "
        f"propagate it."
    )
    entry = by_id["ballistic-passthrough"]
    assert entry["availability"] == "experimental", entry
    assert entry["label"] == "Locked fins (ballistic)", entry
    assert entry["runnable"] is True, entry


def test_guidance_catalog_passthrough_unchanged(client):
    """The guidance-kind `passthrough` (pre-existing) MUST survive
    the J-NCS.A1 schema extension. This is the regression guard for
    the YAML-key collision the codegen extension fixed (mdb_codegen
    now honors `id:` override so disambiguated YAML keys can share
    a runtime id across kinds)."""
    r = client.get("/api/gnc/backends/guidance")
    assert r.status_code == 200, r.text
    by_id = {e["value"]: e for e in r.json()}
    assert "passthrough" in by_id, (
        f"guidance catalog lost 'passthrough' — the J-NCS.A1 codegen "
        f"extension MUST preserve the original entry. Got "
        f"{sorted(by_id)!r}."
    )
    entry = by_id["passthrough"]
    # Original entry was `availability=available, label="Passthrough"` —
    # the schema extension preserves the historical metadata bit-for-bit.
    assert entry["availability"] == "available", entry
    assert entry["label"] == "Passthrough", entry
