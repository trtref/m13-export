// SPDX-License-Identifier: Apache-2.0
// jihad/sim/fault_injection/sensor_faults/i_sensor_fault_injector.hpp
//
// CATEGORY: design_only
// @req SR-FAULT-INJECTOR-BASE-001
// @req SR-FAULT-SENSOR-SUBINTERFACE-001
//
// J-FAULT.0.4 (Phase 0 final sub-session per FAULT_INJECTION_MASTER_PLAN
// v1.5 §13, 2026-06-06). Narrowing sub-interfaces for the 8 category-A
// sensor faults (4 wired today + 4 pending in Phase 1) that derive from
// IFaultInjector. The pattern matches IFaultInjector's deferral decision
// (J-FAULT.0.3): the BASE interface (IFaultInjector) only handles
// cross-cutting concerns (lifecycle, timing, diagnostics); the
// category-specific `apply(sample, t)` lives on the sub-interface
// because the sample type varies per sensor.
//
// Three sub-interfaces, one per sensor:
//
//   * IImuFaultInjector :: apply(ImuSample&, t_now_s)
//       Concrete classes (2 wired today, more in Phase 1):
//         - ImuGyroStuckFaultInjector (taxonomy A.1, latched state)
//         - ImuSaturateFaultInjector  (taxonomy A.4, stateless clamp)
//         - …Phase 1: scale_factor_drift, noise_amplification, axis_swap,
//           bias_walk (A.5–A.8)
//
//   * IGpsFaultInjector :: apply(GpsSample&, t_now_s)
//       Concrete classes (1 wired today, more in Phase 1):
//         - GpsDropoutFaultInjector (taxonomy A.2, stateless window)
//         - …Phase 1: multipath, spoofing, ionospheric error (B.* + C.*)
//
//   * IMagFaultInjector :: apply(Vector4& q_attitude, t_now_s)
//       Concrete classes (1 wired today, more in Phase 1):
//         - MagAnomalyFaultInjector (taxonomy A.3, stateless yaw bias)
//         - …Phase 1: hard-iron drift, soft-iron breakdown
//
// Source-set discipline (Rule #6): CATEGORY: design_only. These
// injectors live in the simulator and corrupt truth before it reaches
// the EKF. They do NOT fly. On the flight side, fault tolerance comes
// from the structural protections (Rule #12 self-heal + Rule #26
// bounded execution); there is no dedicated onboard FDIR detector layer.
//
// Rule #20 byte-exact contract: every injector's `apply(...)` produces
// the EXACT same output as the inline branch it replaces in
// `core_cpp/src/sim/sensor_models/{imu,gps,mag}_model.cpp`. The 23
// regression tests (5 C++ + 18 Python) are the parity bar. If a future
// maintainer changes the apply() math, the test suite breaks loudly —
// the byte-identical guarantee is machine-checked, not aspirational.
//
// Rule #23 reuse: the sub-interface family lets Phase 1+ ship 4 new
// sensor fault types without touching the sensor model `corrupt()`
// methods — the model owns one `unique_ptr<I*FaultInjector>` per fault
// slot today, transitions to `vector<unique_ptr<I*FaultInjector>>` in
// Phase 1 when the first new fault is added.
//
// Rule #30 Liskov-style contract: every concrete IImuFaultInjector
// derivative MUST honour: (a) `!is_active(t) ⇒ apply() is a no-op`,
// (b) `apply()` mutates ONLY the corresponding sub-field (gyro vs accel
// vs quat), (c) two consecutive `apply()` calls with the same inputs
// produce the same outputs (no hidden side-effects beyond the documented
// latched state). Per-derived contract tests live in
// `core_cpp/tests/test_sensor_fault_injection.cpp` + the new
// `core_cpp/tests/test_sensor_fault_injectors_liskov.cpp`.

#pragma once

#include "jihad/sim/fault_injection/i_fault_injector.hpp"
#include "jihad/sim/sensor_models/baro_model.hpp"   // BaroSample (J-FAULT.1.7)
#include "jihad/sim/sensor_models/gps_model.hpp"    // GpsSample
#include "jihad/sim/sensor_models/imu_model.hpp"    // ImuSample
#include "jihad/sim/sensor_models/pitot_model.hpp"  // PitotSample (J-FAULT.1.8)
#include "jihad/common/types.hpp"                    // Vector4

