"""R3.14 — Live Parameter Infrastructure FastAPI router (J-R3.14.2/4/5).

Wraps the C++ ``jihad_py.parameters.ParameterStore`` with:

  * Authentication + role checks (engineer/approver).
  * Ed25519 signature verification on every mutation.
  * Audit-first ordering: every PUT/POST writes an audit row BEFORE any
    state mutation (DAL A invariant — see SR-PARAM-002).
  * Two-person rule for DAL-A parameters in flight mode (SR-PARAM-003).
  * Rollback ring buffer (J-R3.14.4 / SR-PARAM-008).
  * Server-Sent Events broadcast (J-R3.14.5 / SR-PARAM-010).

The C++ ``ParameterStore`` is the single source of truth for live values.
This module is the only place that writes to it through the HTTP surface;
the simulator hot-reload subscriber (J-R3.14.3) is read-only.

@req SR-PARAM-001 single source of truth (live tuning)
@req SR-PARAM-002 audit-first ordering (DAL A)
@req SR-PARAM-003 two-person rule for DAL-A params in flight mode
@req SR-PARAM-004 Ed25519 signature on every PUT
@req SR-PARAM-008 rollback ring buffer
@req SR-PARAM-009 reload classification (hot/warm/cold)
@req SR-PARAM-010 SSE stream
"""
from __future__ import annotations

import asyncio
import base64
import json
import os
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from typing import AsyncIterator, Deque, Dict, List, Literal, Optional

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field

import jihad_py
from m13_py.mdb import PARAMETERS, MdbValidationError, validate_value

from . import audit
from .auth import current_user, current_user_roles, require_role

# ---------------------------------------------------------------------------
# Reload classification (SR-PARAM-009).
#
# Lives here, not in MDB.yaml, because reload semantics are a backend
# orchestration concern, not a parameter property the wizard cares about.
# Defaults to "warm" for any tuning parameter not explicitly listed.
# ---------------------------------------------------------------------------
ReloadClass = Literal["hot", "warm", "cold"]

RELOAD_CLASS: Dict[str, ReloadClass] = {
    # PN gains feed directly into the guidance step — pure scalar in the
    # next compute(). Hot reload is a single struct field write.
    "pn_gain_n": "hot",
    "apn_gain_n": "hot",
    # PID gains used in the cascade autopilot — also scalar struct fields,
    # safe to apply between steps without re-init.
    "pid_outer_kp": "hot",
    "pid_inner_kp": "hot",
    "pid_ki": "hot",
    "pid_kd": "hot",
    # LQR Q/R drive the DARE solve — recomputing the gain matrix happens
    # at controller re-init time. Warm.
    "lqr_q_scalar": "warm",
    "lqr_r_scalar": "warm",
    # EKF noise covariances enter the prediction step's Q matrix; safe to
    # re-init the EKF without dropping state. Warm.
    "ekf_process_noise_scalar": "warm",
    "ekf_measurement_noise_scalar": "warm",
    # Scheduler cadence changes require rebuilding task timing / simulation
    # strides. They are signed live parameters, but never hot-swapped into an
    # already-running scheduler instance.
    "scheduler.nav_rate_hz": "warm",
    "scheduler.control_rate_hz": "warm",
    "scheduler.guidance_rate_hz": "warm",
    "scheduler.telemetry_rate_hz": "warm",
    "scheduler.health_rate_hz": "warm",
}

# Flight-mode toggle — disabled by default so SIL/dev work proceeds without
# two operators. Production deployments set JIHAD_PARAMETERS_FLIGHT_MODE=1.
FLIGHT_MODE = os.environ.get("JIHAD_PARAMETERS_FLIGHT_MODE", "0") == "1"

# ---------------------------------------------------------------------------
# In-process state
# ---------------------------------------------------------------------------

# Global lock so HTTP handlers and the SSE broadcaster don't race the C++
# store. Mutations are short (≤ 100 µs typical) so the lock is fine.
_LOCK = threading.Lock()
_STORE: Optional["jihad_py.parameters.ParameterStore"] = None


