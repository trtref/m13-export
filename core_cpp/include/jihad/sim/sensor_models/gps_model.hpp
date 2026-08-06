/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only

// jihad/sim/sensor_models/gps_model.hpp — Simulation-only GPS corruption.
//
// (inherited from navigation.cpp; demotion plan in sensor_model_common.hpp)
//
// J-R7.9.5 — Extracted from `NoisyTruthNavigation`. Models a typical
// L1/L2 GNSS receiver as observed from the sim: rate-gated samples
// (e.g. u-blox ZED-F9P @ 10 Hz) + additive Gaussian noise on
// position + velocity. Holds the last sample to honour
// `gps_update_hz`.
//
// This is NOT the GPS driver. A real driver
// (`embedded/drivers/gps/ubx/ubx_gps_driver.cpp`) parses UBX packets
// from a UART. The model corrupts truth state with realistic
// statistics derived from the chip's datasheet.
//
// @req SR-SIM-SENSOR-GPS-001 (DAL B — closes design_only orphan)

#pragma once

#include "jihad/common/types.hpp"
#include "jihad/sim/sensor_models/sensor_model_common.hpp"

#include <memory>   // J-FAULT.0.4 — unique_ptr to forward-declared injector
#include <optional>
#include <random>

// J-FAULT.0.4 (Phase 0 final, 2026-06-06) — forward declare the
// IGpsFaultInjector so GpsModel can hold a std::unique_ptr<...> member
// without a circular include. The concrete injector header is included
// in gps_model.cpp.
namespace jihad::sim::fault_injection::sensor_faults {
class IGpsFaultInjector;
}  // namespace jihad::sim::fault_injection::sensor_faults

namespace jihad::sim::sensor_models {

/// J-SENSOR-FAULT-INJECTION — GPS dropout window fault (Rule #12).
/// Within `[t_start_s, t_end_s]`, every call to GpsModel::sample()
/// returns `is_new = false` (no fresh fix), mimicking a rate-gated
/// dropout. The EKF wrapper that consumes the sample treats it as a
/// missed update and skips its GPS fusion step. Outside the window
/// the sample is unchanged (no envelope clamp on pos/vel).
struct GpsDropoutFault {
    Scalar t_start_s = 0.0;
    Scalar t_end_s   = 0.0;
};

/// J-FAULT.1.6 (Phase 1, taxonomy A.6, 2026-06-06) — GPS position
/// jump fault (multipath / urban-canyon simulation). From t_start_s
/// onward, GpsModel::sample() returns `pos` shifted by a fixed NED
/// offset `(delta_n_m, delta_e_m, delta_d_m)` — the velocity is
/// unaffected (the Doppler measurement is independent of the
/// pseudorange that multipath corrupts; a real receiver computes
/// velocity from carrier-phase change, not from differentiating
/// position, so the bad fix typically does NOT bleed into vel).
///
/// Tests the EKF innovation gating (Rule #12 — Joseph form + chi²
/// gate must reject the corrupted measurement; if the gate is too
/// loose the EKF position state takes a step that destabilises
/// downstream guidance).
///
/// Stateless: the offset is constant for t >= t_start_s. No end
/// time — operator can pair with `GpsDropoutFault` to bound the
/// window (apply order: jump corrupts pos FIRST, then dropout
/// decides whether to publish via is_new — matches the physical
/// signal path: signal arrives corrupted, then maybe gets rejected
/// by an SNR / chi² gate downstream).
struct GpsPositionJumpFault {
    Scalar t_start_s = 0.0;
    Scalar delta_n_m = 0.0;
    Scalar delta_e_m = 0.0;
    Scalar delta_d_m = 0.0;
};

struct GpsConfig {
    Scalar sig_pos_noise = 1.0;       // m
    Scalar sig_vel_noise = 0.1;       // m/s
    Scalar update_hz     = 0.0;       // 0 → update every tick (no rate gating)

