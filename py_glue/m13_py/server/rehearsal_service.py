"""
J-HIL Phase 1 (2026-06-27) — Rehearsal session backend.

Provides ``RehearsalSession`` — a server-side controller that wraps
the existing C++ Simulator + bridge daemon lifecycle to produce a
rehearsal flight session where the operator can walk every GCS stage
with simulated telemetry, inject faults, and practise diagnostic flows.

The rehearsal reuses the SAME REST + WS surface as production
(Rule #84 channel identity): the operator's UI calls the same
``/api/gcs/*`` endpoints; the rehearsal backend provides the data
source behind them.

@req J-HIL Phase 1
@req HARDWARE_STAGE6_AUDIT §59
"""
from __future__ import annotations

import asyncio
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Dict, List, Literal, Optional

from . import bridge_service
from .flight_state import REGISTRY


@dataclass
class RehearsalScenario:
    """One curated rehearsal scenario."""

    scenario_id: str
    label: str
    description: str
    cal_boot_status: Literal["Ok", "UninitializedFlash", "SignatureUnverified", "StructuralInvalid"] = "Ok"
    cal_fingerprint: str = "7c4a92f1"
    gyro_bias: List[float] = field(default_factory=lambda: [0.001, -0.002, 0.0005])
    accel_bias: List[float] = field(default_factory=lambda: [0.05, -0.01, 0.1])
    preset: str = "single_stage_tactical"
    launch_pitch_deg: float = 85.0
    launch_heading_deg: float = 0.0
    duration: float = 120.0
    dt: float = 0.01
    faults: List[Dict[str, Any]] = field(default_factory=list)


# Curated catalogue (J-HIL Phase 5).
SCENARIOS: Dict[str, RehearsalScenario] = {
    # ── Founding 4 (J-HIL Phase 1) ──────────────────────────────────────
    "nominal": RehearsalScenario(
        scenario_id="nominal",
        label="Nominal launch",
        description="Clean launch + boost + coast + impact. No faults. CAL applied successfully.",
    ),
    "uninitialized-cal": RehearsalScenario(
        scenario_id="uninitialized-cal",
        label="Uninitialized CAL boot",
        description="Board boots with no CAL record — identity calibration. A03 will NOT auto-promote.",
        cal_boot_status="UninitializedFlash",
        cal_fingerprint="",
        gyro_bias=[0.0, 0.0, 0.0],
        accel_bias=[0.0, 0.0, 0.0],
    ),
    "signature-failed": RehearsalScenario(
        scenario_id="signature-failed",
        label="CAL signature failed",
        description="CAL record present but Ed25519 signature did not verify. Board refuses to load.",
        cal_boot_status="SignatureUnverified",
        cal_fingerprint="",
    ),
    # ── J-HIL Phase 5 — actuator faults ────────────────────────────────
    "stuck-tvc": RehearsalScenario(
        scenario_id="stuck-tvc",
        label="Stuck TVC nozzle",
        description="TVC nozzle locks at 3° pitch offset 5 s after liftoff. Practise degraded-authority awareness and diagnosis.",
        faults=[
            {"kind": "tvc_stuck", "t_start_s": 5.0, "pitch_rad": 0.052, "yaw_rad": 0.0},
        ],
    ),
    "over-current-rcs": RehearsalScenario(
        scenario_id="over-current-rcs",
        label="RCS over-current (stuck-open)",
        description="RCS thruster 0 valve fails open at 8 s — continuous body force + moment. Practise tank-budget awareness + lateral drift correction.",
        faults=[
            {"kind": "rcs_stuck_open", "t_start_s": 8.0, "thruster_idx": 0, "force_n": 15.0},
        ],
    ),
    "servo-stuck": RehearsalScenario(
        scenario_id="servo-stuck",
        label="Stuck fin servo",
        description="Fin 0 servo locks at 5° jam angle 6 s after liftoff. Practise cross-axis compensation + controller robustness to actuator loss.",
        faults=[
            {"kind": "servo_stuck", "t_start_s": 6.0, "fin_idx": 0, "jam_angle_rad": 0.087},
        ],
    ),
    "fin-loss": RehearsalScenario(
        scenario_id="fin-loss",
        label="Fin structural loss",
        description="Fin 2 physically detaches at 10 s — permanent aero + CG shift. Practise FDIR health awareness and structural-failure diagnosis.",
        faults=[
            {"kind": "fin_loss", "t_loss_s": 10.0, "fin_idx": 2},
        ],
    ),
    # ── J-HIL Phase 5 — telemetry faults ───────────────────────────────
    "bridge-drop": RehearsalScenario(
        scenario_id="bridge-drop",
        label="Bridge daemon drop",
        description="Bridge daemon process exits at 10 s — telemetry stream goes silent. Practise link-loss recognition and diagnosis.",
        faults=[
            {"kind": "bridge_drop", "t_start_s": 10.0},
        ],
    ),
    "link-lost-then-recover": RehearsalScenario(
        scenario_id="link-lost-then-recover",
        label="Link lost then recovered",
        description="Telemetry link drops at 6 s and recovers at 12 s. Practise holding through comms blackout + verifying data integrity on reconnect.",
        faults=[
            {"kind": "link_drop", "t_start_s": 6.0, "duration_s": 6.0},
        ],
    ),
    # ── J-HIL Phase 5 — operator-decision drills ───────────────────────
    "conditional-go-on-cal-mismatch": RehearsalScenario(
        scenario_id="conditional-go-on-cal-mismatch",
        label="Conditional GO on CAL mismatch",
        description="CAL fingerprint on board differs from the mission manifest. Operator must evaluate the mismatch + decide CONDITIONAL GO or NO-GO. Practise the risk assessment modal.",
        cal_boot_status="Ok",
        cal_fingerprint="deadbeef",
    ),
    "no-go-override": RehearsalScenario(
        scenario_id="no-go-override",
        label="NO-GO override drill",
        description="Risk assessment returns NO-GO (structural margin below threshold). Operator must practise refusing to launch + documenting the override rationale.",
        cal_boot_status="Ok",
        cal_fingerprint="7c4a92f1",
        launch_pitch_deg=72.0,
    ),
}


