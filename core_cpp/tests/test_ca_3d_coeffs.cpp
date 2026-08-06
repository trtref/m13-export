// SPDX-License-Identifier: Apache-2.0
// tests/test_ca_3d_coeffs.cpp — Cover the 3D axial-force CA loader for
// the motor-on / motor-off pair across the committed fleet catalog.
//
// @req SR-DSN-FLEET-CA3D-001 @req SR-DSN-FLEET-CA3D-002

#include "jihad/fleet/ca_3d_coeffs.hpp"
#include "jihad/fleet/csv_table.hpp"

#include <gtest/gtest.h>

#include <algorithm>
#include <cstdlib>
#include <filesystem>
#include <fstream>

namespace {

namespace fs = std::filesystem;
using jihad::fleet::Ca3dCoeffsTable;
using jihad::fleet::Ca3dPair;
using jihad::fleet::load_ca_3d_coeffs;
using jihad::fleet::load_ca_3d_pair;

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

TEST(Ca3dCoeffsLoader, Loads3dQabthah1WithReynolds) {
    // Qabthah1 ships full 3D: 10 Mach × 11 alpha × 10 Reynolds = 1100 cells.
    // First sorted row in file: (Mach=0.1, alpha=0, Re=1e4) → CA=0.878.
    auto t = load_ca_3d_coeffs(
        rocket("Qabthah1") / "ca_3d_coeffs_motor_on.csv");
    EXPECT_TRUE(t.has_reynolds);
    EXPECT_EQ(t.mach_count(),     10u);
    EXPECT_EQ(t.alpha_count(),    11u);
    EXPECT_EQ(t.reynolds_count(), 10u);
    EXPECT_EQ(t.cell_count(),     1100u);

    EXPECT_DOUBLE_EQ(t.mach_axis.front(),       0.1);
    EXPECT_DOUBLE_EQ(t.alpha_axis_deg.front(),  0.0);
    EXPECT_DOUBLE_EQ(t.reynolds_axis.front(),   1e4);
    EXPECT_DOUBLE_EQ(t.ca[t.index_3d(0, 0, 0)], 0.878);

    EXPECT_TRUE(std::is_sorted(t.mach_axis.begin(),       t.mach_axis.end()));
    EXPECT_TRUE(std::is_sorted(t.alpha_axis_deg.begin(),  t.alpha_axis_deg.end()));
    EXPECT_TRUE(std::is_sorted(t.reynolds_axis.begin(),   t.reynolds_axis.end()));
}

TEST(Ca3dCoeffsLoader, Loads3dAim9LiteWithReynolds) {
    // aim9_lite: 8 Mach × 6 alpha × 5 Reynolds = 240 cells.
    // First sorted row: (Mach=0.1, alpha=0, Re=1e5) → CA=0.263181.
    auto t = load_ca_3d_coeffs(
        rocket("aim9_lite") / "ca_3d_coeffs_motor_on.csv");
    EXPECT_TRUE(t.has_reynolds);
    EXPECT_EQ(t.mach_count(),     8u);
    EXPECT_EQ(t.alpha_count(),    6u);
    EXPECT_EQ(t.reynolds_count(), 5u);
    EXPECT_EQ(t.cell_count(),     240u);

    EXPECT_DOUBLE_EQ(t.mach_axis.front(),       0.1);
    EXPECT_DOUBLE_EQ(t.alpha_axis_deg.front(),  0.0);
    EXPECT_DOUBLE_EQ(t.reynolds_axis.front(),   1e5);
    EXPECT_DOUBLE_EQ(t.ca[t.index_3d(0, 0, 0)], 0.263181);
}

TEST(Ca3dCoeffsLoader, MotorOnAndMotorOffDiffer) {
    // Qabthah1 motor_off first row: (0.1, 0, 1e4) → CA=0.884.
    // motor_on first row was 0.878 above. Confirm both load and differ.
    auto on  = load_ca_3d_coeffs(rocket("Qabthah1") / "ca_3d_coeffs_motor_on.csv");
    auto off = load_ca_3d_coeffs(rocket("Qabthah1") / "ca_3d_coeffs_motor_off.csv");
    EXPECT_EQ(on.cell_count(), off.cell_count());
    EXPECT_DOUBLE_EQ(off.ca[off.index_3d(0, 0, 0)], 0.884);
    EXPECT_NE(on.ca[on.index_3d(0, 0, 0)], off.ca[off.index_3d(0, 0, 0)]);
}

TEST(Ca3dCoeffsLoader, LoadsPairFromRocketDir) {
    auto pair = load_ca_3d_pair(rocket("Qabthah1"));
    EXPECT_EQ(pair.motor_on.mach_count(),  pair.motor_off.mach_count());
    EXPECT_EQ(pair.motor_on.alpha_count(), pair.motor_off.alpha_count());
    EXPECT_EQ(pair.motor_on.cell_count(),  pair.motor_off.cell_count());
    EXPECT_TRUE(pair.motor_on.has_reynolds);
    EXPECT_TRUE(pair.motor_off.has_reynolds);
}

TEST(Ca3dCoeffsLoader, Loads2dWhenReynoldsAbsent) {
    // Synthetic file: legacy 2D Mach × alpha format (Reynolds column absent).
    const fs::path tmp = fs::temp_directory_path() / "jihad_test_ca3d_2d.csv";
    {
        std::ofstream o(tmp);
        o << "Mach,alpha_deg,Ca\n"
          << "0.1,0.0,0.30\n"
          << "0.1,2.0,0.32\n"
          << "0.5,0.0,0.28\n"
          << "0.5,2.0,0.30\n";
    }
    auto t = load_ca_3d_coeffs(tmp);
    EXPECT_FALSE(t.has_reynolds);
    EXPECT_EQ(t.mach_count(),     2u);
    EXPECT_EQ(t.alpha_count(),    2u);
    EXPECT_EQ(t.reynolds_count(), 0u);
    EXPECT_EQ(t.cell_count(),     4u);
    EXPECT_DOUBLE_EQ(t.ca[t.index_2d(0, 0)], 0.30);
    fs::remove(tmp);
}

TEST(Ca3dCoeffsLoader, IsDeterministicAcrossReloads) {
    const auto path = rocket("Qabthah1") / "ca_3d_coeffs_motor_on.csv";
    auto a = load_ca_3d_coeffs(path);
    auto b = load_ca_3d_coeffs(path);
    EXPECT_EQ(a.has_reynolds,   b.has_reynolds);
    EXPECT_EQ(a.mach_axis,      b.mach_axis);
    EXPECT_EQ(a.alpha_axis_deg, b.alpha_axis_deg);
    EXPECT_EQ(a.reynolds_axis,  b.reynolds_axis);
    EXPECT_EQ(a.ca,             b.ca);
}

TEST(Ca3dCoeffsLoader, RejectsMissingMachColumn) {
    const fs::path tmp =
        fs::temp_directory_path() / "jihad_test_ca3d_no_mach.csv";
    {
        std::ofstream o(tmp);
        o << "alpha_deg,Reynolds,Ca\n"
          << "0.0,1e4,0.30\n"
          << "2.0,1e4,0.32\n";
    }
    EXPECT_THROW(load_ca_3d_coeffs(tmp), std::runtime_error);
    fs::remove(tmp);
}

TEST(Ca3dCoeffsLoader, RejectsMissingCa) {
    const fs::path tmp =
        fs::temp_directory_path() / "jihad_test_ca3d_no_ca.csv";
    {
        std::ofstream o(tmp);
        o << "Mach,alpha_deg,Reynolds\n"
          << "0.5,0.0,1e4\n"
          << "0.5,2.0,1e4\n";
    }
    EXPECT_THROW(load_ca_3d_coeffs(tmp), std::runtime_error);
    fs::remove(tmp);
}

TEST(Ca3dCoeffsLoader, RejectsNegativeMach) {
    const fs::path tmp =
        fs::temp_directory_path() / "jihad_test_ca3d_negmach.csv";
    {
        std::ofstream o(tmp);
        o << "Mach,alpha_deg,Reynolds,Ca\n"
          << "-0.1,0.0,1e4,0.30\n"
          << "0.1,0.0,1e4,0.30\n";
    }
    EXPECT_THROW(load_ca_3d_coeffs(tmp), std::runtime_error);
    fs::remove(tmp);
}

TEST(Ca3dCoeffsLoader, RejectsIncomplete3dGrid) {
    // 2 Mach × 2 alpha × 2 Re = 8 cells; provide only 7.
    const fs::path tmp =
        fs::temp_directory_path() / "jihad_test_ca3d_incomplete.csv";
    {
        std::ofstream o(tmp);
        o << "Mach,alpha_deg,Reynolds,Ca\n"
          << "0.1,0.0,1e4,0.30\n"
          << "0.1,0.0,1e6,0.31\n"
          << "0.1,2.0,1e4,0.32\n"
          << "0.1,2.0,1e6,0.33\n"
          << "0.5,0.0,1e4,0.28\n"
          << "0.5,0.0,1e6,0.29\n"
          << "0.5,2.0,1e4,0.30\n";   // (0.5, 2.0, 1e6) missing
    }
    EXPECT_THROW(load_ca_3d_coeffs(tmp), std::runtime_error);
    fs::remove(tmp);
}

TEST(Ca3dCoeffsLoader, EveryCommittedRocketLoadsCleanlyOrIsKnownSkip) {
    // Catalog at session 1B start (verified via Python scan):
    //   * 21 dense 3D files (per motor state) → load OK
    //   * no sparse 3D files remain in the committed catalog
    //
    // Note: this test runs over BOTH motor_on and motor_off files. Only
    // 23 of the 28 rocket directories ship the pair (the remainder use
    // the 2D Cd-axis sweep in aero_coeffs.csv).
    const fs::path rockets_dir = project_root() / "web" / "public" / "data" / "rocket_models";

    const std::vector<std::string> known_skip_substrings = {};
    auto is_known_skip = [&](const fs::path& p) {
        const std::string s = p.string();
        for (const auto& sub : known_skip_substrings) {
            if (s.find(sub) != std::string::npos) return true;
        }
        return false;
    };

    int loaded = 0;
    int skipped = 0;
    for (auto& p : fs::recursive_directory_iterator(rockets_dir)) {
        if (!p.is_regular_file()) continue;
        const std::string fname = p.path().filename().string();
        if (fname != "ca_3d_coeffs_motor_on.csv" &&
            fname != "ca_3d_coeffs_motor_off.csv") {
            continue;
        }
        if (is_known_skip(p.path())) {
            EXPECT_THROW(load_ca_3d_coeffs(p.path()), std::runtime_error)
                << "known-skip file " << p.path()
                << " should still fail with grid-incomplete error";
            ++skipped;
            continue;
        }
        ASSERT_NO_THROW({
            auto t = load_ca_3d_coeffs(p.path());
            EXPECT_GE(t.cell_count(), 1u);
            EXPECT_EQ(t.ca.size(), t.cell_count());
        }) << "failed on " << p.path().string();
        ++loaded;
    }
    EXPECT_GE(loaded, 40)
        << "expected the catalog to contain >=40 loadable ca_3d_*.csv "
           "files (~21 rockets × 2 motor states each)";
    EXPECT_EQ(skipped, 0)
        << "no committed ca_3d_*.csv should require a skip";
}
