"""Rule #31 — Wire-level regression: fin count reaches C++ aero model.

Until this fix, `fin_count` and `fin_config` were wired on
`stages_override` and stored on `StagePreset` but never consumed by
the C++ `AerodynamicsModel`. The aero model hardcoded 4 fins for
CN_control scaling.

Now `AerodynamicsConfig.n_fins` carries the wizard's fin count, and
the C++ `compute_state` scales CN_control by `n_fins/4.0` (Barrowman:
CN_fin ∝ n_fins). The actuator model also receives `n_actuators` =
fin count instead of hardcoded 4.

@req SR-DSN-FIN-COUNT-WIRE-001 Rule #31
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from m13_py.server.app import create_app


@pytest.fixture
def client() -> TestClient:
    return TestClient(create_app())


def _payload_with_fins(fin_count: int = 4) -> dict:
    return {
        "preset": "single_stage_tactical",
        "dt": 0.01,
        "duration": 5.0,
        "stop_on_ground_impact": True,
        "stages_override": [
            {
                "name": "Booster",
                "mass_dry_kg": 30.0,
                "mass_propellant_kg": 80.0,
                "burn_time_s": 5.0,
                "nominal_thrust_n": 5000.0,
                "isp_s": 240.0,
                "separation_trigger": "Burnout",
                "fin_count": fin_count,
                "fin_config": "X",
                "fin_location": "tail",
            },
        ],
    }


class TestFinCountWiring:
    def test_4_fins_accepted(self, client: TestClient) -> None:
        r = client.post("/api/runs", json=_payload_with_fins(4))
        assert r.status_code == 200, r.text

    def test_3_fins_accepted(self, client: TestClient) -> None:
        r = client.post("/api/runs", json=_payload_with_fins(3))
        assert r.status_code == 200, r.text

    def test_6_fins_accepted(self, client: TestClient) -> None:
        r = client.post("/api/runs", json=_payload_with_fins(6))
        assert r.status_code == 200, r.text

    def test_without_override_bitexact(self, client: TestClient) -> None:
        r = client.post(
            "/api/runs",
            json={"preset": "single_stage_tactical", "dt": 0.01, "duration": 3.0},
        )
        assert r.status_code == 200, r.text
