# ─────────────────────────────────────────────────────────────────────
# embedded/bench/tests/ — host-only unit tests for R5.0 infrastructure.
# ─────────────────────────────────────────────────────────────────────

add_executable(test_bench_runner_lifecycle
    test_bench_runner_lifecycle.cpp
)
target_link_libraries(test_bench_runner_lifecycle
    PRIVATE
        jihad_bench_common
        jihad_bench_noop
        GTest::gtest_main)
add_test(NAME bench_runner_lifecycle
         COMMAND test_bench_runner_lifecycle)

add_executable(test_bench_metrics
    test_bench_metrics.cpp
)
target_link_libraries(test_bench_metrics
    PRIVATE
        jihad_bench_common
        GTest::gtest_main)
add_test(NAME bench_metrics
         COMMAND test_bench_metrics)

add_executable(test_bench_csv_writer
    test_bench_csv_writer.cpp
)
target_link_libraries(test_bench_csv_writer
    PRIVATE
        jihad_bench_common
        GTest::gtest_main)
add_test(NAME bench_csv_writer
         COMMAND test_bench_csv_writer)

add_executable(test_bench_noop
    test_bench_noop.cpp
)
target_link_libraries(test_bench_noop
    PRIVATE
        jihad_bench_common
        jihad_bench_noop
        GTest::gtest_main)
add_test(NAME bench_noop
         COMMAND test_bench_noop)

# ─────────────────────────────────────────────────────────────────────
# J-PIPELINE.E2E.HOST-REPLAY-HARNESS (Phase 7.2) — validates the Rule
# #101 host-replay executor: replays a canned IMU stream through the real
# flight loop and records actuator commands. Host-only.
# ─────────────────────────────────────────────────────────────────────
add_executable(test_host_replay
    test_host_replay.cpp
    ${CMAKE_CURRENT_SOURCE_DIR}/../../firmware/flight_bindings.cpp
)
target_include_directories(test_host_replay PRIVATE
    ${CMAKE_CURRENT_SOURCE_DIR}/../../../
    ${CMAKE_CURRENT_SOURCE_DIR}/../../firmware
)
target_link_libraries(test_host_replay
    PRIVATE
        jihad_bench_host_replay
        jihad_embedded_runtime
        jihad_hal
        GTest::gtest_main)
if(TARGET jihad_core_design)
    target_link_libraries(test_host_replay
        PRIVATE jihad_core_design)
endif()
add_test(NAME host_replay
         COMMAND test_host_replay)
set_tests_properties(host_replay PROPERTIES TIMEOUT 60)

# J-PIPELINE.E2E.AXIOMS-VERIFICATION — JSON probe consumed by
# py_glue/tests/test_pipeline_equivalence_sliced_vs_fat.py.
# It links the host-replay harness with the production flight bindings TU
# so the Python test can assert the four Part-1 axioms against a real
# register_flight_tasks execution without requiring ARM hardware.
add_executable(host_replay_axioms_probe
    host_replay_axioms_probe.cpp
    ${CMAKE_CURRENT_SOURCE_DIR}/../../firmware/flight_bindings.cpp
)
target_include_directories(host_replay_axioms_probe PRIVATE
    ${CMAKE_CURRENT_SOURCE_DIR}/../../../
    ${CMAKE_CURRENT_SOURCE_DIR}/../../firmware
)
target_link_libraries(host_replay_axioms_probe
    PRIVATE
        jihad_bench_host_replay
        jihad_embedded_runtime
        jihad_hal
)
if(TARGET jihad_core_design)
    target_link_libraries(host_replay_axioms_probe
        PRIVATE jihad_core_design)
endif()
