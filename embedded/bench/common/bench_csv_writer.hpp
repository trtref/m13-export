// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only
// embedded/bench/common/bench_csv_writer.hpp
//
// Deterministic CSV emitter for bench artifacts.
//
// Determinism contract (per PENDING_PLAN.md SR-BEN-002):
//   * Same set of (header, row) calls in the same order produces a
//     bit-identical file across host (Linux x86-64 / glibc) and target
//     (Cortex-M7 / newlib).
//   * Numeric formatting: %.<precision>g for doubles (default 17),
//     %lld for ints. No locale dependence (LC_ALL=C, hand-rolled).
//   * Line terminator: '\n' (LF), no CRLF, no trailing newline.
//   * Headers are written exactly once at construction; row arity must
//     match column count or write_row() returns false.
//   * No allocation in the hot path beyond what std::FILE* requires.
//
// @req SR-BEN-001, SR-BEN-002, SR-BEN-005

#pragma once

#include <cstddef>
#include <cstdint>
#include <cstdio>
#include <string>
#include <string_view>
#include <vector>

namespace jihad::bench {

class CsvWriter {
public:
    // Open `path` for writing in binary mode. Caller checks ok().
    CsvWriter(const std::string& path,
              const std::vector<std::string>& headers,
              int double_precision = 17) noexcept;

    ~CsvWriter() noexcept;

    CsvWriter(const CsvWriter&) = delete;
    CsvWriter& operator=(const CsvWriter&) = delete;
    CsvWriter(CsvWriter&&) = delete;
    CsvWriter& operator=(CsvWriter&&) = delete;

    bool ok() const noexcept { return file_ != nullptr && !error_; }

    std::size_t column_count() const noexcept { return headers_.size(); }
    std::size_t rows_written() const noexcept { return rows_written_; }

    // Streaming row API: open_row() → put_*() per cell → close_row().
    // Cell count must match header count or close_row() will mark the
    // writer in error.
    bool open_row() noexcept;
    bool put_double(double v) noexcept;
    bool put_int(std::int64_t v) noexcept;
    bool put_uint(std::uint64_t v) noexcept;
    bool put_string(std::string_view s) noexcept;  // CSV-quotes if needed
    bool close_row() noexcept;

    // Convenience: write a full row of doubles in one call.
    bool write_row_doubles(const std::vector<double>& cells) noexcept;

    // Flush buffered data (no fsync — bench_common.py is the durability layer).
    bool flush() noexcept;

    // Close the file. Idempotent; further writes return false.
    bool close() noexcept;

private:
    bool put_separator_if_needed() noexcept;
    bool emit_quoted(std::string_view s) noexcept;
    bool needs_quoting(std::string_view s) const noexcept;

    std::FILE* file_{nullptr};
    std::vector<std::string> headers_;
    int precision_{17};
    bool error_{false};
    bool row_open_{false};
    std::size_t cells_in_row_{0};
    std::size_t rows_written_{0};
};

}  // namespace jihad::bench
