// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only
// Unit tests for deterministic CSV writer.
//
// @req SR-BEN-002, SR-BEN-005

#include <gtest/gtest.h>

#include <cmath>
#include <cstdio>
#include <fstream>
#include <limits>
#include <sstream>
#include <vector>

#include "common/bench_csv_writer.hpp"

namespace {

std::string read_all(const std::string& path) {
    std::ifstream f(path, std::ios::binary);
    std::stringstream ss;
    ss << f.rdbuf();
    return ss.str();
}

std::string tmp_path(const char* suffix) {
    char buf[L_tmpnam];
    std::tmpnam(buf);
    return std::string(buf) + suffix;
}

}  // namespace

TEST(CsvWriter, HeaderRow) {
    std::string p = tmp_path(".csv");
    {
        jihad::bench::CsvWriter w(p, {"a", "b", "c"});
        ASSERT_TRUE(w.ok());
    }
    EXPECT_EQ(read_all(p), "a,b,c\n");
    std::remove(p.c_str());
}

TEST(CsvWriter, DoubleRowsFiniteFormat) {
    std::string p = tmp_path(".csv");
    {
        jihad::bench::CsvWriter w(p, {"x", "y"}, /*precision=*/17);
        ASSERT_TRUE(w.write_row_doubles({1.0, 2.5}));
        ASSERT_TRUE(w.write_row_doubles({0.1, -3.14159265358979e10}));
    }
    std::string s = read_all(p);
    EXPECT_NE(s.find("x,y\n"), std::string::npos);
    EXPECT_NE(s.find("1,2.5\n"), std::string::npos);
    // 17 sig digits → 0.1 round-trips as 0.10000000000000001
    EXPECT_NE(s.find("0.10000000000000001"), std::string::npos);
    std::remove(p.c_str());
}

TEST(CsvWriter, NaNAsEmptyCellInf) {
    std::string p = tmp_path(".csv");
    {
        jihad::bench::CsvWriter w(p, {"v"}, /*precision=*/6);
        ASSERT_TRUE(w.write_row_doubles({std::nan("")}));
        ASSERT_TRUE(w.write_row_doubles({std::numeric_limits<double>::infinity()}));
        ASSERT_TRUE(w.write_row_doubles({-std::numeric_limits<double>::infinity()}));
    }
    std::string s = read_all(p);
    EXPECT_EQ(s, "v\n\ninf\n-inf\n");
    std::remove(p.c_str());
}

TEST(CsvWriter, MixedTypes) {
    std::string p = tmp_path(".csv");
    {
        jihad::bench::CsvWriter w(p, {"name", "count", "fraction"});
        ASSERT_TRUE(w.open_row());
        ASSERT_TRUE(w.put_string("hello"));
        ASSERT_TRUE(w.put_int(-42));
        ASSERT_TRUE(w.put_double(0.5));
        ASSERT_TRUE(w.close_row());

        ASSERT_TRUE(w.open_row());
        ASSERT_TRUE(w.put_string("a, b"));   // contains separator → quoted
        ASSERT_TRUE(w.put_int(7));
        ASSERT_TRUE(w.put_double(2.0));
        ASSERT_TRUE(w.close_row());
    }
    std::string s = read_all(p);
    EXPECT_NE(s.find("hello,-42,0.5\n"), std::string::npos);
    EXPECT_NE(s.find("\"a, b\",7,2\n"), std::string::npos);
    std::remove(p.c_str());
}

TEST(CsvWriter, CellCountMismatchFails) {
    std::string p = tmp_path(".csv");
    jihad::bench::CsvWriter w(p, {"a", "b"});
    ASSERT_TRUE(w.ok());
    ASSERT_TRUE(w.open_row());
    ASSERT_TRUE(w.put_double(1.0));
    EXPECT_FALSE(w.close_row()) << "single cell must fail with 2-col header";
    EXPECT_FALSE(w.ok());
    std::remove(p.c_str());
}

TEST(CsvWriter, DeterminismSameInputSameBytes) {
    std::string p1 = tmp_path("_1.csv");
    std::string p2 = tmp_path("_2.csv");
    auto write_fixture = [](const std::string& path) {
        jihad::bench::CsvWriter w(path, {"x", "y"});
        for (int i = 0; i < 50; ++i) {
            w.write_row_doubles({static_cast<double>(i),
                                 static_cast<double>(i) * 0.5});
        }
    };
    write_fixture(p1);
    write_fixture(p2);
    EXPECT_EQ(read_all(p1), read_all(p2));
    std::remove(p1.c_str());
    std::remove(p2.c_str());
}
