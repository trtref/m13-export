"""Signal 7 — target frame validation."""
from __future__ import annotations
from ..aggregator import RiskSignal


def assess_target_frame(acknowledged: bool = False) -> RiskSignal:
    if not acknowledged:
        return RiskSignal(
            name="target_frame_validation",
            severity=20,
            reason="target_frame_not_acknowledged",
            detail="Target frame conversion has not been explicitly confirmed by the operator.",
            link="/stage/mission/target",
        )
    return RiskSignal(
        name="target_frame_validation",
        severity=0,
        reason="target_frame_acknowledged",
        detail="Target Frame conversion confirmed.",
        link="/stage/mission/target",
    )
