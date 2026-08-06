// SPDX-License-Identifier: Apache-2.0
// @req SR-FAULT-INJECTOR-COMMS-TELEMETRY-001
// CATEGORY: design_only
//
// jihad/sim/fault_injection/comms_faults/telemetry_loss_fault_injector.hpp
//
// F.3 telemetry_loss — J-FAULT.7.3 (Phase 7, 2026-06-07).
//
// Simulates ground-link telemetry downlink packet loss for an
// operator-defined window `[t_start_s, t_end_s]`. Same shape as F.1
// can_bus_drop but targets a different channel: the WS / REST
// telemetry downlink the operator's ground station consumes (NOT the
// on-vehicle CAN bus the FCS uses internally).
//
// Channel selector (operator chooses one):
//   * Rest — block REST telemetry pulls only.
//   * Ws   — block WebSocket streaming only.
//   * Both — block every downlink channel.
//
// Observable behaviour (this layer):
//   * `apply_window(t)` returns true when the downlink is blocked
//     for this tick.
//   * `is_telemetry_down(t)` exposes the same state as a const
//     accessor; the WS relay + REST telemetry endpoint consume this
//     to decide whether to suppress the outbound frame.
//
// HONEST SCOPE NOTE (Rule #36):
//   * The host simulator gates outbound frames via the WS relay
//     `set_telemetry_suppressed()` flag + the FastAPI telemetry
//     endpoint `_is_telemetry_suppressed()` helper (J-FAULT.7.3.
//     WIDER-SWEEP). The channel enum (Rest/Ws/Both) determines which
//     downstream emit path is gated.
//   * On the embedded twin the radio link can be physically jammed
//     or the link-layer can drop frames; the host simulator's flag
//     is a behavioural stand-in.
//
// Rule compliance:
//   * Rule #12 — isfinite-guards t_now_s before activation.
//   * Rule #13 — defensive ctor clamps document loud.
//   * Rule #20 — deterministic: same (cfg, t) ⇒ same activation.
//   * Rule #30 — apply_window returns false when !is_active.

#pragma once

#include "jihad/common/assert.hpp"
#include "jihad/common/types.hpp"
#include "jihad/sim/fault_injection/comms_faults/i_comms_fault_injector.hpp"

#include <cmath>
#include <cstdint>
#include <sstream>
#include <string>
#include <string_view>

namespace jihad::sim::fault_injection::comms_faults {

/// Which telemetry channel to block.
enum class TelemetryChannel : char {
    Rest = 'R',
    Ws = 'W',
    Both = 'B',
};

/// POD config (operator-supplied).
struct TelemetryLossFault {
    /// Window start (s, ≥ 0).
    Scalar t_start_s = 0.0;
    /// Window end (s, ≥ 0). Sentinel `0.0` ⇒ persistent.
    Scalar t_end_s = 0.0;
    /// Which downlink channel to block (default: both — the operator
    /// loses visibility entirely during the window).
    TelemetryChannel channel = TelemetryChannel::Both;
};

class TelemetryLossFaultInjector final : public ICommsFaultInjector {
public:
    explicit TelemetryLossFaultInjector(const TelemetryLossFault& cfg) noexcept
        : cfg_(cfg) {
        // Holzmann Rule 5 inline assertions (Rule #12).
        JIHAD_ASSERT(cfg_.t_start_s >= 0.0);
        JIHAD_ASSERT(cfg_.t_end_s >= 0.0);
        JIHAD_ASSERT(cfg_.t_end_s == 0.0 || cfg_.t_end_s >= cfg_.t_start_s);
    }

    [[nodiscard]] bool apply_window(Scalar t_now_s) noexcept override {
        return is_active(t_now_s);
    }

    /// Const accessor — same predicate as `apply_window` but explicit
    /// `const noexcept`, no side effects. The WS relay + REST
    /// telemetry endpoint read this hook to decide whether to
    /// suppress the outbound frame this tick.
    [[nodiscard]] bool is_telemetry_down(Scalar t_now_s) const noexcept {
        return is_active(t_now_s);
    }

    /// Which channel is blocked (the WS relay reads this when
    /// `is_telemetry_down(t)` returns true to decide whether to
    /// suppress the WS frame, the REST frame, or both).
    [[nodiscard]] TelemetryChannel channel() const noexcept {
        return cfg_.channel;
    }

    void reset() noexcept override { /* stateless — no per-trial state */ }

    [[nodiscard]] bool is_active(double t_now_s) const noexcept override {
        if (!std::isfinite(t_now_s)) return false;
        if (t_now_s < cfg_.t_start_s) return false;
        if (cfg_.t_end_s > 0.0 && t_now_s > cfg_.t_end_s) return false;
        return true;
    }

    [[nodiscard]] std::string_view name() const noexcept override {
        return "telemetry_loss";
    }
    [[nodiscard]] std::string describe() const override {
        const char ch = static_cast<char>(cfg_.channel);
        std::ostringstream os;
        os << "F.3 telemetry_loss — channel=" << ch
           << " window=[" << cfg_.t_start_s << ", "
           << (cfg_.t_end_s > 0.0 ? std::to_string(cfg_.t_end_s) : "persistent")
           << "]s";
        return os.str();
    }

    [[nodiscard]] const TelemetryLossFault& cfg() const noexcept { return cfg_; }

private:
    TelemetryLossFault cfg_;
};

}  // namespace jihad::sim::fault_injection::comms_faults
