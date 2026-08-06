#!/usr/bin/env bash
#
# J-R7.3.4b — Full Flight Library ARM Cross-Compile Gate
#
# Compiles the `jihad_core_flight` source set directly with
# arm-none-eabi-g++ + ar, bypassing the full CMake configuration so
# the gate stays fast and free of FetchContent overhead.
#
# J-AUDIT-GREEN (2026-07-04) — the TU list is now DERIVED from the
# `add_library(jihad_core_flight STATIC ...)` block in
# core_cpp/CMakeLists.txt instead of a hand-maintained copy (Rule #15:
# the hardcoded 82-TU list silently drifted — src/fdir/* was deleted,
# dare.cpp split into dare_kernel/dare_throwing, ~60 TUs were added —
# and the canary died at TU 31 without anyone noticing).
#
# Derivation rules:
#   * strip CMake comments
#   * drop TUs genex-guarded away from the bare-metal profile
#     ($<NOT:$<STREQUAL:${CMAKE_SYSTEM_NAME},Generic>> — posix_clock,
#     posix_scheduler, bridge_daemon)
#   * nlohmann_json TUs (gnc/registry.cpp, gnc/algorithm_registrations.cpp)
#     compile only when a nlohmann include dir is discoverable (the real
#     firmware build supplies it via FetchContent); otherwise they are
#     skipped with a loud warning.
#
# Usage:
#   ./tools/check_arm_canary.sh           # full gate
#   ./tools/check_arm_canary.sh --list    # print derived TU list, exit 0
#
# Exit codes:
#   0  canary green — ARM build + symbol audit OK
#   1  canary red   — compile or symbol audit failed
#
# @req SR-FLIGHT-SPLIT-001 — J-R7.3.4b
#
# SPDX-License-Identifier: Apache-2.0
set -euo pipefail

# ---------------------------------------------------------------------------
# Paths + toolchain
# ---------------------------------------------------------------------------
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
CORE="${ROOT}/core_cpp"
BUILD_DIR="${ROOT}/build-arm-canary"
ARM_CXX="${ARM_CXX:-arm-none-eabi-g++}"
ARM_AR="${ARM_AR:-arm-none-eabi-ar}"
ARM_NM="${ARM_NM:-arm-none-eabi-nm}"

if ! command -v "${ARM_CXX}" > /dev/null; then
    echo "ERROR: ${ARM_CXX} not on PATH. Install with:"
    echo "    sudo apt-get install gcc-arm-none-eabi"
    exit 1
fi

# Find Eigen — prefer system install, fall back to FetchContent dir.
EIGEN_INCLUDE=""
for cand in /usr/include/eigen3 /usr/local/include/eigen3 \
            "${ROOT}/build/_deps/eigen-src"; do
    if [[ -f "${cand}/Eigen/Dense" ]]; then
        EIGEN_INCLUDE="${cand}"
        break
    fi
done
if [[ -z "${EIGEN_INCLUDE}" ]]; then
    echo "ERROR: cannot find Eigen3 headers."
    echo "    apt-get install libeigen3-dev"
    exit 1
fi

# ---------------------------------------------------------------------------
# Flight source set — DERIVED from the add_library(jihad_core_flight ...)
# block in core_cpp/CMakeLists.txt (single source of truth, Rule #15).
# ---------------------------------------------------------------------------
derive_sources() {
    awk '/^add_library\(jihad_core_flight STATIC/,/^\)/' "${CORE}/CMakeLists.txt" \
        | sed 's/#.*//' \
        | while IFS= read -r line; do
            # Drop TUs excluded from the bare-metal (Generic) profile.
            if [[ "${line}" == *'NOT:$<STREQUAL:${CMAKE_SYSTEM_NAME},Generic'* ]]; then
                continue
            fi
            if [[ "${line}" =~ (src/[A-Za-z_0-9/]+\.cpp) ]]; then
                echo "${BASH_REMATCH[1]}"
            fi
        done | sort -u
}

mapfile -t SOURCES < <(derive_sources)

