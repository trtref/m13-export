"""J-G3.RULE79.LAUNCHER — Opaque Field Discipline (Rule #79) for
``SimulationScenarioLaunchModeSpec.launcher_config`` + ``LaunchModeSpec.launcher_config``.

This module closes the G3 Stage-3 deep-inspection gap surfaced
2026-06-05: the wizard's Page 2.3 launcher picker writes a
launcher-type-specific ``launcher_config`` bag (rail length, tube
chamber pressure peak, silo lid open duration, …) into the mission
draft. The two consumers — :class:`missions.SimulationScenarioLaunchModeSpec`
(persistence) and :class:`schemas.LaunchModeSpec` (run-wire) — both
typed the field as ``Optional[Dict[str, Any]]``, so a typo in any
inner key (``tube_lenght_m`` instead of ``tube_length_m``,
``barrel_pressur_peak_Pa`` instead of ``barrel_pressure_peak_Pa``)
was admitted server-side. The C++ ``parse_config`` then silently
fell back to its hard-coded defaults — the rocket flew with a
different tube length / pressure / friction than the operator
authored, with **no audit-visible signal**.

Pattern reference + founding rationale
======================================

The pattern matches :mod:`missions_inner_types` (the J-R7.RULE79.1
founding instance for the 4 opaque dicts on ``SimulationScenarioDraft``): every
opaque dict gets a Pydantic sub-model with ``extra="forbid"`` so any
unknown key raises a ``ValidationError`` which Pydantic chains into
the boundary's HTTP 422 response (Rule #13).

The twist here is that ``launcher_config`` is **a discriminated union
keyed on** ``launcher_type``: the inner shape varies per archetype.
A single TypedDict would be wrong (it would either be too loose — a
union of every archetype's keys without discriminator enforcement —
or it would over-reject canonical-but-archetype-specific keys). So
we publish ten typed companions (one per archetype declared in
``shared/schemas/universal_spec_v2_1_launcher.json``) plus a
``validate_launcher_config(raw, launcher_type)`` dispatcher that
picks the right schema based on the discriminator.

Discriminator + Pydantic validator contract
===========================================

The wizard writes ``launcher_type`` + ``launcher_config`` on the
SAME spec instance, so the validation must run *after* the per-field
checks complete — that is, in a ``@model_validator(mode="after")``,
not a ``@field_validator("launcher_config")``. The model validator:

  * ``None`` discriminator OR ``None`` config ⇒ pass-through (a
    half-typed wizard draft must round-trip).
  * Unknown discriminator ⇒ ``ValueError`` (caught by Pydantic →
    HTTP 422; same fail-loud contract as the field validators in
    :mod:`missions_inner_types`).
  * Known discriminator + non-None config ⇒ dispatch to the matching
    archetype schema. A typo in any inner key raises with the Rule
    #79 marker the test suite + the operator-facing toast expects.

JSON-key contract source-of-truth
=================================

Every typed companion below mirrors the **exact** key set its C++
``parse_config`` accepts. The C++ side is the SSOT — if a key isn't
read there, no typed schema can claim it. The 10 archetypes were
audited against:

  * ``core_cpp/include/jihad/sim/launchers/rail_launcher.hpp``
    + ``core_cpp/src/sim/launchers/rail_launcher.cpp::parse_config``
  * ``core_cpp/include/jihad/sim/launchers/tube_launcher.hpp``
    + ``core_cpp/src/sim/launchers/tube_launcher.cpp::parse_config``
  * ``core_cpp/include/jihad/sim/launchers/soft_launch_tube_launcher.hpp``
    + the matching ``parse_config``
  * ``core_cpp/include/jihad/sim/launchers/canister_vls_launcher.hpp``
    + the matching ``parse_config`` (the only archetype with a string
    discriminator ``launch_mode``)
  * ``core_cpp/include/jihad/sim/launchers/silo_launcher.hpp``
    + the matching ``parse_config``
  * ``core_cpp/include/jihad/sim/launchers/tel_launcher.hpp``
    + the matching ``parse_config``
  * ``core_cpp/include/jihad/sim/launchers/tower_launcher.hpp``
    + the matching ``parse_config``
  * ``core_cpp/include/jihad/sim/launchers/aircraft_pylon_launcher.hpp``
    + the matching ``parse_config``
  * ``core_cpp/include/jihad/sim/launchers/aircraft_rail_launcher.hpp``
    + the matching ``parse_config``
  * ``core_cpp/include/jihad/sim/launchers/free_body_launcher.hpp``
    (no configurable fields)

The bounds on each field mirror the ``validate_config`` JIHAD_ASSERT
ranges declared in each ``.cpp`` (Rule #32 — every physical scalar
carries an envelope justified against ``PHYSICAL_ENVELOPE.yaml`` +
its operational baseline). If the C++ side widens / tightens a
bound, this module must move with it — the cross-language drift gate
:mod:`tools.check_ts_python_schema_parity` (Rule #14) does not yet
walk the C++ side, so the discipline today is: bump both together.

Trigger sub-block contract
==========================

Every archetype's C++ ``parse_config`` also accepts an optional
``trigger`` block (``kind`` enum + ``threshold`` scalar +
``fallback_time_s`` scalar). We declare a shared :class:`TriggerDict`
and reference it from each archetype's schema — Rule #23
single-helper instead of ten copies.

@req SR-RULE79-002  Rule #79 — opaque field discipline (launcher
                    extension; sibling of SR-RULE79-001)
"""
from __future__ import annotations

