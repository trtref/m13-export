"""Ground Control Station endpoints (DESIGN_VISION §10.1).

REST + WebSocket facade over `flight_state.FlightRegistry`.

Endpoints (all under `/api/gcs/*` except the WS):
    POST   /flights                            create a flight
    GET    /flights                            list flights (filter by status)
    GET    /flights/{id}                       detail
    DELETE /flights/{id}                       archive / drop
    POST   /flights/{id}/checklist             update one checklist item
    POST   /flights/{id}/arm                   flight_director only
    POST   /flights/{id}/launch                flight_director only
    POST   /flights/{id}/command               flight_director only
    POST   /flights/{id}/recovery/last-known   record final fix
    POST   /flights/{id}/telemetry             ingest non-hardware JSON telemetry
    POST   /flights/{id}/board-telemetry       ingest authenticated bridge_v1 bytes
    GET    /flights/{id}/blackbox              engineer+ — CSV download
    WS     /ws/gcs/{id}                        multi-client live stream
"""
from __future__ import annotations

import asyncio
import json
import logging
import math
from typing import Any, Dict, List, Literal, Mapping, Optional

import numpy as np
from fastapi import (
    APIRouter,
    Depends,
    File,
    Form,
    HTTPException,
    Query,
    Request,
    UploadFile,
    WebSocket,
    WebSocketDisconnect,
)
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, Field, field_validator, model_validator

from shared.protocol.python import bridge_v1 as bridge_v1

from m13_py.csv_table import CsvTableFormatError, read_csv_path, read_csv_text

from .analysis import analyse as analyse_flight
from .anomaly import Anomaly, detect as detect_anomalies
from .events import extract_events
from ._flight_execution_containment import reject_flight_execution_v2
from .auth import current_user, require_role, verify_token
from .diagnostic import diagnose as run_diagnostic
from .flight_state import REGISTRY, FlightStatus, _flights_root
from . import audit, preflight_checklist
import m13_py
from .presets import build_simulator
from .integrator_policy import DEFAULT_SIM_DT_S
from .schemas import RunRequest, SnapshotOut
from .narration import narrate as build_narrative
from .sensitivity import run_sweep as run_sensitivity_sweep, sweepable_knobs
from .tuning import generate_patch as build_tuning_patch
from .tuning import predict_improvement as predict_patch_improvement
from .tuning import run_iterative as run_iterative_tune
from .tuner import (
    Constraint as TunerConstraint,
    SearchKnob,
    gains_to_yaml_diff,
    list_baseline_knobs,
    list_objective_metrics,
    run_search,
)

logger = logging.getLogger(__name__)


# J-FAULT.7.3.WIDER-SWEEP — F.3 telemetry_loss gate helper for GCS.
def _is_gcs_telemetry_suppressed(req: RunRequest, t_s: float) -> bool:
    """Check if the REST telemetry broadcast at time ``t_s`` should be
    suppressed. Uses the request's Pydantic ``comms_fault.telemetry_loss``
    field directly (the GCS ``build_simulator`` path does not attach a
    CommsFaultManager to the simulator).
    """
    cf = getattr(req, "comms_fault", None)
    if cf is None or cf.telemetry_loss is None:
        return False
    tl = cf.telemetry_loss
    if not math.isfinite(t_s):
        return False
    if t_s < tl.t_start_s:
        return False
    if tl.t_end_s > 0.0 and t_s > tl.t_end_s:
        return False
    return tl.channel in ("rest", "both")


_D2R = math.pi / 180.0


def _quat_from_launch_angles(pitch_deg: float, heading_deg: float) -> np.ndarray:
    """Body→NED quaternion for launch pitch + heading (ZYX Hamilton)."""
    return m13_py.math.euler_to_quaternion(0.0, pitch_deg * _D2R, heading_deg * _D2R)


def _initial_velocity(speed_m_s: float, quat: np.ndarray) -> np.ndarray:
    """Body +X velocity expressed in NED."""
    if speed_m_s == 0.0:
        return np.zeros(3)
    R = m13_py.math.quaternion_to_rotation_matrix(quat)
    return R @ np.array([speed_m_s, 0.0, 0.0])


router = APIRouter(prefix="/api/gcs", tags=["gcs"])


# ─── Request / response schemas ─────────────────────────────────────────────
class CommandRequest(BaseModel):
    action: Literal["override", "waypoint", "arm", "disarm"]
    payload: Dict[str, Any] = Field(default_factory=dict)


# ─── J-CAR Phase 1 (2026-06-27) — cal_load_result frame ────────────────────
#
# Vehicle-emitted frame at boot confirming the CAL record the operator
# flashed is the CAL the EKF is actually using. Surfaces on the GCS
# as a "CAL APPLIED" receipt + auto-promotes checklist item A03 when
# the applied bias matches the operator-pushed coefficients.
#
# Mirrors the planned `embedded/runtime/include/jihad/telemetry/
# cal_load_result_frame.hpp` struct; the server + UI contract is
# stable today so the embedded emitter can land without API drift.
class CalLoadResultFrame(BaseModel):
    """Vehicle-side calibration load result.

    Emitted once at boot after `apply_calibration`. The GCS surfaces
    this as a receipt + the checklist auto-promoter uses it to verify
    A03 ("IMU calibration current") without operator attestation.
    """
    boot_timestamp_us: int = Field(
        ...,
        ge=0,
        description="Monotonic boot timestamp (µs) when the CAL load was attempted.",
    )
    status: Literal["Ok", "UninitializedFlash", "SignatureUnverified", "StructuralInvalid"] = Field(
        ...,
        description="Load outcome. Ok = CAL loaded + signature verified + struct valid.",
    )
    cal_key_fingerprint: str = Field(
        "",
        max_length=16,
        description="First 8 bytes of SHA-256(public_key) as hex. Empty when status != Ok.",
    )
    gyro_applied_bias: List[float] = Field(
        default_factory=lambda: [0.0, 0.0, 0.0],
        description="Gyro bias the EKF is using (rad/s), [x,y,z]. Identity when status != Ok.",
    )
    accel_applied_bias: List[float] = Field(
        default_factory=lambda: [0.0, 0.0, 0.0],
        description="Accel bias the EKF is using (m/s²), [x,y,z]. Identity when status != Ok.",
    )
    mag_applied_hard_iron: List[float] = Field(
        default_factory=lambda: [0.0, 0.0, 0.0],
        description="Mag hard-iron correction (µT), [x,y,z]. Zero when mag adapter not landed.",
    )
    bsp_verifier_name: str = Field(
        "",
        max_length=16,
        description="BSP verifier name (e.g. 'monocypher'). Empty when status != Ok.",
    )


class LastKnownRequest(BaseModel):
    lat: float = Field(..., ge=-90.0, le=90.0, allow_inf_nan=False)
    lon: float = Field(..., ge=-180.0, le=180.0, allow_inf_nan=False)
    alt: float = Field(..., allow_inf_nan=False)
    source: Literal["telemetry", "rdf", "visual"] = "telemetry"


class TelemetryFrame(BaseModel):
    """One sample. Mirrors `web/src/lib/mock-telemetry.ts:TelemetrySample`."""
    t: float = Field(..., ge=0.0, allow_inf_nan=False)
    # Height above the launch pad (SnapshotOut.altitude), not world altitude.
    # Optional is intentional: NavState v3 does not carry air-data, thrust,
    # or body acceleration. Missing board quantities remain unavailable;
    # they are never filled with simulator-looking zeros or 1 g.
    alt: Optional[float] = Field(None, allow_inf_nan=False)
    speed: Optional[float] = Field(None, ge=0.0, allow_inf_nan=False)
    vz: Optional[float] = Field(None, allow_inf_nan=False)
    g: Optional[float] = Field(None, allow_inf_nan=False)
    q: Optional[float] = Field(None, allow_inf_nan=False)
    thrust: Optional[float] = Field(None, allow_inf_nan=False)
    pitch: Optional[float] = Field(None, allow_inf_nan=False)
    roll: Optional[float] = Field(None, allow_inf_nan=False)
    yaw: Optional[float] = Field(None, allow_inf_nan=False)
    lat: Optional[float] = Field(None, ge=-90.0, le=90.0, allow_inf_nan=False)
    lon: Optional[float] = Field(None, ge=-180.0, le=180.0, allow_inf_nan=False)
    phase: str = "boost"
    # Plant-computed atmosphere truth (Rule #108). Optional so a real-bridge
    # frame without an air-data estimate simply omits them; downstream Mach-
    # crossing extraction then falls back gracefully (see events._frame_mach).
    mach: Optional[float] = Field(None, allow_inf_nan=False)
    speed_of_sound: Optional[float] = Field(None, allow_inf_nan=False)
    # Native body rates and actual post-actuator positions. Wire units stay
    # radians; display conversion belongs at the perceptual UI boundary.
    omega_body: Optional[List[float]] = None
    fin_deflections: Optional[List[float]] = None
    # Ground-relative velocity in launch-local NED. Optional because older
    # radios and imported logs may only report scalar speed.
    vel_n: Optional[float] = Field(None, allow_inf_nan=False)
    vel_e: Optional[float] = Field(None, allow_inf_nan=False)
    vel_d: Optional[float] = Field(None, allow_inf_nan=False)
    # J-R7.8.6 BUG-06 fix — explicit provenance so demo / synthetic
    # frames cannot masquerade as real telemetry. The post-flight
    # archive, anomaly classifier, and audit chain key off this so
    # any frame with `mock=true` is excluded from the certifiable
    # evidence pile.
    #
    # Set by:
    #   * `web/src/views/GcsLiveView.vue::startDemoTelemetry`
    #     (explicit operator opt-in, badge surfaces in the cockpit).
    #   * `runEngine` C++ bridge keeps it false (real 6-DOF samples).
    #
    # See also `docs/system/MOCK_DEBT.yaml#gcs-live-demo-telemetry`.
    mock: bool = False
    source: Literal["hardware", "sim", "demo", "replay", "unknown"] = "unknown"

    # Navigation and phase diagnostics carried by the board NavState v3 frame.
    nav_health: Optional[
        Literal["uninitialized", "healthy", "degraded", "failed"]
    ] = None
    nav_state_valid: Optional[bool] = None
    nav_failure_reason: Optional[str] = None
    nav_failure_reason_code: Optional[int] = Field(None, ge=0, le=255)
    nav_reset_count: Optional[int] = Field(None, ge=0)
    nav_failed_ticks: Optional[int] = Field(None, ge=0)
    bridge_schema_version: Optional[int] = Field(None, ge=0, le=65535)
    board_sample_time_us: Optional[int] = Field(None, ge=0)
    phase_start_time_s: Optional[float] = Field(
        None, ge=0.0, allow_inf_nan=False
    )
    phase_epoch: Optional[int] = Field(None, ge=0, le=0xFFFFFFFF)
    phase_transition_reason: Optional[
        Literal[
            "initialization",
            "auto_arm_initialization",
            "free_flight_initialization",
            "preflight_complete",
            "armed_commanded",
            "launch_acceleration_confirmed",
            "launch_hold_elapsed",
            "burnout_confirmed",
            "burnout_hold_near_space",
            "burnout_hold_coast",
            "terminal_range_reached",
            "terminal_altitude_reached",
            "near_space_boundary_reached",
            "exoatmosphere_boundary_reached",
            "apogee_confirmed",
            "apogee_hold_elapsed",
            "descent_terminal_altitude",
            "impact_prep_altitude",
            "impact_altitude",
            "impact_hold_elapsed",
            "stage_separation_complete",
            "navigation_failure",
            "external_safety_request",
        ]
    ] = None
    phase_transition_reason_code: Optional[int] = Field(None, ge=0, le=22)
    burnout_evidence: Optional[
        Literal["none", "thrust_and_acceleration", "scheduled_time_and_acceleration"]
    ] = None
    burnout_evidence_code: Optional[int] = Field(None, ge=0, le=2)
    burnout_accel_body_x_m_s2: Optional[float] = Field(
        None, allow_inf_nan=False
    )
    burnout_threshold_m_s2: Optional[float] = Field(
        None, ge=0.0, allow_inf_nan=False
    )

    @field_validator("omega_body", "fin_deflections")
    @classmethod
    def _validate_finite_vectors(
        cls,
        value: Optional[List[float]],
        info: Any,
    ) -> Optional[List[float]]:
        if value is None:
            return None
        if info.field_name == "omega_body" and len(value) != 3:
            raise ValueError("omega_body must contain exactly three body rates")
        if any(not math.isfinite(component) for component in value):
            raise ValueError(f"{info.field_name} must contain only finite values")
        return value

    @model_validator(mode="after")
    def _validate_provenance_and_nav(self) -> "TelemetryFrame":
        if self.source in ("sim", "demo") and not self.mock:
            raise ValueError(f"source={self.source} requires mock=true")
        if self.source == "hardware" and self.mock:
            raise ValueError("source=hardware requires mock=false")
        if self.nav_health is not None and self.nav_state_valid is not None:
            expected_valid = self.nav_health in ("healthy", "degraded")
            if self.nav_state_valid != expected_valid:
                raise ValueError(
                    f"navigation health={self.nav_health} requires "
                    f"nav_state_valid={expected_valid}"
                )
        if self.phase_start_time_s is not None and self.phase_start_time_s > self.t:
            raise ValueError("phase_start_time_s must not exceed sample time")
        # Hardware provenance cannot be minted through this generic model:
        # the JSON endpoint rejects it and the board endpoint constructs the
        # model only after decoding the mandatory NavState v3 phase fields.
        # Keeping optionality here is required for sim/demo/replay frames.
        if self.burnout_evidence == "none" and (
            self.burnout_accel_body_x_m_s2 is not None
        ):
            raise ValueError(
                "burnout acceleration requires non-none burnout evidence"
            )
        return self


