"""Read-only archive for historical GCS OperationalMission records.

Phase 0B has no active board-event authority.  The former create/sign/stage/
commit workflow depended on contained ``FlightExecutionPackage v2`` records,
so every forward endpoint is now a body-free tombstone.  Durable history,
signature-integrity inspection, and revocation remain available.

@req J-MISSION-AUTHORITY-SEPARATION
@req SR-OP-MISSION-001 SR-OP-MISSION-COMMIT-001 SR-NO-POSTLAUNCH-WRITE-001
"""
from __future__ import annotations

import os
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field, field_validator

from ._flight_execution_containment import reject_flight_execution_v2
from ._package_crypto import (
    PackageSigningKeyError,
    public_key_matches_trust,
    sha256_hex,
    verify_hash,
)
from ._record_durability import RecordCorruptError
from .auth import require_role


router = APIRouter(
    prefix="/api/gcs/operational-missions", tags=["gcs-operational-missions"]
)
_SHA = r"^[0-9a-f]{64}$"
_ID = r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$"


def _now() -> datetime:
    return datetime.now(timezone.utc)


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class GeoPoint(StrictModel):
    lat_deg: float = Field(..., ge=-90.0, le=90.0, allow_inf_nan=False)
    lon_deg: float = Field(..., ge=-180.0, le=180.0, allow_inf_nan=False)
    alt_m: float = Field(..., ge=-1000.0, le=2_000_000.0, allow_inf_nan=False)


class LaunchAttitude(StrictModel):
    pitch_deg: float = Field(..., ge=-90.0, le=90.0, allow_inf_nan=False)
    roll_deg: float = Field(..., ge=-180.0, le=180.0, allow_inf_nan=False)
    heading_deg: float = Field(..., ge=0.0, lt=360.0, allow_inf_nan=False)


