// SPDX-License-Identifier: Apache-2.0
//
// test_baseline_qabthah1_static_margin.cpp — F-6 Barrowman cross-axis
// parity anchor (C++ host axis).
//
// This is one of FOUR axes that all consume the same frozen baseline
// fixture (`core_cpp/tests/baselines/static_margin_barrowman/
// qabthah1.spec.json` + `qabthah1.expected.json`):
//
//   1. C++ host (THIS file) — gtest, runs in `ctest`.
//   2. Python pybind  — `py_glue/tests/test_static_margin_baseline_qabthah1.py`
//   3. WASM via node  — `web/src/lib/wasm/__tests__/staticMarginBaseline.spec.ts`
//   4. UI composer    — `web/src/composers/__tests__/draftToDesignSpec.baseline.spec.ts`
//
// All four axes:
//   • Load the SAME `design_spec` block from qabthah1.spec.json (the
//     wizard composer axis re-derives it from the catalog YAML and
//     asserts equality).
//   • Call `compute_static_margin(spec, frac, mach)` across the four
//     sample points listed in qabthah1.expected.json::samples.
//   • Assert per-field agreement within the per-field ULP budget in
//     `tolerance_ulp`.
//
// The audit's reported drift (tool 0.8694 m vs UI 0.879 m, ~10 mm) would
// surface here as a fail on `x_cp_m_from_nose` for the (frac=1.0,
// mach=0.3) sample. Today the C++ axis matches the pybind axis bit-
// exact because they share the same compiled library — the regression
// risk lives at the WASM and UI-composer axes, hence the 4-axis
// design. Freezing the C++ row anchors the EXPECTATION, so any future
// change to Barrowman maths surfaces here first.
//
// @req F-6 (J-F6.STATIC-MARGIN-BARROWMAN-PARITY)
// @req Rule #19 (Industry-Benchmark Anchoring) + Rule #43 (Cross-language parity universal)

#include <gtest/gtest.h>

#include <cmath>
#include <cstdint>
#include <cstdlib>
#include <cstring>
#include <filesystem>
#include <fstream>
#include <sstream>
#include <string>

#include <nlohmann/json.hpp>

#include "jihad/design/design_spec.hpp"
#include "jihad/design/static_margin.hpp"

namespace fs   = std::filesystem;
using json     = nlohmann::json;
using namespace jihad::design;

// ---------------------------------------------------------------------------
// Baseline file discovery.
//
// Tests run from variable working dirs (`build/`, `cmake --target test`,
// CI matrix), so locate the baseline by walking up from the source
// directory of THIS test file (CMake injects `CMAKE_CURRENT_SOURCE_DIR`
// as a compile-time define so the path is portable). Same trick the
// existing replay tests use.
// ---------------------------------------------------------------------------
#ifndef JIHAD_BASELINE_DIR
#error "JIHAD_BASELINE_DIR must be defined by CMake (points at this directory)."
#endif

static fs::path baseline_dir() { return fs::path(JIHAD_BASELINE_DIR); }

static json load_json(const fs::path& path) {
    std::ifstream in(path);
    if (!in.is_open()) {
        ADD_FAILURE() << "Failed to open baseline file: " << path;
        return json::object();
    }
    std::stringstream ss;
    ss << in.rdbuf();
    return json::parse(ss.str());
}

// ---------------------------------------------------------------------------
// ULP distance for IEEE 754 doubles (matches py_glue/tests/test_wasm_parity.py
// ::ulp_distance + the JS driver). NaN-tolerant: NaN == NaN returns 0.
// ---------------------------------------------------------------------------
static std::uint64_t ulp_distance(double a, double b) {
    if (std::isnan(a) && std::isnan(b)) return 0;
    if (a == b) return 0;
    std::uint64_t ai{};
    std::uint64_t bi{};
    std::memcpy(&ai, &a, sizeof(double));
    std::memcpy(&bi, &b, sizeof(double));
    return ai > bi ? ai - bi : bi - ai;
}

