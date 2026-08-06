// SPDX-License-Identifier: Apache-2.0
// jihad/fleet/csv_table.cpp — Implementation of the minimal CSV reader.
// See header for design rationale.
//
// @req SR-DSN-FLEET-CSV-001 @req SR-DSN-FLEET-CSV-002
//
// CATEGORY: flight_optional

#include "jihad/common/no_exceptions.hpp"
#include "jihad/fleet/csv_table.hpp"

#include <algorithm>
#include <cctype>
#include <cstdlib>
#include <fstream>
#include <sstream>

namespace jihad::fleet {

namespace {

// Trim leading + trailing whitespace (space, tab, CR, NL).
std::string trim(std::string s) {
    auto not_ws = [](unsigned char c) {
        return c != ' ' && c != '\t' && c != '\r' && c != '\n';
    };
    auto first = std::find_if(s.begin(), s.end(), not_ws);
    auto last  = std::find_if(s.rbegin(), s.rend(), not_ws).base();
    if (first >= last) return {};
    return std::string(first, last);
}

// Split a CSV line on ',' (no quoted-field support — every committed
// rocket CSV is plain numeric). The trailing field is appended even when
// the line ends with no comma, mirroring Python ``str.split(',')``.
std::vector<std::string> split_csv_line(const std::string& line) {
    std::vector<std::string> out;
    std::string cell;
    cell.reserve(32);
    for (char c : line) {
        if (c == ',') {
            out.push_back(trim(std::move(cell)));
            cell.clear();
        } else {
            cell.push_back(c);
        }
    }
    out.push_back(trim(std::move(cell)));
    return out;
}

}  // namespace

std::string normalise_column_name(const std::string& raw) {
    std::string s = trim(raw);
    std::transform(s.begin(), s.end(), s.begin(),
                   [](unsigned char c) { return std::tolower(c); });
    return s;
}

std::size_t find_column(
    const CsvTable& t,
    const std::vector<std::string>& candidates)
{
    for (std::size_t i = 0; i < t.headers.size(); ++i) {
        const auto norm = normalise_column_name(t.headers[i]);
        for (const auto& c : candidates) {
            if (norm == c) return i;
        }
    }
    return std::string::npos;
}

CsvTable read_csv(const std::filesystem::path& path) {
    namespace fs = std::filesystem;
    if (!fs::is_regular_file(path)) {
        JIHAD_THROW_OR_TRAP(CsvParseError("CSV missing: " + path.string()));
    }
    std::ifstream in(path);
    if (!in.is_open()) {
        JIHAD_THROW_OR_TRAP(CsvParseError("CSV unreadable: " + path.string()));
    }

    CsvTable table;
    std::string line;
    bool header_done = false;
    std::size_t expected_cols = 0;
    std::size_t line_no = 0;

    while (std::getline(in, line)) {
        ++line_no;
        // Strip optional UTF-8 BOM on the very first line.
        if (line_no == 1 && line.size() >= 3 &&
            static_cast<unsigned char>(line[0]) == 0xEF &&
            static_cast<unsigned char>(line[1]) == 0xBB &&
            static_cast<unsigned char>(line[2]) == 0xBF) {
            line.erase(0, 3);
        }
        const std::string stripped = trim(line);
        if (stripped.empty()) continue;
        if (stripped.front() == '#') continue;  // pandas comment='#'

        auto cells = split_csv_line(stripped);
        if (!header_done) {
            // First non-comment, non-empty line is the header.
            table.headers = std::move(cells);
            // Pandas-artifact cleanup: ``df.to_csv()`` against a partially
            // labelled DataFrame emits trailing ``Unnamed: N`` columns
            // with no underlying data (see e.g.
            // ``web/public/data/rocket_models/rocket_canard_warhead_ZO_n/
            // stages/booster/thrust_curve.csv``). The Python loader hides
            // this via pd.read_csv NaN padding; we drop them so column
            // counts line up with the rows below.
            while (!table.headers.empty()) {
                const std::string& back = table.headers.back();
                const auto norm = normalise_column_name(back);
                if (back.empty() || norm.rfind("unnamed:", 0) == 0) {
                    table.headers.pop_back();
                } else {
                    break;
                }
            }
            expected_cols = table.headers.size();
            if (expected_cols == 0) {
                JIHAD_THROW_OR_TRAP(CsvParseError(
                    path.string() + ":" + std::to_string(line_no) +
                    ": empty CSV header"));
            }
            header_done = true;
            continue;
        }

        if (cells.size() < expected_cols) {
            std::ostringstream oss;
            oss << path.string() << ":" << line_no
                << ": column count mismatch (header=" << expected_cols
                << ", row=" << cells.size() << ")";
            JIHAD_THROW_OR_TRAP(CsvParseError(oss.str()));
        }
        // Pandas-artifact tolerance: some committed CSVs carry rows wider
        // than the (cleaned) header — usually trailing Arabic provenance
        // notes appended by hand. Match ``pd.read_csv(usecols=[...])`` by
        // truncating to the header width and dropping the surplus.
        if (cells.size() > expected_cols) {
            cells.resize(expected_cols);
        }

        std::vector<double> row;
        row.reserve(expected_cols);
        for (std::size_t c = 0; c < cells.size(); ++c) {
            const std::string& cell = cells[c];
            if (cell.empty()) {
                std::ostringstream oss;
                oss << path.string() << ":" << line_no
                    << ": empty cell at column " << (c + 1);
                JIHAD_THROW_OR_TRAP(CsvParseError(oss.str()));
            }
            const char* p = cell.c_str();
            char* end = nullptr;
            const double v = std::strtod(p, &end);
            if (end == p || (end != nullptr && *end != '\0')) {
                std::ostringstream oss;
                oss << path.string() << ":" << line_no
                    << ": unparseable number '" << cell
                    << "' at column " << (c + 1);
                JIHAD_THROW_OR_TRAP(CsvParseError(oss.str()));
            }
            row.push_back(v);
        }
        table.rows.push_back(std::move(row));
    }

    if (!header_done) {
        JIHAD_THROW_OR_TRAP(CsvParseError(path.string() + ": no header line found"));
    }
    if (table.rows.empty()) {
        JIHAD_THROW_OR_TRAP(CsvParseError(
            path.string() + ": header present but no data rows"));
    }
    return table;
}

}  // namespace jihad::fleet
