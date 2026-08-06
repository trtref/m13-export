// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only
// @req SR-FLIGHT-EVENT-001 SR-BRD-MPILOT-H753-001

#include <cstddef>
#include <cstdint>
#include <cstring>

#include <gtest/gtest.h>

#include "boards/mpilot-h753/board_init.hpp"
#include "boards/mpilot-h753/sensor_buses_init.hpp"
#include "hal/i_can_bus.hpp"
#include "jihad/runtime/board_event_coordinator.hpp"
#include "jihad/runtime/board_event_l431_hal.hpp"

namespace brd = jihad::boards::mpilot_h753;
namespace hal = jihad::hal;
namespace rt = jihad::runtime;

namespace {

class RecordingCan final : public hal::ICanBus {
public:
  hal::HalStatus init(std::uint32_t bitrate_bps) override {
    ++init_calls;
    last_bitrate_bps = bitrate_bps;
    return init_status;
  }

  hal::HalStatus send_frame(const hal::CanFrame &frame) override {
    ++send_calls;
    last_tx = frame;
    return send_status;
  }

  hal::HalStatus recv_frame(hal::CanFrame *) override {
    return hal::HalStatus::TIMEOUT;
  }

  hal::HalStatus set_filter(std::uint32_t, std::uint32_t, bool) override {
    return hal::HalStatus::OK;
  }

  std::uint32_t rx_count() const override { return 0U; }
  std::uint32_t tx_count() const override {
    return static_cast<std::uint32_t>(send_calls);
  }
  std::uint32_t error_count() const override { return 0U; }
  const char *name() const override { return "recording-fdcan2"; }

  hal::HalStatus init_status{hal::HalStatus::OK};
  hal::HalStatus send_status{hal::HalStatus::OK};
  std::uint32_t last_bitrate_bps{0U};
  int init_calls{0};
  int send_calls{0};
  hal::CanFrame last_tx{};
};

void copy_text(char *target, std::size_t capacity, const char *source) {
  ASSERT_NE(target, nullptr);
  ASSERT_NE(source, nullptr);
  std::strncpy(target, source, capacity - 1U);
  target[capacity - 1U] = '\0';
}

rt::BoardEventRuntimePackage l431_package() {
  rt::BoardEventRuntimePackage package{};
  package.present = true;
  package.event_count = 1U;
  auto &event = package.events[0];
  copy_text(event.event_id, sizeof(event.event_id), "stage0-ignite");
  copy_text(event.board_endpoint_id, sizeof(event.board_endpoint_id),
            "endpoint/mpilot-h753/ignition");
  copy_text(event.driver_id, sizeof(event.driver_id),
            "driver/drivers_ignition_l431_fdcan_pending");
  copy_text(event.transport, sizeof(event.transport), "fdcan2");
  event.event_type = rt::BoardEventType::IgniteStage;
  event.endpoint_role = rt::BoardEventEndpointRole::PropulsionInterface;
  event.endpoint_index = 0U;
  event.continuity = rt::BoardEventContinuityPolicy::Required;
  event.acknowledgement = rt::BoardEventAcknowledgementPolicy::NotExpected;
  event.refusal_policy = rt::BoardEventRefusalPolicy::FailClosed;
  event.timeout_s = 2.0;
  event.max_attempts = 1U;
  event.predicate_count = 1U;
  event.predicates[0].kind = rt::BoardEventPredicateKind::OperatorRelease;
  return package;
}

rt::BoardEventRuntimeFacts released_facts(double now_s) {
  rt::BoardEventRuntimeFacts facts{};
  facts.now_s = now_s;
  facts.operator_release = true;
  return facts;
}

} // namespace

TEST(MpilotBoardEventHal, BoardInitPublishesFailClosedL431Transport) {
  brd::set_sensor_bus_factory(nullptr);
  RecordingCan can;
  brd::BoardPeripherals deps{};
  deps.board_event_can = &can;

  ASSERT_EQ(brd::board_init(deps), 0);
  EXPECT_EQ(can.init_calls, 1);
  EXPECT_EQ(can.last_bitrate_bps, 250'000U);
  EXPECT_TRUE(brd::board_init_report().board_event_transport_ready);
  EXPECT_NE(brd::board_event_hal(), nullptr);

  const auto package = l431_package();
  ASSERT_TRUE(brd::configure_board_event_hal_from_package(package));

  rt::BoardEventCoordinator coordinator;
  ASSERT_TRUE(coordinator.configure(package));
  EXPECT_EQ(coordinator.tick(released_facts(1.0), *brd::board_event_hal()),
            rt::BoardEventRuntimeStatus::RefusedFailClosed);
  EXPECT_EQ(can.send_calls, 0);
}

TEST(MpilotBoardEventHal, ArmedContinuousBindingSendsL431OnAndOffFrames) {
  brd::set_sensor_bus_factory(nullptr);
  RecordingCan can;
  brd::BoardPeripherals deps{};
  deps.board_event_can = &can;

  ASSERT_EQ(brd::board_init(deps), 0);
  const auto package = l431_package();
  ASSERT_TRUE(brd::configure_board_event_hal_from_package(package));
  brd::board_event_arm_endpoint(0U, true);
  brd::board_event_set_continuity(0U, true);

  rt::BoardEventCoordinator coordinator;
  ASSERT_TRUE(coordinator.configure(package));
  ASSERT_EQ(coordinator.tick(released_facts(1.0), *brd::board_event_hal()),
            rt::BoardEventRuntimeStatus::Ok);
  ASSERT_EQ(can.send_calls, 1);
  EXPECT_EQ(can.last_tx.id, 0x201U);
  EXPECT_FALSE(can.last_tx.extended);
  EXPECT_FALSE(can.last_tx.remote);
  ASSERT_EQ(can.last_tx.dlc, rt::kL431BoardEventFrameBytes);
  EXPECT_EQ(can.last_tx.data[0], 0xCCU);
  EXPECT_EQ(can.last_tx.data[1], 0xBAU);
  EXPECT_EQ(can.last_tx.data[2],
            static_cast<std::uint8_t>(rt::L431BoardEventCommand::FireOn));

  brd::board_event_service(6.1);
  ASSERT_EQ(can.send_calls, 2);
  EXPECT_EQ(can.last_tx.id, 0x201U);
  EXPECT_EQ(can.last_tx.data[2],
            static_cast<std::uint8_t>(rt::L431BoardEventCommand::FireOff));
}

TEST(MpilotBoardEventHal, UnsupportedDriverOrTransportIsRejectedClosed) {
  brd::set_sensor_bus_factory(nullptr);
  RecordingCan can;
  brd::BoardPeripherals deps{};
  deps.board_event_can = &can;

  ASSERT_EQ(brd::board_init(deps), 0);
  auto package = l431_package();
  copy_text(package.events[0].transport, sizeof(package.events[0].transport),
            "gpio");
  EXPECT_FALSE(brd::configure_board_event_hal_from_package(package));
  EXPECT_EQ(brd::board_event_hal(), nullptr);
}

