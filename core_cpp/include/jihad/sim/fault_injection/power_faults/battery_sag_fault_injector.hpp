// SPDX-License-Identifier: Apache-2.0
// @req SR-FAULT-INJECTOR-POWER-BATTERY-SAG-001
// CATEGORY: design_only
//
// jihad/sim/fault_injection/power_faults/battery_sag_fault_injector.hpp
//
// G.1 battery_sag — J-FAULT.8.1 (Phase 8, 2026-06-07).
//
// SUBSUMES taxonomy G.2 (`battery_cell_failure`) via the optional
// `cells_failed` parameter: a failed LiPo cell drops the battery's
// available terminal voltage by ~4.2 V (one nominal-charge cell)
// AND reduces capacity proportionally. Both effects manifest at
// the FCS's INA226 sensor as a deeper voltage sag — so we model
// them as one injector with a `cells_failed` multiplier rather
// than maintain two parallel injectors with overlapping mechanics.
//
// Mechanism (linear discharge model)
// ───────────────────────────────────
//
//   During the window [t_start_s, t_end_s] the voltage interpolates
//   linearly from `v_start_V` (default 12.6 V — 4-cell LiPo at full
//   charge: 4 × 3.15 V resting) to `v_end_V` (default 9.6 V — the
//   conservative LVC cutoff for a 4-cell pack: 4 × 2.4 V).
//
//   v_target = lerp(v_start_V, v_end_V, (t - t_start_s) / (t_end_s - t_start_s))
//   v_target -= cells_failed * 4.2  (per-cell drop)
//
//   The injector then MULTIPLIES the caller-owned voltage by
//   `(v_target / v_start_V)` so the relative scale is preserved
//   regardless of whether the caller seeded with 12 V (typical
//   tactical bus) or 24 V (some Mongol-class ground platforms).
//
// HONEST SCOPE (Rule #36):
//   * Real LiPo discharge is non-linear (exponential knee near
//     end-of-life) — this linear model is the WORST-CASE envelope
//     for the brownout-monitor stress test. Documented in
//     `MOCK_DEBT::power-fault-nonlinear-discharge-pending`.
//
//   * `cells_failed` reduces voltage instantaneously across the
//     whole window (a cell failure is sudden in real hardware too:
//     internal short → cell shorts out → terminal drop within
//     milliseconds). We do NOT model the per-cell failure timing
//     because the FCS cannot see it at the INA226 layer anyway.
//
// Rule compliance:
//   * Rule #12 — isfinite-guards (t, v) before any mutation.
//   * Rule #20 — deterministic, NO RNG (closed-form linear lerp).
//   * Rule #25 — all Scalars carry `_s`/`_V` suffix; `cells_failed`
//     is dimensionless (int).
//   * Rule #30 — apply_voltage_perturbation is a no-op + returns
//     false when `!is_active(t_now_s)`.
//   * Rule #32 — defensive envelope (Pydantic boundary primary):
//     v_start_V ∈ [6.0, 28.0], v_end_V ∈ [4.0, v_start_V],
//     cells_failed ∈ [0, 4], t_end_s > t_start_s.

#pragma once

#include "jihad/common/types.hpp"
#include "jihad/sim/fault_injection/power_faults/i_power_fault_injector.hpp"

#include <algorithm>
#include <cmath>
#include <string>
#include <string_view>

namespace jihad::sim::fault_injection::power_faults {

/// POD config (operator-supplied).
///
/// Defaults model a healthy 4-cell LiPo discharging from full charge
/// (12.6 V) to LVC cutoff (9.6 V) over the configured window.
struct BatterySagFault {
    /// Mission time (s) at which the sag begins.
    Scalar t_start_s = 0.0;
    /// Mission time (s) at which the sag ends. MUST be > t_start_s.
    /// Defensive clamp: if t_end_s <= t_start_s the injector returns
    /// false (no-op) — the Pydantic boundary catches this at config.
    Scalar t_end_s = 10.0;
    /// Starting voltage (V) — typical 4-cell LiPo full = 12.6 V.
    /// Defensive envelope: [6.0, 28.0] V (single-cell to 6S+24V).
    Scalar v_start_V = 12.6;
    /// Ending voltage (V) — typical 4-cell LiPo LVC = 9.6 V.
    /// Defensive envelope: [4.0, v_start_V] V (must be ≤ start).
    Scalar v_end_V = 9.6;
    /// Number of cells that failed during the window. Each failed
    /// cell instantly removes ~4.2 V (one nominal-charge cell) from
    /// the effective terminal voltage. Defensive envelope: [0, 4]
    /// (a 4-cell pack with all cells failed is dead — no point
    /// modelling >4 for a tactical bus).
    int cells_failed = 0;
};

/// Per-failed-cell voltage drop (V). 4-cell LiPo nominal cell
/// voltage at moderate charge; documented constant per Rule #25.
inline constexpr Scalar kBatteryCellDropV = 4.2;

class BatterySagFaultInjector final : public IPowerFaultInjector {
public:
    explicit BatterySagFaultInjector(const BatterySagFault& cfg) noexcept
        : cfg_(cfg) {}

