// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential
// embedded/runtime/include/jihad/runtime/brownout_monitor.hpp
// @req SR-PWR-BROWNOUT-001
//
// Sprint B follow-up — Brown-Out Detection (BOD) — Tier 1.6 (DAL-A).
//
// Catches sub-nominal supply voltage events BEFORE the MCU enters
// undefined behaviour, persists a fault breadcrumb, and forces a
// controlled reset. Sits between the MCU's hardware POR / BOR (1.7V
// foundation, per ARM Cortex-M GUG §B3.5) and the nominal supply.
//
// Architecture (mirrors stack_guard / fault_persist):
//
//   * pure-LOGIC layer (host-testable, no MMIO):
//       - BrownoutThresholds + validate_thresholds()
//       - classify_voltage() with hysteresis
//       - should_persist_breadcrumb() transition gate
//       - compute_recovery_delay_ms() debounce computer
//   * MANAGER class (BrownoutMonitor) wraps the MCU PVD via the
//     pluggable IPwrDriver + IFaultPersist interfaces.
//
// PROVENANCE:
//   - STM32 RM0433 §5.3.4 (PVD levels 0..7 = 1.95V..2.9V) — algorithm
//     reference for the threshold table; no source copied.
//   - Cortex-M Generic User Guide §B3.5 (POR/BOR foundation).

#pragma once

#include <atomic>
#include <cstdint>

namespace jihad::runtime {

// ─────────────────────────────────────────────────────────────────────
// Brown-out state machine.
// ─────────────────────────────────────────────────────────────────────
enum class BrownoutState : uint8_t {
    Nominal   = 0,    // V > warning_mv
    Warning   = 1,    // critical_mv < V <= warning_mv
    Critical  = 2,    // V <= critical_mv  → reset imminent
    Recovered = 3,    // back above warning_mv after Warning/Critical
};

// ─────────────────────────────────────────────────────────────────────
// Thresholds (millivolts). Configured at boot; immutable after init.
// `hysteresis_mv` is added to the rising-edge classification so the
// state machine doesn't chatter when the rail oscillates near a
// boundary.
// ─────────────────────────────────────────────────────────────────────
struct BrownoutThresholds {
    uint32_t warning_mv     = 3000;   // 3.0V — typical 3.3V rail with 10% droop
    uint32_t critical_mv    = 2700;   // 2.7V — STM32H7 PVD level 6
    uint32_t hysteresis_mv  = 50;     // 50 mV — typical noise floor
};

// ─────────────────────────────────────────────────────────────────────
// Telemetry breadcrumb persisted to BBSRAM on every state transition.
// ─────────────────────────────────────────────────────────────────────
struct BrownoutBreadcrumb {
    uint32_t      voltage_mv       = 0;
    uint64_t      timestamp_us     = 0;
    BrownoutState state            = BrownoutState::Nominal;
    BrownoutState prev_state       = BrownoutState::Nominal;
    uint8_t       reserved[6]      = {};
};
static_assert(sizeof(BrownoutBreadcrumb) == 24,
              "BrownoutBreadcrumb must be packed for BBSRAM layout");

// ─────────────────────────────────────────────────────────────────────
// Pluggable driver interfaces — host tests inject mocks; flight code
// wires real STM32 PVD + BBSRAM persistence.
// ─────────────────────────────────────────────────────────────────────
class IPwrDriver {
public:
    virtual ~IPwrDriver() = default;
    // Read the current supply voltage in millivolts. Implementations
    // may average over a small window; ISR-safe.
    virtual uint32_t read_supply_mv() noexcept = 0;
    // Arm the PVD interrupt at the given threshold (mv). Returns false
    // if the threshold is outside the MCU's discrete level table.
    virtual bool arm_pvd(uint32_t threshold_mv) noexcept = 0;
    // Force a controlled reset (called when state == Critical). Must
    // not return on real hardware; mocks set a flag and return.
    virtual void request_reset() noexcept = 0;
};

class IBrownoutBreadcrumbSink {
public:
    virtual ~IBrownoutBreadcrumbSink() = default;
    // Persist the breadcrumb. Implementations write to BBSRAM. Must
    // be ISR-safe (single-word stores). Idempotent under repeated
    // calls with identical state.
    virtual void persist(const BrownoutBreadcrumb& bc) noexcept = 0;
};

// ─────────────────────────────────────────────────────────────────────
// Pure-LOGIC primitives — host-testable, no MMIO.
// @req SR-PWR-BROWNOUT-001 (a-d)
// ─────────────────────────────────────────────────────────────────────

// (a) Validates thresholds for sanity. Rejects:
//   - warning_mv <= critical_mv
//   - hysteresis_mv >= (warning_mv - critical_mv)
//   - any value outside the absolute-rated range [800 mV, 5500 mV]
//     (covers 1.8 / 3.3 / 5.0 V rails plus margin).
[[nodiscard]] bool validate_thresholds(const BrownoutThresholds& t) noexcept;

// (b) Classifies a single voltage reading with hysteresis. Pass the
// previous state so transitions Nominal→Warning and Warning→Nominal
// take different thresholds (warning_mv ± hysteresis_mv).
[[nodiscard]] BrownoutState classify_voltage(uint32_t                  mv,
                                             const BrownoutThresholds& t,
                                             BrownoutState             prev) noexcept;

// (c) Returns true iff the transition prev → state warrants a fresh
// breadcrumb. No-chatter rule: same-state ticks return false.
[[nodiscard]] bool should_persist_breadcrumb(BrownoutState prev,
                                             BrownoutState state) noexcept;

// (d) Returns the debounce period (ms) before declaring `Recovered`
// after the rail returns above warning_mv. Linear ramp from 100 ms
// (short critical) to 5000 ms (long critical, > 1 minute).
[[nodiscard]] uint32_t compute_recovery_delay_ms(uint64_t critical_duration_us) noexcept;

// ─────────────────────────────────────────────────────────────────────
// MANAGER class — wraps the PVD + breadcrumb sink for the flight task.
// @req SR-PWR-BROWNOUT-001 (e-g)
// ─────────────────────────────────────────────────────────────────────

class BrownoutMonitor {
public:
    BrownoutMonitor() noexcept = default;

