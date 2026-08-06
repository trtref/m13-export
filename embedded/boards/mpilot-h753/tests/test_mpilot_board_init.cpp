// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only
// @req SR-BRD-MPILOT-H753-001 SR-BOOT-001

#include <cstdint>

#include <gtest/gtest.h>

#include "boards/mpilot-h753/board_init.hpp"
#include "boards/mpilot-h753/sensor_buses_init.hpp"
#include "hal/hal_types.hpp"
#include "jihad/runtime/imu_source.hpp"

namespace brd = jihad::boards::mpilot_h753;
namespace hal = jihad::hal;

namespace {

class FakeImu final : public hal::IIMU {
public:
  explicit FakeImu(double marker = 1.0) : marker_(marker) {}

  hal::HalStatus init() override {
    ++init_calls;
    return init_status;
  }
  hal::ImuSample read() override {
    ++read_calls;
    hal::ImuSample sample{};
    sample.gyro_rad_s = {marker_, marker_ + 0.1, marker_ + 0.2};
    sample.accel_m_s2 = {marker_ + 1.0, marker_ + 1.1, marker_ + 1.2};
    sample.timestamp_us = static_cast<hal::Timestamp>(read_calls) * 1'000U;
    sample.sample_count = static_cast<std::uint32_t>(read_calls);
    sample.status = hal::HalStatus::OK;
    return sample;
  }
  double nominal_rate_hz() const override { return 2000.0; }
  const char *name() const override { return "fake-imu"; }
  hal::HalStatus init_status{hal::HalStatus::OK};
  int init_calls{0};
  int read_calls{0};

private:
  double marker_;
};

class FakeMag final : public hal::IMag {
public:
  hal::HalStatus init() override {
    ++init_calls;
    return init_status;
  }
  hal::MagSample read() override { return {}; }
  double nominal_rate_hz() const override { return 20.0; }
  const char *name() const override { return "fake-mag"; }
  hal::HalStatus init_status{hal::HalStatus::OK};
  int init_calls{0};
};

class FakeBaro final : public hal::IBaro {
public:
  hal::HalStatus init() override {
    ++init_calls;
    return init_status;
  }
  hal::BaroSample read() override { return {}; }
  double nominal_rate_hz() const override { return 50.0; }
  const char *name() const override { return "fake-baro"; }
  hal::HalStatus init_status{hal::HalStatus::OK};
  int init_calls{0};
};

class FakePower final : public hal::IPower {
public:
  explicit FakePower(double voltage) : voltage_(voltage) {}
  hal::HalStatus init() override {
    ++init_calls;
    return init_status;
  }
  hal::PowerSample read() override {
    hal::PowerSample sample{};
    sample.status = hal::HalStatus::OK;
    sample.voltage_v = voltage_;
    return sample;
  }
  double nominal_rate_hz() const override { return 50.0; }
  const char *name() const override { return "fake-power"; }
  hal::HalStatus init_status{hal::HalStatus::OK};
  int init_calls{0};

private:
  double voltage_;
};

class FakeStorage final : public hal::IStorage {
public:
  hal::HalStatus init() override {
    ++init_calls;
    return init_status;
  }
  hal::HalStatus read(std::uint32_t, std::uint8_t *, std::uint32_t) override {
    return hal::HalStatus::OK;
  }
  hal::HalStatus write(std::uint32_t, const std::uint8_t *,
                       std::uint32_t) override {
    return hal::HalStatus::OK;
  }
  std::uint32_t capacity_bytes() const override { return 65'536U; }
  const char *name() const override { return "fake-fram"; }
  hal::HalStatus init_status{hal::HalStatus::OK};
  int init_calls{0};
};

class FakeGps final : public hal::IGPS {
public:
  hal::HalStatus init() override {
    ++init_calls;
    return init_status;
  }
  hal::GpsFix read() override { return {}; }
  double nominal_rate_hz() const override { return 9.0; }
  const char *name() const override { return "fake-dronecan-gps"; }
  hal::HalStatus init_status{hal::HalStatus::OK};
  int init_calls{0};
};

class FakeServo final : public hal::IServo {
public:
  hal::HalStatus init() override {
    ++init_calls;
    return init_status;
  }
  hal::HalStatus write(const hal::ServoCommand &) override {
    return hal::HalStatus::OK;
  }
  hal::ServoFeedback read_feedback() override { return {}; }
  double min_angle_rad() const override { return -0.4; }
  double max_angle_rad() const override { return 0.4; }
  unsigned num_channels() const override { return 4U; }
  const char *name() const override { return "fake-servo"; }
  hal::HalStatus init_status{hal::HalStatus::OK};
  int init_calls{0};
};

class FakeComm final : public hal::IComm {
public:
  hal::HalStatus init() override {
    ++init_calls;
    return init_status;
  }
  hal::HalStatus send(const std::uint8_t *, std::size_t) override {
    return hal::HalStatus::OK;
  }
  hal::HalStatus recv(std::uint8_t *, std::size_t,
                      std::size_t *bytes_read) override {
    if (bytes_read != nullptr) {
      *bytes_read = 0U;
    }
    return hal::HalStatus::OK;
  }
  hal::LinkStatus link_status() override { return {}; }
  hal::LinkRole role() const override {
    return hal::LinkRole::TELEMETRY_DOWNLINK;
  }
  const char *name() const override { return "fake-rfd900x"; }
  hal::HalStatus init_status{hal::HalStatus::OK};
  int init_calls{0};
};

class FakeEthernetPhy final : public hal::IEthernetPhy {
public:
  hal::HalStatus init() noexcept override {
    ++init_calls;
    return init_status;
  }
  hal::EthernetPhyLink read_link() noexcept override { return {}; }
  const char *name() const noexcept override { return "fake-lan8742"; }
  hal::HalStatus init_status{hal::HalStatus::OK};
  int init_calls{0};
};

class FakePresenceMonitor final : public hal::IPresenceMonitor {
public:
  hal::HalStatus init() noexcept override {
    ++init_calls;
    return init_status;
  }
  hal::HalStatus request_check(std::uint32_t now_ms) noexcept override {
    ++request_calls;
    state.state = hal::PresenceState::AwaitingReply;
    state.last_request_ms = now_ms;
    return hal::HalStatus::OK;
  }
  hal::HalStatus poll(std::uint32_t) noexcept override {
    ++poll_calls;
    return hal::HalStatus::TIMEOUT;
  }
  hal::PresenceMonitorStatus status() const noexcept override { return state; }
  const char *name() const noexcept override { return "fake-presence"; }

