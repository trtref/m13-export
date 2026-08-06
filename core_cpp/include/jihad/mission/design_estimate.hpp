// SPDX-License-Identifier: Apache-2.0
// @req SR-MIS-007 @req SR-MIS-008
// CATEGORY: design_only

//
// jihad/mission/design_estimate.hpp — shared closed-form atmosphere + heating
// helpers for the design-time mission planners (glide / data-collection).
//
// Rule #23: extracted so the planners share ONE derivation instead of
// copy-pasting ρ(h) + Sutton-Graves (was duplicated across glide_solver.cpp and
// data_collection_planner.cpp). For the runtime 6-DOF use the full ISA model in
// dynamics/atmosphere.cpp; these are the planners' closed-form ESTIMATES
// (Rule #34 — the Stage-4 6-DOF is authoritative).
//
#pragma once

#include "jihad/mission/types.hpp"

#include <algorithm>
#include <cmath>

namespace jihad::mission::estimate {

// Design-time exponential atmosphere density (kg/m³): troposphere +
// lower-stratosphere two-layer fit.
inline Scalar air_density_kg_m3(Scalar altitude_m) {
    const Scalar h = std::max(Scalar{0.0}, altitude_m);
    if (h < 11000.0) {
        return Scalar{1.225} * std::exp(-h / Scalar{8000.0});
    }
    return Scalar{0.36} * std::exp(-(h - Scalar{11000.0}) / Scalar{6000.0});
}

// Sutton-Graves stagnation-point convective-heating constant (SI; W·m⁻²·
// (kg/m³)⁻⁰·⁵·(m/s)⁻³). allow-hardcoded-physics: documented model coefficient
// (Sutton & Graves, NASA TR R-376, 1971) — Rule #37 taxonomy (model coeff).
inline constexpr Scalar kSuttonGraves = Scalar{1.7415e-4};

// Nominal hypersonic-vehicle nose radius (m). allow-hardcoded-physics:
// documented model nominal (Rule #37) — the per-vehicle nose radius is not
// carried by the planner inputs; heating still varies with ρ and v³.
inline constexpr Scalar kNominalNoseRadius_m = Scalar{0.10};

// Sutton-Graves stagnation-point convective heating rate (W/m²):
//   q̇ = k · sqrt(ρ / R_n) · v³.
inline Scalar sutton_graves_heating_w_m2(
    Scalar rho_kg_m3, Scalar speed_mps,
    Scalar nose_radius_m = kNominalNoseRadius_m) {
    const Scalar rho = std::max(Scalar{0.0}, rho_kg_m3);
    const Scalar rn = std::max(Scalar{1e-3}, nose_radius_m);
    return kSuttonGraves * std::sqrt(rho / rn) * speed_mps * speed_mps *
           speed_mps;
}

}  // namespace jihad::mission::estimate
