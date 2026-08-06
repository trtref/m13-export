"""Server-side physics-compatibility validation for vehicle configuration.

Closes Rule #18 ("Physics-Architecture Coupling") enforcement gap on the
endpoint side. The wizard's `STABILIZATION_COMPAT` table
(`web/src/views/stage1/Page17Aerodynamics.vue:210-227`) disables
incompatible (family, stabilization_mode) combinations in the UI, but
the FastAPI endpoint `/api/runs` accepted any of the 4 modes for any
family — so a POST via curl, a wizard race condition, or a future UI
regression would bypass the filter silently and the simulator would
attach (e.g.) the C++ SpinStabilizationModel to a cruise missile,
producing a physics-broken trajectory the operator never sees as 422.

This module owns the SHARED truth table + the guard function that
`run_sim` calls before constructing the simulator. The table mirrors
the TS-side `STABILIZATION_COMPAT` map; the parity test
`py_glue/tests/test_stabilization_compat_parity.py` keeps both sides
in sync — any drift between the wizard table and this server-side
table fails CI immediately.

Why a hand-mirrored table instead of YAML codegen? The wizard table
encodes engineering judgment (artillery rockets can spin but cruise
missiles cannot, RCS thrusters are useless in dense atmosphere, etc.)
rather than data derived from another source. That judgment lives in
two languages today (TS + Python); the parity test gates the drift.
A future cleanup (J-R7.TAXONOMY-EXT) would lift the table into
`shared/schemas/vehicle_taxonomy.yaml` with codegen, but until then
this hand mirror is the minimum viable Rule #18 enforcement.

## Reframing (J-R7.34.5 — Sandbox Mode)

As of J-R7.34.5 the canonical caller of `validate_stabilization_for_family`
on the `/api/runs` path is `py_glue/m13_py/server/_warnings.py::
collect_physics_warnings`, which catches `PhysicsIncompatibleError`
and converts it into a `RunWarning` (severity 'warn') attached to
the response — the run proceeds and the operator observes the
physical consequence in Stage 4. The pre-J-R7.34 reject-on-incompat
HTTP 422 behaviour is preserved as an opt-in via
`RunRequest.strict_physics_check=True` (cert pipeline). The
`/ws/telemetry` path keeps the legacy raise behaviour because the
WebSocket protocol carries no `warnings[]` channel; see
`app.py::telemetry` for the explicit re-raise.

This module itself is intentionally policy-free: it raises on
incompat, and the upstream caller decides whether to escalate to
422 or downgrade to a warning. Do not add `if strict:` plumbing
here — Rule #15 (root-cause: the wizard kept the policy seam in
one place) + Rule #24 (extensibility: the policy lives in
`_warnings.py` so adding new modes only touches that one file).

@req SR-AER-SPIN-005 SR-DSN-SANDBOX-WARN-004 Rule #13 Rule #14 Rule #18
"""
from __future__ import annotations

from typing import Dict, FrozenSet


# Stabilization modes shipped by the C++ simulator
# (mirrors the `StabilizationMode` Literal in schemas.RunRequest:1510).
_STABILIZATION_MODES: FrozenSet[str] = frozenset(["fin", "spin", "tvc", "rcs"])

# Per-family allowed stabilization modes. KEEP IN SYNC with
# `web/src/views/stage1/Page17Aerodynamics.vue::STABILIZATION_COMPAT`.
# Engineering rationale lives in the same Page17 comment block — copy
# verbatim if you change either side.
#
# A family that's missing from this map is treated as a hard 422
# (`physics_incompatible_unknown_family`) rather than silently
# allowing all 4 modes — pre-fix, the wizard fell open
# (`disabledStabilizationModes` returned empty Set) for unknown
# families, which Rule #18 calls out as F14 ("physics-blind picker").
STABILIZATION_COMPAT: Dict[str, FrozenSet[str]] = {
    "artillery_rocket":           frozenset(["fin", "spin"]),
    "manpads":                    frozenset(["fin", "spin"]),
    "single_stage_tactical":      frozenset(["fin", "spin", "tvc"]),
    "anti_tank_atgm":             frozenset(["fin"]),
    "air_to_ground_atgm":         frozenset(["fin"]),
    "surface_to_air_atbm":        frozenset(["fin", "tvc"]),
    "surface_to_air_long_range":  frozenset(["fin", "tvc"]),
    "surface_to_air_multirole":   frozenset(["fin", "tvc"]),
    "air_to_air_short_range":     frozenset(["fin", "tvc"]),
    "air_to_air_medium_range":    frozenset(["fin", "tvc"]),
    "anti_ship_missile":          frozenset(["fin", "tvc"]),
    "anti_radiation_missile":     frozenset(["fin", "tvc"]),
    "cruise_missile":             frozenset(["fin"]),
    "loitering_munition":         frozenset(["fin"]),
    "hypersonic_glide_vehicle":   frozenset(["fin", "tvc", "rcs"]),
    "tactical_ballistic_missile": frozenset(["fin", "tvc", "rcs"]),
}


class PhysicsIncompatibleError(ValueError):
    """Raised when a (family, stabilization_mode) pair is physically nonsensical.

    The endpoint layer catches this and re-raises as `HTTPException(422)`
    with `detail.reason = 'physics_incompatible'` so the wizard can
    surface the rejection inline rather than treating it as a network
    error (which is what would happen if it leaked as a 500).
    """

    def __init__(
        self,
        *,
        family: str,
        stabilization_mode: str,
        allowed_modes: FrozenSet[str],
    ) -> None:
        self.family = family
        self.stabilization_mode = stabilization_mode
        self.allowed_modes = allowed_modes
        super().__init__(
            f"stabilization_mode={stabilization_mode!r} is incompatible with "
            f"family={family!r}. Allowed for this family: {sorted(allowed_modes)}."
        )

    def to_detail(self) -> Dict[str, object]:
        """Pydantic-friendly dict for `HTTPException(detail=...)` payload."""
        return {
            "reason": "physics_incompatible",
            "family": self.family,
            "stabilization_mode": self.stabilization_mode,
            "allowed_modes": sorted(self.allowed_modes),
            "rule": "Rule #18",
        }


def validate_stabilization_for_family(
    family: str | None,
    stabilization_mode: str,
) -> None:
    """Raise `PhysicsIncompatibleError` if (family, mode) is nonsensical.

    `family=None` skips the check — some legacy run requests (e.g.
    smoke tests using the `single_stage_tactical` preset directly) do
    not carry a wizard-authored family. We trust the preset author in
    that case and the C++ simulator's intrinsic guards.

    Unknown families (not in `STABILIZATION_COMPAT`) ALSO skip the
    check — see the rationale at the top of this module for why
    "unknown family" cannot silently allow all 4 modes; the parity
    test ensures the table covers every canonical family.
    """
    if family is None:
        return
    allowed = STABILIZATION_COMPAT.get(family)
    if allowed is None:
        # A family present in the canonical taxonomy but missing from
        # STABILIZATION_COMPAT is a Rule #18 violation by itself —
        # the parity test catches it in CI. At runtime, we fail-loud
        # rather than silently allowing every mode (F14 fault class).
        raise PhysicsIncompatibleError(
            family=family,
            stabilization_mode=stabilization_mode,
            allowed_modes=frozenset(),
        )
    if stabilization_mode not in allowed:
        raise PhysicsIncompatibleError(
            family=family,
            stabilization_mode=stabilization_mode,
            allowed_modes=allowed,
        )
