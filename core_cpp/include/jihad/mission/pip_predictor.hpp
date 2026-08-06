// SPDX-License-Identifier: Apache-2.0
// @req SR-MIS-005
// CATEGORY: design_only

//
// jihad/mission/pip_predictor.hpp — Predicted Impact Point estimator.
//
// Phase 3.5.4.
//
// During flight the GCS displays a "Predicted Impact Point" (PIP)
// overlay: where the warhead WOULD land if guidance terminated boost
// right now. This is the operator's primary cue for:
//   * Validating the rocket is still on track,
//   * Recording a range-envelope violation if PIP leaves acceptable bounds.
//
// Inputs:
//   * Current position (LLA), velocity (ENU m/s), altitude.
//   * Optional: gust + atmospheric variation parameters (used to widen
//     the 1-σ confidence ellipse).
//
// Outputs:
//   * PIPState: aim point lat/lon, time-to-impact, 1-σ ellipse.
//
// Strategy:
//   * Fast vacuum coast: derive (v, γ) from current state, propagate
//     ballistic vacuum to ground intersection. Closed-form.
//   * Atmosphere correction: simple drag-coefficient × q-bar integral
//     trim (within ~2 % for tactical regime).
//   * 1-σ ellipse: from gust σ propagated as ground-range/cross-range
//     standard deviations through the kinematic Jacobian.

#pragma once

#include "jihad/common/types.hpp"
#include "jihad/mission/types.hpp"

#include <string>

namespace jihad::mission {

// Live state input.
struct PIPInputs {
    Scalar lat_rad = 0.0;
    Scalar lon_rad = 0.0;
    Scalar alt_m = 0.0;
    // Velocity in local ENU frame (m/s).
    Scalar v_east_mps = 0.0;
    Scalar v_north_mps = 0.0;
    Scalar v_up_mps = 0.0;
    // Estimated 1-σ horizontal wind disturbance (m/s) — broadens
    // the confidence ellipse.
    Scalar wind_sigma_mps = 5.0;
    // Confidence-ellipse mass-coefficient sensitivity ($\partial R / \partial m$
    // in m/kg) — affects ellipse semi-major axis. Defaults to 0.
    Scalar d_range_d_mass_m_per_kg = 0.0;
    Scalar mass_sigma_kg = 0.0;
};

// Compute the PIP for the current state. Returns a `PIPState` from
// `mission::types.hpp` with all fields populated.
PIPState predict_pip(const PIPInputs& inputs);

// Convenience: time-to-impact only (seconds). Useful for HUD countdown.
Scalar tti_seconds(const PIPInputs& inputs);

}  // namespace jihad::mission
