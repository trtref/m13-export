// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional
// embedded/drivers/pyro/can_relay_sa/registers.hpp
// @req SR-DRV-PYRO-001
//
// ─────────────────────────────────────────────────────────────────────
// Command codes for a CAN-commanded relay safe-and-arm (S&A) box that
// drives the missile ordnance lines (separation / payload-arm / motor
// ignition). Transcribed as protocol FACTS from the in-house badr3-h753
// flight firmware enum `CmdDriverBox` (Core/Src/ctrl.h) — the codes and
// the **two-line Safe + Cmd interlock per channel** are the operator's
// design; the JIHAD driver completes + hardens the transport (the native
// `SetDriverBoxCmd` switch wires only Boost/BATT, leaves SEP/PAYM/igni
// unhandled, and the feedback read-back is commented out).
//
// Each ordnance channel exposes FOUR codes — a Safe line and a Cmd line,
// each with On/Off. Firing requires BOTH lines set (Safe_On THEN Cmd_On):
// a single stuck code cannot fire the charge. This mirrors the classic
// missile S&A interlock. Boost (motor relay) + Batt (power latch) are
// NOT ordnance and live outside the IPyro driver.
// ─────────────────────────────────────────────────────────────────────

#pragma once

#include <cstdint>

namespace jihad::drivers::can_relay_sa {

// Relay-box command byte (native firmware `CmdDriverBox`). The S&A
// channels are the first three pairs; Boost/Batt are power, not pyro.
enum class RelayCmd : uint8_t {
    SEP_SAFE_ON  = 1,  SEP_SAFE_OFF  = 2,
    SEP_CMD_ON   = 3,  SEP_CMD_OFF   = 4,
    PAYM_SAFE_ON = 5,  PAYM_SAFE_OFF = 6,
    PAYM_CMD_ON  = 7,  PAYM_CMD_OFF  = 8,
    IGNI_SAFE_ON = 9,  IGNI_SAFE_OFF = 10,
    IGNI_CMD_ON  = 11, IGNI_CMD_OFF  = 12,
    BOOST_ON     = 13, BOOST_OFF     = 14,  // motor relay (not pyro)
    BATT_OFF     = 15, BATT_ON       = 16,  // power latch (not pyro)
};

inline constexpr uint8_t cmd_byte(RelayCmd c) noexcept {
    return static_cast<uint8_t>(c);
}

// IPyro permits up to 8 channels; the validator caps `actuators.pyro`
// at 8 as well.
inline constexpr uint8_t kMaxChannels = 8;

// CAN payload: a single command byte (matches the native firmware's
// `CAN_Send_Command(uint8_t)`). DLC = 1.
inline constexpr uint8_t kCanDlc = 1;

}  // namespace jihad::drivers::can_relay_sa
