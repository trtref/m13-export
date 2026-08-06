// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential
// embedded/hal/hal_types.hpp — Common data structures shared across all HAL interfaces.
// @req SR-HAL-001
//
// Conventions:
//   - All angles in radians unless suffixed _deg.
//   - Frames: FRD body (forward-right-down) for IMU/mag/seeker.
//             NED for GPS velocity, ENU never used (consistency with core_cpp).
//   - Timestamps: monotonic microseconds since boot (uint64_t).
//   - Angles: gimbal/seeker LOS in radians, body frame.
//
// All structs here are POD (Plain-Old-Data) — safe to memcpy, share between threads
// (with external synchronization), and pass through C ABI.

#pragma once

#include <array>
#include <cstdint>

namespace jihad::hal {

// ---------------------------------------------------------------------------
// Time and status primitives
// ---------------------------------------------------------------------------

using Timestamp = uint64_t;  // microseconds, monotonic

// Zero is reserved for "no sample produced yet".  The wrap-safe increment
// skips it so runtime freshness guards can use a single closed identity
// contract across every physical sensor driver.
inline uint32_t next_sample_count(uint32_t& counter) noexcept {
    ++counter;
    if (counter == 0U) {
        ++counter;
    }
    return counter;
}

enum class HalStatus : uint8_t {
    OK              = 0,
    NOT_INITIALIZED = 1,
    DEVICE_ABSENT   = 2,
    TIMEOUT         = 3,
    CRC_ERROR       = 4,
    BUS_ERROR       = 5,
    OVERFLOW_ERR    = 6,   // queue/buffer overflow (avoid clash with macro OVERFLOW)
    INVALID_PARAM   = 7,
    NOT_SUPPORTED   = 8,
    BUSY            = 9,
};

// ---------------------------------------------------------------------------
// IMU sample (gyro + accel + temperature)
// ---------------------------------------------------------------------------
struct ImuSample {
    std::array<double, 3> gyro_rad_s {0, 0, 0};   // body-frame angular rate
    std::array<double, 3> accel_m_s2 {0, 0, 0};   // body-frame specific force
    double                temperature_c {0.0};
    Timestamp             timestamp_us {0};
    uint32_t              sample_count {0};       // monotonic counter
    HalStatus             status {HalStatus::NOT_INITIALIZED};
};

// ---------------------------------------------------------------------------
// GPS fix
// ---------------------------------------------------------------------------
enum class GpsFixType : uint8_t {
    NONE   = 0,
    FIX_2D = 2,
    FIX_3D = 3,
    DGPS   = 4,
    RTK    = 5,
};

struct GpsFix {
    double                lat_deg {0.0};
    double                lon_deg {0.0};
    double                alt_msl_m {0.0};
    std::array<double, 3> vel_ned_m_s {0, 0, 0};
    double                hdop {99.0};
    double                vdop {99.0};
    uint8_t               sats_used {0};
    GpsFixType            fix_type {GpsFixType::NONE};
    Timestamp             timestamp_us {0};
    uint64_t              utc_unix_ms {0};
    HalStatus             status {HalStatus::NOT_INITIALIZED};
};

// ---------------------------------------------------------------------------
// Barometer / Magnetometer / Pitot
// ---------------------------------------------------------------------------
struct BaroSample {
    double    pressure_pa {101325.0};
    double    temperature_c {15.0};
    double    altitude_m {0.0};   // ISA-derived (driver may compute or leave 0)
    Timestamp timestamp_us {0};
    uint32_t  sample_count {0};   // unchanged when read() returns a cached sample
    HalStatus status {HalStatus::NOT_INITIALIZED};
};

struct MagSample {
    std::array<double, 3> field_mgauss {0, 0, 0};   // body-frame
    double                temperature_c {0.0};
    Timestamp             timestamp_us {0};
    uint32_t              sample_count {0};   // monotonic physical-sample identity
    HalStatus             status {HalStatus::NOT_INITIALIZED};
};

struct PitotSample {
    double    diff_pressure_pa {0.0};
    double    static_pressure_pa {101325.0};
    double    temperature_c {15.0};
    double    indicated_airspeed_m_s {0.0};
    Timestamp timestamp_us {0};
    HalStatus status {HalStatus::NOT_INITIALIZED};
};

// ---------------------------------------------------------------------------
// Power monitor (high-side current/voltage sensing on a power rail)
// ---------------------------------------------------------------------------
// One sample per measurement cycle from a single rail. Pixhawk 6X mounts
// two INA226s — one on the servo rail and one on the main bus — so the
// orchestrator owns multiple `IPower` instances, each tagged with the
// rail name it monitors (`servo_rail`, `main_bus`, etc.).
//
// Conventions:
//   * `voltage_v`           : bus voltage to ground, V (always ≥ 0).
//   * `current_a`           : current through the shunt, A. Positive when
//                             flowing in the direction the BSP wired the
//                             shunt; negative if reversed (battery being
//                             charged, regen, etc.).
//   * `power_w`             : voltage_v × current_a (instantaneous), W.
//                             Computed by the silicon on parts that
//                             expose a POWER register; otherwise filled
//                             in by the driver.
//   * `shunt_voltage_v`     : raw shunt drop, V — useful for diagnostics
//                             and for off-line recalibration.
struct PowerSample {
    double    voltage_v        {0.0};
    double    current_a        {0.0};
    double    power_w          {0.0};
    double    shunt_voltage_v  {0.0};
    Timestamp timestamp_us     {0};
    HalStatus status           {HalStatus::NOT_INITIALIZED};
};

// ---------------------------------------------------------------------------
// Smart Battery System (SBS) snapshot
// ---------------------------------------------------------------------------
// One sample per polling cycle from a single battery pack. All units
// follow the SBS spec (rev 1.1) and the BQ40Z80 datasheet defaults:
//
//   * `voltage_pack_v`         : pack-level terminal voltage, V.
//   * `current_a`              : pack current, A. Sign convention is
//                                **positive on discharge, negative on
//                                charge** — matches the SBS `Current()`
//                                command (the chip returns negative
//                                during charge). Aerospace / robotics
//                                consumers usually flip this when
//                                feeding their EKF; that's a layering
//                                concern, not the HAL's.
//   * `temperature_c`          : pack temperature, °C (converted from
//                                the SBS 0.1 K register).
//   * `soc_percent`            : RelativeStateOfCharge() in [0, 100].
//   * `soh_percent`            : StateOfHealth() in [0, 100] — 100 % on
//                                a fresh pack, decays with cycling.
//   * `remaining_mah`          : RemainingCapacity() in mAh.
//   * `full_capacity_mah`      : FullChargeCapacity() in mAh.
//   * `cycle_count`            : SBS CycleCount(); upper bound 65535.
//   * `cells`                  : number of cells in the pack (BQ40Z80
//                                supports 4; values beyond `cells` in
//                                `cell_voltage_v[]` are zero).
//   * `cell_voltage_v[4]`      : per-cell voltage, V (mV / 1000).
//   * `battery_status`         : raw 16-bit BatteryStatus() flags.
//                                Bit definitions in `bq40z80::registers.hpp`.
struct BatterySample {
    double    voltage_pack_v   {0.0};
    double    current_a        {0.0};
    double    temperature_c    {0.0};
    double    soc_percent      {0.0};
    double    soh_percent      {0.0};
    double    remaining_mah    {0.0};
    double    full_capacity_mah{0.0};
    uint16_t  cycle_count      {0};
    uint8_t   cells            {0};
    double    cell_voltage_v[4] {0.0, 0.0, 0.0, 0.0};
    uint16_t  battery_status   {0};
    Timestamp timestamp_us     {0};
    HalStatus status           {HalStatus::NOT_INITIALIZED};
};

// ---------------------------------------------------------------------------
// Seeker (IR / RF / camera, fixed or gimballed)
// ---------------------------------------------------------------------------
enum class SeekerType : uint8_t {
    NONE      = 0,
    IR        = 1,   // imaging IR / IIR
    RF_RADAR  = 2,   // semi-active or active
    CAMERA    = 3,   // visible-light tracker
    LASER     = 4,   // laser-designator
};

enum class SeekerMode : uint8_t {
    OFF      = 0,
    SEARCH   = 1,
    ACQUIRE  = 2,
    TRACK    = 3,
    COAST    = 4,   // briefly lost target, predicting
};

struct SeekerFrame {
    SeekerType type {SeekerType::NONE};
    SeekerMode mode {SeekerMode::OFF};
    bool       gimballed {false};

