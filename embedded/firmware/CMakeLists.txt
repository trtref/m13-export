# SPDX-License-Identifier: Apache-2.0
# embedded/firmware/CMakeLists.txt — J-15.4 ARM firmware/preflight builder.
#
# Stand-alone project (NOT a subdirectory of embedded/CMakeLists.txt). With a
# generated flight-package source slate it assembles the package-sliced runtime,
# drivers, and selected BSP. Without that slate it emits only the
# explicitly tagged Stage-6 hardware-preflight image.
#
#   cmake -S embedded/firmware -B build/firmware/<target>           \
#         -DCMAKE_TOOLCHAIN_FILE=embedded/cmake/arm-none-eabi.cmake \
#         -DJIHAD_SOURCE_DATE_EPOCH=0                                \
#         -DJIHAD_BOARD=pixhawk-6x                                  \
#         -DJIHAD_FLIGHT_PACKAGE_SOURCES_FILE=build/firmware/<t>/sources.cmake
#   cmake --build build/firmware/<target>
#
# Produces:
#   build/firmware/<target>/jihad_firmware.elf
#   build/firmware/<target>/jihad_firmware.bin   (via objcopy)
#   build/firmware/<target>/jihad_firmware.map
#
# @req SR-DEP-001  Firmware Build Reproducibility

cmake_minimum_required(VERSION 3.16)
project(jihad_firmware
    VERSION 0.2.0
    DESCRIPTION "JIHAD flight firmware and hardware-preflight ARM builder"
    LANGUAGES C CXX ASM)

set(CMAKE_C_STANDARD          11)
set(CMAKE_C_STANDARD_REQUIRED ON)
set(CMAKE_CXX_STANDARD        17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS      OFF)

if(NOT CMAKE_BUILD_TYPE)
    set(CMAKE_BUILD_TYPE Release CACHE STRING "Build type" FORCE)
endif()

include("${CMAKE_CURRENT_SOURCE_DIR}/../../cmake/InitializationDiscipline.cmake")
jihad_enable_initialization_discipline()
include("${CMAKE_CURRENT_SOURCE_DIR}/../../cmake/TypeSafetyDiscipline.cmake")
jihad_enable_type_safety_discipline()

# ---------------------------------------------------------------------------
# Rule #20 — reproducible-build authority
#
# A flight image must never inherit wall-clock time or absolute build-tree
# paths as hidden binary inputs.  Every supported caller therefore supplies
# one explicit SOURCE_DATE_EPOCH value both as a CMake cache input and in the
# configure/build environment.  Requiring both makes direct/manual CMake
# invocations fail loud instead of silently producing an unqualified image.
# ---------------------------------------------------------------------------
set(JIHAD_SOURCE_DATE_EPOCH "" CACHE STRING
    "Canonical non-negative Unix epoch used for reproducible firmware builds")
if("${JIHAD_SOURCE_DATE_EPOCH}" STREQUAL "")
    message(FATAL_ERROR
        "JIHAD_SOURCE_DATE_EPOCH is required for firmware builds (Rule #20). "
        "Use -DJIHAD_SOURCE_DATE_EPOCH=<non-negative Unix epoch>.")
endif()
if(NOT "${JIHAD_SOURCE_DATE_EPOCH}" MATCHES "^[0-9]+$")
    message(FATAL_ERROR
        "JIHAD_SOURCE_DATE_EPOCH must be a non-negative integer; got "
        "'${JIHAD_SOURCE_DATE_EPOCH}'.")
endif()
if(NOT DEFINED ENV{SOURCE_DATE_EPOCH})
    message(FATAL_ERROR
        "SOURCE_DATE_EPOCH must be present in the configure environment and "
        "match JIHAD_SOURCE_DATE_EPOCH (Rule #20).")