_NAV_HEALTH_BY_CODE = {
    0: "uninitialized",
    1: "healthy",
    2: "degraded",
    3: "failed",
}
_NAV_FAILURE_BY_CODE = {
    0: "none",
    1: "non_finite_state_or_covariance",
    2: "position_envelope_exceeded",
    3: "velocity_envelope_exceeded",
    4: "covariance_envelope_exceeded",
    5: "innovation_rejection_lockout",
    6: "missing_flight_initialization",
    7: "unsupported_flight_input",
    8: "invalid_imu_measurement",
    9: "invalid_gps_measurement",
    10: "invalid_barometer_measurement",
    11: "invalid_magnetometer_measurement",
    12: "invalid_alignment_measurement",
}
_FLIGHT_PHASE_BY_CODE = {
    0: "safe_on_pad",
    1: "preflight",
    2: "armed",
    3: "launch",
    4: "powered_ascent",
    5: "burnout",
    6: "coast_ascent",
    7: "near_space_ascent",
    8: "exoatm_coast",
    9: "apogee",
    10: "midcourse",
    11: "terminal",
    12: "impact_prep",
    13: "impact",
    14: "mission_complete",
    255: "safe_mode",
}
_PHASE_TRANSITION_REASON_BY_CODE = {
    0: "initialization",
    1: "auto_arm_initialization",
    2: "free_flight_initialization",
    3: "preflight_complete",
    4: "armed_commanded",
    5: "launch_acceleration_confirmed",
    6: "launch_hold_elapsed",
    7: "burnout_confirmed",
    8: "burnout_hold_near_space",
    9: "burnout_hold_coast",
    10: "terminal_range_reached",
    11: "terminal_altitude_reached",
    12: "near_space_boundary_reached",
    13: "exoatmosphere_boundary_reached",
    14: "apogee_confirmed",
    15: "apogee_hold_elapsed",
    16: "descent_terminal_altitude",
    17: "impact_prep_altitude",
    18: "impact_altitude",
    19: "impact_hold_elapsed",
    20: "stage_separation_complete",
    21: "navigation_failure",
    22: "external_safety_request",
}
_BURNOUT_EVIDENCE_BY_CODE = {
    0: "none",
    1: "thrust_and_acceleration",
    2: "scheduled_time_and_acceleration",
}
_MAX_BOARD_NAV_BATCH_FRAMES = 10


class ReleaseVectorNed(BaseModel):
    north_m_s: float = Field(..., allow_inf_nan=False)
    east_m_s: float = Field(..., allow_inf_nan=False)
    down_m_s: float = Field(..., allow_inf_nan=False)


class RecordedLaunchPose(BaseModel):
    available: bool
    reason: Optional[str] = None
    flight_id: str
    sample_index: Optional[int] = Field(None, ge=0)
    sample_time_s: Optional[float] = Field(None, ge=0.0, allow_inf_nan=False)
    heading_deg: Optional[float] = Field(None, ge=0.0, lt=360.0, allow_inf_nan=False)
    pitch_deg: Optional[float] = Field(None, ge=-90.0, le=90.0, allow_inf_nan=False)
    roll_deg: Optional[float] = Field(None, ge=-180.0, le=180.0, allow_inf_nan=False)
    speed_m_s: Optional[float] = Field(None, ge=0.0, le=20_000.0, allow_inf_nan=False)
    release_vector_ned_m_s: Optional[ReleaseVectorNed] = None
    release_vector_reason: Optional[str] = None
    provenance: Literal["hardware", "sim", "demo", "replay", "unknown"]
    derivation: str


# ─── REST routes ────────────────────────────────────────────────────────────
# ── Real-flight CSV upload ────────────────────────────────────────────────
# Required + tolerated columns. Anything else in the upload is ignored.
_REQUIRED_COLS = {"t", "alt", "speed"}
_KNOWN_COLS = {
    "t", "alt", "speed", "vz", "g", "q", "thrust",
    "pitch", "roll", "yaw", "lat", "lon", "phase",
    "mach", "speed_of_sound", "omega_body", "fin_deflections",
    "vel_n", "vel_e", "vel_d", "mock", "source",
    "nav_health", "nav_state_valid", "nav_failure_reason",
    "nav_failure_reason_code", "nav_reset_count", "nav_failed_ticks",
    "bridge_schema_version", "board_sample_time_us",
    "phase_start_time_s", "phase_epoch", "phase_transition_reason",
    "phase_transition_reason_code", "burnout_evidence",
    "burnout_evidence_code", "burnout_accel_body_x_m_s2",
    "burnout_threshold_m_s2",
}
_TELEMETRY_VECTOR_COLS = frozenset({"omega_body", "fin_deflections"})
_TELEMETRY_BOOL_COLS = frozenset({"mock", "nav_state_valid"})


def _parse_telemetry_vector_cell(
    value: str,
    *,
    field_name: str,
    source: str,
) -> List[float]:
    try:
        decoded = json.loads(value)
    except json.JSONDecodeError as exc:
        raise CsvTableFormatError(
            f"{source}: {field_name} must be a JSON numeric array"
        ) from exc
    if not isinstance(decoded, list):
        raise CsvTableFormatError(
            f"{source}: {field_name} must be a JSON numeric array"
        )
    if any(
        isinstance(component, bool)
        or not isinstance(component, (int, float))
        or not math.isfinite(float(component))
        for component in decoded
    ):
        raise CsvTableFormatError(
            f"{source}: {field_name} must contain only finite numeric values"
        )
    if field_name == "omega_body" and len(decoded) != 3:
        raise CsvTableFormatError(
            f"{source}: omega_body must contain exactly three body rates"
        )
    return [float(component) for component in decoded]


def _decode_telemetry_csv_row(
    row: Mapping[Optional[str], Optional[str]],
    *,
    source: str,
) -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    for key, value in row.items():
        if key is None or value in ("", None):
            continue
        if key in _TELEMETRY_VECTOR_COLS:
            out[key] = _parse_telemetry_vector_cell(
                value,
                field_name=key,
                source=source,
            )
            continue
        if key in _TELEMETRY_BOOL_COLS:
            text = value.strip().lower()
            if text not in {"true", "false", "1", "0"}:
                raise CsvTableFormatError(
                    f"{source}: {key} must be true, false, 1, or 0"
                )
            out[key] = text in {"true", "1"}
            continue
        try:
            numeric = float(value)
        except (TypeError, ValueError):
            out[key] = value
            continue
        if not math.isfinite(numeric):
            raise CsvTableFormatError(f"{source}: {key} must be finite")
        out[key] = numeric
    return out


def _classify_phase(thrust: float, vz: float, alt: float) -> str:
    """Synthesise a phase tag when the upload omits it.

    Mirrors the rules used in `_snapshot_to_frame` so analysis output is
    consistent between simulated and uploaded logs.
    """
    if thrust > 50.0:
        return "boost"
    if vz < -2.0:    # NED: down +z, so ascending is vz<0; we flipped earlier.
        return "coast"
    # Here `vz` may already be ENU-up positive (uploaded) — handle both.
    if vz > 2.0:
        return "coast"
    if abs(vz) < 5.0 and alt > 100.0:
        return "apogee"
    return "terminal"


