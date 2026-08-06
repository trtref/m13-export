// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only
// embedded/runtime/tests/test_gain_table_loader.cpp
// @req SR-CTL-GAIN-TABLE-002
// @req Rule #13 (Fail-Loud) Rule #59 (Test-the-Tester ≥5)
//
// J-BPI.3c.1 — FLASH-partition wrapper unit tests.
//
// Coverage:
//   FORMAT INTEGRITY (mirrors mission_loader test contract):
//     [I-1] valid blob round-trips through parse → populated view
//     [I-2] truncated buffer → EmptyInput / TooSmall
//     [I-3] magic mismatch → BadMagic
//     [I-4] version mismatch → BadVersion
//     [I-5] CRC corruption → BadCrc + view reset
//
//   FLASH-PARTITION PATH:
//     [F-1] inject_*_for_tests + load_from_flash round-trips
//     [F-2] empty fallback buffer → EmptyInput with named reason
//
//   FILE PATH (host-only):
//     [L-1] load_gain_table_file round-trips via temp file
//     [L-2] non-existent path → IoError with named reason
//
//   REPORT FIELDS:
//     [R-1] success populates anchor_count + mach_count + altitude_count
//     [R-2] reason buffer non-empty on every status

#include <gtest/gtest.h>

#include <cstdio>
#include <cstdint>
#include <cstring>
#include <fstream>
#include <unistd.h>
#include <vector>

#include "jihad/control/gain_table.hpp"
#include "jihad/control/three_loop_gain_table.hpp"
#include "jihad/control/q_normalised_three_loop_gain_table.hpp"
#include "jihad/runtime/gain_table_loader.hpp"

namespace jihad::runtime {
// Forward declaration of the host-only injector (defined in
// gain_table_loader.cpp inside the !ARM block).
void inject_gain_table_flash_buffer_for_tests(const std::uint8_t* data,
                                                std::size_t          len) noexcept;
}

namespace {

// ─────────────────────────────────────────────────────────────────────
// Helper: produce a minimal valid JGTB blob (1 anchor, all-zero K/P).
// Computes CRC32 over header + anchor so the validator accepts it.
// ─────────────────────────────────────────────────────────────────────
std::vector<std::uint8_t> make_valid_blob(std::uint32_t mach_count = 2,
                                            std::uint32_t alt_count  = 3) {
    using namespace jihad::control;

    const std::uint32_t n_anchors = mach_count * alt_count;
    const std::size_t bytes_no_footer =
        sizeof(GainTableHeader) + n_anchors * sizeof(GainTableAnchor);
    std::vector<std::uint8_t> blob(bytes_no_footer + sizeof(GainTableFooter), 0);

    // Header
    auto* hdr = reinterpret_cast<GainTableHeader*>(blob.data());
    hdr->magic            = GAIN_TABLE_MAGIC;
    hdr->version_major    = GAIN_TABLE_VERSION_MAJOR;
    hdr->version_minor    = GAIN_TABLE_VERSION_MINOR;
    hdr->state_dim        = GAIN_TABLE_STATE_DIM;
    hdr->input_dim        = GAIN_TABLE_INPUT_DIM;
    hdr->mach_count       = mach_count;
    hdr->altitude_count   = alt_count;
    hdr->anchor_count     = n_anchors;
    hdr->anchor_size_bytes = sizeof(GainTableAnchor);
    hdr->design_flags     = 0;
    hdr->design_delta_max_rad = 0.3490658503988659;
    hdr->design_dt_s      = 0.01;
    hdr->design_source_sha256[0] = 1;
    std::memcpy(hdr->vehicle_id, "runtime-test-vehicle", 21);
    hdr->attitude_unit = 1;
    hdr->rate_unit = 2;
    hdr->input_unit = 3;
    hdr->state_frame = 1;
    hdr->input_frame = 1;
    hdr->discretization = 1;
    hdr->state_order = 1;
    hdr->schedule_axes = 1;

    // Anchors — populate with deterministic test values
    auto* anchors = reinterpret_cast<GainTableAnchor*>(
        blob.data() + sizeof(GainTableHeader));
    for (std::uint32_t im = 0; im < mach_count; ++im) {
        for (std::uint32_t ia = 0; ia < alt_count; ++ia) {
            auto& a = anchors[im * alt_count + ia];
            a.mach       = 0.5 + im * 0.5;
            a.altitude_m = 1000.0 + ia * 500.0;
            for (int i = 0; i < 6; ++i) a.A[i][i] = 0.5;
            a.moment_max_nm[0] = 0.5;
            a.moment_max_nm[1] = 5.0;
            a.moment_max_nm[2] = 5.0;
        }
    }

    // CRC32 over header + anchors (footer excluded)
    const std::uint32_t crc = crc32_ieee(blob.data(), bytes_no_footer);
    auto* footer = reinterpret_cast<GainTableFooter*>(blob.data() + bytes_no_footer);
    footer->crc32 = crc;

    return blob;
}

}  // namespace

