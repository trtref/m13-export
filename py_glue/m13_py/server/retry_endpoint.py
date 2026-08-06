"""R9.3.3 — Retry endpoint for the re-tune loop.
@req SR-RETRY-ENDPOINT-001
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from . import audit
from .auth import current_user

router = APIRouter(prefix="/api/design", tags=["design"])


class RetryRequest(BaseModel):
    real_frames: List[Dict[str, Any]] = Field(..., min_length=1)
    expected_frames: List[Dict[str, Any]] = Field(..., min_length=1)


class RetryAttemptResponse(BaseModel):
    attempt_number: int
    mutations_applied: List[Dict[str, Any]]
    root_cause: Optional[str]
    improved: bool
    detail: str


class RetryResponse(BaseModel):
    original_root_cause: str
    attempts: List[RetryAttemptResponse]
    final_status: str
    total_attempts: int
    infeasibility_recommendation: Optional[str]


@router.post("/retry", response_model=RetryResponse)
def retry_design(body: RetryRequest, actor: str = Depends(current_user)):
    """Run the retry loop on provided frames."""
    try:
        from .retry_orchestrator import run_retry_loop

        result = run_retry_loop(body.real_frames, body.expected_frames)
    except ImportError:
        result_dict = {
            "original_root_cause": "unknown",
            "attempts": [],
            "final_status": "not_implemented",
            "total_attempts": 0,
            "infeasibility_recommendation": "Retry orchestrator not yet available (R9.3.2)",
        }
        from types import SimpleNamespace

        result = SimpleNamespace(**result_dict, __dict__=result_dict)

    audit.append_internal(
        actor=actor,
        stageId="design",
        pageNumber="retry",
        action="retry",
        summary=f"Retry loop: {result.final_status} after {result.total_attempts} attempts",
        artifactHash="",
        notes=f"original_root_cause={result.original_root_cause}",
    )

    return RetryResponse(
        original_root_cause=result.original_root_cause,
        attempts=[
            RetryAttemptResponse(**a)
            if isinstance(a, dict)
            else RetryAttemptResponse(
                attempt_number=a.attempt_number,
                mutations_applied=a.mutations_applied,
                root_cause=a.root_cause,
                improved=a.improved,
                detail=a.detail,
            )
            for a in (result.attempts if hasattr(result, "attempts") else [])
        ],
        final_status=result.final_status,
        total_attempts=result.total_attempts,
        infeasibility_recommendation=getattr(
            result, "infeasibility_recommendation", None
        ),
    )