class OperationalFactSource(StrictModel):
    source_id: str = Field(..., pattern=_ID)
    observed_at: datetime
    authority: Literal["range_control", "flight_director", "navigation_survey"]

    @field_validator("observed_at")
    @classmethod
    def _observed_is_aware(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("observed_at must include a timezone offset")
        return value


class EventInstance(StrictModel):
    capability_id: str = Field(..., pattern=_ID)
    offset_s: float = Field(..., ge=0.0, le=100_000.0, allow_inf_nan=False)
    parameters: Dict[str, float] = Field(default_factory=dict)

    @field_validator("parameters")
    @classmethod
    def _finite_parameters(cls, value: Dict[str, float]) -> Dict[str, float]:
        if value:
            raise ValueError(
                "operational event parameters are closed until ExecutionPackage "
                "declares a typed parameter envelope"
            )
        return value


class PrelaunchConstraints(StrictModel):
    minimum_gps_satellites: int = Field(..., ge=4, le=64)
    maximum_wind_m_s: float = Field(..., ge=0.0, le=100.0, allow_inf_nan=False)
    geofence_radius_m: float = Field(
        ..., gt=0.0, le=20_000_000.0, allow_inf_nan=False
    )
    require_range_clear: bool = True


class OperationalMissionPackage(StrictModel):
    operational_mission_id: str = Field(..., pattern=_ID)
    revision: int = Field(..., ge=1)
    schema_version: Literal["m13.operational-mission-package.v1"] = (
        "m13.operational-mission-package.v1"
    )
    issued_at: datetime
    expires_at: datetime
    launch_window_start: datetime
    launch_window_end: datetime
    mission_sequence_number: int = Field(..., ge=1)
    nonce: str
    board_uid: str
    board_profile: str
    flight_release_id: str
    flight_release_hash: str = Field(..., pattern=_SHA)
    firmware_release_hash: str = Field(..., pattern=_SHA)
    flight_gnc_package_hash: str = Field(..., pattern=_SHA)
    flight_execution_package_hash: str = Field(..., pattern=_SHA)
    launch_mode: Literal["ground", "air", "sea"]
    launch_site: GeoPoint
    launch_attitude: LaunchAttitude
    target: GeoPoint
    waypoints: List[GeoPoint]
    event_profile_id: str
    events: List[EventInstance]
    prelaunch_constraints: PrelaunchConstraints
    provenance: List[OperationalFactSource]


class OperationalApproval(StrictModel):
    actor: str
    approved_at: datetime
    payload_sha256: str = Field(..., pattern=_SHA)


OperationalMissionStatus = Literal[
    "draft", "validated", "approved", "signed", "staged", "board_verified",
    "committed", "launched", "completed", "aborted", "revoked",
]


class FlightReceipt(StrictModel):
    """Archived board receipt shape; no live transport produces new rows."""

    board_uid: str
    operational_mission_id: str
    revision: int = Field(..., ge=1)
    mission_sequence_number: int = Field(..., ge=1)
    payload_sha256: str = Field(..., pattern=_SHA)
    release_hash: str = Field(..., pattern=_SHA)
    flight_gnc_package_hash: str = Field(..., pattern=_SHA)
    flight_execution_package_hash: str = Field(..., pattern=_SHA)
    status: Literal["staged", "verified", "committed", "aborted", "launched"]
    monotonic_counter: int = Field(..., ge=0)
    measured_at: datetime
    reason: Optional[str] = None


class OperationalMissionRecord(StrictModel):
    package: OperationalMissionPackage
    payload_sha256: str = Field(..., pattern=_SHA)
    wire_sha256: Optional[str] = Field(None, pattern=_SHA)
    status: OperationalMissionStatus = "draft"
    version: int = Field(1, ge=1)
    created_by: str
    updated_at: datetime
    validated_at: Optional[datetime] = None
    validated_by: Optional[str] = None
    approvals: List[OperationalApproval] = Field(default_factory=list)
    signed_at: Optional[datetime] = None
    signed_by: Optional[str] = None
    signer_role: Optional[Literal["operations_authority"]] = None
    signature_b64: Optional[str] = None
    public_key_b64: Optional[str] = None
    receipt: Optional[FlightReceipt] = None
    supersedes_id: Optional[str] = None
    terminal_reason: Optional[str] = None


class RevokeOperationalMissionRequest(StrictModel):
    expected_version: int = Field(..., ge=1)
    reason: str = Field(..., min_length=4, max_length=500)


class OperationalMissionRecordCorruptError(RecordCorruptError):
    """Durable operations evidence failed replay validation."""


_DB_PATH = Path(
    os.environ.get(
        "JIHAD_OPERATIONAL_MISSIONS_DB_PATH",
        str(Path(__file__).resolve().parent / "operational_missions.db"),
    )
).expanduser()
_LOCK = threading.RLock()


def _db() -> sqlite3.Connection:
    _DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(_DB_PATH), timeout=5.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=FULL")
    conn.execute("PRAGMA busy_timeout=3000")
    conn.execute(
        "CREATE TABLE IF NOT EXISTS operational_missions ("
        "id TEXT PRIMARY KEY, version INTEGER NOT NULL, data TEXT NOT NULL, "
        "updated_at TEXT NOT NULL)"
    )
    return conn


def _save(record: OperationalMissionRecord, *, expected_version: int) -> None:
    if record.version != expected_version + 1:
        raise RuntimeError("record version must advance exactly once")
    with _LOCK, _db() as conn:
        cursor = conn.execute(
            "UPDATE operational_missions SET version=?,data=?,updated_at=? "
            "WHERE id=? AND version=?",
            (
                record.version,
                record.model_dump_json(),
                record.updated_at.isoformat(),
                record.package.operational_mission_id,
                expected_version,
            ),
        )
        if cursor.rowcount != 1:
            raise HTTPException(
                409, detail={"reason": "operational_mission_version_conflict"}
            )


def get_operational_mission(mission_id: str) -> OperationalMissionRecord:
    with _LOCK, _db() as conn:
        row = conn.execute(
            "SELECT data FROM operational_missions WHERE id=?", (mission_id,)
        ).fetchone()
    if row is None:
        raise HTTPException(404, f"unknown operational mission {mission_id!r}")
    try:
        return OperationalMissionRecord.model_validate_json(row["data"])
    except Exception as exc:
        raise OperationalMissionRecordCorruptError(
            f"operational mission {mission_id!r} failed validation: {exc}"
        ) from exc


@router.post("", response_model=OperationalMissionRecord, status_code=201)
def create_operational_mission(
    actor: str = Depends(require_role("flight_director")),  # noqa: ARG001
) -> OperationalMissionRecord:
    reject_flight_execution_v2("operational_mission_create")


@router.get("", response_model=List[OperationalMissionRecord])
def list_operational_missions() -> List[OperationalMissionRecord]:
    with _LOCK, _db() as conn:
        rows = conn.execute(
            "SELECT data FROM operational_missions ORDER BY updated_at DESC"
        ).fetchall()
    try:
        return [OperationalMissionRecord.model_validate_json(row["data"]) for row in rows]
    except Exception as exc:
        raise OperationalMissionRecordCorruptError(
            f"operational mission list failed validation: {exc}"
        ) from exc


@router.post(
    "/from/{source_mission_id}/revisions",
    response_model=OperationalMissionRecord,
    status_code=201,
)
def create_operational_mission_revision(
    source_mission_id: str,
    actor: str = Depends(require_role("flight_director")),  # noqa: ARG001
) -> OperationalMissionRecord:
    del source_mission_id
    reject_flight_execution_v2("operational_mission_revision")


@router.get("/{mission_id}", response_model=OperationalMissionRecord)
def read_operational_mission(mission_id: str) -> OperationalMissionRecord:
    return get_operational_mission(mission_id)


@router.put("/{mission_id}", response_model=OperationalMissionRecord)
def update_operational_mission(
    mission_id: str,
    actor: str = Depends(require_role("flight_director")),  # noqa: ARG001
) -> OperationalMissionRecord:
    del mission_id
    reject_flight_execution_v2("operational_mission_update")


@router.post("/{mission_id}/validate", response_model=OperationalMissionRecord)
def validate_operational_mission(
    mission_id: str,
    actor: str = Depends(require_role("engineer", "flight_director")),  # noqa: ARG001
) -> OperationalMissionRecord:
    del mission_id
    reject_flight_execution_v2("operational_mission_validate")


@router.post("/{mission_id}/approve", response_model=OperationalMissionRecord)
def approve_operational_mission(
    mission_id: str,
    actor: str = Depends(require_role("approver")),  # noqa: ARG001
) -> OperationalMissionRecord:
    del mission_id
    reject_flight_execution_v2("operational_mission_approve")


@router.post("/{mission_id}/sign", response_model=OperationalMissionRecord)
def sign_operational_mission(
    mission_id: str,
    actor: str = Depends(require_role("flight_director")),  # noqa: ARG001
) -> OperationalMissionRecord:
    del mission_id
    reject_flight_execution_v2("operational_mission_sign")


def verify_operational_mission_record(record: OperationalMissionRecord) -> bool:
    try:
        return (
            record.status in (
                "signed", "staged", "board_verified", "committed", "launched",
                "completed",
            )
            and record.payload_sha256 == sha256_hex(record.package)
            and record.signature_b64 is not None
            and record.public_key_b64 is not None
            and public_key_matches_trust(
                record.public_key_b64,
                trusted_env_name="JIHAD_OPERATIONS_TRUSTED_PUBLIC_KEY",
                signing_env_name="JIHAD_OPERATIONS_SIGNING_KEY",
            )
            and verify_hash(
                record.payload_sha256,
                signature_b64=record.signature_b64,
                public_key_b64=record.public_key_b64,
            )
        )
    except PackageSigningKeyError:
        return False


@router.post("/{mission_id}/stage", response_model=OperationalMissionRecord)
def stage_operational_mission(
    mission_id: str,
    actor: str = Depends(require_role("flight_director")),  # noqa: ARG001
) -> OperationalMissionRecord:
    del mission_id
    reject_flight_execution_v2("operational_mission_stage")


@router.post("/{mission_id}/verify", response_model=OperationalMissionRecord)
def verify_staged_operational_mission(
    mission_id: str,
    actor: str = Depends(require_role("engineer", "flight_director")),  # noqa: ARG001
) -> OperationalMissionRecord:
    del mission_id
    reject_flight_execution_v2("operational_mission_verify")


@router.post("/{mission_id}/commit", response_model=OperationalMissionRecord)
def commit_operational_mission(
    mission_id: str,
    actor: str = Depends(require_role("flight_director")),  # noqa: ARG001
) -> OperationalMissionRecord:
    del mission_id
    reject_flight_execution_v2("operational_mission_commit")


@router.post("/{mission_id}/abort", response_model=OperationalMissionRecord)
def abort_operational_mission(
    mission_id: str,
    actor: str = Depends(require_role("flight_director")),  # noqa: ARG001
) -> OperationalMissionRecord:
    del mission_id
    reject_flight_execution_v2("operational_mission_abort")


@router.post("/{mission_id}/revoke", response_model=OperationalMissionRecord)
def revoke_operational_mission(
    mission_id: str,
    body: RevokeOperationalMissionRequest,
    actor: str = Depends(require_role("flight_director")),
) -> OperationalMissionRecord:
    record = get_operational_mission(mission_id)
    if record.status in ("committed", "launched", "completed"):
        raise HTTPException(409, detail={"reason": "committed_mission_requires_prelaunch_abort"})
    if record.status in ("aborted", "revoked"):
        raise HTTPException(409, detail={"reason": "operational_mission_already_terminal"})
    if record.version != body.expected_version:
        raise HTTPException(
            409, detail={"reason": "operational_mission_version_conflict"}
        )
    expected = record.version
    record.version += 1
    record.updated_at = _now()
    record.status = "revoked"
    record.terminal_reason = body.reason
    _save(record, expected_version=expected)
    return record


def _reset_for_tests() -> None:
    if _DB_PATH.exists():
        with _db() as conn:
            conn.execute("DROP TABLE IF EXISTS operational_missions")
    with _db():
        pass
