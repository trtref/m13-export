// SPDX-License-Identifier: Apache-2.0
// @req SR-FAULT-INJECTOR-ENV-EMI-001
// CATEGORY: design_only
//
// jihad/sim/fault_injection/environment_faults/emi_interference_fault_injector.hpp
//
// I.3 emi_interference — J-FAULT.10.3 (Phase 10, 2026-06-07).
//
// Simulates broadband EMI (electromagnetic interference) noise
// floor elevation on a chosen sensor channel for an operator-defined
// window `[t_start_s, t_end_s]`. The operator picks a sensor via the
// `SensorChannel` enum (Imu / Gps / Mag / Baro / Pitot / All) and a
// noise-floor magnitude in dB (typical 20-80 dB increase above the
// channel's nominal noise σ).
//
// Observable behaviour (this layer):
//   * `apply_window(t)` returns true when the EMI event is active.
//   * `is_sensor_jammed(t, channel)` const accessor returns true
//     when BOTH `is_active(t)` AND (`channel() == SensorChannel::All`
//     OR `channel() == channel`).
//   * `channel()` + `noise_floor_dB()` const accessors expose the
//     operator-chosen routing + magnitude for downstream consumers.
//
// HONEST SCOPE NOTE (Rule #36):
//   * The host simulator's sensor models do NOT yet read the noise
//     floor — wiring the multiplier into the respective sensor
//     models' noise σ scaling (e.g. `ImuModel::corrupt`'s
//     `gauss(rng, sigma * (1 + noise_floor_db_scale))`) is the
//     wider sweep tracked in MOCK_DEBT::env-fault-emi-sensor-noise-
//     wire-pending. Today this injector EXPOSES the jamming flag +
//     the magnitude + the downstream sensor code is the next
//     session's scope.
//   * `SensorChannel::All` is the operator's "block every channel"
//     escape hatch — useful when the operator wants to model a
//     wide-band CW jammer that affects every RF and analog input
//     simultaneously (worst-case scenario).
//
// Window semantics:
//   * Active iff `t_now_s ∈ [t_start_s, t_end_s]`.
//   * `t_end_s ≤ t_start_s` is pathological — Pydantic boundary
//     rejects; C++ assertion catches it in the ctor.
//
// Envelope (defensive — Pydantic boundary is the primary gate):
//   * `t_end_s > t_start_s`.
//   * `noise_floor_dB ∈ [0.0, 120.0]` — 0 dB = no extra noise
//     (smoke-test); 120 dB ≈ Soviet-era radar jamming intensity
//     (the upper bound of "realistic battlefield EMI"). Beyond 120
//     dB the noise overwhelms even the analog front-end's clipper.
//
// Rule compliance:
//   * Rule #12 — isfinite-guards t_now_s before activation.
//   * Rule #13 — defensive ctor clamps document loud; the operator
//     validator (Pydantic `_FaultEmiInterference`) is the primary
//     gate.
//   * Rule #20 — deterministic: same (cfg, t, channel) ⇒ same
//     answer. NO RNG anywhere — closed-form window predicate.
//   * Rule #25 — every Scalar carries `_s` / `_dB` suffix.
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

/// Which sensor channel the EMI affects. `All` is the operator's
/// "block every channel" escape hatch for modelling a wide-band CW
/// jammer.
enum class SensorChannel : char {
    Imu   = 'I',
    Gps   = 'G',
    Mag   = 'M',
    Baro  = 'B',
    Pitot = 'P',
    All   = 'A',
};

/// POD config (operator-supplied).
///
/// Defaults model a 40 dB broadband jammer affecting every sensor
/// channel — the typical "wartime EW environment" scenario.
struct EmiInterferenceFault {
    /// Window start (s, ≥ 0).
    Scalar t_start_s = 0.0;
    /// Window end (s, > t_start_s).
    Scalar t_end_s = 5.0;
    /// Which sensor channel to interfere with (default All — affects
    /// every channel simultaneously).
    SensorChannel channel = SensorChannel::All;
    /// Noise floor elevation magnitude (dB). Default 40 dB =
    /// strong jamming. Defensive envelope: [0.0, 120.0] dB.
    Scalar noise_floor_dB = 40.0;
};

class EmiInterferenceFaultInjector final : public IEnvironmentFaultInjector {
public:
    explicit EmiInterferenceFaultInjector(
        const EmiInterferenceFault& cfg) noexcept
        : cfg_(cfg) {
        // Holzmann Rule 5 inline assertions (Rule #12).
        JIHAD_ASSERT(cfg_.t_start_s >= 0.0);
        JIHAD_ASSERT(cfg_.t_end_s > cfg_.t_start_s);
        JIHAD_ASSERT(cfg_.noise_floor_dB >= 0.0 &&
                     cfg_.noise_floor_dB <= 120.0);
    }

    [[nodiscard]] bool apply_window(Scalar t_now_s) noexcept override {
        return is_active(t_now_s);
    }

    /// Const accessor — returns true iff (a) the EMI event is
    /// currently active AND (b) the queried `channel` is in scope
    /// (either matches the configured channel exactly OR the
    /// configured channel is `SensorChannel::All`). Downstream
    /// sensor read paths consume this hook to decide whether to
    /// inflate their noise σ this tick.
    [[nodiscard]] bool is_sensor_jammed(
        Scalar t_now_s, SensorChannel queried_channel) const noexcept {
        if (!is_active(t_now_s)) return false;
        return cfg_.channel == SensorChannel::All ||
               cfg_.channel == queried_channel;
    }

    /// Which channel the operator configured. The
    /// `SensorChannel::All` value is the "block every channel"
    /// sentinel.
    [[nodiscard]] SensorChannel channel() const noexcept {
        return cfg_.channel;
    }

    /// Noise-floor elevation magnitude (dB) the operator configured.
    [[nodiscard]] Scalar noise_floor_dB() const noexcept {
        return cfg_.noise_floor_dB;
    }

    void reset() noexcept override { /* stateless — no per-trial state */ }

    [[nodiscard]] bool is_active(double t_now_s) const noexcept override {
        // NaN-safe (Rule #12).
        if (!std::isfinite(t_now_s)) return false;
        if (t_now_s < cfg_.t_start_s) return false;
        if (t_now_s > cfg_.t_end_s) return false;
        return true;
    }

    [[nodiscard]] std::string_view name() const noexcept override {
        return "emi_interference";
    }
    [[nodiscard]] std::string describe() const override {
        const char ch = static_cast<char>(cfg_.channel);
        std::ostringstream os;
        os << "I.3 emi_interference — channel=" << ch
           << " noise_floor_dB=" << cfg_.noise_floor_dB
           << " window=[" << cfg_.t_start_s << ", " << cfg_.t_end_s << "]s";
        return os.str();
    }

    [[nodiscard]] const EmiInterferenceFault& cfg() const noexcept {
        return cfg_;
    }

private:
    EmiInterferenceFault cfg_;
};

}  // namespace jihad::sim::fault_injection::environment_faults