@router.post("/flights/upload")
async def upload_real_flight(
    file: UploadFile = File(..., description="CSV with at least t, alt, speed columns"),
    rocketId: str = Form(...),
    missionName: str = Form(...),
    launchLat: Optional[float] = Form(None),
    launchLon: Optional[float] = Form(None),
    launchAlt: Optional[float] = Form(None),
    geofenceRadiusM: Optional[float] = Form(None),
    _: str = Depends(require_role("engineer", "flight_director", "approver")),
) -> Dict[str, Any]:
    """Ingest a real flight's black-box CSV as a recovered flight.

    The flight is created in the registry with status `recovered`, the
    CSV is rewritten in the canonical schema, and the standard analysis /
    diagnostic / replay pipeline becomes immediately available.

    Required columns: `t`, `alt`, `speed`. Optional: `vz`, `g`, `q`,
    `thrust`, `pitch`, `roll`, `yaw`, `lat`, `lon`, `phase`. Missing
    optional columns are filled with safe defaults (g=1.0, lat/lon = 0,
    phase auto-classified from `thrust`+`vz`+`alt`).
    """
    # Read + decode the upload (small files only — black-boxes are typically
    # < 5 MB even for long flights).
    raw = await file.read()
    if len(raw) > 32 * 1024 * 1024:
        raise HTTPException(status_code=413, detail="upload exceeds 32 MB")
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise HTTPException(status_code=400, detail="file must be UTF-8 CSV")

    try:
        table = read_csv_text(text, source=file.filename or "uploaded CSV")
    except CsvTableFormatError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    reader = table.dict_rows()
    cols = set(table.header.cells)
    missing = _REQUIRED_COLS - cols
    if missing:
        raise HTTPException(
            status_code=400,
            detail=f"CSV missing required columns: {sorted(missing)}",
        )

    # Validate the new physical-truth cells before creating a flight record.
    # A malformed vector is corrupt evidence, not a row that can be silently
    # skipped while the upload still reports success.
    try:
        for record, row in zip(table.rows, table.dict_rows()):
            source = f"{table.source}:{record.line_number}"
            for column in _TELEMETRY_VECTOR_COLS:
                if row.get(column) not in (None, ""):
                    _parse_telemetry_vector_cell(
                        row[column],
                        field_name=column,
                        source=source,
                    )
            for column in ("mach", "speed_of_sound"):
                if row.get(column) not in (None, ""):
                    value = float(row[column])
                    if not math.isfinite(value):
                        raise CsvTableFormatError(
                            f"{source}: {column} must be finite"
                        )
    except (CsvTableFormatError, TypeError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    # Build the flight first so we know where to write the CSV.
    flight = REGISTRY.create(
        rocket_id=rocketId,
        mission_name=missionName,
        signed_cert_hash=None,
        launch_lat=launchLat,
        launch_lon=launchLon,
        launch_alt=launchAlt,
        geofence_radius_m=geofenceRadiusM,
    )

    # Coerce + write into the canonical black-box schema. The writer
    # already created an empty CSV with headers; we append-flush per row.
    sample_count = 0
    has_phase = "phase" in cols
    for row in reader:
        try:
            sample = {
                "t": float(row.get("t", 0) or 0),
                "alt": float(row.get("alt", 0) or 0),
                "speed": float(row.get("speed", 0) or 0),
                "phase": (
                    row.get("phase") if has_phase and row.get("phase")
                    else _classify_phase(
                        float(row.get("thrust", 0) or 0),
                        float(row.get("vz", 0) or 0),
                        float(row.get("alt", 0) or 0),
                    )
                ),
                # An uploaded black box is replay evidence. Upload authority
                # cannot attest a currently live silicon transport.
                "source": "replay",
            }
            # Preserve presence. Missing attitude/vector columns must remain
            # absent so diagnostics cannot mistake importer defaults for
            # recorded evidence.
            for _col in (
                "vz", "g", "q", "thrust", "pitch", "roll", "yaw",
                "lat", "lon", "vel_n", "vel_e", "vel_d",
            ):
                if _col in cols and row.get(_col) not in (None, ""):
                    sample[_col] = float(row[_col])
            if "mock" in cols and row.get("mock") not in (None, ""):
                _mock_text = str(row["mock"]).strip().lower()
                if _mock_text not in {"true", "false", "1", "0"}:
                    raise ValueError(f"invalid mock provenance {row['mock']!r}")
                sample["mock"] = _mock_text in {"true", "1"}
            # Preserve plant-computed atmosphere truth when the uploaded
            # log carries it, so event extraction reads the real Mach
            # (Rule #108) rather than re-deriving it.
            for _col in ("mach", "speed_of_sound"):
                if row.get(_col) not in (None, ""):
                    value = float(row[_col])
                    if not math.isfinite(value):
                        raise ValueError(f"{_col} must be finite")
                    sample[_col] = value
            for _col in _TELEMETRY_VECTOR_COLS:
                if row.get(_col) not in (None, ""):
                    sample[_col] = _parse_telemetry_vector_cell(
                        row[_col],
                        field_name=_col,
                        source=file.filename or "uploaded CSV",
                    )
        except (TypeError, ValueError) as exc:
            REGISTRY._writers[flight.flight_id].append_event(  # noqa: SLF001
                "upload_row_error", {"row": sample_count, "error": str(exc)},
            )
            continue
        REGISTRY.record_telemetry(flight.flight_id, sample)
        sample_count += 1

    # Mark as recovered so the post-flight + diagnose pages are instantly
    # available without further state transitions.
    REGISTRY.transition(flight.flight_id, "ready", by="upload")
    REGISTRY.transition(flight.flight_id, "armed", by="upload")
    REGISTRY.transition(flight.flight_id, "flying", by="upload")
    REGISTRY.transition(flight.flight_id, "recovering", by="upload")
    REGISTRY.transition(flight.flight_id, "recovered", by="upload")

    REGISTRY._writers[flight.flight_id].append_event(  # noqa: SLF001
        "upload_complete",
        {"filename": file.filename, "samples": sample_count, "columns": sorted(cols)},
    )

    return {
        **flight.to_summary(),
        "uploadSamples": sample_count,
        "filename": file.filename,
    }


@router.post("/flights")
def create_flight(_: str = Depends(current_user)) -> Dict[str, Any]:
    reject_flight_execution_v2("gcs_create_flight")


@router.get("/flights")
def list_flights(
    status: Optional[FlightStatus] = None,
    limit: int = Query(100, ge=1, le=1000),
    _: str = Depends(current_user),
) -> List[Dict[str, Any]]:
    return [f.to_summary() for f in REGISTRY.list(status=status, limit=limit)]


@router.get("/flights/{flight_id}")
def get_flight(flight_id: str, _: str = Depends(current_user)) -> Dict[str, Any]:
    try:
        return REGISTRY.get(flight_id).to_detail()
    except KeyError:
        raise HTTPException(status_code=404, detail="flight not found")


@router.delete("/flights/{flight_id}", status_code=204)
def delete_flight(
    flight_id: str,
    _: str = Depends(require_role("flight_director", "engineer")),  # noqa: ARG001
) -> None:
    del flight_id
    reject_flight_execution_v2("gcs_delete_flight")


@router.get("/checklist/items")
def get_checklist_schema(_: str = Depends(current_user)) -> Dict[str, Any]:
    """J-17.1: serve the canonical 22-item preflight schema.

    The Vue ``GcsPreflightView`` fetches this on mount instead of
    hard-coding the list, so adding or renaming items is a backend-only
    change. ``version`` is stamped into every audit row written by the
    registry — post-flight verification can confirm an operator was
    checking against the *expected* schema, not a drift.
    """
    return preflight_checklist.schema_payload()


@router.post("/flights/{flight_id}/checklist")
def update_checklist(
    flight_id: str,
    _: str = Depends(require_role("engineer", "flight_director")),  # noqa: ARG001
) -> Dict[str, Any]:
    del flight_id
    reject_flight_execution_v2("gcs_checklist_update")


@router.post("/flights/{flight_id}/arm")
async def arm_flight(
    flight_id: str,
    actor: str = Depends(require_role("flight_director")),  # noqa: ARG001
) -> Dict[str, Any]:
    del flight_id
    reject_flight_execution_v2("gcs_arm")


@router.post("/flights/{flight_id}/launch")
async def launch_flight(
    flight_id: str,
    actor: str = Depends(require_role("flight_director")),  # noqa: ARG001
) -> Dict[str, Any]:
    del flight_id
    reject_flight_execution_v2("gcs_launch")


@router.post("/flights/{flight_id}/command")
async def issue_command(
    flight_id: str,
    body: CommandRequest,
    actor: str = Depends(require_role("flight_director")),
) -> Dict[str, Any]:
    # The current boards are fire-and-forget and expose no authenticated RF
    # command transport.  Keeping this endpoint as an explicit tombstone
    # prevents old clients from interpreting a local WebSocket broadcast as a
    # vehicle command.
    raise HTTPException(
        status_code=410,
        detail={
            "reason": "postlaunch_command_authority_removed",
            "action": body.action,
            "message": (
                "override/waypoint/arm/disarm commands are not transmitted. "
                "Use the dedicated pre-launch arm/disarm workflow; after launch "
                "GCS is telemetry-only."
            ),
        },
    )


@router.post("/flights/{flight_id}/recovery/last-known")
def record_last_known(
    flight_id: str,
    body: LastKnownRequest,
    actor: str = Depends(require_role("engineer", "flight_director")),  # noqa: ARG001
) -> Dict[str, Any]:
    try:
        flight = REGISTRY.set_last_known_position(flight_id, body.lat, body.lon, body.alt, body.source)
    except KeyError:
        raise HTTPException(status_code=404, detail="flight not found")
    return flight.to_summary()


@router.post("/flights/{flight_id}/telemetry")
async def ingest_telemetry(
    flight_id: str,
    frame: TelemetryFrame,
    _: str = Depends(current_user),
) -> Dict[str, Any]:
    """Ingest a single telemetry sample.

    Wired by the live engine bridge; also useful for tests + replay
    injection. Triggers a black-box CSV append + WS broadcast.
    """
    if frame.source == "hardware":
        raise HTTPException(
            status_code=422,
            detail=(
                "JSON telemetry cannot attest source=hardware; send the "
                "bridge_v1 NavState bytes to /board-telemetry"
            ),
        )
    sample = frame.model_dump()
    try:
        REGISTRY.record_telemetry(flight_id, sample)
    except KeyError:
        raise HTTPException(status_code=404, detail="flight not found")
    anomalies = await _publish_telemetry(flight_id, sample)
    # Return a small acknowledgement payload so the endpoint stays contract-
    # compliant (2026-06-29): previous behavior accidentally fell through
    # without returning a dict, causing ResponseValidationError under the
    # annotated return type and breaking telemetry ingest consumers.
    flight = REGISTRY.get(flight_id)
    return {
        "ok": True,
        "sampleCount": flight.sample_count,
        "anomalies": [anomaly.to_dict() for anomaly in anomalies],
    }


async def _publish_telemetry(
    flight_id: str, sample: Dict[str, Any]
) -> List[Anomaly]:
    """Fan out one committed sample and its server-authoritative anomalies."""
    await REGISTRY.broadcast(flight_id, {"type": "telemetry", "data": sample})
    anomalies = detect_anomalies(sample)
    for anomaly in anomalies:
        REGISTRY._writers[flight_id].append_event(  # noqa: SLF001
            "anomaly", anomaly.to_dict()
        )
        await REGISTRY.broadcast(
            flight_id, {"type": "anomaly", **anomaly.to_dict()}
        )
    return anomalies


def _quaternion_to_euler_deg(
    qw: float, qx: float, qy: float, qz: float
) -> tuple[float, float, float]:
    """Body→NED Hamilton quaternion to roll/pitch/yaw degrees."""
    sinr = 2.0 * (qw * qx + qy * qz)
    cosr = 1.0 - 2.0 * (qx * qx + qy * qy)
    roll = math.atan2(sinr, cosr)
    sinp = 2.0 * (qw * qy - qz * qx)
    pitch = math.asin(max(-1.0, min(1.0, sinp)))
    siny = 2.0 * (qw * qz + qx * qy)
    cosy = 1.0 - 2.0 * (qy * qy + qz * qz)
    yaw = math.atan2(siny, cosy)
    return math.degrees(roll), math.degrees(pitch), math.degrees(yaw)


def _board_nav_frame_to_telemetry(
    frame: bridge_v1.NavStateFrame,
    *,
    launch_lat: float,
    launch_lon: float,
) -> TelemetryFrame:
    """Map a validated NavState v3 frame without inventing missing physics."""
    health = _NAV_HEALTH_BY_CODE.get(frame.nav_health)
    failure = _NAV_FAILURE_BY_CODE.get(frame.failure_reason)
    phase = _FLIGHT_PHASE_BY_CODE.get(frame.flight_phase)
    transition_reason = _PHASE_TRANSITION_REASON_BY_CODE.get(
        frame.phase_transition_reason
    )
    burnout_evidence = _BURNOUT_EVIDENCE_BY_CODE.get(frame.burnout_evidence)
    if health is None:
        raise ValueError(f"unknown NavigationHealth code {frame.nav_health}")
    if failure is None:
        raise ValueError(
            f"unknown NavigationFailureReason code {frame.failure_reason}"
        )
    if phase is None:
        raise ValueError(f"unknown FlightPhase code {frame.flight_phase}")
    if transition_reason is None:
        raise ValueError(
            "unknown FlightPhaseTransitionReason code "
            f"{frame.phase_transition_reason}"
        )
    if burnout_evidence is None:
        raise ValueError(
            f"unknown BurnoutEvidence code {frame.burnout_evidence}"
        )
    expected_valid = health in ("healthy", "degraded")
    if frame.state_valid != expected_valid:
        raise ValueError(
            f"navigation health={health} requires state_valid={expected_valid}"
        )
    if health in ("uninitialized", "healthy") and failure != "none":
        raise ValueError(
            f"navigation health={health} requires failure_reason=none"
        )
    if health == "failed" and failure == "none":
        raise ValueError("failed navigation requires a failure reason")
    if frame.flight_phase == 255 and transition_reason not in (
        "navigation_failure", "external_safety_request"
    ):
        raise ValueError("SafeMode requires an explicit safety transition reason")
    if transition_reason == "burnout_confirmed" and burnout_evidence == "none":
        raise ValueError("burnout transition requires physical burnout evidence")

    values: Dict[str, Any] = {
        "t": frame.sample_time_us * 1e-6,
        "phase": phase,
        "source": "hardware",
        "mock": False,
        "nav_health": health,
        "nav_state_valid": frame.state_valid,
        "nav_failure_reason": failure,
        "nav_failure_reason_code": frame.failure_reason,
        "nav_reset_count": frame.reset_count,
        "nav_failed_ticks": frame.nav_failed_ticks,
        "bridge_schema_version": frame.schema_version,
        "board_sample_time_us": frame.sample_time_us,
        "phase_start_time_s": frame.phase_start_time_us * 1e-6,
        "phase_epoch": frame.phase_epoch,
        "phase_transition_reason": transition_reason,
        "phase_transition_reason_code": frame.phase_transition_reason,
        "burnout_evidence": burnout_evidence,
        "burnout_evidence_code": frame.burnout_evidence,
        "burnout_accel_body_x_m_s2": (
            frame.burnout_accel_body_x_m_s2
            if burnout_evidence != "none"
            else None
        ),
        "burnout_threshold_m_s2": frame.burnout_threshold_m_s2,
    }

    # A failed/invalid estimator may retain a last numerical state. Do not
    # surface that held state as a measurement at this new telemetry receipt.
    if frame.state_valid:
        physical = (
            frame.pos_n_m, frame.pos_e_m, frame.pos_d_m,
            frame.vel_n_mps, frame.vel_e_mps, frame.vel_d_mps,
            frame.q_w, frame.q_x, frame.q_y, frame.q_z,
        )
        if not all(math.isfinite(value) for value in physical):
            raise ValueError("state_valid NavState contains non-finite kinematics")
        quaternion_norm = math.sqrt(
            frame.q_w * frame.q_w + frame.q_x * frame.q_x +
            frame.q_y * frame.q_y + frame.q_z * frame.q_z
        )
        if abs(quaternion_norm - 1.0) > 1e-3:
            raise ValueError(
                f"state_valid NavState quaternion norm is {quaternion_norm:.6f}"
            )
        roll, pitch, yaw = _quaternion_to_euler_deg(
            frame.q_w, frame.q_x, frame.q_y, frame.q_z
        )
        lat, lon = _ned_to_geodetic(
            [frame.pos_n_m, frame.pos_e_m, frame.pos_d_m],
            launch_lat,
            launch_lon,
        )
        values.update({
            "alt": -frame.pos_d_m,
            "speed": math.sqrt(
                frame.vel_n_mps * frame.vel_n_mps +
                frame.vel_e_mps * frame.vel_e_mps +
                frame.vel_d_mps * frame.vel_d_mps
            ),
            "vz": -frame.vel_d_mps,
            "pitch": pitch,
            "roll": roll,
            "yaw": yaw,
            "lat": lat,
            "lon": lon,
            "vel_n": frame.vel_n_mps,
            "vel_e": frame.vel_e_mps,
            "vel_d": frame.vel_d_mps,
        })
    return TelemetryFrame(**values)


@router.post("/flights/{flight_id}/board-telemetry")
async def ingest_board_telemetry(
    flight_id: str,
    request: Request,
    _: str = Depends(require_role("engineer", "flight_director")),
) -> Dict[str, Any]:
    """Ingest a bounded ordered batch of raw bridge_v1 NavState v3 frames."""
    media_type = request.headers.get("content-type", "").split(";", 1)[0]
    if media_type != "application/octet-stream":
        raise HTTPException(
            status_code=415,
            detail="board telemetry requires application/octet-stream",
        )
    max_body_bytes = (
        _MAX_BOARD_NAV_BATCH_FRAMES * bridge_v1.NAV_STATE_BYTES
    )
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > max_body_bytes:
            raise HTTPException(
                status_code=413,
                detail=(
                    "board telemetry batch exceeds "
                    f"{_MAX_BOARD_NAV_BATCH_FRAMES} frames"
                ),
            )
        body.extend(chunk)
    if len(body) == 0 or len(body) % bridge_v1.NAV_STATE_BYTES != 0:
        raise HTTPException(
            status_code=422,
            detail=(
                "NavState body must contain one or more complete "
                f"{bridge_v1.NAV_STATE_BYTES}-byte frames; "
                f"received {len(body)}"
            ),
        )
    try:
        flight = REGISTRY.get(flight_id)
    except KeyError:
        raise HTTPException(status_code=404, detail="flight not found")

    frames: List[bridge_v1.NavStateFrame] = []
    for offset in range(0, len(body), bridge_v1.NAV_STATE_BYTES):
        frame = bridge_v1.decode_nav_state(
            body[offset:offset + bridge_v1.NAV_STATE_BYTES]
        )
        if frame is None:
            raise HTTPException(
                status_code=422,
                detail=(
                    "invalid bridge_v1 NavState v3 frame at batch index "
                    f"{offset // bridge_v1.NAV_STATE_BYTES}"
                ),
            )
        frames.append(frame)
    try:
        samples = [
            (
                frame.sample_time_us,
                _board_nav_frame_to_telemetry(
                    frame,
                    launch_lat=flight.launch_lat,
                    launch_lon=flight.launch_lon,
                ).model_dump(),
            )
            for frame in frames
        ]
        REGISTRY.record_board_telemetry_batch(
            flight_id, samples
        )
    except ValueError as exc:
        identity_conflict = (
            "sample_time_us must not regress" in str(exc)
            or "equal-time diagnostic identity must change" in str(exc)
            or "phase_epoch" in str(exc)
            or "phase identity" in str(exc)
            or "phase_start_time_s must not regress" in str(exc)
        )
        status = 409 if identity_conflict else 422
        raise HTTPException(status_code=status, detail=str(exc)) from exc

    anomalies: List[Dict[str, Any]] = []
    for _, sample in samples:
        anomalies.extend(
            anomaly.to_dict()
            for anomaly in await _publish_telemetry(flight_id, sample)
        )
    return {
        "ok": True,
        "source": "hardware",
        "sampleTimeUs": frames[-1].sample_time_us,
        "acceptedFrames": len(frames),
        "sampleCount": flight.sample_count,
        "anomalies": anomalies,
    }


# J-CAR Phase 1 (2026-06-27) — cal_load_result ingest.
#
# Called by the bridge daemon (real hardware) OR by the bench / sim
# emitter (deterministic dev path) when the vehicle emits a
# CalLoadResultFrame at boot. The server broadcasts the frame to every
# WS subscriber so the GCS CalibrationProvenanceWidget + Stage-9
# receipt + checklist A03 auto-promoter can react.
@router.post("/flights/{flight_id}/cal-load-result")
async def ingest_cal_load_result(
    flight_id: str,
    frame: CalLoadResultFrame,
    actor: str = Depends(require_role("engineer", "flight_director")),
) -> Dict[str, Any]:
    try:
        flight = REGISTRY.get(flight_id)
    except KeyError:
        raise HTTPException(status_code=404, detail="flight not found")
    payload = frame.model_dump()
    # Commit the snapshot before fan-out. A client that reconnects between
    # this assignment and the broadcast still receives the same receipt from
    # GET /flights/{id} or the WebSocket `joined` frame.
    flight.cal_load_result = payload
    await REGISTRY.broadcast(flight_id, {"type": "cal_load_result", "data": payload})

    audit.append_internal(
        actor=actor,
        stageId="system",
        pageNumber="gcs",
        action="approve",
        summary=(
            f"CAL receipt: flight={flight_id} status={frame.status} "
            f"fp={frame.cal_key_fingerprint}"
        ),
        notes=(
            f"flight_id={flight_id} | status={frame.status} | "
            f"cal_key_fingerprint={frame.cal_key_fingerprint} | "
            f"bsp_verifier={frame.bsp_verifier_name} | "
            f"boot_ts_us={frame.boot_timestamp_us} | by={actor}"
        ),
    )

    # J-CAR Phase 4 — auto-promote checklist A03 when status=Ok.
    # Uses _auto_promote_checklist to bypass the manual-green refusal
    # (the server is the authority for auto-promote items).
    if frame.status == "Ok":
        try:
            REGISTRY._auto_promote_checklist(flight_id, "A03", "green", notes=f"CAL APPLIED · fp:{frame.cal_key_fingerprint}")
        except (KeyError, ValueError):
            pass  # A03 not in this flight's checklist yet — non-fatal

    return {"ok": True, "frame": payload}

# ─── Engine bridge — drive telemetry from a real simulation ────────────────
# The engine bridge uses the exact same request contract as `/api/runs`.
# Keep the public name for import compatibility, but do not subclass the large
# RunRequest model: an empty subclass under postponed annotations caused
# FastAPI's route TypeAdapter to re-resolve RunRequest forward references in
# this module (where their symbols do not exist), breaking `/openapi.json`.
EngineRunRequest = RunRequest


# Default range-head — used when the bridge has no explicit launch site.
# Riyadh test range fixed coordinates so the live map starts over land.
_DEFAULT_LAUNCH_LAT = 24.7136
_DEFAULT_LAUNCH_LON = 46.6753
# Earth meridional + parallel arc-length (flat-earth approximation valid
# at the few-km radius of a typical sounding-rocket flight).
_M_PER_DEG_LAT = 111_320.0


def _ned_to_geodetic(
    pos_ned: List[float],
    launch_lat: float = _DEFAULT_LAUNCH_LAT,
    launch_lon: float = _DEFAULT_LAUNCH_LON,
) -> tuple[float, float]:
    """Cheap NED → (lat, lon) projection anchored at the launch site.

    NED uses (north, east, down) in metres relative to the launch point.
    For the GCS map we only need horizontal accuracy at the metre level
    over <50 km — flat-earth is plenty.
    """
    n, e = pos_ned[0], pos_ned[1]
    lat = launch_lat + n / _M_PER_DEG_LAT
    lon = launch_lon + e / (_M_PER_DEG_LAT * math.cos(math.radians(launch_lat)))
    return lat, lon


def _snapshot_to_frame(
    s: SnapshotOut,
    launch_lat: float = _DEFAULT_LAUNCH_LAT,
    launch_lon: float = _DEFAULT_LAUNCH_LON,
) -> Dict[str, Any]:
    """Map a sim snapshot → the GCS TelemetryFrame schema."""
    vx, vy, vz = s.vel_ned
    speed = float(math.sqrt(vx * vx + vy * vy + vz * vz))
    qw, qx, qy, qz = s.quat
    roll_deg, pitch_deg, yaw_deg = _quaternion_to_euler_deg(
        qw, qx, qy, qz
    )
    # Phase mapping: thrust on → boost; positive vertical speed without thrust → coast;
    # near apogee (|vz| small) → apogee; otherwise terminal.
    if s.thrust > 50.0:
        phase = "boost"
    elif vz < -2.0:  # NED: down is +z, so ascending is vz < 0
        phase = "coast"
    elif abs(vz) < 5.0 and s.altitude > 100.0:
        phase = "apogee"
    else:
        phase = "terminal"
    lat, lon = _ned_to_geodetic(s.pos_ned, launch_lat, launch_lon)
    return {
        "t": float(s.t),
        "alt": float(s.altitude),
        "speed": speed,
        "vz": float(-vz),  # ENU-style up-positive for the UI
        "g": 1.0,           # body-axis g not in SnapshotOut yet — leave 1g
        "q": float(s.dynamic_pressure),
        "thrust": float(s.thrust),
        "pitch": pitch_deg,
        "roll": roll_deg,
        "yaw": yaw_deg,
        "lat": lat,
        "lon": lon,
        "phase": phase,
        # Plant-computed atmosphere truth (from the sim's AtmosphereModel).
        # Persisted so downstream event extraction reads the real Mach
        # (Rule #108) instead of re-deriving it from a fixed speed-of-sound.
        "mach": s.mach,
        "speed_of_sound": s.speed_of_sound,
        "omega_body": s.omega_body,
        "fin_deflections": s.fin_deflections,
        "vel_n": float(vx),
        "vel_e": float(vy),
        "vel_d": float(vz),
        # A native C++ simulator is still a simulator; only the raw board
        # endpoint may mint hardware provenance.
        "mock": True,
        "source": "sim",
    }


@router.post("/flights/{flight_id}/run-engine")
async def run_engine(
    flight_id: str,
    req: EngineRunRequest,
    actor: str = Depends(require_role("flight_director", "engineer")),
) -> Dict[str, Any]:
    """Drive the live view with a real C++17 6-DOF run.

    Builds the same simulator that `/api/runs` uses, then feeds every
    snapshot through `record_telemetry()` so the GCS pipeline (anomaly
    detection, WS broadcast, black-box CSV) sees production data.
    """
    try:
        flight = REGISTRY.get(flight_id)
    except KeyError:
        raise HTTPException(status_code=404, detail="flight not found")

    try:
        sim = build_simulator(
            preset_name=req.preset,
            dt=req.dt,
            duration=req.duration,
            history_min_dt=req.history_min_dt,
            stop_on_ground_impact=req.stop_on_ground_impact,
            wind_ned=np.asarray(req.wind_ned) if req.wind_ned else None,
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=f"preset: {exc}")

    quat = _quat_from_launch_angles(req.launch_pitch_deg, req.launch_heading_deg)
    vel = _initial_velocity(req.initial_speed_m_s, quat)
    sim.initialize(np.zeros(3), vel, quat, np.zeros(3))

    REGISTRY._writers[flight_id].append_event(  # noqa: SLF001
        "engine_start",
        {"by": actor, "preset": req.preset, "duration": req.duration, "dt": req.dt},
    )

    # Stream every `history_min_dt`. Yield to the loop so other WS clients
    # stay responsive during a long run.
    stream_every = max(1, int(round(req.history_min_dt / req.dt)))
    tick = 0
    snap_count = 0
    keep = True
    anomaly_count = 0
    while keep:
        keep = sim.step([0.0, 0.0, 0.0, 0.0])
        tick += 1
        if tick % stream_every != 0:
            continue
        # J-FAULT.7.3.WIDER-SWEEP — F.3 telemetry_loss gate.
        # Skip the REST broadcast when the telemetry_loss fault is
        # active on the REST or Both channel.
        if _is_gcs_telemetry_suppressed(req, float(sim.time)):
            continue
        snap = SnapshotOut.from_snap(sim.snapshot)
        frame = _snapshot_to_frame(snap, flight.launch_lat, flight.launch_lon)
        REGISTRY.record_telemetry(flight_id, frame)
        await REGISTRY.broadcast(flight_id, {"type": "telemetry", "data": frame})
        anomalies = detect_anomalies(
            frame,
            launch_lat=flight.launch_lat,
            launch_lon=flight.launch_lon,
            geofence_radius_m=flight.geofence_radius_m,
        )
        for a in anomalies:
            REGISTRY._writers[flight_id].append_event("anomaly", a.to_dict())  # noqa: SLF001
            await REGISTRY.broadcast(flight_id, {"type": "anomaly", **a.to_dict()})
            anomaly_count += 1
        snap_count += 1
        # ~50 Hz wall-clock pacing keeps the live charts smooth.
        await asyncio.sleep(0.02)

    REGISTRY._writers[flight_id].append_event(  # noqa: SLF001
        "engine_done",
        {"final_time": sim.time, "phase": sim.flight_phase, "snapshots": snap_count},
    )
    return {
        "snapshots": snap_count,
        "anomalies": anomaly_count,
        "final_time": sim.time,
        "flight_phase": sim.flight_phase,
    }


@router.get("/flights/{flight_id}/blackbox")
def download_blackbox(
    flight_id: str,
    _: str = Depends(require_role("engineer", "flight_director", "approver")),
) -> FileResponse:
    csv_path = _flights_root() / flight_id / "black_box.csv"
    if not csv_path.exists():
        raise HTTPException(status_code=404, detail="black-box not found")
    return FileResponse(
        path=str(csv_path),
        media_type="text/csv",
        filename=f"{flight_id}_black_box.csv",
    )


_LAUNCH_POSE_FIELDS = ("t", "speed", "pitch", "roll", "yaw")


def _recorded_launch_pose(flight_id: str) -> RecordedLaunchPose:
    """Return the first complete persisted release-state sample.

    Telemetry angles are degrees. Heading is clockwise from true north and
    pitch is positive nose-up. The release vector is returned only when the
    recorded frame contains explicit N/E/D velocity components; scalar speed
    and attitude are insufficient in the presence of sideslip.
    """
    csv_path = _flights_root() / flight_id / "black_box.csv"
    derivation = (
        "attitude and scalar speed are recorded telemetry; release vector "
        "uses recorded launch-local NED velocity components without derivation"
    )
    if not csv_path.exists():
        return RecordedLaunchPose(
            available=False,
            reason="black-box telemetry log is unavailable",
            flight_id=flight_id,
            provenance="unknown",
            derivation=derivation,
        )

    try:
        table = read_csv_path(csv_path)
    except CsvTableFormatError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    for sample_index, row in enumerate(table.dict_rows()):
        if any(row.get(field) in (None, "") for field in _LAUNCH_POSE_FIELDS):
            continue
        parsed: Dict[str, float] = {}
        for field in _LAUNCH_POSE_FIELDS:
            raw_value = row[field]
            try:
                value = float(raw_value)
            except (TypeError, ValueError) as exc:
                raise HTTPException(
                    status_code=422,
                    detail=(
                        f"malformed black-box launch pose at sample "
                        f"{sample_index}: {field}={raw_value!r}"
                    ),
                ) from exc
            if not math.isfinite(value):
                raise HTTPException(
                    status_code=422,
                    detail=(
                        f"non-finite black-box launch pose at sample "
                        f"{sample_index}: {field}"
                    ),
                )
            parsed[field] = value

        if parsed["t"] < 0.0:
            raise HTTPException(status_code=422, detail=f"negative sample time at sample {sample_index}")
        if not 0.0 <= parsed["speed"] <= 20_000.0:
            raise HTTPException(status_code=422, detail=f"speed outside launch-pose envelope at sample {sample_index}")
        if not -90.0 <= parsed["pitch"] <= 90.0:
            raise HTTPException(status_code=422, detail=f"pitch outside launch-pose envelope at sample {sample_index}")
        if not -180.0 <= parsed["roll"] <= 180.0:
            raise HTTPException(status_code=422, detail=f"roll outside launch-pose envelope at sample {sample_index}")
        if not -360.0 <= parsed["yaw"] <= 360.0:
            raise HTTPException(status_code=422, detail=f"heading outside launch-pose envelope at sample {sample_index}")

        heading_deg = parsed["yaw"] % 360.0
        vector: Optional[ReleaseVectorNed] = None
        vector_reason: Optional[str] = None
        if all(row.get(field) not in (None, "") for field in ("vel_n", "vel_e", "vel_d")):
            vector_values: List[float] = []
            for field in ("vel_n", "vel_e", "vel_d"):
                try:
                    component = float(row[field])
                except (TypeError, ValueError) as exc:
                    raise HTTPException(
                        status_code=422,
                        detail=f"malformed NED release vector at sample {sample_index}: {field}",
                    ) from exc
                if not math.isfinite(component) or abs(component) > 20_000.0:
                    raise HTTPException(
                        status_code=422,
                        detail=f"invalid NED release vector at sample {sample_index}: {field}",
                    )
                vector_values.append(component)
            vector = ReleaseVectorNed(
                north_m_s=vector_values[0],
                east_m_s=vector_values[1],
                down_m_s=vector_values[2],
            )
        else:
            vector_reason = "recorded frame has scalar speed but no explicit NED velocity components"
        source_raw = (row.get("source") or "").strip().lower()
        provenance: Literal["hardware", "sim", "demo", "replay", "unknown"]
        if source_raw in {"hardware", "sim", "demo", "replay", "unknown"}:
            provenance = source_raw  # type: ignore[assignment]
        else:
            # Legacy archives only carried mock. `mock=false` is not enough
            # to prove a hardware transport, so it remains unknown.
            mock_raw = (row.get("mock") or "").strip().lower()
            provenance = "sim" if mock_raw in {"true", "1"} else "unknown"
        return RecordedLaunchPose(
            available=True,
            flight_id=flight_id,
            sample_index=sample_index,
            sample_time_s=parsed["t"],
            heading_deg=heading_deg,
            pitch_deg=parsed["pitch"],
            roll_deg=parsed["roll"],
            speed_m_s=parsed["speed"],
            release_vector_ned_m_s=vector,
            release_vector_reason=vector_reason,
            provenance=provenance,
            derivation=derivation,
        )

    return RecordedLaunchPose(
        available=False,
        reason="no telemetry frame contains a complete recorded launch pose",
        flight_id=flight_id,
        provenance="unknown",
        derivation=derivation,
    )


@router.get("/flights/{flight_id}/diagnostics/launch-pose", response_model=RecordedLaunchPose)
def get_recorded_launch_pose(
    flight_id: str,
    _: str = Depends(current_user),
) -> RecordedLaunchPose:
    try:
        REGISTRY.get(flight_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="flight not found") from exc
    return _recorded_launch_pose(flight_id)


@router.get("/flights/{flight_id}/track.kml")
def download_track_kml(
    flight_id: str,
    _: str = Depends(current_user),
) -> Response:
    """Render the flight's lat/lon/alt track as a KML document.

    Outputs a single `<Placemark>` LineString in `absolute` altitude
    mode so Google Earth / QGIS / Cesium clients render the trajectory
    above the WGS-84 ellipsoid. The Placemark also embeds the launch +
    landing markers and a small description card with mission stats so
    operators can drag-drop the file straight into a SAR briefing.
    """
    try:
        flight = REGISTRY.get(flight_id)
    except KeyError:
        raise HTTPException(status_code=404, detail="flight not found")

    frames = _load_frames_for(flight_id)
    coords: List[str] = []
    for f in frames:
        lon = f.get("lon")
        lat = f.get("lat")
        alt = f.get("alt", 0.0)
        # KML coords are lon,lat,alt (NOT lat,lon) — this is a frequent
        # gotcha worth restating in code.
        if isinstance(lon, (int, float)) and isinstance(lat, (int, float)):
            coords.append(f"{lon:.7f},{lat:.7f},{float(alt):.2f}")

    # Fallback: if no frames recorded, plant a single marker at the
    # launch site so the operator at least gets the right pin.
    last_known = flight.last_known_position
    landing_lon = (
        last_known["lon"] if last_known else (
            float(coords[-1].split(",")[0]) if coords else flight.launch_lon
        )
    )
    landing_lat = (
        last_known["lat"] if last_known else (
            float(coords[-1].split(",")[1]) if coords else flight.launch_lat
        )
    )
    landing_alt = (
        last_known["alt"] if last_known else (
            float(coords[-1].split(",")[2]) if coords else (flight.launch_alt or 0.0)
        )
    )

    # Minimal, readable KML — no namespaces beyond the OGC default.
    kml_lines: List[str] = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<kml xmlns="http://www.opengis.net/kml/2.2">',
        "<Document>",
        f"  <name>{flight.mission_name}</name>",
        f"  <description><![CDATA[Flight {flight_id}\\n"
        f"Status: {flight.status} · Phase: {flight.phase} · Samples: {flight.sample_count}]]></description>",
        '  <Style id="trackStyle">',
        "    <LineStyle><color>ff4fb8d6</color><width>3</width></LineStyle>",
        "    <PolyStyle><color>664fb8d6</color></PolyStyle>",
        "  </Style>",
        "  <Placemark>",
        "    <name>Launch site</name>",
        "    <Point>",
        f"      <coordinates>{flight.launch_lon:.7f},{flight.launch_lat:.7f},{(flight.launch_alt or 0.0):.2f}</coordinates>",
        "    </Point>",
        "  </Placemark>",
    ]
    if coords:
        kml_lines += [
            "  <Placemark>",
            "    <name>Trajectory</name>",
            "    <styleUrl>#trackStyle</styleUrl>",
            "    <LineString>",
            "      <extrude>1</extrude>",
            "      <tessellate>1</tessellate>",
            "      <altitudeMode>absolute</altitudeMode>",
            "      <coordinates>",
            "        " + " ".join(coords),
            "      </coordinates>",
            "    </LineString>",
            "  </Placemark>",
        ]
    kml_lines += [
        "  <Placemark>",
        f"    <name>{'Last known' if last_known else 'Final position'}</name>",
        "    <Point>",
        f"      <coordinates>{landing_lon:.7f},{landing_lat:.7f},{landing_alt:.2f}</coordinates>",
        "    </Point>",
        "  </Placemark>",
        "</Document>",
        "</kml>",
    ]
    body = "\n".join(kml_lines)
    return Response(
        content=body,
        media_type="application/vnd.google-earth.kml+xml",
        headers={
            "Content-Disposition": (
                f'attachment; filename="{flight_id}_track.kml"'
            )
        },
    )


