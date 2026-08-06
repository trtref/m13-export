# JIHAD — Embedded runtime (flight tasks + IMU/actuator interfaces)
# @req SR-RT-FLIGHT-TASKS-001
# Sprint A.6 of EMBEDDED_RUNTIME_PLAN.md.
#
# Produces one library:
#   * jihad_embedded_runtime — depends on jihad_core (provides
#     `jihad::rt::Scheduler` interface + gnc::* base classes).
#
# This tree is backend-agnostic — the flight loop registrar works on
# the POSIX scheduler (`make_scheduler()`) or the FreeRTOS scheduler
# (`make_freertos_scheduler()`) without any source-level change.

# ---------------------------------------------------------------------------
# jihad_core dependency — same pattern as adapter/ and rt/freertos/.
# ---------------------------------------------------------------------------
set(_JIHAD_CORE_FOUND FALSE)

if(TARGET jihad_core_flight)
    set(_JIHAD_CORE_FOUND TRUE)
    set(_JIHAD_CORE_TARGET jihad_core_flight)
elseif(TARGET jihad_core)
    set(_JIHAD_CORE_FOUND TRUE)
    set(_JIHAD_CORE_TARGET jihad_core)
endif()

if(NOT _JIHAD_CORE_FOUND)
    set(_jihad_core_dir ${CMAKE_CURRENT_SOURCE_DIR}/../../core_cpp)
    if(EXISTS ${_jihad_core_dir}/CMakeLists.txt)
        set(JIHAD_BUILD_TESTS  OFF CACHE BOOL "" FORCE)
        set(JIHAD_BUILD_PYBIND OFF CACHE BOOL "" FORCE)
        add_subdirectory(${_jihad_core_dir} ${CMAKE_BINARY_DIR}/_jihad_core_build_runtime)
        if(TARGET jihad_core_flight)
            set(_JIHAD_CORE_FOUND TRUE)
            set(_JIHAD_CORE_TARGET jihad_core_flight)
        else()
            set(_JIHAD_CORE_FOUND TRUE)
            set(_JIHAD_CORE_TARGET jihad_core)
        endif()
    endif()
endif()

if(NOT _JIHAD_CORE_FOUND)
    find_package(jihad_core QUIET)
    if(jihad_core_FOUND)
        set(_JIHAD_CORE_FOUND TRUE)
        if(TARGET jihad_core::jihad_core_flight)
            set(_JIHAD_CORE_TARGET jihad_core::jihad_core_flight)
        else()
            set(_JIHAD_CORE_TARGET jihad_core::jihad_core)
        endif()
    endif()
endif()

if(NOT _JIHAD_CORE_FOUND)
    message(STATUS
        "jihad_core not found — flight tasks library disabled "
        "(needs core_cpp/ alongside embedded/ or an installed jihad_core).")
    return()
endif()

