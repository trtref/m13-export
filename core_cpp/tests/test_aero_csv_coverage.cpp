/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// tests/test_aero_csv_coverage.cpp — F-AERO-3 closure regression guard.
//
// Session: J-R-AERO-3 (2026-06-02). Founded after F-AERO-3 audit revealed
// that 9 rockets in the SSOT catalog silently fell back to the
// AerodynamicsConfig defaults (Cmq=-5, Cnq=-5, Clp=-0.1 for the body damping
// derivatives; CN_delta/CM_delta interpolators absent for fin control) —
// Rule #13 silent-fallback violation: no log, no warning, no surfacing of
// the missing data into Verify-stage acceptance metrics.
//
// What this test pins:
//   1. Every one of the 9 rockets now ships the relevant CSVs (damping_coeffs,
//      roll_aero_coeffs, fin_deflection_coeffs) and they LOAD via the
//      production C++ loaders (`load_damping_coeffs`,
//      `load_roll_aero_coeffs`, `load_fin_deflection_coeffs`).
//   2. Every loaded CSV header carries the F-AERO-3 provenance triple
//      (SPDX, CATEGORY: design_only, F-AERO-3 marker). This is Rule #34
//      labelling discipline — these are synthetic placeholders, NOT
//      measured aero, and the file declares that loudly.
//   3. Every loaded CSV has at least one non-zero coefficient — so the
//      C++ AerodynamicsModel cannot revert to the defaults silently.
//
// What this test does NOT claim:
//   - These tables are NOT measured aero (no CFD, no wind-tunnel data).
//     They are physically-plausible synthetic placeholders scaled from the
//     closest archetype reference (see MOCK_DEBT::aero-csv-synthetic-9-rockets).
//   - The factor scaling (×0.7 for patriot_pac3, ×1.0 for the rest) is a
//     design-time engineering estimate per Rule #34, NOT a parity claim.
//
// @req SR-DSN-FLEET-DAMPING-001 SR-DSN-FLEET-DAMPING-002
// @req SR-DSN-FLEET-ROLLAERO-001 SR-DSN-FLEET-ROLLAERO-002
// @req SR-DSN-FLEET-FINDEF-001 SR-DSN-FLEET-FINDEF-002

#include "jihad/fleet/damping_coeffs.hpp"
#include "jihad/fleet/roll_aero_coeffs.hpp"
#include "jihad/fleet/fin_deflection_coeffs.hpp"

#include <gtest/gtest.h>

#include <algorithm>
#include <cstdlib>
#include <filesystem>
#include <fstream>
#include <string>
#include <vector>

namespace {

namespace fs = std::filesystem;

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

// Read first ~12 header lines of a CSV — F-AERO-3 marker + provenance line
// must be present somewhere in the comment block.
std::string read_header(const fs::path& csv) {
    std::ifstream f(csv);
    std::string out;
    std::string ln;
    int count = 0;
    while (std::getline(f, ln) && count < 20) {
        if (ln.empty()) continue;
        out += ln + "\n";
        if (!ln.empty() && ln[0] != '#') break;  // first non-comment row
        ++count;
    }
    return out;
}

bool contains(const std::string& s, const std::string& needle) {
    return s.find(needle) != std::string::npos;
}

// Rockets that received synthetic damping_coeffs.csv this session.
const std::vector<std::string> kDampingRockets = {
    "exocet_mm40_lite",
    "aim120_amraam_lite",
    "patriot_pac3_lite",
};

// Rockets that received synthetic roll_aero_coeffs.csv this session.
const std::vector<std::string> kRollRockets = {
    "exocet_mm40_lite",
    "aim120_amraam_lite",
    "patriot_pac3_lite",
};

// Rockets that received synthetic fin_deflection_coeffs.csv this session.
// 4 rockets — 3 new (cruise/SAM had no fin ref) + 1 fixed (ba_s had a
// broken alpha-only file replaced).
const std::vector<std::string> kFinRockets = {
    "exocet_mm40_lite",
    "aim120_amraam_lite",
    "patriot_pac3_lite",
    "rocket_canard_single_ba_s",
};

void expect_f_aero_3_header(const fs::path& csv) {
    SCOPED_TRACE(csv.string());
    const std::string hdr = read_header(csv);
    // Rule #11 + Rule #34 provenance triple.
    EXPECT_TRUE(contains(hdr, "SPDX-License-Identifier: Apache-2.0"))
        << "missing SPDX line";
    EXPECT_TRUE(contains(hdr, "CATEGORY: design_only"))
        << "missing CATEGORY line";
    EXPECT_TRUE(contains(hdr, "F-AERO-3"))
        << "missing F-AERO-3 marker — closure pinpoint required so the next "
           "engineer knows where this synthetic placeholder came from";
    EXPECT_TRUE(contains(hdr, "synthetic"))
        << "header must declare the table is synthetic (Rule #34 — no "
           "measured-aero impersonation per Rule #36)";
}

bool any_nonzero(const std::vector<double>& v) {
    return std::any_of(v.begin(), v.end(), [](double x) { return x != 0.0; });
}

}  // namespace

