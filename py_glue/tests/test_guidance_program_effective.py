"""J-GNC-FP (GNC_FLIGHT_PHASE_GUIDANCE_PROGRAM_PLAN §5.5 + §4.4/§6.5 + §15.4) —
the effective-guidance-program summary.

The per-tick `gnc_trace` already carries the active program step (session 2).
This session adds the compact `guidance_program_effective` summary so the run
result can show the real flight phase SEPARATELY from the active guidance step
(plan §6.5: "نحن الآن في ExoatmCoast والخطوة الفعالة هي الخطوة 2").

Two layers, both real (no mock for the reducer seam):
  * pure builder units — exercise the reducer against synthetic traces,
    including an explicit ExoatmCoast(8) transition (plan §15.4 intent at the
    summary layer) and the unreached-phase HOLD (exit stays None, plan §5.3.1);
  * wire-level — through the live FastAPI TestClient: an authored program run
    returns source='authored' with one summary segment per authored segment +
    the real flight phase reported separately; a single-law run returns
    'single_law_default'; an open-loop run returns None (Rule #36).

@req SR-MIS-012 SR-GUI-WIRE-001 Rule #20 Rule #22 Rule #36
"""
from __future__ import annotations

import sys
from pathlib import Path
from typing import Any, Dict, List

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "py_glue"))

from m13_py.server.app import create_app  # noqa: E402
from m13_py.server._guidance_effective import (  # noqa: E402
    build_guidance_program_effective,
)
from m13_py.server.schemas import (  # noqa: E402
    GncActualTraceOut,
    GncActuatorTraceOut,
    GncControlTraceOut,
    GncGuidanceTraceOut,
    GncNavTraceOut,
    GncTraceSampleOut,
    GuidancePhaseSpec,
)


# --------------------------------------------------------------------------
# Synthetic-trace helpers (pure-builder layer)
# --------------------------------------------------------------------------
def _sample(*, t: float, flight_phase: int, active_index: int,
            has_program: bool = True) -> GncTraceSampleOut:
    """A minimal GncTraceSampleOut carrying just the program-step diagnostics
    the reducer reads (everything else stays at its model default)."""
    return GncTraceSampleOut(
        tick=int(t * 100),
        t=t,
        gnc_input_time_s=t,
        flight_phase=flight_phase,
        nav_fired=True,
        guidance_fired=True,
        control_fired=True,
        allocation_fired=True,
        tick_us=0.0,
        keep_running=True,
        sat_flag=False,
        nav=GncNavTraceOut(
            pos_ned=[0.0, 0.0, 0.0],
            vel_ned=[0.0, 0.0, 0.0],
            quat=[1.0, 0.0, 0.0, 0.0],
            omega_body=[0.0, 0.0, 0.0],
            accel_body=[0.0, 0.0, 0.0],
        ),
        guidance=GncGuidanceTraceOut(
            has_program=has_program,
            program_active_index=active_index,
            program_segment_count=3,
        ),
        control=GncControlTraceOut(),
        actuator=GncActuatorTraceOut(),
        actual=GncActualTraceOut(),
    )


def _program(*segs: Dict[str, Any]) -> List[GuidancePhaseSpec]:
    return [GuidancePhaseSpec(**s) for s in segs]


class TestEffectiveBuilderAuthored:
    def test_exoatmcoast_transition_is_reported_per_segment(self) -> None:
        # Plan §15.4 intent at the summary layer: a 3-segment program where the
        # mid segment exits when ExoatmCoast(8) is reached. The summary must
        # show seg 1 ACTIVATED at flight phase 8 — the operator sees "step 2 ⇄
        # ExoatmCoast" without walking the per-tick trace.
        prog = _program(
            {"law_id": "pitch-program", "guard": "burnout"},
            {"law_id": "passthrough", "guard": "flight_phase_reached",
             "guard_value": 8},
            {"law_id": "apn", "guard": "manual"},
        )
        trace = [
            _sample(t=0.0, flight_phase=3, active_index=0),   # Launch, seg 0
            _sample(t=1.0, flight_phase=4, active_index=0),   # PoweredAscent
            _sample(t=2.0, flight_phase=6, active_index=1),   # CoastAscent, seg 1
            _sample(t=3.0, flight_phase=8, active_index=2),   # ExoatmCoast, seg 2
            _sample(t=4.0, flight_phase=8, active_index=2),
        ]
        eff = build_guidance_program_effective(
            request_program=prog, trace=trace, guidance_backend=None)
        assert eff is not None
        assert eff.source == "authored"
        assert len(eff.segments) == 3
        s0, s1, s2 = eff.segments
        # seg 0 ran from launch and exited when seg 1 activated (t=2, phase 6).
        assert s0.activated_at_s == 0.0
        assert s0.activated_at_flight_phase == 3
        assert s0.exited_at_s == 2.0
        assert s0.exited_at_flight_phase == 6
        # seg 1 activated mid-flight and exited at the ExoatmCoast transition.
        assert s1.activated_at_s == 2.0
        assert s1.exited_at_s == 3.0
        assert s1.exited_at_flight_phase == 8  # ExoatmCoast(8)
        # seg 2 activated at ExoatmCoast and ran to end-of-flight (no exit).
        assert s2.activated_at_flight_phase == 8
        assert s2.exited_at_s is None
        assert s2.exited_at_flight_phase is None

    def test_unreached_phase_segment_holds_with_no_exit(self) -> None:
        # Plan §5.3.1 — a mid segment whose phase is never reached holds; the
        # later segments never activate, so their windows are honestly None
        # (Rule #36 — no fabricated activation).
        prog = _program(
            {"law_id": "pitch-program", "guard": "burnout"},
            {"law_id": "passthrough", "guard": "flight_phase_reached",
             "guard_value": 8},
            {"law_id": "apn", "guard": "manual"},
        )
        trace = [
            _sample(t=0.0, flight_phase=3, active_index=0),
            _sample(t=1.0, flight_phase=6, active_index=1),  # froze on seg 1
            _sample(t=2.0, flight_phase=6, active_index=1),
        ]
        eff = build_guidance_program_effective(
            request_program=prog, trace=trace, guidance_backend=None)
        assert eff is not None
        s0, s1, s2 = eff.segments
        assert s0.exited_at_s == 1.0          # seg 0 -> seg 1
        assert s1.activated_at_s == 1.0
        assert s1.exited_at_s is None          # held — never advanced
        assert s2.activated_at_s is None       # never activated
        assert s2.exited_at_s is None


