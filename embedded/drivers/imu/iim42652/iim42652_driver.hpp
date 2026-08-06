// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional
// @req SR-DRV-001 SR-DRV-002 SR-HAL-001 SR-BRD-MPILOT-H753-001
//
// IIM-42652 SPI driver adapted from the PX4 state machine and the physical
// mPilot donor path. The driver is allocation-free and uses only the ISpi
// abstraction. It performs a bounded reset, read-back verified configuration,
// and one atomic TEMP+ACCEL+GYRO burst per sample.
//
// Physical truth boundary:
// - WHO_AM_I=0x6F and the SPI2 seat were observed on the donor mPilot board.
// - This m13 driver has host and ARM build evidence only. It does not claim an
//   m13 flash, HIL, WCET, calibration, or flight-validation result.
//
// Donor implementation authorities:
// - `goz/.../PX4_DRIVERS/iim42652/IIM42652.cpp`
//   SHA-256 00099b31d5f0ca176c801e8cdcc123c1d6428cd5cd9c27549059f4c028118e6b
// - `goz/.../firmware/hal/drv_invensense.cpp`
//   SHA-256 4f98328ffe18ef5d9a732f676f5ce5899083bae0e3d8591a387b7436fb16cae3

#pragma once

#include "registers.hpp"
#include "../../../hal/i_imu.hpp"
#include "../../../hal/i_spi.hpp"

#include <array>
#include <cstdint>

namespace jihad::drivers::iim42652 {

inline constexpr double kGyroRangeDps = 2000.0;
inline constexpr double kAccelRangeG = 16.0;
inline constexpr double kGyroLsbToDps = kGyroRangeDps / 32768.0;
inline constexpr double kAccelLsbToG = kAccelRangeG / 32768.0;
inline constexpr double kDegreesToRadians = 0.017453292519943295;
inline constexpr double kStandardGravityMps2 = 9.80665;

inline constexpr std::uint32_t kSoftResetSettleUs = 1'000U;
inline constexpr std::uint32_t kResetPollIntervalUs = 10'000U;
inline constexpr std::uint32_t kGyroStartupUs = 30'000U;

enum class Odr : std::uint8_t {
  Rate32Khz = 0x01U,
  Rate16Khz = 0x02U,
  Rate8Khz = 0x03U,
  Rate1Khz = 0x06U,
};

inline constexpr std::uint8_t odr_register_bits(Odr odr) noexcept {
  return static_cast<std::uint8_t>(odr);
}

inline constexpr double odr_hz(Odr odr) noexcept {
  switch (odr) {
  case Odr::Rate32Khz:
    return 32'000.0;
  case Odr::Rate16Khz:
    return 16'000.0;
  case Odr::Rate8Khz:
    return 8'000.0;
  case Odr::Rate1Khz:
    return 1'000.0;
  }
  return 0.0;
}

enum class SensorAxis : std::uint8_t {
  X = 0U,
  Y = 1U,
  Z = 2U,
};

struct AxisMap {
  std::array<SensorAxis, 3U> source_for_body{
      SensorAxis::X, SensorAxis::Y, SensorAxis::Z};
  std::array<std::int8_t, 3U> sign{1, 1, 1};

  [[nodiscard]] bool is_valid() const noexcept;
};

// Donor `goz/.../firmware/hal/imu_cal.hpp` (owner bench session 2026-07-16,
// SHA-256 23ae0ebffe8fddb0f54afb6425f58c6416b2a3b083d0a74f607efc561fee2dd0)
// records the mPilot IIM mount in the project's body convention
// (X=belly, Y=nose, Z=right; not aviation FRD) as:
//   body X = -sensor Y, body Y = +sensor Z, body Z = -sensor X.
inline constexpr AxisMap kMpilotIimToBody{
    {SensorAxis::Y, SensorAxis::Z, SensorAxis::X}, {-1, 1, -1}};

// Mandatory hardware-time callback. Reset completion and gyro startup are
// invalid unless these waits actually elapse on the target.
using DelayUsCallback =
    void (*)(std::uint32_t microseconds, void *user) noexcept;

struct Iim42652Config {
  jihad::hal::ISpi *spi{nullptr};
  Odr odr{Odr::Rate8Khz};
  AxisMap sensor_to_body{};
  DelayUsCallback delay_us{nullptr};
  void *delay_user{nullptr};
  std::uint32_t reset_timeout_ms{1'000U};
};

struct Iim42652Counters {
  std::uint32_t reads_ok{0U};
  std::uint32_t reads_failed{0U};
  std::uint32_t invalid_samples{0U};
  std::uint32_t bad_whoami{0U};
  std::uint32_t reset_attempts{0U};
  std::uint32_t reset_timeouts{0U};
  std::uint32_t configuration_failures{0U};
  std::uint32_t bus_errors{0U};
};

class Iim42652Driver final : public jihad::hal::IIMU {
public:
  explicit Iim42652Driver(const Iim42652Config &config) noexcept;
  ~Iim42652Driver() override = default;

  [[nodiscard]] jihad::hal::HalStatus init() override;
  [[nodiscard]] jihad::hal::ImuSample read() override;
  [[nodiscard]] double nominal_rate_hz() const override {
    return odr_hz(config_.odr);
  }
  [[nodiscard]] const char *name() const override;

  [[nodiscard]] jihad::hal::HalStatus probe() noexcept;
  [[nodiscard]] jihad::hal::HalStatus reset() noexcept;
  [[nodiscard]] jihad::hal::HalStatus configure() noexcept;

  [[nodiscard]] const Iim42652Counters &counters() const noexcept {
    return counters_;
  }
  [[nodiscard]] bool is_initialised() const noexcept { return initialised_; }

private:
  [[nodiscard]] jihad::hal::HalStatus
  read_register(Register reg, std::uint8_t &value) noexcept;
  [[nodiscard]] jihad::hal::HalStatus
  write_register(Register reg, std::uint8_t value) noexcept;
  [[nodiscard]] jihad::hal::HalStatus
  update_register(Register reg, std::uint8_t set_bits,
                  std::uint8_t clear_bits) noexcept;
  [[nodiscard]] jihad::hal::HalStatus
  verify_register(Register reg, std::uint8_t set_bits,
                  std::uint8_t clear_bits) noexcept;
  [[nodiscard]] jihad::hal::HalStatus select_bank_zero() noexcept;
  [[nodiscard]] jihad::hal::HalStatus read_sample_window(
      std::array<std::uint8_t, kSampleWindowBytes + 1U> &rx) noexcept;

  static std::int16_t decode_be16(std::uint8_t high,
                                  std::uint8_t low) noexcept;
  static void apply_axis_map(const AxisMap &map,
                             const std::array<double, 3U> &sensor,
                             std::array<double, 3U> &body) noexcept;

  Iim42652Config config_{};
  Iim42652Counters counters_{};
  bool initialised_{false};
  std::uint32_t sample_count_{0U};
};

} // namespace jihad::drivers::iim42652
