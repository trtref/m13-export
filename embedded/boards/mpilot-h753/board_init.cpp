// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional
// @req SR-BRD-MPILOT-H753-001 SR-BOOT-001 SR-DRV-FAULT-DUMP-001
// @req SR-HW-IMU-VOTE-001 SR-RT-FLIGHT-TASKS-001
//
// mPilot H753 boot orchestration. The clock/IWDG/MPU/fault-persistence
// foundation is real. Peripheral construction is limited to the concrete
// drivers named in default.bsp; missing and pending devices remain visible
// as degraded report fields and never become mocks.

#include "board_init.hpp"

#include <cstddef>
#include <cstdint>
#include <cstring>

#include "drivers/fault/stm32h7_fault_dump/stm32h7_fault_dump.hpp"
#include "hal/i_can_bus.hpp"
#include "hal/hal_types.hpp"
#include "jihad/gnc/triple_imu_voter.hpp"
#include "jihad/platform/stm32/fault_dump.hpp"
#include "jihad/platform/stm32/iwdg.hpp"
#include "jihad/platform/stm32/mpu.hpp"
#include "jihad/runtime/board_event_l431_hal.hpp"
#include "jihad/runtime/flight_boot.hpp"
#include "jihad/runtime/hal_imu_source.hpp"
#include "sensor_buses_init.hpp"

