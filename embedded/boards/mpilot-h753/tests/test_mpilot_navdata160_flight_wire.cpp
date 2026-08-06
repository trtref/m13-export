// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only
// @req SR-DRV-NAVDATA160-001 SR-HW-IMU-VOTE-001
// @req SR-RT-FLIGHT-TASKS-001 Rule #10 Rule #16 Rule #96

#include <cstring>

#include <gtest/gtest.h>

#include "boards/mpilot-h753/board_init.hpp"
#include "flight_bindings.hpp"
#include "hal/i_baro.hpp"
#include "hal/i_gps.hpp"
#include "hal/i_imu.hpp"
#include "hal/i_mag.hpp"
#include "hal/i_serial.hpp"
#include "hal/i_servo.hpp"

namespace brd = jihad::boards::mpilot_h753;
namespace firmware = jihad::firmware;
namespace hal = jihad::hal;
namespace runtime = jihad::runtime;

namespace {

class ReadyImu final : public hal::IIMU {
public:
  explicit ReadyImu(double marker) : marker_(marker) {}

  hal::HalStatus init() override {
    initialized = true;
    return hal::HalStatus::OK;
  }
  hal::ImuSample read() override {
    ++sample_count_;
    hal::ImuSample sample{};
    sample.gyro_rad_s = {marker_, marker_ + 0.1, marker_ + 0.2};
    sample.accel_m_s2 = {marker_ + 1.0, marker_ + 1.1, marker_ + 1.2};
    sample.timestamp_us = static_cast<hal::Timestamp>(sample_count_) * 1'000U;
    sample.sample_count = sample_count_;
    sample.status = hal::HalStatus::OK;
    return sample;
  }
  double nominal_rate_hz() const override { return 2'000.0; }
  const char *name() const override { return "ready-mpilot-imu"; }

  bool initialized{false};

private:
  double marker_;
  std::uint32_t sample_count_{0U};
};

class ReadyMag final : public hal::IMag {
public:
  hal::HalStatus init() override {
    initialized = true;
    return hal::HalStatus::OK;
  }
  hal::MagSample read() override { return {}; }
  double nominal_rate_hz() const override { return 100.0; }
  const char *name() const override { return "ready-bmm150"; }

  bool initialized{false};
};

class ReadyBaro final : public hal::IBaro {
public:
  hal::HalStatus init() override {
    initialized = true;
    return hal::HalStatus::OK;
  }
  hal::BaroSample read() override { return {}; }
  double nominal_rate_hz() const override { return 100.0; }
  const char *name() const override { return "ready-bmp388"; }

  bool initialized{false};
};

class ReadyServo final : public hal::IServo {
public:
  hal::HalStatus init() override {
    initialized = true;
    return hal::HalStatus::OK;
  }
  hal::HalStatus write(const hal::ServoCommand &) override {
    return hal::HalStatus::OK;
  }
  hal::ServoFeedback read_feedback() override { return {}; }
  hal::ServoFeedbackKind feedback_kind() const noexcept override {
    return hal::ServoFeedbackKind::Measured;
  }
  double min_angle_rad() const override { return -0.4; }
  double max_angle_rad() const override { return 0.4; }
  unsigned num_channels() const override { return 4U; }
  const char *name() const override { return "ready-ac160"; }

  bool initialized{false};
};

class ReadyGps final : public hal::IGPS {
public:
  hal::HalStatus init() override {
    initialized = true;
    return hal::HalStatus::OK;
  }
  hal::GpsFix read() override { return {}; }
  double nominal_rate_hz() const override { return 5.0; }
  const char *name() const override { return "ready-navdata160"; }

