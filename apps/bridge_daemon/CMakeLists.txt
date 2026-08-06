# J-R4.8.2 bridge daemon — software-only host launcher that consumes
# ServoCommandFrame frames through an SPSC ring and drives a MockServoHal
# backend (optional WS relay via --ws-relay). Hardware backends (R4.7.x)
# become drop-in replacements via the IServoHal abstraction. The daemon
# *implementation* lives in core_cpp/src/bridge/ (flight_essential); this
# main() is the host entry point only.
# CATEGORY: design_only (host launcher — never linked into the flight binary).
# @req SR-BRIDGE-DAEMON-001 SR-BRIDGE-DAEMON-002
# @req SR-BRIDGE-DAEMON-003 SR-BRIDGE-DAEMON-004

add_executable(bridge_daemon main.cpp)
target_link_libraries(bridge_daemon PRIVATE jihad_core)
# Output at the build-tree root (core_cpp/build/bridge_daemon) — the
# server (py_glue bridge.py) and bridge tests resolve the binary there.
set_target_properties(bridge_daemon PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY ${CMAKE_BINARY_DIR}
)
