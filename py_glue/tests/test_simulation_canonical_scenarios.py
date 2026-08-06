"""Canonical design-simulation scenarios.

These tests call the FastAPI-registered ``/api/runs`` endpoint function
directly with a ``RunRequest``. The local TestClient/ASGI threadpool hangs
before dispatch in this workspace, while the handler itself completes; this
keeps the same backend run implementation under test without transport noise.

They intentionally prove simulation behavior only. ``RunRequest`` is not a
flight payload; qualified-package execution equivalence is tested separately.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Callable

import pytest

from m13_py.server import catalog_integrity, presets, rockets
from m13_py.server.app import create_app
from m13_py.server.schemas import RunRequest, RunResponse

RunEndpoint = Callable[[RunRequest], RunResponse]


def _seal_current_catalog(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    manifest_path = tmp_path / "catalog_manifest.json"
    monkeypatch.setenv("JIHAD_CATALOG_MANIFEST_PATH", str(manifest_path))
    catalog_integrity.write_manifest(
        catalog_integrity.compute_catalog_manifest(),
        manifest_path,
    )
    catalog_integrity.reset_runtime_verifier_for_tests()
    rockets._invalidate_cache()
    presets._invalidate_cache()


@pytest.fixture
def run_endpoint(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> RunEndpoint:
    _seal_current_catalog(monkeypatch, tmp_path)
    try:
        app = create_app()
        return next(
            route.endpoint
            for route in app.routes
            if getattr(route, "path", None) == "/api/runs"
            and "POST" in getattr(route, "methods", set())
        )
    finally:
        catalog_integrity.reset_runtime_verifier_for_tests()


def _assert_history(body: dict[str, Any]) -> None:
    history = body.get("history") or []
    assert history, "run returned no history"
    assert (body.get("steps") or 0) > 0


def _run(run_endpoint: RunEndpoint, payload: dict[str, Any]) -> dict[str, Any]:
    response = run_endpoint(RunRequest(**payload))
    return response.model_dump(mode="json")


def test_aim9_lite_seeker_homing(run_endpoint: RunEndpoint) -> None:
    payload: dict[str, Any] = {
        "preset": "aim9_lite",
        "integration_frame": "flat_ned",
        "dt": 0.005,
        "duration": 0.8,
        "history_min_dt": 0.02,
        "stop_on_ground_impact": False,
        "launch_mode": {
            "mode": "air",
            "carrier_altitude_m": 6000.0,
            "carrier_speed_mps": 250.0,
            "carrier_pitch_deg": 0.0,
        },
        "navigation_backend": "ekf15",
        "guidance_backend": "pn",
        "control_backend": "pid-cascade",
        "allocation_backend": "fins",
        "target_pose": {
            "position_ned": [1000.0, 180.0, -6100.0],
            "velocity_ned": [0.0, 0.0, 0.0],
            "moving": False,
        },
        "guidance_params": {"pn_gain": 5.0, "accel_cmd_max": 80.0},
        "seeker_override": {
            "kind": "IR",
            "fov_half_angle_rad": 1.2,
            "min_range_m": 0.0,
            "max_range_m": 20_000.0,
            "snr_threshold_db": 0.0,
            "snr_saturation_db": 20.0,
            "reference_range_m": 1000.0,
            "nominal_snr_db": 30.0,
            "range_snr_exponent": 2.0,
        },
    }

    body = _run(run_endpoint, payload)
    _assert_history(body)
    assert body["seeker"]["kind"] == "IR"
    assert body["seeker"]["measurements_total"] == len(body["history"])
    assert body.get("miss") is not None


def test_lrasm_cruise_autothrottle(run_endpoint: RunEndpoint) -> None:
    payload: dict[str, Any] = {
        "preset": "lrasm_lite",
        "integration_frame": "flat_ned",
        "dt": 0.02,
        "duration": 1.2,
        "history_min_dt": 0.05,
        "stop_on_ground_impact": False,
        "mission_type": "cruise",
        "launch_mode": {
            "mode": "air",
            "carrier_altitude_m": 9000.0,
            "carrier_speed_mps": 240.0,
            "carrier_pitch_deg": 0.0,
        },
        "navigation_backend": "ekf15",
        "guidance_backend": "cruise",
        "control_backend": "three-loop",
        "allocation_backend": "fins",
        "target_pose": {
            "position_ned": [6000.0, 0.0, -50.0],
            "velocity_ned": [0.0, 0.0, 0.0],
            "moving": False,
        },
        "guidance_params": {
            "cruise_altitude_m": 8500.0,
            "sea_skim_altitude_m": 60.0,
            "accel_cmd_max": 55.0,
        },
        "propulsion_override": {
            "kind": "turbofan",
            "propellant_mass_kg": 60.0,
            "airbreathing": {
                "name": "canonical_lrasm_fan",
                "max_thrust_n": 12_000.0,
                "idle_throttle": 0.15,
                "ram_max": 2.5,
            },
        },
        "autothrottle": {
            "enabled": True,
            "target_mach": 0.82,
            "kp": 2.4,
            "ki": 0.5,
            "throttle_min": 0.12,
            "throttle_max": 0.9,
            "deadband_mach": 0.01,
        },
    }

    body = _run(run_endpoint, payload)
    _assert_history(body)
    assert body["propulsion"]["kind"] == "turbofan"
    assert "rule-18-autothrottle-propulsion" not in {
        w["rule"] for w in (body.get("warnings") or [])
    }


def test_glide_dart_lift_drag(run_endpoint: RunEndpoint) -> None:
    payload: dict[str, Any] = {
        "preset": "dart_lite",
        "integration_frame": "flat_ned",
        "dt": 0.02,
        "duration": 1.2,
        "history_min_dt": 0.05,
        "stop_on_ground_impact": False,
        "mission_type": "glide",
        "launch_mode": {
            "mode": "air",
            "carrier_altitude_m": 12_000.0,
            "carrier_speed_mps": 900.0,
            "carrier_pitch_deg": -5.0,
        },
        "navigation_backend": "ekf15",
        "guidance_backend": "glide",
        "control_backend": "pid-cascade",
        "allocation_backend": "fins",
        "target_pose": {
            "position_ned": [10_000.0, 0.0, 0.0],
            "velocity_ned": [0.0, 0.0, 0.0],
            "moving": False,
        },
        "guidance_params": {
            "lift_drag_ratio": 8.0,
            "accel_cmd_max": 90.0,
        },
    }

    body = _run(run_endpoint, payload)
    _assert_history(body)
    assert body.get("max_altitude", 0.0) >= 11_000.0
