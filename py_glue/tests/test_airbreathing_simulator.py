"""J-PROP.B.4 — end-to-end wiring of the live air-breathing deck engine.

Mirrors test_liquid_hybrid_simulator.py but for the turbofan/turbojet path.
Unlike liquid/hybrid (pre-baked to a static curve), the air-breathing override
attaches a LIVE AirBreathingDeckEngine (IPropulsionSource) to the simulator —
proving the PROPULSION_ENGINE_MODELING_PLAN foundation reaches a real /api/runs
trajectory (Rule #16 runtime reach), with the schema crossing TS↔Python cleanly
(Rule #14, exercised here via the FastAPI TestClient — not a mock).

@req SR-PROP-AIRBREATH-DECK-001 SR-PROP-AIRBREATH-DECK-002 SR-PROP-AIRBREATH-DECK-003
"""
from __future__ import annotations

from typing import Any, Dict

import pytest
from fastapi.testclient import TestClient

from m13_py.server.app import create_app


def _client() -> TestClient:
    return TestClient(create_app())


def _baseline_request(preset: str = "Qabthah1") -> Dict[str, Any]:
    return {
        "preset": preset,
        "dt": 0.01,
        "duration": 3.0,
        "history_min_dt": 0.05,
        "stop_on_ground_impact": True,
    }


def _airbreathing_override(
    *,
    kind: str = "turbofan",
    max_thrust_n: float = 20_000.0,
    fuel_mass_kg: float = 15.0,
    idle_throttle: float = 0.15,
) -> Dict[str, Any]:
    return {
        "kind": kind,
        "propellant_mass_kg": fuel_mass_kg,  # fuel mass (air is free)
        "airbreathing": {
            "name": f"test_{kind}",
            "max_thrust_n": max_thrust_n,
            "idle_throttle": idle_throttle,
            "ram_max": 2.5,
        },
    }


def _physics_override(
    *,
    kind: str = "ramjet",
    capture_area_m2: float = 0.015,
    fuel_mass_kg: float = 30.0,
) -> Dict[str, Any]:
    """J-PROP.A.4 — physics ramjet/scramjet (R10) reference-geometry override."""
    return {
        "kind": kind,
        "propellant_mass_kg": fuel_mass_kg,
        "physics": {"name": f"test_{kind}", "capture_area_m2": capture_area_m2},
    }


# ---------------------------------------------------------------------------
# 1. Turbofan override reaches the run + populates the report
# ---------------------------------------------------------------------------
def test_lrasm_catalog_turbofan_is_the_default_runtime_source() -> None:
    """The catalog, not a request-side patch, owns LRASM propulsion.

    This guards the original failure mode where the catalog described a
    cruise missile while the runtime silently selected the legacy solid CSV.
    """
    client = _client()
    res = client.post(
        "/api/runs",
        json=_baseline_request(preset="lrasm_lite"),
    )
    assert res.status_code == 200, res.text
    body = res.json()
    report = body["propulsion"]
    assert report is not None
    assert report["kind"] == "turbofan"
    assert report["avg_thrust_sl_N"] == pytest.approx(2941.995)
    assert report["propellant_initial_kg"] == pytest.approx(300.0)


def test_runs_endpoint_turbofan_override_reaches_trajectory() -> None:
    client = _client()
    base = _baseline_request()

    legacy = client.post("/api/runs", json=base).json()
    assert legacy["propulsion"] is None  # solid path hides the panel

    with_fan = dict(base)
    with_fan["propulsion_override"] = _airbreathing_override(
        kind="turbofan", max_thrust_n=20_000.0, fuel_mass_kg=15.0
    )
    res = client.post("/api/runs", json=with_fan)
    assert res.status_code == 200
    body = res.json()
    assert body["propulsion"] is not None
    assert body["propulsion"]["kind"] == "turbofan"
    # Live engine actually drove the trajectory ⇒ altitude differs from solid.
    assert body["max_altitude"] != pytest.approx(legacy["max_altitude"], rel=1e-3)
    # Report reflects the deck spec, not the preset CSV.
    assert body["propulsion"]["avg_thrust_sl_N"] == pytest.approx(20_000.0, rel=1e-9)
    assert body["propulsion"]["burn_time_s"] > 0.0
    assert body["propulsion"]["propellant_initial_kg"] == pytest.approx(15.0)


