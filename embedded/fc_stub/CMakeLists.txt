# SPDX-License-Identifier: Apache-2.0
#
# embedded/fc_stub — Host-side stub Flight Computer (J-R5.12.12).
#
# This is NOT flight code. It is host-only and exists so the ground
# server's CommandVerifier (R5.12) has a counterparty to talk to in
# CI, before the real FC firmware is gated by the Rule #2 hardware-
# first board pick.

cmake_minimum_required(VERSION 3.16)

add_library(jihad_fc_stub STATIC
    command_ack_emitter.cpp
)

target_include_directories(jihad_fc_stub PUBLIC
    ${CMAKE_CURRENT_SOURCE_DIR}/include
)

target_compile_features(jihad_fc_stub PUBLIC cxx_std_17)
target_compile_options(jihad_fc_stub PRIVATE
    -Wall -Wextra -Wpedantic
)

# CLI driver — used by the Python parity test to drive the stub from
# outside the C++ process boundary (round-trip wire-format proof).
add_executable(fc_stub_cli cli/fc_stub_cli.cpp)
target_link_libraries(fc_stub_cli PRIVATE jihad_fc_stub)
target_compile_features(fc_stub_cli PRIVATE cxx_std_17)

# Tests are opt-in (gated by the parent build's `JIHAD_HAL_BUILD_TESTS`,
# which is the same flag that pulls in GoogleTest at the embedded/ root).
if(JIHAD_HAL_BUILD_TESTS)
    add_subdirectory(tests)
endif()
