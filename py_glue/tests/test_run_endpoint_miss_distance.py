"""MAJOR-2 (Zarchan Ch.2/Ch.3) — wire-level regression: the closed-loop
closest-point-of-approach (CPA) miss distance reaches ``RunResponse.miss``.

Closes the Zarchan Ch.3 audit finding MAJOR-2: the production 6-DOF run
ended on duration / ground impact / technical failure and computed NO miss, so the
operator-facing miss KPI was a fabricated constant (Rule #36 F30). The fix:

  * ``ClosedLoopRunner`` resolves the analytic sub-step CPA at the
    closing→receding transition (sub-metre accurate without shrinking the RK4
    step — Rule #20 baseline-safe).
  * pybind exposes ``runner.engagement_miss`` (EngagementMiss).
  * ``app.py`` builds ``MissReport`` from it and puts it on ``RunResponse.miss``
    — finite-guarded so an adversarial geometry surfaces None, never a poisoned
    number (Rule #12).
  * Provenance (Rule #36): ``miss`` is None on open-loop / no-target runs.

Proven through the live FastAPI TestClient (Rule #14 wire-level — no mocks for
the schema seam).

@req SR-CTL-TB-MISS-001 SR-GUI-CPA-001 Rule #12 Rule #14 Rule #36
"""
from __future__ import annotations

from typing import Any, Dict

import pytest
from fastapi.testclient import TestClient

from m13_py.server.app import create_app


@pytest.fixture
def client() -> TestClient:
    return TestClient(create_app())


# Static target placed down-range on the boost path so the missile closes on it
# within the (short) sim window.
_TARGET_POSE: Dict[str, Any] = {
    "position_ned": [300.0, 0.0, -200.0],
    "velocity_ned": [0.0, 0.0, 0.0],
    "moving": False,
}


def _payload(**overrides: Any) -> Dict[str, Any]:
    base: Dict[str, Any] = {
        "preset": "Qabthah1",
        "dt": 0.01,
        "duration": 3.0,
        "stop_on_ground_impact": True,
        "guidance_backend": "pn",
        "target_pose": dict(_TARGET_POSE),
    }
    base.update(overrides)
    return base


def _wind_payload(**overrides: Any) -> Dict[str, Any]:
    base: Dict[str, Any] = {
        "preset": "Qabthah1",
        "dt": 0.01,
        "duration": 30.0,
        "stop_on_ground_impact": True,
        "navigation_backend": "ekf15",
        "control_backend": "pid-cascade",
        "allocation_backend": "fins",
        "target_pose": {
            "position_ned": [1500.0, 0.0, -200.0],
            "velocity_ned": [0.0, 0.0, 0.0],
            "moving": False,
        },
        "guidance_program": [
            {
                "law_id": "boost-alt-hold",
                "guard": "time_since_start",
                "guard_value": 15.0,
                "guard_dwell_s": 0.0,
            },
            {"law_id": "pn-biased", "guard": "manual"},
        ],
        "guidance_params": {
            "boost_alt_hold_altitude_m": 200.0,
            "pn_gain": 4.0,
        },
    }
    base.update(overrides)
    return base


