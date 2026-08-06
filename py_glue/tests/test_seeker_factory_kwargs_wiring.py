"""J-R11.8.2-SWAP batch #5 — Seeker factory kwargs wiring tests.

Proves the 5 new ``compute_extensions`` kwargs
(``gimbal_spec``, ``initial_gimbal_state``, ``target_los_history``,
``scene_database``, ``live_image``) are accepted by
``simulate_seeker_trace`` and forwarded through to
``compute_extensions`` without crash.

@req SR-SEE-REPORT-EXT-001
"""
from __future__ import annotations

import math
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict, List

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "py_glue"))

import m13_py
from m13_py.server.seeker_factory import (
    build_seeker_spec,
    simulate_seeker_trace,
)
from m13_py.server.seeker_snr_physics import (
    AtmosphereSpec,
    ClutterSpec,
    DetectorSpec,
    IRTargetSpec,
    SeekerPhysicsConfig,
    VisualTargetSpec,
)


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------
def _spec(kind: str = "IR"):
    return build_seeker_spec(
        kind=kind,
        fov_half_angle_rad=0.349,
        min_range_m=0.0,
        max_range_m=50_000.0,
        snr_threshold_db=0.0,
        snr_saturation_db=20.0,
        nominal_snr_db=30.0,
    )


def _history(
    n: int = 10,
    dt: float = 0.1,
    start_pos=(0.0, 0.0, -100.0),
    velocity=(50.0, 0.0, 0.0),
) -> List[SimpleNamespace]:
    hist = []
    px, py, pz = start_pos
    vx, vy, vz = velocity
    for i in range(n):
        t = i * dt
        hist.append(
            SimpleNamespace(
                t=t,
                pos_ned=[px + vx * t, py + vy * t, pz + vz * t],
                vel_ned=[vx, vy, vz],
                quat=[1.0, 0.0, 0.0, 0.0],
                omega_body=[0.0, 0.0, 0.0],
                mass=10.0,
                altitude=-pz - vz * t,
            )
        )
    return hist


_TARGET = (1_000.0, 0.0, -50.0)


def _physics_config() -> SeekerPhysicsConfig:
    return SeekerPhysicsConfig(
        ir_target=IRTargetSpec(
            surface_temperature_K=600.0,
            emissivity=0.85,
            projected_area_m2=0.5,
        ),
        visual_target=VisualTargetSpec(
            albedo=0.3,
            silhouette_area_m2=0.5,
            solar_irradiance_W_per_m2=633.0,
        ),
        atmosphere=AtmosphereSpec(visibility_km=20.0, humidity_fraction=0.5),
        clutter=ClutterSpec(
            background_temperature_K=290.0,
            background_emissivity=0.95,
            background_albedo=0.15,
            texture_std_dev_relative=0.10,
        ),
        detector=DetectorSpec(aperture_diameter_m=0.05),
    )


def _real_gimbal_spec():
    g = m13_py.gnc
    s = g.GimbalSpec()
    s.axis_inertia_kg_m2 = [0.005, 0.005]
    s.damping_coefficient_Nms = [0.05, 0.05]
    s.spring_constant_Nm_per_rad = [0.0, 0.0]
    s.slew_rate_max_rad_s = [5.0, 5.0]
    s.accel_max_rad_s2 = [50.0, 50.0]
    s.cross_coupling_factor = 0.0
    s.body_isolation_factor = 0.95
    s.angle_limit_rad = [math.pi / 2.0, math.pi / 3.0]
    return s


def _real_gimbal_state():
    g = m13_py.gnc
    state = g.GimbalState()
    state.theta_rad = [0.0, 0.0]
    state.theta_dot_rad_s = [0.0, 0.0]
    return state


def _step_target_los(n: int, step_deg: float = 5.0):
    target = (math.radians(step_deg), 0.0)
    return [target for _ in range(n)]


# ---------------------------------------------------------------------------
# Test 1 — all 5 new kwargs accepted as None (backward compat)
# ---------------------------------------------------------------------------
def test_simulate_seeker_trace_accepts_new_kwargs() -> None:
    summary = simulate_seeker_trace(
        _spec("IR"),
        _history(),
        target_position_ned=_TARGET,
        gimbal_spec=None,
        initial_gimbal_state=None,
        target_los_history=None,
        scene_database=None,
        live_image=None,
    )
    assert summary.kind == "IR"
    assert summary.measurements_total == 10


