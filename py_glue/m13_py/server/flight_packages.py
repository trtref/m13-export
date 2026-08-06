"""Post-GNC flight package authority and release manifests.

This module is the only design→flight compiler boundary.  Its public compile
request identifies one already-signed GNC design and nothing else.  GNC-only
qualification facts must already be inside that signed authority record; the
release engineer cannot re-enter or replace them at compile time.  Vehicle
and scenario drafts, board selection, firmware identity, and verification
evidence are intentionally outside this compiler; their authorities bind
later in Execution and FlightRelease.

@req J-MISSION-AUTHORITY-SEPARATION
@req SR-FLIGHT-PACKAGE-001 SR-FLIGHT-PACKAGE-002 SR-FLIGHT-RELEASE-001
"""
from __future__ import annotations

import hashlib
import hmac
import json
import math
import os
import re
import sqlite3
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    ValidationError,
    model_validator,
)

from . import audit, gnc, parameters
from ._package_crypto import (
    PackageSigningKeyError,
    public_key_matches_trust,
    sha256_hex,
    sign_hash,
    verify_hash,
)
from ._flight_package_wire import serialize_signed_package
from ._flight_execution_containment import (
    CONTAINED_FLIGHT_EXECUTION_SCHEMA,
    FLIGHT_EXECUTION_CONTAINMENT_MESSAGE,
    FLIGHT_EXECUTION_CONTAINMENT_REASON,
    FLIGHT_EXECUTION_REPLACEMENT_ARTIFACT,
    reject_flight_execution_v2,
    reject_flight_execution_v2_wire,
)
from ._record_durability import RecordCorruptError
from .auth import require_role
from .gnc_config import GncConfig
from .flight_source_registry import (
    FLIGHT_PACKAGE_ALLOCATION_IDS,
    FLIGHT_PACKAGE_CONTROL_IDS,
    FLIGHT_PACKAGE_GUIDANCE_IDS,
    FLIGHT_PACKAGE_NAVIGATION_IDS,
)
from .schemas import ControlParams, SeekerOverride


router = APIRouter(prefix="/api/flight-packages", tags=["flight-packages"])

_SHA = r"^[0-9a-f]{64}$"
_ID = r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$"
_hash_package_payload = sha256_hex
_FLIGHT_GNC_COMPILER_VERSION = "m13-flight-gnc-1.0.0"
_MAX_FLIGHT_RUNTIME_PARAMETERS = 192


def _now() -> datetime:
    return datetime.now(timezone.utc)


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)


class SchedulerRates(StrictModel):
    nav_hz: float = Field(..., gt=0.0, le=5000.0)
    guidance_hz: float = Field(..., gt=0.0, le=5000.0)
    control_hz: float = Field(..., gt=0.0, le=5000.0)
    allocation_hz: float = Field(..., gt=0.0, le=5000.0)
    telemetry_hz: float = Field(..., gt=0.0, le=1000.0)
    health_hz: float = Field(..., gt=0.0, le=1000.0)


class QualifiedEnvelope(StrictModel):
    altitude_m_min: float = Field(..., ge=-1000.0, le=2_000_000.0)
    altitude_m_max: float = Field(..., ge=-1000.0, le=2_000_000.0)
    speed_m_s_min: float = Field(..., ge=0.0, le=20_000.0)
    speed_m_s_max: float = Field(..., ge=0.0, le=20_000.0)
    mach_min: float = Field(..., ge=0.0, le=100.0)
    mach_max: float = Field(..., ge=0.0, le=100.0)
    qbar_pa_min: float = Field(..., ge=0.0, le=100_000_000.0)
    qbar_pa_max: float = Field(..., ge=0.0, le=100_000_000.0)
    mass_kg_min: float = Field(..., gt=0.0, le=10_000_000.0)
    mass_kg_max: float = Field(..., gt=0.0, le=10_000_000.0)
    max_target_range_m: float = Field(..., gt=0.0, le=20_000_000.0)
    max_waypoints: int = Field(..., ge=0, le=32)
    allowed_launch_modes: List[Literal["ground", "air", "sea"]] = Field(
        ..., min_length=1
    )

    @model_validator(mode="after")
    def _ordered(self) -> "QualifiedEnvelope":
        for lo_name, hi_name in (
            ("altitude_m_min", "altitude_m_max"),
            ("speed_m_s_min", "speed_m_s_max"),
            ("mach_min", "mach_max"),
            ("qbar_pa_min", "qbar_pa_max"),
            ("mass_kg_min", "mass_kg_max"),
        ):
            if getattr(self, lo_name) > getattr(self, hi_name):
                raise ValueError(f"{lo_name} must not exceed {hi_name}")
        if len(set(self.allowed_launch_modes)) != len(self.allowed_launch_modes):
            raise ValueError("allowed_launch_modes must be unique")
        return self


class GuidanceSegment(StrictModel):
    law_id: str = Field(..., pattern=_ID)
    guard: str = Field(..., pattern=_ID)
    guard_value: Optional[float] = Field(None, allow_inf_nan=False)
    reference_epoch: str = Field(..., pattern=_ID)
    preactivation_policy: str = Field(..., pattern=_ID)
    reset_policy: str = Field(..., pattern=_ID)
    guard_dwell_s: float = Field(..., ge=0.0, le=60.0)
    handoff_type: Literal["immediate", "crossfade"]
    handoff_duration_s: float = Field(..., ge=0.0, le=30.0)
    handoff_slew_rate_mps3: float = Field(..., ge=0.0, le=10_000.0)


class RuntimeParameter(StrictModel):
    path: str = Field(
        ...,
        pattern=r"^(navigation|guidance|control|allocation|actuators)\.[A-Za-z0-9_.]+$",
    )
    value: float = Field(..., allow_inf_nan=False)
    unit: str = Field(..., min_length=1, max_length=32)
    source: Literal["gnc_design"] = "gnc_design"


class GainScheduleArtifact(StrictModel):
    """Signed identity of the exact packed gain table mounted by firmware.

    The bytes do not travel through this JSON record; they live in the
    independent gain-table flash partition.  These four fields bind those
    bytes to the GNC seal and let the board reject a missing, truncated,
    substituted, or wrong-format table before constructing a controller.
    """

    format: Literal["jgtb", "jtls", "jtlq"]
    sha256: str = Field(..., pattern=_SHA)
    byte_length: int = Field(..., gt=0, le=4_294_967_295)
    design_dt_s: float = Field(..., gt=0.0, allow_inf_nan=False)


class SensorAcceptance(StrictModel):
    phase: Literal["boost", "coast", "terminal"]
    sensor: Literal["imu", "baro", "mag", "gps"]
    accepted: bool


class DerivedRuntimeModel(StrictModel):
    field_id: str = Field(..., pattern=_ID)
    value: float = Field(..., allow_inf_nan=False)
    unit: str = Field(..., min_length=1, max_length=32)
    frame: str = Field(..., min_length=1, max_length=32)
    derivation_id: str = Field(..., pattern=_ID)
    source_hash: str = Field(..., pattern=_SHA)


class SeekerRuntimeConfig(StrictModel):
    kind: Literal["IR", "RFActive", "RFSemiActive", "Optical", "Multispectral"]
    activation_guard: str = Field(..., pattern=_ID)
    activation_guard_value: Optional[float] = Field(None, allow_inf_nan=False)
    fov_half_angle_rad: float = Field(..., gt=0.0, le=math.pi)
    boresight_az_rad: float = Field(..., ge=-math.pi, le=math.pi)
    boresight_el_rad: float = Field(..., ge=-math.pi / 2, le=math.pi / 2)
    min_range_m: float = Field(..., ge=0.0, le=100_000.0)
    max_range_m: float = Field(..., gt=0.0, le=1_000_000.0)


class CompileFlightGncRequest(StrictModel):
    gnc_design_id: str = Field(..., min_length=1, max_length=128)


class SignedGncQualificationContext(StrictModel):
    """Qualification facts sealed inside the signed Stage-3 GNC record.

    This is deliberately not part of :class:`CompileFlightGncRequest`.
    Compilation may consume the immutable context, but a release engineer may
    not author a second envelope or model list while preparing the package.
    """

    qualified_envelope: QualifiedEnvelope
    derived_runtime_models: List[DerivedRuntimeModel] = Field(default_factory=list)


class FlightGncPackage(StrictModel):
    package_id: str
    schema_version: Literal["m13.flight-gnc-package.v1"] = "m13.flight-gnc-package.v1"
    created_at: datetime
    compiler_version: str
    navigation_id: str
    control_id: str
    allocation_id: str
    gain_schedule_artifact: Optional[GainScheduleArtifact] = None
    guidance_program: List[GuidanceSegment]
    runtime_parameters: List[RuntimeParameter] = Field(
        ..., max_length=_MAX_FLIGHT_RUNTIME_PARAMETERS
    )
    scheduler_rates: SchedulerRates
    sensor_acceptance_matrix: List[SensorAcceptance]
    seeker: Optional[SeekerRuntimeConfig] = None
    execution_topology: Literal["separated", "fused-reserve"]
    derived_runtime_models: List[DerivedRuntimeModel]
    qualified_envelope: QualifiedEnvelope
    gnc_design_hash: str = Field(..., pattern=_SHA)


PackageStatus = Literal["compiled", "signed", "revoked"]


class FlightGncPackageRecord(StrictModel):
    package: FlightGncPackage
    payload_sha256: str = Field(..., pattern=_SHA)
    status: PackageStatus = "compiled"
    compiled_by: str
    signed_at: Optional[datetime] = None
    signed_by: Optional[str] = None
    signer_role: Optional[Literal["gnc_release_authority"]] = None
    signature_b64: Optional[str] = None
    public_key_b64: Optional[str] = None
    revoked_at: Optional[datetime] = None
    revoked_by: Optional[str] = None
    revocation_reason: Optional[str] = None
    version: int = Field(1, ge=1)


EventType = Literal["separate_stage", "ignite_stage", "fire_pyro", "deploy_device"]
LifecycleGuard = Literal[
    "immediate",
    "systems_ready",
    "arm_authorized",
    "armed",
    "launch_detected",
    "burnout",
    "time_since_start",
    "time_since_ignition",
    "altitude_above",
    "altitude_below",
    "velocity_above",
    "velocity_below",
    "flight_phase_reached",
    "range_to_go_below",
]
_LIFECYCLE_SCALAR_GUARDS = frozenset(
    {
        "time_since_start",
        "time_since_ignition",
        "altitude_above",
        "altitude_below",
        "velocity_above",
        "velocity_below",
        "flight_phase_reached",
        "range_to_go_below",
    }
)


class LifecycleTransition(StrictModel):
    from_phase: str = Field(..., pattern=_ID)
    to_phase: str = Field(..., pattern=_ID)
    guard: LifecycleGuard
    guard_value: Optional[float] = Field(None, allow_inf_nan=False)
    dwell_s: float = Field(..., ge=0.0, le=600.0)

    @model_validator(mode="after")
    def _guard_shape(self) -> "LifecycleTransition":
        needs_value = self.guard in _LIFECYCLE_SCALAR_GUARDS
        if needs_value != (self.guard_value is not None):
            raise ValueError(
                f"lifecycle guard {self.guard!r} "
                + ("requires guard_value" if needs_value else "forbids guard_value")
            )
        return self