class TestMissProvenance:
    def test_closed_loop_with_target_populates_miss(
        self, client: TestClient
    ) -> None:
        """A closed-loop run with a target reports a MissReport (Rule #36
        Option 1 — bind to backend, not a fabricated constant)."""
        r = client.post("/api/runs", json=_payload())
        assert r.status_code == 200, r.text
        body = r.json()
        miss = body.get("miss")
        assert miss is not None, "closed-loop + target run must report miss"
        # The running closest approach is always observable (Rule #36 honest
        # fallback) — a real, finite, non-negative measured value.
        assert miss["min_range_m"] is not None
        assert miss["min_range_m"] >= 0.0
        assert isinstance(miss["intercepted"], bool)
        # Signed vertical miss (Zarchan Ch.3 sign convention) must cross the
        # schema boundary (Rule #14 wire-level parity) — the key always exists.
        assert "miss_vertical_m" in miss
        # If an intercept was resolved, the analytic miss is finite + never
        # worse than the coarse sampled minimum (terminal accuracy property).
        if miss["intercepted"]:
            assert miss["miss_distance_m"] is not None
            assert miss["miss_distance_m"] >= 0.0
            assert miss["miss_distance_m"] <= miss["min_range_m"] + 1e-6
            assert miss["time_of_cpa_s"] is not None
            # Signed vertical component is finite and bounded by the magnitude
            # (its sign — target above/below — is asserted deterministically in
            # the C++ test_closed_loop_cpa_miss sign-convention cases).
            assert miss["miss_vertical_m"] is not None
            assert abs(miss["miss_vertical_m"]) <= miss["miss_distance_m"] + 1e-6
        else:
            # The displayed/verdict metric and the acceptance gate now consume
            # the same finite fallback. `intercepted=False` still identifies
            # it as sampled running minimum rather than analytic sub-step CPA.
            assert miss["miss_distance_m"] == pytest.approx(miss["min_range_m"])
            # No intercept ⇒ no signed vertical miss (Rule #36 — never a
            # fabricated sign for an unresolved engagement).
            assert miss["miss_vertical_m"] is None

    def test_open_loop_run_has_no_miss(self, client: TestClient) -> None:
        """No GNC backend ⇒ open-loop ⇒ miss is None (the UI renders
        unavailable, never a fabricated number)."""
        payload = _payload(guidance_backend=None, target_pose=None)
        r = client.post("/api/runs", json=payload)
        assert r.status_code == 200, r.text
        assert r.json().get("miss") is None

    def test_closed_loop_without_target_has_no_miss(
        self, client: TestClient
    ) -> None:
        """Target-independent GNC but no target ⇒ miss is None.

        ``pn`` is deliberately not used here: its runtime-input contract
        correctly rejects a missing target before the run starts.
        """
        r = client.post(
            "/api/runs",
            json=_payload(guidance_backend="passthrough", target_pose=None),
        )
        assert r.status_code == 200, r.text
        assert r.json().get("miss") is None

    def test_miss_never_legacy_sentinel(self, client: TestClient) -> None:
        """Regression for the founding F30 instance: the miss must never be
        the old hardcoded 6.2 fabrication — it is a real measured value."""
        r = client.post("/api/runs", json=_payload())
        assert r.status_code == 200, r.text
        miss = r.json().get("miss")
        assert miss is not None
        # min_range is a genuine closest-approach for this geometry, not 6.2.
        assert miss["min_range_m"] != pytest.approx(6.2, abs=1e-9)

    def test_intercepted_miss_never_exceeds_running_minimum(
        self, client: TestClient
    ) -> None:
        """Rule #36/#51: a resolved CPA cannot report a worse miss than the
        observed running minimum. If native evidence violates that invariant,
        the response must downgrade to running_min_range and say so."""
        r = client.post("/api/runs", json=_wind_payload(wind_ned=[0.0, 0.0, 0.0]))
        assert r.status_code == 200, r.text
        body = r.json()
        miss = body["miss"]
        assert miss["min_range_m"] is not None
        assert miss["miss_distance_m"] == pytest.approx(miss["min_range_m"])
        assert miss["intercepted"] is False
        assert miss["metric_kind"] == "running_min_range"
        assert miss["miss_vertical_m"] is None
        assert miss["time_of_cpa_s"] is None
        assert any(
            warning["rule"] == "rule-36-miss-cpa-inconsistent"
            for warning in body["warnings"]
        )

    def test_steady_wind_is_echoed_in_snapshot_and_wind_report(
        self, client: TestClient
    ) -> None:
        """A steady wind vector is a physical input, so it must be visible in
        run provenance even when no wind_profile nodes were supplied."""
        r = client.post("/api/runs", json=_wind_payload(wind_ned=[0.0, 10.0, 0.0]))
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["run_snapshot"]["wind_ned"] == pytest.approx([0.0, 10.0, 0.0])
        wind = body["wind"]
        assert wind is not None
        assert wind["source"] == "steady"
        assert wind["steady_wind_ned"] == pytest.approx([0.0, 10.0, 0.0])
        assert wind["nodes_supplied"] == 0
        assert wind["profile_active"] is False
        assert wind["max_wind_speed_m_s"] == pytest.approx(10.0)


