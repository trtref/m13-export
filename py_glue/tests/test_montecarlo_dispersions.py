"""J-R7.MC-RUN — physical Monte-Carlo dispersions on POST /api/runs/montecarlo.

Before this, the MC endpoint varied ONLY the seeker-LOS-noise seed per trial
(J-R7.CH7.12), so a real physical CEP (wind / launch-angle / mass / CG scatter)
could not be produced. J-R7.MC-RUN adds `MonteCarloRequest.dispersions` — the
5 perturbable physical fields the run pipeline actually consumes — applied
deterministically per trial through the SAME run_sim path (Rule #23), with the
applied set echoed (Rule #36) and mass/CG skipped honestly when no override
backs them.

Two layers:
  * unit — `_apply_mc_dispersions` perturbs the right fields, deterministically,
    and skips mass/CG without a mass_override (no C++ needed).
  * wire — live FastAPI TestClient: physical dispersion alone produces σ>0,
    the applied set is reported, determinism holds, skip is disclosed.

@req SR-MIS-008 Rule #14 Rule #16 Rule #20 Rule #36
"""
from __future__ import annotations

import functools
from typing import Any, Dict

import pytest
from fastapi.testclient import TestClient

from m13_py.server import controls_design
from m13_py.server.app import _apply_mc_dispersions, create_app
from m13_py.server.schemas import MCDispersions, RunRequest


# ---------------------------------------------------------------------------
# Unit: the dispersion applicator (no C++ — pure RunRequest mutation)
# ---------------------------------------------------------------------------
def _mass_override() -> Dict[str, Any]:
    anchor_wet = {"mass_kg": 100.0, "cg_x_m": 1.2, "inertia_kgm2": [2.0, 40.0, 40.0]}
    anchor_dry = {"mass_kg": 60.0, "cg_x_m": 1.0, "inertia_kgm2": [1.5, 30.0, 30.0]}
    return {"wet": anchor_wet, "dry": anchor_dry}


def test_helper_no_dispersion_is_noop():
    run = RunRequest(preset="Qabthah1")
    applied, skipped = _apply_mc_dispersions(run, MCDispersions(), trial_seed=1)
    assert applied == set()
    assert skipped == set()
    assert run.wind_ned is None
    assert run.launch_pitch_deg == 90.0


def test_helper_wind_perturbs_wind_ned():
    run = RunRequest(preset="Qabthah1")
    applied, _ = _apply_mc_dispersions(run, MCDispersions(wind_sigma_mps=10.0), trial_seed=7)
    assert "wind" in applied
    assert run.wind_ned is not None and len(run.wind_ned) == 3
    assert any(abs(w) > 0.0 for w in run.wind_ned)


def test_helper_launch_angle_perturbed_and_clamped():
    run = RunRequest(preset="Qabthah1", launch_pitch_deg=89.5, launch_heading_deg=10.0)
    applied, _ = _apply_mc_dispersions(
        run, MCDispersions(launch_pitch_sigma_deg=5.0, launch_heading_sigma_deg=5.0),
        trial_seed=3)
    assert applied == {"launch_pitch", "launch_heading"}
    assert 0.0 <= run.launch_pitch_deg <= 90.0           # clamped to physical range
    assert 0.0 <= run.launch_heading_deg < 360.0         # wrapped


