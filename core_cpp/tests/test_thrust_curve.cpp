// SPDX-License-Identifier: Apache-2.0
// tests/test_thrust_curve.cpp — Cover the CSV reader + the
// thrust_curve.csv loader against committed fleet + migrated_v1 files.
//
// @req SR-DSN-FLEET-CSV-001 @req SR-DSN-FLEET-CSV-002
// @req SR-DSN-FLEET-THRUST-001 @req SR-DSN-FLEET-THRUST-002

#include "jihad/fleet/csv_table.hpp"
#include "jihad/fleet/thrust_curve.hpp"

#include <gtest/gtest.h>

#include <cstdlib>
#include <filesystem>
#include <fstream>

namespace {

namespace fs = std::filesystem;
using jihad::fleet::CsvParseError;
using jihad::fleet::find_column;
using jihad::fleet::load_thrust_curve;
using jihad::fleet::normalise_column_name;
using jihad::fleet::read_csv;

fs::path project_root() {
    if (const char* env = std::getenv("JIHAD_PROJECT_ROOT")) {
        return fs::path(env);
    }
    return fs::current_path() / "../..";
}

fs::path rocket(const std::string& id) {
    return fs::canonical(project_root() / "web" / "public" / "data" / "rocket_models" / id);
}

}  // namespace

// ---------- CSV table primitives --------------------------------------------

TEST(CsvTable, NormaliseColumnNameLowersAndTrims) {
    EXPECT_EQ(normalise_column_name("  Time [second] "), "time [second]");
    EXPECT_EQ(normalise_column_name("THRUST_N"),         "thrust_n");
    EXPECT_EQ(normalise_column_name("\tmdot\r"),         "mdot");
    EXPECT_EQ(normalise_column_name(""),                 "");
}

TEST(CsvTable, FindColumnMatchesKeyword) {
    jihad::fleet::CsvTable t;
    t.headers = {"Time [second]", "Thrust [N]", "mdot [kg/s]"};
    // "time [second]" is not in our keyword set — must NOT match.
    EXPECT_EQ(find_column(t, {"time", "t", "time_s"}), std::string::npos);
    // Direct keyword (case-insensitive).
    t.headers = {"Time", "Thrust_N", "mdot"};
    EXPECT_EQ(find_column(t, {"time"}),     0u);
    EXPECT_EQ(find_column(t, {"thrust_n"}), 1u);
    EXPECT_EQ(find_column(t, {"mdot"}),     2u);
}

TEST(CsvTable, RejectsMissingFile) {
    EXPECT_THROW(read_csv("/tmp/this_file_does_not_exist_jihad.csv"),
                 CsvParseError);
}

TEST(CsvTable, RejectsColumnCountMismatch) {
    const fs::path tmp = fs::temp_directory_path() / "jihad_test_csv_mismatch.csv";
    {
        std::ofstream o(tmp);
        o << "a,b,c\n1.0,2.0,3.0\n4.0,5.0\n";
    }
    EXPECT_THROW(read_csv(tmp), CsvParseError);
    fs::remove(tmp);
}

TEST(CsvTable, RejectsUnparseableNumber) {
    const fs::path tmp = fs::temp_directory_path() / "jihad_test_csv_bad_num.csv";
    {
        std::ofstream o(tmp);
        o << "a,b\n1.0,not_a_number\n";
    }
    EXPECT_THROW(read_csv(tmp), CsvParseError);
    fs::remove(tmp);
}

TEST(CsvTable, TruncatesRowsWiderThanHeader) {
    // Some imported CSVs may carry trailing provenance notes
    // beyond the declared columns. The reader must drop the surplus and
    // keep only the first N cells, matching pandas ``usecols``.
    const fs::path tmp = fs::temp_directory_path() / "jihad_test_csv_wide.csv";
    {
        std::ofstream o(tmp);
        o << "time,thrust,mdot\n"
          << "0.0,100.0,0.5,extra1,extra2\n"
          << "1.0,200.0,1.0\n";
    }
    auto t = read_csv(tmp);
    EXPECT_EQ(t.col_count(), 3u);
    EXPECT_EQ(t.row_count(), 2u);
    EXPECT_DOUBLE_EQ(t.rows[0][0], 0.0);
    EXPECT_DOUBLE_EQ(t.rows[0][2], 0.5);  // 'extra1','extra2' dropped
    fs::remove(tmp);
}

