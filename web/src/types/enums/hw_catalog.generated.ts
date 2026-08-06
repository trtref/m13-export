// =============================================================================
// AUTO-GENERATED FILE — DO NOT EDIT BY HAND
// Source: shared/schemas/enums/hw_catalog.yaml
// Generator: tools/enum_codegen.py
// =============================================================================
// To regenerate: `python3 tools/enum_codegen.py`
// CI enforces: `python3 tools/enum_codegen.py --check` (exits 1 on drift)
// =============================================================================


/** Design Assurance Level per DO-178C, used on every catalog entry. */
export const DALS = [
  'A',
  'B',
  'C',
  'D',
] as const
export type Dal = typeof DALS[number]

export const DAL_META: Readonly<Record<Dal, { id: Dal; description: string }>> = {
  A: { id: 'A', description: 'Catastrophic — full DO-178C objectives matrix required.' },
  B: { id: 'B', description: "Hazardous — JIHAD's max for in-house code per master plan v1.2." },
  C: { id: 'C', description: 'Major — sounding/hobby tier.' },
  D: { id: 'D', description: 'Minor — toolchain, dev-only utilities.' },
}

/** Mission classification used by POST /api/hw/validate to apply redundancy + DAL-mixing rules. */
export const MISSION_CLASSES = [
  'tactical',
  'hobby',
  'sitl',
] as const
export type MissionClass = typeof MISSION_CLASSES[number]

export const MISSIONCLASS_META: Readonly<Record<MissionClass, { id: MissionClass; description: string }>> = {
  tactical: { id: 'tactical', description: 'Full ≥3 IMU + ≥2 baro + ≥1 GPS + signed bootloader required.' },
  hobby: { id: 'hobby', description: 'TRA/NAR amateur class — minimal redundancy.' },
  sitl: { id: 'sitl', description: 'Software-in-the-loop — no hardware constraints.' },
}

/** Violation severity surfaced in /api/hw/validate response — UI renders color-coded badges. */
export const SEVERITIES = [
  'error',
  'warning',
] as const
export type Severity = typeof SEVERITIES[number]

export const SEVERITY_META: Readonly<Record<Severity, { id: Severity; description: string }>> = {
  error: { id: 'error', description: 'Blocks build — config rejected.' },
  warning: { id: 'warning', description: 'Advisory — build proceeds.' },
}

/** Structured error code on Violation entries (per SR-HW-VAL-001). Stable contract — UI matches against i18n strings without parsing free text. */
export const VIOLATION_CODES = [
  'unknown-board',
  'unknown-sensor',
  'unknown-protocol',
  'incompatible-board-sensor',
  'incompatible-board-protocol',
  'i2c-address-collision',
  'bus-not-supported-by-sensor',
  'bus-not-on-board',
  'drdy-required-no-bus-support',
  'power-budget-exceeded',
  'dal-mixing-violation',
  'redundancy-min-imu',
  'redundancy-min-baro',
  'redundancy-min-gps',
  'redundancy-brownout-failsafe-required',
] as const
export type ViolationCode = typeof VIOLATION_CODES[number]

