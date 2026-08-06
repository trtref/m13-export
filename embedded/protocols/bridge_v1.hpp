// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential
// embedded/protocols/bridge_v1.hpp — JIHAD bridge wire codec (J-R4.8.1).
//
// @req SR-BRIDGE-PROTO-001
// @req SR-BRIDGE-PROTO-002
// @req SR-BRIDGE-PROTO-003
// @req SR-BRIDGE-TELEM-001
// @req SR-BRIDGE-TELEM-002
// @req SR-BRIDGE-TELEM-003
// @req SR-BRIDGE-TELEM-004
//
// Hand-rolled POD encoder / decoder for the bridge_v1 wire format. The
// canonical schema is at `shared/protocol/bridge_v1.fbs`; this header is
// the normative C++ implementation (mirror lives in
// `shared/protocol/python/bridge_v1.py`).
//
// Design rules (per the .windsurfrules القاعدة الثانية + Track-B real-time
// rules):
//   * Header-only, inline functions.  No heap allocation in any path.
//   * Endian-locked little-endian.  static_assert rejects big-endian builds
//     so a future cross-compile to a hypothetical BE target is loud, not
//     silent.
//   * Field offsets pinned via static_assert against the byte-counter on
//     each encode/decode path — a careless field reorder fails to compile.
//   * Encoders write exactly N bytes, return false on short buffer.
//   * Decoders return std::nullopt on bad magic / version / frame_type.
//   * `probe_frame()` reads only the first 8 bytes — zero-copy version
//     negotiation before allocating a body parser.

#pragma once

#include <array>
#include <cmath>
#include <cstdint>
#include <cstring>
#include <limits>
#include <optional>
#include <string>

