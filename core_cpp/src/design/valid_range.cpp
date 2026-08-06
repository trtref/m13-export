/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// valid_range.cpp — Physics-derived slider bounds (N4, SR-UX-039).
//
// CATEGORY: design_only

#include "jihad/design/valid_range.hpp"
#include <algorithm>
#include <cmath>

namespace jihad::design {

// Constraint constants
static constexpr double FINENESS_MIN = 6.0;
static constexpr double FINENESS_MAX = 20.0;
static constexpr double NOSE_FRAC_MIN = 0.10;   // nose ≥ 10% of body length
static constexpr double NOSE_FRAC_MAX = 0.50;   // nose ≤ 50% of body length
static constexpr double FIN_SPAN_MIN_FACTOR = 0.3;  // ≥ 0.3× body diameter
static constexpr double FIN_SPAN_MAX_FACTOR = 3.0;  // ≤ 3× body diameter
static constexpr double FIN_CHORD_MIN_M = 0.01;
static constexpr double PROP_FRAC_MAX = 0.70;   // propellant ≤ 70% of total mass
static constexpr double TW_MIN = 1.2;           // T/W ≥ 1.2 at liftoff
static constexpr double TW_MAX = 20.0;
static constexpr double G0 = 9.80665;

FieldRange valid_range_for_field(
    const std::string& field_path,
    const DesignSpec& spec)
{
    FieldRange r;

    if (field_path == "body.length_m") {
        const double d = spec.body.diameter_m;
        r.min  = std::max(0.1, d * FINENESS_MIN);
        r.max  = d * FINENESS_MAX;
        r.step = 0.01;
        r.binding_constraints.push_back(
            "fineness ratio [" + std::to_string(int(FINENESS_MIN))
            + ", " + std::to_string(int(FINENESS_MAX)) + "]");
    }
    else if (field_path == "body.diameter_m") {
        const double L = spec.nose.length_m + spec.body.length_m;
        r.min  = std::max(0.01, L / FINENESS_MAX);
        r.max  = L / FINENESS_MIN;
        r.step = 0.001;
        r.binding_constraints.push_back(
            "fineness ratio [" + std::to_string(int(FINENESS_MIN))
            + ", " + std::to_string(int(FINENESS_MAX)) + "]");
    }
    else if (field_path == "nose.length_m") {
        const double body = spec.body.length_m;
        r.min  = std::max(0.01, body * NOSE_FRAC_MIN);
        r.max  = body * NOSE_FRAC_MAX;
        r.step = 0.01;
        r.binding_constraints.push_back("nose 10-50% of body length");
    }
    else if (field_path == "fins_tail.root_chord_m") {
        const double body = spec.body.length_m;
        r.min  = FIN_CHORD_MIN_M;
        r.max  = body * 0.40;  // fin chord ≤ 40% of body
        r.step = 0.005;
        r.binding_constraints.push_back("fin chord <= 40% body length");
    }
    else if (field_path == "fins_tail.semi_span_m") {
        const double d = spec.body.diameter_m;
        r.min  = d * FIN_SPAN_MIN_FACTOR;
        r.max  = d * FIN_SPAN_MAX_FACTOR;
        r.step = 0.005;
        r.binding_constraints.push_back(
            "fin span [0.3x, 3x] body diameter");
    }
    else if (field_path == "fins_tail.count") {
        r.min  = 3.0;
        r.max  = 6.0;
        r.step = 1.0;
        r.binding_constraints.push_back("3-6 fins");
    }
    else if (field_path == "mass_propellant_kg") {
        // J-R7.10.6 — include payload in the static mass envelope so
        // the operator's propellant-fraction guidance reflects the
        // ACTUAL liftoff mass (vehicle dry + warhead/cargo), not just
        // the bare stack. Pre-J-R7.10.6 specs (payload=0) are bit-exact.
        const double m_dry = total_dry_mass_kg(spec);
        r.min  = 0.0;
        r.max  = m_dry * PROP_FRAC_MAX / (1.0 - PROP_FRAC_MAX);
        r.step = 0.1;
        r.binding_constraints.push_back("propellant <= 70% of total mass");
    }
    else if (field_path == "thrust_max_N") {
        // J-R7.10.6 — total mass includes payload so the T/W envelope
        // bounds the operator-authored payload correctly (a 5 kN ATGM
        // with a 158 kg warhead must clear T/W ≥ TW_MIN against the
        // full liftoff mass, not just the empty airframe).
        const double m_total = total_mass_kg(spec, 1.0);
        r.min  = m_total * G0 * TW_MIN;
        r.max  = m_total * G0 * TW_MAX;
        r.step = 10.0;
        r.binding_constraints.push_back(
            "T/W liftoff [" + std::to_string(int(TW_MIN))
            + ", " + std::to_string(int(TW_MAX)) + "]");
    }
    else if (field_path == "burn_time_s") {
        r.min  = 0.5;
        r.max  = 120.0;
        r.step = 0.5;
        r.binding_constraints.push_back("burn time 0.5-120s");
    }
    else {
        // Unknown field — return a safe wide range
        r.min  = 0.0;
        r.max  = 1e6;
        r.step = 0.01;
    }

    // Sanity: ensure min < max
    if (r.min >= r.max) {
        r.max = r.min + r.step;
    }

    return r;
}

}  // namespace jihad::design
