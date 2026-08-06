"""Signal 1 — sim stability."""
from __future__ import annotations
from typing import Optional
from ..aggregator import RiskSignal


def assess_sim_stability(
    divergent: bool = False,
    hit_margin_m: Optional[float] = None,
) -> RiskSignal:
    if divergent:
        return RiskSignal(
            name="sim_stability",
            severity=100,
            reason="sim_divergent",
            detail="Last simulation run diverged (NaN, blow-up, or runaway trajectory).",
            link="/stage/simulate",
        )
    if hit_margin_m is not None and hit_margin_m < 10.0:
        return RiskSignal(
            name="sim_stability",
            severity=60,
            reason=f"hit_margin_{hit_margin_m:.1f}m",
            detail=f"Sim hit margin {hit_margin_m:.1f} m < 10 m threshold — marginal stability.",
            link="/stage/simulate",
        )
    return RiskSignal(
        name="sim_stability",
        severity=0,
        reason="stable",
        detail="Last simulation run stable + hit margin adequate.",
        link="/stage/simulate",
    )
