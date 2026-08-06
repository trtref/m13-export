// SPDX-License-Identifier: Apache-2.0
// @req SR-NAV-ROBUST-001 @req SR-NAV-ROBUST-002 @req SR-NAV-ROBUST-003 @req SR-NAV-ROBUST-004
// jihad/nav/ckf15.cpp — 15-state Error-State Cubature Kalman Filter.
//
// References (Rule #19 baseline anchor — see docs/system/BASELINE_REGISTRY.yaml):
//   * Arasaratnam, I. and Haykin, S. (2009). "Cubature Kalman Filters."
//     IEEE Transactions on Automatic Control, Vol. 54, No. 6,
//     pp. 1254-1269. — 3rd-order spherical-radial cubature rule:
//     2n points at radius √n on principal axes of P, weighted 1/(2n).
//   * Crassidis, J. L. and Markley, F. L. (2003). "Unscented Filtering
//     for Spacecraft Attitude Estimation." JGCD Vol. 26, No. 4. —
//     error-state attitude algebra reused from UKF15 / USQUE.
//   * Markley, F. L. (2003). "Attitude Error Representations for Kalman
//     Filtering." JGCD / AAS Paper 01-309. — Eq. 21a rotation-vector
//     parametrisation + antipodal convention q4 > 0 in quat_log().
//   * Solà, J. (2017). "Quaternion kinematics for the error-state KF."
//     arXiv 1711.02508. — quaternion exp/log identities.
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
//   - Cubature Cholesky uses cholesky_with_psd_repair(): an indefinite or
//     non-finite P is repaired to the nearest PSD matrix (eigenvalue floor)
//     and counted in diagnostics, instead of silently returning a zero-spread
//     cubature set that collapses the predicted covariance (Rule #12 / #13).

#include "jihad/nav/ckf15.hpp"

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
// Strapdown integration of a single cubature point's nominal state over dt.
// Same kinematics as UKF15 — kept local to avoid header coupling.
// ---------------------------------------------------------------------------
struct CubatureState {
    Vector3 pos;
    Vector3 vel;
    Vector4 quat;
    Vector3 bg;
    Vector3 ba;
};

CubatureState propagate_cubature(const CubatureState& s_in,
                                  const ImuSample& imu,
                                  const Ckf15Config& cfg) {
    const Scalar dt = imu.dt;
    CubatureState s = s_in;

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

    Vector4 dq = quat_exp(omega * dt);
    s.quat = quat_normalize(quat_mult(s.quat, dq));
    // Biases random-walk: nominal value unchanged in propagation.
    return s;
}

