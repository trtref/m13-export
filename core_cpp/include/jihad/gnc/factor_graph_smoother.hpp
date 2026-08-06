/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// @req SR-NAV-FG-001, SR-NAV-FG-002, SR-NAV-FG-003
// CATEGORY: flight_optional

// jihad/gnc/factor_graph_smoother.hpp — R3.5.3 Post-flight batch smoother.
//
// Implements a factor-graph-based fixed-lag smoother for post-flight
// trajectory reanalysis. The graph structure is:
//   - Prior factor on initial state
//   - IMU preintegration factors between keyframes
//   - GPS/Baro/Mag measurement factors at keyframes
//   - Smoothness (constant-velocity) factors
//
// Unlike the online EKF, this processes the full flight log backward+forward
// to produce optimal trajectory estimates for parity analysis.
//
// Reference: Dellaert & Kaess, "Factor Graphs for Robot Perception" (2017)
//            Forster et al., "On-Manifold Preintegration" (TRO 2017)

#pragma once

#include "jihad/common/types.hpp"
#include "jihad/gnc/types.hpp"

#include <Eigen/Core>
#include <Eigen/Sparse>
#include <memory>
#include <vector>

namespace jihad::gnc {

// ---------------------------------------------------------------------------
// Factor types
// ---------------------------------------------------------------------------
// CLOSED-ENUM (Rule #24): adding FactorType requires:
//   - factor_graph_smoother.cpp (a residual/Jacobian branch per factor)
//   - test_factor_graph_smoother.cpp regression fixtures
//   - DAL B reviewer pass (smoother accepts new measurement modality)
// Rationale: 6 factor types cover the existing sensor set (prior + IMU
// preintegration + GPS + baro + mag + constant-velocity dynamics).
// Adding a value = new sensor modality with bespoke residual/Jacobian
// implementation, not an enum extension.
enum class FactorType {
    Prior,
    ImuPreintegration,
    GpsMeasurement,
    BaroMeasurement,
    MagMeasurement,
    ConstantVelocity
};

struct Factor {
    FactorType type = FactorType::Prior;
    int from_idx = -1;       // keyframe index (-1 for prior)
    int to_idx = -1;         // keyframe index (-1 for unary)
    Eigen::VectorXd measurement;
    Eigen::MatrixXd information;  // inverse covariance
};

// ---------------------------------------------------------------------------
// Keyframe state (15-state: pos, vel, att_err, accel_bias, gyro_bias)
// ---------------------------------------------------------------------------
struct KeyframeState {
    Scalar timestamp = 0.0;
    Eigen::Matrix<Scalar, 15, 1> state = Eigen::Matrix<Scalar, 15, 1>::Zero();
    Eigen::Matrix<Scalar, 15, 15> marginal_cov =
        Eigen::Matrix<Scalar, 15, 15>::Identity();
};

// ---------------------------------------------------------------------------
// Smoother configuration
// ---------------------------------------------------------------------------
struct FactorGraphSmootherConfig {
    int max_iterations = 10;          // Gauss-Newton iterations
    Scalar convergence_tol = 1e-6;    // norm of state update
    Scalar lambda_init = 1e-3;        // LM damping initial
    Scalar lambda_factor = 10.0;      // LM damping scale
    bool use_levenberg_marquardt = true;
};

// ---------------------------------------------------------------------------
// FactorGraphSmoother
// ---------------------------------------------------------------------------
class FactorGraphSmoother {
   public:
    explicit FactorGraphSmoother(FactorGraphSmootherConfig cfg = {});

    // Add factors
    void add_prior(int keyframe_idx, const Eigen::VectorXd& state_prior,
                   const Eigen::MatrixXd& information);
    void add_imu_factor(int from_idx, int to_idx,
                        const Eigen::VectorXd& preintegrated,
                        const Eigen::MatrixXd& information);
    void add_gps_factor(int keyframe_idx, const Vector3& pos_meas,
                        const Matrix3& information);
    void add_baro_factor(int keyframe_idx, Scalar alt_meas,
                         Scalar information);
    void add_constant_velocity_factor(int from_idx, int to_idx,
                                       const Eigen::MatrixXd& information);

    // Set number of keyframes
    void set_num_keyframes(int n);

    // Solve: iterative Gauss-Newton / Levenberg-Marquardt
    bool optimize();

    // Results
    const std::vector<KeyframeState>& keyframes() const { return keyframes_; }
    int iterations_used() const noexcept { return iterations_used_; }
    Scalar final_cost() const noexcept { return final_cost_; }

    // Rule #12 / Rule #13: count of adversarial inputs rejected at the gate.
    // Increments when (a) a factor is dropped at add-time because its
    // measurement is non-finite or its information matrix is non-finite /
    // non-symmetric / not positive-semidefinite, or (b) a Gauss-Newton step is
    // skipped because the normal-equation solve produced a non-finite `dx`
    // (Eigen can report info()==Success yet return NaN on a rank-deficient
    // system). A non-zero value means a poisoned factor / degenerate solve was
    // caught instead of corrupting the trajectory. Reset by clear().
    int numeric_rejections() const noexcept { return numeric_rejections_; }

    // Reset graph
    void clear();

   private:
    FactorGraphSmootherConfig cfg_;
    std::vector<Factor> factors_;
    std::vector<KeyframeState> keyframes_;
    int num_keyframes_ = 0;
    int iterations_used_ = 0;
    Scalar final_cost_ = 0.0;
    int numeric_rejections_ = 0;  // Rule #12 — adversarial inputs caught

    // Internal: compute residuals and Jacobians
    Scalar compute_error() const;
    void linearize(Eigen::SparseMatrix<Scalar>& H,
                   Eigen::VectorXd& b) const;
};

}  // namespace jihad::gnc
