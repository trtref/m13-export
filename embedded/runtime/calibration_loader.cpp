// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential
// embedded/runtime/calibration_loader.cpp
// @req SR-CAL-001
// @req SR-DEP-001
//
// Phase 4 (J-CAL.K2) — sensor calibration loader implementation.
//
// Closes `MOCK_DEBT::cal-loader-pending` (Cat -2).
//
// See calibration_loader.hpp for the contract + axiom analysis.
//
// Implementation notes:
//   * The flash read is a single `memcpy` of `sizeof(CalibrationRecord)`
//     bytes. STM32H7 flash is memory-mapped (0x08000000+) and reads
//     are word-aligned and uncached for our flat-MPU layout — the
//     compiler emits LDR/STR instructions, no special accessor needed.
//   * "Uninitialized flash" detection: all 0xFF means the sector has
//     been erased but never programmed (STM32H7 erase value). We
//     check just the magic field — if it's 0xFFFFFFFF, the sector
//     is fresh.
//   * Schema version check: rejects records older or newer than
//     the build's compile-time `kCalibrationSchemaVersion`.
//   * Signature check: Ed25519 over the bytes before `signature`,
//     verified with the calibration key (not the build key).
//   * Driver wiring (Phase 4 K2.1, deferred): the loader's outputs
//     should populate `IMU::set_calibration(bias, scale)` etc. Until
//     K2.1 wires the per-driver setters, this TU just reads the
//     record into the caller's buffer + lets the caller decide what
//     to do with it. The bindings layer (firmware/flight_bindings.cpp)
//     will consume the record in K2.1.

#include "jihad/runtime/calibration_loader.hpp"

#include "jihad/runtime/cal_signature.hpp"

#include <cstddef>  // offsetof
#include <cstring>  // std::memcpy