@router.get("/flights/{flight_id}/telemetry-log")
def get_telemetry_log(
    flight_id: str,
    _: str = Depends(current_user),
) -> Dict[str, Any]:
    """Return the full black-box as a JSON array — used by replay.

    Read-only: any role with a valid token can request it (the same level
    that already sees `/flights/{id}` detail).
    """
    csv_path = _flights_root() / flight_id / "black_box.csv"
    if not csv_path.exists():
        return {"frames": [], "count": 0}
    frames: List[Dict[str, Any]] = []
    try:
        table = read_csv_path(csv_path)
        for record, row in zip(table.rows, table.dict_rows()):
            frames.append(_decode_telemetry_csv_row(
                row,
                source=f"{table.source}:{record.line_number}",
            ))
    except CsvTableFormatError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {"frames": frames, "count": len(frames)}


def _load_frames_for(flight_id: str) -> List[Dict[str, Any]]:
    """Read a flight's black-box CSV and coerce numerics. Empty list if missing."""
    csv_path = _flights_root() / flight_id / "black_box.csv"
    if not csv_path.exists():
        return []
    frames: List[Dict[str, Any]] = []
    try:
        table = read_csv_path(csv_path)
        for record, row in zip(table.rows, table.dict_rows()):
            frames.append(_decode_telemetry_csv_row(
                row,
                source=f"{table.source}:{record.line_number}",
            ))
    except CsvTableFormatError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return frames


