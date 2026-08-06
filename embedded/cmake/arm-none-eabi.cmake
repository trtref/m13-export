# SPDX-License-Identifier: Apache-2.0
# embedded/cmake/arm-none-eabi.cmake — CMake toolchain file for the
# ARM Cortex-M cross-compile pipeline (Phase 15 J-15.2 + R2.1.4).
#
# Selects ``arm-none-eabi-gcc`` and the right ``-mcpu``/``-mfpu``
# flags per target.
#
# R2.1.4 (2026-05-08): the toolchain now prefers ``-DJIHAD_BOARD=<id>``
# over the older ``-DJIHAD_TARGET_MCU=<id>``.  When ``JIHAD_BOARD`` is
# set, the MCU profile is derived from the board manifest under
# embedded/boards/<id>/board.yaml (parsed by the parent CMakeLists at
# add_subdirectory time).  ``JIHAD_TARGET_MCU`` remains supported for
# legacy callers but emits a deprecation warning.
#
# Sets the JIHAD_CROSS_COMPILE flag so board CMakeLists know to wire
# their linker.ld / startup.S to the firmware link step.
#
# Supported MCU ids today (when set explicitly):
#
#   * ``stm32h7``    — Cortex-M7F, fpv5-d16, hard ABI (default)
#   * ``stm32h743vi``— alias of stm32h7 (same core)
#   * ``stm32h7m4``  — Cortex-M4F variant for dual-core H7 secondary
#   * ``cortexm7``   — generic Cortex-M7F (no MCU-specific defines)
#
# The toolchain is intentionally MCU-aware but vendor-agnostic — it
# does not pull in HAL libraries or vendor-specific defines. That is
# the active board's responsibility (``embedded/boards/<id>/``).

set(CMAKE_SYSTEM_NAME Generic)
set(CMAKE_SYSTEM_PROCESSOR arm)
set(CMAKE_CROSSCOMPILING TRUE)

# Locate the cross binaries.  We rely on PATH because that's how the
# Debian / Ubuntu / Arch packages of arm-none-eabi-* expose them.
find_program(JIHAD_ARM_GCC      arm-none-eabi-gcc      REQUIRED)
find_program(JIHAD_ARM_GXX      arm-none-eabi-g++      REQUIRED)
find_program(JIHAD_ARM_AS       arm-none-eabi-as       REQUIRED)
find_program(JIHAD_ARM_OBJCOPY  arm-none-eabi-objcopy  REQUIRED)
find_program(JIHAD_ARM_SIZE     arm-none-eabi-size     REQUIRED)

set(CMAKE_C_COMPILER   "${JIHAD_ARM_GCC}")
set(CMAKE_CXX_COMPILER "${JIHAD_ARM_GXX}")
set(CMAKE_ASM_COMPILER "${JIHAD_ARM_GCC}")
set(CMAKE_OBJCOPY      "${JIHAD_ARM_OBJCOPY}" CACHE FILEPATH "objcopy" FORCE)
set(CMAKE_SIZE         "${JIHAD_ARM_SIZE}"    CACHE FILEPATH "size"    FORCE)

# CMake's ``try_compile`` would link by default and fail without our
# linker script.  Use ``STATIC_LIBRARY`` mode for the compiler probe.
set(CMAKE_TRY_COMPILE_TARGET_TYPE STATIC_LIBRARY)

# ---------------------------------------------------------------------------
# Per-target MCU flags
#
# Resolution order (R2.1.4):
#   1. If JIHAD_BOARD is set, parse boards/<id>/board.yaml and use the
#      mcu.family field.  This is the preferred path.
#   2. Else if JIHAD_TARGET_MCU is set, use it directly (legacy compat).
#   3. Else default to stm32h7 (also legacy).
# ---------------------------------------------------------------------------
set(JIHAD_CROSS_COMPILE ON CACHE BOOL "Cross-compiling flag for board CMakeLists.")