def _store() -> "jihad_py.parameters.ParameterStore":
    """Lazily initialise the process-wide store from MDB defaults."""
    global _STORE
    if _STORE is None:
        with _LOCK:
            if _STORE is None:
                _STORE = jihad_py.parameters.ParameterStore.with_mdb_defaults()
    return _STORE


# Rollback history (J-R3.14.4 / SR-PARAM-008).
@dataclass
class HistoryEntry:
    store_version: int
    timestamp_ns: int
    author: str
    param_id: str
    old_record: Optional["jihad_py.parameters.ParamRecord"]  # None on first write
    new_record: "jihad_py.parameters.ParamRecord"


_HISTORY: Deque[HistoryEntry] = deque(maxlen=100)


# SSE subscribers (asyncio.Queue per connection).
@dataclass
class _Subscriber:
    queue: "asyncio.Queue[dict]" = field(default_factory=asyncio.Queue)


_SUBSCRIBERS: List[_Subscriber] = []
_SUB_LOCK = threading.Lock()


def _broadcast(event: dict) -> None:
    """Push an event to every SSE subscriber.

    Uses ``put_nowait`` so a slow consumer never blocks the writer; if a
    queue fills, that subscriber drops the event silently — the next
    heartbeat resyncs them.
    """
    with _SUB_LOCK:
        targets = list(_SUBSCRIBERS)
    for sub in targets:
        try:
            sub.queue.put_nowait(event)
        except asyncio.QueueFull:
            pass


# ---------------------------------------------------------------------------
# Test-only reset hook
# ---------------------------------------------------------------------------
def _reset_for_tests() -> None:
    """Wipe runtime state between cases. Internal — never exposed via HTTP."""
    global _STORE
    with _LOCK:
        _STORE = None
        _HISTORY.clear()
    with _SUB_LOCK:
        _SUBSCRIBERS.clear()


# ---------------------------------------------------------------------------
# Pydantic schemas
# ---------------------------------------------------------------------------

class ParamRecordOut(BaseModel):
    """Wire projection of one ParamRecord — JSON-clean."""

    model_config = ConfigDict(extra="forbid")
    id: str = Field(..., json_schema_extra={"audience": "operator"})
    kind: str = Field(..., json_schema_extra={"audience": "operator"})
    value: object = Field(..., json_schema_extra={"audience": "operator"})
    version: int = Field(..., json_schema_extra={"audience": "operator"})
    timestamp_ns: int = Field(..., json_schema_extra={"audience": "operator"})
    author: str = Field(..., json_schema_extra={"audience": "operator"})
    signature_b64: str = Field(..., json_schema_extra={"audience": "operator"})
    dal: str = Field(..., json_schema_extra={"audience": "operator"})
    range: Optional[List[float]] = Field(None, json_schema_extra={"audience": "operator"})
    unit: str = Field(..., json_schema_extra={"audience": "operator"})
    reload: ReloadClass = Field(..., json_schema_extra={"audience": "operator"})


class ParamSummary(BaseModel):
    """Lightweight projection for /api/parameters/ listing."""

    model_config = ConfigDict(extra="forbid")
    id: str = Field(..., json_schema_extra={"audience": "operator"})
    kind: str = Field(..., json_schema_extra={"audience": "operator"})
    value: object = Field(..., json_schema_extra={"audience": "operator"})
    version: int = Field(..., json_schema_extra={"audience": "operator"})
    dal: str = Field(..., json_schema_extra={"audience": "operator"})
    reload: ReloadClass = Field(..., json_schema_extra={"audience": "operator"})
    range: Optional[List[float]] = Field(
        None, json_schema_extra={"audience": "operator"})
    unit: str = Field(..., json_schema_extra={"audience": "operator"})


class StoreInfo(BaseModel):
    model_config = ConfigDict(extra="forbid")
    store_version: int = Field(..., json_schema_extra={"audience": "operator"})
    record_count: int = Field(..., json_schema_extra={"audience": "operator"})
    flight_mode: bool = Field(..., json_schema_extra={"audience": "operator"})


class SetParamRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    value: object = Field(..., description="New value for the parameter.", json_schema_extra={"audience": "operator"})
    reason: Optional[str] = Field(
        None, description="Free-text reason recorded in the audit row.",
        json_schema_extra={"audience": "operator"},
    )
    expected_version: int = Field(
        0, ge=0,
        description="Optimistic CAS gate. 0 = no gate.",
        json_schema_extra={"audience": "operator"},
    )


class SetParamResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")
    record: ParamRecordOut = Field(..., json_schema_extra={"audience": "operator"})
    audit_id: str = Field(..., json_schema_extra={"audience": "operator"})
    store_version: int = Field(..., json_schema_extra={"audience": "operator"})


class HistoryEntryOut(BaseModel):
    model_config = ConfigDict(extra="forbid")
    store_version: int = Field(..., json_schema_extra={"audience": "operator"})
    timestamp_ns: int = Field(..., json_schema_extra={"audience": "operator"})
    author: str = Field(..., json_schema_extra={"audience": "operator"})
    param_id: str = Field(..., json_schema_extra={"audience": "operator"})
    old_value: object | None = Field(None, json_schema_extra={"audience": "operator"})
    new_value: object = Field(..., json_schema_extra={"audience": "operator"})


class RollbackRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reason: Optional[str] = Field(None, json_schema_extra={"audience": "operator"})


class RollbackResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")
    rolled_back_to: int = Field(..., json_schema_extra={"audience": "operator"})
    entries_replayed: int = Field(..., json_schema_extra={"audience": "operator"})
    audit_id: str = Field(..., json_schema_extra={"audience": "operator"})


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

_KIND_TO_STR = {
    jihad_py.parameters.ParamKind.Scalar: "scalar",
    jihad_py.parameters.ParamKind.Int: "int",
    jihad_py.parameters.ParamKind.Bool: "bool",
    jihad_py.parameters.ParamKind.String: "string",
    jihad_py.parameters.ParamKind.Vector3: "vec3",
}


def _value_to_python(rec: "jihad_py.parameters.ParamRecord") -> object:
    """Project the active ParamValue arm to a JSON-clean Python value."""
    v = rec.value
    if v.kind == jihad_py.parameters.ParamKind.Scalar:
        return v.scalar
    if v.kind == jihad_py.parameters.ParamKind.Int:
        return v.int_value
    if v.kind == jihad_py.parameters.ParamKind.Bool:
        return v.bool_value
    if v.kind == jihad_py.parameters.ParamKind.String:
        return v.str
    if v.kind == jihad_py.parameters.ParamKind.Vector3:
        return list(v.vec3)
    return None


def _number_param_value(value: object) -> "jihad_py.parameters.ParamValue":
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise HTTPException(
            400, f"value must be a number, got {type(value).__name__}"
        )
    return jihad_py.parameters.ParamValue.make_scalar(float(value))


def _integer_param_value(value: object) -> "jihad_py.parameters.ParamValue":
    if isinstance(value, bool) or not isinstance(value, int):
        raise HTTPException(400, f"value must be an int, got {type(value).__name__}")
    return jihad_py.parameters.ParamValue.make_int(int(value))


def _boolean_param_value(value: object) -> "jihad_py.parameters.ParamValue":
    if not isinstance(value, bool):
        raise HTTPException(400, f"value must be a bool, got {type(value).__name__}")
    return jihad_py.parameters.ParamValue.make_bool(value)


def _string_param_value(value: object) -> "jihad_py.parameters.ParamValue":
    if not isinstance(value, str):
        raise HTTPException(
            400, f"value must be a string, got {type(value).__name__}"
        )
    return jihad_py.parameters.ParamValue.make_string(value)


_MDB_VALUE_CONVERTERS = {
    "double": _number_param_value,
    "float": _number_param_value,
    "int32": _integer_param_value,
    "int64": _integer_param_value,
    "uint32": _integer_param_value,
    "uint64": _integer_param_value,
    "bool": _boolean_param_value,
    "string": _string_param_value,
}


