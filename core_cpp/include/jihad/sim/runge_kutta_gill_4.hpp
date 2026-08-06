// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential

// jihad/sim/runge_kutta_gill_4.hpp — fixed-capacity Gill recurrence state.
//
// The recovered SUBMATH.CPP::drkg4 algorithm carries two values across outer
// steps: the auxiliary accumulator and the derivative produced by the final
// substage.  They are part of the integrator state, not scratch storage.  This
// shared POD lets a constrained launcher hand both values to the free-flight
// plant without translating between two independently implemented recurrences.

#pragma once

#include <array>
#include <cmath>
#include <cstddef>
#include <type_traits>

#include "jihad/common/assert.hpp"
#include "jihad/common/types.hpp"

namespace jihad::sim {

inline constexpr std::size_t kRungeKuttaGill4PlantStateSize = 15;
inline constexpr std::size_t kRungeKuttaGill4MassStateIndex = 13;
inline constexpr std::size_t
    kRungeKuttaGill4PropellantConsumedStateIndex = 14;

template <std::size_t StateSize> struct RungeKuttaGill4Memory {
  std::array<Scalar, StateSize> auxiliary{};
  std::array<Scalar, StateSize> old_derivative{};
  bool old_derivative_valid = false;

  void reset() noexcept {
    auxiliary.fill(0.0);
    old_derivative.fill(0.0);
    old_derivative_valid = false;
  }
};

using RungeKuttaGill4PlantMemory =
    RungeKuttaGill4Memory<kRungeKuttaGill4PlantStateSize>;

template <std::size_t StateSize>
void refresh_runge_kutta_gill_4_boundary_derivative(
    RungeKuttaGill4Memory<StateSize> &memory,
    const std::array<Scalar, StateSize> &boundary_derivative,
    std::size_t state_index) {
  JIHAD_ASSERT(state_index < StateSize);
  JIHAD_ASSERT(std::isfinite(boundary_derivative[state_index]));
  if (memory.old_derivative_valid) {
    memory.old_derivative[state_index] = boundary_derivative[state_index];
  }
}

inline constexpr std::array<Scalar, 4> kRungeKuttaGill4A = {
    0.5,
    0.2928932188134525,
    1.707106781186547,
    0.1666666666666667,
};
inline constexpr std::array<Scalar, 4> kRungeKuttaGill4B = {
    2.0,
    1.0,
    1.0,
    2.0,
};
inline constexpr std::array<Scalar, 4> kRungeKuttaGill4C = {
    0.5,
    0.2928932188134525,
    1.707106781186547,
    0.5,
};

// RHS evaluations after substages 0..3 occur at half, half, end, end.  The
// duplicated timestamps are observable legacy semantics; callers may use this
// table for trace labels but must not infer a scheduler tick from each entry.
inline constexpr std::array<Scalar, 4> kRungeKuttaGill4RhsTimeFraction = {
    0.5,
    0.5,
    1.0,
    1.0,
};

template <std::size_t StateSize, typename DerivativeAfterSubstage>
void advance_runge_kutta_gill_4(
    std::array<Scalar, StateSize> &state,
    const std::array<Scalar, StateSize> &boundary_derivative, Scalar dt_s,
    RungeKuttaGill4Memory<StateSize> &memory,
    DerivativeAfterSubstage &&derivative_after_substage) {
  static_assert(std::is_invocable_r_v<std::array<Scalar, StateSize>,
                                      DerivativeAfterSubstage, std::size_t,
                                      const std::array<Scalar, StateSize> &>,
                "Gill RHS callback must return a fixed-size derivative array");
  JIHAD_ASSERT(std::isfinite(dt_s));
  JIHAD_ASSERT(dt_s > 0.0);
  for (std::size_t index = 0; index < StateSize; ++index) {
    JIHAD_ASSERT(std::isfinite(state[index]));
    JIHAD_ASSERT(std::isfinite(boundary_derivative[index]));
    JIHAD_ASSERT(std::isfinite(memory.auxiliary[index]));
    JIHAD_ASSERT(std::isfinite(memory.old_derivative[index]));
  }

  std::array<Scalar, StateSize> derivative =
      memory.old_derivative_valid ? memory.old_derivative : boundary_derivative;
  for (std::size_t stage = 0; stage < kRungeKuttaGill4A.size(); ++stage) {
    for (std::size_t index = 0; index < StateSize; ++index) {
      const Scalar scaled_derivative = dt_s * derivative[index];
      const Scalar increment =
          kRungeKuttaGill4A[stage] *
          (scaled_derivative -
           kRungeKuttaGill4B[stage] * memory.auxiliary[index]);
      state[index] += increment;
      memory.auxiliary[index] +=
          Scalar{3} * increment - kRungeKuttaGill4C[stage] * scaled_derivative;
    }
    derivative = derivative_after_substage(stage, state);
    for (std::size_t index = 0; index < StateSize; ++index) {
      JIHAD_ASSERT(std::isfinite(derivative[index]));
    }
  }
  memory.old_derivative = derivative;
  memory.old_derivative_valid = true;
}

} // namespace jihad::sim