from typing import Any, Dict, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator


# ---------------------------------------------------------------------------
# Base class — opaque inner types are forbid-strict to detect drift.
#
# Named ``_InnerType`` (intentionally NOT ``_LauncherInnerType``) so the
# CI gate ``tools.check_opaque_fields._inherits_inner_type`` recognises
# every typed companion here as Rule-#79-compliant. The gate's contract
# is "the typed schema MUST inherit a base class whose AST name is
# `_InnerType`" — Rule #23 (shared name) keeps the gate single-pattern
# instead of needing per-module base-class allow-lists. The contract is
# identical to :class:`missions_inner_types._InnerType`; we declare it
# locally so the launcher module has no import-time coupling to the
# page-level inner-type module (the two move at different cadences —
# launcher contract is gated by the C++ ``parse_config`` keys, page-
# level contract is gated by the wizard pages).
# ---------------------------------------------------------------------------


class _InnerType(BaseModel):
    """Base class for every launcher-archetype inner schema.

    ``extra="forbid"`` is the whole point: any key the C++ parser
    won't read raises a ``ValidationError`` so the typo is caught at
    the persistence / run-wire boundary instead of being silently
    forwarded + dropped (Rule #13 + Rule #79).
    """

    model_config = ConfigDict(
        extra="forbid",
        populate_by_name=True,
    )


# ---------------------------------------------------------------------------
# Shared trigger schema — every archetype (except ``free_body``)
# accepts an optional ``trigger`` block. Shape mirrors
# :class:`jihad::sim::launchers::ReleaseTrigger` + its JSON form
# decoded by every ``parse_config``.
# ---------------------------------------------------------------------------


class TriggerDict(_InnerType):
    """Optional release-trigger override (Rule #23 — shared by 9 of 10
    archetypes; free_body is the only one with no trigger).

    The ``kind`` strings mirror the lower_snake_case form the C++
    ``parse_config`` accepts. Not every archetype owns every kind —
    e.g. Rail silently ignores ``chamber_pressure`` and
    ``external_command`` (its docstring at rail_launcher.hpp:51
    documents this), Tube ignores ``external_command``, SoftTube
    ignores both pressure-style kinds. We accept the full enum here
    + rely on the C++ side's per-archetype dispatch — a stricter
    per-archetype enum would over-reject legitimate operator
    payloads when the wizard echoes a trigger block the C++ then
    treats as no-op.
    """

    kind: Optional[
        Literal[
            "time",
            "exit_velocity",
            "thrust_to_weight",
            "chamber_pressure",
            "external_command",
        ]
    ] = Field(None, description="Trigger family (lower_snake_case).")
    threshold: Optional[float] = Field(
        None,
        description=(
            "Trigger threshold — semantics depend on `kind` "
            "(m/s for exit_velocity, s for time, dimensionless "
            "for thrust_to_weight, Pa for chamber_pressure)."
        ),
    )
    fallback_time_s: Optional[float] = Field(
        None,
        ge=0.0,
        le=60.0,
        description=(
            "Fallback timeout (s). Must release within this regardless "
            "of the primary trigger condition. JIHAD_ASSERT bound: "
            "[0, 60] (every C++ validate_config enforces this)."
        ),
    )


# ---------------------------------------------------------------------------
# Per-archetype schemas — 10 total, one per
# ``shared/schemas/universal_spec_v2_1_launcher.json`` archetype enum
# value. Every Field mirrors the matching key in the C++
# ``parse_config`` (so unknown keys reject; legitimate operator
# payloads round-trip).
#
# Field bounds mirror the ``validate_config`` JIHAD_ASSERT ranges
# from the corresponding ``.cpp``.
# ---------------------------------------------------------------------------


# ---------------- 1. free_body -------------------------------------------


class FreeBodyLauncherConfig(_InnerType):
    """Free body — no configurable fields (the C++ ``parse_config``
    ignores its ``cfg`` argument). An empty dict is the only valid
    payload; any key reject (Rule #79)."""


# ---------------- 2. rail -------------------------------------------------


