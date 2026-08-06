cmake_minimum_required(VERSION 3.16)
project(jihad_embedded
    VERSION 0.1.0
    DESCRIPTION "JIHAD HAL + Drivers + Boards (Phase 6 + R2.1)"
    LANGUAGES C CXX)

# ---------------------------------------------------------------------------
# Project policies (mirror core_cpp settings for ABI / determinism)
# ---------------------------------------------------------------------------
set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)
set(CMAKE_POSITION_INDEPENDENT_CODE ON)

if(NOT CMAKE_BUILD_TYPE)
    set(CMAKE_BUILD_TYPE Release CACHE STRING "Build type" FORCE)
endif()

include("${CMAKE_CURRENT_SOURCE_DIR}/../cmake/InitializationDiscipline.cmake")
jihad_enable_initialization_discipline()
include("${CMAKE_CURRENT_SOURCE_DIR}/../cmake/TypeSafetyDiscipline.cmake")
jihad_enable_type_safety_discipline()

if(CMAKE_CXX_COMPILER_ID MATCHES "GNU|Clang")
    add_compile_options(-Wall -Wextra -Wpedantic -Wno-unused-parameter)
    # All 4 AGENTS.md §2 determinism flags — match core_cpp host + arm-none-eabi
    # firmware + aarch64 + WASM so the embedded-HAL host axis is bit-identical
    # (R2 4-axis parity, J-FIX-AUDIT-2026-06-29 Finding #16).
    add_compile_options(-ffp-contract=off -fno-fast-math -fno-associative-math -frounding-math)
endif()

# ---------------------------------------------------------------------------
# J-PIPELINE.E2E.24.1 — sliced-binary include flags (host mirror)
#
# The ARM firmware CMake (embedded/firmware/CMakeLists.txt) consumes the
# same JIHAD_INCLUDE_DEFS list to drop dormant GNC algorithms / seeker
# drivers from a FlightGncPackage-selected slice. We mirror the global
# add_compile_definitions here at the embedded-tree root so the HOST
# behavioural oracle — host_replay_axioms_probe, which compiles the same
# flight_bindings.cpp + navigation.{hpp,cpp} #if-guards — can be built
# fat (no defs) vs sliced (defs) and compared bit-for-bit by
# py_glue/tests/test_pipeline_equivalence_sliced_vs_fat.py (Phase 26).
#
# Default empty → host/sim/fat builds compile with NO -D flags, so the
# default-ON idiom (Rule #20/#101: #ifndef X / #define X 1) keeps every
# algorithm included unless explicitly sliced off.
set(JIHAD_INCLUDE_DEFS "" CACHE STRING
    "Semicolon list of JIHAD_INCLUDE_<ALGO>=0 defines for sliced host/bench builds")
if(JIHAD_INCLUDE_DEFS)
    add_compile_definitions(${JIHAD_INCLUDE_DEFS})
    message(STATUS "Sliced-binary include flags (host): ${JIHAD_INCLUDE_DEFS}")
endif()

# ---------------------------------------------------------------------------
# R2.1 — Board selection (.windsurfrules القاعدة الثانية: Hardware-First)
#
# JIHAD_BOARD picks the active board manifest under embedded/boards/<id>/.
# Empty (default) = host-only build with mocks; flight binaries refuse
# to link without a real board target.
#
# NOTE (v1.21): the board's `add_subdirectory(...)` call is deferred to
# **after** `enable_testing()` + GoogleTest discovery below so that any
# board-level integration tests (e.g. pixhawk-6x/tests/) can call
# `add_test(...)` against `JIHAD_HAL_BUILD_TESTS` and link to GTest.
# The validation block runs early to fail fast on a bad JIHAD_BOARD.
# ---------------------------------------------------------------------------
set(JIHAD_BOARD "" CACHE STRING
    "Active board id (subdirectory of embedded/boards/). Leave empty for host-only.")

