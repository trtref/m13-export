"""MAJOR-D (Zarchan Ch.3) — wire-level regression: the maneuvering target (the
centrepiece homing-loop disturbance) reaches the closed-loop runner.

Closes the Ch.3 audit finding MAJOR-D: the wizard sent STATIC targets only
(``velocity_ned=[0,0,0]``, ``moving=False``, and the schema had no acceleration
field at all), so the constant target maneuver — the 3-g step disturbance the
entire chapter analyses — could not be exercised end-to-end. The C++
``TargetState`` already supported ``accel_ned`` + constant-acceleration
propagation (``target_state_at``) and APN already consumed it; only the
wire schema → factory → store path was missing.

The fix:
  * ``schemas.TargetPose.acceleration_ned`` (NED, m/s²) + validator.
  * ``gnc_factories.build_target_state`` maps it onto ``TargetState.accel_ned``
    and forces ``moving`` True when velocity OR acceleration is non-zero (so a
    maneuver is never silently frozen — ``target_state_at`` only propagates a
    moving target — Rule #16 / Rule #13).
  * TS ``TargetPoseRequest.acceleration_ned`` + ``useSimStore`` forwards the
    target's velocity + acceleration + ``moving``.

Proven through the live FastAPI TestClient (Rule #14 wire-level — no mocks).

@req SR-CTL-TB-001 SR-GUI-WIRE-001 Rule #13 Rule #14 Rule #16
"""
from __future__ import annotations

import math
from typing import Any, Dict

import numpy as np
import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from m13_py.server._warnings import collect_target_maneuver_fidelity_warnings
from m13_py.server.app import create_app
from m13_py.server.gnc_factories import build_target_state
from m13_py.server.schemas import TargetPose


@pytest.fixture
def client() -> TestClient:
    return TestClient(create_app())


def _payload(target_pose: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "preset": "Qabthah1",
        "dt": 0.01,
        "duration": 6.0,
        "stop_on_ground_impact": True,
        "guidance_backend": "pn",
        "target_pose": target_pose,
    }


# =============================================================================
# build_target_state — acceleration mapping + moving coercion (Rule #16)
# =============================================================================
class TestBuildTargetStateAccel:
    def test_acceleration_is_mapped(self) -> None:
        tp = TargetPose(
            position_ned=[1000.0, 0.0, -50.0],
            velocity_ned=[0.0, 0.0, 0.0],
            acceleration_ned=[0.0, 96.6, 0.0],  # 3-g cross-range maneuver
        )
        ts = build_target_state(tp)
        np.testing.assert_allclose(ts.accel_ned, [0.0, 96.6, 0.0])
        # A non-zero maneuver must coerce moving=True, else target_state_at
        # freezes the target and the maneuver silently vanishes (Rule #16).
        assert ts.moving is True

    def test_velocity_coerces_moving(self) -> None:
        tp = TargetPose(
            position_ned=[1000.0, 0.0, -50.0],
            velocity_ned=[0.0, 30.0, 0.0],
            moving=False,  # caller forgot the flag — server must not freeze it
        )
        ts = build_target_state(tp)
        assert ts.moving is True

    def test_static_target_stays_static(self) -> None:
        ts = build_target_state(TargetPose(position_ned=[1000.0, 0.0, -10.0]))
        np.testing.assert_allclose(ts.accel_ned, [0.0, 0.0, 0.0])
        assert ts.moving is False


