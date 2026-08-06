# ─────────────────────────────────────────────────────────────────────
# badr3-h753 board-level tests (host).
#
# Verifies the board clock layer: the constants reach the Badr3 400 MHz /
# 200 MHz / 80 MHz operating point, and make_clock_config() is accepted by
# the shared STM32H7 clock configurator's pure LOGIC layer
# (compute_registers). No silicon required.
# ─────────────────────────────────────────────────────────────────────

set(_embedded_root "${CMAKE_CURRENT_SOURCE_DIR}/../../..")

add_executable(test_badr3_h753_clock
    test_badr3_h753_clock.cpp
)

if(TARGET GTest::gtest_main)
    target_link_libraries(test_badr3_h753_clock
        PRIVATE
            jihad_board_badr3_h753
            jihad_plat_stm32_clock
            GTest::gtest
            GTest::gtest_main
    )
else()
    target_link_libraries(test_badr3_h753_clock
        PRIVATE
            jihad_board_badr3_h753
            jihad_plat_stm32_clock
            gtest
            gtest_main
    )
endif()

target_include_directories(test_badr3_h753_clock
    PRIVATE
        ${_embedded_root}
        ${_embedded_root}/platform/stm32/include
)

add_test(NAME test_badr3_h753_clock
         COMMAND test_badr3_h753_clock)

# ─────────────────────────────────────────────────────────────────────
# J-R2.1-BADR3.6 — board_init integration smoke test. Verifies the
# foundation boot (clock + flight_boot[IWDG+MPU+fault-persist] + brown-out)
# and the injected-driver wiring (config store / power monitor / pyro
# disarm) with host fakes. Mirrors the micoair-h743 boot integration test.
# ─────────────────────────────────────────────────────────────────────
add_executable(test_badr3_board_init
    test_badr3_board_init.cpp
)

if(TARGET GTest::gtest_main)
    target_link_libraries(test_badr3_board_init
        PRIVATE
            jihad_board_badr3_h753
            jihad_plat_stm32_iwdg
            jihad_plat_stm32_mpu
            jihad_plat_stm32_fault
            jihad_embedded_runtime
            jihad_drv_stm32h7_fault_dump
            GTest::gtest
            GTest::gtest_main
    )
else()
    target_link_libraries(test_badr3_board_init
        PRIVATE
            jihad_board_badr3_h753
            jihad_plat_stm32_iwdg
            jihad_plat_stm32_mpu
            jihad_plat_stm32_fault
            jihad_embedded_runtime
            jihad_drv_stm32h7_fault_dump
            gtest
            gtest_main
    )
endif()

target_include_directories(test_badr3_board_init
    PRIVATE
        ${_embedded_root}
        ${_embedded_root}/platform/stm32/include
        ${_embedded_root}/runtime/include
)

add_test(NAME test_badr3_board_init
         COMMAND test_badr3_board_init)

# ─────────────────────────────────────────────────────────────────────
# J-PIPELINE.E2E.BADR3-MAIN-DISPATCH — confirmed peripheral bus wiring.
# Verifies SPI5/I2C1/I2C2 factory mapping and no-arg board_init() use of
# the installed factory without claiming HIL sensor success.
# ─────────────────────────────────────────────────────────────────────
add_executable(test_badr3_sensor_buses_wire
    test_badr3_sensor_buses_wire.cpp
)

if(TARGET GTest::gtest_main)
    target_link_libraries(test_badr3_sensor_buses_wire
        PRIVATE
            jihad_board_badr3_h753
            jihad_plat_stm32_iwdg
            jihad_plat_stm32_mpu
            jihad_plat_stm32_fault
            jihad_embedded_runtime
            jihad_drv_stm32h7_fault_dump
            jihad_drv_fm25v05
            jihad_drv_ina228
            jihad_drv_bmp388
            jihad_plat_stm32_spi_driver
            jihad_plat_stm32_i2c_driver
            GTest::gtest
            GTest::gtest_main
    )
else()
    target_link_libraries(test_badr3_sensor_buses_wire
        PRIVATE
            jihad_board_badr3_h753
            jihad_plat_stm32_iwdg
            jihad_plat_stm32_mpu
            jihad_plat_stm32_fault
            jihad_embedded_runtime
            jihad_drv_stm32h7_fault_dump
            jihad_drv_fm25v05
            jihad_drv_ina228
            jihad_drv_bmp388
            jihad_plat_stm32_spi_driver
            jihad_plat_stm32_i2c_driver
            gtest
            gtest_main
    )
endif()

target_include_directories(test_badr3_sensor_buses_wire
    PRIVATE
        ${_embedded_root}
        ${_embedded_root}/platform/stm32/include
        ${_embedded_root}/runtime/include
)

add_test(NAME test_badr3_sensor_buses_wire
         COMMAND test_badr3_sensor_buses_wire)
