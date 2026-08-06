// SPDX-License-Identifier: Apache-2.0
//
// Implementation of `ObserverAntiWindup` (Stevens.G8).
//
// @req SR-CTL-AW-001, SR-CTL-AW-002, SR-CTL-AW-003
//
// CATEGORY: flight_optional

#include "jihad/common/no_exceptions.hpp"
#include "jihad/gnc/anti_windup.hpp"

#include <sstream>

namespace jihad::gnc {

ObserverAntiWindup::ObserverAntiWindup(ObserverAwParams p)
    : p_(std::move(p)) {
    const Eigen::Index n = p_.A.rows();
    const Eigen::Index m = p_.B.cols();
    const Eigen::Index pp = p_.C.rows();

    if (p_.A.cols() != n) {
        JIHAD_THROW_OR_TRAP(AntiWindupError("ObserverAntiWindup: A must be square"));
    }
    if (p_.B.rows() != n) {
        JIHAD_THROW_OR_TRAP(AntiWindupError(
            "ObserverAntiWindup: B.rows() must equal A.rows()"));
    }
    if (p_.C.cols() != n) {
        JIHAD_THROW_OR_TRAP(AntiWindupError(
            "ObserverAntiWindup: C.cols() must equal A.rows()"));
    }
    if (p_.K.rows() != m || p_.K.cols() != n) {
        JIHAD_THROW_OR_TRAP(AntiWindupError("ObserverAntiWindup: K must be m × n"));
    }
    if (p_.L.rows() != n || p_.L.cols() != pp) {
        JIHAD_THROW_OR_TRAP(AntiWindupError("ObserverAntiWindup: L must be n × p"));
    }
    if (p_.u_min.size() != m || p_.u_max.size() != m) {
        JIHAD_THROW_OR_TRAP(AntiWindupError(
            "ObserverAntiWindup: u_min/u_max must have B.cols() entries"));
    }
    for (Eigen::Index i = 0; i < m; ++i) {
        if (!(p_.u_max(i) > p_.u_min(i))) {
            std::ostringstream oss;
            oss << "ObserverAntiWindup: u_max[" << i << "] must be > u_min["
                << i << "]";
            JIHAD_THROW_OR_TRAP(AntiWindupError(oss.str()));
        }
    }
    if (!(p_.default_dt > 0)) {
        JIHAD_THROW_OR_TRAP(AntiWindupError(
            "ObserverAntiWindup: default_dt must be > 0"));
    }

    x_hat_.setZero(n);
    last_u_unsat_.setZero(m);
    last_u_sat_.setZero(m);
}

Eigen::VectorXd ObserverAntiWindup::update(const Eigen::VectorXd& r,
                                                const Eigen::VectorXd& y,
                                                Scalar dt) {
    const Eigen::Index m = p_.B.cols();
    const Eigen::Index pp = p_.C.rows();

    if (r.size() != m) {
        JIHAD_THROW_OR_TRAP(AntiWindupError(
            "ObserverAntiWindup::update: r.size() must equal B.cols()"));
    }
    if (y.size() != pp) {
        JIHAD_THROW_OR_TRAP(AntiWindupError(
            "ObserverAntiWindup::update: y.size() must equal C.rows()"));
    }
    if (!(dt > 0)) {
        JIHAD_THROW_OR_TRAP(AntiWindupError(
            "ObserverAntiWindup::update: dt must be > 0"));
    }

    // Compute the unsaturated control.
    Eigen::VectorXd u_unsat = -p_.K * x_hat_ + r;

    // Saturate per-channel.
    Eigen::VectorXd u_sat(m);
    bool saturated = false;
    for (Eigen::Index i = 0; i < m; ++i) {
        u_sat(i) = std::clamp(u_unsat(i), p_.u_min(i), p_.u_max(i));
        if (u_sat(i) != u_unsat(i)) saturated = true;
    }

    // Observer step (explicit Euler) using the *saturated* input —
    // this is what gives free anti-windup: the predictor stays in
    // sync with the actuator.
    const Eigen::VectorXd y_resid = y - p_.C * x_hat_;
    const Eigen::VectorXd x_hat_dot =
        p_.A * x_hat_ + p_.B * u_sat + p_.L * y_resid;
    x_hat_ += dt * x_hat_dot;

    last_u_unsat_  = u_unsat;
    last_u_sat_    = u_sat;
    last_saturated_ = saturated;
    return u_sat;
}

}  // namespace jihad::gnc
