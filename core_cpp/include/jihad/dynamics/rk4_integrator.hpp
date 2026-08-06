// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential

// jihad/dynamics/rk4_integrator.hpp — Classical 4th-order Runge-Kutta step.
//
// Parity with rocket_6dof_sim.py::_rk4_step (lines 2570-2596).
//
// Two free-function templates:
//
//   1. rk4_step(state, t, dt, derivative_fn)
//        derivative_fn(state, t) → derivative.  Simplest form, no control
//        sampling — the same control is implicitly baked into derivative_fn.
//
//   2. rk4_step_with_control(state, t, dt, derivative_fn, control_fn, k1)
//        Mirrors the legacy code: control_fn(state, t) → control is invoked
//        at each of the four RK4 stages, and derivative_fn(state, t, control)
//        is the callable that produces the state derivative.  k1 is
//        pre-computed so the caller can sample the control law once with
//        side effects (legacy update_state=True) and pass it in.
//
// Both are header-only templates because the call signature varies across
// callers (mass-tracking simulations may use a 14-element state, attitude-
// only simulations may use 7, etc.).

#pragma once

#include "jihad/common/types.hpp"

#include <type_traits>
#include <utility>

namespace jihad::dynamics {

// ---------------------------------------------------------------------------
// rk4_step — single shot, derivative function takes (state, t).
// ---------------------------------------------------------------------------
template <typename Vec, typename DerivFn>
inline Vec rk4_step(const Vec& state, Scalar t, Scalar dt,
                    DerivFn&& derivative_fn) {
    const Vec k1 = derivative_fn(state, t);
    const Vec k2 = derivative_fn(Vec(state + 0.5 * dt * k1), t + 0.5 * dt);
    const Vec k3 = derivative_fn(Vec(state + 0.5 * dt * k2), t + 0.5 * dt);
    const Vec k4 = derivative_fn(Vec(state + dt * k3), t + dt);
    return state + (dt / 6.0) * (k1 + 2.0 * k2 + 2.0 * k3 + k4);
}

// ---------------------------------------------------------------------------
// rk4_step_with_control — control law is sampled at each stage.
//
//   k1 is supplied by the caller (typically computed with full side effects,
//   matching the legacy `update_state=True` first call).  k2..k4 are
//   computed inside this function with no side effects on the dynamics.
//
//   derivative_fn signature : (state, t, control) -> derivative
//   control_fn    signature : (state, t)         -> control
// ---------------------------------------------------------------------------
template <typename Vec, typename DerivFn, typename CtrlFn>
inline Vec rk4_step_with_control(const Vec& state, Scalar t, Scalar dt,
                                  DerivFn&& derivative_fn, CtrlFn&& control_fn,
                                  const Vec& k1) {
    const Scalar t_mid = t + 0.5 * dt;
    const Scalar t_end = t + dt;

    const Vec state2 = state + 0.5 * dt * k1;
    auto control2 = control_fn(state2, t_mid);
    const Vec k2 = derivative_fn(state2, t_mid, control2);

    const Vec state3 = state + 0.5 * dt * k2;
    auto control3 = control_fn(state3, t_mid);
    const Vec k3 = derivative_fn(state3, t_mid, control3);

    const Vec state4 = state + dt * k3;
    auto control4 = control_fn(state4, t_end);
    const Vec k4 = derivative_fn(state4, t_end, control4);

    return state + (dt / 6.0) * (k1 + 2.0 * k2 + 2.0 * k3 + k4);
}

// ---------------------------------------------------------------------------
// rk4_step_with_control overload — k1 not pre-supplied; computed inside with
// the same `derivative_fn` and the control sampled at t.  Convenience for
// cases where intermediate-stage state mutation (Python's update_state=True
// quirk) is irrelevant.
// ---------------------------------------------------------------------------
template <typename Vec, typename DerivFn, typename CtrlFn>
inline Vec rk4_step_with_control(const Vec& state, Scalar t, Scalar dt,
                                  DerivFn&& derivative_fn, CtrlFn&& control_fn) {
    auto control1 = control_fn(state, t);
    const Vec k1 = derivative_fn(state, t, control1);
    return rk4_step_with_control(state, t, dt, std::forward<DerivFn>(derivative_fn),
                                  std::forward<CtrlFn>(control_fn), k1);
}

}  // namespace jihad::dynamics
