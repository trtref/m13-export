# SPDX-License-Identifier: Apache-2.0
#
# Rule #28 — one type-safety warning contract for every C++ flight axis.
#
# Include this file from a project root, then call
# `jihad_enable_type_safety_discipline()` before declaring targets.

include_guard(GLOBAL)

function(jihad_enable_type_safety_discipline)
    get_property(_jihad_rule28_enabled GLOBAL
        PROPERTY JIHAD_TYPE_SAFETY_DISCIPLINE_ENABLED)
    if(_jihad_rule28_enabled)
        return()
    endif()

    if(NOT CMAKE_CXX_COMPILER_ID MATCHES "GNU|Clang")
        message(FATAL_ERROR
            "Rule #28 has no type-safety warning contract for "
            "CXX compiler '${CMAKE_CXX_COMPILER_ID}'.")
    endif()

    # These diagnostics remain warnings in normal developer builds because the
    # repository has a sealed, shrinking legacy baseline.  The blocking
    # tools/check_type_safety.py gate runs the matching AST checks and rejects
    # any finding outside that baseline.  C-style casts are zero-debt and can
    # therefore be promoted directly to a compiler error.
    add_compile_options(
        "$<$<COMPILE_LANGUAGE:CXX>:-Werror=old-style-cast>"
        "$<$<COMPILE_LANGUAGE:CXX>:-Wnarrowing>"
        "$<$<COMPILE_LANGUAGE:CXX>:-Wconversion>"
        "$<$<COMPILE_LANGUAGE:CXX>:-Wnull-dereference>"
        "$<$<COMPILE_LANGUAGE:CXX>:-Wnon-virtual-dtor>"
        "$<$<COMPILE_LANGUAGE:CXX>:-Wunused-result>")

    set_property(GLOBAL
        PROPERTY JIHAD_TYPE_SAFETY_DISCIPLINE_ENABLED TRUE)
endfunction()
