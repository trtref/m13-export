"""Mission-owned launcher configuration readiness.

Draft persistence deliberately accepts an incomplete ``launch_mode`` while the
operator is editing Page 2.3.  Operational consumers and the sign gate are
stricter: every selected launcher except ``free_body`` must carry its own
configuration mapping.  In particular, reference-trajectory generation needs
the authored rail geometry and must never fall back to the vehicle catalog.

Keeping these checks here prevents the sign gate and the trajectory generator
from drifting into two different definitions of "ready".
"""
from __future__ import annotations

import math
from typing import Any, Mapping, Optional


def _finite_number(value: Any) -> Optional[float]:
    if isinstance(value, bool):
        return None
    try:
        result = float(value)
    except (TypeError, ValueError):
        return None
    return result if math.isfinite(result) else None


def mission_owned_launcher_config_error(
    launcher_type: str,
    launcher_config: Any,
) -> Optional[str]:
    """Return the first operational-readiness error, or ``None``.

    The per-archetype schema validator remains authoritative for allowed keys
    and individual bounds.  This helper adds the cross-field/ownership
    invariants needed by operational trajectory generation.
    """

    if launcher_type == "free_body":
        return None
    if not isinstance(launcher_config, Mapping):
        return (
            "operational trajectory generation requires the selected "
            "launcher's mission-owned launcher_config; the rocket catalog "
            "is not a fallback source"
        )
    if launcher_type != "rail":
        return None

    rail_length_m = _finite_number(launcher_config.get("rail_length_m"))
    effective_length_m = _finite_number(
        launcher_config.get("rail_effective_length_m")
    )
    if rail_length_m is None or effective_length_m is None:
        return (
            "rail trajectory generation requires finite mission-owned "
            "rail_length_m and rail_effective_length_m"
        )
    if rail_length_m <= 0.0 or effective_length_m <= 0.0:
        return (
            "rail_effective_length_m must be positive and must not "
            "exceed rail_length_m"
        )
    if effective_length_m > rail_length_m:
        return (
            "rail_effective_length_m must be positive and must not "
            "exceed rail_length_m"
        )

    transition_raw = launcher_config.get("support_transition_length_m", 0.0)
    transition_length_m = _finite_number(transition_raw)
    if transition_length_m is None:
        return "support_transition_length_m must be finite"
    if transition_length_m < 0.0 or transition_length_m > effective_length_m:
        return (
            "support_transition_length_m must be within the effective "
            "rail length"
        )
    if transition_length_m == 0.0:
        return None

    support_station_m = _finite_number(
        launcher_config.get("support_station_from_nose_m")
    )
    tip_off_s = _finite_number(launcher_config.get("tip_off_time_constant_s"))
    if support_station_m is None or tip_off_s is None:
        return (
            "distributed rail support requires mission-owned "
            "support_station_from_nose_m and tip_off_time_constant_s"
        )
    if support_station_m <= 0.0 or tip_off_s != 0.0:
        return (
            "distributed rail support requires a positive support station "
            "and tip_off_time_constant_s=0"
        )
    return None
