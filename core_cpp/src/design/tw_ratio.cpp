// SPDX-License-Identifier: Apache-2.0
// jihad/design/tw_ratio.cpp — Liftoff thrust-to-weight ratio.
//
// CATEGORY: design_only

#include "jihad/design/tw_ratio.hpp"
#include "jihad/common/types.hpp"

namespace jihad::design {

double compute_tw_ratio(const DesignSpec& spec, double propellant_fraction_remaining) {
    const double mass = total_mass_kg(spec, propellant_fraction_remaining);
    if (mass <= 0.0) return 0.0;
    if (spec.thrust_max_N <= 0.0) return 0.0;
    return spec.thrust_max_N / (mass * jihad::constants::G0);
}

double compute_tw_ratio_liftoff(const DesignSpec& spec) {
    return compute_tw_ratio(spec, 1.0);
}

double compute_tw_ratio_burnout(const DesignSpec& spec) {
    return compute_tw_ratio(spec, 0.0);
}

}  // namespace jihad::design