class FlightPhasePolicy(StrictModel):
    """Sensor-driven physical phase timing owned by Execution, not Vehicle.

    The board has no plant-thrust oracle.  Burnout observation therefore uses
    the signed stage schedule as an eligibility boundary and live axial
    acceleration as the confirming measurement.
    """

    stage_burnout_times_s: List[float] = Field(..., min_length=1, max_length=8)
    stage_ignition_delays_s: List[float] = Field(..., min_length=1, max_length=8)
    burnout_accel_g: float = Field(..., gt=0.0, le=10.0, allow_inf_nan=False)
    burnout_hold_s: float = Field(..., ge=0.0, le=5.0, allow_inf_nan=False)
    burnout_detection_ratio: Literal[1.0]
    start_in_free_flight: bool

    @model_validator(mode="after")
    def _closed_schedule(self) -> "FlightPhasePolicy":
        if len(self.stage_burnout_times_s) != len(self.stage_ignition_delays_s):
            raise ValueError("stage timing arrays must have identical lengths")
        if any(
            not math.isfinite(value) or value < 0.0 or value > 1800.0
            for value in self.stage_burnout_times_s
        ):
            raise ValueError("stage burnout times must be finite in [0, 1800] s")
        if any(
            not math.isfinite(value) or value < -30.0 or value > 600.0
            for value in self.stage_ignition_delays_s
        ):
            raise ValueError("stage ignition delays must be finite in [-30, 600] s")
        if not self.start_in_free_flight and self.stage_burnout_times_s[0] <= 0.0:
            raise ValueError("a powered launch requires a positive first-stage burn time")
        return self


class EventCapability(StrictModel):
    capability_id: str = Field(..., pattern=_ID)
    event_type: EventType
    hal_endpoint: str = Field(
        ...,
        pattern=r"^endpoint/[A-Za-z0-9][A-Za-z0-9._+:/-]{0,119}$",
    )
    allowed_phases: List[str] = Field(..., min_length=1)
    timeout_ms: int = Field(..., ge=1, le=60_000)
    max_retries: int = Field(..., ge=0, le=3)
    acknowledgement_required: Literal[True] = True
    continuity_required: Literal[True] = True


class EventProfile(StrictModel):
    profile_id: str = Field(..., pattern=_ID)
    capability_ids: List[str] = Field(..., min_length=1)
    min_event_offset_s: float = Field(..., ge=0.0, le=100_000.0)
    max_event_offset_s: float = Field(..., ge=0.0, le=100_000.0)

    @model_validator(mode="after")
    def _offsets(self) -> "EventProfile":
        if self.min_event_offset_s > self.max_event_offset_s:
            raise ValueError("min_event_offset_s must not exceed max_event_offset_s")
        return self


class FlightExecutionPackage(StrictModel):
    package_id: str
    schema_version: Literal["m13.flight-execution-package.v2"] = (
        "m13.flight-execution-package.v2"
    )
    created_at: datetime
    compiler_version: str
    flight_gnc_package_hash: str = Field(..., pattern=_SHA)
    hardware_configuration_hash: Optional[str] = Field(None, pattern=_SHA)
    board_profiles: List[str] = Field(default_factory=list)
    compatible_firmware_hashes: List[str] = Field(default_factory=list)
    flight_phase_policy: FlightPhasePolicy
    lifecycle: List[LifecycleTransition]
    capabilities: List[EventCapability]
    event_profiles: List[EventProfile]


class FlightExecutionPackageRecord(StrictModel):
    package: FlightExecutionPackage
    payload_sha256: str = Field(..., pattern=_SHA)
    status: PackageStatus = "compiled"
    compiled_by: str
    signed_at: Optional[datetime] = None
    signed_by: Optional[str] = None
    signer_role: Optional[Literal["flight_software_release_authority"]] = None
    signature_b64: Optional[str] = None
    public_key_b64: Optional[str] = None
    revoked_at: Optional[datetime] = None
    revoked_by: Optional[str] = None
    revocation_reason: Optional[str] = None
    version: int = Field(1, ge=1)


class FlightExecutionAuthoringStatus(StrictModel):
    """Server-owned truth for the contained post-GNC v2 workflow."""

    schema_version: Literal["m13.flight-execution-authoring-status.v1"] = (
        "m13.flight-execution-authoring-status.v1"
    )
    contained_schema: Literal["m13.flight-execution-package.v2"] = (
        CONTAINED_FLIGHT_EXECUTION_SCHEMA
    )
    replacement_artifact: Literal["FlightEventPlan"] = (
        FLIGHT_EXECUTION_REPLACEMENT_ARTIFACT
    )
    reason: Literal["flight_execution_v2_contained"] = (
        FLIGHT_EXECUTION_CONTAINMENT_REASON
    )
    message: str = FLIGHT_EXECUTION_CONTAINMENT_MESSAGE
    authoring_enabled: Literal[False] = False
    signing_enabled: Literal[False] = False
    build_enabled: Literal[False] = False
    release_enabled: Literal[False] = False
    upload_enabled: Literal[False] = False
    operational_mission_enabled: Literal[False] = False
    certificate_signing_enabled: Literal[False] = False
    history_read_enabled: Literal[True] = True
    integrity_verification_enabled: Literal[True] = True
    revocation_enabled: Literal[True] = True


class Approval(StrictModel):
    actor: str
    approved_at: datetime
    payload_sha256: str = Field(..., pattern=_SHA)


class FlightReleaseManifest(StrictModel):
    release_id: str
    schema_version: Literal["m13.flight-release-manifest.v1"] = (
        "m13.flight-release-manifest.v1"
    )
    created_at: datetime
    valid_until: datetime
    firmware_artifact_hash: str = Field(..., pattern=_SHA)
    flight_gnc_package_hash: str = Field(..., pattern=_SHA)
    board_event_binding_package_hash: str = Field(..., pattern=_SHA)
    compatible_boards: List[str]
    hardware_configuration_hash: Optional[str] = Field(None, pattern=_SHA)
    # Evidence is attached by the later verification/release authority.  It
    # is intentionally absent when the release candidate is first assembled;
    # Flight GNC compilation must not ask an operator to type a future report
    # hash or carry it into the board package.
    design_evidence_hash: Optional[str] = Field(None, pattern=_SHA)
    # These fields are server-owned evidence verdicts.  A client cannot set
    # them to "passed"; until durable evidence authorities are wired the
    # compiler emits an explicitly non-releasable candidate.
    verification_status: Literal["unverified", "passed"] = "unverified"
    validation_status: Literal["unverified", "passed"] = "unverified"
    hil_status: Literal["unverified", "passed"] = "unverified"


class FlightReleaseRecord(StrictModel):
    manifest: FlightReleaseManifest
    payload_sha256: str = Field(..., pattern=_SHA)
    build_id: str
    flight_gnc_package_id: str
    board_event_binding_package_id: str
    status: Literal["draft", "approved", "signed", "revoked"] = "draft"
    created_by: str
    approvals: List[Approval] = Field(default_factory=list)
    signed_at: Optional[datetime] = None
    signed_by: Optional[str] = None
    signer_role: Optional[Literal["release_authority"]] = None
    signature_b64: Optional[str] = None
    public_key_b64: Optional[str] = None
    revoked_at: Optional[datetime] = None
    revoked_by: Optional[str] = None
    revocation_reason: Optional[str] = None
    version: int = Field(1, ge=1)


class RevokeRequest(StrictModel):
    reason: str = Field(..., min_length=4, max_length=500)


class FlightPackageRecordCorruptError(RecordCorruptError):
    """Durable package evidence failed replay validation."""


_DB_PATH = Path(
    os.environ.get(
        "JIHAD_FLIGHT_PACKAGES_DB_PATH",
        str(Path(__file__).resolve().parent / "flight_packages.db"),
    )
).expanduser()
_DB_LOCK = threading.RLock()
_DB_READY = False


def _db() -> sqlite3.Connection:
    _DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(_DB_PATH), timeout=5.0)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=FULL")
    conn.execute("PRAGMA busy_timeout=3000")
    return conn


def _ensure_db() -> None:
    global _DB_READY
    with _DB_LOCK:
        if _DB_READY:
            return
        with _db() as conn:
            conn.execute(
                "CREATE TABLE IF NOT EXISTS flight_packages ("
                "kind TEXT NOT NULL, id TEXT NOT NULL, data TEXT NOT NULL, "
                "updated_at TEXT NOT NULL, PRIMARY KEY(kind, id))"
            )
        _DB_READY = True


def _put(
    kind: str,
    record_id: str,
    record: BaseModel,
    *,
    expected_version: Optional[int] = None,
) -> None:
    _ensure_db()
    data = record.model_dump_json(by_alias=True)
    with _DB_LOCK, _db() as conn:
        conn.execute("BEGIN IMMEDIATE")
        existing = conn.execute(
            "SELECT data FROM flight_packages WHERE kind=? AND id=?",
            (kind, record_id),
        ).fetchone()
        if expected_version is not None:
            if existing is None:
                raise HTTPException(409, detail={"reason": "package_version_conflict"})
            try:
                current_version = int(json.loads(existing[0]).get("version", 1))
            except (TypeError, ValueError, json.JSONDecodeError) as exc:
                raise FlightPackageRecordCorruptError(
                    f"{kind} row {record_id!r} has invalid version"
                ) from exc
            if current_version != expected_version:
                raise HTTPException(409, detail={"reason": "package_version_conflict"})
        conn.execute(
            "INSERT OR REPLACE INTO flight_packages(kind,id,data,updated_at) "
            "VALUES(?,?,?,?)",
            (kind, record_id, data, _now().isoformat()),
        )


def _get(kind: str, record_id: str, model: type[BaseModel]) -> BaseModel:
    _ensure_db()
    with _DB_LOCK, _db() as conn:
        row = conn.execute(
            "SELECT data FROM flight_packages WHERE kind=? AND id=?",
            (kind, record_id),
        ).fetchone()
    if row is None:
        raise HTTPException(404, f"unknown {kind} id {record_id!r}")
    try:
        return model.model_validate_json(row[0])
    except Exception as exc:
        raise FlightPackageRecordCorruptError(
            f"{kind} row {record_id!r} failed validation: {exc}"
        ) from exc


def _list(kind: str, model: type[BaseModel]) -> List[BaseModel]:
    _ensure_db()
    with _DB_LOCK, _db() as conn:
        rows = conn.execute(
            "SELECT data FROM flight_packages WHERE kind=? ORDER BY updated_at DESC",
            (kind,),
        ).fetchall()
    try:
        return [model.model_validate_json(row[0]) for row in rows]
    except Exception as exc:
        raise FlightPackageRecordCorruptError(
            f"{kind} list failed validation: {exc}"
        ) from exc


def get_flight_gnc_record(package_id: str) -> FlightGncPackageRecord:
    return FlightGncPackageRecord.model_validate(
        _get("flight_gnc", package_id, FlightGncPackageRecord)
    )


def get_flight_execution_record(package_id: str) -> FlightExecutionPackageRecord:
    return FlightExecutionPackageRecord.model_validate(
        _get("flight_execution", package_id, FlightExecutionPackageRecord)
    )


def get_flight_release_record(release_id: str) -> FlightReleaseRecord:
    return FlightReleaseRecord.model_validate(
        _get("flight_release", release_id, FlightReleaseRecord)
    )


_RICH_CONTROL_BLOCK_FIELDS = {
    "indi": {
        "omegaDotCutoffHz": "indi_omega_dot_cutoff_hz",
        "throwOnSingularG": "indi_throw_on_singular_g",
        "momentMaxRoll": "indi_moment_max_roll",
        "momentMaxPitch": "indi_moment_max_pitch",
        "momentMaxYaw": "indi_moment_max_yaw",
        "gPinvDamping": "indi_g_pinv_damping",
    },
    "smc": {
        "kRoll": "smc_k_roll",
        "kPitch": "smc_k_pitch",
        "kYaw": "smc_k_yaw",
        "phiRoll": "smc_phi_roll",
        "phiPitch": "smc_phi_pitch",
        "phiYaw": "smc_phi_yaw",
        "eta": "smc_eta",
        "momentMaxRoll": "smc_moment_max_roll",
        "momentMaxPitch": "smc_moment_max_pitch",
        "momentMaxYaw": "smc_moment_max_yaw",
    },
    "lmpc": {
        "attitudeIntegralGain": "lmpc_attitude_integral_gain",
        "attitudeIntegralClampRoll": "lmpc_attitude_integral_clamp_roll",
        "attitudeIntegralClampPitch": "lmpc_attitude_integral_clamp_pitch",
        "attitudeIntegralClampYaw": "lmpc_attitude_integral_clamp_yaw",
        "attitudeIntegralLeakHz": "lmpc_attitude_integral_leak_hz",
        "qpMaxIters": "lmpc_qp_max_iters",
        "qpEpsPri": "lmpc_qp_eps_pri",
        "qpEpsDual": "lmpc_qp_eps_dual",
        "qpRho": "lmpc_qp_rho",
    },
}

