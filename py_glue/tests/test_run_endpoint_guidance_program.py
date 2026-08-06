"""J-GNC-FP (GNC_FLIGHT_PHASE_GUIDANCE_PROGRAM_PLAN §5.1 + §15.1) — wire-level:
`guidance_program` is the ONLY sequencing path, and the removed legacy
`guidance_per_phase` is rejected loudly.

Replaces test_run_endpoint_guidance_per_phase.py (the per-phase path it locked
is REMOVED by the plan). Proves, through the live FastAPI TestClient (Rule #14
wire-level — no mock for the schema seam):

  * a request carrying `guidance_per_phase` returns a clear 422 with the
    canonical removal message — never silently converted, never accepted;
  * `guidance_program` builds a ``GuidanceProgramGuidance`` handed to the
    runner (Rule #16 — the option reaches the hot path);
  * the program's segments genuinely sequence laws on guard firings
    (Rule #36 — the authored plan is real, not cosmetic);
  * a request with NO program uses the single `guidance_backend` law
    (the single-law fallback, plan §3.1);
  * the `flight_phase_reached` guard is validated against the official
    operational phase table; diagnostic SafeMode is not a sequencing phase.

@req SR-MIS-012 SR-GUI-WIRE-001 Rule #13 Rule #14 Rule #16 Rule #36
"""
from __future__ import annotations

import sys
from pathlib import Path
from typing import Any, Dict

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "py_glue"))

import m13_py  # noqa: E402
from m13_py.server.app import create_app  # noqa: E402

# A crossing target so a homing law (pn) produces lateral commands that differ
# from a fixed-attitude boost law (pitch-program) during powered ascent.
_TARGET_POSE: Dict[str, Any] = {
    "position_ned": [1500.0, 400.0, -300.0],
    "velocity_ned": [0.0, 40.0, 0.0],
    "moving": True,
}


@pytest.fixture
def client() -> TestClient:
    return TestClient(create_app())


def _payload(**overrides: Any) -> Dict[str, Any]:
    # Full GNC chain so the guidance command actually actuates (else the
    # trajectory could not differ between guidance laws).
    base: Dict[str, Any] = {
        "preset": "Qabthah1",
        "dt": 0.01,
        "duration": 3.0,
        "stop_on_ground_impact": True,
        # The authored program deliberately mixes attitude-output
        # (pitch-program) and acceleration-output (PN/APN) laws.  Use the
        # heterogeneous-domain PID cascade; three-loop accepts acceleration
        # only and is therefore an invalid pairing for this contract test.
        "control_backend": "pid-cascade",
        "allocation_backend": "fins",
        "target_pose": dict(_TARGET_POSE),
    }
    base.update(overrides)
    return base


def _spy_guidance(monkeypatch: pytest.MonkeyPatch) -> Dict[str, Any]:
    captured: Dict[str, Any] = {}
    real_cls = m13_py.sim.ClosedLoopRunner

    def spy(*args: Any, **kwargs: Any) -> Any:
        captured["guidance"] = kwargs.get("guidance")
        return real_cls(*args, **kwargs)

    monkeypatch.setattr(m13_py.sim, "ClosedLoopRunner", spy)
    return captured