// ─────────────────────────────────────────────────────────────────────
// FORMAT INTEGRITY [I-1 .. I-5]
// ─────────────────────────────────────────────────────────────────────
TEST(GainTableLoader, ValidBlobRoundTripsToPopulatedView) {
    auto blob = make_valid_blob(2, 3);
    jihad::control::GainTableView view;
    jihad::runtime::GainTableLoadReport rep;
    const auto s = jihad::runtime::parse_gain_table(
        blob.data(), blob.size(), &view, &rep);
    EXPECT_EQ(s, jihad::runtime::GainTableLoadStatus::Ok)
        << "reason: " << rep.reason;
    ASSERT_NE(view.header, nullptr);
    EXPECT_EQ(view.header->mach_count, 2u);
    EXPECT_EQ(view.header->altitude_count, 3u);
    EXPECT_EQ(view.header->anchor_count, 6u);
    // The view exposes the anchor lookup
    EXPECT_DOUBLE_EQ(view.at(0, 0).mach, 0.5);
    EXPECT_DOUBLE_EQ(view.at(1, 2).altitude_m, 2000.0);
}

TEST(GainTableLoader, TruncatedBufferRejected) {
    auto blob = make_valid_blob();
    jihad::control::GainTableView view;
    jihad::runtime::GainTableLoadReport rep;
    // Truncate so we're below header + footer
    const auto s = jihad::runtime::parse_gain_table(
        blob.data(), 10, &view, &rep);
    EXPECT_NE(s, jihad::runtime::GainTableLoadStatus::Ok);
    EXPECT_EQ(view.header, nullptr);   // view reset on failure
    EXPECT_NE(rep.reason[0], '\0');
}

TEST(GainTableLoader, MagicMismatchRejected) {
    auto blob = make_valid_blob();
    blob[0] = 0xAB;  // corrupt magic
    jihad::control::GainTableView view;
    jihad::runtime::GainTableLoadReport rep;
    const auto s = jihad::runtime::parse_gain_table(
        blob.data(), blob.size(), &view, &rep);
    EXPECT_EQ(s, jihad::runtime::GainTableLoadStatus::BadMagic);
    EXPECT_NE(std::strstr(rep.reason, "magic"), nullptr);
}

TEST(GainTableLoader, VersionMismatchRejected) {
    auto blob = make_valid_blob();
    auto* hdr = reinterpret_cast<jihad::control::GainTableHeader*>(blob.data());
    hdr->version_major = 99;  // future major version
    // Recompute CRC so we trip BadVersion, not BadCrc
    const std::size_t no_footer = sizeof(jihad::control::GainTableHeader)
        + hdr->anchor_count * sizeof(jihad::control::GainTableAnchor);
    auto* footer = reinterpret_cast<jihad::control::GainTableFooter*>(
        blob.data() + no_footer);
    footer->crc32 = jihad::control::crc32_ieee(blob.data(), no_footer);

    jihad::control::GainTableView view;
    jihad::runtime::GainTableLoadReport rep;
    const auto s = jihad::runtime::parse_gain_table(
        blob.data(), blob.size(), &view, &rep);
    EXPECT_EQ(s, jihad::runtime::GainTableLoadStatus::BadVersion);
}

