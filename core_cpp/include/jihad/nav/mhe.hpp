// SPDX-License-Identifier: Apache-2.0
// @req SR-NAV-004 @req SR-PER-005
// CATEGORY: flight_optional

// jihad/nav/mhe.hpp — Moving Horizon Estimator (lightweight, embedded-grade).
//
// Port of legacy `gnc::MHE` (see H/oc_p/.../gnc/navigation/mhe.hpp).
//
// Design:
//   * Keeps the last N state priors + IMU/GPS inputs in a ring-buffer horizon.
//   * Solves a constrained least-squares problem over the horizon via
//     projected-gradient descent (no external QP solver, deterministic WCET).
//   * Output: smoothed nominal state at the latest time step.
//
// Objective (per iteration, per node k):
//   J_k =  w_prior   * || x_k - x_k_prior  ||²
//        + w_process * || x_k - f(x_{k-1}) ||²
//        + w_meas    * || z_k^gps - H x_k  ||²
//  subject to physical bounds on pos/vel/omega/accel (feasible projection).
//
// Integration with JIHAD:
//   * Priors come from an `Ekf15` instance (pointer, not owned).
//   * Measurements packaged as `ImuSample` + `GpsMeas` (same types as EKF15).
//   * Output state is `NavStateInternal` (same struct as EKF15 output).
//
// Real-time properties:
//   * Bounded horizon length (deque capacity = N; default 10).
//   * Bounded inner iterations (`max_iterations_`, default 20).
//   * No heap allocation beyond the initial deque resize.
//
// ⚠️ Scope note: this is a SIMPLIFIED MHE (pos/vel smoother with attitude
// passthrough from prior). A full 17-state nonlinear MHE is out of scope for
// Phase 12 (would require SQP/IPOPT, incompatible with embedded WCET).

#pragma once

#include <deque>
#include "jihad/common/types.hpp"
#include "jihad/nav/ekf_state.hpp"

namespace jihad::nav {

// Forward declaration — avoids circular include; .cpp includes ekf15.hpp.
class Ekf15;

// ---------------------------------------------------------------------------
// Physical bounds for the feasibility projection step.
// ---------------------------------------------------------------------------
struct MhePhysicalBounds {
    Vector3 max_position_dev = Vector3(50.0, 50.0, 50.0);    // m (around prior)
    Vector3 max_velocity     = Vector3(600.0, 600.0, 600.0); // m/s absolute
    Vector3 max_angular_rate = Vector3(10.0, 10.0, 10.0);    // rad/s
    Vector3 max_accel        = Vector3(200.0, 200.0, 200.0); // m/s²
};

// ---------------------------------------------------------------------------
// MHE configuration.
// ---------------------------------------------------------------------------
struct MheConfig {
    int    horizon_length  = 10;
    Scalar w_prior         = 5.0;
    Scalar w_process       = 1.0;
    Scalar w_measurement   = 10.0;
    int    max_iterations  = 20;
    Scalar gradient_tol    = 1e-6;
    Scalar gradient_step   = 0.01;
    Vector3 gravity_ned    = Vector3(0.0, 0.0, 9.80665);  // NED, z-down.
    MhePhysicalBounds bounds{};
};

// ---------------------------------------------------------------------------
// A single node in the horizon.
// ---------------------------------------------------------------------------
struct MheHorizonNode {
    EIGEN_MAKE_ALIGNED_OPERATOR_NEW
    Vector3 position      = Vector3::Zero();  // NED (m)
    Vector3 velocity      = Vector3::Zero();  // NED (m/s)
    Vector4 attitude      = Vector4(1, 0, 0, 0);  // body→NED, scalar-first
    Vector3 accel_body    = Vector3::Zero();  // specific force (m/s²)
    Vector3 gyro_body     = Vector3::Zero();  // angular rate (rad/s)
    Scalar  dt            = 0.0;              // step to next node (s)
    bool    has_gps       = false;
    Vector3 gps_position  = Vector3::Zero();  // NED (m)
    Vector3 gps_velocity  = Vector3::Zero();  // NED (m/s)
};

// ---------------------------------------------------------------------------
// MHE diagnostics.
// ---------------------------------------------------------------------------
struct MheDiagnostics {
    int    last_iterations   = 0;
    Scalar last_max_gradient = 0.0;
    int    horizon_size      = 0;
    bool   converged         = false;
    // Rule #12 / Rule #13: count of adversarial inputs rejected at the gate
    // (non-finite IMU/GPS/prior at add_measurement, or a non-finite solve
    // output that fell back to the prior snapshot). A non-zero value means an
    // upstream sensor / filter fault was caught instead of silently poisoning
    // the horizon. Cumulative across calls; reset by initialize().
    int    rejections_total  = 0;
};

// ---------------------------------------------------------------------------
// Mhe — main class.
// ---------------------------------------------------------------------------
class Mhe {
public:
    EIGEN_MAKE_ALIGNED_OPERATOR_NEW

    explicit Mhe(MheConfig cfg = {});

    // ---- Configuration --------------------------------------------------
    void initialize();                                  // clears horizon
    void set_horizon_length(int n);                     // clears horizon
    void set_physical_bounds(const MhePhysicalBounds& b);
    void set_prior_source(const Ekf15* eskf);           // not owned; may be null

    // ---- Data insertion -------------------------------------------------
    // Adds a new node at the current time step.
    //  * `imu` provides gyro + specific-force for this step.
    //  * `dt` is the time elapsed since the previous addMeasurement.
    //  * If a prior source is set, (pos, vel, quat) are copied from it;
    //    otherwise zeros / identity.
    //  * `gps` is optional — pass `nullptr` when GPS is not available.
    void add_measurement(const ImuSample& imu,
                         Scalar dt,
                         const GpsMeas* gps = nullptr);

    // ---- Estimation -----------------------------------------------------
    // Runs the projected-gradient optimization and fills `out` with the
    // smoothed state at the latest horizon node.  If the horizon has < 2
    // nodes, returns the prior (or the latest node) without smoothing.
    void estimate(NavStateInternal& out);

    // ---- Accessors ------------------------------------------------------
    const MheConfig&        config()      const noexcept { return cfg_; }
    const MheDiagnostics&   diagnostics() const noexcept { return diag_; }
    int                     horizon_size() const noexcept
        { return static_cast<int>(horizon_.size()); }

private:
    MheConfig       cfg_;
    const Ekf15*    prior_{nullptr};
    std::deque<MheHorizonNode> horizon_;
    MheDiagnostics  diag_{};

    // Projected-gradient solver over the horizon.
    void solve_qp_(NavStateInternal& out);

    // Project a node onto the feasible bounds set.
    void project_feasible_(MheHorizonNode& node, const Vector3& prior_pos) const;

    // Process-model residuals for consecutive nodes.
    Vector3 residual_pos_(const MheHorizonNode& prev,
                          const MheHorizonNode& curr) const;
    Vector3 residual_vel_(const MheHorizonNode& prev,
                          const MheHorizonNode& curr) const;

    // Pull prior pos/vel/quat from the Ekf15 into a node (or zeros/identity).
    void fill_prior_(MheHorizonNode& node) const;
};

}  // namespace jihad::nav