def test_runs_endpoint_turbojet_override_reaches_trajectory() -> None:
    client = _client()
    base = _baseline_request()
    base["propulsion_override"] = _airbreathing_override(
        kind="turbojet", max_thrust_n=18_000.0, fuel_mass_kg=12.0
    )
    res = client.post("/api/runs", json=base)
    assert res.status_code == 200
    rep = res.json()["propulsion"]
    assert rep["kind"] == "turbojet"
    assert rep["avg_thrust_sl_N"] == pytest.approx(18_000.0, rel=1e-9)
    assert rep["burn_time_s"] > 0.0


# ---------------------------------------------------------------------------
# 2. Throttle modulates thrust ⇒ trajectory differs between two thrust levels
# ---------------------------------------------------------------------------
def test_turbofan_thrust_scales_with_max_thrust() -> None:
    client = _client()
    base = _baseline_request()

    small = dict(base)
    small["propulsion_override"] = _airbreathing_override(max_thrust_n=8_000.0)
    big = dict(base)
    big["propulsion_override"] = _airbreathing_override(max_thrust_n=24_000.0)

    a = client.post("/api/runs", json=small).json()
    b = client.post("/api/runs", json=big).json()
    # A 3x bigger deck on the same airframe must reach a different altitude.
    assert a["max_altitude"] != pytest.approx(b["max_altitude"], rel=1e-3)


# ---------------------------------------------------------------------------
# 3. Determinism — same request twice ⇒ identical trajectory (Rule #20)
# ---------------------------------------------------------------------------
def test_turbofan_run_is_deterministic() -> None:
    client = _client()
    base = _baseline_request()
    base["propulsion_override"] = _airbreathing_override()
    a = client.post("/api/runs", json=base).json()
    b = client.post("/api/runs", json=base).json()
    assert a["history"][-1]["pos_ned"] == b["history"][-1]["pos_ned"]


# ---------------------------------------------------------------------------
# 4. Validation — Pydantic invariants surface as 422 before any C++ build
# ---------------------------------------------------------------------------
def test_turbofan_missing_airbreathing_payload_raises_422() -> None:
    client = _client()
    base = _baseline_request()
    base["propulsion_override"] = {
        "kind": "turbofan",
        "propellant_mass_kg": 10.0,
        # airbreathing payload omitted
    }
    assert client.post("/api/runs", json=base).status_code == 422


def test_turbofan_with_liquid_payload_also_set_raises_422() -> None:
    client = _client()
    base = _baseline_request()
    body = _airbreathing_override()
    body["liquid"] = {"name": "x"}  # wrong payload for kind=turbofan
    base["propulsion_override"] = body
    assert client.post("/api/runs", json=base).status_code == 422


# ---------------------------------------------------------------------------
# 5. Physics ramjet / scramjet (J-PROP.A.4) — LIVE source reaches the run
# ---------------------------------------------------------------------------
# A ramjet/scramjet makes no thrust until it reaches ignition Mach (needs a
# booster), so a ground-launch trajectory may not differ much — the wire test
# proves the override REACHES the run pipeline + the report surfaces (Rule #16);
# the thrust-at-Mach physics is proven in C++ (test_air_breathing_reference).
def test_runs_endpoint_ramjet_override_reaches_run() -> None:
    client = _client()
    base = _baseline_request()
    base["propulsion_override"] = _physics_override(kind="ramjet", capture_area_m2=0.015)
    res = client.post("/api/runs", json=base)
    assert res.status_code == 200
    rep = res.json()["propulsion"]
    assert rep is not None
    assert rep["kind"] == "ramjet"           # live RamjetEngineSource reached the run
    assert rep["propellant_initial_kg"] == pytest.approx(30.0)


def test_runs_endpoint_scramjet_override_reaches_run() -> None:
    client = _client()
    base = _baseline_request()
    base["propulsion_override"] = _physics_override(kind="scramjet", capture_area_m2=0.05)
    res = client.post("/api/runs", json=base)
    assert res.status_code == 200
    assert res.json()["propulsion"]["kind"] == "scramjet"


def test_ramjet_missing_physics_payload_raises_422() -> None:
    client = _client()
    base = _baseline_request()
    base["propulsion_override"] = {"kind": "ramjet", "propellant_mass_kg": 30.0}
    assert client.post("/api/runs", json=base).status_code == 422