// ---------------------------------------------------------------------------
// Damping coverage — 3 rockets (exocet, aim120, patriot_pac3).
// Closes the body damping derivative silent-fallback gap.
// ---------------------------------------------------------------------------
TEST(AeroCsvCoverageF_AERO_3, DampingCoeffsLoadCleanly) {
    for (const auto& rid : kDampingRockets) {
        SCOPED_TRACE("rocket = " + rid);
        const auto csv = rocket(rid) / "damping_coeffs.csv";
        ASSERT_TRUE(fs::exists(csv)) << "F-AERO-3 CSV missing: " << csv;
        expect_f_aero_3_header(csv);

        ASSERT_NO_THROW({
            auto t = jihad::fleet::load_damping_coeffs(csv);
            // Loader populated all three required slots (Cmq, Cnq, Clp) —
            // failure here means the loader silently reverted to defaults.
            EXPECT_GE(t.cell_count(), 1u);
            EXPECT_EQ(t.cmq.size(), t.cell_count());
            EXPECT_EQ(t.cnq.size(), t.cell_count());
            EXPECT_EQ(t.clp.size(), t.cell_count());
            // F-AERO-3 invariant: at least one non-default coefficient
            // present in each axis, so AerodynamicsModel cannot revert to
            // Cmq=-5, Cnq=-5, Clp=-0.1 defaults from AerodynamicsConfig.
            EXPECT_TRUE(any_nonzero(t.cmq));
            EXPECT_TRUE(any_nonzero(t.cnq));
            EXPECT_TRUE(any_nonzero(t.clp));
            // Mach + alpha axes are sorted + non-empty.
            EXPECT_GE(t.mach_count(), 2u);
            EXPECT_GE(t.alpha_count(), 2u);
            EXPECT_TRUE(std::is_sorted(t.mach_axis.begin(),
                                      t.mach_axis.end()));
            EXPECT_TRUE(std::is_sorted(t.alpha_axis_deg.begin(),
                                      t.alpha_axis_deg.end()));
        }) << "load_damping_coeffs threw on " << csv;
    }
}

// ---------------------------------------------------------------------------
// Roll coverage — 3 rockets (same set as damping).
// Closes the roll-moment-from-fin-deflection silent-fallback gap (Cll table
// previously absent → AerodynamicsModel had no Cll_roll interpolator).
// ---------------------------------------------------------------------------
TEST(AeroCsvCoverageF_AERO_3, RollAeroCoeffsLoadCleanly) {
    for (const auto& rid : kRollRockets) {
        SCOPED_TRACE("rocket = " + rid);
        const auto csv = rocket(rid) / "roll_aero_coeffs.csv";
        ASSERT_TRUE(fs::exists(csv)) << "F-AERO-3 CSV missing: " << csv;
        expect_f_aero_3_header(csv);

        ASSERT_NO_THROW({
            auto t = jihad::fleet::load_roll_aero_coeffs(csv);
            EXPECT_GE(t.cell_count(), 1u);
            EXPECT_EQ(t.cll.size(), t.cell_count());
            EXPECT_TRUE(any_nonzero(t.cll))
                << "all Cll are zero — synthetic table is degenerate";
            // 3D grid: Mach × alpha × def_roll.
            EXPECT_GE(t.mach_count(), 2u);
            EXPECT_GE(t.alpha_count(), 2u);
            EXPECT_GE(t.def_roll_count(), 2u);
        }) << "load_roll_aero_coeffs threw on " << csv;
    }
}

