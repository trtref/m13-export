"""J-R7.RULE74.1 — Cross-Field Invariant Discipline (Rule #74).

Shared predicates used by ``@model_validator`` decorators across the
Pydantic models that compose a VehicleDraft. Each predicate is:

  * **Pure** — no I/O, no module-level state — so it can be unit-tested
    in isolation and called from both server-side validators and
    frontend mirrors (J-R7.RULE74.3 frontend-validation follow-up).
  * **Single-purpose** — one invariant per function. A model_validator
    that needs to enforce N invariants calls N predicates and aggregates
    the failures into a single ValidationError.
  * **Idempotent** — same inputs ⇒ same boolean result (Rule #20
    determinism).
  * **Numeric-tolerant** — comparisons that may be vulnerable to
    floating-point drift apply a small epsilon (``_EPS_M``) where
    appropriate; the predicates state the unit in the function name.

The CI gate ``tools/check_cross_field_invariants.py`` reads
``docs/system/CROSS_FIELD_INVARIANTS.yaml`` and verifies that every
registered invariant has a matching predicate here and a matching
``@model_validator`` somewhere in the server. The 4 founding invariants
shipped in J-R7.RULE74.1 are the catastrophic baseline; the wider sweep
adds the remaining 7+ deferred entries in J-R7.RULE74.2.

@req SR-DSN-CROSS-FIELD-INVARIANT-001 Rule #74
"""
from __future__ import annotations

from typing import Iterable, Optional

# Numeric epsilon for length comparisons (m). A 0.5 mm tolerance is
# tighter than the catalog grid resolution (1 mm) but loose enough that
# operator-typed values like ``cg=length`` (which round-trips through
# float JSON) don't reject on the last bit of mantissa noise.
_EPS_M = 5e-4

# Propulsion kinds that REQUIRE a positive propellant mass. Anything
# outside this set must report ``propellant_mass_kg == 0``. The two
# sets are mutually exclusive — Rule #74 invariant #4 enforces the
# bi-conditional.
POWERED_KINDS: frozenset[str] = frozenset({"solid", "liquid", "hybrid"})
UNPOWERED_KINDS: frozenset[str] = frozenset({
    "passive_glide",
    "warhead",  # warhead-only stages are mass-only events, no thrust
    "coast",
    "fairing",
    "drop_tank",
})


# ---------------------------------------------------------------------------
# Invariant #1 — CG must be inside the rocket body.
# ---------------------------------------------------------------------------
def cg_within_frame(cg_x_m: float, frame_length_m: float) -> bool:
    """``True`` iff the longitudinal CG lies within the body envelope.

    The CG is measured from the nose tip in the body frame (origin at
    nose, +X aft). A CG outside ``[0, length]`` is geometrically
    impossible — the operator either typed an absurd value or
    confused units (e.g. typed ``2300`` mm in a metres field).

    Pre-J-R7.RULE74.1 the Pydantic schema admitted ``cg_x_m ∈ [0, ∞)``
    and ``frame.length_m ∈ [0.05, 50]`` independently, so a
    ``cg=10`` on a ``length=1`` rocket passed every per-field check
    and reached the Barrowman + EKF where it produced nonsense.

    The strict ``<=`` (vs ``<``) lets the operator place the CG
    exactly at the tail (a known edge case for static-margin design),
    with ``_EPS_M`` cushion for JSON round-trip floating-point noise.
    """
    if not (frame_length_m > 0.0):
        return False  # degenerate body
    return 0.0 - _EPS_M <= cg_x_m <= frame_length_m + _EPS_M