    // Configure thresholds + driver bindings. Returns false if
    // thresholds invalid or pwr_driver is null. After this returns
    // true the monitor is armed at warning_mv and ready for IRQ /
    // poll callbacks.
    bool initialize(const BrownoutThresholds& thresholds,
                    IPwrDriver*               pwr_driver,
                    IBrownoutBreadcrumbSink*  sink) noexcept;

    // Hot-path entry called from the PVD ISR. Classifies the new
    // voltage, persists a breadcrumb on transition, and requests a
    // reset on Critical. `now_us` is the monotonic clock at entry.
    // ISR-safe: no allocation, no exception, no critical section.
    void on_pvd_irq(uint64_t now_us, uint32_t current_mv) noexcept;

    // Polled fallback for boards without PVD hookup. Same semantics
    // as on_pvd_irq except no IRQ context assumption — safe to call
    // from the 10 Hz health task.
    void poll(uint64_t now_us, uint32_t current_mv) noexcept;

    // Telemetry getters — atomic, ISR-safe.
    BrownoutState current_state() const noexcept;
    uint32_t      total_warning_events() const noexcept;
    uint32_t      total_critical_events() const noexcept;
    uint32_t      last_voltage_mv() const noexcept;

    // Reset all counters (test-only).
    void reset_stats() noexcept;

private:
    void process_reading_(uint64_t now_us, uint32_t current_mv) noexcept;

    BrownoutThresholds        thresholds_     {};
    IPwrDriver*               pwr_            = nullptr;
    IBrownoutBreadcrumbSink*  sink_           = nullptr;

    std::atomic<uint8_t>      state_          {static_cast<uint8_t>(BrownoutState::Nominal)};
    std::atomic<uint32_t>     last_mv_        {0};
    std::atomic<uint32_t>     warning_count_  {0};
    std::atomic<uint32_t>     critical_count_ {0};
    std::atomic<uint64_t>     critical_start_us_ {0};
    std::atomic<bool>         initialized_    {false};
};

}  // namespace jihad::runtime
