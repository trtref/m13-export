// SPDX-License-Identifier: Apache-2.0
//
// jihad/tests/test_i_fault_injector.cpp
//
// J-FAULT.0.3 (Phase 0 foundation per FAULT_INJECTION_MASTER_PLAN
// v1.2 §13). Smoke test for the IFaultInjector base interface +
// NullFaultInjector stub. Six tests:
//
//   1. Header compiles + links — implicit in this file building.
//   2. NullFaultInjector is constructible + destructible.
//   3. is_active(t) returns false for ANY t (Rule #20 — null stub
//      has no internal state, every call is bit-exact).
//   4. reset() is a no-op + does not throw.
//   5. name() + describe() return non-empty strings (Rule #36 —
//      no fabricated empty diagnostics; the stub identifies itself).
//   6. category() returns a valid FaultCategory enum value.
//
// The real fault implementations land in their per-category headers
// (sensor_fault_injector.hpp Phase 1, actuator_fault_injector.hpp
// Phase 2, …). This file ONLY validates the foundation interface
// contract — every later phase's contract tests build on top of it.
//
// @req SR-FAULT-INJECTOR-BASE-001
//
// Rule cross-refs:
//   * Rule #13 — describe() returns a non-empty string even for the
//     stub (no silent empty diagnostic).
//   * Rule #20 — is_active is deterministic + idempotent.
//   * Rule #23 — every fault inherits this interface; the stub proves
//     the interface is implementable without category coupling.
//   * Rule #30 — Liskov-style invariant checks here are the seed of
//     the full TYPED_TEST contract suite that lands per phase.
//   * Rule #59 — this is the gate-the-tester smoke test for the
//     foundation; 6 cases > Rule #59 minimum (5).

#include "jihad/sim/fault_injection/i_fault_injector.hpp"

#include <gtest/gtest.h>

#include <limits>
#include <memory>
#include <string>

namespace fi = jihad::sim::fault_injection;

// ─── Test 1 — Header compiles + namespace resolves ──────────────
TEST(IFaultInjectorSmoke, NamespaceAndTypesResolve) {
    // Compile-time checks: the enums exist + have the right size.
    static_assert(sizeof(fi::FaultCategory) == sizeof(char),
                  "FaultCategory must encode in 1 byte to match "
                  "FAULT_TAXONOMY.yaml::categories[].id single-letter ids");
    static_assert(sizeof(fi::FaultSubKind) == 1,
                  "FaultSubKind must encode in 1 byte (std::uint8_t)");
    // The interface is abstract — cannot be instantiated directly.
    static_assert(!std::is_constructible_v<fi::IFaultInjector>,
                  "IFaultInjector must remain pure-abstract; concrete classes "
                  "in per-category headers derive from it");
    EXPECT_EQ(static_cast<char>(fi::FaultCategory::Sensor), 'A');
    EXPECT_EQ(static_cast<char>(fi::FaultCategory::Atmospheric), 'O');
}

// ─── Test 2 — NullFaultInjector constructs + destructs ─────────
TEST(IFaultInjectorSmoke, NullFaultInjectorConstructsAndDestructs) {
    // Stack allocation
    fi::NullFaultInjector stack_stub;
    EXPECT_NE(stack_stub.name().data(), nullptr);

    // Heap allocation through the base pointer (verifies virtual
    // destructor) — Rule #28 type safety, Rule #23 reuse.
    std::unique_ptr<fi::IFaultInjector> heap_stub =
        std::make_unique<fi::NullFaultInjector>();
    EXPECT_NE(heap_stub.get(), nullptr);
    // unique_ptr destructor runs on scope exit — if the base destructor
    // were non-virtual, this would be undefined behaviour. The fact
    // that the test passes is the proof.
}

// ─── Test 3 — is_active is deterministic + always false for null ─
TEST(IFaultInjectorSmoke, NullIsActiveAlwaysFalse) {
    fi::NullFaultInjector stub;
    // Same query repeated must give same answer (Rule #20).
    EXPECT_FALSE(stub.is_active(0.0));
    EXPECT_FALSE(stub.is_active(0.0));

    // Wide range of timestamps — null never activates.
    EXPECT_FALSE(stub.is_active(-1.0));   // before t=0
    EXPECT_FALSE(stub.is_active(1.0));    // during nominal flight
    EXPECT_FALSE(stub.is_active(1e6));    // far future
    EXPECT_FALSE(stub.is_active(
        std::numeric_limits<double>::infinity()));
}

// ─── Test 4 — reset is a no-op + does not throw ─────────────────
TEST(IFaultInjectorSmoke, NullResetIsNoOpAndNoexcept) {
    fi::NullFaultInjector stub;
    // The reset() interface is noexcept; this must compile.
    static_assert(noexcept(stub.reset()),
                  "IFaultInjector::reset must be noexcept (Rule #26 — "
                  "no exceptions in the hot path)");

    // Multiple resets in a row remain valid + state unchanged.
    stub.reset();
    stub.reset();
    stub.reset();
    EXPECT_FALSE(stub.is_active(1.0));  // still inactive
}

// ─── Test 5 — name + describe return non-empty diagnostic strings ─
TEST(IFaultInjectorSmoke, DiagnosticStringsAreNonEmpty) {
    fi::NullFaultInjector stub;

    // Rule #36 — no fabricated empty diagnostic. Every injector must
    // identify itself.
    const auto name_view = stub.name();
    EXPECT_FALSE(name_view.empty()) << "name() returned an empty view";
    EXPECT_EQ(name_view, "null_fault_injector");

    const std::string desc = stub.describe();
    EXPECT_FALSE(desc.empty()) << "describe() returned an empty string";
    // The stub must identify itself as a stub (Rule #36 — honest
    // diagnostic, the operator/log reader knows this isn't a real
    // fault). The actual string is "no-op fault injector (smoke-test
    // stub)" — we check for "stub" as the load-bearing token.
    EXPECT_NE(desc.find("stub"), std::string::npos)
        << "describe() should identify itself as a stub; got: '" << desc << "'";

    // Stability — two calls return the same content.
    EXPECT_EQ(stub.describe(), stub.describe());
}

// ─── Test 6 — category + sub_kind enum values are valid ─────────
TEST(IFaultInjectorSmoke, CategoryAndSubKindAreValid) {
    fi::NullFaultInjector stub;

    // The stub returns FaultCategory::Sensor as a diagnostic-only
    // placeholder. Real category implementations override this.
    const auto cat = stub.category();
    EXPECT_EQ(cat, fi::FaultCategory::Sensor);

    // Default sub_kind is Injected (the dominant kind — 47 of 56
    // faults are injected).
    EXPECT_EQ(stub.sub_kind(), fi::FaultSubKind::Injected);
}
