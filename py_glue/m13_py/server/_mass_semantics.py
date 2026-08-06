"""Canonical, explicit mass/CG semantics shared by every vehicle path.

The number of stage records never determines their meaning.  A catalog or
signed draft declares one of two meanings instead:

* ``component_stack``: each record is a physical stage and remaining records
  are additive;
* ``configuration_snapshots``: each record is the complete vehicle at a
  successive flight phase and the records are mutually exclusive.
"""
from __future__ import annotations

import math
from typing import Any, Mapping, Optional


CONFIGURATION_SNAPSHOTS = "configuration_snapshots"
COMPONENT_STACK = "component_stack"
VALID_STAGE_MASS_SEMANTICS = frozenset(
    {COMPONENT_STACK, CONFIGURATION_SNAPSHOTS}
)


def normalize_stage_mass_semantics(
    value: Any,
    *,
    stage_count: int,
    source: str,
) -> str:
    """Validate a declared interpretation; never infer it from record count."""
    if value is None:
        if stage_count > 1:
            raise ValueError(
                f"{source}: multi-stage data must declare "
                "stage_mass_semantics explicitly"
            )
        return COMPONENT_STACK
    if not isinstance(value, str) or value not in VALID_STAGE_MASS_SEMANTICS:
        allowed = ", ".join(sorted(VALID_STAGE_MASS_SEMANTICS))
        raise ValueError(
            f"{source}: stage_mass_semantics must be one of {allowed}; "
            f"got {value!r}"
        )
    if value == CONFIGURATION_SNAPSHOTS and stage_count < 2:
        raise ValueError(
            f"{source}: configuration_snapshots requires at least two records"
        )
    return value


def uses_configuration_snapshots(stage_mass_semantics: str) -> bool:
    """Return whether records are full configurations, rejecting typos."""
    if stage_mass_semantics not in VALID_STAGE_MASS_SEMANTICS:
        raise ValueError(
            f"invalid stage_mass_semantics {stage_mass_semantics!r}"
        )
    return stage_mass_semantics == CONFIGURATION_SNAPSHOTS


def validate_snapshot_mass_order(
    stages: list[Mapping[str, Any]],
    *,
    semantics: str,
    source: str,
) -> None:
    """Reject a snapshot sequence whose separation would create mass."""
    if not uses_configuration_snapshots(semantics):
        return
    for index, (current, following) in enumerate(zip(stages, stages[1:])):
        current_dry = float(current["mass_dry_kg"])
        next_wet = float(following["mass_dry_kg"]) + float(
            following.get("mass_propellant_kg", 0.0)
        )
        if not math.isfinite(current_dry) or not math.isfinite(next_wet):
            raise ValueError(f"{source}: stage masses must be finite")
        if current_dry + 1e-9 < next_wet:
            raise ValueError(
                f"{source}: configuration snapshot {index + 1} dry mass "
                f"({current_dry:g} kg) is smaller than snapshot "
                f"{index + 2} wet mass ({next_wet:g} kg); separation would "
                "increase vehicle mass"
            )


def _axial(value: Any) -> Optional[float]:
    if not isinstance(value, (list, tuple)) or not value:
        return None
    head = value[0]
    if isinstance(head, bool) or not isinstance(head, (int, float)):
        return None
    result = float(head)
    return result if math.isfinite(result) else None


def resolve_full_cg_x(
    mass: Mapping[str, Any],
    *,
    fallback_dry_cg_x_m: float,
) -> float:
    """Resolve full-vehicle CG without confusing it with propellant CG.

    Precedence is explicit full-state truth, then a mass-weighted derivation
    from the propellant centroid, then the dry CG for legacy single-CG data.
    """
    explicit = _axial(mass.get("cg_full_body_m"))
    if explicit is not None:
        return explicit

    propellant_cg = _axial(mass.get("cg_propellant_body_m"))
    dry_mass_raw = mass.get("mass_dry_kg")
    prop_mass_raw = mass.get("mass_propellant_kg", mass.get("propellant_mass_kg"))
    if (
        propellant_cg is not None
        and isinstance(dry_mass_raw, (int, float))
        and not isinstance(dry_mass_raw, bool)
        and isinstance(prop_mass_raw, (int, float))
        and not isinstance(prop_mass_raw, bool)
    ):
        dry_mass = float(dry_mass_raw)
        prop_mass = float(prop_mass_raw)
        total_mass = dry_mass + prop_mass
        if (
            math.isfinite(dry_mass)
            and math.isfinite(prop_mass)
            and dry_mass >= 0.0
            and prop_mass >= 0.0
            and total_mass > 0.0
        ):
            return (
                dry_mass * fallback_dry_cg_x_m + prop_mass * propellant_cg
            ) / total_mass

    return float(fallback_dry_cg_x_m)