# ---------------------------------------------------------------------------
# Library
# ---------------------------------------------------------------------------
add_library(jihad_embedded_runtime STATIC
    flight_tasks.cpp
    flight_boot.cpp
    wcet_monitor.cpp
    rt_watchdog.cpp
    heap_guard.cpp
    stack_guard.cpp
    # Sprint B follow-up — Brown-Out Detection (Tier 1.6, DAL-A)
    # @req SR-PWR-BROWNOUT-001
    brownout_monitor.cpp
    # J-R2.6.5 — Pre-flight Built-In Test runner.
    # @req SR-RT-BIT-001
    bit.cpp
    # Phase 0B authority-separated boot gate: BIT + signed calibration only.
    # @req SR-RT-BIT-001 SR-CAL-001
    flight_preflight_init.cpp
    # J-R2.3.9 — HAL → Runtime adapter for the triple-IMU voter.
    # @req SR-HW-IMU-VOTE-001
    hal_imu_source.cpp
    # J-R2.3.10 — On-board calibration orchestrator (gyro + 6-pose accel + mag).
    # @req SR-CAL-001
    still_detector.cpp
    orientation_detector.cpp
    calibration_orchestrator.cpp
    # J-CRT Phase 5 — calibration-mode entry: the flight image's single
    # constructor + caller of CalibrationOrchestrator (closes audit §37).
    # @req SR-CAL-001
    calibration_mode_entry.cpp
    # J-R2.4.6 — Power-budget verification harness (mission energy tracker).
    # @req SR-PWR-BUDGET-001
    power_budget_verifier.cpp
    # J-R2.6.3 — Boot-stage telemetry emitter (recovered_crash → StatusText).
    # @req SR-BRIDGE-TELEM-001
    telemetry_init.cpp
    # J-FLIGHT-WIRE.0b — Production IActuatorSink: GNC ActuatorCmd
    # → HAL IServo::write. Closes
    # MOCK_DEBT::actuator-sink-production-missing (Cat 0, Phase 0b).
    # @req SR-RT-FLIGHT-TASKS-001 SR-DEP-001
    servo_actuator_sink.cpp
    # J-CAL.K2 — sensor calibration loader. Reads the CAL section
    # from FLASH at boot, validates the record (magic + schema +
    # signature in K4), populates IMU/Mag/Baro/Pitot biases before
    # the EKF starts. Closes MOCK_DEBT::cal-loader-pending (Cat -2,
    # Phase 4 K2).
    # @req SR-CAL-001 SR-DEP-001
    calibration_loader.cpp
    # IMU calibration adapter (bias + scale wrapper around a raw hal::IIMU).
    # @req SR-CAL-001 SR-HAL-001 SR-HW-IMU-VOTE-001 SR-DEP-001
    calibrated_imu_adapter.cpp
    # J-BPI.7.5.CAL-K3-WRITER — CAL section erase/program/verify writer.
    # Validates a signed CalibrationRecord, commits it through IFlashWriter,
    # and reports success only after read-back verification.
    # @req SR-CAL-001 SR-DEP-001
    cal_flash_writer.cpp
    # J-CAL.K4 — independent CAL signature key (Axiom 3b §1.4).
    # Defines `kCalibrationPublicKey` distinct from the build key
    # so Rule #87 chain link 8 ("cal_key_independence") can verify
    # the symbol separation at link time. Real Ed25519 verify is
    # implemented here and fails closed when no backend is available. Closes
    # MOCK_DEBT::cal-signature-pending (Cat -2, Phase 4 K4).
    # @req SR-CAL-001 SR-DEP-001
    cal_signature.cpp
    # Shared Ed25519 verifier for authority-separated signed packages.
    # @req SR-BRD-004 SR-DEP-001
    payload_signature.cpp
    # Fixed JGNC/JBEB envelope loader. JEXE remains accepted only far enough
    # to emit the historical-v2 containment result in semantic tests.
    # @req SR-FLIGHT-PACKAGE-001 SR-FLIGHT-PACKAGE-002
    flight_package_wire_loader.cpp
    # Canonical-body decoders for active GNC/JBEB and bounded historical JEXE.
    # @req SR-FLIGHT-PACKAGE-002
    flight_package_semantic_adapter.cpp
    # Orders boot authority explicitly: active JGNC is validated before JBEB;
    # no retired JEXE path participates in boot activation.
    # @req SR-FLIGHT-PACKAGE-001 SR-FLIGHT-PACKAGE-002
    flight_package_boot_gate.cpp
    # GNC-owned scheduled-gain artifact loader. The JGTB/JTLS/JTLQ bytes are
    # an independently validated extension of FlightGncPackage authority;
    # they are not a retired mission/params aggregate.
    # @req SR-CTL-GAIN-TABLE-002 SR-CTL-LQR-FLIGHT-READY-001
    gain_table_loader.cpp
    # J-MISSION-EVENT-BOARD-BINDING-RUNTIME — bounded runtime consumer for
    # signed board event bindings. It evaluates post-GNC event predicates and
    # endpoint policy without importing vehicle/scenario/mission authority.
    # @req SR-FLIGHT-EVENT-001
    board_event_coordinator.cpp
    # L431-style pyrotechnic/ignition endpoint HAL adapter. Board-specific
    # FDCAN/GPIO code supplies the actual transport; this TU owns only the
    # bounded arm-gated command codec and pulse auto-off semantics.
    # @req SR-FLIGHT-EVENT-001
    board_event_l431_hal.cpp
    # J-BPI.3e.5-ARM — Monocypher Ed25519 verifier for ARM Cortex-M7.
    # ~2000-LOC portable C (BSD-2 / CC0), constant-time, no heap, no
    # recursion, no exceptions — Rule #26 compliant. Compiled for both
    # host and ARM; selected at runtime via #if defined(__ARM_ARCH) in
    # payload_signature.cpp.
    # @req SR-BRD-004 SR-DEP-001
    monocypher_verifier.cpp)