class RailLauncherConfig(_InnerType):
    """Rail launcher — NAVAIR LAU-7 / Hellfire ground rail.

    Mirrors :class:`jihad::sim::launchers::RailLauncher::Config`
    + the JSON keys ``RailLauncher::parse_config`` actually reads.
    """

    rail_length_m: Optional[float] = Field(
        None,
        ge=0.1,
        le=50.0,
        description=(
            "Physical rail length (m). PHYSICAL_ENVELOPE bound: "
            "[0.1, 50] — matches `launcher-rail-length-m` + the "
            "C++ validate_config JIHAD_ASSERT."
        ),
    )
    rail_effective_length_m: Optional[float] = Field(
        None,
        ge=0.0,
        le=50.0,
        description=(
            "CG-to-tip clearance (m). Must satisfy 0 < x ≤ "
            "rail_length_m — the C++ side asserts the upper bound; "
            "this schema accepts the full envelope so a mid-edit "
            "draft can persist (cross-field check is the C++ ctor's "
            "job)."
        ),
    )
    rail_friction_coefficient: Optional[float] = Field(
        None,
        ge=0.0,
        le=1.0,
        description="Coulomb μ, dimensionless. Bound: [0, 1].",
    )
    tip_off_time_constant_s: Optional[float] = Field(
        None,
        ge=0.0,
        le=1.0,
        description="Carlucci §10 τ (s). Bound: [0, 1].",
    )
    support_transition_length_m: Optional[float] = Field(
        None,
        ge=0.0,
        le=50.0,
        description=(
            "Final rail distance (m) over which rear-support gravity "
            "tip-off is integrated. Zero disables the distributed model."
        ),
    )
    support_station_from_nose_m: Optional[float] = Field(
        None,
        ge=0.0,
        le=50.0,
        description=(
            "Rear support axial station from the vehicle nose (m). Required "
            "when support_transition_length_m is non-zero."
        ),
    )
    support_normal_force_bias: Optional[float] = Field(
        None,
        ge=0.0,
        le=1.0,
        description=(
            "Dimensionless additional rail-normal support load used during "
            "the distributed handoff."
        ),
    )
    support_friction_scale: Optional[float] = Field(
        None,
        ge=0.0,
        le=1.0,
        description=(
            "Multiplier applied to Coulomb rail friction during the "
            "distributed-support transition. Default 1 preserves constant "
            "friction."
        ),
    )
    integration_mode: Optional[
        Literal["semi_implicit_euler", "legacy_gill_output_phase"]
    ] = Field(
        None,
        description=(
            "Rail integration contract. semi_implicit_euler is the generic physical "
            "default; legacy_gill_output_phase is an explicit recovered "
            "design/reference compatibility profile."
        ),
    )
    support_gravity_projection: Optional[
        Literal["full_vector", "local_vertical_magnitude"]
    ] = Field(
        None,
        description=(
            "Distributed-support gravity projection. full_vector reacts to "
            "the complete local gravity vector; local_vertical_magnitude "
            "preserves source decks formulated as |g| times launcher "
            "elevation."
        ),
    )
    support_axial_aero_semantics: Optional[
        Literal["physical_force", "recovered_positive_coefficient_grid"]
    ] = Field(
        None,
        description=(
            "Axial aerodynamic force contract while constrained. "
            "physical_force preserves the signed plant force and is the "
            "general default. recovered_positive_coefficient_grid is an "
            "explicit legacy-reference compatibility policy."
        ),
    )
    support_pitch_attitude_semantics: Optional[
        Literal["current_boundary", "recovered_previous_boundary"]
    ] = Field(
        None,
        description=(
            "Support-moment attitude sampling contract. current_boundary is "
            "the general physical default; recovered_previous_boundary "
            "reproduces a legacy output call-order delay."
        ),
    )
    support_pitch_reference_frame: Optional[
        Literal["coordinate_relative", "launch_inertial"]
    ] = Field(
        None,
        description=(
            "Reference frame for the distributed-support pitch angle. "
            "coordinate_relative is the general physical default; "
            "launch_inertial reproduces source decks whose Euler attitude "
            "remained in the inertial launch basis."
        ),
    )
    support_translation_constraint: Optional[
        Literal["three_dimensional", "longitudinal_plane"]
    ] = Field(
        None,
        description=(
            "General rail-platform lateral-guide contract during "
            "distributed-support handoff. "
            "three_dimensional preserves the full acceleration vector; "
            "longitudinal_plane models a lateral guide that reacts the "
            "crossrange component while retaining axial and pitch-plane "
            "motion. It is independent of the integration mode."
        ),
    )
    support_accelerometer_semantics: Optional[
        Literal[
            "executed_constraint_specific_force",
            "free_body_force_over_mass",
        ]
    ] = Field(
        None,
        description=(
            "Accelerometer input while the rail owns the trajectory. "
            "executed_constraint_specific_force is the physical default and "
            "includes launcher reaction. free_body_force_over_mass preserves "
            "source decks that formed controller feedback from plant "
            "non-gravity force divided by mass before applying launcher "
            "reaction; it requires the explicit recovered integration mode."
        ),
    )
    trigger: Optional[TriggerDict] = Field(
        None,
        description=(
            "Optional release-trigger override. Rail owns "
            "ExitVelocity / Time / ThrustToWeight; other kinds are "
            "silently ignored by the C++ side."
        ),
    )


    @model_validator(mode="after")
    def _validate_recovered_contract(self) -> "RailLauncherConfig":
        compatibility_selected = any(
            (
                self.support_gravity_projection
                not in (None, "full_vector"),
                self.support_axial_aero_semantics
                == "recovered_positive_coefficient_grid",
                self.support_pitch_attitude_semantics
                == "recovered_previous_boundary",
                self.support_pitch_reference_frame == "launch_inertial",
                self.support_accelerometer_semantics
                == "free_body_force_over_mass",
            )
        )
        if (
            compatibility_selected
            and self.integration_mode != "legacy_gill_output_phase"
        ):
            raise ValueError(
                "recovered rail-support fields require explicit "
                "integration_mode=legacy_gill_output_phase"
            )
        return self



# ---------------- 3. tube -------------------------------------------------


