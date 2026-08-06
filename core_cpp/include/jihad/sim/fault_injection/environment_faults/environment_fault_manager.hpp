// SPDX-License-Identifier: Apache-2.0
// @req SR-FAULT-INJECTOR-ENV-MANAGER-001
// CATEGORY: design_only
//
// jihad/sim/fault_injection/environment_faults/environment_fault_manager.hpp
//
// J-FAULT.10.0 (Phase 10 foundation, 2026-06-07) — bridge dispatcher
// for the 4 environment fault injectors (I.1 wind_gust, I.2
// thermal_layer, I.3 emi_interference, I.4 solar_flare).
//
// Mirrors the Phase 8 `PowerFaultManager` structurally (Rule #23):
// the Simulator owns a `unique_ptr<EnvironmentFaultManager>` (null
// when no faults configured ⇒ Rule #20 bit-exact baseline),
// constructs it AFTER `set_environment_fault_config` is called, then
// queries it per-tick at distinct hook points:
//
//   1. `step(t)` — Per-tick dispatch. Today mostly a no-op + future
//      hook: every environment injector is window-based + stateless
//      on its mechanism, so the per-tick advance is the windowed
//      query the consumer issues on demand. `step(t)` exists for
//      symmetry with the other 6 managers + future-proofing (when
//      a future environment injector grows internal state, this
//      call site already wires the per-tick advance).
//
//   2. `wind_perturbation_ned(t, out_delta_ned)` — I.1 on-demand
//      dispatch. Writes the gust vector additively into the
//      out-parameter when armed; returns true if the delta was
//      written. The downstream aero code (the wider sweep wires
//      this into `AerodynamicsModel`'s wind input) seeds the
//      out-parameter with whatever nominal wind is in play, then
//      passes it here to layer the gust on top.
//
//   3. `density_multiplier(t, altitude_m)` — I.2 query accessor.
//      Returns the multiplier (1.0 when not in the layer or fault
//      inactive). The downstream atmosphere code reads this and
//      multiplies the nominal ISA density.
//
//   4. `is_sensor_jammed(t, channel)` — I.3 query accessor. Returns
//      false if not active OR channel mismatch.
//
//   5. `is_solar_event_active(t)` + `solar_severity(t)` — I.4
//      query accessors. The severity is 0.0 when no event is
//      configured or the event is inactive; otherwise the
//      operator-chosen severity (static across the window today).
//
//   6. `reset()` — Re-init every injector for Monte Carlo trial
//      independence (Rule #20). The 4 environment injectors are all
//      stateless today; reset() is a no-op on each. The contract is
//      honoured so future stateful environment injectors plug in
//      cleanly without a manager change.
//
// DETERMINISM CONTRACT (Rule #20):
//   * NONE of the 4 environment injectors uses an RNG. Every
//     perturbation is a closed-form time-keyed function (window
//     predicate, additive gust vector, scalar threshold step,
//     severity scalar). The manager therefore does NOT own an
//     `std::mt19937_64` — `seed()` returns 0 as a documented
//     zero-RNG marker (see `seed()` docstring below). Mirrors the
//     Phase 8 `PowerFaultManager::seed()` semantics.
//
// Why a manager class (Rule #6 design)
// ────────────────────────────────────
//
// The Simulator is flight_essential — its header MUST NOT depend
// on design_only fault headers. The manager isolates the fault
// state + dispatch in design_only territory; the Simulator only
// sees an opaque `set_environment_fault_config` setter + a few
// query methods that hide the dispatch detail.
//
// Lifecycle
// ─────────
//
//   * Constructed at sim setup when `cfg.any()` returns true.
//   * `step(t)` is called by the Simulator once per tick (forwarded
//     `t_now_s` from the runner). Today mostly a no-op but kept
//     for future stateful injectors.
//   * `reset()` is called between Monte Carlo trials to clear
//     per-injector state. No-op today (all 4 stateless) but
//     honoured for future plug-in.
//   * Lives as `unique_ptr<EnvironmentFaultManager>` on the
//     Simulator; destroyed at sim teardown.
//
// Rule compliance
// ───────────────
//
//   * Rule #6  — every member injector is design_only; this manager
//     transitively design_only (the Simulator's `unique_ptr<>` is
//     forward-declared in the flight header).
//   * Rule #20 — deterministic given the same (t, cfg) inputs; NO
//     RNG anywhere in the dispatch.
//   * Rule #23 — single source for "dispatch all environment faults
//     this tick"; no per-injector code duplicated in the Simulator.
//   * Rule #30 — every dispatch method is a no-op when the
//     underlying injector is inactive (the injector itself returns
//     false / 1.0 in that case; we never trust the manager to know
//     which window is open).

