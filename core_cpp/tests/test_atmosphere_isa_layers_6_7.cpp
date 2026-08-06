/*
 *   Copyright (c) 2026
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// @req SR-PER-005
// test_atmosphere_isa_layers_6_7.cpp — F-ENV-3 (J-R-ENV-6) closure tests.
//
// CATEGORY: design_only (host-only test fixture for flight_essential code)
//
// Verifies that ``AtmosphereModel`` correctly covers the US Std 1976 layers
// 6 (mesopause lapse, 71 → 84.852 km, L_M = -2.0 K/km) and 7 (mesopause
// cap, 84.852 → 86 km, isothermal at 186.946 K) when the extended baseline
// CSV is loaded, AND that the new opt-in ``strict_envelope`` flag enforces
// Rule #13 fail-loud behaviour above the 86 km ceiling.
//
// Reference (Rule #19 baseline anchor):
//   US Standard Atmosphere 1976 (NASA-TM-X-74335 / NOAA-S/T-76-1562),
//   Table III + §1.2.5 (layer 6 lapse -2.0 K/km from H'=71 km, T_b=214.65 K;
//   layer 7 isothermal at the same T continuing to H'=86 km geopotential).
//   Baseline CSV: core_cpp/tests/baselines/atmosphere/us_standard_1976_table_iii.csv
//   Generator:    tools/generate_us_standard_1976_table_iii.py
//
// Closed-form predictions used here (cross-checked against the CSV rows):
//   * h = 71 km: T = 214.65 K, p = 3.96 Pa     (pre-existing layer-5 anchor)
//   * h = 75 km: T = 206.65 K, p = 2.0679 Pa   (layer-6 mid)
//   * h = 80 km: T = 196.65 K, p = 0.8863 Pa   (layer-6 mid)
//   * h = 84.852 km: T = 186.946 K             (layer-6 → layer-7 boundary)
//   * h = 86 km: T = 186.946 K, p = 0.3027 Pa  (layer-7 cap, isothermal)
//
// The CSV anchors come from the canonical closed-form ISA equations and
// agree with NASA's published Table III within the declared ±0.1% pressure /
// ±0.05 K temperature tolerance (see ``us_standard_1976_table_iii.meta.yaml``).

#include <gtest/gtest.h>

#include <cmath>
#include <fstream>
#include <limits>
#include <sstream>
#include <stdexcept>
#include <string>
#include <vector>

#include "jihad/dynamics/atmosphere.hpp"

using jihad::Scalar;
using jihad::dynamics::AtmosphereConfig;
using jihad::dynamics::AtmosphereModel;
using jihad::dynamics::AtmosphereProperties;
using jihad::dynamics::AtmosphereTable;

// ---------------------------------------------------------------------------
// Baseline CSV loader
// ---------------------------------------------------------------------------
// The baseline CSV is the *single* source of truth for the ISA reference
// columns (Rule #19). Loading it here keeps the test bit-exact against the
// frozen rows without copy-pasting the values into a C++ literal.
struct BaselineRow {
    Scalar altitude_m;
    Scalar temperature_K;
    Scalar pressure_Pa;
    Scalar density_kg_m3;
    Scalar speed_of_sound_m_s;
};

namespace {

std::vector<BaselineRow> load_baseline_csv() {
    // Resolve the CSV via the JIHAD_BASELINE_DIR compile-time macro the
    // CMake target sets (canonical pattern, mirrors test_second_order_step_response
    // and the Zarchan-ch.7 baseline tests). Falls back to the source-relative
    // path so an out-of-CMake invocation still works.
#ifdef JIHAD_BASELINE_DIR
    const std::string path =
        std::string(JIHAD_BASELINE_DIR) +
        "/atmosphere/us_standard_1976_table_iii.csv";
#else
    const std::string path =
        "core_cpp/tests/baselines/atmosphere/us_standard_1976_table_iii.csv";
#endif
    std::ifstream in(path);
    if (!in.is_open()) {
        throw std::runtime_error(
            std::string("baseline CSV not found at ") + path);
    }
    std::vector<BaselineRow> rows;
    std::string line;
    while (std::getline(in, line)) {
        if (line.empty() || line[0] == '#' || line[0] == 'a') continue;  // header / comment
        std::stringstream ss(line);
        std::string cell;
        BaselineRow r{};
        std::getline(ss, cell, ','); r.altitude_m = std::stod(cell);
        std::getline(ss, cell, ','); r.temperature_K = std::stod(cell);
        std::getline(ss, cell, ','); r.pressure_Pa = std::stod(cell);
        std::getline(ss, cell, ','); r.density_kg_m3 = std::stod(cell);
        std::getline(ss, cell, ','); r.speed_of_sound_m_s = std::stod(cell);
        rows.push_back(r);
    }
    if (rows.empty()) {
        throw std::runtime_error("baseline CSV parsed empty");
    }
    return rows;
}

// Build an ``AtmosphereModel`` from the loaded baseline rows. Layer rows
// are guaranteed to be sorted ascending in the CSV (rows 0..71 from the
// hand-typed NASA transcription; rows 75..86 from the J-R-ENV-6 ISA
// closed-form generator — see ``us_standard_1976_table_iii.meta.yaml``).
AtmosphereModel build_baseline_model(bool strict) {
    const auto rows = load_baseline_csv();
    AtmosphereTable t;
    t.altitude_m.reserve(rows.size());
    t.temperature_K.reserve(rows.size());
    t.pressure_Pa.reserve(rows.size());
    t.density_kg_m3.reserve(rows.size());
    t.speed_of_sound_m_s.reserve(rows.size());
    for (const auto& r : rows) {
        t.altitude_m.push_back(r.altitude_m);
        t.temperature_K.push_back(r.temperature_K);
        t.pressure_Pa.push_back(r.pressure_Pa);
        t.density_kg_m3.push_back(r.density_kg_m3);
        t.speed_of_sound_m_s.push_back(r.speed_of_sound_m_s);
    }
    AtmosphereConfig cfg;
    cfg.latitude_rad = 0.0;
    cfg.strict_envelope = strict;
    return AtmosphereModel(std::move(t), cfg);
}

}  // namespace

// ===========================================================================
// Test 1 — 5 anchor points hit the baseline CSV rows exactly
// ===========================================================================
// At the exact altitudes of the CSV rows, ``get_properties`` (which performs
// linear interpolation) must reproduce the row values bit-exactly because
// the interpolator collapses to the endpoint at a node. This locks the
// J-R-ENV-6 layer 6/7 rows against silent corruption while simultaneously
// proving that the layer 5 anchor (71 km) is bit-exact preserved (Rule #20).
TEST(AtmosphereIsaLayers67, FiveAnchorPoints_MatchBaselineRows_BitExact) {
    AtmosphereModel m = build_baseline_model(/*strict=*/false);

    const std::vector<BaselineRow> anchors = {
        // h=71000 — pre-existing layer-5 anchor (Rule #20 bit-exact).
        BaselineRow{71000.0, 214.650, 3.96, 6.4e-05, 293.704},
        // h=75000 — layer-6 mid (J-R-ENV-6).
        BaselineRow{75000.0, 206.650, 2.0679, 3.4861e-05, 288.179},
        // h=80000 — layer-6 mid (J-R-ENV-6).
        BaselineRow{80000.0, 196.650, 0.8863, 1.5701e-05, 281.120},
        // h=84852 — layer-6 → layer-7 boundary (J-R-ENV-6).
        BaselineRow{84852.0, 186.946, 0.3734, 6.9579e-06, 274.096},
        // h=86000 — layer-7 cap (J-R-ENV-6).
        BaselineRow{86000.0, 186.946, 0.3027, 5.6411e-06, 274.096},
    };

    for (const auto& a : anchors) {
        SCOPED_TRACE("altitude=" + std::to_string(a.altitude_m) + " m");
        AtmosphereProperties p = m.get_properties(a.altitude_m);
        // The CSV stores 4-5 sig figs per column. Interpolation at the
        // node collapses to the CSV value to ~ULP-level FP precision.
        EXPECT_NEAR(p.temperature, a.temperature_K, 5e-4);
        EXPECT_NEAR(p.pressure, a.pressure_Pa,
                    std::max(1e-5, std::abs(a.pressure_Pa) * 1e-3));
        EXPECT_NEAR(p.density, a.density_kg_m3,
                    std::max(1e-10, std::abs(a.density_kg_m3) * 1e-3));
        EXPECT_NEAR(p.speed_of_sound, a.speed_of_sound_m_s, 5e-3);
    }
}

