// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential

//
// jihad/common/no_exceptions.hpp — exception/trap policy switch.
//
//
// Origin (R7.3.3c): several code paths surface their failure modes via
// C++ exceptions (LqrController / LqrScheduler throwing ctors, dare.cpp
// throwing wrapper, quaternion.cpp, control.cpp::PhaseDrivenAutopilot,
// types.cpp). 47+ host tests that exercise those paths rely on the
// throws.
//
// AGENTS.md Rule #8 forbids exceptions on the `mcu` profile. The ARM
// canary STRICT mode (`JIHAD_ARM_CANARY_STRICT=1`) compiles with
// `-fno-exceptions -fno-rtti`, so the compiler rejects any `throw`.
//
// This header is the single place that resolves that tension. It
// defines two macros whose expansion is keyed on `__cpp_exceptions`:
//
//   * JIHAD_THROW_OR_TRAP(...) — `throw <expr>` when exceptions are
//     enabled; a noexcept `__builtin_trap()` (no diagnostic print)
//     when they are disabled.
//   * JIHAD_ASSERT_FAIL(msg)   — the failure leg of JIHAD_ASSERT
//     (jihad/common/assert.hpp): a typed throw on the host, a direct
//     trap on freestanding (no exception object, no <string>).
//
// Status (not a temporary shim anymore): the throw-or-trap macro has
// become the project-wide fail-loud mechanism (Rule #12/#13). It is
// consumed by ~100 flight_essential / flight_optional TUs — atmosphere,
// aerodynamics, mass_properties, equations_of_motion, control,
// guidance, closed_loop_runner, the EKF/UKF/CKF filters, etc. It is
// permanent infrastructure, not a transitional helper for design-only
// translation units.
//
// Behaviour by build:
//   * Host (exceptions on): the throw path behaves exactly as before,
//     so the ~50 legacy tests that match on exception substrings keep
//     passing.
//   * ARM STRICT (exceptions off): the failure path is a trap instead
//     of a throw — the linker accepts it without `-fexceptions`, and a
//     violated invariant halts the core so the hardware watchdog drives
//     the vehicle to a safe state.
//
// @req SR-CTL-LQR-LOADER-003 — R7.3.3c

#pragma once

// This header also provides `JIHAD_ASSERT_FAIL(msg_literal)` — the
// failure leg used by `JIHAD_ASSERT` (jihad/common/assert.hpp). Unlike
// `JIHAD_THROW_OR_TRAP`, which forces the caller to build a (possibly
// heap-allocating) exception object even on the trap path, this macro
// takes a `const char*` compile-time string literal. On the freestanding
// path it therefore constructs no `std::string` / `std::invalid_argument`
// and pulls in no `<string>` / `<stdexcept>` dependency — it just traps.
//
// Include contract: this header includes <stdexcept> ONLY on the
// exceptions build (needed for the JIHAD_ASSERT_FAIL throw below). On
// the no-exceptions build it deliberately does NOT — freestanding / ARM
// toolchains may not ship <stdexcept>. A translation unit that passes a
// std:: exception type to JIHAD_THROW_OR_TRAP (e.g.
// `JIHAD_THROW_OR_TRAP(std::invalid_argument(msg))`) must therefore
// include the matching header itself; the throw expression is still
// evaluated on the trap path (the object is constructed and discarded),
// it is simply never thrown.

#if defined(__cpp_exceptions) && __cpp_exceptions

  #include <stdexcept>

  // Host build — exceptions enabled. Behave like a normal throw.
  #define JIHAD_THROW_OR_TRAP(...) throw __VA_ARGS__

  // Assertion failure leg — throw a typed exception carrying the
  // compile-time message literal. The calling factory / test boundary
  // catches it and turns it into a rejection (Rule #13).
  #define JIHAD_ASSERT_FAIL(msg_literal) throw ::std::invalid_argument(msg_literal)

#else

namespace jihad::detail {

// Assertion failure leg on freestanding / ARM STRICT (`-fno-exceptions`).
// `__builtin_trap()` resolves without C++ exception unwind tables; on
// Cortex-M7 it lowers to a `udf` instruction, after which the hardware
// watchdog drives the vehicle to a safe state. The message literal stays
// in `.rodata` for a debugger / core dump but costs no heap. `[[noreturn]]`
// keeps the `do { } while (0)` assertion site flow-correct.
[[noreturn]] inline void assert_trap([[maybe_unused]] const char* msg) noexcept {
    __builtin_trap();
}

}  // namespace jihad::detail

  // Freestanding / ARM STRICT — exceptions disabled. Two kinds of call
  // site land here:
  //   * legacy throwing ctors (LqrController, dare.cpp, ...) — NOT
  //     reached in the flight binary, which builds them via the noexcept
  //     factories (R7.3.3a/b/c);
  //   * JIHAD_ASSERT / envelope checks — deliberately reachable as the
  //     fail-stop leg (Rule #12/#13): a violated invariant traps.
  //
  // The argument is still evaluated (so call-site variables stay "used")
  // and then control halts via `__builtin_trap()`; there is no
  // diagnostic print on this path. The builtin lets the linker resolve
  // the site without C++ exception unwind tables; on Cortex-M7 it lowers
  // to a `udf` instruction, after which the hardware watchdog drives the
  // vehicle to a safe state. Rule #21 bans most `__builtin_*`, but a
  // hardware trap has no portable ISO equivalent (`std::abort` needs the
  // C runtime and is not a true fault) — this is the justified deviation.
  #define JIHAD_THROW_OR_TRAP(...) (static_cast<void>(__VA_ARGS__), __builtin_trap())

  // Assertion failure leg — trap directly, no exception-object build.
  #define JIHAD_ASSERT_FAIL(msg_literal) (::jihad::detail::assert_trap(msg_literal))

#endif
