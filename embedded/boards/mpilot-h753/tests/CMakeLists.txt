set(_embedded_root "${CMAKE_CURRENT_SOURCE_DIR}/../../..")

function(add_mpilot_board_test target source)
    add_executable(${target} ${source})
    target_link_libraries(${target}
        PRIVATE
            jihad_board_mpilot_h753
            jihad_plat_stm32_clock
            jihad_plat_stm32_iwdg
            jihad_plat_stm32_mpu
            jihad_plat_stm32_fault
            jihad_embedded_runtime
            jihad_drv_stm32h7_fault_dump
            jihad_drv_lins688bf
            jihad_drv_icm45686
            jihad_drv_iim42652
            jihad_drv_bmm150
            jihad_drv_bmp388
            jihad_drv_ina228
            jihad_drv_fm25v05
            jihad_drv_ac160_uart
            jihad_drv_pwm_dshot
            jihad_drv_xqpower_can
            jihad_drv_dronecan_gps
            jihad_drv_navdata160_gps
            jihad_drv_ubx_gps
            jihad_drv_rfd900x
            jihad_drv_lan8742
            jihad_drv_l431_fuze_presence
            jihad_drv_gimbal_ir_serial
            jihad_plat_stm32_spi_driver
            jihad_plat_stm32_i2c_driver
            jihad_plat_stm32_uart_driver
            jihad_plat_stm32_mdio_driver
            jihad_plat_stm32_fdcan_driver
            jihad_plat_stm32_gpio_driver
            jihad_plat_stm32_dwt
    )
    if(TARGET GTest::gtest_main)
        target_link_libraries(${target} PRIVATE GTest::gtest GTest::gtest_main)
    else()
        target_link_libraries(${target} PRIVATE gtest gtest_main)
    endif()
    target_include_directories(${target}
        PRIVATE
            ${_embedded_root}
            ${_embedded_root}/platform/stm32/include
            ${_embedded_root}/runtime/include
    )
    add_test(NAME ${target} COMMAND ${target})
endfunction()

add_mpilot_board_test(test_mpilot_h753_clock test_mpilot_h753_clock.cpp)
add_mpilot_board_test(
    test_mpilot_peripheral_bringup
    test_peripheral_bringup.cpp
)
add_mpilot_board_test(
    test_mpilot_hardware_preflight
    test_mpilot_hardware_preflight.cpp
)
add_mpilot_board_test(test_mpilot_board_init test_mpilot_board_init.cpp)
add_mpilot_board_test(
    test_mpilot_board_event_hal
    test_mpilot_board_event_hal.cpp
)
add_mpilot_board_test(
    test_mpilot_sensor_buses_wire
    test_mpilot_sensor_buses_wire.cpp
)
add_mpilot_board_test(test_mpilot_px4io_pwm_out test_px4io_pwm_out.cpp)
add_mpilot_board_test(
    test_mpilot_ac160_flight_wire
    test_mpilot_ac160_flight_wire.cpp
)
add_mpilot_board_test(
    test_mpilot_navdata160_flight_wire
    test_mpilot_navdata160_flight_wire.cpp
)
target_sources(test_mpilot_navdata160_flight_wire PRIVATE
    ${_embedded_root}/firmware/flight_bindings.cpp
)
target_include_directories(test_mpilot_navdata160_flight_wire PRIVATE
    ${_embedded_root}/firmware
)
target_link_libraries(test_mpilot_navdata160_flight_wire PRIVATE jihad_hal)
if(TARGET jihad_core_design)
    target_link_libraries(test_mpilot_navdata160_flight_wire PRIVATE
        jihad_core_design
    )
endif()