@router.get("/flights/{flight_id}/analysis")
def get_analysis(
    flight_id: str,
    _: str = Depends(current_user),
) -> Dict[str, Any]:
    """Run the post-flight analysis pipeline against the recorded black-box.

    Read-only and idempotent — every call recomputes from disk so engineers
    can iterate the rules without restarting the server.
    """
    return analyse_flight(_load_frames_for(flight_id)).to_dict()


@router.get("/flights/{flight_id}/telemetry-events")
def get_flight_events(
    flight_id: str,
    actor: str = Depends(require_role("flight_director", "engineer", "viewer")),
) -> List[Dict[str, Any]]:
    """R9.1.3 — Extract structured events from a flight's telemetry log.

    @req SR-EVENTS-ENDPOINT-001
    """
    frames = _load_frames_for(flight_id)
    if not frames:
        raise HTTPException(status_code=404, detail=f"flight '{flight_id}' not found or has no frames")
    events = extract_events(frames)
    return [e.to_dict() for e in events]


class DiagnosticRequest(BaseModel):
    """Body for `/flights/{id}/diagnose`.

    Either `expectedFlightId` *or* `expectedRun` must be provided. The
    former lets engineers reuse a previously-simulated nominal trajectory
    (deterministic, fast); the latter spins up a fresh simulation with
    the supplied initial conditions and uses *that* as the expected
    baseline.
    """
    expectedFlightId: Optional[str] = None
    expectedRun: Optional[Dict[str, Any]] = None