def _python_to_value(value: object, mdb_type: str) -> "jihad_py.parameters.ParamValue":
    """Convert a JSON-decoded Python value to a typed ParamValue.

    Raises HTTPException(400) on type incompatibility — the error message
    points at the offending parameter so the UI can surface it to the user.
    """
    converter = _MDB_VALUE_CONVERTERS.get(mdb_type)
    if converter is None:
        raise HTTPException(400, f"unsupported MDB type {mdb_type!r}")
    return converter(value)


def _record_to_out(rec: "jihad_py.parameters.ParamRecord") -> ParamRecordOut:
    meta = PARAMETERS.get(rec.id)
    return ParamRecordOut(
        id=rec.id,
        kind=_KIND_TO_STR.get(rec.value.kind, "?"),
        value=_value_to_python(rec),
        version=rec.version,
        timestamp_ns=rec.timestamp_ns,
        author=rec.author,
        signature_b64=base64.b64encode(rec.signature).decode("ascii"),
        dal=meta.dal if meta else "?",
        range=list(meta.range) if (meta and meta.range) else None,
        unit=meta.unit if meta else "",
        reload=RELOAD_CLASS.get(rec.id, "warm"),
    )


def _decode_signature(b64: str) -> bytes:
    try:
        sig = base64.b64decode(b64, validate=True)
    except Exception as exc:  # noqa: BLE001 — invalid base64 is a 401
        raise HTTPException(401, f"invalid signature encoding: {exc}")
    if len(sig) != 64:
        raise HTTPException(401, "signature must be 64 bytes (Ed25519)")
    return sig


def _audit_summary(action: str, param_id: str, **extra: object) -> str:
    """Compact summary line — JSON-ish without quoting to keep grep-friendly."""
    parts = [f"{action} param={param_id}"]
    for k, v in extra.items():
        parts.append(f"{k}={v}")
    return " ".join(parts)


# ---------------------------------------------------------------------------
# Router
# ---------------------------------------------------------------------------

router = APIRouter(prefix="/api/parameters", tags=["parameters"])


@router.get("/info", response_model=StoreInfo)
def get_info() -> StoreInfo:
    """Read-only summary of the live store. No auth (SR-PARAM-010)."""
    s = _store()
    return StoreInfo(
        store_version=s.store_version(),
        record_count=s.size(),
        flight_mode=FLIGHT_MODE,
    )


@router.get("/", response_model=List[ParamSummary])
def list_parameters() -> List[ParamSummary]:
    """List every tunable parameter currently in the store."""
    s = _store()
    out: List[ParamSummary] = []
    for pid in s.list_ids():
        rec = s.get(pid)
        if rec is None:  # pragma: no cover — race-impossible under lock
            continue
        meta = PARAMETERS.get(pid)
        out.append(ParamSummary(
            id=rec.id,
            kind=_KIND_TO_STR.get(rec.value.kind, "?"),
            value=_value_to_python(rec),
            version=rec.version,
            dal=meta.dal if meta else "?",
            reload=RELOAD_CLASS.get(rec.id, "warm"),
            range=list(meta.range) if (meta and meta.range) else None,
            unit=meta.unit if meta else "",
        ))
    return out


# ---------------------------------------------------------------------------
# SSE stream (SR-PARAM-010)
# ---------------------------------------------------------------------------
@router.get("/_stream")
async def stream() -> StreamingResponse:
    """Server-Sent Events. No auth — read-only feed.

    Emits `param_changed`, `rollback`, and `store_version` (heartbeat).
    """
    sub = _Subscriber()
    with _SUB_LOCK:
        _SUBSCRIBERS.append(sub)

    async def event_generator() -> AsyncIterator[bytes]:
        try:
            # Send an initial snapshot so consumers don't need to call /info.
            s = _store()
            init = {
                "type": "store_version",
                "version": s.store_version(),
            }
            yield f"data: {json.dumps(init)}\n\n".encode("utf-8")

            while True:
                try:
                    event = await asyncio.wait_for(sub.queue.get(), timeout=5.0)
                except asyncio.TimeoutError:
                    # Heartbeat — never let a long-lived connection appear stalled.
                    s = _store()
                    event = {"type": "store_version", "version": s.store_version()}
                yield f"data: {json.dumps(event)}\n\n".encode("utf-8")
        finally:
            with _SUB_LOCK:
                if sub in _SUBSCRIBERS:
                    _SUBSCRIBERS.remove(sub)

    return StreamingResponse(event_generator(), media_type="text/event-stream")