if(JIHAD_BOARD)
    set(_jihad_board_dir "${CMAKE_CURRENT_SOURCE_DIR}/boards/${JIHAD_BOARD}")
    if(NOT IS_DIRECTORY "${_jihad_board_dir}")
        message(FATAL_ERROR
            "JIHAD_BOARD='${JIHAD_BOARD}' is not a directory under embedded/boards/. "
            "Available: see `ls embedded/boards/`.")
    endif()
    if(NOT EXISTS "${_jihad_board_dir}/board.yaml")
        message(FATAL_ERROR
            "embedded/boards/${JIHAD_BOARD}/board.yaml is missing. "
            "Every board MUST declare a manifest per .windsurfrules القاعدة الثانية.")
    endif()
    message(STATUS "JIHAD board target: ${JIHAD_BOARD}")
    message(STATUS "  manifest: ${_jihad_board_dir}/board.yaml")
    # add_subdirectory deferred — see the matching block after
    # enable_testing() below.
else()
    message(STATUS "JIHAD_BOARD not set — host-only embedded build (mocks).")
endif()

# ---------------------------------------------------------------------------
# Backend toggles
# ---------------------------------------------------------------------------
option(JIHAD_HAL_BUILD_TESTS "Build the embedded HAL unit tests" ON)
option(JIHAD_HAL_LINUX       "Enable the Linux/POSIX HAL backend" ON)
option(JIHAD_HAL_STM32       "Enable the STM32 HAL backend (stubs unless cross-compiled)" ON)
option(JIHAD_HAL_GNC_ADAPTER "Build the optional GNC ↔ HAL adapter (requires jihad_core)" ON)

# J-AUDIT-GREEN (2026-07-04, Rule #6/#13): mock HAL drivers are HOST-ONLY.
# Pre-fix they were compiled unconditionally into jihad_hal, so a cross-
# compiled flight binary could silently link (and silently FALL BACK to —
# see hal_factory.cpp) mock sensors. Default follows the build kind:
# host ⇒ ON (tests/bench need mocks), cross-compile ⇒ OFF. The linker is
# the enforcement gate: any flight-path reference to create_mock_hal() in
# a cross build now fails loud with an undefined-symbol error.
if(CMAKE_CROSSCOMPILING)
    option(JIHAD_HAL_MOCK "Compile the mock HAL backend (host-only)" OFF)
else()
    option(JIHAD_HAL_MOCK "Compile the mock HAL backend (host-only)" ON)
endif()
if(CMAKE_CROSSCOMPILING AND JIHAD_HAL_MOCK)
    message(FATAL_ERROR
        "JIHAD_HAL_MOCK=ON in a cross-compiled (flight) build. Mock HAL "
        "drivers must never reach a flight binary (Rule #6 / MOCK_DEBT). "
        "Drop -DJIHAD_HAL_MOCK=ON or build for host.")
endif()

# ---------------------------------------------------------------------------
# Sources — the public library always exposes the abstract interfaces +
# the protocol parsers.  The mock factory is HOST-ONLY (JIHAD_HAL_MOCK);
# per-platform sources are added conditionally below.
# ---------------------------------------------------------------------------
set(JIHAD_HAL_SOURCES
    hal/hal_factory.cpp
    hal/hal_driver_registry.cpp)

if(JIHAD_HAL_MOCK)
    list(APPEND JIHAD_HAL_SOURCES
        mock/mock_hal_factory.cpp
        mock/mock_hal_registrations.cpp)
endif()

if(JIHAD_HAL_LINUX)
    list(APPEND JIHAD_HAL_SOURCES
        linux/linux_timer.cpp
        linux/linux_serial.cpp
        linux/linux_spi.cpp
        linux/linux_i2c.cpp
        linux/linux_gpio.cpp
        linux/linux_can.cpp
        linux/linux_imu_serial.cpp
        linux/linux_gps_ubx.cpp
        linux/linux_servo_canopen.cpp
        linux/linux_comm_serial.cpp
        linux/linux_watchdog.cpp
        linux/linux_hal_factory.cpp)
endif()