def _run_expected(req: Dict[str, Any], launch_lat: float, launch_lon: float) -> List[Dict[str, Any]]:
    """Synchronously roll out a nominal sim and return its frames.

    This bypasses the WS broadcast pipeline — we only want the frames
    so the diagnostic engine can diff against them.
    """
    preset = req.get("preset", "single_stage_tactical")
    dt = float(req.get("dt", DEFAULT_SIM_DT_S))
    duration = float(req.get("duration", 30.0))
    history_min_dt = float(req.get("history_min_dt", 0.05))
    stop_on_ground_impact = bool(req.get("stop_on_ground_impact", False))
    wind_ned = req.get("wind_ned")

    sim = build_simulator(
        preset_name=preset,
        dt=dt,
        duration=duration,
        history_min_dt=history_min_dt,
        stop_on_ground_impact=stop_on_ground_impact,
        wind_ned=np.asarray(wind_ned) if wind_ned else None,
    )
    quat = _quat_from_launch_angles(
        float(req.get("launch_pitch_deg", 90.0)),
        float(req.get("launch_heading_deg", 0.0)),
    )
    vel = _initial_velocity(float(req.get("initial_speed_m_s", 0.0)), quat)
    sim.initialize(np.zeros(3), vel, quat, np.zeros(3))

    stream_every = max(1, int(round(history_min_dt / dt)))
    tick = 0
    frames: List[Dict[str, Any]] = []
    keep = True
    while keep:
        keep = sim.step([0.0, 0.0, 0.0, 0.0])
        tick += 1
        if tick % stream_every != 0:
            continue
        snap = SnapshotOut.from_snap(sim.snapshot)
        frames.append(_snapshot_to_frame(snap, launch_lat, launch_lon))
    return frames


@router.post("/flights/{flight_id}/diagnose")
def diagnose_flight(
    flight_id: str,
    body: DiagnosticRequest,
    _: str = Depends(current_user),
) -> Dict[str, Any]:
    """Compare a recorded flight against an expected (nominal) trajectory.

    Returns metric deltas, per-phase deviations, and root-cause-classified
    failures with suggested-action keys ready for `/tuning-patch`.
    """
    try:
        flight = REGISTRY.get(flight_id)
    except KeyError:
        raise HTTPException(status_code=404, detail="flight not found")

    real_frames = _load_frames_for(flight_id)
    if not real_frames:
        raise HTTPException(status_code=409, detail="no telemetry recorded for this flight")

    if body.expectedFlightId:
        expected_frames = _load_frames_for(body.expectedFlightId)
        if not expected_frames:
            raise HTTPException(
                status_code=404,
                detail=f"expected flight {body.expectedFlightId} has no telemetry",
            )
    elif body.expectedRun:
        expected_frames = _run_expected(
            body.expectedRun, flight.launch_lat, flight.launch_lon,
        )
    else:
        raise HTTPException(
            status_code=400,
            detail="provide either expectedFlightId or expectedRun",
        )

    rocket_id = flight.rocket_id if hasattr(flight, "rocket_id") else ""
    report = run_diagnostic(real_frames, expected_frames, rocket_id=rocket_id).to_dict()

    from m13_py.server.flight_history import save_diagnostic
    try:
        save_diagnostic(flight_id, rocket_id, report)
    except Exception:
        logger.exception("flight diagnosis failed")

    return report


class TuningPatchRequest(BaseModel):
    """Body for `/flights/{id}/tuning-patch`."""
    diagnostic: Optional[Dict[str, Any]] = None  # cached report (avoids re-run)
    expectedFlightId: Optional[str] = None
    expectedRun: Optional[Dict[str, Any]] = None
    safetyFactor: float = Field(0.5, ge=0.0, le=1.0)
    minConfidence: float = Field(0.5, ge=0.0, le=1.0)
    paramBlocklist: List[str] = Field(default_factory=list)


@router.post("/flights/{flight_id}/tuning-patch")
def tuning_patch(
    flight_id: str,
    body: TuningPatchRequest,
    _: str = Depends(current_user),
) -> Dict[str, Any]:
    """Generate a parameter patch from the diagnostic report.

    If `diagnostic` is supplied we trust it (no re-run); otherwise we
    re-run the diagnosis using `expectedFlightId` / `expectedRun` —
    same shape as `/diagnose` for consistency.
    """
    try:
        flight = REGISTRY.get(flight_id)
    except KeyError:
        raise HTTPException(status_code=404, detail="flight not found")

    report = body.diagnostic
    if report is None:
        real_frames = _load_frames_for(flight_id)
        if not real_frames:
            raise HTTPException(status_code=409, detail="no telemetry recorded")
        if body.expectedFlightId:
            expected_frames = _load_frames_for(body.expectedFlightId)
        elif body.expectedRun:
            expected_frames = _run_expected(
                body.expectedRun, flight.launch_lat, flight.launch_lon,
            )
        else:
            raise HTTPException(
                status_code=400,
                detail="provide diagnostic or expectedFlightId or expectedRun",
            )
        report = run_diagnostic(real_frames, expected_frames).to_dict()

    patch = build_tuning_patch(
        report,
        safety_factor=body.safetyFactor,
        min_confidence=body.minConfidence,
        param_blocklist=body.paramBlocklist,
    )
    patch_dict = patch.to_dict()
    # Bonus: synthetic verification — predicts the patch's effect on every
    # KPI. Engineers can decide whether to apply the patch before flying.
    verification = predict_patch_improvement(report, patch_dict).to_dict()
    return {
        "diagnostic": report,
        "patch": patch_dict,
        "verification": verification,
    }


class VerifyPatchRequest(BaseModel):
    """Body for `/flights/{id}/verify-patch` — recompute prediction from
    a hand-edited patch (e.g. after the operator blocked some params)."""
    diagnostic: Dict[str, Any]
    patch: Dict[str, Any]


@router.post("/flights/{flight_id}/verify-patch")
def verify_patch(
    flight_id: str,
    body: VerifyPatchRequest,
    _: str = Depends(current_user),
) -> Dict[str, Any]:
    """Project the supplied patch's effect on every KPI."""
    try:
        REGISTRY.get(flight_id)
    except KeyError:
        raise HTTPException(status_code=404, detail="flight not found")
    return predict_patch_improvement(body.diagnostic, body.patch).to_dict()


