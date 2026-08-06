/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential

//
// jihad/gnc/lqr_error.hpp — LQR error codes (noexcept status pattern).
//
// Existing LQR code surfaces errors via C++ exceptions
// (LqrConfigError, DareConvergenceError, ...). AGENTS.md Rule #8
// forbids exceptions on the `mcu` profile, and the R7.3.0 canary
// build (`tools/check_arm_canary.sh`) confirmed today that the
// LqrController constructor cannot be cross-compiled cleanly with
// `-fno-exceptions -fno-rtti` until every throw site is replaced.
//
// R7.3.3a introduces this enum + a `LqrController::load_from_table`
// noexcept factory that uses it. R7.3.3b/c will migrate the
// remaining 24 throw sites (R7.3.3 split decision, 2026-05-18).
//
// The enum is deliberately small + flat: every value is a single
// well-scoped failure mode an operator can reason about (no aggregate
// "bad input"). Adding a value is additive and reserves a new
// integer slot — old callers stay compatible.
//
// @req SR-CTL-LQR-LOADER-001 — R7.3.3a / P1c.3a

#pragma once

#include <cstdint>

namespace jihad::gnc {

// ---------------------------------------------------------------------------
// LqrError — uint8 enum returned by every noexcept LQR factory /
// validator.
//
// Numerical values are STABLE — operators may pin to them in audit
// logs. Adding a new value is fine; renumbering or removing existing
// values is a breaking change.
// ---------------------------------------------------------------------------
// CLOSED-ENUM (Rule #24): adding LqrError requires:
//   - lqr_error.cpp::lqr_error_name() switch (operators rely on the name)
//   - lqr_controller.cpp / lqr_scheduler.cpp throw-site replacement
//   - test_lqr_controller.cpp + test_lqr_scheduler.cpp (regression names)
//   - DAL B reviewer pass (audit-log stable values; renumber = breaking)
// Rationale: 18 values cover the complete LQR failure taxonomy
// (caller-contract / shape / dim / solver / param). New values are
// additive (next slot, no renumber). Adding ≠ extension semantics — it
// requires a new well-scoped failure mode AND a matching audit-log
// entry. Renumbering existing values = breaking change (rejected).
enum class LqrError : std::uint8_t {
    Ok = 0,

    // Caller contract violations.
    NullOutput = 1,            // out_controller == nullptr
    NullTableHeader = 2,       // GainTableView::header is null
    NullTableAnchors = 3,      // GainTableView::anchors is null

    // Table-shape violations (loader passed something the caller
    // shouldn't have built).
    TableEmpty = 4,            // header->anchor_count == 0
    AnchorIndexOutOfRange = 5, // anchor_index >= anchor_count

    // Dimension contract violations between the gain table header
    // and what THIS LqrController instance expects (hard-coded
    // 6-state / 3-input regulator).
    BadStateDim = 6,           // header->state_dim != 6
    BadInputDim = 7,           // header->input_dim != 3

    // Future-reserved slots for R7.3.3b/c migrations (kept here so
    // the enum doesn't get renumbered when those land).
    BadKShape = 8,             // K matrix not exactly 3×6 (defensive)
    BadPShape = 9,             // P matrix not exactly 6×6 (defensive)
    NonFiniteAnchor = 10,      // anchor contains NaN / Inf

    // Catch-all for R7.3.3b/c migrations from DARE / quaternion etc.
    SolverDidNotConverge = 11, // DARE convergence failure (R7.3.3c)
    NonStabilisable = 12,      // (A, B) pair not stabilisable (R7.3.3c)
    DegenerateQuaternion = 13, // quaternion-axis degeneracy (R7.3.3c)

    // R7.3.3b — LQR factory failures (replaces throws in
    // lqr_controller.cpp::require_shape and lqr_scheduler.cpp).
    BadParamShape = 14,        // LqrControllerParams A/B/Q/R dim mismatch
    NonFiniteQueryMach = 15,   // LqrScheduler::query(mach) with NaN/Inf
    DuplicateMach = 16,        // Two schedule points share the same Mach
    ScheduleEmpty = 17,        // LqrScheduler built from empty point list
    PNotSymmetric = 18,        // gain-table P anchor is not symmetric
    PNotPositiveSemidefinite = 19, // gain-table P anchor has a negative eigenvalue
    GainTableGridMismatch = 20, // anchor_count != mach_count*altitude_count
    ArtifactIdentityMismatch = 21, // table vehicle_id != loaded catalog id
    BadMomentLimit = 22,       // non-finite or non-positive moment_max
    BadArtifactModel = 23,     // A/B/dt/unit/frame/source metadata invalid
};

// ---------------------------------------------------------------------------
// lqr_error_name — diagnostic string (host logs, test failure
// messages). noexcept + returns a pointer into static storage so it
// is safe to call from any context.
//
// Unknown enum values return "LqrError::Unknown" rather than a
// nullptr — the contract is "always something to log".
// ---------------------------------------------------------------------------
const char* lqr_error_name(LqrError e) noexcept;

}  // namespace jihad::gnc