if(JIHAD_HAL_STM32)
    list(APPEND JIHAD_HAL_SOURCES
        stm32/stm32_hal_factory.cpp
        stm32/stm32_hal_registrations.cpp)
endif()

add_library(jihad_hal STATIC ${JIHAD_HAL_SOURCES})

target_include_directories(jihad_hal
    PUBLIC ${CMAKE_CURRENT_SOURCE_DIR}
    # core_cpp/include — hal_driver_registry.cpp pulls in
    # jihad/common/no_exceptions.hpp (JIHAD_THROW_OR_TRAP, Rule #8
    # freestanding, J-PIPELINE.E2E.23.4.LINK-DEBT-CLOSE). The ARM firmware
    # build compiles this TU inside jihad_firmware, which inherits the path
    # transitively from jihad_core_flight; the host bench build compiles it
    # inside this jihad_hal static lib, which does NOT link core — so the
    # header-only macro path must be declared here or the host oracle build
    # (host_replay_axioms_probe) cannot configure.
    ${CMAKE_CURRENT_SOURCE_DIR}/../core_cpp/include)

# Per-backend define switches.
if(JIHAD_HAL_MOCK)
    target_compile_definitions(jihad_hal PUBLIC JIHAD_HAL_MOCK)
endif()
if(JIHAD_HAL_LINUX)
    target_compile_definitions(jihad_hal PUBLIC JIHAD_HAL_LINUX)
endif()
if(JIHAD_HAL_STM32)
    target_compile_definitions(jihad_hal PUBLIC JIHAD_HAL_STM32)
endif()
# pthread is needed for the std::thread reader loops in the Linux drivers.
find_package(Threads REQUIRED)
target_link_libraries(jihad_hal PUBLIC Threads::Threads)

