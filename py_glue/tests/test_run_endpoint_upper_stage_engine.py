"""Rule #31 — Wire-level regression: upper-stage liquid/hybrid engine pre-bake.

Until this fix, upper-stage (idx > 0) liquid/hybrid engines were
approximated as scalar trapezoidal thrust curves on the `stages_override`
path. Stage 0 used the separate `propulsion_override` field for a real
C++ LiquidEngine / HybridEngine pre-bake, but upper stages had no
equivalent wire.

Now `StageOverrideSpec.propulsion_spec` carries the full engine spec
for non-solid upper stages, and `_apply_stage_overrides` pre-bakes a
real engine curve (same code path as the stage-0 `_build_propulsion`
override) instead of the scalar trapezoid.

@req SR-DSN-UPPER-ENGINE-WIRE-001 Rule #31
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from m13_py.server.app import create_app


@pytest.fixture
def client() -> TestClient:
    return TestClient(create_app())


def _two_stage_liquid_sustainer() -> dict:
    return {
        "preset": "single_stage_tactical",
        "dt": 0.01,
        "duration": 15.0,
        "stop_on_ground_impact": True,
        "stages_override": [
            {
                "name": "Booster",
                "mass_dry_kg": 50.0,
                "mass_propellant_kg": 150.0,
                "burn_time_s": 5.0,
                "nominal_thrust_n": 8000.0,
                "isp_s": 240.0,
                "separation_trigger": "Burnout",
            },
            {
                "name": "Sustainer",
                "mass_dry_kg": 20.0,
                "mass_propellant_kg": 40.0,
                "burn_time_s": 12.0,
                "nominal_thrust_n": 2000.0,
                "isp_s": 300.0,
                "separation_trigger": "Burnout",
                "propulsion_spec": {
                    "name": "Sustainer",
                    "kind": "liquid",
                    "dry_mass_kg": 20.0,
                    "propellant_mass_kg": 40.0,
                    "liquid": {
                        "name": "SustainerEngine",
                        "mode": "pressure_fed",
                        "nominal_thrust_sl_N": 1800.0,
                        "nominal_thrust_vac_N": 2000.0,
                        "isp_sl_s": 270.0,
                        "isp_vac_s": 300.0,
                        "chamber_pressure_Pa": 3000000.0,
                        "nozzle_expansion_ratio": 15.0,
                        "mixture_ratio": 2.5,
                        "throttle": 1.0,
                    },
                },
            },
        ],
    }


class TestUpperStageEnginePrebake:
    def test_liquid_sustainer_accepted(self, client: TestClient) -> None:
        r = client.post("/api/runs", json=_two_stage_liquid_sustainer())
        assert r.status_code == 200, r.text

    def test_without_propulsion_spec_still_works(self, client: TestClient) -> None:
        payload = _two_stage_liquid_sustainer()
        del payload["stages_override"][1]["propulsion_spec"]
        r = client.post("/api/runs", json=payload)
        assert r.status_code == 200, r.text

    def test_solid_sustainer_ignores_propulsion_spec(self, client: TestClient) -> None:
        payload = _two_stage_liquid_sustainer()
        payload["stages_override"][1]["propulsion_spec"] = {
            "name": "SolidSustainer",
            "kind": "solid",
            "dry_mass_kg": 20.0,
            "propellant_mass_kg": 40.0,
            "solid": {
                "nominal_thrust_N": 3000.0,
                "isp_s": 250.0,
                "burn_time_s": 10.0,
            },
        }
        r = client.post("/api/runs", json=payload)
        assert r.status_code == 200, r.text