_RICH_CONTROL_SCALAR_FIELDS = {
    "lqrQDiag": "lqr_q_diag",
    "lqrRDiag": "lqr_r_diag",
    "sdreQAttitude": "sdre_q_attitude",
    "sdreQRate": "sdre_q_rate",
    "sdreRControl": "sdre_r_control",
    "sdreOnlineSolve": "sdre_online_solve",
    "sdrePerPhaseWeights": "sdre_per_phase_weights",
    "sdreQAttitudeTerminal": "sdre_q_attitude_terminal",
    "sdreQRateTerminal": "sdre_q_rate_terminal",
    "sdreRControlTerminal": "sdre_r_control_terminal",
    "hInfinityMomentMax": "h_infinity_moment_max",
}

_THREE_LOOP_BASE_FIELDS = frozenset({"kA", "kQ", "kD", "kRoll", "momentMax"})
_THREE_LOOP_RUNTIME_FIELDS = {
    "tA": "three_loop_t_a",
    "kIA": "three_loop_k_i_a",
    "accelIntClamp": "three_loop_accel_int_clamp",
    "qCmdMax": "three_loop_q_cmd_max",
    "accelAuthorityQbarCoeff": "three_loop_accel_authority_qbar_coeff",
    "accelAuthorityFloorMps2": "three_loop_accel_authority_floor_mps2",
}


def _project_rich_control(raw: Any) -> Any:
    """Project the free-form UI ControlSpec into the typed GNC authority.

    Durable GNC records retain richer nested operator blocks than
    ``ControlConfig``.  Flatten only the documented run-wire fields into its
    validated ``params`` holder; UI-only keys never become generic board
    paths and unknown parameter names are rejected later against
    ``schemas.ControlParams``.
    """

    if not isinstance(raw, dict):
        return raw
    projected: Dict[str, Any] = {}
    for key in (
        "backend",
        "gains",
        "controlStartDelayS",
        "gainScheduleEnabled",
        "perAxisGains",
        "attitudeLoop",
        "rateLoop",
        "alphaAuth",
        "altHold",
    ):
        if key in raw:
            projected[key] = raw[key]

    params_raw = raw.get("params")
    if params_raw is None:
        params: Dict[str, Any] = {}
    elif isinstance(params_raw, dict):
        params = dict(params_raw)
    else:
        # Preserve the malformed value so Pydantic reports its exact location.
        projected["params"] = params_raw
        return projected

    three_loop = raw.get("threeLoop")
    if isinstance(three_loop, dict):
        base = {
            key: value
            for key, value in three_loop.items()
            if key in _THREE_LOOP_BASE_FIELDS
        }
        if base:
            projected["threeLoop"] = base
        for source, target in _THREE_LOOP_RUNTIME_FIELDS.items():
            if source in three_loop:
                params[target] = three_loop[source]
    elif three_loop is not None:
        projected["threeLoop"] = three_loop

    for block_name, fields in _RICH_CONTROL_BLOCK_FIELDS.items():
        block = raw.get(block_name)
        if not isinstance(block, dict):
            continue
        for source, target in fields.items():
            if source in block:
                params[target] = block[source]
    for source, target in _RICH_CONTROL_SCALAR_FIELDS.items():
        if source in raw:
            params[target] = raw[source]
    if params:
        projected["params"] = params
    return projected


def _project_gnc_config(raw: Dict[str, Any]) -> GncConfig:
    """Validate only the typed GNC boundary; UI-only draft holders stay out."""

    projected: Dict[str, Any] = {}
    for name, field in GncConfig.model_fields.items():
        alias = field.alias or name
        if alias in raw:
            value = raw[alias]
            projected[alias] = (
                _project_rich_control(value) if name == "control" else value
            )
        elif name in raw:
            value = raw[name]
            projected[name] = (
                _project_rich_control(value) if name == "control" else value
            )
    try:
        cfg = GncConfig.model_validate(projected)
    except ValidationError as exc:
        raise HTTPException(
            409,
            detail={
                "reason": "signed_gnc_schema_mismatch",
                "issues": [
                    {
                        "loc": [str(part) for part in issue["loc"]],
                        "msg": issue["msg"],
                    }
                    for issue in exc.errors()
                ],
                "message": (
                    "The signed GNC record does not match the current GNC "
                    "package compiler schema. Re-open the GNC design, resolve "
                    "the listed fields, and sign it again."
                ),
            },
        ) from exc
    if not cfg.is_ready():
        raise HTTPException(
            409,
            detail={"reason": "gnc_design_not_ready", "gaps": cfg.readiness_gaps()},
        )
    return cfg


def _guidance_segments(cfg: GncConfig) -> List[GuidanceSegment]:
    assert cfg.guidance is not None
    if cfg.guidance.program is not None:
        return [
            GuidanceSegment(
                law_id=row.law_id,
                guard=row.guard,
                guard_value=row.guard_value,
                reference_epoch=row.reference_epoch,
                preactivation_policy=row.preactivation_policy,
                reset_policy=row.reset_policy,
                guard_dwell_s=row.guard_dwell_s,
                handoff_type=row.handoff_type,
                handoff_duration_s=row.handoff_duration_s,
                handoff_slew_rate_mps3=row.handoff_slew_rate_mps3,
            )
            for row in cfg.guidance.program
        ]
    assert cfg.guidance.per_phase is not None
    return [
        GuidanceSegment(
            law_id=law,
            guard="immediate" if index == 0 else "flight_phase_reached",
            guard_value=None if index == 0 else float(index),
            reference_epoch="law_default",
            preactivation_policy="law_default",
            reset_policy="law_default",
            guard_dwell_s=0.0,
            handoff_type="immediate",
            handoff_duration_s=0.0,
            handoff_slew_rate_mps3=0.0,
        )
        for index, (_, law) in enumerate(cfg.guidance.per_phase.items())
    ]


_FLIGHT_GUIDANCE_PARAMETER_FIELDS = frozenset(
    {
        "optimal_pn_n_prime",
        "pitch_program_mode",
        "pitch_program_burnout_pitch_deg",
        "pitch_program_schedule_s",
        "pitch_program_schedule_deg",
        "pitch_program_bearing_schedule_deg",
        "pitch_schedule",
        "bang_bang_lambda",
        "bang_bang_u_max_mps2",
        "bang_bang_epsilon",
        "clos_kp",
        "clos_kd",
        "igc_n",
        "igc_angular_accel_max_rad_s2",
        "impact_angle_n1",
        "impact_angle_n2",
        "impact_angle_gamma_deg",
        "smc_k",
        "smc_phi",
        "pure_pursuit_k",
        "lift_drag_ratio",
        "cruise_altitude_m",
        "sea_skim_altitude_m",
        "k_alt_accel_mps2_per_m",
        "k_vz_accel_mps2_per_mps",
        "k_gamma_accel",
        "cruise_alpha_trim_deg",
        "cruise_k_alt",
        "cruise_k_vz",
        "cruise_k_i",
        "glide_alpha_trim_deg",
        "glide_k_gamma",
        "boost_alt_hold_altitude_m",
        "boost_alt_hold_direct_fin_output",
        "boost_alt_hold_kp",
        "boost_alt_hold_ki",
        "boost_alt_hold_kd",
        "boost_alt_hold_cmd_limit_rad",
        "boost_alt_hold_k_rate_damp",
        "impact_angle_deg",
        "tau_bias_s",
        "pn_biased_alpha_trim_deg",
        "pn_biased_k_att_rad_per_mps2",
        "pn_biased_att_bias_limit_rad",
    }
)

_FLIGHT_NAVIGATION_PARAMETER_FIELDS = frozenset(
    {
        "ekf_q_diag",
        "ekf_r_diag",
        "ukf15_alpha",
        "ukf15_beta",
        "ukf15_kappa",
        "ekf15_cov_floor_att_rad",
        "ekf15_cov_floor_gyro_bias_rad_s",
        "ekf15_cov_floor_accel_bias_m_s2",
        "ekf15_velocity_attitude_aoa_tol_rad",
        "ekf15_velocity_attitude_min_speed_m_s",
        "ekf15_gravity_leveling_accel_tol_m_s2",
        "ekf15_gravity_leveling_sigma_m_s2",
        "ekf15_reacquire_att_sigma_rad",
        "ekf15_reacquire_gyro_bias_sigma_rad_s",
        "ekf15_reacquire_rejection_accum_threshold",
        "ekf15_reacquire_rejection_decay",
    }
)

_NAVIGATION_PARAMETER_FIELDS_BY_BACKEND = {
    "ekf15": frozenset(
        {
            "ekf_q_diag",
            "ekf_r_diag",
            "ekf15_cov_floor_att_rad",
            "ekf15_cov_floor_gyro_bias_rad_s",
            "ekf15_cov_floor_accel_bias_m_s2",
            "ekf15_velocity_attitude_aoa_tol_rad",
            "ekf15_velocity_attitude_min_speed_m_s",
            "ekf15_gravity_leveling_accel_tol_m_s2",
            "ekf15_gravity_leveling_sigma_m_s2",
            "ekf15_reacquire_att_sigma_rad",
            "ekf15_reacquire_gyro_bias_sigma_rad_s",
            "ekf15_reacquire_rejection_accum_threshold",
            "ekf15_reacquire_rejection_decay",
        }
    ),
    "ekf22": frozenset({"ekf_q_diag", "ekf_r_diag"}),
    "ukf15": frozenset(
        {
            "ekf_q_diag",
            "ekf_r_diag",
            "ukf15_alpha",
            "ukf15_beta",
            "ukf15_kappa",
        }
    ),
    "ckf15": frozenset({"ekf_q_diag", "ekf_r_diag"}),
}

_NAVIGATION_DIAGONAL_LENGTHS = {
    "ekf15": {"ekf_q_diag": 4, "ekf_r_diag": 3},
    "ekf22": {"ekf_q_diag": 7, "ekf_r_diag": 4},
    "ukf15": {"ekf_q_diag": 4, "ekf_r_diag": 3},
    "ckf15": {"ekf_q_diag": 4, "ekf_r_diag": 3},
}

_GUIDANCE_PARAMETER_LAWS = {
    "optimal_pn_n_prime": frozenset({"optimal-pn"}),
    "pitch_program_mode": frozenset({"pitch-program"}),
    "pitch_program_burnout_pitch_deg": frozenset({"pitch-program"}),
    "pitch_program_schedule_s": frozenset({"pitch-program"}),
    "pitch_program_schedule_deg": frozenset({"pitch-program"}),
    "pitch_program_bearing_schedule_deg": frozenset({"pitch-program"}),
    "pitch_schedule": frozenset({"pitch-program"}),
    "bang_bang_lambda": frozenset({"bang-bang"}),
    "bang_bang_u_max_mps2": frozenset({"bang-bang"}),
    "bang_bang_epsilon": frozenset({"bang-bang"}),
    "clos_kp": frozenset({"clos"}),
    "clos_kd": frozenset({"clos"}),
    "igc_n": frozenset({"igc"}),
    "igc_angular_accel_max_rad_s2": frozenset({"igc"}),
    "impact_angle_n1": frozenset({"impact-angle"}),
    "impact_angle_n2": frozenset({"impact-angle"}),
    "impact_angle_gamma_deg": frozenset({"impact-angle"}),
    "smc_k": frozenset({"sliding-mode-guidance"}),
    "smc_phi": frozenset({"sliding-mode-guidance"}),
    "pure_pursuit_k": frozenset({"pure-pursuit", "lead-collision"}),
    "lift_drag_ratio": frozenset({"glide"}),
    "cruise_altitude_m": frozenset({"cruise"}),
    "sea_skim_altitude_m": frozenset({"cruise"}),
    "k_alt_accel_mps2_per_m": frozenset({"cruise"}),
    "k_vz_accel_mps2_per_mps": frozenset({"cruise"}),
    "k_gamma_accel": frozenset({"glide", "cruise"}),
    "cruise_alpha_trim_deg": frozenset({"cruise"}),
    "cruise_k_alt": frozenset({"cruise"}),
    "cruise_k_vz": frozenset({"cruise"}),
    "cruise_k_i": frozenset({"cruise"}),
    "glide_alpha_trim_deg": frozenset({"glide"}),
    "glide_k_gamma": frozenset({"glide"}),
    "boost_alt_hold_altitude_m": frozenset({"boost-alt-hold"}),
    "boost_alt_hold_direct_fin_output": frozenset({"boost-alt-hold"}),
    "boost_alt_hold_kp": frozenset({"boost-alt-hold"}),
    "boost_alt_hold_ki": frozenset({"boost-alt-hold"}),
    "boost_alt_hold_kd": frozenset({"boost-alt-hold"}),
    "boost_alt_hold_cmd_limit_rad": frozenset({"boost-alt-hold"}),
    "boost_alt_hold_k_rate_damp": frozenset({"boost-alt-hold"}),
    "impact_angle_deg": frozenset({"pn-biased"}),
    "tau_bias_s": frozenset({"pn-biased"}),
    "pn_biased_alpha_trim_deg": frozenset({"pn-biased"}),
    "pn_biased_k_att_rad_per_mps2": frozenset({"pn-biased"}),
    "pn_biased_att_bias_limit_rad": frozenset({"pn-biased"}),
}

