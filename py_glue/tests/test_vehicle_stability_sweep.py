"""J-MARGINS-MIGRATE — Phase A.4 tests for the vehicle stability sweep.

Covers (STABILITY_MARGINS_MIGRATION_PLAN.md §A.4):
  * the Stage 3 margins card wire (`POST /api/design/vehicle-stability-sweep`)
    returns ≥ 3 Mach points for a real catalog vehicle + operator controller;
  * determinism (Rule #20) — same request → bit-identical response;
  * input influence (Rule #99) — changing an operator gain (`pid_kp`)
    changes the reported margins;
  * fail-loud 422s (Rule #13) — passthrough (no feedback loop),
    dynamic-inversion (no faithful linearisation —
    MOCK_DEBT::margins-indi-discrete-linearization), unknown preset;
  * §9.4 frequency-response vehicle drill-down (backward-compatible).

NO absolute GM/PM value assertions — margins are vehicle physics, not test
fixtures (Rule #36/#38: asserting a number would freeze today's aero CSVs
into the test and lie the day the catalog is re-derived).
"""
from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

pytest.importorskip("m13_py", reason="C++ bindings required for margin solver")

from m13_py.server.design_tools import router  # noqa: E402

PRESET = "Qabthah1"
_SENTINEL = 1e308


@pytest.fixture(scope="module")
def client() -> TestClient:
    app = FastAPI()
    app.include_router(router)
    return TestClient(app)


def _sweep(client: TestClient, **overrides):
    body = {"preset_id": PRESET, "control_backend": "pid-cascade"}
    body.update(overrides)
    return client.post("/api/design/vehicle-stability-sweep", json=body)


# ── shape + honesty ─────────────────────────────────────────────────────────

def test_sweep_returns_vehicle_mach_grid(client):
    r = _sweep(client)
    assert r.status_code == 200
    d = r.json()
    assert d["preset_id"] == PRESET
    assert d["control_backend"] == "pid-cascade"
    # default grid = the vehicle's own aero-CSV Mach axis (Rule #37)
    assert len(d["sweep"]) >= 3
    machs = [p["mach"] for p in d["sweep"]]
    assert machs == sorted(machs)
    for p in d["sweep"]:
        # sentinel ⇔ found flag coherence (Rule #36 — no fake numbers)
        if not p["gm_found"]:
            assert p["gm_db"] == _SENTINEL
        if not p["pm_found"]:
            assert p["pm_deg"] == _SENTINEL
    # Jackson floors echoed for the UI threshold lines
    assert d["required_gm_db"] == 6.0
    assert d["required_pm_deg"] == 30.0
    # provenance markers (Rule #34/#36)
    assert d["advisory"] is True
    assert d["decision_class"] == "advisory_only"
    assert d["vehicle_airframe"]["mass_kg"] > 0
    assert d["vehicle_airframe"]["iyy_kgm2"] > 0


def test_worst_point_is_min_over_found(client):
    d = _sweep(client).json()
    pm_found = [p for p in d["sweep"] if p["pm_found"]]
    if d["worst_pm"] is None:
        assert not pm_found
    else:
        assert d["worst_pm"]["pm_deg"] == pytest.approx(
            min(p["pm_deg"] for p in pm_found))


# ── Rule #20 determinism ────────────────────────────────────────────────────

def test_sweep_deterministic_bit_identical(client):
    a = _sweep(client)
    b = _sweep(client)
    assert a.status_code == b.status_code == 200
    assert a.json() == b.json()


# ── Rule #99 input influence ────────────────────────────────────────────────

def test_operator_gain_influences_margins(client):
    base = _sweep(client).json()
    tuned = _sweep(client, control_params={"pid_kp": 1.5}).json()
    assert base["sweep"] != tuned["sweep"], (
        "pid_kp change did not influence the sweep — the operator gains "
        "are not reaching the linearised controller (Rule #99 violation)")


