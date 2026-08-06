"""P0.6 — Recommendation dismiss endpoint with Ed25519 audit trail.
@req SR-REC-DISMISS-001
"""
from __future__ import annotations

import hashlib
import json
import uuid
from datetime import datetime, timezone
from typing import Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from . import audit
from .auth import current_user

router = APIRouter(prefix="/api/recommendations", tags=["recommendations"])


class DismissRequest(BaseModel):
    failure_code: str = Field(..., min_length=1, max_length=128)
    rationale: str = Field("", max_length=500)


class DismissRecord(BaseModel):
    id: str
    failure_code: str
    rationale: str
    dismissed_by: str
    dismissed_at: str
    signature: Optional[str] = None


class DismissListResponse(BaseModel):
    dismissals: List[DismissRecord]


from ._store import ThreadSafeStore

_store = ThreadSafeStore()


def _reset_for_tests() -> None:
    _store.clear()


def _canonical_hash(failure_code: str, rationale: str, actor: str, ts: str) -> str:
    payload = json.dumps(
        {"failure_code": failure_code, "rationale": rationale,
         "actor": actor, "ts": ts},
        sort_keys=True, separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


@router.post("/dismiss", response_model=DismissRecord)
def dismiss_recommendation(
    body: DismissRequest, actor: str = Depends(current_user),
) -> DismissRecord:
    dismiss_id = str(uuid.uuid4())
    ts = datetime.now(timezone.utc).isoformat(timespec="seconds")

    artifact_hash = _canonical_hash(body.failure_code, body.rationale, actor, ts)
    signature = audit.sign_bytes(artifact_hash.encode("ascii"))

    record = DismissRecord(
        id=dismiss_id,
        failure_code=body.failure_code,
        rationale=body.rationale,
        dismissed_by=actor,
        dismissed_at=ts,
        signature=signature,
    )

    with _store.lock:
        _store.data[dismiss_id] = record

    audit.append_internal(
        actor=actor,
        stageId="diagnostic",
        pageNumber="dismiss",
        action="dismiss",
        summary=f"Dismissed recommendation {body.failure_code}",
        artifactHash=artifact_hash,
        notes=f"rationale={body.rationale}" if body.rationale else None,
    )

    return record


@router.get("/dismissed", response_model=DismissListResponse)
def list_dismissed(
    actor: str = Depends(current_user),  # noqa: ARG001
) -> DismissListResponse:
    with _store.lock:
        records = sorted(
            _store.data.values(), key=lambda r: r.dismissed_at, reverse=True,
        )
    return DismissListResponse(dismissals=records)


@router.delete("/dismiss/{dismiss_id}")
def revoke_dismissal(
    dismiss_id: str, actor: str = Depends(current_user),
) -> dict:
    with _store.lock:
        record = _store.data.pop(dismiss_id, None)
    if record is None:
        raise HTTPException(status_code=404, detail="dismissal not found")

    audit.append_internal(
        actor=actor,
        stageId="diagnostic",
        pageNumber="dismiss",
        action="revoke",
        summary=f"Revoked dismissal of {record.failure_code}",
        artifactHash=None,
        notes=f"dismiss_id={dismiss_id}",
    )
    return {"revoked": True}