if(DEFINED JIHAD_BOARD AND NOT "${JIHAD_BOARD}" STREQUAL "")
    set(_jihad_board_yaml
        "${CMAKE_CURRENT_LIST_DIR}/../boards/${JIHAD_BOARD}/board.yaml")
    if(NOT EXISTS "${_jihad_board_yaml}")
        message(FATAL_ERROR
            "Toolchain: JIHAD_BOARD='${JIHAD_BOARD}' but no manifest at "
            "${_jihad_board_yaml}. Create the board first (R2.1.2).")
    endif()
    file(READ "${_jihad_board_yaml}" _jihad_board_yaml_text)
    # Minimal grep — enough to extract the MCU family for toolchain selection.
    # The full schema validation happens in tools/board_manifest_validator.py.
    string(REGEX MATCH "family:[ \t]*([a-z0-9_-]+)"
           _match "${_jihad_board_yaml_text}")
    set(JIHAD_TARGET_MCU "${CMAKE_MATCH_1}" CACHE STRING
        "Derived from board manifest" FORCE)
    if(NOT JIHAD_TARGET_MCU)
        message(FATAL_ERROR
            "board.yaml for ${JIHAD_BOARD} has no mcu.family field.")
    endif()
    message(STATUS "Toolchain: derived JIHAD_TARGET_MCU='${JIHAD_TARGET_MCU}' "
                   "from boards/${JIHAD_BOARD}/board.yaml")
elseif(DEFINED JIHAD_TARGET_MCU AND NOT "${JIHAD_TARGET_MCU}" STREQUAL "")
    message(WARNING
        "JIHAD_TARGET_MCU is deprecated (R2.1.4). "
        "Use -DJIHAD_BOARD=<id> instead. Continuing with legacy path.")
else()
    set(JIHAD_TARGET_MCU "stm32h7" CACHE STRING "MCU profile")
endif()

if(JIHAD_TARGET_MCU STREQUAL "stm32h7" OR
   JIHAD_TARGET_MCU STREQUAL "stm32h743vi")
    set(JIHAD_MCU_CFLAGS
        "-mcpu=cortex-m7 -mthumb -mfpu=fpv5-d16 -mfloat-abi=hard")
elseif(JIHAD_TARGET_MCU STREQUAL "stm32h7m4")
    set(JIHAD_MCU_CFLAGS
        "-mcpu=cortex-m4 -mthumb -mfpu=fpv4-sp-d16 -mfloat-abi=hard")
elseif(JIHAD_TARGET_MCU STREQUAL "cortexm7")
    set(JIHAD_MCU_CFLAGS "-mcpu=cortex-m7 -mthumb")
else()
    message(FATAL_ERROR
        "JIHAD_TARGET_MCU='${JIHAD_TARGET_MCU}' not recognised. "
        "Valid: stm32h7, stm32h743vi, stm32h7m4, cortexm7.")
endif()

# Common freestanding + determinism flags. Each ``set()`` here MUST
# be a single quoted string — multi-arg ``set()`` builds a CMake list
# whose ``;`` separators leak into the compile command line.
#
# ``-fno-exceptions`` / ``-fno-rtti`` shrink the C++ code-gen and
# rule out heap fallbacks that the linker would otherwise have to
# provide. The 4 AGENTS.md §2 determinism flags
# (-ffp-contract=off -fno-fast-math -fno-associative-math -frounding-math)
# match the x86 host + aarch64 + WASM builds so the firmware axis produces
# bit-identical maths (R2 4-axis parity, J-FIX-AUDIT-2026-06-29 Finding #16).
set(JIHAD_FREESTANDING_CFLAGS "${JIHAD_MCU_CFLAGS} -ffreestanding -fno-builtin -ffunction-sections -fdata-sections -ffp-contract=off -fno-fast-math -fno-associative-math -frounding-math")

set(CMAKE_C_FLAGS_INIT       "${JIHAD_FREESTANDING_CFLAGS} -fno-common")
set(CMAKE_CXX_FLAGS_INIT     "${JIHAD_FREESTANDING_CFLAGS} -fno-exceptions -fno-rtti")
set(CMAKE_ASM_FLAGS_INIT     "${JIHAD_MCU_CFLAGS}")
set(CMAKE_EXE_LINKER_FLAGS_INIT "${JIHAD_MCU_CFLAGS} -nostartfiles -Wl,--gc-sections")

# We don't want the cross compiler to find host libraries / headers.
set(CMAKE_FIND_ROOT_PATH_MODE_PROGRAM NEVER)
set(CMAKE_FIND_ROOT_PATH_MODE_LIBRARY ONLY)
set(CMAKE_FIND_ROOT_PATH_MODE_INCLUDE ONLY)
set(CMAKE_FIND_ROOT_PATH_MODE_PACKAGE ONLY)