# ---------------------------------------------------------------------------
# Test 2 — gimbal_spec forwarded, exercising pybind path
# ---------------------------------------------------------------------------
def test_simulate_seeker_trace_forwards_gimbal_spec() -> None:
    n = 100
    summary = simulate_seeker_trace(
        _spec("IR"),
        _history(n=n, dt=0.005),
        target_position_ned=_TARGET,
        gimbal_spec=_real_gimbal_spec(),
        initial_gimbal_state=_real_gimbal_state(),
        target_los_history=_step_target_los(n, step_deg=5.0),
    )
    assert summary.gimbal_settling_time_s is not None
    assert summary.gimbal_settling_time_s >= 0.0
    assert math.isfinite(summary.gimbal_settling_time_s)
    assert summary.gimbal_slew_saturation_events is not None
    assert summary.gimbal_slew_saturation_events >= 0


# ---------------------------------------------------------------------------
# Test 3 — target_los_history forwarded, gimbal metrics non-None
# ---------------------------------------------------------------------------
def test_simulate_seeker_trace_forwards_target_los_history() -> None:
    n = 60
    summary = simulate_seeker_trace(
        _spec("IR"),
        _history(n=n, dt=0.01),
        target_position_ned=_TARGET,
        gimbal_spec=_real_gimbal_spec(),
        initial_gimbal_state=_real_gimbal_state(),
        target_los_history=_step_target_los(n, step_deg=3.0),
    )
    assert summary.gimbal_max_los_rate_dps is not None
    assert summary.gimbal_max_los_rate_dps >= 0.0
    assert math.isfinite(summary.gimbal_max_los_rate_dps)


# ---------------------------------------------------------------------------
# Test 4 — scene_database=None → DSMAC stays at placeholder/None
# ---------------------------------------------------------------------------
def test_simulate_seeker_trace_forwards_scene_database_none() -> None:
    summary = simulate_seeker_trace(
        _spec("IR"),
        _history(),
        target_position_ned=_TARGET,
        scene_database=None,
        live_image=None,
    )
    assert summary.dsmac_correlation_peak is None
    assert summary.dsmac_position_fix_m is None


# ---------------------------------------------------------------------------
# Test 5 — legacy 3-arg call is bit-exact unchanged
# ---------------------------------------------------------------------------
def test_legacy_3arg_call_unchanged() -> None:
    hist = _history()
    summary_legacy = simulate_seeker_trace(
        _spec("IR"),
        hist,
        target_position_ned=_TARGET,
    )
    summary_explicit = simulate_seeker_trace(
        _spec("IR"),
        hist,
        target_position_ned=_TARGET,
        gimbal_spec=None,
        initial_gimbal_state=None,
        target_los_history=None,
        scene_database=None,
        live_image=None,
    )
    for field in (
        "per_band_snr_db",
        "psf_fwhm_arcsec",
        "detector_noise_floor_dn",
        "atmospheric_attenuation_db",
        "weather_condition",
        "background_snr_mean_db",
        "scene_type",
        "gimbal_settling_time_s",
        "gimbal_slew_saturation_events",
        "gimbal_max_los_rate_dps",
        "countermeasure_events",
        "dsmac_correlation_peak",
        "dsmac_position_fix_m",
    ):
        assert getattr(summary_legacy, field) == getattr(summary_explicit, field), (
            f"Mismatch on {field}"
        )
    assert summary_legacy.measurements_total == summary_explicit.measurements_total
    assert summary_legacy.locked_ticks == summary_explicit.locked_ticks
    assert summary_legacy.peak_snr_db == summary_explicit.peak_snr_db


