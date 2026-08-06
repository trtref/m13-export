"""J-R7.CH7.12 — Zarchan Ch.7 Listing 7.2: single-mission Monte-Carlo
miss-dispersion endpoint (POST /api/runs/montecarlo).

The endpoint reuses the full ``/api/runs`` pipeline N times, each with a
different seeker-LOS-noise seed (Zarchan's "different noise stream per flight"),
and reports the miss mean (target-maneuver bias) + std-dev (noise dispersion) +
CEP. These tests cover the wire contract (Rule #14, live FastAPI TestClient — no
mock), the dispersion mechanism (noise ⇒ σ>0; no-noise ⇒ identical trials),
determinism (Rule #20: same base_seed ⇒ bit-identical), the Zarchan Ch.4 <20
advisory, and the n_runs envelope.

@req SR-SIM-MONTECARLO-001 Rule #14 Rule #20 Rule #36 Zarchan Ch.7
"""
from __future__ import annotations

import functools
from typing import Any, Dict

import pytest
from fastapi.testclient import TestClient

from m13_py.server import controls_design
from m13_py.server.app import create_app


@pytest.fixture
def client() -> TestClient:
    return TestClient(create_app())


# Target inside Qabthah1's GUIDANCE-ACTIVE envelope (alt ≈ 1 km, reached in
# coast AFTER guidance engages). With the aero-designed three-loop gains
# (J-R7.CH7.15) the missile actually HOMES here — so seeker-LOS noise perturbs
# the terminal miss and produces the Zarchan Ch.7 dispersion. A boost-path
# target (the old [300,0,-200]) was reached before guidance engaged → ballistic
# flyby → no dispersion (the homing blind-zone, see J-R7.CH7.13).
_TARGET_POSE: Dict[str, Any] = {
    "position_ned": [60.0, 0.0, -1000.0],
    "velocity_ned": [0.0, 0.0, 0.0],
    "moving": False,
}

_SEEKER_NOISE: Dict[str, Any] = {
    "angle_noise_sigma_mrad": 5.0,   # generous so the dispersion is visible
    "angle_bias_sigma_mrad": 0.2,
    "filter_beta": 0.8,
}


@functools.lru_cache(maxsize=1)
def _designed_control_params() -> Dict[str, Any]:
    """Aero-designed three-loop gains for Qabthah1 (J-R7.CH7.15). Computed once;
    this is what turns the closed loop from a ballistic flyby into a real
    intercept, which is the precondition for noise-driven miss dispersion.
    """
    d = controls_design.design_three_loop("Qabthah1")
    return {
        "three_loop_k_a": d.k_a, "three_loop_k_q": d.k_q,
        "three_loop_k_d": d.k_d, "three_loop_k_roll": d.k_roll,
        "three_loop_moment_max": list(d.moment_max),
    }


def _run(**overrides: Any) -> Dict[str, Any]:
    base: Dict[str, Any] = {
        "preset": "Qabthah1",
        "integration_frame": "flat_ned",
        "dt": 0.01,
        "duration": 12.0,                     # long enough to reach alt 1 km + CPA
        "stop_on_ground_impact": True,
        "guidance_backend": "pn",
        "control_backend": "three-loop",      # the homing stack (J-R7.CH7.15)
        "allocation_backend": "fins",
        "guidance_params": {"pn_gain": 4.0},
        "control_params": dict(_designed_control_params()),
        "target_pose": dict(_TARGET_POSE),
    }
    base.update(overrides)
    return base


def _body(run: Dict[str, Any], n_runs: int = 30, base_seed: int = 42) -> Dict[str, Any]:
    return {"run": run, "n_runs": n_runs, "base_seed": base_seed}


