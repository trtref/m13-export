// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional
// embedded/drivers/actuator/pwm_dshot/pwm_dshot_driver.hpp
// @req SR-DRV-021, SR-DRV-022, SR-DRV-023, SR-HAL-001
//
// ─────────────────────────────────────────────────────────────────────
// JIHAD PWM / DShot servo driver — adapted from PX4 vendored fork.
//
// Status:    R2.4.2 v3 (DAL B). Alternate transport for Pixhawk 6X
//            benches that lack the XQPOWER CAN bus (J-R2.4.1 v3
//            primary path).
//
// Protocols
//   * PWM_50Hz / PWM_400Hz       — classical RC servo, 1000..2000 µs
//                                  pulses; default for IServo fins.
//   * DSHOT150/300/600/1200      — Betaflight / AM32 digital framing;
//                                  used when the bench drives a DShot
//                                  ESC instead of a hobby servo.
//
// Hardware
//   * Pixhawk 6X MAIN + AUX PWM banks (up to 8 + 8 timer channels).
//     The IPwmOut HAL backend owns the timer compare registers and
//     DMA bit-bang.  This driver only converts engineering-unit angles
//     into the protocol-shaped payload.
//
// PX4 reference (vendored fork base, NOT modified upstream):
//   /home/yoga/<px4-vendor>/PX4-Autopilot/
//     src/drivers/pwm_out/PWMOut.{hpp,cpp}
//     src/lib/mixer_module/output_functions.cpp  (PWM clamping)
//     src/lib/dshot/dshot.cpp                    (CRC + framing)
//
// Adaptation summary (per docs/system/PX4_LEVERAGE.md v2 §2.2):
//   * `OutputModuleInterface` + `ScheduledWorkItem` → JIHAD composition
//     against the abstract `IPwmOut`.  Caller drives cadence; the
//     driver never spawns a thread.
//   * `uORB::Subscription<actuator_outputs>` → IServo::write(cmd).
//   * PX4's mixer + arming logic is intentionally NOT vendored —
//     JIHAD's flight-authority chain runs at a higher layer.
//   * `MAIN_*` / `AUX_*` channel mapping was hard-coded in PX4 against
//     px4_arch_io_* mux tables; here it's just a 4-entry channel index
//     array (`pwm_channels`) supplied by the BSP.
//   * DShot CRC + 11-bit packing PRESERVED VERBATIM — copy of the
//     `dshot_pkt_calculate_crc` reference implementation.  The HAL
//     backend is responsible for the actual bit-bang DMA.
//
// Provenance row: docs/system/PROVENANCE.md §4 (R2.4.2 entry).
// ─────────────────────────────────────────────────────────────────────

#pragma once

#include "../../../hal/hal_types.hpp"
#include "../../../hal/i_pwm_out.hpp"
#include "../../../hal/i_servo.hpp"

#include <array>
#include <cstdint>

namespace jihad::drivers::pwm_dshot {

// ─────────────────────────────────────────────────────────────────────
// Constants (public — exposed for the test harness + bench tools).
// ─────────────────────────────────────────────────────────────────────
inline constexpr unsigned MAX_SERVOS         = 4;

// Classical servo PWM range (microseconds at the high-pulse edge).
inline constexpr uint16_t PWM_MIN_PULSE_US   = 1000;  // full -limit
inline constexpr uint16_t PWM_MAX_PULSE_US   = 2000;  // full +limit
inline constexpr uint16_t PWM_NEUTRAL_US     = 1500;  // 0° (mid)

// DShot 11-bit throttle space.  Values 0..47 are reserved for special
// commands (motor stop, beacon, 3D mode, …) so the driver maps angle
// commands into 48..2047 and reserves 0 for safe-state output.
inline constexpr uint16_t DSHOT_MIN_VALUE    = 48;
inline constexpr uint16_t DSHOT_MAX_VALUE    = 2047;
// +1 here makes the constant agree with the encoder's round-half-up
// behaviour: (48+2047)/2 = 1047.5 → lroundf → 1048.  Using plain
// integer division would silently disagree by 1 LSB at the mid-stick.
inline constexpr uint16_t DSHOT_NEUTRAL      = (DSHOT_MIN_VALUE + DSHOT_MAX_VALUE + 1) / 2;
inline constexpr uint16_t DSHOT_DISARM_VALUE = 0;

// Default fin authority (matches XQPOWER + Pixhawk benches).
inline constexpr float    DEFAULT_LIMIT_DEG  = 20.0f;
inline constexpr float    MAX_LIMIT_DEG      = 100.0f;

// ─────────────────────────────────────────────────────────────────────
// Per-servo cached state.  PWM has no return path; we mirror the last
// command so read_feedback() reports the commanded angle.  DShot
// telemetry-on-the-wire is left to a future R2.4.2-ext.
// ─────────────────────────────────────────────────────────────────────
struct ServoState {
    float    last_angle_deg  {0.0f};
    uint16_t last_pulse_us   {PWM_NEUTRAL_US};
    uint16_t last_dshot      {DSHOT_DISARM_VALUE};
    uint32_t tx_count        {0};
    uint32_t tx_failures     {0};
    bool     last_was_dshot  {false};
};

// ─────────────────────────────────────────────────────────────────────
// Driver-level counters (POD, no PX4 perf system).
// ─────────────────────────────────────────────────────────────────────
struct PwmDshotCounters {
    uint32_t cmd_total       {0};
    uint32_t cmd_clamped     {0};
    uint32_t tx_total        {0};
    uint32_t tx_failures     {0};
    uint32_t init_attempts   {0};
    uint32_t init_completed  {0};
    uint32_t configure_calls {0};
};

// ─────────────────────────────────────────────────────────────────────
// Configuration block.  All 4 channels are configured at once so the
// driver maintains a single coherent protocol view.
// ─────────────────────────────────────────────────────────────────────
struct PwmDshotConfig {
    jihad::hal::IPwmOut*                 pwm     {nullptr};   // caller-owned
    std::array<uint8_t, MAX_SERVOS>      channels{0, 1, 2, 3};

