# SPDX-License-Identifier: Apache-2.0
#
# Rule #39 — one initialization-warning contract for every C++ flight axis.
#
# Include this file from a project root, then call
# `jihad_enable_initialization_discipline()` before declaring targets.

include_guard(GLOBAL)
include(CheckCXXCompilerFlag)

function(jihad_enable_initialization_discipline)
    if(NOT CMAKE_CXX_COMPILER_ID MATCHES "GNU|Clang")
        message(FATAL_ERROR
            "Rule #39 has no initialization-warning contract for "
            "CXX compiler '${CMAKE_CXX_COMPILER_ID}'.")
    endif()

    add_compile_options(
        "$<$<COMPILE_LANGUAGE:CXX>:-Werror=uninitialized>")

    if(CMAKE_CXX_COMPILER_ID STREQUAL "GNU")
        add_compile_options(
            "$<$<COMPILE_LANGUAGE:CXX>:-Werror=maybe-uninitialized>")
    else()
        add_compile_options(
            "$<$<COMPILE_LANGUAGE:CXX>:-Werror=sometimes-uninitialized>")
    endif()

    # Defense in depth only: GCC 12+ and current Clang/Emscripten support this
    # flag, while the pinned Cortex-M GCC 10.3 does not. The compiler warnings
    # and clang-tidy gate above remain mandatory on every compiler. Never add a
    # compatibility flag which merely masks an unsupported toolchain.
    check_cxx_compiler_flag(
        "-ftrivial-auto-var-init=zero"
        JIHAD_CXX_HAS_TRIVIAL_AUTO_VAR_INIT_ZERO)
    if(JIHAD_CXX_HAS_TRIVIAL_AUTO_VAR_INIT_ZERO)
        add_compile_options(
            "$<$<COMPILE_LANGUAGE:CXX>:-ftrivial-auto-var-init=zero>")
        message(STATUS
            "Rule #39 defense-in-depth: -ftrivial-auto-var-init=zero enabled")
    else()
        message(STATUS
            "Rule #39 defense-in-depth unavailable on this compiler; "
            "mandatory warnings and clang-tidy remain active")
    endif()
endfunction()
