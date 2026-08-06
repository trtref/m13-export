// SPDX-License-Identifier: Apache-2.0
// @req SR-NAV-ROBUST-001 @req SR-NAV-ROBUST-002 @req SR-NAV-ROBUST-003 @req SR-NAV-ROBUST-004 @req SR-NAV-ROBUST-005
// jihad/nav/ekf15.cpp — 15-state Error-State EKF (INS+GPS+Baro).
//
// References (Rule #19 baseline anchor — see docs/system/BASELINE_REGISTRY.yaml):
//   * Markley, F. L. (2003). "Attitude Error Representations for Kalman
//     Filtering." JGCD / AAS Paper 01-309. NASA Goddard GSFC. — the
//     canonical Multiplicative EKF (MEKF) reference: Eq. 17 reset
//     semantics q̂(+) = δq(â) ⊗ q̂(-) implemented in inject_correction(),
//     Eq. 21a rotation-vector error parametrisation in quat_exp().
//   * Solà, J. (2017). "Quaternion kinematics for the error-state KF."
//     arXiv 1711.02508. — full 15-state INS error-state structure
//     (pos + vel + att + gyro_bias + accel_bias) which Markley
//     (attitude-only) does not cover.
// Body→NED quaternion convention, scalar-first.
//
// CATEGORY: flight_optional
// Rule #6 (AGENTS.md §1): Ships only on missions that pick EKF15 as the
// estimator (vs EKF22 / UKF15 / CKF15 / MHE / IMM / factor_graph_smoother).
// Default for mcu profile — the heavier UKF15/MHE need linux profile.
//
// IEEE 754 audit (Rule #12, J-R7.6.1):
//   - All scalar comparisons handle NaN: rejection on NaN, not acceptance.
//   - All matrix solves use Eigen::LDLT and check info() + isPositive()
//     BEFORE the chi² gate (a NaN chi² from a singular S used to slip
//     through `chi² > threshold` because every IEEE-754 NaN comparison is
//     false).
//   - All R-diagonal entries are floored via `r_floor()` (max(σ², 1e-12)).
//   - Covariance update uses Joseph form `(I-KH)P(I-KH)' + KRK'` to
//     preserve PSD across long IMU-only propagation.
//   - Predict step ends with explicit symmetrisation `0.5*(P+P')`.

#include "jihad/nav/ekf15.hpp"

#include "jihad/math/geodesy.hpp"      // wgs84::OMEGA_E (for earth-rate)
#include "jihad/math/quaternion.hpp"   // quaternion ops
#include "jihad/nav/discretize_transition.hpp"  // J-R7.36.6: higher-order Φ
#include "jihad/nav/numerical_robustness.hpp"  // r_floor / is_valid_sigma
#include "jihad/nav/process_noise_q.hpp"       // J-R7.64: shared CWNA Q builder

#include <Eigen/Cholesky>
#include <Eigen/LU>  // .inverse() — explicit, not via common/types.hpp (Rule #15)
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

}  // namespace

// ---------------------------------------------------------------------------
// Construction / initialization
// ---------------------------------------------------------------------------
Ekf15::Ekf15(Ekf15Config cfg) : cfg_(cfg) {
    P_ = default_initial_covariance();
}

Covariance15 Ekf15::default_initial_covariance() {
    Covariance15 P = Covariance15::Zero();
    // pos σ = 10 m
    P.diagonal().segment<3>(IDX_POS).setConstant(100.0);
    // vel σ = 1 m/s
    P.diagonal().segment<3>(IDX_VEL).setConstant(1.0);
    // attitude σ = 5° = 0.087 rad
    P.diagonal().segment<3>(IDX_ATT).setConstant(0.0076);   // (0.087)² ≈ 0.0076
    // gyro bias σ = 0.05 rad/s
    P.diagonal().segment<3>(IDX_BG).setConstant(0.0025);
    // accel bias σ = 0.5 m/s²
    P.diagonal().segment<3>(IDX_BA).setConstant(0.25);
    return P;
}