    // Line-of-sight angles in body frame (radians).
    // For fixed seeker: small angles around boresight.
    // For gimballed: full hemisphere with mechanical limits.
    double los_az_rad {0.0};
    double los_el_rad {0.0};

    // LOS rate (radians/second) — needed by PN guidance.
    double los_az_rate_rad_s {0.0};
    double los_el_rate_rad_s {0.0};

    // Range estimate (m) — only meaningful for active radar / laser.
    double range_m {0.0};
    bool   range_valid {false};

    // Quality / lock metrics
    double    snr_db {0.0};
    bool      lock {false};
    Timestamp timestamp_us {0};
    HalStatus status {HalStatus::NOT_INITIALIZED};
};

// ---------------------------------------------------------------------------
// Servo / actuator
// ---------------------------------------------------------------------------
// Declares what an IServo feedback path can actually prove. CommandEcho is
// useful for transport diagnostics but is not evidence that a surface moved;
// flight registration may therefore require Measured feedback explicitly.
enum class ServoFeedbackKind : uint8_t {
    None        = 0,
    CommandEcho = 1,
    Measured    = 2,
};

struct ServoCommand {
    std::array<double, 4> angle_rad {0, 0, 0, 0};   // 4 fins / control surfaces
    Timestamp             timestamp_us {0};
};

struct ServoFeedback {
    std::array<double, 4> angle_rad {0, 0, 0, 0};
    std::array<double, 4> current_a {0, 0, 0, 0};
    std::array<double, 4> temperature_c {0, 0, 0, 0};
    std::array<bool, 4>   reachable {false, false, false, false};
    Timestamp             timestamp_us {0};
    HalStatus             status {HalStatus::NOT_INITIALIZED};
};

// ---------------------------------------------------------------------------
// Motor / ESC
// ---------------------------------------------------------------------------
struct MotorCommand {
    double    throttle_pct {0.0};   // 0..100
    Timestamp timestamp_us {0};
};

struct MotorFeedback {
    double    rpm {0.0};
    double    current_a {0.0};
    double    voltage_v {0.0};
    double    temperature_c {0.0};
    Timestamp timestamp_us {0};
    HalStatus status {HalStatus::NOT_INITIALIZED};
};

// ---------------------------------------------------------------------------
// Pyro (igniters / charges) — interface stub here, full logic in Phase 11
// ---------------------------------------------------------------------------
struct PyroChannelStatus {
    uint8_t   channel_id {0};
    bool      armed {false};
    bool      fired {false};
    bool      continuity_ok {false};   // squib resistance check
    Timestamp last_event_us {0};
    HalStatus status {HalStatus::NOT_INITIALIZED};
};

// ---------------------------------------------------------------------------
// Communication link
// ---------------------------------------------------------------------------
enum class LinkRole : uint8_t {
    TELEMETRY_DOWNLINK = 0,
    COMMAND_UPLINK     = 1,
    GROUND_STATION_TCP = 2,
    INTER_FC_LINK      = 3,
};

struct LinkStatus {
    bool      connected {false};
    double    rssi_dbm {-120.0};
    double    snr_db {0.0};
    uint32_t  packets_rx {0};
    uint32_t  packets_tx {0};
    uint32_t  packets_lost {0};
    Timestamp last_rx_us {0};
    HalStatus status {HalStatus::NOT_INITIALIZED};
};

// ---------------------------------------------------------------------------
// CAN frame (raw, protocol-agnostic)
// ---------------------------------------------------------------------------
struct CanFrame {
    uint32_t              id {0};
    bool                  extended {false};   // 11-bit (false) vs 29-bit (true)
    bool                  remote {false};     // RTR
    uint8_t               dlc {0};            // data length 0..8
    std::array<uint8_t, 8> data {0, 0, 0, 0, 0, 0, 0, 0};
    Timestamp             timestamp_us {0};
};

// ---------------------------------------------------------------------------
// Serial line config
// ---------------------------------------------------------------------------
enum class Parity   : uint8_t { NONE = 0, EVEN = 1, ODD = 2 };
enum class StopBits : uint8_t { ONE  = 1, TWO  = 2 };

struct SerialConfig {
    uint32_t baud_rate {115200};
    uint8_t  data_bits {8};
    Parity   parity {Parity::NONE};
    StopBits stop_bits {StopBits::ONE};
    bool     hw_flow_control {false};
};

// ---------------------------------------------------------------------------
// SPI mode (clock polarity + phase)
// ---------------------------------------------------------------------------
enum class SpiMode : uint8_t {
    MODE_0 = 0,   // CPOL=0 CPHA=0
    MODE_1 = 1,   // CPOL=0 CPHA=1
    MODE_2 = 2,   // CPOL=1 CPHA=0
    MODE_3 = 3,   // CPOL=1 CPHA=1  (BMI088 uses Mode 3)
};

// ---------------------------------------------------------------------------
// GPIO
// ---------------------------------------------------------------------------
enum class GpioDirection : uint8_t { INPUT = 0, OUTPUT = 1 };
enum class GpioPull      : uint8_t { NONE  = 0, UP = 1, DOWN = 2 };
enum class GpioEdge      : uint8_t { NONE  = 0, RISING = 1, FALLING = 2, BOTH = 3 };

// ---------------------------------------------------------------------------
// Platform identifier (used by hal_factory)
// ---------------------------------------------------------------------------
enum class PlatformId : uint8_t {
    MOCK     = 0,
    LINUX    = 1,
    JETSON   = 3,
    STM32_F4 = 4,
    STM32_L4 = 5,
    STM32_H7 = 6,
};

}  // namespace jihad::hal