    // Per-channel protocol.  All-same is the common case (4× PWM_50HZ
    // for fins) but mixed-mode (e.g., 2× PWM + 2× DShot) is permitted.
    std::array<jihad::hal::PwmProtocol, MAX_SERVOS> protocols{
        jihad::hal::PwmProtocol::PWM_50HZ,
        jihad::hal::PwmProtocol::PWM_50HZ,
        jihad::hal::PwmProtocol::PWM_50HZ,
        jihad::hal::PwmProtocol::PWM_50HZ};

    float    angle_limit_deg   {DEFAULT_LIMIT_DEG};
    uint16_t pwm_min_pulse_us  {PWM_MIN_PULSE_US};
    uint16_t pwm_max_pulse_us  {PWM_MAX_PULSE_US};
    uint16_t pwm_neutral_us    {PWM_NEUTRAL_US};

    // When true (default), init() also calls `pwm->init()`.  Disable for
    // tests that pre-init a shared HAL backend.
    bool     own_pwm_lifecycle {true};
};

// ─────────────────────────────────────────────────────────────────────
// PwmDshotDriver — concrete IServo backed by IPwmOut.
// ─────────────────────────────────────────────────────────────────────
class PwmDshotDriver : public jihad::hal::IServo {
public:
    explicit PwmDshotDriver(const PwmDshotConfig& cfg) noexcept;
    ~PwmDshotDriver() override = default;

    // ── IServo contract ────────────────────────────────────────────
    jihad::hal::HalStatus init() override;
    jihad::hal::HalStatus write(const jihad::hal::ServoCommand& cmd) override;
    jihad::hal::ServoFeedback read_feedback() override;
    jihad::hal::ServoFeedbackKind feedback_kind() const noexcept override {
        return jihad::hal::ServoFeedbackKind::CommandEcho;
    }

    double      min_angle_rad() const override;
    double      max_angle_rad() const override;
    unsigned    num_channels() const override { return MAX_SERVOS; }
    const char* name() const override { return "pwm-dshot"; }

    // ── Telemetry + test helpers ───────────────────────────────────
    const PwmDshotCounters& counters() const noexcept { return counters_; }
    const ServoState&       state(unsigned idx) const noexcept;
    bool                    is_initialised() const noexcept { return initialised_; }

    // ── Pure encoders (public for tests + bench tools) ─────────────

    // Map (angle, limit, neutral, min, max) → pulse width µs (clamped).
    // Linear mapping: angle = 0 → neutral_us; angle = +limit → max_us.
    // Pure function — no driver state required.
    static uint16_t encode_pulse_us(float angle_deg,
                                    float limit_deg,
                                    uint16_t pulse_min_us,
                                    uint16_t pulse_max_us,
                                    uint16_t pulse_neutral_us) noexcept;

    // Map (angle, limit) → DShot 11-bit value in [DSHOT_MIN_VALUE,
    // DSHOT_MAX_VALUE].  Pure function.
    static uint16_t encode_dshot(float angle_deg, float limit_deg) noexcept;

    // Compute the 4-bit CRC for a DShot 12-bit (throttle<<1 | tlm) word.
    // Pure function — extracted verbatim from the AM32 / Betaflight
    // reference implementation so the on-the-wire framing is testable.
    static uint8_t dshot_crc4(uint16_t value12) noexcept;

    // Pack (value11, telemetry) → 16-bit DShot frame [11 throttle |
    // 1 telemetry | 4 CRC].  Returned MSB-first.
    static uint16_t dshot_pack_frame(uint16_t value11, bool telemetry_request) noexcept;

    // Translate a high-level ServoCommand angle (radians) for a single
    // channel into either pulse_us or DShot value, then ship it via
    // the configured IPwmOut.  Exposed so tests can poke individual
    // channels without running the full write() fan-out.
    jihad::hal::HalStatus send_channel(unsigned idx, double angle_rad) noexcept;

private:
    PwmDshotConfig                       cfg_;
    bool                                 initialised_ {false};
    std::array<ServoState, MAX_SERVOS>   states_{};
    PwmDshotCounters                     counters_{};
    jihad::hal::ServoFeedback            last_feedback_{};
};

}  // namespace jihad::drivers::pwm_dshot
