// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential
// Exact prefix integral for a piecewise-linear sampled physical quantity.

#pragma once

#include "jihad/common/types.hpp"

#include <algorithm>
#include <vector>

namespace jihad::dynamics::detail {

// Return integral(xs.front()..x) of the piecewise-linear `values` curve.
// `cumulative_at_knots[i]` must contain the sequential trapezoidal integral
// through xs[i].  Constructors own validation; malformed internal arrays
// return zero so this allocation-free helper remains noexcept on flight paths.
inline Scalar piecewise_linear_prefix_integral(
    const std::vector<Scalar>& xs,
    const std::vector<Scalar>& values,
    const std::vector<Scalar>& cumulative_at_knots,
    Scalar x) noexcept
{
    if (xs.size() < 2 || values.size() != xs.size() ||
        cumulative_at_knots.size() != xs.size()) {
        return 0.0;
    }
    if (x <= xs.front()) return 0.0;
    if (x >= xs.back()) return cumulative_at_knots.back();

    const auto upper = std::upper_bound(xs.begin(), xs.end(), x);
    const std::size_t i_upper =
        static_cast<std::size_t>(upper - xs.begin());
    const std::size_t i_lower = i_upper - 1;
    const Scalar segment_dt = xs[i_upper] - xs[i_lower];
    if (segment_dt <= 0.0) return cumulative_at_knots[i_lower];

    const Scalar local_dt = x - xs[i_lower];
    const Scalar fraction = local_dt / segment_dt;
    const Scalar value_at_x =
        values[i_lower] + fraction * (values[i_upper] - values[i_lower]);
    const Scalar partial =
        0.5 * (values[i_lower] + value_at_x) * local_dt;
    return cumulative_at_knots[i_lower] + partial;
}

}  // namespace jihad::dynamics::detail
