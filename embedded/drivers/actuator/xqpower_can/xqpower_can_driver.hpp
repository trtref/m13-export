// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional
// embedded/drivers/actuator/xqpower_can/xqpower_can_driver.hpp
// @req SR-DRV-016, SR-PROT-001, SR-HAL-001
//
// ─────────────────────────────────────────────────────────────────────
// JIHAD XQPOWER CANopen Servo Driver — adapted from PX4 vendored fork.
//
// Status:    R2.4.1 v3 (DAL B). First CAN-bus actuator driver in JIHAD.
// Protocol:  Shenzhen XQPOWER Technology, can-sd-v022 spec
//            (PUBLIC: docs/system/PROTOCOLS.md §1).
// Bus:       CAN 2.0A Standard, 500 kbps, 8N1, 11-bit IDs.
// Servos:    4× tactical fin servos, NodeID 1..4 (default).
// Feedback:  PDO 0x180+NodeID @ 100 Hz (10 ms interval default).
//
// PX4 reference (vendored fork base, NOT in upstream PX4):
//   /home/yoga/<px4-vendor>/PX4-Autopilot/
//     src/drivers/xqpower_can/{XqpowerCan.hpp, XqpowerCan.cpp}
//   (M130 PX4 fork, working tree as of 2026-05-10.)
//
// Adaptation summary (per docs/system/PX4_LEVERAGE.md v2 §2.2):
//   * `ModuleBase<XqpowerCan>` + `ModuleParams` + `ScheduledWorkItem`
//     base classes → JIHAD composition with `i_can_bus` HAL pointer.
//     Caller drives the work cadence; this driver does NOT spawn a thread.
//   * `uORB::Subscription<actuator_servos>` + `<actuator_outputs>` +
//     `<actuator_armed>` → `IServo::write(ServoCommand)` per call.
//   * `uORB::Publication<debug_array_s>` → `IServo::read_feedback()`
//     returns `ServoFeedback` POD (no debug-array publication).
//   * legacy SLCAN/USB-Serial code path (libusb + ioctl) → DROPPED.
//     JIHAD runs on direct FDCAN1 (Pixhawk 6X) or vendored Linux
//     SocketCAN; both implement `i_can_bus`.
//   * `Param<XQCAN_NODE1..4, XQCAN_LIMIT, XQCAN_FB_MS>` → ctor params
//     (`XqpowerCanConfig`). R3.15.7-ext will introduce MDB-driven
//     parameter loading.
//   * `PX4_INFO/PX4_ERR` → optional `jihad::log::*` callbacks (set
//     externally; null by default for freestanding builds).
//   * `_servo_init_sequence()` body PRESERVED VERBATIM in semantics:
//     5-frame warm-up + per-NodeID NMT Start + 0x2200 PDO interval +
//     ±1°/0° dead-zone exit. The exact timing constants (200 ms
//     warm-up, 50 ms NMT settle, 20 ms interval-write settle) are
//     M130-fleet-validated; do NOT shorten without re-validating
//     against XQPOWER firmware on real silicon.
//   * `servo_set_position()` ×18 raw-units-per-degree conversion
//     PRESERVED VERBATIM — verified by hardware test on M130, NOT 10
//     as one might guess from the "0.1°" label in the public spec.
//   * Override mechanism (`set_override_angle` + `_override_active`)
//     DROPPED — JIHAD's flight-authority chain handles arming, not the
//     driver. Override path can be re-added in R2.6 if a per-driver
//     override is needed (currently the JIHAD scheduler controls it).
//
// Provenance row: docs/system/PROVENANCE.md §4 (R2.4.1 entry, activated
// in this commit).
// ─────────────────────────────────────────────────────────────────────

#pragma once

#include "../../../hal/i_can_bus.hpp"
#include "../../../hal/i_servo.hpp"
#include "../../../hal/hal_types.hpp"

#include <array>
#include <cstdint>

