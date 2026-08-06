// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional
// @req SR-HW-MPILOT-PREFLIGHT-001

#pragma once

#include <cstddef>
#include <cstdint>

#include "firmware/hardware_configuration_runtime.hpp"
#include "hardware_preflight_report.h"
#include "sensor_buses_init.hpp"

namespace jihad::boards::mpilot_h753 {

struct HardwarePreflightProbeInputs {
  const SensorBusInitReport *bus_report;
  const BoardPeripherals *peripherals;
};

// Performs the bounded target probe. Supplying a manifest enables host tests;
// nullptr consumes the generated hardware-preflight manifest linked into the
// firmware image.
MpilotHardwarePreflightReport
hardware_preflight_run(SensorBusFactory *factory,
                       const jihad::firmware::HardwareConfigurationManifestView
                           *configuration_override = nullptr,
                       const HardwarePreflightProbeInputs *probe_override =
                           nullptr) noexcept;

// Destructive only to the caller-provided scratch words. Production uses a
// dedicated 256-byte NOLOAD SRAM3 section that is never application state.
bool hardware_preflight_memory_self_test(volatile std::uint32_t *words,
                                         std::size_t word_count) noexcept;

// Computes the same IEEE CRC-32 used by the SWD collector.
std::uint32_t hardware_preflight_crc32(const void *bytes,
                                       std::size_t size) noexcept;

// Atomically-at-the-protocol-level publishes a completed report: the global
// completion marker remains zero until every byte and the CRC are committed.
int hardware_preflight_run_and_publish(
    SensorBusFactory *factory,
    const jihad::firmware::HardwareConfigurationManifestView
        *configuration_override = nullptr,
    const HardwarePreflightProbeInputs *probe_override = nullptr) noexcept;

bool hardware_preflight_report_is_valid(
    const MpilotHardwarePreflightReport &report) noexcept;

// Invalidates any report retained across a warm reset before clock/bus
// bring-up starts. A collector must never mistake a previous boot's DONE
// marker for evidence from the current execution.
void hardware_preflight_invalidate_published_report() noexcept;

} // namespace jihad::boards::mpilot_h753
