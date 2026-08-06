// SPDX-License-Identifier: Apache-2.0
// @req SR-TIM-003 @req SR-PER-005 @req SR-FDI-002
// CATEGORY: flight_optional

// jihad/nav/ekf15.hpp — 15-state Error-State Kalman Filter for INS/GPS.
//
// Architecture: standard error-state (indirect) EKF per Sola (2017).
//
// State (error vector, 15-dim):
//   δp(3), δv(3), δθ(3), δb_g(3), δb_a(3)
//
// Predict (per IMU sample, e.g. 1 kHz):
//   * Strapdown integration of nominal state using bias-corrected IMU.
//   * Linearize error dynamics; propagate covariance with discretized F, Q.
//
// Update (per measurement):
//   * GPS pos+vel (3+3 obs)  : H selects δp, δv.
//   * Baro altitude (1 obs)   : H selects δp_z (altitude = -p_D).
//
// Outputs:
//   * Nominal state (pos, vel, quat, biases).
//   * Covariance P (15×15).
//   * Diagnostics (innovations, chi², GPS-active flag).
//
// Real-time properties:
//   * All matrix operations on fixed-size Eigen types (no allocation).
//   * Bounded loops only.
//   * Quaternion normalization after each step.
//
// Initialization:
//   * Caller provides initial nominal state (pos, vel, quat) typically from
//     alignment + GPS first fix.
//   * Initial covariance from caller (defaults provided as static helper).

#pragma once

#include "jihad/common/types.hpp"
#include "jihad/nav/ekf_state.hpp"

namespace jihad::nav {

// 15×15 covariance matrix.
using Covariance15 = Eigen::Matrix<Scalar, kEkf15Dim, kEkf15Dim>;
using StateVec15   = Eigen::Matrix<Scalar, kEkf15Dim, 1>;

// Configuration.
struct Ekf15Config {
    ProcessNoise process_noise;

    // Gravity model: constant downward by default, caller can override
    // each step via set_gravity_ned().
    Vector3 gravity_ned = Vector3(0.0, 0.0, 9.80665);

    // Earth-rate compensation (rad/s). Zero by default; for tactical
    // applications this is typically negligible (~7e-5 rad/s).
    bool   compensate_earth_rate = false;
    Scalar latitude_for_earth_rate = 0.0;   // rad

    // Innovation-gating chi² threshold (95% for a typical 3-DOF observation).
    Scalar innovation_gate_chi2 = 25.0;
    bool   gate_innovations = true;
};

// ---------------------------------------------------------------------------
// EKF15 — main class.
// ---------------------------------------------------------------------------
class Ekf15 {
public:
    EIGEN_MAKE_ALIGNED_OPERATOR_NEW
    explicit Ekf15(Ekf15Config cfg = {});

    // Initialize nominal state and covariance.
    void initialize(const NavStateInternal& nominal,
                    const Covariance15& P0);

    // Build a default initial covariance (diagonal, conservative).
    //   pos σ=10m, vel σ=1m/s, att σ=5°, bias_g σ=0.05 rad/s, bias_a σ=0.5 m/s²
    static Covariance15 default_initial_covariance();

    // ---- Predict (call once per IMU sample) -----------------------------
    void predict(const ImuSample& imu);

    // ---- Updates --------------------------------------------------------
    // GPS update: position-only or position + velocity.
    MeasurementUpdateOutcome update_gps(const GpsMeas& meas);

    // Baro update: altitude only (= -p_D).
    MeasurementUpdateOutcome update_baro(const BaroMeas& meas);

    // ---- Magnetometer attitude aiding (J-NAV-MAG-15) --------------------
    // Body-frame magnetometer update against a KNOWN earth field vector
    // (NED, nT). Unlike EKF22 (which estimates earth-field + mag-bias
    // states), the 15-state filter treats the field as a fixed reference,
    // so the full innovation is attributed to the ATTITUDE error δθ:
    //   h(x) = R(q)^T · m_earth_ned,  H = R^T·[m_earth]_× on δθ.
    // This is the only ABSOLUTE attitude observation the GPS+baro EKF15
    // has — without it the attitude error is driven by gyro-bias
    // integration during GPS-denied boost and by GPS-noise coupling
    // through P, and the autopilot acting on that estimate departs
    // (the Qabthah1 library-sensor tumble). Hard-iron/mounting bias is
    // absorbed by the measurement sigma (Rule #34 documented assumption).
    // Uses the same Rule #12-hardened update path + chi² gate.
    MeasurementUpdateOutcome update_mag(const MagMeas& meas, const Vector3& earth_field_ned_nt);