class IterativeTuneRequest(BaseModel):
    """Body for `/flights/{id}/auto-tune` — multi-iteration descent."""
    diagnostic: Optional[Dict[str, Any]] = None
    expectedFlightId: Optional[str] = None
    expectedRun: Optional[Dict[str, Any]] = None
    safetyFactor: float = Field(0.4, ge=0.0, le=1.0)
    minConfidence: float = Field(0.5, ge=0.0, le=1.0)
    maxIterations: int = Field(5, ge=1, le=20)
    gapTolerancePct: float = Field(3.0, ge=0.1, le=50.0)
    paramBlocklist: List[str] = Field(default_factory=list)


@router.post("/flights/{flight_id}/auto-tune")
def auto_tune(
    flight_id: str,
    body: IterativeTuneRequest,
    _: str = Depends(current_user),
) -> Dict[str, Any]:
    """Run multi-iteration descent — patches accumulate until the gap is
    below `gapTolerancePct` or the iteration cap is hit."""
    try:
        flight = REGISTRY.get(flight_id)
    except KeyError:
        raise HTTPException(status_code=404, detail="flight not found")

    diag = body.diagnostic
    if diag is None:
        real_frames = _load_frames_for(flight_id)
        if not real_frames:
            raise HTTPException(status_code=409, detail="no telemetry recorded")
        if body.expectedFlightId:
            expected_frames = _load_frames_for(body.expectedFlightId)
        elif body.expectedRun:
            expected_frames = _run_expected(
                body.expectedRun, flight.launch_lat, flight.launch_lon,
            )
        else:
            raise HTTPException(
                status_code=400,
                detail="provide diagnostic or expectedFlightId or expectedRun",
            )
        diag = run_diagnostic(real_frames, expected_frames).to_dict()

    iterative = run_iterative_tune(
        diag,
        safety_factor=body.safetyFactor,
        min_confidence=body.minConfidence,
        max_iterations=body.maxIterations,
        gap_tolerance_pct=body.gapTolerancePct,
        param_blocklist=body.paramBlocklist,
    )
    return {
        "diagnostic": diag,
        "iterative": iterative.to_dict(),
    }


class NarrateRequest(BaseModel):
    """Body for `/flights/{id}/narrate` — turn rule output into prose."""
    diagnostic: Dict[str, Any]
    patch: Optional[Dict[str, Any]] = None
    verification: Optional[Dict[str, Any]] = None
    locale: Literal["en", "ar"] = "en"


@router.post("/flights/{flight_id}/narrate")
def narrate_flight(
    flight_id: str,
    body: NarrateRequest,
    _: str = Depends(current_user),
) -> Dict[str, Any]:
    """Compose a plain-language summary of the diagnostic + patch."""
    try:
        REGISTRY.get(flight_id)
    except KeyError:
        raise HTTPException(status_code=404, detail="flight not found")
    return build_narrative(
        body.diagnostic, body.patch, body.verification, locale=body.locale,
    ).to_dict()


class SensitivitySweepRequest(BaseModel):
    """Body for `/sensitivity-sweep` — fit per-KPI coefficients from sim runs."""
    paramKey: str
    samplesPerSide: int = Field(2, ge=1, le=5)
    expectedRun: Dict[str, Any] = Field(
        default_factory=lambda: {"preset": "single_stage_tactical"}
    )


@router.post("/sensitivity-sweep")
def sensitivity_sweep(
    body: SensitivitySweepRequest,
    _: str = Depends(require_role("engineer", "flight_director")),
) -> Dict[str, Any]:
    """Sweep one parameter through a small grid + fit linear sensitivities.

    The simulator only exposes a small set of overridable knobs today
    (`launch_pitch_deg`, `launch_heading_deg`, `initial_speed_m_s`).
    Use `GET /sensitivity-knobs` to discover the current set.
    """
    if body.paramKey not in sweepable_knobs():
        raise HTTPException(
            status_code=400,
            detail=f"param '{body.paramKey}' is not sweepable. "
                   f"Allowed: {sweepable_knobs()}",
        )

    def _runner(kwargs: Dict[str, Any]) -> List[Dict[str, Any]]:
        return _run_expected(
            kwargs,
            launch_lat=24.7136,    # neutral default — sweeps don't depend on location
            launch_lon=46.6753,
        )

    report = run_sensitivity_sweep(
        body.paramKey,
        samples_per_side=body.samplesPerSide,
        run_callback=_runner,
        base_run_kwargs=body.expectedRun,
    )
    return report.to_dict()


@router.get("/sensitivity-knobs")
def list_sensitivity_knobs(_: str = Depends(current_user)) -> Dict[str, Any]:
    """Public list of parameter keys that can currently be swept."""
    return {"knobs": sweepable_knobs()}


# ── Smart Tuner Studio (DESIGN_VISION §10.2.6) ────────────────────────────


class TunerKnobBound(BaseModel):
    """Per-knob search range. Both bounds are absolute parameter values."""
    paramKey: str
    low: float
    high: float


class TunerConstraintIn(BaseModel):
    """One hard filter — `metric op value`."""
    metric: str
    op: str = Field(..., description="<=, <, >=, >, ==")
    value: float


class TunerSearchRequest(BaseModel):
    """Body for `/flights/{id}/tuner/search` — Latin Hypercube search."""
    diagnostic: Optional[Dict[str, Any]] = None
    expectedFlightId: Optional[str] = None
    expectedRun: Optional[Dict[str, Any]] = None
    objectiveMetric: str = Field(..., description="KPI key to optimise")
    objectiveDirection: str = Field("minimize", pattern="^(minimize|maximize)$")
    searchSpace: List[TunerKnobBound]
    constraints: List[TunerConstraintIn] = Field(default_factory=list)
    iterations: int = Field(50, ge=4, le=500)
    seed: Optional[int] = None


@router.post("/flights/{flight_id}/tuner/search")
def tuner_search(
    flight_id: str,
    req: TunerSearchRequest,
    _: str = Depends(require_role("engineer", "flight_director")),
) -> Dict[str, Any]:
    """Run a Latin Hypercube search over the supplied knob ranges.

    Reuses the same diagnostic pipeline as `auto-tune` to derive the
    baseline KPIs — the search then predicts each candidate's KPIs from
    the analytic sensitivity model.
    """
    try:
        flight = REGISTRY.get(flight_id)
    except KeyError:
        raise HTTPException(status_code=404, detail="flight not found")

    # Resolve a diagnostic from the supplied payload or by re-running the
    # analyser against the recorded telemetry + an expected baseline.
    diagnostic = req.diagnostic
    if diagnostic is None:
        real_frames = _load_frames_for(flight_id)
        if not real_frames:
            raise HTTPException(status_code=409, detail="no telemetry recorded")
        if req.expectedFlightId:
            expected_frames = _load_frames_for(req.expectedFlightId)
        elif req.expectedRun:
            expected_frames = _run_expected(
                req.expectedRun, flight.launch_lat, flight.launch_lon,
            )
        else:
            raise HTTPException(
                status_code=400,
                detail="provide diagnostic or expectedFlightId or expectedRun",
            )
        diagnostic = run_diagnostic(real_frames, expected_frames).to_dict()

    metrics = diagnostic.get("metrics", [])
    baseline_metrics: Dict[str, float] = {
        m["key"]: float(m["real"])
        for m in metrics
        if m.get("real") is not None
    }
    if not baseline_metrics:
        raise HTTPException(400, detail="diagnostic has no real metrics to score against")
    if req.objectiveMetric not in baseline_metrics:
        raise HTTPException(
            400,
            detail=f"objective metric '{req.objectiveMetric}' not in baseline KPIs",
        )

    knobs = [
        SearchKnob(param_key=k.paramKey, low=k.low, high=k.high)
        for k in req.searchSpace
    ]
    constraints = [
        TunerConstraint(metric=c.metric, op=c.op, value=c.value)
        for c in req.constraints
    ]
    report = run_search(
        baseline_metrics=baseline_metrics,
        search_space=knobs,
        constraints=constraints,
        objective_metric=req.objectiveMetric,
        objective_direction=req.objectiveDirection,
        iterations=req.iterations,
        seed=req.seed,
    )
    return {"diagnostic": diagnostic, "search": report.to_dict()}


class TunerApplyRequest(BaseModel):
    """Body for `/flights/{id}/tuner/apply` — render YAML diff."""
    gains: Dict[str, float]


@router.post("/flights/{flight_id}/tuner/apply")
def tuner_apply(
    flight_id: str,
    req: TunerApplyRequest,
    _: str = Depends(require_role("engineer", "flight_director")),
) -> Dict[str, Any]:
    """Render a candidate's gains as a YAML diff for the engineer.

    The actual write into `gnc.yaml` happens client-side in Stage 3.6 —
    we keep the Apply gate human-in-the-loop. The endpoint is RBAC-gated
    so unprivileged operators can't surface a diff that looks
    actionable.
    """
    return {
        "flightId": flight_id,
        "yamlDiff": gains_to_yaml_diff(req.gains),
        "gains": req.gains,
    }


@router.get("/tuner/knobs")
def tuner_knobs(_: str = Depends(current_user)) -> Dict[str, Any]:
    """Full registry — used by the frontend to seed the search-space sliders."""
    return {"knobs": list_baseline_knobs()}


@router.get("/tuner/metrics")
def tuner_metrics(_: str = Depends(current_user)) -> Dict[str, Any]:
    """KPIs the operator can target as objective or constraint."""
    return {"metrics": list_objective_metrics()}


# Metric keys also consumed by the R3.11.4 paired Monte Carlo endpoint +
# the R3.11.5 PDF exporter. Keep in sync with paired_mc.KPI_KEYS and
# web/src/views/GcsCompareView.vue::kpiLabels.
_COMPARISON_METRIC_KEYS = (
    "peakAltitudeM",
    "apogeeT",
    "maxSpeedMps",
    "maxG",
    "maxQpa",
    "maxPitchDevDeg",
    "rmsPitchDevDeg",
    "boostDurationS",
    "coastDurationS",
    "impulseProxy",
)


def _load_comparison_columns(flight_ids: List[str]) -> List[Dict[str, Any]]:
    """Resolve flight IDs → analysis columns (raises HTTPException on miss).

    Shared by ``/comparison``, ``/comparison/paired_mc``, and
    ``/comparison/pdf`` so they all see exactly the same KPI numbers.
    """
    columns: List[Dict[str, Any]] = []
    for fid in flight_ids:
        try:
            flight = REGISTRY.get(fid)
        except KeyError:
            raise HTTPException(status_code=404, detail=f"flight {fid} not found")
        frames = _load_frames_for(fid)
        report = analyse_flight(frames).to_dict()
        columns.append({
            "flightId": fid,
            "missionName": flight.mission_name,
            "rocketId": flight.rocket_id,
            "status": flight.status,
            "createdAt": flight.created_at,
            "report": report,
        })
    return columns


def _build_comparison_report(flight_ids: List[str]) -> Dict[str, Any]:
    """Compose the full comparison payload (columns + deltas + recs)."""
    columns = _load_comparison_columns(flight_ids)
    if not columns:
        return {"columns": [], "deltas": [], "recommendationsSummary": []}

    base = columns[0]["report"]
    deltas: List[Dict[str, Any]] = []
    for key in _COMPARISON_METRIC_KEYS:
        row: Dict[str, Any] = {"key": key, "values": []}
        baseline_val = base.get(key)
        for col in columns:
            v = col["report"].get(key)
            if v is None or baseline_val is None or baseline_val == 0:
                row["values"].append({"value": v, "delta": None, "deltaPct": None})
            else:
                d = v - baseline_val
                pct = (d / abs(baseline_val)) * 100 if baseline_val != 0 else None
                row["values"].append({"value": v, "delta": d, "deltaPct": pct})
        deltas.append(row)

    recs_summary: Dict[str, Dict[str, Any]] = {}
    for col in columns:
        for rec in col["report"].get("recommendations", []):
            key = rec["title"]
            if key not in recs_summary:
                recs_summary[key] = {
                    "title": key,
                    "severity": rec["severity"],
                    "tags": rec.get("tags", []),
                    "action": rec.get("action"),
                    "fired_in": [],
                }
            recs_summary[key]["fired_in"].append(col["flightId"])

    return {
        "columns": columns,
        "deltas": deltas,
        "recommendationsSummary": list(recs_summary.values()),
    }