# =============================================================================
# Wire-level — the maneuver reaches the run and changes the outcome
# =============================================================================
class TestManeuveringTargetWire:
    def test_acceleration_field_accepted(self, client: TestClient) -> None:
        r = client.post(
            "/api/runs",
            json=_payload(
                {
                    "position_ned": [2000.0, 0.0, -50.0],
                    "velocity_ned": [0.0, 50.0, 0.0],
                    "acceleration_ned": [0.0, 96.6, 0.0],
                    "moving": True,
                }
            ),
        )
        assert r.status_code == 200, r.text
        assert r.json().get("miss") is not None

    def test_maneuver_run_completes(self, client: TestClient) -> None:
        """A maneuvering-target run completes and reports a real miss (the
        acceleration is carried all the way into the runner). The BEHAVIOURAL
        proof that the maneuver shifts the closest approach is in the C++
        test_closed_loop_cpa_miss::ManeuverChangesClosestApproach, which uses a
        controlled flyby geometry (the Qabthah1 HTTP preset does not converge to
        a close intercept — same limitation as MAJOR-B's gain scheduling)."""
        r = client.post(
            "/api/runs",
            json=_payload(
                {
                    "position_ned": [2000.0, 0.0, -50.0],
                    "acceleration_ned": [0.0, 96.6, 0.0],
                    "moving": True,
                }
            ),
        )
        assert r.status_code == 200, r.text
        assert r.json().get("miss") is not None

    def test_non_finite_acceleration_rejected(self) -> None:
        # JSON cannot carry NaN, so the contract is enforced at the Pydantic
        # validator (the server rejects the model before any run).
        with pytest.raises(ValidationError):
            TargetPose(
                position_ned=[2000.0, 0.0, -50.0],
                acceleration_ned=[0.0, math.nan, 0.0],
            )

    def test_acceleration_wrong_length_rejected(self, client: TestClient) -> None:
        r = client.post(
            "/api/runs",
            json=_payload(
                {
                    "position_ned": [2000.0, 0.0, -50.0],
                    "acceleration_ned": [0.0, 96.6],  # only 2 components
                }
            ),
        )
        assert r.status_code == 422, r.text


# =============================================================================
# Zarchan Ch.6 honesty (Rule #34 / Rule #36) — the run DISCLOSES that the target
# maneuver is a CONSTANT, fixed-direction profile (the simplest evasive class),
# so an intercept "hit" is never read as proof against a worst-case evasive
# (time-varying / roll-reversal / barrel-roll / Vertical-S) target.
# =============================================================================
_CH6_RULE = "rule-34-target-maneuver-constant"


def _ch6_warnings(body: Dict[str, Any]) -> list:
    return [w for w in body.get("warnings", []) if w.get("rule") == _CH6_RULE]


class TestTargetManeuverFidelityWarning:
    def test_constant_maneuver_emits_info_advisory(self, client: TestClient) -> None:
        r = client.post(
            "/api/runs",
            json=_payload(
                {
                    "position_ned": [2000.0, 0.0, -50.0],
                    "velocity_ned": [0.0, 50.0, 0.0],
                    "acceleration_ned": [0.0, 3.0 * 9.80665, 0.0],  # true SI 3-g maneuver
                    "moving": True,
                }
            ),
        )
        assert r.status_code == 200, r.text
        w = _ch6_warnings(r.json())
        assert len(w) == 1
        assert w[0]["severity"] == "info"  # educational; run proceeds
        assert w[0]["details"]["maneuver_class_modeled"] == "constant_step"
        assert w[0]["details"]["commanded_maneuver_g"] == pytest.approx(3.0, abs=1e-3)

    def test_non_maneuvering_target_no_advisory(self, client: TestClient) -> None:
        # Rule #36 — a non-maneuvering target never triggers the fidelity caveat.
        r = client.post(
            "/api/runs",
            json=_payload(
                {
                    "position_ned": [2000.0, 0.0, -50.0],
                    "velocity_ned": [0.0, 50.0, 0.0],
                    "acceleration_ned": [0.0, 0.0, 0.0],  # constant velocity
                    "moving": True,
                }
            ),
        )
        assert r.status_code == 200, r.text
        assert _ch6_warnings(r.json()) == []

    def test_collector_gated_on_target_seeking(self) -> None:
        # A non-homing law never homes on the maneuver → no caveat.
        assert collect_target_maneuver_fidelity_warnings(
            guidance_backend="passthrough",
            target_acceleration_ned=[0.0, 96.6, 0.0],
        ) == []

    def test_collector_nan_is_safe(self) -> None:
        # Rule #12 — NaN comparison must not fabricate a warning or crash.
        assert collect_target_maneuver_fidelity_warnings(
            guidance_backend="pn",
            target_acceleration_ned=[0.0, math.nan, 0.0],
        ) == []

    def test_collector_suppressed_for_timevarying_kind(self) -> None:
        # J-R7.CH6.1 — a modelled time-varying maneuver is NOT the optimistic
        # constant bound, so the advisory is suppressed for weave / vertical_s.
        for kind in ("weave", "vertical_s"):
            assert collect_target_maneuver_fidelity_warnings(
                guidance_backend="pn",
                target_acceleration_ned=[0.0, 96.6, 0.0],
                maneuver_kind=kind,
            ) == []
        # constant still fires.
        assert len(collect_target_maneuver_fidelity_warnings(
            guidance_backend="pn",
            target_acceleration_ned=[0.0, 96.6, 0.0],
            maneuver_kind="constant",
        )) == 1


