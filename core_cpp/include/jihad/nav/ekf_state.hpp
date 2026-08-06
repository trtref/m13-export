// SPDX-License-Identifier: Apache-2.0
// @req SR-TIM-003 @req SR-PER-005
// CATEGORY: flight_essential

// jihad/nav/ekf_state.hpp — Common types for EKF15 and EKF22.

#pragma once

#include "jihad/common/types.hpp"

namespace jihad::nav {

// ---------------------------------------------------------------------------
// State vector layout (error-state EKF)
// ---------------------------------------------------------------------------
// EKF15 state (in covariance matrix order):
//   [0..2 ]  δpos_NED       — position error      (m)
//   [3..5 ]  δvel_NED       — velocity error      (m/s)
//   [6..8 ]  δθ             — small-angle attitude error (rad), body→NED
//                             (axis-angle representation, applied via exp map)
//   [9..11]  δb_g           — gyro bias error     (rad/s)
//   [12..14] δb_a           — accel bias error    (m/s²)
//
// EKF22 extends EKF15 with:
//   [15..17] δm_earth_NED   — earth magnetic field perturbation (nT)
//   [18..20] δb_mag_body    — magnetometer body-frame bias (nT)
//   [21]     δb_baro        — barometer bias (Pa)
//
// Nominal state is stored separately (quaternion + concrete vectors), see
// NavStateInternal below.

constexpr int kEkf15Dim = 15;
constexpr int kEkf22Dim = 22;

// State indices (used in both EKF15 and EKF22).
constexpr int IDX_POS = 0;
constexpr int IDX_VEL = 3;
constexpr int IDX_ATT = 6;
constexpr int IDX_BG  = 9;
constexpr int IDX_BA  = 12;

// EKF22-only indices.
constexpr int IDX_MAG_EARTH = 15;
constexpr int IDX_BMAG      = 18;
constexpr int IDX_BBARO     = 21;

// Nominal state: full attitude (quaternion) + concrete bias vectors.
struct NavStateInternal {
    EIGEN_MAKE_ALIGNED_OPERATOR_NEW
    Vector3 pos_ned    = Vector3::Zero();   // m
    Vector3 vel_ned    = Vector3::Zero();   // m/s
    Vector4 quat_body_to_ned = Vector4(1, 0, 0, 0);  // scalar-first
    Vector3 gyro_bias  = Vector3::Zero();   // rad/s
    Vector3 accel_bias = Vector3::Zero();   // m/s²
    // EKF22 only — initialized to defaults that are no-ops if EKF15 is used.
    Vector3 mag_earth_nt = Vector3::Zero();
    Vector3 mag_bias     = Vector3::Zero();
    Scalar  baro_bias_pa = 0.0;
    Scalar  t = 0.0;                        // last timestamp
};

// IMU sample (one tick).
struct ImuSample {
    Scalar dt = 0.0;                  // s
    Vector3 gyro_rad_s = Vector3::Zero();   // body
    Vector3 accel_m_s2 = Vector3::Zero();   // body, specific force
};

// GPS measurement.
struct GpsMeas {
    Vector3 pos_ned = Vector3::Zero();
    Vector3 vel_ned = Vector3::Zero();
    Scalar  pos_sigma_m = 1.0;
    Scalar  vel_sigma_m_s = 0.1;
    bool    has_velocity = true;
};

// Barometer measurement.
struct BaroMeas {
    Scalar altitude_m = 0.0;          // pressure-derived
    Scalar sigma_m = 1.0;
};

// Magnetometer measurement (body frame, nT).
struct MagMeas {
    Vector3 field_body_nt = Vector3::Zero();
    Scalar  sigma_nt = 100.0;
};

// EKF process-noise coefficients (continuous-time white-noise amplitudes).
//
// UNIT CONVENTION (Rule #25): every coefficient `c` is applied as a discrete
// variance increment `Q += c²·Δt` (see process_noise_q.hpp). So the unit of `c`
// is ALWAYS [state]/√s, where [state] is the unit of the quantity whose
// variance it produces — equivalently the amplitude spectral density of the
// white noise driving that state. (The accel/gyro densities are quoted in the
// datasheet `/√Hz` form, which is the SAME dimension: e.g. (m/s²)/√Hz ≡
// (m/s)/√s.) The accel density also fills the CWNA position–velocity
// cross-block, not just the velocity diagonal (J-R7.64).
struct ProcessNoise {
    Scalar accel_noise_density = 0.05;        // (m/s²)/√Hz ≡ (m/s)/√s → Q[pos,vel] block
    Scalar gyro_noise_density  = 0.005;       // (rad/s)/√Hz ≡ rad/√s  → Q[att]
    Scalar accel_bias_random_walk = 5e-4;     // (m/s²)/√s             → Q[accel_bias]
    Scalar gyro_bias_random_walk  = 1e-5;     // (rad/s)/√s            → Q[gyro_bias]
    // EKF22 extras:
    Scalar mag_earth_random_walk = 0.0;       // nT/√s (usually 0 for short flight) → Q[mag_earth]
    Scalar mag_bias_random_walk  = 1e-3;      // nT/√s                 → Q[mag_bias]
    Scalar baro_bias_random_walk = 0.01;      // Pa/√s                 → Q[baro_bias]
};

// Authoritative result of one typed measurement update.  Callers must use
// this result rather than inferring acceptance from aggregate rejection
// counters: a rejected update never owns a correction injection.
enum class MeasurementUpdateOutcome : std::uint8_t {
    Rejected = 0,
    Accepted = 1,
};

// Convergence / health diagnostics.
struct EkfDiagnostics {
    Scalar last_innovation_norm = 0.0;
    Scalar last_innovation_chi2 = 0.0;
    int    rejections_total = 0;
    bool   gps_used = false;
    bool   baro_used = false;
    bool   mag_used = false;
    // Covariance PSD-repair counters (Rule #12 / Rule #13). Incremented by the
    // UKF15 / CKF15 predict step when the covariance had to be repaired before
    // the sigma/cubature matrix square root. A non-zero value means the filter
    // hit a numerically degenerate covariance — observable instead of silently
    // collapsing the predicted covariance to Q (the pre-fix behaviour).
    //   cov_repairs_total — eigenvalue-floored to the nearest PSD matrix.
    //   cov_resets_total  — covariance was non-finite (NaN/Inf), reset to prior.
    int    cov_repairs_total = 0;
    int    cov_resets_total = 0;
};

}  // namespace jihad::nav