# =============================================================================
# MAJOR-4 — intercept-accuracy acceptance gate (miss <= success_radius_m)
# =============================================================================
class TestMissAcceptanceGate:
    def test_no_threshold_means_no_gate(self, client: TestClient) -> None:
        """No success_radius_m ⇒ hit is None (raw miss still reported)."""
        r = client.post("/api/runs", json=_payload())
        assert r.status_code == 200, r.text
        miss = r.json()["miss"]
        assert miss["success_radius_m"] is None
        assert miss["hit"] is None  # no fabricated verdict (Rule #36)

    def test_large_radius_is_a_hit(self, client: TestClient) -> None:
        """A generous success radius ⇒ the achieved miss is within it ⇒ PASS."""
        r = client.post("/api/runs", json=_payload(success_radius_m=100000.0))
        assert r.status_code == 200, r.text
        miss = r.json()["miss"]
        assert miss["success_radius_m"] == pytest.approx(100000.0)
        assert miss["hit"] is True
        # The gate echoes the threshold and evaluated against a real miss.
        achieved = miss["miss_distance_m"]
        if achieved is None:
            achieved = miss["min_range_m"]
        assert achieved is not None and achieved <= 100000.0

    def test_tiny_radius_is_a_miss(self, client: TestClient) -> None:
        """A 1 mm success radius ⇒ the achieved miss exceeds it ⇒ FAIL."""
        r = client.post("/api/runs", json=_payload(success_radius_m=0.001))
        assert r.status_code == 200, r.text
        miss = r.json()["miss"]
        assert miss["success_radius_m"] == pytest.approx(0.001)
        assert miss["hit"] is False

    def test_gate_requires_target(self, client: TestClient) -> None:
        """success_radius_m with no target ⇒ no miss block at all (no gate
        fabricated out of thin air)."""
        r = client.post(
            "/api/runs",
            json=_payload(
                guidance_backend="passthrough",
                target_pose=None,
                success_radius_m=50.0,
            ),
        )
        assert r.status_code == 200, r.text
        assert r.json().get("miss") is None

    def test_negative_radius_rejected(self, client: TestClient) -> None:
        """success_radius_m < 0 is a schema violation (ge=0)."""
        r = client.post("/api/runs", json=_payload(success_radius_m=-1.0))
        assert r.status_code == 422, r.text


# =============================================================================
# J-R7.71 — open-loop ballistic impact-vs-aim miss (Rule #16 F12 closure for
# the Page 2.4 deep-inspection finding). An UNGUIDED ballistic run carrying a
# fixed aim point now reports a ground-impact-vs-aim CEP — proven through the
# live FastAPI TestClient, the same wire seam as the CPA case above.
# @req SR-GUI-BALLISTIC-MISS-001 Rule #16 Rule #36
# =============================================================================
def _ballistic_payload(**overrides: Any) -> Dict[str, Any]:
    """Open-loop (no GNC backend) ballistic run with a fixed GROUND aim point
    downrange. A ground target (D=0) is guaranteed to be crossed on the descent
    (the rocket returns to ground via stop_on_ground_impact), so the CEP always
    resolves — deterministic geometry (Rule #20)."""
    base: Dict[str, Any] = {
        "preset": "Qabthah1",
        "dt": 0.01,
        "duration": 120.0,
        "stop_on_ground_impact": True,
        "mission_type": "ballistic",
        # NO guidance_backend ⇒ open-loop path.
        "target_pose": {
            "position_ned": [300.0, 0.0, 0.0],
            "velocity_ned": [0.0, 0.0, 0.0],
            "acceleration_ned": [0.0, 0.0, 0.0],
            "moving": False,
        },
    }
    base.update(overrides)
    return base