def test_ramjet_with_airbreathing_deck_payload_raises_422() -> None:
    client = _client()
    base = _baseline_request()
    body = _physics_override(kind="ramjet")
    body["airbreathing"] = {"max_thrust_n": 5000.0}  # wrong payload for kind=ramjet
    base["propulsion_override"] = body
    assert client.post("/api/runs", json=base).status_code == 422


# ---------------------------------------------------------------------------
# 6. Speed-hold autothrottle (J-ATH) — modulates a live air-breathing engine
# ---------------------------------------------------------------------------
# The autothrottle lives in the ClosedLoopRunner (the GNC tick loop), so these
# runs carry a target_pose + guidance so /api/runs uses the runner (not the
# open-loop sim.run() fallback).
_TARGET = {"position_ned": [1500.0, 400.0, -50.0], "velocity_ned": [0.0, 0.0, 0.0]}


def _closed_loop_base() -> Dict[str, Any]:
    b = _baseline_request()
    b["duration"] = 5.0
    b["target_pose"] = dict(_TARGET)
    b["guidance_backend"] = "pn"
    return b


def test_autothrottle_modulates_turbofan_trajectory() -> None:
    """With a live turbofan, enabling the autothrottle (hold a LOW Mach) backs
    the throttle off once the missile reaches target speed — so the trajectory
    measurably differs from the full-throttle run. Proves the autothrottle is
    ACTIVE in the run (Rule #16 reach), not whether the synthetic aero sustains
    level cruise (that is the honest G7 aero limit, Rule #38)."""
    client = _client()
    base = _closed_loop_base()
    base["propulsion_override"] = _airbreathing_override(
        kind="turbofan", max_thrust_n=20_000.0, fuel_mass_kg=40.0
    )

    full = client.post("/api/runs", json=base).json()  # default full throttle

    held = dict(base)
    held["autothrottle"] = {"enabled": True, "target_mach": 0.4, "kp": 3.0, "ki": 1.0}
    res = client.post("/api/runs", json=held)
    assert res.status_code == 200
    held_body = res.json()
    # Holding a low Mach ⇒ throttle backs off ⇒ a different final position than full.
    assert held_body["history"][-1]["pos_ned"] != full["history"][-1]["pos_ned"]


def test_autothrottle_deterministic() -> None:
    client = _client()
    base = _closed_loop_base()
    base["propulsion_override"] = _airbreathing_override(kind="turbofan")
    base["autothrottle"] = {"enabled": True, "target_mach": 0.6, "kp": 2.0, "ki": 0.5}
    a = client.post("/api/runs", json=base).json()
    b = client.post("/api/runs", json=base).json()
    assert a["history"][-1]["pos_ned"] == b["history"][-1]["pos_ned"]


def test_autothrottle_ignored_on_rocket() -> None:
    """A solid rocket has no throttle to modulate — the C++ runner gates the
    autothrottle off when the propulsion is not air-breathing (Rule #18). So a
    rocket run with autothrottle is bit-identical to one without."""
    client = _client()
    base = _closed_loop_base()  # solid Qabthah1, no propulsion_override
    without = client.post("/api/runs", json=base).json()
    withk = dict(base)
    withk["autothrottle"] = {"enabled": True, "target_mach": 0.8, "kp": 2.0, "ki": 0.5}
    res = client.post("/api/runs", json=withk)
    assert res.status_code == 200
    body = res.json()
    # Gated off on a rocket ⇒ bit-identical trajectory.
    assert body["history"][-1]["pos_ned"] == without["history"][-1]["pos_ned"]
    # ...but the operator IS told (Rule #18/#36 — not silently ignored).
    rules = [w["rule"] for w in (body.get("warnings") or [])]
    assert "rule-18-autothrottle-propulsion" in rules


def test_autothrottle_on_rocket_strict_rejected() -> None:
    """Under strict_physics_check the rocket+autothrottle combo is a 422
    (Rule #18 hard-block intent for the cert pipeline)."""
    client = _client()
    base = _closed_loop_base()
    base["strict_physics_check"] = True
    base["autothrottle"] = {"enabled": True, "target_mach": 0.8, "kp": 2.0, "ki": 0.5}
    assert client.post("/api/runs", json=base).status_code == 422


def test_autothrottle_target_mach_out_of_band_rejected() -> None:
    client = _client()
    base = _baseline_request()
    base["propulsion_override"] = _airbreathing_override(kind="turbofan")
    base["autothrottle"] = {"enabled": True, "target_mach": 99.0, "kp": 2.0, "ki": 0.5}
    assert client.post("/api/runs", json=base).status_code == 422