    // ---- Non-holonomic / velocity-vector attitude aiding ----------------
    // J-R7.NAV-NHC — for a fin-stabilized missile in aerodynamic flight at
    // small angle-of-attack/sideslip, the body x-axis (forward) is nearly
    // aligned with the air-relative velocity. We therefore apply a PSEUDO-
    // measurement that the two LATERAL body-frame velocity components are
    // ~0: z = [v_body_y, v_body_z] = 0 + noise, with v_body = R(q)^T·v_ned.
    // This couples attitude (δθ) to the GPS-anchored velocity state and is
    // the ONLY strong attitude observation EKF15 has during the long coast
    // (GPS observes position/velocity but barely observes attitude — the
    // Qabthah1 attitude-runaway root cause). The 1σ lateral-velocity tolerance
    // is computed INTERNALLY as σ = speed·sin(aoa_tol_rad) so it scales with
    // airspeed; it must be wide enough to admit the real trim AoA so the
    // constraint bounds gross attitude error WITHOUT fighting the lift-trim AoA.
    // Skipped when speed < `min_speed_m_s` (no usable airspeed direction) or
    // aoa_tol_rad <= 0. Uses the same Rule #12-hardened update path + chi² gate.
    void update_velocity_attitude(Scalar aoa_tol_rad,
                                  Scalar min_speed_m_s);

    // ---- Gravity / accelerometer-leveling attitude aiding (J-NAV-GRAV-15) -
    // The CANONICAL low-dynamics pitch/roll reference (Titterton & Weston,
    // "Strapdown Inertial Navigation Technology"; Groves, "Principles of
    // GNSS/INS"): in steady, low-acceleration flight the body-frame specific
    // force measured by the IMU is dominated by reaction to gravity, so it is
    // a TILT reference that observes the two horizontal-attitude (pitch/roll)
    // components — the exact observability the GPS+baro+mag EKF15 lacks at LOW
    // AIRSPEED (where the velocity-vector NHC weakens and a low-inclination
    // mag barely constrains pitch). Model (specific force, gravity excluded by
    // the EOM so the reaction is +g_ned in body):
    //   z = a_meas_body − accel_bias,  h(x) = R(q)^T·(−g_ned),
    //   H_δθ = [R^T·(−g_ned)]_×  (body-frame error, same MEKF form as mag),
    //   H_δb_a = I  (h(x) includes the estimated accel bias).
    // GATED twice: both the near-1g magnitude and the vector residual against
    // R(q)^T·(-g_ned)+b_a must be <= accel_tol_m_s2.  The vector gate rejects
    // the coordinated-turn ambiguity where |f| ~= g but f is aerodynamic
    // manoeuvre force, not a gravity reference.  An inapplicable pseudo-
    // measurement is skipped without incrementing sensor-rejection FDIR.
    // accel_tol_m_s2 <= 0 ⇒ disabled (bit-exact legacy, Rule #20).
    void update_gravity_leveling(const Vector3& accel_meas_body,
                                 Scalar accel_sigma_m_s2,
                                 Scalar accel_tol_m_s2);

    // ---- Accessors ------------------------------------------------------
    const NavStateInternal& state() const noexcept { return nominal_; }
    const Covariance15& covariance() const noexcept { return P_; }
    Covariance15& mutable_covariance() noexcept { return P_; }
    Scalar time() const noexcept { return nominal_.t; }
    const EkfDiagnostics& diagnostics() const noexcept { return diag_; }
    const Ekf15Config& config() const noexcept { return cfg_; }

    // Reset nominal + covariance + diagnostics (kept config).
    void reset();

protected:
    NavStateInternal nominal_{};
    Covariance15     P_{Covariance15::Zero()};
    Ekf15Config      cfg_{};
    EkfDiagnostics   diag_{};

    // Helper: apply error-state correction to nominal.
    // δθ injected via quaternion update q ⊗ exp(0.5·δθ).
    void inject_correction(const StateVec15& dx);
};

}  // namespace jihad::nav