assert set(_GUIDANCE_PARAMETER_LAWS) == _FLIGHT_GUIDANCE_PARAMETER_FIELDS


def _validate_compilable_gnc(
    cfg: GncConfig,
    derived_runtime_models: List[DerivedRuntimeModel],
) -> None:
    """Reject only values outside the closed FlightGncPackage contract."""

    assert cfg.navigation is not None and cfg.guidance is not None
    assert cfg.control is not None and cfg.allocation is not None
    blockers: List[str] = []

    if cfg.navigation.backend not in FLIGHT_PACKAGE_NAVIGATION_IDS:
        blockers.append(f"navigation.backend={cfg.navigation.backend}")
    if cfg.control.backend not in FLIGHT_PACKAGE_CONTROL_IDS:
        blockers.append(f"control.backend={cfg.control.backend}")
    if cfg.allocation.backend not in FLIGHT_PACKAGE_ALLOCATION_IDS:
        blockers.append(f"allocation.backend={cfg.allocation.backend}")
    if cfg.gnc_mode != "separated":
        blockers.append(f"gnc_mode={cfg.gnc_mode}")
    if cfg.guidance.per_phase is not None:
        blockers.append("guidance.per_phase")

    program = cfg.guidance.program or []
    for index, segment in enumerate(program):
        if segment.law_id not in FLIGHT_PACKAGE_GUIDANCE_IDS:
            blockers.append(f"guidance.program[{index}].law_id={segment.law_id}")
        if segment.force_phase_override:
            blockers.append(f"guidance.program[{index}].force_phase_override")

    try:
        runtime_parameters = _runtime_parameters(cfg)
    except ValueError as exc:
        blockers.append(str(exc))
    else:
        if len(runtime_parameters) > _MAX_FLIGHT_RUNTIME_PARAMETERS:
            blockers.append("runtime_parameters.capacity")

    # These are named runtime models, not generic evidence.  The current
    # firmware deliberately has no typed consumer for them and therefore
    # rejects a non-empty array.  Stop earlier at the compiler boundary so a
    # server can never mint a package that the board is guaranteed to refuse.
    if derived_runtime_models:
        blockers.append("derived_runtime_models")

    if blockers:
        raise HTTPException(
            409,
            detail={
                "reason": "flight_gnc_fields_not_typed",
                "fields": sorted(set(blockers)),
                "message": (
                    "FlightGncPackage v1 cannot execute these authored "
                    "values. Compilation fails closed; no retired payload "
                    "or C++ default is substituted."
                ),
            },
        )


_PARAM_UNITS = {
    "navigation.ukf15_alpha": "1",
    "navigation.ukf15_beta": "1",
    "navigation.ukf15_kappa": "1",
    "navigation.ekf15_cov_floor_att_rad": "rad",
    "navigation.ekf15_cov_floor_gyro_bias_rad_s": "rad/s",
    "navigation.ekf15_cov_floor_accel_bias_m_s2": "m/s2",
    "navigation.ekf15_velocity_attitude_aoa_tol_rad": "rad",
    "navigation.ekf15_velocity_attitude_min_speed_m_s": "m/s",
    "navigation.ekf15_gravity_leveling_accel_tol_m_s2": "m/s2",
    "navigation.ekf15_gravity_leveling_sigma_m_s2": "m/s2",
    "navigation.ekf15_reacquire_att_sigma_rad": "rad",
    "navigation.ekf15_reacquire_gyro_bias_sigma_rad_s": "rad/s",
    "navigation.ekf15_reacquire_rejection_accum_threshold": "1",
    "navigation.ekf15_reacquire_rejection_decay": "1",
    "control.gains.kp": "1",
    "control.gains.ki": "1/s",
    "control.gains.kd": "s",
    "control.control_start_delay_s": "s",
    "control.gain_schedule_enabled": "bool",
    "control.per_axis_gains.kp_pitch": "1",
    "control.per_axis_gains.ki_pitch": "1/s",
    "control.per_axis_gains.kd_pitch": "s",
    "control.per_axis_gains.kp_yaw": "1",
    "control.per_axis_gains.ki_yaw": "1/s",
    "control.per_axis_gains.kd_yaw": "s",
    "control.per_axis_gains.kp_roll": "1",
    "control.per_axis_gains.ki_roll": "1/s",
    "control.per_axis_gains.kd_roll": "s",
    "control.attitude_loop.k_att_pitch": "1",
    "control.attitude_loop.k_att_yaw": "1",
    "control.attitude_loop.k_att_roll": "1",
    "control.attitude_loop.k_att_i_pitch": "1",
    "control.attitude_loop.k_att_i_yaw": "1",
    "control.attitude_loop.k_att_i_roll": "1",
    "control.attitude_loop.att_integrator_clamp_roll": "rad",
    "control.attitude_loop.att_integrator_clamp_pitch": "rad",
    "control.attitude_loop.att_integrator_clamp_yaw": "rad",
    "control.attitude_loop.att_integrator_leak_hz": "Hz",
    "control.attitude_loop.omega_cmd_max": "rad/s",
    "control.attitude_loop.kaw_att_back_calc_roll": "1/s",
    "control.attitude_loop.kaw_att_back_calc_pitch": "1/s",
    "control.attitude_loop.kaw_att_back_calc_yaw": "1/s",
    "control.rate_loop.omega_lpf_alpha": "1",
    "control.rate_loop.omega_lpf_cutoff_hz": "Hz",
    "control.rate_loop.moment_max_roll": "N*m",
    "control.rate_loop.moment_max_pitch": "N*m",
    "control.rate_loop.moment_max_yaw": "N*m",
    "control.rate_loop.integrator_clamp_roll": "N*m",
    "control.rate_loop.integrator_clamp_pitch": "N*m",
    "control.rate_loop.integrator_clamp_yaw": "N*m",
    "control.rate_loop.kaw_back_calc_roll": "1/s",
    "control.rate_loop.kaw_back_calc_pitch": "1/s",
    "control.rate_loop.kaw_back_calc_yaw": "1/s",
    "control.alpha_auth.alpha_trim_ff_gain": "1",
    "control.alpha_auth.alpha_ff_limit_rad": "rad",
    "control.alpha_auth.integral_authority_qbar_coeff": "1/Pa",
    "control.alpha_auth.moment_max_qbar_coeff": "N*m/Pa",
    "control.alt_hold.kp_per_qbar": "1/(m*Pa)",
    "control.alt_hold.ki": "1/s",
    "control.alt_hold.kd": "s",
    "control.alt_hold.err_norm_scale": "m",
    "control.alt_hold.integral_clamp": "rad",
    "control.alt_hold.p_term_clamp_rad": "rad",
    "control.alt_hold.d_term_clamp_rad": "rad",
    "control.alt_hold.k_rate_damp": "s",
    "control.alt_hold.rate_filter_beta": "1",
    "control.alt_hold.cmd_limit_rad": "rad",
    "control.alt_hold.direct_fin_output": "bool",
    "control.three_loop.k_a": "rad/(m/s2)",
    "control.three_loop.k_q": "1",
    "control.three_loop.k_d": "1",
    "control.three_loop.k_roll": "1",
    "control.three_loop.t_a": "s",
    "control.three_loop.k_i_a": "rad*s2/m",
    "control.three_loop.accel_int_clamp": "m/s",
    "control.three_loop.q_cmd_max": "rad/s",
    "control.three_loop.accel_authority_qbar_coeff": "(m/s2)/Pa",
    "control.three_loop.accel_authority_floor_mps2": "m/s2",
    "control.indi.omega_dot_cutoff_hz": "Hz",
    "control.indi.g_pinv_damping": "1",
    "control.indi.throw_on_singular_g": "bool",
    "control.indi.moment_max_roll": "N*m",
    "control.indi.moment_max_pitch": "N*m",
    "control.indi.moment_max_yaw": "N*m",
    "control.smc.k_roll": "rad/s2",
    "control.smc.k_pitch": "rad/s2",
    "control.smc.k_yaw": "rad/s2",
    "control.smc.phi_roll": "rad/s",
    "control.smc.phi_pitch": "rad/s",
    "control.smc.phi_yaw": "rad/s",
    "control.smc.eta": "1/s",
    "control.smc.moment_max_roll": "N*m",
    "control.smc.moment_max_pitch": "N*m",
    "control.smc.moment_max_yaw": "N*m",
    "control.lmpc.attitude_integral_gain": "1",
    "control.lmpc.attitude_integral_clamp_roll": "rad*s",
    "control.lmpc.attitude_integral_clamp_pitch": "rad*s",
    "control.lmpc.attitude_integral_clamp_yaw": "rad*s",
    "control.lmpc.attitude_integral_leak_hz": "Hz",
    "control.lmpc.qp_max_iters": "count",
    "control.lmpc.qp_eps_pri": "1",
    "control.lmpc.qp_eps_dual": "1",
    "control.lmpc.qp_rho": "1",
    "guidance.pn_gain": "1",
    "guidance.accel_cmd_max": "m/s2",
    "guidance.optimal_pn_n_prime": "1",
    "guidance.los_rate_filter_cutoff_hz": "Hz",
    "guidance.pitch_program_burnout_pitch_deg": "deg",
    "guidance.pitch_program_mode": "enum",
    "guidance.bang_bang_lambda": "1",
    "guidance.bang_bang_u_max_mps2": "m/s2",
    "guidance.bang_bang_epsilon": "m/s",
    "guidance.clos_kp": "m/s2/m",
    "guidance.clos_kd": "s-1",
    "guidance.igc_n": "1",
    "guidance.igc_angular_accel_max_rad_s2": "rad/s2",
    "guidance.impact_angle_n1": "1",
    "guidance.impact_angle_n2": "1",
    "guidance.impact_angle_gamma_deg": "deg",
    "guidance.smc_k": "m/s2",
    "guidance.smc_phi": "rad/s",
    "guidance.pure_pursuit_k": "rad/s",
    "guidance.lift_drag_ratio": "1",
    "guidance.cruise_altitude_m": "m",
    "guidance.sea_skim_altitude_m": "m",
    "guidance.k_alt_accel_mps2_per_m": "m/s2/m",
    "guidance.k_vz_accel_mps2_per_mps": "1/s",
    "guidance.k_gamma_accel": "1",
    "guidance.cruise_alpha_trim_deg": "deg",
    "guidance.cruise_k_alt": "rad/m",
    "guidance.cruise_k_vz": "s",
    "guidance.cruise_k_i": "rad/m/s",
    "guidance.glide_alpha_trim_deg": "deg",
    "guidance.glide_k_gamma": "1",
    "guidance.boost_alt_hold_altitude_m": "m",
    "guidance.boost_alt_hold_direct_fin_output": "bool",
    "guidance.boost_alt_hold_kp": "1",
    "guidance.boost_alt_hold_ki": "1/s",
    "guidance.boost_alt_hold_kd": "s",
    "guidance.boost_alt_hold_cmd_limit_rad": "rad",
    "guidance.boost_alt_hold_k_rate_damp": "s",
    "guidance.impact_angle_deg": "deg",
    "guidance.tau_bias_s": "s",
    "guidance.pn_biased_alpha_trim_deg": "deg",
    "guidance.pn_biased_k_att_rad_per_mps2": "rad/(m/s2)",
    "guidance.pn_biased_att_bias_limit_rad": "rad",
    "allocation.blender_q_low_pa": "Pa",
    "allocation.blender_q_high_pa": "Pa",
    "allocation.fin_q_dyn_floor_pa": "Pa",
    "allocation.fin_delta_trim_deg": "deg",
    "allocation.fin_delta_scale": "1",
    "allocation.tvc_l_arm_m": "m",
    "allocation.tvc_gimbal_max_deg": "deg",
    "allocation.tvc_thrust_floor_n": "N",
    "allocation.rcs_moment_per_thruster_nm": "N*m",
    "allocation.rcs_deadband_nm": "N*m",
    "actuators.fin_servo.delta_max_deg": "deg",
    "actuators.fin_servo.delta_min_deg": "deg",
    "actuators.fin_servo.rate_max_dps": "deg/s",
}