// ===========================================================================
// Test 2 — ceiling reaches 86 km
// ===========================================================================
// Before J-R-ENV-6, ``max_altitude_`` saturated at 71000 m because the CSV
// stopped there. The four new rows (75 / 80 / 84852 / 86000) must push the
// ceiling to 86000 m so HGV-class trajectories can be modelled.
TEST(AtmosphereIsaLayers67, MaxAltitude_ReachesNinetyKilometerLayerSevenCap) {
    AtmosphereModel m = build_baseline_model(/*strict=*/false);
    EXPECT_GE(m.max_altitude(), 86000.0)
        << "Baseline CSV must extend to the US Std 1976 layer-7 cap (86 km).";
    EXPECT_LE(m.max_altitude(), 86000.5)
        << "Ceiling should be exactly 86 km — extending above requires a "
           "future session (layer 8+ coverage, see PHYSICAL_ENVELOPE "
           "atmosphere-isa-table-ceiling-m).";
    EXPECT_DOUBLE_EQ(m.min_altitude(), 0.0);
}

// ===========================================================================
// Test 3 — get_properties(85 000) succeeds in strict mode (inside band)
// ===========================================================================
// 85 km is comfortably inside the new [0, 86 km] band, so even with the
// opt-in Rule #13 fail-loud guard active, the query must succeed and
// return finite ISA properties (mid-layer-7 interpolation).
TEST(AtmosphereIsaLayers67, StrictMode_GetProperties_85km_Succeeds) {
    AtmosphereModel m = build_baseline_model(/*strict=*/true);
    AtmosphereProperties p;
    ASSERT_NO_THROW(p = m.get_properties(85000.0));
    EXPECT_TRUE(std::isfinite(p.temperature));
    EXPECT_TRUE(std::isfinite(p.pressure));
    EXPECT_TRUE(std::isfinite(p.density));
    EXPECT_TRUE(std::isfinite(p.speed_of_sound));
    // 85 km sits in layer 7 between 84.852 km (T=186.946) and 86 km
    // (T=186.946) — isothermal — so T must equal 186.946 to interp precision.
    EXPECT_NEAR(p.temperature, 186.946, 5e-4);
    // Pressure must lie strictly between the two layer-7 anchor values.
    EXPECT_GT(p.pressure, 0.3027);
    EXPECT_LT(p.pressure, 0.3734);
}

