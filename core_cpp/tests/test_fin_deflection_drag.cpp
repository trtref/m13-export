// SPDX-License-Identifier: Apache-2.0
// tests/test_fin_deflection_drag.cpp — Cover the per-fin drag-from-
// deflection table loader against the committed fleet catalog.
//
// @req SR-DSN-FLEET-FINDRAG-001 @req SR-DSN-FLEET-FINDRAG-002

#include "jihad/fleet/fin_deflection_drag.hpp"
#include "jihad/fleet/csv_table.hpp"

#include <gtest/gtest.h>

#include <algorithm>
#include <cstdlib>
#include <filesystem>
#include <fstream>

namespace {

namespace fs = std::filesystem;
using jihad::fleet::FinDeflectionDragTable;
using jihad::fleet::load_fin_deflection_drag;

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

TEST(FinDeflectionDragLoader, LoadsSaRDenseGrid) {
    // rocket_canard_single_Sa_r: 8 Mach × 7 delta = 56 cells.
    // First sorted row in file: (Mach=0.3, delta=0) → Cd_delta=0.
    auto t = load_fin_deflection_drag(
        rocket("rocket_canard_single_Sa_r") / "fin_deflection_drag.csv");
    EXPECT_EQ(t.mach_count(),  8u);
    EXPECT_EQ(t.delta_count(), 7u);
    EXPECT_EQ(t.cell_count(),  56u);

    EXPECT_DOUBLE_EQ(t.mach_axis.front(),       0.3);
    EXPECT_DOUBLE_EQ(t.delta_axis_deg.front(),  0.0);
    EXPECT_DOUBLE_EQ(t.cd_delta_at(0, 0),        0.0);

    EXPECT_TRUE(std::is_sorted(t.mach_axis.begin(),       t.mach_axis.end()));
    EXPECT_TRUE(std::is_sorted(t.delta_axis_deg.begin(),  t.delta_axis_deg.end()));
}

TEST(FinDeflectionDragLoader, AcceptsDefDegAlias) {
    const fs::path tmp =
        fs::temp_directory_path() / "jihad_test_findrag_def_deg.csv";
    {
        std::ofstream o(tmp);
        o << "Mach,def_deg,Cd_delta\n"
          << "0.3,0,0\n"
          << "0.3,2,0.01\n"
          << "0.5,0,0\n"
          << "0.5,2,0.02\n";
    }
    auto t = load_fin_deflection_drag(tmp);
    EXPECT_GT(t.mach_count(),  0u);
    EXPECT_GT(t.delta_count(), 0u);
    EXPECT_EQ(t.cd_delta.size(), t.cell_count());
    fs::remove(tmp);
}

TEST(FinDeflectionDragLoader, IsDeterministicAcrossReloads) {
    const auto path =
        rocket("rocket_canard_single_Sa_r") / "fin_deflection_drag.csv";
    auto a = load_fin_deflection_drag(path);
    auto b = load_fin_deflection_drag(path);
    EXPECT_EQ(a.mach_axis,      b.mach_axis);
    EXPECT_EQ(a.delta_axis_deg, b.delta_axis_deg);
    EXPECT_EQ(a.cd_delta,       b.cd_delta);
}

TEST(FinDeflectionDragLoader, RejectsMissingMachColumn) {
    const fs::path tmp =
        fs::temp_directory_path() / "jihad_test_findrag_no_mach.csv";
    {
        std::ofstream o(tmp);
        o << "delta_deg,Cd_delta\n"
          << "0.0,0.10\n"
          << "2.0,0.12\n";
    }
    EXPECT_THROW(load_fin_deflection_drag(tmp), std::runtime_error);
    fs::remove(tmp);
}

TEST(FinDeflectionDragLoader, RejectsMissingCdDelta) {
    const fs::path tmp =
        fs::temp_directory_path() / "jihad_test_findrag_no_cd.csv";
    {
        std::ofstream o(tmp);
        o << "Mach,delta_deg\n"
          << "0.5,0.0\n"
          << "0.5,2.0\n";
    }
    EXPECT_THROW(load_fin_deflection_drag(tmp), std::runtime_error);
    fs::remove(tmp);
}

TEST(FinDeflectionDragLoader, RejectsNegativeMach) {
    const fs::path tmp =
        fs::temp_directory_path() / "jihad_test_findrag_negmach.csv";
    {
        std::ofstream o(tmp);
        o << "Mach,delta_deg,Cd_delta\n"
          << "-0.1,0.0,0.10\n"
          << "0.1,0.0,0.10\n";
    }
    EXPECT_THROW(load_fin_deflection_drag(tmp), std::runtime_error);
    fs::remove(tmp);
}

TEST(FinDeflectionDragLoader, RejectsIncompleteGrid) {
    const fs::path tmp =
        fs::temp_directory_path() / "jihad_test_findrag_incomplete.csv";
    {
        std::ofstream o(tmp);
        o << "Mach,delta_deg,Cd_delta\n"
          << "0.1,0.0,0.10\n"
          << "0.1,2.0,0.12\n"
          << "0.5,0.0,0.10\n";   // (0.5, 2.0) missing
    }
    EXPECT_THROW(load_fin_deflection_drag(tmp), std::runtime_error);
    fs::remove(tmp);
}

TEST(FinDeflectionDragLoader, RejectsDuplicateCell) {
    const fs::path tmp =
        fs::temp_directory_path() / "jihad_test_findrag_dup.csv";
    {
        std::ofstream o(tmp);
        o << "Mach,delta_deg,Cd_delta\n"
          << "0.1,0.0,0.10\n"
          << "0.1,0.0,0.20\n";
    }
    EXPECT_THROW(load_fin_deflection_drag(tmp), std::runtime_error);
    fs::remove(tmp);
}

TEST(FinDeflectionDragLoader, EveryCommittedRocketLoadsCleanlyOrIsKnownSkip) {
    // This CSV is optional — most rockets compute fin drag from the
    // Cd-axis sweep in aero_coeffs.csv. Keep a floor so accidental
    // fleet-wide loss is visible without pinning retired vehicle ids.
    //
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
        if (p.path().filename() != "fin_deflection_drag.csv") continue;
        if (is_known_skip(p.path())) {
            EXPECT_THROW(load_fin_deflection_drag(p.path()), std::runtime_error)
                << "known-skip file " << p.path()
                << " should still fail with duplicate-cell error";
            ++skipped;
            continue;
        }
        ASSERT_NO_THROW({
            auto t = load_fin_deflection_drag(p.path());
            EXPECT_GE(t.cell_count(), 1u);
            EXPECT_EQ(t.cd_delta.size(), t.cell_count());
        }) << "failed on " << p.path().string();
        ++loaded;
    }
    EXPECT_GE(loaded, 4)
        << "expected the catalog to contain >=4 loadable fin_deflection_drag.csv files";
    EXPECT_EQ(skipped, 0)
        << "no committed fin_deflection_drag.csv should require a skip";
}