_PITCH_PROGRAM_MODE_ORDINAL = {
    "gravity-turn": 0.0,
    "programmed": 1.0,
    "tabulated": 2.0,
}

_RUNTIME_UNIT_PATTERNS = (
    (re.compile(r"^navigation\.ekf_[qr]_diag\."), "mixed"),
    (re.compile(r"^guidance\.pitch_program_schedule_s\."), "s"),
    (
        re.compile(
            r"^guidance\.pitch_program_(?:schedule|bearing_schedule)_deg\."
        ),
        "deg",
    ),
    (re.compile(r"^guidance\.pitch_schedule\.[^.]+\.time_s$"), "s"),
    (
        re.compile(
            r"^guidance\.pitch_schedule\.[^.]+\.(?:pitch_deg|bearing_deg)$"
        ),
        "deg",
    ),
    (re.compile(r"^control\.three_loop\.k_a$"), "rad/(m/s2)"),
    (re.compile(r"^control\.three_loop\.k_(?:q|d|roll)$"), "1"),
    (re.compile(r"^control\.three_loop\.moment_max\."), "N*m"),
    (re.compile(r"^control\.attitude_loop\..*att_integrator_clamp_"), "rad"),
    (re.compile(r"^control\.attitude_loop\..*att_integrator_leak_hz$"), "Hz"),
    (re.compile(r"^control\.attitude_loop\..*omega_cmd_max$"), "rad/s"),
    (re.compile(r"^control\.attitude_loop\."), "1"),
    (re.compile(r"^control\.rate_loop\..*omega_lpf_alpha$"), "1"),
    (re.compile(r"^control\.rate_loop\..*omega_lpf_cutoff_hz$"), "Hz"),
    (re.compile(r"^control\.rate_loop\."), "N*m"),
    (re.compile(r"^control\.alpha_auth\..*alpha_ff_limit_rad$"), "rad"),
    (re.compile(r"^control\.alpha_auth\..*moment_max_qbar_coeff$"), "N*m/Pa"),
    (
        re.compile(r"^control\.alpha_auth\..*integral_authority_qbar_coeff$"),
        "1/Pa",
    ),
    (re.compile(r"^control\.alpha_auth\."), "1"),
    (re.compile(r"^control\.alt_hold\..*direct_fin_output$"), "bool"),
    (
        re.compile(r"^control\.alt_hold\..*(?:cmd_limit_rad|p_term_clamp_rad)$"),
        "rad",
    ),
    (
        re.compile(r"^control\.alt_hold\..*(?:d_term_clamp_rad|integral_clamp)$"),
        "rad",
    ),
    (re.compile(r"^control\.alt_hold\..*ki$"), "1/s"),
    (re.compile(r"^control\.alt_hold\..*(?:kd|k_rate_damp)$"), "s"),
    (re.compile(r"^control\.alt_hold\..*err_norm_scale$"), "m"),
    (re.compile(r"^control\.alt_hold\..*rate_filter_beta$"), "1"),
    (re.compile(r"^control\.alt_hold\..*kp_per_qbar$"), "1/(m*Pa)"),
    (re.compile(r"^allocation\.fin_delta_trim_deg\."), "deg"),
    (re.compile(r"^allocation\.fin_delta_scale\."), "1"),
)

_ALLOCATION_RUNTIME_FIELDS = {
    "fins": ("fin_q_dyn_floor_pa",),
    "tvc": ("tvc_l_arm_m", "tvc_gimbal_max_deg", "tvc_thrust_floor_n"),
    "rcs": ("rcs_moment_per_thruster_nm", "rcs_deadband_nm"),
    "blended": (
        "blender_q_low_pa",
        "blender_q_high_pa",
        "fin_q_dyn_floor_pa",
        "tvc_l_arm_m",
        "tvc_gimbal_max_deg",
        "tvc_thrust_floor_n",
        "rcs_moment_per_thruster_nm",
        "rcs_deadband_nm",
    ),
}


_PID_CONTROL_PARAMETER_PATHS = {
    "pid_kp": "control.gains.kp",
    "pid_ki": "control.gains.ki",
    "pid_kd": "control.gains.kd",
    "kp_pitch": "control.per_axis_gains.kp_pitch",
    "ki_pitch": "control.per_axis_gains.ki_pitch",
    "kd_pitch": "control.per_axis_gains.kd_pitch",
    "kp_yaw": "control.per_axis_gains.kp_yaw",
    "ki_yaw": "control.per_axis_gains.ki_yaw",
    "kd_yaw": "control.per_axis_gains.kd_yaw",
    "kp_roll": "control.per_axis_gains.kp_roll",
    "ki_roll": "control.per_axis_gains.ki_roll",
    "kd_roll": "control.per_axis_gains.kd_roll",
    "k_att_pitch": "control.attitude_loop.k_att_pitch",
    "k_att_yaw": "control.attitude_loop.k_att_yaw",
    "k_att_roll": "control.attitude_loop.k_att_roll",
    "k_att_i_pitch": "control.attitude_loop.k_att_i_pitch",
    "k_att_i_yaw": "control.attitude_loop.k_att_i_yaw",
    "k_att_i_roll": "control.attitude_loop.k_att_i_roll",
    "att_integrator_clamp_roll": (
        "control.attitude_loop.att_integrator_clamp_roll"
    ),
    "att_integrator_clamp_pitch": (
        "control.attitude_loop.att_integrator_clamp_pitch"
    ),
    "att_integrator_clamp_yaw": (
        "control.attitude_loop.att_integrator_clamp_yaw"
    ),
    "att_integrator_leak_hz": "control.attitude_loop.att_integrator_leak_hz",
    "omega_cmd_max": "control.attitude_loop.omega_cmd_max",
    "kaw_att_back_calc_roll": "control.attitude_loop.kaw_att_back_calc_roll",
    "kaw_att_back_calc_pitch": (
        "control.attitude_loop.kaw_att_back_calc_pitch"
    ),
    "kaw_att_back_calc_yaw": "control.attitude_loop.kaw_att_back_calc_yaw",
    "omega_lpf_alpha": "control.rate_loop.omega_lpf_alpha",
    "omega_lpf_cutoff_hz": "control.rate_loop.omega_lpf_cutoff_hz",
    "moment_max_roll": "control.rate_loop.moment_max_roll",
    "moment_max_pitch": "control.rate_loop.moment_max_pitch",
    "moment_max_yaw": "control.rate_loop.moment_max_yaw",
    "integrator_clamp_roll": "control.rate_loop.integrator_clamp_roll",
    "integrator_clamp_pitch": "control.rate_loop.integrator_clamp_pitch",
    "integrator_clamp_yaw": "control.rate_loop.integrator_clamp_yaw",
    "kaw_back_calc_roll": "control.rate_loop.kaw_back_calc_roll",
    "kaw_back_calc_pitch": "control.rate_loop.kaw_back_calc_pitch",
    "kaw_back_calc_yaw": "control.rate_loop.kaw_back_calc_yaw",
    "alpha_trim_ff_gain": "control.alpha_auth.alpha_trim_ff_gain",
    "integral_authority_qbar_coeff": (
        "control.alpha_auth.integral_authority_qbar_coeff"
    ),
    "moment_max_qbar_coeff": "control.alpha_auth.moment_max_qbar_coeff",
    "alpha_ff_limit_rad": "control.alpha_auth.alpha_ff_limit_rad",
    "alt_hold_kp_per_qbar": "control.alt_hold.kp_per_qbar",
    "alt_hold_ki": "control.alt_hold.ki",
    "alt_hold_kd": "control.alt_hold.kd",
    "alt_hold_err_norm_scale": "control.alt_hold.err_norm_scale",
    "alt_hold_integral_clamp": "control.alt_hold.integral_clamp",
    "alt_hold_p_term_clamp_rad": "control.alt_hold.p_term_clamp_rad",
    "alt_hold_d_term_clamp_rad": "control.alt_hold.d_term_clamp_rad",
    "alt_hold_k_rate_damp": "control.alt_hold.k_rate_damp",
    "alt_hold_rate_filter_beta": "control.alt_hold.rate_filter_beta",
    "alt_hold_cmd_limit_rad": "control.alt_hold.cmd_limit_rad",
    "alt_hold_direct_fin_output": "control.alt_hold.direct_fin_output",
}

_THREE_LOOP_CONTROL_PARAMETER_PATHS = {
    "three_loop_k_a": "control.three_loop.k_a",
    "three_loop_k_q": "control.three_loop.k_q",
    "three_loop_k_d": "control.three_loop.k_d",
    "three_loop_k_roll": "control.three_loop.k_roll",
    "three_loop_t_a": "control.three_loop.t_a",
    "three_loop_k_i_a": "control.three_loop.k_i_a",
    "three_loop_accel_int_clamp": "control.three_loop.accel_int_clamp",
    "three_loop_q_cmd_max": "control.three_loop.q_cmd_max",
    "three_loop_accel_authority_qbar_coeff": (
        "control.three_loop.accel_authority_qbar_coeff"
    ),
    "three_loop_accel_authority_floor_mps2": (
        "control.three_loop.accel_authority_floor_mps2"
    ),
}

_INDI_CONTROL_PARAMETER_PATHS = {
    "indi_omega_dot_cutoff_hz": "control.indi.omega_dot_cutoff_hz",
    "indi_throw_on_singular_g": "control.indi.throw_on_singular_g",
    "indi_moment_max_roll": "control.indi.moment_max_roll",
    "indi_moment_max_pitch": "control.indi.moment_max_pitch",
    "indi_moment_max_yaw": "control.indi.moment_max_yaw",
    "indi_g_pinv_damping": "control.indi.g_pinv_damping",
}

_SMC_CONTROL_PARAMETER_PATHS = {
    "smc_k_roll": "control.smc.k_roll",
    "smc_k_pitch": "control.smc.k_pitch",
    "smc_k_yaw": "control.smc.k_yaw",
    "smc_phi_roll": "control.smc.phi_roll",
    "smc_phi_pitch": "control.smc.phi_pitch",
    "smc_phi_yaw": "control.smc.phi_yaw",
    "smc_eta": "control.smc.eta",
    "smc_moment_max_roll": "control.smc.moment_max_roll",
    "smc_moment_max_pitch": "control.smc.moment_max_pitch",
    "smc_moment_max_yaw": "control.smc.moment_max_yaw",
}