class TestEffectiveBuilderFallbacks:
    def test_single_law_default_when_no_program(self) -> None:
        trace = [_sample(t=0.0, flight_phase=3, active_index=0,
                         has_program=False)]
        eff = build_guidance_program_effective(
            request_program=None, trace=trace, guidance_backend="pn")
        assert eff is not None
        assert eff.source == "single_law_default"
        assert len(eff.segments) == 1
        assert eff.segments[0].law_id == "pn"
        assert eff.segments[0].guard == "manual"
        assert eff.segments[0].effective_output_domains == ["acceleration_ned"]
        assert eff.segments[0].effective_output_composition == "single"
        assert eff.segments[0].reference_output_domains == ["acceleration_ned"]
        assert eff.segments[0].exited_at_s is None

    def test_single_law_configuration_resolves_effective_domain(self) -> None:
        request = type(
            "Request",
            (),
            {
                "guidance_params": type(
                    "Params", (), {"boost_alt_hold_direct_fin_output": True}
                )()
            },
        )()
        eff = build_guidance_program_effective(
            request_program=None,
            trace=[_sample(t=0.0, flight_phase=3, active_index=0, has_program=False)],
            guidance_backend="boost-alt-hold",
            request=request,
        )
        assert eff is not None
        assert eff.segments[0].effective_output_domains == ["direct_fin"]
        assert eff.segments[0].reference_output_domains == ["direct_fin"]

    def test_none_when_no_program_and_no_backend(self) -> None:
        eff = build_guidance_program_effective(
            request_program=None, trace=[], guidance_backend=None)
        assert eff is None

    def test_empty_program_treated_as_no_program(self) -> None:
        eff = build_guidance_program_effective(
            request_program=[], trace=[], guidance_backend=None)
        assert eff is None


# --------------------------------------------------------------------------
# Wire-level (FastAPI TestClient)
# --------------------------------------------------------------------------
_TARGET_POSE: Dict[str, Any] = {
    "position_ned": [1500.0, 400.0, -300.0],
    "velocity_ned": [0.0, 40.0, 0.0],
    "moving": True,
}


@pytest.fixture
def client() -> TestClient:
    return TestClient(create_app())


def _payload(**overrides: Any) -> Dict[str, Any]:
    base: Dict[str, Any] = {
        "preset": "Qabthah1",
        "dt": 0.01,
        "duration": 3.0,
        "stop_on_ground_impact": True,
        # The program below contains both attitude- and acceleration-domain
        # laws.  PID cascade consumes both; three-loop is acceleration-only.
        "control_backend": "pid-cascade",
        "allocation_backend": "fins",
        "target_pose": dict(_TARGET_POSE),
    }
    base.update(overrides)
    return base


class TestEffectiveSummaryWire:
    def test_authored_program_run_summarises_segments(
        self, client: TestClient
    ) -> None:
        r = client.post("/api/runs", json=_payload(
            guidance_program=[
                {"law_id": "pitch-program", "guard": "burnout"},
                {"law_id": "passthrough", "guard": "flight_phase_reached",
                 "guard_value": 11},
                {"law_id": "pn", "guard": "manual"},
            ]))
        assert r.status_code == 200, r.text
        body = r.json()
        eff = body["guidance_program_effective"]
        assert eff is not None
        assert eff["source"] == "authored"
        # One summary segment per authored segment, in order (Rule #36).
        assert [s["law_id"] for s in eff["segments"]] == [
            "pitch-program", "passthrough", "pn"]
        # The first segment is active from launch (a real activation window).
        assert eff["segments"][0]["activated_at_s"] is not None
        # The real flight phase is reported SEPARATELY from the guidance step
        # (plan §6.5 — two distinct lines, never conflated).
        assert isinstance(body["flight_phase_final"], int)

    def test_single_law_run_reports_single_law_default(
        self, client: TestClient
    ) -> None:
        r = client.post("/api/runs", json=_payload(guidance_backend="pn"))
        assert r.status_code == 200, r.text
        eff = r.json()["guidance_program_effective"]
        assert eff is not None
        assert eff["source"] == "single_law_default"
        assert len(eff["segments"]) == 1
        assert eff["segments"][0]["law_id"] == "pn"

    def test_open_loop_run_has_no_effective_program(
        self, client: TestClient
    ) -> None:
        # No GNC backends + a ballistic regime ⇒ open-loop, no guidance program.
        r = client.post("/api/runs", json={
            "preset": "Qabthah1",
            "dt": 0.01,
            "duration": 2.0,
            "stop_on_ground_impact": True,
            "mission_type": "ballistic",
        })
        assert r.status_code == 200, r.text
        assert r.json()["guidance_program_effective"] is None