# ---------------------------------------------------------------------------
# Invariant #2 — Wall thickness MUST be strictly less than body radius.
# ---------------------------------------------------------------------------
def wall_under_radius(wall_thickness_mm: float, diameter_m: float) -> bool:
    """``True`` iff the tube wall leaves a non-zero inner cavity.

    ``wall < radius`` ⇔ inner cavity exists for the propellant grain
    (or the empty volume for a liquid tank). ``wall == radius`` is
    the catastrophic edge case: the wall consumes the entire body,
    leaving zero inner volume, so any propellant mass declared on
    the same stage is geometrically impossible.

    Closes the ``structural_model.cpp:73`` off-by-one:
    ``if (wall_thickness_m > tube_outer_radius_m)`` admitted equality.
    Per Rule #74 the Pydantic boundary rejects strictly so the C++
    layer never sees a degenerate pair.

    Unit conversion: the Pydantic schema stores wall in mm and
    diameter in m (the wizard convention from Page 1.2), so the
    predicate converts both to metres before comparing.
    """
    if not (diameter_m > 0.0):
        return False  # degenerate frame
    wall_m = wall_thickness_mm / 1000.0
    radius_m = diameter_m / 2.0
    return wall_m < radius_m - _EPS_M


# ---------------------------------------------------------------------------
# Invariant #3 — Payload mass must not exceed total wet mass.
# ---------------------------------------------------------------------------
def payload_within_wet_mass(
    payload_mass_kg: Optional[float],
    wet_mass_kg: float,
) -> bool:
    """``True`` iff the payload mass is a physically sensible share of
    the wet mass.

    A payload heavier than the total vehicle wet mass means the
    operator either confused units (typed ``100000 kg`` for the
    ``100 g`` warhead of a hand-launched UAV) or interpreted
    ``payload_mass_kg`` as the rocket's gross mass (which is the
    wet_mass + payload sum, NOT the payload alone). Either way the
    Barrowman / TVC sizing collapses if the payload swamps the
    wet mass.

    ``None`` payload (unset) is treated as zero — the legacy bit-
    exact path. Equality (``payload == wet_mass``) is admitted: a
    1-kg payload on a 1-kg dry vehicle with zero propellant is
    weird but not impossible (it's a paperweight).
    """
    if payload_mass_kg is None:
        return True
    if not (wet_mass_kg > 0.0):
        return False
    return 0.0 <= payload_mass_kg <= wet_mass_kg


# ---------------------------------------------------------------------------
# Invariant #4 — Propellant mass and propulsion kind must be consistent.
# ---------------------------------------------------------------------------
def propellant_kind_consistent(
    kind: Optional[str],
    propellant_mass_kg: Optional[float],
) -> bool:
    """``True`` iff the propellant mass agrees with the propulsion kind.

    The bi-conditional contract:
      * kind ∈ POWERED_KINDS  ⇔  propellant_mass_kg > 0
      * kind ∈ UNPOWERED_KINDS ⇔  propellant_mass_kg == 0

    A passive-glide / warhead / coast / fairing / drop-tank stage
    declaring positive propellant is internally inconsistent — the
    catalog YAML can drift this way after a copy-paste edit, and
    pre-J-R7.RULE74.1 Pydantic accepted it because each field was
    individually valid. The simulator then either ignored the
    propellant (catalog path) or burned it without thrust (override
    path), producing nonsense.

    Both ``None`` values flow through as "skip the check" — the
    upstream model may legitimately leave the propulsion blob
    unspecified on a draft-in-progress stage. The CI gate enforces
    that authored stages set both.
    """
    if kind is None or propellant_mass_kg is None:
        return True
    powered_expected = kind in POWERED_KINDS
    if powered_expected:
        return propellant_mass_kg > 0.0
    # Unpowered kinds: propellant must be zero. Treat tiny float
    # round-trip noise as zero.
    return abs(propellant_mass_kg) < 1e-9


