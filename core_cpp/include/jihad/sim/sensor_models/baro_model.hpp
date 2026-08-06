// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only

// jihad/sim/sensor_models/baro_model.hpp — Simulation-only barometer
// corruption (skeleton with fault-injection hook).
//
// J-R7.9.5 — Skeleton declaration. The legacy `NoisyTruthNavigation`
// does NOT inject barometer noise (the EKF altitude channel pulls
// straight from `pos_ned.z`). This stub exists so that:
//   1. The sensor-model directory layout is uniform (one file per
//      sensor kind) — easier for J-R7.9.6+ to extend.
//   2. The sensor_library.yaml `bmp388` / `dps310` entries have a
//      future-facing consumer to point to (Rule #16 reach planning).
//   3. The `// CATEGORY: design_only` audit passes coverage for
//      `core_cpp/src/sim/sensor_models/` immediately, with no
//      "missing-baro-model" hole.
//
// Noise + rate-gating pipeline LANDED in J-ATM-UNIFY.5.2a: `sample()` now
// applies `noise_rms_pa` (ONE physical draw propagated to BOTH the pressure
// and altitude channels via the sea-level hydrostatic slope, so the reading is
// self-consistent — higher pressure reads as lower altitude) + `update_hz`
// rate-gating (holds the previous reading between updates). Still DEFERRED:
// the second-order Eq. 16 bandwidth dynamics + wiring BaroModel into
// NoisyTruthNavigation (the EKF altitude channel still reads truth today — see
// Gap E / MOCK_DEBT::sim-hal-non-imu-sensors-bypass-runner). With the default
// config (noise_rms_pa==0 + update_hz==0) the model stays byte-identical to the
// J-R7.9.5 passthrough (Rule #20 — gauss(rng, 0) advances no RNG state).
//
// J-FAULT.1.7 (Phase 1 sub-session 3 of 4, 2026-06-06) — fault-
// injection hook landed AHEAD of the J-R7.9.6 noise pipeline. The
// model now optionally constructs a `BaroDriftFaultInjector` from
// `cfg.drift_fault` and calls `inj->apply(s, t)` after building the
// passthrough sample. Rule #20 bit-exact: when no fault config is
// set, the model behaviour is byte-identical to the pre-J-FAULT.1.7
// passthrough. When J-R7.9.6 lands the noise + rate-gate pipeline,
// the fault apply slots in trivially as the last step (matches the
// IImuFaultInjector composition pattern in imu_model.cpp).
//
// IMPORTANT scope note: NoisyTruthNavigation does NOT yet instantiate
// BaroModel today. The fault is operator-authorable, Pydantic-
// validated, wire-tested through pybind, and C++-functionally
// verified at the model layer — but it does NOT yet affect the
// EKF altitude state in a live run. That visibility wires in when
// J-R7.9.6 completes the BaroModel ↔ NoisyTruthNavigation
// integration (separate session per Rule #11 keep-scope-tight).
//
// @req SR-SIM-SENSOR-BARO-001 (DAL B — closes design_only orphan)
// @req SR-FAULT-A7-BARO-DRIFT-001 (J-FAULT.1.7)

#pragma once

#include "jihad/common/types.hpp"
#include "jihad/sim/sensor_models/sensor_model_common.hpp"

#include <memory>   // J-FAULT.1.7 — unique_ptr to forward-declared injector
#include <optional>
#include <random>

// J-FAULT.1.7 — forward declare IBaroFaultInjector so BaroModel can hold
// a std::unique_ptr<...> member without a circular include. The concrete
// injector header is included in the (future-needed) baro_model.cpp.
namespace jihad::sim::fault_injection::sensor_faults {
class IBaroFaultInjector;
}  // namespace jihad::sim::fault_injection::sensor_faults