def test_helper_air_launch_angles_perturb_release_offsets_not_carrier():
    run = RunRequest.model_validate({
        "preset": "agm88_lite",
        "launch_pitch_deg": 45.0,
        "launch_heading_deg": 10.0,
        "launch_mode": {
            "mode": "air",
            "carrier_altitude_m": 8_000.0,
            "carrier_speed_mps": 280.0,
            "carrier_pitch_deg": -26.1,
            "carrier_heading_deg": -0.06,
        },
    })
    original_carrier_pitch = run.launch_mode.carrier_pitch_deg
    original_carrier_heading = run.launch_mode.carrier_heading_deg
    applied, skipped = _apply_mc_dispersions(
        run,
        MCDispersions(
            launch_pitch_sigma_deg=1.0,
            launch_heading_sigma_deg=1.0,
        ),
        trial_seed=3,
    )

    assert applied == {"launch_pitch", "launch_heading"}
    assert skipped == set()
    assert run.launch_mode.release_pitch_offset_deg != 0.0
    assert run.launch_mode.release_heading_offset_deg != 0.0
    # Launcher tolerance must not rotate the carrier aircraft's velocity.
    assert run.launch_mode.carrier_pitch_deg == original_carrier_pitch
    assert run.launch_mode.carrier_heading_deg == original_carrier_heading
    # Inactive legacy fields must not be touched for an air release.
    assert run.launch_pitch_deg == 45.0
    assert run.launch_heading_deg == 10.0


def test_helper_mass_cg_applied_with_override():
    run = RunRequest(preset="Qabthah1", mass_override=_mass_override())
    applied, skipped = _apply_mc_dispersions(
        run, MCDispersions(mass_sigma_pct=10.0, cg_sigma_m=0.2), trial_seed=11)
    assert applied == {"mass", "cg"}
    assert skipped == set()
    # mass scaled within the clamped factor [0.5, 1.5]; cg stayed in [0, 50]
    assert 30.0 <= run.mass_override.dry.mass_kg <= 90.0
    assert 0.0 <= run.mass_override.wet.cg_x_m <= 50.0


def test_helper_mass_cg_skipped_without_override():
    run = RunRequest(preset="Qabthah1")           # no mass_override
    applied, skipped = _apply_mc_dispersions(
        run, MCDispersions(mass_sigma_pct=10.0, cg_sigma_m=0.2), trial_seed=11)
    assert applied == set()
    assert skipped == {"mass", "cg"}              # disclosed, not fabricated


def test_helper_aero_drag_perturbs_ca_multiplier_universally():
    # ca_multiplier is the universal drag knob — no override needed.
    run = RunRequest(preset="Qabthah1")
    assert run.ca_multiplier == 1.0
    applied, skipped = _apply_mc_dispersions(
        run, MCDispersions(aero_drag_pct=15.0), trial_seed=5)
    assert applied == {"aero_drag"}
    assert skipped == set()
    assert run.ca_multiplier != 1.0
    assert 0.1 <= run.ca_multiplier <= 10.0       # clamped to schema envelope


def test_helper_is_deterministic():
    d = MCDispersions(wind_sigma_mps=8.0, launch_pitch_sigma_deg=2.0)
    a = RunRequest(preset="Qabthah1")
    b = RunRequest(preset="Qabthah1")
    _apply_mc_dispersions(a, d, trial_seed=99)
    _apply_mc_dispersions(b, d, trial_seed=99)
    assert a.wind_ned == b.wind_ned
    assert a.launch_pitch_deg == b.launch_pitch_deg


def test_helper_different_seed_differs():
    d = MCDispersions(wind_sigma_mps=8.0)
    a = RunRequest(preset="Qabthah1")
    b = RunRequest(preset="Qabthah1")
    _apply_mc_dispersions(a, d, trial_seed=1)
    _apply_mc_dispersions(b, d, trial_seed=2)
    assert a.wind_ned != b.wind_ned


# ---------------------------------------------------------------------------
# Wire: live FastAPI TestClient (the real run pipeline)
# ---------------------------------------------------------------------------
@pytest.fixture
def client() -> TestClient:
    return TestClient(create_app())


_TARGET_POSE: Dict[str, Any] = {
    "position_ned": [60.0, 0.0, -1000.0],
    "velocity_ned": [0.0, 0.0, 0.0],
    "moving": False,
}


