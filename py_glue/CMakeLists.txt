cmake_minimum_required(VERSION 3.16)
project(jihad_py
    VERSION 0.1.0
    DESCRIPTION "JIHAD GNC Engine — Python bindings (pybind11)"
    LANGUAGES CXX
)

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)

if(NOT CMAKE_BUILD_TYPE)
    set(CMAKE_BUILD_TYPE Release)
endif()

include("${CMAKE_CURRENT_SOURCE_DIR}/../cmake/TypeSafetyDiscipline.cmake")
jihad_enable_type_safety_discipline()

# The FRG reference author runs the same native 6-DoF plant many times while
# solving launch geometry and base pitch.  Keep this as an explicit build
# profile: an accidentally cached ``-O0`` Release flag made the legal gate take
# roughly 80 minutes even though the candidate loop and its terminal event are
# already native C++.  The profile changes code generation only; the four
# deterministic floating-point flags below remain mandatory.
option(
    JIHAD_REFERENCE_FAST_RUNNER
    "Build the deterministic optimized native runner used by the FRG reference gate"
    OFF
)

set(JIHAD_PY_REFERENCE_RUNNER_PROFILE "standard")
if(JIHAD_REFERENCE_FAST_RUNNER)
    if(NOT CMAKE_BUILD_TYPE STREQUAL "Release")
        message(FATAL_ERROR
            "JIHAD_REFERENCE_FAST_RUNNER requires CMAKE_BUILD_TYPE=Release")
    endif()
    if(CMAKE_CXX_FLAGS_RELEASE MATCHES "(^|[ ;])-O0($|[ ;])")
        message(FATAL_ERROR
            "JIHAD_REFERENCE_FAST_RUNNER refuses a Release cache containing -O0")
    endif()
    set(JIHAD_PY_REFERENCE_RUNNER_PROFILE "frg-optimized-deterministic-v2")
endif()

if(CMAKE_CXX_COMPILER_ID MATCHES "GNU|Clang")
    # All 4 AGENTS.md §2 determinism flags — match the core_cpp ground-truth so
    # the pybind axis (Python parity) is bit-identical (R2 4-axis parity,
    # J-FIX-AUDIT-2026-06-29 Finding #16). ULP ≤ 4 vs C++ depends on identical
    # FP code-gen, which requires all 4 flags, not just 2.
    add_compile_options(-Wall -Wextra -Wpedantic -ffp-contract=off -fno-fast-math -fno-associative-math -frounding-math)
endif()

set(CMAKE_POSITION_INDEPENDENT_CODE ON)

# ---------------------------------------------------------------------------
# Locate the C++ core (built or sources) and pybind11
# ---------------------------------------------------------------------------
# Add the core_cpp project as a sub-build so jihad_core is available.
add_subdirectory(${CMAKE_CURRENT_SOURCE_DIR}/../core_cpp jihad_core_build)

# pybind11 — system first, fallback to FetchContent.
find_package(pybind11 CONFIG QUIET)
if(NOT pybind11_FOUND)
    find_package(Python3 COMPONENTS Interpreter Development REQUIRED)
    execute_process(
        COMMAND ${Python3_EXECUTABLE} -c "import pybind11; print(pybind11.get_cmake_dir())"
        OUTPUT_VARIABLE pybind11_DIR_HINT
        OUTPUT_STRIP_TRAILING_WHITESPACE
        RESULT_VARIABLE _pyb_rc)
    if(_pyb_rc EQUAL 0 AND pybind11_DIR_HINT)
        set(pybind11_DIR ${pybind11_DIR_HINT})
        find_package(pybind11 CONFIG REQUIRED)
    else()
        include(FetchContent)
        FetchContent_Declare(
            pybind11
            GIT_REPOSITORY https://github.com/pybind/pybind11.git
            GIT_TAG v2.11.1
        )
        FetchContent_MakeAvailable(pybind11)
    endif()
endif()

find_package(Python3 COMPONENTS Interpreter Development REQUIRED)

