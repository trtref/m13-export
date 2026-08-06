// SPDX-License-Identifier: Apache-2.0
// tests/test_damping_coeffs.cpp — Cover the body damping derivative
// table loader against the committed fleet catalog.
//
// @req SR-DSN-FLEET-DAMPING-001 @req SR-DSN-FLEET-DAMPING-002

#include "jihad/fleet/damping_coeffs.hpp"
#include "jihad/fleet/csv_table.hpp"

#include <gtest/gtest.h>

#include <algorithm>
#include <cstdlib>
#include <filesystem>
#include <fstream>

namespace {

namespace fs = std::filesystem;
using jihad::fleet::DampingCoeffsTable;
using jihad::fleet::load_damping_coeffs;

fs::path project_root() {
    if (const char* env = std::getenv("JIHAD_PROJECT_ROOT")) {
        return fs::path(env);
    }
    return fs::current_path() / "../..";
}

fs::path rocket(const std::string& id) {
    return fs::canonical(project_root() / "web" / "public" / "data" /
                         "rocket_models" / id);
}

}  // namespace

TEST(DampingCoeffsLoader, LoadsAim9LiteDenseGrid) {
    // aim9_lite advertises mach=8 alpha=6 → 48 cells (header + 48 data lines).
    auto t = load_damping_coeffs(rocket("aim9_lite") / "damping_coeffs.csv");
    EXPECT_EQ(t.mach_count(),  8u);
    EXPECT_EQ(t.alpha_count(), 6u);
    EXPECT_EQ(t.cell_count(),  48u);

    // First row in file: 0.1, 0.0, -7.96, -7.96, -0.44775.
    EXPECT_DOUBLE_EQ(t.mach_axis.front(),       0.1);
    EXPECT_DOUBLE_EQ(t.alpha_axis_deg.front(),  0.0);
    EXPECT_DOUBLE_EQ(t.cmq_at(0, 0),           -7.96);
    EXPECT_DOUBLE_EQ(t.cnq_at(0, 0),           -7.96);
    EXPECT_DOUBLE_EQ(t.clp_at(0, 0),           -0.44775);

    // Optional columns absent in this file → empty optionals.
    EXPECT_FALSE(t.has_clnr());
    EXPECT_FALSE(t.has_cyr());

    // Axes must be sorted.
    EXPECT_TRUE(std::is_sorted(t.mach_axis.begin(),       t.mach_axis.end()));
    EXPECT_TRUE(std::is_sorted(t.alpha_axis_deg.begin(),  t.alpha_axis_deg.end()));
}

TEST(DampingCoeffsLoader, LoadsQabthah1DenseGrid) {
    // Qabthah1 advertises mach=10 alpha=11 → 110 cells.
    auto t = load_damping_coeffs(rocket("Qabthah1") / "damping_coeffs.csv");
    EXPECT_EQ(t.mach_count(),  10u);
    EXPECT_EQ(t.alpha_count(), 11u);
    EXPECT_EQ(t.cell_count(),  110u);

    // First row in file: 0.1, 0, -2.378, 0.899, -0.277.
    EXPECT_DOUBLE_EQ(t.mach_axis.front(),     0.1);
    EXPECT_DOUBLE_EQ(t.alpha_axis_deg.front(), 0.0);
    EXPECT_DOUBLE_EQ(t.cmq_at(0, 0),         -2.378);
    EXPECT_DOUBLE_EQ(t.cnq_at(0, 0),          0.899);
    EXPECT_DOUBLE_EQ(t.clp_at(0, 0),         -0.277);

    EXPECT_FALSE(t.has_clnr());
    EXPECT_FALSE(t.has_cyr());
}

TEST(DampingCoeffsLoader, LoadsClnrAndCyrWhenPresent) {
    // rocket_canard_single_Sa_r ships with the 7-col modern format:
    //   Mach,alpha_deg,Cmq,Cnq,Clp,Clnr,Cyr
    // First row: 0.3, 0.0, -28.446, 0.0, -0.082, -28.446, 0.0.
    auto t = load_damping_coeffs(
        rocket("rocket_canard_single_Sa_r") / "damping_coeffs.csv");

    EXPECT_GT(t.mach_count(),  0u);
    EXPECT_GT(t.alpha_count(), 0u);
    EXPECT_TRUE(t.has_clnr());
    EXPECT_TRUE(t.has_cyr());

    // Axes are sorted ascending → first axis cells correspond to
    // (Mach=0.3, alpha=0.0). Verify against the source row.
    EXPECT_DOUBLE_EQ(t.mach_axis.front(),       0.3);
    EXPECT_DOUBLE_EQ(t.alpha_axis_deg.front(),   0.0);
    EXPECT_DOUBLE_EQ(t.cmq_at(0, 0),           -28.446);
    EXPECT_DOUBLE_EQ(t.cnq_at(0, 0),             0.0);
    EXPECT_DOUBLE_EQ(t.clp_at(0, 0),            -0.082);
    EXPECT_DOUBLE_EQ((*t.clnr_opt)[t.index(0, 0)], -28.446);
    EXPECT_DOUBLE_EQ((*t.cyr_opt) [t.index(0, 0)],   0.0);

    // Optional buffer sizes match the dense grid.
    EXPECT_EQ(t.clnr_opt->size(), t.cell_count());
    EXPECT_EQ(t.cyr_opt->size(),  t.cell_count());
}