// ---------------------------------------------------------------------------
// Spec builder — translates the JSON `design_spec` block into a
// `DesignSpec` POD. Mirrors `_spec_to_jsonable` in
// `tools/regen_static_margin_qabthah1_baseline.py`. A mismatch between
// the two flows surfaces immediately because the regenerator writes the
// EXACT same key names this loader reads.
// ---------------------------------------------------------------------------
static NoseShape nose_shape_from_string(const std::string& s) {
    if (s == "Ogive")     return NoseShape::Ogive;
    if (s == "Conical")   return NoseShape::Conical;
    if (s == "Parabolic") return NoseShape::Parabolic;
    if (s == "VonKarman") return NoseShape::VonKarman;
    ADD_FAILURE() << "Unknown nose shape in baseline: " << s;
    return NoseShape::Ogive;
}

static DesignSpec spec_from_json(const json& js) {
    DesignSpec spec{};
    const auto& body = js.at("body");
    spec.body.length_m   = body.at("length_m").get<double>();
    spec.body.diameter_m = body.at("diameter_m").get<double>();

    const auto& nose = js.at("nose");
    spec.nose.shape           = nose_shape_from_string(nose.at("shape").get<std::string>());
    spec.nose.length_m        = nose.at("length_m").get<double>();
    spec.nose.base_diameter_m = nose.at("base_diameter_m").get<double>();

    const auto& tail = js.at("fins_tail");
    spec.fins_tail.count                = tail.at("count").get<int>();
    spec.fins_tail.root_chord_m         = tail.at("root_chord_m").get<double>();
    spec.fins_tail.tip_chord_m          = tail.at("tip_chord_m").get<double>();
    spec.fins_tail.semi_span_m          = tail.at("semi_span_m").get<double>();
    spec.fins_tail.sweep_length_m       = tail.at("sweep_length_m").get<double>();
    spec.fins_tail.position_from_nose_m = tail.at("position_from_nose_m").get<double>();

    spec.has_canard = js.at("has_canard").get<bool>();
    const auto& canard = js.at("fins_canard");
    spec.fins_canard.count                = canard.at("count").get<int>();
    spec.fins_canard.root_chord_m         = canard.at("root_chord_m").get<double>();
    spec.fins_canard.tip_chord_m          = canard.at("tip_chord_m").get<double>();
    spec.fins_canard.semi_span_m          = canard.at("semi_span_m").get<double>();
    spec.fins_canard.sweep_length_m       = canard.at("sweep_length_m").get<double>();
    spec.fins_canard.position_from_nose_m = canard.at("position_from_nose_m").get<double>();

    spec.has_wing          = js.at("has_wing").get<bool>();
    spec.mass_dry_kg       = js.at("mass_dry_kg").get<double>();
    spec.mass_propellant_kg = js.at("mass_propellant_kg").get<double>();
    spec.xcg_dry_m         = js.at("xcg_dry_m").get<double>();
    spec.xcg_full_m        = js.at("xcg_full_m").get<double>();
    spec.thrust_max_N      = js.at("thrust_max_N").get<double>();
    spec.burn_time_s       = js.at("burn_time_s").get<double>();
    return spec;
}

// ---------------------------------------------------------------------------
// Single-place assertion helper so the gtest output names the rocket,
// the sample, and the field with the exact ULP delta.
// ---------------------------------------------------------------------------
static void expect_close_ulp(double actual,
                             double expected,
                             std::uint64_t budget,
                             const std::string& label) {
    const std::uint64_t ulp = ulp_distance(actual, expected);
    EXPECT_LE(ulp, budget)
        << label << ": ULP=" << ulp << " > " << budget
        << "  actual=" << actual << "  expected=" << expected
        << "  delta=" << (actual - expected);
}

