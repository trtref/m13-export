// SPDX-License-Identifier: Apache-2.0
// @req SR-TIM-003 @req SR-PER-005 @req SR-FDI-002
// CATEGORY: flight_optional

// jihad/nav/ekf22.hpp — 22-state Error-State EKF (INS+GPS+Baro+Mag).
//
// Extends EKF15 with seven additional states for in-flight observability:
//
//   [15..17] δm_earth_NED  : earth field perturbation, nT
//                            (small relative to WMM prediction; lets the
//                            filter absorb local anomalies and WMM error)
//   [18..20] δb_mag_body   : body-frame magnetometer bias, nT
//                            (accounts for soft-iron + temperature drift
//                            beyond pre-flight calibration)
//   [21]     δb_baro       : barometric pressure bias, Pa
//                            (tracks weather-induced ground-station offset)
//
// Same predict/update structure as EKF15 plus a magnetometer update.

#pragma once

#include "jihad/common/types.hpp"
#include "jihad/nav/ekf_state.hpp"

namespace jihad::nav {

// 22×22 covariance matrix.
using Covariance22 = Eigen::Matrix<Scalar, kEkf22Dim, kEkf22Dim>;
using StateVec22   = Eigen::Matrix<Scalar, kEkf22Dim, 1>;

struct Ekf22Config {
    ProcessNoise process_noise;
    Vector3 gravity_ned = Vector3(0.0, 0.0, 9.80665);
    bool   compensate_earth_rate = false;
    Scalar latitude_for_earth_rate = 0.0;
    Scalar innovation_gate_chi2 = 25.0;
    bool   gate_innovations = true;

    // Magnetometer body→sensor frame rotation. Default: identity (sensor
    // already aligned with body). Caller can supply a small misalignment.
    Matrix3 R_body_to_mag = Matrix3::Identity();
};

class Ekf22 {
public:
    EIGEN_MAKE_ALIGNED_OPERATOR_NEW
    explicit Ekf22(Ekf22Config cfg = {});

    void initialize(const NavStateInternal& nominal,
                    const Covariance22& P0);

    static Covariance22 default_initial_covariance();

    void predict(const ImuSample& imu);

    MeasurementUpdateOutcome update_gps(const GpsMeas& meas);
    MeasurementUpdateOutcome update_baro(const BaroMeas& meas);
    MeasurementUpdateOutcome update_mag(const MagMeas& meas);

    const NavStateInternal& state() const noexcept { return nominal_; }
    const Covariance22& covariance() const noexcept { return P_; }
    Covariance22& mutable_covariance() noexcept { return P_; }
    Scalar time() const noexcept { return nominal_.t; }
    const EkfDiagnostics& diagnostics() const noexcept { return diag_; }
    const Ekf22Config& config() const noexcept { return cfg_; }

    void reset();

protected:
    NavStateInternal nominal_{};
    Covariance22     P_{Covariance22::Zero()};
    Ekf22Config      cfg_{};
    EkfDiagnostics   diag_{};

    void inject_correction(const StateVec22& dx);
};

}  // namespace jihad::nav