endif()
if(NOT "$ENV{SOURCE_DATE_EPOCH}" STREQUAL "${JIHAD_SOURCE_DATE_EPOCH}")
    message(FATAL_ERROR
        "SOURCE_DATE_EPOCH environment/cache mismatch: env='"
        "$ENV{SOURCE_DATE_EPOCH}' cache='${JIHAD_SOURCE_DATE_EPOCH}'.")
endif()

# Remove clone/build-directory identity from any diagnostic strings emitted by
# the compiler.  The repository root and each isolated build root may differ,
# but the resulting flight bytes must not.
add_compile_options(
    "$<$<COMPILE_LANGUAGE:C,CXX>:-ffile-prefix-map=${CMAKE_SOURCE_DIR}=.>"
    "$<$<COMPILE_LANGUAGE:C,CXX>:-ffile-prefix-map=${CMAKE_BINARY_DIR}=.>"
    "$<$<COMPILE_LANGUAGE:C,CXX>:-fmacro-prefix-map=${CMAKE_SOURCE_DIR}=.>"
    "$<$<COMPILE_LANGUAGE:C,CXX>:-fmacro-prefix-map=${CMAKE_BINARY_DIR}=.>"
    "$<$<COMPILE_LANGUAGE:C,CXX>:-Werror=date-time>")

# ---------------------------------------------------------------------------
# Cache variables
# ---------------------------------------------------------------------------
set(JIHAD_BOARD "" CACHE STRING
    "Board id — selects BSP + linker.ld + startup.S from embedded/boards/<board>/")
set(JIHAD_FLIGHT_PACKAGE_SOURCES_FILE "" CACHE FILEPATH
    "Path to generated sources.cmake defining JIHAD_FLIGHT_PACKAGE_SOURCES")
set(JIHAD_HARDWARE_CONFIG_SOURCE "" CACHE FILEPATH
    "Path to hardware_configuration.generated.cpp from the sealed hardware snapshot")
set(JIHAD_FLIGHT_AUTHORITY_KEYS_HEADER "" CACHE FILEPATH
    "Generated header carrying the active FlightGncPackage public key")

# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------
set(_embedded_dir  "${CMAKE_CURRENT_SOURCE_DIR}/..")
set(_jihad_core_dir "${CMAKE_CURRENT_SOURCE_DIR}/../../core_cpp")
set(_jihad_core_src_dir "${_jihad_core_dir}/src")

# Allocation-free generated-hardware runtime.  The generated source, when
# supplied, is attached to this target below so the BSP and firmware entrypoint
# consume one authoritative manifest object.
add_library(jihad_hardware_configuration_runtime STATIC
    hardware_configuration_runtime.cpp)
target_include_directories(jihad_hardware_configuration_runtime
    PUBLIC
        "${CMAKE_CURRENT_SOURCE_DIR}"
        "${_embedded_dir}")

# Disable tests for all embedded sub-trees in the firmware build.
set(JIHAD_HAL_BUILD_TESTS OFF CACHE BOOL "" FORCE)

# ---------------------------------------------------------------------------
# Dependencies: Eigen3 + nlohmann_json
# ---------------------------------------------------------------------------
include(FetchContent)

# Header-only deps: bypass cross-compile sysroot restrictions since these
# are compile-time only (no host libraries linked).
set(_saved_pkg_mode "${CMAKE_FIND_ROOT_PATH_MODE_PACKAGE}")
set(CMAKE_FIND_ROOT_PATH_MODE_PACKAGE BOTH)

find_package(Eigen3 3.3 QUIET NO_MODULE)
if(NOT Eigen3_FOUND)
    # System libeigen3-dev at /usr/include/eigen3
    if(EXISTS "/usr/include/eigen3/Eigen/Dense")
        add_library(Eigen3::Eigen INTERFACE IMPORTED)
        set_target_properties(Eigen3::Eigen PROPERTIES
            INTERFACE_INCLUDE_DIRECTORIES "/usr/include/eigen3")
        set(Eigen3_FOUND TRUE)
    else()
        FetchContent_Declare(Eigen3
            GIT_REPOSITORY https://gitlab.com/libeigen/eigen.git
            GIT_TAG        3.4.0
            GIT_SHALLOW    TRUE)
        set(EIGEN_BUILD_DOC OFF CACHE INTERNAL "")
        set(BUILD_TESTING OFF CACHE INTERNAL "")
        FetchContent_MakeAvailable(Eigen3)
    endif()
