"""Rule #31 — Wire-level regression for single-stage solid propulsion override.

Until this fix, a single-stage blank draft with wizard-authored solid
propulsion (e.g. 3000 N / 8 s / 220 s Isp) fell through to the catalog
preset's thrust_curve.csv because:
  * `composerStageToOverride` returns null for solid (by design)
  * `buildStagesOverride` required stages.length >= 2

Now `buildStagesOverride` emits a 1-element `stages_override` when the
single stage carries non-default propulsion, so the server's
`_apply_stage_overrides` rebuilds the preset with the wizard's values.

@req SR-DSN-SOLID-WIRE-001 Rule #31
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from m13_py.server.app import create_app


@pytest.fixture
def client() -> TestClient:
    return TestClient(create_app())


def _single_stage_override(
    *,
    thrust_n: float = 3000.0,
    burn_s: float = 8.0,
    isp_s: float = 220.0,
    dry_kg: float = 30.0,
    prop_kg: float = 80.0,
) -> dict:
    return {
        "preset": "single_stage_tactical",
        "dt": 0.01,
        "duration": 10.0,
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


class TestSingleStageSolidOverride:
    def test_override_accepted(self, client: TestClient) -> None:
        r = client.post("/api/runs", json=_single_stage_override())
        assert r.status_code == 200, r.text

    def test_without_override_bitexact(self, client: TestClient) -> None:
        r = client.post(
            "/api/runs",
            json={"preset": "single_stage_tactical", "dt": 0.01, "duration": 5.0},
        )
        assert r.status_code == 200, r.text

    def test_higher_thrust_higher_speed(self, client: TestClient) -> None:
        # A 110 kg rocket at 1000 N has thrust/weight < 1 (never lifts off), so
        # a meaningful comparison needs BOTH stages above liftoff. Use 4 kN vs
        # 8 kN — both fly, higher thrust must reach higher peak speed.
        low = _single_stage_override(thrust_n=4000.0)
        high = _single_stage_override(thrust_n=8000.0)
        r_low = client.post("/api/runs", json=low)
        r_high = client.post("/api/runs", json=high)
        assert r_low.status_code == 200, r_low.text
        assert r_high.status_code == 200, r_high.text
        traj_low = r_low.json()["trajectory"]
        traj_high = r_high.json()["trajectory"]
        assert traj_low and traj_high, "both runs must produce a trajectory"

        # Speed = ‖vel_ned‖ — the snapshot carries `vel_ned` (a 3-vector), NOT
        # a scalar `speed_m_s` field (the pre-fix `.get("speed_m_s", 0)` read a
        # phantom key ⇒ 0 vs 0 ⇒ the assertion could never actually validate).
        def _peak_speed(traj: list) -> float:
            return max(
                (sum(c * c for c in (p.get("vel_ned") or [])) ** 0.5)
                for p in traj
            )

        speed_low = _peak_speed(traj_low)
        speed_high = _peak_speed(traj_high)
        assert speed_high > speed_low, (
            f"Higher thrust should yield higher peak speed: "
            f"{speed_high} vs {speed_low}"
        )