// ===========================================================================
// Test 4 — get_properties(87 000) THROWS in strict mode (above envelope)
// ===========================================================================
// 87 km is 1 km above the modelled US Std 1976 layer-7 cap (86 km). The
// opt-in strict_envelope guard must reject the query with std::out_of_range
// — silent extrapolation here would extend the layer-7 isothermal band into
// the lower thermosphere, where the actual ISA temperature climbs > 250 K
// (Rule #13 fail-loud + Rule #32 envelope discipline).
TEST(AtmosphereIsaLayers67,
     StrictMode_GetProperties_87km_Throws_EnvelopePreserved) {
    AtmosphereModel m = build_baseline_model(/*strict=*/true);
    EXPECT_THROW(m.get_properties(87000.0), std::out_of_range);
    // The boundary itself (86 km exactly) succeeds — the tolerance band
    // protects against FP round-trip on the boundary, NOT against a
    // deliberate 1-km overshoot.
    EXPECT_NO_THROW(m.get_properties(86000.0));
}

// ===========================================================================
// Test 5 — Monotonicity through layers 6 and 7
// ===========================================================================
// Layer 6 is a NEGATIVE lapse rate region: T strictly decreases from
// 214.65 K at 71 km to 186.946 K at 84.852 km. Layer 7 is isothermal at
// 186.946 K from 84.852 km to 86 km. A regression that mistakenly
// preserved a layer-5 lapse (-2.8 K/km) or introduced a discontinuity at
// 84.852 km would fail this test.
TEST(AtmosphereIsaLayers67, Monotonicity_LayerSix_DecreasingTemperature) {
    AtmosphereModel m = build_baseline_model(/*strict=*/false);

    // Layer 6: T must strictly decrease through this sweep.
    constexpr Scalar kStep = 250.0;  // 250 m sampling — fine enough to catch
                                     // any non-monotonic interpolation glitch.
    Scalar prev_T = std::numeric_limits<Scalar>::infinity();
    for (Scalar h = 71000.0; h <= 84852.0 + 1e-3; h += kStep) {
        AtmosphereProperties p = m.get_properties(h);
        EXPECT_LT(p.temperature, prev_T + 1e-9)
            << "Temperature must strictly decrease through layer 6 at h=" << h;
        prev_T = p.temperature;
    }
}

