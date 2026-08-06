// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional

//
// jihad/gnc/anti_windup.hpp — Observer-based anti-windup compensator
// (Stevens.G8; Åström-Wittenmark "Adaptive Control" §6.5; Kothare-Morari
// "A Unified Framework for the Study of Anti-Windup Designs" 1994).
//
// The problem
// -----------
// A controller integrating the error `e = r − y` keeps integrating
// when the actuator saturates.  When saturation eventually clears,
// the integrator state has wound up and overshoots dramatically.
//
// Two solutions live in this header:
//
//   1. **Back-calculation tracking** (PID-style):
//
//        ξ_dot = e − K_aw · (u_unsat − u_sat)
//
//      The integrator is detuned by the unsaturation error.  Standard,
//      simple, robust.  Tuning: K_aw ≈ 1 / (T_t · K_i) where T_t is the
//      tracking time constant (typically 0.5 · T_i).
//
//   2. **Observer-based AW** (Stevens.G8):
//
//        x̂_dot = A·x̂ + B·u_sat + L_obs·(y − C·x̂)
//        u_unsat = -K·x̂ + r
//        u_sat   = sat(u_unsat)
//
//      The observer state-space tracks the *saturated* plant input,
//      so its estimate matches reality even during saturation —
//      "free" anti-windup at no extra controller cost.
//
// `apply_back_calc(...)` is the allocation-free stateless helper used by
// ThreeLoopAutopilot after its q_cmd and moment limits. `ObserverAntiWindup` is
// a dynamic-size stateful building block exercised by host tests; no production
// controller currently instantiates it, so it must not be treated as hot-path
// reach evidence.
//
// @req SR-CTL-AW-001, SR-CTL-AW-002, SR-CTL-AW-003

#pragma once

#include "jihad/common/types.hpp"

#include <Eigen/Core>

#include <algorithm>
#include <cmath>
#include <stdexcept>

namespace jihad::gnc {

// ---------------------------------------------------------------------------
// (1) Stateless saturation utilities.
// ---------------------------------------------------------------------------
inline Scalar saturate(Scalar u, Scalar u_min, Scalar u_max) noexcept {
    return std::clamp(u, u_min, u_max);
}

// Applies one tick of back-calc tracking on a scalar integrator.
//
//   integrator: the integrator state (modified in place)
//   error:      tracking error  e = r − y
//   u_unsat:    raw controller output
//   u_sat:      saturated controller output
//   K_aw:       anti-windup gain (≥ 0)
//   dt:         tick duration (s)
//
// Returns the new integrator value (also stored in `integrator`).
inline Scalar apply_back_calc(Scalar& integrator, Scalar error,
                                Scalar u_unsat, Scalar u_sat,
                                Scalar K_aw, Scalar dt) noexcept {
    integrator += dt * (error - K_aw * (u_unsat - u_sat));
    return integrator;
}

// ---------------------------------------------------------------------------
// (2) Observer-based anti-windup (state-space, MIMO).
//
// Plant:    x_dot = A·x + B·u
//           y     = C·x
// Controller: u_unsat = -K·x̂ + r
//             u_sat   = sat(u_unsat, u_min, u_max)
// Observer:   x̂_dot = A·x̂ + B·u_sat + L·(y − C·x̂)
//
// On every tick:
//   1. Observer integrates with the *saturated* input — so anti-windup
//      is automatic.
//   2. Returns u_sat for actuation.
// ---------------------------------------------------------------------------
struct ObserverAwParams {
    Eigen::MatrixXd A;            // (n × n)
    Eigen::MatrixXd B;            // (n × m)
    Eigen::MatrixXd C;            // (p × n)
    Eigen::MatrixXd K;            // (m × n)  state feedback
    Eigen::MatrixXd L;            // (n × p)  observer gain
    Eigen::VectorXd u_min;         // (m)
    Eigen::VectorXd u_max;         // (m)
    Scalar default_dt = 0.001;
};

class AntiWindupError : public std::runtime_error {
   public:
    using std::runtime_error::runtime_error;
};

class ObserverAntiWindup {
   public:
    explicit ObserverAntiWindup(ObserverAwParams p);

    // One tick.  `r` is the reference (m-dim) and `y` is the measured
    // output (p-dim).  Returns saturated control (m-dim).
    Eigen::VectorXd update(const Eigen::VectorXd& r,
                              const Eigen::VectorXd& y, Scalar dt);

    // Convenience overload using `default_dt`.
    Eigen::VectorXd update(const Eigen::VectorXd& r,
                              const Eigen::VectorXd& y) {
        return update(r, y, p_.default_dt);
    }

    void reset() {
        x_hat_.setZero();
        last_u_unsat_.setZero();
        last_u_sat_.setZero();
        last_saturated_ = false;
    }

    const Eigen::VectorXd& x_hat() const noexcept { return x_hat_; }
    const Eigen::VectorXd& last_u_unsat() const noexcept {
        return last_u_unsat_;
    }
    const Eigen::VectorXd& last_u_sat() const noexcept { return last_u_sat_; }
    bool last_saturated() const noexcept { return last_saturated_; }
    const ObserverAwParams& params() const noexcept { return p_; }

   private:
    ObserverAwParams p_;
    Eigen::VectorXd x_hat_;
    Eigen::VectorXd last_u_unsat_;
    Eigen::VectorXd last_u_sat_;
    bool last_saturated_ = false;
};

}  // namespace jihad::gnc