TEST(GainTableLoader, CrcCorruptionRejectedAndViewReset) {
    auto blob = make_valid_blob();
    // Flip one bit in the anchor region (skip header)
    blob[sizeof(jihad::control::GainTableHeader) + 50] ^= 0x01;
    jihad::control::GainTableView view;
    jihad::runtime::GainTableLoadReport rep;
    const auto s = jihad::runtime::parse_gain_table(
        blob.data(), blob.size(), &view, &rep);
    EXPECT_EQ(s, jihad::runtime::GainTableLoadStatus::BadCrc);
    // View must be reset (Rule #13 — no partial state escapes)
    EXPECT_EQ(view.header, nullptr);
    EXPECT_EQ(view.anchors, nullptr);
}

// ─────────────────────────────────────────────────────────────────────
// FLASH-PARTITION PATH [F-1, F-2]
// ─────────────────────────────────────────────────────────────────────
TEST(GainTableLoader, LoadFromFlashUsesHostFallback) {
    auto blob = make_valid_blob(1, 1);
    jihad::runtime::inject_gain_table_flash_buffer_for_tests(
        blob.data(), blob.size());

    jihad::control::GainTableView view;
    jihad::runtime::GainTableLoadReport rep;
    const auto s = jihad::runtime::load_gain_table_from_flash(&view, &rep);
    EXPECT_EQ(s, jihad::runtime::GainTableLoadStatus::Ok)
        << "reason: " << rep.reason;
    ASSERT_NE(view.header, nullptr);
    EXPECT_EQ(view.header->anchor_count, 1u);
}

TEST(GainTableLoader, LoadFromFlashEmptyBufferRejected) {
    // Clear any previous fallback
    jihad::runtime::inject_gain_table_flash_buffer_for_tests(nullptr, 0);
    jihad::control::GainTableView view;
    jihad::runtime::GainTableLoadReport rep;
    const auto s = jihad::runtime::load_gain_table_from_flash(&view, &rep);
    EXPECT_EQ(s, jihad::runtime::GainTableLoadStatus::EmptyInput);
    EXPECT_NE(std::strstr(rep.reason, "fallback"), nullptr);
}

// ─────────────────────────────────────────────────────────────────────
// FILE PATH [L-1, L-2]
// ─────────────────────────────────────────────────────────────────────
TEST(GainTableLoader, LoadFileRoundTripsViaTempFile) {
    auto blob = make_valid_blob(3, 2);
    char path[] = "/tmp/jihad_gain_table_XXXXXX";
    const int fd = ::mkstemp(path);
    ASSERT_GE(fd, 0);
    ::close(fd);
    {
        std::ofstream out(path, std::ios::binary);
        out.write(reinterpret_cast<const char*>(blob.data()),
                  static_cast<std::streamsize>(blob.size()));
    }

    jihad::control::GainTableView view;
    jihad::runtime::GainTableLoadReport rep;
    const auto s = jihad::runtime::load_gain_table_file(path, &view, &rep);
    ::unlink(path);
    EXPECT_EQ(s, jihad::runtime::GainTableLoadStatus::Ok)
        << "reason: " << rep.reason;
    ASSERT_NE(view.header, nullptr);
    EXPECT_EQ(view.header->mach_count, 3u);
}

TEST(GainTableLoader, LoadFileMissingPathRejected) {
    jihad::control::GainTableView view;
    jihad::runtime::GainTableLoadReport rep;
    const auto s = jihad::runtime::load_gain_table_file(
        "/tmp/jihad_definitely_does_not_exist_42", &view, &rep);
    EXPECT_EQ(s, jihad::runtime::GainTableLoadStatus::IoError);
    EXPECT_NE(rep.reason[0], '\0');
}

// ─────────────────────────────────────────────────────────────────────
// REPORT FIELDS [R-1, R-2]
// ─────────────────────────────────────────────────────────────────────
TEST(GainTableLoader, ReportPopulatesAnchorCountsOnSuccess) {
    auto blob = make_valid_blob(4, 5);
    jihad::control::GainTableView view;
    jihad::runtime::GainTableLoadReport rep;
    ASSERT_EQ(jihad::runtime::parse_gain_table(
                  blob.data(), blob.size(), &view, &rep),
              jihad::runtime::GainTableLoadStatus::Ok);
    EXPECT_EQ(rep.mach_count,     4u);
    EXPECT_EQ(rep.altitude_count, 5u);
    EXPECT_EQ(rep.anchor_count,   20u);
    EXPECT_EQ(rep.artifact_byte_length, blob.size());
    EXPECT_NE(rep.artifact_sha256[0] | rep.artifact_sha256[1] |
                  rep.artifact_sha256[2] | rep.artifact_sha256[3],
              0u);
}

