"""three-loop autopilot tuning wire-through (J-R7.CH7.14).

Closes the Gap-1 / Layer-3 wiring: before this slice, picking
``control_backend="three-loop"`` silently used the generic C++
``ThreeLoopAutopilotParams()`` (moment_max={0.5,5,5} N·m — the evidenced
homing cap). These tests lock:

  1. factory APPLIES each supplied field onto the C++ params struct;
  2. an all-None ControlParams is bit-exact with the C++ default (Rule #20);
  3. the schema validator rejects malformed moment_max (Rule #32);
  4. WIRE-LEVEL via FastAPI TestClient (not mocked, Rule #14/#29): raising
     moment_max through /api/runs increases the missile's steering authority.

@req SR-CTL-WIRE-PARAMS-001
"""
from __future__ import annotations

import math

import pytest
from fastapi.testclient import TestClient

import m13_py
from m13_py.server import gnc_factories
from m13_py.server.app import create_app
from m13_py.server.schemas import ControlParams


# C++ ThreeLoopAutopilotParams canonical defaults (three_loop_autopilot.hpp).
_DEF_K_A = 1.0
_DEF_K_Q = 1.0
_DEF_K_D = 0.5
_DEF_K_ROLL = 0.05
_DEF_MOMENT_MAX = [0.5, 5.0, 5.0]


def _fresh_cfg():
    return m13_py.gnc.ThreeLoopAutopilotParams()


# ---------------------------------------------------------------------------
# 1. factory APPLIES supplied fields
# ---------------------------------------------------------------------------
class TestFactoryApply:
    def test_applies_all_fields(self):
        cfg = _fresh_cfg()
        params = ControlParams(
            three_loop_k_a=3.0,
            three_loop_k_q=4.0,
            three_loop_k_d=1.5,
            three_loop_k_roll=0.2,
            three_loop_moment_max=[20.0, 200.0, 250.0],
        )
        gnc_factories._apply_three_loop_gains(cfg, params)
        assert cfg.K_a == pytest.approx(3.0)
        assert cfg.K_q == pytest.approx(4.0)
        assert cfg.K_d == pytest.approx(1.5)
        assert cfg.K_roll == pytest.approx(0.2)
        mm = list(cfg.moment_max)
        assert mm == pytest.approx([20.0, 200.0, 250.0])

    def test_partial_leaves_others_default(self):
        cfg = _fresh_cfg()
        # Only moment_max supplied — gains keep C++ defaults.
        gnc_factories._apply_three_loop_gains(
            cfg, ControlParams(three_loop_moment_max=[50.0, 500.0, 500.0])
        )
        assert cfg.K_a == pytest.approx(_DEF_K_A)
        assert cfg.K_q == pytest.approx(_DEF_K_Q)
        assert cfg.K_d == pytest.approx(_DEF_K_D)
        assert cfg.K_roll == pytest.approx(_DEF_K_ROLL)
        assert list(cfg.moment_max) == pytest.approx([50.0, 500.0, 500.0])

    def test_build_autopilot_backend_three_loop_accepts_params(self):
        # Smoke: the factory entry actually threads params through.
        ap = gnc_factories.build_autopilot_backend(
            "three-loop",
            dt=0.01,
            params=ControlParams(three_loop_moment_max=[30.0, 300.0, 300.0]),
        )
        assert ap is not None
        name = ap.name() if callable(ap.name) else ap.name
        assert name == "three-loop"


# ---------------------------------------------------------------------------
# 2. all-None is bit-exact with C++ defaults (Rule #20)
# ---------------------------------------------------------------------------
class TestBitExactDefault:
    def test_none_params_no_op(self):
        cfg = _fresh_cfg()
        gnc_factories._apply_three_loop_gains(cfg, None)
        assert cfg.K_a == pytest.approx(_DEF_K_A)
        assert list(cfg.moment_max) == pytest.approx(_DEF_MOMENT_MAX)

    def test_empty_control_params_no_op(self):
        cfg = _fresh_cfg()
        gnc_factories._apply_three_loop_gains(cfg, ControlParams())
        assert cfg.K_a == pytest.approx(_DEF_K_A)
        assert cfg.K_q == pytest.approx(_DEF_K_Q)
        assert cfg.K_d == pytest.approx(_DEF_K_D)
        assert cfg.K_roll == pytest.approx(_DEF_K_ROLL)
        assert list(cfg.moment_max) == pytest.approx(_DEF_MOMENT_MAX)