namespace jihad::drivers::xqpower_can {

// ─────────────────────────────────────────────────────────────────────
// CANopen ID base addresses (from can-sd-v022 spec / PROTOCOLS.md §1.2).
// All offsets are added to the per-servo NodeID (1..127).
// ─────────────────────────────────────────────────────────────────────
inline constexpr uint16_t NMT_ID_BASE       = 0x000;   // App → Servo
inline constexpr uint16_t PDO_RX_ID_BASE    = 0x180;   // Servo → App auto-report
inline constexpr uint16_t LV_ALARM_ID_BASE  = 0x380;   // Servo → App low-voltage
inline constexpr uint16_t SDO_RX_ID_BASE    = 0x580;   // Servo → App SDO reply
inline constexpr uint16_t SDO_TX_ID_BASE    = 0x600;   // App → Servo SDO command

// SDO command codes (byte 0 of SDO payload).
inline constexpr uint8_t SDO_CMD_WRITE      = 0x22;    // 4-byte write
inline constexpr uint8_t SDO_CMD_WRITE_1B   = 0x2F;    // 1-byte write (interval, baud, node)
inline constexpr uint8_t SDO_CMD_READ       = 0x40;    // read request

// Driver constants
inline constexpr unsigned MAX_SERVOS        = 4;
inline constexpr uint32_t DEFAULT_BITRATE   = 500'000;
inline constexpr uint8_t  DEFAULT_PDO_MS    = 10;     // 100 Hz feedback
inline constexpr uint8_t  MIN_PDO_MS        = 10;
inline constexpr uint8_t  MAX_PDO_MS        = 255;
inline constexpr float    DEFAULT_LIMIT_DEG = 20.0f;  // ±20° fin authority
inline constexpr float    MAX_LIMIT_DEG     = 100.0f; // XQPOWER firmware hard limit
inline constexpr float    RAW_PER_DEG       = 18.0f;  // Hardware-verified (NOT 10)

// Init-sequence timing constants (M130-fleet-validated).
inline constexpr uint32_t INIT_WARMUP_FRAMES   = 5;
inline constexpr uint32_t INIT_WARMUP_GAP_US   = 200'000;  // 200 ms
inline constexpr uint32_t INIT_NMT_GAP_US      = 50'000;   // 50 ms
inline constexpr uint32_t INIT_INTERVAL_GAP_US = 20'000;   // 20 ms
inline constexpr uint32_t INIT_WARMUP_NODE     = 0x25;     // Ghost node (default factory)

// ─────────────────────────────────────────────────────────────────────
// Per-servo PDO feedback cache (mirrors XQPOWER auto-report frame).
// ─────────────────────────────────────────────────────────────────────
struct ServoState {
    float     position_deg   {0.0f};
    bool      online         {false};   // true after first PDO RX
    uint32_t  pdo_count      {0};       // total PDOs received
    uint32_t  sdo_reply_count{0};       // total SDO replies received
    std::uint64_t last_rx_us {0};       // monotonic timestamp of last frame
};

// ─────────────────────────────────────────────────────────────────────
// Driver-level counters (POD, no PX4 perf system).
// ─────────────────────────────────────────────────────────────────────
struct XqpowerCanCounters {
    uint32_t cmd_pos_sent      {0};
    uint32_t cmd_pos_clamped   {0};
    uint32_t tx_failures       {0};
    uint32_t pdo_total         {0};
    uint32_t sdo_reply_total   {0};
    uint32_t lv_alarm_total    {0};
    uint32_t init_attempts     {0};
    uint32_t init_completed    {0};
};

// ─────────────────────────────────────────────────────────────────────
// Configuration block.  NodeIDs default to 1..4 in fleet-standard order.
// ─────────────────────────────────────────────────────────────────────
struct XqpowerCanConfig {
    jihad::hal::ICanBus* bus      {nullptr};   // caller-owned bus
    std::array<uint8_t, MAX_SERVOS> node_ids   {1, 2, 3, 4};
    float    angle_limit_deg      {DEFAULT_LIMIT_DEG};
    uint8_t  pdo_interval_ms      {DEFAULT_PDO_MS};
    bool     run_warmup_sequence  {true};      // disable for unit tests
};

// ─────────────────────────────────────────────────────────────────────
// XqpowerCanDriver — concrete IServo implementation backed by ICanBus.
//
// Lifetime contract:
//   * Caller owns the ICanBus instance and keeps it alive for the
//     lifetime of this driver.
//   * init() opens the bus + runs `_servo_init_sequence()` (4 steps).
//   * write() encodes positions to SDO 0x6003 and emits one frame
//     per fin per call (4 frames per write() invocation).
//   * read_feedback() drains pending PDO/SDO frames non-blockingly
//     and returns the latest cached state for all 4 fins.
// ─────────────────────────────────────────────────────────────────────
class XqpowerCanDriver : public jihad::hal::IServo {
public:
    explicit XqpowerCanDriver(const XqpowerCanConfig& cfg) noexcept;
    ~XqpowerCanDriver() override = default;