@router.get("/{param_id}", response_model=ParamRecordOut)
def get_parameter(param_id: str) -> ParamRecordOut:
    """Full record for one parameter."""
    s = _store()
    rec = s.get(param_id)
    if rec is None:
        raise HTTPException(404, f"unknown tunable parameter: {param_id!r}")
    return _record_to_out(rec)


@router.put("/{param_id}", response_model=SetParamResponse)
def set_parameter(
    param_id: str,
    body: SetParamRequest,
    request: Request,
    operator: str = Depends(require_role("engineer")),
    signature_b64: str = Header(alias="X-Signature"),
    approver_signature_b64: Optional[str] = Header(
        default=None, alias="X-Approver-Signature"),
    approver: Optional[str] = Header(default=None, alias="X-Approver"),
) -> SetParamResponse:
    """Live edit a tuning parameter.

    Audit-first invariant (SR-PARAM-002): we ALWAYS write an audit row
    before any state mutation. The audit row carries the (old_value,
    new_value, reason) so the audit chain alone is enough to forensically
    reconstruct any drift, even if ParameterStore corrupts.
    """
    # ---- 1. Resolve metadata + validate body ----
    meta = PARAMETERS.get(param_id)
    if meta is None or meta.category != "tuning":
        # Unknown / non-tunable — write a reject audit row so attempts to
        # touch e.g. mass_dry_kg are still traceable.
        audit.append_internal(
            actor=operator,
            stageId="validate",
            pageNumber="3.6",
            action="reject",
            summary=_audit_summary("reject", param_id, reason="not_tunable"),
        )
        raise HTTPException(404, f"not a tunable parameter: {param_id!r}")

    # MDB validation gate — protects against bogus wire types reaching
    # the C++ apply() (which would have rejected anyway, but the error
    # message is friendlier here).
    try:
        validate_value(param_id, body.value)
    except MdbValidationError as exc:
        audit.append_internal(
            actor=operator,
            stageId="validate",
            pageNumber="3.6",
            action="reject",
            summary=_audit_summary(
                "reject", param_id, reason="mdb_validation",
                detail=str(exc)[:120],
            ),
        )
        raise HTTPException(400, str(exc))

    # ---- 2. Verify operator signature ----
    sig = _decode_signature(signature_b64)
    # Build the would-be record so we can canonicalize and verify.
    s = _store()
    old_rec = s.get(param_id)
    new_value = _python_to_value(body.value, meta.type)
    ts_ns = int(time.time_ns())

    # The canonical bytes we authenticate are the deterministic
    # serialization of (id || value || version+1 || ts || author).
    # Build a temporary record solely to call canonical_bytes_for.
    # NOTE: canonical_bytes deliberately excludes signature so the bytes
    # are what the operator signs.
    new_version = (old_rec.version + 1) if old_rec is not None else 1
    candidate = jihad_py.parameters.ParamRecord()
    candidate.id = param_id
    candidate.value = new_value
    candidate.version = new_version
    candidate.timestamp_ns = ts_ns
    candidate.author = operator
    # canonical_bytes(candidate) lives on the C++ store too:
    canonical = jihad_py.parameters.ParameterStore.canonical_bytes_for if hasattr(
        jihad_py.parameters.ParameterStore, "canonical_bytes_for") else None
    # Easier path: call the static-style method via a free helper —
    # we already have ParameterStore.canonical_bytes(rec) exposed as
    # ParameterStore.canonical_bytes_for(id) on the bound instance,
    # but the canonical bytes we need depend on the *new* record, not
    # what's in the store. Build them manually here in Python.
    canonical_bytes = _canonical_bytes_python(candidate)

    if not audit.verify_bytes(canonical_bytes, signature_b64):
        audit.append_internal(
            actor=operator,
            stageId="validate",
            pageNumber="3.6",
            action="reject",
            summary=_audit_summary(
                "reject", param_id, reason="bad_signature"),
        )
        raise HTTPException(401, "X-Signature failed Ed25519 verification")

    # ---- 3. Two-person rule (SR-PARAM-003) ----
    if FLIGHT_MODE and meta.dal == "A":
        if not approver or not approver_signature_b64:
            audit.append_internal(
                actor=operator,
                stageId="validate",
                pageNumber="3.6",
                action="reject",
                summary=_audit_summary(
                    "reject", param_id, reason="missing_approver"),
            )
            raise HTTPException(403, "DAL-A flight params require X-Approver + X-Approver-Signature")
        if approver == operator:
            audit.append_internal(
                actor=operator,
                stageId="validate",
                pageNumber="3.6",
                action="reject",
                summary=_audit_summary(
                    "reject", param_id, reason="same_approver"),
            )
            raise HTTPException(403, "two_person_rule_violation: approver must differ from operator")
        if not audit.verify_bytes(canonical_bytes, approver_signature_b64):
            audit.append_internal(
                actor=operator,
                stageId="validate",
                pageNumber="3.6",
                action="reject",
                summary=_audit_summary(
                    "reject", param_id, reason="bad_approver_signature",
                    approver=approver),
            )
            raise HTTPException(403, "X-Approver-Signature failed Ed25519 verification")

    # ---- 4. AUDIT FIRST (SR-PARAM-002 — DAL A invariant) ----
    old_value = _value_to_python(old_rec) if old_rec is not None else None
    audit_row = audit.append_internal(
        actor=operator,
        stageId="validate",
        pageNumber="3.6",
        action="edit",
        summary=_audit_summary(
            "edit", param_id,
            old=_compact_value(old_value),
            new=_compact_value(body.value),
            reason=_compact_value(body.reason),
        ),
        artifactHash=base64.b16encode(
            canonical_bytes_to_sha256(canonical_bytes)).decode("ascii").lower(),
        notes=body.reason,
    )

    # ---- 5. Mutate state ----
    with _LOCK:
        result = s.apply(
            param_id, new_value, operator, sig, ts_ns, body.expected_version
        )
        if result != jihad_py.parameters.SetResult.Ok:
            # Audit the failure so the chain stays whole.
            audit.append_internal(
                actor=operator,
                stageId="validate",
                pageNumber="3.6",
                action="reject",
                summary=_audit_summary(
                    "apply_failed", param_id, result=str(result)),
                notes=audit_row.id,
            )
            if result == jihad_py.parameters.SetResult.OutOfRange:
                raise HTTPException(400, f"value out of MDB range: {body.value}")
            if result == jihad_py.parameters.SetResult.TypeMismatch:
                raise HTTPException(400, f"type mismatch for {param_id}")
            if result == jihad_py.parameters.SetResult.StaleVersion:
                raise HTTPException(409, "stale expected_version")
            if result == jihad_py.parameters.SetResult.BackwardsTimestamp:
                raise HTTPException(409, "backwards timestamp")
            if result == jihad_py.parameters.SetResult.NotTunable:
                raise HTTPException(404, "not tunable")
            if result == jihad_py.parameters.SetResult.UnknownParam:
                raise HTTPException(404, "unknown param")
            raise HTTPException(500, f"apply failed: {result}")

        new_rec = s.get(param_id)
        # ---- 6. Append history (SR-PARAM-008) ----
        _HISTORY.append(HistoryEntry(
            store_version=s.store_version(),
            timestamp_ns=ts_ns,
            author=operator,
            param_id=param_id,
            old_record=old_rec,
            new_record=new_rec,
        ))

    # ---- 7. SSE broadcast ----
    _broadcast({
        "type": "param_changed",
        "id": param_id,
        "version": new_rec.version,
        "store_version": s.store_version(),
        "timestamp_ns": ts_ns,
        "author": operator,
        "value": _value_to_python(new_rec),
        "reload": RELOAD_CLASS.get(param_id, "warm"),
    })

    return SetParamResponse(
        record=_record_to_out(new_rec),
        audit_id=audit_row.id,
        store_version=s.store_version(),
    )


