"""J-R7.37.3 — Wire-level regression: the engagement target reaches the
closed-loop runner so target-seeking guidance backends actually engage.

Closes the Zarchan Ch.2 audit finding F1 (Critical): ``/api/runs`` built
``ClosedLoopRunner`` WITHOUT ``target=``, so every PN-family guidance
selection (PN / APN / optimal-PN / pure-pursuit / CLOS / IGC / bang-bang /
sliding-mode / impact-angle) returned ``MissionMode::Standby`` and the
vehicle flew ballistically — the wizard's guidance choice never reached the
hot path (Rule #16 F12 runtime-reach gap).

The fix:
  * ``gnc_factories.build_target_state`` maps the wire ``TargetPose`` →
    C++ ``TargetState`` (single seam, mirrors the golden generator).
  * ``app.py`` builds the target from ``RunRequest.target_pose`` and hands
    it to ``ClosedLoopRunner(target=...)``.
  * ``_warnings.collect_guidance_target_warnings`` (Rule #13 fail-loud)
    surfaces a ``warn`` when a target-seeking law is picked with no target.

This file proves all three through the live FastAPI TestClient (Rule #14
wire-level — no mocks for the schema seam) plus a focused capture of the
runner's ``target`` kwarg (Rule #16 — the option reaches the hot path).

@req SR-CTL-TB-001 SR-GUI-WIRE-001 SR-DSN-SANDBOX-WARN-004
@req Rule #13 Rule #14 Rule #16
"""
from __future__ import annotations

from typing import Any, Dict

import numpy as np
import pytest
from fastapi.testclient import TestClient

import m13_py
from m13_py.server.app import create_app
from m13_py.server.gnc_factories import (
    TARGET_SEEKING_GUIDANCE_BACKENDS,
    build_target_state,
)
from m13_py.server.schemas import TargetPose


@pytest.fixture
def client() -> TestClient:
    return TestClient(create_app())


# Crossing-target engagement geometry, NED launch frame. Down-range +
# cross-range + altitude so the LOS geometry is fully 3-D.
_TARGET_POSE: Dict[str, Any] = {
    "position_ned": [500.0, 200.0, -50.0],
    "velocity_ned": [0.0, 30.0, 0.0],
    "moving": True,
}


def _payload(**overrides: Any) -> Dict[str, Any]:
    base: Dict[str, Any] = {
        "preset": "Qabthah1",
        "dt": 0.01,
        "duration": 1.0,
        "stop_on_ground_impact": True,
        "guidance_backend": "pn",
        "target_pose": dict(_TARGET_POSE),
    }
    base.update(overrides)
    return base


# =============================================================================
# Unit — the TargetPose → TargetState seam (Rule #23 single source)
# =============================================================================
class TestBuildTargetState:
    def test_maps_all_fields(self) -> None:
        tp = TargetPose(
            position_ned=[500.0, 200.0, -50.0],
            velocity_ned=[0.0, 30.0, 0.0],
            moving=True,
        )
        ts = build_target_state(tp)
        # The PN-family laws Standby unless has_pos_ned_launch is True.
        assert ts.has_pos_ned_launch is True
        np.testing.assert_allclose(ts.pos_ned_launch, [500.0, 200.0, -50.0])
        np.testing.assert_allclose(ts.vel_ned, [0.0, 30.0, 0.0])
        assert ts.moving is True

    def test_static_target_defaults(self) -> None:
        tp = TargetPose(position_ned=[1000.0, 0.0, -10.0])
        ts = build_target_state(tp)
        assert ts.has_pos_ned_launch is True
        np.testing.assert_allclose(ts.vel_ned, [0.0, 0.0, 0.0])
        assert ts.moving is False