set(_native_fingerprint_helper "${CMAKE_CURRENT_SOURCE_DIR}/tools/native_fingerprint.py")
set(_native_repo_root "${CMAKE_CURRENT_SOURCE_DIR}/..")
execute_process(
    COMMAND ${CMAKE_COMMAND} -E env
        PYTHONPATH=${CMAKE_CURRENT_SOURCE_DIR}
        ${Python3_EXECUTABLE}
        -c "from pathlib import Path; from tools.native_fingerprint import compute_fingerprint; print(compute_fingerprint(Path(r'${_native_repo_root}')))"
    OUTPUT_VARIABLE _native_build_fingerprint
    OUTPUT_STRIP_TRAILING_WHITESPACE
    RESULT_VARIABLE _native_fingerprint_rc
)
if(NOT _native_fingerprint_rc EQUAL 0 OR _native_build_fingerprint STREQUAL "")
    message(FATAL_ERROR "Failed to compute jihad_py build fingerprint using ${_native_fingerprint_helper}")
endif()

file(MAKE_DIRECTORY "${CMAKE_CURRENT_BINARY_DIR}/generated")
set(JIHAD_PY_BUILD_FINGERPRINT "${_native_build_fingerprint}")
set(JIHAD_PY_BUILD_TYPE "${CMAKE_BUILD_TYPE}")
configure_file(
    "${CMAKE_CURRENT_SOURCE_DIR}/bindings/native_build_fingerprint.hpp.in"
    "${CMAKE_CURRENT_BINARY_DIR}/generated/native_build_fingerprint.hpp"
    @ONLY
)

# ---------------------------------------------------------------------------
# Module
# ---------------------------------------------------------------------------
pybind11_add_module(jihad_py
    NO_EXTRAS  # disable LTO/strip — avoids known LTO+Eigen ABI issues
    bindings/jihad_py_module.cpp
)

target_link_libraries(jihad_py PRIVATE jihad_core)
target_include_directories(jihad_py PRIVATE "${CMAKE_CURRENT_BINARY_DIR}/generated")

if(JIHAD_REFERENCE_FAST_RUNNER)
    # The two physics libraries contain the hot 100 Hz candidate loop and stay
    # at O3.  jihad_py is a very large pybind-only translation unit: optimizing
    # that wrapper consumes more than 10 GiB and minutes without accelerating
    # the native plant.  O0/g0 keeps the conversion-only wrapper bounded while all deterministic
    # floating-point flags remain active.  The dedicated builder audits this
    # split profile and seals the resulting module hash in durable evidence.
    target_compile_options(jihad_core_flight PRIVATE -O3)
    target_compile_options(jihad_core_design PRIVATE -O3)
    target_compile_options(jihad_py PRIVATE -O0 -g0)
endif()

# J-H1-FAULT-WIRE — use --whole-archive to force all static archive members
# into the shared module. Without this, the linker may skip object files
# (like simulated_imu.cpp.o) whose symbols are only referenced transitively
# through other archive members (closed_loop_runner.cpp.o → SimulatedImu),
# leaving undefined vtable symbols at import time.
target_link_options(jihad_py PRIVATE
    "SHELL:-Wl,--whole-archive"
    "$<TARGET_FILE:jihad_core_design>"
    "$<TARGET_FILE:jihad_core_flight>"
    "SHELL:-Wl,--no-whole-archive"
)

# Install into m13_py/ next to setup.py for in-place import.
set_target_properties(jihad_py PROPERTIES
    LIBRARY_OUTPUT_DIRECTORY ${CMAKE_CURRENT_SOURCE_DIR}/m13_py
)

message(STATUS "------------- jihad_py configuration -------------")
message(STATUS "Build type      : ${CMAKE_BUILD_TYPE}")
message(STATUS "Reference runner: ${JIHAD_PY_REFERENCE_RUNNER_PROFILE}")
message(STATUS "Output dir      : ${CMAKE_CURRENT_SOURCE_DIR}/m13_py")
message(STATUS "--------------------------------------------------")
