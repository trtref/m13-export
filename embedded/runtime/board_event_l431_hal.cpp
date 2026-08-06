// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential

#include "jihad/runtime/board_event_l431_hal.hpp"

namespace jihad::runtime {

namespace {

constexpr std::uint8_t kFrameHeader0 = 0xCCU;
constexpr std::uint8_t kFrameHeader1 = 0xBAU;

void crc14_split_(
    const std::uint8_t* data,
    std::size_t size,
    std::uint8_t& low,
    std::uint8_t& high) noexcept {
    std::uint16_t crc = 0U;
    for (std::size_t n = 0U; n < size; ++n) {
        crc = static_cast<std::uint16_t>(
            crc ^ static_cast<std::uint16_t>(
                      static_cast<std::uint16_t>(data[n]) << 8U));
        for (std::uint8_t bit = 0U; bit < 8U; ++bit) {
            if ((crc & 0x8000U) != 0U) {
                crc = static_cast<std::uint16_t>(
                    static_cast<std::uint16_t>(crc << 1U) ^ 0x1021U);
            } else {
                crc = static_cast<std::uint16_t>(crc << 1U);
            }
        }
    }
    crc = static_cast<std::uint16_t>(crc & 0x3FFFU);
    low = static_cast<std::uint8_t>(crc & 0x7FU);
    high = static_cast<std::uint8_t>((crc >> 7U) & 0x7FU);
}

}  // namespace

bool encode_l431_board_event_frame(
    L431BoardEventCommand command,
    std::array<std::uint8_t, kL431BoardEventFrameBytes>& out) noexcept {
    const std::uint8_t cmd = static_cast<std::uint8_t>(command);
    switch (command) {
        case L431BoardEventCommand::FireOn:
        case L431BoardEventCommand::FireOff:
        case L431BoardEventCommand::Command70SOn:
        case L431BoardEventCommand::Command70SOff:
        case L431BoardEventCommand::SeparationOn:
        case L431BoardEventCommand::SeparationOff:
            break;
        default:
            return false;
    }
    out = {kFrameHeader0, kFrameHeader1, cmd, 0U, 0U};
    crc14_split_(out.data(), 3U, out[3], out[4]);
    return true;
}

L431BoardEventHal::L431BoardEventHal(
    IBoardEventFrameTransport& transport) noexcept
    : transport_(transport) {}

bool L431BoardEventHal::valid_board_id_(std::uint8_t board_id) noexcept {
    return board_id >= 1U && board_id <= 4U;
}

bool L431BoardEventHal::on_off_commands_(
    L431BoardEventLine line,
    L431BoardEventCommand& on,
    L431BoardEventCommand& off) noexcept {
    switch (line) {
        case L431BoardEventLine::Fire:
            on = L431BoardEventCommand::FireOn;
            off = L431BoardEventCommand::FireOff;
            return true;
        case L431BoardEventLine::Command70S:
            on = L431BoardEventCommand::Command70SOn;
            off = L431BoardEventCommand::Command70SOff;
            return true;
        case L431BoardEventLine::Separation:
            on = L431BoardEventCommand::SeparationOn;
            off = L431BoardEventCommand::SeparationOff;
            return true;
    }
    return false;
}

bool L431BoardEventHal::set_endpoint_config(
    std::uint8_t endpoint_index,
    const L431BoardEventEndpointConfig& config) noexcept {
    if (endpoint_index >= endpoints_.size() ||
        !valid_board_id_(config.board_id)) {
        return false;
    }
    L431BoardEventCommand on{};
    L431BoardEventCommand off{};
    if (!on_off_commands_(config.line, on, off)) {
        return false;
    }
    endpoints_[endpoint_index] = config;
    active_[endpoint_index] = false;
    active_until_s_[endpoint_index] = 0.0;
    return true;
}

void L431BoardEventHal::reset() noexcept {
    endpoints_ = {};
    active_ = {};
    active_until_s_ = {};
}

void L431BoardEventHal::set_driver_ready(
    std::uint8_t endpoint_index,
    bool ready) noexcept {
    if (endpoint_index < endpoints_.size()) {
        endpoints_[endpoint_index].driver_ready = ready;
    }
}

void L431BoardEventHal::arm_endpoint(
    std::uint8_t endpoint_index,
    bool armed) noexcept {
    if (endpoint_index < endpoints_.size()) {
        endpoints_[endpoint_index].armed = armed;
    }
}

void L431BoardEventHal::set_continuity(
    std::uint8_t endpoint_index,
    bool ok) noexcept {
    if (endpoint_index < endpoints_.size()) {
        endpoints_[endpoint_index].continuity = ok;
    }
}

void L431BoardEventHal::set_acknowledgement(
    std::uint8_t endpoint_index,
    bool ack) noexcept {
    if (endpoint_index < endpoints_.size()) {
        endpoints_[endpoint_index].acknowledgement = ack;
    }
}

bool L431BoardEventHal::endpoint_ready(
    std::uint8_t endpoint_index) const noexcept {
    if (endpoint_index >= endpoints_.size()) return false;
    const L431BoardEventEndpointConfig& config = endpoints_[endpoint_index];
    return config.present && config.driver_ready && config.armed &&
           valid_board_id_(config.board_id);
}

bool L431BoardEventHal::continuity_ok(
    std::uint8_t endpoint_index) const noexcept {
    return endpoint_index < endpoints_.size() &&
           endpoints_[endpoint_index].continuity;
}

bool L431BoardEventHal::acknowledgement_received(
    std::uint8_t endpoint_index) const noexcept {
    return endpoint_index < endpoints_.size() &&
           endpoints_[endpoint_index].acknowledgement;
}

bool L431BoardEventHal::send_command_(
    const L431BoardEventEndpointConfig& config,
    L431BoardEventCommand command) noexcept {
    std::array<std::uint8_t, kL431BoardEventFrameBytes> frame{};
    if (!encode_l431_board_event_frame(command, frame)) return false;
    const std::uint32_t can_id =
        kL431BoardEventCanIdBase + static_cast<std::uint32_t>(config.board_id);
    return transport_.send_classic_can(can_id, frame.data(), frame.size());
}

bool L431BoardEventHal::dispatch(
    const BoardEventCommand& command) noexcept {
    if (command.endpoint_index >= endpoints_.size()) return false;
    L431BoardEventEndpointConfig& config = endpoints_[command.endpoint_index];
    if (!endpoint_ready(command.endpoint_index) ||
        command.event_type != config.event_type ||
        command.endpoint_role != config.endpoint_role) {
        return false;
    }
    L431BoardEventCommand on{};
    L431BoardEventCommand off{};
    if (!on_off_commands_(config.line, on, off)) return false;
    if (!send_command_(config, on)) return false;
    if (config.pulse_width_s > 0.0) {
        active_[command.endpoint_index] = true;
        active_until_s_[command.endpoint_index] =
            command.command_time_s + config.pulse_width_s;
    }
    return true;
}

void L431BoardEventHal::service(double now_s) noexcept {
    for (std::uint8_t endpoint_index = 0U;
         endpoint_index < endpoints_.size(); ++endpoint_index) {
        if (!active_[endpoint_index] ||
            now_s < active_until_s_[endpoint_index]) {
            continue;
        }
        active_[endpoint_index] = false;
        L431BoardEventCommand on{};
        L431BoardEventCommand off{};
        if (!on_off_commands_(endpoints_[endpoint_index].line, on, off)) {
            continue;
        }
        (void)send_command_(endpoints_[endpoint_index], off);
    }
}

}  // namespace jihad::runtime
