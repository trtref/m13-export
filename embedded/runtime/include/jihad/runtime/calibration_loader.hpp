// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential
// embedded/runtime/include/jihad/runtime/calibration_loader.hpp
// @req SR-CAL-001
// @req SR-DEP-001
//
// Phase 4 (J-CAL.K2) — sensor calibration loader at boot.
//
// The founding deficit (BOARD_PAYLOAD_DELIVERY_PLAN.md §2.9, K2):
//   The CalibrationOrchestrator class
//   (embedded/runtime/include/jihad/runtime/calibration_orchestrator.hpp)
//   exists + computes gyro_bias / accel_offset / mag_hard_iron / pitot_zero
//   from in-lab calibration runs, but its outputs go nowhere —
//   there is no persistence backend. On every power-cycle the IMU
//   driver starts with bias=0, accel scale=1, mag=ideal, EKF
//   diverges within seconds.
//
// This header defines the on-flash `CalibrationRecord` POD that
// `cal_flash_writer.cpp` (K3) writes to the CAL_SECTION (K1) and
// `calibration_loader.cpp` (this TU's .cpp) reads back at boot to
// populate IMU/Mag/Baro/Pitot driver biases BEFORE the EKF starts.
//
// Layout discipline (axiom 3b + AGENTS.md Rule #21):
//   * `CalibrationRecord` is trivially-copyable POD so the loader
//     can `memcpy` from FLASH without parsing.
//   * Endianness: little-endian (matches STM32 + the wire format
//     used by `cal_flash_writer.cpp`). Cross-compile target only.
//   * Schema version stamped in the header: any change to
//     CalibrationRecord requires bumping `kCalibrationSchemaVersion`
//     so the loader rejects stale records.
//   * Signature: the record carries 64 bytes of Ed25519 signature
//     computed by the calibration tool using the calibration key
//     (NOT the build key — Axiom 3b separation). The loader verifies
//     the signature before returning OK.

#pragma once

#include <cstddef>
#include <cstdint>

namespace jihad::runtime {

// ─────────────────────────────────────────────────────────────────────
// Schema version — bumped on layout change. Loader rejects records
// with mismatched version (returns LoadResult::SchemaVersionMismatch).
// ─────────────────────────────────────────────────────────────────────
inline constexpr std::uint32_t kCalibrationSchemaVersion = 1u;

// Magic header bytes (printable ASCII "PCAL", little-endian) — first 4
// bytes of every valid CalibrationRecord. Catches uninitialized flash
// (all 0xFF) or foreign data without parsing the body.
//
// J-BUA Phase 2 (HARDWARE_STAGE6_AUDIT §44): the constant holds
// 0x4C414350, whose LE bytes spell "PCAL"; a stale comment previously
// claimed "JCAL", so hex-dump searches for the documented magic found
// nothing. The comment is now corrected to the ACTUAL bytes. The audit's
// preferred fix (renaming the bytes to "JCAL") is DEFERRED: it lives
// inside the Ed25519-signed region, and the only existing records are the
// host signature test vectors (test_cal_signature.cpp / test_cal_flash_
// writer.cpp) whose hardcoded signatures cannot be regenerated without the
// test private key (absent from the repo). Renaming the bytes would
// silently invalidate those vectors. Resolving the comment/bytes drift —
// the operational half of §44 — needs no signed-region change.
inline constexpr std::uint32_t kCalibrationMagic = 0x4C414350u;  // 'PCAL' little-endian

// ─────────────────────────────────────────────────────────────────────
// CalibrationRecord — POD-style on-flash format.
//
// Total size: kept small enough to fit within one STM32H7 flash
// program unit (32 bytes = 256 bits per RM0433 §4.3.2). The fixed
// layout is signed once + verified at every boot.
// ─────────────────────────────────────────────────────────────────────
struct CalibrationRecord {
    // ── Header (16 bytes) ─────────────────────────────────────────
    std::uint32_t  magic            = 0;      // == kCalibrationMagic on valid record
    std::uint32_t  schema_version   = 0;      // == kCalibrationSchemaVersion
    std::uint32_t  payload_size     = 0;      // size of (record - signature) for hash
    std::uint32_t  reserved_header  = 0;      // pad to 16; reserved for a future
                                              // signed CRC32 pre-check (J-BUA Phase 2
                                              // deferred — see §43 note in the .cpp).

    // ── IMU calibration (60 bytes) ────────────────────────────────
    // Gyro bias (rad/s, per-axis). Subtracted from raw IMU gyro
    // reads before the EKF predict step.
    float          gyro_bias_x      = 0.0f;
    float          gyro_bias_y      = 0.0f;
    float          gyro_bias_z      = 0.0f;
    // Accel bias (m/s², per-axis). Subtracted from raw IMU accel
    // reads (after the body-axis-aligned 6-position calibration).
    float          accel_bias_x     = 0.0f;
    float          accel_bias_y     = 0.0f;
    float          accel_bias_z     = 0.0f;
    // Accel scale-factor correction (dimensionless, per-axis).
    // Multiplied with (raw - bias) → corrected accel.
    float          accel_scale_x    = 1.0f;
    float          accel_scale_y    = 1.0f;
    float          accel_scale_z    = 1.0f;
    // IMU die temperature at which the calibration was performed
    // (°C). Used by the loader to log a warning if the current
    // boot temperature differs by > 15°C — the bias is temperature-
    // dependent and may need re-calibration on big swings.
    float          imu_temp_c       = 25.0f;
    // Reserved for K2.1 (temperature compensation polynomial coeffs).
    float          reserved_imu[2]  = {0.0f, 0.0f};

