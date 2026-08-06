// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential

// jihad/dynamics/thrust_result.hpp — Common propulsion output struct.
//
// Extracted from propulsion.hpp (J-PROP.A.1) so that the IPropulsionSource
// interface (propulsion_source.hpp) can return it WITHOUT a circular include
// back into propulsion.hpp (which now inherits the interface).
//
#pragma once

#include "jihad/common/types.hpp"

namespace jihad::dynamics {

// ---------------------------------------------------------------------------
// Output of every propulsion source (curve lookup OR live engine).
// ---------------------------------------------------------------------------
struct ThrustResult {
    Scalar thrust;                // N (final, post altitude correction)
    Scalar thrust_base;           // N (pre-pressure term × thrust_scale)
    Scalar thrust_pressure_gain;  // N (altitude correction term)
    Scalar mass_flow;             // kg/s (fuel-only for air-breathing engines)
    Scalar specific_impulse;      // s (= thrust / (mdot * g0))
    bool motor_on;
};

}  // namespace jihad::dynamics