namespace jihad::boards::mpilot_h753 {

extern int clock_init() noexcept;

namespace {

platform::stm32::iwdg::Iwdg &iwdg_singleton() noexcept {
  static platform::stm32::iwdg::Iwdg
      driver; // allow-nondeterminism: one silicon IWDG, constructed before
              // scheduling
  return driver;
}

platform::stm32::mpu::Mpu &mpu_singleton() noexcept {
  static platform::stm32::mpu::Mpu driver; // allow-nondeterminism: one silicon
                                           // MPU, constructed before scheduling
  return driver;
}

constexpr std::uintptr_t kBbsramBase = 0x38800000U;
constexpr std::size_t kBbsramSize = 4096U;

#if defined(JIHAD_BOARD_MPILOT_H753) && defined(__ARM_ARCH)
volatile std::uint8_t *bbsram_base_ptr() noexcept {
  return reinterpret_cast<volatile std::uint8_t *>(kBbsramBase);
}
#else
volatile std::uint8_t *bbsram_base_ptr() noexcept {
  static std::uint8_t storage[kBbsramSize] =
      {}; // allow-nondeterminism: host-only BBSRAM substitute with process
          // lifetime
  return reinterpret_cast<volatile std::uint8_t *>(storage);
}
#endif

drivers::fault::Stm32H7FaultDumpDriver &fault_dump_singleton() noexcept {
  static drivers::fault::Stm32H7FaultDumpConfig config{};
  static drivers::fault::Stm32H7FaultDumpDriver driver{bbsram_base_ptr(),
                                                       kBbsramSize, config};
  return driver;
}

runtime::BrownoutMonitor &brownout_monitor_singleton() noexcept {
  static runtime::BrownoutMonitor
      monitor; // allow-nondeterminism: one pre-scheduler board monitor
  return monitor;
}

hal::IPower *g_brownout_source = nullptr;

class BrownoutPowerAdapter final : public runtime::IPwrDriver {
public:
  std::uint32_t read_supply_mv() noexcept override {
    if (g_brownout_source == nullptr) {
      return 5000U;
    }
    const auto sample = g_brownout_source->read();
    if (sample.status != hal::HalStatus::OK || sample.voltage_v <= 0.0) {
      return 0U;
    }
    return static_cast<std::uint32_t>(sample.voltage_v * 1000.0);
  }
  bool arm_pvd(std::uint32_t) noexcept override { return true; }
  void request_reset() noexcept override {}
};

BrownoutPowerAdapter &brownout_adapter() noexcept {
  static BrownoutPowerAdapter
      adapter; // allow-nondeterminism: stateless board adapter
  return adapter;
}

constexpr runtime::BrownoutThresholds kBrownoutThresholds{
    4500U,
    4200U,
    100U,
};
constexpr std::uint32_t kIwdgTimeoutMs = 200U;

constexpr platform::stm32::mpu::StandardLayout kMpuLayout{
    0x08000000U, 0x00200000U, 0x24000000U, 0x00080000U,
    0x40000000U, 0x20000000U, 0x24080000U, 256U,
};

BoardPeripherals g_peripherals{};
BoardInitReport g_report{};
SensorBusFactory *g_sensor_bus_factory = nullptr;
SensorBusFactory *g_runtime_sensor_bus_factory = nullptr;
SensorBusInitReport g_sensor_bus_report{};

class MpilotBoardEventCanTransport final
    : public runtime::IBoardEventFrameTransport {
public:
  void bind(hal::ICanBus *bus, bool ready) noexcept {
    bus_ = bus;
    ready_ = ready;
  }

  bool send_classic_can(std::uint32_t can_id, const std::uint8_t *data,
                        std::size_t size) noexcept override {
    if (!ready_ || bus_ == nullptr || data == nullptr ||
        size > hal::CanFrame{}.data.size()) {
      return false;
    }
    hal::CanFrame frame{};
    frame.id = can_id;
    frame.extended = false;
    frame.remote = false;
    frame.dlc = static_cast<std::uint8_t>(size);
    for (std::size_t index = 0U; index < size; ++index) {
      frame.data[index] = data[index];
    }
    return bus_->send_frame(frame) == hal::HalStatus::OK;
  }

private:
  hal::ICanBus *bus_{nullptr};
  bool ready_{false};
};

MpilotBoardEventCanTransport &board_event_transport_singleton() noexcept {
  static MpilotBoardEventCanTransport
      transport; // allow-nondeterminism: one board command transport bridge
  return transport;
}

runtime::L431BoardEventHal &l431_board_event_hal_singleton() noexcept {
  static runtime::L431BoardEventHal
      hal{board_event_transport_singleton()}; // allow-nondeterminism: one BSP
                                              // event HAL facade
  return hal;
}

void reset_board_event_bridge() noexcept {
  board_event_transport_singleton().bind(nullptr, false);
  l431_board_event_hal_singleton().reset();
}

// Board-owned HAL -> runtime bridge.  The raw IIMU drivers are owned by the
// sensor-bus layer; these adapters and the voter live for the firmware
// lifetime and are the objects published to FlightTaskBindings.  Keeping the
// bridge here (instead of constructing temporary adapters in
// flight_bindings.cpp) makes both driver and adapter lifetimes explicit.
runtime::HalImuSource &imu_source_a_singleton() noexcept {
  static runtime::HalImuSource source{
      /*driver=*/nullptr, &runtime::system_clock_seconds};
  return source;
}

runtime::HalImuSource &imu_source_b_singleton() noexcept {
  static runtime::HalImuSource source{
      /*driver=*/nullptr, &runtime::system_clock_seconds};
  return source;
}

runtime::HalImuSource &imu_source_c_singleton() noexcept {
  static runtime::HalImuSource source{
      /*driver=*/nullptr, &runtime::system_clock_seconds};
  return source;
}

gnc::TripleImuVoter &imu_voter_singleton() noexcept {
  static gnc::TripleImuVoter voter{};
  return voter;
}

void detach_runtime_imu_sources() noexcept {
  imu_source_a_singleton().set_driver(nullptr);
  imu_source_b_singleton().set_driver(nullptr);
  imu_source_c_singleton().set_driver(nullptr);
  (void)imu_voter_singleton();
}

void bind_ready_runtime_imu_sources() noexcept {
  imu_source_a_singleton().set_driver(
      g_report.imu_primary_ready ? g_peripherals.imu_primary : nullptr);
  imu_source_b_singleton().set_driver(
      g_report.imu_redundant_0_ready ? g_peripherals.imu_redundant_0
                                     : nullptr);
  imu_source_c_singleton().set_driver(
      g_report.imu_redundant_1_ready ? g_peripherals.imu_redundant_1
                                     : nullptr);
}

bool has_injected_peripheral(const BoardPeripherals &deps) noexcept {
  return deps.imu_primary != nullptr || deps.imu_redundant_0 != nullptr ||
         deps.imu_redundant_1 != nullptr || deps.mag != nullptr ||
         deps.baro != nullptr || deps.power_pm1 != nullptr ||
         deps.power_pm2 != nullptr || deps.config_fram != nullptr ||
         deps.gps_primary != nullptr || deps.gps_redundant != nullptr ||
         deps.servo != nullptr || deps.telemetry != nullptr ||
         deps.ethernet_phy != nullptr || deps.fuze_presence != nullptr ||
         deps.board_event_can != nullptr || deps.seeker_serial != nullptr;
}

bool init_driver(hal::IIMU *driver) noexcept {
  return driver != nullptr && driver->init() == hal::HalStatus::OK;
}
bool init_driver(hal::IMag *driver) noexcept {
  return driver != nullptr && driver->init() == hal::HalStatus::OK;
}
bool init_driver(hal::IBaro *driver) noexcept {
  return driver != nullptr && driver->init() == hal::HalStatus::OK;
}
bool init_driver(hal::IPower *driver) noexcept {
  return driver != nullptr && driver->init() == hal::HalStatus::OK;
}
bool init_driver(hal::IStorage *driver) noexcept {
  return driver != nullptr && driver->init() == hal::HalStatus::OK;
}
bool init_driver(hal::IGPS *driver) noexcept {
  return driver != nullptr && driver->init() == hal::HalStatus::OK;
}
bool init_driver(hal::IServo *driver) noexcept {
  return driver != nullptr && driver->init() == hal::HalStatus::OK;
}
bool init_driver(hal::IComm *driver) noexcept {
  return driver != nullptr && driver->init() == hal::HalStatus::OK;
}
bool init_driver(hal::IEthernetPhy *driver) noexcept {
  return driver != nullptr && driver->init() == hal::HalStatus::OK;
}
bool init_driver(hal::IPresenceMonitor *driver) noexcept {
  return driver != nullptr && driver->init() == hal::HalStatus::OK;
}

bool text_equal_(const char *left, const char *right) noexcept {
  return left != nullptr && right != nullptr && std::strcmp(left, right) == 0;
}

bool text_contains_(const char *haystack, const char *needle) noexcept {
  return haystack != nullptr && needle != nullptr &&
         std::strstr(haystack, needle) != nullptr;
}

bool is_l431_event_driver_(const char *driver_id) noexcept {
  return text_equal_(driver_id, "driver/drivers_ignition_l431_fdcan") ||
         text_equal_(driver_id, "driver/drivers_ignition_l431_fdcan_pending");
}

bool is_fdcan2_transport_(const char *transport) noexcept {
  return text_equal_(transport, "fdcan2") || text_equal_(transport, "FDCAN2") ||
         text_equal_(transport, "can2") || text_equal_(transport, "CAN2");
}

runtime::L431BoardEventLine line_for_event_(
    runtime::BoardEventType event_type) noexcept {
  switch (event_type) {
  case runtime::BoardEventType::IgniteStage:
  case runtime::BoardEventType::FirePyro:
    return runtime::L431BoardEventLine::Fire;
  case runtime::BoardEventType::SeparateStage:
    return runtime::L431BoardEventLine::Separation;
  case runtime::BoardEventType::DeployDevice:
    return runtime::L431BoardEventLine::Command70S;
  }
  return runtime::L431BoardEventLine::Fire;
}

std::uint8_t board_id_for_endpoint_(const char *endpoint_id) noexcept {
  if (text_contains_(endpoint_id, "board4") ||
      text_contains_(endpoint_id, "l431-4")) {
    return 4U;
  }
  if (text_contains_(endpoint_id, "board3") ||
      text_contains_(endpoint_id, "l431-3")) {
    return 3U;
  }
  if (text_contains_(endpoint_id, "board2") ||
      text_contains_(endpoint_id, "l431-2")) {
    return 2U;
  }
  return 1U;
}

bool init_board_event_transport() noexcept {
  if (g_peripherals.board_event_can == nullptr &&
      g_runtime_sensor_bus_factory != nullptr) {
    g_peripherals.board_event_can =
        g_runtime_sensor_bus_factory->open_can(CanBus::Fdcan2_FuzePresence);
  }
  const bool ready =
      g_peripherals.board_event_can != nullptr &&
      g_peripherals.board_event_can->init(250'000U) == hal::HalStatus::OK;
  board_event_transport_singleton().bind(g_peripherals.board_event_can, ready);
  return ready;
}

void mark_sensor_init(SensorSlotStatus &slot, bool ready,
                      const char *failure) noexcept {
  if (!slot.driver_present) {
    return;
  }
  slot.driver_init_ok = ready;
  slot.attached = ready;
  slot.fail_reason = ready ? "driver-attached" : failure;
}

int board_init_with_peripherals(const BoardPeripherals &deps,
                                bool auto_wire) noexcept {
  g_report = BoardInitReport{};
  g_peripherals = BoardPeripherals{};
  g_sensor_bus_report = SensorBusInitReport{};
  g_brownout_source = nullptr;
  reset_board_event_bridge();
  // A repeated host/HIL init, or a failed reboot after a previously healthy
  // init, must never retain stale driver pointers from the prior attempt.
  detach_runtime_imu_sources();
  // An explicitly injected factory may supply the qualified monotonic clock
  // even when peripheral objects themselves are injected for bench/HIL.
  g_runtime_sensor_bus_factory = g_sensor_bus_factory;

  const int clock_rc = clock_init();
  if (clock_rc != 0) {
    g_report.rc = clock_rc;
    return g_report.rc;
  }

  auto &fault_driver = fault_dump_singleton();
  drivers::fault::Stm32H7FaultDumpDriver::bind_singleton(&fault_driver);

  runtime::FlightBootInputs inputs{};
  inputs.iwdg = &iwdg_singleton();
  inputs.iwdg_config.timeout_ms = kIwdgTimeoutMs;
  inputs.iwdg_config.lsi_hz = platform::stm32::iwdg::kLsiHzNominal;
  inputs.mpu = &mpu_singleton();
  inputs.mpu_layout = kMpuLayout;
  inputs.fault_persist =
      &drivers::fault::Stm32H7FaultDumpDriver::persist_callback;

  runtime::FlightBootOutputs outputs{};
  const auto boot_status = runtime::flight_boot(inputs, &outputs);
  if (boot_status != runtime::BootStatus::OK) {
    g_report.rc = 100 + runtime::to_int(boot_status);
    return g_report.rc;
  }
  (void)fault_driver.check_on_boot();

  if (!brownout_monitor_singleton().initialize(kBrownoutThresholds,
                                               &brownout_adapter(), nullptr)) {
    g_report.rc = 105;
    return g_report.rc;
  }
  g_report.foundation_ok = true;

  g_peripherals = deps;
  if (auto_wire && !has_injected_peripheral(deps)) {
    SensorBusFactory *factory = g_sensor_bus_factory != nullptr
                                    ? g_sensor_bus_factory
                                    : production_sensor_bus_factory();
    g_sensor_bus_report = sensor_buses_init_impl(factory, &g_peripherals);
    if (g_sensor_bus_report.has_configuration_error()) {
      g_report.rc = 107;
      return g_report.rc;
    }
    g_runtime_sensor_bus_factory = factory;
    // LAN8742 is soldered board plumbing, not an authored external device.
    // Its PHY probe is therefore wired from immutable BSP facts rather than a
    // HardwareConfigurationV2 assignment.
    g_peripherals.ethernet_phy = production_ethernet_phy();
  }

  g_report.imu_primary_ready = init_driver(g_peripherals.imu_primary);
  g_report.imu_redundant_0_ready = init_driver(g_peripherals.imu_redundant_0);
  g_report.imu_redundant_1_ready = init_driver(g_peripherals.imu_redundant_1);
  g_report.imu_quorum_ready = g_report.alive_imu_count() >= 2U;
  bind_ready_runtime_imu_sources();
  g_report.mag_ready = init_driver(g_peripherals.mag);
  g_report.baro_ready = init_driver(g_peripherals.baro);
  g_report.power_pm1_ready = init_driver(g_peripherals.power_pm1);
  g_report.power_pm2_ready = init_driver(g_peripherals.power_pm2);
  g_report.config_fram_ready = init_driver(g_peripherals.config_fram);
  g_report.gps_primary_ready = init_driver(g_peripherals.gps_primary);
  g_report.gps_redundant_ready = init_driver(g_peripherals.gps_redundant);
  g_report.servo_ready = init_driver(g_peripherals.servo);
  g_report.telemetry_ready = init_driver(g_peripherals.telemetry);
  g_report.ethernet_phy_ready = init_driver(g_peripherals.ethernet_phy);
  g_report.fuze_presence_ready = init_driver(g_peripherals.fuze_presence);
  g_report.board_event_transport_ready = init_board_event_transport();
  g_report.board_event_hal_ready = g_report.board_event_transport_ready;
  // The transport is opened by the authored UART8 installation path. The
  // ISeeker driver is instantiated and initialized later by flight_bindings.
  g_report.seeker_serial_ready =
      g_peripherals.seeker_serial != nullptr &&
      g_peripherals.seeker_serial->is_open();

  if (auto_wire) {
    mark_sensor_init(g_sensor_bus_report.imu_primary,
                     g_report.imu_primary_ready, "lins688bf-init-failed");
    mark_sensor_init(g_sensor_bus_report.imu_redundant_0,
                     g_report.imu_redundant_0_ready, "icm45686-init-failed");
    mark_sensor_init(g_sensor_bus_report.imu_redundant_1,
                     g_report.imu_redundant_1_ready, "iim42652-init-failed");
    mark_sensor_init(g_sensor_bus_report.mag, g_report.mag_ready,
                     "bmm150-init-failed");
    mark_sensor_init(g_sensor_bus_report.baro, g_report.baro_ready,
                     "bmp388-init-failed");
    mark_sensor_init(g_sensor_bus_report.power_pm1, g_report.power_pm1_ready,
                     "ina228-pm1-init-failed");
    mark_sensor_init(g_sensor_bus_report.power_pm2, g_report.power_pm2_ready,
                     "ina228-pm2-init-failed");
    mark_sensor_init(g_sensor_bus_report.config_fram,
                     g_report.config_fram_ready, "fm25v05-init-failed");
    mark_sensor_init(g_sensor_bus_report.gps_primary,
                     g_report.gps_primary_ready, "gps-primary-init-failed");
    mark_sensor_init(g_sensor_bus_report.gps_redundant,
                     g_report.gps_redundant_ready, "dronecan-gps-init-failed");
    mark_sensor_init(g_sensor_bus_report.servo_command, g_report.servo_ready,
                     "ac160-init-failed");
    mark_sensor_init(g_sensor_bus_report.telemetry, g_report.telemetry_ready,
                     "rfd900x-init-failed");
    mark_sensor_init(g_sensor_bus_report.fuze_presence,
                     g_report.fuze_presence_ready,
                     "l431-fuze-presence-init-failed");
  }

  if (g_report.power_pm1_ready) {
    attach_brownout_power_source(g_peripherals.power_pm1);
  } else if (g_report.power_pm2_ready) {
    attach_brownout_power_source(g_peripherals.power_pm2);
  }

  return 0;
}

} // namespace

int board_init() noexcept {
  return board_init_with_peripherals(BoardPeripherals{}, true);
}

int board_init(const BoardPeripherals &deps) noexcept {
  return board_init_with_peripherals(deps, false);
}

const BoardInitReport &board_init_report() noexcept { return g_report; }

hal::IIMU *imu_primary() noexcept { return g_peripherals.imu_primary; }
hal::IIMU *imu_redundant_0() noexcept { return g_peripherals.imu_redundant_0; }
hal::IIMU *imu_redundant_1() noexcept { return g_peripherals.imu_redundant_1; }
runtime::IImuSource *imu_source_a() noexcept {
  return &imu_source_a_singleton();
}
runtime::IImuSource *imu_source_b() noexcept {
  return &imu_source_b_singleton();
}
runtime::IImuSource *imu_source_c() noexcept {
  return &imu_source_c_singleton();
}
gnc::TripleImuVoter *imu_voter() noexcept { return &imu_voter_singleton(); }
hal::IMag *mag() noexcept { return g_peripherals.mag; }
hal::IBaro *baro() noexcept { return g_peripherals.baro; }
hal::IPower *power_pm1() noexcept { return g_peripherals.power_pm1; }
hal::IPower *power_pm2() noexcept { return g_peripherals.power_pm2; }
hal::IStorage *config_fram() noexcept { return g_peripherals.config_fram; }
hal::IGPS *gps_primary() noexcept { return g_peripherals.gps_primary; }
hal::IGPS *gps_redundant() noexcept { return g_peripherals.gps_redundant; }
hal::IServo *servo() noexcept {
  return g_report.servo_ready ? g_peripherals.servo : nullptr;
}
hal::IComm *telemetry() noexcept { return g_peripherals.telemetry; }
hal::IEthernetPhy *ethernet_phy() noexcept {
  return g_peripherals.ethernet_phy;
}
hal::IPresenceMonitor *fuze_presence() noexcept {
  return g_peripherals.fuze_presence;
}
runtime::IBoardEventHal *board_event_hal() noexcept {
  return g_report.board_event_hal_ready ? &l431_board_event_hal_singleton()
                                        : nullptr;
}
hal::ISerial *seeker_serial() noexcept { return g_peripherals.seeker_serial; }

bool configure_board_event_hal_from_package(
    const runtime::BoardEventRuntimePackage &package) noexcept {
  auto &hal = l431_board_event_hal_singleton();
  hal.reset();
  if (!package.present || package.event_count == 0U ||
      !g_report.board_event_transport_ready) {
    g_report.board_event_hal_ready = false;
    return false;
  }
  bool configured_any = false;
  for (std::uint8_t index = 0U; index < package.event_count; ++index) {
    const auto &event = package.events[index];
    if (!is_l431_event_driver_(event.driver_id) ||
        !is_fdcan2_transport_(event.transport) ||
        !text_contains_(event.board_endpoint_id, "mpilot-h753")) {
      g_report.board_event_hal_ready = false;
      hal.reset();
      return false;
    }
    runtime::L431BoardEventEndpointConfig config{};
    config.present = true;
    config.board_id = board_id_for_endpoint_(event.board_endpoint_id);
    config.event_type = event.event_type;
    config.endpoint_role = event.endpoint_role;
    config.line = line_for_event_(event.event_type);
    config.driver_ready = g_report.board_event_transport_ready;
    config.armed = false;
    config.continuity =
        event.continuity == runtime::BoardEventContinuityPolicy::NotRequired;
    config.acknowledgement = false;
    config.pulse_width_s = 5.0;
    if (!hal.set_endpoint_config(event.endpoint_index, config)) {
      g_report.board_event_hal_ready = false;
      hal.reset();
      return false;
    }
    configured_any = true;
  }
  g_report.board_event_hal_ready = configured_any;
  return configured_any;
}

void board_event_arm_endpoint(std::uint8_t endpoint_index,
                              bool armed) noexcept {
  l431_board_event_hal_singleton().arm_endpoint(endpoint_index, armed);
}

void board_event_set_continuity(std::uint8_t endpoint_index,
                                bool ok) noexcept {
  l431_board_event_hal_singleton().set_continuity(endpoint_index, ok);
}

void board_event_set_acknowledgement(std::uint8_t endpoint_index,
                                     bool ack) noexcept {
  l431_board_event_hal_singleton().set_acknowledgement(endpoint_index, ack);
}

void board_event_service(double now_s) noexcept {
  l431_board_event_hal_singleton().service(now_s);
}

void report_seeker_runtime_attachment(bool requested, bool attached) noexcept {
  const bool ready = requested && attached && g_report.seeker_serial_ready;
  g_report.seeker_driver_ready = ready;

  auto &slot = g_sensor_bus_report.seeker;
  if (!slot.selected) {
    return;
  }

  slot.driver_present = ready;
  slot.driver_init_ok = ready;
  slot.attached = ready;
  if (ready) {
    slot.fail_reason = "gimbal-ir-driver-attached";
  } else if (requested && g_report.seeker_serial_ready) {
    slot.fail_reason = "gimbal-ir-driver-init-failed";
  } else if (g_report.seeker_serial_ready) {
    slot.fail_reason = "serial-transport-ready";
  }
}

void fuze_presence_health_tick() noexcept {
  auto *monitor = g_peripherals.fuze_presence;
  auto *factory = g_runtime_sensor_bus_factory;
  if (monitor == nullptr || factory == nullptr ||
      !g_report.fuze_presence_ready) {
    return;
  }

  const std::uint32_t now_ms =
      static_cast<std::uint32_t>(factory->timestamp_us() / 1'000ULL);
  (void)monitor->poll(now_ms); // bounded: at most one FIFO frame

  const auto state = monitor->status();
  if (state.state == hal::PresenceState::AwaitingReply) {
    return;
  }
  constexpr std::uint32_t kCheckPeriodMs = 1'000U;
  if (state.state == hal::PresenceState::Unknown ||
      static_cast<std::uint32_t>(now_ms - state.last_request_ms) >=
          kCheckPeriodMs) {
    (void)monitor->request_check(now_ms);
  }
}

void set_sensor_bus_factory(SensorBusFactory *factory) noexcept {
  g_sensor_bus_factory = factory;
}

const SensorBusInitReport &last_sensor_bus_report() noexcept {
  return g_sensor_bus_report;
}

void attach_brownout_power_source(hal::IPower *power) noexcept {
  g_brownout_source = power;
}

void brownout_tick(std::uint64_t now_us) noexcept {
  brownout_monitor_singleton().poll(now_us,
                                    brownout_adapter().read_supply_mv());
}

runtime::BrownoutState brownout_state() noexcept {
  return brownout_monitor_singleton().current_state();
}

std::uint32_t brownout_last_voltage_mv() noexcept {
  return brownout_adapter().read_supply_mv();
}

bool brownout_is_power_source_attached() noexcept {
  return g_brownout_source != nullptr;
}

} // namespace jihad::boards::mpilot_h753
