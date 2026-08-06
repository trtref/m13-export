"""Signal 4 — GNC controller class."""
from __future__ import annotations
from ..aggregator import RiskSignal

# Controllers that require offline stability proof (gain table / DARE).
_ADVANCED_CONTROLLERS = frozenset({"lqr", "linear_mpc", "nonlinear_mpc", "hinf", "smc"})
# Controllers with bounded analytic stability (no offline proof needed).
_STANDARD_CONTROLLERS = frozenset({"pid", "pid_cascade", "three_loop", "indi", "adaptive_l1", "passthrough", ""})


def assess_gnc_controller(controller_class: str = "") -> RiskSignal:
    cls = controller_class.lower().strip()
    if cls in _ADVANCED_CONTROLLERS:
        return RiskSignal(
            name="gnc_controller_class",
            severity=40,
            reason=f"advanced_controller_{cls}",
            detail=f"Controller '{cls}' requires offline stability proof (gain table / DARE). Verify the proof is current.",
            link="/stage/gnc/control",
        )
    return RiskSignal(
        name="gnc_controller_class",
        severity=0,
        reason=f"standard_controller_{cls or 'none'}",
        detail=f"Controller '{cls or 'none'}' has bounded analytic stability.",
        link="/stage/gnc/control",
    )