_LMPC_CONTROL_PARAMETER_PATHS = {
    "lmpc_attitude_integral_gain": "control.lmpc.attitude_integral_gain",
    "lmpc_attitude_integral_clamp_roll": (
        "control.lmpc.attitude_integral_clamp_roll"
    ),
    "lmpc_attitude_integral_clamp_pitch": (
        "control.lmpc.attitude_integral_clamp_pitch"
    ),
    "lmpc_attitude_integral_clamp_yaw": (
        "control.lmpc.attitude_integral_clamp_yaw"
    ),
    "lmpc_attitude_integral_leak_hz": (
        "control.lmpc.attitude_integral_leak_hz"
    ),
    "lmpc_qp_max_iters": "control.lmpc.qp_max_iters",
    "lmpc_qp_eps_pri": "control.lmpc.qp_eps_pri",
    "lmpc_qp_eps_dual": "control.lmpc.qp_eps_dual",
    "lmpc_qp_rho": "control.lmpc.qp_rho",
}

_CONTROL_PARAMETER_PATHS_BY_BACKEND = {
    "passthrough": {},
    "pid-cascade": _PID_CONTROL_PARAMETER_PATHS,
    "lqr": {},
    "three-loop": _THREE_LOOP_CONTROL_PARAMETER_PATHS,
    "dynamic-inversion": _INDI_CONTROL_PARAMETER_PATHS,
    "linear-mpc": _LMPC_CONTROL_PARAMETER_PATHS,
    "sliding-mode-control": _SMC_CONTROL_PARAMETER_PATHS,
    "h-infinity": {},
}

_CONTROL_SEQUENCE_PARAMETER_PATHS_BY_BACKEND = {
    "three-loop": {
        "three_loop_moment_max": "control.three_loop.moment_max",
    },
    "h-infinity": {
        "h_infinity_moment_max": "control.h_infinity.moment_max",
    },
}

# These affect generation of the packed schedule but are not scalar board
# inputs.  Their effect reaches firmware only through the sealed JGTB bytes.
_CONTROL_DESIGN_FIELDS_BY_BACKEND = {
    "lqr": frozenset({"lqr_q_diag", "lqr_r_diag"}),
}

_PID_TYPED_BLOCKS = (
    "per_axis_gains",
    "attitude_loop",
    "rate_loop",
    "alpha_auth",
    "alt_hold",
)

assert set(_CONTROL_PARAMETER_PATHS_BY_BACKEND) == FLIGHT_PACKAGE_CONTROL_IDS


def _unit_for_path(path: str) -> str:
    unit = _PARAM_UNITS.get(path)
    if unit is not None:
        return unit
    for pattern, pattern_unit in _RUNTIME_UNIT_PATTERNS:
        if pattern.search(path) is not None:
            return pattern_unit
    return _PARAM_UNITS[path]


def _numeric_runtime_value(path: str, value: Any) -> Optional[float]:
    if value is None:
        return None
    if isinstance(value, bool):
        return 1.0 if value else 0.0
    if path == "guidance.pitch_program_mode":
        try:
            return _PITCH_PROGRAM_MODE_ORDINAL[str(value)]
        except KeyError as exc:
            raise ValueError(path) from exc
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        result = float(value)
        if math.isfinite(result):
            return result
    raise ValueError(path)


def _add_runtime_value(
    values: Dict[str, tuple[float, str]],
    path: str,
    value: Any,
    *,
    unit: Optional[str] = None,
) -> None:
    numeric = _numeric_runtime_value(path, value)
    if numeric is None:
        return
    candidate = (numeric, unit or _unit_for_path(path))
    previous = values.get(path)
    if previous is not None and previous != candidate:
        raise ValueError(f"conflicting runtime authority: {path}")
    values[path] = candidate


def _add_runtime_sequence(
    values: Dict[str, tuple[float, str]],
    prefix: str,
    sequence: Optional[List[float]],
    *,
    unit: Optional[str] = None,
) -> None:
    if sequence is None:
        return
    for index, item in enumerate(sequence):
        _add_runtime_value(values, f"{prefix}.{index}", item, unit=unit)


def _add_runtime_model_fields(
    values: Dict[str, tuple[float, str]],
    prefix: str,
    model: Any,
) -> None:
    if model is None:
        return
    for name in model.model_fields:
        value = getattr(model, name)
        if isinstance(value, list):
            _add_runtime_sequence(values, f"{prefix}.{name}", value)
        else:
            _add_runtime_value(values, f"{prefix}.{name}", value)


def _validated_control_params(params: Optional[Dict[str, Any]]) -> ControlParams:
    """Parse the legacy flat holder without accepting arbitrary fields.

    ``ControlConfig.params`` predates the board package and remains a
    persist-wire compatibility holder.  It must never become a free-form
    firmware namespace: every authored key is first checked against the typed
    run schema and is then projected through the selected-backend allowlist.
    """

    raw = params or {}
    unknown = sorted(set(raw) - set(ControlParams.model_fields))
    if unknown:
        raise ValueError(f"control.params.{unknown[0]}")
    try:
        return ControlParams.model_validate(raw)
    except ValidationError as exc:
        first = exc.errors()[0]
        location = ".".join(str(part) for part in first["loc"])
        raise ValueError(f"control.params.{location}") from exc


def _add_selected_control_parameters(
    values: Dict[str, tuple[float, str]],
    cfg: GncConfig,
) -> None:
    assert cfg.control is not None
    backend = cfg.control.backend
    try:
        scalar_paths = _CONTROL_PARAMETER_PATHS_BY_BACKEND[backend]
    except KeyError as exc:
        raise ValueError(f"unsupported control backend: {backend!r}") from exc
    sequence_paths = _CONTROL_SEQUENCE_PARAMETER_PATHS_BY_BACKEND.get(
        backend, {}
    )
    design_only = _CONTROL_DESIGN_FIELDS_BY_BACKEND.get(backend, frozenset())
    parsed = _validated_control_params(cfg.control.params)
    authored = parsed.model_dump(exclude_none=True)
    allowed = (
        set(scalar_paths)
        | set(sequence_paths)
        | set(design_only)
        | {"control_start_delay_s"}
    )
    inactive = sorted(set(authored) - allowed)
    if inactive:
        raise ValueError(
            f"control.params.{inactive[0]} is inactive for {backend}"
        )

    for field_name, path in scalar_paths.items():
        _add_runtime_value(values, path, getattr(parsed, field_name))
    for field_name, prefix in sequence_paths.items():
        _add_runtime_sequence(
            values,
            prefix,
            getattr(parsed, field_name),
            unit="N*m",
        )

    # The launch guard is common to every controller and may exist in the
    # historical flat holder.  The typed top-level field below must agree if
    # both representations are present; _add_runtime_value enforces that.
    _add_runtime_value(
        values,
        "control.control_start_delay_s",
        parsed.control_start_delay_s,
    )

    if backend == "pid-cascade":
        _add_runtime_value(values, "control.gains.kp", cfg.control.gains.kp)
        _add_runtime_value(values, "control.gains.ki", cfg.control.gains.ki)
        _add_runtime_value(values, "control.gains.kd", cfg.control.gains.kd)
        for block_name in _PID_TYPED_BLOCKS:
            _add_runtime_model_fields(
                values,
                f"control.{block_name}",
                getattr(cfg.control, block_name),
            )
    else:
        for block_name in _PID_TYPED_BLOCKS:
            if getattr(cfg.control, block_name) is not None:
                raise ValueError(
                    f"control.{block_name} is inactive for {backend}"
                )

    if backend == "three-loop":
        _add_runtime_model_fields(
            values, "control.three_loop", cfg.control.three_loop
        )
    elif cfg.control.three_loop is not None:
        raise ValueError(f"control.three_loop is inactive for {backend}")

    _add_runtime_value(
        values,
        "control.control_start_delay_s",
        cfg.control.control_start_delay_s,
    )
    if (
        cfg.control.gain_schedule_enabled is True
        and backend not in _GAIN_SCHEDULE_FORMATS_BY_CONTROL
    ):
        raise ValueError(
            f"control.gain_schedule_enabled is unsupported for {backend}"
        )
    _add_runtime_value(
        values,
        "control.gain_schedule_enabled",
        cfg.control.gain_schedule_enabled,
    )


def _pick_mapping_value(mapping: Dict[str, Any], *keys: str) -> Any:
    for key in keys:
        if key in mapping:
            return mapping[key]
    return None


def _add_fin_servo_model(
    values: Dict[str, tuple[float, str]],
    fin_servo_model: Optional[Dict[str, Any]],
) -> None:
    if not fin_servo_model:
        return
    # The aerodynamic/simulation servo time constant is a plant-model input,
    # not board actuator authority.  Only physical command hard-stops and the
    # rate limiter cross the GNC→flight boundary.
    _add_runtime_value(
        values,
        "actuators.fin_servo.delta_max_deg",
        _pick_mapping_value(fin_servo_model, "deltaMaxDeg", "delta_max_deg"),
    )
    _add_runtime_value(
        values,
        "actuators.fin_servo.delta_min_deg",
        _pick_mapping_value(fin_servo_model, "deltaMinDeg", "delta_min_deg"),
    )
    _add_runtime_value(
        values,
        "actuators.fin_servo.rate_max_dps",
        _pick_mapping_value(fin_servo_model, "rateMaxDps", "rate_max_dps"),
    )


def _runtime_parameters(cfg: GncConfig) -> List[RuntimeParameter]:
    assert cfg.control is not None and cfg.guidance is not None and cfg.allocation is not None
    assert cfg.navigation is not None
    values: Dict[str, tuple[float, str]] = {}

    try:
        active_navigation_fields = _NAVIGATION_PARAMETER_FIELDS_BY_BACKEND[
            cfg.navigation.backend
        ]
    except KeyError as exc:
        raise ValueError(
            f"unsupported navigation backend: {cfg.navigation.backend!r}"
        ) from exc
    for name in sorted(_FLIGHT_NAVIGATION_PARAMETER_FIELDS):
        value = getattr(cfg.navigation, name, None)
        if value is None:
            continue
        if name not in active_navigation_fields:
            raise ValueError(
                f"navigation.{name} is inactive for {cfg.navigation.backend}"
            )
        if isinstance(value, list):
            expected = _NAVIGATION_DIAGONAL_LENGTHS[
                cfg.navigation.backend
            ].get(name)
            if expected is not None and len(value) != expected:
                raise ValueError(
                    f"navigation.{name} requires {expected} values for "
                    f"{cfg.navigation.backend}"
                )
            _add_runtime_sequence(values, f"navigation.{name}", value)
        else:
            _add_runtime_value(values, f"navigation.{name}", value)

    _add_selected_control_parameters(values, cfg)

    active_laws = {
        segment.law_id for segment in (cfg.guidance.program or [])
    }
    if active_laws & {"pn", "apn", "pn-biased"}:
        _add_runtime_value(values, "guidance.pn_gain", cfg.guidance.pn_gain)
    accel_consumers = {
        "pn", "apn", "optimal-pn", "pure-pursuit", "lead-collision",
        "clos", "igc", "sliding-mode-guidance", "impact-angle", "glide",
        "cruise", "boost-alt-hold", "pn-biased",
    }
    if active_laws & accel_consumers:
        _add_runtime_value(
            values, "guidance.accel_cmd_max", cfg.guidance.accel_cmd_max
        )
    elif cfg.guidance.accel_cmd_max is not None:
        raise ValueError(
            "guidance.accel_cmd_max has no active guidance consumer"
        )
    if active_laws & {"pn", "apn"}:
        _add_runtime_value(
            values,
            "guidance.los_rate_filter_cutoff_hz",
            cfg.guidance.los_rate_filter_cutoff_hz,
        )
    elif cfg.guidance.los_rate_filter_cutoff_hz is not None:
        raise ValueError(
            "guidance.los_rate_filter_cutoff_hz has no active guidance "
            "consumer"
        )
    for name in sorted(_FLIGHT_GUIDANCE_PARAMETER_FIELDS):
        value = getattr(cfg.guidance, name)
        if value is None:
            continue
        if not (active_laws & _GUIDANCE_PARAMETER_LAWS[name]):
            raise ValueError(
                f"guidance.{name} has no active guidance consumer"
            )
        if name == "pitch_schedule" and value is not None:
            for index, point in enumerate(value):
                _add_runtime_value(
                    values, f"guidance.pitch_schedule.{index}.time_s", point.time_s
                )
                _add_runtime_value(
                    values,
                    f"guidance.pitch_schedule.{index}.pitch_deg",
                    point.pitch_deg,
                )
                _add_runtime_value(
                    values,
                    f"guidance.pitch_schedule.{index}.bearing_deg",
                    point.bearing_deg,
                )
        elif isinstance(value, list):
            _add_runtime_sequence(values, f"guidance.{name}", value)
        else:
            _add_runtime_value(values, f"guidance.{name}", value)

    try:
        allocation_field_names = _ALLOCATION_RUNTIME_FIELDS[cfg.allocation.backend]
    except KeyError as exc:
        raise ValueError(
            f"unsupported allocation backend: {cfg.allocation.backend!r}"
        ) from exc
    allocation_fields: Dict[str, Optional[Any]] = {
        f"allocation.{field_name}": getattr(cfg.allocation, field_name)
        for field_name in allocation_field_names
    }
    for path, value in allocation_fields.items():
        _add_runtime_value(values, path, value)
    if cfg.allocation.backend in {"fins", "blended"}:
        _add_runtime_sequence(
            values,
            "allocation.fin_delta_trim_deg",
            cfg.allocation.fin_delta_trim_deg,
            unit="deg",
        )
        _add_runtime_sequence(
            values,
            "allocation.fin_delta_scale",
            cfg.allocation.fin_delta_scale,
            unit="1",
        )
    if (
        cfg.allocation.backend in {"fins", "blended"}
        and cfg.actuators is not None
    ):
        _add_fin_servo_model(values, cfg.actuators.fin_servo_model)
    return [
        RuntimeParameter(path=path, value=value, unit=unit)
        for path, (value, unit) in values.items()
    ]


