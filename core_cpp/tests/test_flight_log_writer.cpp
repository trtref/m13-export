// SPDX-License-Identifier: Apache-2.0
// test_flight_log_writer.cpp — Phase 11 unified 101-col CSV writer.
// @req SR-LOG-001 @req SR-CTRL-007

#include <gtest/gtest.h>

#include <cstdio>
#include <filesystem>
#include <fstream>
#include <sstream>
#include <string>

#include "jihad/io/flight_log_writer.hpp"
#include "jihad/sim/simulator.hpp"

namespace fs = std::filesystem;
namespace jio = jihad::io;
using jihad::Vector3;
using jihad::Vector4;

// ===========================================================================
// Helpers — temp-file fixture
// ===========================================================================
static fs::path tmp_csv_path(const std::string& tag) {
    static int counter = 0;
    auto path = fs::temp_directory_path() /
                ("jihad_log_" + tag + "_" + std::to_string(++counter) + ".csv");
    return path;
}

static std::string slurp(const fs::path& p) {
    std::ifstream f(p);
    std::ostringstream ss;
    ss << f.rdbuf();
    return ss.str();
}

static std::vector<std::string> split_csv_(const std::string& line) {
    std::vector<std::string> out;
    std::stringstream ss(line);
    std::string cell;
    while (std::getline(ss, cell, ',')) out.push_back(cell);
    return out;
}

// ===========================================================================
// 101-col contract — Schema invariants
// ===========================================================================
TEST(FlightLogWriter, ColumnCountIsExactly101) {
    EXPECT_EQ(jio::kFlightLogColumnCount, 101);
    EXPECT_EQ(jio::flight_log_column_names().size(), 101u);
}

TEST(FlightLogWriter, ColumnNamesAreUnique) {
    const auto& names = jio::flight_log_column_names();
    std::set<std::string> seen;
    for (const auto& n : names) seen.insert(std::string(n));
    EXPECT_EQ(seen.size(), names.size())
        << "duplicate column name detected in schema";
}

TEST(FlightLogWriter, EnumPositionsMatchKnownColumns) {
    // Spot-check a few enum positions to guard against accidental reordering.
    const auto& names = jio::flight_log_column_names();
    EXPECT_EQ(names[jio::Col_t], "t");
    EXPECT_EQ(names[jio::Col_pos_ned_x], "pos_ned_x");
    EXPECT_EQ(names[jio::Col_quat_w], "quat_w");
    EXPECT_EQ(names[jio::Col_any_saturated], "any_saturated");
    EXPECT_EQ(names[jio::Col_motor_anomaly], "motor_anomaly");
    EXPECT_EQ(names[jio::Col_estimator_type], "estimator_type");
    EXPECT_EQ(names[jio::Col_inertia_Izz], "inertia_Izz");
}

// ===========================================================================
// Header emission
// ===========================================================================
TEST(FlightLogWriter, HeaderHasAllColumnsCommaSeparated) {
    auto path = tmp_csv_path("header");
    {
        jio::FlightLogWriter w(path.string());
        EXPECT_EQ(w.row_count(), 0);
    }
    auto content = slurp(path);
    auto first_newline = content.find('\n');
    ASSERT_NE(first_newline, std::string::npos);
    auto header = content.substr(0, first_newline);
    auto cells = split_csv_(header);
    EXPECT_EQ(cells.size(), 101u);
    EXPECT_EQ(cells.front(), "t");
    EXPECT_EQ(cells.back(), "inertia_Izz");
    fs::remove(path);
}

// ===========================================================================
// Row emission — values round-trip with full precision
// ===========================================================================
TEST(FlightLogWriter, RowAppendsCorrectColumnCount) {
    auto path = tmp_csv_path("row_count");
    {
        jio::FlightLogWriter w(path.string());
        jio::FlightLogRow r;
        r.t = 1.234;
        r.pos_ned = Vector3(10.0, 20.0, -30.0);
        r.quat = Vector4(0.7071, 0.0, 0.7071, 0.0);
        r.fin_pos_saturated = {true, false, true, false};
        w.append_row(r);
        EXPECT_EQ(w.row_count(), 1);
    }
    auto content = slurp(path);
    // Two lines: header + one row.
    int newlines = 0;
    for (char c : content) if (c == '\n') ++newlines;
    EXPECT_EQ(newlines, 2);

    // Pull out the row line and confirm 101 cells.
    auto first_newline = content.find('\n');
    auto row = content.substr(first_newline + 1);
    auto last_newline = row.rfind('\n');
    if (last_newline != std::string::npos) row = row.substr(0, last_newline);
    auto cells = split_csv_(row);
    EXPECT_EQ(cells.size(), 101u);
    fs::remove(path);
}

