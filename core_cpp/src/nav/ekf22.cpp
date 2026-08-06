// SPDX-License-Identifier: Apache-2.0
// @req SR-NAV-ROBUST-001 @req SR-NAV-ROBUST-002 @req SR-NAV-ROBUST-003 @req SR-NAV-ROBUST-004 @req SR-NAV-ROBUST-005
// jihad/nav/ekf22.cpp — 22-state Error-State EKF (INS+GPS+Baro+Mag).
//
// References (Rule #19 baseline anchor — see docs/system/BASELINE_REGISTRY.yaml):
//   * Markley, F. L. (2003). "Attitude Error Representations for Kalman
//     Filtering." JGCD / AAS Paper 01-309. — MEKF reset semantics +
//     rotation-vector error parametrisation (identical to EKF15).
//   * Solà, J. (2017). "Quaternion kinematics for the error-state KF."
//     arXiv 1711.02508. — full INS error-state algebra + magnetometer
//     measurement Jacobian (R^T · [m_earth]_x) in §5.4.
// Extensions over EKF15: mag_earth NED + mag_bias body + baro_bias.
//
// CATEGORY: flight_optional
//
// IEEE 754 audit (Rule #12, J-R7.6.1):
//   - All scalar comparisons handle NaN: rejection on NaN, not acceptance.
//   - All matrix solves use Eigen::LDLT and check info() + isPositive()
//     BEFORE the chi² gate.
//   - All R-diagonal entries are floored via `r_floor()` (max(σ², 1e-12)).
//   - Covariance update uses Joseph form `(I-KH)P(I-KH)' + KRK'`.
//   - Predict step ends with explicit symmetrisation `0.5*(P+P')`.

#include "jihad/nav/ekf22.hpp"

#include "jihad/math/geodesy.hpp"
#include "jihad/math/quaternion.hpp"
#include "jihad/nav/discretize_transition.hpp"  // J-R7.36.6: higher-order Φ
#include "jihad/nav/numerical_robustness.hpp"
#include "jihad/nav/process_noise_q.hpp"       // J-R7.64: shared CWNA Q builder

#include <Eigen/Cholesky>
#include <cmath>

