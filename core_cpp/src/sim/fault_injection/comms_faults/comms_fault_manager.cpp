// SPDX-License-Identifier: Apache-2.0
// @req SR-FAULT-INJECTOR-COMMS-MANAGER-001
// CATEGORY: design_only
//
// core_cpp/src/sim/fault_injection/comms_faults/comms_fault_manager.cpp
//
// J-FAULT.7.0 (Phase 7 foundation, 2026-06-07) — out-of-line bodies for
// the CommsFaultManager dispatcher. Mirrors `engine_fault_manager.cpp`
// (for the RNG-seed derivation) + `fcs_fault_manager.cpp` (for the
// construction + per-injector lifecycle).
//
// Register in core_cpp/CMakeLists.txt line ~193 (next to
// engine_fault_manager.cpp + fcs_fault_manager.cpp); register test in
// core_cpp/tests/CMakeLists.txt line ~1196 (next to
// test_fcs_fault_injection). Parent session merges both CMakeLists
// edits.

#include "jihad/sim/fault_injection/comms_faults/comms_fault_manager.hpp"

#include <cmath>
#include <cstdint>

namespace jihad::sim::fault_injection::comms_faults {

namespace {

// Derive a deterministic 64-bit seed from a configuration. We hash
// each armed injector's `t_start_s` (cast to microseconds) with a
// per-fault salt so two configs that differ only in `t_start_s`
// produce distinct seeds, while two configs with identical
// `t_start_s` produce identical seeds (Rule #20 — reproducibility).
//
// Constant 0x9E3779B97F4A7C15ull is the 64-bit golden-ratio hash
// constant (Knuth, TAOCP §3.5), reused by SplitMix64. The resulting
// seed is mixed once more via SplitMix64 to break linearity against
// close `t_start_s` values.
//
// 64-bit "tagged" fault id constants — the hex spells out the fault
// nickname using A-F + 0-9 so each injector contributes a unique
// salt to the deterministic seed mixer below.
constexpr std::uint64_t kFaultIdCanBusDrop =
    0xCABBC0D207ull;  // "CABBC0D207" ≈ CAN BUS COD[E] 07
constexpr std::uint64_t kFaultIdUartCorruption =
    0xCD27C022ull;  // "CD27C022" ≈ UART CORR[UPT]
constexpr std::uint64_t kFaultIdTelemetryLoss =
    0x7E1E10551Eull;  // "7E1E10551E" ≈ TELE LOSS
constexpr std::uint64_t kFaultIdGpsSpoofing =
    0x65505900Full;  // "65505900F" ≈ GSPS SPOOF
constexpr std::uint64_t kFaultIdGpsJamming =
    0x65573A11Eull;  // "65573A11E" ≈ GS JAM
constexpr std::uint64_t kGoldenRatio = 0x9E3779B97F4A7C15ull;

std::uint64_t splitmix64(std::uint64_t x) noexcept {
    x ^= x >> 30;
    x *= 0xBF58476D1CE4E5B9ull;
    x ^= x >> 27;
    x *= 0x94D049BB133111EBull;
    x ^= x >> 31;
    return x;
}

std::uint64_t seed_from_config(const CommsFaultConfig& cfg) noexcept {
    std::uint64_t seed = kGoldenRatio;
    if (cfg.can_bus_drop.has_value()) {
        const auto& f = *cfg.can_bus_drop;
        const Scalar t_safe = std::isfinite(f.t_start_s) ? f.t_start_s : 0.0;
        const auto micros = static_cast<std::uint64_t>(t_safe * 1.0e6);
        seed ^= splitmix64(micros ^ kFaultIdCanBusDrop);
    }
    if (cfg.uart_corruption.has_value()) {
        const auto& f = *cfg.uart_corruption;
        const Scalar t_safe = std::isfinite(f.t_start_s) ? f.t_start_s : 0.0;
        const auto micros = static_cast<std::uint64_t>(t_safe * 1.0e6);
        seed ^= splitmix64(micros ^ kFaultIdUartCorruption);
    }
    if (cfg.telemetry_loss.has_value()) {
        const auto& f = *cfg.telemetry_loss;
        const Scalar t_safe = std::isfinite(f.t_start_s) ? f.t_start_s : 0.0;
        const auto micros = static_cast<std::uint64_t>(t_safe * 1.0e6);
        seed ^= splitmix64(micros ^ kFaultIdTelemetryLoss);
    }
    if (cfg.gps_spoofing.has_value()) {
        const auto& f = *cfg.gps_spoofing;
        const Scalar t_safe = std::isfinite(f.t_start_s) ? f.t_start_s : 0.0;
        const auto micros = static_cast<std::uint64_t>(t_safe * 1.0e6);
        seed ^= splitmix64(micros ^ kFaultIdGpsSpoofing);
    }
    if (cfg.gps_jamming.has_value()) {
        const auto& f = *cfg.gps_jamming;
        const Scalar t_safe = std::isfinite(f.t_start_s) ? f.t_start_s : 0.0;
        const auto micros = static_cast<std::uint64_t>(t_safe * 1.0e6);
        seed ^= splitmix64(micros ^ kFaultIdGpsJamming);
    }
    // Guarantee a non-zero seed (mt19937_64 accepts 0 but it produces
    // a degenerate first cycle; mix in the golden ratio if the inputs
    // happen to cancel out).
    if (seed == 0) seed = kGoldenRatio;
    return seed;
}

}  // namespace

CommsFaultManager::CommsFaultManager(const CommsFaultConfig& cfg)
    : original_seed_(seed_from_config(cfg)), rng_(original_seed_) {
    if (cfg.can_bus_drop.has_value()) {
        can_bus_drop_ =
            std::make_unique<CanBusDropFaultInjector>(*cfg.can_bus_drop);
    }
    if (cfg.uart_corruption.has_value()) {
        uart_corruption_ = std::make_unique<UartCorruptionFaultInjector>(
            *cfg.uart_corruption);
    }
    if (cfg.telemetry_loss.has_value()) {
        telemetry_loss_ =
            std::make_unique<TelemetryLossFaultInjector>(*cfg.telemetry_loss);
    }
    if (cfg.gps_spoofing.has_value()) {
        gps_spoofing_ =
            std::make_unique<GpsSpoofingFaultInjector>(*cfg.gps_spoofing);
    }
    if (cfg.gps_jamming.has_value()) {
        gps_jamming_ =
            std::make_unique<GpsJammingFaultInjector>(*cfg.gps_jamming);
    }
}

CommsFaultManager::~CommsFaultManager() = default;

void CommsFaultManager::step(Scalar t_now_s) noexcept {
    // F.1 / F.3 / F.5 — window-based predicates. The dispatch return
    // value is consumed by the query accessors (`is_can_bus_down`
    // etc.) on demand; calling `apply_window` here advances no
    // state (the injectors are stateless on the window dimension —
    // the per-call window-membership test is the source of truth).
    // We still call the dispatch method for symmetry with the FCS +
    // engine manager structures + future-proofing (when a window
    // injector grows internal state, this call site already wires
    // the per-tick advance).
    if (can_bus_drop_) {
        (void)can_bus_drop_->apply_window(t_now_s);
    }
    if (telemetry_loss_) {
        (void)telemetry_loss_->apply_window(t_now_s);
    }
    if (gps_jamming_) {
        (void)gps_jamming_->apply_window(t_now_s);
    }

    // F.2 — probabilistic dispatch. The injector internally
    // short-circuits BEFORE drawing from rng when `!is_active(t)`
    // (Rule #30 + Rule #20 — a stray draw would advance the global
    // RNG state and desynchronise every later sample). The injector
    // advances `corruption_count_` internally when the draw fires;
    // the manager exposes the count via the const accessor.
    if (uart_corruption_) {
        (void)uart_corruption_->apply_corruption(t_now_s, rng_);
    }

    // F.4 — vector-output dispatch. NOT called here because the
    // out-parameter is supplied by the caller (the navigation
    // backend's GPS-update path). Dispatched on demand via
    // `gps_position_offset_ned(t, out)`.
}

void CommsFaultManager::reset() noexcept {
    // Reset every injector. F.1 / F.3 / F.5 are stateless (no-op
    // reset), F.4 is stateless, F.2 clears its corruption counter.
    if (can_bus_drop_) can_bus_drop_->reset();
    if (uart_corruption_) uart_corruption_->reset();
    if (telemetry_loss_) telemetry_loss_->reset();
    if (gps_spoofing_) gps_spoofing_->reset();
    if (gps_jamming_) gps_jamming_->reset();

    // Re-seed the RNG to its original deterministic seed so the next
    // Monte Carlo trial replays the SAME corruption sequence as the
    // first (Rule #20 — without re-seeding, trial-N RNG state would
    // depend on how long trial-N-1 ran, leaking history across
    // trials).
    rng_.seed(original_seed_);
}

}  // namespace jihad::sim::fault_injection::comms_faults