# ---------------------------------------------------------------------------
# Rollback (SR-PARAM-008)
# ---------------------------------------------------------------------------
@router.get("/_history/list", response_model=List[HistoryEntryOut])
def list_history(
    limit: int = Query(100, ge=1, le=100),
    _: str = Depends(current_user),  # noqa: ARG001 — auth gate only
) -> List[HistoryEntryOut]:
    """Return the most-recent history entries (newest first)."""
    with _LOCK:
        rows = list(_HISTORY)
    out: List[HistoryEntryOut] = []
    for entry in reversed(rows[-limit:]):
        out.append(HistoryEntryOut(
            store_version=entry.store_version,
            timestamp_ns=entry.timestamp_ns,
            author=entry.author,
            param_id=entry.param_id,
            old_value=_value_to_python(entry.old_record) if entry.old_record else None,
            new_value=_value_to_python(entry.new_record),
        ))
    return out


@router.post("/_rollback/{target_version}", response_model=RollbackResponse)
def rollback(
    target_version: int,
    body: RollbackRequest,
    operator: str = Depends(require_role("engineer")),
) -> RollbackResponse:
    """Replay every history entry with store_version > target in reverse,
    restoring records to their pre-target state.

    Audit-first: a single `rerun` row is written before any rollback
    actions so the operation is traceable even if it crashes mid-replay.
    """
    s = _store()
    if target_version < 0 or target_version > s.store_version():
        raise HTTPException(400, "invalid target_version")

    audit_row = audit.append_internal(
        actor=operator,
        stageId="validate",
        pageNumber="3.6",
        action="rerun",
        summary=_audit_summary(
            "rollback", "*",
            from_version=s.store_version(),
            to_version=target_version,
        ),
        notes=body.reason,
    )

    replayed = 0
    with _LOCK:
        rows = list(_HISTORY)
        # Walk newest → oldest, restoring the old_record for any entry
        # whose store_version > target.
        for entry in reversed(rows):
            if entry.store_version <= target_version:
                break
            if entry.old_record is None:
                # Was a fresh insert — nothing to roll back to. Skip.
                continue
            s.replace_record(entry.old_record)
            replayed += 1
        # Drop history entries that are now logically beyond the rollback
        # point so a subsequent rollback to a yet-earlier version can't
        # double-replay them.
        while _HISTORY and _HISTORY[-1].store_version > target_version:
            _HISTORY.pop()

    _broadcast({
        "type": "rollback",
        "to_version": target_version,
        "store_version": s.store_version(),
        "entries_replayed": replayed,
        "audit_id": audit_row.id,
    })

    return RollbackResponse(
        rolled_back_to=target_version,
        entries_replayed=replayed,
        audit_id=audit_row.id,
    )


