# ─────────────────────────────────────────────────────────────────────
# micoair-h743 board target (SECONDARY flight target, v1).
#
# Included by embedded/CMakeLists.txt when -DJIHAD_BOARD=micoair-h743.
# Produces an OBJECT library `jihad_board_micoair_h743`.
#
# Co-equal with pixhawk-6x: same JIHAD HAL, same STM32H7 backends,
# same DAL B classification. Only the clock_init values, pin map,
# linker AXI_SRAM size, and sensor mix differ.
#
# Build modes (identical contract to pixhawk-6x):
#   * Host (default toolchain)  — clock_init + board_init compile but
#                                 register writes are stubs that return 0.
#                                 Used by host gtests + manifest sanity.
#   * Cross (arm-none-eabi)     — JIHAD_CROSS_COMPILE=ON, the linker
#                                 picks up linker.ld + startup.S so the
#                                 firmware/main.cpp link step yields an
#                                 ELF for STM32H743VIT6 on MicoAir H743.
# ─────────────────────────────────────────────────────────────────────

# ────────────────────────────────────────────────────────────────────
# Board OBJECT library — clock_init + board_init.
# ────────────────────────────────────────────────────────────────────
set(_embedded_root "${CMAKE_CURRENT_SOURCE_DIR}/../..")

add_library(jihad_board_micoair_h743 OBJECT
    clock_init.cpp
    board_init.cpp
    bmi270_config_blob.cpp
    peripheral_bringup.cpp
    shared_i2c_bus.cpp
    shared_spi_bus.cpp
    sensor_buses_init.cpp
    stm32_sensor_bus_factory.cpp
)

target_include_directories(jihad_board_micoair_h743
    PUBLIC
        ${CMAKE_CURRENT_SOURCE_DIR}
        ${_embedded_root}
        ${_embedded_root}/hal
        ${_embedded_root}/platform/stm32/include   # iwdg.hpp + mpu.hpp + fault_dump.hpp
        ${_embedded_root}/runtime/include          # flight_boot.hpp + i_fault_persist.hpp
)

# Sprint B production wire-up (v1.21): board_init.cpp now uses the
# real Iwdg + Mpu + Stm32H7FaultDumpDriver via flight_boot(). Same
# wire-up pattern as pixhawk-6x — both boards share STM32H7 family.
# @req SR-BRD-007 SR-BOOT-001 SR-DRV-015 SR-DRV-FAULT-DUMP-001
target_link_libraries(jihad_board_micoair_h743
    PUBLIC
        jihad_hardware_configuration_runtime
        jihad_plat_stm32_clock           # SR-BRD-005: clock_init() configurator
        jihad_plat_stm32_iwdg
        jihad_plat_stm32_mpu
        jihad_plat_stm32_fault
        jihad_embedded_runtime           # provides jihad::runtime::flight_boot()
        jihad_drv_stm32h7_fault_dump
        # v1.22: brown-out subsystem scaffold (late-binding IPower).
        jihad_drv_ina226_brownout
        # J-PIPELINE.E2E.MICOAIR-SENSOR-BUSES — production sensor
        # transports + board driver registration.
        # @req SR-HW-MICOAIR-SENSOR-BUS-001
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
        jihad_plat_stm32_spi_driver
        jihad_plat_stm32_gpio_driver
        jihad_plat_stm32_i2c_driver
        jihad_plat_stm32_uart_driver
        jihad_plat_stm32_fdcan_driver
        jihad_plat_stm32_pwm_dshot
        jihad_plat_stm32_dwt
)

if(JIHAD_HAL_STM32)
    target_compile_definitions(jihad_board_micoair_h743 PUBLIC JIHAD_HAL_STM32=1)
endif()

target_compile_definitions(jihad_board_micoair_h743
    PUBLIC
        JIHAD_BOARD_MICOAIR_H743=1
        JIHAD_BOARD_DAL_TARGET_B=1
        # J-CRT Phase 4B: linker.ld exports CAL_SECTION → real flash loader via
        # `defined(JIHAD_HAS_CAL_SECTION)`. Mirrored by board.yaml
        # `capabilities.cal_section: true`; parity enforced by
        # tools/check_cal_section_guard_parity.py.
        JIHAD_HAS_CAL_SECTION=1
        STM32H743xx
        # Application image starts at 0x08020000 (after the 128 KB PX4
        # bootloader region); firmware/main.cpp can use this constant
        # to validate that SCB->VTOR was set correctly by the loader.
        # Same offset as pixhawk-6x (PX4 board family convention).
        JIHAD_BOARD_FLASH_APP_ORIGIN=0x08020000UL
)

set(JIHAD_BOARD_MANIFEST "${CMAKE_CURRENT_SOURCE_DIR}/board.yaml"
    CACHE FILEPATH "Active board manifest" FORCE)

# Cross-compile only: hand off linker.ld + startup.S to firmware/.
if(JIHAD_CROSS_COMPILE)
    set(JIHAD_BOARD_LINKER_SCRIPT "${CMAKE_CURRENT_SOURCE_DIR}/linker.ld"
        CACHE FILEPATH "Board-specific linker script" FORCE)
    set(JIHAD_BOARD_STARTUP       "${CMAKE_CURRENT_SOURCE_DIR}/startup.S"
        CACHE FILEPATH "Board-specific startup assembly" FORCE)
endif()

# Host-side integration smoke tests (v1.21 Sprint B wire-up validation).
# Only built when the parent CMakeLists.txt enabled tests (default ON
# for the host build, OFF for cross-compile). Same gating as pixhawk-6x.
if(JIHAD_HAL_BUILD_TESTS AND NOT JIHAD_CROSS_COMPILE)
    add_subdirectory(tests)
endif()
