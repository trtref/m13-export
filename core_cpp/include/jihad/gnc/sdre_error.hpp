/*
 *   Copyright (c) 2026
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential

//
// jihad/gnc/sdre_error.hpp — SDRE error codes (noexcept status pattern).
//
// Mirrors the `LqrError` taxonomy (jihad/gnc/lqr_error.hpp) for the SDRE
// autopilot's noexcept factory `SdreController::load_from_table`. AGENTS.md
// Rule #8 forbids exceptions on the `mcu` profile, so the tabulated
// gain-table loader (the only mcu-safe SDRE path) returns a status enum
// rather than throwing.
//
// The enum is deliberately small + flat — one well-scoped failure mode per
// value (no aggregate "bad input"). Values are STABLE `uint8_t`: operators
// may pin to them in audit logs; adding a value is additive (next slot, no
// renumber), removing / renumbering an existing value is a breaking change
// (Rule #24 closed-enum).
//
// @req SR-CTL-SDRE-005

#pragma once

#include <cstdint>

namespace jihad::gnc {

// ---------------------------------------------------------------------------
// SdreError — uint8 status returned by the SDRE noexcept factory.
//
// CLOSED-ENUM (Rule #24): adding a value requires the
// `sdre_error_name()` switch (sdre_error.cpp — operators rely on the
// name), the matching `load_from_table` branch, and a regression name in
// `test_sdre_controller.cpp`.
// ---------------------------------------------------------------------------
enum class SdreError : std::uint8_t {
    Ok = 0,

    // Caller contract violations.
    NullOutput = 1,             // out == nullptr
    NullTableHeader = 2,        // GainTableView::header is null
    NullTableAnchors = 3,       // GainTableView::anchors is null

    // Table-shape violations.
    TableEmpty = 4,             // header->anchor_count == 0
    AnchorIndexOutOfRange = 5,  // anchor_index >= anchor_count

    // Dimension contract (hard-coded 6-state / 3-input regulator).
    BadStateDim = 6,            // header->state_dim != 6
    BadInputDim = 7,            // header->input_dim != 3

    // Data integrity.
    NonFiniteAnchor = 8,        // anchor K/P contains NaN / Inf
};

// ---------------------------------------------------------------------------
// sdre_error_name — diagnostic string (host logs, test messages). noexcept,
// returns a pointer into static storage. Unknown values return
// "SdreError::Unknown" (the contract is "always something to log").
// ---------------------------------------------------------------------------
const char* sdre_error_name(SdreError e) noexcept;

}  // namespace jihad::gnc
