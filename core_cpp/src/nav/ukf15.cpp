// SPDX-License-Identifier: Apache-2.0
// @req SR-NAV-ROBUST-001 @req SR-NAV-ROBUST-002 @req SR-NAV-ROBUST-003 @req SR-NAV-ROBUST-004
// jihad/nav/ukf15.cpp — 15-state Error-State Unscented KF (INS+GPS+Baro).
//
// References (Rule #19 baseline anchor — see docs/system/BASELINE_REGISTRY.yaml):
//   * Crassidis, J. L. and Markley, F. L. (2003). "Unscented Filtering for
//     Spacecraft Attitude Estimation." JGCD Vol. 26, No. 4, pp. 536-542.
//     — USQUE algorithm: sigma-point propagation through the strapdown
//     equations with iterative mean reset in predict() (Eq. 24-27).
//   * Markley, F. L. (2003). "Attitude Error Representations for Kalman
//     Filtering." JGCD / AAS Paper 01-309. — Eq. 21a rotation-vector
//     error parametrisation (used here instead of Crassidis-Markley GRP
//     Eq. 21d; both are correct per Markley §"Attitude Error
//     Representations" first-order equivalence Eq. 24).
//   * Wan, E. A. and van der Merwe, R. (2000). "The Unscented Kalman
//     Filter for Nonlinear Estimation." IEEE Adaptive Systems Symposium.
//     — scaled sigma-point weighting (alpha, beta, kappa).
//   * Solà, J. (2017). "Quaternion kinematics for the error-state KF."
//     arXiv 1711.02508. — error-state algebra (re-used from EKF15).
//
// CATEGORY: flight_optional
//
// IEEE 754 audit (Rule #12, J-R7.6.1):
//   - All scalar comparisons handle NaN: rejection on NaN, not acceptance.
//   - All matrix solves use Eigen::LDLT and check info() + isPositive()
//     BEFORE the chi² gate.
//   - All R-diagonal entries are floored via `r_floor()` (max(σ², 1e-12)).
//   - Covariance update uses Joseph form `(I-KH)P(I-KH)' + KRK'`.
//   - Predict already symmetrises P_ (line below `P_ = P_pred + Q;`).
//   - Sigma-point Cholesky uses cholesky_with_psd_repair(): an indefinite or
//     non-finite P is repaired to the nearest PSD matrix (eigenvalue floor)
//     and counted in diagnostics, instead of silently returning a zero-spread
//     sigma set that collapses the predicted covariance (Rule #12 / Rule #13).

#include "jihad/nav/ukf15.hpp"

#include "jihad/common/assert.hpp"
#include "jihad/math/geodesy.hpp"
#include "jihad/math/quaternion.hpp"
#include "jihad/nav/numerical_robustness.hpp"
#include "jihad/nav/process_noise_q.hpp"  // J-R7.64: shared CWNA Q builder

#include <Eigen/Cholesky>
#include <cmath>

