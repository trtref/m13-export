// SPDX-License-Identifier: Apache-2.0
// @req SR-FAULT-INJECTOR-ENV-SOLAR-FLARE-001
// CATEGORY: design_only
//
// jihad/sim/fault_injection/environment_faults/solar_flare_fault_injector.hpp
//
// I.4 solar_flare — J-FAULT.10.4 (Phase 10, 2026-06-07).
//
// Simulates a sustained solar-storm event (typical 60-300 s
// duration — real X-class flares last 10-60 minutes but the
// rocket's exposed window is short) that elevates the global
// single-event-upset rate. Combination effect: bumps GPS rejection
// probability AND mag interference AND ECC error rate
// simultaneously. Severity ∈ [0.0, 1.0] (normalised X-class
// scale: 0.0 = no event, 1.0 = peak X-class flare).
//
// Observable behaviour (this layer):
//   * `apply_window(t)` returns true during the event window.
//   * `is_solar_event_active(t)` const accessor — same predicate,
//     query semantics for downstream consumers.
//   * `current_storm_severity()` const accessor — returns the
//     configured severity scalar (multiplier on the downstream
//     sensor noise + GPS skip probability + ECC error counter).
//     Today static; the wider sweep (time-varying severity profile
//     — exponential rise + peak + decay) is deferred to
//     MOCK_DEBT::env-fault-solar-flare-severity-profile-pending.
//
// HONEST SCOPE NOTE (Rule #36):
//   * The host simulator's sensor models do NOT yet read the
//     severity scalar — wiring it into the GPS skip probability,
//     mag covariance, and ECC error counter is the wider sweep
//     tracked in MOCK_DEBT::env-fault-solar-flare-sensor-wire-
//     pending. Today this injector EXPOSES the flag + severity
//     scalar + the downstream sensor code is the next session's
//     scope.
//   * The severity is a STATIC scalar over the window — the wider
//     sweep would model the time-varying profile (impulsive rise
//     to peak in ~1 minute, then exponential decay over 10-60
//     minutes — real X-class flare envelope per NOAA SWPC).
//
// Window semantics:
//   * Active iff `t_now_s ∈ [t_start_s, t_start_s + duration_s]`.
//   * `duration_s ≤ 0` is pathological — Pydantic boundary
//     rejects; C++ assertion catches it in the ctor.
//
// Envelope (defensive — Pydantic boundary is the primary gate):
//   * `duration_s ∈ [1.0, 7200.0]` — 1 second (instantaneous burst
//     — useful for SEU-only testing) to 2 hours (real X-class
//     flares last 10-60 minutes; 2 hours bounds the catastrophic
//     case).
//   * `severity ∈ [0.0, 1.0]` — 0.0 = no event (smoke-test
//     baseline), 0.5 = moderate M-class flare, 1.0 = peak X-class
//     flare (~50× background SEU rate).
//
// Rule compliance:
//   * Rule #12 — isfinite-guards t_now_s before activation.
//   * Rule #13 — defensive ctor clamps document loud; the operator
//     validator (Pydantic `_FaultSolarFlare`) is the primary gate.
//   * Rule #20 — deterministic: same (cfg, t) ⇒ same answer +
//     severity. NO RNG anywhere — closed-form window predicate +
//     static severity scalar.
//   * Rule #25 — every Scalar carries `_s` suffix (severity is
//     dimensionless ∈ [0.0, 1.0] — documented in field comment).
//   * Rule #30 — apply_window returns false when !is_active.
//   * Rule #32 — defensive envelope documented above.

#pragma once

#include "jihad/common/assert.hpp"
#include "jihad/common/types.hpp"
#include "jihad/sim/fault_injection/environment_faults/i_environment_fault_injector.hpp"

#include <cmath>
#include <sstream>
#include <string>
#include <string_view>

namespace jihad::sim::fault_injection::environment_faults {

/// POD config (operator-supplied).
///
/// Defaults model a 2-minute moderate (severity=0.5, M-class)
/// solar event — the typical "elevated SEU window" scenario for a
/// mission planner stress-testing the FCS ECC + redundant nav
/// chain.
struct SolarFlareFault {
    /// Mission time (s) at which the solar event begins.
    Scalar t_start_s = 0.0;
    /// Event duration (s). Default 120.0 s = 2-min flare window.
    /// Defensive envelope: [1.0, 7200.0] s (1 s to 2 hours).
    Scalar duration_s = 120.0;
    /// Storm severity (dimensionless, normalised X-class scale ∈
    /// [0.0, 1.0]). Default 0.5 = moderate M-class flare. 1.0 =
    /// peak X-class flare (~50× background SEU rate).
    Scalar severity = 0.5;
};

class SolarFlareFaultInjector final : public IEnvironmentFaultInjector {
public:
    explicit SolarFlareFaultInjector(const SolarFlareFault& cfg) noexcept
        : cfg_(cfg) {
        // Holzmann Rule 5 inline assertions (Rule #12).
        JIHAD_ASSERT(cfg_.t_start_s >= 0.0);
        JIHAD_ASSERT(cfg_.duration_s >= 1.0 && cfg_.duration_s <= 7200.0);
        JIHAD_ASSERT(cfg_.severity >= 0.0 && cfg_.severity <= 1.0);
    }

    [[nodiscard]] bool apply_window(Scalar t_now_s) noexcept override {
        return is_active(t_now_s);
    }

    /// Const accessor — true during the solar event window. The
    /// downstream sensor read paths consume this hook to decide
    /// whether to apply the severity multiplier this tick.
    [[nodiscard]] bool is_solar_event_active(Scalar t_now_s) const noexcept {
        return is_active(t_now_s);
    }

    /// Configured storm severity (dimensionless ∈ [0.0, 1.0]) — a
    /// multiplier on the downstream sensor noise + GPS skip
    /// probability + ECC error counter. Static across the window
    /// today; the wider sweep (time-varying profile) is deferred to
    /// MOCK_DEBT::env-fault-solar-flare-severity-profile-pending.
    [[nodiscard]] Scalar current_storm_severity() const noexcept {
        return cfg_.severity;
    }

    void reset() noexcept override { /* stateless — no per-trial state */ }

    [[nodiscard]] bool is_active(double t_now_s) const noexcept override {
        // NaN-safe (Rule #12).
        if (!std::isfinite(t_now_s)) return false;
        if (t_now_s < cfg_.t_start_s) return false;
        if (t_now_s > cfg_.t_start_s + cfg_.duration_s) return false;
        return true;
    }

    [[nodiscard]] std::string_view name() const noexcept override {
        return "solar_flare";
    }
    [[nodiscard]] std::string describe() const override {
        std::ostringstream os;
        os << "I.4 solar_flare — severity=" << cfg_.severity
           << " window=[" << cfg_.t_start_s << ", "
           << (cfg_.t_start_s + cfg_.duration_s) << "]s (duration_s="
           << cfg_.duration_s << ")";
        return os.str();
    }

    [[nodiscard]] const SolarFlareFault& cfg() const noexcept { return cfg_; }

private:
    SolarFlareFault cfg_;
};

}  // namespace jihad::sim::fault_injection::environment_faults
