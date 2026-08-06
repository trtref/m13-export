# SPDX-License-Identifier: Apache-2.0
#
# embedded/fc_stub/tests — GTest suite for the host-side stub FC.

include(GoogleTest)

add_executable(test_fc_stub_command_ack_emitter
    test_command_ack_emitter.cpp
)

target_link_libraries(test_fc_stub_command_ack_emitter PRIVATE
    jihad_fc_stub
    GTest::gtest_main
)

target_compile_features(test_fc_stub_command_ack_emitter PRIVATE cxx_std_17)

gtest_discover_tests(test_fc_stub_command_ack_emitter)