# =============================================================================
# Plan §5.1 — guidance_per_phase is REMOVED: clear 422, no silent conversion
# =============================================================================
class TestGuidancePerPhaseRemoved:
    def test_per_phase_rejected_with_canonical_message(
        self, client: TestClient
    ) -> None:
        r = client.post("/api/runs", json=_payload(
            guidance_per_phase={"boost": "pitch-program",
                                "coast": "passthrough",
                                "terminal": "pn"}))
        assert r.status_code == 422, r.text
        assert "guidance_per_phase was removed" in r.text
        assert "guidance_program" in r.text

    def test_empty_per_phase_map_also_rejected(self, client: TestClient) -> None:
        # {} is still the removed field being exercised — no silent tolerance.
        r = client.post("/api/runs", json=_payload(guidance_per_phase={}))
        assert r.status_code == 422, r.text
        assert "guidance_per_phase was removed" in r.text

    def test_per_phase_never_reaches_the_runner(
        self, client: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        captured = _spy_guidance(monkeypatch)
        r = client.post("/api/runs", json=_payload(
            guidance_per_phase={"terminal": "pn"}))
        assert r.status_code == 422
        assert "guidance" not in captured  # rejected before any build


# =============================================================================
# Rule #16 — the authored program reaches the runner as GuidanceProgramGuidance
# =============================================================================
class TestGuidanceProgramReachesRunner:
    def test_program_builds_guidance_program_guidance(
        self, client: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        captured = _spy_guidance(monkeypatch)
        r = client.post("/api/runs", json=_payload(
            guidance_program=[
                {"law_id": "pitch-program", "guard": "burnout"},
                {"law_id": "passthrough", "guard": "flight_phase_reached",
                 "guard_value": 11},
                {"law_id": "pn", "guard": "manual"},
            ]))
        assert r.status_code == 200, r.text
        g = captured.get("guidance")
        assert g is not None
        assert type(g).__name__ == "GuidanceProgramGuidance"

    def test_single_backend_builds_single_law(
        self, client: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        captured = _spy_guidance(monkeypatch)
        r = client.post("/api/runs", json=_payload(guidance_backend="pn"))
        assert r.status_code == 200, r.text
        g = captured.get("guidance")
        assert g is not None
        # Single-law fallback path: a concrete law, NOT the program composite.
        assert type(g).__name__ == "ProportionalNavigationGuidance"

    def test_lambert_segment_maps_to_runtime_law(self, client: TestClient) -> None:
        # "lambert" is a planning solver, not a runtime law; the factory maps
        # it to passthrough (Rule #24). The run must succeed, not 422.
        r = client.post("/api/runs", json=_payload(
            guidance_program=[
                {"law_id": "pitch-program", "guard": "burnout"},
                {"law_id": "lambert", "guard": "flight_phase_reached",
                 "guard_value": 11},
                {"law_id": "apn", "guard": "manual"},
            ]))
        assert r.status_code == 200, r.text

    def test_lambert_builds_passthrough_runtime_law(self) -> None:
        # F20 landmine guard (Rule #24): the remap target AND the law it builds
        # must both be passthrough, agreeing with the C++ registry
        # (test_algorithm_registry.cpp::LambertGuidanceAliasesPassthrough).
        from m13_py.server.gnc_factories import (
            _GUIDANCE_PLANNING_TO_RUNTIME,
            build_guidance_backend,
        )
        assert _GUIDANCE_PLANNING_TO_RUNTIME["lambert"] == "passthrough"
        law = build_guidance_backend(_GUIDANCE_PLANNING_TO_RUNTIME["lambert"])
        assert type(law).__name__ == "PassthroughGuidance"


# =============================================================================
# Rule #36 — the program genuinely SEQUENCES: the active law changes when a
# guard fires (burnout → next segment), proven at the guidance-command layer.
# =============================================================================
class TestProgramSequencesOnGuards:
    def _nav(self) -> Any:
        n = m13_py.gnc.NavState()
        n.t = 1.0
        n.pos_ned = [200.0, 0.0, -500.0]
        n.vel_ned = [200.0, 0.0, -50.0]   # > min airspeed so boost law is active
        n.quat = [1.0, 0.0, 0.0, 0.0]
        n.omega_body = [0.0, 0.0, 0.0]
        n.alt = 500.0
        return n

    def _target(self) -> Any:
        from m13_py.server.gnc_factories import build_target_state
        from m13_py.server.schemas import TargetPose
        return build_target_state(TargetPose(
            position_ned=[1500.0, 400.0, -600.0],
            velocity_ned=[0.0, 40.0, 0.0],
            moving=True))

    def test_burnout_guard_advances_to_next_segment(self) -> None:
        from m13_py.server.gnc_factories import build_guidance_program
        g = build_guidance_program([
            {"law_id": "pitch-program", "guard": "burnout"},
            {"law_id": "pn", "guard": "manual"},
        ])
        nav, tgt = self._nav(), self._target()

        def fingerprint(cmd: Any) -> tuple:
            accel = tuple(round(float(x), 6) for x in cmd.accel_cmd_ned)
            return (str(cmd.mode), accel)

        cmd_boost = g.compute(nav, tgt, 4)      # PoweredAscent — guard quiet
        assert g.active_index == 0
        cmd_after = g.compute(nav, tgt, 11)     # Terminal ≥ Burnout(5) — fires
        assert g.active_index == 1
        # Different active law ⇒ a different command fingerprint. If the
        # program never advanced these would be identical.
        assert fingerprint(cmd_boost) != fingerprint(cmd_after), (
            "the program did not sequence to the next segment on burnout")

    def test_terminal_pn_segment_homes_on_target(self) -> None:
        # The advanced-to law (pn) must produce a non-zero acceleration toward
        # the target — proving the sequenced law is the real homing law.
        from m13_py.server.gnc_factories import build_guidance_program
        g = build_guidance_program([
            {"law_id": "passthrough", "guard": "burnout"},
            {"law_id": "pn", "guard": "manual"},
        ])
        nav, tgt = self._nav(), self._target()
        g.compute(nav, tgt, 11)                 # fires the burnout guard
        cmd = g.compute(nav, tgt, 11)           # pn now active
        accel_mag = sum(float(x) ** 2 for x in cmd.accel_cmd_ned) ** 0.5
        assert accel_mag > 0.0

    def test_unreached_phase_guard_holds_segment(self) -> None:
        # Plan §5.3.1 / §15.2 — a mid segment guarding on a phase that is never
        # reached HOLDS (explicit freeze, no silent skip, no auto-advance).
        from m13_py.server.gnc_factories import build_guidance_program
        g = build_guidance_program([
            {"law_id": "passthrough", "guard": "flight_phase_reached",
             "guard_value": 8},                 # ExoatmCoast — never reached
            {"law_id": "pn", "guard": "manual"},
        ])
        nav, tgt = self._nav(), self._target()
        for phase in (3, 4, 5, 6):              # flight stays endo-atmospheric
            g.compute(nav, tgt, phase)
            assert g.active_index == 0, (
                "program must HOLD on an unreached phase guard — no silent "
                "advance (plan §5.3.1)")

    def test_factory_builds_complete_pn_biased_lifecycle(self) -> None:
        from m13_py.server.gnc_factories import build_guidance_program
        g = build_guidance_program([
            {
                "law_id": "pn-biased", "guard": "manual",
                "reference_epoch": "segment_entry",
                "preactivation_policy": "none",
                "reset_policy": "segment_entry",
                "guard_dwell_s": 0.1,
                # pn-biased exposes acceleration/attitude alternatives. The
                # program cannot crossfade an ambiguous channel without an
                # explicit selector, so its catalog/runtime handoff is
                # intentionally immediate.
                "handoff_type": "immediate",
                "handoff_duration_s": 0.0,
                "handoff_slew_rate_mps3": 0.0,
            }
        ])
        assert g.size == 1

    def test_factory_rejects_law_lifecycle_override(self) -> None:
        from m13_py.server.gnc_factories import build_guidance_program
        with pytest.raises(ValueError, match="execution contract"):
            build_guidance_program([{
                "law_id": "pn-biased", "guard": "manual",
                "reference_epoch": "launch",
            }])

    @pytest.mark.parametrize("guard", ["immediate", "manual"])
    def test_factory_rejects_terminal_guard_before_final_segment(
        self, guard: str
    ) -> None:
        from m13_py.server.gnc_factories import build_guidance_program

        with pytest.raises(ValueError, match="before the final segment"):
            build_guidance_program(
                [
                    {"law_id": "pitch-program", "guard": guard},
                    {"law_id": "pn", "guard": "manual"},
                ]
            )


# =============================================================================
# Plan §5.3 — flight_phase_reached carries an OFFICIAL phase id (backstop)
# =============================================================================
class TestFlightPhaseGuardValidation:
    @pytest.mark.parametrize("bad_value", [254, 255, 99, 8.5, -1])
    def test_factory_backstop_rejects_invalid_phase(self, bad_value) -> None:
        from m13_py.server.gnc_factories import build_guidance_program
        with pytest.raises(ValueError):
            build_guidance_program([
                {"law_id": "passthrough", "guard": "flight_phase_reached",
                 "guard_value": bad_value},
                {"law_id": "pn", "guard": "manual"},
            ])

    def test_wire_rejects_removed_post_launch_stop_phase(self, client: TestClient) -> None:
        r = client.post("/api/runs", json=_payload(
            guidance_program=[
                {"law_id": "passthrough", "guard": "flight_phase_reached",
                 "guard_value": 254},
                {"law_id": "pn", "guard": "manual"},
            ]))
        assert r.status_code == 422, r.text
        assert "unknown flight phase 254" in r.text

    def test_wire_accepts_official_phase(self, client: TestClient) -> None:
        r = client.post("/api/runs", json=_payload(
            guidance_program=[
                {"law_id": "passthrough", "guard": "flight_phase_reached",
                 "guard_value": 8},             # ExoatmCoast (8)
                {"law_id": "pn", "guard": "manual"},
            ]))
        assert r.status_code == 200, r.text


# =============================================================================
# Backward compatibility — no program ⇒ single-law fallback preserved
# =============================================================================
class TestSingleLawFallback:
    def test_no_program_uses_single_law(
        self, client: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        captured = _spy_guidance(monkeypatch)
        r = client.post("/api/runs", json=_payload(guidance_backend="apn"))
        assert r.status_code == 200, r.text
        assert type(captured["guidance"]).__name__ == "AugmentedPnGuidance"

    def test_empty_program_falls_back_to_passthrough(self) -> None:
        from m13_py.server.gnc_factories import build_guidance_program
        g = build_guidance_program([])
        # Empty program ⇒ factory returns the passthrough fallback (not crash).
        assert type(g).__name__ == "PassthroughGuidance"