@functools.lru_cache(maxsize=1)
def _designed_control_params() -> Dict[str, Any]:
    d = controls_design.design_three_loop("Qabthah1")
    return {
        "three_loop_k_a": d.k_a, "three_loop_k_q": d.k_q,
        "three_loop_k_d": d.k_d, "three_loop_k_roll": d.k_roll,
        "three_loop_moment_max": list(d.moment_max),
    }


def _run(**overrides: Any) -> Dict[str, Any]:
    base: Dict[str, Any] = {
        "preset": "Qabthah1",
        "dt": 0.01,
        "duration": 12.0,
        "stop_on_ground_impact": True,
        "guidance_backend": "pn",
        "control_backend": "three-loop",
        "allocation_backend": "fins",
        "guidance_params": {"pn_gain": 4.0},
        "control_params": dict(_designed_control_params()),
        "target_pose": dict(_TARGET_POSE),
    }
    base.update(overrides)
    return base


def _body(run: Dict[str, Any], **extra: Any) -> Dict[str, Any]:
    payload: Dict[str, Any] = {"run": run, "n_runs": 24, "base_seed": 42}
    payload.update(extra)
    return payload


def test_physical_dispersion_alone_produces_sigma(client: TestClient) -> None:
    """Wind + launch-angle scatter (NO seeker noise) ⇒ a real physical CEP."""
    r = client.post("/api/runs/montecarlo", json=_body(
        _run(),
        dispersions={"wind_sigma_mps": 15.0, "launch_pitch_sigma_deg": 2.0},
    ))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["noise_configured"] is False           # no seeker noise
    assert set(body["dispersions_applied"]) == {"wind", "launch_pitch"}
    assert body["note"] is None                         # physical dispersion is active
    assert body["miss_std_m"] is not None and body["miss_std_m"] > 0.0
    assert len({round(x, 6) for x in body["per_run_miss_m"] if x is not None}) > 1


def test_aero_drag_dispersion_alone_produces_sigma(client: TestClient) -> None:
    """Drag scatter (ca_multiplier) alone ⇒ a real CEP, no override needed."""
    r = client.post("/api/runs/montecarlo", json=_body(
        _run(),
        dispersions={"aero_drag_pct": 20.0},
    ))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["dispersions_applied"] == ["aero_drag"]
    assert body["note"] is None
    assert body["miss_std_m"] is not None and body["miss_std_m"] > 0.0


def test_dispersions_applied_reported(client: TestClient) -> None:
    r = client.post("/api/runs/montecarlo", json=_body(
        _run(), n_runs=6,
        dispersions={"launch_heading_sigma_deg": 3.0},
    ))
    assert r.status_code == 200, r.text
    assert r.json()["dispersions_applied"] == ["launch_heading"]


def test_mass_dispersion_skipped_without_override_disclosed(client: TestClient) -> None:
    r = client.post("/api/runs/montecarlo", json=_body(
        _run(), n_runs=6,
        dispersions={"mass_sigma_pct": 10.0},
    ))
    assert r.status_code == 200, r.text
    body = r.json()
    assert "mass" not in body["dispersions_applied"]
    assert body["note"] is not None and "SKIPPED" in body["note"]


def test_physical_dispersion_deterministic(client: TestClient) -> None:
    payload = _body(_run(), n_runs=10, dispersions={"wind_sigma_mps": 12.0,
                                                    "launch_pitch_sigma_deg": 1.5})
    a = client.post("/api/runs/montecarlo", json=payload).json()
    b = client.post("/api/runs/montecarlo", json=payload).json()
    assert a["per_run_miss_m"] == b["per_run_miss_m"]
    assert a["miss_std_m"] == b["miss_std_m"]


def test_no_dispersions_field_is_backward_compatible(client: TestClient) -> None:
    # dispersions omitted + no seeker noise ⇒ degenerate (existing behaviour).
    r = client.post("/api/runs/montecarlo", json=_body(_run(), n_runs=6))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["dispersions_applied"] == []
    assert body["note"] is not None and "deterministic" in body["note"]
    assert body["miss_std_m"] < 1e-6