# ---------------------------------------------------------------------------
# Invariant #5 — Declared propellant mass must match the thrust curve's
# integrated mdot (F-3 closure: J-F3.PROPELLANT-THRUST-CURVE).
# ---------------------------------------------------------------------------
def propellant_mass_consistent_with_burned(
    propellant_mass_kg: Optional[float],
    burned_mass_kg: Optional[float],
    tol_pct: float = 3.0,
) -> bool:
    """``True`` iff the declared propellant mass agrees with the mass
    actually burned by the stage's thrust curve, within ``tol_pct``
    percent.

    The catalog ``mass.mass_propellant_kg`` is a *declared* scalar
    while the matching ``thrust_curve.csv`` exposes the ground-truth
    mass-flow profile (``mdot [kg/s]`` column). The two must agree —
    when they don't, every downstream physics derivation that uses
    one value while another consumer uses the other (the wizard's
    ``deriveIspFromSummary`` is the F-3 founding instance) silently
    splits the system into two parallel realities:

      * Wizard side: ``Isp = total_impulse / (mass_propellant_kg * g0)``
        → wrong Isp by ``tol_pct`` → wrong realised burn time by the
        same factor → wrong V_burnout → wrong range badge.

      * Truth side: ``Isp = total_impulse / (∫mdot dt * g0)`` → the
        Isp the CSV actually encodes.

    Pre-fix Qabthah1 carried ``mass_propellant_kg = 1.63`` while
    ∫mdot dt = 1.586 → 2.68 % drift → Isp 224.8 (declared) vs 231.0
    (integrated). The wizard's ballistic estimator therefore reported
    a burn time of 4.38 s vs the CSV's true 4.77 s — an 8 %
    propagation error from a 3 % input drift.

    The 3 % default tolerance is calibrated against the live catalog
    (J-F3.PROPELLANT-THRUST-CURVE survey 2026-06-05):
    of the 5 single-stage solid rockets with an ``mdot`` column,
    4 are at ≤ 2.87 % drift (CSV digitization noise + manufacturing
    variance); historical outliers above this bound are real catalog
    mistakes worth surfacing.

    ``None`` on either side flows through as "skip the check": a
    draft mid-authoring may legitimately leave the declared mass or
    the CSV unspecified; the CI gate
    ``tools/check_propellant_thrust_curve_consistency.py`` enforces
    the bound when both sides are populated.

    Args:
        propellant_mass_kg: Declared propellant mass from
            ``mass.mass_propellant_kg`` (or ``stages[i].mass.mass_propellant_kg``
            for a multi-stage rocket).
        burned_mass_kg: ``∫ mdot dt`` from the matching
            ``thrust_curve.csv``'s ``mdot [kg/s]`` column. ``None``
            when the CSV has no mdot column (then the predicate
            returns ``True`` and the gate skips the rocket with a
            documented reason).
        tol_pct: Allowed percentage drift, defaults to 3.0. Computed
            as ``|declared - burned| / declared`` and compared to
            ``tol_pct / 100``.

    Returns:
        ``True`` iff the relative drift is within ``tol_pct`` percent
        or either input is ``None``.
    """
    if propellant_mass_kg is None or burned_mass_kg is None:
        return True
    if not (propellant_mass_kg > 0.0):
        # Zero / negative declared mass is a separate failure mode
        # (Rule #74 invariant #4 handles powered ⇔ propellant > 0);
        # don't double-report here.
        return True
    drift_pct = abs(propellant_mass_kg - burned_mass_kg) / propellant_mass_kg * 100.0
    return drift_pct <= tol_pct


# ---------------------------------------------------------------------------
# J-R7.RULE74.2 — Invariants #6-#11 (the 7 deferred wider-sweep entries)
# ---------------------------------------------------------------------------

# Invariant #6 — Stage N's ignition delay must not exceed stage N-1's burn.
def ignition_delay_bounded_by_prev_burn(
    ignition_delay_s: Optional[float],
    prev_burn_time_s: Optional[float],
) -> bool:
    """``True`` iff stage N's ignition delay is within stage N-1's burn.

    A positive ``ignition_delay_s`` means "wait N seconds after the
    previous stage separates before igniting". If this delay EXCEEDS the
    previous stage's burn time, stage N would ignite before stage N-1
    even started burning — physically impossible.

    Negative delays (hot staging — overlap window) are always valid.
    ``None`` on either side skips the check (draft-in-progress).
    """
    if ignition_delay_s is None or prev_burn_time_s is None:
        return True
    if ignition_delay_s <= 0.0:
        return True  # hot staging or immediate
    return ignition_delay_s <= prev_burn_time_s + _EPS_M


