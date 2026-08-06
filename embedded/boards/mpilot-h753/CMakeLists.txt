# mPilot H753 board target — physical prototype, m13 HIL pending.

set(_embedded_root "${CMAKE_CURRENT_SOURCE_DIR}/../..")

# The Stage-6 preflight target is intentionally smaller than the flight BSP:
# it consumes the generated HardwareConfigurationV2 selection and probes the
# complete immutable onboard set on ARM without pulling the mission runtime or
# claiming a completed physical HIL campaign.
add_library(jihad_board_mpilot_h753_preflight OBJECT
    clock_init.cpp
    hardware_preflight.cpp
    peripheral_bringup.cpp
    px4io_pwm_out.cpp
    sensor_buses_init.cpp
    stm32_sensor_bus_factory.cpp
)

target_include_directories(jihad_board_mpilot_h753_preflight
    PUBLIC
        ${CMAKE_CURRENT_SOURCE_DIR}
        ${_embedded_root}
        ${_embedded_root}/hal
        ${_embedded_root}/platform/stm32/include
        ${_embedded_root}/runtime/include
)

target_link_libraries(jihad_board_mpilot_h753_preflight
    PUBLIC
        jihad_hardware_configuration_runtime
        jihad_plat_stm32_clock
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
        jihad_plat_stm32_spi_driver
        jihad_plat_stm32_i2c_driver
        jihad_plat_stm32_uart_driver
        jihad_plat_stm32_mdio_driver
        jihad_plat_stm32_fdcan_driver
        jihad_plat_stm32_gpio_driver
        jihad_plat_stm32_dwt
)

target_compile_definitions(jihad_board_mpilot_h753_preflight
    PUBLIC
        JIHAD_BOARD_MPILOT_H753=1
        JIHAD_HAL_STM32=1
        STM32H753xx
        JIHAD_BOARD_FLASH_APP_ORIGIN=0x08000000UL
)

add_library(jihad_board_mpilot_h753 OBJECT
    clock_init.cpp
    board_init.cpp
    hardware_preflight.cpp
    peripheral_bringup.cpp
    px4io_pwm_out.cpp
    sensor_buses_init.cpp
    stm32_sensor_bus_factory.cpp
)

target_include_directories(jihad_board_mpilot_h753
    PUBLIC
        ${CMAKE_CURRENT_SOURCE_DIR}
        ${_embedded_root}
        ${_embedded_root}/hal
        ${_embedded_root}/platform/stm32/include
        ${_embedded_root}/runtime/include
)

target_link_libraries(jihad_board_mpilot_h753
    PUBLIC
        jihad_hardware_configuration_runtime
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
        jihad_plat_stm32_spi_driver
        jihad_plat_stm32_i2c_driver
        jihad_plat_stm32_uart_driver
        jihad_plat_stm32_mdio_driver
        jihad_plat_stm32_fdcan_driver
        jihad_plat_stm32_gpio_driver
        jihad_plat_stm32_dwt
)

target_compile_definitions(jihad_board_mpilot_h753
    PUBLIC
        JIHAD_BOARD_MPILOT_H753=1
        JIHAD_HAL_STM32=1
        JIHAD_HAS_CAL_SECTION=1
        STM32H753xx
        JIHAD_BOARD_FLASH_APP_ORIGIN=0x08000000UL
)

set(JIHAD_BOARD_MANIFEST "${CMAKE_CURRENT_SOURCE_DIR}/board.yaml"
    CACHE FILEPATH "Active board manifest" FORCE)

if(JIHAD_CROSS_COMPILE)
    set(JIHAD_BOARD_LINKER_SCRIPT "${CMAKE_CURRENT_SOURCE_DIR}/linker.ld"
        CACHE FILEPATH "Board-specific linker script" FORCE)
    set(JIHAD_BOARD_STARTUP "${CMAKE_CURRENT_SOURCE_DIR}/startup.S"
        CACHE FILEPATH "Board-specific startup assembly" FORCE)
endif()

if(JIHAD_HAL_BUILD_TESTS AND NOT JIHAD_CROSS_COMPILE)
    add_subdirectory(tests)
endif()
