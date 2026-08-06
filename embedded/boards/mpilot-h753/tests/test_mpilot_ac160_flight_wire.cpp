// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only
// @req SR-DRV-AC160-001 SR-RT-FLIGHT-TASKS-001 Rule #16 Rule #99

#include <cstddef>
#include <cstdint>
#include <vector>

#include <gtest/gtest.h>

#include "drivers/actuator/ac160_uart/ac160_uart_driver.hpp"
#include "jihad/runtime/servo_actuator_sink.hpp"

namespace ac = jihad::drivers::ac160_uart;
namespace hal = jihad::hal;
namespace runtime = jihad::runtime;

namespace {

class RecordingSerial final : public hal::ISerial {
public:
  hal::HalStatus open(const char *, const hal::SerialConfig &) override {
    open_ = true;
    return hal::HalStatus::OK;
  }
  hal::HalStatus close() override {
    open_ = false;
    return hal::HalStatus::OK;
  }
  hal::HalStatus write(const std::uint8_t *data, std::size_t size,
                       std::size_t *written) override {
    bytes.insert(bytes.end(), data, data + size);
    if (written != nullptr) {
      *written = size;
    }
    return hal::HalStatus::OK;
  }
  hal::HalStatus read(std::uint8_t *, std::size_t,
                      std::size_t *read_count) override {
    if (read_count != nullptr) {
      *read_count = 0U;
    }
    return hal::HalStatus::TIMEOUT;
  }
  std::size_t bytes_available() override { return 0U; }
  bool is_open() const override { return open_; }
  const char *name() const override { return "recording-uart"; }

  std::vector<std::uint8_t> bytes{};

private:
  bool open_{false};
};

} // namespace

TEST(MpilotAc160FlightWire, GncFinVectorReachesFourProtocolFramesInOrder) {
  RecordingSerial uart4;
  RecordingSerial usart3;
  RecordingSerial uart7;
  ac::Ac160Config config{};
  config.command_bus = &uart4;
  config.feedback_buses = {&uart4, &usart3, &uart7};
  ac::Ac160UartDriver driver{config};
  ASSERT_EQ(driver.init(), hal::HalStatus::OK);
  runtime::ServoActuatorSink sink{driver};

  jihad::gnc::ActuatorCmd command{};
  command.fin_deflections[0] = 0.0;
  command.fin_deflections[1] = ac::kRadPerDegree;
  command.fin_deflections[2] = -ac::kRadPerDegree;
  command.fin_deflections[3] = 25.0 * ac::kRadPerDegree;
  const auto result = sink.apply(command, 42'000U);

  ASSERT_TRUE(result.accepted());
  ASSERT_EQ(sink.write_count(), 1U);
  ASSERT_EQ(uart4.bytes.size(), ac::kServoCount * ac::kRequestFrameBytes);
  for (std::size_t index = 0U; index < ac::kServoCount; ++index) {
    const auto offset = index * ac::kRequestFrameBytes;
    EXPECT_EQ(uart4.bytes[offset],
              ac::Ac160UartDriver::header_for(
                  0x88U, static_cast<std::uint16_t>(index + 1U)));
    EXPECT_EQ(uart4.bytes[offset + 1U], index + 1U);
  }
}
