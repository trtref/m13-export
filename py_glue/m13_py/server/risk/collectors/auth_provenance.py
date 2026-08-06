"""Signal 5 — auth provenance."""
from __future__ import annotations
from ..aggregator import RiskSignal


def assess_auth_provenance(system_actions_24h: int = 0) -> RiskSignal:
    if system_actions_24h > 10:
        return RiskSignal(
            name="auth_provenance",
            severity=50,
            reason=f"system_actions_{system_actions_24h}",
            detail=f"{system_actions_24h} actor=system actions in last 24h — investigate provenance.",
            link="/gcs/diagnostic",
        )
    if system_actions_24h > 0:
        return RiskSignal(
            name="auth_provenance",
            severity=30,
            reason=f"system_actions_{system_actions_24h}",
            detail=f"{system_actions_24h} actor=system action(s) in last 24h.",
            link="/gcs/diagnostic",
        )
    return RiskSignal(
        name="auth_provenance",
        severity=0,
        reason="all_authenticated",
        detail="All recent actions are authenticated with named operators.",
        link="/gcs/diagnostic",
    )