export const VIOLATIONCODE_META: Readonly<Record<ViolationCode, { id: ViolationCode; description: string }>> = {
  'unknown-board': { id: 'unknown-board', description: 'board_id not present in boards.yaml.' },
  'unknown-sensor': { id: 'unknown-sensor', description: 'sensor_id not present in sensors.yaml.' },
  'unknown-protocol': { id: 'unknown-protocol', description: 'protocol_id not present in protocols.yaml.' },
  'incompatible-board-sensor': { id: 'incompatible-board-sensor', description: 'Compatibility matrix rejects this board+sensor pair.' },
  'incompatible-board-protocol': { id: 'incompatible-board-protocol', description: 'Compatibility matrix rejects this board+protocol pair.' },
  'i2c-address-collision': { id: 'i2c-address-collision', description: 'Two sensors claim the same I2C address on the same bus instance.' },
  'bus-not-supported-by-sensor': { id: 'bus-not-supported-by-sensor', description: 'Sensor does not declare support for the assigned bus_kind.' },
  'bus-not-on-board': { id: 'bus-not-on-board', description: 'Board does not expose the assigned bus_kind.' },
  'drdy-required-no-bus-support': { id: 'drdy-required-no-bus-support', description: 'Sensor requires DRDY GPIO but L2 catalog cannot verify pin availability — L1 board.yaml check pending.' },
  'power-budget-exceeded': { id: 'power-budget-exceeded', description: 'Σ sensor current draw > board PSU budget × (1 − margin).' },
  'dal-mixing-violation': { id: 'dal-mixing-violation', description: 'DAL-A sensor sharing a bus with a lower-DAL sensor (per dal_mix_rules).' },
  'redundancy-min-imu': { id: 'redundancy-min-imu', description: 'Mission class requires more IMUs than declared.' },
  'redundancy-min-baro': { id: 'redundancy-min-baro', description: 'Mission class requires more barometers than declared.' },
  'redundancy-min-gps': { id: 'redundancy-min-gps', description: 'Mission class requires more GPS units than declared.' },
  'redundancy-brownout-failsafe-required': { id: 'redundancy-brownout-failsafe-required', description: 'Mission class mandates IWDG + brown-out detection (Tier 1.B).' },
}

/** Bus / interface kind. Superset of board.buses_available[].kind and sensor.bus_options[].bus. */
export const BUS_KINDS = [
  'spi',
  'i2c',
  'uart',
  'can',
  'fdcan',
  'ethernet',
  'pwm',
  'analog',
  'digital_in',
  'digital_out',
  'usb',
  'gpio',
] as const
export type BusKind = typeof BUS_KINDS[number]

export const BUSKIND_META: Readonly<Record<BusKind, { id: BusKind; description: string }>> = {
  spi: { id: 'spi', description: 'Synchronous serial peripheral interface.' },
  i2c: { id: 'i2c', description: 'Two-wire shared bus.' },
  uart: { id: 'uart', description: 'Asynchronous serial — single-drop point-to-point.' },
  can: { id: 'can', description: 'Classical CAN 2.0 — up to 1 Mbps, deprecated in favor of FDCAN.' },
  fdcan: { id: 'fdcan', description: 'CAN-FD — up to 8 Mbps payload, used by Cyphal v1.' },
  ethernet: { id: 'ethernet', description: '10/100/1000 BASE-T — used by Pixhawk 6X for high-bandwidth telemetry.' },
  pwm: { id: 'pwm', description: 'Pulse-width modulation — legacy hobby servo + ESC.' },
  analog: { id: 'analog', description: 'Analog voltage in/out — power monitors, voltage dividers.' },
  digital_in: { id: 'digital_in', description: 'Single-bit digital input — GPIO read-back, status pins.' },
  digital_out: { id: 'digital_out', description: 'Single-bit digital output — AUX pins, ARM/FIRE GPIO.' },
  usb: { id: 'usb', description: 'USB serial — bench / debug only, not flight.' },
  gpio: { id: 'gpio', description: 'Generic GPIO — board-side declaration when role unspecified.' },
}

/** Sensor kind taxonomy. Mirror of data/hw_catalog/_schema/sensor_v1.yaml::kind enum. */
export const SENSOR_KINDS = [
  'imu',
  'imu_tactical',
  'gps_standard',
  'gps_rtk',
  'baro',
  'mag',
  'pitot',
  'seeker_ir',
  'seeker_active_radar',
  'servo_driver',
  'pyro_driver_cots',
  'power_monitor',
  'sd_card',
  'fram',
] as const
export type SensorKind = typeof SENSOR_KINDS[number]

