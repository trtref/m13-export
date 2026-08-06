// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential
// embedded/runtime/include/jihad/runtime/power_budget_verifier.hpp
// @req SR-PWR-BUDGET-001
//
// ─────────────────────────────────────────────────────────────────────
// J-R2.4.6 — Power-budget verification harness.
//
// Drives a mission profile against the live power telemetry coming
// out of `hal::IPower` (INA226, R2.4.3) and optionally `hal::IBattery`
// (BQ40Z80, R2.4.4) and produces a pass/fail report once the run
// completes.
//
// JIHAD-authored — PX4 has live battery monitoring (`Battery`,
// `battery_status.cpp`) but no verification harness; the latter is
// fundamentally a design / post-flight tool, not operational firmware.
//
// Design choices:
//   * **Caller-driven**, just like `CalibrationOrchestrator`. No
//     threads, no scheduler ownership. Embedding application calls
//     `update(now_s)` on whatever cadence it owns (CLI, RTOS task,
//     post-flight log replay).
//   * **Bounded buffers**: `kMaxPhases = 16`, `kMaxRails = 4`. No
//     heap growth in steady state.
//   * **Multi-rail summation**: register up to `kMaxRails` `IPower`
//     instances; each `update()` pulls all of them and sums voltage
//     × current to a single rail-aggregated power.
//   * **Trapezoidal Coulomb / energy integration** — pattern adapted
//     from PX4 `Battery::sumDischarged()` (5 LOC, not vendored —
//     re-derived here from first principles).
//   * **Time-driven phase transitions by default** — phase advances
//     when `now_s - phase_started_s >= cfg.phase.duration_s`. Caller
//     can also force a transition with `transition_to_phase(idx)`
//     (e.g. when the flight code emits a "burn complete" event that
//     doesn't line up with the nominal schedule).
//   * **Optional `IBattery` source** — if wired, the verifier
//     captures the initial SOC, tracks the drop, and produces a
//     time-to-empty estimate from the most recent current draw.
// ─────────────────────────────────────────────────────────────────────

#pragma once

#include "jihad/common/types.hpp"

#include <array>
#include <cstdint>

namespace jihad::hal {
class IPower;     // forward — defined in embedded/hal/i_power.hpp
class IBattery;   // forward — defined in embedded/hal/i_battery.hpp
}  // namespace jihad::hal

namespace jihad::runtime {

// ─────────────────────────────────────────────────────────────────────
// Mission profile — design-time inputs.
// ─────────────────────────────────────────────────────────────────────
struct MissionPhase {
    const char* name              = "phase";
    Scalar      duration_s        = 0.0;     // nominal duration
    Scalar      max_energy_wh     = 0.0;     // budget; 0 → no check
    Scalar      max_power_w       = 0.0;     // peak power budget; 0 → no check
};

struct MissionProfile {
    static constexpr int kMaxPhases = 16;

    int          phase_count               = 0;
    MissionPhase phases[kMaxPhases]        {};

    // Total mission energy budget in Wh; 0 → no global check.
    Scalar       total_energy_budget_wh    = 0.0;

    // Allowed SOC drop in percent; 0 → no SOC-based check (or no
    // battery wired).
    Scalar       max_soc_drop_percent      = 0.0;
};

// ─────────────────────────────────────────────────────────────────────
// Per-phase actuals (results) and aggregate report.
// ─────────────────────────────────────────────────────────────────────
struct PhaseActual {
    Scalar energy_wh        = 0.0;
    Scalar peak_power_w     = 0.0;
    Scalar peak_current_a   = 0.0;
    Scalar mean_power_w     = 0.0;
    Scalar duration_s       = 0.0;
    bool   energy_pass      = true;     // true if energy_wh ≤ budget (or no check)
    bool   peak_pass        = true;     // true if peak_power_w ≤ budget
};

struct PowerBudgetReport {
    static constexpr int kMaxPhases = MissionProfile::kMaxPhases;

    int         phase_count               = 0;
    PhaseActual phases[kMaxPhases]        {};

    Scalar      total_energy_wh           = 0.0;
    Scalar      total_energy_budget_wh    = 0.0;
    bool        total_energy_pass         = true;

    bool        battery_present           = false;
    Scalar      initial_soc_percent       = 0.0;
    Scalar      final_soc_percent         = 0.0;
    Scalar      soc_drop_percent          = 0.0;
    Scalar      max_soc_drop_percent      = 0.0;
    bool        soc_pass                  = true;

    // Estimate of time remaining at the LATEST sampled current draw.
    // 0 when no battery / no current. Negative when battery reports
    // charging (negative current).
    Scalar      est_time_to_empty_s       = 0.0;