@router.get("/comparison")
def get_comparison(
    ids: str = Query(..., description="Comma-separated flight IDs (2..6)"),
    _: str = Depends(current_user),
) -> Dict[str, Any]:
    """Side-by-side analysis report for 2..6 flights with delta highlights.

    The frontend renders one column per flight and a per-row delta vs the
    first column ("baseline"). Useful for tracking the impact of a GNC gain
    bump or a mass-schedule edit across consecutive runs.
    """
    flight_ids = [s.strip() for s in ids.split(",") if s.strip()]
    if not (2 <= len(flight_ids) <= 6):
        raise HTTPException(status_code=400, detail="provide between 2 and 6 flight IDs")
    return _build_comparison_report(flight_ids)


# ─── R3.11.4 — Paired Monte Carlo statistics ────────────────────────────────
@router.get("/comparison/paired_mc")
def get_comparison_paired_mc(
    group_a: str = Query(
        ...,
        alias="group_a",
        description=(
            "Comma-separated flight IDs for the baseline group (A). "
            "Must have equal length and equal dispersion seeds to group_b."
        ),
    ),
    group_b: str = Query(
        ...,
        alias="group_b",
        description=(
            "Comma-separated flight IDs for the challenger group (B). "
            "Flight B[i] is paired positionally with A[i]."
        ),
    ),
    _: str = Depends(current_user),
) -> Dict[str, Any]:
    """Paired Monte Carlo statistics between two equal-length groups.

    Pairs are formed positionally (A[i] ↔ B[i]) — the caller is responsible
    for ensuring the underlying simulations used the same dispersion seeds.
    The endpoint enforces equal length and 2 ≤ n ≤ 50 pairs.

    For each of the 10 KPIs the response reports:
      n / meanA / meanB / meanDelta / stdDelta / tStat / pValue / cohensDPaired
      / ci95Low / ci95High / significant5pct

    Statistical method: SciPy paired two-tailed Student t-test on per-pair
    deltas. See ``paired_mc.py`` for the full derivation + edge cases.

    @req SR-CMP-PMC-001 SR-CMP-PMC-002 SR-CMP-PMC-003
    """
    from .paired_mc import compute_paired_report  # local — keep server cold-start fast

    ids_a = [s.strip() for s in group_a.split(",") if s.strip()]
    ids_b = [s.strip() for s in group_b.split(",") if s.strip()]
    if len(ids_a) != len(ids_b):
        raise HTTPException(
            status_code=400,
            detail=(
                f"group lengths differ ({len(ids_a)} vs {len(ids_b)}); "
                "paired Monte Carlo requires equal-length groups"
            ),
        )
    if len(ids_a) < 2:
        raise HTTPException(
            status_code=400,
            detail="paired Monte Carlo requires at least 2 pairs",
        )
    if len(ids_a) > 50:
        raise HTTPException(
            status_code=400,
            detail="paired Monte Carlo capped at 50 pairs per group",
        )

    cols_a = _load_comparison_columns(ids_a)
    cols_b = _load_comparison_columns(ids_b)
    reports_a = [c["report"] for c in cols_a]
    reports_b = [c["report"] for c in cols_b]

    report = compute_paired_report(
        group_a=reports_a,
        group_b=reports_b,
        group_a_ids=ids_a,
        group_b_ids=ids_b,
    )
    payload = report.to_dict()
    # Echo the resolved flight metadata alongside the stats — the UI uses
    # it to label rows and the PDF exporter pulls mission names without a
    # second round-trip.
    payload["groupA"] = [
        {"flightId": c["flightId"], "missionName": c["missionName"], "rocketId": c["rocketId"]}
        for c in cols_a
    ]
    payload["groupB"] = [
        {"flightId": c["flightId"], "missionName": c["missionName"], "rocketId": c["rocketId"]}
        for c in cols_b
    ]
    return payload


# ─── R3.11.5 — PDF export of the comparison report ──────────────────────────
@router.get("/comparison/pdf")
def get_comparison_pdf(
    ids: str = Query(..., description="Comma-separated flight IDs (2..6)"),
    group_a: Optional[str] = Query(
        None,
        alias="group_a",
        description=(
            "Optional: comma-separated baseline flight IDs for the paired "
            "Monte Carlo section. Must be supplied together with group_b."
        ),
    ),
    group_b: Optional[str] = Query(
        None,
        alias="group_b",
        description=(
            "Optional: comma-separated challenger flight IDs for the paired "
            "Monte Carlo section. Must be supplied together with group_a."
        ),
    ),
    _: str = Depends(current_user),
) -> Response:
    """Render the comparison report (and optional paired MC) as a PDF.

    The body is a deterministic-content PDF (timestamps are pinned to the
    payload, not ``now()``). The reviewer-visible canonical SHA-256 of the
    underlying JSON is embedded in the footer of every page so reviewers
    can re-derive the document from the source endpoints.

    @req SR-CMP-PDF-001 SR-CMP-PDF-002
    """
    from .paired_mc import compute_paired_report
    from . import comparison_pdf as pdf_mod  # local — keeps reportlab import lazy

    flight_ids = [s.strip() for s in ids.split(",") if s.strip()]
    if not (2 <= len(flight_ids) <= 6):
        raise HTTPException(status_code=400, detail="provide between 2 and 6 flight IDs")

    comparison_payload = _build_comparison_report(flight_ids)

    paired_payload: Optional[Dict[str, Any]] = None
    if group_a is not None or group_b is not None:
        if group_a is None or group_b is None:
            raise HTTPException(
                status_code=400,
                detail="group_a and group_b must both be provided to include paired MC",
            )
        ids_a = [s.strip() for s in group_a.split(",") if s.strip()]
        ids_b = [s.strip() for s in group_b.split(",") if s.strip()]
        if len(ids_a) != len(ids_b) or len(ids_a) < 2:
            raise HTTPException(
                status_code=400,
                detail=(
                    "paired MC section requires equal-length groups with "
                    "at least 2 pairs"
                ),
            )
        cols_a = _load_comparison_columns(ids_a)
        cols_b = _load_comparison_columns(ids_b)
        paired = compute_paired_report(
            group_a=[c["report"] for c in cols_a],
            group_b=[c["report"] for c in cols_b],
            group_a_ids=ids_a,
            group_b_ids=ids_b,
        )
        paired_payload = paired.to_dict()
        paired_payload["groupA"] = [
            {"flightId": c["flightId"], "missionName": c["missionName"], "rocketId": c["rocketId"]}
            for c in cols_a
        ]
        paired_payload["groupB"] = [
            {"flightId": c["flightId"], "missionName": c["missionName"], "rocketId": c["rocketId"]}
            for c in cols_b
        ]

    pdf_bytes, canonical_sha = pdf_mod.render_comparison_pdf(
        comparison=comparison_payload,
        paired=paired_payload,
    )
    headers = {
        "Content-Disposition": (
            f'attachment; filename="jihad_comparison_{canonical_sha[:12]}.pdf"'
        ),
        "X-JIHAD-Canonical-SHA256": canonical_sha,
    }
    return Response(content=pdf_bytes, media_type="application/pdf", headers=headers)


@router.get("/flights/{flight_id}/events")
def get_events_log(
    flight_id: str,
    _: str = Depends(current_user),
) -> Dict[str, Any]:
    """Return the events JSONL (commands + anomalies + transitions)."""
    log_path = _flights_root() / flight_id / "events.jsonl"
    if not log_path.exists():
        return {"events": [], "count": 0}
    events: List[Dict[str, Any]] = []
    with log_path.open("r", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            try:
                events.append(json.loads(line))
            except json.JSONDecodeError:
                continue
    return {"events": events, "count": len(events)}


# ─── WebSocket — multi-client live stream ───────────────────────────────────
@router.websocket("/ws/{flight_id}")
async def gcs_stream(ws: WebSocket, flight_id: str) -> None:
    """Subscribe to a flight's live stream.

    Auth is via `?token=...` query string (browsers can't set headers on WS).
    Server emits:
        {type: "telemetry", data: {...}}
        {type: "status", status: "...", by: "..."}
        {type: "command", action: "...", by: "..."}
        {type: "anomaly", level: "warning|critical", detail: "..."}
        {type: "error", detail: "..."}

    Client → server frames are ignored for now; commands go via REST.
    """
    token = ws.query_params.get("token")
    if not token:
        await ws.close(code=4401)
        return
    try:
        verify_token(token)
    except HTTPException:
        await ws.close(code=4401)
        return
    try:
        REGISTRY.get(flight_id)
    except KeyError:
        await ws.close(code=4404)
        return

    await ws.accept()
    queue = REGISTRY.subscribe(flight_id)

    # Send the current status immediately on join so reconnect UX is sticky.
    snapshot = REGISTRY.get(flight_id).to_detail()
    try:
        await ws.send_json({"type": "joined", "flight": snapshot})
    except Exception:  # allow-silent-except: "joined" send failed ⇒ client already gone; unsubscribe + return is correct teardown
        REGISTRY.unsubscribe(flight_id, queue)
        return

    async def pump_outgoing() -> None:
        while True:
            msg = await queue.get()
            await ws.send_json(msg)

    async def absorb_incoming() -> None:
        # We don't accept commands over WS — but receiving keeps the conn
        # alive and surfaces disconnects promptly.
        while True:
            await ws.receive_text()

    pump = asyncio.create_task(pump_outgoing())
    absorb = asyncio.create_task(absorb_incoming())
    try:
        done, pending = await asyncio.wait(
            {pump, absorb}, return_when=asyncio.FIRST_COMPLETED
        )
        for t in pending:
            t.cancel()
    except WebSocketDisconnect:
        pass
    finally:
        REGISTRY.unsubscribe(flight_id, queue)
        try:
            await ws.close()
        except Exception:  # noqa: BLE001
            logger.exception("GCS stream tick failed")


# ---------------------------------------------------------------------------
# J-R9.4.2 — Flight analytics / trends endpoint
# ---------------------------------------------------------------------------

@router.get("/analytics/trends")
def get_analytics_trends(
    rocket_id: Optional[str] = None,
    limit: int = 50,
    _: str = Depends(current_user),
) -> Dict[str, Any]:
    from m13_py.server.flight_history import list_flights
    from m13_py.server.cross_flight_analyzer import (
        analyze_flight_history,
        detect_trends,
    )
    from dataclasses import asdict

    entries = list_flights(rocket_id=rocket_id, limit=limit)
    raw = [
        {
            "flight_id": e.flight_id,
            "rocket_id": e.rocket_id,
            "timestamp": e.timestamp,
            "root_causes": e.root_causes,
            "worst_root_cause": e.worst_root_cause,
            "worst_confidence": e.worst_confidence,
            "failure_count": e.failure_count,
        }
        for e in entries
    ]

    report = analyze_flight_history(raw)
    trends = detect_trends(raw)

    return {
        "total_flights": report.total_flights_analyzed,
        "has_recurring_issues": report.has_recurring_issues,
        "summary": report.summary,
        "patterns": [asdict(p) for p in report.patterns],
        "trends": trends,
    }
