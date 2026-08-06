"""Signal 8 — external operational context (stub)."""
from __future__ import annotations
from ..aggregator import RiskSignal


def assess_external_context(any_red: bool = False) -> RiskSignal:
    if any_red:
        return RiskSignal(
            name="external_operational_context",
            severity=50,
            reason="external_red",
            detail="At least one external operational signal (weather/range/radio-link) is red.",
            link="/gcs/range",
        )
    return RiskSignal(
        name="external_operational_context",
        severity=0,
        reason="external_green",
        detail="All external operational signals green (or stub-default green).",
        link="/gcs/range",
    )