# =============================================================================
# Rule #16 — the target reaches the closed-loop runner's hot path
# =============================================================================
class TestTargetReachesRunner:
    def test_target_pose_builds_runner_target(
        self, client: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The pre-fix bug: runner built with no target → PN idles. This
        captures the ``target`` kwarg the endpoint hands to the runner and
        asserts it is a populated TargetState (not None)."""
        captured: Dict[str, Any] = {}
        real_cls = m13_py.sim.ClosedLoopRunner

        def spy(*args: Any, **kwargs: Any) -> Any:
            captured["target"] = kwargs.get("target")
            return real_cls(*args, **kwargs)

        monkeypatch.setattr(m13_py.sim, "ClosedLoopRunner", spy)

        r = client.post("/api/runs", json=_payload())
        assert r.status_code == 200, r.text

        tgt = captured.get("target")
        assert tgt is not None, "endpoint must hand a TargetState to the runner"
        assert tgt.has_pos_ned_launch is True
        np.testing.assert_allclose(tgt.pos_ned_launch, [500.0, 200.0, -50.0])
        np.testing.assert_allclose(tgt.vel_ned, [0.0, 30.0, 0.0])
        assert tgt.moving is True

    def test_no_target_pose_runner_target_is_none(
        self, client: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Legacy bit-exact path: no target_pose ⇒ runner target=None."""
        captured: Dict[str, Any] = {"target": "sentinel"}
        real_cls = m13_py.sim.ClosedLoopRunner

        def spy(*args: Any, **kwargs: Any) -> Any:
            captured["target"] = kwargs.get("target")
            return real_cls(*args, **kwargs)

        monkeypatch.setattr(m13_py.sim, "ClosedLoopRunner", spy)

        r = client.post("/api/runs", json=_payload(target_pose=None))
        assert r.status_code == 200, r.text
        assert captured["target"] is None


# =============================================================================
# Rule #13 — fail-loud when a homing law is picked with no target
# =============================================================================
class TestGuidanceTargetWarning:
    _RULE = "rule-16-guidance-no-target"

    def _rules(self, response_json: Dict[str, Any]) -> list:
        return [w["rule"] for w in response_json.get("warnings", [])]

    def test_pn_without_target_warns(self, client: TestClient) -> None:
        r = client.post("/api/runs", json=_payload(target_pose=None))
        assert r.status_code == 200, r.text
        assert self._RULE in self._rules(r.json())

    def test_pn_with_target_no_warning(self, client: TestClient) -> None:
        r = client.post("/api/runs", json=_payload())
        assert r.status_code == 200, r.text
        assert self._RULE not in self._rules(r.json())

    @pytest.mark.parametrize(
        "backend",
        ["apn", "optimal-pn", "impact-angle", "sliding-mode-guidance"],
    )
    def test_other_target_seeking_backends_warn(
        self, client: TestClient, backend: str
    ) -> None:
        r = client.post(
            "/api/runs",
            json=_payload(guidance_backend=backend, target_pose=None),
        )
        assert r.status_code == 200, r.text
        assert self._RULE in self._rules(r.json())

    def test_non_target_seeking_backend_no_warning(
        self, client: TestClient
    ) -> None:
        # ``ballistic`` is velocity-aligned and consumes no target.
        r = client.post(
            "/api/runs",
            json=_payload(guidance_backend="ballistic", target_pose=None),
        )
        assert r.status_code == 200, r.text
        assert self._RULE not in self._rules(r.json())

    def test_warning_set_matches_factory_taxonomy(self) -> None:
        # Rule #23/#24: the warning's notion of "target-seeking" is the
        # single set in gnc_factories, not a re-declared list.
        assert "pn" in TARGET_SEEKING_GUIDANCE_BACKENDS
        assert "ballistic" not in TARGET_SEEKING_GUIDANCE_BACKENDS


# =============================================================================
# Rule #36 — the guidance choice is REAL at the trajectory level (not cosmetic)
#
# Over a FULL flight (past burnout, when PN's homing phase activates) PN bends
# the path toward the target and reduces the miss vs no guidance. PN is
# phase-gated to post-boost (phase >= 5): a too-short run that never burns out
# leaves the missile in boost (phase 4) where PN CORRECTLY does not home — so a
# short run shows pn == passthrough, which is correct physics, NOT a disconnected
# control chain. This locks the proof that the guidance->autopilot->fins->
# trajectory link genuinely steers the airframe. @req SR-CTL-TB-001 Rule #36
# =============================================================================
class TestPnActuallyHomes:
    def _full_run(self, client: TestClient, guidance: str) -> Dict[str, Any]:
        # Reachable cross-range engagement: with the launcher auto-aimed at the
        # target (heading left unset ⇒ target azimuth, J-R7.SLICE-QABTHAH1.2) and
        # a range-matched loft, PN homes the residual closer than the aimed
        # ballistic shot. The earlier 2 km target was beyond this small ATGM's
        # reach (both PN + passthrough missed by ~70 m, the comparison was noise).
        return client.post("/api/runs", json={
            "preset": "Qabthah1",
            "dt": 0.02,
            "duration": 60.0,          # long enough to burn out + coast + home
            "stop_on_ground_impact": True,
            "launch_pitch_deg": 38.0,
            "control_backend": "three-loop",
            "allocation_backend": "fins",
            "guidance_backend": guidance,
            "target_pose": {"position_ned": [800.0, 300.0, -300.0],
                            "velocity_ned": [0.0, 0.0, 0.0], "moving": False},
        }).json()

    def test_pn_reaches_homing_phase_over_full_flight(
        self, client: TestClient
    ) -> None:
        pn = self._full_run(client, "pn")
        phases = {s["flight_phase"] for s in pn["history"]}
        # The flight must progress PAST boost (>=5) for PN to home at all.
        assert max(phases) >= 5, f"flight never left boost: phases={sorted(phases)}"

    def test_pn_bends_trajectory_and_reduces_miss(self, client: TestClient) -> None:
        pn = self._full_run(client, "pn")
        pt = self._full_run(client, "passthrough")
        # 1. Guidance changes the realized path (not bit-identical to no-guidance).
        assert pn["history"] != pt["history"]
        # 2. PN homes: the miss is strictly smaller than flying unguided.
        assert pn["miss"]["miss_distance_m"] < pt["miss"]["miss_distance_m"]
        # 3. Real fin actuation from the guidance command (not just stabilization).
        max_fin = max(
            max(abs(x) for x in s["fin_deflections"]) for s in pn["history"]
        )
        assert max_fin > 0.01, f"fins barely moved: {max_fin}"

    def test_short_run_pn_equals_passthrough_is_correct_physics(
        self, client: TestClient
    ) -> None:
        # Regression guard for the P5 misdiagnosis: a SHORT run (still in boost)
        # SHOULD show pn == passthrough, because PN does not home during boost.
        # This documents that the earlier "bit-identical" observation was correct
        # physics, not a control-chain bug.
        def short(g: str) -> Dict[str, Any]:
            return client.post("/api/runs", json={
                "preset": "Qabthah1", "dt": 0.02, "duration": 3.0,
                "stop_on_ground_impact": True, "launch_pitch_deg": 45.0,
                "control_backend": "three-loop", "allocation_backend": "fins",
                "guidance_backend": g,
                "target_pose": {"position_ned": [2000.0, 500.0, -100.0],
                                "velocity_ned": [0.0, 0.0, 0.0], "moving": False},
            }).json()
        pn = short("pn")
        assert max(s["flight_phase"] for s in pn["history"]) < 5  # still boosting
        assert pn["history"] == short("passthrough")["history"]   # correct: no home yet