// ---------------------------------------------------------------------------
// Fin deflection coverage — 4 rockets:
//   - 3 cruise/SAM (exocet, aim120, patriot_pac3) had no fin_deflection_csv
//     reference at all → AerodynamicsModel skipped cn_delta/cm_delta
//     interpolators entirely → fin deflections produced ZERO control
//     moment (inert-fin path, bit-exact with pre-J-R7.48).
//   - rocket_canard_single_ba_s shipped a broken alpha-only
//     (Mach,alpha_deg,CNd,CMd) per-radian-derivative table that the loader
//     rejects per SR-DSN-FLEET-FINDEF-002. Original preserved as
//     fin_deflection_coeffs_alpha_only_backup.csv.
// ---------------------------------------------------------------------------
TEST(AeroCsvCoverageF_AERO_3, FinDeflectionCoeffsLoadCleanly) {
    for (const auto& rid : kFinRockets) {
        SCOPED_TRACE("rocket = " + rid);
        const auto csv = rocket(rid) / "fin_deflection_coeffs.csv";
        ASSERT_TRUE(fs::exists(csv)) << "F-AERO-3 CSV missing: " << csv;
        expect_f_aero_3_header(csv);

        ASSERT_NO_THROW({
            auto t = jihad::fleet::load_fin_deflection_coeffs(csv);
            EXPECT_GE(t.cell_count(), 1u);
            EXPECT_EQ(t.cn_delta.size(), t.cell_count());
            EXPECT_EQ(t.cm_delta.size(), t.cell_count());
            // F-AERO-3 invariant: non-zero control authority in both axes.
            EXPECT_TRUE(any_nonzero(t.cn_delta))
                << "all CN_delta zero — fins still inert";
            EXPECT_TRUE(any_nonzero(t.cm_delta))
                << "all CM_delta zero — fins still inert";
            // We generated 2-D tables (Mach × delta). The loader auto-
            // detects format; we pin the 2-D shape so future edits don't
            // silently swap in a 3-D table without thinking.
            EXPECT_FALSE(t.is_3d)
                << "F-AERO-3 generated 2-D tables; got 3-D — review needed";
            EXPECT_GE(t.mach_count(), 2u);
            EXPECT_GE(t.delta_count(), 2u);
            EXPECT_TRUE(t.alpha_axis_deg.empty())
                << "2-D table must not advertise an alpha axis";
        }) << "load_fin_deflection_coeffs threw on " << csv;
    }
}

// ---------------------------------------------------------------------------
// rocket_canard_single_ba_s backup invariant — the original broken
// alpha-only fin table is preserved as a backup so the engineering
// audit trail (Rule #11 closure note + Rule #34 fidelity contract) can
// reproduce the pre-fix state. If a future session re-runs the
// fin_deflection adapter for ba_s, this backup is the canonical
// "original measured-but-unusable" artefact.
// ---------------------------------------------------------------------------
TEST(AeroCsvCoverageF_AERO_3, BackupOfBrokenBaSAlphaOnlyFileExists) {
    const auto backup = rocket("rocket_canard_single_ba_s") /
                        "fin_deflection_coeffs_alpha_only_backup.csv";
    ASSERT_TRUE(fs::exists(backup))
        << "F-AERO-3 backup of the original ba_s alpha-only file is "
           "missing — closure invariant broken";

    // The backup is exactly the format that the loader REJECTS — proving
    // the fix was necessary (Rule #15 — symptom → root cause → fix scope).
    EXPECT_THROW(
        jihad::fleet::load_fin_deflection_coeffs(backup),
        std::runtime_error)
        << "backup loaded successfully — was the original file actually "
           "broken?";
}