    // ── IServo contract ────────────────────────────────────────────
    jihad::hal::HalStatus init() override;
    jihad::hal::HalStatus write(const jihad::hal::ServoCommand& cmd) override;
    jihad::hal::ServoFeedback read_feedback() override;
    jihad::hal::ServoFeedbackKind feedback_kind() const noexcept override {
        return jihad::hal::ServoFeedbackKind::Measured;
    }

    double      min_angle_rad() const override;
    double      max_angle_rad() const override;
    unsigned    num_channels() const override { return MAX_SERVOS; }
    const char* name() const override { return "xqpower-can"; }

    // ── Test + telemetry helpers ───────────────────────────────────
    const XqpowerCanCounters& counters() const noexcept { return counters_; }
    const ServoState& state(unsigned idx) const noexcept;
    bool is_initialised() const noexcept { return initialised_; }

    // ── Protocol-level operations (public for tests + bench tools) ─

    // Encode angle (degrees) → CAN frame: SDO write 0x6003 sub=0.
    // The frame is FILLED into `out` but NOT transmitted.  Used by
    // tests to verify the on-the-wire bytes without needing a bus.
    static void build_position_frame(uint8_t node_id, float angle_deg,
                                     jihad::hal::CanFrame* out) noexcept;

    // NMT Start Node frame (CAN ID 0x000+NodeID, 2 bytes: 0x01 0x00).
    // Static so tests can construct it without owning the driver.
    static jihad::hal::CanFrame build_nmt_start(uint8_t node_id) noexcept;

    // SDO interval frame: 0x600+NodeID, expedited 1B write (0x2F)
    // to index 0x2200, sub 0, value = interval_ms (clamped 10..255).
    static jihad::hal::CanFrame build_pdo_interval(uint8_t node_id,
                                                   uint8_t interval_ms) noexcept;

    // SDO save-to-flash frame: 0x600+NodeID, write 0x1010 sub 1, ASCII "save".
    static jihad::hal::CanFrame build_save_to_flash(uint8_t node_id) noexcept;

    // SDO calibrate (set midpoint) frame: 0x600+NodeID, write 0x3009 sub 0.
    static jihad::hal::CanFrame build_calibrate(uint8_t node_id) noexcept;

    // Send a single command (used by init()).  Returns the bus's
    // HalStatus.  Public so the test harness can poke individual steps.
    jihad::hal::HalStatus send_position(unsigned servo_idx, float angle_deg) noexcept;
    jihad::hal::HalStatus send_nmt_start(unsigned servo_idx) noexcept;
    jihad::hal::HalStatus send_pdo_interval(unsigned servo_idx, uint8_t interval_ms) noexcept;

    // Drain pending RX frames into the per-servo state cache.
    // Returns the number of frames consumed (PDO + SDO + LV alarm).
    unsigned drain_rx() noexcept;

    // Run the 4-step init sequence.  Public so tests can step through it.
    jihad::hal::HalStatus run_init_sequence() noexcept;

    // Convert SDO 0x6002 (or PDO) reply payload bytes to position degrees.
    // Pure function, exposed for unit tests.
    static float decode_position_bytes(uint8_t low, uint8_t high) noexcept;

    // Convert engineering-unit angle to raw int16 (×18 raw/deg).
    // Public so tests verify the encoding contract.
    static int16_t encode_angle_raw(float angle_deg, float limit_deg) noexcept;

private:
    XqpowerCanConfig         cfg_;
    bool                     initialised_  {false};
    std::array<ServoState, MAX_SERVOS> states_{};
    XqpowerCanCounters       counters_{};
    jihad::hal::ServoFeedback last_feedback_{};

    void process_pdo_(uint8_t node_id, const jihad::hal::CanFrame& f) noexcept;
    void process_sdo_reply_(uint8_t node_id, const jihad::hal::CanFrame& f) noexcept;
    void process_lv_alarm_(uint8_t node_id) noexcept;

    // Map a servo array index (0..3) → NodeID.  Returns 0 if idx invalid.
    uint8_t node_for_(unsigned idx) const noexcept;

    // Inverse: NodeID → servo array index, or MAX_SERVOS if not found.
    unsigned index_for_(uint8_t node_id) const noexcept;
};

}  // namespace jihad::drivers::xqpower_can