namespace jihad::sim::sensor_models {

/// J-FAULT.1.7 (Phase 1, taxonomy A.7, 2026-06-06) — barometer linear
/// drift fault. From `t_start_s` onward, the BaroModel sample is
/// offset by `pressure_drift_pa_per_s · (t_now - t_start_s)` on the
/// pressure channel and (independently) `altitude_drift_m_per_s ·
/// (t_now - t_start_s)` on the altitude channel.
///
/// Why two drift rates: a real sensor's pressure-to-altitude
/// derivation is nonlinear and depends on atmospheric profile. We
/// expose both knobs so the operator can simulate either (a) a
/// drifting pressure transducer that the EKF de-convolves via its
/// own atmosphere model (pressure_drift only — altitude_drift=0,
/// the EKF inverts the bias along with the atmospheric model — this
/// is the realistic chip-degradation case), or (b) a corrupted
/// altitude estimate that bypasses the atmosphere model entirely
/// (altitude_drift only — useful for testing EKF altitude-channel
/// chi² gates in isolation).
///
/// Tests the EKF altitude channel WITHOUT GPS aiding — when the
/// vehicle relies on baro for altitude (mountainous terrain, weak
/// GPS), a 1 Pa/s drift over 60 s = 60 Pa ≈ 5 m altitude error,
/// which biases the EKF state below the typical 3-sigma gate. The
/// rule #12 adversarial contract: the EKF must detect + reject
/// this drift before it destabilises downstream guidance.
///
/// Stateless (the drift is constant for t >= t_start_s). No end
/// time. The `_at_least_one_rate_nonzero` validator on the Pydantic
/// boundary rejects all-zero configs (no-op fault → fail loud per
/// Rule #13).
struct BaroDriftFault {
    Scalar t_start_s             = 0.0;
    Scalar pressure_drift_pa_per_s = 0.0;
    Scalar altitude_drift_m_per_s  = 0.0;
};

struct BaroConfig {
    /// Pressure noise one-sigma (Pa). Default 0 → passthrough. Applied in
    /// `sample()` (J-ATM-UNIFY.5.2a) as ONE physical noise draw propagated to
    /// both the pressure channel (+dp) and the altitude channel
    /// (−dp/(ρ0·g0)) so a sensed reading is self-consistent.
    Scalar noise_rms_pa = 0.0;
    /// Update rate (Hz). 0 → emit every tick. When > 0, `sample()` holds the
    /// previous reading between updates (is_new=false) — the sensor cadence
    /// (J-ATM-UNIFY.5.2a rate-gating, mirroring GpsModel).
    Scalar update_hz = 0.0;

    /// J-FAULT.1.7 — barometer drift fault (Rule #12 adversarial).
    /// Default std::nullopt ⇒ identity pipeline (Rule #20 bit-exact
    /// — the BaroModel returns passthrough exactly as the J-R7.9.5
    /// skeleton did). When set, BaroModel::sample() applies the
    /// drift injector AFTER building the passthrough sample.
    std::optional<BaroDriftFault> drift_fault;
};

struct BaroSample {
    Scalar pressure_pa = 101325.0;
    Scalar altitude_m  = 0.0;
    bool is_new = false;
};

class BaroModel {
public:
    /// J-FAULT.1.7 — if `cfg.drift_fault` is set, the matching
    /// BaroDriftFaultInjector is constructed here and called by
    /// `sample(...)`. Pre-fix: this was a header-only ctor that
    /// just stored cfg_. Post-fix: ctor moved out-of-line because
    /// the unique_ptr member needs the complete IBaroFaultInjector
    /// type (forward-declared above), which is only visible inside
    /// `baro_model.cpp`.
    explicit BaroModel(BaroConfig cfg);

    /// J-FAULT.1.7 — out-of-line destructor declaration. Required
    /// because BaroModel owns std::unique_ptr<IBaroFaultInjector>
    /// (forward-declared). `= default` body lives in baro_model.cpp
    /// where the complete type is visible.
    ~BaroModel();

    /// Copy DELETED (unique_ptr); move declared out-of-line (same
    /// unique_ptr-to-incomplete-type reason as the dtor).
    BaroModel(const BaroModel&)            = delete;
    BaroModel& operator=(const BaroModel&) = delete;
    BaroModel(BaroModel&&) noexcept;
    BaroModel& operator=(BaroModel&&) noexcept;

    /// J-R7.9.5 passthrough + J-FAULT.1.7 fault injection + J-ATM-UNIFY.5.2a
    /// noise + rate-gating.
    ///
    /// Applies `noise_rms_pa` (one draw, propagated to both channels) +
    /// `update_hz` rate-gating, then — if `cfg.drift_fault` is set — the drift
    /// injector LAST (matches the IImuFaultInjector composition order in
    /// imu_model, fault observing the fully-processed sample). With the default
    /// all-zero config the output is byte-identical to the J-R7.9.5 passthrough.
    ///
    /// Method dropped its `const` qualifier — Rule #23: a
    /// polymorphic injector's `apply()` cannot be const (it may
    /// mutate latched state in a derivative — e.g. a future
    /// `BaroFreezeFaultInjector` would latch the first reading).
    /// MagModel::corrupt_quat made the same trade-off in J-FAULT.0.4.
    BaroSample sample(Scalar t,
                      Scalar pressure_truth_pa,
                      Scalar altitude_truth_m,
                      std::mt19937_64& rng);

    const BaroConfig& config() const noexcept { return cfg_; }

private:
    BaroConfig cfg_;

    // J-FAULT.1.7 — drift injector built lazily from cfg_.drift_fault.
    // Null when no fault config is set (the default identity path —
    // sample() skips the apply() call entirely).
    std::unique_ptr<jihad::sim::fault_injection::sensor_faults::IBaroFaultInjector>
        drift_inj_;

    // J-ATM-UNIFY.5.2a — rate-gating cache for the noise + update_hz pipeline.
    // Never written when update_hz == 0 ⇒ Rule #20 bit-exact with the J-R7.9.5
    // passthrough. `has_emitted_` guards the first-sample edge (no cached read
    // to hold yet).
    BaroSample last_sample_{};
    Scalar last_emit_t_ = 0.0;
    bool has_emitted_ = false;
};

}  // namespace jihad::sim::sensor_models
