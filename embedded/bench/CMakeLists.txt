# ─────────────────────────────────────────────────────────────────────
# embedded/bench/ — R5 isolation test infrastructure.
#
# Per RELEASE_5_PLAN.md §R5.0:
#   * `common/`  → BenchRunner abstract + Metrics + CsvWriter (this phase).
#   * `noop/`    → Acceptance-gate bench: produces a signed empty bundle.
#   * `direct/`, `sensor/`, ...  → opened by R5.1+ once HW is on the bench.
#
# Builds for both host (unit tests) and ARM cross (firmware bench mode).
# Per .windsurfrules Rule #5 the FP determinism flags from the parent
# scope already apply (-ffp-contract=off -fno-fast-math).
# ─────────────────────────────────────────────────────────────────────

add_library(jihad_bench_common STATIC
    common/bench_runner.cpp
    common/bench_metrics.cpp
    common/bench_csv_writer.cpp
)

target_include_directories(jihad_bench_common
    PUBLIC
        ${CMAKE_CURRENT_SOURCE_DIR})

target_compile_features(jihad_bench_common PUBLIC cxx_std_17)

# noop bench — used by the dispatcher acceptance test (R5.0 gate).
add_library(jihad_bench_noop STATIC
    noop/noop_bench.cpp
)

target_link_libraries(jihad_bench_noop PUBLIC jihad_bench_common)
target_include_directories(jihad_bench_noop PUBLIC ${CMAKE_CURRENT_SOURCE_DIR})

# host_replay — Rule #101 host-replay harness (Phase 7.2). Host-only:
# it drives the POSIX scheduler + std::thread and links the embedded
# runtime, so it is never part of the ARM flight image.
if(NOT JIHAD_CROSS_COMPILE)
    add_subdirectory(host_replay)
endif()

# Tests build only on host (not flight firmware).
if(JIHAD_HAL_BUILD_TESTS AND NOT JIHAD_CROSS_COMPILE)
    add_subdirectory(tests)
endif()
