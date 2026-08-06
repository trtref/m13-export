// SPDX-License-Identifier: Apache-2.0

#include "jihad/fleet/launcher_support_caa.hpp"

#include <gtest/gtest.h>

#include <algorithm>
#include <cstdlib>
#include <filesystem>
#include <fstream>
#include <string>

namespace {

namespace fs = std::filesystem;
using jihad::fleet::LauncherSupportCaaTable;
using jihad::fleet::load_launcher_support_caa;

fs::path project_root() {
    if (const char* value = std::getenv("JIHAD_PROJECT_ROOT")) {
        return fs::path(value);
    }
    return fs::current_path() / "../..";
}

fs::path raj_table() {
    return project_root() / "web/public/data/rocket_models"
           / "rocket_canard_warhead_raj/stages/booster"
           / "launcher_support_caa.csv";
}

fs::path temp_csv(const std::string& name) {
    return fs::temp_directory_path() / ("jihad_" + name + ".csv");
}

}  // namespace

TEST(LauncherSupportCaaLoader, LoadsExactRajSurface) {
    const LauncherSupportCaaTable table =
        load_launcher_support_caa(raj_table());
    ASSERT_EQ(table.mach_count(), 10u);
    ASSERT_EQ(table.reynolds_count(), 5u);
    ASSERT_EQ(table.cell_count(), 50u);
    EXPECT_DOUBLE_EQ(table.mach_axis.front(), 0.3);
    EXPECT_DOUBLE_EQ(table.mach_axis.back(), 8.0);
    EXPECT_DOUBLE_EQ(table.reynolds_axis_per_m.front(), 1.0e5);
    EXPECT_DOUBLE_EQ(table.reynolds_axis_per_m.back(), 6.0e7);
    EXPECT_DOUBLE_EQ(table.caa[table.index(0, 0)], 0.436);
    EXPECT_DOUBLE_EQ(table.caa[table.index(5, 4)], 0.456);
    EXPECT_DOUBLE_EQ(table.caa[table.index(9, 4)], 0.182);
}

TEST(LauncherSupportCaaLoader, IsDeterministicAcrossReloads) {
    const auto first = load_launcher_support_caa(raj_table());
    const auto second = load_launcher_support_caa(raj_table());
    EXPECT_EQ(first.mach_axis, second.mach_axis);
    EXPECT_EQ(first.reynolds_axis_per_m, second.reynolds_axis_per_m);
    EXPECT_EQ(first.caa, second.caa);
}

TEST(LauncherSupportCaaLoader, RejectsMissingReynoldsColumn) {
    const fs::path path = temp_csv("launcher_support_caa_missing_re");
    {
        std::ofstream output(path);
        output << "Mach,CAA\n0.3,0.4\n0.5,0.3\n";
    }
    EXPECT_THROW(load_launcher_support_caa(path), std::runtime_error);
    fs::remove(path);
}

TEST(LauncherSupportCaaLoader, RejectsIncompleteGrid) {
    const fs::path path = temp_csv("launcher_support_caa_incomplete");
    {
        std::ofstream output(path);
        output << "Mach,Reynolds_per_m,CAA\n"
               << "0.3,100000,0.4\n"
               << "0.3,500000,0.5\n"
               << "0.5,100000,0.3\n";
    }
    EXPECT_THROW(load_launcher_support_caa(path), std::runtime_error);
    fs::remove(path);
}

TEST(LauncherSupportCaaLoader, RejectsDuplicateCell) {
    const fs::path path = temp_csv("launcher_support_caa_duplicate");
    {
        std::ofstream output(path);
        output << "Mach,Reynolds_per_m,CAA\n"
               << "0.3,100000,0.4\n"
               << "0.3,100000,0.5\n"
               << "0.3,500000,0.5\n"
               << "0.5,100000,0.3\n"
               << "0.5,500000,0.3\n";
    }
    EXPECT_THROW(load_launcher_support_caa(path), std::runtime_error);
    fs::remove(path);
}

TEST(LauncherSupportCaaLoader, RejectsNegativeCaa) {
    const fs::path path = temp_csv("launcher_support_caa_negative");
    {
        std::ofstream output(path);
        output << "Mach,Reynolds_per_m,CAA\n"
               << "0.3,100000,-0.4\n"
               << "0.3,500000,0.5\n"
               << "0.5,100000,0.3\n"
               << "0.5,500000,0.3\n";
    }
    EXPECT_THROW(load_launcher_support_caa(path), std::runtime_error);
    fs::remove(path);
}

TEST(LauncherSupportCaaLoader, RejectsOutOfEnvelopeReynolds) {
    const fs::path path = temp_csv("launcher_support_caa_bad_re");
    {
        std::ofstream output(path);
        output << "Mach,Reynolds_per_m,CAA\n"
               << "0.3,1,0.4\n"
               << "0.3,500000,0.5\n"
               << "0.5,1,0.3\n"
               << "0.5,500000,0.3\n";
    }
    EXPECT_THROW(load_launcher_support_caa(path), std::runtime_error);
    fs::remove(path);
}

TEST(LauncherSupportCaaLoader, EveryCommittedOptionalTableLoads) {
    const fs::path root =
        project_root() / "web/public/data/rocket_models";
    std::size_t count = 0;
    for (const auto& entry : fs::recursive_directory_iterator(root)) {
        if (!entry.is_regular_file() ||
            entry.path().filename() != "launcher_support_caa.csv") {
            continue;
        }
        ASSERT_NO_THROW({
            const auto table = load_launcher_support_caa(entry.path());
            EXPECT_GE(table.mach_count(), 2u);
            EXPECT_GE(table.reynolds_count(), 2u);
            EXPECT_EQ(table.caa.size(), table.cell_count());
        }) << entry.path();
        ++count;
    }
    EXPECT_GE(count, 1u);
}
