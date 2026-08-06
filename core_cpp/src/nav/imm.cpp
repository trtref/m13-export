// SPDX-License-Identifier: Apache-2.0
// @req SR-NAV-005 @req SR-PER-005
//
// CATEGORY: flight_optional
//
// IEEE 754 audit (Rule #12):
//   * compute_likelihoods_ builds the innovation covariance R from external
//     GPS sigmas. Every variance is selected through is_valid_sigma() and
//     floored through r_floor() to max(σ², 1e-12) — the SAME guard used by
//     EKF15/22 + UKF15 + CKF15 — so a zero / NaN / Inf / sub-floor sigma can
//     never make S = H P Hᵀ + R singular and poison the mode-probability
//     normalisation.
//   * The mode likelihood solves S via LDLT and checks info()/isPositive()
//     BEFORE using the result; a failed solve assigns the minimum likelihood
//     (log_L = -clip) instead of an unsafe S.inverse().
//   * All scalar comparisons that gate on a computed value check isfinite()
//     first (NaN → minimum likelihood, never acceptance).
//   * Per-mode EKF predict/update delegate to Ekf15, already Rule #12 hardened.

#include "jihad/nav/imm.hpp"

#include "jihad/common/assert.hpp"
#include "jihad/nav/numerical_robustness.hpp"

#include <Eigen/Dense>  // .inverse(), .determinant(), Eigen::LDLT — explicit (Rule #15)
#include <algorithm>
#include <cmath>