TEST(CsvTable, DropsPandasUnnamedTrailingHeaders) {
    // pandas-artifact: ``df.to_csv()`` against a partial DataFrame emits
    // trailing ``Unnamed: N`` columns that have no row data. Two
    // committed rocket CSVs exhibit this. The reader must drop them
    // silently so row column counts line up.
    const fs::path tmp = fs::temp_directory_path() / "jihad_test_csv_unnamed.csv";
    {
        std::ofstream o(tmp);
        o << "Time [second],Thrust [N],mdot [kg/s],Unnamed: 3,Unnamed: 4\n"
          << "0.0,100.0,0.5\n"
          << "1.0,200.0,1.0\n";
    }
    auto t = read_csv(tmp);
    EXPECT_EQ(t.col_count(), 3u);  // 5 raw header cols → 3 after cleanup
    EXPECT_EQ(t.row_count(), 2u);
    EXPECT_DOUBLE_EQ(t.rows[1][2], 1.0);
    fs::remove(tmp);
}

TEST(CsvTable, SkipsCommentLinesAndBlankLines) {
    const fs::path tmp = fs::temp_directory_path() / "jihad_test_csv_comments.csv";
    {
        std::ofstream o(tmp);
        o << "# header comment\n"
          << "\n"
          << "a,b\n"
          << "# inline-style comment\n"
          << "1.0,2.0\n"
          << "\n"
          << "3.0,4.0\n";
    }
    auto t = read_csv(tmp);
    EXPECT_EQ(t.headers.size(), 2u);
    EXPECT_EQ(t.row_count(),    2u);
    EXPECT_DOUBLE_EQ(t.rows[0][0], 1.0);
    EXPECT_DOUBLE_EQ(t.rows[1][1], 4.0);
    fs::remove(tmp);
}

TEST(CsvTable, AcceptsBomBeforeLeadingComments) {
    const fs::path tmp = fs::temp_directory_path() / "jihad_test_csv_bom_comments.csv";
    {
        std::ofstream o(tmp, std::ios::binary);
        o << "\xEF\xBB\xBF# provenance\n"
          << "\n"
          << "time_s,thrust_n\n"
          << "0.0,2.0\n";
    }
    auto t = read_csv(tmp);
    ASSERT_EQ(t.headers.size(), 2u);
    EXPECT_EQ(t.headers[0], "time_s");
    EXPECT_EQ(t.row_count(), 1u);
    fs::remove(tmp);
}

TEST(CsvTable, RejectsCommentsAndBlanksWithoutHeader) {
    const fs::path tmp = fs::temp_directory_path() / "jihad_test_csv_no_header.csv";
    {
        std::ofstream o(tmp);
        o << "# provenance only\n"
          << "\n"
          << "  # still no header\n";
    }
    EXPECT_THROW(read_csv(tmp), CsvParseError);
    fs::remove(tmp);
}

// ---------- thrust_curve loader -------------------------------------------

TEST(ThrustCurveLoader, LoadsAim9LiteSyntheticCsv) {
    // aim9_lite uses the comment-prefixed `t_s,thrust_n,mdot_kg_s` layout.
    auto tc = load_thrust_curve(rocket("aim9_lite") / "thrust_curve.csv");
    ASSERT_GE(tc.sample_count(), 2u);
    EXPECT_DOUBLE_EQ(tc.time_s.front(), 0.0);
    EXPECT_TRUE(tc.has_mass_flow());
    EXPECT_GT(tc.burn_time_s(), 0.0);
    // Synthetic header declares burn=6.00s but the generator appends a
    // 10% tail-off ramp, so the actual table spans 6.0 * 1.10 ≈ 6.6s.
    // Stay loose — exact value depends on the generator's ramp shape.
    EXPECT_GT(tc.burn_time_s(), 5.5);
    EXPECT_LT(tc.burn_time_s(), 7.5);
}

