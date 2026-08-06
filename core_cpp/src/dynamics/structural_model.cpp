// SPDX-License-Identifier: Apache-2.0
// jihad/dynamics/structural_model.cpp — Implementation.
//
// CATEGORY: flight_optional

#include "jihad/common/no_exceptions.hpp"
#include "jihad/dynamics/structural_model.hpp"

#include <algorithm>
#include <cmath>
#include <limits>
#include <sstream>
#include <stdexcept>

#include "jihad/common/types.hpp"

namespace jihad::dynamics {

namespace {

constexpr Scalar kEpsilon = 1e-12;

// Categorize a margin (limit/actual) into a verdict.
StructuralVerdict categorize(Scalar margin) noexcept
{
    if (!std::isfinite(margin) || margin >= 1.5) {
        return StructuralVerdict::Nominal;
    }
    if (margin >= 1.0) {
        return StructuralVerdict::Warning;
    }
    if (margin >= 0.7) {
        return StructuralVerdict::Exceeded;
    }
    return StructuralVerdict::Catastrophic;
}

// Compute margin = limit / |actual|.  If actual is ~0, returns +inf.
Scalar safe_margin(Scalar limit, Scalar actual_magnitude) noexcept
{
    if (actual_magnitude < kEpsilon) {
        return std::numeric_limits<Scalar>::infinity();
    }
    return limit / actual_magnitude;
}

}  // namespace

// ---------------------------------------------------------------------------
StructuralModel::StructuralModel(StructuralSpec spec)
    : spec_(std::move(spec))
{
    if (!std::isfinite(spec_.q_alpha_limit_pa_rad)
        || !std::isfinite(spec_.axial_g_limit)
        || !std::isfinite(spec_.lateral_g_limit)
        || !std::isfinite(spec_.bending_moment_limit_Nm)
        || spec_.q_alpha_limit_pa_rad < 0.0
        || spec_.axial_g_limit < 0.0
        || spec_.lateral_g_limit < 0.0
        || spec_.bending_moment_limit_Nm < 0.0) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "StructuralSpec envelope limits must be finite and >= 0; "
            "zero explicitly disables an unauthored limit."));
    }
    if (spec_.wall_thickness_m < 0.0 || spec_.tube_outer_radius_m < 0.0) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "StructuralSpec geometry must be non-negative."));
    }
    if (spec_.wall_thickness_m > spec_.tube_outer_radius_m) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "StructuralSpec wall_thickness_m must be ≤ tube_outer_radius_m."));
    }
    // J-R7.7.5.24 — Rule #12 (Adversarial Input Hardening, DAL ≥ B).
    //
    // Reject non-finite geometry scalars BEFORE they reach the
    // tick-body bending-stress computation. ``NaN < 0`` is false in
    // IEEE 754, so the negative-rejection above lets NaN through —
    // explicitly fail-loud here. ``Inf`` is also unphysical for a
    // wall thickness and would produce ``inf * 0`` (NaN) inside the
    // hollow-tube inertia formula.
    //
    // @req SR-STR-WIRE-001 (Rule #12 clause)
    if (!std::isfinite(spec_.wall_thickness_m) ||
        !std::isfinite(spec_.tube_outer_radius_m) ||
        !std::isfinite(spec_.ultimate_stress_pa) ||
        !std::isfinite(spec_.yield_stress_pa) ||
        !std::isfinite(spec_.safety_factor_ultimate) ||
        !std::isfinite(spec_.safety_factor_yield)) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "StructuralSpec geometry/material fields must be finite "
            "(no NaN/Inf). Rule #12 adversarial-input guard."));
    }
    if (spec_.safety_factor_ultimate < 1.0
        || spec_.safety_factor_yield < 1.0) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "StructuralSpec safety factors must be >= 1."));
    }
    if (spec_.material_strengths_qualified) {
        if (spec_.ultimate_stress_pa <= 0.0
            || spec_.yield_stress_pa <= 0.0
            || spec_.ultimate_stress_pa < spec_.yield_stress_pa
            || spec_.airframe_material.empty()
            || spec_.airframe_material == "unspecified"
            || spec_.material_strength_source.empty()) {
            JIHAD_THROW_OR_TRAP(std::invalid_argument(
                "Qualified structural strength requires an explicit material, "
                "source, positive yield/ultimate strengths, and ultimate >= "
                "yield."));
        }
    } else if (spec_.ultimate_stress_pa != 0.0
               || spec_.yield_stress_pa != 0.0) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "Unauthenticated material strengths are forbidden: set both "
            "strengths to zero or provide explicit qualification + source."));
    }
}

