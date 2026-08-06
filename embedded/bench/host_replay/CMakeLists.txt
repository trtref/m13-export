# ─────────────────────────────────────────────────────────────────────
# embedded/bench/host_replay/ — Rule #101 host-replay harness (Phase 7.2).
#
# J-PIPELINE.E2E.HOST-REPLAY-HARNESS: replays a canned IMU stream through
# the REAL flight loop (`register_flight_tasks` + scheduler) and records
# the actuator commands. This is the Rule #5 ladder rung-2 flight-path
# executor consumed by the Rule #101 differential-equivalence tests.
#
# Host-only: the harness drives the POSIX scheduler + std::thread and is
# never linked into the ARM flight image. The parent bench/CMakeLists.txt
# only descends here when NOT JIHAD_CROSS_COMPILE.
# ─────────────────────────────────────────────────────────────────────

add_library(jihad_bench_host_replay STATIC
    host_replay.cpp
)

target_include_directories(jihad_bench_host_replay
    PUBLIC
        ${CMAKE_CURRENT_SOURCE_DIR})

target_compile_features(jihad_bench_host_replay PUBLIC cxx_std_17)

# The harness drives the real runtime flight loop + scheduler, so it links
# the embedded runtime (register_flight_tasks, FlightTaskBindings) which
# transitively brings the GNC interfaces + rt scheduler.
target_link_libraries(jihad_bench_host_replay
    PUBLIC
        jihad_embedded_runtime)