endif()

# nlohmann_json belongs to host-only fleet/simulator translation units.  The
# dependency-resolved MCU package slate deliberately excludes those units, so
# making an ARM build fetch the header was both unnecessary and non-deterministic
# (an offline cert builder could hang before the first compiler invocation).
# Retain discovery only for the non-crosscompiled full-core developer build.
set(_jihad_needs_nlohmann FALSE)
if(EXISTS "${_jihad_core_dir}/CMakeLists.txt" AND NOT CMAKE_CROSSCOMPILING)
    set(_jihad_needs_nlohmann TRUE)
endif()

if(_jihad_needs_nlohmann)
    find_package(nlohmann_json 3.10 QUIET)
    if(NOT nlohmann_json_FOUND)
        # System package, shared deps cache, or FetchContent fallback.
        set(_json_search_paths
            "/usr/include"
            "${CMAKE_CURRENT_SOURCE_DIR}/../../build/_shared_deps")
        set(_json_found FALSE)
        foreach(_jp IN LISTS _json_search_paths)
            if(EXISTS "${_jp}/nlohmann/json.hpp")
                add_library(nlohmann_json::nlohmann_json INTERFACE IMPORTED)
                set_target_properties(nlohmann_json::nlohmann_json PROPERTIES
                    INTERFACE_INCLUDE_DIRECTORIES "${_jp}")
                set(_json_found TRUE)
                message(STATUS "nlohmann_json: found at ${_jp}")
                break()
            endif()
        endforeach()
        if(NOT _json_found)
            FetchContent_Declare(nlohmann_json
                GIT_REPOSITORY https://github.com/nlohmann/json.git
                GIT_TAG        v3.11.3
                GIT_SHALLOW    TRUE)
            set(JSON_BuildTests OFF CACHE INTERNAL "")
            FetchContent_MakeAvailable(nlohmann_json)
        endif()
    endif()
else()
    message(STATUS "nlohmann_json: skipped (no flight-core target in this configure)")
endif()

set(CMAKE_FIND_ROOT_PATH_MODE_PACKAGE "${_saved_pkg_mode}")

# ---------------------------------------------------------------------------
# Flight core: package-selected subset or full host library
#
# Cross-compile REQUIRES JIHAD_FLIGHT_PACKAGE_SOURCES_FILE because the full
# jihad_core_flight includes POSIX-dependent TUs (src/rt/*, src/bridge/*,
# src/fleet/*) that cannot compile on bare-metal ARM.
# ---------------------------------------------------------------------------
set(JIHAD_HAS_FLIGHT_CORE FALSE)

# ---------------------------------------------------------------------------
# J-PIPELINE.E2E.24.1 — package-sliced binary include flags.
# tools/firmware_build.run_build passes the excluded estimators / controllers /
# guidance laws as -DJIHAD_INCLUDE_DEFS="JIHAD_INCLUDE_UKF15=0;JIHAD_INCLUDE_..."
# (a CMake list), derived from the locked algorithm selection via
# gnc_factories.SLICEABLE_ALGORITHM_TU. Applied GLOBALLY here, before any
# target is created, so the package-core library (navigation.cpp etc.) AND the
# package-core library sees the #if guards. The Phase 0B containment executable
# does not compile FlightBindings. Empty by default ⇒ all-ON for host/full-core
# consumers (Rule #20/#101).
# ---------------------------------------------------------------------------
set(JIHAD_INCLUDE_DEFS "" CACHE STRING
    "Semicolon list of JIHAD_INCLUDE_<ALGO>=0 defines for sliced binaries")