class TubeLauncherConfig(_InnerType):
    """Tube launcher — Stinger / RPG-7 / BM-21 closed barrel.

    Mirrors :class:`jihad::sim::launchers::TubeLauncher::Config` + the
    JSON keys ``TubeLauncher::parse_config`` reads.
    """

    tube_length_m: Optional[float] = Field(
        None,
        ge=0.3,
        le=25.0,
        description=(
            "Muzzle-to-base (m). PHYSICAL_ENVELOPE bound: [0.3, 25] — "
            "AT-4 short tube to Patriot canister."
        ),
    )
    tube_inner_diameter_m: Optional[float] = Field(
        None,
        ge=0.05,
        le=2.5,
        description="Bore diameter (m). Bound: [0.05, 2.5].",
    )
    tube_friction_coefficient: Optional[float] = Field(
        None,
        ge=0.0,
        le=1.0,
        description="Coulomb μ, dimensionless. Bound: [0, 1].",
    )
    barrel_pressure_peak_Pa: Optional[float] = Field(
        None,
        ge=0.0,
        le=5.0e7,
        description=(
            "Chamber-gas pulse peak pressure (Pa). Bound: [0, 5e7] "
            "(50 MPa — upper bound for any tactical motor)."
        ),
    )
    barrel_burn_time_s: Optional[float] = Field(
        None,
        ge=0.0,
        le=10.0,
        description="Duration of p_peak (s). Bound: [0, 10].",
    )
    tip_off_time_constant_s: Optional[float] = Field(
        None,
        ge=0.0,
        le=1.0,
        description="Carlucci §10.4 τ (s). Bound: [0, 1].",
    )
    trigger: Optional[TriggerDict] = Field(
        None,
        description=(
            "Optional release-trigger override. Tube owns Time / "
            "ExitVelocity / ChamberPressure / ThrustToWeight."
        ),
    )


# ---------------- 4. soft_tube --------------------------------------------


class SoftTubeLauncherConfig(_InnerType):
    """Soft launch tube — Javelin / Spike eject + free-fall + ignite.

    Mirrors :class:`jihad::sim::launchers::SoftLaunchTubeLauncher::Config`
    + the JSON keys its ``parse_config`` reads.
    """

    tube_length_m: Optional[float] = Field(
        None,
        ge=0.3,
        le=25.0,
        description="Tube length (m). Bound: [0.3, 25] (shared envelope).",
    )
    tube_inner_diameter_m: Optional[float] = Field(
        None,
        ge=0.05,
        le=2.5,
        description="Tube bore (m). Bound: [0.05, 2.5].",
    )
    tube_friction_coefficient: Optional[float] = Field(
        None,
        ge=0.0,
        le=1.0,
        description="Coulomb μ. Bound: [0, 1].",
    )
    eject_pressure_peak_Pa: Optional[float] = Field(
        None,
        ge=0.0,
        le=5.0e7,
        description=(
            "Low-pressure eject pulse peak (Pa). Bound: [0, 5e7]."
        ),
    )
    eject_burn_time_s: Optional[float] = Field(
        None,
        ge=0.0,
        le=10.0,
        description="Eject burn duration (s). Bound: [0, 10].",
    )
    main_ignition_distance_m: Optional[float] = Field(
        None,
        ge=0.0,
        le=100.0,
        description=(
            "Distance after tube exit before main motor ignites (m). "
            "Bound: [0, 100] — Javelin canonical 4.5 m."
        ),
    )
    gravity_m_s2: Optional[float] = Field(
        None,
        gt=0.0,
        le=20.0,
        description=(
            "Gravity for free-fall integration (m/s²). Bound: (0, 20]."
        ),
    )
    tip_off_time_constant_s: Optional[float] = Field(
        None,
        ge=0.0,
        le=1.0,
        description="Tip-off τ (s). Bound: [0, 1].",
    )
    trigger: Optional[TriggerDict] = Field(
        None,
        description=(
            "Optional release-trigger override. SoftTube owns "
            "ExitVelocity / Time / ThrustToWeight (chamber_pressure + "
            "external_command silently ignored)."
        ),
    )


# ---------------- 5. canister_vls -----------------------------------------


class CanisterVlsLauncherConfig(_InnerType):
    """Canister VLS — Mk 41 hot / Sylver cold.

    Mirrors :class:`jihad::sim::launchers::CanisterVlsLauncher::Config`
    + the JSON keys its ``parse_config`` reads. The ``launch_mode``
    enum is the only string-keyed inner enum in the 10 archetypes.
    """

    launch_mode: Optional[Literal["hot", "cold"]] = Field(
        None,
        description=(
            "Mode dispatch. ``hot`` = Mk 41 (main motor in canister + "
            "lid blow-out). ``cold`` = Sylver (eject motor + free-fall "
            "above canister). Unknown values keep the C++ default (hot)."
        ),
    )
    canister_length_m: Optional[float] = Field(
        None,
        ge=1.0,
        le=15.0,
        description=(
            "Canister length (m). Bound: [1.0, 15.0] — Mk 41 strike "
            "7.93 m, Sylver A70 7.0 m, Mk 57 stretched 8.4 m."
        ),
    )
    canister_inner_diameter_m: Optional[float] = Field(
        None,
        ge=0.3,
        le=1.0,
        description=(
            "Canister bore (m). Bound: [0.3, 1.0] — Mk 41 0.635 m."
        ),
    )
    tube_friction_coefficient: Optional[float] = Field(
        None,
        ge=0.0,
        le=1.0,
        description="Coulomb μ. Bound: [0, 1].",
    )
    tip_off_time_constant_s: Optional[float] = Field(
        None,
        ge=0.0,
        le=1.0,
        description="Tip-off τ (s). Bound: [0, 1].",
    )
    # ---- Hot-launch parameters ------------------------------------------
    chamber_pressure_peak_Pa: Optional[float] = Field(
        None,
        ge=0.0,
        le=1.0e7,
        description=(
            "Hot-launch chamber pressure (Pa). Bound: [0, 1e7] (10 MPa)."
        ),
    )
    chamber_burn_time_s: Optional[float] = Field(
        None,
        ge=0.0,
        le=60.0,
        description="Hot-launch chamber burn duration (s).",
    )
    lid_blow_pressure_Pa: Optional[float] = Field(
        None,
        ge=0.0,
        le=1.0e7,
        description=(
            "Hot-launch frangible lid threshold (Pa). Bound: [0, 1e7]."
        ),
    )
    # ---- Cold-launch parameters -----------------------------------------
    eject_pressure_peak_Pa: Optional[float] = Field(
        None,
        ge=0.0,
        le=1.0e7,
        description=(
            "Cold-launch eject motor peak (Pa). Bound: [0, 1e7]."
        ),
    )
    eject_burn_time_s: Optional[float] = Field(
        None,
        ge=0.0,
        le=10.0,
        description="Cold-launch eject burn duration (s).",
    )
    main_ignition_altitude_m: Optional[float] = Field(
        None,
        ge=0.0,
        le=200.0,
        description=(
            "Cold-launch main motor altitude above canister (m). "
            "Bound: [0, 200] — S-300 ~30 m, ≤ 200 strategic."
        ),
    )
    gravity_m_s2: Optional[float] = Field(
        None,
        gt=0.0,
        le=20.0,
        description="Gravity (m/s²). Bound: (0, 20].",
    )
    trigger: Optional[TriggerDict] = Field(
        None,
        description="Optional release-trigger override.",
    )


