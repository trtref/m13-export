// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only

// jihad/sim/sensor_models/pitot_model.hpp — Simulation-only pitot
// corruption (skeleton with fault-injection hook).
//
// J-R7.9.5 — Skeleton declaration (mirrors baro_model.hpp). The
// legacy `NoisyTruthNavigation` does not inject pitot noise — it
// reads dynamic-pressure straight from `SimSnapshot.dynamic_pressure`.
// J-R7.9.6 will add `noise_rms_pa` injection and rate gating so the
// EKF airspeed channel sees realistic measurements, AND wire
// PitotModel into NoisyTruthNavigation so the corrupted samples
// actually reach the EKF airspeed channel.
//
// J-FAULT.1.8 (Phase 1 sub-session 4 of 4, 2026-06-06) — fault-
// injection hook landed AHEAD of the J-R7.9.6 noise pipeline. The
// model now optionally constructs a `PitotBlockedFaultInjector`
// from `cfg.blocked_fault` and calls `inj->apply(s, t)` after
// building the passthrough sample. Rule #20 bit-exact: when no
// fault config is set, the model behaviour is byte-identical to
// the pre-J-FAULT.1.8 passthrough. Symmetric mirror of the
// J-FAULT.1.7 baro_drift wire-up.
//
// SCOPE NOTE (same as BaroModel): NoisyTruthNavigation does NOT yet
// instantiate PitotModel. The fault is operator-authorable,
// Pydantic-validated, wire-tested through pybind, and C++-
// functionally verified at the model layer — but it does NOT yet
// affect the EKF airspeed state in a live run. That visibility
// wires in when J-R7.9.6 completes the PitotModel ↔
// NoisyTruthNavigation integration (separate session per Rule #11
// keep-scope-tight).
//
// @req SR-SIM-SENSOR-PITOT-001 (DAL B — closes design_only orphan)
// @req SR-FAULT-A8-PITOT-BLOCKED-001 (J-FAULT.1.8)

#pragma once

#include "jihad/common/types.hpp"
#include "jihad/sim/sensor_models/sensor_model_common.hpp"

#include <memory>   // J-FAULT.1.8 — unique_ptr to forward-declared injector
#include <optional>
#include <random>

// J-FAULT.1.8 — forward declare IPitotFaultInjector so PitotModel can
// hold a std::unique_ptr<...> member without a circular include. The
// concrete injector header is included in pitot_model.cpp.
namespace jihad::sim::fault_injection::sensor_faults {
class IPitotFaultInjector;
}  // namespace jihad::sim::fault_injection::sensor_faults

namespace jihad::sim::sensor_models {

/// J-FAULT.1.8 (Phase 1, taxonomy A.8, 2026-06-06) — pitot blockage
/// fault. From `t_start_s` onward, the PitotModel sample's
/// `diff_pressure_pa` is FORCED to a fixed `blocked_pressure_pa`
/// value (default 0 = total blockage = airspeed collapses to zero in
/// the EKF's airspeed reconstruction). The optional second mode
/// (`blocked_pressure_pa` != 0) simulates a static-port partial
/// blockage that leaves a residual non-zero reading but decoupled
/// from the true dynamic pressure.
///
/// Tests the EKF airspeed channel + the FDIR airspeed-anomaly
/// detector (Phase 12). When the EKF relies on pitot for true
/// airspeed (jet-engine cruise, low-altitude wind correction), a
/// sudden zero or fixed reading should be caught by an SNR/
/// rate-of-change gate before it destabilises the controller
/// (which divides by airspeed for lift coefficient).
///
/// Stateless (the blocked value is constant for t >= t_start_s).
/// No end time — operator can pair with a future `pitot_unblocked`
/// (taxonomy parenthetical, future session) to model intermittent
/// icing/de-icing cycles. Today the fault persists until end of run.
struct PitotBlockedFault {
    Scalar t_start_s          = 0.0;
    Scalar blocked_pressure_pa = 0.0;  // Default 0 = total blockage.
};

struct PitotConfig {
    Scalar noise_rms_pa = 0.0;
    Scalar bias_pa = 0.0;
    Scalar update_hz = 0.0;

    /// J-FAULT.1.8 — pitot blockage fault (Rule #12 adversarial).
    /// Default std::nullopt ⇒ identity pipeline (Rule #20 bit-exact
    /// — the PitotModel returns passthrough exactly as the J-R7.9.5
    /// skeleton did). When set, PitotModel::sample() applies the
    /// blockage injector AFTER building the passthrough sample.
    std::optional<PitotBlockedFault> blocked_fault;
};

struct PitotSample {
    Scalar diff_pressure_pa = 0.0;
    bool is_new = false;
};

class PitotModel {
public:
    /// J-FAULT.1.8 — if `cfg.blocked_fault` is set, the matching
    /// PitotBlockedFaultInjector is constructed here and called by
    /// `sample(...)`. Out-of-line because the unique_ptr member
    /// needs the complete IPitotFaultInjector type (only visible
    /// inside pitot_model.cpp).
    explicit PitotModel(PitotConfig cfg);

    /// J-FAULT.1.8 — out-of-line destructor for unique_ptr-to-
    /// incomplete-type.
    ~PitotModel();

    /// Copy DELETED (unique_ptr); move declared out-of-line.
    PitotModel(const PitotModel&)            = delete;
    PitotModel& operator=(const PitotModel&) = delete;
    PitotModel(PitotModel&&) noexcept;
    PitotModel& operator=(PitotModel&&) noexcept;

    /// J-R7.9.5 passthrough + J-FAULT.1.8 fault injection.
    ///
    /// Returns truth values today (noise + bias pipeline deferred
    /// to J-R7.9.6). If `cfg.blocked_fault` is set, FORCES the
    /// diff_pressure_pa to the configured blocked value AFTER the
    /// passthrough write. Method dropped its `const` qualifier
    /// (polymorphic injector apply() cannot be const — same trade-
    /// off as BaroModel J-FAULT.1.7 + MagModel J-FAULT.0.4).
    PitotSample sample(Scalar t,
                       Scalar diff_pressure_truth_pa,
                       std::mt19937_64& rng);

    const PitotConfig& config() const noexcept { return cfg_; }

private:
    PitotConfig cfg_;

    // J-FAULT.1.8 — blockage injector built lazily from
    // cfg_.blocked_fault. Null when no fault config is set.
    std::unique_ptr<jihad::sim::fault_injection::sensor_faults::IPitotFaultInjector>
        blocked_inj_;
};

}  // namespace jihad::sim::sensor_models