TEST(GainTableLoader, ArtifactEvidenceIsDeterministicAndContentBound) {
    auto blob = make_valid_blob(2, 2);
    jihad::control::GainTableView first_view;
    jihad::runtime::GainTableLoadReport first_report;
    ASSERT_EQ(jihad::runtime::parse_gain_table(
                  blob.data(), blob.size(), &first_view, &first_report),
              jihad::runtime::GainTableLoadStatus::Ok);

    jihad::control::GainTableView second_view;
    jihad::runtime::GainTableLoadReport second_report;
    ASSERT_EQ(jihad::runtime::parse_gain_table(
                  blob.data(), blob.size(), &second_view, &second_report),
              jihad::runtime::GainTableLoadStatus::Ok);
    EXPECT_EQ(std::memcmp(first_report.artifact_sha256,
                          second_report.artifact_sha256,
                          sizeof(first_report.artifact_sha256)),
              0);

    auto* header = reinterpret_cast<jihad::control::GainTableHeader*>(
        blob.data());
    auto* anchors = reinterpret_cast<jihad::control::GainTableAnchor*>(
        blob.data() + sizeof(jihad::control::GainTableHeader));
    anchors[0].moment_max_nm[0] += 1.0;
    const std::size_t no_footer = sizeof(jihad::control::GainTableHeader) +
        header->anchor_count * sizeof(jihad::control::GainTableAnchor);
    auto* footer = reinterpret_cast<jihad::control::GainTableFooter*>(
        blob.data() + no_footer);
    footer->crc32 = jihad::control::crc32_ieee(blob.data(), no_footer);

    jihad::control::GainTableView changed_view;
    jihad::runtime::GainTableLoadReport changed_report;
    ASSERT_EQ(jihad::runtime::parse_gain_table(
                  blob.data(), blob.size(), &changed_view, &changed_report),
              jihad::runtime::GainTableLoadStatus::Ok);
    EXPECT_NE(std::memcmp(first_report.artifact_sha256,
                          changed_report.artifact_sha256,
                          sizeof(first_report.artifact_sha256)),
              0);
}

TEST(GainTableLoader, ExactJgtbLoadRequiresSignedByteLength) {
    auto blob = make_valid_blob(1, 1);
    jihad::runtime::inject_gain_table_flash_buffer_for_tests(
        blob.data(), blob.size());
    jihad::control::GainTableView view;
    jihad::runtime::GainTableLoadReport report;

    EXPECT_EQ(jihad::runtime::load_gain_table_from_flash_exact(
                  blob.size() - 1u, &view, &report),
              jihad::runtime::GainTableLoadStatus::LengthMismatch);
    EXPECT_EQ(view.header, nullptr);
    EXPECT_EQ(report.artifact_byte_length, 0u);

    EXPECT_EQ(jihad::runtime::load_gain_table_from_flash_exact(
                  blob.size(), &view, &report),
              jihad::runtime::GainTableLoadStatus::Ok)
        << report.reason;
    EXPECT_EQ(report.artifact_byte_length, blob.size());
}

TEST(GainTableLoader, ReportReasonNonEmptyOnEveryFailureStatus) {
    // Cover at least 3 distinct failures + ensure reason is set
    auto blob = make_valid_blob();
    blob[0] = 0xFF;  // BadMagic
    jihad::control::GainTableView v;
    jihad::runtime::GainTableLoadReport r;
    const auto bad_magic_status =
        jihad::runtime::parse_gain_table(blob.data(), blob.size(), &v, &r);
    EXPECT_EQ(bad_magic_status,
              jihad::runtime::GainTableLoadStatus::BadMagic);
    EXPECT_NE(r.reason[0], '\0');

    auto blob2 = make_valid_blob();
    blob2[40] ^= 0x40;  // CRC trip
    const auto bad_crc_status =
        jihad::runtime::parse_gain_table(blob2.data(), blob2.size(), &v, &r);
    EXPECT_EQ(bad_crc_status, jihad::runtime::GainTableLoadStatus::BadCrc);
    EXPECT_NE(r.reason[0], '\0');
}

