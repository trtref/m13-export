"""Rule #18 (guidance ↔ actuator) at the run endpoint. Bang-Bang RCS guidance
commands discrete thruster pulses an rcs/blended allocator must provide; a
fin/TVC-only allocator can't realize them. The mismatch WARNS in sandbox
(default) and 422s under strict_physics_check — the guidance analogue of the
controller↔stability check (test_run_endpoint_physics_compat.py).

J-GNC-FP (GNC_FLIGHT_PHASE_GUIDANCE_PROGRAM_PLAN §5.1) — the legacy
``guidance_per_phase`` surface is REMOVED; the collector reads the authored
``guidance_program`` segments + the single ``guidance_backend`` only.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from m13_py.server._warnings import (
    collect_guidance_actuator_compatibility_warnings as _collect,
)

try:
    from m13_py.server.app import create_app
    _HAVE_APP = True
except Exception:  # pragma: no cover
    _HAVE_APP = False


def _seg(law_id: str, guard: str = "manual", guard_value=None) -> dict:
    return {"law_id": law_id, "guard": guard, "guard_value": guard_value}


def _target() -> dict:
    return {"position_ned": [5000.0, 300.0, -500.0]}


def _run_base() -> dict:
    return {
        "preset": "Qabthah1",
        "integration_frame": "flat_ned",
        "dt": 0.01,
        "duration": 1.0,
        "stop_on_ground_impact": False,
        "navigation_backend": "truth",
        "control_backend": "three-loop",
        "target_pose": _target(),
    }


def _six_thruster_rcs() -> dict:
    axes = [
        ("roll+", [0, 0, 1], [0, 0.5, 0]),
        ("roll-", [0, 0, -1], [0, 0.5, 0]),
        ("pitch+", [0, 0, 1], [-0.5, 0, 0]),
        ("pitch-", [0, 0, -1], [-0.5, 0, 0]),
        ("yaw+", [0, -1, 0], [-0.5, 0, 0]),
        ("yaw-", [0, 1, 0], [-0.5, 0, 0]),
    ]
    return {
        "thrusters": [
            {
                "name": name,
                "direction_body": direction,
                "position_body": position,
                "nominal_thrust_N": 10.0,
                "specific_impulse_s": 70.0,
                "min_pulse_width_s": 0.005,
            }
            for name, direction, position in axes
        ],
        "initial_propellant_mass_kg": 0.5,
    }


# ── Unit: the collector logic ───────────────────────────────────────────────
def test_warns_bang_bang_on_fin_allocator():
    w = _collect(guidance_program=[_seg("bang-bang")],
                 allocation_backend="fins")
    assert len(w) == 1
    assert w[0].rule == "rule-18-guidance-actuator"
    assert w[0].severity == "error"
    assert w[0].details["guidance"] == "bang-bang"
    assert w[0].details["allocation_backend"] == "fins"


def test_silent_when_rcs_or_blended():
    assert _collect(guidance_program=[_seg("bang-bang")],
                    allocation_backend="rcs") == []
    assert _collect(guidance_program=[_seg("bang-bang")],
                    allocation_backend="blended") == []


def test_silent_for_actuator_agnostic_guidance():
    # PN / pitch-program output a continuous accel any allocator realizes.
    assert _collect(
        guidance_program=[_seg("pitch-program", "burnout"), _seg("pn")],
        allocation_backend="fins") == []


def test_missing_allocator_defaults_to_fins_and_warns():
    w = _collect(guidance_program=[_seg("bang-bang")],
                 allocation_backend=None)
    assert len(w) == 1
    assert w[0].details["allocation_backend"] == "fins"


def test_deduped_across_segments():
    w = _collect(
        guidance_program=[_seg("bang-bang", "burnout"), _seg("bang-bang")],
        allocation_backend="fins")
    assert len(w) == 1  # one warning per law, not per segment


def test_single_backend_path_also_checked():
    w = _collect(guidance_program=None, guidance_backend="bang-bang",
                 allocation_backend="fins")
    assert len(w) == 1


def test_skips_when_no_guidance():
    assert _collect(guidance_program=None, allocation_backend="fins") == []
    assert _collect(guidance_program=[], allocation_backend="fins") == []


# ── Wire-level: the run endpoint (FastAPI TestClient, not a mock) ───────────
@pytest.fixture(scope="module")
def client() -> TestClient:
    if not _HAVE_APP:
        pytest.skip("FastAPI app unavailable")
    return TestClient(create_app())


def _ga_warnings(body: dict) -> list:
    return [w for w in (body.get("warnings") or [])
            if w.get("rule") == "rule-18-guidance-actuator"]


def test_bang_bang_fins_warns_in_sandbox(client: TestClient):
    r = client.post("/api/runs", json={**_run_base(),
        "guidance_program": [_seg("bang-bang")],
        "allocation_backend": "fins"})
    assert r.status_code == 200, r.text
    assert _ga_warnings(r.json()), \
        "expected a rule-18-guidance-actuator warning for bang-bang on fins"


def test_bang_bang_rcs_no_warning(client: TestClient):
    r = client.post("/api/runs", json={**_run_base(),
        "guidance_program": [_seg("bang-bang")],
        "allocation_backend": "rcs",
        "rcs_override": _six_thruster_rcs()})
    assert r.status_code == 200, r.text
    assert _ga_warnings(r.json()) == []


def test_bang_bang_fins_422_under_strict(client: TestClient):
    r = client.post("/api/runs", json={**_run_base(),
        "guidance_program": [_seg("bang-bang")],
        "allocation_backend": "fins",
        "strict_physics_check": True})
    assert r.status_code == 422, r.text