  hal::HalStatus init_status{hal::HalStatus::OK};
  hal::PresenceMonitorStatus state{};
  int init_calls{0};
  int request_calls{0};
  int poll_calls{0};
};

class FakeSerial final : public hal::ISerial {
public:
  hal::HalStatus open(const char *, const hal::SerialConfig &) override {
    open_ = true;
    return hal::HalStatus::OK;
  }
  hal::HalStatus close() override {
    open_ = false;
    return hal::HalStatus::OK;
  }
  hal::HalStatus write(const std::uint8_t *, std::size_t len,
                       std::size_t *written) override {
    if (written != nullptr) {
      *written = len;
    }
    return open_ ? hal::HalStatus::OK : hal::HalStatus::NOT_INITIALIZED;
  }
  hal::HalStatus read(std::uint8_t *, std::size_t,
                      std::size_t *read_count) override {
    if (read_count != nullptr) {
      *read_count = 0U;
    }
    return open_ ? hal::HalStatus::TIMEOUT
                 : hal::HalStatus::NOT_INITIALIZED;
  }
  std::size_t bytes_available() override { return 0U; }
  bool is_open() const override { return open_; }
  const char *name() const override { return "fake-uart8-seeker"; }

private:
  bool open_{false};
};

class FakeClockFactory final : public brd::SensorBusFactory {
public:
  hal::ISpi *open_spi(brd::SpiBus) noexcept override { return nullptr; }
  hal::II2c *open_i2c(brd::I2cBus) noexcept override { return nullptr; }
  hal::ISerial *open_uart(brd::UartBus) noexcept override { return nullptr; }
  hal::ICanBus *open_can(brd::CanBus) noexcept override { return nullptr; }
  void delay_us(std::uint32_t) noexcept override {}
  std::uint64_t timestamp_us() noexcept override { return now_us; }