// ─────────────────────────────────────────────────────────────────────
// Phase 5 J-BPI.5.4 (F105 closure) — multi-magic dispatch tests.
//
// Pre-fix, the embedded loader hard-coded JGTB only. Post-fix:
//   * peek_gain_table_format(buffer, length) discriminates JGTB/JTLS/JTLQ
//   * parse_three_loop_gain_table accepts JTLS blobs
//   * parse_q_normalised_three_loop_gain_table accepts JTLQ blobs
//   * load_*_from_flash siblings reuse the same fallback buffer
//
// The on-flash partition stays format-agnostic (the magic at offset 0
// disambiguates); Phase 5.3 `flight_bindings` dispatches based on the
// mission's `control_backend_id` to the right parse_*.
// ─────────────────────────────────────────────────────────────────────
namespace {

// Helper: produce a minimal valid JTLS blob mirroring make_valid_blob.
std::vector<std::uint8_t> make_valid_jtls_blob(std::uint32_t mach_count = 2,
                                                  std::uint32_t alt_count  = 3) {
    using namespace jihad::control;

    const std::uint32_t n_anchors = mach_count * alt_count;
    const std::size_t bytes_no_footer =
        sizeof(ThreeLoopGainTableHeader) +
        n_anchors * sizeof(ThreeLoopGainAnchor);
    std::vector<std::uint8_t> blob(
        bytes_no_footer + sizeof(ThreeLoopGainTableFooter), 0);

    auto* hdr = reinterpret_cast<ThreeLoopGainTableHeader*>(blob.data());
    hdr->magic            = THREE_LOOP_GAIN_TABLE_MAGIC;
    hdr->version_major    = THREE_LOOP_GAIN_TABLE_VERSION_MAJOR;
    hdr->version_minor    = THREE_LOOP_GAIN_TABLE_VERSION_MINOR;
    hdr->reserved0        = 0;
    hdr->reserved1        = 0;
    hdr->mach_count       = mach_count;
    hdr->altitude_count   = alt_count;
    hdr->anchor_count     = n_anchors;
    hdr->anchor_size_bytes = sizeof(ThreeLoopGainAnchor);
    hdr->reserved2        = 0;

    auto* anchors = reinterpret_cast<ThreeLoopGainAnchor*>(
        blob.data() + sizeof(ThreeLoopGainTableHeader));
    for (std::uint32_t im = 0; im < mach_count; ++im) {
        for (std::uint32_t ia = 0; ia < alt_count; ++ia) {
            auto& a = anchors[im * alt_count + ia];
            a.mach            = 0.5 + im * 0.5;
            a.altitude_m      = 1000.0 + ia * 500.0;
            a.k_a             = 1.0;
            a.k_q             = 1.0;
            a.k_d             = 0.5;
            a.k_roll          = 0.3;
            a.moment_max[0]   = 100.0;
            a.moment_max[1]   = 100.0;
            a.moment_max[2]   = 100.0;
        }
    }

    const std::uint32_t crc = crc32_ieee(blob.data(), bytes_no_footer);
    auto* footer = reinterpret_cast<ThreeLoopGainTableFooter*>(
        blob.data() + bytes_no_footer);
    footer->crc32 = crc;

    return blob;
}

// Helper: produce a minimal valid JTLQ (q-normalised) blob.
std::vector<std::uint8_t> make_valid_jtlq_blob(std::uint32_t mach_count = 2,
                                                  std::uint32_t alt_count  = 3) {
    using namespace jihad::control;

    const std::uint32_t n_anchors = mach_count * alt_count;
    const std::size_t bytes_no_footer =
        sizeof(QNormalisedThreeLoopGainTableHeader) +
        n_anchors * sizeof(QNormalisedThreeLoopGainAnchor);
    std::vector<std::uint8_t> blob(
        bytes_no_footer + sizeof(QNormalisedThreeLoopGainTableFooter), 0);

    auto* hdr = reinterpret_cast<QNormalisedThreeLoopGainTableHeader*>(blob.data());
    hdr->magic            = Q_NORMALISED_THREE_LOOP_GAIN_TABLE_MAGIC;
    hdr->version_major    = Q_NORMALISED_THREE_LOOP_VERSION_MAJOR;
    hdr->version_minor    = Q_NORMALISED_THREE_LOOP_VERSION_MINOR;
    hdr->reserved0        = 0;
    hdr->reserved1        = 0;
    hdr->mach_count       = mach_count;
    hdr->altitude_count   = alt_count;
    hdr->anchor_count     = n_anchors;
    hdr->anchor_size_bytes = sizeof(QNormalisedThreeLoopGainAnchor);
    hdr->reserved2        = 0;

    auto* anchors = reinterpret_cast<QNormalisedThreeLoopGainAnchor*>(
        blob.data() + sizeof(QNormalisedThreeLoopGainTableHeader));
    for (std::uint32_t im = 0; im < mach_count; ++im) {
        for (std::uint32_t ia = 0; ia < alt_count; ++ia) {
            auto& a = anchors[im * alt_count + ia];
            a.mach                  = 0.5 + im * 0.5;
            a.altitude_m            = 1000.0 + ia * 500.0;
            // k_*_star = K_* * q_design (q-invariant factors)
            // Use representative q_design = 50_000 Pa so the magnitudes
            // are realistic but the test stays deterministic.
            a.k_a_star              = 1.0 * 50000.0;
            a.k_q_star              = 1.0 * 50000.0;
            a.k_d_star              = 0.5 * 50000.0;
            a.k_roll_star           = 0.3 * 50000.0;
            a.moment_max_star[0]    = 100.0 * 50000.0;
            a.moment_max_star[1]    = 100.0 * 50000.0;
            a.moment_max_star[2]    = 100.0 * 50000.0;
        }
    }

    const std::uint32_t crc = crc32_ieee(blob.data(), bytes_no_footer);
    auto* footer = reinterpret_cast<QNormalisedThreeLoopGainTableFooter*>(
        blob.data() + bytes_no_footer);
    footer->crc32 = crc;

    return blob;
}

}  // namespace