# Invariant #7 — Multi-stage vehicles must include a non-boost role.
_NON_BOOST_ROLES = frozenset({
    "sustain", "cruise", "terminal", "coast", "payload_bus", "spacer", "kick_motor",
})

def multistage_requires_non_boost_role(
    stage_roles: list[Optional[str]],
) -> bool:
    """``True`` iff a multi-stage vehicle is role-coherent.

    A vehicle with 2+ stages where every stage carries an EXPLICIT
    ``boost`` role is mission-incoherent — there is no payload,
    warhead, or terminal stage. Single-stage vehicles always pass.

    An UNSET role (``None`` / ``""`` — the ``Implicit`` taxonomy value)
    is NOT treated as ``boost``. It means "let the runtime infer the
    role from stage position + propulsion kind" (booster → boost, upper
    stage → sustain — see ``presets.py`` ``role_map`` +
    ``StageRole::Implicit``, and the wizard ``roleImplicit`` dropdown
    option "(implicit — runtime infers from position)"). A fresh
    two-stage draft from ``makeFreshStage`` (both roles ``None``) is
    therefore coherent and passes: the runtime infers booster +
    sustainer (proven by ``test_iskander_lite_stage_roles_inferred``).

    The invariant only trips when the operator has EXPLICITLY marked
    EVERY stage ``boost`` — the genuine "3 boosters, no warhead"
    mission-incoherence this check guards against.

    Root-cause history: before J-GAP1B this conflated ``None``
    (Implicit) with explicit ``boost``, so merely picking "Two-stage"
    in the wizard (which seeds ``role: null`` on both stages) produced
    an immediate 422 with the misleading message "all are 'boost'".
    """
    if len(stage_roles) < 2:
        return True
    # Drop unset (Implicit) roles: None and "" both mean "runtime
    # infers from position". If any stage is Implicit, defer to that
    # inference — the draft is coherent.
    explicit_roles = [r for r in stage_roles if r]
    if len(explicit_roles) < len(stage_roles):
        return True
    # Every stage carries an explicit role: require ≥1 non-boost.
    return any(r in _NON_BOOST_ROLES for r in explicit_roles)


# Invariant #8 — Inertia condition number must be bounded.
_INERTIA_MAX_CONDITION: float = 1e8

def inertia_condition_number_bounded(
    inertia_kgm2: Optional[tuple[float, float, float]],
) -> bool:
    """``True`` iff max(I)/min(I) ≤ 1e8.

    Beyond 1e8 the EKF matrix inversion becomes numerically unstable.
    Individual range checks pass for (1e-6, 1e6, 1e6) but the condition
    number is 1e12 — a numerical disaster. ``None`` skips the check.
    """
    if inertia_kgm2 is None:
        return True
    vals = [v for v in inertia_kgm2 if v is not None and v > 0.0]
    if len(vals) < 2:
        return True  # degenerate but not a condition-number failure
    return max(vals) / min(vals) <= _INERTIA_MAX_CONDITION


# Invariant #10 — CG must lie forward of 90% of body length.
_CG_MAX_FRACTION: float = 0.9

def cg_under_90_percent_length(
    cg_x_m: Optional[float],
    frame_length_m: Optional[float],
) -> bool:
    """``True`` iff cg_x_m ≤ 0.9 × frame_length_m.

    CG exactly at the tail yields a degenerate static-margin computation.
    A 10% margin from the tail is the minimum sensible bound for a
    stable configuration. ``None`` on either side skips.
    """
    if cg_x_m is None or frame_length_m is None:
        return True
    if not (frame_length_m > 0.0):
        return False
    return cg_x_m <= _CG_MAX_FRACTION * frame_length_m + _EPS_M


