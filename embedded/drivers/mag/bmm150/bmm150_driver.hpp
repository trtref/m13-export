// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional
// embedded/drivers/mag/bmm150/bmm150_driver.hpp
// @req SR-HAL-001
// TODO(SRS): J-R2.4.x — add SR-DRV-MAG-001 (alongside IST8310; same metric).
//
// ─────────────────────────────────────────────────────────────────────
// JIHAD BMM150 magnetometer driver — adapted from the PX4 vendored
// fork.
//
// Status:    R2.3.7a (DAL B). Fourth I²C-side vendored driver, closes
//            Sprint 1 (4/4) after ICP-201xx (R2.3.6), MS4525DO
//            (R2.3.8), and IST8310 (R2.3.7b). Re-uses the
//            register-style branch of `i_i2c.hpp` (no new HAL).
// Sensor:    Bosch BMM150 — 3-axis low-power geomagnetic sensor with
//            on-die Hall-resistance compensation. Mounted as the
//            **internal** Pixhawk 6X mag (sits on FMU I²C bus). The
//            chip pairs with the external IST8310 (R2.3.7b) under
//            the triple-mag voter (R2.3.9).
// Bus:       I²C 400 kHz, 7-bit slave address 0x10 (alts: 0x11 /
//            0x12 / 0x13).
// Sample:    Caller pulls via `read()`. The driver runs continuous
//            forced mode (set in CONFIGURE) so each `read()` is just
//            a 9-byte burst from DATAX_LSB.
//
// PX4 reference (vendored fork base):
//   src/drivers/magnetometer/bosch/bmm150/
//     BMM150.{hpp,cpp}                ← state machine + trim cookbook
//     Bosch_BMM150_registers.hpp      ← register map (vendored as
//                                       registers.hpp)
//
// Adaptation summary (per docs/system/PX4_LEVERAGE.md v2 §2.2):
//   * 6-state async machine (RESET → WAIT_FOR_RESET → SELF_TEST_CHECK
//     → READ_TRIM → CONFIGURE → READ via `ScheduleDelayed`/
//     `ScheduleOnInterval`) → synchronous `init()` that walks the
//     bring-up in one call (~85 ms wall-clock incl. POR + self-test
//     + trim + cookbook). `read()` is non-blocking; uses one 9-byte
//     burst from DATAX_LSB.
//   * `device::I2C` + `I2CSPIDriver<>` base → composition with the
//     `i_i2c` HAL register methods.
//   * `PX4Magnetometer::update(x_µT, y_µT, z_µT)` + `set_scale(0.01f)`
//     (µT → Gauss) → `MagSample::field_mgauss` directly via
//     `µT * 10 = mGauss` (1 µT = 10 mGauss).
//   * `ScheduleDelayed(N_ms)` → caller-supplied `DelayUsCallback`.
//   * `Param<>` → JIHAD MDB lookups (R3.15.7+); R2.3.7a hard-codes
//     the PX4 default register cookbook (20 Hz ODR + high-accuracy
//     XY/Z repetitions).
//   * `perf_counter_t` → POD `Bmm150Counters`.
//   * **Compensation polynomials preserved verbatim** (X/Y/Z
//     three-equation set per Bosch BMM150 Sensor API). Edge-case
//     guards on `(_trim_data.dig_xyz1 != 0) && (data_rhall != 0)`
//     and the overflow sentinels (`OVERFLOW_XYAXES = -4096`,
//     `OVERFLOW_ZAXIS = -16384`) preserved exactly.
//   * **Self-test step preserved** (set OP_MODE.Self_Test, wait
//     conversion, check Self_Test bit cleared + DATAX_LSB.Bit0 +
//     DATAY_LSB.Bit0 + DATAZ_LSB.Bit0). PX4 retries 5×; JIHAD
//     bounds it at 5 retries then reluctantly proceeds (matches
//     upstream comment `// reluctantly proceed`).
//   * No on-chip frame flip — BMM150 is the **internal** mag and
//     its physical mounting is identity-aligned with the FMU body
//     frame on Pixhawk 6X (per FMUv6X reference doc). Driver just
//     forwards the compensated values.
//
// Provenance row: docs/system/PROVENANCE.md §4 (R2.3.7a fork).
// ─────────────────────────────────────────────────────────────────────

#pragma once

#include "registers.hpp"
#include "../../../hal/hal_types.hpp"
#include "../../../hal/i_i2c.hpp"
#include "../../../hal/i_mag.hpp"

