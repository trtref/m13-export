// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only

// jihad/design/tw_ratio.hpp — Liftoff thrust-to-weight ratio.
//
// Standard gravity is taken from jihad::constants::G0 (9.80665 m/s²) so that
// any change to that constant propagates uniformly across the codebase.
//
// Engineering use:
//   T/W < 1.0  → vehicle cannot lift off (negative net acceleration)
//   T/W < 1.5  → marginal — high gravity loss, requires near-vertical launch
//   T/W ≈ 2-5  → typical tactical / sounding rocket sweet spot
//   T/W > 7    → high acceleration, structural stress, may exceed q-limit early
//
// The ratio reported here is *liftoff* T/W (max thrust / wet mass · g₀).
// Mid-burn T/W rises as propellant depletes; this is captured by the
// optional `propellant_fraction_remaining` parameter.

#pragma once

#include "jihad/design/design_spec.hpp"

namespace jihad::design {

// T/W at given propellant fraction. fraction=1.0 → liftoff (full tank).
double compute_tw_ratio(const DesignSpec& spec, double propellant_fraction_remaining = 1.0);

// Convenience: liftoff T/W (= full-tank).
double compute_tw_ratio_liftoff(const DesignSpec& spec);

// Convenience: burnout T/W (dry mass).
double compute_tw_ratio_burnout(const DesignSpec& spec);

}  // namespace jihad::design