  bool initialized{false};
};

class OpenSeekerSerial final : public hal::ISerial {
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
  const char *name() const override { return "open-uart8-seeker"; }

private:
  bool open_{false};
};

class CapturingTelemetry final : public hal::IComm {
public:
  hal::HalStatus init() override {
    initialized = true;
    return hal::HalStatus::OK;
  }
  hal::HalStatus send(const std::uint8_t *data, std::size_t len) override {
    ++send_calls;
    last_len = len;
    first_byte = len > 0U ? data[0] : 0U;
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
  const char *name() const override { return "capturing-rfd900x"; }

  bool initialized{false};
  std::size_t send_calls{0U};
  std::size_t last_len{0U};
  std::uint8_t first_byte{0U};
};

template <std::size_t Capacity>
void set_text(char (&target)[Capacity], const char *value) noexcept {
  std::strncpy(target, value, Capacity - 1U);
  target[Capacity - 1U] = '\0';
}

struct RuntimePackages final {
  runtime::FlightGncRuntimePackage gnc{};
};

RuntimePackages runtime_packages(bool ir_seeker = false) noexcept {
  RuntimePackages packages{};
  set_text(packages.gnc.navigation_id, "ekf15");
  set_text(packages.gnc.control_id, "pid-cascade");
  set_text(packages.gnc.allocation_id, "fins");
  packages.gnc.guidance_segment_count = 1U;
  set_text(packages.gnc.guidance_program[0].law_id, "pn");
  set_text(packages.gnc.guidance_program[0].guard_id, "immediate");
  set_text(packages.gnc.guidance_program[0].reference_epoch, "law_default");
  set_text(packages.gnc.guidance_program[0].preactivation_policy,
           "law_default");
  set_text(packages.gnc.guidance_program[0].reset_policy, "law_default");
  packages.gnc.scheduler_rates = {250.0, 50.0, 250.0, 250.0, 10.0, 10.0};
  for (std::size_t phase = 0U; phase < 3U; ++phase) {
    for (std::size_t sensor = 0U; sensor < 4U; ++sensor) {
      auto &row = packages.gnc.sensor_acceptance[
          packages.gnc.sensor_acceptance_count++];
      row.phase = static_cast<runtime::FlightSensorPhase>(phase);
      row.sensor = static_cast<runtime::FlightSensorKind>(sensor);
      row.accepted = true;
    }
  }
  if (ir_seeker) {
    packages.gnc.seeker.present = true;
    set_text(packages.gnc.seeker.kind, "IR");
    set_text(packages.gnc.seeker.activation_guard, "immediate");
  }
  return packages;
}

} // namespace

TEST(MpilotNavData160FlightWire,
     TripleImuHalAdaptersReachGncBindings) {
  ReadyImu primary{1.0};
  ReadyImu redundant0{2.0};
  ReadyImu redundant1{3.0};
  ReadyGps gps;
  ReadyMag mag;
  ReadyBaro baro;
  ReadyServo servo;
  brd::BoardPeripherals peripherals{};
  peripherals.imu_primary = &primary;
  peripherals.imu_redundant_0 = &redundant0;
  peripherals.imu_redundant_1 = &redundant1;
  peripherals.gps_primary = &gps;
  peripherals.mag = &mag;
  peripherals.baro = &baro;
  peripherals.servo = &servo;

  ASSERT_EQ(brd::board_init(peripherals), 0);
  ASSERT_TRUE(brd::board_init_report().imu_quorum_ready);
  ASSERT_TRUE(primary.initialized);
  ASSERT_TRUE(redundant0.initialized);
  ASSERT_TRUE(redundant1.initialized);

  const auto packages = runtime_packages();
  auto owned = firmware::build_flight_bindings(packages.gnc);

  ASSERT_NE(owned.bindings.imu, nullptr);
  ASSERT_NE(owned.bindings.imu_b, nullptr);
  ASSERT_NE(owned.bindings.imu_c, nullptr);
  ASSERT_NE(owned.bindings.voter, nullptr);
  EXPECT_DOUBLE_EQ(owned.bindings.imu->latest().angular_velocity.x(), 1.0);
  EXPECT_DOUBLE_EQ(owned.bindings.imu_b->latest().angular_velocity.x(), 2.0);
  EXPECT_DOUBLE_EQ(owned.bindings.imu_c->latest().angular_velocity.x(), 3.0);
  EXPECT_NE(owned.bindings.nav, nullptr);
  EXPECT_NE(owned.bindings.guidance, nullptr);
  EXPECT_NE(owned.bindings.autopilot, nullptr);
  EXPECT_NE(owned.bindings.allocator, nullptr);
}

TEST(MpilotNavData160FlightWire, BoardPrimaryGpsReachesFlightBindings) {
  ReadyGps gps;
  brd::BoardPeripherals peripherals{};
  peripherals.gps_primary = &gps;

  ASSERT_EQ(brd::board_init(peripherals), 0);
  ASSERT_TRUE(gps.initialized);
  ASSERT_EQ(brd::gps_primary(), &gps);

  const auto packages = runtime_packages();
  auto owned = firmware::build_flight_bindings(packages.gnc);

  EXPECT_EQ(owned.bindings.gps, &gps);
}

TEST(MpilotNavData160FlightWire, Uart8SerialIrSeekerReachesFlightBindings) {
  OpenSeekerSerial serial;
  const hal::SerialConfig config{115'200U, 8U, hal::Parity::NONE,
                                 hal::StopBits::ONE, false};
  ASSERT_EQ(serial.open("UART8:SEEKER", config), hal::HalStatus::OK);

  brd::BoardPeripherals peripherals{};
  peripherals.seeker_serial = &serial;
  ASSERT_EQ(brd::board_init(peripherals), 0);
  ASSERT_TRUE(brd::board_init_report().seeker_serial_ready);
  ASSERT_EQ(brd::seeker_serial(), &serial);

  const auto packages = runtime_packages(true);
  auto owned = firmware::build_flight_bindings(packages.gnc);

  ASSERT_NE(owned.seeker_driver.get(), nullptr);
  EXPECT_NE(owned.bindings.seeker, nullptr);
  EXPECT_STREQ(owned.dispatch_report.seeker_id, "gimbal_ir_serial");
  EXPECT_FALSE(owned.dispatch_report.seeker_dispatch_missing);
  EXPECT_TRUE(brd::board_init_report().seeker_driver_ready);
}

TEST(MpilotNavData160FlightWire, Rfd900xReachesBoundedTelemetryWriter) {
  CapturingTelemetry telemetry;
  brd::BoardPeripherals peripherals{};
  peripherals.telemetry = &telemetry;

  ASSERT_EQ(brd::board_init(peripherals), 0);
  ASSERT_TRUE(telemetry.initialized);

  const auto packages = runtime_packages();
  auto owned = firmware::build_flight_bindings(packages.gnc);

  ASSERT_NE(owned.bindings.telemetry_writer, nullptr);
  ASSERT_EQ(owned.bindings.telemetry_writer_user, &telemetry);
  const std::uint8_t probe[3]{0x4aU, 0x49U, 0x48U};
  EXPECT_TRUE(owned.bindings.telemetry_writer(
      probe, sizeof(probe), owned.bindings.telemetry_writer_user));
  EXPECT_EQ(telemetry.send_calls, 1U);
  EXPECT_EQ(telemetry.last_len, sizeof(probe));
  EXPECT_EQ(telemetry.first_byte, probe[0]);
}