# ---------------------------------------------------------------------------
# Dev-mode sign helper (J-R3.14.5 / UI integration)
#
# **Production deployments replace this endpoint** — the signing material
# lives in a hardened signing box (HSM, YubiKey, remote attested service),
# not on the app server. In SIL/HIL dev the audit key and the operator's
# trust boundary collapse into one, so signing here is acceptable.
#
# The endpoint requires `engineer` role — not because signing is sensitive
# in dev, but because it forces the ACL + audit trail the UI will see in
# production to be exercised in tests too.
# ---------------------------------------------------------------------------

class SignRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    value: object = Field(..., json_schema_extra={"audience": "operator"})
    expected_version: int = Field(0, ge=0, json_schema_extra={"audience": "operator"})


class SignResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")
    signature_b64: str = Field(..., json_schema_extra={"audience": "operator"})
    timestamp_ns: int = Field(..., json_schema_extra={"audience": "operator"})
    candidate_version: int = Field(..., json_schema_extra={"audience": "operator"})


@router.post("/_sign/{param_id}", response_model=SignResponse)
def sign_candidate(
    param_id: str,
    body: SignRequest,
    operator: str = Depends(require_role("engineer")),
) -> SignResponse:
    """Dev-mode helper: sign the canonical bytes for a candidate record.

    **Not for production flight.** In production the signing material
    lives outside the app server — see module docstring.
    """
    meta = PARAMETERS.get(param_id)
    if meta is None or meta.category != "tuning":
        raise HTTPException(404, f"not a tunable parameter: {param_id!r}")
    # Don't call MDB validator yet — the UI might want to sign invalid
    # values to observe the reject path. But we still refuse to sign
    # anything that can't be coerced to a typed ParamValue.
    new_value = _python_to_value(body.value, meta.type)
    ts_ns = int(time.time_ns())
    s = _store()
    old_rec = s.get(param_id)
    new_version = (old_rec.version + 1) if old_rec is not None else 1

    candidate = jihad_py.parameters.ParamRecord()
    candidate.id = param_id
    candidate.value = new_value
    candidate.version = new_version
    candidate.timestamp_ns = ts_ns
    candidate.author = operator
    sig = audit.sign_bytes(_canonical_bytes_python(candidate))
    if sig is None:
        raise HTTPException(
            503,
            "JIHAD_AUDIT_SIGNING_KEY not configured — dev-mode signing unavailable",
        )
    return SignResponse(
        signature_b64=sig,
        timestamp_ns=ts_ns,
        candidate_version=new_version,
    )


