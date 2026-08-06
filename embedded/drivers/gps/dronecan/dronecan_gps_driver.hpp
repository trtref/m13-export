// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional
// @req SR-DRV-DRONECAN-GPS-001

#pragma once

#include <cstdint>

#include "dronecan_fix2_codec.hpp"
#include "hal/i_can_bus.hpp"
#include "hal/i_gps.hpp"

namespace jihad::drivers::dronecan_gps {

using TimestampCallback = std::uint64_t (*)(void *user);

struct DronecanGpsConfig {
  hal::ICanBus *bus{nullptr};
  TimestampCallback timestamp_us{nullptr};
  void *timestamp_user{nullptr};
  std::uint32_t bitrate_bps{1'000'000U};
  std::uint32_t stale_timeout_us{500'000U};
  std::uint32_t transfer_timeout_us{200'000U};
  std::uint8_t expected_source_node_id{125U};
  std::uint8_t max_frames_per_read{32U};
  double nominal_rate_hz{9.0};
};

struct DronecanGpsCounters {
  std::uint32_t reads{0U};
  std::uint32_t frames_drained{0U};
  std::uint32_t bus_errors{0U};
  std::uint32_t stale_reads{0U};
  std::uint32_t fixes_published{0U};
};

class DronecanGpsDriver final : public hal::IGPS {
public:
  explicit DronecanGpsDriver(const DronecanGpsConfig &config) noexcept;
  ~DronecanGpsDriver() override = default;

  [[nodiscard]] hal::HalStatus init() override;
  [[nodiscard]] hal::GpsFix read() override;
  double nominal_rate_hz() const override { return config_.nominal_rate_hz; }
  const char *name() const override { return "dronecan-v0-fix2-gps"; }

  const DronecanGpsCounters &counters() const noexcept { return counters_; }
  const Fix2CodecCounters &codec_counters() const noexcept {
    return codec_.counters();
  }
  std::uint8_t latest_source_node_id() const noexcept {
    return latest_source_node_id_;
  }
  float latest_pdop() const noexcept { return latest_pdop_; }
  bool has_fix() const noexcept { return has_fix_; }

private:
  DronecanGpsConfig config_{};
  Fix2Codec codec_;
  DronecanGpsCounters counters_{};
  hal::GpsFix latest_fix_{};
  std::uint64_t last_receipt_us_{0U};
  float latest_pdop_{0.0F};
  std::uint8_t latest_source_node_id_{0U};
  bool initialised_{false};
  bool has_fix_{false};
};

} // namespace jihad::drivers::dronecan_gps