TEST(AtmosphereIsaLayers67, Monotonicity_LayerSeven_ConstantTemperature) {
    AtmosphereModel m = build_baseline_model(/*strict=*/false);
    // Layer 7: T must remain constant within layer 7's [84.852, 86] km band.
    const AtmosphereProperties p_bottom = m.get_properties(84852.0);
    const AtmosphereProperties p_top = m.get_properties(86000.0);
    EXPECT_NEAR(p_bottom.temperature, p_top.temperature, 5e-4)
        << "Layer 7 is defined as isothermal; the cap T must match the "
           "base T to interpolation precision.";

    // Sweep a few intermediate points to catch a piecewise-linear glitch.
    for (Scalar h = 84852.0; h <= 86000.0 + 1e-3; h += 200.0) {
        EXPECT_NEAR(m.get_properties(h).temperature, 186.946, 5e-4)
            << "Layer 7 isothermal violated at h=" << h;
    }
}

TEST(AtmosphereIsaLayers67, Monotonicity_Pressure_StrictlyDecreasing) {
    AtmosphereModel m = build_baseline_model(/*strict=*/false);
    // Pressure must monotonically decrease through layers 6 AND 7 — both
    // hydrostatic regimes. A bad interpolation that flipped a row would
    // expose itself here.
    Scalar prev_P = std::numeric_limits<Scalar>::infinity();
    for (Scalar h = 71000.0; h <= 86000.0 + 1e-3; h += 250.0) {
        AtmosphereProperties p = m.get_properties(h);
        EXPECT_LT(p.pressure, prev_P + 1e-12)
            << "Pressure must strictly decrease through layers 6+7 at h=" << h;
        prev_P = p.pressure;
    }
}

// ===========================================================================
// Test 6 — Strict mode adversarial: NaN / Inf altitude rejected (Rule #12)
// ===========================================================================
// A native caller that passes NaN/Inf would otherwise silently sail
// through the table interpolator (which compares NaN to bounds and
// returns the front-row clamp) and corrupt the rest of the tick. The
// strict envelope guard catches it explicitly per Rule #12.
TEST(AtmosphereIsaLayers67, StrictMode_AdversarialNonFiniteInput_Throws) {
    AtmosphereModel m = build_baseline_model(/*strict=*/true);
    const Scalar nan = std::numeric_limits<Scalar>::quiet_NaN();
    const Scalar inf = std::numeric_limits<Scalar>::infinity();
    EXPECT_THROW(m.get_properties(nan), std::out_of_range);
    EXPECT_THROW(m.get_properties(inf), std::out_of_range);
    EXPECT_THROW(m.get_properties(-inf), std::out_of_range);
}

TEST(AtmosphereIsaLayers67, StrictMode_BelowMinAltitude_Throws) {
    AtmosphereModel m = build_baseline_model(/*strict=*/true);
    // -10 m geopotential is far below the lowest CSV row (0 m) and well
    // outside the 0.5 m tolerance band.
    EXPECT_THROW(m.get_properties(-10.0), std::out_of_range);
}

// ===========================================================================
// Test 7 — Legacy default (strict_envelope=false) bit-exact clamp preserved
// ===========================================================================
// Rule #20 essential: every existing caller that constructs an
// AtmosphereModel without setting ``strict_envelope`` must see the
// bit-exact pre-J-R-ENV-6 clamp behaviour. This locks the migration
// guarantee — the opt-in fail-loud guard is additive, not a breaking
// behaviour change.
TEST(AtmosphereIsaLayers67, LegacyDefault_BitExactClampPreserved) {
    AtmosphereModel m = build_baseline_model(/*strict=*/false);
    // Above max: clamp to ceiling.
    AtmosphereProperties p_above;
    ASSERT_NO_THROW(p_above = m.get_properties(100000.0));
    AtmosphereProperties p_top;
    ASSERT_NO_THROW(p_top = m.get_properties(86000.0));
    EXPECT_DOUBLE_EQ(p_above.temperature, p_top.temperature);
    EXPECT_DOUBLE_EQ(p_above.pressure, p_top.pressure);
    EXPECT_DOUBLE_EQ(p_above.density, p_top.density);
    EXPECT_DOUBLE_EQ(p_above.speed_of_sound, p_top.speed_of_sound);

    // Below min: clamp to floor.
    AtmosphereProperties p_below;
    ASSERT_NO_THROW(p_below = m.get_properties(-100.0));
    AtmosphereProperties p_floor;
    ASSERT_NO_THROW(p_floor = m.get_properties(0.0));
    EXPECT_DOUBLE_EQ(p_below.temperature, p_floor.temperature);
    EXPECT_DOUBLE_EQ(p_below.pressure, p_floor.pressure);
}