# ---------------------------------------------------------------------------
# Aggregation contract (holds regardless of dispersion magnitude)
# ---------------------------------------------------------------------------
def test_noise_run_aggregates_finite_stats(client: TestClient) -> None:
    r = client.post(
        "/api/runs/montecarlo",
        json=_body(_run(seeker_los_noise=dict(_SEEKER_NOISE)), n_runs=24),
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["n_runs"] == 24
    assert body["n_valid"] == 24                       # every trial resolved a miss
    assert len(body["per_run_miss_m"]) == 24
    assert body["noise_configured"] is True
    assert body["note"] is None
    # Aggregation is internally consistent + ordered (Zarchan stats).
    assert body["miss_std_m"] is not None and body["miss_std_m"] >= 0.0
    assert body["miss_min_m"] <= body["miss_cep_m"] <= body["miss_max_m"]
    assert body["miss_min_m"] <= body["miss_mean_m"] <= body["miss_max_m"]
    assert body["sampling_advisory"] is None           # n_runs >= 20
    assert body["run_snapshot"]["vehicle_execution_mode"] == "sandbox"
    assert len(body["trial_request_hashes"]) == 24
    assert all(len(value) == 64 for value in body["trial_request_hashes"])


def test_noise_produces_dispersion(client: TestClient) -> None:
    """Zarchan Ch.7: a different noise stream per flight ⇒ a real σ>0.

    Flipped from xfail→pass by J-R7.CH7.15: the aero-designed three-loop gains
    (in ``_run``) make Qabthah1 actually HOME on the alt-1 km target, so the
    5 mrad seeker-LOS noise now perturbs the terminal miss → genuine
    dispersion (σ ≈ 6-7 m, every trial distinct). This is the live proof that
    the homing-control-authority gap (J-R7.CH7.13) is closed end-to-end.
    """
    r = client.post(
        "/api/runs/montecarlo",
        json=_body(_run(seeker_los_noise=dict(_SEEKER_NOISE)), n_runs=24),
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["miss_std_m"] > 0.0, "no noise-driven dispersion — homing stalled?"
    assert len({round(x, 6) for x in body["per_run_miss_m"]}) > 1


def test_no_noise_is_degenerate_zero_dispersion(client: TestClient) -> None:
    # No seeker noise ⇒ every trial is deterministic-identical ⇒ σ=0 + honest note.
    r = client.post("/api/runs/montecarlo", json=_body(_run(), n_runs=8))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["noise_configured"] is False
    assert body["note"] is not None and "deterministic" in body["note"]
    assert body["n_valid"] == 8
    # Identical trials ⇒ σ is FP-epsilon (sum-of-squares rounding), not literally
    # 0.0 — assert it is negligible, and that the trials are bit-identical.
    assert body["miss_std_m"] < 1e-6
    assert len({round(x, 9) for x in body["per_run_miss_m"]}) == 1


def test_navigation_sensor_seed_produces_dispersion_without_seeker(
    client: TestClient,
) -> None:
    """The MC base seed must drive the EKF sensor RNG, not only seeker LOS."""
    run = _run(
        navigation_backend="ekf15",
        navigation_params={
            "ekf_r_diag": [4.0, 0.04, 1.0],
            "sensor_noise_multipliers": {
                "gps_pos": 1.0,
                "gps_vel": 1.0,
                "baro": 1.0,
            },
        },
    )
    payload = _body(run, n_runs=3, base_seed=73)
    a = client.post("/api/runs/montecarlo", json=payload)
    b = client.post("/api/runs/montecarlo", json=payload)
    assert a.status_code == 200, a.text
    assert b.status_code == 200, b.text
    body = a.json()
    assert body["noise_configured"] is True
    assert body["noise_sources_configured"] == ["navigation_sensors"]
    assert body["note"] is None
    assert len({round(x, 9) for x in body["per_run_miss_m"]}) > 1
    assert body["miss_std_m"] > 0.0
    assert body["per_run_miss_m"] == b.json()["per_run_miss_m"]


# ---------------------------------------------------------------------------
# Determinism (Rule #20)
# ---------------------------------------------------------------------------
def test_same_base_seed_is_bit_identical(client: TestClient) -> None:
    payload = _body(_run(seeker_los_noise=dict(_SEEKER_NOISE)), n_runs=12, base_seed=7)
    a = client.post("/api/runs/montecarlo", json=payload).json()
    b = client.post("/api/runs/montecarlo", json=payload).json()
    assert a["per_run_miss_m"] == b["per_run_miss_m"]
    assert a["miss_mean_m"] == b["miss_mean_m"]
    assert a["miss_std_m"] == b["miss_std_m"]


def test_different_base_seed_shifts_the_stream(client: TestClient) -> None:
    """Different seed banks ⇒ different noise streams ⇒ different per-trial miss
    sequences. Flipped from xfail→pass by J-R7.CH7.15 (homing now steers, so the
    seed actually matters to the trajectory)."""
    p1 = _body(_run(seeker_los_noise=dict(_SEEKER_NOISE)), n_runs=12, base_seed=1)
    p2 = _body(_run(seeker_los_noise=dict(_SEEKER_NOISE)), n_runs=12, base_seed=1000)
    a = client.post("/api/runs/montecarlo", json=p1).json()
    b = client.post("/api/runs/montecarlo", json=p2).json()
    assert a["per_run_miss_m"] != b["per_run_miss_m"]


# ---------------------------------------------------------------------------
# Zarchan Ch.4 sampling advisory + envelope
# ---------------------------------------------------------------------------
def test_low_count_ships_sampling_advisory(client: TestClient) -> None:
    r = client.post(
        "/api/runs/montecarlo",
        json=_body(_run(seeker_los_noise=dict(_SEEKER_NOISE)), n_runs=10),
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["sampling_advisory"] is not None
    assert "20" in body["sampling_advisory"]            # names the Ch.4 floor


def test_n_runs_envelope_rejected(client: TestClient) -> None:
    too_few = client.post("/api/runs/montecarlo", json=_body(_run(), n_runs=1))
    assert too_few.status_code == 422, too_few.text
    too_many = client.post("/api/runs/montecarlo", json=_body(_run(), n_runs=201))
    assert too_many.status_code == 422, too_many.text


def test_per_run_length_matches_n_runs(client: TestClient) -> None:
    r = client.post(
        "/api/runs/montecarlo",
        json=_body(_run(seeker_los_noise=dict(_SEEKER_NOISE)), n_runs=16),
    )
    assert r.status_code == 200, r.text
    assert len(r.json()["per_run_miss_m"]) == 16


# ---------------------------------------------------------------------------
# Reuse / fail-loud: a bad embedded run must 422 (Rule #13), not silently skip.
# ---------------------------------------------------------------------------
def test_bad_embedded_run_propagates_422(client: TestClient) -> None:
    r = client.post(
        "/api/runs/montecarlo",
        json=_body(_run(preset="ghost-rocket-does-not-exist"), n_runs=4),
    )
    assert r.status_code in (404, 422), r.text