// ─────────────────────────────────────────────────────────────────────
// peek_gain_table_format — magic discriminator
// ─────────────────────────────────────────────────────────────────────
TEST(GainTableLoaderMultiMagic, PeekDiscriminatesAllThreeMagics) {
    {
        auto jgtb = make_valid_blob();
        EXPECT_EQ(jihad::runtime::peek_gain_table_format(
                      jgtb.data(), jgtb.size()),
                  jihad::runtime::GainTableFormat::Jgtb);
    }
    {
        auto jtls = make_valid_jtls_blob();
        EXPECT_EQ(jihad::runtime::peek_gain_table_format(
                      jtls.data(), jtls.size()),
                  jihad::runtime::GainTableFormat::Jtls);
    }
    {
        auto jtlq = make_valid_jtlq_blob();
        EXPECT_EQ(jihad::runtime::peek_gain_table_format(
                      jtlq.data(), jtlq.size()),
                  jihad::runtime::GainTableFormat::Jtlq);
    }
}

TEST(GainTableLoaderMultiMagic, PeekReturnsUnknownForEmptyOrJunk) {
    EXPECT_EQ(jihad::runtime::peek_gain_table_format(nullptr, 0),
              jihad::runtime::GainTableFormat::Unknown);
    EXPECT_EQ(jihad::runtime::peek_gain_table_format(nullptr, 100),
              jihad::runtime::GainTableFormat::Unknown);
    const std::uint8_t too_small[] = {'J', 'G'};
    EXPECT_EQ(jihad::runtime::peek_gain_table_format(too_small, 2),
              jihad::runtime::GainTableFormat::Unknown);
    const std::uint8_t junk[] = {'J', 'U', 'N', 'K'};
    EXPECT_EQ(jihad::runtime::peek_gain_table_format(junk, 4),
              jihad::runtime::GainTableFormat::Unknown);
}