    // ─────────────────────────────────────────────────────────────────
    // J-SENSOR-CALIB-WIRE — GPS measurement latency (first-order lag).
    // A real receiver's fix describes the position τ seconds ago (PVT
    // solution + transport delay). To first order the reported position
    // lags the truth by the along-track distance travelled during τ:
    //   p_reported = p(t − τ) ≈ p(t) − v·τ
    // (the exact model PX4's EKF2 GPS-delay compensation assumes). This
    // is applied AFTER the noise draws so the RNG sequence stays bit-
    // exact, and is DETERMINISTIC (no RNG draw). Default 0 ⇒ no lag
    // (legacy bit-exact, Rule #20). Bound by `gps-latency` PHYSICAL_
    // ENVELOPE (Rule #32, 0–1 s — beyond which a first-order lag model
    // is no longer valid; real receivers are 20–250 ms).
    // ─────────────────────────────────────────────────────────────────
    Scalar latency_s = 0.0;           // s; 0 disables

    // ─────────────────────────────────────────────────────────────────
    // J-R-SENSOR-2 — GPS lever-arm correction (Stengel, "Flight
    // Dynamics", §11 Sensor Modeling). When the GPS antenna is mounted
    // OFFSET from the IMU/CG, the antenna phase center reads a
    // displaced position AND a velocity contaminated by the angular
    // rate × moment-arm cross-product:
    //
    //   p_gps_truth = p_cg + R_body_to_ned · r_arm
    //   v_gps_truth = v_cg + R_body_to_ned · (ω_body × r_arm)
    //
    // Default zero ⇒ antenna at CG (legacy bit-exact, Rule #20).
    // Bound by `gps-lever-arm-magnitude` PHYSICAL_ENVELOPE entry
    // (Rule #32, max 5 m — beyond which the rigid-body cross-product
    // model breaks down because the airframe is no longer rigid at
    // that scale).
    // ─────────────────────────────────────────────────────────────────
    Vector3 lever_arm_body_m = Vector3::Zero();

    // ─────────────────────────────────────────────────────────────────
    // J-SENSOR-FAULT-INJECTION — dropout window fault (Rule #12).
    // Default std::nullopt ⇒ identity pipeline + bit-exact RNG sequence
    // (Rule #20). When set, the existing sample() body runs its rate-gating
    // + noise pipeline as usual, and the result's `is_new` flag is FORCED
    // to false when `t in [t_start_s, t_end_s]` — so the cached `last_*`
    // values are preserved (the next sample after the window naturally
    // produces a fresh fix). No new RNG draws.
    // ─────────────────────────────────────────────────────────────────
    std::optional<GpsDropoutFault> dropout_fault;

    // ─────────────────────────────────────────────────────────────────
    // J-FAULT.1.6 — position-jump fault (multipath, Rule #12).
    // Default std::nullopt ⇒ identity pipeline (Rule #20 bit-exact).
    // When set, after the noise pipeline + cache write, the apply()
    // adds the fixed NED offset to `out.pos` if `t >= t_start_s`. The
    // injector runs BEFORE the dropout injector so a jump-in-a-window
    // first corrupts the value, then dropout decides whether the EKF
    // sees the corrupted fix (matches the physical signal path:
    // multipath corrupts the pseudorange, SNR/chi² gate decides
    // publication downstream). No RNG draws (stateless offset).
    // ─────────────────────────────────────────────────────────────────
    std::optional<GpsPositionJumpFault> position_jump_fault;
};

struct GpsSample {
    Vector3 pos;        // m, NED
    Vector3 vel;        // m/s, NED
    bool is_new = false;  // true iff a fresh sample was generated this tick
};

// ---------------------------------------------------------------------------
// GpsModel — rate-gated GPS noise injector.
//
// `sample(t, pos_truth, vel_truth, rng)`:
//   * If less than (1 / update_hz) has elapsed since the last
//     sample, returns the cached sample (no RNG calls).
//   * Otherwise: advances RNG by 6 (pos.x/y/z, vel.x/y/z), caches
//     the result, and returns it.
//
// Parity contract: the RNG call order matches the original
// `NoisyTruthNavigation::update` so existing seed-dependent tests
// stay bit-identical.
// ---------------------------------------------------------------------------
class GpsModel {
public:
    /// J-FAULT.0.4 — if `cfg.dropout_fault` is set, the matching
    /// GpsDropoutFaultInjector is constructed here and called by
    /// `sample(...)` instead of the pre-J-FAULT.0.4 inline block.
    /// The optional fault config in GpsConfig is preserved as the
    /// public API (Pydantic resolver + Python tests stay byte-identical).
    explicit GpsModel(GpsConfig cfg);