if(JIHAD_INCLUDE_DEFS)
    add_compile_definitions(${JIHAD_INCLUDE_DEFS})
    message(STATUS "Sliced-binary include flags: ${JIHAD_INCLUDE_DEFS}")
endif()

if(JIHAD_FLIGHT_PACKAGE_SOURCES_FILE AND EXISTS "${JIHAD_FLIGHT_PACKAGE_SOURCES_FILE}")
    include("${JIHAD_FLIGHT_PACKAGE_SOURCES_FILE}")
    # Flight packages carry bounded typed data. The
    # host-only nlohmann JSON constructors are intentionally absent from the
    # freestanding binary; this keeps ARM builds offline and prevents a
    # simulator configuration parser from entering the flight source set.
    add_compile_definitions(JIHAD_FLIGHT_RUNTIME_NO_JSON=1)
    # sources.cmake paths are relative to repo root (e.g. core_cpp/src/...).
    set(_repo_root "${CMAKE_CURRENT_SOURCE_DIR}/../..")
    list(TRANSFORM JIHAD_FLIGHT_PACKAGE_SOURCES PREPEND "${_repo_root}/")

    add_library(jihad_flight_package_core STATIC ${JIHAD_FLIGHT_PACKAGE_SOURCES})
    target_include_directories(jihad_flight_package_core PUBLIC
        "${_jihad_core_dir}/include"
        "${_embedded_dir}")
    target_link_libraries(jihad_flight_package_core PUBLIC Eigen3::Eigen)

    add_library(jihad_core_flight ALIAS jihad_flight_package_core)
    set(_fw_core_target jihad_flight_package_core)
    set(JIHAD_HAS_FLIGHT_CORE TRUE)
    message(STATUS "Flight core: package-selected subset (${JIHAD_FLIGHT_PACKAGE_SOURCES_FILE})")

elseif(EXISTS "${_jihad_core_dir}/CMakeLists.txt" AND NOT CMAKE_CROSSCOMPILING)
    set(JIHAD_BUILD_TESTS  OFF CACHE BOOL "" FORCE)
    set(JIHAD_BUILD_PYBIND OFF CACHE BOOL "" FORCE)
    add_subdirectory("${_jihad_core_dir}"
                     "${CMAKE_BINARY_DIR}/_jihad_core_build")
    set(_fw_core_target jihad_core_flight)
    set(JIHAD_HAS_FLIGHT_CORE TRUE)
    message(STATUS "Flight core: full jihad_core_flight from core_cpp/")
endif()

# ---------------------------------------------------------------------------
# Embedded components — added in dependency order.
#
# Order matters:
#   1. platform/stm32    — IWDG, MPU, fault, DWT, bus drivers (no deps)
#   2. simple drivers    — depend only on HAL headers
#   3. runtime           — depends on core + platform
#   4. late drivers      — depend on runtime (stm32h7_iwdg, fault_dump, ina226_brownout)
#   5. bootloader        — signature verify (no runtime dep)
#   6. board BSP         — depends on the components above
# ---------------------------------------------------------------------------

# 1. Platform primitives
add_subdirectory("${_embedded_dir}/platform/stm32"
                 "${CMAKE_BINARY_DIR}/_plat_stm32")

