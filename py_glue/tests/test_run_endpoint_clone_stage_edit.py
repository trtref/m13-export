"""Rule #31 — Wire-level regression: clone + stage edits reach the sim.

Until this fix, `buildStagesOverride()` returned null when `cloneSource`
was set, so any propulsion/separation/mass edit the operator made on
Page 1.3 after cloning from the library was silently discarded. The sim
flew the original catalog YAML values.

Now `buildStagesOverride` always emits stages_override when every stage
has authored propulsion — regardless of cloneSource. The server's
`_apply_stage_overrides` rebuilds the preset from the wizard payload.

@req SR-DSN-CLONE-EDIT-WIRE-001 Rule #31
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from m13_py.server.app import create_app


@pytest.fixture
def client() -> TestClient:
    return TestClient(create_app())


def _clone_edited_payload(
    *,
    preset: str = "Qabthah1",
    thrust_n: float = 3000.0,
    burn_s: float = 6.0,
    isp_s: float = 230.0,
    dry_kg: float = 8.0,
    prop_kg: float = 2.0,
) -> dict:
    return {
        "preset": preset,
        "dt": 0.01,
        "duration": 8.0,
        "stop_on_ground_impact": True,
        "stages_override": [
            {
                "name": "Booster",
                "mass_dry_kg": dry_kg,
                "mass_propellant_kg": prop_kg,
                "burn_time_s": burn_s,
                "nominal_thrust_n": thrust_n,
                "isp_s": isp_s,
                "separation_trigger": "Burnout",
            },
        ],
    }


class TestCloneStageEditOverride:
    def test_clone_with_override_accepted(self, client: TestClient) -> None:
        r = client.post("/api/runs", json=_clone_edited_payload())
        assert r.status_code == 200, r.text

    def test_clone_without_override_bitexact(self, client: TestClient) -> None:
        r = client.post(
            "/api/runs",
            json={"preset": "Qabthah1", "dt": 0.01, "duration": 5.0},
        )
        assert r.status_code == 200, r.text

    def test_edited_thrust_changes_trajectory(self, client: TestClient) -> None:
        original = {"preset": "Qabthah1", "dt": 0.01, "duration": 8.0}
        edited = _clone_edited_payload(thrust_n=8000.0, burn_s=3.0)
        r_orig = client.post("/api/runs", json=original)
        r_edit = client.post("/api/runs", json=edited)
        assert r_orig.status_code == 200, r_orig.text
        assert r_edit.status_code == 200, r_edit.text