    /// J-FAULT.0.4 — out-of-line destructor declaration. Required
    /// because GpsModel owns std::unique_ptr<IGpsFaultInjector>
    /// (forward-declared above). `= default` body lives in
    /// gps_model.cpp where the complete type is visible.
    ~GpsModel();

    /// J-FAULT.1.5 — copy DELETED (unique_ptr); move declared
    /// out-of-line (same unique_ptr-to-incomplete-type reason).
    GpsModel(const GpsModel&)            = delete;
    GpsModel& operator=(const GpsModel&) = delete;
    GpsModel(GpsModel&&) noexcept;
    GpsModel& operator=(GpsModel&&) noexcept;

    /// Clear the cached last sample. Call on reset(); the next
    /// `sample()` call will always generate a fresh sample. Also
    /// forwards reset() to the dropout injector (which is stateless
    /// today but the call site is preserved for Phase 1+ when
    /// stateful GPS faults like multipath land).
    void reset();

    /// Produce a (rate-gated) GPS sample. Legacy 4-arg overload —
    /// assumes the antenna is at the IMU/CG (lever arm = 0) and the
    /// vehicle attitude is identity. Equivalent to the new 6-arg
    /// overload with `quat_body_to_ned = (1,0,0,0)` + `omega_body = 0`;
    /// preserved for bit-exact parity with the J-R7.9.5 call site (Rule #20).
    GpsSample sample(Scalar t,
                     const Vector3& pos_truth,
                     const Vector3& vel_truth,
                     std::mt19937_64& rng);

    /// J-R-SENSOR-2 — lever-arm-aware sample. The antenna offset
    /// (`cfg_.lever_arm_body_m`) is rotated through the vehicle attitude
    /// and (for velocity) cross-product-ed with the body angular rate
    /// before noise injection. When `lever_arm_body_m` is zero the two
    /// extra arguments are inert and the output is byte-identical to
    /// the legacy overload (Rule #20).
    GpsSample sample(Scalar t,
                     const Vector3& pos_truth,
                     const Vector3& vel_truth,
                     const Vector4& quat_body_to_ned,
                     const Vector3& omega_body,
                     std::mt19937_64& rng);

    const GpsConfig& config() const noexcept { return cfg_; }
    Scalar period() const noexcept { return period_; }

private:
    GpsConfig cfg_;
    Scalar period_ = 0.0;  // 0 → no rate gating
    std::optional<Scalar> last_t_;
    std::optional<Vector3> last_pos_;
    std::optional<Vector3> last_vel_;

    // J-FAULT.0.4 — dropout injector built lazily from cfg_.dropout_fault.
    // Null when no fault config is set (the default path). The injector
    // is stateless today but reset() still forwards so Phase 1+ stateful
    // GPS faults (multipath, spoofing) drop in cleanly.
    std::unique_ptr<jihad::sim::fault_injection::sensor_faults::IGpsFaultInjector>
        dropout_inj_;

    // J-FAULT.1.6 — position-jump injector built lazily from
    // cfg_.position_jump_fault. Null when no fault config is set
    // (Rule #20 bit-exact default path). Runs BEFORE dropout_inj_
    // in sample() — see the GpsConfig::position_jump_fault docblock
    // for the physical-signal-path rationale.
    std::unique_ptr<jihad::sim::fault_injection::sensor_faults::IGpsFaultInjector>
        position_jump_inj_;
};

}  // namespace jihad::sim::sensor_models
