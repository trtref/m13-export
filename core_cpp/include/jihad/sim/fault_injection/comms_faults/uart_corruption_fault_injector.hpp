// SPDX-License-Identifier: Apache-2.0
// @req SR-FAULT-INJECTOR-COMMS-UART-001
// CATEGORY: design_only
//
// jihad/sim/fault_injection/comms_faults/uart_corruption_fault_injector.hpp
//
// F.2 uart_corruption — J-FAULT.7.2 (Phase 7, 2026-06-07).
//
// Simulates UART bit-flip / corruption events on an operator-chosen
// UART id with a per-tick probability `corruption_prob`. During the
// `[t_start_s, t_end_s]` window the injector draws one uniform sample
// per call; if `sample < corruption_prob` the corruption fires for
// this tick and a per-injector counter advances.
//
// Observable behaviour (this layer):
//   * `apply_corruption(t, rng)` returns true with probability
//     `corruption_prob` per tick while armed, false otherwise.
//   * `corruption_count()` exposes the cumulative count for tests
//     (verify the empirical rate after N ticks matches the configured
//     probability within Monte Carlo bounds).
//
// HONEST SCOPE NOTE (Rule #36):
//   * The host simulator does NOT actually flip bits in a UART frame;
//     it sets a per-tick flag that the downstream UART-routed
//     subsystem reads. Today the flag is exposed via the counter;
//     wiring it into the actual UART telemetry frame corruption path
//     (mangle the next outbound MAVLink / structured-log frame) is
//     the wider sweep tracked in MOCK_DEBT.
//
// Rule compliance:
//   * Rule #12 — isfinite-guards t_now_s + ctor envelope clamp.
//   * Rule #13 — defensive ctor clamps document loud; the operator
//     validator (Pydantic `_FaultUartCorruption`) is the primary gate.
//   * Rule #20 — RNG by reference (caller-owned). The manager seeds
//     it deterministically from `t_start_s` so two runs with the
//     same cfg produce bit-identical corruption sequences.
//   * Rule #30 — apply_corruption is a no-op AND does NOT draw from
//     rng when inactive (early-return BEFORE the dist(rng) call).

#pragma once

#include "jihad/common/assert.hpp"
#include "jihad/common/types.hpp"
#include "jihad/sim/fault_injection/comms_faults/i_comms_fault_injector.hpp"

#include <cmath>
#include <cstdint>
#include <random>
#include <sstream>
#include <string>
#include <string_view>

namespace jihad::sim::fault_injection::comms_faults {

/// POD config (operator-supplied).
struct UartCorruptionFault {
    /// Window start (s, ≥ 0).
    Scalar t_start_s = 0.0;
    /// Window end (s, ≥ 0). Sentinel `0.0` ⇒ persistent.
    Scalar t_end_s = 0.0;
    /// UART id [0, 8]. Typical vehicle has 3-6 UARTs (telemetry /
    /// debug / GPS / IMU bridge). Clamped to [0, 8] in the Pydantic
    /// boundary.
    int uart_id = 0;
    /// Per-tick corruption probability [0.0, 1.0]. A value of 0.01
    /// means ~1% of ticks during the window will fire a corruption
    /// event. Tests can verify the empirical rate via the
    /// `corruption_count()` accessor.
    Scalar corruption_prob = 0.01;
};

class UartCorruptionFaultInjector final : public ICommsFaultInjector {
public:
    explicit UartCorruptionFaultInjector(const UartCorruptionFault& cfg) noexcept
        : cfg_(cfg) {
        // Holzmann Rule 5 inline assertions (Rule #12).
        JIHAD_ASSERT(cfg_.t_start_s >= 0.0);
        JIHAD_ASSERT(cfg_.t_end_s >= 0.0);
        JIHAD_ASSERT(cfg_.t_end_s == 0.0 || cfg_.t_end_s >= cfg_.t_start_s);
        JIHAD_ASSERT(cfg_.uart_id >= 0 && cfg_.uart_id <= 8);
        JIHAD_ASSERT(cfg_.corruption_prob >= 0.0 &&
                     cfg_.corruption_prob <= 1.0);
    }

    [[nodiscard]] bool apply_corruption(Scalar t_now_s,
                                         std::mt19937_64& rng) noexcept override {
        // Rule #30 Liskov: no-op when inactive. CRITICAL — must short
        // circuit BEFORE drawing from rng (a stray draw would advance
        // the global RNG state and silently desynchronise every later
        // sample — same hazard as the engine combustion_instability
        // injector).
        if (!is_active(t_now_s)) return false;

        // Skip the RNG draw entirely when probability is 0 (no
        // possible fire). This also covers the degenerate case where
        // the operator authored a zero-probability fault — bit-exact
        // baseline with the rng-not-touched path.
        if (cfg_.corruption_prob <= 0.0) return false;

        // Uniform [0, 1) draw — construct fresh each call (no
        // stateful cache like Box-Muller).
        std::uniform_real_distribution<Scalar> dist(Scalar{0.0}, Scalar{1.0});
        const Scalar sample = dist(rng);
        const bool fired = sample < cfg_.corruption_prob;
        if (fired) {
            ++corruption_count_;
        }
        return fired;
    }

    /// Cumulative count of corruption events fired since construction
    /// or last `reset()`. Tests verify `count / N_ticks ≈
    /// corruption_prob` within Monte Carlo bounds.
    [[nodiscard]] std::uint64_t corruption_count() const noexcept {
        return corruption_count_;
    }

    void reset() noexcept override { corruption_count_ = 0; }

    [[nodiscard]] bool is_active(double t_now_s) const noexcept override {
        if (!std::isfinite(t_now_s)) return false;
        if (t_now_s < cfg_.t_start_s) return false;
        if (cfg_.t_end_s > 0.0 && t_now_s > cfg_.t_end_s) return false;
        return true;
    }

    [[nodiscard]] std::string_view name() const noexcept override {
        return "uart_corruption";
    }
    [[nodiscard]] std::string describe() const override {
        std::ostringstream os;
        os << "F.2 uart_corruption — uart_id=" << cfg_.uart_id
           << " prob=" << cfg_.corruption_prob
           << " window=[" << cfg_.t_start_s << ", "
           << (cfg_.t_end_s > 0.0 ? std::to_string(cfg_.t_end_s) : "persistent")
           << "]s";
        return os.str();
    }

    [[nodiscard]] const UartCorruptionFault& cfg() const noexcept {
        return cfg_;
    }

private:
    UartCorruptionFault cfg_;
    std::uint64_t corruption_count_ = 0;
};

}  // namespace jihad::sim::fault_injection::comms_faults