void Ekf15::initialize(const NavStateInternal& nominal, const Covariance15& P0) {
    nominal_ = nominal;
    nominal_.quat_body_to_ned = quat_normalize(nominal.quat_body_to_ned);
    P_ = P0;
    diag_ = EkfDiagnostics{};
}

void Ekf15::reset() {
    nominal_ = NavStateInternal{};
    P_ = default_initial_covariance();
    diag_ = EkfDiagnostics{};
}

// ---------------------------------------------------------------------------
// Predict step (continuous → discrete-time)
// ---------------------------------------------------------------------------
void Ekf15::predict(const ImuSample& imu) {
    const Scalar dt = imu.dt;
    if (dt <= 0.0) return;

    // ---- Bias-correct IMU ------------------------------------------------
    Vector3 omega = imu.gyro_rad_s - nominal_.gyro_bias;
    Vector3 acc_b = imu.accel_m_s2 - nominal_.accel_bias;

    // Optional earth-rate compensation in body frame:
    //   ω_corrected -= R^T · ω_earth_NED(latitude)
    if (cfg_.compensate_earth_rate) {
        const Scalar phi = cfg_.latitude_for_earth_rate;
        Vector3 omega_e_ned(math::wgs84::OMEGA_E * std::cos(phi),
                            0.0,
                            -math::wgs84::OMEGA_E * std::sin(phi));
        Matrix3 R = quat_to_R(nominal_.quat_body_to_ned);
        omega -= R.transpose() * omega_e_ned;
    }

    // ---- Nominal state propagation ---------------------------------------
    Matrix3 R = quat_to_R(nominal_.quat_body_to_ned);
    Vector3 acc_ned = R * acc_b + cfg_.gravity_ned;

    // Position (trapezoidal: p += v·dt + 0.5·a·dt²)
    Vector3 p_new = nominal_.pos_ned + nominal_.vel_ned * dt + 0.5 * acc_ned * dt * dt;
    Vector3 v_new = nominal_.vel_ned + acc_ned * dt;

    // Attitude:  q_new = q ⊗ exp(0.5·ω·dt)
    Vector4 dq = quat_exp(omega * dt);
    Vector4 q_new = quat_normalize(quat_mult(nominal_.quat_body_to_ned, dq));

    nominal_.pos_ned = p_new;
    nominal_.vel_ned = v_new;
    nominal_.quat_body_to_ned = q_new;
    nominal_.t += dt;

    // ---- Error-state F (15×15) -------------------------------------------
    // Linearized continuous: dx/dt = F_c · dx + G · w
    //   F_c blocks (using R = current rotation, ω = bias-corrected gyro):
    //     δp_dot = δv
    //     δv_dot = -R · [acc_b]_x · δθ - R · δba
    //     δθ_dot = -[ω]_x · δθ - δbg
    //     δb_g_dot = 0   (random walk)
    //     δb_a_dot = 0   (random walk)
    //
    // J-R7.36.6 (Zarchan Ch.1 Gap #3 closure): we previously discretized
    // as F = I + F_c · dt (first-order Euler, O(dt)). That is acceptable
    // at IMU rates ≥ 1 kHz with small `||F_c · dt||`, but degrades the
    // covariance fidelity under aggressive manoeuvres (large `[acc_b]_×`
    // and `[ω]_×`) or at lower IMU rates. We now build the continuous F_c
    // explicitly and discretize via the truncated Taylor series Φ ≈
    // I + F_c·dt + (F_c·dt)²/2 + (F_c·dt)³/6 (order 3 → O(dt^4) error,
    // matching the RK4 trajectory integrator).  See
    // `jihad/nav/discretize_transition.hpp` for the helper and
    // `core_cpp/tests/test_discretize_transition.cpp` for the parity and
    // Richardson-convergence proofs.
    Eigen::Matrix<Scalar, kEkf15Dim, kEkf15Dim> F_c =
        Eigen::Matrix<Scalar, kEkf15Dim, kEkf15Dim>::Zero();

    // δp_dot = δv  →  F_c block (POS, VEL) = I_3
    F_c.block<3, 3>(IDX_POS, IDX_VEL) = Matrix3::Identity();

    // δv_dot = -R · [acc_b]_x · δθ
    F_c.block<3, 3>(IDX_VEL, IDX_ATT) = -R * skew(acc_b);
    // δv_dot = -R · δba
    F_c.block<3, 3>(IDX_VEL, IDX_BA)  = -R;

    // δθ_dot = -[ω]_x · δθ
    F_c.block<3, 3>(IDX_ATT, IDX_ATT) = -skew(omega);
    // δθ_dot = -δbg
    F_c.block<3, 3>(IDX_ATT, IDX_BG)  = -Matrix3::Identity();

    // Bias states (BG, BA) are random walks — F_c rows already zero.
    // Discretize via 3rd-order truncated Taylor series (O(dt^4)).
    const Eigen::Matrix<Scalar, kEkf15Dim, kEkf15Dim> F =
        discretize_transition_taylor<kEkf15Dim, 3>(F_c, dt);

    // ---- Process noise Q (15×15) ----------------------------------------
    // J-R7.64: exact CWNA van Loan discretization via the shared builder
    // (Rule #23 — identical Q across EKF15/EKF22/UKF15/CKF15). The white
    // acceleration drives the full pos-vel block:
    //   Q[pos,pos]=φ_a·dt³/3, Q[pos,vel]=Q[vel,pos]=φ_a·dt²/2, Q[vel,vel]=φ_a·dt
    // (was diagonal-only φ_a·dt on velocity — dropped the pos + cross terms);
    // attitude φ_g·dt; gyro/accel bias random walks. See process_noise_q.hpp.
    const auto& pn = cfg_.process_noise;
    Eigen::Matrix<Scalar, kEkf15Dim, kEkf15Dim> Q =
        Eigen::Matrix<Scalar, kEkf15Dim, kEkf15Dim>::Zero();
    add_error_state_process_noise(Q, pn, dt);

    P_ = F * P_ * F.transpose() + Q;
    // Rule #12: explicit symmetrisation after predict — without this,
    // floating drift accumulates over hundreds of GPS-less ticks and S
    // approaches singularity in the next update.
    P_ = static_cast<Scalar>(0.5) * (P_ + P_.transpose().eval());
}