    [[nodiscard]] bool apply_voltage_perturbation(
        Scalar t_now_s, Scalar& out_bus_voltage_V) noexcept override {
        // Rule #12 — refuse to mutate on non-finite inputs. The
        // caller-owned reference would propagate NaN forever through
        // the manager's compounding chain.
        if (!std::isfinite(t_now_s) || !std::isfinite(out_bus_voltage_V)) {
            return false;
        }
        if (!is_active(t_now_s)) {
            return false;
        }
        // Defensive envelope (Pydantic boundary primary; Rule #13 —
        // no silent fallback, but the defensive clamp documented as
        // such matches the published [6.0, 28.0] envelope).
        const Scalar v_start = std::clamp(cfg_.v_start_V, Scalar{6.0}, Scalar{28.0});
        const Scalar v_end = std::clamp(cfg_.v_end_V, Scalar{4.0}, v_start);
        const int cells = std::clamp(cfg_.cells_failed, 0, 4);
        const Scalar window_s = cfg_.t_end_s - cfg_.t_start_s;
        if (window_s <= Scalar{0.0}) {
            // Pathological config — Pydantic rejects but C++ guards
            // defensively to avoid divide-by-zero.
            return false;
        }
        // Linear lerp t → v_target across the window. is_active()
        // ensures t_now_s ≥ t_start_s; clamp the upper edge so a
        // late tick freezes at v_end (real batteries stay at LVC
        // until removed; they do NOT drop further).
        const Scalar frac = std::clamp(
            (t_now_s - cfg_.t_start_s) / window_s, Scalar{0.0}, Scalar{1.0});
        Scalar v_target = v_start + frac * (v_end - v_start);
        v_target -= static_cast<Scalar>(cells) * kBatteryCellDropV;
        // Don't let cell-failure drag v_target negative — clamp to 0
        // (a totally dead pack reads 0 V at the bus, not negative).
        if (v_target < Scalar{0.0}) {
            v_target = Scalar{0.0};
        }
        // Multiplicative perturbation: preserve the caller's scale.
        // Guard against divide-by-zero when the defensively-clamped
        // v_start is somehow zero (shouldn't happen with the [6,28]
        // envelope but Rule #12 + Rule #13).
        if (v_start <= Scalar{0.0}) {
            return false;
        }
        out_bus_voltage_V *= (v_target / v_start);
        return true;
    }

    void reset() noexcept override { /* stateless — no flags to clear */ }

    [[nodiscard]] bool is_active(double t_now_s) const noexcept override {
        return std::isfinite(t_now_s) && t_now_s >= cfg_.t_start_s &&
               t_now_s <= cfg_.t_end_s && cfg_.t_end_s > cfg_.t_start_s;
    }

    [[nodiscard]] std::string_view name() const noexcept override {
        return "battery_sag";
    }
    [[nodiscard]] std::string describe() const override {
        return std::string("G.1 battery_sag — linear discharge ") +
               std::to_string(cfg_.v_start_V) + "V → " +
               std::to_string(cfg_.v_end_V) + "V over [" +
               std::to_string(cfg_.t_start_s) + "s, " +
               std::to_string(cfg_.t_end_s) + "s] with " +
               std::to_string(cfg_.cells_failed) + " failed cells";
    }

    [[nodiscard]] const BatterySagFault& cfg() const noexcept { return cfg_; }

private:
    BatterySagFault cfg_;
};

}  // namespace jihad::sim::fault_injection::power_faults