namespace jihad::nav {

namespace {

using math::quaternion_multiply;
using math::quaternion_conjugate;
using math::quaternion_exp;
using math::quaternion_log;
using math::quaternion_to_rotation_matrix;

const auto& quat_mult = quaternion_multiply;
const auto& quat_conj = quaternion_conjugate;
const auto& quat_exp = quaternion_exp;
const auto& quat_log = quaternion_log;

Vector4 quat_normalize(const Vector4& q) {
    const Scalar n = q.norm();
    if (n < 1e-12) return Vector4(1, 0, 0, 0);
    return q / n;
}

Matrix3 quat_to_R(const Vector4& q) {
    return quaternion_to_rotation_matrix(q);
}

// ---------------------------------------------------------------------------
// Strapdown integration of a single sigma's nominal state over dt.
// ---------------------------------------------------------------------------
// In: per-sigma full state (pos, vel, quat, bg, ba) + IMU sample + cfg
// Out: same state propagated by dt.
struct SigmaState {
    Vector3 pos;
    Vector3 vel;
    Vector4 quat;
    Vector3 bg;
    Vector3 ba;
};

SigmaState propagate_sigma(const SigmaState& s_in,
                           const ImuSample& imu,
                           const Ukf15Config& cfg) {
    const Scalar dt = imu.dt;
    SigmaState s = s_in;

    Vector3 omega = imu.gyro_rad_s - s.bg;
    Vector3 acc_b = imu.accel_m_s2 - s.ba;

    if (cfg.compensate_earth_rate) {
        const Scalar phi = cfg.latitude_for_earth_rate;
        Vector3 omega_e_ned(math::wgs84::OMEGA_E * std::cos(phi),
                            0.0,
                            -math::wgs84::OMEGA_E * std::sin(phi));
        Matrix3 R = quat_to_R(s.quat);
        omega -= R.transpose() * omega_e_ned;
    }

    Matrix3 R = quat_to_R(s.quat);
    Vector3 acc_ned = R * acc_b + cfg.gravity_ned;

    s.pos = s.pos + s.vel * dt + 0.5 * acc_ned * dt * dt;
    s.vel = s.vel + acc_ned * dt;

    Vector4 dq  = quat_exp(omega * dt);
    s.quat = quat_normalize(quat_mult(s.quat, dq));
    // Biases random-walk: nominal value unchanged.
    return s;
}

// ---------------------------------------------------------------------------
// Generic Kalman update (linear measurement). Rule #12 hardened — see
// ekf15.cpp for the full design rationale.
// ---------------------------------------------------------------------------
template <int M_DIM>
MeasurementUpdateOutcome apply_update(Covariance15Ukf& P,
                  StateVec15Ukf& dx,
                  const Eigen::Matrix<Scalar, M_DIM, kEkf15Dim>& H,
                  const Eigen::Matrix<Scalar, M_DIM, M_DIM>& R,
                  const Eigen::Matrix<Scalar, M_DIM, 1>& y,
                  EkfDiagnostics& diag,
                  const Ukf15Config& cfg) {
    if (!y.allFinite()) {
        ++diag.rejections_total;
        return MeasurementUpdateOutcome::Rejected;
    }

    Eigen::Matrix<Scalar, M_DIM, M_DIM> S = H * P * H.transpose() + R;

    Eigen::LDLT<Eigen::Matrix<Scalar, M_DIM, M_DIM>> ldlt(S);
    if (ldlt.info() != Eigen::Success || !ldlt.isPositive()) {
        ++diag.rejections_total;
        return MeasurementUpdateOutcome::Rejected;
    }

    const Eigen::Matrix<Scalar, M_DIM, 1> Sinv_y = ldlt.solve(y);
    const Scalar chi2 = y.dot(Sinv_y);
    diag.last_innovation_chi2 = chi2;
    diag.last_innovation_norm = y.norm();

    if (!std::isfinite(chi2) ||
        (cfg.gate_innovations && chi2 > cfg.innovation_gate_chi2)) {
        ++diag.rejections_total;
        return MeasurementUpdateOutcome::Rejected;
    }

    const Eigen::Matrix<Scalar, M_DIM, kEkf15Dim> HP = H * P;
    const Eigen::Matrix<Scalar, kEkf15Dim, M_DIM> K = ldlt.solve(HP).transpose();
    dx += K * y;

    // J-R7.COVARIANCE-HEALTH-HARDENING — save P before the update so we
    // can restore it if the Joseph form produces NaN/Inf.
    const Covariance15Ukf P_prior = P;
    const Covariance15Ukf IKH = Covariance15Ukf::Identity() - K * H;
    P = IKH * P * IKH.transpose() + K * R * K.transpose();
    P = static_cast<Scalar>(0.5) * (P + P.transpose().eval());
    if (!P.allFinite()) {
        P = P_prior;
        ++diag.rejections_total;
        return MeasurementUpdateOutcome::Rejected;
    }
    return MeasurementUpdateOutcome::Accepted;
}

}  // namespace

// ---------------------------------------------------------------------------
// Construction / initialization
// ---------------------------------------------------------------------------
Ukf15::Ukf15(Ukf15Config cfg) : cfg_(cfg) {
    P_ = default_initial_covariance();
    compute_weights();
}

Covariance15Ukf Ukf15::default_initial_covariance() {
    // Identical to EKF15 priors — same physical units and meanings.
    Covariance15Ukf P = Covariance15Ukf::Zero();
    P.diagonal().segment<3>(IDX_POS).setConstant(100.0);    // pos σ = 10 m
    P.diagonal().segment<3>(IDX_VEL).setConstant(1.0);      // vel σ = 1 m/s
    P.diagonal().segment<3>(IDX_ATT).setConstant(0.0076);   // att σ = 5°
    P.diagonal().segment<3>(IDX_BG ).setConstant(0.0025);   // gyro bias σ = 0.05 rad/s
    P.diagonal().segment<3>(IDX_BA ).setConstant(0.25);     // accel bias σ = 0.5 m/s²
    return P;
}

void Ukf15::initialize(const NavStateInternal& nominal,
                       const Covariance15Ukf& P0) {
    nominal_ = nominal;
    nominal_.quat_body_to_ned = quat_normalize(nominal.quat_body_to_ned);
    P_ = P0;
    diag_ = EkfDiagnostics{};
    compute_weights();
}

void Ukf15::reset() {
    nominal_ = NavStateInternal{};
    P_ = default_initial_covariance();
    diag_ = EkfDiagnostics{};
    compute_weights();
}

// ---------------------------------------------------------------------------
// Sigma-point weights (Wan-van der Merwe scaled UKF).
// ---------------------------------------------------------------------------
void Ukf15::compute_weights() {
    const Scalar n     = static_cast<Scalar>(kEkf15Dim);
    const Scalar a2    = cfg_.alpha * cfg_.alpha;
    lambda_ = a2 * (n + cfg_.kappa) - n;

    const Scalar denom = n + lambda_;
    wm0_ = lambda_ / denom;
    wc0_ = lambda_ / denom + (1.0 - a2 + cfg_.beta);
    wi_  = 0.5 / denom;
}

Scalar Ukf15::weight_m0() const noexcept { return wm0_; }
Scalar Ukf15::weight_c0() const noexcept { return wc0_; }
Scalar Ukf15::weight_i()  const noexcept { return wi_;  }

// ---------------------------------------------------------------------------
// Sigma-point generation — zero-mean error Gaussian via Cholesky of (n+λ)·P.
// ---------------------------------------------------------------------------
SigmaMatrix15 Ukf15::generate_sigma_points() {
    SigmaMatrix15 sigmas = SigmaMatrix15::Zero();
    const Scalar n = static_cast<Scalar>(kEkf15Dim);

    // The scaled-unscented spread requires (n+λ) > 0. α/β/κ are chosen so this
    // always holds (default α=0.1, κ=0 ⇒ n+λ=0.15). Guard the contract
    // (Rule #12 inline assertion).
    JIHAD_ASSERT(n + lambda_ > static_cast<Scalar>(0.0));

    // Cholesky factor L such that L·Lᵀ = (n+λ)·P. The healthy path is the
    // direct decomposition — byte-for-byte identical to the pre-fix code, so
    // parity/determinism are untouched (Rule #20 / R2).
    Covariance15Ukf scaled = (n + lambda_) * P_;
    Eigen::LLT<Covariance15Ukf> chol(scaled);
    // Eigen's LLT::info() flags non-positive pivots but does NOT reliably flag
    // NaN/Inf, so the finiteness check is explicit (a NaN factor would poison
    // the sigma set and the downstream quaternion math).
    if (chol.info() != Eigen::Success || !P_.allFinite()) {
        // P drifted indefinite/non-finite. The OLD code added a tiny diagonal
        // jitter and, failing that, returned a ZERO sigma set — silently
        // collapsing the predicted covariance to Q with no signal (Rule #12
        // PSD + Rule #13 fail-loud violation). We now repair P_ in place to
        // the nearest PSD matrix (eigenvalue floor — healthy eigenvalues are
        // preserved), count the event, and re-decompose. P_ is guaranteed PD
        // afterwards so the retry cannot fail.
        const CovRepairStatus rs =
            repair_covariance_psd<kEkf15Dim>(P_, default_initial_covariance());
        if (rs == CovRepairStatus::kRepaired) {
            ++diag_.cov_repairs_total;
        } else {
            ++diag_.cov_resets_total;
        }
        scaled = (n + lambda_) * P_;
        chol.compute(scaled);
    }
    JIHAD_ASSERT(chol.info() == Eigen::Success);
    Covariance15Ukf L = chol.matrixL();

    // χ⁰ = 0 (already)
    // χⁱ = +Lᵢ for i=1..n
    // χⁱ = -Lᵢ₋ₙ for i=n+1..2n
    sigmas.middleCols<kEkf15Dim>(1)              =  L;
    sigmas.middleCols<kEkf15Dim>(1 + kEkf15Dim)  = -L;
    return sigmas;
}

// ---------------------------------------------------------------------------
// Predict — sigma-point propagation through nonlinear strapdown.
// ---------------------------------------------------------------------------
void Ukf15::predict(const ImuSample& imu) {
    const Scalar dt = imu.dt;
    if (dt <= 0.0) return;

    SigmaMatrix15 chi = generate_sigma_points();

    // Propagate the central sigma (χ⁰ = 0) — gives the predicted nominal.
    SigmaState nom_in;
    nom_in.pos  = nominal_.pos_ned;
    nom_in.vel  = nominal_.vel_ned;
    nom_in.quat = nominal_.quat_body_to_ned;
    nom_in.bg   = nominal_.gyro_bias;
    nom_in.ba   = nominal_.accel_bias;
    SigmaState nom_pred = propagate_sigma(nom_in, imu, cfg_);

    // Propagate each non-central sigma and recover its post-predict error
    // relative to the predicted nominal mean.
    SigmaMatrix15 chi_pred = SigmaMatrix15::Zero();   // χ⁰_pred = 0 by construction
    for (int i = 1; i < kUkf15SigmaCount; ++i) {
        const Vector3 dp_in    = chi.col(i).segment<3>(IDX_POS);
        const Vector3 dv_in    = chi.col(i).segment<3>(IDX_VEL);
        const Vector3 dtheta_in = chi.col(i).segment<3>(IDX_ATT);
        const Vector3 dbg_in   = chi.col(i).segment<3>(IDX_BG);
        const Vector3 dba_in   = chi.col(i).segment<3>(IDX_BA);

        // Reconstruct full sigma state by injecting the error.
        SigmaState s_in;
        s_in.pos  = nominal_.pos_ned + dp_in;
        s_in.vel  = nominal_.vel_ned + dv_in;
        s_in.quat = quat_normalize(quat_mult(nominal_.quat_body_to_ned,
                                              quat_exp(dtheta_in)));
        s_in.bg   = nominal_.gyro_bias + dbg_in;
        s_in.ba   = nominal_.accel_bias + dba_in;

        SigmaState s_pred = propagate_sigma(s_in, imu, cfg_);

        // Recover error relative to predicted nominal.
        chi_pred.col(i).segment<3>(IDX_POS) = s_pred.pos - nom_pred.pos;
        chi_pred.col(i).segment<3>(IDX_VEL) = s_pred.vel - nom_pred.vel;
        // Attitude error: dq = q_pred ⊗ q_nom_pred^-1 → δθ = log(dq).
        Vector4 dq = quat_mult(s_pred.quat, quat_conj(nom_pred.quat));
        chi_pred.col(i).segment<3>(IDX_ATT) = quat_log(dq);
        chi_pred.col(i).segment<3>(IDX_BG)  = s_pred.bg - nom_pred.bg;
        chi_pred.col(i).segment<3>(IDX_BA)  = s_pred.ba - nom_pred.ba;
    }

    // Predicted mean of the *error* — should be ≈ 0 by construction; keep
    // the residual for numerical robustness when sigmas are not exactly
    // antisymmetric (possible after Cholesky regularisation).
    StateVec15Ukf x_mean = wm0_ * chi_pred.col(0);
    for (int i = 1; i < kUkf15SigmaCount; ++i) {
        x_mean += wi_ * chi_pred.col(i);
    }

    // Predicted covariance: weighted outer-product of sigma deviations.
    Covariance15Ukf P_pred = Covariance15Ukf::Zero();
    {
        StateVec15Ukf d0 = chi_pred.col(0) - x_mean;
        P_pred += wc0_ * d0 * d0.transpose();
    }
    for (int i = 1; i < kUkf15SigmaCount; ++i) {
        StateVec15Ukf d = chi_pred.col(i) - x_mean;
        P_pred += wi_ * d * d.transpose();
    }

    // Add discretized process noise — shared CWNA builder, same exact Q model
    // as EKF15/EKF22/CKF15 (J-R7.64, Rule #23): pos-vel van Loan block + att +
    // bias random walks. See process_noise_q.hpp.
    const auto& pn = cfg_.process_noise;
    Covariance15Ukf Q = Covariance15Ukf::Zero();
    add_error_state_process_noise(Q, pn, dt);

    P_ = P_pred + Q;
    P_ = 0.5 * (P_ + P_.transpose().eval());   // symmetrize

    // The "predicted nominal" becomes the new nominal. Any non-zero error
    // mean (numerical residual) is folded into the nominal so the post-
    // predict error mean is reset to zero.
    nominal_.pos_ned          = nom_pred.pos + x_mean.segment<3>(IDX_POS);
    nominal_.vel_ned          = nom_pred.vel + x_mean.segment<3>(IDX_VEL);
    nominal_.quat_body_to_ned = quat_normalize(
        quat_mult(nom_pred.quat, quat_exp(x_mean.segment<3>(IDX_ATT))));
    nominal_.gyro_bias        = nom_pred.bg + x_mean.segment<3>(IDX_BG);
    nominal_.accel_bias       = nom_pred.ba + x_mean.segment<3>(IDX_BA);
    nominal_.t               += dt;
}

// ---------------------------------------------------------------------------
// GPS update — linear measurement → degenerates to standard KF update.
// ---------------------------------------------------------------------------
MeasurementUpdateOutcome Ukf15::update_gps(const GpsMeas& meas) {
    // Rule #12: input validation.
    if (!is_valid_sigma(meas.pos_sigma_m) ||
        (meas.has_velocity && !is_valid_sigma(meas.vel_sigma_m_s)) ||
        !is_valid_meas3(meas.pos_ned) ||
        (meas.has_velocity && !is_valid_meas3(meas.vel_ned))) {
        ++diag_.rejections_total;
        return MeasurementUpdateOutcome::Rejected;
    }

    StateVec15Ukf dx = StateVec15Ukf::Zero();

    if (meas.has_velocity) {
        Eigen::Matrix<Scalar, 6, kEkf15Dim> H =
            Eigen::Matrix<Scalar, 6, kEkf15Dim>::Zero();
        H.block<3, 3>(0, IDX_POS) = Matrix3::Identity();
        H.block<3, 3>(3, IDX_VEL) = Matrix3::Identity();

        Eigen::Matrix<Scalar, 6, 6> R = Eigen::Matrix<Scalar, 6, 6>::Zero();
        R.diagonal().segment<3>(0).setConstant(r_floor(meas.pos_sigma_m));
        R.diagonal().segment<3>(3).setConstant(r_floor(meas.vel_sigma_m_s));

        Eigen::Matrix<Scalar, 6, 1> y;
        y.segment<3>(0) = meas.pos_ned - nominal_.pos_ned;
        y.segment<3>(3) = meas.vel_ned - nominal_.vel_ned;

        if (apply_update<6>(P_, dx, H, R, y, diag_, cfg_) == MeasurementUpdateOutcome::Rejected)
            return MeasurementUpdateOutcome::Rejected;
    } else {
        Eigen::Matrix<Scalar, 3, kEkf15Dim> H =
            Eigen::Matrix<Scalar, 3, kEkf15Dim>::Zero();
        H.block<3, 3>(0, IDX_POS) = Matrix3::Identity();

        Eigen::Matrix<Scalar, 3, 3> R = Eigen::Matrix<Scalar, 3, 3>::Zero();
        R.diagonal().setConstant(r_floor(meas.pos_sigma_m));

        Vector3 y = meas.pos_ned - nominal_.pos_ned;
        if (apply_update<3>(P_, dx, H, R, y, diag_, cfg_) == MeasurementUpdateOutcome::Rejected)
            return MeasurementUpdateOutcome::Rejected;
    }

    inject_correction(dx);
    diag_.gps_used = true;
    return MeasurementUpdateOutcome::Accepted;
}

// ---------------------------------------------------------------------------
// Baro update — single-DOF altitude.
// ---------------------------------------------------------------------------
MeasurementUpdateOutcome Ukf15::update_baro(const BaroMeas& meas) {
    // Rule #12: input validation.
    if (!is_valid_sigma(meas.sigma_m) || !std::isfinite(meas.altitude_m)) {
        ++diag_.rejections_total;
        return MeasurementUpdateOutcome::Rejected;
    }

    StateVec15Ukf dx = StateVec15Ukf::Zero();

    Eigen::Matrix<Scalar, 1, kEkf15Dim> H =
        Eigen::Matrix<Scalar, 1, kEkf15Dim>::Zero();
    H(0, IDX_POS + 2) = -1.0;   // ∂(alt) / ∂(p_D) = -1

    Eigen::Matrix<Scalar, 1, 1> R;
    R(0, 0) = r_floor(meas.sigma_m);

    Eigen::Matrix<Scalar, 1, 1> y;
    y(0) = meas.altitude_m - (-nominal_.pos_ned(2));

    if (apply_update<1>(P_, dx, H, R, y, diag_, cfg_) == MeasurementUpdateOutcome::Rejected)
        return MeasurementUpdateOutcome::Rejected;
    inject_correction(dx);
    diag_.baro_used = true;
    return MeasurementUpdateOutcome::Accepted;
}

// ---------------------------------------------------------------------------
// Apply error-state correction to nominal (same algebra as EKF15).
// ---------------------------------------------------------------------------
void Ukf15::inject_correction(const StateVec15Ukf& dx) {
    nominal_.pos_ned   += dx.segment<3>(IDX_POS);
    nominal_.vel_ned   += dx.segment<3>(IDX_VEL);
    Vector3 dtheta      = dx.segment<3>(IDX_ATT);
    Vector4 dq          = quat_exp(dtheta);
    nominal_.quat_body_to_ned = quat_normalize(quat_mult(nominal_.quat_body_to_ned, dq));
    nominal_.gyro_bias  += dx.segment<3>(IDX_BG);
    nominal_.accel_bias += dx.segment<3>(IDX_BA);
}

}  // namespace jihad::nav