// ---------------------------------------------------------------------------
Scalar StructuralModel::tube_section_area_m2(Scalar outer_r, Scalar wall_t)
{
    if (outer_r <= 0.0 || wall_t <= 0.0 || wall_t > outer_r) {
        return 0.0;
    }
    const Scalar inner_r = outer_r - wall_t;
    return Scalar(jihad::constants::PI)
           * (outer_r * outer_r - inner_r * inner_r);
}

// ---------------------------------------------------------------------------
Scalar StructuralModel::tube_section_inertia_m4(Scalar outer_r, Scalar wall_t)
{
    if (outer_r <= 0.0 || wall_t <= 0.0 || wall_t > outer_r) {
        return 0.0;
    }
    const Scalar inner_r = outer_r - wall_t;
    // I = (pi/4) * (R^4 - r^4)  for a hollow circular cross-section.
    return Scalar(jihad::constants::PI) / 4.0
           * (outer_r * outer_r * outer_r * outer_r
              - inner_r * inner_r * inner_r * inner_r);
}

// ---------------------------------------------------------------------------
Scalar StructuralModel::tube_polar_inertia_m4(Scalar outer_r, Scalar wall_t)
{
    // For a circular annulus, J = 2 I exactly.
    return Scalar{2.0} * tube_section_inertia_m4(outer_r, wall_t);
}

// ---------------------------------------------------------------------------
Scalar StructuralModel::axial_stress_pa(Scalar mass_kg, Scalar axial_g_metric,
                                        Scalar section_area_m2)
{
    if (section_area_m2 <= 0.0) {
        return 0.0;
    }
    // F = m * a = m * (g_metric)  where g_metric is in m/s².
    const Scalar force_N = mass_kg * axial_g_metric;
    return std::abs(force_N) / section_area_m2;
}

// ---------------------------------------------------------------------------
Scalar StructuralModel::axial_stress_from_force_pa(
    Scalar axial_force_N, Scalar section_area_m2)
{
    if (section_area_m2 <= 0.0) {
        return 0.0;
    }
    return std::abs(axial_force_N) / section_area_m2;
}

// ---------------------------------------------------------------------------
Scalar StructuralModel::bending_stress_pa(Scalar bending_moment_Nm,
                                          Scalar outer_r,
                                          Scalar inertia_m4)
{
    if (inertia_m4 <= 0.0) {
        return 0.0;
    }
    return std::abs(bending_moment_Nm) * outer_r / inertia_m4;
}

// ---------------------------------------------------------------------------
Scalar StructuralModel::torsional_shear_pa(Scalar torsional_moment_Nm,
                                           Scalar outer_r,
                                           Scalar polar_inertia_m4)
{
    if (polar_inertia_m4 <= 0.0) {
        return 0.0;
    }
    return std::abs(torsional_moment_Nm) * outer_r / polar_inertia_m4;
}

// ---------------------------------------------------------------------------
Scalar StructuralModel::von_mises_stress_pa(Scalar normal_stress_pa,
                                            Scalar shear_stress_pa)
{
    return std::sqrt(normal_stress_pa * normal_stress_pa
                     + Scalar{3.0} * shear_stress_pa * shear_stress_pa);
}