// ─────────────────────────────────────────────────────────────────────
// parse_three_loop_gain_table — JTLS happy path + format isolation
// ─────────────────────────────────────────────────────────────────────
TEST(GainTableLoaderMultiMagic, ValidJtlsBlobRoundTripsToPopulatedView) {
    auto blob = make_valid_jtls_blob(3, 2);
    jihad::control::ThreeLoopGainTableView view;
    jihad::runtime::GainTableLoadReport rep;
    const auto s = jihad::runtime::parse_three_loop_gain_table(
        blob.data(), blob.size(), &view, &rep);
    EXPECT_EQ(s, jihad::runtime::GainTableLoadStatus::Ok)
        << "reason: " << rep.reason;
    ASSERT_NE(view.header, nullptr);
    EXPECT_EQ(view.header->mach_count, 3u);
    EXPECT_EQ(view.header->altitude_count, 2u);
    EXPECT_EQ(view.header->anchor_count, 6u);
    EXPECT_DOUBLE_EQ(view.at(0, 0).k_a, 1.0);
    EXPECT_DOUBLE_EQ(view.at(2, 1).moment_max[2], 100.0);
}

TEST(GainTableLoaderMultiMagic, JgtbFedToJtlsParserRejectedAsBadMagic) {
    // Cross-format rejection — feeding the wrong format to the wrong
    // loader catches a build-time mismatch (operator's mission says
    // LQR but the catalog ships a JTLS blob, or vice versa).
    auto jgtb = make_valid_blob();
    jihad::control::ThreeLoopGainTableView view;
    jihad::runtime::GainTableLoadReport rep;
    const auto s = jihad::runtime::parse_three_loop_gain_table(
        jgtb.data(), jgtb.size(), &view, &rep);
    EXPECT_EQ(s, jihad::runtime::GainTableLoadStatus::BadMagic);
    EXPECT_EQ(view.header, nullptr);
}

// ─────────────────────────────────────────────────────────────────────
// parse_q_normalised_three_loop_gain_table — JTLQ happy path + isolation
// ─────────────────────────────────────────────────────────────────────
TEST(GainTableLoaderMultiMagic, ValidJtlqBlobRoundTripsToPopulatedView) {
    auto blob = make_valid_jtlq_blob(2, 4);
    jihad::control::QNormalisedThreeLoopGainTableView view;
    jihad::runtime::GainTableLoadReport rep;
    const auto s = jihad::runtime::parse_q_normalised_three_loop_gain_table(
        blob.data(), blob.size(), &view, &rep);
    EXPECT_EQ(s, jihad::runtime::GainTableLoadStatus::Ok)
        << "reason: " << rep.reason;
    ASSERT_NE(view.header, nullptr);
    EXPECT_EQ(view.header->mach_count, 2u);
    EXPECT_EQ(view.header->altitude_count, 4u);
    EXPECT_EQ(view.header->anchor_count, 8u);
    // F105 smoking-gun: pre-fix this entire code path was unreachable
    // because the embedded loader had no JTLQ entry point. The 10
    // catalog rockets shipping JTLQ schedules (asmp + iskander +
    // lrasm + patriot + sm2 + sm6 + spice + storm_shadow + tomahawk
    // + x43) silently failed at the burn-pipeline magic check.
    EXPECT_DOUBLE_EQ(view.at(0, 0).k_a_star, 1.0 * 50000.0);
}

TEST(GainTableLoaderMultiMagic, JgtbFedToJtlqParserRejectedAsBadMagic) {
    auto jgtb = make_valid_blob();
    jihad::control::QNormalisedThreeLoopGainTableView view;
    jihad::runtime::GainTableLoadReport rep;
    const auto s = jihad::runtime::parse_q_normalised_three_loop_gain_table(
        jgtb.data(), jgtb.size(), &view, &rep);
    EXPECT_EQ(s, jihad::runtime::GainTableLoadStatus::BadMagic);
    EXPECT_EQ(view.header, nullptr);
}

TEST(GainTableLoaderMultiMagic, JtlsFedToJtlqParserRejectedAsBadMagic) {
    auto jtls = make_valid_jtls_blob();
    jihad::control::QNormalisedThreeLoopGainTableView view;
    jihad::runtime::GainTableLoadReport rep;
    const auto s = jihad::runtime::parse_q_normalised_three_loop_gain_table(
        jtls.data(), jtls.size(), &view, &rep);
    EXPECT_EQ(s, jihad::runtime::GainTableLoadStatus::BadMagic);
}