# 2. Simple drivers (depend only on HAL interface headers via include paths)
add_subdirectory("${_embedded_dir}/drivers/imu/icm42688p"     "${CMAKE_BINARY_DIR}/_drv_icm42688p")
add_subdirectory("${_embedded_dir}/drivers/imu/icm45686"      "${CMAKE_BINARY_DIR}/_drv_icm45686")
add_subdirectory("${_embedded_dir}/drivers/imu/lins688bf"      "${CMAKE_BINARY_DIR}/_drv_lins688bf")
add_subdirectory("${_embedded_dir}/drivers/imu/iim42652"       "${CMAKE_BINARY_DIR}/_drv_iim42652")
add_subdirectory("${_embedded_dir}/drivers/imu/bmi088"        "${CMAKE_BINARY_DIR}/_drv_bmi088")
add_subdirectory("${_embedded_dir}/drivers/imu/bmi270"        "${CMAKE_BINARY_DIR}/_drv_bmi270")
add_subdirectory("${_embedded_dir}/drivers/baro/bmp388"       "${CMAKE_BINARY_DIR}/_drv_bmp388")
add_subdirectory("${_embedded_dir}/drivers/baro/dps310"       "${CMAKE_BINARY_DIR}/_drv_dps310")
add_subdirectory("${_embedded_dir}/drivers/baro/icp201xx"     "${CMAKE_BINARY_DIR}/_drv_icp201xx")
add_subdirectory("${_embedded_dir}/drivers/gps/ubx"           "${CMAKE_BINARY_DIR}/_drv_ubx")
add_subdirectory("${_embedded_dir}/drivers/gps/dronecan"      "${CMAKE_BINARY_DIR}/_drv_dronecan_gps")
add_subdirectory("${_embedded_dir}/drivers/gps/navdata160"    "${CMAKE_BINARY_DIR}/_drv_navdata160_gps")
add_subdirectory("${_embedded_dir}/drivers/mag/bmm150"        "${CMAKE_BINARY_DIR}/_drv_bmm150")
add_subdirectory("${_embedded_dir}/drivers/mag/ist8310"       "${CMAKE_BINARY_DIR}/_drv_ist8310")
add_subdirectory("${_embedded_dir}/drivers/pitot/ms4525do"    "${CMAKE_BINARY_DIR}/_drv_ms4525do")
add_subdirectory("${_embedded_dir}/drivers/actuator/pwm_dshot"    "${CMAKE_BINARY_DIR}/_drv_pwm_dshot")
add_subdirectory("${_embedded_dir}/drivers/actuator/xqpower_can"  "${CMAKE_BINARY_DIR}/_drv_xqpower_can")
add_subdirectory("${_embedded_dir}/drivers/actuator/ac160_uart"   "${CMAKE_BINARY_DIR}/_drv_ac160_uart")
add_subdirectory("${_embedded_dir}/drivers/actuator/framed_servo_can" "${CMAKE_BINARY_DIR}/_drv_framed_servo_can")
add_subdirectory("${_embedded_dir}/drivers/power/ina226"      "${CMAKE_BINARY_DIR}/_drv_ina226")
add_subdirectory("${_embedded_dir}/drivers/power/ina228"      "${CMAKE_BINARY_DIR}/_drv_ina228")
add_subdirectory("${_embedded_dir}/drivers/power/bq40z80"     "${CMAKE_BINARY_DIR}/_drv_bq40z80")
add_subdirectory("${_embedded_dir}/drivers/power/l431_pui"    "${CMAKE_BINARY_DIR}/_drv_l431_pui")
add_subdirectory("${_embedded_dir}/drivers/power/stm32_gpio_group" "${CMAKE_BINARY_DIR}/_drv_stm32_gpio_group")
add_subdirectory("${_embedded_dir}/drivers/storage/fm25v05"   "${CMAKE_BINARY_DIR}/_drv_fm25v05")
add_subdirectory("${_embedded_dir}/drivers/pyro/l431_fuze_presence" "${CMAKE_BINARY_DIR}/_drv_l431_fuze_presence")
# The real IR seeker driver remains in the normal embedded GNC/test graph. The
# containment executable does not construct FlightBindings and therefore does
# not register or link this driver.
add_subdirectory("${_embedded_dir}/drivers/radio/rfd900x" "${CMAKE_BINARY_DIR}/_drv_rfd900x")
add_subdirectory("${_embedded_dir}/drivers/ethernet/lan8742" "${CMAKE_BINARY_DIR}/_drv_lan8742")