# ---------------------------------------------------------------------------
# GoogleTest — discovered up-front so both the adapter and the main test
# tree can rely on it being in scope.
# ---------------------------------------------------------------------------
if(JIHAD_HAL_BUILD_TESTS)
    enable_testing()
    find_package(GTest QUIET)
    if(NOT GTest_FOUND)
        include(FetchContent)
        FetchContent_Declare(googletest
            URL https://github.com/google/googletest/releases/download/v1.14.0/googletest-1.14.0.tar.gz)
        set(gtest_force_shared_crt ON CACHE BOOL "" FORCE)
        FetchContent_MakeAvailable(googletest)
    endif()
endif()

# Stage-6 authored hardware manifest runtime.  It is a freestanding-safe,
# allocation-free library shared by host BSP tests and the standalone firmware
# build.  Host builds intentionally compile without a generated manifest and
# therefore exercise the explicit legacy mode.
add_library(jihad_hardware_configuration_runtime STATIC
    firmware/hardware_configuration_runtime.cpp)
target_include_directories(jihad_hardware_configuration_runtime
    PUBLIC
        ${CMAKE_CURRENT_SOURCE_DIR}
        ${CMAKE_CURRENT_SOURCE_DIR}/firmware)

# ---------------------------------------------------------------------------
# Deferred board add_subdirectory — runs **after** enable_testing() + GTest
# discovery so board-level integration tests can register against ctest
# and link GTest cleanly. The validation/message block ran above at the
# top of the file to fail fast on a bad JIHAD_BOARD value.
# ---------------------------------------------------------------------------
if(JIHAD_BOARD)
    add_subdirectory(${_jihad_board_dir})
endif()

# ---------------------------------------------------------------------------
# Optional GNC ↔ HAL adapter — depends on jihad_core (core_cpp/).
# ---------------------------------------------------------------------------
if(JIHAD_HAL_GNC_ADAPTER)
    add_subdirectory(adapter)
endif()

# ---------------------------------------------------------------------------
# R2.3 — Production drivers (vendored fork from PX4 + JIHAD adaptation).
# Each driver tree under embedded/drivers/<domain>/<part>/ ships its own
# CMakeLists.txt + (optional) tests/ subdir.  Adding a new driver = one
# `add_subdirectory(...)` line here; no central registry to update.
# ---------------------------------------------------------------------------
option(JIHAD_DRV_ICM42688P    "Build the ICM-42688-P IMU driver (R2.3.1)" ON)
if(JIHAD_DRV_ICM42688P)
    add_subdirectory(drivers/imu/icm42688p)
endif()

option(JIHAD_DRV_ICM45686     "Build the ICM-45686 IMU driver (R2.3.2)" ON)
if(JIHAD_DRV_ICM45686)
    add_subdirectory(drivers/imu/icm45686)
endif()

option(JIHAD_DRV_LINS688BF    "Build the LINS688BF primary IMU driver (mPilot H753)" ON)
if(JIHAD_DRV_LINS688BF)
    add_subdirectory(drivers/imu/lins688bf)
endif()

option(JIHAD_DRV_IIM42652     "Build the IIM-42652 redundant IMU driver (mPilot H753)" ON)
if(JIHAD_DRV_IIM42652)
    add_subdirectory(drivers/imu/iim42652)
endif()

option(JIHAD_DRV_BMI088       "Build the BMI088 dual-chip IMU driver (R2.3.3)" ON)
if(JIHAD_DRV_BMI088)
    add_subdirectory(drivers/imu/bmi088)
endif()

option(JIHAD_DRV_BMI270       "Build the BMI270 single-chip IMU driver (R2.3.X-bmi270, micoair-h743 primary)" ON)
if(JIHAD_DRV_BMI270)
    add_subdirectory(drivers/imu/bmi270)
endif()

option(JIHAD_DRV_ICP201XX     "Build the ICP-201xx (ICP-20100) baro driver (R2.3.6)" ON)
if(JIHAD_DRV_ICP201XX)
    add_subdirectory(drivers/baro/icp201xx)
endif()

option(JIHAD_DRV_BMP388       "Build the BMP388 dual-bus baro driver (R2.3.5)" ON)
if(JIHAD_DRV_BMP388)
    add_subdirectory(drivers/baro/bmp388)
endif()

option(JIHAD_DRV_DPS310       "Build the DPS310 I²C baro driver (R2.3.X-dps310, micoair-h743 primary)" ON)
if(JIHAD_DRV_DPS310)
    add_subdirectory(drivers/baro/dps310)
endif()

option(JIHAD_DRV_UBX_GPS      "Build the u-blox UBX GPS driver (R2.3.4)" ON)
if(JIHAD_DRV_UBX_GPS)
    add_subdirectory(drivers/gps/ubx)
endif()

option(JIHAD_DRV_RFD900X      "Build the RFD900x transparent UART radio driver" ON)
if(JIHAD_DRV_RFD900X)
    add_subdirectory(drivers/radio/rfd900x)
endif()

option(JIHAD_DRV_LAN8742      "Build the LAN8742 Ethernet PHY driver" ON)
if(JIHAD_DRV_LAN8742)
    add_subdirectory(drivers/ethernet/lan8742)
endif()

option(JIHAD_DRV_NAVDATA160_GPS "Build the mPilot UART NavData160 GPS driver" ON)
if(JIHAD_DRV_NAVDATA160_GPS)
    add_subdirectory(drivers/gps/navdata160)
endif()

option(JIHAD_DRV_DRONECAN_GPS "Build the bounded DroneCAN v0 Fix2 GPS driver" ON)
if(JIHAD_DRV_DRONECAN_GPS)
    add_subdirectory(drivers/gps/dronecan)
endif()

option(JIHAD_DRV_MS4525DO     "Build the MS4525DO pitot driver (R2.3.8)" ON)
if(JIHAD_DRV_MS4525DO)
    add_subdirectory(drivers/pitot/ms4525do)
endif()

option(JIHAD_DRV_IST8310      "Build the IST8310 magnetometer driver (R2.3.7b)" ON)
if(JIHAD_DRV_IST8310)
    add_subdirectory(drivers/mag/ist8310)
endif()

option(JIHAD_DRV_BMM150       "Build the BMM150 magnetometer driver (R2.3.7a)" ON)
if(JIHAD_DRV_BMM150)
    add_subdirectory(drivers/mag/bmm150)
endif()

option(JIHAD_DRV_GIMBAL_IR_SEEKER "Build the gimballed IR serial seeker driver (ISeeker)" ON)
if(JIHAD_DRV_GIMBAL_IR_SEEKER)
    add_subdirectory(drivers/seeker/gimbal_ir_serial)
endif()

option(JIHAD_DRV_XQPOWER_CAN  "Build the XQPOWER CANopen servo driver (R2.4.1)" ON)
if(JIHAD_DRV_XQPOWER_CAN)
    add_subdirectory(drivers/actuator/xqpower_can)
endif()

option(JIHAD_DRV_AC160_UART   "Build the AC160 UART servo driver for mPilot H753" ON)
if(JIHAD_DRV_AC160_UART)
    add_subdirectory(drivers/actuator/ac160_uart)
endif()

option(JIHAD_DRV_FRAMED_SERVO_CAN
       "Build the configurable five-byte framed Classic-CAN servo driver" ON)
if(JIHAD_DRV_FRAMED_SERVO_CAN)
    add_subdirectory(drivers/actuator/framed_servo_can)
endif()

option(JIHAD_DRV_PWM_DSHOT    "Build the PWM / DShot servo driver (R2.4.2)" ON)
if(JIHAD_DRV_PWM_DSHOT)
    add_subdirectory(drivers/actuator/pwm_dshot)
endif()

option(JIHAD_DRV_INA226       "Build the TI INA226 power-monitor driver (R2.4.3)" ON)
if(JIHAD_DRV_INA226)
    add_subdirectory(drivers/power/ina226)
endif()

option(JIHAD_DRV_INA228       "Build the TI INA228 20-bit power-monitor driver (J-R2.1-BADR3, DAL B — SR-DRV-INA228-001)" ON)
if(JIHAD_DRV_INA228)
    add_subdirectory(drivers/power/ina228)
endif()

# ---------------------------------------------------------------------------
# J-R2.1-BADR3.5 — Pyro safe-and-arm drivers (DAL A logic; HIL + reviewer
# pending before any flight claim — Rule #2). IPyro over ICanBus + IGpio.
# @req SR-DRV-PYRO-001
# ---------------------------------------------------------------------------
option(JIHAD_DRV_CAN_RELAY_SA "Build the CAN-relay safe-and-arm pyro driver (J-R2.1-BADR3.5, DAL A logic — SR-DRV-PYRO-001)" ON)
if(JIHAD_DRV_CAN_RELAY_SA)
    add_subdirectory(drivers/pyro/can_relay_sa)
endif()

option(JIHAD_DRV_L431_FUZE_PRESENCE "Build the non-actuating L431 FDCAN2 presence monitor" ON)
if(JIHAD_DRV_L431_FUZE_PRESENCE)
    add_subdirectory(drivers/pyro/l431_fuze_presence)
endif()

option(JIHAD_DRV_BQ40Z80      "Build the TI BQ40Z80 SBS battery-management driver (R2.4.4)" ON)
if(JIHAD_DRV_BQ40Z80)
    add_subdirectory(drivers/power/bq40z80)
endif()

option(JIHAD_DRV_L431_PUI     "Build the STM32L431 PUI power-control driver (R2.4.8)" ON)
if(JIHAD_DRV_L431_PUI)
    add_subdirectory(drivers/power/l431_pui)
endif()

option(JIHAD_DRV_STM32_GPIO_GROUP "Build the STM32 GPIO Group power-switch driver (R2.4.9)" ON)
if(JIHAD_DRV_STM32_GPIO_GROUP)
    add_subdirectory(drivers/power/stm32_gpio_group)
endif()

# ---------------------------------------------------------------------------
# J-R2.1-BADR3 — Storage drivers (non-volatile config / calibration store).
# First member of the `storage` driver family (IStorage). FM25V05 serial
# F-RAM re-authored from the in-house badr3-h753 flight firmware.
# @req SR-DRV-FRAM-001
# ---------------------------------------------------------------------------
option(JIHAD_DRV_FM25V05      "Build the FM25V05 serial F-RAM driver (J-R2.1-BADR3, DAL B — SR-DRV-FRAM-001)" ON)
if(JIHAD_DRV_FM25V05)
    add_subdirectory(drivers/storage/fm25v05)
endif()

# ---------------------------------------------------------------------------
# Sprint B Software Foundation (HARDWARE_MASTER_PLAN.md §6.3 Tier 1 Critical):
# IWDG + MPU + Fault Dump DAL-A reliability primitives.
# Each is a static C++17 lib with injectable register accessors so host
# GTest verifies the LOGIC.  Cross-compile picks up real MMIO behind
# JIHAD_HAL_STM32 + __ARM_ARCH.
# @req SR-HW-WDG-001 SR-MPU-001 SR-FAULT-001
# ---------------------------------------------------------------------------
option(JIHAD_PLAT_STM32
    "Build the STM32 platform reliability primitives (IWDG + MPU + FaultDump, Sprint B)" ON)
if(JIHAD_PLAT_STM32)
    add_subdirectory(platform/stm32)
endif()

# ---------------------------------------------------------------------------
# Sprint A.6 (EMBEDDED_RUNTIME_PLAN.md) — flight tasks registrar.
# `jihad::runtime::register_flight_tasks()` wires Navigation + Guidance
# + Autopilot + Allocator + IMU + Actuator into 4 scheduler tasks.
# Backend-agnostic — works on POSIX (host) and FreeRTOS (flight).
# Added BEFORE rt/freertos so the FreeRTOS test directory can detect
# `jihad_embedded_runtime` and pull it into the flight-tasks-on-FreeRTOS
# integration test (Sprint A.6.3).
# @req SR-RT-FLIGHT-TASKS-001
# ---------------------------------------------------------------------------
option(JIHAD_RT_BUILD_RUNTIME
    "Build jihad_embedded_runtime (flight_tasks registrar, Sprint A.6)" ON)
if(JIHAD_RT_BUILD_RUNTIME)
    add_subdirectory(runtime)
endif()

# ---------------------------------------------------------------------------
# J-R2.4.5 — STM32H7 IWDG production driver (DAL A).
# IWatchdog implementation that composes the platform IWDG primitive
# (Sprint A.4) with the RtWatchdog channel decision logic (Sprint A.5).
# Closes SR-DRV-015 (Watchdog reset within 200 ms).
# Lives AFTER platform/runtime so its dependency targets exist when
# the subdirectory CMakeLists.txt is processed.
# @req SR-DRV-015
# ---------------------------------------------------------------------------
option(JIHAD_DRV_STM32H7_IWDG
    "Build the STM32H7 IWDG production driver (J-R2.4.5, DAL A — SR-DRV-015)" ON)
if(JIHAD_DRV_STM32H7_IWDG AND JIHAD_PLAT_STM32 AND JIHAD_RT_BUILD_RUNTIME)
    add_subdirectory(drivers/watchdog/stm32h7_iwdg)
endif()

# ---------------------------------------------------------------------------
# J-R2.4.7 — INA226 brown-out failsafe adapter (DAL A).
# Bridges battery-rail INA226 (IPower, J-R2.4.3) to the BrownoutMonitor
# (Sprint v1.12, SR-PWR-BROWNOUT-001) via the IPwrDriver interface.
# This is the PX4-style brown-out path (battery monitoring upstream of
# the regulator) — not the chip-level PVD path (which PX4 deliberately
# skips because by the time VDD drops, the regulator has already failed).
# @req SR-DRV-INA226-BO-001
# @req SR-PWR-BROWNOUT-001
# ---------------------------------------------------------------------------
option(JIHAD_DRV_INA226_BROWNOUT
    "Build the INA226 brown-out failsafe adapter (J-R2.4.7, DAL A — SR-DRV-INA226-BO-001)" ON)
if(JIHAD_DRV_INA226_BROWNOUT AND JIHAD_RT_BUILD_RUNTIME)
    add_subdirectory(drivers/power/ina226_brownout)
endif()

# ---------------------------------------------------------------------------
# J-R2.4.8-fault — STM32H7 Fault Dump production driver (DAL A).
# Glues the SR-FAULT-001 capture primitive (Sprint v1.12) to the
# STM32H7 Backup SRAM (4 KB @ 0x38800000, D3 power domain) via the new
# IFaultPersist abstraction + a singleton bridge that lets the
# jihad_fault_dispatch C-linkage callback reach this driver.
# Closes SR-DRV-FAULT-DUMP-001. Last item in Sprint B.
# @req SR-DRV-FAULT-DUMP-001
# @req SR-FAULT-001
# ---------------------------------------------------------------------------
option(JIHAD_DRV_STM32H7_FAULT_DUMP
    "Build the STM32H7 Fault Dump production driver (J-R2.4.8-fault, DAL A — SR-DRV-FAULT-DUMP-001)" ON)
if(JIHAD_DRV_STM32H7_FAULT_DUMP AND JIHAD_PLAT_STM32)
    add_subdirectory(drivers/fault/stm32h7_fault_dump)
endif()

# ---------------------------------------------------------------------------
# Sprint A (EMBEDDED_RUNTIME_PLAN.md) — FreeRTOS backend for
# jihad::rt::Scheduler.  Host build uses a std::thread-backed stub for
# the FreeRTOS public API; flight build swaps in vendor FreeRTOS via
# JIHAD_FREERTOS_USE_VENDOR (Sprint A.2).
# @req SR-RT-BACKEND-FRTOS-001
# ---------------------------------------------------------------------------
option(JIHAD_RT_BUILD_FREERTOS
    "Build the FreeRTOS backend for jihad::rt::Scheduler (Sprint A.1+A.3)" ON)
if(JIHAD_RT_BUILD_FREERTOS)
    add_subdirectory(rt/freertos)
endif()

# ---------------------------------------------------------------------------
# R2.2.1 — Bootloader signature verification (SR-BRD-003 + SR-BRD-004).
# Pure-C++ SHA-256 + abstract Ed25519 verifier interface + orchestrator
# that fails closed on any error. Concrete Ed25519 verifier (Stm32H7 PKA
# / libsodium / mock) is wired by the calling board or bootloader.
# Builds on host always; the static library is small and pulled in only
# by boards that opt into boot-time self-verification.
# @req SR-BRD-003 SR-BRD-004
# ---------------------------------------------------------------------------
option(JIHAD_BOOTLOADER_SIGNATURE_VERIFY
    "Build the boot-time signed-firmware verification library (R2.2.1)" ON)
if(JIHAD_BOOTLOADER_SIGNATURE_VERIFY)
    add_subdirectory(bootloader/signature_verify)
endif()

# ---------------------------------------------------------------------------
# R5 — Bench tree (test taxonomy infrastructure + per-bench targets).
# Builds on host always; on cross only the bench code that compiles
# without a real OS (the noop bench does not need any).
# ---------------------------------------------------------------------------
add_subdirectory(bench)

# ---------------------------------------------------------------------------
# R5.12 — Host-side stub Flight Computer (J-R5.12.12).
# Builds always on host; provides the CommandAckEmitter counterparty
# so the ground CommandVerifier has something to talk to in CI.
# NOT flight code — NEVER linked into a flight firmware binary.
# ---------------------------------------------------------------------------
option(JIHAD_BUILD_FC_STUB "Build the host-side stub Flight Computer (R5.12)" ON)
if(JIHAD_BUILD_FC_STUB)
    add_subdirectory(fc_stub)
endif()

# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------
if(JIHAD_HAL_BUILD_TESTS)
    add_subdirectory(tests)
endif()
