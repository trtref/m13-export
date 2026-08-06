// SPDX-License-Identifier: Apache-2.0
// @req SR-FAULT-INJECTOR-COMMS-MANAGER-001
// CATEGORY: design_only
//
// jihad/sim/fault_injection/comms_faults/comms_fault_manager.hpp
//
// J-FAULT.7.0 (Phase 7 foundation, 2026-06-07) — bridge dispatcher
// for the 5 communications fault injectors (F.1 can_bus_drop, F.2
// uart_corruption, F.3 telemetry_loss, F.4 gps_spoofing, F.5
// gps_jamming).
//
// Mirrors the Phase 9 `FcsFaultManager` structurally (Rule #23): the
// Simulator owns a `unique_ptr<CommsFaultManager>` (null when no
// faults configured ⇒ Rule #20 bit-exact baseline), constructs it
// AFTER `set_comms_fault_config` is called, then queries it per-tick
// at distinct hook points:
//
//   1. `step(t)` — Per-tick dispatch. Calls `apply_*` on every armed
//      injector to update internal state + counters. Owns the
//      deterministic RNG that F.2 uart_corruption consumes.
//
//   2. `is_can_bus_down(t)` / `is_telemetry_down(t)` /
//      `is_gps_jammed(t)` — Const query accessors the downstream
//      subsystems read. They DO NOT advance state; they re-evaluate
//      the window predicate per call so multiple consumers per tick
//      get a consistent answer.
//
//   3. `gps_position_offset_ned(t, out_delta_ned)` — F.4 dispatch.
//      Writes the spoofing delta into the out-parameter when armed;
//      returns true if the delta was written. The downstream
//      navigation backend adds this to the true GPS reading before
//      the EKF update.
//
//   4. `reset()` — Re-init every injector + clear UART corruption
//      counter + re-seed RNG to `original_seed_` for Monte Carlo
//      trial independence (Rule #20).
//
// RNG ownership (Rule #20)
// ────────────────────────
//
// The manager owns its own `std::mt19937_64 rng_` seeded
// deterministically from the cfg fields (XOR-fold of each armed
// injector's `t_start_s` cast to μs with a per-fault id salt —
// same pattern as `EngineFaultManager::seed_from_config`). UART
// corruption is the ONLY RNG consumer today; F.1, F.3, F.4, F.5
// are deterministic given (cfg, t) and never touch the RNG.
//
// The seed is mixed once more via SplitMix64 to break linearity
// against close `t_start_s` values. Two configs with the same
// `t_start_s` produce the same RNG sequence; two configs that
// differ only in `t_start_s` produce distinct sequences (Rule #20
// reproducibility).
//
// Lifecycle
// ─────────
//
//   * Constructed at sim setup when `cfg.any()` returns true.
//   * `step(t)` is called by the Simulator once per tick (forwarded
//     `t_now_s` from the runner).
//   * `reset()` is called between Monte Carlo trials to clear
//     per-injector state (UART corruption counter) + re-seed RNG +
//     restore window predicates to their fresh state. Without
//     `reset()` the trial-N RNG state would depend on trial-N-1
//     history (Rule #20 violation).
//   * Lives as `unique_ptr<CommsFaultManager>` on the Simulator;
//     destroyed at sim teardown.
//
// Rule compliance
// ───────────────
//
//   * Rule #6  — every member injector is design_only; this manager
//     transitively design_only (the Simulator's `unique_ptr<>` is
//     forward-declared in the flight header).
//   * Rule #20 — `step(t)` is deterministic given the same (t, cfg)
//     inputs because the RNG is owned + seeded from the cfg.
//   * Rule #23 — single source for "dispatch all comms faults this
//     tick"; no per-injector code duplicated in the Simulator.
//   * Rule #30 — every dispatch method is a no-op when the
//     underlying injector is inactive.

#pragma once

#include "jihad/common/types.hpp"
#include "jihad/sim/fault_injection/comms_faults/can_bus_drop_fault_injector.hpp"
#include "jihad/sim/fault_injection/comms_faults/gps_jamming_fault_injector.hpp"
#include "jihad/sim/fault_injection/comms_faults/gps_spoofing_fault_injector.hpp"
#include "jihad/sim/fault_injection/comms_faults/telemetry_loss_fault_injector.hpp"
#include "jihad/sim/fault_injection/comms_faults/uart_corruption_fault_injector.hpp"

#include <cstdint>
#include <memory>
#include <optional>
#include <random>

namespace jihad::sim::fault_injection::comms_faults {

// ── CommsFaultConfig (design_only POD) ──────────────────────────────
struct CommsFaultConfig {
    /// F.1 can_bus_drop (J-FAULT.7.1) — CAN bus packet loss for a
    /// defined window. Pattern A — window-based dispatch via
    /// `apply_window`.
    std::optional<CanBusDropFault> can_bus_drop;

    /// F.2 uart_corruption (J-FAULT.7.2) — probabilistic UART bit-flip
    /// events. Pattern B — RNG-based dispatch via `apply_corruption`.
    std::optional<UartCorruptionFault> uart_corruption;

    /// F.3 telemetry_loss (J-FAULT.7.3) — ground-link downlink packet
    /// loss for a window. Pattern A — window-based dispatch.
    std::optional<TelemetryLossFault> telemetry_loss;

    /// F.4 gps_spoofing (J-FAULT.7.4) — GPS coordinates perturbed by
    /// a chosen NED-frame offset. Pattern C — vector-output dispatch
    /// via `apply_position_offset`.
    std::optional<GpsSpoofingFault> gps_spoofing;

    /// F.5 gps_jamming (J-FAULT.7.5) — GPS signal-blocking for a
    /// window. Pattern A — window-based dispatch (binary today;
    /// progressive degradation reserved for wider sweep).
    std::optional<GpsJammingFault> gps_jamming;