class TestBallisticImpactMiss:
    def test_open_loop_ballistic_with_target_reports_impact_cep(
        self, client: TestClient
    ) -> None:
        """The previously-blank ballistic accuracy KPI: an open-loop run with a
        fixed aim point reports a `ballistic_impact` CEP (Rule #16 reach)."""
        r = client.post("/api/runs", json=_ballistic_payload())
        assert r.status_code == 200, r.text
        miss = r.json().get("miss")
        assert miss is not None, "ballistic + target must now report a miss"
        # Provenance distinguishes this open-loop CEP from a closed-loop CPA.
        assert miss["metric_kind"] == "ballistic_impact"
        # An impact, not a homing intercept.
        assert miss["intercepted"] is False
        # The resolved horizontal CEP is finite and non-negative — a real
        # measured value from the descent, never fabricated (Rule #36).
        assert miss["miss_distance_m"] is not None
        assert miss["miss_distance_m"] >= 0.0
        assert miss["time_of_cpa_s"] is not None
        # Ballistic impact is a horizontal-plane metric — no CPA-style running
        # closest approach or signed vertical component.
        assert miss["min_range_m"] is None
        assert miss["miss_vertical_m"] is None

    def test_ballistic_miss_never_legacy_sentinel(self, client: TestClient) -> None:
        """Founding F30 guard extended to the ballistic path: never the 6.2."""
        r = client.post("/api/runs", json=_ballistic_payload())
        assert r.status_code == 200, r.text
        miss = r.json()["miss"]
        assert miss["miss_distance_m"] != pytest.approx(6.2, abs=1e-9)

    def test_ballistic_acceptance_gate(self, client: TestClient) -> None:
        """The success-radius gate works on the ballistic CEP too."""
        generous = client.post(
            "/api/runs", json=_ballistic_payload(success_radius_m=100000.0)
        )
        assert generous.status_code == 200, generous.text
        gmiss = generous.json()["miss"]
        assert gmiss["success_radius_m"] == pytest.approx(100000.0)
        assert gmiss["hit"] is True

        tiny = client.post("/api/runs", json=_ballistic_payload(success_radius_m=0.001))
        assert tiny.status_code == 200, tiny.text
        assert tiny.json()["miss"]["hit"] is False

    def test_ballistic_no_target_has_no_miss(self, client: TestClient) -> None:
        """No aim point ⇒ no CEP (honest unavailable, Rule #36)."""
        r = client.post("/api/runs", json=_ballistic_payload(target_pose=None))
        assert r.status_code == 200, r.text
        assert r.json().get("miss") is None

    def test_aim_above_apogee_has_no_miss(self, client: TestClient) -> None:
        """An aim point above the trajectory apogee is never crossed on the
        descent ⇒ honest None, never a fabricated impact (Rule #36)."""
        # D = -100 km ⇒ aim 100 km up, far above this rocket's ~2.7 km apogee.
        high_aim = {
            "position_ned": [300.0, 0.0, -100000.0],
            "velocity_ned": [0.0, 0.0, 0.0],
            "acceleration_ned": [0.0, 0.0, 0.0],
            "moving": False,
        }
        r = client.post("/api/runs", json=_ballistic_payload(target_pose=high_aim))
        assert r.status_code == 200, r.text
        assert r.json().get("miss") is None

    def test_closed_loop_provenance_is_cpa(self, client: TestClient) -> None:
        """Cross-check: the closed-loop (guided) path tags its miss 'cpa' so the
        two metrics are never confused on the wire (Rule #36 self-documenting)."""
        r = client.post("/api/runs", json=_payload())
        assert r.status_code == 200, r.text
        assert r.json()["miss"]["metric_kind"] == "cpa"