# ---------------- 6. silo -------------------------------------------------


class SiloLauncherConfig(_InnerType):
    """Silo — R-36 / Minuteman cold-launch with external authority gate.

    Mirrors :class:`jihad::sim::launchers::SiloLauncher::Config` + the
    JSON keys its ``parse_config`` reads.
    """

    silo_depth_m: Optional[float] = Field(
        None,
        ge=5.0,
        le=40.0,
        description="Silo depth (m). Bound: [5.0, 40.0] — R-36 ~32 m.",
    )
    silo_inner_diameter_m: Optional[float] = Field(
        None,
        ge=1.0,
        le=6.0,
        description="Silo bore (m). Bound: [1.0, 6.0] — R-36 ~3.0 m.",
    )
    tube_friction_coefficient: Optional[float] = Field(
        None,
        ge=0.0,
        le=1.0,
        description="Coulomb μ. Bound: [0, 1] — smoother than tactical.",
    )
    tip_off_time_constant_s: Optional[float] = Field(
        None,
        ge=0.0,
        le=1.0,
        description="Tip-off τ (s). Bound: [0, 1] — tightest archetype.",
    )
    silo_lid_open_duration_s: Optional[float] = Field(
        None,
        ge=0.0,
        le=60.0,
        description="Silo lid open duration (s). Bound: [0, 60].",
    )
    eject_pressure_peak_Pa: Optional[float] = Field(
        None,
        ge=0.0,
        le=1.0e7,
        description="Cold-gas piston peak (Pa). Bound: [0, 1e7].",
    )
    eject_burn_time_s: Optional[float] = Field(
        None,
        ge=0.0,
        le=10.0,
        description="Eject burn duration (s).",
    )
    main_ignition_altitude_m: Optional[float] = Field(
        None,
        ge=0.0,
        le=200.0,
        description=(
            "Main motor altitude above silo (m). Bound: [0, 200]."
        ),
    )
    gravity_m_s2: Optional[float] = Field(
        None,
        gt=0.0,
        le=20.0,
        description="Gravity (m/s²). Bound: (0, 20].",
    )
    trigger: Optional[TriggerDict] = Field(
        None,
        description=(
            "Optional release-trigger override. Silo defaults to "
            "ExternalCommand — RSO GO order gates the silo until "
            "set_external_command(true) fires."
        ),
    )


# ---------------- 7. tel --------------------------------------------------


class TelLauncherConfig(_InnerType):
    """TEL — Transporter-Erector-Launcher (Iskander / SCUD / HIMARS).

    Mirrors :class:`jihad::sim::launchers::TelLauncher::Config` + the
    JSON keys its ``parse_config`` reads.
    """

    rail_length_m: Optional[float] = Field(
        None,
        ge=0.1,
        le=50.0,
        description="Rail length (m). Bound: [0.1, 50] — Iskander 7.0 m.",
    )
    tube_friction_coefficient: Optional[float] = Field(
        None,
        ge=0.0,
        le=1.0,
        description="Coulomb μ. Bound: [0, 1].",
    )
    tip_off_time_constant_s: Optional[float] = Field(
        None,
        ge=0.0,
        le=1.0,
        description="Tip-off τ (s). Bound: [0, 1].",
    )
    start_erection_angle_deg: Optional[float] = Field(
        None,
        ge=0.0,
        le=90.0,
        description=(
            "Initial erection angle (deg). Bound: [0, 90] — 0 = "
            "horizontal stowed."
        ),
    )
    target_erection_angle_deg: Optional[float] = Field(
        None,
        ge=0.0,
        le=90.0,
        description=(
            "Final erection angle (deg). Bound: [0, 90] — 90 = vertical."
        ),
    )
    erection_time_s: Optional[float] = Field(
        None,
        ge=0.0,
        le=600.0,
        description=(
            "Hydraulic ram erection time (s). Bound: [0, 600] — "
            "Iskander published ~90 s."
        ),
    )
    alignment_time_s: Optional[float] = Field(
        None,
        ge=0.0,
        le=600.0,
        description="INS alignment settling time (s). Bound: [0, 600].",
    )
    chamber_pressure_peak_Pa: Optional[float] = Field(
        None,
        ge=0.0,
        le=1.0e7,
        description=(
            "Main motor chamber pressure (Pa). Bound: [0, 1e7]."
        ),
    )
    chamber_burn_time_s: Optional[float] = Field(
        None,
        ge=0.0,
        le=600.0,
        description="Chamber burn duration (s). Bound: [0, 600].",
    )
    bore_diameter_m: Optional[float] = Field(
        None,
        ge=0.05,
        le=2.5,
        description=(
            "Bore diameter (m). Bound: [0.05, 2.5] — Iskander 9M723 "
            "0.92 m."
        ),
    )
    gravity_m_s2: Optional[float] = Field(
        None,
        gt=0.0,
        le=20.0,
        description="Gravity (m/s²). Bound: (0, 20].",
    )
    trigger: Optional[TriggerDict] = Field(
        None,
        description="Optional release-trigger override.",
    )


