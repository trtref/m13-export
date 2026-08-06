"""
J-RAG Phase 1 (2026-06-27) — Risk model + aggregator service.

Defines:
  * ``RiskSignal`` — one signal's contribution (severity 0–100 +
    reason + deep-link).
  * ``RiskAssessment`` — the aggregate of 8 signals → recommendation
    (GO / CONDITIONAL / NO-GO) + numeric risk index.
  * ``assess(flight_session) -> RiskAssessment`` — the aggregator
    that walks all 8 collectors.

The aggregation rule is deliberately pessimistic:
``risk_index = max(per_signal_severity)`` — one NO-GO signal drives
the entire score. This is the operator-perspective lens: the operator
should not average away a single critical risk.

Recommendation thresholds:
  0–24:  GO
  25–59: CONDITIONAL (operator must acknowledge each CONDITIONAL signal)
  60+:   NO-GO (operator can override only with explicit
         flight_director role + reason)

@req J-RAG Phase 1
@req HARDWARE_STAGE6_AUDIT §58
"""
from __future__ import annotations

import hashlib
import json
from typing import Any, List, Literal, Optional

from pydantic import BaseModel, Field


class RiskSignal(BaseModel):
    """One signal's contribution to the aggregate risk assessment."""

    name: str = Field(..., description="Signal name (e.g. 'cal_pipeline_status').")
    severity: int = Field(
        ...,
        ge=0,
        le=100,
        description="Risk severity 0–100. 0 = no risk; 100 = blocking.",
    )
    reason: str = Field(
        "",
        description="Short machine-readable reason code (e.g. 'cal_status_SignatureUnverified').",
    )
    detail: str = Field(
        "",
        description="Human-readable explanation for the operator.",
    )
    link: str = Field(
        "",
        description="Deep-link to the source view (e.g. '/stage/calibration').",
    )


class RiskAssessment(BaseModel):
    """Aggregate risk assessment for one flight session."""

    flight_id: str
    signals: List[RiskSignal] = Field(default_factory=list)
    risk_index: int = Field(
        0,
        ge=0,
        le=100,
        description="Aggregate risk = max(per_signal.severity).",
    )
    recommendation: Literal["GO", "CONDITIONAL", "NO-GO"] = "GO"
    assessed_at: str = ""

    def assessment_hash(self) -> str:
        """SHA-256 of the canonical JSON — used for ack binding."""
        raw = json.dumps(
            self.model_dump(by_alias=True, exclude={"assessed_at"}),
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
        return hashlib.sha256(raw).hexdigest()


def _recommendation_for(index: int) -> Literal["GO", "CONDITIONAL", "NO-GO"]:
    """Map a numeric risk index to a categorical recommendation."""
    if index >= 60:
        return "NO-GO"
    if index >= 25:
        return "CONDITIONAL"
    return "GO"


def assess(
    flight_id: str,
    cal_load_result: Optional[dict[str, Any]] = None,
    hw_status_sources: Optional[dict[str, str]] = None,
    sim_hit_margin_m: Optional[float] = None,
    sim_divergent: bool = False,
    gnc_controller_class: str = "",
    auth_system_actions_24h: int = 0,
    launcher_reach_status: str = "wired",
    target_frame_acknowledged: bool = False,
    external_context_red: bool = False,
) -> RiskAssessment:
    """Compute a RiskAssessment from the available signals.

    Each parameter maps to one of the 8 signal collectors. Parameters
    not provided default to a neutral state (severity 0 or the
    safest value). The aggregator is deterministic: same inputs →
    same hash.

    Parameters:
        flight_id: The flight session ID.
        cal_load_result: J-CAR CalLoadResultFrame dict (or None).
        hw_status_sources: Map of probe_name → source ('hardware'/'synthetic'/'legacy_pre_J_HSH').
        sim_hit_margin_m: Miss distance from last sim run (or None).
        sim_divergent: True if the sim diverged (NaN, blow-up).
        gnc_controller_class: Controller class name ('pid'/'lqr'/'mpc'/...).
        auth_system_actions_24h: Count of actor=system audit rows in last 24h.
        launcher_reach_status: 'wired' / 'wired_partial' / 'unwired'.
        target_frame_acknowledged: Whether operator confirmed target frame.
        external_context_red: True if any external signal is red.

    Returns:
        RiskAssessment with 8 signals + aggregate recommendation.
    """
    from .collectors.cal_pipeline import assess_cal_pipeline
    from .collectors.mock_coverage import assess_mock_coverage
    from .collectors.sim_stability import assess_sim_stability
    from .collectors.gnc_controller import assess_gnc_controller
    from .collectors.auth_provenance import assess_auth_provenance
    from .collectors.launcher_reach import assess_launcher_reach
    from .collectors.target_frame import assess_target_frame
    from .collectors.external_context import assess_external_context

    signals: List[RiskSignal] = []

    # Signal 1 — sim stability
    signals.append(
        assess_sim_stability(
            divergent=sim_divergent,
            hit_margin_m=sim_hit_margin_m,
        )
    )

    # Signal 2 — mock coverage residual
    signals.append(
        assess_mock_coverage(
            sources=hw_status_sources or {},
        )
    )

    # Signal 3 — CAL pipeline status
    signals.append(
        assess_cal_pipeline(
            receipt=cal_load_result,
        )
    )

    # Signal 4 — GNC controller class
    signals.append(
        assess_gnc_controller(
            controller_class=gnc_controller_class,
        )
    )

    # Signal 5 — auth provenance
    signals.append(
        assess_auth_provenance(
            system_actions_24h=auth_system_actions_24h,
        )
    )

    # Signal 6 — launcher reach
    signals.append(
        assess_launcher_reach(
            status=launcher_reach_status,
        )
    )

    # Signal 7 — target frame validation
    signals.append(
        assess_target_frame(
            acknowledged=target_frame_acknowledged,
        )
    )

    # Signal 8 — external operational context
    signals.append(
        assess_external_context(
            any_red=external_context_red,
        )
    )

    risk_index = max(s.severity for s in signals) if signals else 0
    recommendation = _recommendation_for(risk_index)

    from datetime import datetime, timezone

    return RiskAssessment(
        flight_id=flight_id,
        signals=signals,
        risk_index=risk_index,
        recommendation=recommendation,
        assessed_at=datetime.now(timezone.utc).isoformat(),
    )
