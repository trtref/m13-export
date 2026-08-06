# ─────────────────────────────────────────────────────────────────────
# pixhawk-6x board-level integration tests
#
# These are host-side smoke tests that wire the actual board_init.cpp
# against the production drivers (Iwdg + Mpu + Stm32H7FaultDumpDriver
# + flight_boot) and verify the integration plumbing without needing
# real silicon. The drivers' default no-op host MMIO writers keep the
# tests deterministic.
# ─────────────────────────────────────────────────────────────────────

set(_embedded_root "${CMAKE_CURRENT_SOURCE_DIR}/../../..")

add_executable(test_pixhawk_boot_integration
    test_pixhawk_boot_integration.cpp
)

if(TARGET GTest::gtest_main)
    target_link_libraries(test_pixhawk_boot_integration
        PRIVATE
            jihad_board_pixhawk_6x
            jihad_plat_stm32_iwdg
            jihad_plat_stm32_mpu
            jihad_plat_stm32_fault
            jihad_embedded_runtime
            jihad_drv_stm32h7_fault_dump
            GTest::gtest
            GTest::gtest_main
    )
else()
    target_link_libraries(test_pixhawk_boot_integration
        PRIVATE
            jihad_board_pixhawk_6x
            jihad_plat_stm32_iwdg
            jihad_plat_stm32_mpu
            jihad_plat_stm32_fault
            jihad_embedded_runtime
            jihad_drv_stm32h7_fault_dump
            gtest
            gtest_main
    )
endif()

target_include_directories(test_pixhawk_boot_integration
    PRIVATE
        ${_embedded_root}
        ${_embedded_root}/runtime/include
        ${_embedded_root}/platform/stm32/include
)

add_test(NAME test_pixhawk_boot_integration
         COMMAND test_pixhawk_boot_integration)

# ─────────────────────────────────────────────────────────────────────
# J-R3.7.4-WIRE-IMU — Triple-IMU sensor_buses_init wire-up.
# @req SR-HW-IMU-WIRE-001
# ─────────────────────────────────────────────────────────────────────
add_executable(test_sensor_buses_wire
    test_sensor_buses_wire.cpp
)

if(TARGET GTest::gtest_main)
    target_link_libraries(test_sensor_buses_wire
        PRIVATE
            jihad_board_pixhawk_6x
            jihad_drv_icm42688p
            jihad_drv_icm45686
            jihad_drv_bmi088
            jihad_embedded_runtime
            GTest::gtest
            GTest::gtest_main
    )
else()
    target_link_libraries(test_sensor_buses_wire
        PRIVATE
            jihad_board_pixhawk_6x
            jihad_drv_icm42688p
            jihad_drv_icm45686
            jihad_drv_bmi088
            jihad_embedded_runtime
            gtest
            gtest_main
    )
endif()

target_include_directories(test_sensor_buses_wire
    PRIVATE
        ${_embedded_root}
        ${_embedded_root}/runtime/include
)

add_test(NAME test_sensor_buses_wire
         COMMAND test_sensor_buses_wire)

add_executable(test_pixhawk_board_revision_detector
    test_board_revision_detector.cpp
)

if(TARGET GTest::gtest_main)
    target_link_libraries(test_pixhawk_board_revision_detector
        PRIVATE jihad_board_pixhawk_6x GTest::gtest GTest::gtest_main)
else()
    target_link_libraries(test_pixhawk_board_revision_detector
        PRIVATE jihad_board_pixhawk_6x gtest gtest_main)
endif()

target_include_directories(test_pixhawk_board_revision_detector
    PRIVATE ${_embedded_root})

add_test(NAME test_pixhawk_board_revision_detector
         COMMAND test_pixhawk_board_revision_detector)
