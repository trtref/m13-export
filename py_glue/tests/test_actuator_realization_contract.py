"""Allocator command → simulator-plant realization contract.

These tests close the founding silent-nullification cases: TVC commands with
no thrust-plant consumer, RCS pulse-vector/model-size drift, and an active GNC
chain paired with the passive ballistic allocator.
"""
from __future__ import annotations

from fastapi.testclient import TestClient
import pytest

from m13_py.server.actuator_realization import assess_allocation_realization
from m13_py.server.algorithm_registry import _raw_to_entries
from m13_py.server.app import create_app
from m13_py.server.schemas import RunRequest


def _rcs_override(count: int = 6) -> dict:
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
            for name, direction, position in axes[:count]
        ],
        "config": {
            "tank_volume_m3": 0.003,
            "tank_temperature_K": 293.15,
            "regulator_pressure_Pa": 2.0e6,
            "shutoff_pressure_Pa": 0.5e6,
            "gamma_adiabatic": 1.0,
        },
        "initial_propellant_mass_kg": 0.5,
    }


def _active_body(**overrides: object) -> dict:
    body: dict = {
        "preset": "Qabthah1",
        "integration_frame": "flat_ned",
        "dt": 0.01,
        "duration": 2.0,
        "history_min_dt": 0.02,
        "stop_on_ground_impact": False,
        "launch_pitch_deg": 60.0,
        "initial_speed_m_s": 30.0,
        "navigation_backend": "truth",
        "guidance_backend": "pn",
        "control_backend": "three-loop",
        "allocation_backend": "fins",
        "target_pose": {"position_ned": [5000.0, 500.0, -500.0]},
    }
    body.update(overrides)
    return body


def _realization_warnings(response_body: dict) -> list[dict]:
    return [
        warning
        for warning in response_body.get("warnings", [])
        if warning.get("rule") == "rule-111-actuator-realization"
    ]


def test_static_realization_truth_covers_every_production_allocator() -> None:
    assert assess_allocation_realization("fins").status == "fully_realized"
    assert assess_allocation_realization("tvc").unbacked_channels == ("tvc",)
    assert assess_allocation_realization("rcs").status == "unrealized"
    assert assess_allocation_realization(
        "rcs", rcs_model_attached=True
    ).status == "fully_realized"
    blended = assess_allocation_realization(
        "blended", rcs_model_attached=True
    )
    assert blended.configured_channels == ("fins", "rcs")
    assert blended.plant_backed_channels == ("fins", "rcs")
    assert assess_allocation_realization("ballistic-passthrough").status == "passive"


@pytest.mark.parametrize(
    "backend",
    ["ballistic-passthrough", "fins", "tvc", "rcs", "blended"],
)
def test_legacy_registry_fallback_preserves_realization_contract(
    backend: str,
) -> None:
    raw = {
        "id": backend,
        "display_name": backend,
        "description": "",
        "reference": "",
        "dal": "B",
        "availability": "available",
        "required_capabilities": [],
        "applicable_phases": [],
        "param_schema": {},
    }
    [entry] = _raw_to_entries("allocation", [raw])
    truth = assess_allocation_realization(backend)
    assert entry.allocation_configured_channels == list(
        truth.configured_channels
    )
    assert entry.allocation_passive is (truth.status == "passive")
    assert entry.allocation_requires_rcs_model is (backend in {"rcs", "blended"})
    assert entry.allocation_unavailable_reason == (
        truth.reason if backend == "tvc" else None
    )


@pytest.mark.parametrize("backend", ["rcs", "blended"])
def test_rcs_allocator_requires_an_exact_six_thruster_plant(backend: str) -> None:
    # Missing backing is a disclosed sandbox gap (strict preflight rejects it),
    # while an attached model with the wrong command-vector size is malformed.
    assert RunRequest(preset="Qabthah1", allocation_backend=backend).rcs_override is None
    with pytest.raises(ValueError, match="exactly 6 RCS thrusters"):
        RunRequest(
            preset="Qabthah1",
            allocation_backend=backend,
            rcs_override=_rcs_override(4),
        )
    accepted = RunRequest(
        preset="Qabthah1",
        allocation_backend=backend,
        rcs_override=_rcs_override(6),
    )
    assert len(accepted.rcs_override.thrusters) == 6  # type: ignore[union-attr]


@pytest.mark.parametrize("backend", ["rcs", "blended"])
def test_missing_rcs_plant_is_blocked_in_strict_mode(
    client: TestClient, backend: str
) -> None:
    response = client.post(
        "/api/runs",
        json=_active_body(
            allocation_backend=backend,
            strict_physics_check=True,
        ),
    )
    assert response.status_code == 422, response.text
    assert "rule-111-actuator-realization" in response.text


@pytest.fixture(scope="module")
def client() -> TestClient:
    return TestClient(create_app())


def test_tvc_is_blocked_in_strict_and_disclosed_in_sandbox(client: TestClient) -> None:
    strict = client.post(
        "/api/runs",
        json=_active_body(allocation_backend="tvc", strict_physics_check=True),
    )
    assert strict.status_code == 422, strict.text
    assert "rule-111-actuator-realization" in strict.text

    sandbox = client.post(
        "/api/runs",
        json=_active_body(allocation_backend="tvc", strict_physics_check=False),
    )
    assert sandbox.status_code == 200, sandbox.text
    body = sandbox.json()
    assert _realization_warnings(body)
    realized = body["run_snapshot"]["gnc_execution"]["actuator_realization"]
    assert realized["status"] == "unrealized"
    assert realized["configured_channels"] == ["tvc"]
    assert realized["plant_backed_channels"] == []
    health = {
        node["subsystem"]: node
        for node in body["subsystem_health"]["nodes"]
    }
    assert health["allocation"]["reason_code"] == "allocator_channel_not_plant_backed"
    assert health["actuation"]["status"] == "unavailable"


def test_active_ballistic_allocator_is_blocked_in_strict(client: TestClient) -> None:
    response = client.post(
        "/api/runs",
        json=_active_body(
            allocation_backend="ballistic-passthrough",
            strict_physics_check=True,
        ),
    )
    assert response.status_code == 422, response.text
    assert "every steering moment is discarded" in response.text


def test_allocator_a_b_a_is_deterministic_and_b_is_explicitly_passive(
    client: TestClient,
) -> None:
    a_request = _active_body(strict_physics_check=True)
    a1 = client.post("/api/runs", json=a_request)
    b = client.post(
        "/api/runs",
        json=_active_body(
            allocation_backend="ballistic-passthrough",
            strict_physics_check=False,
        ),
    )
    a2 = client.post("/api/runs", json=a_request)
    assert a1.status_code == a2.status_code == b.status_code == 200
    assert a1.json()["history"] == a2.json()["history"]
    assert a1.json()["history"] != b.json()["history"]
    assert _realization_warnings(b.json())
    realization = b.json()["run_snapshot"]["gnc_execution"]["actuator_realization"]
    assert realization["status"] == "passive"