  std::uint64_t now_us{0U};
};

void reset_board() {
  brd::set_sensor_bus_factory(nullptr);
  brd::attach_brownout_power_source(nullptr);
}

class MpilotBoardInit : public ::testing::Test {
protected:
  void SetUp() override { reset_board(); }
  void TearDown() override { reset_board(); }
};

} // namespace

TEST_F(MpilotBoardInit, FoundationBootsWithoutClaimingPendingDevices) {
  ASSERT_EQ(brd::board_init(brd::BoardPeripherals{}), 0);
  const auto &report = brd::board_init_report();
  EXPECT_TRUE(report.foundation_ok);
  EXPECT_EQ(report.alive_imu_count(), 0U);
  EXPECT_FALSE(report.imu_quorum_ready);
  EXPECT_FALSE(report.mag_ready);
  EXPECT_FALSE(report.baro_ready);
  EXPECT_FALSE(report.power_pm1_ready);
  EXPECT_FALSE(report.power_pm2_ready);
  EXPECT_FALSE(report.config_fram_ready);
  EXPECT_FALSE(report.gps_primary_ready);
  EXPECT_FALSE(report.gps_redundant_ready);
  EXPECT_FALSE(report.servo_ready);
  EXPECT_FALSE(report.telemetry_ready);
  EXPECT_FALSE(report.ethernet_phy_ready);
  EXPECT_FALSE(report.fuze_presence_ready);
  EXPECT_FALSE(report.seeker_serial_ready);
  ASSERT_NE(brd::imu_source_a(), nullptr);
  ASSERT_NE(brd::imu_source_b(), nullptr);
  ASSERT_NE(brd::imu_source_c(), nullptr);
  EXPECT_NE(brd::imu_voter(), nullptr);
  EXPECT_FALSE(brd::imu_source_a()->latest().valid);
  EXPECT_FALSE(brd::imu_source_b()->latest().valid);
  EXPECT_FALSE(brd::imu_source_c()->latest().valid);
}

TEST_F(MpilotBoardInit, InjectedPeripheralSetIsInitializedAndReachable) {
  FakeImu primary{1.0};
  FakeImu redundant0{2.0};
  FakeImu redundant1{3.0};
  FakeMag mag;
  FakeBaro baro;
  FakePower power1{5.1};
  FakePower power2{5.0};
  FakeStorage fram;
  FakeGps gps_primary;
  FakeGps gps_redundant;
  FakeServo servo;
  FakeComm telemetry;
  FakeEthernetPhy ethernet_phy;
  FakePresenceMonitor fuze_presence;
  FakeSerial seeker_serial;
  const hal::SerialConfig seeker_config{115'200U, 8U, hal::Parity::NONE,
                                        hal::StopBits::ONE, false};
  ASSERT_EQ(seeker_serial.open("UART8:SEEKER", seeker_config),
            hal::HalStatus::OK);

  brd::BoardPeripherals deps{};
  deps.imu_primary = &primary;
  deps.imu_redundant_0 = &redundant0;
  deps.imu_redundant_1 = &redundant1;
  deps.mag = &mag;
  deps.baro = &baro;
  deps.power_pm1 = &power1;
  deps.power_pm2 = &power2;
  deps.config_fram = &fram;
  deps.gps_primary = &gps_primary;
  deps.gps_redundant = &gps_redundant;
  deps.servo = &servo;
  deps.telemetry = &telemetry;
  deps.ethernet_phy = &ethernet_phy;
  deps.fuze_presence = &fuze_presence;
  deps.seeker_serial = &seeker_serial;

  ASSERT_EQ(brd::board_init(deps), 0);
  const auto &report = brd::board_init_report();
  EXPECT_TRUE(report.foundation_ok);
  EXPECT_EQ(report.alive_imu_count(), 3U);
  EXPECT_TRUE(report.imu_quorum_ready);
  EXPECT_TRUE(report.mag_ready);
  EXPECT_TRUE(report.baro_ready);
  EXPECT_TRUE(report.power_pm1_ready);
  EXPECT_TRUE(report.power_pm2_ready);
  EXPECT_TRUE(report.config_fram_ready);
  EXPECT_TRUE(report.gps_primary_ready);
  EXPECT_TRUE(report.gps_redundant_ready);
  EXPECT_TRUE(report.servo_ready);
  EXPECT_TRUE(report.telemetry_ready);
  EXPECT_TRUE(report.ethernet_phy_ready);
  EXPECT_TRUE(report.fuze_presence_ready);
  EXPECT_TRUE(report.seeker_serial_ready);
  EXPECT_EQ(brd::imu_primary(), &primary);
  EXPECT_EQ(brd::imu_redundant_0(), &redundant0);
  EXPECT_EQ(brd::imu_redundant_1(), &redundant1);
  EXPECT_EQ(brd::mag(), &mag);
  EXPECT_EQ(brd::baro(), &baro);
  EXPECT_EQ(brd::power_pm1(), &power1);
  EXPECT_EQ(brd::power_pm2(), &power2);
  EXPECT_EQ(brd::config_fram(), &fram);
  EXPECT_EQ(brd::gps_primary(), &gps_primary);
  EXPECT_EQ(brd::gps_redundant(), &gps_redundant);
  EXPECT_EQ(brd::servo(), &servo);
  EXPECT_EQ(brd::telemetry(), &telemetry);
  EXPECT_EQ(brd::ethernet_phy(), &ethernet_phy);
  EXPECT_EQ(brd::fuze_presence(), &fuze_presence);
  EXPECT_EQ(brd::seeker_serial(), &seeker_serial);
  EXPECT_EQ(fuze_presence.init_calls, 1);

  ASSERT_NE(brd::imu_source_a(), nullptr);
  ASSERT_NE(brd::imu_source_b(), nullptr);
  ASSERT_NE(brd::imu_source_c(), nullptr);
  EXPECT_NE(brd::imu_voter(), nullptr);
  const auto sample_a = brd::imu_source_a()->latest();
  const auto sample_b = brd::imu_source_b()->latest();
  const auto sample_c = brd::imu_source_c()->latest();
  ASSERT_TRUE(sample_a.valid);
  ASSERT_TRUE(sample_b.valid);
  ASSERT_TRUE(sample_c.valid);
  EXPECT_DOUBLE_EQ(sample_a.angular_velocity.x(), 1.0);
  EXPECT_DOUBLE_EQ(sample_b.angular_velocity.x(), 2.0);
  EXPECT_DOUBLE_EQ(sample_c.angular_velocity.x(), 3.0);
}

TEST_F(MpilotBoardInit, FailedImuInitIsDetachedFromRuntimeSource) {
  FakeImu primary{7.0};
  primary.init_status = hal::HalStatus::BUS_ERROR;
  brd::BoardPeripherals deps{};
  deps.imu_primary = &primary;

  ASSERT_EQ(brd::board_init(deps), 0);
  EXPECT_FALSE(brd::board_init_report().imu_primary_ready);
  ASSERT_NE(brd::imu_source_a(), nullptr);
  EXPECT_FALSE(brd::imu_source_a()->latest().valid);
  EXPECT_EQ(primary.read_calls, 0);
}

TEST_F(MpilotBoardInit, OneImuDoesNotFabricateQuorum) {
  FakeImu redundant0;
  brd::BoardPeripherals deps{};
  deps.imu_redundant_0 = &redundant0;

  ASSERT_EQ(brd::board_init(deps), 0);
  EXPECT_EQ(brd::board_init_report().alive_imu_count(), 1U);
  EXPECT_FALSE(brd::board_init_report().imu_quorum_ready);
}

TEST_F(MpilotBoardInit, HealthTickConsumesSafePresenceMonitor) {
  FakeClockFactory clock;
  FakePresenceMonitor presence;
  brd::set_sensor_bus_factory(&clock);
  brd::BoardPeripherals deps{};
  deps.fuze_presence = &presence;

  ASSERT_EQ(brd::board_init(deps), 0);
  ASSERT_TRUE(brd::board_init_report().fuze_presence_ready);
  brd::fuze_presence_health_tick();

  EXPECT_EQ(presence.poll_calls, 1);
  EXPECT_EQ(presence.request_calls, 1);
  EXPECT_EQ(presence.status().state, hal::PresenceState::AwaitingReply);
}

TEST_F(MpilotBoardInit, SensorFailureIsVisibleAndNonFatalAtPrototypeStage) {
  FakeBaro baro;
  baro.init_status = hal::HalStatus::BUS_ERROR;
  brd::BoardPeripherals deps{};
  deps.baro = &baro;

  EXPECT_EQ(brd::board_init(deps), 0);
  EXPECT_FALSE(brd::board_init_report().baro_ready);
  EXPECT_EQ(baro.init_calls, 1);
  EXPECT_EQ(brd::baro(), &baro);
}

TEST_F(MpilotBoardInit, PrimaryPowerFeedsBrownoutObservability) {
  FakePower power1{5.2};
  brd::BoardPeripherals deps{};
  deps.power_pm1 = &power1;

  ASSERT_EQ(brd::board_init(deps), 0);
  EXPECT_TRUE(brd::brownout_is_power_source_attached());
  EXPECT_EQ(brd::brownout_last_voltage_mv(), 5200U);
}