def test_explicit_flight_points_influence_grid(client):
    d = _sweep(client, flight_points=[[0.3, 1000.0], [0.6, 8000.0]]).json()
    assert len(d["sweep"]) == 2
    assert d["sweep"][0]["mach"] == pytest.approx(0.3)
    assert d["sweep"][1]["altitude_m"] == pytest.approx(8000.0)


# ── Rule #13 fail-loud 422s ─────────────────────────────────────────────────

def test_passthrough_rejected_422(client):
    r = _sweep(client, control_backend="passthrough")
    assert r.status_code == 422


def test_dynamic_inversion_rejected_422_names_mock_debt(client):
    r = _sweep(client, control_backend="dynamic-inversion")
    assert r.status_code == 422
    assert "margins-indi-discrete-linearization" in r.json()["detail"]


def test_unknown_backend_rejected_422(client):
    r = _sweep(client, control_backend="quantum-pid")
    assert r.status_code == 422


def test_unknown_preset_rejected_422(client):
    r = _sweep(client, preset_id="no_such_rocket_xyz")
    assert r.status_code == 422


def test_bad_control_params_rejected_422(client):
    r = _sweep(client, control_params={"pid_kp": "not-a-number"})
    assert r.status_code == 422


def test_bad_flight_points_rejected_422(client):
    r = _sweep(client, flight_points=[[0.3]])
    assert r.status_code == 422


# ── other runnable backends produce a sweep (no absolute values) ────────────

@pytest.mark.parametrize("backend", [
    "three-loop", "lqr", "linear-mpc", "sdre",
    "sliding-mode-control", "h-infinity",
])
def test_all_linearizable_backends_sweep(client, backend):
    r = _sweep(client, control_backend=backend)
    assert r.status_code == 200, r.json()
    assert len(r.json()["sweep"]) >= 3


# ── §9.4 frequency-response vehicle drill-down ──────────────────────────────

def test_frequency_response_vehicle_drilldown(client):
    r = client.post("/api/design/frequency-response", json={
        "preset_id": PRESET, "control_backend": "pid-cascade", "mach": 0.2})
    assert r.status_code == 200
    d = r.json()
    assert d["command_kind"] == "vehicle_open_loop"
    assert len(d["bode"]["omega"]) == 600
    assert d["step"] is None          # honest absence — no vehicle step model
    assert d["gains"] is None         # three-loop gains echo does not apply
    assert d["vehicle"]["preset_id"] == PRESET
    assert d["vehicle"]["mach"] == pytest.approx(0.2)


def test_frequency_response_drilldown_matches_sweep_point(client):
    """Drill-down margins == the sweep point at the same (Mach, alt) —
    same builders, same solver, same grid (Rule #23 shared helper)."""
    sweep = _sweep(client, flight_points=[[0.2, 5000.0]]).json()
    pt = sweep["sweep"][0]
    d = client.post("/api/design/frequency-response", json={
        "preset_id": PRESET, "control_backend": "pid-cascade",
        "mach": 0.2, "altitude_m": 5000.0}).json()
    if pt["pm_found"]:
        assert d["phase_margin_deg"] == pytest.approx(pt["pm_deg"])
    if pt["gm_found"]:
        assert d["gain_margin_db"] == pytest.approx(pt["gm_db"])


def test_frequency_response_legacy_path_unchanged(client):
    """Empty body still yields the canonical three-loop curve with a step."""
    r = client.post("/api/design/frequency-response", json={})
    assert r.status_code == 200
    d = r.json()
    assert d["command_kind"] == "normal_accel"
    assert d["step"] is not None
    assert d["gains"] is not None


def test_frequency_response_drilldown_requires_mach_and_preset(client):
    r = client.post("/api/design/frequency-response", json={
        "preset_id": PRESET, "control_backend": "pid-cascade"})
    assert r.status_code == 422
    r2 = client.post("/api/design/frequency-response", json={
        "control_backend": "pid-cascade", "mach": 0.2})
    assert r2.status_code == 422
