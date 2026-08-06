// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential
// embedded/drivers/imu/lins688bf/lins688bf_driver.hpp
// @req SR-DRV-001 SR-DRV-002 SR-HAL-001
//
// LINS688BF primary-IMU driver for the mPilot STM32H753 board.
//
// Protocol authority:
//   goz/‏‏GNC_STM - نسخة/DOCS/HARDWARE/LINS/LINS688BF_PROTOCOL.md
//     SHA-256 cd6df0a3a85dad7a4103ead243f845ac5fde0d76ca57de0202073fd85f14cf5c
//   goz/‏‏GNC_STM - نسخة/DOCS/HARDWARE/LINS/
//     LINS688BF User Manual_EN_Rev.A1(2).docx
//     SHA-256 5e7cca22f9d7cc13f864cf81dd55fdce0b393fc1b638aec1b544e91fd1d7bdbb
//   goz/‏‏GNC_STM - نسخة/firmware/hal/drv_lins.cpp
//     SHA-256 013d9145408405c04c13174511c0331312064f699df01274420852a4c5d33e7b
//
// The source project observed PROD_ID=0x4056 and continuous 2 kHz burst
// samples on the physical board. Those observations establish donor-hardware
// evidence only; this m13 implementation remains unverified on m13 HIL.
//
// Transport contract:
//   * SPI mode 3, 16-bit words, MSB first.
//   * register access: one CS assertion per request/response word, followed by
//     at least 16 us of stall after CS rises.
//   * burst access: one CS assertion for 11 words, maximum 1 MHz.
//   * the injected delay callback is mandatory. Silently omitting tSTALL would
//     make register reads intermittently wrong on real silicon.

#pragma once

#include "hal/i_imu.hpp"
#include "hal/i_spi.hpp"

#include "registers.hpp"

#include <array>
#include <cstddef>
#include <cstdint>

namespace jihad::drivers::lins688bf {

using DelayUs = void (*)(std::uint32_t duration_us, void *user) noexcept;

inline constexpr std::uint32_t kRegisterStallUs = 20U;
inline constexpr std::uint32_t kPowerSettleUs = 50'000U;
inline constexpr std::uint32_t kProbeRetryDelayUs = 20'000U;
inline constexpr std::uint8_t kProbeAttempts = 10U;
inline constexpr std::uint32_t kBurstClockHzMax = 1'000'000U;
inline constexpr double kNominalRateHz = 2'000.0;

inline constexpr double kGyroDegreesPerSecondPerLsb = 0.1;
inline constexpr double kAccelMilliGPerLsb = 1.25;
inline constexpr double kDegreesToRadians = 0.01745329251994329576923690768489;
inline constexpr double kStandardGravityMps2 = 9.80665;
inline constexpr double kTemperatureCPerLsb = 0.1;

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

// Donor `imu_cal.hpp` records the installed mPilot LINS axes in the project's
// body convention (X=belly, Y=nose, Z=right; not aviation FRD) as:
// body X = +sensor X, body Y = +sensor Z, body Z = -sensor Y.
inline constexpr AxisMap kMpilotLinsToBody{
    {SensorAxis::X, SensorAxis::Z, SensorAxis::Y}, {1, 1, -1}};

struct Lins688bfConfig {
  jihad::hal::ISpi *spi{nullptr};
  DelayUs delay_us{nullptr};
  void *delay_user{nullptr};
  AxisMap sensor_to_body{};
};

struct Lins688bfCounters {
  std::uint32_t probes{0U};
  std::uint32_t bad_product_id{0U};
  std::uint32_t reads_ok{0U};
  std::uint32_t reads_failed{0U};
  std::uint32_t checksum_failures{0U};
  std::uint32_t diagnostic_faults{0U};
  std::uint32_t repeated_samples{0U};
};

[[nodiscard]] constexpr std::uint16_t burst_checksum(
    const std::array<std::uint16_t, kBurstWordCount> &words) noexcept {
  std::uint16_t sum = 0U;
  for (std::size_t index = static_cast<std::size_t>(BurstWord::DiagStat);
       index <= static_cast<std::size_t>(BurstWord::DataCounter); ++index) {
    sum = static_cast<std::uint16_t>(
        sum + static_cast<std::uint16_t>(words[index] & 0x00FFU));
    sum = static_cast<std::uint16_t>(
        sum + static_cast<std::uint16_t>((words[index] >> 8U) & 0x00FFU));
  }
  return sum;
}

class Lins688bfDriver final : public jihad::hal::IIMU {
public:
  explicit Lins688bfDriver(const Lins688bfConfig &config) noexcept;
  ~Lins688bfDriver() override = default;

  jihad::hal::HalStatus init() override;
  jihad::hal::ImuSample read() override;
  double nominal_rate_hz() const override { return kNominalRateHz; }
  const char *name() const override { return "lins688bf"; }

  [[nodiscard]] bool is_initialised() const noexcept { return initialised_; }
  [[nodiscard]] std::uint16_t product_id() const noexcept {
    return product_id_;
  }
  [[nodiscard]] const Lins688bfCounters &counters() const noexcept {
    return counters_;
  }

private:
  [[nodiscard]] jihad::hal::HalStatus
  transfer_word(std::uint16_t tx_word, std::uint16_t *rx_word) noexcept;
  [[nodiscard]] jihad::hal::HalStatus
  read_register(std::uint16_t address, std::uint16_t *value) noexcept;
  [[nodiscard]] jihad::hal::HalStatus
  read_burst(std::array<std::uint16_t, kBurstWordCount> *words) noexcept;
  [[nodiscard]] jihad::hal::HalStatus probe() noexcept;
  static void apply_axis_map(const AxisMap &map,
                             const std::array<double, 3U> &sensor,
                             std::array<double, 3U> &body) noexcept;

  static std::int32_t signed_word(std::uint16_t word) noexcept {
    const std::int32_t magnitude = static_cast<std::int32_t>(word);
    return (word & 0x8000U) == 0U ? magnitude : magnitude - 65'536;
  }

  Lins688bfConfig config_{};
  bool initialised_{false};
  bool has_data_counter_{false};
  std::uint16_t product_id_{0U};
  std::uint16_t last_data_counter_{0U};
  std::uint32_t sample_count_{0U};
  jihad::hal::ImuSample latest_{};
  Lins688bfCounters counters_{};
};

} // namespace jihad::drivers::lins688bf
