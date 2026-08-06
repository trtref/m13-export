// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only
// embedded/bench/common/bench_csv_writer.cpp
//
// Implementation of the deterministic CSV writer.
//
// Numeric formatting uses snprintf with the 'C' locale assumed (the
// build sets LC_ALL=C in CI, and embedded targets have no locale).
// Doubles use %.<precision>g, ints %lld, uints %llu.
//
// @req SR-BEN-002, SR-BEN-005

#include "bench_csv_writer.hpp"

#include <cmath>
#include <cstring>

namespace jihad::bench {

namespace {

constexpr char kSep = ',';
constexpr char kEol = '\n';

bool fputs_str(std::FILE* f, std::string_view s) noexcept {
    if (s.empty()) return true;
    return std::fwrite(s.data(), 1, s.size(), f) == s.size();
}

}  // namespace

CsvWriter::CsvWriter(const std::string& path,
                     const std::vector<std::string>& headers,
                     int double_precision) noexcept
    : headers_(headers),
      precision_(double_precision) {
    if (precision_ < 1) precision_ = 1;
    if (precision_ > 17) precision_ = 17;

    file_ = std::fopen(path.c_str(), "wb");
    if (file_ == nullptr) {
        error_ = true;
        return;
    }

    // Emit the header row.
    for (std::size_t i = 0; i < headers_.size(); ++i) {
        if (i > 0) {
            if (std::fputc(kSep, file_) == EOF) { error_ = true; return; }
        }
        if (needs_quoting(headers_[i])) {
            if (!emit_quoted(headers_[i])) return;
        } else {
            if (!fputs_str(file_, headers_[i])) { error_ = true; return; }
        }
    }
    if (std::fputc(kEol, file_) == EOF) { error_ = true; return; }
}

CsvWriter::~CsvWriter() noexcept { close(); }

bool CsvWriter::needs_quoting(std::string_view s) const noexcept {
    for (char c : s) {
        if (c == kSep || c == '"' || c == '\n' || c == '\r') return true;
    }
    return false;
}

bool CsvWriter::emit_quoted(std::string_view s) noexcept {
    if (std::fputc('"', file_) == EOF) { error_ = true; return false; }
    for (char c : s) {
        if (c == '"') {
            if (std::fputc('"', file_) == EOF) { error_ = true; return false; }
        }
        if (std::fputc(c, file_) == EOF) { error_ = true; return false; }
    }
    if (std::fputc('"', file_) == EOF) { error_ = true; return false; }
    return true;
}

bool CsvWriter::open_row() noexcept {
    if (!ok()) return false;
    if (row_open_) {
        error_ = true;
        return false;
    }
    row_open_ = true;
    cells_in_row_ = 0;
    return true;
}

bool CsvWriter::put_separator_if_needed() noexcept {
    if (cells_in_row_ > 0) {
        if (std::fputc(kSep, file_) == EOF) {
            error_ = true;
            return false;
        }
    }
    return true;
}

bool CsvWriter::put_double(double v) noexcept {
    if (!ok() || !row_open_) { error_ = true; return false; }
    if (!put_separator_if_needed()) return false;

    char buf[32];
    if (std::isnan(v)) {
        // CSV convention: empty cell for NaN. Distinguishes from 0.
        // pandas reads as NaN when na_values is default.
    } else if (std::isinf(v)) {
        std::snprintf(buf, sizeof(buf), "%s", v > 0 ? "inf" : "-inf");
        if (!fputs_str(file_, buf)) { error_ = true; return false; }
    } else {
        std::snprintf(buf, sizeof(buf), "%.*g", precision_, v);
        if (!fputs_str(file_, buf)) { error_ = true; return false; }
    }
    ++cells_in_row_;
    return true;
}

bool CsvWriter::put_int(std::int64_t v) noexcept {
    if (!ok() || !row_open_) { error_ = true; return false; }
    if (!put_separator_if_needed()) return false;
    char buf[24];
    std::snprintf(buf, sizeof(buf), "%lld", static_cast<long long>(v));
    if (!fputs_str(file_, buf)) { error_ = true; return false; }
    ++cells_in_row_;
    return true;
}

bool CsvWriter::put_uint(std::uint64_t v) noexcept {
    if (!ok() || !row_open_) { error_ = true; return false; }
    if (!put_separator_if_needed()) return false;
    char buf[24];
    std::snprintf(buf, sizeof(buf), "%llu", static_cast<unsigned long long>(v));
    if (!fputs_str(file_, buf)) { error_ = true; return false; }
    ++cells_in_row_;
    return true;
}

bool CsvWriter::put_string(std::string_view s) noexcept {
    if (!ok() || !row_open_) { error_ = true; return false; }
    if (!put_separator_if_needed()) return false;
    if (needs_quoting(s)) {
        if (!emit_quoted(s)) return false;
    } else {
        if (!fputs_str(file_, s)) { error_ = true; return false; }
    }
    ++cells_in_row_;
    return true;
}

bool CsvWriter::close_row() noexcept {
    if (!ok() || !row_open_) { error_ = true; return false; }
    if (cells_in_row_ != headers_.size()) {
        error_ = true;
        row_open_ = false;
        return false;
    }
    if (std::fputc(kEol, file_) == EOF) { error_ = true; return false; }
    row_open_ = false;
    ++rows_written_;
    return true;
}

bool CsvWriter::write_row_doubles(const std::vector<double>& cells) noexcept {
    if (cells.size() != headers_.size()) {
        error_ = true;
        return false;
    }
    if (!open_row()) return false;
    for (double c : cells) {
        if (!put_double(c)) return false;
    }
    return close_row();
}

bool CsvWriter::flush() noexcept {
    if (file_ == nullptr) return false;
    if (std::fflush(file_) != 0) {
        error_ = true;
        return false;
    }
    return true;
}

bool CsvWriter::close() noexcept {
    if (file_ == nullptr) return true;
    if (row_open_) error_ = true;  // never close mid-row
    int rc = std::fclose(file_);
    file_ = nullptr;
    if (rc != 0) error_ = true;
    return !error_;
}

}  // namespace jihad::bench