namespace jihad::nav {

namespace {

using math::quaternion_multiply;
using math::quaternion_exp;
using math::quaternion_to_rotation_matrix;

const auto& quat_mult = quaternion_multiply;
const auto& quat_exp = quaternion_exp;

Vector4 quat_normalize(const Vector4& q) {
    const Scalar n = q.norm();
    if (n < 1e-12) return Vector4(1, 0, 0, 0);
    return q / n;
}

Matrix3 quat_to_R(const Vector4& q) {
    return quaternion_to_rotation_matrix(q);
}

Matrix3 skew(const Vector3& v) {
    Matrix3 S;
    S <<     0, -v(2),  v(1),
         v(2),     0, -v(0),
        -v(1),  v(0),     0;
    return S;
}

// Rule #12 (J-R7.6.1) hardened generic Kalman update — see ekf15.cpp for the
// full design rationale. Mirrors that implementation modulo the 22-state
// covariance type.
template <int M_DIM>
MeasurementUpdateOutcome apply_update(Covariance22& P,
                  StateVec22& dx,
                  const Eigen::Matrix<Scalar, M_DIM, kEkf22Dim>& H,
                  const Eigen::Matrix<Scalar, M_DIM, M_DIM>& R,
                  const Eigen::Matrix<Scalar, M_DIM, 1>& y,
                  EkfDiagnostics& diag,
                  const Ekf22Config& cfg) {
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

    const Eigen::Matrix<Scalar, M_DIM, kEkf22Dim> HP = H * P;
    const Eigen::Matrix<Scalar, kEkf22Dim, M_DIM> K = ldlt.solve(HP).transpose();
    dx += K * y;

    // J-R7.COVARIANCE-HEALTH-HARDENING — save P before the update so we
    // can restore it if the Joseph form produces NaN/Inf.
    const Covariance22 P_prior = P;
    const Covariance22 IKH = Covariance22::Identity() - K * H;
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
Ekf22::Ekf22(Ekf22Config cfg) : cfg_(cfg) {
    P_ = default_initial_covariance();
}

Covariance22 Ekf22::default_initial_covariance() {
    Covariance22 P = Covariance22::Zero();
    P.diagonal().segment<3>(IDX_POS).setConstant(100.0);
    P.diagonal().segment<3>(IDX_VEL).setConstant(1.0);
    P.diagonal().segment<3>(IDX_ATT).setConstant(0.0076);
    P.diagonal().segment<3>(IDX_BG ).setConstant(0.0025);
    P.diagonal().segment<3>(IDX_BA ).setConstant(0.25);
    // mag earth perturbation σ = 200 nT
    P.diagonal().segment<3>(IDX_MAG_EARTH).setConstant(200.0 * 200.0);
    // mag body bias σ = 500 nT
    P.diagonal().segment<3>(IDX_BMAG).setConstant(500.0 * 500.0);
    // baro bias σ = 100 Pa
    P(IDX_BBARO, IDX_BBARO) = 100.0 * 100.0;
    return P;
}

void Ekf22::initialize(const NavStateInternal& nominal, const Covariance22& P0) {
    nominal_ = nominal;
    nominal_.quat_body_to_ned = quat_normalize(nominal.quat_body_to_ned);
    P_ = P0;
    diag_ = EkfDiagnostics{};
}

void Ekf22::reset() {
    nominal_ = NavStateInternal{};
    P_ = default_initial_covariance();
    diag_ = EkfDiagnostics{};
}

// ---------------------------------------------------------------------------
// Predict
// ---------------------------------------------------------------------------
void Ekf22::predict(const ImuSample& imu) {
    const Scalar dt = imu.dt;
    if (dt <= 0.0) return;

    Vector3 omega = imu.gyro_rad_s - nominal_.gyro_bias;
    Vector3 acc_b = imu.accel_m_s2 - nominal_.accel_bias;

    if (cfg_.compensate_earth_rate) {
        const Scalar phi = cfg_.latitude_for_earth_rate;
        Vector3 omega_e_ned(math::wgs84::OMEGA_E * std::cos(phi),
                            0.0,
                            -math::wgs84::OMEGA_E * std::sin(phi));
        Matrix3 R = quat_to_R(nominal_.quat_body_to_ned);
        omega -= R.transpose() * omega_e_ned;
    }

    Matrix3 R = quat_to_R(nominal_.quat_body_to_ned);
    Vector3 acc_ned = R * acc_b + cfg_.gravity_ned;

    Vector3 p_new = nominal_.pos_ned + nominal_.vel_ned * dt + 0.5 * acc_ned * dt * dt;
    Vector3 v_new = nominal_.vel_ned + acc_ned * dt;
    Vector4 dq = quat_exp(omega * dt);
    Vector4 q_new = quat_normalize(quat_mult(nominal_.quat_body_to_ned, dq));

    nominal_.pos_ned = p_new;
    nominal_.vel_ned = v_new;
    nominal_.quat_body_to_ned = q_new;
    nominal_.t += dt;

    // J-R7.36.6 (Zarchan Ch.1 Gap #3 closure): build continuous F_c then
    // discretize via 3rd-order truncated Taylor series (Φ ≈ exp(F_c·dt),
    // O(dt^4) error). The new IDX_MAG_EARTH / IDX_BMAG / IDX_BBARO states
    // are random walks → F_c rows zero → Φ on those blocks reduces to I
    // by construction (same as the legacy `Identity()` initializer).
    // See `jihad/nav/discretize_transition.hpp` for derivation.
    Eigen::Matrix<Scalar, kEkf22Dim, kEkf22Dim> F_c =
        Eigen::Matrix<Scalar, kEkf22Dim, kEkf22Dim>::Zero();

    F_c.block<3, 3>(IDX_POS, IDX_VEL) = Matrix3::Identity();
    F_c.block<3, 3>(IDX_VEL, IDX_ATT) = -R * skew(acc_b);
    F_c.block<3, 3>(IDX_VEL, IDX_BA)  = -R;
    F_c.block<3, 3>(IDX_ATT, IDX_ATT) = -skew(omega);
    F_c.block<3, 3>(IDX_ATT, IDX_BG)  = -Matrix3::Identity();
    // F_c rows for IDX_MAG_EARTH / IDX_BMAG / IDX_BBARO are zero
    // (random walks) — Taylor series Φ reduces to identity on those blocks.

    const Eigen::Matrix<Scalar, kEkf22Dim, kEkf22Dim> F =
        discretize_transition_taylor<kEkf22Dim, 3>(F_c, dt);

    // Q (22×22). J-R7.64: shared 15-state CWNA builder (pos-vel block + att +
    // biases — Rule #23) + the EKF22-only mag/baro random-walk extras.
    const auto& pn = cfg_.process_noise;
    Eigen::Matrix<Scalar, kEkf22Dim, kEkf22Dim> Q =
        Eigen::Matrix<Scalar, kEkf22Dim, kEkf22Dim>::Zero();
    add_error_state_process_noise(Q, pn, dt);
    Q.diagonal().segment<3>(IDX_MAG_EARTH).setConstant(pn.mag_earth_random_walk * pn.mag_earth_random_walk * dt);
    Q.diagonal().segment<3>(IDX_BMAG).setConstant(pn.mag_bias_random_walk * pn.mag_bias_random_walk * dt);
    Q(IDX_BBARO, IDX_BBARO) = pn.baro_bias_random_walk * pn.baro_bias_random_walk * dt;

    P_ = F * P_ * F.transpose() + Q;
    // Rule #12: explicit symmetrisation after predict.
    P_ = static_cast<Scalar>(0.5) * (P_ + P_.transpose().eval());
}

// ---------------------------------------------------------------------------
// GPS + baro updates
// ---------------------------------------------------------------------------
MeasurementUpdateOutcome Ekf22::update_gps(const GpsMeas& meas) {
    // Rule #12: input validation.
    if (!is_valid_sigma(meas.pos_sigma_m) ||
        (meas.has_velocity && !is_valid_sigma(meas.vel_sigma_m_s)) ||
        !is_valid_meas3(meas.pos_ned) ||
        (meas.has_velocity && !is_valid_meas3(meas.vel_ned))) {
        ++diag_.rejections_total;
        return MeasurementUpdateOutcome::Rejected;
    }

    StateVec22 dx = StateVec22::Zero();

    if (meas.has_velocity) {
        Eigen::Matrix<Scalar, 6, kEkf22Dim> H =
            Eigen::Matrix<Scalar, 6, kEkf22Dim>::Zero();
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
        Eigen::Matrix<Scalar, 3, kEkf22Dim> H =
            Eigen::Matrix<Scalar, 3, kEkf22Dim>::Zero();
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

MeasurementUpdateOutcome Ekf22::update_baro(const BaroMeas& meas) {
    // Rule #12: input validation.
    if (!is_valid_sigma(meas.sigma_m) || !std::isfinite(meas.altitude_m)) {
        ++diag_.rejections_total;
        return MeasurementUpdateOutcome::Rejected;
    }

    StateVec22 dx = StateVec22::Zero();

    Eigen::Matrix<Scalar, 1, kEkf22Dim> H =
        Eigen::Matrix<Scalar, 1, kEkf22Dim>::Zero();
    H(0, IDX_POS + 2) = -1.0;
    // baro bias affects predicted altitude (alt_pred = -p_D - bias_baro_m)
    // We treat baro bias in pressure units; conversion to altitude is
    // approximately bias_pa / (-rho·g) ≈ -bias_pa / 12 (at sea level).
    // For simplicity, we model baro bias directly in altitude meters by
    // scaling pn.baro_bias_random_walk accordingly. H entry on δb_baro:
    H(0, IDX_BBARO) = 1.0;   // δalt_meas = +δbias

    Eigen::Matrix<Scalar, 1, 1> R;
    R(0, 0) = r_floor(meas.sigma_m);

    Eigen::Matrix<Scalar, 1, 1> y;
    // Predicted altitude:  -p_D + b_baro   (both in meters)
    y(0) = meas.altitude_m - (-nominal_.pos_ned(2) + nominal_.baro_bias_pa);

    if (apply_update<1>(P_, dx, H, R, y, diag_, cfg_) == MeasurementUpdateOutcome::Rejected)
        return MeasurementUpdateOutcome::Rejected;
    inject_correction(dx);
    diag_.baro_used = true;
    return MeasurementUpdateOutcome::Accepted;
}

// ---------------------------------------------------------------------------
// Magnetometer update
// ---------------------------------------------------------------------------
MeasurementUpdateOutcome Ekf22::update_mag(const MagMeas& meas) {
    // Rule #12: input validation.
    if (!is_valid_sigma(meas.sigma_nt) || !is_valid_meas3(meas.field_body_nt)) {
        ++diag_.rejections_total;
        return MeasurementUpdateOutcome::Rejected;
    }

    StateVec22 dx = StateVec22::Zero();

    Matrix3 R_b2n = quat_to_R(nominal_.quat_body_to_ned);
    // Predicted body-frame mag = R_body_to_mag · R^T · m_earth_NED + b_mag
    // (R_body_to_mag = identity by default; treats the small mounting offset.)
    Vector3 m_pred_body = cfg_.R_body_to_mag * (R_b2n.transpose() * nominal_.mag_earth_nt)
                          + nominal_.mag_bias;

    // Innovation
    Eigen::Matrix<Scalar, 3, 1> y = meas.field_body_nt - m_pred_body;

    // H Jacobian (J-NAV-MAG-15 fix — the previous form was WRONG):
    //
    // BODY-frame attitude error (inject_correction: q ⊗ exp(δθ) — right
    // multiplication ⇒ R_true = R_nom·(I + [δθ]×)):
    //   m_body(δθ) = R_b2m·(I − [δθ]×)·R_nom^T·m_e + b_mag
    //              = m_pred0 + R_b2m·[R_nom^T·m_e]×·δθ
    //   ⇒ ∂/∂δθ = R_b2m·skew(R_nom^T·m_e)      (Sola 2017 §5.4, body-frame δθ)
    //
    // The pre-fix form R_b2m·R^T·[m_e]× maps a NED-frame δθ
    // ([R^T·m]× = R^T·[m]×·R ≠ R^T·[m]× in general) — its updates were
    // ACCEPTED by the chi² gate but pushed the attitude estimate AWAY from
    // truth, which is why a mag-enabled EKF22 still tumbled on Qabthah1.
    //
    //   ∂/∂(δm_earth_NED) = R_b2m · R_nominal^T  (3×3)
    //   ∂/∂(δb_mag_body)  = I_3                (3×3)
    Eigen::Matrix<Scalar, 3, kEkf22Dim> H =
        Eigen::Matrix<Scalar, 3, kEkf22Dim>::Zero();
    H.block<3, 3>(0, IDX_ATT)        = cfg_.R_body_to_mag * skew(R_b2n.transpose() * nominal_.mag_earth_nt);
    H.block<3, 3>(0, IDX_MAG_EARTH)  = cfg_.R_body_to_mag * R_b2n.transpose();
    H.block<3, 3>(0, IDX_BMAG)       = Matrix3::Identity();

    Eigen::Matrix<Scalar, 3, 3> R_meas = Eigen::Matrix<Scalar, 3, 3>::Zero();
    R_meas.diagonal().setConstant(r_floor(meas.sigma_nt));

    if (apply_update<3>(P_, dx, H, R_meas, y, diag_, cfg_) == MeasurementUpdateOutcome::Rejected)
        return MeasurementUpdateOutcome::Rejected;
    inject_correction(dx);
    diag_.mag_used = true;
    return MeasurementUpdateOutcome::Accepted;
}

// ---------------------------------------------------------------------------
void Ekf22::inject_correction(const StateVec22& dx) {
    nominal_.pos_ned   += dx.segment<3>(IDX_POS);
    nominal_.vel_ned   += dx.segment<3>(IDX_VEL);
    Vector3 dtheta      = dx.segment<3>(IDX_ATT);
    Vector4 dq          = quat_exp(dtheta);
    nominal_.quat_body_to_ned = quat_normalize(quat_mult(nominal_.quat_body_to_ned, dq));
    nominal_.gyro_bias  += dx.segment<3>(IDX_BG);
    nominal_.accel_bias += dx.segment<3>(IDX_BA);
    nominal_.mag_earth_nt += dx.segment<3>(IDX_MAG_EARTH);
    nominal_.mag_bias     += dx.segment<3>(IDX_BMAG);
    nominal_.baro_bias_pa += dx(IDX_BBARO);
}

}  // namespace jihad::nav