    // ── Mag calibration (48 bytes) ────────────────────────────────
    // Hard-iron bias (μT, per-axis). Subtracted from raw mag reads.
    float          mag_hard_iron_x  = 0.0f;
    float          mag_hard_iron_y  = 0.0f;
    float          mag_hard_iron_z  = 0.0f;
    // Soft-iron matrix (row-major 3×3). Multiplied with (raw -
    // hard_iron) → corrected mag.
    float          mag_soft_iron[9] = {1.0f, 0.0f, 0.0f,
                                       0.0f, 1.0f, 0.0f,
                                       0.0f, 0.0f, 1.0f};

    // ── Baro + Pitot calibration (8 bytes) ────────────────────────
    float          baro_offset_pa   = 0.0f;
    float          pitot_zero_pa    = 0.0f;

    // ── Provenance (8 bytes) ──────────────────────────────────────
    // Wall-clock when the calibration was performed (Unix timestamp,
    // seconds since 1970-01-01 UTC). Operator-facing audit log only;
    // the EKF doesn't read this field.
    std::uint64_t  calibrated_at_unix_s = 0;

    // ── Signature (64 bytes) ──────────────────────────────────────
    // Ed25519 signature over the preceding fields (header + IMU +
    // mag + baro + pitot + provenance = 140 bytes). Computed with
    // the calibration key by the ground tool (K5); verified in K4.
    std::uint8_t   signature[64]    = {};
};

// Layout sanity: the schema version + magic header guarantee
// loader-side detection of layout drift. The exact byte size is
// allowed to vary across compilers (compiler-emitted padding +
// alignment), but the field offsets remain stable on a given target
// because every member is a primitive or POD array. The runtime
// `payload_size` field carries the writer's view of the layout for
// cross-target validation in K3.
//
// Bounds are loose: at minimum the signature (64 bytes) + at most
// half of an STM32H7 flash sector (64 KB). The real size lands in
// K2.1 when we settle the per-driver setter layout.
static_assert(sizeof(CalibrationRecord) >= sizeof(CalibrationRecord::signature),
              "CalibrationRecord must at least contain its signature.");
static_assert(sizeof(CalibrationRecord) <= 4096,
              "CalibrationRecord must fit comfortably within one "
              "STM32H7 flash sector (128 KB) — current ceiling 4 KB.");

// ─────────────────────────────────────────────────────────────────────
// LoadResult — discriminator for the loader's outcome. Maps to a
// boot-time return code so board_init can decide whether to enter
// safe mode (CalibrationMissing → "uncalibrated boot" — controlled
// degradation per Axiom 3b: the operator can still flash a new
// calibration record without losing the build's signed bundle).
// ─────────────────────────────────────────────────────────────────────
enum class LoadResult : int {
    OK                       = 0,
    UninitializedFlash       = 1,  // CAL_SECTION reads all 0xFF (never written)
    MagicMismatch            = 2,  // first 4 bytes != kCalibrationMagic
    SchemaVersionMismatch    = 3,  // schema_version != kCalibrationSchemaVersion
    PayloadSizeOutOfRange    = 4,  // payload_size > sizeof(record) - 64
    SignatureUnverified      = 5,  // Ed25519 signature check failed/unavailable
};

constexpr const char* to_string(LoadResult r) noexcept {
    switch (r) {
        case LoadResult::OK:                    return "ok";
        case LoadResult::UninitializedFlash:    return "uninitialized";
        case LoadResult::MagicMismatch:         return "magic_mismatch";
        case LoadResult::SchemaVersionMismatch: return "schema_mismatch";
        case LoadResult::PayloadSizeOutOfRange: return "payload_oversize";
        case LoadResult::SignatureUnverified:   return "signature_invalid";
    }
    return "unknown";
}

// ─────────────────────────────────────────────────────────────────────
// load_calibration — read the CAL_SECTION from flash, validate, and
// (on K2.1+) push the biases into the IMU/Mag/Baro/Pitot drivers.
//
// Parameters:
//   src     — pointer to the start of the CAL section. On the ARM
//             firmware build this is `&_cal_section_start` (linker
//             symbol from K1). On host tests this is a heap buffer.
//   src_len — bytes available at `src`. Must be >= sizeof(CalibrationRecord).
//   out     — destination record. Populated on OK.
//
// Returns OK on success, one of the LoadResult discriminators on
// failure. The caller (board_init step 6.5) decides the policy:
// today, a failed load is logged + boot continues with default
// (zero-bias) calibration; callers can use SignatureUnverified to
// refuse arming.
//
// Hot-path discipline (per Rule #26):
//   * Allocation-free.
//   * No exceptions (-fno-exceptions ARM build).
//   * O(sizeof(CalibrationRecord)) work.
// ─────────────────────────────────────────────────────────────────────
LoadResult load_calibration(const void* src, std::size_t src_len,
                            CalibrationRecord* out) noexcept;

class ICalibrationEd25519Verifier;

LoadResult load_calibration_with_signature_verifier(
    const void* src,
    std::size_t src_len,
    CalibrationRecord* out,
    const std::uint8_t public_key[32],
    ICalibrationEd25519Verifier& verifier) noexcept;

// Convenience overload that reads from the linker-defined CAL section
// (uses `_cal_section_start` + `_cal_section_size` symbols). Only
// usable on the cross-compile target; the host build links a stub
// that returns LoadResult::UninitializedFlash (no CAL section
// reserved in the host link).
LoadResult load_calibration_from_flash(CalibrationRecord* out) noexcept;

}  // namespace jihad::runtime