TEST(FlightLogWriter, BoolsRenderAsZeroOrOne) {
    auto path = tmp_csv_path("bools");
    {
        jio::FlightLogWriter w(path.string());
        jio::FlightLogRow r;
        r.motor_on = true;
        r.fin_pos_saturated = {true, false, false, true};
        r.fin_rate_saturated = {false, true, true, false};
        r.any_saturated = true;
        r.motor_anomaly = false;
        w.append_row(r);
    }
    auto content = slurp(path);
    auto first_newline = content.find('\n');
    auto row = content.substr(first_newline + 1);
    auto cells = split_csv_(row);
    // motor_on at column 37 (Col_motor_on)
    EXPECT_EQ(cells[jio::Col_motor_on], "1");
    EXPECT_EQ(cells[jio::Col_fin_pos_sat_0], "1");
    EXPECT_EQ(cells[jio::Col_fin_pos_sat_1], "0");
    EXPECT_EQ(cells[jio::Col_fin_rate_sat_1], "1");
    EXPECT_EQ(cells[jio::Col_any_saturated], "1");
    EXPECT_EQ(cells[jio::Col_motor_anomaly], "0");
    fs::remove(path);
}

TEST(FlightLogWriter, ScalarsHave12SignificantDigits) {
    auto path = tmp_csv_path("precision");
    const double pi_long = 3.14159265358979;
    {
        jio::FlightLogWriter w(path.string());
        jio::FlightLogRow r;
        r.t = pi_long;
        w.append_row(r);
    }
    auto content = slurp(path);
    auto first_newline = content.find('\n');
    auto row = content.substr(first_newline + 1);
    auto cells = split_csv_(row);
    // Re-parse and round-trip — should preserve to 1e-12 absolute.
    double back = std::stod(cells[jio::Col_t]);
    EXPECT_NEAR(back, pi_long, 1e-12);
    fs::remove(path);
}

// ===========================================================================
// SimSnapshot adapter
// ===========================================================================
TEST(FlightLogWriter, FromSimSnapshotCopiesSaturationFlags) {
    jihad::sim::SimSnapshot snap;
    snap.t = 0.5;
    snap.pos_ned = Vector3(1.0, 2.0, 3.0);
    snap.fin_pos_saturated = {true, true, false, false};
    snap.fin_rate_saturated = {false, false, true, true};
    snap.any_saturated = true;
    snap.motor_anomaly = true;
    snap.flight_phase = 4;

    auto r = jio::from_sim_snapshot(snap);
    EXPECT_DOUBLE_EQ(r.t, 0.5);
    EXPECT_DOUBLE_EQ(r.pos_ned(0), 1.0);
    EXPECT_TRUE(r.fin_pos_saturated[0]);
    EXPECT_TRUE(r.fin_pos_saturated[1]);
    EXPECT_FALSE(r.fin_pos_saturated[2]);
    EXPECT_TRUE(r.fin_rate_saturated[3]);
    EXPECT_TRUE(r.any_saturated);
    EXPECT_TRUE(r.motor_anomaly);
    EXPECT_EQ(r.flight_phase, 4);
}

// ===========================================================================
// Multi-row append
// ===========================================================================
TEST(FlightLogWriter, MultipleRowsAccumulateInOrder) {
    auto path = tmp_csv_path("multirow");
    {
        jio::FlightLogWriter w(path.string());
        for (int i = 0; i < 5; ++i) {
            jio::FlightLogRow r;
            r.t = static_cast<double>(i) * 0.01;
            w.append_row(r);
        }
        EXPECT_EQ(w.row_count(), 5);
    }
    auto content = slurp(path);
    int newlines = 0;
    for (char c : content) if (c == '\n') ++newlines;
    EXPECT_EQ(newlines, 6);  // header + 5 rows
    fs::remove(path);
}

// ===========================================================================
// Append-only contract
// ===========================================================================
TEST(FlightLogWriter, AppendAfterCloseThrows) {
    auto path = tmp_csv_path("close");
    jio::FlightLogWriter w(path.string());
    w.close();
    jio::FlightLogRow r;
    EXPECT_THROW(w.append_row(r), std::runtime_error);
    fs::remove(path);
}