namespace jihad::runtime {

namespace {

// J-BUA Phase 2 (§43): whole-record uninitialized scan. A truly fresh
// STM32H7 erase leaves EVERY byte 0xFF. The old check sampled only the
// first 16 bytes, so a PARTIAL erase that wiped the header but left a
// stale coefficient tail was mis-reported as UninitializedFlash and the
// caller assumed fresh flash (HARDWARE_STAGE6_AUDIT §43). Now the scan
// covers the whole record: all-0xFF → uninitialised; any mix (e.g. a
// half-erased record) → NOT uninitialised, so the magic/schema/payload
// checks below classify it as structurally invalid (MagicMismatch / …)
// and the Ed25519 signature is the authoritative integrity gate.
//
// J-BUA Phase 2 deferral (Rule #38): the audit also proposed a signed
// CRC32 field (`reserved_header` → `crc32_payload`) as a pre-signature
// integrity check, and renaming the magic bytes 'PCAL' → 'JCAL'. BOTH
// live inside the Ed25519-signed region; the only existing records are
// the host signature test vectors (test_cal_signature.cpp / test_cal_
// flash_writer.cpp) whose hardcoded signatures cannot be regenerated
// without the test private key (absent from the repo). Changing the
// signed bytes would silently invalidate those vectors, so those two
// edges are deferred. The widened scan + magic + signature already close
// the operational §43 gap (partial erase no longer reads as fresh).
bool looks_uninitialized(const void* src, std::size_t len) noexcept {
    const auto* bytes = static_cast<const std::uint8_t*>(src);
    for (std::size_t i = 0; i < len; ++i) {
        if (bytes[i] != 0xFFu) return false;
    }
    return true;
}

LoadResult parse_calibration_shape(const void* src,
                                   std::size_t src_len,
                                   CalibrationRecord* out) noexcept {
    if (out == nullptr || src == nullptr || src_len < sizeof(CalibrationRecord)) {
        return LoadResult::PayloadSizeOutOfRange;
    }

    // Whole-record uninitialized check before parsing the header.
    if (looks_uninitialized(src, sizeof(CalibrationRecord))) {
        return LoadResult::UninitializedFlash;
    }

    // Word-aligned bulk copy — safe even on Cortex-M7 with strict
    // alignment because src is the flash base (page-aligned) and
    // out lives in AXI_SRAM (4-byte aligned).
    std::memcpy(out, src, sizeof(CalibrationRecord));

    if (out->magic != kCalibrationMagic) {
        return LoadResult::MagicMismatch;
    }
    if (out->schema_version != kCalibrationSchemaVersion) {
        return LoadResult::SchemaVersionMismatch;
    }
    if (out->payload_size != sizeof(CalibrationRecord) -
                             sizeof(CalibrationRecord::signature)) {
        return LoadResult::PayloadSizeOutOfRange;
    }

    return LoadResult::OK;
}

}  // namespace

LoadResult load_calibration(const void* src, std::size_t src_len,
                            CalibrationRecord* out) noexcept {
    const auto shape = parse_calibration_shape(src, src_len, out);
    if (shape != LoadResult::OK) return shape;
    if (!verify_signature(*out)) {
        *out = CalibrationRecord {};
        return LoadResult::SignatureUnverified;
    }
    return LoadResult::OK;
}

LoadResult load_calibration_with_signature_verifier(
    const void* src,
    std::size_t src_len,
    CalibrationRecord* out,
    const std::uint8_t public_key[32],
    ICalibrationEd25519Verifier& verifier) noexcept {
    const auto shape = parse_calibration_shape(src, src_len, out);
    if (shape != LoadResult::OK) return shape;
    if (!verify_signature_with_public_key(*out, public_key, verifier)) {
        *out = CalibrationRecord {};
        return LoadResult::SignatureUnverified;
    }
    return LoadResult::OK;
}

// ─────────────────────────────────────────────────────────────────────
// Cross-compile path: read from the linker-defined CAL_SECTION.
//
// The linker provides:
//   _cal_section_start — base address (0x081E0000 on pixhawk-6x)
//   _cal_section_size  — partition size (128 KB on pixhawk-6x)
//
// On the host build these symbols are absent; we provide a weak stub
// that always reports UninitializedFlash so host tests don't crash.
// ─────────────────────────────────────────────────────────────────────

#if defined(__ARM_ARCH) && defined(JIHAD_HAS_CAL_SECTION)

// Linker symbols — populated by the board's linker.ld script (K1).
//
// J-CRT Phase 4B (structural fix, Rule #15): the guard no longer enumerates
// board names. It selects the real flash loader for ANY board that opts in via
// the `JIHAD_HAS_CAL_SECTION` compile define. That define is set in the board's
// own CMakeLists.txt (co-located with `JIHAD_BOARD_<NAME>=1`) for every board
// whose linker.ld exports `_cal_section_start`/`_cal_section_size`. Adding a
// fourth CAL board now requires editing only that board (its CMakeLists +
// board.yaml `capabilities.cal_section: true`) — NEVER this file.
//
// History: Phase 4A widened an explicit `defined(JIHAD_BOARD_*)` list to add
// badr3-h753 after it was silently excluded (MOCK_DEBT::badr3-excluded-cal
// -guard → host stub → calibration-blind). Phase 4B removes the per-board list
// entirely so the class cannot recur. Three-way parity (linker.ld symbol ↔
// CMakeLists `JIHAD_HAS_CAL_SECTION` ↔ board.yaml `capabilities.cal_section`)
// is enforced by `tools/check_cal_section_guard_parity.py` (Rule #59 gate) +
// `tools/codegen_board_features.py --check`.
extern "C" {
    extern std::uint8_t _cal_section_start;
    extern std::uint8_t _cal_section_size;  // address-only, value is the size
}

LoadResult load_calibration_from_flash(CalibrationRecord* out) noexcept {
    const auto* src = &_cal_section_start;
    // `_cal_section_size` is a linker address symbol whose VALUE is
    // the size (per the K1 linker.ld script: `_cal_section_size =
    // LENGTH(CAL_SECTION);`). Read the address-as-integer.
    const auto src_len = reinterpret_cast<std::size_t>(&_cal_section_size);
    return load_calibration(src, src_len, out);
}

#else

// Host build: no CAL_SECTION in the link. Always return
// UninitializedFlash so host tests can exercise the loader's parser
// path by calling `load_calibration` directly with a synthetic buffer.
LoadResult load_calibration_from_flash(CalibrationRecord* /*out*/) noexcept {
    return LoadResult::UninitializedFlash;
}

#endif

}  // namespace jihad::runtime