// ---------------------------------------------------------------------------
// Update helpers (Rule #12 — adversarial-input hardened)
// ---------------------------------------------------------------------------
namespace {

// Generic Kalman update with Rule #12 hardening:
//
//   1. y validation: reject early if y is non-finite (NaN/Inf in measurement
//      innovation poisons everything downstream).
//   2. S = H P H' + R, then LDLT decomposition (NOT inverse). Reject when
//      info() != Success or the decomposition is not positive definite.
//      This catches a singular / NaN S BEFORE the chi² gate.
//   3. chi² via ldlt.solve(y) — also rejects if !isfinite(chi²).
//   4. K = P H' S^-1 via ldlt.solve(H P), transposed.
//   5. P update via Joseph form: (I - K H) P (I - K H)' + K R K'. This
//      preserves PSD across thousands of updates, unlike the naive
//      `(I - K H) P` form which can lose PSD due to round-off.
//   6. Final symmetrisation `0.5*(P+P')` to fold any residual asymmetry.
template <int M_DIM>
MeasurementUpdateOutcome apply_update(Covariance15& P,
                  StateVec15& dx,
                  const Eigen::Matrix<Scalar, M_DIM, kEkf15Dim>& H,
                  const Eigen::Matrix<Scalar, M_DIM, M_DIM>& R,
                  const Eigen::Matrix<Scalar, M_DIM, 1>& y,
                  EkfDiagnostics& diag,
                  const Ekf15Config& cfg) {
    // Rule #12.1: reject non-finite innovation early (before any compute).
    if (!y.allFinite()) {
        ++diag.rejections_total;
        return MeasurementUpdateOutcome::Rejected;
    }

    Eigen::Matrix<Scalar, M_DIM, M_DIM> S = H * P * H.transpose() + R;

    // Rule #12.2: solve-before-gate. LDLT replaces the unsafe `S.inverse()`.
    Eigen::LDLT<Eigen::Matrix<Scalar, M_DIM, M_DIM>> ldlt(S);
    if (ldlt.info() != Eigen::Success || !ldlt.isPositive()) {
        ++diag.rejections_total;
        return MeasurementUpdateOutcome::Rejected;
    }

    const Eigen::Matrix<Scalar, M_DIM, 1> Sinv_y = ldlt.solve(y);
    const Scalar chi2 = y.dot(Sinv_y);
    diag.last_innovation_chi2 = chi2;
    diag.last_innovation_norm = y.norm();

    // Rule #12.3: NaN-safe gate. `!isfinite(chi2)` first because
    // `NaN > threshold == false` would otherwise let the update through.
    if (!std::isfinite(chi2) ||
        (cfg.gate_innovations && chi2 > cfg.innovation_gate_chi2)) {
        ++diag.rejections_total;
        return MeasurementUpdateOutcome::Rejected;
    }

    // K = P H' S^-1. Since S is symmetric and P is symmetric:
    //   K' = S^-T H P' = S^-1 H P = ldlt.solve(H * P)
    // so K = (ldlt.solve(H * P)).transpose().
    const Eigen::Matrix<Scalar, M_DIM, kEkf15Dim> HP = H * P;
    const Eigen::Matrix<Scalar, kEkf15Dim, M_DIM> K = ldlt.solve(HP).transpose();
    dx += K * y;

    // Rule #12.5: Joseph-form covariance update — preserves PSD where the
    // naive `(I-KH)P` form does not.
    // J-R7.COVARIANCE-HEALTH-HARDENING — save P before the update so we
    // can restore it if the Joseph form produces NaN/Inf (singular
    // measurement, rank deficiency, innovation-gate explosion).
    const Covariance15 P_prior = P;
    const Covariance15 IKH = Covariance15::Identity() - K * H;
    P = IKH * P * IKH.transpose() + K * R * K.transpose();
    P = static_cast<Scalar>(0.5) * (P + P.transpose().eval());
    // J-R7.COVARIANCE-HEALTH-HARDENING — post-update finite guard.
    // If P went non-finite, restore the last known-good covariance so
    // the filter continues with honest uncertainty instead of poisoning
    // guidance/control with a corrupt confidence envelope.
    if (!P.allFinite()) {
        P = P_prior;
        ++diag.rejections_total;
        return MeasurementUpdateOutcome::Rejected;
    }
    return MeasurementUpdateOutcome::Accepted;
}

}  // anonymous namespace

