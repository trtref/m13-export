// SPDX-License-Identifier: Apache-2.0
// @req SR-FAULT-INJECTOR-ENV-THERMAL-LAYER-001
// CATEGORY: design_only
//
// jihad/sim/fault_injection/environment_faults/thermal_layer_fault_injector.hpp
//
// I.2 thermal_layer — J-FAULT.10.2 (Phase 10, 2026-06-07).
//
// Simulates a sudden density step at a chosen `transition_altitude_m`
// (typical 5000 m — tropopause shoulder) that lasts for the
// configured time window. Below the transition altitude the density
// is nominal (multiplier = 1.0 ⇒ injector returns false + leaves
// the multiplier untouched so the caller uses ISA). Above the
// transition altitude AND inside the time window the density is
// multiplied by `density_multiplier` (typical 0.7-1.3 to simulate a
// temperature inversion or mesospheric warm/cold layer).
//
// Observable behaviour (this layer):
//   * `apply_density_perturbation(t, altitude_m, out_multiplier)`
//     returns true + writes the multiplier ONLY when both conditions
//     hold: (1) `t_now_s ∈ [t_start_s, t_start_s + duration_s]`
//     AND (2) `altitude_m >= transition_altitude_m`. Otherwise
//     returns false and leaves `out_multiplier` UNTOUCHED so the
//     caller uses the nominal (= 1.0) density.
//   * `density_multiplier_at(t, altitude_m)` const accessor returns
//     the multiplier (1.0 if not in layer or fault inactive) —
//     query semantics for downstream consumers.
//
// HONEST SCOPE NOTE (Rule #36):
//   * The host simulator's atmosphere model does NOT yet read this
//     accessor — wiring the multiplier into the `AtmosphereModel`'s
//     `density_kg_m3` lookup is the wider sweep tracked in
//     MOCK_DEBT::env-fault-thermal-layer-atmo-wire-pending. Today
//     this injector EXPOSES the multiplier + the downstream aero
//     code is the next session's scope.
//   * The injector models an ABRUPT step at the transition altitude
//     — real thermal inversions have a finite thickness transition
//     band (typically 100-500 m); the abrupt step is the worst-case
//     envelope for the controller's response (the step is what
//     creates the q_dyn discontinuity the controller has to handle).
//
// Window semantics:
//   * Time window: `[t_start_s, t_start_s + duration_s]`.
//   * Altitude trigger: `altitude_m >= transition_altitude_m`.
//   * `duration_s ≤ 0` is pathological — Pydantic boundary rejects;
//     C++ guard returns false (no-op).
//
// Envelope (defensive — Pydantic boundary is the primary gate):
//   * `transition_altitude_m ∈ [0, 100_000]` — sea level to
//     mesosphere top (above mesopause is exoatmosphere — density is
//     ~zero and the multiplier loses meaning).
//   * `density_multiplier ∈ [0.5, 2.0]` — 2× density doubling
//     (catastrophic cold-layer compression — would generate
//     impossible q_dyn) or 2× density drop (catastrophic warm-layer
//     thinning — would generate ~zero lift in the bound region).
//   * `duration_s ∈ [0.1, 600.0]` — 100 ms (instantaneous
//     step-through) to 10 minutes (sustained mesopheric warm-layer
//     event).
//
// Rule compliance:
//   * Rule #12 — isfinite-guards t_now_s + altitude_m before any
//     mutation.
//   * Rule #13 — defensive ctor clamps document loud; the operator
//     validator (Pydantic `_FaultThermalLayer`) is the primary gate.
//   * Rule #20 — deterministic: same (cfg, t, alt) ⇒ same
//     multiplier. NO RNG anywhere — closed-form threshold step.
//   * Rule #25 — every Scalar carries `_s` / `_m` / `_multiplier`
//     suffix.
//   * Rule #30 — apply_density_perturbation returns false + leaves
//     out_multiplier UNTOUCHED when inactive OR below threshold.
//   * Rule #32 — defensive envelope documented above; the ctor
//     asserts the bounds.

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
/// Defaults model a moderate warm-layer inversion at the tropopause
/// shoulder (5000 m) lasting 30 seconds with a 15% density drop —
/// typical hot-day boundary-layer event.
struct ThermalLayerFault {
    /// Mission time (s) at which the layer becomes active.
    Scalar t_start_s = 0.0;
    /// Layer duration (s). Default 30.0 s = typical sustained
    /// thermal event. Defensive envelope: [0.1, 600.0] s.
    Scalar duration_s = 30.0;
    /// Altitude above which the density multiplier applies (m, ASL).
    /// Default 5000.0 m = typical tropopause shoulder.
    /// Defensive envelope: [0.0, 100_000.0] m.
    Scalar transition_altitude_m = 5000.0;
    /// Density multiplier above the transition altitude. Default
    /// 0.85 = 15% density drop (typical warm-layer inversion).
    /// 1.20 = 20% density rise (cold-layer compression). 1.0 = nominal.
    /// Defensive envelope: [0.5, 2.0].
    Scalar density_multiplier = 0.85;
};

