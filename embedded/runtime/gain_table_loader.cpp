// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential
// embedded/runtime/gain_table_loader.cpp
// @req SR-CTL-GAIN-TABLE-002
// @req Rule #13 (Fail-Loud) Rule #21 (Portability) Rule #67 (Provenance)
//
// J-BPI.3c.1 — FLASH-partition wrapper implementation.
//
// Format details in the core header
// (``core_cpp/include/jihad/control/gain_table.hpp``); this file
// keeps the linker-symbol resolution + the reason-string formatter
// in one place so future package-boot consumers and on-board LQR
// scheduler) get the same diagnostic ergonomics as ``mission_loader``.

#include "jihad/runtime/gain_table_loader.hpp"

#include "bootloader/signature_verify/sha256.hpp"

#include <cstdarg>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <fstream>
#include <vector>

// J-BPI.3c.1 — linker-defined FLASH partition symbols (Phase 3a §2).
// MUST be at file scope (NOT inside a namespace) so the linker can
// resolve them — the linker script writes the symbol names verbatim.
// The ``extern "C"`` avoids any C++ name mangling at the resolution
// boundary.
#if defined(__arm__) || defined(__aarch64__)
extern "C" {
    extern const std::uint8_t _gain_table_section_start[];
    extern const std::uint8_t _gain_table_section_size[];  // symbol VALUE = size
}
#endif