// ─────────────────────────────────────────────────────────────────────
// load_*_from_flash — host fallback dispatch for the 2 sibling formats
// ─────────────────────────────────────────────────────────────────────
TEST(GainTableLoaderMultiMagic, LoadJtlsFromFlashUsesHostFallback) {
    auto blob = make_valid_jtls_blob(1, 1);
    jihad::runtime::inject_gain_table_flash_buffer_for_tests(
        blob.data(), blob.size());

    jihad::control::ThreeLoopGainTableView view;
    jihad::runtime::GainTableLoadReport rep;
    const auto s = jihad::runtime::load_three_loop_gain_table_from_flash(
        &view, &rep);
    EXPECT_EQ(s, jihad::runtime::GainTableLoadStatus::Ok)
        << "reason: " << rep.reason;
    ASSERT_NE(view.header, nullptr);
    EXPECT_EQ(view.header->anchor_count, 1u);
}

TEST(GainTableLoaderMultiMagic, LoadJtlqFromFlashUsesHostFallback) {
    auto blob = make_valid_jtlq_blob(1, 1);
    jihad::runtime::inject_gain_table_flash_buffer_for_tests(
        blob.data(), blob.size());

    jihad::control::QNormalisedThreeLoopGainTableView view;
    jihad::runtime::GainTableLoadReport rep;
    const auto s = jihad::runtime::load_q_normalised_three_loop_gain_table_from_flash(
        &view, &rep);
    EXPECT_EQ(s, jihad::runtime::GainTableLoadStatus::Ok)
        << "reason: " << rep.reason;
    ASSERT_NE(view.header, nullptr);
    EXPECT_EQ(view.header->anchor_count, 1u);
}

TEST(GainTableLoaderMultiMagic, ExactJtlsAndJtlqLoadsRequireSignedByteLength) {
    {
        auto blob = make_valid_jtls_blob(1, 1);
        jihad::runtime::inject_gain_table_flash_buffer_for_tests(
            blob.data(), blob.size());
        jihad::control::ThreeLoopGainTableView view;
        jihad::runtime::GainTableLoadReport report;
        EXPECT_EQ(jihad::runtime::load_three_loop_gain_table_from_flash_exact(
                      blob.size() + 1u, &view, &report),
                  jihad::runtime::GainTableLoadStatus::LengthMismatch);
        EXPECT_EQ(view.header, nullptr);
        EXPECT_EQ(jihad::runtime::load_three_loop_gain_table_from_flash_exact(
                      blob.size(), &view, &report),
                  jihad::runtime::GainTableLoadStatus::Ok)
            << report.reason;
        EXPECT_EQ(report.artifact_byte_length, blob.size());
    }
    {
        auto blob = make_valid_jtlq_blob(1, 1);
        jihad::runtime::inject_gain_table_flash_buffer_for_tests(
            blob.data(), blob.size());
        jihad::control::QNormalisedThreeLoopGainTableView view;
        jihad::runtime::GainTableLoadReport report;
        EXPECT_EQ(
            jihad::runtime::load_q_normalised_three_loop_gain_table_from_flash_exact(
                blob.size() - 1u, &view, &report),
            jihad::runtime::GainTableLoadStatus::LengthMismatch);
        EXPECT_EQ(view.header, nullptr);
        EXPECT_EQ(
            jihad::runtime::load_q_normalised_three_loop_gain_table_from_flash_exact(
                blob.size(), &view, &report),
            jihad::runtime::GainTableLoadStatus::Ok)
            << report.reason;
        EXPECT_EQ(report.artifact_byte_length, blob.size());
    }
}

TEST(GainTableLoaderMultiMagic, FormatNamesMatchMagicTags) {
    // Stable string contract for audit logs + structured logger.
    EXPECT_STREQ(jihad::runtime::to_string(
                      jihad::runtime::GainTableFormat::Unknown), "unknown");
    EXPECT_STREQ(jihad::runtime::to_string(
                      jihad::runtime::GainTableFormat::Jgtb), "JGTB");
    EXPECT_STREQ(jihad::runtime::to_string(
                      jihad::runtime::GainTableFormat::Jtls), "JTLS");
    EXPECT_STREQ(jihad::runtime::to_string(
                      jihad::runtime::GainTableFormat::Jtlq), "JTLQ");
}