MeasurementUpdateOutcome Ekf15::update_gps(const GpsMeas& meas) {
    // Rule #12: input validation. Reject malformed measurements before they
    // can poison R or the innovation. This counts as a rejection in
    // diagnostics so callers can detect upstream sensor faults.
    if (!is_valid_sigma(meas.pos_sigma_m) ||
        (meas.has_velocity && !is_valid_sigma(meas.vel_sigma_m_s)) ||
        !is_valid_meas3(meas.pos_ned) ||
        (meas.has_velocity && !is_valid_meas3(meas.vel_ned))) {
        ++diag_.rejections_total;
        return MeasurementUpdateOutcome::Rejected;
    }

    StateVec15 dx = StateVec15::Zero();

    if (meas.has_velocity) {
        // 6-D measurement: pos + vel.
        Eigen::Matrix<Scalar, 6, kEkf15Dim> H =
            Eigen::Matrix<Scalar, 6, kEkf15Dim>::Zero();
        H.block<3, 3>(0, IDX_POS) = Matrix3::Identity();
        H.block<3, 3>(3, IDX_VEL) = Matrix3::Identity();

        // Rule #12: R-floor on every diagonal entry.
        Eigen::Matrix<Scalar, 6, 6> R = Eigen::Matrix<Scalar, 6, 6>::Zero();
        R.diagonal().segment<3>(0).setConstant(r_floor(meas.pos_sigma_m));
        R.diagonal().segment<3>(3).setConstant(r_floor(meas.vel_sigma_m_s));

        Eigen::Matrix<Scalar, 6, 1> y;
        y.segment<3>(0) = meas.pos_ned - nominal_.pos_ned;
        y.segment<3>(3) = meas.vel_ned - nominal_.vel_ned;

        if (apply_update<6>(P_, dx, H, R, y, diag_, cfg_) == MeasurementUpdateOutcome::Rejected)
            return MeasurementUpdateOutcome::Rejected;
    } else {
        // 3-D measurement: pos only.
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

MeasurementUpdateOutcome Ekf15::update_baro(const BaroMeas& meas) {
    // Rule #12: input validation.
    if (!is_valid_sigma(meas.sigma_m) || !std::isfinite(meas.altitude_m)) {
        ++diag_.rejections_total;
        return MeasurementUpdateOutcome::Rejected;
    }

    // altitude = -pos_D. Innovation y = z_meas - h(x) = alt_meas - (-pos_D)
    StateVec15 dx = StateVec15::Zero();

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
// Magnetometer attitude aiding (J-NAV-MAG-15)
// ---------------------------------------------------------------------------
// Error-state mag model with a FIXED earth field m_e (no field / bias
// states in the 15-dim vector — those are EKF22's extension):
//   m_pred_body(δθ) = (I - [δθ]_×)·R_nom^T·m_e  + O(δθ²)
//   ⇒ ∂m_body/∂δθ = R_nom^T·[m_e]_×      (Sola 2017 §5.4 / Markley MEKF)
// Innovation y = m_meas_body - R_nom^T·m_e.  Three observations couple
// ONLY the attitude block, giving the filter an absolute attitude
// reference that bounds the gyro-bias drift (boost GPS-outage) and the
// GPS-noise-driven attitude wander (both Qabthah1 departure drivers).
MeasurementUpdateOutcome Ekf15::update_mag(const MagMeas& meas, const Vector3& earth_field_ned_nt) {
    // Rule #12: input validation — reject malformed measurements + a
    // degenerate reference field (|m_e| ~ 0 makes attitude unobservable
    // and H ~ 0; treat as a faulty configuration, not a measurement).
    if (!is_valid_sigma(meas.sigma_nt) ||
        !is_valid_meas3(meas.field_body_nt) ||
        !earth_field_ned_nt.allFinite() ||
        earth_field_ned_nt.norm() < 1e-3) {
        ++diag_.rejections_total;
        return MeasurementUpdateOutcome::Rejected;
    }

    StateVec15 dx = StateVec15::Zero();

    const Matrix3 R_b2n = quat_to_R(nominal_.quat_body_to_ned);
    const Vector3 m_pred_body = R_b2n.transpose() * earth_field_ned_nt;

    // BODY-frame attitude error (inject_correction: q ⊗ exp(δθ) — right
    // multiplication ⇒ R_true = R_nom·(I + [δθ]×)):
    //   m_body(δθ) = R_true^T·m_e = (I − [δθ]×)·R_nom^T·m_e
    //              = m_pred_body + [m_pred_body]×·δθ
    //   ⇒ H_att = [m_pred_body]× = skew(R_nom^T·m_e).
    // NOT R^T·[m_e]× — that maps a NED-frame δθ ([R^T·m]× = R^T·[m]×·R),
    // which ACCEPTS the update but pushes attitude AWAY from truth.
    Eigen::Matrix<Scalar, 3, kEkf15Dim> H =
        Eigen::Matrix<Scalar, 3, kEkf15Dim>::Zero();
    H.block<3, 3>(0, IDX_ATT) = skew(m_pred_body);

    Eigen::Matrix<Scalar, 3, 3> R_meas = Eigen::Matrix<Scalar, 3, 3>::Zero();
    R_meas.diagonal().setConstant(r_floor(meas.sigma_nt));

    const Vector3 y = meas.field_body_nt - m_pred_body;

    if (apply_update<3>(P_, dx, H, R_meas, y, diag_, cfg_) == MeasurementUpdateOutcome::Rejected)
        return MeasurementUpdateOutcome::Rejected;
    inject_correction(dx);
    diag_.mag_used = true;
    return MeasurementUpdateOutcome::Accepted;
}

// ---------------------------------------------------------------------------
// Gravity / accelerometer-leveling attitude aiding (J-NAV-GRAV-15)
// ---------------------------------------------------------------------------
// Steady-flight tilt reference (Titterton & Weston; Groves). The body-frame
// specific force f_body the IMU reports is, in low-acceleration flight, the
// reaction to gravity ⇒ f_body ≈ R^T·(−g_ned) + b_a. Treating the NED gravity
// as a KNOWN reference (like the mag earth field) makes the two horizontal
// attitude components (pitch/roll) observable from the measured specific
// force — the observability the GPS+baro+mag set lacks at low airspeed.
//   h(x)   = R(q)^T·(−g_ned) + b_a
//   H_δθ   = [R_nom^T·(−g_ned)]_×   (body-frame MEKF error, as in update_mag)
//   H_δb_a = I_3                    (the measured force carries the accel bias)
// Gated on a near-|g| specific-force magnitude so boost / hard-manoeuvre ticks
// (where f_body ≠ −g) are skipped — the leveling assumption holds only in
// steady flight. Heading (yaw) is UNobservable from gravity (rotation about
// the vertical leaves R^T·g unchanged); that is mag's job. accel_tol ≤ 0 or a
// non-finite input ⇒ no-op (bit-exact legacy, Rule #20).
void Ekf15::update_gravity_leveling(const Vector3& accel_meas_body,
                                    Scalar accel_sigma_m_s2,
                                    Scalar accel_tol_m_s2) {
    if (!std::isfinite(accel_tol_m_s2) || accel_tol_m_s2 <= 0.0) return;
    if (!is_valid_sigma(accel_sigma_m_s2) || !is_valid_meas3(accel_meas_body)) {
        ++diag_.rejections_total;
        return;
    }
    const Scalar g_mag = cfg_.gravity_ned.norm();
    if (!(g_mag > 1.0e-3)) return;  // degenerate gravity config

    // Manoeuvre gate: the specific-force magnitude must be ~1 g for the
    // leveling assumption (f_body ≈ reaction to gravity) to hold.
    const Scalar a_mag = accel_meas_body.norm();
    if (!std::isfinite(a_mag) || std::fabs(a_mag - g_mag) > accel_tol_m_s2) {
        return;  // accelerating / boosting ⇒ not a gravity reference (no reject)
    }

    StateVec15 dx = StateVec15::Zero();

    // Reaction to gravity in body = R^T·(−g_ned). Body-frame error ⇒
    // H_δθ = [R_nom^T·(−g_ned)]_× (same derivation as update_mag).
    const Matrix3 R_b2n = quat_to_R(nominal_.quat_body_to_ned);
    const Vector3 minus_g_ned = -cfg_.gravity_ned;
    const Vector3 f_pred_body = R_b2n.transpose() * minus_g_ned + nominal_.accel_bias;

    // A near-|g| magnitude is necessary but NOT sufficient for leveling in
    // flight.  A coordinated turn or an aerodynamic pull can have |f| ~= g
    // while its direction is not the reaction to gravity.  Treating that
    // force as gravity corrupts attitude; counting its inevitable chi-square
    // rejection can then trip the navigation lockout.  The same physical
    // tolerance therefore bounds the VECTOR consistency too.  Outside this
    // local validity region the pseudo-measurement is simply inapplicable --
    // it is not a failed sensor sample and must not increment rejection FDIR.
    // This deliberately makes gravity-leveling a small-error aid, not a
    // global attitude re-acquisition oracle during manoeuvre.
    const Vector3 y = accel_meas_body - f_pred_body;
    if (!y.allFinite() || y.norm() > accel_tol_m_s2) {
        return;
    }

    Eigen::Matrix<Scalar, 3, kEkf15Dim> H =
        Eigen::Matrix<Scalar, 3, kEkf15Dim>::Zero();
    H.block<3, 3>(0, IDX_ATT) = skew(R_b2n.transpose() * minus_g_ned);
    H.block<3, 3>(0, IDX_BA)  = Matrix3::Identity();

    Eigen::Matrix<Scalar, 3, 3> R_meas = Eigen::Matrix<Scalar, 3, 3>::Zero();
    R_meas.diagonal().setConstant(r_floor(accel_sigma_m_s2));

    apply_update<3>(P_, dx, H, R_meas, y, diag_, cfg_);
    inject_correction(dx);
}

// ---------------------------------------------------------------------------
// Non-holonomic / velocity-vector attitude aiding (J-R7.NAV-NHC)
// ---------------------------------------------------------------------------
// Pseudo-measurement: the lateral (body-Y, body-Z) components of the velocity
// expressed in the body frame are ~0 for a fin-stabilized missile flying near
// its velocity vector. With v_body = R^T·v_ned, the measurement model is
//   h(x) = [e_y^T·R^T·v_ned, e_z^T·R^T·v_ned],  z = [0,0].
// Jacobians (MEKF body-frame error q = q_nom ⊗ δq ⇒ R = R_nom·R(δθ)):
//   ∂v_body/∂δv = R^T                        (rows y,z)
//   ∂v_body/∂δθ = [v_body]_×                  (since v_body = R^T v ⇒
//                  δv_body = [v_body]_× δθ to first order)
// so H selects R^T rows {1,2} into the δv block and [v_body]_× rows {1,2}
// into the δθ block. Innovation y = z − h = −[v_body_y, v_body_z].
void Ekf15::update_velocity_attitude(Scalar aoa_tol_rad,
                                     Scalar min_speed_m_s) {
    // Disabled / invalid tolerance ⇒ no-op (bit-exact legacy path).
    if (!std::isfinite(aoa_tol_rad) || aoa_tol_rad <= 0.0) return;
    const Vector3 v_ned = nominal_.vel_ned;
    const Scalar speed = v_ned.norm();
    // Need a usable airspeed direction; below the floor the constraint is
    // ill-defined (and the missile is not yet in steady aerodynamic flight).
    if (!std::isfinite(speed) || !(speed >= min_speed_m_s)) return;

    // 1σ lateral-velocity tolerance scales with airspeed: a vehicle at AoA α
    // has a lateral body velocity of magnitude ≈ speed·sin(α). Using the trim
    // tolerance as σ lets the filter admit the real AoA while still pulling a
    // grossly-wrong attitude (tens of degrees) back toward the velocity vector.
    const Scalar lateral_sigma = speed * std::sin(aoa_tol_rad);

    const Matrix3 R = quat_to_R(nominal_.quat_body_to_ned);
    const Matrix3 Rt = R.transpose();
    const Vector3 v_body = Rt * v_ned;
    const Matrix3 vbx = skew(v_body);

    Eigen::Matrix<Scalar, 2, kEkf15Dim> H =
        Eigen::Matrix<Scalar, 2, kEkf15Dim>::Zero();
    // body-Y row (index 0 of the measurement), body-Z row (index 1).
    H.block<1, 3>(0, IDX_VEL) = Rt.row(1);
    H.block<1, 3>(1, IDX_VEL) = Rt.row(2);
    H.block<1, 3>(0, IDX_ATT) = vbx.row(1);
    H.block<1, 3>(1, IDX_ATT) = vbx.row(2);

    Eigen::Matrix<Scalar, 2, 2> Rm = Eigen::Matrix<Scalar, 2, 2>::Zero();
    Rm.diagonal().setConstant(r_floor(lateral_sigma));

    Eigen::Matrix<Scalar, 2, 1> y;
    y(0) = -v_body(1);
    y(1) = -v_body(2);

    StateVec15 dx = StateVec15::Zero();
    apply_update<2>(P_, dx, H, Rm, y, diag_, cfg_);
    inject_correction(dx);
}

// ---------------------------------------------------------------------------
// Apply error-state correction to nominal.
// ---------------------------------------------------------------------------
void Ekf15::inject_correction(const StateVec15& dx) {
    nominal_.pos_ned   += dx.segment<3>(IDX_POS);
    nominal_.vel_ned   += dx.segment<3>(IDX_VEL);
    Vector3 dtheta      = dx.segment<3>(IDX_ATT);
    Vector4 dq          = quat_exp(dtheta);
    nominal_.quat_body_to_ned = quat_normalize(quat_mult(nominal_.quat_body_to_ned, dq));
    nominal_.gyro_bias  += dx.segment<3>(IDX_BG);
    nominal_.accel_bias += dx.segment<3>(IDX_BA);
}

}  // namespace jihad::nav