#pragma once

#include "jihad/common/types.hpp"
#include "jihad/sim/fault_injection/environment_faults/emi_interference_fault_injector.hpp"
#include "jihad/sim/fault_injection/environment_faults/solar_flare_fault_injector.hpp"
#include "jihad/sim/fault_injection/environment_faults/thermal_layer_fault_injector.hpp"
#include "jihad/sim/fault_injection/environment_faults/wind_gust_fault_injector.hpp"

#include <cstdint>
#include <memory>
#include <optional>

namespace jihad::sim::fault_injection::environment_faults {

// ── EnvironmentFaultConfig (design_only POD) ────────────────────────
struct EnvironmentFaultConfig {
    /// I.1 wind_gust (J-FAULT.10.1) — Sudden NED-frame wind step
    /// for a `duration_s`-long window. Pattern: vector additive
    /// perturbation via `apply_wind_perturbation`.
    std::optional<WindGustFault> wind_gust;

    /// I.2 thermal_layer (J-FAULT.10.2) — Density multiplier above
    /// a transition altitude for a `duration_s`-long window.
    /// Pattern: scalar threshold step via
    /// `apply_density_perturbation`.
    std::optional<ThermalLayerFault> thermal_layer;

    /// I.3 emi_interference (J-FAULT.10.3) — Broadband EMI noise
    /// floor on a chosen sensor channel for a `[t_start_s, t_end_s]`
    /// window. Pattern: window-membership predicate via
    /// `apply_window`.
    std::optional<EmiInterferenceFault> emi_interference;

    /// I.4 solar_flare (J-FAULT.10.4) — Sustained solar storm event
    /// for a `duration_s`-long window. Pattern: window-membership
    /// predicate + severity scalar via `apply_window` +
    /// `current_storm_severity` accessor.
    std::optional<SolarFlareFault> solar_flare;

    /// True if any fault is configured. Caller can skip manager
    /// construction entirely when this is false (saves one
    /// `unique_ptr` allocation + every per-tick `step()`
    /// early-return cost on the no-fault hot path).
    [[nodiscard]] bool any() const noexcept {
        return wind_gust.has_value() || thermal_layer.has_value() ||
               emi_interference.has_value() || solar_flare.has_value();
    }
};

// ── EnvironmentFaultManager ─────────────────────────────────────────
class EnvironmentFaultManager {
public:
    explicit EnvironmentFaultManager(const EnvironmentFaultConfig& cfg);
    ~EnvironmentFaultManager();

    // Non-copyable, non-movable — same rationale as
    // PowerFaultManager / CommsFaultManager.
    EnvironmentFaultManager(const EnvironmentFaultManager&) = delete;
    EnvironmentFaultManager& operator=(const EnvironmentFaultManager&) = delete;
    EnvironmentFaultManager(EnvironmentFaultManager&&) = delete;
    EnvironmentFaultManager& operator=(EnvironmentFaultManager&&) = delete;

    /// Per-tick dispatch. Today mostly a no-op + future hook: every
    /// environment injector is window-based + stateless on its
    /// mechanism, so the per-tick advance is the windowed query the
    /// consumer issues on demand. The method calls `apply_window`
    /// on the window-based injectors (I.3 + I.4) for symmetry with
    /// the other 6 managers — the return value is discarded.
    ///
    /// Each injector internally guards on `is_active(t_now_s)` so
    /// pre-window calls are cheap no-ops.
    void step(Scalar t_now_s) noexcept;

    /// I.1 on-demand dispatch — writes the gust vector additively
    /// into `out_delta_ned` when I.1 is armed AND in window;
    /// returns true if the delta was written. The caller (aero
    /// code's wind input) seeds the out-parameter with whatever
    /// nominal wind is in play, then passes it here to layer the
    /// gust on top.
    ///
    /// When I.1 is not configured OR inactive: returns false and
    /// leaves `out_delta_ned` UNTOUCHED so the caller's accumulator
    /// pattern works cleanly.
    [[nodiscard]] bool wind_perturbation_ned(
        Scalar t_now_s, jihad::Vector3& out_delta_ned) noexcept {
        if (!wind_gust_) return false;
        return wind_gust_->apply_wind_perturbation(t_now_s, out_delta_ned);
    }