# Invariant #11 — Mission target altitude must be reachable by the vehicle.
def mission_target_within_vehicle_capability(
    target_altitude_m: Optional[float],
    vehicle_estimated_apogee_m: Optional[float],
) -> bool:
    """``True`` iff the mission target altitude ≤ vehicle apogee estimate.

    Targeting 400 km with a vehicle whose ballistic ceiling is 12 km is
    mission-incoherent. The vehicle apogee estimate comes from the
    wizard's WASM design-feedback adapter (Rule #34 estimator).

    A 10% margin is admitted (the estimator is approximate). ``None`` on
    either side skips — the cross-draft wiring may not be available at
    draft time.
    """
    if target_altitude_m is None or vehicle_estimated_apogee_m is None:
        return True
    if not (vehicle_estimated_apogee_m > 0.0):
        return False
    return target_altitude_m <= vehicle_estimated_apogee_m * 1.1


# Invariant #12 — Wing span must be commensurate with body diameter.
_WING_SPAN_MAX_K: float = 30.0  # covers gliders; F-22 class ~10x

def wing_aspect_ratio_bounded(
    wing_span_m: Optional[float],
    body_diameter_m: Optional[float],
) -> bool:
    """``True`` iff wing_span_m ≤ K × body_diameter_m (K=30).

    A wing 600x the diameter is structurally absurd and breaks the
    Polhamus lift formula. K=30 admits gliders; K=10 covers fighters.
    ``None`` on either side skips (wingless or draft-in-progress).
    """
    if wing_span_m is None or body_diameter_m is None:
        return True
    if not (body_diameter_m > 0.0):
        return False
    return wing_span_m <= _WING_SPAN_MAX_K * body_diameter_m


# ---------------------------------------------------------------------------
# Predicate registry — keeps the CI gate's introspection cheap.
# ---------------------------------------------------------------------------
ALL_PREDICATES: dict[str, str] = {
    "cg_within_frame": "Invariant #1 — CG inside the body (0 ≤ cg_x_m ≤ frame.length_m)",
    "wall_under_radius": "Invariant #2 — Wall strictly thinner than radius (mm/m units)",
    "payload_within_wet_mass": "Invariant #3 — Payload ≤ wet mass",
    "propellant_kind_consistent": "Invariant #4 — propellant_mass_kg > 0 ⇔ kind ∈ powered",
    "propellant_mass_consistent_with_burned": (
        "Invariant #5 — declared propellant mass agrees with ∫mdot dt "
        "from thrust_curve.csv within tol_pct (F-3 closure)"
    ),
    # J-R7.RULE74.2 — wider sweep (7 deferred → enforced)
    "ignition_delay_bounded_by_prev_burn": (
        "Invariant #6 — stage N ignition_delay_s ≤ stage N-1 burn_time_s"
    ),
    "multistage_requires_non_boost_role": (
        "Invariant #7 — multi-stage vehicles must include ≥1 non-boost role"
    ),
    "inertia_condition_number_bounded": (
        "Invariant #8 — max(I)/min(I) ≤ 1e8 (EKF numerical stability)"
    ),
    "cg_under_90_percent_length": (
        "Invariant #10 — CG ≤ 0.9 × frame.length_m (static-margin safety)"
    ),
    "mission_target_within_vehicle_capability": (
        "Invariant #11 — mission target altitude ≤ vehicle apogee × 1.1"
    ),
    "wing_aspect_ratio_bounded": (
        "Invariant #12 — wing span ≤ 30 × body diameter (structural sanity)"
    ),
}


def collect_violations(checks: Iterable[tuple[str, bool, str]]) -> list[str]:
    """Aggregate failed invariants into a list of operator-facing
    error messages. The ``@model_validator`` typically calls this with
    a tuple-list and raises ValueError when the returned list is
    non-empty.

    Each input tuple: ``(invariant_id, passed, operator_message)``.
    The ``invariant_id`` matches the ``CROSS_FIELD_INVARIANTS.yaml``
    entry id so the CI gate can correlate failures back to the registry.
    """
    return [
        f"Rule #74 {iid}: {msg}"
        for (iid, passed, msg) in checks
        if not passed
    ]
