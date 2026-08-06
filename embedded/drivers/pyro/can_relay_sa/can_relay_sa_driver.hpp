// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional
// embedded/drivers/pyro/can_relay_sa/can_relay_sa_driver.hpp
// @req SR-DRV-PYRO-001, SR-HAL-001
//
// ─────────────────────────────────────────────────────────────────────
// JIHAD CAN-relay safe-and-arm (S&A) pyro driver — IPyro implementation.
//
// Controls missile ordnance lines (separation / payload-arm / motor
// ignition) through an external relay box commanded over CAN, with the
// firing-line feedback + squib continuity read back over GPIO. Each
// channel is a TWO-KEY line: a Safe line and a Cmd line. fire() is
// gated on the full software safe-and-arm sequence:
//
//   arm(ch)  → continuity good?  → send Safe_On  → start arm window
//   fire(ch) → armed?  within arm window?  continuity still good?
//            → send Cmd_On  → confirm via feedback GPIO (bounded retries)
//
// Re-authored from the badr3-h753 native firmware (Core/Src/CTRL.cpp +
// ctrl.h). It COMPLETES + HARDENS the operator's design, fixing what the
// native build left undone / unsafe:
//   * SEP/PAYM/igni had no live transport (SetDriverBoxCmd handled only
//     Boost/BATT; the GPIO path was commented) → here every channel is
//     commanded over CAN with its Safe/Cmd codes.
//   * checkcmdFedback() / CheckInupt() were fully commented → here the
//     fire is CONFIRMED by reading the feedback GPIO (fail-loud if not).
//   * No continuity (squib-resistance) gate → here arm() and fire() both
//     require the continuity line asserted.
//   * Blocking HAL_Delay in the command path → here time is tracked with
//     a caller-owned monotonic clock; the driver never blocks (Rule #26).
//   * Ignored HAL return codes → every CAN/GPIO call is checked (Rule #13).
//
// SAFETY SCOPE (Rule #2 — DAL A): the **hardware** interlock (two
// physically independent lines + the arm switch wired in series) lives
// in the relay box, NOT in this driver. This driver is the SOFTWARE S&A
// sequencing + monitoring layer. Its LOGIC is host-verified by the tests
// in tests/; a flight claim additionally requires HIL on the real relay
// box + an independent DAL-A reviewer (tracked in PENDING_PLAN.md
// J-R2.1-BADR3.5). The board stays `status: draft` until then.
// ─────────────────────────────────────────────────────────────────────

#pragma once

#include "registers.hpp"
#include "../../../hal/hal_types.hpp"
#include "../../../hal/i_can_bus.hpp"
#include "../../../hal/i_gpio.hpp"
#include "../../../hal/i_pyro.hpp"

#include <cstdint>

namespace jihad::drivers::can_relay_sa {

// Bounded number of feedback polls when confirming a fire (Rule #26 —
// the confirm loop has an explicit upper bound, never spins).
inline constexpr uint8_t kMaxConfirmReads = 8;

// ─── Per-channel wiring (filled by the BSP from the schematic) ───────
struct PyroChannelConfig {
    const char* name           {"pyro"};
    RelayCmd    safe_on        {RelayCmd::SEP_SAFE_ON};
    RelayCmd    safe_off       {RelayCmd::SEP_SAFE_OFF};
    RelayCmd    cmd_on         {RelayCmd::SEP_CMD_ON};
    RelayCmd    cmd_off        {RelayCmd::SEP_CMD_OFF};
    uint32_t    feedback_pin   {0};      // relay asserts when the Cmd line closes
    uint32_t    continuity_pin {0};      // asserted while the squib bridge is intact
    bool        feedback_active_high   {true};
    bool        continuity_active_high {true};
};

// ─── Driver configuration ───────────────────────────────────────────
struct CanRelaySaConfig {
    uint32_t relay_can_id  {0x100};       // CAN id of the relay-box command frame
    uint32_t arm_window_us {3'000'000};   // max arm→fire gap (3 s default)
    uint8_t  num_channels  {0};
    PyroChannelConfig channels[kMaxChannels] {};

    // Monotonic microsecond clock — caller-owned for determinism
    // (Rule #20). MUST be supplied; init() fails without it.
    uint64_t (*clock_us)() noexcept = nullptr;
};

// ─── Counters POD (tests + telemetry) ───────────────────────────────
struct CanRelaySaCounters {
    uint32_t arms               {0};
    uint32_t disarms            {0};
    uint32_t fires              {0};
    uint32_t fire_not_armed     {0};
    uint32_t double_fire        {0};
    uint32_t arm_window_expired {0};
    uint32_t continuity_fail    {0};
    uint32_t fire_unconfirmed   {0};
    uint32_t bus_errors         {0};
};

// ─────────────────────────────────────────────────────────────────────
// CanRelaySaDriver — concrete hal::IPyro.
// Lifetime: the caller owns the CAN bus + GPIO; the driver does not.
// ─────────────────────────────────────────────────────────────────────
class CanRelaySaDriver final : public jihad::hal::IPyro {
public:
    CanRelaySaDriver(jihad::hal::ICanBus* relay_bus,
                     jihad::hal::IGpio* feedback_gpio,
                     CanRelaySaConfig cfg) noexcept;
    ~CanRelaySaDriver() override = default;

    CanRelaySaDriver(const CanRelaySaDriver&)            = delete;
    CanRelaySaDriver& operator=(const CanRelaySaDriver&) = delete;

    // ── hal::IPyro ───────────────────────────────────────────────
    jihad::hal::HalStatus     init()                       override;
    unsigned                  num_channels() const         override { return cfg_.num_channels; }
    jihad::hal::HalStatus     arm(uint8_t channel)         override;
    jihad::hal::HalStatus     disarm(uint8_t channel)      override;
    jihad::hal::HalStatus     fire(uint8_t channel)        override;
    jihad::hal::PyroChannelStatus status(uint8_t channel)  override;
    const char*               name() const                 override { return "can_relay_sa"; }

    // ── Inspection (tests + telemetry) ────────────────────────────
    const CanRelaySaCounters& counters() const noexcept { return counters_; }
    bool is_armed(uint8_t channel) const noexcept;
    bool is_fired(uint8_t channel) const noexcept;

private:
    jihad::hal::HalStatus send_cmd_(RelayCmd cmd) noexcept;
    bool read_line_(uint32_t pin, bool active_high, jihad::hal::HalStatus& io) noexcept;
    bool channel_continuity_ok_(uint8_t channel, jihad::hal::HalStatus& io) noexcept;

    struct ChannelState {
        bool     armed        {false};
        bool     fired        {false};
        uint64_t arm_time_us  {0};
        uint64_t last_event_us{0};
    };

    jihad::hal::ICanBus* bus_   {nullptr};
    jihad::hal::IGpio*   gpio_  {nullptr};
    CanRelaySaConfig     cfg_   {};
    CanRelaySaCounters   counters_{};
    bool                 ready_ {false};
    ChannelState         state_[kMaxChannels] {};
};

}  // namespace jihad::drivers::can_relay_sa