# ---------------- 8. tower ------------------------------------------------


class TowerLauncherConfig(_InnerType):
    """Tower — Falcon 9 / Saturn V / Atlas V lattice + hold-down + swing.

    Mirrors :class:`jihad::sim::launchers::TowerLauncher::Config` + the
    JSON keys its ``parse_config`` reads. The only archetype with an
    integer config field (``num_engines``).
    """

    tower_height_m: Optional[float] = Field(
        None,
        ge=1.0,
        le=200.0,
        description=(
            "Tower height (m). Bound: [1.0, 200] — Falcon 9 ~70 m, "
            "Saturn V LUT ~140 m."
        ),
    )
    bore_diameter_m: Optional[float] = Field(
        None,
        ge=0.05,
        le=2.5,
        description=(
            "Bore diameter (m). Bound: [0.05, 2.5] — Merlin nozzle "
            "0.335 m."
        ),
    )
    tip_off_time_constant_s: Optional[float] = Field(
        None,
        ge=0.0,
        le=1.0,
        description="Tip-off τ (s). Bound: [0, 1].",
    )
    num_engines: Optional[int] = Field(
        None,
        ge=1,
        le=33,
        description=(
            "Engine count. Bound: [1, 33] — Falcon 9 (9), Saturn V S-IC "
            "(5), Super Heavy (33)."
        ),
    )
    pre_ignition_align_time_s: Optional[float] = Field(
        None,
        ge=0.0,
        le=600.0,
        description=(
            "Pre-ignition check duration (s). Bound: [0, 600] — Falcon "
            "9 ~3 s."
        ),
    )
    chamber_pressure_per_engine_peak_Pa: Optional[float] = Field(
        None,
        ge=0.0,
        le=1.0e8,
        description=(
            "Per-engine chamber pressure (Pa). Bound: [0, 1e8] — "
            "Merlin 1D ~9.7e6 Pa."
        ),
    )
    chamber_burn_time_s: Optional[float] = Field(
        None,
        ge=0.0,
        le=600.0,
        description=(
            "Stage burn duration (s). Bound: [0, 600] — Falcon 9 "
            "stage 1 ~150 s."
        ),
    )
    t_w_release_threshold: Optional[float] = Field(
        None,
        ge=0.5,
        le=5.0,
        description=(
            "Thrust/weight release threshold. Bound: [0.5, 5.0] — "
            "Falcon 9 ~1.3, Saturn V ~1.13."
        ),
    )
    swing_arm_retraction_time_s: Optional[float] = Field(
        None,
        ge=0.0,
        le=30.0,
        description=(
            "Swing-arm retraction time (s). Bound: [0, 30] — Falcon "
            "9 ~0.6 s, Saturn V ~10 s."
        ),
    )
    swing_arm_eccentric_offset_m: Optional[float] = Field(
        None,
        ge=0.0,
        le=2.0,
        description=(
            "Eccentric moment arm (m). Drives the tip-off second-"
            "order moment from swing-arm retraction."
        ),
    )
    gravity_m_s2: Optional[float] = Field(
        None,
        gt=0.0,
        le=20.0,
        description="Gravity (m/s²). Bound: (0, 20].",
    )
    trigger: Optional[TriggerDict] = Field(
        None,
        description="Optional release-trigger override.",
    )


# ---------------- 9. aircraft_pylon ---------------------------------------