def _seeker(cfg: GncConfig) -> Optional[SeekerRuntimeConfig]:
    if cfg.seeker is None or not cfg.seeker.enabled:
        return None
    if cfg.seeker.config is None:
        raise HTTPException(409, detail={"reason": "enabled_seeker_missing_config"})
    source = SeekerOverride.model_validate(cfg.seeker.config)
    return SeekerRuntimeConfig(
        kind=source.kind,
        activation_guard=source.activation_guard,
        activation_guard_value=source.activation_guard_value,
        fov_half_angle_rad=source.fov_half_angle_rad,
        boresight_az_rad=source.boresight_az_rad,
        boresight_el_rad=source.boresight_el_rad,
        min_range_m=source.min_range_m,
        max_range_m=source.max_range_m,
    )


_SCHEDULER_PARAMETER_IDS = {
    "nav_hz": "scheduler.nav_rate_hz",
    "guidance_hz": "scheduler.guidance_rate_hz",
    "control_hz": "scheduler.control_rate_hz",
    "telemetry_hz": "scheduler.telemetry_rate_hz",
    "health_hz": "scheduler.health_rate_hz",
}


def _scheduler_rates_from_parameter_store() -> SchedulerRates:
    """Read one coherent scheduler snapshot from its signed source of truth."""

    before = parameters.get_info().store_version
    rows = {row.id: row for row in parameters.list_parameters()}
    after = parameters.get_info().store_version
    if before != after:
        raise HTTPException(
            409,
            detail={"reason": "scheduler_parameters_changed_during_compile"},
        )

    values: Dict[str, float] = {}
    issues: List[str] = []
    for field, parameter_id in _SCHEDULER_PARAMETER_IDS.items():
        row = rows.get(parameter_id)
        if row is None:
            issues.append(f"{parameter_id}: missing")
            continue
        if row.kind != "int" or row.unit != "Hz":
            issues.append(f"{parameter_id}: expected signed int Hz")
            continue
        if isinstance(row.value, bool) or not isinstance(row.value, int):
            issues.append(f"{parameter_id}: expected integer value")
            continue
        if row.range is None or len(row.range) != 2:
            issues.append(f"{parameter_id}: missing MDB range")
            continue
        if row.value < row.range[0] or row.value > row.range[1]:
            issues.append(f"{parameter_id}: value outside MDB range")
            continue
        values[field] = float(row.value)

    if issues:
        raise HTTPException(
            409,
            detail={
                "reason": "scheduler_parameter_authority_incomplete",
                "issues": issues,
            },
        )

    # Allocation executes on the control cadence; there is intentionally no
    # second operator-authored rate that could drift from control.
    values["allocation_hz"] = values["control_hz"]
    return SchedulerRates.model_validate(values)


def _qualification_context_from_signed_gnc(
    snapshot: gnc.GncRecord,
) -> SignedGncQualificationContext:
    """Resolve immutable qualification facts from the signed GNC authority.

    ``flightPackageQualification`` is part of the bytes covered by
    ``snapshot.signed_hash`` because it lives in the signed draft.  Missing or
    malformed context blocks compilation; there is no generic envelope and no
    operator-entered fallback on the release screen.
    """

    raw = snapshot.draft.get("flightPackageQualification")
    if raw is None:
        raise HTTPException(
            409,
            detail={
                "reason": "signed_gnc_qualification_missing",
                "message": (
                    "The signed GNC record has no flight-package qualification "
                    "context; return to GNC qualification and sign a complete "
                    "record. Compile-time re-entry is forbidden."
                ),
            },
        )
    try:
        return SignedGncQualificationContext.model_validate(raw)
    except ValidationError as exc:
        raise HTTPException(
            409,
            detail={
                "reason": "signed_gnc_qualification_invalid",
                "issues": [
                    {
                        "loc": [str(part) for part in issue["loc"]],
                        "msg": issue["msg"],
                    }
                    for issue in exc.errors()
                ],
            },
        ) from exc


_GAIN_SCHEDULE_FORMATS_BY_CONTROL = {
    "lqr": frozenset({"jgtb"}),
    "three-loop": frozenset({"jtls", "jtlq"}),
}


def _gain_schedule_artifact_from_signed_gnc(
    snapshot: gnc.GncRecord,
    cfg: GncConfig,
) -> Optional[GainScheduleArtifact]:
    """Project the board artifact binding from signed GNC evidence only.

    The compile request intentionally has no artifact fields.  A scheduled
    controller is executable only when the GNC sign gate sealed an exact
    format/hash/length/design-cadence tuple; historical evidence spellings are
    rejected and must be re-signed instead of being silently migrated.
    """

    assert cfg.control is not None
    enabled = cfg.control.gain_schedule_enabled is True
    gate = snapshot.sign_margin_gate
    raw = gate.get("execution_artifact") if isinstance(gate, dict) else None

    if not enabled:
        if raw is not None:
            raise HTTPException(
                409,
                detail={
                    "reason": "signed_gnc_gain_schedule_mode_mismatch",
                    "message": (
                        "The signed GNC evidence binds a gain table while "
                        "gainScheduleEnabled is not true. Re-sign one coherent "
                        "controller mode; compile will not infer it."
                    ),
                },
            )
        if cfg.control.backend == "lqr":
            raise HTTPException(
                409,
                detail={
                    "reason": "signed_gnc_gain_schedule_not_enabled",
                    "message": (
                        "Board LQR requires gainScheduleEnabled=true and a "
                        "signed JGTB artifact binding."
                    ),
                },
            )
        return None

    allowed_formats = _GAIN_SCHEDULE_FORMATS_BY_CONTROL.get(cfg.control.backend)
    if allowed_formats is None:
        raise HTTPException(
            409,
            detail={
                "reason": "signed_gnc_gain_schedule_backend_unsupported",
                "control_backend": cfg.control.backend,
            },
        )
    if not isinstance(raw, dict):
        raise HTTPException(
            409,
            detail={
                "reason": "signed_gnc_gain_schedule_artifact_missing",
                "message": (
                    "The scheduled GNC record has no sealed packed-table "
                    "binding. Return to GNC verification and sign again."
                ),
            },
        )

    canonical = {
        "format": raw.get("format"),
        "sha256": raw.get("sha256"),
        "byte_length": raw.get("byte_length"),
        "design_dt_s": raw.get("design_dt_s"),
    }
    try:
        artifact = GainScheduleArtifact.model_validate(canonical)
    except ValidationError as exc:
        raise HTTPException(
            409,
            detail={
                "reason": "signed_gnc_gain_schedule_artifact_invalid",
                "issues": [
                    {
                        "loc": [str(part) for part in issue["loc"]],
                        "msg": issue["msg"],
                    }
                    for issue in exc.errors()
                ],
            },
        ) from exc
    if artifact.format not in allowed_formats:
        raise HTTPException(
            409,
            detail={
                "reason": "signed_gnc_gain_schedule_format_mismatch",
                "control_backend": cfg.control.backend,
                "format": artifact.format,
                "allowed_formats": sorted(allowed_formats),
            },
        )
    return artifact


def _verify_signed_gnc_integrity(snapshot: gnc.GncRecord) -> None:
    """Recompute the GNC seal before trusting any persisted release input."""

    if snapshot.signed_at is None or snapshot.signed_hash is None:
        raise HTTPException(409, detail={"reason": "gnc_design_unsigned"})
    expected = hashlib.sha256(
        gnc.canonical_gnc_signature_bytes(
            snapshot.draft,
            snapshot.sign_margin_gate,
        )
    ).hexdigest()
    if not hmac.compare_digest(expected, snapshot.signed_hash):
        raise HTTPException(
            409,
            detail={
                "reason": "signed_gnc_integrity_failed",
                "message": (
                    "The persisted GNC draft or its signed release evidence "
                    "changed after signing. Compilation is blocked."
                ),
            },
        )


@router.post("/gnc/compile", response_model=FlightGncPackageRecord, status_code=201)
def compile_flight_gnc(
    body: CompileFlightGncRequest,
    actor: str = Depends(require_role("engineer")),
) -> FlightGncPackageRecord:
    # The module dictionary is only a cache.  Compilation may be the first GNC
    # operation after process restart, so hydrate durable signed authority
    # before taking the cache lock and resolving the requested record.
    gnc._ensure_db()
    with gnc._GNC_LOCK:
        source = gnc._GNC_STORE.get(body.gnc_design_id)
        snapshot = source.model_copy(deep=True) if source is not None else None
    if snapshot is None:
        raise HTTPException(404, f"gnc design {body.gnc_design_id!r} not found")
    _verify_signed_gnc_integrity(snapshot)
    cfg = _project_gnc_config(snapshot.draft)
    qualification = _qualification_context_from_signed_gnc(snapshot)
    assert cfg.navigation is not None and cfg.control is not None
    assert cfg.allocation is not None and cfg.sensors is not None
    gain_schedule_artifact = _gain_schedule_artifact_from_signed_gnc(
        snapshot, cfg
    )
    _validate_compilable_gnc(cfg, qualification.derived_runtime_models)

    package = FlightGncPackage(
        package_id=uuid.uuid4().hex,
        created_at=_now(),
        compiler_version=_FLIGHT_GNC_COMPILER_VERSION,
        navigation_id=cfg.navigation.backend,
        control_id=cfg.control.backend,
        allocation_id=cfg.allocation.backend,
        gain_schedule_artifact=gain_schedule_artifact,
        guidance_program=_guidance_segments(cfg),
        runtime_parameters=_runtime_parameters(cfg),
        scheduler_rates=_scheduler_rates_from_parameter_store(),
        sensor_acceptance_matrix=[
            SensorAcceptance(phase=phase, sensor=sensor, accepted=accepted)
            for phase, sensors in cfg.sensors.per_phase.items()
            for sensor, accepted in sensors.items()
        ],
        seeker=_seeker(cfg),
        execution_topology=cfg.gnc_mode,
        derived_runtime_models=qualification.derived_runtime_models,
        qualified_envelope=qualification.qualified_envelope,
        gnc_design_hash=snapshot.signed_hash,
    )
    record = FlightGncPackageRecord(
        package=package,
        payload_sha256=sha256_hex(package),
        compiled_by=actor,
    )
    _put("flight_gnc", package.package_id, record)
    audit.append_internal(
        actor=actor,
        stageId="gnc",
        pageNumber="3.8",
        action="approve",
        summary=f"compiled FlightGncPackage {package.package_id}",
        artifactHash=record.payload_sha256,
        notes=f"gnc_design_hash={snapshot.signed_hash}",
    )
    return record


