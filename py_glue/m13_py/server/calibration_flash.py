"""Calibration flash endpoint — CAL K3 writer + K4 Ed25519 signing.

@req SR-CAL-001 SR-DEP-001

Builds the exact ``CalibrationRecord`` POD consumed by
``embedded/runtime/calibration_loader.cpp`` and flashes it to the CAL
partition through ``FirmwareUploader.upload_calibration_record``. CAL is
kept outside the build-key signed payload set by design (Axiom 3b): the
record is writable after firmware flash and gets its own audit row.
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import math
import os
import struct
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Literal, Optional, Sequence

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

try:  # pragma: no cover - cryptography is present in project requirements
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import (
        Ed25519PrivateKey,
        Ed25519PublicKey,
    )
except ImportError:  # pragma: no cover
    Ed25519PrivateKey = None  # type: ignore[assignment]
    Ed25519PublicKey = None  # type: ignore[assignment]
    serialization = None  # type: ignore[assignment]

from . import audit
from . import bridge_board_probe  # J-CWE Phase 6 — bridge board-mismatch refusal seam.
from ._audience import audience
from .auth import require_role  # J-AUH Phase 1 — calibration write-path auth.
from .firmware_upload import (
    FirmwareUploader,
    ToolNotFoundError,
    _CAL_FLASH_ADDR,
)
from .flight_state import REGISTRY


router = APIRouter(prefix="/api/calibration", tags=["calibration"])

# ---------------------------------------------------------------------------
# J-AUH Phase 1 (2026-06-21) — calibration role floors (flat set, no
# inheritance — each lists the floor + every higher role).
#
#   * /start  → engineer  (opens a session; benign).
#   * /finish → operator  (signs + finalises the CAL payload).
#   * /flash  → flight_director (writes to silicon flash; highest risk —
#               HARDWARE_STAGE6_AUDIT §39: "anyone on LAN can flash CAL").
# ---------------------------------------------------------------------------
_CAL_START_ROLES = ("engineer", "operator", "flight_director")
_CAL_FINISH_ROLES = ("operator", "flight_director")
_CAL_FLASH_ROLES = ("flight_director",)

CAL_MAGIC = 0x4C414350
CAL_SCHEMA_VERSION = 1
CAL_SIGNATURE_BYTES = 64
CAL_PUBLIC_KEY_BYTES = 32
_CAL_RECORD_FMT = "<IIII" + ("f" * 12) + ("f" * 12) + "ffQ64s"
CAL_RECORD_BYTES = struct.calcsize(_CAL_RECORD_FMT)
CAL_PAYLOAD_BYTES = CAL_RECORD_BYTES - CAL_SIGNATURE_BYTES
_REPO_ROOT = Path(__file__).resolve().parents[3]
_DEFAULT_CAL_PUBLIC_KEY_FILE = (
    _REPO_ROOT / "docs" / "system" / "keys" / "calibration_public_ed25519.hex"
)
_CAL_SIGNING_KEY_ENV = "JIHAD_CALIBRATION_SIGNING_KEY"
_CAL_SIGNING_KEY_FILE_ENV = "JIHAD_CALIBRATION_SIGNING_KEY_FILE"
_CAL_PUBLIC_KEY_FILE_ENV = "JIHAD_CALIBRATION_PUBLIC_KEY_FILE"
_REQUIRED_STEP_IDS = (
    "connect",
    "gyro",
    "accel",
    "mag",
    "baro_pitot",
    "review",
)
_CAL_SESSIONS: Dict[str, Dict[str, Any]] = {}


class CalibrationFlashRequest(BaseModel):
    """Operator request to persist one full board calibration record."""

    # J-AUH Phase 4 (2026-06-21): `extra="forbid"` so a client cannot smuggle
    # the removed `signatureHex` field (or any other) past the server. The
    # server is the SOLE signer (Axiom 3b / Rule #87) — POSTing signatureHex
    # now returns 422 instead of silently bypassing the server signer.
    model_config = ConfigDict(populate_by_name=True, extra="forbid")

    board_id: str = Field("micoair-h743", alias="boardId", **audience("operator"))
    method: Literal["dfu", "swd", "px4", "can"] = Field(
        "swd", **audience("operator"),
    )
    port: str = Field("/dev/ttyACM0", **audience("operator"))
    operator_id: Optional[str] = Field(None, alias="operatorId", **audience("operator"))

    gyro_bias_rad_s: List[float] = Field(
        default_factory=lambda: [0.0, 0.0, 0.0],
        alias="gyroBiasRadS",
        **audience("operator"),
    )
    accel_bias_m_s2: List[float] = Field(
        default_factory=lambda: [0.0, 0.0, 0.0],
        alias="accelBiasMS2",
        **audience("operator"),
    )
    accel_scale: List[float] = Field(
        default_factory=lambda: [1.0, 1.0, 1.0],
        alias="accelScale",
        **audience("operator"),
    )
    imu_temp_c: float = Field(25.0, alias="imuTempC", **audience("operator"))
    mag_hard_iron_ut: List[float] = Field(
        default_factory=lambda: [0.0, 0.0, 0.0],
        alias="magHardIronUt",
        **audience("operator"),
    )
    mag_soft_iron: List[Any] = Field(
        default_factory=lambda: [
            [1.0, 0.0, 0.0],
            [0.0, 1.0, 0.0],
            [0.0, 0.0, 1.0],
        ],
        alias="magSoftIron",
        **audience("operator"),
    )
    baro_offset_pa: float = Field(0.0, alias="baroOffsetPa", **audience("operator"))
    pitot_zero_pa: float = Field(0.0, alias="pitotZeroPa", **audience("operator"))
    calibrated_at_unix_s: Optional[int] = Field(
        None, alias="calibratedAtUnixS", **audience("operator"),
    )
    # J-AUH Phase 4 (2026-06-21): `signatureHex` REMOVED. The server is the
    # sole Ed25519 signer (Axiom 3b / Rule #87 — calibration-key independence).
    # The client-supplied-signature path was the §41 backdoor: it let anyone
    # holding the CAL private key flash an arbitrary record without the server
    # signing it. The rare legitimate offline-signing flow is tracked as the
    # follow-on `/api/calibration/upload-presigned` (flight_director + separate
    # audit channel) in PLANS/.../04_API_AUTH.md.
    allow_structural_signature: bool = Field(
        False,
        alias="allowStructuralSignature",
        description=(
            "Retained for K3-client compatibility only. K4 requires a real "
            "calibration-key Ed25519 signature."
        ),
        **audience("operator"),
    )
    verify_after_write: bool = Field(
        True, alias="verifyAfterWrite", **audience("operator"),
    )


class CalibrationStep(BaseModel):
    id: str = Field(..., **audience("operator"))
    label: str = Field(..., **audience("operator"))
    detail: str = Field(..., **audience("operator"))
    required: bool = Field(True, **audience("operator"))


class CalibrationStartRequest(BaseModel):
    """Begin an operator-led post-flash CAL push session."""

    model_config = ConfigDict(populate_by_name=True)

    flight_id: str = Field(..., alias="flightId", min_length=1, **audience("operator"))
    board_id: str = Field("micoair-h743", alias="boardId", **audience("operator"))
    method: Literal["dfu", "swd", "px4", "can"] = Field(
        "swd", **audience("operator"),
    )
    port: str = Field("/dev/ttyACM0", **audience("operator"))
    operator_id: Optional[str] = Field(None, alias="operatorId", **audience("operator"))


class CalibrationStartResponse(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    session_id: str = Field(..., alias="sessionId", **audience("operator"))
    flight_id: str = Field(..., alias="flightId", **audience("operator"))
    board_id: str = Field(..., alias="boardId", **audience("operator"))
    method: str = Field(..., **audience("operator"))
    port: str = Field(..., **audience("operator"))
    started_at: str = Field(..., alias="startedAt", **audience("operator"))
    steps: List[CalibrationStep] = Field(..., **audience("operator"))
    flash_address: str = Field(..., alias="flashAddress", **audience("operator"))
    audit_id: str = Field(..., alias="auditId", **audience("operator"))


class CalibrationFinishRequest(CalibrationFlashRequest):
    """Finish a six-step K5 session and write the CAL record to board."""

    session_id: str = Field(..., alias="sessionId", **audience("operator"))
    flight_id: str = Field(..., alias="flightId", min_length=1, **audience("operator"))
    completed_steps: List[str] = Field(
        default_factory=list,
        alias="completedSteps",
        **audience("operator"),
    )
    notes: Optional[str] = Field(None, **audience("operator"))


class CalibrationFlashResponse(BaseModel):
    status: Literal["ok"] = Field("ok", **audience("operator"))
    board_id: str = Field(..., alias="boardId", **audience("operator"))
    method: str = Field(..., **audience("operator"))
    address: str = Field(..., **audience("operator"))
    bytes_written: int = Field(..., alias="bytesWritten", **audience("operator"))
    crc32: str = Field(..., **audience("operator"))
    verify_ok: bool = Field(..., alias="verifyOk", **audience("operator"))
    verify_skipped: bool = Field(..., alias="verifySkipped", **audience("operator"))
    dry_run: bool = Field(..., alias="dryRun", **audience("operator"))
    audit_id: str = Field(..., alias="auditId", **audience("operator"))
    signature_mode: str = Field(..., alias="signatureMode", **audience("operator"))
    key_fingerprint: str = Field(..., alias="keyFingerprint", **audience("operator"))
    detail: str = Field(..., **audience("operator"))

    model_config = ConfigDict(populate_by_name=True)


class CalibrationFinishResponse(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    status: Literal["ok"] = Field("ok", **audience("operator"))
    session_id: str = Field(..., alias="sessionId", **audience("operator"))
    flight_id: str = Field(..., alias="flightId", **audience("operator"))
    completed_steps: List[str] = Field(..., alias="completedSteps", **audience("operator"))
    flash: CalibrationFlashResponse = Field(..., **audience("operator"))


def _now_unix_s() -> int:
    return int(datetime.now(timezone.utc).timestamp())


def _dry_run() -> bool:
    return os.environ.get("JIHAD_UPLOAD_DRY_RUN", "0").strip().lower() in {
        "1",
        "true",
        "yes",
    }


def _actor_from(request: Request, fallback: Optional[str]) -> str:
    if fallback:
        return fallback
    auth = request.headers.get("authorization") or request.headers.get("Authorization")
    if not auth or not auth.lower().startswith("bearer "):
        return "system"
    try:
        from .auth import _decode_token  # type: ignore[attr-defined]
        return _decode_token(auth.split(" ", 1)[1].strip())["sub"]
    except (HTTPException, KeyError):
        return "system"


def _source_ip(request: Request) -> str:
    """Best-effort originating client IP for audit-row enrichment (J-AUH Phase 3).

    Mirrors ``hardware.py::_source_ip`` — prefers the first hop of
    ``X-Forwarded-For`` (bench-harness behind a reverse proxy), falls
    back to ``request.client.host``, then ``"unknown"``. Embedded in
    the audit-row ``notes`` string as ``ip=<addr>`` until the audit-row
    schema migration lands (J-HSH Phase 5).
    """
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        first = forwarded.split(",", 1)[0].strip()
        if first:
            return first
    client = request.client
    if client is not None and client.host:
        return client.host
    return "unknown"


def _calibration_steps() -> List[CalibrationStep]:
    return [
        CalibrationStep(
            id="connect",
            label="Connect board",
            detail="Board is powered, linked, and in the selected upload mode.",
        ),
        CalibrationStep(
            id="gyro",
            label="Gyro bias",
            detail="Rocket is motionless while gyro bias coefficients are captured.",
        ),
        CalibrationStep(
            id="accel",
            label="Accel six-position",
            detail="All six accelerometer orientations have been sampled.",
        ),
        CalibrationStep(
            id="mag",
            label="Mag ellipsoid",
            detail="Magnetometer hard/soft iron coefficients have been reviewed.",
        ),
        CalibrationStep(
            id="baro_pitot",
            label="Baro and pitot zero",
            detail="Static pressure and zero-airflow offsets are captured.",
        ),
        CalibrationStep(
            id="review",
            label="Review and push",
            detail="Operator accepts residuals, CAL key mode, and target partition.",
        ),
    ]


def _finite_float(value: Any, field: str) -> float:
    try:
        out = float(value)
    except (TypeError, ValueError) as exc:
        raise HTTPException(
            status_code=422,
            detail=f"{field} must be a finite number ({type(exc).__name__}: {exc})",
        )
    if not math.isfinite(out):
        raise HTTPException(status_code=422, detail=f"{field} must be finite")
    return out


def _vec(values: Sequence[Any], field: str, n: int = 3) -> List[float]:
    if len(values) != n:
        raise HTTPException(status_code=422, detail=f"{field} must contain {n} values")
    return [_finite_float(v, f"{field}[{i}]") for i, v in enumerate(values)]


def _matrix9(values: Sequence[Any], field: str) -> List[float]:
    if len(values) == 9 and not any(isinstance(v, (list, tuple)) for v in values):
        return [_finite_float(v, f"{field}[{i}]") for i, v in enumerate(values)]
    if len(values) != 3:
        raise HTTPException(status_code=422, detail=f"{field} must be 3x3 or flat 9")
    flat: List[float] = []
    for r, row in enumerate(values):
        if not isinstance(row, (list, tuple)) or len(row) != 3:
            raise HTTPException(status_code=422, detail=f"{field}[{r}] must contain 3 values")
        for c, value in enumerate(row):
            flat.append(_finite_float(value, f"{field}[{r}][{c}]"))
    return flat


def _public_bytes_raw(public_key: "Ed25519PublicKey") -> bytes:
    fn = getattr(public_key, "public_bytes_raw", None)
    if callable(fn):
        return fn()
    return public_key.public_bytes(
        encoding=serialization.Encoding.Raw,
        format=serialization.PublicFormat.Raw,
    )


def _public_key_path() -> Path:
    raw = os.environ.get(_CAL_PUBLIC_KEY_FILE_ENV)
    return Path(raw).expanduser() if raw else _DEFAULT_CAL_PUBLIC_KEY_FILE


def _read_cal_public_key() -> bytes:
    path = _public_key_path()
    try:
        data = path.read_bytes()
    except OSError as exc:
        raise HTTPException(
            status_code=503,
            detail=(
                f"Calibration public key not available at {path}. "
                f"Run tools/generate_calibration_keypair.py or set "
                f"{_CAL_PUBLIC_KEY_FILE_ENV}. ({type(exc).__name__}: {exc})"
            ),
        )
    text = data.decode("ascii", errors="ignore").strip()
    if len(text) == CAL_PUBLIC_KEY_BYTES * 2 and all(
        c in "0123456789abcdefABCDEF" for c in text
    ):
        key = bytes.fromhex(text)
    else:
        key = data.strip()
    if len(key) != CAL_PUBLIC_KEY_BYTES:
        raise HTTPException(
            status_code=503,
            detail=(
                f"Calibration public key at {path} must be {CAL_PUBLIC_KEY_BYTES} "
                f"bytes raw or {CAL_PUBLIC_KEY_BYTES * 2} hex chars"
            ),
        )
    return key


def _key_fingerprint(public_key: bytes) -> str:
    return hashlib.sha256(public_key).hexdigest()[:16]


def _load_cal_private_key() -> "Ed25519PrivateKey":
    if Ed25519PrivateKey is None:
        raise HTTPException(
            status_code=503,
            detail="cryptography.Ed25519PrivateKey unavailable for CAL signing",
        )
    raw_b64 = os.environ.get(_CAL_SIGNING_KEY_ENV)
    raw_path = os.environ.get(_CAL_SIGNING_KEY_FILE_ENV)
    if raw_b64 and raw_path:
        raise HTTPException(
            status_code=503,
            detail=(
                f"Set only one of {_CAL_SIGNING_KEY_ENV} or "
                f"{_CAL_SIGNING_KEY_FILE_ENV}"
            ),
        )
    if raw_b64:
        try:
            seed = base64.b64decode(raw_b64, validate=True)
        except (ValueError, binascii.Error) as exc:
            raise HTTPException(
                status_code=503,
                detail=f"{_CAL_SIGNING_KEY_ENV} is not valid base64: {exc}",
            )
    elif raw_path:
        try:
            seed = Path(raw_path).expanduser().read_bytes()
        except OSError as exc:
            raise HTTPException(
                status_code=503,
                detail=f"Cannot read {_CAL_SIGNING_KEY_FILE_ENV}: {exc}",
            )
    else:
        raise HTTPException(
            status_code=422,
            detail=(
                "Calibration Ed25519 signing key is required. Set "
                f"{_CAL_SIGNING_KEY_ENV} (base64 32-byte seed) or "
                f"{_CAL_SIGNING_KEY_FILE_ENV} so the server can sign the "
                "calibration record."
            ),
        )
    if len(seed) != CAL_PUBLIC_KEY_BYTES:
        raise HTTPException(
            status_code=503,
            detail=(
                f"Calibration signing seed must be {CAL_PUBLIC_KEY_BYTES} bytes "
                f"(got {len(seed)})"
            ),
        )
    try:
        return Ed25519PrivateKey.from_private_bytes(seed)
    except ValueError as exc:
        raise HTTPException(
            status_code=503,
            detail=f"Calibration signing seed is invalid: {exc}",
        )


def _signature_from_request(
    req: CalibrationFlashRequest,
    payload: bytes,
) -> tuple[bytes, str, str]:
    # J-AUH Phase 4 (2026-06-21): the server is the SOLE signer. The
    # client-supplied `signatureHex` branch (mode="ed25519_provided") was
    # removed — it was the §41 backdoor. The only paths now are the
    # structural-signature rejection (legacy K3 compat) and the server-side
    # Ed25519 signer (mode="ed25519_server").
    public_key = _read_cal_public_key()
    if req.allow_structural_signature:
        raise HTTPException(
            status_code=422,
            detail=(
                "allowStructuralSignature was removed by CAL-K4. Configure "
                "JIHAD_CALIBRATION_SIGNING_KEY so the server can sign the "
                "calibration record."
            ),
        )

    key = _load_cal_private_key()
    derived_public = _public_bytes_raw(key.public_key())
    if derived_public != public_key:
        raise HTTPException(
            status_code=503,
            detail=(
                "Calibration signing key does not match the configured CAL "
                f"public key ({_public_key_path()}). Refusing to flash."
            ),
        )
    sig = key.sign(payload)
    if len(sig) != CAL_SIGNATURE_BYTES:
        raise HTTPException(
            status_code=503,
            detail=f"Ed25519 sign returned {len(sig)} bytes",
        )
    return sig, "ed25519_server", _key_fingerprint(public_key)


def build_calibration_record_bytes(
    req: CalibrationFlashRequest,
) -> tuple[bytes, str, str]:
    gyro = _vec(req.gyro_bias_rad_s, "gyroBiasRadS")
    accel_bias = _vec(req.accel_bias_m_s2, "accelBiasMS2")
    accel_scale = _vec(req.accel_scale, "accelScale")
    mag_hard = _vec(req.mag_hard_iron_ut, "magHardIronUt")
    mag_soft = _matrix9(req.mag_soft_iron, "magSoftIron")
    imu_temp = _finite_float(req.imu_temp_c, "imuTempC")
    baro = _finite_float(req.baro_offset_pa, "baroOffsetPa")
    pitot = _finite_float(req.pitot_zero_pa, "pitotZeroPa")
    calibrated_at = req.calibrated_at_unix_s
    if calibrated_at is None:
        calibrated_at = _now_unix_s()
    if calibrated_at < 0:
        raise HTTPException(status_code=422, detail="calibratedAtUnixS must be >= 0")

    zero_sig = b"\x00" * CAL_SIGNATURE_BYTES
    provisional = struct.pack(
        _CAL_RECORD_FMT,
        CAL_MAGIC,
        CAL_SCHEMA_VERSION,
        CAL_PAYLOAD_BYTES,
        0,
        gyro[0], gyro[1], gyro[2],
        accel_bias[0], accel_bias[1], accel_bias[2],
        accel_scale[0], accel_scale[1], accel_scale[2],
        imu_temp,
        0.0, 0.0,
        mag_hard[0], mag_hard[1], mag_hard[2],
        *mag_soft,
        baro,
        pitot,
        int(calibrated_at),
        zero_sig,
    )
    signature, mode, fingerprint = _signature_from_request(
        req, provisional[:CAL_PAYLOAD_BYTES],
    )
    record = provisional[:CAL_PAYLOAD_BYTES] + signature
    if len(record) != CAL_RECORD_BYTES:
        raise HTTPException(
            status_code=500,
            detail=f"CalibrationRecord pack size drift: {len(record)} != {CAL_RECORD_BYTES}",
        )
    return record, mode, fingerprint


def _audit_cal_flash(
    *,
    actor: str,
    passed: bool,
    req: CalibrationFlashRequest,
    section: Any,
    signature_mode: str,
    key_fingerprint: str,
    source_ip: str = "unknown",
    stage_id: Literal["hardware", "calibration"] = "hardware",
    page_number: str = "6.3",
    summary_prefix: str = "calibration.flash",
    notes_prefix: str = "",
) -> str:
    entry = audit.append_internal(
        actor=actor,
        stageId=stage_id,
        pageNumber=page_number,
        action="approve" if passed else "reject",
        summary=(
            f"{summary_prefix}.{'ok' if passed else 'failed'} "
            f"{req.board_id} method={req.method}"
        ),
        notes=(
            f"ip={source_ip} "
            f"{notes_prefix}"
            f"section=calibration addr={section.address} "
            f"bytes={section.bytes_written} crc32=0x{section.crc32:08x} "
            f"verify_ok={section.verify_ok} verify_skipped={section.verify_skipped} "
            f"signature_mode={signature_mode} key_fingerprint={key_fingerprint} "
            f"dry_run={_dry_run()} "
            f"detail={section.detail}"
        ),
    )
    return entry.id


def _refuse_on_board_mismatch(req: CalibrationFlashRequest) -> None:
    """J-CWE Phase 6 — refuse the flash when bridge-detected board ≠ requested.

    Calls `bridge_board_probe.verify_board_match` which returns `None`
    when the probe is silent (today's default — no HAL probe yet) OR
    when the detected id matches `req.board_id`. Returns a non-None
    string only when the bridge POSITIVELY reported a different board
    attached than the one the operator requested — exactly the §54
    foot-gun this phase closes.

    The 409 detail string is structured (`board_mismatch detected=X
    requested=Y`) so the wizard can parse + render an actionable
    operator message without regex-scraping prose.
    """
    detected = bridge_board_probe.verify_board_match(req.board_id)
    if detected is None:
        return
    raise HTTPException(
        status_code=409,
        detail=(
            f"board_mismatch detected={detected} requested={req.board_id}"
        ),
    )


def _upload_calibration_record(
    req: CalibrationFlashRequest,
    request: Request,
    *,
    stage_id: Literal["hardware", "calibration"] = "hardware",
    page_number: str = "6.3",
    summary_prefix: str = "calibration.flash",
    notes_prefix: str = "",
) -> CalibrationFlashResponse:
    # J-CWE Phase 6 — bridge probe gate runs BEFORE any record bytes are
    # built so a mismatched attempt never even reaches the signer.
    _refuse_on_board_mismatch(req)
    record, signature_mode, key_fingerprint = build_calibration_record_bytes(req)
    uploader = FirmwareUploader()
    try:
        section = uploader.upload_calibration_record(
            method=req.method,
            target=req.board_id,
            board_id=req.board_id,
            calibration=record,
            port=req.port,
            verify_after_write=req.verify_after_write,
        )
    except ToolNotFoundError as exc:
        raise HTTPException(
            status_code=503,
            detail=f"Flash tool not available: {exc.tool}. {exc.install_hint}",
        )

    ok = bool(section.ok and section.verify_ok)
    audit_id = _audit_cal_flash(
        actor=_actor_from(request, req.operator_id),
        passed=ok,
        req=req,
        section=section,
        signature_mode=signature_mode,
        key_fingerprint=key_fingerprint,
        source_ip=_source_ip(request),
        stage_id=stage_id,
        page_number=page_number,
        summary_prefix=summary_prefix,
        notes_prefix=notes_prefix,
    )
    if not ok:
        raise HTTPException(
            status_code=422,
            detail={
                "message": "Calibration flash failed",
                "board_id": req.board_id,
                "method": req.method,
                "address": section.address,
                "bytes_written": section.bytes_written,
                "crc32": f"0x{section.crc32:08x}",
                "ok": section.ok,
                "verify_ok": section.verify_ok,
                "verify_skipped": section.verify_skipped,
                "detail": section.detail,
                "audit_id": audit_id,
                "rule": "Rule #66 audit row + Axiom 3b CAL partition",
            },
        )

    return CalibrationFlashResponse(
        board_id=req.board_id,
        method=req.method,
        address=section.address,
        bytes_written=section.bytes_written,
        crc32=f"0x{section.crc32:08x}",
        verify_ok=section.verify_ok,
        verify_skipped=section.verify_skipped,
        dry_run=_dry_run(),
        audit_id=audit_id,
        signature_mode=signature_mode,
        key_fingerprint=key_fingerprint,
        detail=section.detail,
    )


@router.post("/start", response_model=CalibrationStartResponse)
def start_calibration_session(
    req: CalibrationStartRequest,
    request: Request,
    _actor: str = Depends(require_role(*_CAL_START_ROLES)),
) -> CalibrationStartResponse:
    try:
        flight = REGISTRY.get(req.flight_id)
    except KeyError:
        raise HTTPException(
            status_code=404,
            detail=f"Calibration target flight not found: {req.flight_id}",
        )
    if flight.status not in ("created", "ready"):
        raise HTTPException(
            status_code=409,
            detail=(
                f"Calibration target flight {req.flight_id} is {flight.status}; "
                "expected created or ready"
            ),
        )

    session_id = f"CAL-{uuid.uuid4().hex[:12]}"
    started_at = datetime.now(timezone.utc).isoformat()
    actor = _actor_from(request, req.operator_id)
    _CAL_SESSIONS[session_id] = {
        "flight_id": req.flight_id,
        "board_id": req.board_id,
        "method": req.method,
        "port": req.port,
        "operator_id": req.operator_id,
        "started_at": started_at,
    }
    entry = audit.append_internal(
        actor=actor,
        stageId="calibration",
        pageNumber="9.1",
        action="edit",
        summary=(
            f"calibration.start flight={req.flight_id} "
            f"board={req.board_id} method={req.method}"
        ),
        notes=(
            f"ip={_source_ip(request)} session_id={session_id} "
            f"flight_id={req.flight_id} port={req.port} "
            f"flash_addr={_CAL_FLASH_ADDR} steps={','.join(_REQUIRED_STEP_IDS)} "
            f"dry_run={_dry_run()}"
        ),
    )
    return CalibrationStartResponse(
        session_id=session_id,
        flight_id=req.flight_id,
        board_id=req.board_id,
        method=req.method,
        port=req.port,
        started_at=started_at,
        steps=_calibration_steps(),
        flash_address=str(_CAL_FLASH_ADDR),
        audit_id=entry.id,
    )


@router.post("/finish", response_model=CalibrationFinishResponse)
def finish_calibration_session(
    req: CalibrationFinishRequest,
    request: Request,
    _actor: str = Depends(require_role(*_CAL_FINISH_ROLES)),
) -> CalibrationFinishResponse:
    session = _CAL_SESSIONS.get(req.session_id)
    if session is None:
        raise HTTPException(
            status_code=404,
            detail=f"Calibration session not found: {req.session_id}",
        )
    if req.flight_id != session["flight_id"]:
        raise HTTPException(
            status_code=409,
            detail=(
                f"Calibration session flight mismatch: started for "
                f"{session['flight_id']}, finish requested {req.flight_id}"
            ),
        )
    try:
        flight = REGISTRY.get(req.flight_id)
    except KeyError:
        raise HTTPException(
            status_code=404,
            detail=f"Calibration target flight not found: {req.flight_id}",
        )
    if flight.status not in ("created", "ready"):
        raise HTTPException(
            status_code=409,
            detail=(
                f"Calibration target flight {req.flight_id} is {flight.status}; "
                "expected created or ready"
            ),
        )
    missing = [step for step in _REQUIRED_STEP_IDS if step not in set(req.completed_steps)]
    if missing:
        raise HTTPException(
            status_code=422,
            detail={
                "message": "Calibration workflow incomplete",
                "missing_steps": missing,
                "required_steps": list(_REQUIRED_STEP_IDS),
            },
        )
    if req.board_id != session["board_id"]:
        raise HTTPException(
            status_code=409,
            detail=(
                f"Calibration session board mismatch: started for "
                f"{session['board_id']}, finish requested {req.board_id}"
            ),
        )

    flash = _upload_calibration_record(
        req,
        request,
        stage_id="calibration",
        page_number="9.1",
        summary_prefix="calibration.finish",
        notes_prefix=(
            f"session_id={req.session_id} flight_id={req.flight_id} "
            f"notes={req.notes or ''} "
        ),
    )
    # A successful write makes the previous boot acknowledgement obsolete.
    # Clear it in the backend snapshot before returning so a reconnect cannot
    # replay old proof for this new write (including identical coefficients).
    REGISTRY.invalidate_cal_load_result(
        req.flight_id,
        reason=f"calibration.finish session_id={req.session_id}",
    )
    REGISTRY.broadcast_sync(
        req.flight_id,
        {
            "type": "cal_load_result_invalidated",
            "data": {
                "flight_id": req.flight_id,
                "reason": f"calibration.finish session_id={req.session_id}",
            },
        },
    )
    _CAL_SESSIONS.pop(req.session_id, None)
    return CalibrationFinishResponse(
        session_id=req.session_id,
        flight_id=req.flight_id,
        completed_steps=list(req.completed_steps),
        flash=flash,
    )


@router.post("/flash", response_model=CalibrationFlashResponse)
def flash_calibration_record(
    req: CalibrationFlashRequest,
    request: Request,
    _actor: str = Depends(require_role(*_CAL_FLASH_ROLES)),
) -> CalibrationFlashResponse:
    return _upload_calibration_record(req, request)


__all__ = [
    "CAL_PAYLOAD_BYTES",
    "CAL_RECORD_BYTES",
    "CalibrationFlashRequest",
    "CalibrationFlashResponse",
    "CalibrationFinishRequest",
    "CalibrationFinishResponse",
    "CalibrationStartRequest",
    "CalibrationStartResponse",
    "build_calibration_record_bytes",
    "router",
]