TEST(ThrustCurveLoader, LoadsQabthah1MigratedV1) {
    // Qabthah1 uses `Time [second],Thrust [N],mdot [kg/s]` — no keyword
    // match, so the loader falls back to positional column resolution.
    auto tc = load_thrust_curve(rocket("Qabthah1") / "thrust_curve.csv");
    EXPECT_EQ(tc.sample_count(), 5726u);  // 5727 lines − header
    EXPECT_TRUE(tc.has_mass_flow());

    // Strict monotonic time + non-negative thrust/mdot are guaranteed
    // by the loader's validator; assert the first/last samples as a
    // basic integrity check.
    EXPECT_GT(tc.time_s.back(),   tc.time_s.front());
    EXPECT_GE(tc.thrust_n.front(), 0.0);
    EXPECT_GE(tc.thrust_n.back(),  0.0);
    EXPECT_GE(tc.mass_flow_kg_s.front(), 0.0);
}

TEST(ThrustCurveLoader, RejectsSingleRow) {
    const fs::path tmp = fs::temp_directory_path() / "jihad_test_tc_short.csv";
    {
        std::ofstream o(tmp);
        o << "t_s,thrust_n\n0.0,100.0\n";
    }
    EXPECT_THROW(load_thrust_curve(tmp), std::runtime_error);
    fs::remove(tmp);
}

TEST(ThrustCurveLoader, RejectsNonMonotonicTime) {
    const fs::path tmp = fs::temp_directory_path() / "jihad_test_tc_nonmono.csv";
    {
        std::ofstream o(tmp);
        o << "t_s,thrust_n\n0.0,100.0\n0.5,200.0\n0.3,150.0\n";
    }
    EXPECT_THROW(load_thrust_curve(tmp), std::runtime_error);
    fs::remove(tmp);
}

TEST(ThrustCurveLoader, RejectsNegativeThrust) {
    const fs::path tmp = fs::temp_directory_path() / "jihad_test_tc_negthrust.csv";
    {
        std::ofstream o(tmp);
        o << "t_s,thrust_n\n0.0,100.0\n0.5,-1.0\n";
    }
    EXPECT_THROW(load_thrust_curve(tmp), std::runtime_error);
    fs::remove(tmp);
}

TEST(ThrustCurveLoader, RejectsNegativeStartTime) {
    const fs::path tmp = fs::temp_directory_path() / "jihad_test_tc_negtime.csv";
    {
        std::ofstream o(tmp);
        o << "t_s,thrust_n\n-0.1,100.0\n0.0,200.0\n";
    }
    EXPECT_THROW(load_thrust_curve(tmp), std::runtime_error);
    fs::remove(tmp);
}

TEST(ThrustCurveLoader, IsDeterministicAcrossReloads) {
    const auto path = rocket("aim9_lite") / "thrust_curve.csv";
    auto a = load_thrust_curve(path);
    auto b = load_thrust_curve(path);
    ASSERT_EQ(a.sample_count(), b.sample_count());
    for (std::size_t i = 0; i < a.sample_count(); ++i) {
        EXPECT_DOUBLE_EQ(a.time_s[i],         b.time_s[i]);
        EXPECT_DOUBLE_EQ(a.thrust_n[i],       b.thrust_n[i]);
        EXPECT_DOUBLE_EQ(a.mass_flow_kg_s[i], b.mass_flow_kg_s[i]);
    }
}

TEST(ThrustCurveLoader, EveryCommittedRocketLoadsCleanly) {
    // Smoke-test every rocket directory that owns a thrust_curve.csv —
    // ensures we didn't miss a header variant in the catalog.
    const fs::path rockets_dir = project_root() / "web" / "public" / "data" / "rocket_models";
    int loaded = 0;
    for (auto& p : fs::recursive_directory_iterator(rockets_dir)) {
        if (!p.is_regular_file()) continue;
        if (p.path().filename() != "thrust_curve.csv") continue;
        ASSERT_NO_THROW({
            auto tc = load_thrust_curve(p.path());
            EXPECT_GE(tc.sample_count(), 2u);
        }) << "failed on " << p.path().string();
        ++loaded;
    }
    EXPECT_GT(loaded, 10) << "expected the fleet+migrated catalog to "
                             "contain >10 thrust_curve.csv files";
}