class AircraftPylonLauncherConfig(_InnerType):
    """Aircraft pylon — AIM-120 / AGM-86 fighter/bomber pylon drop.

    Mirrors :class:`jihad::sim::launchers::AircraftPylonLauncher::Config`
    + the JSON keys its ``parse_config`` reads. Carrier kinematics +
    ejector cartridge + safe-separation coast.
    """

    carrier_velocity_m_s: Optional[float] = Field(
        None,
        ge=0.0,
        le=1500.0,
        description=(
            "Carrier velocity at t=0 (m/s). Bound: [0, 1500] — "
            "Mach ~4.5 envelope for hypersonic carriage."
        ),
    )
    carrier_heading_deg: Optional[float] = Field(
        None,
        ge=-360.0,
        le=720.0,
        description="Carrier heading (deg). Tolerant of un-wrapped values.",
    )
    carrier_pitch_deg: Optional[float] = Field(
        None,
        ge=-90.0,
        le=90.0,
        description="Carrier pitch (deg). Bound: [-90, 90].",
    )
    carrier_bank_deg: Optional[float] = Field(
        None,
        ge=-90.0,
        le=90.0,
        description="Carrier bank (deg). Bound: [-90, 90].",
    )
    release_pitch_offset_deg: Optional[float] = Field(
        None,
        ge=-45.0,
        le=45.0,
        description="Pylon pitch cant (deg). Bound: [-45, 45].",
    )
    release_heading_offset_deg: Optional[float] = Field(
        None,
        ge=-45.0,
        le=45.0,
        description="Pylon heading cant (deg). Bound: [-45, 45].",
    )
    ejector_velocity_m_s: Optional[float] = Field(
        None,
        ge=0.0,
        le=20.0,
        description=(
            "Ejector cartridge delta-V (m/s). Bound: [0, 20] — "
            "MIL-STD-8591 mid-range 1.22-1.83 m/s."
        ),
    )
    ejector_burn_time_s: Optional[float] = Field(
        None,
        ge=0.0,
        le=10.0,
        description=(
            "Ejector burn duration (s). Bound: [0, 10] — typical ~35 ms."
        ),
    )
    coast_time_s: Optional[float] = Field(
        None,
        ge=0.0,
        le=60.0,
        description=(
            "Safe-separation coast (s) before motor ignition. Bound: "
            "[0, 60] — typical ~0.5 s."
        ),
    )
    gravity_m_s2: Optional[float] = Field(
        None,
        gt=0.0,
        le=20.0,
        description="Gravity (m/s²). Bound: (0, 20].",
    )
    tip_off_time_constant_s: Optional[float] = Field(
        None,
        ge=0.0,
        le=1.0,
        description="Tip-off τ (s). Bound: [0, 1] — tactical-grade.",
    )
    trigger: Optional[TriggerDict] = Field(
        None,
        description="Optional release-trigger override.",
    )


# ---------------- 10. aircraft_rail ---------------------------------------


class AircraftRailLauncherConfig(_InnerType):
    """Aircraft rail — wing-tip / wing-mounted LAU-7 (AIM-9 / R-73 / ASRAAM).

    Mirrors :class:`jihad::sim::launchers::AircraftRailLauncher::Config`
    + the JSON keys its ``parse_config`` reads.
    """

    carrier_velocity_m_s: Optional[float] = Field(
        None,
        ge=0.0,
        le=1500.0,
        description="Carrier velocity at t=0 (m/s). Bound: [0, 1500].",
    )
    carrier_heading_deg: Optional[float] = Field(
        None,
        ge=-360.0,
        le=720.0,
        description="Carrier heading (deg).",
    )
    carrier_pitch_deg: Optional[float] = Field(
        None,
        ge=-90.0,
        le=90.0,
        description="Carrier pitch (deg). Bound: [-90, 90].",
    )
    carrier_bank_deg: Optional[float] = Field(
        None,
        ge=-90.0,
        le=90.0,
        description="Carrier bank (deg). Bound: [-90, 90].",
    )
    release_pitch_offset_deg: Optional[float] = Field(
        None,
        ge=-45.0,
        le=45.0,
        description="Rail pitch cant (deg). Bound: [-45, 45].",
    )
    release_heading_offset_deg: Optional[float] = Field(
        None,
        ge=-45.0,
        le=45.0,
        description="Rail heading cant (deg). Bound: [-45, 45].",
    )
    rail_length_m: Optional[float] = Field(
        None,
        ge=0.1,
        le=5.0,
        description=(
            "Rail length (m). Bound: [0.1, 5.0] — LAU-7 ~1.0 m. "
            "(Aircraft-specific upper bound — heavy stores like "
            "AGM-86 ALCM rail variants top out around 5 m; the "
            "ground-rail 50 m envelope is irrelevant on a wing.)"
        ),
    )
    bore_diameter_m: Optional[float] = Field(
        None,
        ge=0.05,
        le=2.5,
        description=(
            "Bore diameter (m). Bound: [0.05, 2.5] — AIM-9 0.127 m."
        ),
    )
    tube_friction_coefficient: Optional[float] = Field(
        None,
        ge=0.0,
        le=1.0,
        description="Coulomb μ. Bound: [0, 1] — ball-bearing slick.",
    )
    tip_off_time_constant_s: Optional[float] = Field(
        None,
        ge=0.0,
        le=1.0,
        description="Tip-off τ (s). Bound: [0, 1] — tactical-grade.",
    )
    chamber_pressure_peak_Pa: Optional[float] = Field(
        None,
        ge=0.0,
        le=1.0e7,
        description=(
            "Boost-phase chamber pressure (Pa). Bound: [0, 1e7]."
        ),
    )
    chamber_burn_time_s: Optional[float] = Field(
        None,
        ge=0.0,
        le=600.0,
        description="Boost-phase burn duration (s).",
    )
    gravity_m_s2: Optional[float] = Field(
        None,
        gt=0.0,
        le=20.0,
        description="Gravity (m/s²). Bound: (0, 20].",
    )
    trigger: Optional[TriggerDict] = Field(
        None,
        description="Optional release-trigger override.",
    )


# ---------------------------------------------------------------------------
# Discriminator → schema map. Single source of truth — the validator
# below + the registry + the tests all read this dict so a future
# 11th archetype lands by adding ONE entry here (Rule #24 OCP).
# ---------------------------------------------------------------------------


LAUNCHER_TYPE_TO_SCHEMA: dict[str, type[_InnerType]] = {
    "free_body": FreeBodyLauncherConfig,
    "rail": RailLauncherConfig,
    "tube": TubeLauncherConfig,
    "soft_tube": SoftTubeLauncherConfig,
    "canister_vls": CanisterVlsLauncherConfig,
    "silo": SiloLauncherConfig,
    "tel": TelLauncherConfig,
    "tower": TowerLauncherConfig,
    "aircraft_pylon": AircraftPylonLauncherConfig,
    "aircraft_rail": AircraftRailLauncherConfig,
}