# 3. Runtime (depends on the resolved flight-package core).
#
# A configure without JIHAD_FLIGHT_PACKAGE_SOURCES_FILE intentionally produces the
# Stage-6 hardware-preflight image: a board-linker/startup ARM heartbeat plus
# the binary-readable HardwareConfigurationV2 manifest.  Pulling runtime in
# that mode used to make runtime/CMakeLists.txt add the *full* core_cpp tree,
# download nlohmann_json, and still leave JIHAD_HAS_FLIGHT_CORE false in this
# directory.  The resulting image was a heartbeat regardless of the expensive
# hidden dependency build.  Keep the preflight image explicit and offline;
# only a package-sliced build may assemble the flight runtime.
if(JIHAD_HAS_FLIGHT_CORE)
    add_subdirectory("${_embedded_dir}/runtime"
                     "${CMAKE_BINARY_DIR}/_runtime")

    # 4. Late drivers (depend on runtime)
    add_subdirectory("${_embedded_dir}/drivers/watchdog/stm32h7_iwdg"
                     "${CMAKE_BINARY_DIR}/_drv_stm32h7_iwdg")
    add_subdirectory("${_embedded_dir}/drivers/fault/stm32h7_fault_dump"
                     "${CMAKE_BINARY_DIR}/_drv_stm32h7_fault_dump")
    add_subdirectory("${_embedded_dir}/drivers/power/ina226_brownout"
                     "${CMAKE_BINARY_DIR}/_drv_ina226_brownout")
endif()

# 5. Bootloader signature verify
add_subdirectory("${_embedded_dir}/bootloader/signature_verify"
                 "${CMAKE_BINARY_DIR}/_boot_sig")

# 6. Board BSP (depends on runtime + late drivers above). The mPilot preflight
# image is a runnable, bounded board probe using the board linker/startup and
# production sensor buses. It is deliberately not a flight BSP: that claim
# still requires a FlightGncPackage-sliced core.
if(JIHAD_BOARD AND
   (JIHAD_HAS_FLIGHT_CORE OR JIHAD_BOARD STREQUAL "mpilot-h753"))
    set(_board_dir "${_embedded_dir}/boards/${JIHAD_BOARD}")
    if(NOT IS_DIRECTORY "${_board_dir}")
        message(FATAL_ERROR
            "JIHAD_BOARD='${JIHAD_BOARD}' not found under embedded/boards/.")
    endif()
    add_subdirectory("${_board_dir}"
                     "${CMAKE_BINARY_DIR}/_board_${JIHAD_BOARD}")
    string(REPLACE "-" "_" _board_target_suffix "${JIHAD_BOARD}")
    if(JIHAD_HAS_FLIGHT_CORE)
        set(_board_target "jihad_board_${_board_target_suffix}")
    else()
        set(_board_target "jihad_board_${_board_target_suffix}_preflight")
    endif()
    message(STATUS "Board target: ${_board_target}")
endif()

# ---------------------------------------------------------------------------
# Linker script selection
# ---------------------------------------------------------------------------
if(JIHAD_BOARD AND EXISTS "${_embedded_dir}/boards/${JIHAD_BOARD}/linker.ld")
    set(JIHAD_LINKER_SCRIPT
        "${_embedded_dir}/boards/${JIHAD_BOARD}/linker.ld")
else()
    set(JIHAD_LINKER_SCRIPT "${CMAKE_CURRENT_SOURCE_DIR}/linker.ld")
endif()

# ---------------------------------------------------------------------------
# Startup assembly — board-specific if available
# ---------------------------------------------------------------------------
if(JIHAD_BOARD AND EXISTS "${_embedded_dir}/boards/${JIHAD_BOARD}/startup.S")
    set(_startup_asm "${_embedded_dir}/boards/${JIHAD_BOARD}/startup.S")
    message(STATUS "Startup: board-specific (boards/${JIHAD_BOARD}/startup.S)")