class ThermalLayerFaultInjector final : public IEnvironmentFaultInjector {
public:
    explicit ThermalLayerFaultInjector(const ThermalLayerFault& cfg) noexcept
        : cfg_(cfg) {
        // Holzmann Rule 5 inline assertions (Rule #12).
        JIHAD_ASSERT(cfg_.t_start_s >= 0.0);
        JIHAD_ASSERT(cfg_.duration_s > 0.0 && cfg_.duration_s <= 600.0);
        JIHAD_ASSERT(cfg_.transition_altitude_m >= 0.0 &&
                     cfg_.transition_altitude_m <= 100000.0);
        JIHAD_ASSERT(cfg_.density_multiplier >= 0.5 &&
                     cfg_.density_multiplier <= 2.0);
    }

    [[nodiscard]] bool apply_density_perturbation(
        Scalar t_now_s, Scalar altitude_m,
        Scalar& out_density_multiplier) noexcept override {
        // Rule #12 — refuse to act on non-finite altitude. The
        // is_active() gate already filters NaN/Inf `t_now_s`.
        if (!std::isfinite(altitude_m)) return false;
        // Rule #30 Liskov: no-op when inactive — and leave the
        // out-parameter UNTOUCHED so the caller uses the nominal
        // (= 1.0) density.
        if (!is_active(t_now_s)) return false;
        // Altitude trigger: below the transition altitude we are
        // OUTSIDE the layer — return false + leave the multiplier
        // untouched (the caller continues using nominal density).
        if (altitude_m < cfg_.transition_altitude_m) return false;
        // Inside the layer: write the operator-chosen multiplier.
        out_density_multiplier = cfg_.density_multiplier;
        return true;
    }

    /// Const accessor — returns the density multiplier for the
    /// given (time, altitude). Returns 1.0 if not in the layer or
    /// fault inactive. Useful for diagnostics + downstream
    /// consumers that prefer a query semantics over the
    /// out-parameter dispatch.
    [[nodiscard]] Scalar density_multiplier_at(
        Scalar t_now_s, Scalar altitude_m) const noexcept {
        if (!std::isfinite(altitude_m)) return Scalar{1.0};
        if (!is_active(t_now_s)) return Scalar{1.0};
        if (altitude_m < cfg_.transition_altitude_m) return Scalar{1.0};
        return cfg_.density_multiplier;
    }

    void reset() noexcept override { /* stateless — no per-trial state */ }

    [[nodiscard]] bool is_active(double t_now_s) const noexcept override {
        // NaN-safe (Rule #12): `NaN >= X` evaluates false in IEEE
        // 754, so a poisoned `t_now_s` short-circuits to "inactive".
        if (!std::isfinite(t_now_s)) return false;
        if (t_now_s < cfg_.t_start_s) return false;
        if (t_now_s > cfg_.t_start_s + cfg_.duration_s) return false;
        return true;
    }

    [[nodiscard]] std::string_view name() const noexcept override {
        return "thermal_layer";
    }
    [[nodiscard]] std::string describe() const override {
        std::ostringstream os;
        os << "I.2 thermal_layer — transition_altitude_m="
           << cfg_.transition_altitude_m << " density_multiplier="
           << cfg_.density_multiplier << " window=[" << cfg_.t_start_s << ", "
           << (cfg_.t_start_s + cfg_.duration_s) << "]s (duration_s="
           << cfg_.duration_s << ")";
        return os.str();
    }

    [[nodiscard]] const ThermalLayerFault& cfg() const noexcept { return cfg_; }

private:
    ThermalLayerFault cfg_;
};

}  // namespace jihad::sim::fault_injection::environment_faults