    bool        overall_pass              = true;
};

// ─────────────────────────────────────────────────────────────────────
// Counters POD (test + telemetry).
// ─────────────────────────────────────────────────────────────────────
struct PowerBudgetCounters {
    uint32_t samples_total      = 0;
    uint32_t samples_skipped    = 0;   // power source returned non-OK
    uint32_t battery_reads      = 0;
    uint32_t battery_skipped    = 0;
    uint32_t phase_transitions  = 0;
    uint32_t auto_transitions   = 0;
    uint32_t manual_transitions = 0;
};

// ─────────────────────────────────────────────────────────────────────
// PowerBudgetVerifier
//
// Owns: working state (current phase, accumulators) + report buffer.
// Does NOT own: the IPower / IBattery sources or the clock.
// ─────────────────────────────────────────────────────────────────────
class PowerBudgetVerifier {
public:
    static constexpr int kMaxPhases = MissionProfile::kMaxPhases;
    static constexpr int kMaxRails  = 4;

    enum class State : uint8_t {
        IDLE   = 0,
        RUNNING = 1,
        DONE   = 2,
        FAILED = 3,
    };

    PowerBudgetVerifier() = default;

    // Wire one or more power rails. Returns false if the rail cap
    // (kMaxRails) is exceeded or `src` is null. Lifetime: caller
    // owns; verifier does not.
    bool add_power_source(jihad::hal::IPower* src) noexcept;
    void clear_power_sources() noexcept;
    int  rail_count() const noexcept { return rail_count_; }

    // Optional battery source. Pass nullptr to clear.
    void set_battery_source(jihad::hal::IBattery* batt) noexcept { battery_ = batt; }

    // Begin verification against a profile. Returns false if no rails
    // are wired or the profile is empty (`phase_count == 0`). Snapshots
    // the initial SOC if a battery is wired.
    bool start(const MissionProfile& profile, Scalar now_s) noexcept;

    // Drive the FSM. Pumps every rail + the battery once, integrates
    // energy with the trapezoidal rule, and auto-advances the phase
    // when the elapsed phase time exceeds `phases[i].duration_s`.
    State update(Scalar now_s) noexcept;

    // Force-transition to a specific phase by index (0-based). Useful
    // when the flight code knows about an event the schedule doesn't
    // (e.g. "burn complete" earlier than nominal). Returns false if
    // out of range or not currently RUNNING.
    bool transition_to_phase(int phase_idx, Scalar now_s) noexcept;

    // Stop sampling and produce the final report. Idempotent — once
    // called, subsequent `update()` calls are no-ops.
    PowerBudgetReport finalize(Scalar now_s) noexcept;

    // ── Inspection ────────────────────────────────────────────────
    State                       state()        const noexcept { return state_; }
    int                         current_phase() const noexcept { return phase_idx_; }
    const PowerBudgetCounters&  counters()     const noexcept { return counters_; }
    const MissionProfile&       profile()      const noexcept { return profile_; }

    // Live-progress accessor — returns the energy accumulated in the
    // CURRENT phase so far. Useful for dashboards.
    Scalar current_phase_energy_wh() const noexcept { return phases_[phase_idx_].energy_wh; }
    Scalar total_energy_wh()         const noexcept;

private:
    void   sample_rails_(Scalar now_s) noexcept;
    void   sample_battery_(Scalar now_s) noexcept;
    void   advance_phase_if_due_(Scalar now_s) noexcept;
    void   close_phase_(Scalar now_s) noexcept;
    void   evaluate_phase_(int idx) noexcept;
    void   evaluate_overall_();

    // ── Wired sources ──────────────────────────────────────────────
    std::array<jihad::hal::IPower*, kMaxRails> rails_ {};
    int                                        rail_count_ {0};
    jihad::hal::IBattery*                      battery_    {nullptr};

    // ── Profile + state ────────────────────────────────────────────
    MissionProfile      profile_           {};
    State               state_             {State::IDLE};
    int                 phase_idx_         {0};

    // Times in seconds (monotonic, caller-supplied).
    Scalar              run_started_s_     {0.0};
    Scalar              phase_started_s_   {0.0};
    Scalar              last_sample_s_     {0.0};
    bool                have_prev_sample_  {false};

    // Most-recent rail-aggregated power (for trapezoidal step).
    Scalar              prev_power_w_      {0.0};

    // Battery snapshot.
    bool                battery_initial_captured_ {false};
    Scalar              initial_soc_              {0.0};
    Scalar              latest_soc_               {0.0};
    Scalar              latest_current_a_         {0.0};
    Scalar              latest_remaining_mah_     {0.0};

    // Per-phase accumulators.
    PhaseActual         phases_[kMaxPhases]   {};

    // Counters.
    PowerBudgetCounters counters_{};
};

}  // namespace jihad::runtime