# ---------------------------------------------------------------------------
# 3. validator rejects malformed moment_max (Rule #32)
# ---------------------------------------------------------------------------
class TestValidator:
    @pytest.mark.parametrize(
        "bad",
        [
            [1.0, 2.0],            # wrong length
            [1.0, 2.0, 3.0, 4.0],  # wrong length
            [1.0, -2.0, 3.0],      # negative
            [1.0, 0.0, 3.0],       # zero
            [1.0, math.inf, 3.0],  # non-finite
            [1.0, float("nan"), 3.0],
            [1.0, 2.0, 2.0e7],     # over Rule #32 envelope (cap 1e7)
        ],
    )
    def test_rejects_bad_moment_max(self, bad):
        with pytest.raises(Exception):
            ControlParams(three_loop_moment_max=bad)

    def test_accepts_well_formed(self):
        p = ControlParams(three_loop_moment_max=[0.5, 200.0, 200.0])
        assert p.three_loop_moment_max == [0.5, 200.0, 200.0]


# ---------------------------------------------------------------------------
# 4. WIRE-LEVEL: moment_max reaches the sim and raises steering authority
#    (FastAPI TestClient — not mocked. Rule #14 + Rule #29 essential #4.)
# ---------------------------------------------------------------------------
def _max_x(client: TestClient, control_params=None) -> float:
    body = {
        "preset": "Qabthah1",
        "dt": 0.01,
        "duration": 6.0,
        "stop_on_ground_impact": True,
        "guidance_backend": "pn",
        "control_backend": "three-loop",
        "allocation_backend": "fins",
        "target_pose": {
            "position_ned": [80.0, 0.0, -400.0],
            "velocity_ned": [0.0, 0.0, 0.0],
            "moving": False,
        },
    }
    if control_params is not None:
        body["control_params"] = control_params
    resp = client.post("/api/runs", json=body)
    assert resp.status_code == 200, resp.text
    hist = resp.json().get("history", [])
    assert hist, "run produced no history"
    return max(s["pos_ned"][0] for s in hist)


class TestWireLevel:
    @pytest.fixture(scope="class")
    def client(self):
        return TestClient(create_app())

    def test_raising_moment_max_increases_authority(self, client):
        # The generic {0.5,5,5} default pins commanded moment at ±5 N·m and
        # throttles homing (max_x stays a sliver). Lifting the cap lets the
        # autopilot steer harder — the homing Layer-3 lever.
        base = _max_x(client, None)
        raised = _max_x(client, {"three_loop_moment_max": [50.0, 500.0, 500.0]})
        assert raised > base + 1.0, (
            f"moment_max wire-through had no effect: base={base:.2f} "
            f"raised={raised:.2f} (expected raised >> base)"
        )

    def test_gain_change_reaches_sim(self, client):
        # A different K_a must change the trajectory (proves the gain — not
        # just moment_max — threads through the factory to the C++ autopilot).
        base = _max_x(client, {"three_loop_moment_max": [50.0, 500.0, 500.0]})
        tuned = _max_x(
            client,
            {
                "three_loop_moment_max": [50.0, 500.0, 500.0],
                "three_loop_k_a": 3.0,
            },
        )
        assert abs(tuned - base) > 1.0, (
            f"K_a wire-through had no effect: base={base:.2f} tuned={tuned:.2f}"
        )

    def test_bad_moment_max_rejected_422(self, client):
        body = {
            "preset": "Qabthah1",
            "dt": 0.01,
            "duration": 2.0,
            "guidance_backend": "pn",
            "control_backend": "three-loop",
            "allocation_backend": "fins",
            "control_params": {"three_loop_moment_max": [1.0, -2.0, 3.0]},
        }
        resp = client.post("/api/runs", json=body)
        assert resp.status_code == 422, resp.text
