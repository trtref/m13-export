# Tests for jihad::runtime::register_flight_tasks()
# @req SR-RT-FLIGHT-TASKS-001

set(RUNTIME_TEST_SOURCES
    test_flight_tasks.cpp
    # Servo HAL adapter delivery truth + feedback capability contract.
    # @req SR-RT-FLIGHT-TASKS-001 SR-HAL-001
    test_servo_actuator_sink.cpp
    # Sprint A.6.2 — EKF15Navigation running on jihad::rt::Scheduler.
    # @req SR-RT-EKF-ON-SCHED-001
    test_ekf_on_scheduler.cpp
    # Sprint B.4/B.5/B.6 — flight_boot orchestrator (IWDG + MPU + fault).
    # @req SR-BOOT-001
    test_flight_boot.cpp
    # Sprint A.4 — WCET monitor (worst-case execution time + miss-window).
    # @req SR-WCET-001
    test_wcet_monitor.cpp
    # Sprint A.5 — Software watchdog feeding the IWDG.
    # @req SR-RT-WDG-001
    test_rt_watchdog.cpp
    # Sprint A.5 — Lock-free SPSC trace logger.
    # @req SR-RT-LOGGER-001
    test_rt_logger.cpp
    # Sprint A.5 — Heap allocation tracker + post-init lockout.
    # @req SR-HEAP-GUARD-001
    test_heap_guard.cpp
    # Sprint D — Per-task stack overflow watermark monitor.
    # @req SR-STACK-GUARD-001
    test_stack_guard.cpp
    # Sprint C follow-up — triple-IMU voter integration in flight_tasks.
    # @req SR-HW-IMU-VOTE-001
    test_flight_tasks_triple_imu.cpp
    # Sprint B follow-up — Brown-Out Detection (Tier 1.6, DAL-A).
    # @req SR-PWR-BROWNOUT-001
    test_brownout_monitor.cpp
    # J-R2.6.5 — Pre-flight Built-In Test runner.
    # @req SR-RT-BIT-001
    test_bit.cpp
    # Phase 0B replacement for the retired mixed Mission/Params boot aggregate.
    # @req SR-RT-BIT-001 SR-CAL-001
    test_flight_preflight_init.cpp
    # J-R2.3.9 — HAL → Runtime adapter for the triple-IMU voter.
    # @req SR-HW-IMU-VOTE-001
    test_hal_imu_source.cpp
    # J-CRT Phase 1 — IMU calibration adapter (bias + scale wrapper).
    # Locks sign convention + Rule #20 identity passthrough + status
    # pass-through. Closes HARDWARE_STAGE6_AUDIT §34 at adapter level.
    # @req SR-CAL-001 SR-HAL-001 SR-HW-IMU-VOTE-001 SR-DEP-001
    test_calibrated_imu_adapter.cpp
    # J-R2.3.10 — On-board calibration orchestrator components.
    # @req SR-CAL-001
    test_still_detector.cpp
    test_orientation_detector.cpp
    test_calibration_orchestrator.cpp
    # J-CRT Phase 5 — calibration-mode boot seam + enter_calibration_mode.
    # @req SR-CAL-001
    test_calibration_mode_entry.cpp
    # J-BPI.7.5.CAL-K3-WRITER — CAL erase/program/verify host tests.
    # @req SR-CAL-001
    test_cal_flash_writer.cpp
    # J-BPI.7.5.CAL-K4-INDEPENDENT-SIG — real CAL Ed25519 verification.
    # @req SR-CAL-001 SR-DEP-001
    test_cal_signature.cpp
    # Real Ed25519 verification for the shared package verifier.
    # @req SR-BRD-004 SR-DEP-001
    test_payload_signature.cpp
    # Active JGNC/JBEB + contained historical JEXE fixed-envelope loader.
    test_flight_package_wire_loader.cpp
    # Active GNC/JBEB decoder + bounded historical JEXE v2 inspection.
    test_flight_package_semantic_adapter.cpp
    # Active JGNC must precede JBEB; missing or malformed event authority
    # fails closed before any board event dispatch.
    test_flight_package_boot_gate.cpp
    # GNC-owned JGTB/JTLS/JTLQ parser and FLASH transport coverage.
    # @req SR-CTL-GAIN-TABLE-002 SR-CTL-LQR-FLIGHT-READY-001
    test_gain_table_loader.cpp
    # BoardEventBindingPackage runtime consumer: predicates, dependencies,
    # endpoint policy, one-shot dispatch, ack timeout, and fail-closed.
    # @req SR-FLIGHT-EVENT-001
    test_board_event_coordinator.cpp
    # L431 FDCAN board-event HAL adapter: reference frame codec, arm gate,
    # continuity readiness, transport refusal, and pulse auto-off.
    # @req SR-FLIGHT-EVENT-001
    test_board_event_l431_hal.cpp
    # J-R2.4.6 — Power-budget verification harness.
    # @req SR-PWR-BUDGET-001
    test_power_budget_verifier.cpp
    # J-R2.6.3 — Boot-stage telemetry emitter (recovered_crash → StatusText).
    # @req SR-BRIDGE-TELEM-001
    test_telemetry_init.cpp
    # J-BPI.3g.2 — Per-phase sensor matrix POD invariants + round-trip.
    # @req SR-CTL-PARAMS-001
    test_flight_runtime_sensor_phase_matrix.cpp
    # J-BPI.5.3 (F100) — flight_bindings dispatch from mission backend ids.
    # @req SR-FLIGHT-PACKAGE-002
    ${CMAKE_CURRENT_SOURCE_DIR}/../../firmware/tests/test_flight_bindings.cpp
    # J-SEEKER-ACTIVATION — on-board seeker flight task (uncage guard +
    # body→NED LOS feed into NavState for PN).
    # @req SR-RT-FLIGHT-TASKS-001
    test_flight_seeker_activation.cpp
)

