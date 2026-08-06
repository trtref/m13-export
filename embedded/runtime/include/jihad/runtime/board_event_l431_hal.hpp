// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential
// embedded/runtime/include/jihad/runtime/board_event_l431_hal.hpp
// @req SR-FLIGHT-EVENT-001
//
// Bounded adapter for STM32L431-style pyrotechnic/ignition event boards.
// The wire codec mirrors the reference GNC_STM ignition board contract:
// one classic CAN frame with payload [0xCC][0xBA][CMD][CRC_LO][CRC_HI],
// CAN id 0x200 + BOARD_ID, CRC-16-CCITT(init 0) masked to 14 bits and
// split into two 7-bit bytes.
//
// This class is still a HAL adapter contract, not a claim that a specific m13
// board has been physically HIL-validated. Board-specific code must provide the
// IBoardEventFrameTransport and its real FDCAN/GPIO mapping.

#pragma once

#include <array>
#include <cstddef>
#include <cstdint>

#include "jihad/runtime/board_event_coordinator.hpp"

namespace jihad::runtime {

inline constexpr std::size_t kL431BoardEventFrameBytes = 5U;
inline constexpr std::uint32_t kL431BoardEventCanIdBase = 0x200U;

enum class L431BoardEventLine : std::uint8_t {
    Fire = 0U,
    Command70S = 1U,
    Separation = 2U,
};

enum class L431BoardEventCommand : std::uint8_t {
    FireOn = 0x01U,
    FireOff = 0x02U,
    Command70SOn = 0x03U,
    Command70SOff = 0x04U,
    SeparationOn = 0x07U,
    SeparationOff = 0x08U,
};

class IBoardEventFrameTransport {
public:
    virtual ~IBoardEventFrameTransport() = default;
    virtual bool send_classic_can(
        std::uint32_t can_id,
        const std::uint8_t* data,
        std::size_t size) noexcept = 0;
};

struct L431BoardEventEndpointConfig {
    bool present = false;
    std::uint8_t board_id = 1U;
    BoardEventType event_type = BoardEventType::FirePyro;
    BoardEventEndpointRole endpoint_role = BoardEventEndpointRole::Pyro;
    L431BoardEventLine line = L431BoardEventLine::Fire;
    bool driver_ready = false;
    bool armed = false;
    bool continuity = false;
    bool acknowledgement = false;
    double pulse_width_s = 5.0;
};

bool encode_l431_board_event_frame(
    L431BoardEventCommand command,
    std::array<std::uint8_t, kL431BoardEventFrameBytes>& out) noexcept;

class L431BoardEventHal final : public IBoardEventHal {
public:
    explicit L431BoardEventHal(IBoardEventFrameTransport& transport) noexcept;

    bool set_endpoint_config(
        std::uint8_t endpoint_index,
        const L431BoardEventEndpointConfig& config) noexcept;

    void reset() noexcept;
    void set_driver_ready(std::uint8_t endpoint_index, bool ready) noexcept;
    void arm_endpoint(std::uint8_t endpoint_index, bool armed) noexcept;
    void set_continuity(std::uint8_t endpoint_index, bool ok) noexcept;
    void set_acknowledgement(std::uint8_t endpoint_index, bool ack) noexcept;

    void service(double now_s) noexcept override;
    bool endpoint_ready(std::uint8_t endpoint_index) const noexcept override;
    bool continuity_ok(std::uint8_t endpoint_index) const noexcept override;
    bool dispatch(const BoardEventCommand& command) noexcept override;
    bool acknowledgement_received(
        std::uint8_t endpoint_index) const noexcept override;

private:
    static bool valid_board_id_(std::uint8_t board_id) noexcept;
    static bool on_off_commands_(
        L431BoardEventLine line,
        L431BoardEventCommand& on,
        L431BoardEventCommand& off) noexcept;

    bool send_command_(
        const L431BoardEventEndpointConfig& config,
        L431BoardEventCommand command) noexcept;

    IBoardEventFrameTransport& transport_;
    std::array<L431BoardEventEndpointConfig, kMaxBoardEventBindings> endpoints_{};
    std::array<bool, kMaxBoardEventBindings> active_{};
    std::array<double, kMaxBoardEventBindings> active_until_s_{};
};

}  // namespace jihad::runtime
