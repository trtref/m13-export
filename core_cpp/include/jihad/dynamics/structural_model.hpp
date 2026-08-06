/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional

// jihad/dynamics/structural_model.hpp — reduced-order section-load check.
//
// J-R3.6.2 (DAL B). Closes vaporware: Page12Frame.vue had no backend.
//
// The closed-form section equations are exact only for a straight, uniform,
// isotropic circular annulus under Saint-Venant section resultants:
//   sigma_axial = |N| / A
//   sigma_bend  = |M_b| R / I
//   tau_torsion = |T| R / J, J = 2 I
//   sigma_vm    = sqrt((sigma_axial + sigma_bend)^2 + 3 tau_torsion^2)
//
// A Simulator snapshot carries *rigid-body* resultant forces/moments, not
// internal loads at a specific structural cut.  Such values may be emitted as
// a reduced-order advisory estimate, but MUST NOT produce a strength margin or
// failure verdict.  A strength verdict is enabled only when BOTH the material
// properties and the supplied section resultants are explicitly qualified.
// This prevents the old false claim that a wall-thickness slider plus a
// hard-coded 6061-T6 strength was a flight-clearance calculation.
//
// References
// ----------
// - NASA CR-112002: hollow circular beam bending section relation.
// - NASA SP-8007 (rev. 2023): shell buckling requires a dedicated shell model;
//   it is intentionally outside this reduced-order section calculation.
//
// @req SR-STR-001 (envelope monitoring), SR-STR-002 (Q-alpha limit),
//      SR-STR-003 (G-load limit), SR-PER-002 (max-altitude / over-energy)

#pragma once

#include "jihad/common/types.hpp"

#include <string>
#include <vector>

namespace jihad::dynamics {

// ---------------------------------------------------------------------------
// Spec — time-invariant structural envelope (typically loaded from
// rocket YAML and held by the Simulator).
// ---------------------------------------------------------------------------
struct StructuralSpec {
    std::string airframe_material = "unspecified";
    std::string material_strength_source;
    bool material_strengths_qualified = false;

    // Optional authored envelope limits. Zero means disabled; there are no
    // hidden vehicle-independent tactical defaults.
    Scalar q_alpha_limit_pa_rad = 0.0;      // Pa·rad
    Scalar axial_g_limit = 0.0;             // dimensionless g
    Scalar lateral_g_limit = 0.0;           // dimensionless g
    Scalar bending_moment_limit_Nm = 0.0;   // 0 = disabled

    // Strength data are unusable until material_strengths_qualified is true
    // and material/source are explicit. Geometry alone still produces raw,
    // advisory section-stress estimates.
    Scalar ultimate_stress_pa = 0.0;
    Scalar yield_stress_pa = 0.0;
    Scalar wall_thickness_m = 0.0;
    Scalar tube_outer_radius_m = 0.0;
    Scalar safety_factor_ultimate = 1.5;
    Scalar safety_factor_yield = 1.25;
};

// ---------------------------------------------------------------------------
// Live Loads — supplied by the simulator each step.
// ---------------------------------------------------------------------------
struct StructuralLoads {
    Scalar dynamic_pressure_pa = 0.0;       // q
    Scalar angle_of_attack_rad = 0.0;       // alpha (total, magnitude)
    Scalar axial_g = 0.0;                   // g_x  (signed; we compare |·|)
    Scalar lateral_g = 0.0;                 // g_lat (resultant magnitude)
    Scalar axial_force_N = 0.0;              // internal N when qualified
    Scalar bending_moment_Nm = 0.0;          // internal M_b when qualified
    Scalar torsional_moment_Nm = 0.0;        // internal T when qualified
    bool section_resultants_qualified = false;
};

// ---------------------------------------------------------------------------
// Verdict — per-axis envelope check.
// ---------------------------------------------------------------------------
// CLOSED-ENUM (Rule #24): adding StructuralAxis requires:
//   - structural_model.cpp envelope-check branch per axis
//   - per-axis limit fields in StructuralLimits
//   - test_structural_model.cpp + Page18Thermal / Page19Review consumers
//   - DAL B reviewer pass (drives airframe-failure reporting)
// Rationale: 5 axes cover the canonical airframe structural envelope
// (q·α, axial g, lateral g, bending moment, stress). A new axis =
// new failure mode (e.g. torsion) with bespoke envelope limit.
enum class StructuralAxis {
    QAlpha,
    AxialG,
    LateralG,
    BendingMoment,
    Stress,
};

// CLOSED-ENUM (Rule #24): adding StructuralVerdict requires:
//   - structural_model.cpp margin-band classification branch
//   - test_structural_model.cpp + design-time q_envelope mapping
//   - DAL B reviewer pass (drives go/no-go on structural margin)
// Rationale: 5 verdicts cover the standard structural-margin lattice
// (Nominal margin≥1.5 / Warning ≥1.0 / Exceeded ≥0.7 / Catastrophic <0.7
// / Disabled — limit not provided). Margin thresholds are industry
// standard (Sutton); a new value = new margin policy.
enum class StructuralVerdict {
    Nominal,           // margin >= 1.5
    Warning,           // 1.0 <= margin < 1.5  (close to limit)
    Exceeded,          // 0.7 <= margin < 1.0  (over the limit)
    Catastrophic,      // margin < 0.7         (qualified limit severely exceeded)
    Disabled,          // limit not provided
};

struct StructuralCheck {
    bool envelope_violated = false;
    std::vector<StructuralAxis> violated_axes;
    StructuralVerdict q_alpha_verdict = StructuralVerdict::Disabled;
    StructuralVerdict axial_g_verdict = StructuralVerdict::Disabled;
    StructuralVerdict lateral_g_verdict = StructuralVerdict::Disabled;
    StructuralVerdict bending_moment_verdict = StructuralVerdict::Disabled;
    StructuralVerdict stress_verdict = StructuralVerdict::Disabled;