// ---------------------------------------------------------------------------
// Generic Kalman update (linear measurement). Rule #12 hardened — see
// ekf15.cpp for the full design rationale.
// ---------------------------------------------------------------------------
template <int M_DIM>
MeasurementUpdateOutcome apply_update(Covariance15Ckf& P,
                  StateVec15Ckf& dx,
                  const Eigen::Matrix<Scalar, M_DIM, kEkf15Dim>& H,
                  const Eigen::Matrix<Scalar, M_DIM, M_DIM>& R,
                  const Eigen::Matrix<Scalar, M_DIM, 1>& y,
                  EkfDiagnostics& diag,
                  const Ckf15Config& cfg) {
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
    const Covariance15Ckf P_prior = P;
    const Covariance15Ckf IKH = Covariance15Ckf::Identity() - K * H;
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
Ckf15::Ckf15(Ckf15Config cfg) : cfg_(cfg) {
    P_ = default_initial_covariance();
}

Covariance15Ckf Ckf15::default_initial_covariance() {
    // Identical to EKF15 / UKF15 priors — same physical units and meanings.
    Covariance15Ckf P = Covariance15Ckf::Zero();
    P.diagonal().segment<3>(IDX_POS).setConstant(100.0);    // pos σ = 10 m
    P.diagonal().segment<3>(IDX_VEL).setConstant(1.0);      // vel σ = 1 m/s
    P.diagonal().segment<3>(IDX_ATT).setConstant(0.0076);   // att σ = 5°
    P.diagonal().segment<3>(IDX_BG ).setConstant(0.0025);   // gyro bias σ = 0.05 rad/s
    P.diagonal().segment<3>(IDX_BA ).setConstant(0.25);     // accel bias σ = 0.5 m/s²
    return P;
}

void Ckf15::initialize(const NavStateInternal& nominal,
                       const Covariance15Ckf& P0) {
    nominal_ = nominal;
    nominal_.quat_body_to_ned = quat_normalize(nominal.quat_body_to_ned);
    P_ = P0;
    diag_ = EkfDiagnostics{};
}

void Ckf15::reset() {
    nominal_ = NavStateInternal{};
    P_ = default_initial_covariance();
    diag_ = EkfDiagnostics{};
}

// ---------------------------------------------------------------------------
// Cubature-point generation — spherical-radial 3rd-order rule.
//
// For n-dim Gaussian N(0, P): draw 2n points at radius √n on the principal
// axes of P, weighted equally Wᵢ = 1/(2n).
// ---------------------------------------------------------------------------
CubatureMatrix15 Ckf15::generate_cubature_points() {
    CubatureMatrix15 cub = CubatureMatrix15::Zero();
    const Scalar sqrt_n = std::sqrt(static_cast<Scalar>(kEkf15Dim));

    // Cholesky factor L such that L·Lᵀ = P. The healthy path is the direct
    // decomposition — byte-for-byte identical to the pre-fix code, so
    // parity/determinism are untouched (Rule #20 / R2).
    Eigen::LLT<Covariance15Ckf> chol(P_);
    // Eigen's LLT::info() flags non-positive pivots but does NOT reliably flag
    // NaN/Inf, so the finiteness check is explicit (a NaN factor would poison
    // the cubature set and the downstream quaternion math).
    if (chol.info() != Eigen::Success || !P_.allFinite()) {
        // P drifted indefinite/non-finite. The OLD code added a tiny diagonal
        // jitter and, failing that, returned a ZERO cubature set — silently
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
        chol.compute(P_);
    }
    JIHAD_ASSERT(chol.info() == Eigen::Success);
    Covariance15Ckf L = chol.matrixL();

    // χⁱ      = +√n · L_:,i   for i = 0..n-1
    // χⁱ⁺ⁿ  = -√n · L_:,i   for i = 0..n-1
    cub.middleCols<kEkf15Dim>(0)            =  sqrt_n * L;
    cub.middleCols<kEkf15Dim>(kEkf15Dim)    = -sqrt_n * L;
    return cub;
}

// ---------------------------------------------------------------------------
// Predict — cubature-point propagation through nonlinear strapdown.
// ---------------------------------------------------------------------------
void Ckf15::predict(const ImuSample& imu) {
    const Scalar dt = imu.dt;
    if (dt <= 0.0) return;

    CubatureMatrix15 chi = generate_cubature_points();

    // Propagate the nominal (zero-error) state — gives the predicted
    // nominal mean. CKF has no "central" cubature point, but we still
    // need the nominal forward-integration as a reference for recovering
    // the error of each cubature point.
    CubatureState nom_in;
    nom_in.pos  = nominal_.pos_ned;
    nom_in.vel  = nominal_.vel_ned;
    nom_in.quat = nominal_.quat_body_to_ned;
    nom_in.bg   = nominal_.gyro_bias;
    nom_in.ba   = nominal_.accel_bias;
    CubatureState nom_pred = propagate_cubature(nom_in, imu, cfg_);

    // Propagate each cubature point and recover its post-predict error
    // relative to the predicted nominal mean.
    CubatureMatrix15 chi_pred = CubatureMatrix15::Zero();
    for (int i = 0; i < kCkf15CubaturePointsCount; ++i) {
        const Vector3 dp_in     = chi.col(i).segment<3>(IDX_POS);
        const Vector3 dv_in     = chi.col(i).segment<3>(IDX_VEL);
        const Vector3 dtheta_in = chi.col(i).segment<3>(IDX_ATT);
        const Vector3 dbg_in    = chi.col(i).segment<3>(IDX_BG);
        const Vector3 dba_in    = chi.col(i).segment<3>(IDX_BA);

        CubatureState s_in;
        s_in.pos  = nominal_.pos_ned + dp_in;
        s_in.vel  = nominal_.vel_ned + dv_in;
        s_in.quat = quat_normalize(quat_mult(nominal_.quat_body_to_ned,
                                              quat_exp(dtheta_in)));
        s_in.bg   = nominal_.gyro_bias + dbg_in;
        s_in.ba   = nominal_.accel_bias + dba_in;

        CubatureState s_pred = propagate_cubature(s_in, imu, cfg_);

        chi_pred.col(i).segment<3>(IDX_POS) = s_pred.pos - nom_pred.pos;
        chi_pred.col(i).segment<3>(IDX_VEL) = s_pred.vel - nom_pred.vel;
        Vector4 dq = quat_mult(s_pred.quat, quat_conj(nom_pred.quat));
        chi_pred.col(i).segment<3>(IDX_ATT) = quat_log(dq);
        chi_pred.col(i).segment<3>(IDX_BG)  = s_pred.bg - nom_pred.bg;
        chi_pred.col(i).segment<3>(IDX_BA)  = s_pred.ba - nom_pred.ba;
    }

    // Predicted error mean — should be ≈ 0 by symmetric construction.
    // Keep the residual for numerical robustness when the Cholesky
    // regulariser kicked in.
    const Scalar w = weight();
    StateVec15Ckf x_mean = StateVec15Ckf::Zero();
    for (int i = 0; i < kCkf15CubaturePointsCount; ++i) {
        x_mean += w * chi_pred.col(i);
    }

    // Predicted covariance: equally-weighted outer product of cubature
    // deviations from the mean.
    Covariance15Ckf P_pred = Covariance15Ckf::Zero();
    for (int i = 0; i < kCkf15CubaturePointsCount; ++i) {
        StateVec15Ckf d = chi_pred.col(i) - x_mean;
        P_pred += w * d * d.transpose();
    }

    // Add discretized process noise — shared CWNA builder, same exact Q model
    // as EKF15/EKF22/UKF15 (J-R7.64, Rule #23): pos-vel van Loan block + att +
    // bias random walks. See process_noise_q.hpp.
    const auto& pn = cfg_.process_noise;
    Covariance15Ckf Q = Covariance15Ckf::Zero();
    add_error_state_process_noise(Q, pn, dt);

    P_ = P_pred + Q;
    P_ = 0.5 * (P_ + P_.transpose().eval());

    // The predicted nominal becomes the new nominal. Any non-zero error
    // mean (numerical residual) is folded in so the post-predict error
    // mean is reset to zero.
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
MeasurementUpdateOutcome Ckf15::update_gps(const GpsMeas& meas) {
    // Rule #12: input validation.
    if (!is_valid_sigma(meas.pos_sigma_m) ||
        (meas.has_velocity && !is_valid_sigma(meas.vel_sigma_m_s)) ||
        !is_valid_meas3(meas.pos_ned) ||
        (meas.has_velocity && !is_valid_meas3(meas.vel_ned))) {
        ++diag_.rejections_total;
        return MeasurementUpdateOutcome::Rejected;
    }

    StateVec15Ckf dx = StateVec15Ckf::Zero();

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
MeasurementUpdateOutcome Ckf15::update_baro(const BaroMeas& meas) {
    // Rule #12: input validation.
    if (!is_valid_sigma(meas.sigma_m) || !std::isfinite(meas.altitude_m)) {
        ++diag_.rejections_total;
        return MeasurementUpdateOutcome::Rejected;
    }

    StateVec15Ckf dx = StateVec15Ckf::Zero();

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
// Apply error-state correction to nominal (same algebra as EKF15 / UKF15).
// ---------------------------------------------------------------------------
void Ckf15::inject_correction(const StateVec15Ckf& dx) {
    nominal_.pos_ned   += dx.segment<3>(IDX_POS);
    nominal_.vel_ned   += dx.segment<3>(IDX_VEL);
    Vector3 dtheta      = dx.segment<3>(IDX_ATT);
    Vector4 dq          = quat_exp(dtheta);
    nominal_.quat_body_to_ned = quat_normalize(quat_mult(nominal_.quat_body_to_ned, dq));
    nominal_.gyro_bias  += dx.segment<3>(IDX_BG);
    nominal_.accel_bias += dx.segment<3>(IDX_BA);
}

}  // namespace jihad::nav