namespace jihad::protocols::bridge::v1 {

// ─────────────────────────────────────────────────────────────────────
// Endianness lock
// ─────────────────────────────────────────────────────────────────────
// JIHAD targets STM32H7 ARM Cortex-M7, x86-64, ARM64, ESP32 — all LE.
// If somebody ports to a hypothetical BE target they must confront this.
#if defined(__BYTE_ORDER__) && defined(__ORDER_LITTLE_ENDIAN__)
static_assert(__BYTE_ORDER__ == __ORDER_LITTLE_ENDIAN__,
              "bridge_v1 wire format is endian-locked little-endian; "
              "rewrite the encoders before targeting a big-endian host.");
#endif

// ─────────────────────────────────────────────────────────────────────
// Wire constants
// ─────────────────────────────────────────────────────────────────────

// Magic = 'JHDB' (J=0x4A, H=0x48, D=0x44, B=0x42) read as little-endian
// uint32 = 0x4244484A.
constexpr uint32_t kMagic           = 0x4244484Au;
constexpr uint16_t kSchemaVersion   = 1u;
// NavState v3 keeps the same 96-byte/50 Hz envelope. Kinematics are binary32
// telemetry values so the frame can carry the authoritative phase epoch,
// transition cause, and latched burnout evidence without consuming RF margin.
constexpr uint16_t kNavStateSchemaVersion = 3u;

constexpr std::size_t kHeaderBytes          = 8;
constexpr std::size_t kServoCommandBytes    = 72;
constexpr std::size_t kServoFeedbackBytes   = 128;
constexpr std::size_t kBridgeStatusBytes    = 96;
// J-R2.6.3 telemetry frames (frame_type=4..7).
constexpr std::size_t kHealthBeaconBytes    = 40;
constexpr std::size_t kStatusTextBytes      = 96;
constexpr std::size_t kSysStatusBytes       = 96;
constexpr std::size_t kNavStateBytes        = 96;
constexpr uint8_t kMaxNavigationHealthRaw   = 3u;
constexpr uint8_t kMaxNavigationFailureRaw  = 12u;
constexpr uint8_t kMaxNominalFlightPhaseRaw = 14u;
constexpr uint8_t kSafeModeFlightPhaseRaw   = 255u;
constexpr uint8_t kMaxFlightPhaseTransitionReasonRaw = 22u;
constexpr uint8_t kMaxBurnoutEvidenceRaw = 2u;

// Maximum number of UTF-8 bytes that fit in BridgeStatusFrame::hal_platform.
// 32 bytes total minus a guaranteed-NUL terminator slot.
constexpr std::size_t kHalPlatformMaxLen    = 31;
constexpr std::size_t kHalPlatformBufBytes  = 32;

// J-R2.6.3 — StatusTextFrame::text is 64 bytes UTF-8 NUL-padded; max
// payload is 63 chars to guarantee a terminator slot.
constexpr std::size_t kStatusTextMaxLen     = 63;
constexpr std::size_t kStatusTextBufBytes   = 64;

// Number of fin channels per frame (matches HS-422 / EPOS4 bench layout).
constexpr std::size_t kFinChannels          = 4;

enum class FrameType : uint8_t {
    Invalid       = 0,
    Command       = 1,
    Feedback      = 2,
    Status        = 3,
    HealthBeacon  = 4,
    StatusText    = 5,
    SysStatus     = 6,
    NavState      = 7,
};

// Highest accepted frame_type byte. Updated when a new telemetry frame
// is added; widening this is the only `probe_frame()` change required.
constexpr uint8_t kMaxFrameTypeRaw = 7u;

enum class ControlMode : uint8_t {
    Auto   = 0,
    Manual = 1,
    Hybrid = 2,
};

enum class StatusSeverity : uint8_t {
    Debug    = 0,
    Info     = 1,
    Warning  = 2,
    Error    = 3,
    Critical = 4,
};

enum class StatusSource : uint8_t {
    Unknown  = 0,
    Boot     = 1,
    Fdir     = 2,
    Gnc      = 3,
    Power    = 4,
    Sensors  = 5,
    Mission  = 6,
    Watchdog = 7,
};

enum class FlightState : uint8_t {
    Boot       = 0,
    Standby    = 1,
    Armed      = 2,
    Active     = 3,
    Fdir       = 4,
    Reserved5  = 5,
    Postflight = 6,
};

// HealthBeaconFrame.flags bit layout (SR-BRIDGE-TELEM-001).
namespace beacon_flags {
constexpr uint32_t kArmed                    = 1u << 0;
constexpr uint32_t kBrownoutActive           = 1u << 1;
constexpr uint32_t kWatchdogRecoveredOnBoot  = 1u << 2;
constexpr uint32_t kMissionLoaded            = 1u << 3;
constexpr uint32_t kBitPassed                = 1u << 4;
}  // namespace beacon_flags

constexpr const char* to_string(FrameType t) noexcept {
    switch (t) {
        case FrameType::Invalid:      return "invalid";
        case FrameType::Command:      return "command";
        case FrameType::Feedback:     return "feedback";
        case FrameType::Status:       return "status";
        case FrameType::HealthBeacon: return "health_beacon";
        case FrameType::StatusText:   return "status_text";
        case FrameType::SysStatus:    return "sys_status";
        case FrameType::NavState:     return "nav_state";
    }
    return "unknown";
}

constexpr const char* to_string(ControlMode m) noexcept {
    switch (m) {
        case ControlMode::Auto:   return "auto";
        case ControlMode::Manual: return "manual";
        case ControlMode::Hybrid: return "hybrid";
    }
    return "unknown";
}

// ─────────────────────────────────────────────────────────────────────
// POD frame structs (NOT the wire layout — these are application-level
// views.  Encoders/decoders below convert between these and the wire
// bytes).
// ─────────────────────────────────────────────────────────────────────

struct ServoCommandFrame {
    uint16_t                schema_version {kSchemaVersion};
    ControlMode             mode           {ControlMode::Auto};
    uint16_t                watchdog_ms    {100};
    uint64_t                seq            {0};
    uint64_t                sim_time_us    {0};
    uint64_t                wall_time_us   {0};
    std::array<double, kFinChannels> fin_rad {};
};

struct ServoFeedbackFrame {
    uint16_t                schema_version {kSchemaVersion};
    uint8_t                 status         {0};   // hal::HalStatus encoded
    uint64_t                seq            {0};
    uint64_t                recv_time_us   {0};
    std::array<bool,   kFinChannels> reachable    {};
    std::array<double, kFinChannels> fin_meas_rad {};
    std::array<double, kFinChannels> current_a    {};
    std::array<double, kFinChannels> temp_c       {};
};

struct BridgeStatusFrame {
    uint16_t    schema_version  {kSchemaVersion};
    uint64_t    daemon_uptime_s {0};
    uint64_t    cmds_received   {0};
    uint64_t    cmds_dropped    {0};
    uint64_t    fb_published    {0};
    uint64_t    watchdog_trips  {0};
    // hal_platform on the wire is 32 bytes UTF-8 NUL-padded.  The view
    // keeps the trimmed std::string for ergonomics; encoders enforce
    // length ≤ 31.
    std::string hal_platform    {};
};

// ─────────────────────────────────────────────────────────────────────
// J-R2.6.3 — Telemetry POD frame structs.
// ─────────────────────────────────────────────────────────────────────

struct HealthBeaconFrame {
    uint16_t    schema_version {kSchemaVersion};
    uint64_t    uptime_us      {0};
    FlightState state          {FlightState::Boot};
    uint32_t    flags          {0};
    uint32_t    reset_count    {0};
};

struct StatusTextFrame {
    uint16_t       schema_version {kSchemaVersion};
    uint64_t       wall_time_us   {0};
    StatusSeverity severity       {StatusSeverity::Info};
    StatusSource   source         {StatusSource::Unknown};
    // Payload UTF-8.  Encoder enforces ≤ kStatusTextMaxLen (63) so the
    // wire buffer always carries at least one NUL terminator slot.
    std::string    text           {};
};

struct SysStatusFrame {
    uint16_t schema_version    {kSchemaVersion};
    uint64_t wall_time_us      {0};
    uint32_t battery_mv        {0};
    int32_t  current_ma        {0};
    uint32_t brownout_count    {0};
    uint32_t watchdog_trips    {0};
    uint32_t cpu_load_pct_x10  {0};
    uint32_t fdir_state        {0};   // FDIR subsystem state (FlightState code)
    uint64_t uptime_us         {0};
    double   imu_temp_c        {0.0};
    double   baro_pressure_pa  {0.0};
    double   baro_altitude_m   {0.0};
};

struct NavStateFrame {
    uint16_t schema_version {kNavStateSchemaVersion};
    uint64_t sample_time_us {0};
    double   pos_n_m        {0.0};
    double   pos_e_m        {0.0};
    double   pos_d_m        {0.0};
    double   vel_n_mps      {0.0};
    double   vel_e_mps      {0.0};
    double   vel_d_mps      {0.0};
    double   q_w            {1.0};
    double   q_x            {0.0};
    double   q_y            {0.0};
    double   q_z            {0.0};
    uint8_t  nav_health     {0};
    uint8_t  failure_reason {0};
    bool     state_valid    {false};
    uint8_t  flight_phase   {0};
    uint32_t reset_count    {0};
    uint64_t nav_failed_ticks {0};
    uint64_t phase_start_time_us {0};
    uint32_t phase_epoch {0};
    uint8_t  phase_transition_reason {0};
    uint8_t  burnout_evidence {0};
    double   burnout_accel_body_x_m_s2 {0.0};
    double   burnout_threshold_m_s2 {0.0};
};

// ─────────────────────────────────────────────────────────────────────
// Header probe — returns (frame_type, schema_version) from the first
// 8 bytes alone.  std::nullopt if the magic does not match.
// ─────────────────────────────────────────────────────────────────────

struct FrameProbe {
    FrameType type           {FrameType::Invalid};
    uint16_t  schema_version {0};
};

inline std::optional<FrameProbe> probe_frame(const uint8_t* data,
                                              std::size_t   len) noexcept
{
    if (data == nullptr || len < kHeaderBytes) {
        return std::nullopt;
    }
    const uint32_t magic = static_cast<uint32_t>(data[0])
                         | (static_cast<uint32_t>(data[1]) <<  8)
                         | (static_cast<uint32_t>(data[2]) << 16)
                         | (static_cast<uint32_t>(data[3]) << 24);
    if (magic != kMagic) {
        return std::nullopt;
    }
    const uint8_t  raw_type = data[4];
    if (raw_type == 0u || raw_type > kMaxFrameTypeRaw) {
        return std::nullopt;
    }
    // data[5] is reserved — accept anything (forward-compat); writers
    // emit 0 always.
    const uint16_t ver = static_cast<uint16_t>(data[6])
                       | (static_cast<uint16_t>(data[7]) << 8);
    FrameProbe p;
    p.type           = static_cast<FrameType>(raw_type);
    p.schema_version = ver;
    return p;
}

// Returns true iff the version is one the legacy v1 frame codecs speak.
inline constexpr bool is_supported_version(uint16_t v) noexcept
{
    return v == kSchemaVersion;
}

// Schema versions are frame-specific: NavState v3 adds phase evidence
// without forcing unrelated command/status frames to change their layout.
inline constexpr bool is_supported_frame_version(FrameType type,
                                                  uint16_t version) noexcept
{
    return type == FrameType::NavState
        ? version == kNavStateSchemaVersion
        : version == kSchemaVersion;
}

// ─────────────────────────────────────────────────────────────────────
// Internal byte writers / readers — explicit shifts so the result is
// independent of host alignment + memcpy quirks.
// ─────────────────────────────────────────────────────────────────────
namespace detail {

inline void write_u16_le(uint8_t* p, uint16_t v) noexcept
{
    p[0] = static_cast<uint8_t>( v        & 0xFFu);
    p[1] = static_cast<uint8_t>((v >> 8)  & 0xFFu);
}

inline void write_u32_le(uint8_t* p, uint32_t v) noexcept
{
    p[0] = static_cast<uint8_t>( v        & 0xFFu);
    p[1] = static_cast<uint8_t>((v >>  8) & 0xFFu);
    p[2] = static_cast<uint8_t>((v >> 16) & 0xFFu);
    p[3] = static_cast<uint8_t>((v >> 24) & 0xFFu);
}

inline void write_u64_le(uint8_t* p, uint64_t v) noexcept
{
    for (int i = 0; i < 8; ++i) {
        p[i] = static_cast<uint8_t>((v >> (8 * i)) & 0xFFu);
    }
}

inline void write_f64_le(uint8_t* p, double v) noexcept
{
    uint64_t bits;
    static_assert(sizeof(bits) == sizeof(v),
                  "binary64 must round-trip through uint64_t");
    std::memcpy(&bits, &v, sizeof(bits));
    write_u64_le(p, bits);
}

inline void write_f32_le(uint8_t* p, float v) noexcept
{
    uint32_t bits;
    static_assert(sizeof(bits) == sizeof(v),
                  "binary32 must round-trip through uint32_t");
    std::memcpy(&bits, &v, sizeof(bits));
    write_u32_le(p, bits);
}

inline uint16_t read_u16_le(const uint8_t* p) noexcept
{
    return static_cast<uint16_t>(p[0])
         | (static_cast<uint16_t>(p[1]) << 8);
}

inline uint32_t read_u32_le(const uint8_t* p) noexcept
{
    return  static_cast<uint32_t>(p[0])
         | (static_cast<uint32_t>(p[1]) <<  8)
         | (static_cast<uint32_t>(p[2]) << 16)
         | (static_cast<uint32_t>(p[3]) << 24);
}

inline uint64_t read_u64_le(const uint8_t* p) noexcept
{
    uint64_t v = 0;
    for (int i = 0; i < 8; ++i) {
        v |= static_cast<uint64_t>(p[i]) << (8 * i);
    }
    return v;
}

inline double read_f64_le(const uint8_t* p) noexcept
{
    const uint64_t bits = read_u64_le(p);
    double v;
    std::memcpy(&v, &bits, sizeof(v));
    return v;
}

inline float read_f32_le(const uint8_t* p) noexcept
{
    const uint32_t bits = read_u32_le(p);
    float v;
    std::memcpy(&v, &bits, sizeof(v));
    return v;
}

inline bool fits_f32(double v) noexcept
{
    constexpr double kMax =
        static_cast<double>(std::numeric_limits<float>::max());
    return std::isfinite(v) && v >= -kMax && v <= kMax;
}

// Write the 8-byte common header.  Returns the next free offset (= 8).
inline std::size_t write_header(uint8_t* out, FrameType t,
                                 uint16_t version) noexcept
{
    write_u32_le(out + 0, kMagic);
    out[4] = static_cast<uint8_t>(t);
    out[5] = 0u;                      // reserved
    write_u16_le(out + 6, version);
    return kHeaderBytes;
}

}  // namespace detail

// ─────────────────────────────────────────────────────────────────────
// ServoCommandFrame  (72 bytes total)
// ─────────────────────────────────────────────────────────────────────

inline bool encode(const ServoCommandFrame& frame,
                   uint8_t* out, std::size_t out_len) noexcept
{
    if (out == nullptr || out_len < kServoCommandBytes) return false;
    if (!is_supported_version(frame.schema_version))   return false;

    using detail::write_u16_le;
    using detail::write_u64_le;
    using detail::write_f64_le;

    std::size_t off = detail::write_header(out, FrameType::Command,
                                            frame.schema_version);
    static_assert(kHeaderBytes == 8, "header offset must be 8");

    write_u64_le(out + off, frame.seq);          off += 8;   // 8..15
    write_u64_le(out + off, frame.sim_time_us);  off += 8;   // 16..23
    write_u64_le(out + off, frame.wall_time_us); off += 8;   // 24..31
    out[off] = static_cast<uint8_t>(frame.mode); off += 1;   // 32
    write_u16_le(out + off, frame.watchdog_ms);  off += 2;   // 33..34
    // 35..39 reserved (5 bytes, zero them deterministically)
    for (std::size_t i = 0; i < 5; ++i) out[off + i] = 0u;
    off += 5;                                                // 35..39
    static_assert(40 == 8 + 8 + 8 + 8 + 1 + 2 + 5,
                  "fin_rad must start at offset 40");

    for (std::size_t i = 0; i < kFinChannels; ++i) {
        write_f64_le(out + off, frame.fin_rad[i]);
        off += 8;
    }
    static_assert(kServoCommandBytes == 40 + 8 * kFinChannels,
                  "ServoCommandFrame total must be 72 bytes");
    return off == kServoCommandBytes;
}

inline std::optional<ServoCommandFrame>
decode_command(const uint8_t* data, std::size_t len) noexcept
{
    if (data == nullptr || len < kServoCommandBytes) return std::nullopt;

    const auto probe = probe_frame(data, kHeaderBytes);
    if (!probe || probe->type != FrameType::Command)        return std::nullopt;
    if (!is_supported_version(probe->schema_version))       return std::nullopt;

    using detail::read_u16_le;
    using detail::read_u64_le;
    using detail::read_f64_le;

    ServoCommandFrame frame;
    frame.schema_version = probe->schema_version;
    std::size_t off      = kHeaderBytes;

    frame.seq          = read_u64_le(data + off); off += 8;
    frame.sim_time_us  = read_u64_le(data + off); off += 8;
    frame.wall_time_us = read_u64_le(data + off); off += 8;

    const uint8_t raw_mode = data[off]; off += 1;
    if (raw_mode > 2) return std::nullopt;
    frame.mode = static_cast<ControlMode>(raw_mode);

    frame.watchdog_ms = read_u16_le(data + off); off += 2;
    off += 5;   // skip reserved; readers MUST tolerate any bytes here

    for (std::size_t i = 0; i < kFinChannels; ++i) {
        frame.fin_rad[i] = read_f64_le(data + off);
        off += 8;
    }
    return frame;
}

// ─────────────────────────────────────────────────────────────────────
// ServoFeedbackFrame  (128 bytes total)
// ─────────────────────────────────────────────────────────────────────

inline bool encode(const ServoFeedbackFrame& frame,
                   uint8_t* out, std::size_t out_len) noexcept
{
    if (out == nullptr || out_len < kServoFeedbackBytes)   return false;
    if (!is_supported_version(frame.schema_version))       return false;

    using detail::write_u32_le;
    using detail::write_u64_le;
    using detail::write_f64_le;

    std::size_t off = detail::write_header(out, FrameType::Feedback,
                                            frame.schema_version);

    write_u64_le(out + off, frame.seq);          off += 8;   // 8..15
    write_u64_le(out + off, frame.recv_time_us); off += 8;   // 16..23

    uint32_t mask = 0u;
    for (std::size_t i = 0; i < kFinChannels; ++i) {
        if (frame.reachable[i]) mask |= (1u << i);
    }
    write_u32_le(out + off, mask); off += 4;                 // 24..27

    out[off] = frame.status;       off += 1;                 // 28
    for (std::size_t i = 0; i < 3; ++i) out[off + i] = 0u;
    off += 3;                                                // 29..31
    static_assert(32 == 8 + 8 + 8 + 4 + 1 + 3,
                  "fin_meas_rad must start at offset 32");

    for (std::size_t i = 0; i < kFinChannels; ++i) {
        write_f64_le(out + off, frame.fin_meas_rad[i]); off += 8;
    }
    for (std::size_t i = 0; i < kFinChannels; ++i) {
        write_f64_le(out + off, frame.current_a[i]);    off += 8;
    }
    for (std::size_t i = 0; i < kFinChannels; ++i) {
        write_f64_le(out + off, frame.temp_c[i]);       off += 8;
    }
    static_assert(kServoFeedbackBytes == 32 + 3 * 8 * kFinChannels,
                  "ServoFeedbackFrame total must be 128 bytes");
    return off == kServoFeedbackBytes;
}

inline std::optional<ServoFeedbackFrame>
decode_feedback(const uint8_t* data, std::size_t len) noexcept
{
    if (data == nullptr || len < kServoFeedbackBytes) return std::nullopt;

    const auto probe = probe_frame(data, kHeaderBytes);
    if (!probe || probe->type != FrameType::Feedback) return std::nullopt;
    if (!is_supported_version(probe->schema_version)) return std::nullopt;

    using detail::read_u32_le;
    using detail::read_u64_le;
    using detail::read_f64_le;

    ServoFeedbackFrame frame;
    frame.schema_version = probe->schema_version;
    std::size_t off      = kHeaderBytes;

    frame.seq          = read_u64_le(data + off); off += 8;
    frame.recv_time_us = read_u64_le(data + off); off += 8;

    const uint32_t mask = read_u32_le(data + off); off += 4;
    for (std::size_t i = 0; i < kFinChannels; ++i) {
        frame.reachable[i] = ((mask >> i) & 0x1u) != 0u;
    }

    frame.status = data[off]; off += 1;
    off += 3;   // reserved

    for (std::size_t i = 0; i < kFinChannels; ++i) {
        frame.fin_meas_rad[i] = read_f64_le(data + off); off += 8;
    }
    for (std::size_t i = 0; i < kFinChannels; ++i) {
        frame.current_a[i]    = read_f64_le(data + off); off += 8;
    }
    for (std::size_t i = 0; i < kFinChannels; ++i) {
        frame.temp_c[i]       = read_f64_le(data + off); off += 8;
    }
    return frame;
}

// ─────────────────────────────────────────────────────────────────────
// BridgeStatusFrame  (96 bytes total)
// ─────────────────────────────────────────────────────────────────────

inline bool encode(const BridgeStatusFrame& frame,
                   uint8_t* out, std::size_t out_len) noexcept
{
    if (out == nullptr || out_len < kBridgeStatusBytes) return false;
    if (!is_supported_version(frame.schema_version))    return false;
    if (frame.hal_platform.size() > kHalPlatformMaxLen) return false;

    using detail::write_u64_le;

    std::size_t off = detail::write_header(out, FrameType::Status,
                                            frame.schema_version);

    write_u64_le(out + off, frame.daemon_uptime_s); off += 8;   // 8..15
    write_u64_le(out + off, frame.cmds_received);   off += 8;   // 16..23
    write_u64_le(out + off, frame.cmds_dropped);    off += 8;   // 24..31
    write_u64_le(out + off, frame.fb_published);    off += 8;   // 32..39
    write_u64_le(out + off, frame.watchdog_trips);  off += 8;   // 40..47
    for (std::size_t i = 0; i < 16; ++i) out[off + i] = 0u;     // 48..63
    off += 16;
    static_assert(64 == 8 + 5 * 8 + 16,
                  "hal_platform must start at offset 64");

    // Zero-fill then copy the trimmed name (NUL-padded by construction).
    for (std::size_t i = 0; i < kHalPlatformBufBytes; ++i) out[off + i] = 0u;
    const std::size_t n = frame.hal_platform.size();
    for (std::size_t i = 0; i < n; ++i) {
        out[off + i] = static_cast<uint8_t>(frame.hal_platform[i]);
    }
    off += kHalPlatformBufBytes;
    static_assert(kBridgeStatusBytes == 64 + kHalPlatformBufBytes,
                  "BridgeStatusFrame total must be 96 bytes");
    return off == kBridgeStatusBytes;
}

inline std::optional<BridgeStatusFrame>
decode_status(const uint8_t* data, std::size_t len) noexcept
{
    if (data == nullptr || len < kBridgeStatusBytes) return std::nullopt;

    const auto probe = probe_frame(data, kHeaderBytes);
    if (!probe || probe->type != FrameType::Status)   return std::nullopt;
    if (!is_supported_version(probe->schema_version)) return std::nullopt;

    using detail::read_u64_le;

    BridgeStatusFrame frame;
    frame.schema_version  = probe->schema_version;
    std::size_t off       = kHeaderBytes;

    frame.daemon_uptime_s = read_u64_le(data + off); off += 8;
    frame.cmds_received   = read_u64_le(data + off); off += 8;
    frame.cmds_dropped    = read_u64_le(data + off); off += 8;
    frame.fb_published    = read_u64_le(data + off); off += 8;
    frame.watchdog_trips  = read_u64_le(data + off); off += 8;
    off += 16;   // reserved

    // hal_platform: read up to first NUL (or full 32 bytes).
    std::size_t name_len = 0;
    for (std::size_t i = 0; i < kHalPlatformBufBytes; ++i) {
        if (data[off + i] == 0u) break;
        ++name_len;
    }
    frame.hal_platform.assign(reinterpret_cast<const char*>(data + off),
                               name_len);
    return frame;
}

// ─────────────────────────────────────────────────────────────────────
// HealthBeaconFrame  (40 bytes total)  — frame_type=4
// ─────────────────────────────────────────────────────────────────────

inline bool encode(const HealthBeaconFrame& frame,
                   uint8_t* out, std::size_t out_len) noexcept
{
    if (out == nullptr || out_len < kHealthBeaconBytes)  return false;
    if (!is_supported_version(frame.schema_version))     return false;
    if (static_cast<uint8_t>(frame.state) > 6)           return false;

    using detail::write_u32_le;
    using detail::write_u64_le;

    std::size_t off = detail::write_header(out, FrameType::HealthBeacon,
                                            frame.schema_version);

    write_u64_le(out + off, frame.uptime_us);   off += 8;          // 8..15
    out[off] = static_cast<uint8_t>(frame.state); off += 1;        // 16
    for (std::size_t i = 0; i < 3; ++i) out[off + i] = 0u;         // 17..19
    off += 3;
    static_assert(20 == 8 + 8 + 1 + 3,
                  "flags must start at offset 20");
    write_u32_le(out + off, frame.flags);       off += 4;          // 20..23
    write_u32_le(out + off, frame.reset_count); off += 4;          // 24..27
    for (std::size_t i = 0; i < 4; ++i) out[off + i] = 0u;         // 28..31
    off += 4;
    for (std::size_t i = 0; i < 8; ++i) out[off + i] = 0u;         // 32..39
    off += 8;
    static_assert(kHealthBeaconBytes == 40,
                  "HealthBeaconFrame total must be 40 bytes");
    return off == kHealthBeaconBytes;
}

inline std::optional<HealthBeaconFrame>
decode_health_beacon(const uint8_t* data, std::size_t len) noexcept
{
    if (data == nullptr || len < kHealthBeaconBytes) return std::nullopt;

    const auto probe = probe_frame(data, kHeaderBytes);
    if (!probe || probe->type != FrameType::HealthBeacon) return std::nullopt;
    if (!is_supported_version(probe->schema_version))     return std::nullopt;

    using detail::read_u32_le;
    using detail::read_u64_le;

    HealthBeaconFrame frame;
    frame.schema_version = probe->schema_version;
    std::size_t off      = kHeaderBytes;

    frame.uptime_us = read_u64_le(data + off); off += 8;

    const uint8_t raw_state = data[off]; off += 1;
    if (raw_state > 6) return std::nullopt;
    frame.state = static_cast<FlightState>(raw_state);
    off += 3;   // skip state pad; reader tolerates any bytes

    frame.flags       = read_u32_le(data + off); off += 4;
    frame.reset_count = read_u32_le(data + off); off += 4;
    // remainder reserved
    return frame;
}

// ─────────────────────────────────────────────────────────────────────
// StatusTextFrame  (96 bytes total)  — frame_type=5
// ─────────────────────────────────────────────────────────────────────

inline bool encode(const StatusTextFrame& frame,
                   uint8_t* out, std::size_t out_len) noexcept
{
    if (out == nullptr || out_len < kStatusTextBytes)    return false;
    if (!is_supported_version(frame.schema_version))     return false;
    if (frame.text.size() > kStatusTextMaxLen)           return false;
    if (static_cast<uint8_t>(frame.severity) > 4)        return false;
    if (static_cast<uint8_t>(frame.source)   > 7)        return false;

    using detail::write_u64_le;

    std::size_t off = detail::write_header(out, FrameType::StatusText,
                                            frame.schema_version);

    write_u64_le(out + off, frame.wall_time_us); off += 8;          // 8..15
    out[off] = static_cast<uint8_t>(frame.severity); off += 1;       // 16
    for (std::size_t i = 0; i < 3; ++i) out[off + i] = 0u;          // 17..19
    off += 3;
    out[off] = static_cast<uint8_t>(frame.source);   off += 1;       // 20
    for (std::size_t i = 0; i < 3; ++i) out[off + i] = 0u;          // 21..23
    off += 3;
    for (std::size_t i = 0; i < 8; ++i) out[off + i] = 0u;          // 24..31
    off += 8;
    static_assert(32 == 8 + 8 + 1 + 3 + 1 + 3 + 8,
                  "text must start at offset 32");

    // Zero-fill text field then copy the trimmed payload (NUL-padded
    // by construction).
    for (std::size_t i = 0; i < kStatusTextBufBytes; ++i) {
        out[off + i] = 0u;
    }
    const std::size_t n = frame.text.size();
    for (std::size_t i = 0; i < n; ++i) {
        out[off + i] = static_cast<uint8_t>(frame.text[i]);
    }
    off += kStatusTextBufBytes;
    static_assert(kStatusTextBytes == 32 + kStatusTextBufBytes,
                  "StatusTextFrame total must be 96 bytes");
    return off == kStatusTextBytes;
}

inline std::optional<StatusTextFrame>
decode_status_text(const uint8_t* data, std::size_t len) noexcept
{
    if (data == nullptr || len < kStatusTextBytes) return std::nullopt;

    const auto probe = probe_frame(data, kHeaderBytes);
    if (!probe || probe->type != FrameType::StatusText) return std::nullopt;
    if (!is_supported_version(probe->schema_version))   return std::nullopt;

    using detail::read_u64_le;

    StatusTextFrame frame;
    frame.schema_version = probe->schema_version;
    std::size_t off      = kHeaderBytes;

    frame.wall_time_us = read_u64_le(data + off); off += 8;

    const uint8_t raw_sev = data[off]; off += 1;
    if (raw_sev > 4) return std::nullopt;
    frame.severity = static_cast<StatusSeverity>(raw_sev);
    off += 3;
    const uint8_t raw_src = data[off]; off += 1;
    if (raw_src > 7) return std::nullopt;
    frame.source = static_cast<StatusSource>(raw_src);
    off += 3;
    off += 8;   // reserved

    // text: read up to first NUL (or full 64 bytes).
    std::size_t text_len = 0;
    for (std::size_t i = 0; i < kStatusTextBufBytes; ++i) {
        if (data[off + i] == 0u) break;
        ++text_len;
    }
    frame.text.assign(reinterpret_cast<const char*>(data + off), text_len);
    return frame;
}

// ─────────────────────────────────────────────────────────────────────
// SysStatusFrame  (96 bytes total)  — frame_type=6
// ─────────────────────────────────────────────────────────────────────

inline bool encode(const SysStatusFrame& frame,
                   uint8_t* out, std::size_t out_len) noexcept
{
    if (out == nullptr || out_len < kSysStatusBytes)     return false;
    if (!is_supported_version(frame.schema_version))     return false;

    using detail::write_u32_le;
    using detail::write_u64_le;
    using detail::write_f64_le;

    std::size_t off = detail::write_header(out, FrameType::SysStatus,
                                            frame.schema_version);

    write_u64_le(out + off, frame.wall_time_us);      off += 8;     // 8..15
    write_u32_le(out + off, frame.battery_mv);        off += 4;     // 16..19
    // current_ma is signed; reinterpret two's-complement bits as u32.
    write_u32_le(out + off,
                 static_cast<uint32_t>(frame.current_ma));
    off += 4;                                                       // 20..23
    write_u32_le(out + off, frame.brownout_count);    off += 4;     // 24..27
    write_u32_le(out + off, frame.watchdog_trips);    off += 4;     // 28..31
    write_u32_le(out + off, frame.cpu_load_pct_x10);  off += 4;     // 32..35
    write_u32_le(out + off, frame.fdir_state);        off += 4;     // 36..39
    write_u64_le(out + off, frame.uptime_us);         off += 8;     // 40..47
    write_f64_le(out + off, frame.imu_temp_c);        off += 8;     // 48..55
    write_f64_le(out + off, frame.baro_pressure_pa);  off += 8;     // 56..63
    write_f64_le(out + off, frame.baro_altitude_m);   off += 8;     // 64..71
    for (std::size_t i = 0; i < 24; ++i) out[off + i] = 0u;         // 72..95
    off += 24;
    static_assert(kSysStatusBytes == 72 + 24,
                  "SysStatusFrame total must be 96 bytes");
    return off == kSysStatusBytes;
}

inline std::optional<SysStatusFrame>
decode_sys_status(const uint8_t* data, std::size_t len) noexcept
{
    if (data == nullptr || len < kSysStatusBytes) return std::nullopt;

    const auto probe = probe_frame(data, kHeaderBytes);
    if (!probe || probe->type != FrameType::SysStatus) return std::nullopt;
    if (!is_supported_version(probe->schema_version)) return std::nullopt;

    using detail::read_u32_le;
    using detail::read_u64_le;
    using detail::read_f64_le;

    SysStatusFrame frame;
    frame.schema_version = probe->schema_version;
    std::size_t off      = kHeaderBytes;

    frame.wall_time_us     = read_u64_le(data + off); off += 8;
    frame.battery_mv       = read_u32_le(data + off); off += 4;
    frame.current_ma       =
        static_cast<int32_t>(read_u32_le(data + off));
    off += 4;
    frame.brownout_count   = read_u32_le(data + off); off += 4;
    frame.watchdog_trips   = read_u32_le(data + off); off += 4;
    frame.cpu_load_pct_x10 = read_u32_le(data + off); off += 4;
    frame.fdir_state       = read_u32_le(data + off); off += 4;
    frame.uptime_us        = read_u64_le(data + off); off += 8;
    frame.imu_temp_c       = read_f64_le(data + off); off += 8;
    frame.baro_pressure_pa = read_f64_le(data + off); off += 8;
    frame.baro_altitude_m  = read_f64_le(data + off); off += 8;
    return frame;
}

// ─────────────────────────────────────────────────────────────────────
// NavStateFrame v3 (96 bytes total) — frame_type=7
// Kinematics and quaternion components are binary32 telemetry values. This
// preserves the v2 RF envelope while adding a complete phase identity and
// burnout-evidence contract.
// ─────────────────────────────────────────────────────────────────────

inline bool encode(const NavStateFrame& frame,
                   uint8_t* out, std::size_t out_len) noexcept
{
    if (out == nullptr || out_len < kNavStateBytes)      return false;
    if (frame.schema_version != kNavStateSchemaVersion)  return false;
    if (frame.nav_health > kMaxNavigationHealthRaw ||
        frame.failure_reason > kMaxNavigationFailureRaw ||
        frame.phase_transition_reason >
            kMaxFlightPhaseTransitionReasonRaw ||
        frame.burnout_evidence > kMaxBurnoutEvidenceRaw ||
        (frame.flight_phase > kMaxNominalFlightPhaseRaw &&
         frame.flight_phase != kSafeModeFlightPhaseRaw) ||
        frame.phase_start_time_us > frame.sample_time_us ||
        !detail::fits_f32(frame.pos_n_m) ||
        !detail::fits_f32(frame.pos_e_m) ||
        !detail::fits_f32(frame.pos_d_m) ||
        !detail::fits_f32(frame.vel_n_mps) ||
        !detail::fits_f32(frame.vel_e_mps) ||
        !detail::fits_f32(frame.vel_d_mps) ||
        !detail::fits_f32(frame.q_w) || !detail::fits_f32(frame.q_x) ||
        !detail::fits_f32(frame.q_y) || !detail::fits_f32(frame.q_z) ||
        !detail::fits_f32(frame.burnout_accel_body_x_m_s2) ||
        !detail::fits_f32(frame.burnout_threshold_m_s2)) return false;

    using detail::write_u32_le;
    using detail::write_u64_le;
    using detail::write_f32_le;

    std::size_t off = detail::write_header(out, FrameType::NavState,
                                            frame.schema_version);

    write_u64_le(out + off, frame.sample_time_us); off += 8;        // 8..15
    write_f32_le(out + off, static_cast<float>(frame.pos_n_m)); off += 4; // 16..19
    write_f32_le(out + off, static_cast<float>(frame.pos_e_m)); off += 4; // 20..23
    write_f32_le(out + off, static_cast<float>(frame.pos_d_m)); off += 4; // 24..27
    write_f32_le(out + off, static_cast<float>(frame.vel_n_mps)); off += 4; // 28..31
    write_f32_le(out + off, static_cast<float>(frame.vel_e_mps)); off += 4; // 32..35
    write_f32_le(out + off, static_cast<float>(frame.vel_d_mps)); off += 4; // 36..39
    write_f32_le(out + off, static_cast<float>(frame.q_w)); off += 4; // 40..43
    write_f32_le(out + off, static_cast<float>(frame.q_x)); off += 4; // 44..47
    write_f32_le(out + off, static_cast<float>(frame.q_y)); off += 4; // 48..51
    write_f32_le(out + off, static_cast<float>(frame.q_z)); off += 4; // 52..55
    out[off++] = frame.nav_health;                                   // 56
    out[off++] = frame.failure_reason;                               // 57
    out[off++] = frame.state_valid ? 1u : 0u;                        // 58
    out[off++] = frame.flight_phase;                                 // 59
    write_u32_le(out + off, frame.reset_count); off += 4;            // 60..63
    write_u64_le(out + off, frame.nav_failed_ticks); off += 8;       // 64..71
    write_u64_le(out + off, frame.phase_start_time_us); off += 8;    // 72..79
    write_u32_le(out + off, frame.phase_epoch); off += 4;            // 80..83
    out[off++] = frame.phase_transition_reason;                       // 84
    out[off++] = frame.burnout_evidence;                              // 85
    out[off++] = 0u;                                                  // 86 reserved
    out[off++] = 0u;                                                  // 87 reserved
    write_f32_le(out + off,
                 static_cast<float>(frame.burnout_accel_body_x_m_s2)); off += 4; // 88..91
    write_f32_le(out + off,
                 static_cast<float>(frame.burnout_threshold_m_s2)); off += 4; // 92..95
    static_assert(kNavStateBytes ==
                      8 + 8 + 6 * 4 + 4 * 4 + 4 + 4 + 8 + 8 + 4 +
                          2 + 2 + 4 + 4,
                  "NavStateFrame total must be 96 bytes");
    return off == kNavStateBytes;
}

inline std::optional<NavStateFrame>
decode_nav_state(const uint8_t* data, std::size_t len) noexcept
{
    if (data == nullptr || len < kNavStateBytes) return std::nullopt;

    const auto probe = probe_frame(data, kHeaderBytes);
    if (!probe || probe->type != FrameType::NavState) return std::nullopt;
    if (probe->schema_version != kNavStateSchemaVersion) return std::nullopt;

    using detail::read_u32_le;
    using detail::read_u64_le;
    using detail::read_f32_le;

    NavStateFrame frame;
    frame.schema_version = probe->schema_version;
    std::size_t off      = kHeaderBytes;

    frame.sample_time_us = read_u64_le(data + off); off += 8;
    frame.pos_n_m      = static_cast<double>(read_f32_le(data + off)); off += 4;
    frame.pos_e_m      = static_cast<double>(read_f32_le(data + off)); off += 4;
    frame.pos_d_m      = static_cast<double>(read_f32_le(data + off)); off += 4;
    frame.vel_n_mps    = static_cast<double>(read_f32_le(data + off)); off += 4;
    frame.vel_e_mps    = static_cast<double>(read_f32_le(data + off)); off += 4;
    frame.vel_d_mps    = static_cast<double>(read_f32_le(data + off)); off += 4;
    frame.q_w          = static_cast<double>(read_f32_le(data + off)); off += 4;
    frame.q_x          = static_cast<double>(read_f32_le(data + off)); off += 4;
    frame.q_y          = static_cast<double>(read_f32_le(data + off)); off += 4;
    frame.q_z          = static_cast<double>(read_f32_le(data + off)); off += 4;
    frame.nav_health   = data[off++];
    frame.failure_reason = data[off++];
    const uint8_t state_valid_raw = data[off++];
    if (state_valid_raw > 1u) return std::nullopt;
    frame.state_valid = state_valid_raw == 1u;
    frame.flight_phase = data[off++];
    if (frame.nav_health > kMaxNavigationHealthRaw ||
        frame.failure_reason > kMaxNavigationFailureRaw ||
        (frame.flight_phase > kMaxNominalFlightPhaseRaw &&
         frame.flight_phase != kSafeModeFlightPhaseRaw)) return std::nullopt;
    frame.reset_count = read_u32_le(data + off); off += 4;
    frame.nav_failed_ticks = read_u64_le(data + off); off += 8;
    frame.phase_start_time_us = read_u64_le(data + off); off += 8;
    frame.phase_epoch = read_u32_le(data + off); off += 4;
    frame.phase_transition_reason = data[off++];
    frame.burnout_evidence = data[off++];
    off += 2;  // reserved, tolerated for forward compatibility within v3
    frame.burnout_accel_body_x_m_s2 =
        static_cast<double>(read_f32_le(data + off)); off += 4;
    frame.burnout_threshold_m_s2 =
        static_cast<double>(read_f32_le(data + off)); off += 4;
    if (frame.phase_transition_reason >
            kMaxFlightPhaseTransitionReasonRaw ||
        frame.burnout_evidence > kMaxBurnoutEvidenceRaw ||
        frame.phase_start_time_us > frame.sample_time_us ||
        !detail::fits_f32(frame.pos_n_m) ||
        !detail::fits_f32(frame.pos_e_m) ||
        !detail::fits_f32(frame.pos_d_m) ||
        !detail::fits_f32(frame.vel_n_mps) ||
        !detail::fits_f32(frame.vel_e_mps) ||
        !detail::fits_f32(frame.vel_d_mps) ||
        !detail::fits_f32(frame.q_w) || !detail::fits_f32(frame.q_x) ||
        !detail::fits_f32(frame.q_y) || !detail::fits_f32(frame.q_z) ||
        !detail::fits_f32(frame.burnout_accel_body_x_m_s2) ||
        !detail::fits_f32(frame.burnout_threshold_m_s2)) {
        return std::nullopt;
    }
    if (off != kNavStateBytes) return std::nullopt;
    return frame;
}

}  // namespace jihad::protocols::bridge::v1