else()
    set(_startup_asm "${CMAKE_CURRENT_SOURCE_DIR}/startup.S")
    message(STATUS "Startup: generic minimal (firmware/startup.S)")
endif()

# ---------------------------------------------------------------------------
# Freestanding executable
# ---------------------------------------------------------------------------
add_executable(jihad_firmware
    main.cpp
    ${_startup_asm})

if(NOT JIHAD_HAS_FLIGHT_CORE)
    target_compile_definitions(jihad_firmware PRIVATE
        JIHAD_HARDWARE_PREFLIGHT_ONLY=1)
    message(STATUS
        "Firmware payload: hardware-preflight target probe + SWD report; no "
        "flight core is claimed without JIHAD_FLIGHT_PACKAGE_SOURCES_FILE")
else()
    message(STATUS
        "Firmware payload: Phase 5B containment image; verifies FlightGnc "
        "and BoardEventBinding, then halts before HAL/HIL dispatch")
endif()

target_include_directories(jihad_firmware PRIVATE
    "${CMAKE_CURRENT_SOURCE_DIR}"
    "${_embedded_dir}"
    "${_embedded_dir}/runtime/include")

# Optional authored-hardware materialization.  A non-empty setting is an
# authority-bearing build input: incomplete/stale file sets fail at configure
# time rather than silently falling back to the generic board image.
if(JIHAD_HARDWARE_CONFIG_SOURCE)
    get_filename_component(_hardware_config_source
        "${JIHAD_HARDWARE_CONFIG_SOURCE}" ABSOLUTE BASE_DIR "${CMAKE_BINARY_DIR}")
    if(NOT EXISTS "${_hardware_config_source}" OR IS_DIRECTORY "${_hardware_config_source}")
        message(FATAL_ERROR
            "JIHAD_HARDWARE_CONFIG_SOURCE does not name an existing generated source: "
            "${_hardware_config_source}")
    endif()

    get_filename_component(_hardware_config_dir "${_hardware_config_source}" DIRECTORY)
    set(_hardware_config_header
        "${_hardware_config_dir}/hardware_configuration.generated.hpp")
    set(_hardware_config_manifest
        "${_hardware_config_dir}/hardware_configuration.manifest.json")
    if(NOT EXISTS "${_hardware_config_header}")
        message(FATAL_ERROR
            "Hardware configuration source is missing its generated header: "
            "${_hardware_config_header}")
    endif()
    if(NOT EXISTS "${_hardware_config_manifest}")
        message(FATAL_ERROR
            "Hardware configuration source is missing its manifest sidecar: "
            "${_hardware_config_manifest}")
    endif()

    target_sources(jihad_hardware_configuration_runtime
        PRIVATE "${_hardware_config_source}")
    target_include_directories(jihad_hardware_configuration_runtime
        PRIVATE "${_hardware_config_dir}")
    target_compile_definitions(jihad_hardware_configuration_runtime PRIVATE
        JIHAD_HAS_HARDWARE_CONFIGURATION=1)
    # --gc-sections must not discard the binary-readable identity.  The runtime
    # view also references this stable C symbol, while --undefined makes the
    # retention contract independently visible in the link map / nm output.
    target_link_options(jihad_firmware PRIVATE
        "-Wl,--undefined=jihad_hardware_configuration_manifest")
    set_property(TARGET jihad_firmware PROPERTY
        JIHAD_HARDWARE_CONFIG_MANIFEST "${_hardware_config_manifest}")
    set_property(DIRECTORY APPEND PROPERTY CMAKE_CONFIGURE_DEPENDS
        "${_hardware_config_source}"
        "${_hardware_config_header}"
        "${_hardware_config_manifest}")
    message(STATUS
        "Hardware configuration: ${_hardware_config_source} "
        "(manifest ${_hardware_config_manifest})")
endif()

