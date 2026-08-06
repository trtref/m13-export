#pragma once
// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only

// valid_range.hpp — Physics-derived slider bounds (N4, SR-UX-039).
//
// Given a partial DesignSpec and a field name, returns the physically
// valid range for that field.  Constraints are purely analytical —
// no simulation.  Examples:
//   • "body.length_m" bounded by fineness ∈ [6, 20]
//   • "fins_tail.semi_span_m" bounded by body diameter
//   • "mass_propellant_kg" bounded by dry mass ratio

#include <string>
#include <vector>
#include "jihad/design/design_spec.hpp"

namespace jihad::design {

struct FieldRange {
    double min   = 0.0;
    double max   = 1.0;
    double step  = 0.01;
    std::vector<std::string> binding_constraints;  // human-readable
};

/// Compute the valid range for `field_path` given the current partial spec.
/// Known fields:
///   "body.length_m", "body.diameter_m",
///   "nose.length_m",
///   "fins_tail.root_chord_m", "fins_tail.semi_span_m", "fins_tail.count",
///   "mass_propellant_kg", "thrust_max_N", "burn_time_s"
FieldRange valid_range_for_field(
    const std::string& field_path,
    const DesignSpec& spec
);

}  // namespace jihad::design
