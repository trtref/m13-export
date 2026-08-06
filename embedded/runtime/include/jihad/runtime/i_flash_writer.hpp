// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential
// embedded/runtime/include/jihad/runtime/i_flash_writer.hpp
// @req SR-CAL-001
//
// Phase 4 (J-CAL.K3) — abstract IFlashWriter interface for CAL section
// persistence. Production STM32 implementation lives in
// `embedded/platform/stm32/cal_flash_writer.cpp`; host tests inject
// a `MockFlashWriter` that records writes to a RAM buffer.
//
// Lifetime: caller owns. The interface is hot-path-friendly (no
// exceptions, no allocation), but actual STM32 flash erase + program
// blocks for ~50 ms per sector — calibration_orchestrator runs in
// the lab phase, NOT during flight, so the blocking is acceptable.

#pragma once

#include <cstddef>
#include <cstdint>

namespace jihad::runtime {

enum class FlashStatus : int {
    OK              = 0,
    InvalidAddress  = 1,  // addr/len out of partition bounds
    EraseFailed     = 2,  // hardware erase rejected (HAL_FLASH_Erase != HAL_OK)
    ProgramFailed   = 3,  // program rejected (write returned error)
    VerifyMismatch  = 4,  // read-back after write != source bytes
};

constexpr const char* to_string(FlashStatus s) noexcept {
    switch (s) {
        case FlashStatus::OK:             return "ok";
        case FlashStatus::InvalidAddress: return "invalid_address";
        case FlashStatus::EraseFailed:    return "erase_failed";
        case FlashStatus::ProgramFailed:  return "program_failed";
        case FlashStatus::VerifyMismatch: return "verify_mismatch";
    }
    return "unknown";
}

// ─────────────────────────────────────────────────────────────────────
// IFlashWriter — abstract erase + program + verify primitive.
//
// All ops target the CAL_SECTION partition (linker symbols
// `_cal_section_start` + `_cal_section_size`). The implementation
// must respect STM32H7 flash constraints:
//   * Erase granularity: 128 KB sectors. The partition is one
//     sector, so `erase(addr=section_start)` erases the whole CAL.
//   * Program granularity: 32 bytes (256 bits) per atomic write.
//     `program` rounds source length up to 32-byte boundary,
//     padding with 0xFF.
//   * Read: the section is memory-mapped post-erase, so calibration_
//     loader reads directly without going through this interface.
// ─────────────────────────────────────────────────────────────────────
class IFlashWriter {
public:
    virtual ~IFlashWriter() = default;

    // Erase the entire CAL_SECTION (one 128 KB sector). Returns OK
    // on success. After erase, all bytes read 0xFF (STM32H7 erased
    // state).
    virtual FlashStatus erase_partition() noexcept = 0;

    // Program `len` bytes from `src` to the beginning of CAL_SECTION.
    // Caller is responsible for calling `erase_partition()` first
    // (programming over un-erased flash silently fails on STM32H7).
    // Length is rounded up to 32-byte boundary internally.
    virtual FlashStatus program(const void* src, std::size_t len) noexcept = 0;

    // Read-back verify: compare CAL_SECTION first `len` bytes with
    // `expected`. Returns VerifyMismatch on any byte difference.
    virtual FlashStatus verify(const void* expected, std::size_t len) noexcept = 0;
};

}  // namespace jihad::runtime
