"""
J-HIL Phase 3 (2026-06-27) — rehearsal control endpoints.

POST /api/rehearsal/start          — start a rehearsal session
POST /api/rehearsal/{sid}/inject   — inject a fault
POST /api/rehearsal/{sid}/finish   — finish + log
GET  /api/rehearsal/log            — per-operator rehearsal log
GET  /api/rehearsal/scenarios      — curated scenario catalogue
GET  /api/rehearsal/commissioning  — commissioning status

@req J-HIL Phase 3
"""
from __future__ import annotations

from typing import Any, Dict, List, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from .auth import current_user, require_role
from . import rehearsal_service

router = APIRouter(prefix="/api/rehearsal", tags=["rehearsal"])


class StartRequest(BaseModel):
    scenario_id: str = Field(..., description="Scenario ID from the catalogue.")


class InjectRequest(BaseModel):
    fault_knob: str = Field(..., description="Fault knob name (e.g. 'stuck_servo_ch2').")


class FinishRequest(BaseModel):
    outcome: Literal["success", "cancelled", "failed"]
    operator_notes: str = ""


@router.get("/scenarios")
async def list_scenarios(
    _: str = Depends(current_user),
) -> List[Dict[str, Any]]:
    """List the curated rehearsal scenario catalogue."""
    return [
        {
            "scenario_id": s.scenario_id,
            "label": s.label,
            "description": s.description,
            "cal_boot_status": s.cal_boot_status,
        }
        for s in rehearsal_service.SCENARIOS.values()
    ]


@router.post("/start")
async def start(
    body: StartRequest,
    actor: str = Depends(require_role("engineer", "flight_director")),
) -> Dict[str, Any]:
    """Start a rehearsal session. Creates a flight + emits CAL receipt."""
    try:
        session = rehearsal_service.start_rehearsal(actor, body.scenario_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    return session.to_dict()


@router.post("/{session_id}/inject")
async def inject_fault(
    session_id: str,
    body: InjectRequest,
    actor: str = Depends(require_role("engineer", "flight_director")),
) -> Dict[str, Any]:
    try:
        return rehearsal_service.inject_fault(session_id, body.fault_knob)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@router.post("/{session_id}/finish")
async def finish(
    session_id: str,
    body: FinishRequest,
    actor: str = Depends(require_role("engineer", "flight_director")),
) -> Dict[str, Any]:
    try:
        session = rehearsal_service.finish_rehearsal(
            session_id, body.outcome, body.operator_notes,
        )
        return session.to_dict()
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@router.get("/log")
async def get_log(
    operator_id: str | None = None,
    _: str = Depends(current_user),
) -> List[Dict[str, Any]]:
    """Return the rehearsal log, optionally filtered by operator."""
    return rehearsal_service.get_log(operator_id)


@router.get("/commissioning")
async def get_commissioning(
    actor: str = Depends(current_user),
) -> Dict[str, Any]:
    """Return commissioning status for the current operator."""
    return rehearsal_service.check_commissioning(actor)