namespace jihad::sim::fault_injection::sensor_faults {

// ── IImuFaultInjector ────────────────────────────────────────────────
//
// Applied AFTER the noise + bias + scale + bandwidth pipeline in
// ImuModel::corrupt(); the apply() implementation observes the
// post-pipeline sample (gyro + accel in body frame, m/s² and rad/s)
// and may mutate either field.
//
// MUST NOT draw RNG (Rule #20 — no hidden RNG advance breaks bit-exact
// replay). The 2 wired today (gyro_stuck, saturate) are RNG-free; the
// 4 Phase 1 additions (A.5–A.8) must also be RNG-free at apply() time
// — any random sampling happens at construction (e.g. scale-factor
// drift samples once in the ctor + applies the same offset every tick).
class IImuFaultInjector : public IFaultInjector {
public:
    /// Apply the fault to a corrupted IMU sample, observing the live
    /// simulation time. MUST be a no-op when `!is_active(t_now_s)`.
    virtual void apply(jihad::sim::sensor_models::ImuSample& sample,
                       Scalar t_now_s) noexcept = 0;

    // Default category for the whole IMU fault family. Derived classes
    // SHOULD NOT override (the 8 IMU fault types all carry category A).
    [[nodiscard]] FaultCategory category() const noexcept override {
        return FaultCategory::Sensor;
    }
};

// ── IGpsFaultInjector ────────────────────────────────────────────────
//
// Applied AFTER the GPS rate-gate + noise pipeline in
// GpsModel::sample(); typically mutates the `is_new` flag (dropout)
// or the `pos`/`vel` fields (spoofing, multipath).
//
// Same Rule #20 contract as IImuFaultInjector.
class IGpsFaultInjector : public IFaultInjector {
public:
    /// Apply the fault to a corrupted GPS sample. MUST be a no-op when
    /// `!is_active(t_now_s)`.
    virtual void apply(jihad::sim::sensor_models::GpsSample& sample,
                       Scalar t_now_s) noexcept = 0;

    [[nodiscard]] FaultCategory category() const noexcept override {
        return FaultCategory::Sensor;
    }
};

// ── IBaroFaultInjector ───────────────────────────────────────────────
//
// J-FAULT.1.7 (Phase 1 sub-session 3 of 4, 2026-06-06). Applied AFTER
// the BaroModel pressure/altitude pipeline; typically adds linear
// drift to `pressure_pa` (and optionally `altitude_m`) to defeat the
// EKF altitude channel without GPS aiding.
//
// Same Rule #20 contract as IImuFaultInjector (no RNG draws at
// apply() time). Same Rule #30 Liskov contract: no-op when
// !is_active(t_now_s).
class IBaroFaultInjector : public IFaultInjector {
public:
    /// Apply the fault to a corrupted barometer sample. MUST be a
    /// no-op when `!is_active(t_now_s)`.
    virtual void apply(jihad::sim::sensor_models::BaroSample& sample,
                       Scalar t_now_s) noexcept = 0;

    [[nodiscard]] FaultCategory category() const noexcept override {
        return FaultCategory::Sensor;
    }
};

// ── IPitotFaultInjector ──────────────────────────────────────────────
//
// J-FAULT.1.8 (Phase 1 sub-session 4 of 4, 2026-06-06). Applied AFTER
// the PitotModel diff-pressure pipeline; typically collapses
// `diff_pressure_pa` to zero (blocked static line) to defeat the EKF
// airspeed channel.
//
// Same Rule #20 contract as IImuFaultInjector. Same Rule #30 Liskov
// contract: no-op when `!is_active(t_now_s)`.
class IPitotFaultInjector : public IFaultInjector {
public:
    /// Apply the fault to a corrupted pitot sample. MUST be a no-op
    /// when `!is_active(t_now_s)`.
    virtual void apply(jihad::sim::sensor_models::PitotSample& sample,
                       Scalar t_now_s) noexcept = 0;

    [[nodiscard]] FaultCategory category() const noexcept override {
        return FaultCategory::Sensor;
    }
};

// ── IMagFaultInjector ────────────────────────────────────────────────
//
// Applied to the corrupted attitude QUATERNION (Hamilton w/x/y/z) at
// the end of MagModel::corrupt_quat(). The implementation MUST keep
// the output unit-norm (renormalise after any rotation product).
//
// Same Rule #20 contract as IImuFaultInjector.
class IMagFaultInjector : public IFaultInjector {
public:
    /// Apply the fault to a corrupted attitude quaternion. MUST be a
    /// no-op when `!is_active(t_now_s)`. The quaternion MUST stay
    /// unit-norm on return (caller relies on this for downstream EKF
    /// updates).
    virtual void apply(Vector4& q_attitude,
                       Scalar t_now_s) noexcept = 0;

    [[nodiscard]] FaultCategory category() const noexcept override {
        return FaultCategory::Sensor;
    }
};

}  // namespace jihad::sim::fault_injection::sensor_faults