target_include_directories(jihad_embedded_runtime
    PUBLIC ${CMAKE_CURRENT_SOURCE_DIR}/include
    # J-R2.3.9 — hal_imu_source.cpp pulls hal/i_imu.hpp + hal/hal_types.hpp
    # from the sibling `embedded/` tree.  The PUBLIC export is fine here
    # because the public header forward-declares `hal::IIMU` and the
    # implementation is the only TU that needs the full definition.
    PRIVATE ${CMAKE_CURRENT_SOURCE_DIR}/..
    # J-BPI.3e.5-ARM — monocypher headers (monocypher.h, monocypher-ed25519.h)
    PRIVATE ${CMAKE_CURRENT_SOURCE_DIR}/../_deps/monocypher)

# J-BPI.3e.5-ARM — compile monocypher C sources into the runtime library.
# Monocypher is portable C99 (BSD-2 / CC0), ~2000 LOC, no heap, no
# recursion, no exceptions — Rule #26 (AV Rule 206/119/208) compliant.
# Compiled for both host and ARM; the verifier is selected at runtime
# via #if defined(__ARM_ARCH) in payload_signature.cpp.
set(_MONOCYPHER_SOURCES
    ${CMAKE_CURRENT_SOURCE_DIR}/../_deps/monocypher/monocypher.c
    ${CMAKE_CURRENT_SOURCE_DIR}/../_deps/monocypher/monocypher-ed25519.c)
target_sources(jihad_embedded_runtime PRIVATE ${_MONOCYPHER_SOURCES})
# Monocypher is C, not C++ — set the language on the source files so
# the CXX compiler doesn't try to compile them.
set_source_files_properties(${_MONOCYPHER_SOURCES} PROPERTIES LANGUAGE C)

target_link_libraries(jihad_embedded_runtime
    PUBLIC
        ${_JIHAD_CORE_TARGET}
        jihad_plat_stm32_iwdg
        jihad_plat_stm32_mpu
        jihad_plat_stm32_fault
        # J-BPI.3e.5 — pure-C++ SHA-256 (FIPS 180-4) used by the
        # authority-separated package loaders to compute payload digests.
        jihad_bootloader_signature_verify)

if(NOT JIHAD_CROSS_COMPILE AND CMAKE_DL_LIBS)
    target_link_libraries(jihad_embedded_runtime PRIVATE ${CMAKE_DL_LIBS})
endif()

set_target_properties(jihad_embedded_runtime
    PROPERTIES POSITION_INDEPENDENT_CODE ON)

message(STATUS "Flight tasks target: jihad_embedded_runtime "
               "(linked against ${_JIHAD_CORE_TARGET}).")

# ---------------------------------------------------------------------------
# Tests — GoogleTest harness, host-only.
# ---------------------------------------------------------------------------
if(JIHAD_HAL_BUILD_TESTS)
    add_subdirectory(tests)
endif()
