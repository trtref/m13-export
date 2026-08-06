# ─────────────────────────────────────────────────────────────────────
# micoair-h743 board-level integration tests
#
# Host-side smoke tests that wire the actual board_init.cpp against
# the production drivers (Iwdg + Mpu + Stm32H7FaultDumpDriver +
# flight_boot) and verify the integration plumbing without needing
# real silicon. Same pattern as pixhawk-6x integration tests.
# ─────────────────────────────────────────────────────────────────────

set(_embedded_root "${CMAKE_CURRENT_SOURCE_DIR}/../../..")

add_executable(test_micoair_boot_integration
    test_micoair_boot_integration.cpp
)

if(TARGET GTest::gtest_main)
    target_link_libraries(test_micoair_boot_integration
        PRIVATE
            jihad_board_micoair_h743
            jihad_plat_stm32_iwdg
            jihad_plat_stm32_mpu
            jihad_plat_stm32_fault
            jihad_embedded_runtime
            jihad_drv_stm32h7_fault_dump
            GTest::gtest
            GTest::gtest_main
    )
else()
    target_link_libraries(test_micoair_boot_integration
        PRIVATE
            jihad_board_micoair_h743
            jihad_plat_stm32_iwdg
            jihad_plat_stm32_mpu
            jihad_plat_stm32_fault
            jihad_embedded_runtime
            jihad_drv_stm32h7_fault_dump
            gtest
            gtest_main
    )
endif()

target_include_directories(test_micoair_boot_integration
    PRIVATE
        ${_embedded_root}
        ${_embedded_root}/runtime/include
        ${_embedded_root}/platform/stm32/include
)

add_test(NAME test_micoair_boot_integration
         COMMAND test_micoair_boot_integration)

# ─────────────────────────────────────────────────────────────────────
# J-PIPELINE.E2E.MICOAIR-SENSOR-BUSES — board sensor transport wiring.
# @req SR-HW-MICOAIR-SENSOR-BUS-001
# ─────────────────────────────────────────────────────────────────────
add_executable(test_micoair_sensor_buses_wire
    test_micoair_sensor_buses_wire.cpp
)

if(TARGET GTest::gtest_main)
    target_link_libraries(test_micoair_sensor_buses_wire
        PRIVATE
            jihad_board_micoair_h743
            jihad_drv_bmi270
            jihad_drv_bmi088
            jihad_drv_dps310
            jihad_drv_ist8310
            jihad_drv_ina226
            jihad_drv_ina228
            jihad_drv_bq40z80
            jihad_drv_ubx_gps
            jihad_drv_navdata160_gps
            jihad_drv_pwm_dshot
            jihad_drv_xqpower_can
            jihad_drv_rfd900x
            jihad_embedded_runtime
            GTest::gtest
            GTest::gtest_main
    )
else()
    target_link_libraries(test_micoair_sensor_buses_wire
        PRIVATE
            jihad_board_micoair_h743
            jihad_drv_bmi270
            jihad_drv_bmi088
            jihad_drv_dps310
            jihad_drv_ist8310
            jihad_drv_ina226
            jihad_drv_ina228
            jihad_drv_bq40z80
            jihad_drv_ubx_gps
            jihad_drv_navdata160_gps
            jihad_drv_pwm_dshot
            jihad_drv_xqpower_can
            jihad_drv_rfd900x
            jihad_embedded_runtime
            gtest
            gtest_main
    )
endif()

target_include_directories(test_micoair_sensor_buses_wire
    PRIVATE
        ${_embedded_root}
        ${_embedded_root}/runtime/include
        ${_embedded_root}/platform/stm32/include
)

add_test(NAME test_micoair_sensor_buses_wire
         COMMAND test_micoair_sensor_buses_wire)

# Host-injected MMIO proof for RCC + GPIO alternate-function bring-up.
add_executable(test_micoair_peripheral_bringup
    test_micoair_peripheral_bringup.cpp
)

if(TARGET GTest::gtest_main)
    target_link_libraries(test_micoair_peripheral_bringup
        PRIVATE jihad_board_micoair_h743 GTest::gtest GTest::gtest_main)
else()
    target_link_libraries(test_micoair_peripheral_bringup
        PRIVATE jihad_board_micoair_h743 gtest gtest_main)
endif()

target_include_directories(test_micoair_peripheral_bringup
    PRIVATE ${_embedded_root})

add_test(NAME test_micoair_peripheral_bringup
         COMMAND test_micoair_peripheral_bringup)

add_executable(test_micoair_shared_spi_bus
    test_micoair_shared_spi_bus.cpp
)

if(TARGET GTest::gtest_main)
    target_link_libraries(test_micoair_shared_spi_bus
        PRIVATE jihad_board_micoair_h743 GTest::gtest GTest::gtest_main)
else()
    target_link_libraries(test_micoair_shared_spi_bus
        PRIVATE jihad_board_micoair_h743 gtest gtest_main)
endif()

target_include_directories(test_micoair_shared_spi_bus
    PRIVATE ${_embedded_root})

add_test(NAME test_micoair_shared_spi_bus
         COMMAND test_micoair_shared_spi_bus)

add_executable(test_micoair_shared_i2c_bus
    test_micoair_shared_i2c_bus.cpp
)

if(TARGET GTest::gtest_main)
    target_link_libraries(test_micoair_shared_i2c_bus
        PRIVATE jihad_board_micoair_h743 GTest::gtest GTest::gtest_main)
else()
    target_link_libraries(test_micoair_shared_i2c_bus
        PRIVATE jihad_board_micoair_h743 gtest gtest_main)
endif()

target_include_directories(test_micoair_shared_i2c_bus
    PRIVATE ${_embedded_root})

add_test(NAME test_micoair_shared_i2c_bus
         COMMAND test_micoair_shared_i2c_bus)