namespace jihad::runtime {

namespace {

// Atomic reason-field writer (mirrors mission_loader pattern).
void set_report(GainTableLoadReport* rep,
                GainTableLoadStatus  status,
                const char*          fmt,
                ...) noexcept {
    if (rep == nullptr) return;
    rep->status = status;
    if (fmt == nullptr) {
        rep->reason[0] = '\0';
        return;
    }
    va_list args;
    va_start(args, fmt);
    std::vsnprintf(rep->reason, GainTableLoadReport::kReasonCap, fmt, args);
    va_end(args);
}

void reset_artifact_evidence(GainTableLoadReport* rep) noexcept {
    if (rep == nullptr) return;
    rep->artifact_byte_length = 0u;
    std::memset(rep->artifact_sha256, 0, sizeof(rep->artifact_sha256));
}

void set_artifact_evidence(
    GainTableLoadReport* rep,
    const std::uint8_t* data,
    std::size_t length) noexcept {
    if (rep == nullptr || data == nullptr || length > 0xFFFFFFFFu) return;
    rep->artifact_byte_length = static_cast<std::uint32_t>(length);
    jihad::bootloader::sha256(data, length, rep->artifact_sha256);
}

// Per-status human-readable reason. Centralised so the on-board
// audit row + the operator-facing wizard surface always see the
// same text (Rule #36 output provenance + Rule #56 label semantic).
const char* default_reason_for(GainTableLoadStatus s) noexcept {
    switch (s) {
        case GainTableLoadStatus::Ok:
            return "ok";
        case GainTableLoadStatus::EmptyInput:
            return "FLASH partition empty / host fallback not populated";
        case GainTableLoadStatus::TooSmall:
            return "byte buffer < header + footer";
        case GainTableLoadStatus::BadMagic:
            // Phase 5 J-BPI.5.4 — the 3 sibling loaders each have a
            // dedicated magic, but the runtime-status taxonomy is
            // shared. The reason field below is the generic message
            // emitted when the caller used a generic parse_*; the
            // typed parser already validated the magic against its
            // own expected constant, so this string only surfaces
            // when the operator routed the wrong format into the
            // wrong loader.
            return "magic mismatch (expected JGTB / JTLS / JTLQ)";
        case GainTableLoadStatus::BadVersion:
            return "format version_major mismatch (JGTB requires v2)";
        case GainTableLoadStatus::BadDimensions:
            return "state_dim/input_dim mismatch (expected 6/3)";
        case GainTableLoadStatus::BadAnchorCount:
            return "anchor_count != mach_count * altitude_count";
        case GainTableLoadStatus::BadAnchorSize:
            return "anchor_size_bytes != sizeof(format anchor)";
        case GainTableLoadStatus::BadCrc:
            return "CRC32 mismatch (computed != stored)";
        case GainTableLoadStatus::LengthMismatch:
            return "buffer length != header + N*anchor + footer";
        case GainTableLoadStatus::IoError:
            return "file I/O failure";
        case GainTableLoadStatus::BadMetadata:
            return "JGTB dt/source/vehicle/unit/frame metadata invalid";
        case GainTableLoadStatus::BadAnchor:
            return "JGTB anchor has non-finite matrices or invalid moment limit";
    }
    return "unknown";
}

// ─────────────────────────────────────────────────────────────────────
// Host-side fallback buffer — populated by inject_*_for_tests below.
// ARM target uses the linker-defined symbol pair instead.
// ─────────────────────────────────────────────────────────────────────
#if !defined(__arm__) && !defined(__aarch64__)
constexpr std::size_t kHostFallbackCap = 65536;  // 64 KB — well above
                                                  // typical gain-table
                                                  // sizes (a 50-anchor
                                                  // JGTB v2 table is ~45 KB)
std::uint8_t g_host_fallback_buf[kHostFallbackCap] = {};
std::size_t  g_host_fallback_len = 0;
#endif

}  // anonymous namespace

#if !defined(__arm__) && !defined(__aarch64__)
// Test-only injection — host build only. The production ARM build
// does not link this function; the linker would otherwise complain
// about the host fallback buffer leaking into flash.
void inject_gain_table_flash_buffer_for_tests(const std::uint8_t* data,
                                                std::size_t          len) noexcept {
    if (len > kHostFallbackCap) len = kHostFallbackCap;
    if (data != nullptr && len > 0) std::memcpy(g_host_fallback_buf, data, len);
    g_host_fallback_len = (data != nullptr) ? len : 0;
}
#endif

// ─────────────────────────────────────────────────────────────────────
// parse_gain_table — wrap the core validator with a reason formatter.
// ─────────────────────────────────────────────────────────────────────
GainTableLoadStatus parse_gain_table(
    const std::uint8_t*            buffer,
    std::size_t                    length,
    jihad::control::GainTableView* out_view,
    GainTableLoadReport*           out_report) noexcept {
    reset_artifact_evidence(out_report);
    if (out_view == nullptr) {
        set_report(out_report, GainTableLoadStatus::EmptyInput,
                   "out_view is null");
        return GainTableLoadStatus::EmptyInput;
    }
    // Reset the view (fail-loud invariant: callers MUST inspect status
    // before reading view fields). Mirrors mission_loader semantics.
    *out_view = jihad::control::GainTableView{};
    if (out_report) {
        out_report->anchor_count   = 0;
        out_report->mach_count     = 0;
        out_report->altitude_count = 0;
    }

    if (buffer == nullptr || length == 0) {
        set_report(out_report, GainTableLoadStatus::EmptyInput,
                   "buffer is null or zero-length");
        return GainTableLoadStatus::EmptyInput;
    }

    const auto core_result =
        jihad::control::load_gain_table(buffer, length, out_view);
    const auto wrapped = from_core(core_result);

    if (wrapped != GainTableLoadStatus::Ok) {
        // Reset the view on failure (defence-in-depth — the core loader
        // already does this, but we re-zero here so this function is
        // self-contained).
        *out_view = jihad::control::GainTableView{};
        set_report(out_report, wrapped, "%s", default_reason_for(wrapped));
        return wrapped;
    }

    // Success — populate the diagnostic anchor counts on the report.
    if (out_report && out_view->header != nullptr) {
        out_report->anchor_count   = out_view->header->anchor_count;
        out_report->mach_count     = out_view->header->mach_count;
        out_report->altitude_count = out_view->header->altitude_count;
    }
    set_artifact_evidence(out_report, buffer, length);
    set_report(out_report, GainTableLoadStatus::Ok,
               "loaded %u anchors (%u Mach × %u alt)",
               static_cast<unsigned>(
                   out_view->header ? out_view->header->anchor_count : 0u),
               static_cast<unsigned>(
                   out_view->header ? out_view->header->mach_count : 0u),
               static_cast<unsigned>(
                   out_view->header ? out_view->header->altitude_count : 0u));
    return GainTableLoadStatus::Ok;
}

// ─────────────────────────────────────────────────────────────────────
// load_gain_table_from_flash — production / host-fallback path.
// ─────────────────────────────────────────────────────────────────────
GainTableLoadStatus load_gain_table_from_flash(
    jihad::control::GainTableView* out_view,
    GainTableLoadReport*           out_report) noexcept {
#if defined(__arm__) || defined(__aarch64__)
    const std::size_t section_len =
        reinterpret_cast<std::size_t>(_gain_table_section_size);
    return parse_gain_table(
        _gain_table_section_start, section_len, out_view, out_report);
#else
    if (g_host_fallback_len == 0) {
        set_report(out_report, GainTableLoadStatus::EmptyInput,
                   "host fallback buffer not populated — call "
                   "inject_gain_table_flash_buffer_for_tests() first");
        return GainTableLoadStatus::EmptyInput;
    }
    return parse_gain_table(
        g_host_fallback_buf, g_host_fallback_len, out_view, out_report);
#endif
}

GainTableLoadStatus load_gain_table_from_flash_exact(
    std::size_t                    artifact_length,
    jihad::control::GainTableView* out_view,
    GainTableLoadReport*           out_report) noexcept {
#if defined(__arm__) || defined(__aarch64__)
    const std::size_t section_len =
        reinterpret_cast<std::size_t>(_gain_table_section_size);
    if (artifact_length == 0u || artifact_length > section_len) {
        reset_artifact_evidence(out_report);
        set_report(out_report, GainTableLoadStatus::LengthMismatch,
                   "signed artifact length exceeds GAIN_TBL_SEC");
        if (out_view != nullptr) *out_view = {};
        return GainTableLoadStatus::LengthMismatch;
    }
    return parse_gain_table(
        _gain_table_section_start, artifact_length, out_view, out_report);
#else
    if (artifact_length == 0u || artifact_length != g_host_fallback_len) {
        reset_artifact_evidence(out_report);
        set_report(out_report, GainTableLoadStatus::LengthMismatch,
                   "signed artifact length does not match host buffer");
        if (out_view != nullptr) *out_view = {};
        return GainTableLoadStatus::LengthMismatch;
    }
    return parse_gain_table(
        g_host_fallback_buf, artifact_length, out_view, out_report);
#endif
}

// ─────────────────────────────────────────────────────────────────────
// load_gain_table_file — host-only file loader.
//
// Maintains an internal byte buffer so the caller's view stays valid
// for the lifetime of the cache. Subsequent calls REPLACE the cache
// — callers that need concurrent loads should manage their own
// buffer + use ``parse_gain_table`` directly.
// ─────────────────────────────────────────────────────────────────────
namespace {
#if !defined(__arm__) && !defined(__aarch64__)
std::vector<std::uint8_t> g_file_cache;
#endif
}  // anonymous namespace

GainTableLoadStatus load_gain_table_file(
    const char*                    path,
    jihad::control::GainTableView* out_view,
    GainTableLoadReport*           out_report) {
    if (path == nullptr || path[0] == '\0') {
        set_report(out_report, GainTableLoadStatus::IoError,
                   "path is null or empty");
        return GainTableLoadStatus::IoError;
    }
    std::ifstream f(path, std::ios::binary | std::ios::ate);
    if (!f.is_open()) {
        set_report(out_report, GainTableLoadStatus::IoError,
                   "cannot open '%s'", path);
        return GainTableLoadStatus::IoError;
    }
    const std::streamsize sz = f.tellg();
    if (sz < 0) {
        set_report(out_report, GainTableLoadStatus::IoError,
                   "tellg failed on '%s'", path);
        return GainTableLoadStatus::IoError;
    }
    f.seekg(0, std::ios::beg);

#if !defined(__arm__) && !defined(__aarch64__)
    g_file_cache.assign(static_cast<std::size_t>(sz), 0);
    if (!f.read(reinterpret_cast<char*>(g_file_cache.data()), sz)) {
        set_report(out_report, GainTableLoadStatus::IoError,
                   "read failure on '%s'", path);
        return GainTableLoadStatus::IoError;
    }
    return parse_gain_table(g_file_cache.data(), g_file_cache.size(),
                             out_view, out_report);
#else
    // ARM build never calls this; the function exists for API symmetry
    // but the caller must use ``load_gain_table_from_flash`` instead.
    set_report(out_report, GainTableLoadStatus::IoError,
               "load_gain_table_file is host-only");
    return GainTableLoadStatus::IoError;
#endif
}

// ─────────────────────────────────────────────────────────────────────
// Phase 5 J-BPI.5.4 (F105 closure) — multi-magic dispatch impl.
//
// The 3 typed loaders (JGTB + JTLS + JTLQ) share:
//   * The same set_report() formatter (Rule #23 — single source).
//   * The same default_reason_for() text for the 9 shared statuses.
//   * The same on-flash _gain_table_section_start/_size symbols on
//     ARM (the partition is format-agnostic; the magic disambiguates).
//
// They differ in:
//   * The core loader called (`load_gain_table` / `load_three_loop_gain_table` /
//     `load_q_normalised_three_loop_gain_table`).
//   * The view type populated.
//   * The result-enum → runtime-enum mapping (each format's core enum
//     has its own from_core_*() promotion below).
// ─────────────────────────────────────────────────────────────────────

namespace {

// JTLS core-enum → runtime-status promotion. Mirrors from_core() above
// but consumes ThreeLoopGainTableLoadResult. JTLS lacks BadDimensions
// (three-loop has no matrix dims) — that core slot doesn't exist, so
// no mapping needed.
constexpr GainTableLoadStatus from_core_three_loop(
    jihad::control::ThreeLoopGainTableLoadResult r) noexcept {
    using R = jihad::control::ThreeLoopGainTableLoadResult;
    using S = GainTableLoadStatus;
    switch (r) {
        case R::Ok:             return S::Ok;
        case R::TooSmall:       return S::TooSmall;
        case R::BadMagic:       return S::BadMagic;
        case R::BadVersion:     return S::BadVersion;
        case R::BadAnchorCount: return S::BadAnchorCount;
        case R::BadAnchorSize:  return S::BadAnchorSize;
        case R::BadCrc:         return S::BadCrc;
        case R::LengthMismatch: return S::LengthMismatch;
    }
    return S::EmptyInput;
}

// JTLQ core-enum → runtime-status promotion. Same taxonomy as JTLS
// (q-normalised mirrors the classical format byte-for-byte except for
// the magic + per-anchor field semantics).
constexpr GainTableLoadStatus from_core_q_normalised(
    jihad::control::QNormalisedThreeLoopLoadResult r) noexcept {
    using R = jihad::control::QNormalisedThreeLoopLoadResult;
    using S = GainTableLoadStatus;
    switch (r) {
        case R::Ok:             return S::Ok;
        case R::TooSmall:       return S::TooSmall;
        case R::BadMagic:       return S::BadMagic;
        case R::BadVersion:     return S::BadVersion;
        case R::BadAnchorCount: return S::BadAnchorCount;
        case R::BadAnchorSize:  return S::BadAnchorSize;
        case R::BadCrc:         return S::BadCrc;
        case R::LengthMismatch: return S::LengthMismatch;
    }
    return S::EmptyInput;
}

}  // anonymous namespace

// ─────────────────────────────────────────────────────────────────────
// peek_gain_table_format — magic discriminator.
//
// Probes the first 4 bytes of the buffer; returns the format the
// matching core loader expects. This is the dispatch hint that
// `flight_bindings` (Phase 5.3) uses to route into the correct
// `parse_*` sibling. Empty / too-small / unknown → Unknown (the
// caller treats this as «no schedule today» — equivalent to the
// burn-side returning b"").
// ─────────────────────────────────────────────────────────────────────
GainTableFormat peek_gain_table_format(
    const std::uint8_t* buffer,
    std::size_t         length) noexcept {
    if (buffer == nullptr || length < 4) {
        return GainTableFormat::Unknown;
    }
    // Read the magic as a 4-byte little-endian word so the comparison
    // matches the core headers' constants (e.g.
    // GAIN_TABLE_MAGIC = 0x4254474A reads 'JGTB' in a hex dump).
    const std::uint32_t magic =
        static_cast<std::uint32_t>(buffer[0])        |
        (static_cast<std::uint32_t>(buffer[1]) << 8) |
        (static_cast<std::uint32_t>(buffer[2]) << 16) |
        (static_cast<std::uint32_t>(buffer[3]) << 24);
    if (magic == jihad::control::GAIN_TABLE_MAGIC) {
        return GainTableFormat::Jgtb;
    }
    if (magic == jihad::control::THREE_LOOP_GAIN_TABLE_MAGIC) {
        return GainTableFormat::Jtls;
    }
    if (magic == jihad::control::Q_NORMALISED_THREE_LOOP_GAIN_TABLE_MAGIC) {
        return GainTableFormat::Jtlq;
    }
    return GainTableFormat::Unknown;
}

// ─────────────────────────────────────────────────────────────────────
// parse_three_loop_gain_table — JTLS sibling of parse_gain_table.
// ─────────────────────────────────────────────────────────────────────
GainTableLoadStatus parse_three_loop_gain_table(
    const std::uint8_t*                       buffer,
    std::size_t                               length,
    jihad::control::ThreeLoopGainTableView*   out_view,
    GainTableLoadReport*                      out_report) noexcept {
    reset_artifact_evidence(out_report);
    if (out_view == nullptr) {
        set_report(out_report, GainTableLoadStatus::EmptyInput,
                   "out_view is null");
        return GainTableLoadStatus::EmptyInput;
    }
    *out_view = jihad::control::ThreeLoopGainTableView{};
    if (out_report) {
        out_report->anchor_count   = 0;
        out_report->mach_count     = 0;
        out_report->altitude_count = 0;
    }
    if (buffer == nullptr || length == 0) {
        set_report(out_report, GainTableLoadStatus::EmptyInput,
                   "buffer is null or zero-length");
        return GainTableLoadStatus::EmptyInput;
    }
    const auto core_result =
        jihad::control::load_three_loop_gain_table(buffer, length, out_view);
    const auto wrapped = from_core_three_loop(core_result);
    if (wrapped != GainTableLoadStatus::Ok) {
        *out_view = jihad::control::ThreeLoopGainTableView{};
        set_report(out_report, wrapped, "%s", default_reason_for(wrapped));
        return wrapped;
    }
    if (out_report && out_view->header != nullptr) {
        out_report->anchor_count   = out_view->header->anchor_count;
        out_report->mach_count     = out_view->header->mach_count;
        out_report->altitude_count = out_view->header->altitude_count;
    }
    set_artifact_evidence(out_report, buffer, length);
    set_report(out_report, GainTableLoadStatus::Ok,
               "loaded %u JTLS anchors (%u Mach × %u alt)",
               static_cast<unsigned>(
                   out_view->header ? out_view->header->anchor_count : 0u),
               static_cast<unsigned>(
                   out_view->header ? out_view->header->mach_count : 0u),
               static_cast<unsigned>(
                   out_view->header ? out_view->header->altitude_count : 0u));
    return GainTableLoadStatus::Ok;
}

// ─────────────────────────────────────────────────────────────────────
// parse_q_normalised_three_loop_gain_table — JTLQ sibling.
// ─────────────────────────────────────────────────────────────────────
GainTableLoadStatus parse_q_normalised_three_loop_gain_table(
    const std::uint8_t*                                  buffer,
    std::size_t                                          length,
    jihad::control::QNormalisedThreeLoopGainTableView*   out_view,
    GainTableLoadReport*                                 out_report) noexcept {
    reset_artifact_evidence(out_report);
    if (out_view == nullptr) {
        set_report(out_report, GainTableLoadStatus::EmptyInput,
                   "out_view is null");
        return GainTableLoadStatus::EmptyInput;
    }
    *out_view = jihad::control::QNormalisedThreeLoopGainTableView{};
    if (out_report) {
        out_report->anchor_count   = 0;
        out_report->mach_count     = 0;
        out_report->altitude_count = 0;
    }
    if (buffer == nullptr || length == 0) {
        set_report(out_report, GainTableLoadStatus::EmptyInput,
                   "buffer is null or zero-length");
        return GainTableLoadStatus::EmptyInput;
    }
    const auto core_result =
        jihad::control::load_q_normalised_three_loop_gain_table(
            buffer, length, out_view);
    const auto wrapped = from_core_q_normalised(core_result);
    if (wrapped != GainTableLoadStatus::Ok) {
        *out_view = jihad::control::QNormalisedThreeLoopGainTableView{};
        set_report(out_report, wrapped, "%s", default_reason_for(wrapped));
        return wrapped;
    }
    if (out_report && out_view->header != nullptr) {
        out_report->anchor_count   = out_view->header->anchor_count;
        out_report->mach_count     = out_view->header->mach_count;
        out_report->altitude_count = out_view->header->altitude_count;
    }
    set_artifact_evidence(out_report, buffer, length);
    set_report(out_report, GainTableLoadStatus::Ok,
               "loaded %u JTLQ anchors (%u Mach × %u alt) — "
               "q-normalised (k_*_star factors)",
               static_cast<unsigned>(
                   out_view->header ? out_view->header->anchor_count : 0u),
               static_cast<unsigned>(
                   out_view->header ? out_view->header->mach_count : 0u),
               static_cast<unsigned>(
                   out_view->header ? out_view->header->altitude_count : 0u));
    return GainTableLoadStatus::Ok;
}

// ─────────────────────────────────────────────────────────────────────
// load_three_loop_gain_table_from_flash + JTLQ sibling.
//
// Read from the same _gain_table_section_* symbols as the JGTB loader.
// The on-flash partition is format-agnostic; the magic check at the
// boundary of parse_* disambiguates. On host the same fallback buffer
// (g_host_fallback_buf) feeds all 3 parsers — the test injects the
// bytes of the format it wants to validate.
// ─────────────────────────────────────────────────────────────────────
GainTableLoadStatus load_three_loop_gain_table_from_flash(
    jihad::control::ThreeLoopGainTableView* out_view,
    GainTableLoadReport*                    out_report) noexcept {
#if defined(__arm__) || defined(__aarch64__)
    const std::size_t section_len =
        reinterpret_cast<std::size_t>(_gain_table_section_size);
    return parse_three_loop_gain_table(
        _gain_table_section_start, section_len, out_view, out_report);
#else
    if (g_host_fallback_len == 0) {
        set_report(out_report, GainTableLoadStatus::EmptyInput,
                   "host fallback buffer not populated — call "
                   "inject_gain_table_flash_buffer_for_tests() first");
        return GainTableLoadStatus::EmptyInput;
    }
    return parse_three_loop_gain_table(
        g_host_fallback_buf, g_host_fallback_len, out_view, out_report);
#endif
}

GainTableLoadStatus load_q_normalised_three_loop_gain_table_from_flash(
    jihad::control::QNormalisedThreeLoopGainTableView* out_view,
    GainTableLoadReport*                               out_report) noexcept {
#if defined(__arm__) || defined(__aarch64__)
    const std::size_t section_len =
        reinterpret_cast<std::size_t>(_gain_table_section_size);
    return parse_q_normalised_three_loop_gain_table(
        _gain_table_section_start, section_len, out_view, out_report);
#else
    if (g_host_fallback_len == 0) {
        set_report(out_report, GainTableLoadStatus::EmptyInput,
                   "host fallback buffer not populated — call "
                   "inject_gain_table_flash_buffer_for_tests() first");
        return GainTableLoadStatus::EmptyInput;
    }
    return parse_q_normalised_three_loop_gain_table(
        g_host_fallback_buf, g_host_fallback_len, out_view, out_report);
#endif
}

GainTableLoadStatus load_three_loop_gain_table_from_flash_exact(
    std::size_t                              artifact_length,
    jihad::control::ThreeLoopGainTableView* out_view,
    GainTableLoadReport*                    out_report) noexcept {
#if defined(__arm__) || defined(__aarch64__)
    const std::size_t section_len =
        reinterpret_cast<std::size_t>(_gain_table_section_size);
    if (artifact_length == 0u || artifact_length > section_len) {
        reset_artifact_evidence(out_report);
        set_report(out_report, GainTableLoadStatus::LengthMismatch,
                   "signed artifact length exceeds GAIN_TBL_SEC");
        if (out_view != nullptr) *out_view = {};
        return GainTableLoadStatus::LengthMismatch;
    }
    return parse_three_loop_gain_table(
        _gain_table_section_start, artifact_length, out_view, out_report);
#else
    if (artifact_length == 0u || artifact_length != g_host_fallback_len) {
        reset_artifact_evidence(out_report);
        set_report(out_report, GainTableLoadStatus::LengthMismatch,
                   "signed artifact length does not match host buffer");
        if (out_view != nullptr) *out_view = {};
        return GainTableLoadStatus::LengthMismatch;
    }
    return parse_three_loop_gain_table(
        g_host_fallback_buf, artifact_length, out_view, out_report);
#endif
}

GainTableLoadStatus
load_q_normalised_three_loop_gain_table_from_flash_exact(
    std::size_t                                         artifact_length,
    jihad::control::QNormalisedThreeLoopGainTableView* out_view,
    GainTableLoadReport*                               out_report) noexcept {
#if defined(__arm__) || defined(__aarch64__)
    const std::size_t section_len =
        reinterpret_cast<std::size_t>(_gain_table_section_size);
    if (artifact_length == 0u || artifact_length > section_len) {
        reset_artifact_evidence(out_report);
        set_report(out_report, GainTableLoadStatus::LengthMismatch,
                   "signed artifact length exceeds GAIN_TBL_SEC");
        if (out_view != nullptr) *out_view = {};
        return GainTableLoadStatus::LengthMismatch;
    }
    return parse_q_normalised_three_loop_gain_table(
        _gain_table_section_start, artifact_length, out_view, out_report);
#else
    if (artifact_length == 0u || artifact_length != g_host_fallback_len) {
        reset_artifact_evidence(out_report);
        set_report(out_report, GainTableLoadStatus::LengthMismatch,
                   "signed artifact length does not match host buffer");
        if (out_view != nullptr) *out_view = {};
        return GainTableLoadStatus::LengthMismatch;
    }
    return parse_q_normalised_three_loop_gain_table(
        g_host_fallback_buf, artifact_length, out_view, out_report);
#endif
}

}  // namespace jihad::runtime
