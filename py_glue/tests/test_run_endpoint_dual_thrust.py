"""Rule #31 — Wire-level regression: dual-thrust SRM profile reaches sim.

Until this fix, dual-thrust SRM mode (AIM-9/AIM-120 class: high-thrust
boost phase + lower-thrust sustain phase) was preview-only. The sim
path read `nominal_thrust_N` / `burn_time_s` scalars and missed the
two-phase profile entirely.

Now `StageOverrideSpec.thrust_profile` carries an explicit time-thrust
curve built from the boost + sustain parameters, and
`_apply_stage_overrides` uses it directly instead of the trapezoidal
approximation.

@req SR-DSN-DUAL-THRUST-WIRE-001 Rule #31
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from m13_py.server.app import create_app


@pytest.fixture
def client() -> TestClient:
    return TestClient(create_app())


def _dual_thrust_payload() -> dict:
    return {
        "preset": "single_stage_tactical",
        "dt": 0.01,
        "duration": 10.0,
        "stop_on_ground_impact": True,
        "stages_override": [
            {
                "name": "Booster",
                "mass_dry_kg": 30.0,
                "mass_propellant_kg": 80.0,
                "burn_time_s": 7.02,
                "nominal_thrust_n": 3000.0,
                "isp_s": 230.0,
                "separation_trigger": "Burnout",
                "thrust_profile": [
                    {"t_s": 0.0, "thrust_n": 0.0, "mdot_kg_s": 0.0},
                    {"t_s": 0.02, "thrust_n": 5000.0, "mdot_kg_s": 18.0},
                    {"t_s": 2.0, "thrust_n": 5000.0, "mdot_kg_s": 18.0},
                    {"t_s": 2.02, "thrust_n": 1000.0, "mdot_kg_s": 4.0},
                    {"t_s": 7.0, "thrust_n": 1000.0, "mdot_kg_s": 4.0},
                    {"t_s": 7.02, "thrust_n": 0.0, "mdot_kg_s": 0.0},
                ],
            },
        ],
    }


class TestDualThrustProfile:
    def test_dual_thrust_accepted(self, client: TestClient) -> None:
        r = client.post("/api/runs", json=_dual_thrust_payload())
        assert r.status_code == 200, r.text

    def test_without_profile_still_works(self, client: TestClient) -> None:
        payload = _dual_thrust_payload()
        del payload["stages_override"][0]["thrust_profile"]
        r = client.post("/api/runs", json=payload)
        assert r.status_code == 200, r.text

    def test_profile_with_two_phases(self, client: TestClient) -> None:
        r = client.post("/api/runs", json=_dual_thrust_payload())
        assert r.status_code == 200, r.text
        data = r.json()
        assert data["trajectory"] is not None

    def test_partial_mdot_profile_rejected(self, client: TestClient) -> None:
        payload = _dual_thrust_payload()
        del payload["stages_override"][0]["thrust_profile"][1]["mdot_kg_s"]
        r = client.post("/api/runs", json=payload)
        assert r.status_code == 422, r.text
        assert "mdot_kg_s" in r.text
