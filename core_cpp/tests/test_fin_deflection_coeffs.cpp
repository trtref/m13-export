/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// tests/test_fin_deflection_coeffs.cpp — Cover the fin control-effectiveness
// table loader against the committed fleet catalog (2D + 3D variants).
//
// @req SR-DSN-FLEET-FINDEF-001 @req SR-DSN-FLEET-FINDEF-002

#include "jihad/fleet/fin_deflection_coeffs.hpp"
#include "jihad/fleet/csv_table.hpp"

#include <gtest/gtest.h>

#include <algorithm>
#include <cstdlib>
#include <filesystem>
#include <fstream>

namespace {

namespace fs = std::filesystem;
using jihad::fleet::FinDeflectionCoeffsTable;
using jihad::fleet::load_fin_deflection_coeffs;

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

TEST(FinDeflectionCoeffsLoader, Loads2dQabthah1) {
    // Qabthah1 ships 2D Mach × delta: 10 Mach × 11 delta = 110 cells.
    // First sorted row in file: (Mach=0.1, delta=0) → Cnd=0, Cmd=0.
    auto t = load_fin_deflection_coeffs(
        rocket("Qabthah1") / "fin_deflection_coeffs.csv");
    EXPECT_FALSE(t.is_3d);
    EXPECT_EQ(t.mach_count(),  10u);
    EXPECT_EQ(t.delta_count(), 11u);
    EXPECT_EQ(t.alpha_count(),  0u);  // empty for 2D
    EXPECT_EQ(t.cell_count(),   110u);

    EXPECT_DOUBLE_EQ(t.mach_axis.front(),       0.1);
    EXPECT_DOUBLE_EQ(t.delta_axis_deg.front(),  0.0);
    EXPECT_DOUBLE_EQ(t.cn_delta[t.index_2d(0, 0)], 0.0);
    EXPECT_DOUBLE_EQ(t.cm_delta[t.index_2d(0, 0)], 0.0);

    EXPECT_TRUE(std::is_sorted(t.mach_axis.begin(),       t.mach_axis.end()));
    EXPECT_TRUE(std::is_sorted(t.delta_axis_deg.begin(),  t.delta_axis_deg.end()));
}

TEST(FinDeflectionCoeffsLoader, Loads2dAim9LiteWithNegativeDeltas) {
    // aim9_lite: 8 Mach × 7 delta with deltas spanning [-20, +20]. First
    // sorted row: (Mach=0.1, delta=-20) → Cnd=-0.8, Cmd=1.2.
    auto t = load_fin_deflection_coeffs(
        rocket("aim9_lite") / "fin_deflection_coeffs.csv");
    EXPECT_FALSE(t.is_3d);
    EXPECT_EQ(t.mach_count(),  8u);
    EXPECT_EQ(t.delta_count(), 7u);
    EXPECT_EQ(t.cell_count(),   56u);

    EXPECT_DOUBLE_EQ(t.mach_axis.front(),       0.1);
    EXPECT_DOUBLE_EQ(t.delta_axis_deg.front(), -20.0);
    EXPECT_DOUBLE_EQ(t.cn_delta[t.index_2d(0, 0)], -0.8);
    EXPECT_DOUBLE_EQ(t.cm_delta[t.index_2d(0, 0)],  1.2);
}

TEST(FinDeflectionCoeffsLoader, Loads3dPh2Warhead) {
    // rocket_canard_warhead_ph2_n/stages/warhead ships dense 3D:
    //   Mach × alpha × delta with header CN_d/CM_d aliases.
    auto t = load_fin_deflection_coeffs(
        rocket("rocket_canard_warhead_ph2_n") / "stages" / "warhead" /
        "fin_deflection_coeffs.csv");
    EXPECT_TRUE(t.is_3d);
    EXPECT_GT(t.mach_count(),  0u);
    EXPECT_GT(t.alpha_count(), 0u);
    EXPECT_GT(t.delta_count(), 0u);
    EXPECT_EQ(t.cell_count(), t.mach_count() * t.alpha_count() * t.delta_count());

    EXPECT_TRUE(std::is_sorted(t.mach_axis.begin(),       t.mach_axis.end()));
    EXPECT_TRUE(std::is_sorted(t.alpha_axis_deg.begin(),  t.alpha_axis_deg.end()));
    EXPECT_TRUE(std::is_sorted(t.delta_axis_deg.begin(),  t.delta_axis_deg.end()));
}

TEST(FinDeflectionCoeffsLoader, CollapsesDegenerateAlphaAxis) {
    // R3.13b Session 3C — degenerate-axis collapse remains covered by
    // an isolated fixture instead of depending on a particular catalog entry.
    // @req SR-DSN-FLEET-FINDEF-DEGEN-001.
    const fs::path tmp =
        fs::temp_directory_path() / "jihad_test_fin_degenerate_alpha.csv";
    {
        std::ofstream o(tmp);
        o << "Mach,alpha_deg,def_deg,Cn_d,Cm_d,Cl_d,CH_d\n"
          << "0.3,0,0,0,0,0,0\n"
          << "0.3,0,20,-0.97608,4.436462,-0.1,-0.01\n"
          << "0.5,0,0,0,0,0,0\n"
          << "0.5,0,20,-1.1,4.8,-0.2,-0.02\n";
    }
    auto t = load_fin_deflection_coeffs(tmp);

    // Collapsed → 2D presentation.
    EXPECT_FALSE(t.is_3d);
    EXPECT_EQ(t.alpha_count(), 0u) << "alpha axis must be cleared post-collapse";
    EXPECT_EQ(t.mach_count(),  2u);
    EXPECT_EQ(t.delta_count(), 2u);
    EXPECT_EQ(t.cell_count(),  4u);
    EXPECT_EQ(t.cn_delta.size(), 4u);
    EXPECT_EQ(t.cm_delta.size(), 4u);

    // Sorted axes.
    EXPECT_TRUE(std::is_sorted(t.mach_axis.begin(),      t.mach_axis.end()));
    EXPECT_TRUE(std::is_sorted(t.delta_axis_deg.begin(), t.delta_axis_deg.end()));

    // Spot-check first row from CSV: (Mach=0.3, alpha=0, def=0) → 0.
    // Last delta row at Mach=0.3 in the CSV: (Mach=0.3, alpha=0, def=20)
    // → Cn_d=-0.97608, Cm_d=4.436462.
    EXPECT_DOUBLE_EQ(t.cn_delta[t.index_2d(0, 0)], 0.0);
    EXPECT_DOUBLE_EQ(t.cm_delta[t.index_2d(0, 0)], 0.0);
    EXPECT_DOUBLE_EQ(t.cn_delta[t.index_2d(0, 1)], -0.97608);
    EXPECT_DOUBLE_EQ(t.cm_delta[t.index_2d(0, 1)],  4.436462);
    fs::remove(tmp);
}

TEST(FinDeflectionCoeffsLoader, IsDeterministicAcrossReloads) {
    const auto path = rocket("Qabthah1") / "fin_deflection_coeffs.csv";
    auto a = load_fin_deflection_coeffs(path);
    auto b = load_fin_deflection_coeffs(path);
    EXPECT_EQ(a.is_3d,            b.is_3d);
    EXPECT_EQ(a.mach_axis,        b.mach_axis);
    EXPECT_EQ(a.alpha_axis_deg,   b.alpha_axis_deg);
    EXPECT_EQ(a.delta_axis_deg,   b.delta_axis_deg);
    EXPECT_EQ(a.cn_delta,         b.cn_delta);
    EXPECT_EQ(a.cm_delta,         b.cm_delta);
}

TEST(FinDeflectionCoeffsLoader, RejectsMissingMachColumn) {
    const fs::path tmp =
        fs::temp_directory_path() / "jihad_test_findef_no_mach.csv";
    {
        std::ofstream o(tmp);
        o << "delta_deg,Cnd,Cmd\n"
          << "0.0,0.1,-0.5\n"
          << "2.0,0.2,-1.0\n";
    }
    EXPECT_THROW(load_fin_deflection_coeffs(tmp), std::runtime_error);
    fs::remove(tmp);
}

TEST(FinDeflectionCoeffsLoader, RejectsMissingCnColumn) {
    const fs::path tmp =
        fs::temp_directory_path() / "jihad_test_findef_no_cn.csv";
    {
        std::ofstream o(tmp);
        o << "Mach,delta_deg,Cmd\n"
          << "0.5,0.0,-0.5\n"
          << "0.5,2.0,-1.0\n";
    }
    EXPECT_THROW(load_fin_deflection_coeffs(tmp), std::runtime_error);
    fs::remove(tmp);
}

TEST(FinDeflectionCoeffsLoader, RejectsAlphaOnlyForm) {
    // Mach × alpha (per-radian-derivative) format is unsupported,
    // matching `aerodynamics.py:984` AeroDataError. Keep the malformed
    // input local so a healthy catalog entity is not assigned this defect.
    const fs::path tmp =
        fs::temp_directory_path() / "jihad_test_findef_alpha_only.csv";
    {
        std::ofstream o(tmp);
        o << "Mach,alpha_deg,CNd,CMd\n"
          << "0.3,0.0,0.0,0.0\n"
          << "0.3,2.0,0.1,-0.3\n";
    }
    EXPECT_THROW(load_fin_deflection_coeffs(tmp), std::runtime_error);
    fs::remove(tmp);
}

TEST(FinDeflectionCoeffsLoader, RejectsNegativeMach) {
    const fs::path tmp =
        fs::temp_directory_path() / "jihad_test_findef_negmach.csv";
    {
        std::ofstream o(tmp);
        o << "Mach,delta_deg,Cnd,Cmd\n"
          << "-0.1,0.0,0.0,0.0\n"
          << "0.1,0.0,0.1,-0.5\n";
    }
    EXPECT_THROW(load_fin_deflection_coeffs(tmp), std::runtime_error);
    fs::remove(tmp);
}

TEST(FinDeflectionCoeffsLoader, RejectsIncomplete2dGrid) {
    // 2 Mach × 2 delta → 4 cells; provide only 3.
    const fs::path tmp =
        fs::temp_directory_path() / "jihad_test_findef_incomplete.csv";
    {
        std::ofstream o(tmp);
        o << "Mach,delta_deg,Cnd,Cmd\n"
          << "0.1,0.0,0.0,0.0\n"
          << "0.1,2.0,0.1,-0.5\n"
          << "0.5,0.0,0.0,0.0\n";   // (0.5, 2.0) missing
    }
    EXPECT_THROW(load_fin_deflection_coeffs(tmp), std::runtime_error);
    fs::remove(tmp);
}

TEST(FinDeflectionCoeffsLoader, RejectsDuplicateCell2d) {
    const fs::path tmp =
        fs::temp_directory_path() / "jihad_test_findef_dup.csv";
    {
        std::ofstream o(tmp);
        o << "Mach,delta_deg,Cnd,Cmd\n"
          << "0.1,0.0,0.0,0.0\n"
          << "0.1,0.0,0.5,0.0\n";    // duplicate (0.1, 0.0)
    }
    EXPECT_THROW(load_fin_deflection_coeffs(tmp), std::runtime_error);
    fs::remove(tmp);
}

TEST(FinDeflectionCoeffsLoader, AcceptsDeltaAlias_def_pitch) {
    const fs::path tmp =
        fs::temp_directory_path() / "jihad_test_findef_def_pitch.csv";
    {
        std::ofstream o(tmp);
        o << "Mach,alpha_deg,def_pitch,Cnd,Cmd\n"
          << "0.1,-2.0,-4.0,-0.1,0.2\n"
          << "0.1,-2.0,4.0,0.1,-0.2\n"
          << "0.1,2.0,-4.0,-0.1,0.2\n"
          << "0.1,2.0,4.0,0.1,-0.2\n"
          << "0.5,-2.0,-4.0,-0.2,0.4\n"
          << "0.5,-2.0,4.0,0.2,-0.4\n"
          << "0.5,2.0,-4.0,-0.2,0.4\n"
          << "0.5,2.0,4.0,0.2,-0.4\n";
    }
    auto t = load_fin_deflection_coeffs(tmp);
    EXPECT_TRUE(t.is_3d);
    EXPECT_EQ(t.delta_count(), 2u);
    fs::remove(tmp);
}

TEST(FinDeflectionCoeffsLoader, EveryCommittedRocketLoadsCleanly) {
    // Catalog status as of F-AERO-3 closure (J-R-AERO-3, 2026-06-02):
    //   * dense 2D Mach × delta files          → load OK (5 NEW from F-AERO-3:
    //                                            exocet_mm40, aim120_amraam,
    //                                            patriot_pac3, rocket_canard_
    //                                            warhead_ZO, rocket_canard_
    //                                            single_ba_s — see
    //                                            MOCK_DEBT::aero-csv-synthetic-9-rockets)
    //   * dense 3D Mach × alpha × delta files  → load OK
    //   * malformed input coverage lives in explicit temporary fixtures
    //
    // F-AERO-3 removed `rocket_canard_single_ba_s/fin_deflection_coeffs.csv`
    // from the known-skip list — the broken alpha-only file was replaced
    // with a synthetic 2-D table (Rule #13 — no more silent default-
    // fallback). The original is preserved as
    // `rocket_canard_single_ba_s/fin_deflection_coeffs_alpha_only_backup.csv`
    // (the filename does NOT match `fin_deflection_coeffs.csv` so the
    // recursive_directory_iterator below ignores it).
    //
    const fs::path rockets_dir = project_root() / "web" / "public" / "data" / "rocket_models";

    int loaded = 0;
    for (auto& p : fs::recursive_directory_iterator(rockets_dir)) {
        if (!p.is_regular_file()) continue;
        if (p.path().filename() != "fin_deflection_coeffs.csv") continue;
        ASSERT_NO_THROW({
            auto t = load_fin_deflection_coeffs(p.path());
            EXPECT_GE(t.cell_count(), 1u);
            EXPECT_EQ(t.cn_delta.size(), t.cell_count());
            EXPECT_EQ(t.cm_delta.size(), t.cell_count());
            if (t.is_3d) {
                EXPECT_GT(t.alpha_count(), 0u);
            } else {
                EXPECT_EQ(t.alpha_count(), 0u);
            }
        }) << "failed on " << p.path().string();
        ++loaded;
    }
    // F-AERO-3 closure (J-R-AERO-3, 2026-06-02): loadable count rose by
    // 5 (3 cruise/SAM cards that previously had NO fin file at all + 1
    // ZO + 1 ba_s replacement).
    EXPECT_GE(loaded, 23)
        << "expected the catalog to contain >=23 loadable fin_deflection_coeffs.csv files "
           "(+5 from F-AERO-3 synthetic regeneration)";
}