# ---------------------------------------------------------------------------
# Link: board pulls in runtime + platform + drivers transitively.
# FreeRTOS pulls in runtime + core transitively.
# ---------------------------------------------------------------------------
if(JIHAD_HAS_FLIGHT_CORE)
    target_compile_definitions(jihad_firmware PRIVATE JIHAD_HAS_FLIGHT_CORE=1)
    if(NOT JIHAD_FLIGHT_AUTHORITY_KEYS_HEADER)
        message(FATAL_ERROR
            "Flight firmware requires JIHAD_FLIGHT_AUTHORITY_KEYS_HEADER; "
            "a coupled Mission/Params key is not a flight authority.")
    endif()
    get_filename_component(_flight_authority_keys_header
        "${JIHAD_FLIGHT_AUTHORITY_KEYS_HEADER}" ABSOLUTE
        BASE_DIR "${CMAKE_BINARY_DIR}")
    if(NOT EXISTS "${_flight_authority_keys_header}" OR
       IS_DIRECTORY "${_flight_authority_keys_header}")
        message(FATAL_ERROR
            "JIHAD_FLIGHT_AUTHORITY_KEYS_HEADER is not an existing file: "
            "${_flight_authority_keys_header}")
    endif()
    get_filename_component(_flight_authority_keys_dir
        "${_flight_authority_keys_header}" DIRECTORY)
    target_include_directories(jihad_firmware PRIVATE
        "${_flight_authority_keys_dir}")
    target_compile_definitions(jihad_firmware PRIVATE
        JIHAD_HAS_FLIGHT_AUTHORITY_KEYS=1)
    set_property(DIRECTORY APPEND PROPERTY CMAKE_CONFIGURE_DEPENDS
        "${_flight_authority_keys_header}")
endif()

if(JIHAD_BOARD AND TARGET ${_board_target})
    target_link_libraries(jihad_firmware PRIVATE ${_board_target})
endif()

target_link_libraries(jihad_firmware PRIVATE
    jihad_hardware_configuration_runtime)

# ---------------------------------------------------------------------------
# Link flags + output properties
# ---------------------------------------------------------------------------
set(JIHAD_FIRMWARE_BIN "${CMAKE_BINARY_DIR}/jihad_firmware.bin")
set(JIHAD_FIRMWARE_MAP "${CMAKE_BINARY_DIR}/jihad_firmware.map")

target_link_options(jihad_firmware PRIVATE
    "-T${JIHAD_LINKER_SCRIPT}"
    "-Wl,-Map=${JIHAD_FIRMWARE_MAP}"
    "-Wl,--undefined=kFirmwareBuildTag"
    "-Wl,--print-memory-usage"
    -nostartfiles
    -specs=nano.specs
    -specs=nosys.specs)

target_link_libraries(jihad_firmware PRIVATE -lgcc -lm)

# 64-bit atomics: Cortex-M7 lacks native LDREXD/STREXD so GCC emits
# calls to __atomic_*_8. With -specs=nosys.specs libatomic may not be
# available. Provide the critical-section fallback directly.
target_sources(jihad_firmware PRIVATE atomic_stubs.c)

set_target_properties(jihad_firmware PROPERTIES
    LINK_DEPENDS "${JIHAD_LINKER_SCRIPT}"
    SUFFIX ".elf")

# ---------------------------------------------------------------------------
# Post-build: produce .bin + emit a size summary so CI logs are useful.
# ---------------------------------------------------------------------------
add_custom_command(TARGET jihad_firmware POST_BUILD
    COMMAND "${CMAKE_OBJCOPY}" -O binary
            "$<TARGET_FILE:jihad_firmware>"
            "${JIHAD_FIRMWARE_BIN}"
    COMMAND "${CMAKE_SIZE}" "$<TARGET_FILE:jihad_firmware>"
    BYPRODUCTS "${JIHAD_FIRMWARE_BIN}"
    COMMENT "objcopy → jihad_firmware.bin  +  size summary")
