"""J-R4.0.6 — Playground control-mode endpoint.

Exposes ``POST /api/playground/mode`` so an operator can switch the
sim's authority allocation (Auto / Manual / Hybrid) with an audit row
recorded against the change. The endpoint is intentionally separate
from the live ``/ws/telemetry`` mode-switch path:

  * ``POST /api/playground/mode``  — pre-flight / session-wide setting
    (audit-logged, requires an authenticated operator).
  * ``/ws/telemetry`` ``{type: "mode", ...}`` — in-flight live nudge
    (cheap, no audit row, no auth beyond the WS handshake).

The persisted mode is exposed via ``GET /api/playground/mode`` so the UI
can surface a sticky badge regardless of which path mutated it last.

@req SR-UX-061 mode switch persists, audit row written
@req SR-DEP-001 audit chain — backend-first state mutation
"""
from __future__ import annotations

import threading
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from . import audit
from .auth import current_user, require_role


router = APIRouter(prefix="/api/playground", tags=["playground"])


# ---------------------------------------------------------------------------
# In-memory store
# ---------------------------------------------------------------------------

_VALID_MODES = ("Auto", "Manual", "Hybrid")
_MODE: str = "Auto"
_MODE_LOCK = threading.Lock()
_LAST_AUDIT_ENTRY_ID: Optional[str] = None
_LAST_ACTOR: Optional[str] = None


# ---------------------------------------------------------------------------
# Schemas
# ---------------------------------------------------------------------------


class PlaygroundModeRequest(BaseModel):
    """Body of ``POST /api/playground/mode``."""
    mode: str = Field(
        ...,
        description="One of Auto, Manual, Hybrid.",
    )


class PlaygroundModeResponse(BaseModel):
    """Read model for the playground control-mode state."""
    mode: str
    last_audit_entry_id: Optional[str] = None  # mirrors audit.AuditEntry.id
    last_actor: Optional[str] = None


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------


@router.get("/mode", response_model=PlaygroundModeResponse)
def get_mode(_: str = Depends(current_user)) -> PlaygroundModeResponse:
    """Return the persisted control mode + last-write metadata."""
    with _MODE_LOCK:
        return PlaygroundModeResponse(
            mode=_MODE,
            last_audit_entry_id=_LAST_AUDIT_ENTRY_ID,
            last_actor=_LAST_ACTOR,
        )


@router.post("/mode", response_model=PlaygroundModeResponse)
def set_mode(
    body: PlaygroundModeRequest,
    actor: str = Depends(require_role("engineer", "operator", "flight_director")),
) -> PlaygroundModeResponse:
    """Switch the persisted control mode.

    Audit row is appended **before** the in-memory state mutation
    (Rule #3 — backend-first). On invalid input, no audit row is
    written and the persisted mode is unchanged.
    """
    global _MODE, _LAST_AUDIT_ENTRY_ID, _LAST_ACTOR

    if body.mode not in _VALID_MODES:
        raise HTTPException(
            status_code=422,
            detail=f"unknown mode {body.mode!r}; expected one of {_VALID_MODES}",
        )

    with _MODE_LOCK:
        prev = _MODE
        # No-op switch is still audited so the chain captures operator
        # intent (e.g. confirming Auto before launch). The summary makes
        # the no-op case explicit.
        if prev == body.mode:
            summary = f"playground.mode confirmed: {body.mode}"
        else:
            summary = f"playground.mode {prev} → {body.mode}"

        entry = audit.append_internal(
            actor=actor,
            stageId="simulate",
            pageNumber="4.0",
            action="edit",
            summary=summary,
        )
        # Mutate state only after the audit row is committed.
        _MODE = body.mode
        _LAST_AUDIT_ENTRY_ID = entry.id
        _LAST_ACTOR = actor

        return PlaygroundModeResponse(
            mode=_MODE,
            last_audit_entry_id=_LAST_AUDIT_ENTRY_ID,
            last_actor=_LAST_ACTOR,
        )


# ---------------------------------------------------------------------------
# Test hooks
# ---------------------------------------------------------------------------


def _reset_for_tests() -> None:
    """Clear in-memory state. Used by pytest fixtures only."""
    global _MODE, _LAST_AUDIT_ENTRY_ID, _LAST_ACTOR
    with _MODE_LOCK:
        _MODE = "Auto"
        _LAST_AUDIT_ENTRY_ID = None
        _LAST_ACTOR = None


def current_mode() -> str:
    """Programmatic accessor for other server modules (e.g. WS handler)."""
    with _MODE_LOCK:
        return _MODE