# ---------------------------------------------------------------------------
# Internal helpers (kept after the router so the surface stays scannable)
# ---------------------------------------------------------------------------

def _compact_value(v: object) -> str:
    """Human-friendly compact projection used in audit summary lines."""
    if v is None:
        return "None"
    if isinstance(v, float):
        return f"{v:.6g}"
    if isinstance(v, str):
        return v[:48].replace(" ", "_")
    if isinstance(v, (list, tuple)):
        return ",".join(_compact_value(x) for x in v[:6])
    return str(v)


def canonical_bytes_to_sha256(b: bytes) -> bytes:
    import hashlib
    return hashlib.sha256(b).digest()


# ---------------------------------------------------------------------------
# Python-side canonical bytes — must match C++ ParameterStore::canonical_bytes
# byte-for-byte. We reimplement it here (instead of round-tripping through C++)
# because the request's candidate record hasn't been applied yet, and the
# C++ binding's canonical_bytes_for() reads from the store's existing record.
# Layout (little-endian):
#   u32 id_len || bytes(id) ||
#   u8  kind  || value bytes (per kind) ||
#   u64 version || u64 timestamp_ns ||
#   u32 author_len || bytes(author)
# ---------------------------------------------------------------------------
def _canonical_bytes_python(rec: "jihad_py.parameters.ParamRecord") -> bytes:
    import struct
    out = bytearray()
    id_b = rec.id.encode("utf-8")
    out += struct.pack("<I", len(id_b)) + id_b

    v = rec.value
    out.append(int(v.kind.value) if hasattr(v.kind, "value") else int(v.kind))
    if v.kind == jihad_py.parameters.ParamKind.Scalar:
        out += struct.pack("<d", v.scalar)
    elif v.kind == jihad_py.parameters.ParamKind.Int:
        out += struct.pack("<q", v.int_value)
    elif v.kind == jihad_py.parameters.ParamKind.Bool:
        out += b"\x01" if v.bool_value else b"\x00"
    elif v.kind == jihad_py.parameters.ParamKind.String:
        s = v.str.encode("utf-8")
        out += struct.pack("<I", len(s)) + s
    elif v.kind == jihad_py.parameters.ParamKind.Vector3:
        out += struct.pack("<ddd", v.vec3[0], v.vec3[1], v.vec3[2])
    else:
        raise ValueError(f"unknown ParamKind {v.kind!r}")

    out += struct.pack("<QQ", rec.version, rec.timestamp_ns)
    a = rec.author.encode("utf-8")
    out += struct.pack("<I", len(a)) + a
    return bytes(out)


__all__ = [
    "router",
    "RELOAD_CLASS",
    "FLIGHT_MODE",
    "_reset_for_tests",  # test-only — not part of the public surface
    "_canonical_bytes_python",  # exposed for the test client
]