    /// True if any fault is configured. Caller can skip manager
    /// construction entirely when this is false (saves one
    /// `unique_ptr` allocation + every per-tick `step()`
    /// early-return cost on the no-fault hot path).
    [[nodiscard]] bool any() const noexcept {
        return can_bus_drop.has_value() || uart_corruption.has_value() ||
               telemetry_loss.has_value() || gps_spoofing.has_value() ||
               gps_jamming.has_value();
    }
};

// ── CommsFaultManager ───────────────────────────────────────────────
class CommsFaultManager {
public:
    explicit CommsFaultManager(const CommsFaultConfig& cfg);
    ~CommsFaultManager();

    // Non-copyable, non-movable — same rationale as
    // EngineFaultManager / FcsFaultManager.
    CommsFaultManager(const CommsFaultManager&) = delete;
    CommsFaultManager& operator=(const CommsFaultManager&) = delete;
    CommsFaultManager(CommsFaultManager&&) = delete;
    CommsFaultManager& operator=(CommsFaultManager&&) = delete;

    /// Per-tick dispatch. Calls `apply_window` on the window-based
    /// injectors (F.1 / F.3 / F.5) AND `apply_corruption(t, rng)` on
    /// the probabilistic injector (F.2) to advance the corruption
    /// counter. F.4 (`apply_position_offset`) is dispatched on demand
    /// via `gps_position_offset_ned(t, out)` because the caller
    /// supplies the out-parameter.
    ///
    /// The injector internally guards on `is_active(t_now_s)`, so
    /// this is cheap when no fault has activated yet.
    void step(Scalar t_now_s) noexcept;

    /// F.1 query accessor — downstream CAN-routed subsystem reads
    /// this to decide whether to drop the frame this tick.
    [[nodiscard]] bool is_can_bus_down(Scalar t_now_s) const noexcept {
        return can_bus_drop_ && can_bus_drop_->is_can_bus_down(t_now_s);
    }

    /// F.3 query accessor — WS relay + REST telemetry endpoint read
    /// this to decide whether to suppress the outbound frame.
    [[nodiscard]] bool is_telemetry_down(Scalar t_now_s) const noexcept {
        return telemetry_loss_ && telemetry_loss_->is_telemetry_down(t_now_s);
    }

    /// F.3 channel accessor — downstream consumers read this when
    /// `is_telemetry_down(t)` returns true to decide which channel
    /// to suppress (Rest / Ws / Both). Returns `Both` when no
    /// telemetry_loss fault is armed (safe default — suppress all).
    [[nodiscard]] TelemetryChannel telemetry_channel() const noexcept {
        return telemetry_loss_ ? telemetry_loss_->channel()
                               : TelemetryChannel::Both;
    }

    /// F.5 query accessor — navigation backend's GPS update reads
    /// this to decide whether to skip the measurement this tick.
    [[nodiscard]] bool is_gps_jammed(Scalar t_now_s) const noexcept {
        return gps_jamming_ && gps_jamming_->is_gps_jammed(t_now_s);
    }

    /// F.4 on-demand dispatch — writes the GPS spoofing delta into
    /// the out-parameter when F.4 is armed AND in window; returns
    /// true if the delta was written. The caller (navigation
    /// backend's GPS update path) adds the delta to the true GPS
    /// reading before the EKF update.
    ///
    /// When F.4 is not configured OR inactive: returns false and
    /// leaves `out_delta_ned` UNTOUCHED so the caller's accumulator
    /// pattern works cleanly.
    [[nodiscard]] bool gps_position_offset_ned(
        Scalar t_now_s, jihad::Vector3& out_delta_ned) noexcept {
        if (!gps_spoofing_) return false;
        return gps_spoofing_->apply_position_offset(t_now_s, out_delta_ned);
    }

    /// Reset all injectors between Monte Carlo trials. Clears the
    /// UART corruption counter + re-seeds RNG to `original_seed_`
    /// (Rule #20 — without re-seeding, trial-N RNG state would
    /// depend on how long trial-N-1 ran, leaking history across
    /// trials).
    void reset() noexcept;

    /// The deterministic seed derived from the cfg. Useful for
    /// diagnostics + parity tests.
    [[nodiscard]] std::uint64_t seed() const noexcept { return original_seed_; }

    // Const accessors for diagnostics + tests (mirror of the FCS +
    // engine managers).
    [[nodiscard]] const CanBusDropFaultInjector* can_bus_drop() const noexcept {
        return can_bus_drop_.get();
    }
    [[nodiscard]] const UartCorruptionFaultInjector* uart_corruption()
        const noexcept {
        return uart_corruption_.get();
    }
    [[nodiscard]] const TelemetryLossFaultInjector* telemetry_loss()
        const noexcept {
        return telemetry_loss_.get();
    }
    [[nodiscard]] const GpsSpoofingFaultInjector* gps_spoofing() const noexcept {
        return gps_spoofing_.get();
    }
    [[nodiscard]] const GpsJammingFaultInjector* gps_jamming() const noexcept {
        return gps_jamming_.get();
    }

private:
    std::unique_ptr<CanBusDropFaultInjector> can_bus_drop_;
    std::unique_ptr<UartCorruptionFaultInjector> uart_corruption_;
    std::unique_ptr<TelemetryLossFaultInjector> telemetry_loss_;
    std::unique_ptr<GpsSpoofingFaultInjector> gps_spoofing_;
    std::unique_ptr<GpsJammingFaultInjector> gps_jamming_;
    std::uint64_t original_seed_ = 0;
    std::mt19937_64 rng_;
};

}  // namespace jihad::sim::fault_injection::comms_faults