#include <cstdint>

namespace jihad::drivers::bmm150 {

// Operating cadence — PX4 schedules every 50 ms once CONFIGURE
// succeeds (= 20 Hz, matching ODR_20HZ in OP_MODE).
inline constexpr double kInternalRateHz = 20.0;

// ─────────────────────────────────────────────────────────────────────
// DelayUsCallback — same convention as ICP-201xx / MS4525DO / IST8310.
// ─────────────────────────────────────────────────────────────────────
using DelayUsCallback = void (*)(uint32_t microseconds, void *user) noexcept;
void delay_us_noop(uint32_t microseconds, void *user) noexcept;

// ─────────────────────────────────────────────────────────────────────
// Trim values read from OTP at bring-up. Layout matches PX4's
// `trim_registers` struct verbatim so the compensation polynomials
// can be ported byte-for-byte.
// ─────────────────────────────────────────────────────────────────────
struct Bmm150TrimData {
    int8_t   dig_x1   {0};
    int8_t   dig_y1   {0};
    int8_t   dig_x2   {0};
    int8_t   dig_y2   {0};
    uint16_t dig_z1   {0};
    int16_t  dig_z2   {0};
    int16_t  dig_z3   {0};
    int16_t  dig_z4   {0};
    uint8_t  dig_xy1  {0};
    int8_t   dig_xy2  {0};
    uint16_t dig_xyz1 {0};
};

// ─────────────────────────────────────────────────────────────────────
// Operational counters — POD, telemetry-friendly. init() resets.
// ─────────────────────────────────────────────────────────────────────
struct Bmm150Counters {
    uint32_t reads_ok            {0};
    uint32_t reads_failed        {0};
    uint32_t bad_chip_id         {0};
    uint32_t bad_register        {0};
    uint32_t bad_transfer        {0};
    uint32_t reset_attempts      {0};
    uint32_t self_test_failed    {0};
    uint32_t configure_failures  {0};
    uint32_t overflow_events     {0};   // ADC saturation
    uint32_t trim_read_failures  {0};
    uint32_t no_data_ready       {0};
};

// ─────────────────────────────────────────────────────────────────────
// Configuration. Flight builds wire `i2c` from HalFactory; host tests
// inject a mock bus.
// ─────────────────────────────────────────────────────────────────────
struct Bmm150Config {
    jihad::hal::II2c* i2c              {nullptr};
    uint8_t           slave_addr       {kI2cAddressDefault};   // 0x10
    DelayUsCallback   delay_us         {&delay_us_noop};
    void*             delay_user       {nullptr};

    // Whether to require self-test PASS before transitioning to READ.
    // PX4 retries up to 5× then "reluctantly proceeds" — JIHAD makes
    // that policy explicit.
    bool              require_self_test_pass {false};
    uint8_t           self_test_max_retries  {5};
};

// ─────────────────────────────────────────────────────────────────────
// Bmm150Driver — concrete IMag implementation backed by II2c HAL.
//
// Lifetime contract:
//   * Caller owns the II2c instance and keeps it alive for the
//     lifetime of this driver.
//   * `init()` walks: unconditional wake/reset (works while suspended) →
//     probe CHIP_ID == 0x32 → wait POR (≤ 1 s) → self-test (≤ 5 retries) →
//     read trim block → apply 4-entry register cookbook (PWR ON, OP
//     20Hz, REPXY HA, REPZ HA). Returns DEVICE_ABSENT if probe never
//     succeeds; CRC_ERROR if the cookbook never verifies.
//   * `read()` issues a single 9-byte burst from DATAX_LSB and runs
//     the Bosch compensation polynomials. Returns MagSample with
//     `field_mgauss` in body frame.
//   * `read()` with status != OK does NOT mark the driver dead;
//     counters are bumped and the caller decides on policy.
//
// Threading: NOT safe for concurrent use across threads — wrap with
// a mutex if multiple tasks pull. Matches every other JIHAD driver.
// ─────────────────────────────────────────────────────────────────────
class Bmm150Driver : public jihad::hal::IMag {
public:
    explicit Bmm150Driver(const Bmm150Config& cfg) noexcept;
    ~Bmm150Driver() override = default;

    // IMag contract.
    jihad::hal::HalStatus init() override;
    jihad::hal::MagSample read() override;
    double                nominal_rate_hz() const override { return kInternalRateHz; }
    const char*           name() const override;

