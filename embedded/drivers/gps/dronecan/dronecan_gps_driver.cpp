// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional
// @req SR-DRV-DRONECAN-GPS-001

#include "dronecan_gps_driver.hpp"

#include <cmath>

namespace jihad::drivers::dronecan_gps {

DronecanGpsDriver::DronecanGpsDriver(
    const DronecanGpsConfig &config) noexcept
    : config_(config),
      codec_(config.expected_source_node_id, config.transfer_timeout_us) {}

hal::HalStatus DronecanGpsDriver::init() {
  initialised_ = false;
  has_fix_ = false;
  latest_fix_ = {};
  counters_ = {};
  codec_.reset();
  last_receipt_us_ = 0U;
  latest_pdop_ = 0.0F;
  latest_source_node_id_ = 0U;

  if (config_.bus == nullptr || config_.timestamp_us == nullptr ||
      config_.bitrate_bps == 0U || config_.stale_timeout_us == 0U ||
      config_.transfer_timeout_us == 0U ||
      config_.expected_source_node_id == 0U ||
      config_.expected_source_node_id > 127U ||
      config_.max_frames_per_read == 0U ||
      !std::isfinite(config_.nominal_rate_hz) ||
      config_.nominal_rate_hz <= 0.0) {
    latest_fix_.status = hal::HalStatus::INVALID_PARAM;
    return latest_fix_.status;
  }

  const hal::HalStatus bus_status = config_.bus->init(config_.bitrate_bps);
  if (bus_status != hal::HalStatus::OK) {
    latest_fix_.status = bus_status;
    return latest_fix_.status;
  }
  initialised_ = true;
  latest_fix_.status = hal::HalStatus::TIMEOUT;
  return hal::HalStatus::OK;
}

hal::GpsFix DronecanGpsDriver::read() {
  ++counters_.reads;
  if (!initialised_) {
    latest_fix_.status = hal::HalStatus::NOT_INITIALIZED;
    return latest_fix_;
  }

  const std::uint64_t now_us =
      config_.timestamp_us(config_.timestamp_user);
  for (std::uint8_t index = 0U; index < config_.max_frames_per_read; ++index) {
    hal::CanFrame frame{};
    const hal::HalStatus status = config_.bus->recv_frame(&frame);
    if (status == hal::HalStatus::TIMEOUT) {
      break;
    }
    if (status != hal::HalStatus::OK) {
      ++counters_.bus_errors;
      latest_fix_.status = status;
      return latest_fix_;
    }
    ++counters_.frames_drained;
    DecodedFix2 decoded{};
    if (codec_.feed(frame, now_us, &decoded)) {
      decoded.fix.timestamp_us = now_us;
      latest_fix_ = decoded.fix;
      latest_pdop_ = decoded.pdop;
      latest_source_node_id_ = decoded.source_node_id;
      last_receipt_us_ = now_us;
      has_fix_ = true;
      ++counters_.fixes_published;
    }
  }

  if (!has_fix_) {
    latest_fix_.status = hal::HalStatus::TIMEOUT;
    return latest_fix_;
  }
  if (now_us < last_receipt_us_ ||
      (now_us - last_receipt_us_) > config_.stale_timeout_us) {
    latest_fix_.status = hal::HalStatus::TIMEOUT;
    ++counters_.stale_reads;
    return latest_fix_;
  }
  latest_fix_.status = hal::HalStatus::OK;
  return latest_fix_;
}

} // namespace jihad::drivers::dronecan_gps