foreach(src ${RUNTIME_TEST_SOURCES})
    get_filename_component(target ${src} NAME_WE)
    # J-BPI.5.3 — the flight_bindings test is sourced from
    # embedded/firmware/tests/ and needs the flight_bindings.cpp TU
    # compiled alongside it (the firmware target itself is ARM-only;
    # this is the host-side compile of the dispatch logic).
    if(target STREQUAL "test_flight_bindings" OR
       target STREQUAL "test_flight_tasks")
        add_executable(${target}
            ${src}
            ${CMAKE_CURRENT_SOURCE_DIR}/../../firmware/flight_bindings.cpp)
        # The test includes "embedded/firmware/flight_bindings.hpp" via
        # the relative path "../flight_bindings.hpp" or the project-root
        # absolute "embedded/firmware/flight_bindings.hpp". Add both so
        # either spelling works.
        target_include_directories(${target} PRIVATE
            ${CMAKE_CURRENT_SOURCE_DIR}/../../../
            ${CMAKE_CURRENT_SOURCE_DIR}/../../firmware)
        # J-SEEKER-ACTIVATION — flight_bindings.cpp's dispatch_seeker calls
        # the HalDriverRegistry (create_seeker). The registry lives in
        # jihad_hal, so the host-side test of the dispatch logic must link
        # it. (The ARM firmware target already links jihad_hal.)
        target_link_libraries(${target} PRIVATE jihad_hal)
    else()
        add_executable(${target} ${src})
    endif()
    if(TARGET GTest::gtest_main)
        target_link_libraries(${target}
            PRIVATE jihad_embedded_runtime GTest::gtest_main)
    else()
        target_link_libraries(${target}
            PRIVATE jihad_embedded_runtime gtest_main)
    endif()
    # J-R7.43.1 — Host runtime tests use design_only sim helpers (TruthNavigation
    # / NoisyTruthNavigation), which J-R7.9.7 split out of the flight library
    # (jihad_embedded_runtime links jihad_core_flight, the flight-pure lib).
    # A test EXECUTABLE is NOT the flight binary, so linking the design superset
    # here is Rule #6-correct (and fixes the post-J-R7.9.7 link break: undefined
    # vtable for jihad::gnc::TruthNavigation). jihad_core_design PUBLIC-links
    # jihad_core_flight, so symbols stay single-defined.
    if(TARGET jihad_core_design)
        target_link_libraries(${target} PRIVATE jihad_core_design)
    endif()
    add_test(NAME ${target} COMMAND ${target})
    # 30 s default; the EKF-on-scheduler test runs five 0.5–1.5 s scheduled
    # workloads back-to-back (≈ 3.5 s on host) so the global default is
    # tight when CTest launches in parallel.  Bump to 60 s.
    set_tests_properties(${target} PROPERTIES TIMEOUT 60)
endforeach()