    // Telemetry helpers (not part of the IMag contract).
    const Bmm150Counters& counters() const noexcept { return counters_; }
    const Bmm150TrimData& trim_data() const noexcept { return trim_; }
    bool is_initialised() const noexcept { return initialised_; }

    // Register-level access. Public for tests.
    jihad::hal::HalStatus register_read(Register reg, uint8_t* buf, std::size_t len = 1) noexcept;
    jihad::hal::HalStatus register_write(Register reg, uint8_t value) noexcept;
    jihad::hal::HalStatus register_set_and_clear_bits(Register reg, uint8_t set_bits, uint8_t clear_bits) noexcept;

    // High-level steps. Public for tests; init() composes them.
    jihad::hal::HalStatus probe() noexcept;
    jihad::hal::HalStatus soft_reset() noexcept;
    jihad::hal::HalStatus wait_for_reset(uint32_t timeout_ms = 1000) noexcept;
    jihad::hal::HalStatus run_self_test() noexcept;       // bounded by cfg_.self_test_max_retries
    jihad::hal::HalStatus read_trim_block() noexcept;     // populates trim_
    jihad::hal::HalStatus configure() noexcept;

    // Pure conversions — public so unit tests + bench tools can
    // re-derive the math against PX4 / Bosch SensorAPI examples.
    static int16_t  combine_xy_int13(uint8_t msb, uint8_t lsb) noexcept;
    static int16_t  combine_z_int15(uint8_t msb, uint8_t lsb) noexcept;
    static uint16_t combine_rhall_uint14(uint8_t msb, uint8_t lsb) noexcept;

    // Compensation polynomials — vendored verbatim from Bosch BMM150
    // SensorAPI (PX4 mirror). Output is in micro-tesla (µT). Returns 0
    // on overflow / unconfigured trim (matches PX4 behaviour).
    static double compensate_x(int16_t mag_x, uint16_t rhall, const Bmm150TrimData& trim) noexcept;
    static double compensate_y(int16_t mag_y, uint16_t rhall, const Bmm150TrimData& trim) noexcept;
    static double compensate_z(int16_t mag_z, uint16_t rhall, const Bmm150TrimData& trim) noexcept;

    // Sensor's register cookbook — PX4 picks four entries (PWR_CTRL,
    // OP_MODE, REPXY, REPZ). Indexed by `RegisterIndex`.
    struct RegisterCookbookEntry {
        Register reg;
        uint8_t  set_bits;
        uint8_t  clear_bits;
    };
    enum RegisterIndex : uint8_t {
        kPowerControl = 0,
        kOpMode       = 1,
        kRepXY        = 2,
        kRepZ         = 3,
        kCookbookSize = 4,
    };
    static const RegisterCookbookEntry& cookbook(RegisterIndex i) noexcept;

    // One sample (issue burst → parse → compensate). Public for tests.
    struct SampleResult {
        jihad::hal::HalStatus status        {jihad::hal::HalStatus::NOT_INITIALIZED};
        int16_t  x_raw                      {0};
        int16_t  y_raw                      {0};
        int16_t  z_raw                      {0};
        uint16_t rhall                      {0};
        uint8_t  status_reg                 {0};
        bool     data_ready                 {false};
        bool     overflow                   {false};
        double   x_mgauss                   {0.0};
        double   y_mgauss                   {0.0};
        double   z_mgauss                   {0.0};
    };
    SampleResult sample_once() noexcept;

private:
    Bmm150Config    cfg_;
    bool            initialised_ {false};
    Bmm150TrimData  trim_        {};
    Bmm150Counters  counters_    {};
    uint32_t        sample_count_ {0U};

    static constexpr uint32_t kResetPollStepUs       = 10'000;
    static constexpr uint32_t kResetWaitMaxMs        = 1'000;
    static constexpr uint32_t kSelfTestSettleUs      = 10'000;
    static constexpr uint32_t kSelfTestPollStepUs    = 100'000;
    static constexpr uint32_t kSelfTestPollMaxMs     = 3'000;
    static constexpr uint32_t kPowerControlSettleUs  = 10'000;

    // The mPilot donor's proven sequence must be write-only until the
    // device is awake: RESET|POWER, settle, POWER, settle. Reading CHIP_ID
    // while BMM150 is suspended returns zero and is not identity proof.
    jihad::hal::HalStatus wake_from_suspend_() noexcept;
    jihad::hal::HalStatus check_register_(const RegisterCookbookEntry& e) noexcept;
};

}  // namespace jihad::drivers::bmm150
