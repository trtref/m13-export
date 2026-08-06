// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential

// jihad/common/temporal.hpp — deterministic authored-time boundary semantics.

#pragma once

#include "jihad/common/types.hpp"

#include <algorithm>
#include <cmath>
#include <limits>

namespace jihad::temporal {

// A decimal event boundary is generally not represented by the same binary
// value as a clock accumulated in fixed integration steps. The scale-aware
// allowance is many orders of magnitude below every supported integration
// step, so it recognizes the authored tick without pulling an event into the
// preceding physical tick.
inline bool boundary_reached(Scalar observed_s, Scalar boundary_s) noexcept {
    if (!std::isfinite(observed_s) || !std::isfinite(boundary_s)) {
        return false;
    }
    constexpr Scalar kEventBoundaryUlps = Scalar{64};
    const Scalar scale =
        std::max({Scalar{1}, std::abs(observed_s), std::abs(boundary_s)});
    const Scalar tolerance_s =
        kEventBoundaryUlps * std::numeric_limits<Scalar>::epsilon() * scale;
    return observed_s >= boundary_s - tolerance_s;
}

}  // namespace jihad::temporal