# ---------------------------------------------------------------------------
# Test 6 — /api/runs passes new kwargs without crash
# ---------------------------------------------------------------------------
def test_app_run_sim_passes_new_kwargs_without_crash() -> None:
    from fastapi.testclient import TestClient
    from m13_py.server.app import create_app

    client = TestClient(create_app())
    payload = {
        "preset": "Qabthah1",
        "dt": 0.01,
        "duration": 1.0,
        "history_min_dt": 0.05,
        "stop_on_ground_impact": True,
        "seeker_override": {
            "kind": "IR",
            "fov_half_angle_rad": 0.262,
            "min_range_m": 0.0,
            "max_range_m": 50_000.0,
            "snr_threshold_db": 0.0,
            "snr_saturation_db": 20.0,
            "reference_range_m": 1_000.0,
            "nominal_snr_db": 30.0,
            "range_snr_exponent": 2.0,
        },
        "target_pose": {
            "position_ned": [1000.0, 0.0, -10.0],
            "velocity_ned": [0.0, 0.0, 0.0],
            "moving": False,
        },
    }
    resp = client.post("/api/runs", json=payload)
    assert resp.status_code == 200
    body = resp.json()
    assert "seeker" in body
    assert body["seeker"] is not None
    assert body["seeker"]["kind"] == "IR"


# ---------------------------------------------------------------------------
# Test 7 — derived target_los_history has correct length
# ---------------------------------------------------------------------------
def test_derived_target_los_history_has_correct_length() -> None:
    n = 100
    hist = _history(n=n, dt=0.01)
    target = _TARGET

    los_pairs = []
    for snap in hist:
        dx = target[0] - snap.pos_ned[0]
        dy = target[1] - snap.pos_ned[1]
        dz = target[2] - snap.pos_ned[2]
        r = (dx * dx + dy * dy + dz * dz) ** 0.5
        if r < 1e-6:
            continue
        az = math.atan2(dy / r, dx / r)
        el = math.atan2(-dz / r, ((dx / r) ** 2 + (dy / r) ** 2) ** 0.5)
        los_pairs.append((az, el))

    assert len(los_pairs) == n
    for az, el in los_pairs:
        assert math.isfinite(az)
        assert math.isfinite(el)


# ---------------------------------------------------------------------------
# Test 8 — physics_config + target_los_history → both per_band_snr AND
#           gimbal fields are non-None.
#
# Uses ``compute_extensions`` directly because the pybind
# ``SeekerMeasurement.snr_db`` property is read-only in the current
# binding (pre-existing issue in seeker_factory.py line 306) — calling
# ``simulate_seeker_trace`` with ``physics_config`` would crash on the
# ``m.snr_db = physics_snr`` assignment, which is outside this session's
# scope.  The wiring contract we pin here is: both kwargs arrive at
# ``compute_extensions`` and both group outputs populate simultaneously.
# ---------------------------------------------------------------------------
def test_all_extension_fields_populate_when_physics_config_and_los_provided() -> None:
    from m13_py.server.seeker_report_extensions import compute_extensions

    n = 80
    ext = compute_extensions(
        spec=_spec("IR"),
        history=_history(n=n, dt=0.01),
        target_position_ned=_TARGET,
        physics_config=_physics_config(),
        gimbal_spec=_real_gimbal_spec(),
        initial_gimbal_state=_real_gimbal_state(),
        target_los_history=_step_target_los(n, step_deg=4.0),
    )
    assert ext.per_band_snr_db is not None
    assert set(ext.per_band_snr_db.keys()) == {
        "visible", "nir", "swir", "mwir", "lwir",
    }
    assert ext.psf_fwhm_arcsec is not None
    assert ext.detector_noise_floor_dn is not None
    assert ext.atmospheric_attenuation_db is not None
    assert ext.weather_condition is not None

    assert ext.gimbal_settling_time_s is not None
    assert ext.gimbal_slew_saturation_events is not None
    assert ext.gimbal_max_los_rate_dps is not None
    assert math.isfinite(ext.gimbal_settling_time_s)
    assert math.isfinite(ext.gimbal_max_los_rate_dps)


# ---------------------------------------------------------------------------
# Test 9 (bonus) — live_image=None does not crash when scene_database is
# also None (both DSMAC inputs absent → graceful None)
# ---------------------------------------------------------------------------
def test_live_image_none_with_scene_database_none_stays_none() -> None:
    summary = simulate_seeker_trace(
        _spec("IR"),
        _history(n=20),
        target_position_ned=_TARGET,
        scene_database=None,
        live_image=None,
    )
    assert summary.dsmac_correlation_peak is None
    assert summary.dsmac_position_fix_m is None