@router.get("/gnc/{package_id}", response_model=FlightGncPackageRecord)
def read_flight_gnc(package_id: str) -> FlightGncPackageRecord:
    return get_flight_gnc_record(package_id)


@router.get("/gnc", response_model=List[FlightGncPackageRecord])
def list_flight_gnc() -> List[FlightGncPackageRecord]:
    return [
        FlightGncPackageRecord.model_validate(row)
        for row in _list("flight_gnc", FlightGncPackageRecord)
    ]


@router.post("/gnc/{package_id}/sign", response_model=FlightGncPackageRecord)
def sign_flight_gnc(
    package_id: str,
    actor: str = Depends(require_role("approver")),
) -> FlightGncPackageRecord:
    record = get_flight_gnc_record(package_id)
    if record.status != "compiled":
        raise HTTPException(409, f"package status is {record.status}")
    try:
        signature, public_key = sign_hash(
            record.payload_sha256, env_name="JIHAD_GNC_RELEASE_SIGNING_KEY"
        )
    except PackageSigningKeyError as exc:
        raise HTTPException(503, str(exc)) from exc
    record.status = "signed"
    record.signed_at = _now()
    record.signed_by = actor
    record.signer_role = "gnc_release_authority"
    record.signature_b64 = signature
    record.public_key_b64 = public_key
    expected_version = record.version
    record.version += 1
    _put("flight_gnc", package_id, record, expected_version=expected_version)
    return record


@router.post("/execution/compile", response_model=FlightExecutionPackageRecord, status_code=201)
def compile_flight_execution(
    actor: str = Depends(require_role("engineer")),  # noqa: ARG001
) -> FlightExecutionPackageRecord:
    reject_flight_execution_v2("compile")


@router.get(
    "/execution/authoring-status",
    response_model=FlightExecutionAuthoringStatus,
)
def read_flight_execution_authoring_status() -> FlightExecutionAuthoringStatus:
    """Expose the containment tombstone before the dynamic id route."""

    return FlightExecutionAuthoringStatus()


@router.get("/execution/{package_id}", response_model=FlightExecutionPackageRecord)
def read_flight_execution(package_id: str) -> FlightExecutionPackageRecord:
    return get_flight_execution_record(package_id)


@router.get("/execution", response_model=List[FlightExecutionPackageRecord])
def list_flight_execution() -> List[FlightExecutionPackageRecord]:
    return [
        FlightExecutionPackageRecord.model_validate(row)
        for row in _list("flight_execution", FlightExecutionPackageRecord)
    ]


@router.post("/execution/{package_id}/sign", response_model=FlightExecutionPackageRecord)
def sign_flight_execution(
    package_id: str,
    actor: str = Depends(require_role("approver")),  # noqa: ARG001
) -> FlightExecutionPackageRecord:
    get_flight_execution_record(package_id)
    reject_flight_execution_v2("sign")


def verify_flight_gnc_record(record: FlightGncPackageRecord) -> bool:
    try:
        return (
            record.status == "signed"
            and record.payload_sha256 == sha256_hex(record.package)
            and record.signature_b64 is not None
            and record.public_key_b64 is not None
            and public_key_matches_trust(
                record.public_key_b64,
                trusted_env_name="JIHAD_GNC_RELEASE_TRUSTED_PUBLIC_KEY",
                signing_env_name="JIHAD_GNC_RELEASE_SIGNING_KEY",
            )
            and verify_hash(
                record.payload_sha256,
                signature_b64=record.signature_b64,
                public_key_b64=record.public_key_b64,
            )
        )
    except PackageSigningKeyError:
        return False


def verify_flight_execution_record(record: FlightExecutionPackageRecord) -> bool:
    try:
        return (
            record.status == "signed"
            and record.payload_sha256 == sha256_hex(record.package)
            and record.signature_b64 is not None
            and record.public_key_b64 is not None
            and public_key_matches_trust(
                record.public_key_b64,
                trusted_env_name="JIHAD_EXECUTION_RELEASE_TRUSTED_PUBLIC_KEY",
                signing_env_name="JIHAD_EXECUTION_RELEASE_SIGNING_KEY",
            )
            and verify_hash(
                record.payload_sha256,
                signature_b64=record.signature_b64,
                public_key_b64=record.public_key_b64,
            )
        )
    except PackageSigningKeyError:
        return False


def create_flight_release_candidate(
    *,
    build_id: str,
    firmware_artifact_hash: str,
    flight_gnc_record: FlightGncPackageRecord,
    board_event_binding_record: BaseModel,
    compatible_boards: List[str],
    actor: str,
    valid_until: Optional[datetime] = None,
    hardware_configuration_hash: Optional[str] = None,
) -> FlightReleaseRecord:
    """Create a draft FlightReleaseManifest pinned to signed GNC + JBEB.

    This helper is the replacement release boundary. It does not accept or
    infer FlightExecutionPackage v2, mission, vehicle, scenario, or target
    authority.
    """
    from .board_event_bindings import (
        BoardEventBindingPackageRecord,
        verify_board_event_binding_record,
    )

    board_event = BoardEventBindingPackageRecord.model_validate(
        board_event_binding_record
    )
    if not verify_flight_gnc_record(flight_gnc_record):
        raise ValueError("flight_gnc_record must be signed and trusted")
    if not verify_board_event_binding_record(board_event):
        raise ValueError("board_event_binding_record must be signed")
    if board_event.package.flight_gnc_package_id != flight_gnc_record.package.package_id:
        raise ValueError("BoardEventBindingPackage references a different GNC package id")
    if board_event.package.flight_gnc_package_hash != flight_gnc_record.payload_sha256:
        raise ValueError("BoardEventBindingPackage references a different GNC hash")
    if board_event.package.firmware_sha256 != firmware_artifact_hash:
        raise ValueError("BoardEventBindingPackage references a different firmware hash")
    if hardware_configuration_hash is not None and (
        board_event.package.hardware_configuration_hash != hardware_configuration_hash
    ):
        raise ValueError("BoardEventBindingPackage references a different hardware hash")
    if not compatible_boards:
        raise ValueError("compatible_boards must not be empty")
    if board_event.package.board_component_id not in compatible_boards and not any(
        board_event.package.board_component_id.endswith(f"/{board}")
        for board in compatible_boards
    ):
        raise ValueError("BoardEventBindingPackage board is not in compatible_boards")

    created_at = _now()
    manifest = FlightReleaseManifest(
        release_id=f"release-{flight_gnc_record.package.package_id}-{board_event.package.package_id}",
        created_at=created_at,
        valid_until=valid_until or created_at,
        firmware_artifact_hash=firmware_artifact_hash,
        flight_gnc_package_hash=flight_gnc_record.payload_sha256,
        board_event_binding_package_hash=board_event.payload_sha256,
        compatible_boards=compatible_boards,
        hardware_configuration_hash=(
            hardware_configuration_hash
            or board_event.package.hardware_configuration_hash
        ),
    )
    record = FlightReleaseRecord(
        manifest=manifest,
        payload_sha256=sha256_hex(manifest),
        build_id=build_id,
        flight_gnc_package_id=flight_gnc_record.package.package_id,
        board_event_binding_package_id=board_event.package.package_id,
        created_by=actor,
    )
    _put("flight_release", manifest.release_id, record)
    return record


@router.post("/releases", response_model=FlightReleaseRecord, status_code=201)
async def create_flight_release(
    actor: str = Depends(require_role("engineer")),  # noqa: ARG001
) -> FlightReleaseRecord:
    reject_flight_execution_v2("release_create")


@router.get("/releases/{release_id}", response_model=FlightReleaseRecord)
def read_flight_release(release_id: str) -> FlightReleaseRecord:
    return get_flight_release_record(release_id)


@router.get("/releases", response_model=List[FlightReleaseRecord])
def list_flight_releases() -> List[FlightReleaseRecord]:
    return [
        FlightReleaseRecord.model_validate(row)
        for row in _list("flight_release", FlightReleaseRecord)
    ]


@router.post("/releases/{release_id}/approve", response_model=FlightReleaseRecord)
def approve_flight_release(
    release_id: str,
    actor: str = Depends(require_role("approver")),  # noqa: ARG001
) -> FlightReleaseRecord:
    del release_id
    reject_flight_execution_v2("release_approve")


@router.post("/releases/{release_id}/sign", response_model=FlightReleaseRecord)
def sign_flight_release(
    release_id: str,
    actor: str = Depends(require_role("flight_director")),  # noqa: ARG001
) -> FlightReleaseRecord:
    del release_id
    reject_flight_execution_v2("release_sign")


@router.post("/gnc/{package_id}/revoke", response_model=FlightGncPackageRecord)
def revoke_flight_gnc(
    package_id: str,
    body: RevokeRequest,
    actor: str = Depends(require_role("approver")),
) -> FlightGncPackageRecord:
    record = get_flight_gnc_record(package_id)
    if record.status != "signed":
        raise HTTPException(409, detail={"reason": "package_not_signed"})
    expected_version = record.version
    record.status = "revoked"
    record.revoked_at = _now()
    record.revoked_by = actor
    record.revocation_reason = body.reason
    record.version += 1
    _put("flight_gnc", package_id, record, expected_version=expected_version)
    return record


@router.post(
    "/execution/{package_id}/revoke", response_model=FlightExecutionPackageRecord
)
def revoke_flight_execution(
    package_id: str,
    body: RevokeRequest,
    actor: str = Depends(require_role("approver")),
) -> FlightExecutionPackageRecord:
    record = get_flight_execution_record(package_id)
    if record.status != "signed":
        raise HTTPException(409, detail={"reason": "package_not_signed"})
    expected_version = record.version
    record.status = "revoked"
    record.revoked_at = _now()
    record.revoked_by = actor
    record.revocation_reason = body.reason
    record.version += 1
    _put("flight_execution", package_id, record, expected_version=expected_version)
    return record


@router.post("/releases/{release_id}/revoke", response_model=FlightReleaseRecord)
def revoke_flight_release(
    release_id: str,
    body: RevokeRequest,
    actor: str = Depends(require_role("flight_director")),
) -> FlightReleaseRecord:
    record = get_flight_release_record(release_id)
    if record.status != "signed":
        raise HTTPException(409, detail={"reason": "release_not_signed"})
    expected_version = record.version
    record.status = "revoked"
    record.revoked_at = _now()
    record.revoked_by = actor
    record.revocation_reason = body.reason
    record.version += 1
    _put("flight_release", release_id, record, expected_version=expected_version)
    return record


def package_canonical_bytes(record: BaseModel) -> bytes:
    """Return the signed board-wire form of an active release package."""

    if isinstance(record, FlightGncPackageRecord):
        return serialize_signed_package(
            kind="flight_gnc",
            payload=record.package,
            payload_sha256=record.payload_sha256,
            signature_b64=record.signature_b64,
            public_key_b64=record.public_key_b64,
        )
    from .board_event_bindings import BoardEventBindingPackageRecord

    if isinstance(record, BoardEventBindingPackageRecord):
        return serialize_signed_package(
            kind="board_event_binding",
            payload=record.package,
            payload_sha256=record.payload_sha256,
            signature_b64=record.signature_b64,
            public_key_b64=record.public_key_b64,
        )
    if isinstance(record, FlightExecutionPackageRecord):
        reject_flight_execution_v2_wire(operation="serialize_jexe")
    raise TypeError("only signed FlightGnc/BoardEventBinding records are board-wire payloads")


def _reset_for_tests() -> None:
    global _DB_READY
    _DB_READY = False
    if _DB_PATH.exists():
        with _db() as conn:
            conn.execute("DROP TABLE IF EXISTS flight_packages")
    _ensure_db()
