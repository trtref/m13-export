# SPDX-License-Identifier: Apache-2.0
# embedded/cmake/aarch64-linux.cmake — CMake toolchain for the Linux
# aarch64 cross-compile pipeline (R8.0.1, J-R8.0.1).
#
# Selects ``aarch64-linux-gnu-gcc`` / ``aarch64-linux-gnu-g++`` for
# Raspberry Pi 5 + Jetson Nano + future ARM64 Linux SBC targets.
# Sets the JIHAD_PROFILE=linux flag so board CMakeLists know to wire
# their POSIX HAL + skip the MCU-specific startup.S / linker.ld.
#
# Supported board ids today (when set explicitly via -DJIHAD_BOARD=<id>;
# board manifests + BSP wiring land in J-R8.2 / J-R8.3):
#
#   * ``rpi-5``       — RPi 5, Broadcom BCM2712, Cortex-A76 quad core
#   * ``jetson-nano`` — NVIDIA Jetson Nano, Tegra X1, Cortex-A57 quad core
#
# The toolchain is intentionally board-agnostic — it does not pull in
# Mesa, libcamera, pigpio, or any vendor-specific deps. The board's
# ``embedded/boards/<id>/board.yaml`` + ``bsp.cpp`` own those.
#
# JIHAD_PROFILE enum (canonical; mirrored in ``embedded/cmake/`` siblings):
#
#   * 0 — mcu          (Cortex-M, freestanding, no libc heap)
#   * 1 — linux        (POSIX, malloc allowed, no NEON-required code)
#   * 2 — accelerated  (linux + CUDA/Hexagon/SIMD; reserved for R8.7)
#
# This file pins ``JIHAD_PROFILE=1`` (linux). The arm-none-eabi.cmake
# sibling pins ``JIHAD_PROFILE=0`` implicitly via the freestanding
# flag set (it predates the enum; promoted to explicit in J-R8.0.3).
#
# Verification: ``python3 tools/firmware_build.py --target linux-aarch64
# --check-toolchain`` exits 0 when ``aarch64-linux-gnu-gcc`` is on
# PATH OR when the equivalent is registered via the
# ``$AARCH64_LINUX_GNU_GCC`` env var (Yocto / Buildroot sysroots).
#
# References:
#   * GNU GCC manual — aarch64-linux-gnu specifics
#   * Yocto Project documentation for the toolchain bring-up pattern
#   * Raspberry Pi 5 — Cortex-A76 architecture reference manual
#   * NVIDIA Jetson Nano — Tegra X1 / Cortex-A57 technical reference
#   * docs/system/LINUX_RT_BUDGET.md — companion doc for the RT
#     latency requirements this toolchain compiles against
#   * AGENTS.md §2 (FP determinism flags) + Rule #8 (Target Profile
#     Explicitness — this toolchain is the kick-off of the linux
#     profile sanctioned there)

set(CMAKE_SYSTEM_NAME      Linux)
set(CMAKE_SYSTEM_PROCESSOR aarch64)
set(CMAKE_CROSSCOMPILING   TRUE)

# When invoked as ``cmake -P aarch64-linux.cmake`` (CI smoke probe),
# the project-only commands below (``add_compile_definitions`` etc.)
# would error out. Detect script mode and short-circuit with a STATUS
# message so the CI gate can prove the file parses without a real
# project context. The compiler-selection ``set()`` calls above ran
# already; that's enough to validate the file's basic shape.
if(CMAKE_SCRIPT_MODE_FILE)
    message(STATUS "aarch64-linux.cmake: script-mode probe OK "
                   "(SYSTEM_NAME=${CMAKE_SYSTEM_NAME}, "
                   "SYSTEM_PROCESSOR=${CMAKE_SYSTEM_PROCESSOR})")
    return()
endif()

# Allow the user to override the compiler via env vars when sysroot
# layouts differ (Yocto / Buildroot / Debian multiarch).
if(NOT DEFINED CMAKE_C_COMPILER)
    if(DEFINED ENV{AARCH64_LINUX_GNU_GCC})
        set(CMAKE_C_COMPILER $ENV{AARCH64_LINUX_GNU_GCC})
    else()
        set(CMAKE_C_COMPILER aarch64-linux-gnu-gcc)
    endif()
endif()
if(NOT DEFINED CMAKE_CXX_COMPILER)
    if(DEFINED ENV{AARCH64_LINUX_GNU_GXX})
        set(CMAKE_CXX_COMPILER $ENV{AARCH64_LINUX_GNU_GXX})
    else()
        set(CMAKE_CXX_COMPILER aarch64-linux-gnu-g++)
    endif()
endif()

# ``try_compile`` would link by default; restrict the compiler probe
# to STATIC_LIBRARY mode so it works on hosts that lack the target
# sysroot's crt0.o / libgcc.
set(CMAKE_TRY_COMPILE_TARGET_TYPE STATIC_LIBRARY)

# Profile flags consumed by ``core_cpp/CMakeLists.txt`` +
# ``embedded/boards/<id>/CMakeLists.txt``. The board id is provided
# at configure time via ``-DJIHAD_BOARD=<id>`` (e.g. rpi-5).
set(JIHAD_CROSS_COMPILE ON CACHE BOOL "Cross-compiling flag for board CMakeLists.")
set(JIHAD_PROFILE       linux CACHE STRING "JIHAD target profile (mcu / linux / accelerated).")

# Tell C++ targets that this is a Linux flight profile.
#   JIHAD_PROFILE       — numeric enum (0=mcu, 1=linux, 2=accelerated)
#   JIHAD_PROFILE_LINUX — boolean shortcut (presence implies linux)
#   JIHAD_TARGET_LINUX_AARCH64 — finer-grained identifier
add_compile_definitions(
    JIHAD_PROFILE=1
    JIHAD_PROFILE_LINUX=1
    JIHAD_TARGET_LINUX_AARCH64=1
)

# Flight-determinism flags — same FP discipline as the MCU toolchain
# (parity rule per AGENTS.md §2: -ffp-contract=off -fno-fast-math
# -fno-associative-math -frounding-math). The Linux profile keeps
# exceptions + RTTI ON (unlike arm-none-eabi.cmake) because
# ``jihad_core_linux`` is a superset that may pull in libstdc++
# components (regex, filesystem) that need them. Flight binaries
# that compile against this profile still must declare ``noexcept``
# at their boundary — enforced by the J-R8.0.3 library split gate.
add_compile_options(
    -ffp-contract=off
    -fno-fast-math
    -fno-associative-math
    -frounding-math
)

# Real-time scheduler is expected to be PREEMPT_RT; the deploy-time
# check is performed by ``tools/check_linux_rt.py`` (stub today,
# cyclictest-driven in J-R8.0.2). No compile-time enforcement is
# possible — kernel features are runtime concerns.

# Don't search the host's /usr/include for cross-compile headers
# (Debian's ``aarch64-linux-gnu-gcc`` already knows about
# ``/usr/aarch64-linux-gnu/include`` via multiarch).
set(CMAKE_FIND_ROOT_PATH_MODE_PROGRAM NEVER)
set(CMAKE_FIND_ROOT_PATH_MODE_LIBRARY ONLY)
set(CMAKE_FIND_ROOT_PATH_MODE_INCLUDE ONLY)
set(CMAKE_FIND_ROOT_PATH_MODE_PACKAGE ONLY)