// ---------------------------------------------------------------------------
// The actual baseline test — walks every sample in qabthah1.expected.json
// and asserts agreement with the C++ Barrowman implementation.
// ---------------------------------------------------------------------------
TEST(StaticMarginBaselineQabthah1, AllSamplesMatchFrozenExpectation) {
    const fs::path dir      = baseline_dir();
    const json     spec_doc = load_json(dir / "qabthah1.spec.json");
    const json     exp_doc  = load_json(dir / "qabthah1.expected.json");

    ASSERT_TRUE(spec_doc.contains("design_spec"))
        << "qabthah1.spec.json missing `design_spec` block.";
    ASSERT_TRUE(exp_doc.contains("samples"))
        << "qabthah1.expected.json missing `samples` array.";

    const DesignSpec spec        = spec_from_json(spec_doc.at("design_spec"));
    const json&      tol_doc     = exp_doc.at("tolerance_ulp");
    const auto       tol_cn_a    = tol_doc.at("cn_alpha_total_per_rad").get<std::uint64_t>();
    const auto       tol_x_cp    = tol_doc.at("x_cp_m_from_nose").get<std::uint64_t>();
    const auto       tol_x_cg    = tol_doc.at("x_cg_m_from_nose").get<std::uint64_t>();
    const auto       tol_sm      = tol_doc.at("static_margin_calibers").get<std::uint64_t>();
    const auto       tol_d_ref   = tol_doc.at("d_ref_m").get<std::uint64_t>();

    int sample_idx = 0;
    for (const auto& sample : exp_doc.at("samples")) {
        const double frac = sample.at("propellant_fraction_remaining").get<double>();
        const double mach = sample.at("mach").get<double>();
        const auto&  ex   = sample.at("expected");

        const StaticMarginResult r = compute_static_margin(spec, frac, mach);

        const std::string prefix = "Qabthah1 sample["
            + std::to_string(sample_idx) + "] frac=" + std::to_string(frac)
            + " mach=" + std::to_string(mach);

        expect_close_ulp(r.CN_alpha_total_per_rad,
                         ex.at("cn_alpha_total_per_rad").get<double>(),
                         tol_cn_a,
                         prefix + " CN_alpha_total_per_rad");
        expect_close_ulp(r.x_cp_m_from_nose,
                         ex.at("x_cp_m_from_nose").get<double>(),
                         tol_x_cp,
                         prefix + " x_cp_m_from_nose");
        expect_close_ulp(r.x_cg_m_from_nose,
                         ex.at("x_cg_m_from_nose").get<double>(),
                         tol_x_cg,
                         prefix + " x_cg_m_from_nose");
        expect_close_ulp(r.static_margin_calibers,
                         ex.at("static_margin_calibers").get<double>(),
                         tol_sm,
                         prefix + " static_margin_calibers");
        expect_close_ulp(r.d_ref_m,
                         ex.at("d_ref_m").get<double>(),
                         tol_d_ref,
                         prefix + " d_ref_m");
        ++sample_idx;
    }

    ASSERT_GT(sample_idx, 0) << "Baseline contained zero samples — empty fixture?";
}

// ---------------------------------------------------------------------------
// Regression guard for the Rule #72 separation contract: Qabthah1 is
// fin-only (`has_wing=false`), so by Barrowman slender-body theory the
// CP and SM are INVARIANT in Mach. If the Mach default ever leaks into
// the nose/fin branches, the row at Mach=0.0 diverges from the row at
// Mach=0.3 and this test surfaces the drift.
// ---------------------------------------------------------------------------
TEST(StaticMarginBaselineQabthah1, MachInvariantForFinOnlyAirframe) {
    const fs::path dir      = baseline_dir();
    const json     spec_doc = load_json(dir / "qabthah1.spec.json");
    const DesignSpec spec   = spec_from_json(spec_doc.at("design_spec"));

    const auto r_default = compute_static_margin(spec, 1.0, 0.3);
    const auto r_zero    = compute_static_margin(spec, 1.0, 0.0);
    const auto r_high    = compute_static_margin(spec, 1.0, 2.0);

    // Bit-exact (ULP=0) — the Mach parameter MUST be unused on a fin-
    // only airframe. Any non-zero ULP means the wing branch leaked.
    EXPECT_EQ(ulp_distance(r_default.x_cp_m_from_nose,
                           r_zero.x_cp_m_from_nose), 0u)
        << "Mach default leaked into the nose/fin Barrowman branches "
        << "(Rule #72 separation contract regression). "
        << "Mach=0.3 cp=" << r_default.x_cp_m_from_nose
        << "  Mach=0.0 cp=" << r_zero.x_cp_m_from_nose;
    EXPECT_EQ(ulp_distance(r_default.x_cp_m_from_nose,
                           r_high.x_cp_m_from_nose), 0u)
        << "Mach default leaked (Mach=2.0 cp=" << r_high.x_cp_m_from_nose
        << " vs Mach=0.3 cp=" << r_default.x_cp_m_from_nose << ")";
}