TEST(DampingCoeffsLoader, IsDeterministicAcrossReloads) {
    const auto path = rocket("Qabthah1") / "damping_coeffs.csv";
    auto a = load_damping_coeffs(path);
    auto b = load_damping_coeffs(path);
    EXPECT_EQ(a.mach_axis,      b.mach_axis);
    EXPECT_EQ(a.alpha_axis_deg, b.alpha_axis_deg);
    EXPECT_EQ(a.cmq, b.cmq);
    EXPECT_EQ(a.cnq, b.cnq);
    EXPECT_EQ(a.clp, b.clp);
    EXPECT_EQ(a.has_clnr(), b.has_clnr());
    EXPECT_EQ(a.has_cyr(),  b.has_cyr());
}

TEST(DampingCoeffsLoader, RejectsMissingMachColumn) {
    const fs::path tmp = fs::temp_directory_path() / "jihad_test_damp_no_mach.csv";
    {
        std::ofstream o(tmp);
        o << "alpha_deg,Cmq,Cnq,Clp\n"
          << "0.0,-5.0,-5.0,-0.3\n"
          << "2.0,-5.1,-5.1,-0.3\n";
    }
    EXPECT_THROW(load_damping_coeffs(tmp), std::runtime_error);
    fs::remove(tmp);
}

TEST(DampingCoeffsLoader, RejectsMissingCmq) {
    const fs::path tmp = fs::temp_directory_path() / "jihad_test_damp_no_cmq.csv";
    {
        std::ofstream o(tmp);
        o << "Mach,alpha_deg,Cnq,Clp\n"
          << "0.5,0.0,-5.0,-0.3\n"
          << "0.5,2.0,-5.1,-0.3\n";
    }
    EXPECT_THROW(load_damping_coeffs(tmp), std::runtime_error);
    fs::remove(tmp);
}

TEST(DampingCoeffsLoader, RejectsNegativeMach) {
    const fs::path tmp = fs::temp_directory_path() / "jihad_test_damp_negmach.csv";
    {
        std::ofstream o(tmp);
        o << "Mach,alpha_deg,Cmq,Cnq,Clp\n"
          << "-0.1,0.0,-5.0,-5.0,-0.3\n"
          << "0.1,0.0,-5.0,-5.0,-0.3\n";
    }
    EXPECT_THROW(load_damping_coeffs(tmp), std::runtime_error);
    fs::remove(tmp);
}

TEST(DampingCoeffsLoader, RejectsIncompleteGrid) {
    // 2 Mach × 2 alpha → 4 cells; provide only 3.
    const fs::path tmp = fs::temp_directory_path() / "jihad_test_damp_incomplete.csv";
    {
        std::ofstream o(tmp);
        o << "Mach,alpha_deg,Cmq,Cnq,Clp\n"
          << "0.1,0.0,-5.0,-5.0,-0.3\n"
          << "0.1,2.0,-5.1,-5.1,-0.3\n"
          << "0.5,0.0,-5.2,-5.2,-0.3\n";   // (0.5, 2.0) missing
    }
    EXPECT_THROW(load_damping_coeffs(tmp), std::runtime_error);
    fs::remove(tmp);
}

TEST(DampingCoeffsLoader, RejectsDuplicateCell) {
    const fs::path tmp = fs::temp_directory_path() / "jihad_test_damp_dup.csv";
    {
        std::ofstream o(tmp);
        o << "Mach,alpha_deg,Cmq,Cnq,Clp\n"
          << "0.1,0.0,-5.0,-5.0,-0.3\n"
          << "0.1,0.0,-5.5,-5.5,-0.3\n";    // duplicate (0.1, 0.0)
    }
    EXPECT_THROW(load_damping_coeffs(tmp), std::runtime_error);
    fs::remove(tmp);
}

TEST(DampingCoeffsLoader, RejectsNonFiniteCoefficient) {
    const fs::path tmp = fs::temp_directory_path() / "jihad_test_damp_nan.csv";
    {
        std::ofstream o(tmp);
        o << "Mach,alpha_deg,Cmq,Cnq,Clp\n"
          << "0.1,0.0,nan,-5.0,-0.3\n"
          << "0.1,2.0,-5.0,-5.0,-0.3\n";
    }
    EXPECT_THROW(load_damping_coeffs(tmp), std::runtime_error);
    fs::remove(tmp);
}

TEST(DampingCoeffsLoader, EveryCommittedRocketLoadsCleanly) {
    // Smoke test over every damping_coeffs.csv in the catalog
    // (single-stage in web/public/data/rocket_models/<id>/ + multi-stage
    // under web/public/data/rocket_models/<id>/stages/<stage>/). At
    // R3.13b session 1A start every committed file is dense and
    // well-formed; if a future rocket ships a scatter file, list it
    // explicitly here mirroring the
    // AeroCoeffsLoader.EveryCommittedRocketLoadsCleanly pattern.
    const fs::path rockets_dir =
        project_root() / "web" / "public" / "data" / "rocket_models";

    int loaded = 0;
    for (auto& p : fs::recursive_directory_iterator(rockets_dir)) {
        if (!p.is_regular_file()) continue;
        if (p.path().filename() != "damping_coeffs.csv") continue;
        ASSERT_NO_THROW({
            auto t = load_damping_coeffs(p.path());
            EXPECT_GE(t.cell_count(), 1u);
            EXPECT_EQ(t.cmq.size(), t.cell_count());
            EXPECT_EQ(t.cnq.size(), t.cell_count());
            EXPECT_EQ(t.clp.size(), t.cell_count());
            if (t.has_clnr()) {
                EXPECT_EQ(t.clnr_opt->size(), t.cell_count());
            }
            if (t.has_cyr()) {
                EXPECT_EQ(t.cyr_opt->size(),  t.cell_count());
            }
        }) << "failed on " << p.path().string();
        ++loaded;
    }
    EXPECT_GE(loaded, 25)
        << "expected the catalog to contain >=25 damping_coeffs.csv files "
           "(single-stage + multi-stage combined)";
}