if (( ${#SOURCES[@]} < 100 )); then
    echo "ERROR: derived only ${#SOURCES[@]} TUs from CMakeLists.txt (expected ≥ 100)."
    echo "       The jihad_core_flight block parse is broken — fix derive_sources()."
    exit 1
fi

# nlohmann_json — header-only, supplied by FetchContent in real builds.
# The canary skips FetchContent for speed, so discover an existing copy.
NLOHMANN_INCLUDE=""
for cand in "${ROOT}"/embedded/build-*/_deps/nlohmann_json-src/single_include \
            "${ROOT}"/build*/_deps/nlohmann_json-src/single_include \
            "${CORE}"/build*/_deps/nlohmann_json-src/single_include \
            /usr/include; do
    if [[ -f "${cand}/nlohmann/json.hpp" ]]; then
        NLOHMANN_INCLUDE="${cand}"
        break
    fi
done

# TUs that require nlohmann_json (compile in the real firmware build where
# FetchContent supplies the header; skipped here only when undiscoverable).
NLOHMANN_TUS=(
    "src/gnc/registry.cpp"
    "src/gnc/algorithm_registrations.cpp"
)
if [[ -z "${NLOHMANN_INCLUDE}" ]]; then
    echo "WARNING: nlohmann/json.hpp not found — skipping ${#NLOHMANN_TUS[@]} TUs:"
    printf '    %s\n' "${NLOHMANN_TUS[@]}"
    filtered=()
    for src in "${SOURCES[@]}"; do
        keep=1
        for skip in "${NLOHMANN_TUS[@]}"; do
            [[ "${src}" == "${skip}" ]] && keep=0
        done
        (( keep )) && filtered+=("${src}")
    done
    SOURCES=("${filtered[@]}")
fi

if [[ "${1:-}" == "--list" ]]; then
    printf '%s\n' "${SOURCES[@]}"
    exit 0
fi

# Flags — match embedded/cmake/arm-none-eabi.cmake (stm32h7 profile).
MCU_FLAGS=(
    -mcpu=cortex-m7 -mthumb -mfpu=fpv5-d16 -mfloat-abi=hard
)
FREESTANDING_FLAGS=(
    -ffreestanding -fno-builtin
    -ffunction-sections -fdata-sections
    # Rule #20 FP determinism — all 4 flags (AGENTS.md §2), matching the
    # flight targets. Pre-J-AUDIT-GREEN only 2/4 were set here.
    -ffp-contract=off -fno-fast-math -fno-associative-math -frounding-math
)
CXX_FLAGS=(
    -std=c++17 -O2
    "${MCU_FLAGS[@]}"
    "${FREESTANDING_FLAGS[@]}"
    -DEIGEN_NO_IO=1
    -DEIGEN_NO_DEBUG=1
    -I"${CORE}/include"
    -I"${ROOT}/embedded"
    -I"${EIGEN_INCLUDE}"
)
if [[ -n "${NLOHMANN_INCLUDE}" ]]; then
    CXX_FLAGS+=( -I"${NLOHMANN_INCLUDE}" )
fi

if [[ "${JIHAD_ARM_CANARY_STRICT:-0}" == "1" ]]; then
    CXX_FLAGS+=( -fno-exceptions -fno-rtti )
    echo "==> Strict mode (Rule #8 audit): exceptions disabled."
fi

# ---------------------------------------------------------------------------
# Build
# ---------------------------------------------------------------------------
echo "==> J-R7.3.4b ARM flight library build (Cortex-M7F freestanding)"
echo "    toolchain:   ${ARM_CXX}"
echo "    eigen:       ${EIGEN_INCLUDE}"
echo "    build dir:   ${BUILD_DIR}"
echo "    sources:     ${#SOURCES[@]} TUs"
echo

rm -rf "${BUILD_DIR}"
mkdir -p "${BUILD_DIR}"

OBJECTS=()
for src in "${SOURCES[@]}"; do
    base="$(basename "${src}" .cpp)"
    dir="$(dirname "${src}" | tr '/' '_')"
    obj="${BUILD_DIR}/${dir}_${base}.o"
    echo "    compile  ${src}"
    "${ARM_CXX}" "${CXX_FLAGS[@]}" -c "${CORE}/${src}" -o "${obj}"
    OBJECTS+=("${obj}")
done

LIB="${BUILD_DIR}/libjihad_core_flight.a"
echo "    archive  $(basename "${LIB}")"
"${ARM_AR}" rcs "${LIB}" "${OBJECTS[@]}"

LIB_SIZE_KB="$(du -k "${LIB}" | cut -f1)"
echo
echo "==> Build OK — library size: ${LIB_SIZE_KB} KB"
echo

# ---------------------------------------------------------------------------
# Symbol audit — Rule #6 DARE boundary:
#   * load_from_table                     MUST be defined
#   * every DARE solver / param-solve path MUST be absent
# Mirrors tools/check_no_dare_in_flight_binary.py.
# ---------------------------------------------------------------------------
echo "==> Symbol audit (table loader present; all DARE symbols absent)"
ALL_SYMBOLS="$("${ARM_NM}" -C "${LIB}")"
LOAD_DEFINED=$(echo "${ALL_SYMBOLS}" | grep "LqrController::load_from_table" | awk '$2 == "T"' | wc -l)
if (( LOAD_DEFINED == 0 )); then
    echo "FAIL: LqrController::load_from_table is not defined (T)."
    exit 1
fi

DARE_LINES="$(echo "${ALL_SYMBOLS}" | grep -E "try_solve_dare|dare_status_name|jihad::math::solve_dare\(|LqrController::try_from_params" || true)"
if [[ -n "${DARE_LINES}" ]]; then
    echo "${DARE_LINES}" | sed 's/^/    /'
    echo "FAIL: offline DARE synthesis leaked into the flight library."
    exit 1
fi
echo "    no DARE solver symbols"

# ---------------------------------------------------------------------------
# Host-library reference audit
# ---------------------------------------------------------------------------
echo
echo "==> Host-library reference audit"
FORBIDDEN_PATTERNS=(
    "pthread_"
    "clock_gettime"
    "clock_nanosleep"
    "sched_setscheduler"
    "mlockall"
    "filesystem"
)
FOUND_FORBIDDEN=0
for pat in "${FORBIDDEN_PATTERNS[@]}"; do
    hits="$("${ARM_NM}" "${LIB}" | grep -E " U .*${pat}" || true)"
    if [[ -n "${hits}" ]]; then
        echo "FAIL: canary references host-only symbol pattern '${pat}':"
        echo "${hits}" | sed 's/^/    /'
        FOUND_FORBIDDEN=1
    fi
done
if (( FOUND_FORBIDDEN > 0 )); then
    exit 1
fi
echo "    no host-only references found ✅"

# ---------------------------------------------------------------------------
# Design-only leak audit — two layers:
#   1. CATEGORY tag audit: every compiled TU must carry
#      `// CATEGORY: flight_essential|flight_optional` (Rule #6). A
#      design_only or untagged TU in the flight list fails loudly.
#   2. Symbol denylist: known design_only class names must not appear
#      as defined symbols (belt-and-braces for header leaks).
# ---------------------------------------------------------------------------
echo
echo "==> Design-only leak audit — layer 1: CATEGORY tags"
FOUND_BAD_TAG=0
for src in "${SOURCES[@]}"; do
    tag="$(head -40 "${CORE}/${src}" | grep -m1 -oE 'CATEGORY: *[a-z_]+' | awk '{print $2}' || true)"
    case "${tag}" in
        flight_essential|flight_optional) ;;
        design_only)
            echo "FAIL: design_only TU compiled into flight library: ${src}"
            FOUND_BAD_TAG=1 ;;
        *)
            echo "FAIL: missing/unknown CATEGORY tag ('${tag:-none}') in flight TU: ${src}"
            FOUND_BAD_TAG=1 ;;
    esac
done
if (( FOUND_BAD_TAG > 0 )); then
    exit 1
fi
echo "    all ${#SOURCES[@]} TUs tagged flight_essential|flight_optional ✅"

echo
echo "==> Design-only leak audit — layer 2: symbol denylist"
DESIGN_PATTERNS=(
    "StabilityAnalyzer"
    "TrajectoryDesigner"
    "InterceptSolver"
    "TemplateValidator"
    "BalancedTruncation"
    "FaultInjector"
)
FOUND_DESIGN=0
for pat in "${DESIGN_PATTERNS[@]}"; do
    hits="$("${ARM_NM}" "${LIB}" | grep -E " [TtDd] .*${pat}" || true)"
    if [[ -n "${hits}" ]]; then
        echo "FAIL: flight library contains design_only symbol '${pat}':"
        echo "${hits}" | head -3 | sed 's/^/    /'
        FOUND_DESIGN=1
    fi
done
if (( FOUND_DESIGN > 0 )); then
    exit 1
fi
echo "    no design_only symbols found ✅"

echo
echo "==> J-R7.3.4b flight library GREEN ✅"
echo "    library: ${LIB} (${LIB_SIZE_KB} KB)"
echo "    TUs:     ${#SOURCES[@]}"