# =============================================================================
# J-R7.MISSION-TARGET-SIM-REACH — Page 2.5 radius_m (physical-footprint hit)
# + tot_s (time-on-target) acceptance gates. Distinct from the success_radius_m
# accuracy/CEP gate above; proven through the live FastAPI TestClient on BOTH
# the closed-loop (CPA) and open-loop (ballistic impact) paths.
# @req SR-GUI-WIRE-001 Rule #14 Rule #16 Rule #36
# =============================================================================
class TestPhysicalHitGate:
    def test_no_threshold_means_no_physical_gate(self, client: TestClient) -> None:
        """No target_radius_m ⇒ physical_hit is None (no fabricated verdict)."""
        r = client.post("/api/runs", json=_payload())
        assert r.status_code == 200, r.text
        miss = r.json()["miss"]
        assert miss["target_radius_m"] is None
        assert miss["physical_hit"] is None

    def test_large_footprint_is_a_physical_hit(self, client: TestClient) -> None:
        """A generous physical footprint ⇒ achieved miss is within it ⇒ PASS,
        independent of the (unset) accuracy CEP gate."""
        r = client.post("/api/runs", json=_payload(target_radius_m=100000.0))
        assert r.status_code == 200, r.text
        miss = r.json()["miss"]
        assert miss["target_radius_m"] == pytest.approx(100000.0)
        assert miss["physical_hit"] is True
        # The accuracy gate stays independent (unset here).
        assert miss["hit"] is None

    def test_tiny_footprint_is_a_physical_miss(self, client: TestClient) -> None:
        r = client.post("/api/runs", json=_payload(target_radius_m=0.001))
        assert r.status_code == 200, r.text
        assert r.json()["miss"]["physical_hit"] is False

    def test_physical_and_accuracy_gates_are_independent(
        self, client: TestClient
    ) -> None:
        """radius_m > cep_m: a run can be a physical_hit (struck the footprint)
        yet an accuracy miss (outside the tighter CEP) — the two verdicts must
        be evaluated against their OWN thresholds, not collapsed."""
        r = client.post(
            "/api/runs",
            json=_payload(target_radius_m=100000.0, success_radius_m=0.001),
        )
        assert r.status_code == 200, r.text
        miss = r.json()["miss"]
        assert miss["physical_hit"] is True   # within the generous footprint
        assert miss["hit"] is False           # outside the tight CEP

    def test_negative_target_radius_rejected(self, client: TestClient) -> None:
        r = client.post("/api/runs", json=_payload(target_radius_m=-1.0))
        assert r.status_code == 422, r.text

    def test_ballistic_physical_hit_gate(self, client: TestClient) -> None:
        """The footprint gate works on the open-loop ballistic CEP too."""
        r = client.post(
            "/api/runs", json=_ballistic_payload(target_radius_m=100000.0)
        )
        assert r.status_code == 200, r.text
        miss = r.json()["miss"]
        assert miss["target_radius_m"] == pytest.approx(100000.0)
        assert miss["physical_hit"] is True


class TestTimeOnTargetGate:
    def test_no_threshold_means_no_tof_gate(self, client: TestClient) -> None:
        """No success_tof_s ⇒ tof_met is None (no fabricated verdict)."""
        r = client.post("/api/runs", json=_ballistic_payload())
        assert r.status_code == 200, r.text
        miss = r.json()["miss"]
        assert miss["success_tof_s"] is None
        assert miss["tof_met"] is None

    def test_generous_tof_is_met(self, client: TestClient) -> None:
        """A generous ToF budget ⇒ the achieved impact time is within it ⇒ PASS.
        Ballistic impact time is always finite (the rocket returns to ground)."""
        r = client.post("/api/runs", json=_ballistic_payload(success_tof_s=100000.0))
        assert r.status_code == 200, r.text
        miss = r.json()["miss"]
        assert miss["success_tof_s"] == pytest.approx(100000.0)
        assert miss["tof_met"] is True
        # Gate echoed + evaluated against the real impact time.
        assert miss["time_of_cpa_s"] is not None
        assert miss["time_of_cpa_s"] <= 100000.0

    def test_tiny_tof_is_not_met(self, client: TestClient) -> None:
        """A 1 ms ToF budget ⇒ the achieved impact time exceeds it ⇒ FAIL."""
        r = client.post("/api/runs", json=_ballistic_payload(success_tof_s=0.001))
        assert r.status_code == 200, r.text
        assert r.json()["miss"]["tof_met"] is False

    def test_negative_tof_rejected(self, client: TestClient) -> None:
        r = client.post("/api/runs", json=_ballistic_payload(success_tof_s=-1.0))
        assert r.status_code == 422, r.text

    def test_tof_gate_requires_target(self, client: TestClient) -> None:
        """success_tof_s with no aim point ⇒ no miss block at all (the gate is
        never fabricated out of thin air — Rule #36)."""
        r = client.post(
            "/api/runs",
            json=_ballistic_payload(target_pose=None, success_tof_s=50.0),
        )
        assert r.status_code == 200, r.text
        assert r.json().get("miss") is None