    // Per-axis margin = limit / |actual|.  ≥ 1 means within envelope.
    Scalar q_alpha_margin = 1.0;
    Scalar axial_g_margin = 1.0;
    Scalar lateral_g_margin = 1.0;
    Scalar bending_moment_margin = 1.0;
    Scalar stress_margin = 1.0;

    // Raw section estimates are always available with valid tube geometry.
    // They become a decision-capable margin only when stress_margin_available
    // is true. The simulator intentionally leaves it false because its loads
    // are rigid-body resultants rather than internal section resultants.
    Scalar axial_stress_pa = 0.0;
    Scalar bending_stress_pa = 0.0;
    Scalar torsional_shear_pa = 0.0;
    Scalar von_mises_stress_pa = 0.0;
    bool stress_margin_available = false;
    bool section_resultants_qualified = false;

    Scalar worst_margin = 1.0;
};

// ---------------------------------------------------------------------------
// StructuralModel — main class
//
// Stateless (no integration) — every check_envelope() call is a pure
// function of (StructuralSpec, StructuralLoads).  Suitable for
// constexpr-friendly real-time loops.
// ---------------------------------------------------------------------------
class StructuralModel {
   public:
    explicit StructuralModel(StructuralSpec spec);

    // Pure check — does not store state.  Safe to call from any thread.
    StructuralCheck check_envelope(const StructuralLoads& loads) const;

    // Pure helpers — public for testing.
    static Scalar tube_section_area_m2(Scalar outer_r, Scalar wall_t);
    static Scalar tube_section_inertia_m4(Scalar outer_r, Scalar wall_t);
    static Scalar tube_polar_inertia_m4(Scalar outer_r, Scalar wall_t);

    // Returns Pa.  mass_kg + g converts axial g to axial force; we use it
    // here to derive an axial stress estimate for the worst-case sec.
    static Scalar axial_stress_pa(Scalar mass_kg, Scalar axial_g_metric,
                                  Scalar section_area_m2);
    static Scalar axial_stress_from_force_pa(Scalar axial_force_N,
                                             Scalar section_area_m2);
    static Scalar bending_stress_pa(Scalar bending_moment_Nm,
                                    Scalar outer_r, Scalar inertia_m4);
    static Scalar torsional_shear_pa(Scalar torsional_moment_Nm,
                                     Scalar outer_r, Scalar polar_inertia_m4);
    static Scalar von_mises_stress_pa(Scalar normal_stress_pa,
                                      Scalar shear_stress_pa);

    // Read-only accessors
    const StructuralSpec& spec() const noexcept { return spec_; }

   private:
    StructuralSpec spec_;
};

// ---------------------------------------------------------------------------
// Helper for UI / docs — verdict to short string.
// ---------------------------------------------------------------------------
const char* verdict_label(StructuralVerdict v) noexcept;
const char* axis_label(StructuralAxis a) noexcept;

}  // namespace jihad::dynamics
