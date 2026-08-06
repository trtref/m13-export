# R3.13 fleet runner — drives one rocket directory through
# build_rocket_simulator and emits parity_runner-compatible JSON Lines.
# Spawned by py_glue/tests/test_fleet_runner_smoke.py from
# ${CMAKE_BINARY_DIR}/fleet_runner.
# CATEGORY: design_only (host tool — never linked into the flight binary).
# @req SR-DSN-FLEET-RUN-001 SR-DSN-FLEET-RUN-002

add_executable(fleet_runner fleet_runner.cpp)
target_link_libraries(fleet_runner PRIVATE jihad_core)
# Output at the build-tree root (core_cpp/build/fleet_runner) — the fleet
# smoke test resolves the binary there.
set_target_properties(fleet_runner PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY ${CMAKE_BINARY_DIR}
)
