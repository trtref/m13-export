// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only
// @req SR-FLIGHT-EVENT-001

#include "jihad/runtime/board_event_l431_hal.hpp"

#include <gtest/gtest.h>

namespace {

using jihad::runtime::BoardEventCommand;
using jihad::runtime::BoardEventEndpointRole;
using jihad::runtime::BoardEventType;
using jihad::runtime::IBoardEventFrameTransport;
using jihad::runtime::L431BoardEventCommand;
using jihad::runtime::L431BoardEventEndpointConfig;
using jihad::runtime::L431BoardEventHal;
using jihad::runtime::L431BoardEventLine;
using jihad::runtime::encode_l431_board_event_frame;
using jihad::runtime::kL431BoardEventFrameBytes;

class RecordingFrameTransport final : public IBoardEventFrameTransport {
public:
    bool send_classic_can(
        std::uint32_t can_id,
        const std::uint8_t* data,
        std::size_t size) noexcept override {
        if (!accept || data == nullptr || size != kL431BoardEventFrameBytes) {
            return false;
        }
        last_can_id = can_id;
        for (std::size_t i = 0U; i < kL431BoardEventFrameBytes; ++i) {
            last_frame[i] = data[i];
        }
        send_count += 1U;
        return true;
    }

    bool accept = true;
    std::uint32_t send_count = 0U;
    std::uint32_t last_can_id = 0U;
    std::array<std::uint8_t, kL431BoardEventFrameBytes> last_frame{};
};

L431BoardEventEndpointConfig armed_fire_config() {
    L431BoardEventEndpointConfig config{};
    config.present = true;
    config.board_id = 1U;
    config.event_type = BoardEventType::IgniteStage;
    config.endpoint_role = BoardEventEndpointRole::PropulsionInterface;
    config.line = L431BoardEventLine::Fire;
    config.driver_ready = true;
    config.armed = true;
    config.continuity = true;
    config.acknowledgement = false;
    config.pulse_width_s = 0.5;
    return config;
}

}  // namespace

TEST(L431BoardEventHal, EncodesReferenceFramesWithCrc14Split) {
    std::array<std::uint8_t, kL431BoardEventFrameBytes> frame{};

    ASSERT_TRUE(encode_l431_board_event_frame(
        L431BoardEventCommand::FireOn, frame));
    EXPECT_EQ(frame, (std::array<std::uint8_t, kL431BoardEventFrameBytes>{
                         0xCCU, 0xBAU, 0x01U, 0x71U, 0x64U}));

    ASSERT_TRUE(encode_l431_board_event_frame(
        L431BoardEventCommand::Command70SOn, frame));
    EXPECT_EQ(frame, (std::array<std::uint8_t, kL431BoardEventFrameBytes>{
                         0xCCU, 0xBAU, 0x03U, 0x33U, 0x24U}));

    ASSERT_TRUE(encode_l431_board_event_frame(
        L431BoardEventCommand::SeparationOff, frame));
    EXPECT_EQ(frame, (std::array<std::uint8_t, kL431BoardEventFrameBytes>{
                         0xCCU, 0xBAU, 0x08U, 0x58U, 0x46U}));
}

TEST(L431BoardEventHal, RefusesUntilEndpointIsPresentReadyArmedAndContinuous) {
    RecordingFrameTransport transport;
    L431BoardEventHal hal{transport};
    L431BoardEventEndpointConfig config = armed_fire_config();
    config.armed = false;
    ASSERT_TRUE(hal.set_endpoint_config(0U, config));

    BoardEventCommand command{};
    command.event_type = BoardEventType::IgniteStage;
    command.endpoint_role = BoardEventEndpointRole::PropulsionInterface;
    command.endpoint_index = 0U;
    command.command_time_s = 10.0;

    EXPECT_FALSE(hal.endpoint_ready(0U));
    EXPECT_FALSE(hal.dispatch(command));
    EXPECT_EQ(transport.send_count, 0U);

    hal.arm_endpoint(0U, true);
    hal.set_continuity(0U, false);
    EXPECT_TRUE(hal.endpoint_ready(0U));
    EXPECT_FALSE(hal.continuity_ok(0U));
}

TEST(L431BoardEventHal, DispatchesMatchingArmedEndpointAndAutoTurnsOff) {
    RecordingFrameTransport transport;
    L431BoardEventHal hal{transport};
    ASSERT_TRUE(hal.set_endpoint_config(0U, armed_fire_config()));

    BoardEventCommand command{};
    command.event_type = BoardEventType::IgniteStage;
    command.endpoint_role = BoardEventEndpointRole::PropulsionInterface;
    command.endpoint_index = 0U;
    command.command_time_s = 10.0;

    EXPECT_TRUE(hal.dispatch(command));
    EXPECT_EQ(transport.send_count, 1U);
    EXPECT_EQ(transport.last_can_id, 0x201U);
    EXPECT_EQ(transport.last_frame,
              (std::array<std::uint8_t, kL431BoardEventFrameBytes>{
                  0xCCU, 0xBAU, 0x01U, 0x71U, 0x64U}));

    hal.service(10.49);
    EXPECT_EQ(transport.send_count, 1U);

    hal.service(10.5);
    EXPECT_EQ(transport.send_count, 2U);
    EXPECT_EQ(transport.last_frame,
              (std::array<std::uint8_t, kL431BoardEventFrameBytes>{
                  0xCCU, 0xBAU, 0x02U, 0x12U, 0x04U}));

    hal.service(11.0);
    EXPECT_EQ(transport.send_count, 2U);
}

TEST(L431BoardEventHal, RejectsWrongEventRoleAndTransportFailure) {
    RecordingFrameTransport transport;
    L431BoardEventHal hal{transport};
    ASSERT_TRUE(hal.set_endpoint_config(0U, armed_fire_config()));

    BoardEventCommand wrong_role{};
    wrong_role.event_type = BoardEventType::FirePyro;
    wrong_role.endpoint_role = BoardEventEndpointRole::Pyro;
    wrong_role.endpoint_index = 0U;
    wrong_role.command_time_s = 1.0;
    EXPECT_FALSE(hal.dispatch(wrong_role));
    EXPECT_EQ(transport.send_count, 0U);

    BoardEventCommand command{};
    command.event_type = BoardEventType::IgniteStage;
    command.endpoint_role = BoardEventEndpointRole::PropulsionInterface;
    command.endpoint_index = 0U;
    command.command_time_s = 2.0;
    transport.accept = false;
    EXPECT_FALSE(hal.dispatch(command));
    EXPECT_EQ(transport.send_count, 0U);
}

