# R4.1 parity runner — host-side ground truth for the native ↔ WASM diff.
# Built on every host (non-Emscripten) configure so the WASM parity tests
# can spawn it from ${CMAKE_BINARY_DIR}/parity_runner.
# CATEGORY: design_only (host tool — never linked into the flight binary).
# @req SR-PER-005

add_executable(parity_runner parity_runner.cpp)
target_link_libraries(parity_runner PRIVATE jihad_core)
# Output at the build-tree root (core_cpp/build/parity_runner) — the
# Python parity tests resolve the binary there.
set_target_properties(parity_runner PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY ${CMAKE_BINARY_DIR}
)
