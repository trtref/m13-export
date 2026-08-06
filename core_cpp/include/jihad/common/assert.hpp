// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential

//
// jihad/common/assert.hpp — Runtime pre/post-condition checks.
//
// @req SR-CMN-ASSERT-001
//
// JIHAD_ASSERT(expr) implements the Holzmann Rule 5 inline-assertion-density
// requirement (AGENTS.md Rule #12). The Boolean `expr` must be side-effect free;
// it is evaluated exactly once.
//
// On violation the macro is fail-stop, NOT error-return (AGENTS.md Rule #13):
//   * host build (exceptions on):  throws std::invalid_argument, which the
//     calling factory / test boundary catches and turns into a rejection — that
//     catch IS the recovery path;
//   * ARM / freestanding STRICT (`-fno-exceptions`):  __builtin_trap() (a `udf`
//     on Cortex-M7) → the hardware watchdog drives the vehicle to a safe state.
//
// The message ("JIHAD_ASSERT failed: " #expr) is a compile-time string literal,
// so the freestanding path constructs no std::string and pulls in no
// <string>/<stdexcept> dependency (the throw/trap decision lives once in
// no_exceptions.hpp::JIHAD_ASSERT_FAIL — Rule #23).

#pragma once

#include "jihad/common/no_exceptions.hpp"

#define JIHAD_ASSERT(expr)                                                     \
    do {                                                                       \
        if (!(expr)) {                                                         \
            JIHAD_ASSERT_FAIL("JIHAD_ASSERT failed: " #expr);                  \
        }                                                                      \
    } while (0)