    /// I.2 query accessor — returns the density multiplier for the
    /// given (time, altitude). Returns 1.0 (nominal) when I.2 is
    /// not configured OR inactive OR below the transition altitude.
    /// The downstream atmosphere code multiplies the nominal ISA
    /// density by this scalar.
    [[nodiscard]] Scalar density_multiplier(
        Scalar t_now_s, Scalar altitude_m) const noexcept {
        if (!thermal_layer_) return Scalar{1.0};
        return thermal_layer_->density_multiplier_at(t_now_s, altitude_m);
    }

    /// I.3 query accessor — downstream sensor read paths consume
    /// this to decide whether to inflate their noise σ this tick.
    /// Returns false when I.3 is not configured OR inactive OR the
    /// channel does not match.
    [[nodiscard]] bool is_sensor_jammed(
        Scalar t_now_s, SensorChannel channel) const noexcept {
        if (!emi_interference_) return false;
        return emi_interference_->is_sensor_jammed(t_now_s, channel);
    }

    /// I.4 query accessor — true when a solar event is active this
    /// tick. Downstream sensor read paths consume this hook to
    /// decide whether to apply the severity multiplier.
    [[nodiscard]] bool is_solar_event_active(Scalar t_now_s) const noexcept {
        if (!solar_flare_) return false;
        return solar_flare_->is_solar_event_active(t_now_s);
    }

    /// I.4 query accessor — the current solar storm severity
    /// (dimensionless ∈ [0.0, 1.0]). Returns 0.0 (no storm) when
    /// I.4 is not configured OR the storm is inactive this tick.
    /// Otherwise returns the operator-chosen severity (static
    /// across the window today).
    [[nodiscard]] Scalar solar_severity(Scalar t_now_s) const noexcept {
        if (!solar_flare_) return Scalar{0.0};
        if (!solar_flare_->is_solar_event_active(t_now_s)) return Scalar{0.0};
        return solar_flare_->current_storm_severity();
    }

    /// Reset all injectors between Monte Carlo trials. No-op today
    /// (all 4 environment injectors are stateless) but honoured for
    /// future stateful plug-ins. Rule #20 requirement.
    void reset() noexcept;

    /// Deterministic-RNG seed contract — environment injectors use
    /// NO RNG (every perturbation is a closed-form time-keyed
    /// function: window predicate / additive vector / scalar
    /// threshold step / severity scalar). Returns 0 as the
    /// documented "no RNG used" marker. Mirrors the API exposed by
    /// `PowerFaultManager::seed()` so downstream diagnostic code
    /// can treat both managers uniformly when iterating over the
    /// per-category seeds.
    [[nodiscard]] std::uint64_t seed() const noexcept { return 0; }

    // Const accessors for diagnostics + tests (mirror of the FCS +
    // engine + comms + power managers).
    [[nodiscard]] const WindGustFaultInjector* wind_gust() const noexcept {
        return wind_gust_.get();
    }
    [[nodiscard]] std::uint64_t wind_gust_application_count() const noexcept {
        return wind_gust_ ? wind_gust_->application_count() : 0;
    }
    [[nodiscard]] const ThermalLayerFaultInjector* thermal_layer()
        const noexcept {
        return thermal_layer_.get();
    }
    [[nodiscard]] const EmiInterferenceFaultInjector* emi_interference()
        const noexcept {
        return emi_interference_.get();
    }
    [[nodiscard]] const SolarFlareFaultInjector* solar_flare() const noexcept {
        return solar_flare_.get();
    }

private:
    std::unique_ptr<WindGustFaultInjector> wind_gust_;
    std::unique_ptr<ThermalLayerFaultInjector> thermal_layer_;
    std::unique_ptr<EmiInterferenceFaultInjector> emi_interference_;
    std::unique_ptr<SolarFlareFaultInjector> solar_flare_;
};

}  // namespace jihad::sim::fault_injection::environment_faults
