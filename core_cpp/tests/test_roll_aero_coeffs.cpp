// SPDX-License-Identifier: Apache-2.0
// tests/test_roll_aero_coeffs.cpp — Cover the 3D roll-moment coefficient
// loader (Cll_body vs Mach × alpha × def_roll) across the committed fleet.
//
// @req SR-DSN-FLEET-ROLLAERO-001 @req SR-DSN-FLEET-ROLLAERO-002

#include "jihad/fleet/roll_aero_coeffs.hpp"
#include "jihad/fleet/csv_table.hpp"

#include <gtest/gtest.h>

#include <algorithm>
#include <cstdlib>
#include <filesystem>
#include <fstream>

namespace {

namespace fs = std::filesystem;
using jihad::fleet::RollAeroCoeffsTable;
using jihad::fleet::load_roll_aero_coeffs;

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

TEST(RollAeroCoeffsLoader, LoadsQabthah1Dense3D) {
    // Qabthah1: 10 Mach × 11 alpha × 11 def_roll = 1210 cells.
    // First sorted row: (Mach=0.1, alpha=0, def_roll=0) → Cll_body=0.0.
    auto t = load_roll_aero_coeffs(
        rocket("Qabthah1") / "roll_aero_coeffs.csv");
    EXPECT_EQ(t.mach_count(),     10u);
    EXPECT_EQ(t.alpha_count(),    11u);
    EXPECT_EQ(t.def_roll_count(), 11u);
    EXPECT_EQ(t.cell_count(),     1210u);

    EXPECT_DOUBLE_EQ(t.mach_axis.front(),         0.1);
    EXPECT_DOUBLE_EQ(t.alpha_axis_deg.front(),    0.0);
    EXPECT_DOUBLE_EQ(t.def_roll_axis_deg.front(), 0.0);
    EXPECT_DOUBLE_EQ(t.cll[t.index(0, 0, 0)],     0.0);

    EXPECT_TRUE(std::is_sorted(t.mach_axis.begin(),         t.mach_axis.end()));
    EXPECT_TRUE(std::is_sorted(t.alpha_axis_deg.begin(),    t.alpha_axis_deg.end()));
    EXPECT_TRUE(std::is_sorted(t.def_roll_axis_deg.begin(), t.def_roll_axis_deg.end()));
}

TEST(RollAeroCoeffsLoader, LoadsAim9LiteWithNegativeDefRoll) {
    // aim9_lite: 8 Mach × 6 alpha × 5 def_roll = 240 cells. def_roll
    // spans negative values; first row: (0.1, 0, -15) → Cll_body=-0.074625.
    auto t = load_roll_aero_coeffs(
        rocket("aim9_lite") / "roll_aero_coeffs.csv");
    EXPECT_EQ(t.mach_count(),     8u);
    EXPECT_EQ(t.alpha_count(),    6u);
    EXPECT_EQ(t.def_roll_count(), 5u);
    EXPECT_EQ(t.cell_count(),     240u);

    EXPECT_DOUBLE_EQ(t.mach_axis.front(),          0.1);
    EXPECT_DOUBLE_EQ(t.alpha_axis_deg.front(),     0.0);
    EXPECT_DOUBLE_EQ(t.def_roll_axis_deg.front(), -15.0);
    EXPECT_DOUBLE_EQ(t.cll[t.index(0, 0, 0)],     -0.074625);
}

TEST(RollAeroCoeffsLoader, AcceptsDeltaRollAlias) {
    const fs::path tmp =
        fs::temp_directory_path() / "jihad_test_roll_delta_roll.csv";
    {
        std::ofstream o(tmp);
        o << "Mach,delta_roll,alpha_deg,Cll_body\n"
          << "0.3,0,0,0\n"
          << "0.3,2,0,-0.01\n"
          << "0.5,0,0,0\n"
          << "0.5,2,0,-0.02\n";
    }
    auto t = load_roll_aero_coeffs(tmp);
    EXPECT_GT(t.mach_count(),      0u);
    EXPECT_GT(t.alpha_count(),     0u);
    EXPECT_GT(t.def_roll_count(),  0u);
    EXPECT_EQ(t.cll.size(), t.cell_count());
    fs::remove(tmp);
}

TEST(RollAeroCoeffsLoader, IsDeterministicAcrossReloads) {
    const auto path = rocket("Qabthah1") / "roll_aero_coeffs.csv";
    auto a = load_roll_aero_coeffs(path);
    auto b = load_roll_aero_coeffs(path);
    EXPECT_EQ(a.mach_axis,         b.mach_axis);
    EXPECT_EQ(a.alpha_axis_deg,    b.alpha_axis_deg);
    EXPECT_EQ(a.def_roll_axis_deg, b.def_roll_axis_deg);
    EXPECT_EQ(a.cll,               b.cll);
}

TEST(RollAeroCoeffsLoader, RejectsMissingMachColumn) {
    const fs::path tmp =
        fs::temp_directory_path() / "jihad_test_rollaero_no_mach.csv";
    {
        std::ofstream o(tmp);
        o << "alpha_deg,def_roll,Cll_body\n"
          << "0.0,0.0,0.0\n"
          << "2.0,0.0,0.0\n";
    }
    EXPECT_THROW(load_roll_aero_coeffs(tmp), std::runtime_error);
    fs::remove(tmp);
}

TEST(RollAeroCoeffsLoader, RejectsMissingDefRollColumn) {
    const fs::path tmp =
        fs::temp_directory_path() / "jihad_test_rollaero_no_def.csv";
    {
        std::ofstream o(tmp);
        o << "Mach,alpha_deg,Cll_body\n"
          << "0.5,0.0,0.0\n"
          << "0.5,2.0,0.0\n";
    }
    EXPECT_THROW(load_roll_aero_coeffs(tmp), std::runtime_error);
    fs::remove(tmp);
}

TEST(RollAeroCoeffsLoader, RejectsMissingCllBody) {
    const fs::path tmp =
        fs::temp_directory_path() / "jihad_test_rollaero_no_cll.csv";
    {
        std::ofstream o(tmp);
        o << "Mach,alpha_deg,def_roll\n"
          << "0.5,0.0,0.0\n"
          << "0.5,0.0,5.0\n";
    }
    EXPECT_THROW(load_roll_aero_coeffs(tmp), std::runtime_error);
    fs::remove(tmp);
}

TEST(RollAeroCoeffsLoader, RejectsAmbiguousLegacyCllColumn) {
    const fs::path tmp =
        fs::temp_directory_path() / "jihad_test_rollaero_legacy_cll.csv";
    {
        std::ofstream o(tmp);
        o << "Mach,alpha_deg,def_roll,Cll\n"
          << "0.1,0.0,0.0,0.0\n"
          << "0.1,0.0,5.0,0.1\n"
          << "0.1,2.0,0.0,0.0\n"
          << "0.1,2.0,5.0,0.1\n"
          << "0.5,0.0,0.0,0.0\n"
          << "0.5,0.0,5.0,0.1\n"
          << "0.5,2.0,0.0,0.0\n"
          << "0.5,2.0,5.0,0.1\n";
    }
    EXPECT_THROW(load_roll_aero_coeffs(tmp), std::runtime_error);
    fs::remove(tmp);
}

TEST(RollAeroCoeffsLoader, RejectsNegativeMach) {
    const fs::path tmp =
        fs::temp_directory_path() / "jihad_test_rollaero_negmach.csv";
    {
        std::ofstream o(tmp);
        o << "Mach,alpha_deg,def_roll,Cll_body\n"
          << "-0.1,0.0,0.0,0.0\n"
          << "0.1,0.0,0.0,0.0\n";
    }
    EXPECT_THROW(load_roll_aero_coeffs(tmp), std::runtime_error);
    fs::remove(tmp);
}

TEST(RollAeroCoeffsLoader, RejectsIncomplete3dGrid) {
    // 2 × 2 × 2 = 8 cells; provide 7.
    const fs::path tmp =
        fs::temp_directory_path() / "jihad_test_rollaero_incomplete.csv";
    {
        std::ofstream o(tmp);
        o << "Mach,alpha_deg,def_roll,Cll_body\n"
          << "0.1,0.0,0.0,0.0\n"
          << "0.1,0.0,5.0,0.1\n"
          << "0.1,2.0,0.0,0.0\n"
          << "0.1,2.0,5.0,0.1\n"
          << "0.5,0.0,0.0,0.0\n"
          << "0.5,0.0,5.0,0.1\n"
          << "0.5,2.0,0.0,0.0\n";   // (0.5, 2.0, 5.0) missing
    }
    EXPECT_THROW(load_roll_aero_coeffs(tmp), std::runtime_error);
    fs::remove(tmp);
}

TEST(RollAeroCoeffsLoader, EveryCommittedRocketLoadsCleanly) {
    // Malformed/incomplete-grid rejection is covered by the temporary
    // fixture above; every committed live roll table must load cleanly.
    const fs::path rockets_dir = project_root() / "web" / "public" / "data" / "rocket_models";

    int loaded = 0;
    for (auto& p : fs::recursive_directory_iterator(rockets_dir)) {
        if (!p.is_regular_file()) continue;
        if (p.path().filename() != "roll_aero_coeffs.csv") continue;
        ASSERT_NO_THROW({
            auto t = load_roll_aero_coeffs(p.path());
            EXPECT_GE(t.cell_count(), 1u);
            EXPECT_EQ(t.cll.size(), t.cell_count());
        }) << "failed on " << p.path().string();
        ++loaded;
    }
    EXPECT_GE(loaded, 20)
        << "expected the catalog to contain >=20 loadable roll_aero_coeffs.csv files";
}