export const SENSORKIND_META: Readonly<Record<SensorKind, { id: SensorKind; description: string }>> = {
  imu: { id: 'imu', description: '6/9-DOF inertial measurement unit (consumer-grade).' },
  imu_tactical: { id: 'imu_tactical', description: 'Tactical-grade IMU (ADIS-class, ITAR-controlled).' },
  gps_standard: { id: 'gps_standard', description: 'Standard-precision GNSS receiver.' },
  gps_rtk: { id: 'gps_rtk', description: 'RTK-corrected GNSS (cm-level accuracy).' },
  baro: { id: 'baro', description: 'Barometric pressure sensor (altitude estimate).' },
  mag: { id: 'mag', description: '3-axis magnetometer (heading reference).' },
  pitot: { id: 'pitot', description: 'Pitot tube + differential pressure sensor (airspeed).' },
  seeker_ir: { id: 'seeker_ir', description: 'Infrared seeker (terminal-phase guidance).' },
  seeker_active_radar: { id: 'seeker_active_radar', description: 'Active-radar seeker (anti-armor / anti-ship).' },
  servo_driver: { id: 'servo_driver', description: 'Servo / actuator driver (XQPOWER CAN, PWM, etc.).' },
  pyro_driver_cots: { id: 'pyro_driver_cots', description: 'COTS pyro driver (Featherweight, Holybro, etc.) — DAL-B JIHAD code, DAL-A inherited from vendor cert.' },
  power_monitor: { id: 'power_monitor', description: 'Voltage + current monitor (INA226 et al.).' },
  sd_card: { id: 'sd_card', description: 'Storage — SD card slot for log capture.' },
  fram: { id: 'fram', description: 'Ferroelectric RAM — non-volatile parameter store.' },
}

/** Protocol kind taxonomy. Mirror of data/hw_catalog/_schema/protocol_v1.yaml::kind enum. */
export const PROTOCOL_KINDS = [
  'telemetry',
  'mission',
  'rc_input',
  'can_bus',
  'sensor_native',
  'rtcm',
  'power_monitor',
  'safety',
  'bootloader',
] as const
export type ProtocolKind = typeof PROTOCOL_KINDS[number]

export const PROTOCOLKIND_META: Readonly<Record<ProtocolKind, { id: ProtocolKind; description: string }>> = {
  telemetry: { id: 'telemetry', description: 'Air-to-ground telemetry (MAVLink, custom serial).' },
  mission: { id: 'mission', description: 'Mission file upload / parameter set.' },
  rc_input: { id: 'rc_input', description: 'RC receiver protocol (SBUS, CRSF, S.BUS2).' },
  can_bus: { id: 'can_bus', description: 'CAN-bus protocol family (Cyphal v1, DroneCAN v0).' },
  sensor_native: { id: 'sensor_native', description: 'Sensor-native protocol (UBX, IST8310 native).' },
  rtcm: { id: 'rtcm', description: 'RTCM differential corrections stream.' },
  power_monitor: { id: 'power_monitor', description: 'Power-monitor wire protocol (INA226/228 native).' },
  safety: { id: 'safety', description: 'Safety-critical health-alert telemetry path.' },
  bootloader: { id: 'bootloader', description: 'Signed firmware upload protocol.' },
}

/** Physical transport a protocol can run over. Mirror of protocol_v1.yaml::transport enum. */
export const PROTOCOL_TRANSPORTS = [
  'uart',
  'spi',
  'i2c',
  'can',
  'fdcan',
  'ethernet',
  'usb',
  'rf_serial',
] as const
export type ProtocolTransport = typeof PROTOCOL_TRANSPORTS[number]

export const PROTOCOLTRANSPORT_META: Readonly<Record<ProtocolTransport, { id: ProtocolTransport; description: string }>> = {
  uart: { id: 'uart', description: 'Serial UART — single-drop.' },
  spi: { id: 'spi', description: 'Synchronous serial peripheral interface.' },
  i2c: { id: 'i2c', description: 'Two-wire shared bus.' },
  can: { id: 'can', description: 'Classical CAN 2.0.' },
  fdcan: { id: 'fdcan', description: 'CAN-FD.' },
  ethernet: { id: 'ethernet', description: '10/100/1000 BASE-T.' },
  usb: { id: 'usb', description: 'USB serial — bench / debug only.' },
  rf_serial: { id: 'rf_serial', description: 'Bidirectional RF link (e.g. SiK telemetry, RFD900x).' },
}
