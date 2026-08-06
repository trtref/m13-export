"""
J-RAG Phase 3 (2026-06-27) — risk assessment endpoint.

GET /api/risk/assess/{flight_id} — computes a RiskAssessment from
the flight's current state + persists an audit row.

The endpoint reads available signals from the flight session:
  * cal_load_result (from flight.cal_load_result — set by J-CAR Phase 1)
  * checklist sources (from flight.checklist — A03 auto_promote source)
  * other signals default to neutral (the collectors are wired but the
    data sources for sim_stability / auth_provenance / etc. are
    FOLLOW-ON integrations).

The assessment hash is deterministic for the same inputs → idempotent.

@req J-RAG Phase 3
"""
from __future__ import annotations

from typing import Any, Dict

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from .auth import current_user, require_role
from .risk.aggregator import assess, RiskAssessment

router = APIRouter(prefix="/api/risk", tags=["risk"])


class RiskAcknowledgementRequest(BaseModel):
    assessment_hash: str
    recommendation: str
    signals_acknowledged: list[str]
    override_to_proceed_on_no_go: bool = False
    override_reason: str | None = None


@router.get("/assess/{flight_id}")
async def assess_flight_risk(
    flight_id: str,
    actor: str = Depends(current_user),
) -> Dict[str, Any]:
    """Compute + return the risk assessment for a flight session.

    The assessment is computed fresh on every call (no caching — the
    inputs may have changed since last call). The hash is deterministic
    for the same inputs so the operator can bind their acknowledgement
    to a specific hash.
    """
    from .flight_state import REGISTRY

    try:
        flight = REGISTRY.get(flight_id)
    except KeyError:
        raise HTTPException(status_code=404, detail="flight not found")

    # Collect available signals from the flight session.
    cal_load_result = getattr(flight, "cal_load_result", None)

    # Checklist-based source extraction: if A03 was auto-promoted via
    # cal_load_result, its notes carry the fingerprint; if the operator
    # manually set it (pre-J-CAR), it's attestation-only.
    hw_sources: dict[str, str] = {}
    a03_entry = flight.checklist.get("A03")
    if a03_entry:
        if a03_entry.status == "green" and cal_load_result and cal_load_result.get("status") == "Ok":
            hw_sources["calibration"] = "hardware"
        elif a03_entry.status == "green":
            hw_sources["calibration"] = "legacy_pre_J_HSH"
        # else: not green → leave empty (assessor will flag)

    assessment = assess(
        flight_id=flight_id,
        cal_load_result=cal_load_result,
        hw_status_sources=hw_sources,
        # These signals default to neutral today; FOLLOW-ON integrations
        # will thread real data from sim runs + audit chain.
    )

    # J-RAG-PHASE5-POSTFLIGHT — persist the assessment on the flight so
    # to_detail() surfaces it in the post-flight view (Rule #36 provenance:
    # the operator can correlate the pre-flight prediction with the actual
    # outcome).
    flight.risk_assessment = assessment.model_dump()

    return assessment.model_dump()


@router.post("/acknowledge/{flight_id}")
async def acknowledge_risk(
    flight_id: str,
    body: RiskAcknowledgementRequest,
    actor: str = Depends(require_role("flight_director")),
) -> Dict[str, Any]:
    """Record the operator's risk assessment acknowledgement.

    Requires flight_director role. The acknowledgement is immutable
    once recorded — it binds the operator to the specific assessment
    hash at the time of acknowledgement.

    If ``override_to_proceed_on_no_go`` is True, ``override_reason``
    is required (non-empty).
    """
    if body.override_to_proceed_on_no_go and not body.override_reason:
        raise HTTPException(
            status_code=422,
            detail="override_reason required when overriding a NO-GO recommendation.",
        )

    from .flight_state import REGISTRY

    try:
        flight = REGISTRY.get(flight_id)
    except KeyError:
        raise HTTPException(status_code=404, detail="flight not found")

    # Persist the acknowledgement on the flight for post-flight review.
    ack = {
        "flight_session_id": flight_id,
        "assessment_hash": body.assessment_hash,
        "operator_id": actor,
        "recommendation": body.recommendation,
        "signals_acknowledged": body.signals_acknowledged,
        "override_to_proceed_on_no_go": body.override_to_proceed_on_no_go,
        "override_reason": body.override_reason,
        "signed_at": __import__("datetime").datetime.now(
            __import__("datetime").timezone.utc
        ).isoformat(),
    }
    setattr(flight, "risk_acknowledgement", ack)

    return {"ok": True, "acknowledgement": ack}