# ---------------------------------------------------------------------------
# Validator entry point — called from SimulationScenarioLaunchModeSpec +
# LaunchModeSpec's ``@model_validator(mode="after")``.
# ---------------------------------------------------------------------------


def validate_launcher_config(
    raw: Optional[Dict[str, Any]],
    launcher_type: Optional[str],
) -> Optional[Dict[str, Any]]:
    """Validate ``launcher_config`` against the schema picked by
    ``launcher_type``.

    Returns the dict unchanged on success (so downstream code that
    indexes the raw dict — Vue components, ``presets.build_simulator``,
    pybind ``jihad_py.launchers.create()`` — keeps working). Raises
    ``ValueError`` with the Rule #79 marker on drift; Pydantic chains
    the ``ValueError`` into the boundary's validation error stack so
    the operator sees ``HTTP 422`` with ``loc: ["body", "launchMode",
    "launcherConfig", "<inner_key>"]``.

    Contract matrix
    ===============

    ====================  =====================  =========================
    launcher_type         launcher_config        Behaviour
    ====================  =====================  =========================
    None (legacy draft)   any value              pass-through (legacy
                                                 path; no schema to
                                                 enforce)
    valid enum value      None                   pass-through (partial
                                                 draft — the operator
                                                 picked a type but
                                                 hasn't typed any keys)
    valid enum value      {}                     pass-through (every
                                                 field is Optional)
    valid enum value      {good keys}            dict echoed unchanged
    valid enum value      {bad keys}             ValueError (Rule #79)
    unknown enum value    any value              ValueError (Rule #79 —
                                                 a typo in launcher_type
                                                 is just as much a
                                                 silent-drift hazard as
                                                 a typo in a key name)
    ====================  =====================  =========================

    The unknown-discriminator branch is the only place this validator
    is stricter than the pattern in :mod:`missions_inner_types` — the
    rationale is that a typo in ``launcher_type`` would silently
    bypass every typed companion below (no schema picked ⇒ nothing
    to enforce), exactly the D-MIS-9 pattern this rule was founded to
    close.
    """
    if launcher_type is None or raw is None:
        return raw
    if not isinstance(raw, dict):
        raise ValueError(
            f"launcher_config must be an object/dict, got "
            f"{type(raw).__name__} (Rule #79 — Opaque Field "
            f"Discipline)"
        )

    schema_cls = LAUNCHER_TYPE_TO_SCHEMA.get(launcher_type)
    if schema_cls is None:
        # Unknown launcher_type. The Pydantic ``Literal`` field on
        # ``SimulationScenarioLaunchModeSpec.launcher_type`` already rejects
        # unknown values, but if a future enum value slips into the
        # persisted draft + the validator is reached without the
        # ``Literal`` catching it (e.g. via direct model_validate of
        # a hand-built dict), surface a Rule #79 error instead of
        # silently letting the launcher_config through.
        valid = ", ".join(sorted(LAUNCHER_TYPE_TO_SCHEMA.keys()))
        raise ValueError(
            f"unknown launcher_type '{launcher_type}'; expected one "
            f"of: {valid} (Rule #79 — Opaque Field Discipline)"
        )

    try:
        schema_cls.model_validate(raw)
    except ValidationError as e:
        # Re-raise as ValueError so the outer model's validator stack
        # picks it up + the operator sees a coherent
        # ``HTTP 422`` body.
        raise ValueError(
            f"launcher_config drift detected for launcher_type="
            f"'{launcher_type}' (Rule #79 — Opaque Field Discipline): "
            f"{e.errors()}"
        ) from e
    return raw


# ---------------------------------------------------------------------------
# Public registry — used by tools/check_opaque_fields.py to discover
# which Pydantic field on which model has which inner type.
#
# The discriminator-based schemas all share ONE registered validator
# function, but every archetype's schema is independently
# discoverable so the gate's class-existence checks can enumerate
# the 10 typed companions per archetype (one tuple per archetype +
# per host model).
# ---------------------------------------------------------------------------


def _binding(
    module: str, model: str, archetype: str, schema_cls: type[_InnerType],
) -> tuple[str, str, str, type[_InnerType]]:
    """Stable shape so the registry below mirrors
    :data:`missions_inner_types.OPAQUE_FIELD_BINDINGS`."""
    # The "field" slot encodes the archetype so the registry stays
    # unique per host model (Rule #14 — every gate entry has a
    # unique ``module.model.field`` triple).
    return (module, model, f"launcher_config:{archetype}", schema_cls)


def _bindings_for_hosts(
    hosts: tuple[tuple[str, str], ...],
) -> tuple[tuple[str, str, str, type[_InnerType]], ...]:
    out: list[tuple[str, str, str, type[_InnerType]]] = []
    for module, model in hosts:
        for archetype, schema_cls in LAUNCHER_TYPE_TO_SCHEMA.items():
            out.append(_binding(module, model, archetype, schema_cls))
    return tuple(out)


OPAQUE_FIELD_BINDINGS: tuple[
    tuple[str, str, str, type[_InnerType]], ...
] = _bindings_for_hosts(
    (
        ("missions", "SimulationScenarioLaunchModeSpec"),
        ("schemas", "LaunchModeSpec"),
    ),
)