# =============================================================================
# Zarchan Ch.6 "Practical Evasive Maneuvers" (J-R7.CH6.1) — the time-varying
# barrel-roll (weave) + Vertical-S (square wave) maneuvers reach the run, closing
# the production-optimism gap (Conflict #1) for realizable evasive targets.
# =============================================================================
class TestEvasiveManeuverKind:
    def test_build_target_state_maps_kind_and_frequency(self) -> None:
        import m13_py
        tp = TargetPose(
            position_ned=[2000.0, 0.0, -50.0],
            acceleration_ned=[0.0, 96.6, 0.0],
            maneuver_kind="weave",
            maneuver_freq_rad_s=1.2,
            moving=True,
        )
        ts = build_target_state(tp)
        assert ts.maneuver_kind == m13_py.gnc.TargetManeuverKind.Weave
        assert ts.maneuver_freq_rad_s == pytest.approx(1.2)

    def test_build_target_state_vertical_s(self) -> None:
        import m13_py
        tp = TargetPose(
            position_ned=[2000.0, 0.0, -50.0],
            acceleration_ned=[0.0, 96.6, 0.0],
            maneuver_kind="vertical_s",
            maneuver_freq_rad_s=0.8,
            moving=True,
        )
        ts = build_target_state(tp)
        assert ts.maneuver_kind == m13_py.gnc.TargetManeuverKind.VerticalS

    def test_build_target_state_defaults_constant(self) -> None:
        import m13_py
        ts = build_target_state(TargetPose(position_ned=[1000.0, 0.0, -10.0]))
        assert ts.maneuver_kind == m13_py.gnc.TargetManeuverKind.Constant

    def test_periodic_kind_requires_frequency(self) -> None:
        # Rule #13 (fail-loud) + Rule #32 — a periodic kind with ω ≤ 0 is rejected
        # at the wire (would otherwise silently degrade to a constant maneuver).
        with pytest.raises(ValidationError):
            TargetPose(
                position_ned=[2000.0, 0.0, -50.0],
                acceleration_ned=[0.0, 96.6, 0.0],
                maneuver_kind="weave",
                maneuver_freq_rad_s=0.0,
            )

    def test_frequency_envelope_enforced(self) -> None:
        # Rule #32 — ω is bounded (0, 10] rad/s (physiologically plausible).
        with pytest.raises(ValidationError):
            TargetPose(
                position_ned=[2000.0, 0.0, -50.0],
                acceleration_ned=[0.0, 96.6, 0.0],
                maneuver_kind="weave",
                maneuver_freq_rad_s=25.0,
            )

    def test_weave_run_completes(self, client: TestClient) -> None:
        payload = _payload(
            {
                "position_ned": [2000.0, 0.0, -50.0],
                "velocity_ned": [0.0, 50.0, 0.0],
                "acceleration_ned": [0.0, 3.0 * 9.80665, 0.0],
                "maneuver_kind": "weave",
                "maneuver_freq_rad_s": 1.0,
                "moving": True,
            }
        )
        r = client.post("/api/runs", json=payload)
        assert r.status_code == 200, r.text
        assert r.json().get("miss") is not None
        # The optimism advisory is suppressed — this IS a worst-case evasive run.
        assert _ch6_warnings(r.json()) == []

    # The BEHAVIOURAL proof that a time-varying maneuver shifts the closest
    # approach vs a constant one lives in C++ (controlled converging flyby):
    # test_closed_loop_cpa_miss::EvasiveManeuverKindChangesClosestApproach. The
    # HTTP Qabthah1 PN preset does not converge to a close intercept (its closest
    # approach is at t≈0, before the maneuver diverges — MAJOR-B limitation), so
    # min_range is maneuver-independent here and cannot prove the divergence.