@dataclass
class RehearsalSession:
    """Active rehearsal session state."""

    session_id: str
    operator_id: str
    scenario: RehearsalScenario
    flight_id: str
    started_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    finished_at: Optional[str] = None
    outcome: Optional[Literal["success", "cancelled", "failed"]] = None
    faults_injected: List[str] = field(default_factory=list)
    operator_notes: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "session_id": self.session_id,
            "operator_id": self.operator_id,
            "scenario_id": self.scenario.scenario_id,
            "flight_id": self.flight_id,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "outcome": self.outcome,
            "faults_injected": self.faults_injected,
            "operator_notes": self.operator_notes,
        }


# In-memory active sessions (single-process dev server).
_ACTIVE_SESSIONS: Dict[str, RehearsalSession] = {}
_COMPLETED_LOG: List[RehearsalSession] = []
_LOCK = threading.Lock()


def start_rehearsal(operator_id: str, scenario_id: str) -> RehearsalSession:
    """Create a rehearsal flight session + emit the CAL receipt.

    The session creates a real flight in the REGISTRY (so the GCS
    views work unchanged) + synthesises the CAL receipt per the
    scenario's ``cal_boot_status``.
    """
    scenario = SCENARIOS.get(scenario_id)
    if scenario is None:
        raise ValueError(f"unknown scenario {scenario_id!r}; available: {sorted(SCENARIOS.keys())}")

    # Create a flight in the registry.
    flight = REGISTRY.create(
        rocket_id="Qabthah1",
        mission_name=f"REHEARSAL · {scenario.label}",
        signed_cert_hash=None,
    )

    session = RehearsalSession(
        session_id=f"rehearsal-{flight.flight_id[:8]}",
        operator_id=operator_id,
        scenario=scenario,
        flight_id=flight.flight_id,
    )

    with _LOCK:
        _ACTIVE_SESSIONS[session.session_id] = session

    # Emit the CAL receipt via the cal-load-result endpoint (simulates
    # the board booting and reporting its CAL load status).
    cal_frame = {
        "boot_timestamp_us": int(time.time() * 1_000_000),
        "status": scenario.cal_boot_status,
        "cal_key_fingerprint": scenario.cal_fingerprint,
        "gyro_applied_bias": scenario.gyro_bias,
        "accel_applied_bias": scenario.accel_bias,
        "mag_applied_hard_iron": [0.0, 0.0, 0.0],
        "bsp_verifier_name": "monocypher" if scenario.cal_boot_status == "Ok" else "",
    }
    setattr(flight, "cal_load_result", cal_frame)

    # If CAL is Ok, auto-promote A03.
    if scenario.cal_boot_status == "Ok":
        try:
            REGISTRY._auto_promote_checklist(
                flight.flight_id, "A03", "green",
                notes=f"REHEARSAL CAL APPLIED · fp:{scenario.cal_fingerprint}",
            )
        except (KeyError, ValueError):
            pass

    return session


def inject_fault(session_id: str, fault_knob: str) -> Dict[str, Any]:
    """Schedule a fault injection in the rehearsal session.

    Today this records the fault in the session log; the actual
    MockServoHal injection is wired when J-MFI Phase 5 (operator
    reach) lands. The rehearsal infrastructure is ready.
    """
    with _LOCK:
        session = _ACTIVE_SESSIONS.get(session_id)
        if session is None:
            raise KeyError(f"unknown rehearsal session {session_id!r}")
        session.faults_injected.append(fault_knob)
    return {"ok": True, "fault": fault_knob, "session": session.to_dict()}


def finish_rehearsal(
    session_id: str,
    outcome: Literal["success", "cancelled", "failed"],
    operator_notes: str = "",
) -> RehearsalSession:
    """Close a rehearsal session + append to the completed log."""
    with _LOCK:
        session = _ACTIVE_SESSIONS.pop(session_id, None)
        if session is None:
            raise KeyError(f"unknown rehearsal session {session_id!r}")
        session.outcome = outcome
        session.operator_notes = operator_notes
        session.finished_at = datetime.now(timezone.utc).isoformat()
        _COMPLETED_LOG.append(session)
    return session


def get_log(operator_id: Optional[str] = None) -> List[Dict[str, Any]]:
    """Return the rehearsal log, optionally filtered by operator."""
    with _LOCK:
        log = list(_COMPLETED_LOG)
    if operator_id:
        log = [s for s in log if s.operator_id == operator_id]
    return [s.to_dict() for s in log]


def count_successful(operator_id: str) -> int:
    """Count successful rehearsals for commissioning gate."""
    with _LOCK:
        return sum(
            1
            for s in _COMPLETED_LOG
            if s.operator_id == operator_id and s.outcome == "success"
        )


# Commissioning gate — configurable minimum successful rehearsals.
_MIN_SUCCESSFUL_REHEARSALS = 0  # Default OFF in dev builds.


def check_commissioning(operator_id: str) -> Dict[str, Any]:
    """Return commissioning status for an operator."""
    completed = count_successful(operator_id)
    required = _MIN_SUCCESSFUL_REHEARSALS
    return {
        "operator_id": operator_id,
        "completed": completed,
        "required": required,
        "commissioned": completed >= required,
    }