// ---------------------------------------------------------------------------
StructuralCheck StructuralModel::check_envelope(
    const StructuralLoads& loads) const
{
    if (!std::isfinite(loads.dynamic_pressure_pa)
        || !std::isfinite(loads.angle_of_attack_rad)
        || !std::isfinite(loads.axial_g)
        || !std::isfinite(loads.lateral_g)
        || !std::isfinite(loads.axial_force_N)
        || !std::isfinite(loads.bending_moment_Nm)
        || !std::isfinite(loads.torsional_moment_Nm)) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "StructuralLoads must be finite (no NaN/Inf)."));
    }
    StructuralCheck check;
    check.section_resultants_qualified = loads.section_resultants_qualified;

    // ─── Axis 1: Q-alpha ───
    if (spec_.q_alpha_limit_pa_rad > 0.0) {
        const Scalar q_alpha = loads.dynamic_pressure_pa
                             * std::abs(loads.angle_of_attack_rad);
        const Scalar margin = safe_margin(spec_.q_alpha_limit_pa_rad, q_alpha);
        check.q_alpha_margin = margin;
        check.q_alpha_verdict = categorize(margin);
        if (check.q_alpha_verdict == StructuralVerdict::Exceeded ||
            check.q_alpha_verdict == StructuralVerdict::Catastrophic) {
            check.envelope_violated = true;
            check.violated_axes.push_back(StructuralAxis::QAlpha);
        }
    } else {
        check.q_alpha_margin = std::numeric_limits<Scalar>::infinity();
    }

    // ─── Axis 2: Axial G ───
    if (spec_.axial_g_limit > 0.0) {
        const Scalar margin =
            safe_margin(spec_.axial_g_limit, std::abs(loads.axial_g));
        check.axial_g_margin = margin;
        check.axial_g_verdict = categorize(margin);
        if (check.axial_g_verdict == StructuralVerdict::Exceeded ||
            check.axial_g_verdict == StructuralVerdict::Catastrophic) {
            check.envelope_violated = true;
            check.violated_axes.push_back(StructuralAxis::AxialG);
        }
    } else {
        check.axial_g_margin = std::numeric_limits<Scalar>::infinity();
    }

    // ─── Axis 3: Lateral G ───
    if (spec_.lateral_g_limit > 0.0) {
        const Scalar margin =
            safe_margin(spec_.lateral_g_limit, std::abs(loads.lateral_g));
        check.lateral_g_margin = margin;
        check.lateral_g_verdict = categorize(margin);
        if (check.lateral_g_verdict == StructuralVerdict::Exceeded ||
            check.lateral_g_verdict == StructuralVerdict::Catastrophic) {
            check.envelope_violated = true;
            check.violated_axes.push_back(StructuralAxis::LateralG);
        }
    } else {
        check.lateral_g_margin = std::numeric_limits<Scalar>::infinity();
    }

    // ─── Axis 4: Bending Moment (optional) ───
    if (spec_.bending_moment_limit_Nm > 0.0
        && loads.section_resultants_qualified) {
        const Scalar margin = safe_margin(
            spec_.bending_moment_limit_Nm,
            std::abs(loads.bending_moment_Nm));
        check.bending_moment_margin = margin;
        check.bending_moment_verdict = categorize(margin);
        if (check.bending_moment_verdict == StructuralVerdict::Exceeded ||
            check.bending_moment_verdict == StructuralVerdict::Catastrophic) {
            check.envelope_violated = true;
            check.violated_axes.push_back(StructuralAxis::BendingMoment);
        }
    } else {
        check.bending_moment_verdict = StructuralVerdict::Disabled;
        check.bending_moment_margin =
            std::numeric_limits<Scalar>::infinity();
    }

    // ─── Raw reduced-order section stresses ───
    if (spec_.tube_outer_radius_m > 0.0
        && spec_.wall_thickness_m > 0.0) {
        const Scalar area = tube_section_area_m2(
            spec_.tube_outer_radius_m, spec_.wall_thickness_m);
        const Scalar I = tube_section_inertia_m4(
            spec_.tube_outer_radius_m, spec_.wall_thickness_m);
        const Scalar J = tube_polar_inertia_m4(
            spec_.tube_outer_radius_m, spec_.wall_thickness_m);
        check.axial_stress_pa = axial_stress_from_force_pa(
            loads.axial_force_N, area);
        check.bending_stress_pa = bending_stress_pa(
            loads.bending_moment_Nm, spec_.tube_outer_radius_m, I);
        check.torsional_shear_pa = torsional_shear_pa(
            loads.torsional_moment_Nm, spec_.tube_outer_radius_m, J);
        const Scalar worst_normal = check.axial_stress_pa
                                  + check.bending_stress_pa;
        check.von_mises_stress_pa = von_mises_stress_pa(
            worst_normal, check.torsional_shear_pa);

        // A strength verdict is legal only for explicit material data AND
        // genuine internal section resultants. Simulator rigid-body moments
        // deliberately fail this gate and remain advisory telemetry.
        if (spec_.material_strengths_qualified
            && loads.section_resultants_qualified) {
            const Scalar yield_allowable = spec_.yield_stress_pa
                                         / spec_.safety_factor_yield;
            const Scalar ultimate_allowable = spec_.ultimate_stress_pa
                                            / spec_.safety_factor_ultimate;
            const Scalar allowable = std::min(yield_allowable,
                                               ultimate_allowable);
            const Scalar margin = safe_margin(allowable,
                                              check.von_mises_stress_pa);
            check.stress_margin = margin;
            check.stress_margin_available = true;
            check.stress_verdict = categorize(margin);
            if (check.stress_verdict == StructuralVerdict::Exceeded ||
                check.stress_verdict == StructuralVerdict::Catastrophic) {
                check.envelope_violated = true;
                check.violated_axes.push_back(StructuralAxis::Stress);
            }
        } else {
            check.stress_verdict = StructuralVerdict::Disabled;
            check.stress_margin = std::numeric_limits<Scalar>::infinity();
        }
    } else {
        check.stress_verdict = StructuralVerdict::Disabled;
        check.stress_margin = std::numeric_limits<Scalar>::infinity();
    }

    // ─── Worst margin (smallest finite) ───
    Scalar worst = std::numeric_limits<Scalar>::infinity();
    auto take_min = [&](Scalar m) {
        if (std::isfinite(m)) worst = std::min(worst, m);
    };
    take_min(check.q_alpha_margin);
    take_min(check.axial_g_margin);
    take_min(check.lateral_g_margin);
    take_min(check.bending_moment_margin);
    take_min(check.stress_margin);
    if (!std::isfinite(worst)) {
        worst = 1.0;  // no axis active
    }
    check.worst_margin = worst;

    return check;
}

// ---------------------------------------------------------------------------
const char* verdict_label(StructuralVerdict v) noexcept
{
    switch (v) {
        case StructuralVerdict::Nominal:      return "nominal";
        case StructuralVerdict::Warning:      return "warning";
        case StructuralVerdict::Exceeded:     return "exceeded";
        case StructuralVerdict::Catastrophic: return "catastrophic";
        case StructuralVerdict::Disabled:     return "disabled";
    }
    return "unknown";
}

const char* axis_label(StructuralAxis a) noexcept
{
    switch (a) {
        case StructuralAxis::QAlpha:        return "q_alpha";
        case StructuralAxis::AxialG:        return "axial_g";
        case StructuralAxis::LateralG:      return "lateral_g";
        case StructuralAxis::BendingMoment: return "bending_moment";
        case StructuralAxis::Stress:        return "stress";
    }
    return "unknown";
}

}  // namespace jihad::dynamics
