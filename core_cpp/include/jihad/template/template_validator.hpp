/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// @req SR-MIS-011 @req SR-DES-001
// CATEGORY: design_only

//
// jihad/template/template_validator.hpp — 14-clause design template validator.
//
// Purpose:
//   A vehicle "template" (the structured data produced by Stage 1 + 2 of the
//   design wizard) must satisfy 14 independent clauses before it is allowed
//   to enter compilation. Each clause is a pure, side-effect-free check
//   that produces a ``ClauseResult``.
//
//   Clauses are numbered C1..C14 and grouped as:
//
//     Schema / existence
//       C1  — Required fields populated + sane strings
//       C7  — Fin count consistent (matches actuator slot count)
//       C14 — Timing budgets (loop_rate_hz ≥ dt_sim^-1)
//
//     Mass / inertia
//       C2  — Mass balance: mass_dry > 0, mass_propellant ≥ 0, total > 0
//       C3  — Inertia symmetric positive-definite, triangle-inequality
//       C12 — CG consistency (xcg_full > xcg_empty is acceptable per design)
//
//     Thrust / propulsion
//       C6  — Thrust profile time-monotonic, thrust non-negative, burn_time > 0
//
//     Aerodynamics
//       C4  — Aerodynamics coverage (S_ref > 0, L_ref > 0, diameter > 0)
//       C5  — Static margin positive (xcp > xcg)
//
//     Runtime
//       C8  — All numerics finite (no NaN/Inf)
//       C9  — Scalar bounds (physical ranges)
//       C10 — Frame conventions flag present (ned + body)
//       C11 — Seeker config self-consistent (enabled ⇔ kind set)
//       C13 — Duration fits the loop cadence (N_steps ≤ limit)
//
// API:
//   ``validate_template(TemplateInput)`` returns ``TemplateValidationReport``:
//     - vector of per-clause results
//     - aggregate ``valid`` flag (true iff no ``Error`` result)
//     - counters for error / warning / info
//
// All physics checks are implemented in pure C++ (no Eigen decompositions
// beyond eigenvalue computation for the inertia SPD test). The validator
// is ``constexpr``-friendly where possible; determinism is guaranteed.

#pragma once

#include <array>
#include <string>
#include <vector>

#include "jihad/common/types.hpp"

namespace jihad::templates {

// ---------------------------------------------------------------------------
// Input — minimal subset the validator needs (everything is read-only)
// ---------------------------------------------------------------------------

struct TemplateInput {
    // Identity
    std::string name;
    std::string family;       // e.g., "sounding-rocket", "interceptor"
    int         stages = 1;

    // Mass (kg)
    Scalar mass_dry        = 0.0;
    Scalar mass_propellant = 0.0;

    // Inertia tensor (kg·m²) — full and empty states, diagonal elements
    // plus xy/xz/yz cross terms (zero for axisymmetric rockets).
    Scalar Ixx_full  = 0.0, Iyy_full  = 0.0, Izz_full  = 0.0;
    Scalar Ixy_full  = 0.0, Ixz_full  = 0.0, Iyz_full  = 0.0;
    Scalar Ixx_empty = 0.0, Iyy_empty = 0.0, Izz_empty = 0.0;

    // Centers of mass (m from nose)
    Scalar xcg_full  = 0.0;
    Scalar xcg_empty = 0.0;

    // Aero reference (m²; m)
    Scalar S_ref  = 0.0;
    Scalar L_ref  = 0.0;
    Scalar D_body = 0.0;

    // Static margin (m) — (xcp - xcg) positive = stable
    Scalar xcp_full  = 0.0;
    Scalar xcp_empty = 0.0;

    // Thrust profile (time strictly monotonic increasing)
    std::vector<Scalar> thrust_times_s;
    std::vector<Scalar> thrust_newton;
    Scalar burn_time_s = 0.0;

    // Fins + actuators
    int fin_count       = 0;
    int actuator_count  = 0;  // number of actuator_refs

    // Runtime
    Scalar loop_rate_hz = 100.0;
    Scalar dt_sim_s     = 0.01;
    Scalar duration_s   = 30.0;

    // Frame convention flags
    bool frame_ned_declared  = true;
    bool frame_body_declared = true;

    // Seeker
    bool        seeker_enabled = false;
    std::string seeker_kind;  // "iir", "arh", "sal", "none" or ""
};

// ---------------------------------------------------------------------------
// Result types
// ---------------------------------------------------------------------------

// CLOSED-ENUM (Rule #24): adding ClauseSeverity requires:
//   - template_validator.cpp clause severity mapping per C1..C14
//   - test_template_validator.cpp + design-template UI
//   - DAL D reviewer pass (design-time template validation)
// Rationale: 3 levels (Info / Warning / Error) mirror the standard
// validation taxonomy used by cross_stage_coupling::Severity and other
// design-time validators. Consistent severity vocabulary across
// design tools.
enum class ClauseSeverity {
    Info,
    Warning,
    Error,
};

struct ClauseResult {
    int            clause_id = 0;      // 1..14 (C1..C14)
    ClauseSeverity severity  = ClauseSeverity::Info;
    std::string    code;               // stable machine-readable code
    std::string    message;            // human-readable description
};

struct TemplateValidationReport {
    std::vector<ClauseResult> results;
    bool valid         = true;
    int  error_count   = 0;
    int  warning_count = 0;
    int  info_count    = 0;
};

// ---------------------------------------------------------------------------
// Entry point
// ---------------------------------------------------------------------------

/// Run every clause (C1..C14) against ``input`` and return the full report.
/// Deterministic. No allocations outside the returned vector.
TemplateValidationReport validate_template(const TemplateInput& input);

// ---------------------------------------------------------------------------
// Per-clause functions — exposed for granular testing
// ---------------------------------------------------------------------------

[[nodiscard]] ClauseResult clause_c1_required_fields(const TemplateInput&);
[[nodiscard]] ClauseResult clause_c2_mass_balance(const TemplateInput&);
[[nodiscard]] ClauseResult clause_c3_inertia_spd(const TemplateInput&);
[[nodiscard]] ClauseResult clause_c4_aero_coverage(const TemplateInput&);
[[nodiscard]] ClauseResult clause_c5_static_margin(const TemplateInput&);
[[nodiscard]] ClauseResult clause_c6_thrust_profile(const TemplateInput&);
[[nodiscard]] ClauseResult clause_c7_fin_actuator_consistency(const TemplateInput&);
[[nodiscard]] ClauseResult clause_c8_finite_numerics(const TemplateInput&);
[[nodiscard]] ClauseResult clause_c9_scalar_bounds(const TemplateInput&);
[[nodiscard]] ClauseResult clause_c10_frame_conventions(const TemplateInput&);
[[nodiscard]] ClauseResult clause_c11_seeker_consistency(const TemplateInput&);
[[nodiscard]] ClauseResult clause_c12_cg_consistency(const TemplateInput&);
[[nodiscard]] ClauseResult clause_c13_duration_vs_cadence(const TemplateInput&);
[[nodiscard]] ClauseResult clause_c14_timing_budget(const TemplateInput&);

}  // namespace jihad::templates
