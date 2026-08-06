// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional
// @req SR-BRD-MPILOT-H753-001 SR-BOOT-001

#pragma once

#include <cstdint>

#include "hal/i_baro.hpp"
#include "hal/i_comm.hpp"
#include "hal/i_ethernet_phy.hpp"
#include "hal/i_gps.hpp"
#include "hal/i_imu.hpp"
#include "hal/i_mag.hpp"
#include "hal/i_power.hpp"
#include "hal/i_presence_monitor.hpp"
#include "hal/i_servo.hpp"
#include "hal/i_serial.hpp"
#include "hal/i_storage.hpp"
#include "jihad/runtime/brownout_monitor.hpp"

namespace jihad::gnc {
class TripleImuVoter;
}

namespace jihad::runtime {
class IImuSource;
class IBoardEventHal;
struct BoardEventRuntimePackage;
}

namespace jihad::hal {
class ICanBus;
}

namespace jihad::boards::mpilot_h753 {

struct BoardPeripherals {
  jihad::hal::IIMU *imu_primary{nullptr};     // LINS688BF
  jihad::hal::IIMU *imu_redundant_0{nullptr}; // ICM-45686
  jihad::hal::IIMU *imu_redundant_1{nullptr}; // IIM-42652
  jihad::hal::IMag *mag{nullptr};
  jihad::hal::IBaro *baro{nullptr};
  jihad::hal::IPower *power_pm1{nullptr};
  jihad::hal::IPower *power_pm2{nullptr};
  jihad::hal::IStorage *config_fram{nullptr};
  jihad::hal::IGPS *gps_primary{nullptr};
  // Diagnostic/hot-standby input only. It is deliberately not exposed as the
  // flight primary GPS until m13 antenna/HIL evidence and a voter are signed.
  jihad::hal::IGPS *gps_redundant{nullptr};
  jihad::hal::IServo *servo{
      nullptr}; // Selected AC160, PX4IO/P9 PWM, or XQPOWER CAN fabric
  jihad::hal::IComm *telemetry{nullptr}; // RFD900x on the UART5 TX view
  jihad::hal::IEthernetPhy *ethernet_phy{
      nullptr}; // Fixed onboard LAN8742; never an installation choice
  jihad::hal::IPresenceMonitor *fuze_presence{
      nullptr}; // External L431 presence only; never an actuation interface
  jihad::hal::ICanBus *board_event_can{
      nullptr}; // Board-event command transport; authority stays in JBEB
  jihad::hal::ISerial *seeker_serial{
      nullptr}; // Selected external framed IR seeker on UART8/P6 GPS2
};

struct BoardInitReport {
  int rc{0};
  bool foundation_ok{false};
  bool imu_primary_ready{false};
  bool imu_redundant_0_ready{false};
  bool imu_redundant_1_ready{false};
  bool imu_quorum_ready{false};
  bool mag_ready{false};
  bool baro_ready{false};
  bool power_pm1_ready{false};
  bool power_pm2_ready{false};
  bool config_fram_ready{false};
  bool gps_primary_ready{false};
  bool gps_redundant_ready{false};
  bool servo_ready{false};
  bool telemetry_ready{false};
  bool ethernet_phy_ready{false};
  bool fuze_presence_ready{false};
  bool board_event_transport_ready{false};
  bool board_event_hal_ready{false};
  bool seeker_serial_ready{false};
  // True only after flight_bindings has constructed and initialized the
  // ISeeker driver over the selected UART8 transport.  An open serial port by
  // itself is deliberately not reported as a ready seeker driver.
  bool seeker_driver_ready{false};

  std::uint8_t alive_imu_count() const noexcept {
    const unsigned count = static_cast<unsigned>(imu_primary_ready) +
                           static_cast<unsigned>(imu_redundant_0_ready) +
                           static_cast<unsigned>(imu_redundant_1_ready);
    return static_cast<std::uint8_t>(count);
  }
};

int board_init() noexcept;
int board_init(const BoardPeripherals &deps) noexcept;
const BoardInitReport &board_init_report() noexcept;

jihad::hal::IIMU *imu_primary() noexcept;
jihad::hal::IIMU *imu_redundant_0() noexcept;
jihad::hal::IIMU *imu_redundant_1() noexcept;
jihad::runtime::IImuSource *imu_source_a() noexcept;
jihad::runtime::IImuSource *imu_source_b() noexcept;
jihad::runtime::IImuSource *imu_source_c() noexcept;
jihad::gnc::TripleImuVoter *imu_voter() noexcept;
jihad::hal::IMag *mag() noexcept;
jihad::hal::IBaro *baro() noexcept;
jihad::hal::IPower *power_pm1() noexcept;
jihad::hal::IPower *power_pm2() noexcept;
jihad::hal::IStorage *config_fram() noexcept;
jihad::hal::IGPS *gps_primary() noexcept;
jihad::hal::IGPS *gps_redundant() noexcept;
jihad::hal::IServo *servo() noexcept;
jihad::hal::IComm *telemetry() noexcept;
jihad::hal::IEthernetPhy *ethernet_phy() noexcept;
jihad::hal::IPresenceMonitor *fuze_presence() noexcept;
jihad::runtime::IBoardEventHal *board_event_hal() noexcept;
jihad::hal::ISerial *seeker_serial() noexcept;

// Configures the board-owned L431 event adapter from the decoded, signed
// BoardEventBinding package. Endpoints remain disarmed and continuity-false
// until the independent arming/continuity sources update them.
bool configure_board_event_hal_from_package(
    const jihad::runtime::BoardEventRuntimePackage &package) noexcept;
void board_event_arm_endpoint(std::uint8_t endpoint_index,
                              bool armed) noexcept;
void board_event_set_continuity(std::uint8_t endpoint_index,
                                bool ok) noexcept;
void board_event_set_acknowledgement(std::uint8_t endpoint_index,
                                     bool ack) noexcept;
void board_event_service(double now_s) noexcept;

// Completes the late-bound seeker status after flight_bindings processes the
// mission request.  requested=false clears any prior binding while preserving
// the authored/open UART8 transport state.
void report_seeker_runtime_attachment(bool requested, bool attached) noexcept;

// Bounded 10 Hz health-task consumer. It transmits only the sourced
// non-actuating presence query and polls at most one received CAN frame.
void fuze_presence_health_tick() noexcept;

void attach_brownout_power_source(jihad::hal::IPower *power) noexcept;
void brownout_tick(std::uint64_t now_us) noexcept;
jihad::runtime::BrownoutState brownout_state() noexcept;
std::uint32_t brownout_last_voltage_mv() noexcept;
bool brownout_is_power_source_attached() noexcept;

} // namespace jihad::boards::mpilot_h753