namespace jihad::nav {

namespace {

// Clamp scalar into [lo, hi] without branching on NaN. Matches the helper in
// mhe.cpp for code style consistency.
inline Scalar clamp_(Scalar x, Scalar lo, Scalar hi) {
    return std::max(lo, std::min(x, hi));
}

// Numerical floor for divisions (matches legacy 1e-15 / 1e-30 mix).
constexpr Scalar kProbabilityEpsilon = 1e-15;
constexpr Scalar kSumEpsilon         = 1e-30;

}  // namespace

// ===========================================================================
// Construction
// ===========================================================================
Imm::Imm(ImmConfig cfg)
    : cfg_(std::move(cfg)),
      Pi_(0, 0) {}

// ===========================================================================
// Mode management
// ===========================================================================
void Imm::add_mode(const std::string& name,
                   int                phase_tag,
                   const NavStateInternal& init_state,
                   const Covariance15&     init_cov,
                   const Ekf15Config&      ekf_cfg) {
    ImmMode mode;
    mode.name      = name;
    mode.phase_tag = phase_tag;
    mode.filter    = std::make_unique<Ekf15>(ekf_cfg);
    mode.filter->initialize(init_state, init_cov);
    mode.probability = 0.0;
    modes_.push_back(std::move(mode));

    // Reset all probabilities to the uniform distribution 1/N.
    const int n = static_cast<int>(modes_.size());
    const Scalar uniform = 1.0 / static_cast<Scalar>(n);
    for (auto& m : modes_) {
        m.probability = uniform;
    }

    // Default Π = identity (no switching) until caller sets it explicitly.
    Pi_ = Eigen::MatrixXd::Identity(n, n);

    diag_.num_modes = n;
}

void Imm::set_transition_matrix(const Eigen::MatrixXd& Pi) {
    const int n = static_cast<int>(modes_.size());
    if (Pi.rows() != n || Pi.cols() != n) {
        return;  // dimension mismatch — silently ignore (matches legacy)
    }
    Pi_ = Pi;
}

void Imm::set_mode_probability(int idx, Scalar prob) {
    if (idx < 0 || idx >= static_cast<int>(modes_.size())) {
        return;
    }
    // Rule #99: prob_floor lets the operator/designer keep a collapsed mode
    // recoverable. Default 0.0 preserves bit-exact legacy behaviour (Rule #20).
    modes_[idx].probability = clamp_(prob, cfg_.prob_floor, 1.0);
}

void Imm::normalize_probabilities() {
    Scalar sum = 0.0;
    for (const auto& m : modes_) sum += m.probability;
    if (sum > kSumEpsilon) {
        for (auto& m : modes_) m.probability /= sum;
    } else {
        // Degenerate: reset to uniform.
        const Scalar uniform = modes_.empty()
                                   ? 0.0
                                   : 1.0 / static_cast<Scalar>(modes_.size());
        for (auto& m : modes_) m.probability = uniform;
    }
    // Rule #99: prob_floor (default 0.0 ⇒ bit-exact legacy) enforces the IMM
    // regularisation floor so a collapsed mode can still resurrect.
    for (auto& m : modes_) m.probability = clamp_(m.probability, cfg_.prob_floor, 1.0);
}

// ===========================================================================
// Predicted (un-normalized) probabilities cⱼ = Σᵢ Πᵢⱼ μᵢ
// ===========================================================================
Eigen::VectorXd Imm::predicted_probs_() const {
    const int n = static_cast<int>(modes_.size());
    Eigen::VectorXd c = Eigen::VectorXd::Zero(n);
    for (int j = 0; j < n; ++j) {
        for (int i = 0; i < n; ++i) {
            c(j) += Pi_(i, j) * modes_[i].probability;
        }
    }
    return c;
}

// ===========================================================================
// Step 1 — Interaction (mixing)
// ===========================================================================
void Imm::interact() {
    const int n = static_cast<int>(modes_.size());
    if (n == 0) {
        diag_.interacted_this_cycle = false;
        return;
    }

    // (a) Mixing probabilities  μ_{i|j} = Π(i,j) · μ_i / c_j
    const Eigen::VectorXd c = predicted_probs_();
    Eigen::MatrixXd mixing(n, n);
    for (int j = 0; j < n; ++j) {
        for (int i = 0; i < n; ++i) {
            if (c(j) > kProbabilityEpsilon) {
                mixing(i, j) = Pi_(i, j) * modes_[i].probability / c(j);
            } else {
                // Predicted prob of mode j is essentially zero — keep its
                // own state (Kronecker delta).
                mixing(i, j) = (i == j) ? 1.0 : 0.0;
            }
        }
    }

    // (b) Mixed initial conditions for each mode j.
    //     pos_j^0  = Σᵢ μ_{i|j} pos_i
    //     vel_j^0  = Σᵢ μ_{i|j} vel_i
    //     quat_j^0 = normalize(Σᵢ μ_{i|j} (sign-aligned) quat_i)
    //
    // Quaternion sign continuity: pick mode 0's quat as the reference
    // hemisphere for the entire mixing step (legacy behaviour).
    const Vector4 q_ref = modes_[0].filter->state().quat_body_to_ned;

    std::vector<NavStateInternal> mixed(n);
    for (int j = 0; j < n; ++j) {
        Vector3 mixed_pos = Vector3::Zero();
        Vector3 mixed_vel = Vector3::Zero();
        Vector4 mixed_q   = Vector4::Zero();

        for (int i = 0; i < n; ++i) {
            const Scalar w = mixing(i, j);
            const NavStateInternal& s = modes_[i].filter->state();

            mixed_pos += w * s.pos_ned;
            mixed_vel += w * s.vel_ned;

            Vector4 q = s.quat_body_to_ned;
            if (q.dot(q_ref) < 0.0) q = -q;
            mixed_q += w * q;
        }

        // Normalize the averaged quaternion (fall back to identity if degen).
        const Scalar qnorm = mixed_q.norm();
        if (qnorm > constants::QUAT_NORM_THRESHOLD) {
            mixed_q /= qnorm;
        } else {
            mixed_q = Vector4(1.0, 0.0, 0.0, 0.0);
        }

        // Keep this mode's biases / mag / baro / time — only mix kinematics.
        mixed[j] = modes_[j].filter->state();
        mixed[j].pos_ned          = mixed_pos;
        mixed[j].vel_ned          = mixed_vel;
        mixed[j].quat_body_to_ned = mixed_q;
    }

    // (c) Re-initialize each filter with its mixed nominal state. We keep
    // each filter's own covariance untouched — covariance mixing is more
    // complex and the legacy IMM did not implement it (mean-only mixing).
    for (int j = 0; j < n; ++j) {
        const Covariance15 P_keep = modes_[j].filter->covariance();
        modes_[j].filter->initialize(mixed[j], P_keep);
    }

    diag_.interacted_this_cycle = true;
}

// ===========================================================================
// Step 2a — Predict on all modes
// ===========================================================================
void Imm::predict(const ImuSample& imu) {
    for (auto& m : modes_) {
        m.filter->predict(imu);
    }
}

// ===========================================================================
// Step 2b — GPS update + posterior probability update
// ===========================================================================
void Imm::update_gps(const GpsMeas& meas) {
    const int n = static_cast<int>(modes_.size());
    if (n == 0) return;

    // (a) Compute the per-model likelihood BEFORE applying the update — it
    // is the likelihood of the current measurement given the predicted
    // state. (This matches the standard IMM textbook formulation.)
    const Eigen::VectorXd L = compute_likelihoods_(meas);

    // (b) Now run the actual EKF GPS update on every mode.
    for (auto& m : modes_) {
        m.filter->update_gps(meas);
    }

    // (c) Posterior:  μ_j ∝  L_j  ·  cⱼ
    //                 c   =  Σⱼ L_j · cⱼ
    const Eigen::VectorXd c = predicted_probs_();
    Eigen::VectorXd posterior = Eigen::VectorXd::Zero(n);
    for (int j = 0; j < n; ++j) {
        posterior(j) = L(j) * c(j);
    }
    const Scalar total = posterior.sum();
    diag_.last_total_likelihood = total;

    if (total > kSumEpsilon) {
        posterior /= total;
    } else {
        // Degenerate: all likelihoods underflowed → fall back to uniform.
        posterior.setConstant(1.0 / static_cast<Scalar>(n));
    }

    for (int j = 0; j < n; ++j) {
        // Rule #99: prob_floor (default 0.0) — see set_mode_probability.
        modes_[j].probability = clamp_(posterior(j), cfg_.prob_floor, 1.0);
    }
    normalize_probabilities();

    // (d) Diagnostics.
    int   best   = 0;
    Scalar bestp = modes_[0].probability;
    for (int j = 1; j < n; ++j) {
        if (modes_[j].probability > bestp) {
            best  = j;
            bestp = modes_[j].probability;
        }
    }
    diag_.most_likely_index = best;
    diag_.most_likely_prob  = bestp;
    diag_.num_modes         = n;
}

// ===========================================================================
// Step 2b bis — Baro update on all modes (no probability change)
// ===========================================================================
void Imm::update_baro(const BaroMeas& meas) {
    for (auto& m : modes_) {
        m.filter->update_baro(meas);
    }
}

// ===========================================================================
// Compute per-model likelihood under the GPS measurement.
// ===========================================================================
//
// Innovation:           y_j = [z_pos - p_j;  z_vel - v_j]      (6×1)
// Innovation cov:       S_j = H · P_j · Hᵀ + R                 (6×6)
//   where  H = [I₃  0₃  0₃  0₃  0₃ ;
//                0₃  I₃  0₃  0₃  0₃] picks pos+vel from the 15-state EKF.
// Multivariate Gaussian: log L = -0.5·(k·log(2π) + log|S| + yᵀ S⁻¹ y)
// We cap log L into [-clip, +clip] before exp() to avoid under/overflow.
Eigen::VectorXd Imm::compute_likelihoods_(const GpsMeas& gps) const {
    const int n = static_cast<int>(modes_.size());
    Eigen::VectorXd L(n);

    // Effective sigmas — use the meas-supplied value only when it is finite
    // and strictly positive (Rule #12 `is_valid_sigma`), otherwise fall back
    // to the config default. This rejects σ = 0 / NaN / Inf / <0 at selection
    // time, mirroring the EKF15/22 + UKF15 + CKF15 update entry. The previous
    // `> 0.0` test let Inf through (Inf > 0 is true), which forced every mode
    // to the minimum likelihood instead of the sensible default variance.
    const Scalar sigma_p = is_valid_sigma(gps.pos_sigma_m)
                               ? gps.pos_sigma_m
                               : cfg_.gps_pos_sigma_default;
    const Scalar sigma_v = is_valid_sigma(gps.vel_sigma_m_s)
                               ? gps.vel_sigma_m_s
                               : cfg_.gps_vel_sigma_default;

    // R diagonal (6×6). Rule #12 R-floor: clamp every variance to
    // max(σ², 1e-12) via r_floor() — the same guard the four state filters
    // use — so a sub-floor (or malformed default) sigma can never make
    // S = H P Hᵀ + R singular. Before this fix the diagonal used raw σ·σ, the
    // lone unfloored noise covariance left in the nav stack.
    const Scalar r_pos = r_floor(sigma_p);
    const Scalar r_vel = r_floor(sigma_v);
    JIHAD_ASSERT(r_pos > 0.0 && r_vel > 0.0);  // post-floor invariant (Holzmann R5)
    Eigen::Matrix<Scalar, 6, 6> R = Eigen::Matrix<Scalar, 6, 6>::Zero();
    R.diagonal() << r_pos, r_pos, r_pos, r_vel, r_vel, r_vel;

    // H selector (6×15): rows 0..2 → pos, rows 3..5 → vel.
    Eigen::Matrix<Scalar, 6, kEkf15Dim> H =
        Eigen::Matrix<Scalar, 6, kEkf15Dim>::Zero();
    H.template block<3, 3>(0, IDX_POS) = Matrix3::Identity();
    H.template block<3, 3>(3, IDX_VEL) = Matrix3::Identity();

    // Constant in the log-likelihood:  k * log(2π)  with k = 6.
    const Scalar k_log_2pi = 6.0 * std::log(2.0 * constants::PI);

    for (int j = 0; j < n; ++j) {
        const NavStateInternal& s = modes_[j].filter->state();
        const Covariance15&    P  = modes_[j].filter->covariance();

        Eigen::Matrix<Scalar, 6, 1> y;
        y.template head<3>() = gps.pos_ned - s.pos_ned;
        y.template tail<3>() = gps.vel_ned - s.vel_ned;

        const Eigen::Matrix<Scalar, 6, 6> S = H * P * H.transpose() + R;

        // log|S| via LDLT (positive-definite by construction); fall back to
        // determinant if the LDLT is unreliable.
        Eigen::LDLT<Eigen::Matrix<Scalar, 6, 6>> ldlt(S);
        Scalar log_det_S{};
        if (ldlt.info() == Eigen::Success && ldlt.isPositive()) {
            log_det_S = ldlt.vectorD().array().log().sum();
        } else {
            const Scalar det = S.determinant();
            log_det_S = (det > 0.0) ? std::log(det)
                                    : -2.0 * cfg_.log_likelihood_clip;
        }

        // Mahalanobis distance: yᵀ S⁻¹ y via solver (robust to ill-conditioning).
        // Rule #12 (J-R7.6.1): when LDLT fails or the result is non-finite,
        // assign the minimum likelihood (log_L = -clip) instead of the unsafe
        // `S.inverse() * y` fallback — a singular S would propagate NaN through
        // the inverse silently and corrupt the mode-probability normalisation.
        Scalar log_L{};
        if (ldlt.info() != Eigen::Success) {
            log_L = -cfg_.log_likelihood_clip;
        } else {
            const Eigen::Matrix<Scalar, 6, 1> Sinv_y = ldlt.solve(y);
            const Scalar mahal = y.dot(Sinv_y);
            if (!std::isfinite(mahal) || !std::isfinite(log_det_S)) {
                log_L = -cfg_.log_likelihood_clip;
            } else {
                log_L = -0.5 * (k_log_2pi + log_det_S + mahal);
                log_L = clamp_(log_L, -cfg_.log_likelihood_clip,
                                      +cfg_.log_likelihood_clip);
            }
        }

        L(j) = std::exp(log_L);
    }

    return L;
}

// ===========================================================================
// Step 4 — Combination: probability-weighted mean state
// ===========================================================================
NavStateInternal Imm::combined_state() const {
    NavStateInternal out{};
    const int n = static_cast<int>(modes_.size());
    if (n == 0) return out;

    // Use mode 0 as the quaternion-hemisphere reference (matches legacy and
    // the interact() step for consistency).
    const Vector4 q_ref = modes_[0].filter->state().quat_body_to_ned;

    Vector3 pos = Vector3::Zero();
    Vector3 vel = Vector3::Zero();
    Vector3 b_g = Vector3::Zero();
    Vector3 b_a = Vector3::Zero();
    Vector4 q   = Vector4::Zero();
    Scalar  t   = 0.0;
    Scalar  w_total = 0.0;

    for (const auto& m : modes_) {
        const Scalar w = m.probability;
        const NavStateInternal& s = m.filter->state();
        pos += w * s.pos_ned;
        vel += w * s.vel_ned;
        b_g += w * s.gyro_bias;
        b_a += w * s.accel_bias;
        t   += w * s.t;
        w_total += w;

        Vector4 qi = s.quat_body_to_ned;
        if (qi.dot(q_ref) < 0.0) qi = -qi;
        q += w * qi;
    }

    // Normalize the averaged quaternion.
    const Scalar qnorm = q.norm();
    if (qnorm > constants::QUAT_NORM_THRESHOLD) {
        q /= qnorm;
    } else {
        q = Vector4(1.0, 0.0, 0.0, 0.0);
    }

    // Pull non-kinematic fields from the most-likely mode (these are usually
    // mode-specific environment estimates that do not interpolate cleanly).
    const int best = most_likely_index();
    if (best >= 0) {
        const NavStateInternal& s_best = modes_[best].filter->state();
        out.mag_earth_nt = s_best.mag_earth_nt;
        out.mag_bias     = s_best.mag_bias;
        out.baro_bias_pa = s_best.baro_bias_pa;
    }

    out.pos_ned          = pos;
    out.vel_ned          = vel;
    out.quat_body_to_ned = q;
    out.gyro_bias        = b_g;
    out.accel_bias       = b_a;
    out.t                = (w_total > kSumEpsilon) ? t / w_total : 0.0;
    return out;
}

// ===========================================================================
// Accessors
// ===========================================================================
int Imm::most_likely_index() const noexcept {
    const int n = static_cast<int>(modes_.size());
    if (n == 0) return -1;
    int best = 0;
    for (int j = 1; j < n; ++j) {
        if (modes_[j].probability > modes_[best].probability) best = j;
    }
    return best;
}

int Imm::most_likely_phase_tag() const noexcept {
    const int idx = most_likely_index();
    return (idx < 0) ? 0 : modes_[idx].phase_tag;
}

Scalar Imm::mode_probability(int idx) const noexcept {
    if (idx < 0 || idx >= static_cast<int>(modes_.size())) return 0.0;
    return modes_[idx].probability;
}

const ImmMode* Imm::mode(int idx) const noexcept {
    if (idx < 0 || idx >= static_cast<int>(modes_.size())) return nullptr;
    return &modes_[idx];
}

int Imm::num_modes() const noexcept {
    return static_cast<int>(modes_.size());
}

}  // namespace jihad::nav
