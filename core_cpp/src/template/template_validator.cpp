// SPDX-License-Identifier: Apache-2.0
// @req SR-MIS-011 @req SR-DES-001
//
// CATEGORY: design_only

#include "jihad/template/template_validator.hpp"

#include <algorithm>
#include <cmath>
#include <sstream>

#include <Eigen/Eigenvalues>

namespace jihad::templates {

namespace {

// Helper — format Scalar with fixed precision for error messages.
std::string fmt_(Scalar v) {
    std::ostringstream oss;
    oss << v;
    return oss.str();
}

bool is_finite_(Scalar v) {
    return std::isfinite(v);
}

ClauseResult ok_(int id, const std::string& code) {
    return ClauseResult{id, ClauseSeverity::Info, code, ""};
}

ClauseResult err_(int id, const std::string& code, const std::string& msg) {
    return ClauseResult{id, ClauseSeverity::Error, code, msg};
}

ClauseResult warn_(int id, const std::string& code, const std::string& msg) {
    return ClauseResult{id, ClauseSeverity::Warning, code, msg};
}

}  // namespace

// ---------------------------------------------------------------------------
// C1 — Required fields populated
// ---------------------------------------------------------------------------
ClauseResult clause_c1_required_fields(const TemplateInput& in) {
    if (in.name.empty()) {
        return err_(1, "C1_NAME_MISSING", "name must not be empty");
    }
    if (in.family.empty()) {
        return err_(1, "C1_FAMILY_MISSING", "family must not be empty");
    }
    if (in.stages < 1) {
        return err_(1, "C1_STAGES_INVALID",
                    "stages (" + std::to_string(in.stages) + ") must be ≥ 1");
    }
    return ok_(1, "C1_PASS");
}

// ---------------------------------------------------------------------------
// C2 — Mass balance
// ---------------------------------------------------------------------------
ClauseResult clause_c2_mass_balance(const TemplateInput& in) {
    if (in.mass_dry <= 0.0) {
        return err_(2, "C2_MASS_DRY_NONPOS",
                    "mass_dry (" + fmt_(in.mass_dry) + " kg) must be > 0");
    }
    if (in.mass_propellant < 0.0) {
        return err_(2, "C2_MASS_PROP_NEG",
                    "mass_propellant (" + fmt_(in.mass_propellant) + " kg) must be ≥ 0");
    }
    const Scalar total = in.mass_dry + in.mass_propellant;
    if (total <= 0.0) {
        return err_(2, "C2_TOTAL_MASS_ZERO", "total mass must be > 0");
    }
    if (total > 100000.0) {
        return warn_(2, "C2_MASS_UNUSUALLY_HIGH",
                     "total mass (" + fmt_(total) + " kg) unusually high");
    }
    return ok_(2, "C2_PASS");
}

// ---------------------------------------------------------------------------
// C3 — Inertia SPD
// ---------------------------------------------------------------------------
ClauseResult clause_c3_inertia_spd(const TemplateInput& in) {
    // Build full-mass inertia matrix.
    Matrix3 I;
    I << in.Ixx_full,  in.Ixy_full,  in.Ixz_full,
         in.Ixy_full,  in.Iyy_full,  in.Iyz_full,
         in.Ixz_full,  in.Iyz_full,  in.Izz_full;

    // Diagonal must be strictly positive.
    if (in.Ixx_full <= 0.0 || in.Iyy_full <= 0.0 || in.Izz_full <= 0.0) {
        return err_(3, "C3_INERTIA_NONPOS_DIAG",
                    "inertia diagonal entries must all be > 0");
    }

    // Empty inertia must also be positive.
    if (in.Ixx_empty <= 0.0 || in.Iyy_empty <= 0.0 || in.Izz_empty <= 0.0) {
        return err_(3, "C3_INERTIA_EMPTY_NONPOS",
                    "empty-mass inertia diagonal entries must all be > 0");
    }

    // Triangle inequality (necessary condition for physical inertia tensor).
    if (in.Ixx_full + in.Iyy_full < in.Izz_full ||
        in.Iyy_full + in.Izz_full < in.Ixx_full ||
        in.Izz_full + in.Ixx_full < in.Iyy_full) {
        return err_(3, "C3_INERTIA_TRIANGLE",
                    "inertia principal moments violate triangle inequality");
    }

    // Eigenvalue test — all positive → symmetric PD.
    Eigen::SelfAdjointEigenSolver<Matrix3> es(I);
    if (es.info() != Eigen::Success) {
        return err_(3, "C3_INERTIA_EIGEN_FAIL",
                    "inertia eigenvalue solver failed");
    }
    const Vector3 eig = es.eigenvalues();
    if (eig.minCoeff() <= 0.0) {
        return err_(3, "C3_INERTIA_NOT_PD",
                    "inertia matrix not positive-definite (min eigenvalue = " +
                    fmt_(eig.minCoeff()) + ")");
    }

    return ok_(3, "C3_PASS");
}

// ---------------------------------------------------------------------------
// C4 — Aerodynamics coverage
// ---------------------------------------------------------------------------
ClauseResult clause_c4_aero_coverage(const TemplateInput& in) {
    if (in.S_ref <= 0.0) {
        return err_(4, "C4_S_REF_NONPOS",
                    "S_ref (" + fmt_(in.S_ref) + " m²) must be > 0");
    }
    if (in.L_ref <= 0.0) {
        return err_(4, "C4_L_REF_NONPOS",
                    "L_ref (" + fmt_(in.L_ref) + " m) must be > 0");
    }
    if (in.D_body <= 0.0) {
        return err_(4, "C4_DIAM_NONPOS",
                    "D_body (" + fmt_(in.D_body) + " m) must be > 0");
    }
    // Sanity: S_ref ≈ π D²/4 within a factor of 2 (allows for fins / wings).
    const Scalar s_circle = constants::PI * in.D_body * in.D_body / 4.0;
    if (in.S_ref < 0.25 * s_circle || in.S_ref > 4.0 * s_circle) {
        return warn_(4, "C4_S_REF_ODD",
                     "S_ref (" + fmt_(in.S_ref) + ") very different from π D²/4 (" +
                     fmt_(s_circle) + ") — check reference convention");
    }
    return ok_(4, "C4_PASS");
}

// ---------------------------------------------------------------------------
// C5 — Static margin positive
// ---------------------------------------------------------------------------
ClauseResult clause_c5_static_margin(const TemplateInput& in) {
    // Only flag when xcp is explicitly provided (non-zero). Engine auto-solves
    // from aero tables if xcp is left at 0.
    if (in.xcp_full == 0.0 && in.xcp_empty == 0.0) {
        return warn_(5, "C5_XCP_UNSET",
                     "xcp not provided — static margin cannot be verified");
    }
    const Scalar sm_full  = in.xcp_full  - in.xcg_full;
    const Scalar sm_empty = in.xcp_empty - in.xcg_empty;
    if (in.xcp_full != 0.0 && sm_full <= 0.0) {
        return err_(5, "C5_STATIC_MARGIN_NEG_FULL",
                    "full-mass static margin non-positive (" + fmt_(sm_full) + " m)");
    }
    if (in.xcp_empty != 0.0 && sm_empty <= 0.0) {
        return err_(5, "C5_STATIC_MARGIN_NEG_EMPTY",
                    "empty-mass static margin non-positive (" + fmt_(sm_empty) + " m)");
    }
    return ok_(5, "C5_PASS");
}

// ---------------------------------------------------------------------------
// C6 — Thrust profile monotonic + non-negative thrust
// ---------------------------------------------------------------------------
ClauseResult clause_c6_thrust_profile(const TemplateInput& in) {
    if (in.thrust_times_s.size() != in.thrust_newton.size()) {
        return err_(6, "C6_THRUST_LEN_MISMATCH",
                    "thrust_times and thrust_newton must have equal length");
    }
    if (in.thrust_times_s.size() < 2) {
        return err_(6, "C6_THRUST_TOO_SHORT",
                    "thrust profile needs at least 2 points");
    }
    for (std::size_t i = 1; i < in.thrust_times_s.size(); ++i) {
        if (in.thrust_times_s[i] <= in.thrust_times_s[i - 1]) {
            return err_(6, "C6_THRUST_TIME_NONMONOTONIC",
                        "thrust_times_s not strictly increasing at index " +
                        std::to_string(i));
        }
    }
    for (std::size_t i = 0; i < in.thrust_newton.size(); ++i) {
        if (in.thrust_newton[i] < 0.0) {
            return err_(6, "C6_THRUST_NEGATIVE",
                        "thrust_newton[" + std::to_string(i) +
                        "] = " + fmt_(in.thrust_newton[i]) + " N (must be ≥ 0)");
        }
    }
    if (in.burn_time_s <= 0.0) {
        return err_(6, "C6_BURN_TIME_NONPOS",
                    "burn_time_s (" + fmt_(in.burn_time_s) + ") must be > 0");
    }
    const Scalar profile_span = in.thrust_times_s.back() - in.thrust_times_s.front();
    if (std::abs(profile_span - in.burn_time_s) > 0.5) {
        return warn_(6, "C6_BURN_TIME_MISMATCH",
                     "burn_time_s (" + fmt_(in.burn_time_s) +
                     ") disagrees with profile span (" + fmt_(profile_span) + ") by > 0.5 s");
    }
    return ok_(6, "C6_PASS");
}

// ---------------------------------------------------------------------------
// C7 — Fin / actuator count consistency
// ---------------------------------------------------------------------------
ClauseResult clause_c7_fin_actuator_consistency(const TemplateInput& in) {
    if (in.fin_count < 0) {
        return err_(7, "C7_FIN_COUNT_NEG",
                    "fin_count (" + std::to_string(in.fin_count) + ") must be ≥ 0");
    }
    if (in.actuator_count < 0) {
        return err_(7, "C7_ACTUATOR_COUNT_NEG",
                    "actuator_count must be ≥ 0");
    }
    if (in.fin_count > 0 && in.actuator_count == 0) {
        return err_(7, "C7_FINS_WITHOUT_ACTUATORS",
                    "fin_count = " + std::to_string(in.fin_count) +
                    " but no actuators declared");
    }
    if (in.fin_count > 0 && in.fin_count != in.actuator_count) {
        return warn_(7, "C7_FIN_ACTUATOR_COUNT_MISMATCH",
                     "fin_count (" + std::to_string(in.fin_count) +
                     ") ≠ actuator_count (" + std::to_string(in.actuator_count) + ")");
    }
    return ok_(7, "C7_PASS");
}

// ---------------------------------------------------------------------------
// C8 — All numerics finite (no NaN/Inf)
// ---------------------------------------------------------------------------
ClauseResult clause_c8_finite_numerics(const TemplateInput& in) {
    const std::array<Scalar, 20> scalars{
        in.mass_dry, in.mass_propellant,
        in.Ixx_full, in.Iyy_full, in.Izz_full,
        in.Ixy_full, in.Ixz_full, in.Iyz_full,
        in.Ixx_empty, in.Iyy_empty, in.Izz_empty,
        in.xcg_full, in.xcg_empty, in.xcp_full, in.xcp_empty,
        in.S_ref, in.L_ref, in.D_body,
        in.burn_time_s, in.duration_s,
    };
    for (Scalar v : scalars) {
        if (!is_finite_(v)) {
            return err_(8, "C8_NON_FINITE",
                        "non-finite scalar detected (NaN or Inf)");
        }
    }
    for (Scalar v : in.thrust_times_s) {
        if (!is_finite_(v)) return err_(8, "C8_THRUST_TIME_NON_FINITE",
                                        "non-finite thrust time");
    }
    for (Scalar v : in.thrust_newton) {
        if (!is_finite_(v)) return err_(8, "C8_THRUST_VALUE_NON_FINITE",
                                        "non-finite thrust value");
    }
    return ok_(8, "C8_PASS");
}

// ---------------------------------------------------------------------------
// C9 — Physical scalar bounds
// ---------------------------------------------------------------------------
ClauseResult clause_c9_scalar_bounds(const TemplateInput& in) {
    if (in.loop_rate_hz <= 0.0 || in.loop_rate_hz > 10000.0) {
        return err_(9, "C9_LOOP_RATE_OUT_OF_RANGE",
                    "loop_rate_hz (" + fmt_(in.loop_rate_hz) +
                    ") must be in (0, 10000]");
    }
    if (in.dt_sim_s <= 0.0 || in.dt_sim_s > 1.0) {
        return err_(9, "C9_DT_SIM_OUT_OF_RANGE",
                    "dt_sim_s (" + fmt_(in.dt_sim_s) + ") must be in (0, 1]");
    }
    if (in.duration_s <= 0.0) {
        return err_(9, "C9_DURATION_NONPOS",
                    "duration_s (" + fmt_(in.duration_s) + ") must be > 0");
    }
    return ok_(9, "C9_PASS");
}

// ---------------------------------------------------------------------------
// C10 — Frame conventions declared
// ---------------------------------------------------------------------------
ClauseResult clause_c10_frame_conventions(const TemplateInput& in) {
    if (!in.frame_ned_declared) {
        return err_(10, "C10_NED_UNDECLARED",
                    "NED frame convention not declared");
    }
    if (!in.frame_body_declared) {
        return err_(10, "C10_BODY_UNDECLARED",
                    "Body frame convention not declared");
    }
    return ok_(10, "C10_PASS");
}

// ---------------------------------------------------------------------------
// C11 — Seeker consistency
// ---------------------------------------------------------------------------
ClauseResult clause_c11_seeker_consistency(const TemplateInput& in) {
    if (in.seeker_enabled && in.seeker_kind.empty()) {
        return err_(11, "C11_SEEKER_KIND_MISSING",
                    "seeker enabled but no kind specified");
    }
    if (in.seeker_enabled) {
        const auto& k = in.seeker_kind;
        if (k != "iir" && k != "arh" && k != "sal" && k != "none") {
            return err_(11, "C11_SEEKER_KIND_UNKNOWN",
                        "seeker kind '" + k + "' not recognised");
        }
    }
    return ok_(11, "C11_PASS");
}

// ---------------------------------------------------------------------------
// C12 — CG consistency across burn
// ---------------------------------------------------------------------------
ClauseResult clause_c12_cg_consistency(const TemplateInput& in) {
    if (in.xcg_full < 0.0 || in.xcg_empty < 0.0) {
        return err_(12, "C12_XCG_NEG",
                    "xcg values must be non-negative");
    }
    // xcg_empty is typically smaller than xcg_full for a nose-heavy design,
    // but real designs can vary. Emit warning only on extreme swings.
    const Scalar delta = std::abs(in.xcg_full - in.xcg_empty);
    if (delta > in.L_ref && in.L_ref > 0.0) {
        return warn_(12, "C12_XCG_LARGE_SHIFT",
                     "|xcg_full - xcg_empty| = " + fmt_(delta) +
                     " exceeds L_ref (" + fmt_(in.L_ref) + ")");
    }
    return ok_(12, "C12_PASS");
}

// ---------------------------------------------------------------------------
// C13 — Duration fits cadence (avoid runaway step counts)
// ---------------------------------------------------------------------------
ClauseResult clause_c13_duration_vs_cadence(const TemplateInput& in) {
    if (in.duration_s <= 0.0 || in.dt_sim_s <= 0.0) {
        return ok_(13, "C13_SKIPPED");  // C9 will catch these
    }
    const Scalar n_steps = in.duration_s / in.dt_sim_s;
    constexpr Scalar MAX_STEPS = 1.0e7;  // ~10 M steps
    if (n_steps > MAX_STEPS) {
        return err_(13, "C13_STEPS_TOO_LARGE",
                    "n_steps (" + fmt_(n_steps) + ") exceeds limit 1e7");
    }
    return ok_(13, "C13_PASS");
}

// ---------------------------------------------------------------------------
// C14 — Timing budget (loop rate vs dt)
// ---------------------------------------------------------------------------
ClauseResult clause_c14_timing_budget(const TemplateInput& in) {
    if (in.loop_rate_hz <= 0.0 || in.dt_sim_s <= 0.0) {
        return ok_(14, "C14_SKIPPED");  // C9 will catch
    }
    // GNC loop period must be at least the simulator step (can't beat dt).
    const Scalar loop_dt = 1.0 / in.loop_rate_hz;
    if (loop_dt < in.dt_sim_s - 1e-12) {
        return err_(14, "C14_LOOP_FASTER_THAN_DT",
                    "loop period (1/loop_rate = " + fmt_(loop_dt) +
                    ") faster than dt_sim (" + fmt_(in.dt_sim_s) + ")");
    }
    return ok_(14, "C14_PASS");
}

// ---------------------------------------------------------------------------
// Entry point
// ---------------------------------------------------------------------------
TemplateValidationReport validate_template(const TemplateInput& in) {
    TemplateValidationReport report;
    report.results.reserve(14);
    report.results.push_back(clause_c1_required_fields(in));
    report.results.push_back(clause_c2_mass_balance(in));
    report.results.push_back(clause_c3_inertia_spd(in));
    report.results.push_back(clause_c4_aero_coverage(in));
    report.results.push_back(clause_c5_static_margin(in));
    report.results.push_back(clause_c6_thrust_profile(in));
    report.results.push_back(clause_c7_fin_actuator_consistency(in));
    report.results.push_back(clause_c8_finite_numerics(in));
    report.results.push_back(clause_c9_scalar_bounds(in));
    report.results.push_back(clause_c10_frame_conventions(in));
    report.results.push_back(clause_c11_seeker_consistency(in));
    report.results.push_back(clause_c12_cg_consistency(in));
    report.results.push_back(clause_c13_duration_vs_cadence(in));
    report.results.push_back(clause_c14_timing_budget(in));

    for (const auto& r : report.results) {
        switch (r.severity) {
            case ClauseSeverity::Error:   ++report.error_count;   break;
            case ClauseSeverity::Warning: ++report.warning_count; break;
            case ClauseSeverity::Info:    ++report.info_count;    break;
        }
    }
    report.valid = (report.error_count == 0);
    return report;
}

}  // namespace jihad::templates
