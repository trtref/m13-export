// SPDX-License-Identifier: Apache-2.0
// tests/test_aero_coeffs.cpp — Cover the (Mach × alpha) aero coefficient
// grid loader against the committed fleet + migrated_v1 catalogs.
//
// @req SR-DSN-FLEET-AERO-001 @req SR-DSN-FLEET-AERO-002

#include "jihad/fleet/aero_coeffs.hpp"
#include "jihad/fleet/csv_table.hpp"

#include <gtest/gtest.h>

#include <algorithm>
#include <cstdlib>
#include <filesystem>
#include <fstream>

namespace {

namespace fs = std::filesystem;
using jihad::fleet::AeroCoeffsTable;
using jihad::fleet::load_aero_coeffs;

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

TEST(AeroCoeffsLoader, LoadsAim9LiteSyntheticGrid) {
    // aim9_lite advertised: mach=8 alpha=6 rows=48 (verified at session start).
    auto t = load_aero_coeffs(rocket("aim9_lite") / "aero_coeffs.csv");
    EXPECT_EQ(t.mach_count(),  8u);
    EXPECT_EQ(t.alpha_count(), 6u);
    EXPECT_EQ(t.cell_count(),  48u);

    // First sample from the file: 0.1, 0.0, 0.220055, 0.0, -0.0
    // → grid cell (i_mach=0, i_alpha=0).
    EXPECT_DOUBLE_EQ(t.mach_axis.front(),       0.1);
    EXPECT_DOUBLE_EQ(t.alpha_axis_deg.front(),  0.0);
    EXPECT_DOUBLE_EQ(t.cd_at(0, 0),             0.220055);
    EXPECT_DOUBLE_EQ(t.cn_at(0, 0),             0.0);
    EXPECT_DOUBLE_EQ(t.cm_at(0, 0),            -0.0);

    // Second row: 0.1, 2.0, 0.230055, 0.2086, -0.1495.
    EXPECT_DOUBLE_EQ(t.alpha_axis_deg[1],       2.0);
    EXPECT_DOUBLE_EQ(t.cd_at(0, 1),             0.230055);
    EXPECT_DOUBLE_EQ(t.cn_at(0, 1),             0.2086);
    EXPECT_DOUBLE_EQ(t.cm_at(0, 1),            -0.1495);

    // Axes must be sorted.
    EXPECT_TRUE(std::is_sorted(t.mach_axis.begin(),      t.mach_axis.end()));
    EXPECT_TRUE(std::is_sorted(t.alpha_axis_deg.begin(), t.alpha_axis_deg.end()));
}

TEST(AeroCoeffsLoader, LoadsQabthah1MigratedV1Grid) {
    // Qabthah1 advertised: mach=10 alpha=11 rows=110.
    auto t = load_aero_coeffs(rocket("Qabthah1") / "aero_coeffs.csv");
    EXPECT_EQ(t.mach_count(),  10u);
    EXPECT_EQ(t.alpha_count(), 11u);
    EXPECT_EQ(t.cell_count(),  110u);

    // First row in file: 0.1, 0, 0.228, 0, 0
    EXPECT_DOUBLE_EQ(t.mach_axis.front(),     0.1);
    EXPECT_DOUBLE_EQ(t.alpha_axis_deg.front(), 0.0);
    EXPECT_DOUBLE_EQ(t.cd_at(0, 0),            0.228);
    EXPECT_DOUBLE_EQ(t.cn_at(0, 0),            0.0);
    EXPECT_DOUBLE_EQ(t.cm_at(0, 0),            0.0);
}

TEST(AeroCoeffsLoader, PreservesSignedAlphaRowsFromCatalog) {
    const auto path =
        rocket("rocket_canard_single_ba_s") / "aero_coeffs.csv";
    const auto t = load_aero_coeffs(path);

    const auto mach_it = std::find(t.mach_axis.begin(), t.mach_axis.end(), 0.8);
    const auto neg_it = std::find(
        t.alpha_axis_deg.begin(), t.alpha_axis_deg.end(), -20.0);
    const auto pos_it = std::find(
        t.alpha_axis_deg.begin(), t.alpha_axis_deg.end(), 20.0);
    ASSERT_NE(mach_it, t.mach_axis.end());
    ASSERT_NE(neg_it, t.alpha_axis_deg.end());
    ASSERT_NE(pos_it, t.alpha_axis_deg.end());

    const auto mi = static_cast<std::size_t>(mach_it - t.mach_axis.begin());
    const auto ni = static_cast<std::size_t>(neg_it - t.alpha_axis_deg.begin());
    const auto pi = static_cast<std::size_t>(pos_it - t.alpha_axis_deg.begin());
    EXPECT_DOUBLE_EQ(t.cn_at(mi, ni), -5.15679);
    EXPECT_DOUBLE_EQ(t.cn_at(mi, pi), 5.15679);
    EXPECT_DOUBLE_EQ(t.cm_at(mi, ni), -19.69147);
    EXPECT_DOUBLE_EQ(t.cm_at(mi, pi), -19.69147);
}

TEST(AeroCoeffsLoader, IsDeterministicAcrossReloads) {
    const auto path = rocket("Qabthah1") / "aero_coeffs.csv";
    auto a = load_aero_coeffs(path);
    auto b = load_aero_coeffs(path);
    EXPECT_EQ(a.mach_axis,      b.mach_axis);
    EXPECT_EQ(a.alpha_axis_deg, b.alpha_axis_deg);
    EXPECT_EQ(a.cd, b.cd);
    EXPECT_EQ(a.cn, b.cn);
    EXPECT_EQ(a.cm, b.cm);
}

TEST(AeroCoeffsLoader, RejectsMissingMachColumn) {
    const fs::path tmp = fs::temp_directory_path() / "jihad_test_aero_no_mach.csv";
    {
        std::ofstream o(tmp);
        o << "alpha_deg,Cd,Cn,Cm\n"
          << "0.0,0.2,0.0,0.0\n"
          << "2.0,0.3,0.2,-0.1\n";
    }
    EXPECT_THROW(load_aero_coeffs(tmp), std::runtime_error);
    fs::remove(tmp);
}

TEST(AeroCoeffsLoader, RejectsMissingCdAndCa) {
    const fs::path tmp = fs::temp_directory_path() / "jihad_test_aero_no_cd.csv";
    {
        std::ofstream o(tmp);
        o << "Mach,alpha_deg,Cn,Cm\n"
          << "0.5,0.0,0.0,0.0\n"
          << "0.5,2.0,0.2,-0.1\n";
    }
    EXPECT_THROW(load_aero_coeffs(tmp), std::runtime_error);
    fs::remove(tmp);
}

TEST(AeroCoeffsLoader, PrefersCaOverCdWhenBothPresent) {
    // ``rocket_data_loader.py`` resolves Ca/CA/ca before Cd/CD/cd. We
    // verify the C++ loader matches this preference when both columns
    // exist in the same file.
    const fs::path tmp = fs::temp_directory_path() / "jihad_test_aero_ca_pref.csv";
    {
        std::ofstream o(tmp);
        o << "Mach,alpha_deg,Cd,Ca,Cn,Cm\n"
          << "0.5,0.0,9.99,0.20,0.0,0.0\n"
          << "0.5,2.0,9.99,0.30,0.2,-0.1\n";
    }
    auto t = load_aero_coeffs(tmp);
    EXPECT_DOUBLE_EQ(t.cd_at(0, 0), 0.20);  // Ca wins, not Cd
    EXPECT_DOUBLE_EQ(t.cd_at(0, 1), 0.30);
    fs::remove(tmp);
}

TEST(AeroCoeffsLoader, RejectsNegativeMach) {
    const fs::path tmp = fs::temp_directory_path() / "jihad_test_aero_negmach.csv";
    {
        std::ofstream o(tmp);
        o << "Mach,alpha_deg,Cd,Cn,Cm\n"
          << "-0.1,0.0,0.2,0.0,0.0\n"
          << "0.1,0.0,0.2,0.0,0.0\n";
    }
    EXPECT_THROW(load_aero_coeffs(tmp), std::runtime_error);
    fs::remove(tmp);
}

TEST(AeroCoeffsLoader, RejectsIncompleteGrid) {
    // 2 Mach × 2 alpha → 4 cells; provide only 3.
    const fs::path tmp = fs::temp_directory_path() / "jihad_test_aero_incomplete.csv";
    {
        std::ofstream o(tmp);
        o << "Mach,alpha_deg,Cd,Cn,Cm\n"
          << "0.1,0.0,0.2,0.0,0.0\n"
          << "0.1,2.0,0.3,0.2,-0.1\n"
          << "0.5,0.0,0.25,0.0,0.0\n";   // (0.5, 2.0) missing
    }
    EXPECT_THROW(load_aero_coeffs(tmp), std::runtime_error);
    fs::remove(tmp);
}

TEST(AeroCoeffsLoader, RejectsDuplicateCell) {
    const fs::path tmp = fs::temp_directory_path() / "jihad_test_aero_dup.csv";
    {
        std::ofstream o(tmp);
        o << "Mach,alpha_deg,Cd,Cn,Cm\n"
          << "0.1,0.0,0.2,0.0,0.0\n"
          << "0.1,0.0,0.3,0.0,0.0\n";    // duplicate (0.1, 0.0)
    }
    EXPECT_THROW(load_aero_coeffs(tmp), std::runtime_error);
    fs::remove(tmp);
}

TEST(AeroCoeffsLoader, EveryCommittedRocketLoadsCleanly) {
    // Two multi-stage CSVs in the catalog ship as scattered (Mach,
    // alpha) samples rather than dense grids (per the Python scan run
    // at session start):
    //   * rocket_canard_warhead_ZO_n/stages/warhead     (98 / 104 cells)
    //   * rocket_canard_warhead_ph2_n/stages/warhead   (215 / 216 cells)
    //
    // These describe post-separation / off-design envelopes and are
    // outside the R3.13 first-pass scope (the fleet_v2 goldens never
    // exercise them). A scattered-sample loader is a later session —
    // for now we skip them by path so the dense-grid smoke test still
    // exercises every other rocket.
    const fs::path rockets_dir = project_root() / "web" / "public" / "data" / "rocket_models";
    const std::vector<std::string> known_scatter_stems = {
        "rocket_canard_warhead_ZO_n/stages/warhead",
        "rocket_canard_warhead_ph2_n/stages/warhead",
    };
    auto is_known_scatter = [&](const fs::path& p) {
        const std::string s = p.string();
        for (const auto& sub : known_scatter_stems) {
            if (s.find(sub) != std::string::npos) return true;
        }
        return false;
    };

    int loaded = 0;
    int skipped = 0;
    for (auto& p : fs::recursive_directory_iterator(rockets_dir)) {
        if (!p.is_regular_file()) continue;
        if (p.path().filename() != "aero_coeffs.csv") continue;
        if (is_known_scatter(p.path())) {
            // Sanity: confirm the loader rejects with a useful error.
            EXPECT_THROW(load_aero_coeffs(p.path()), std::runtime_error)
                << "scatter file " << p.path()
                << " should still fail with grid-incomplete error";
            ++skipped;
            continue;
        }
        ASSERT_NO_THROW({
            auto t = load_aero_coeffs(p.path());
            EXPECT_GE(t.cell_count(), 1u);
            EXPECT_EQ(t.cd.size(), t.cell_count());
            EXPECT_EQ(t.cn.size(), t.cell_count());
            EXPECT_EQ(t.cm.size(), t.cell_count());
        }) << "failed on " << p.path().string();
        ++loaded;
    }
    EXPECT_GT(loaded, 15)
        << "expected the catalog to contain >15 dense aero_coeffs.csv files";
    EXPECT_EQ(skipped, 2)
        << "expected exactly 2 known scatter files in the catalog";
}
