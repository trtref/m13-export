# ─────────────────────────────────────────────────────────────────────
# pixhawk-6x board target (PRIMARY flight target, v2).
#
# Included by embedded/CMakeLists.txt when -DJIHAD_BOARD=pixhawk-6x.
# Produces an OBJECT library `jihad_board_pixhawk_6x`.
#
# Build modes:
#   * Host (default toolchain)  — clock_init + board_init compile but
#                                 register writes are stubs that return 0.
#                                 Used by host gtests + manifest sanity.
#   * Cross (arm-none-eabi)     — JIHAD_CROSS_COMPILE=ON, the linker
#                                 picks up linker.ld + startup.S so the
#                                 firmware/main.cpp link step yields an
#                                 ELF for STM32H753II on Pixhawk 6X.
# ─────────────────────────────────────────────────────────────────────

# ────────────────────────────────────────────────────────────────────
# Board OBJECT library — clock_init + board_init.
# ────────────────────────────────────────────────────────────────────
set(_embedded_root "${CMAKE_CURRENT_SOURCE_DIR}/../..")

add_library(jihad_board_pixhawk_6x OBJECT
    clock_init.cpp
    board_init.cpp
    board_revision_detector.cpp
    peripheral_bringup.cpp
    sensor_buses_init.cpp
    stm32_board_revision_io.cpp
    # Production STM32 transport factory for the revision-specific
    # internal sensors plus authored external I2C/UART/CAN/PWM endpoints.
    # Installed via a constructor-priority hook so it
    # beats `do_board_init()`'s sensor_buses_init step 7. Closes
    # MOCK_DEBT::stm32-spi-factory-production-missing (Cat 0, Phase 0c).
    # @req SR-HW-IMU-WIRE-001
    stm32_sensor_bus_factory.cpp
)

target_include_directories(jihad_board_pixhawk_6x
    PUBLIC
        ${CMAKE_CURRENT_SOURCE_DIR}
        ${_embedded_root}
        ${_embedded_root}/hal
        ${_embedded_root}/platform/stm32/include   # iwdg.hpp + mpu.hpp + fault_dump.hpp
        ${_embedded_root}/runtime/include          # flight_boot.hpp + i_fault_persist.hpp
)

# Sprint B production wire-up (v1.21): board_init.cpp now uses the
# real Iwdg + Mpu + Stm32H7FaultDumpDriver via flight_boot(). The
# board OBJECT library inherits the link interfaces of those targets
# so the final firmware/main.cpp link step picks up the right symbols.
# @req SR-BRD-007 SR-BOOT-001 SR-DRV-015 SR-DRV-FAULT-DUMP-001
target_link_libraries(jihad_board_pixhawk_6x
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
        # Revision-bound internal sensors and configurable external drivers.
        # @req SR-HW-IMU-WIRE-001
        jihad_drv_icm42688p
        jihad_drv_icm45686
        jihad_drv_bmi088
        jihad_drv_icp201xx
        jihad_drv_bmp388
        jihad_drv_bmm150
        jihad_drv_ubx_gps
        jihad_drv_navdata160_gps
        jihad_drv_ina226
        jihad_drv_ina228
        jihad_drv_bq40z80
        jihad_drv_pwm_dshot
        jihad_drv_xqpower_can
        jihad_drv_rfd900x
        # Production transports used by the authored hardware tuple.
        # @req SR-HW-IMU-WIRE-001 SR-DEP-001
        jihad_plat_stm32_spi_driver
        jihad_plat_stm32_gpio_driver
        jihad_plat_stm32_i2c_driver
        jihad_plat_stm32_uart_driver
        jihad_plat_stm32_fdcan_driver
        jihad_plat_stm32_pwm_dshot
        jihad_plat_stm32_dwt
)

if(JIHAD_HAL_STM32)
    target_compile_definitions(jihad_board_pixhawk_6x PUBLIC JIHAD_HAL_STM32=1)
endif()

target_compile_definitions(jihad_board_pixhawk_6x
    PUBLIC
        JIHAD_BOARD_PIXHAWK_6X=1
        JIHAD_BOARD_DAL_TARGET_B=1
        # J-CRT Phase 4B: this board's linker.ld exports the CAL_SECTION
        # symbols, so calibration_loader selects the real flash loader via the
        # board-agnostic guard `defined(JIHAD_HAS_CAL_SECTION)`. Mirrored by
        # board.yaml `capabilities.cal_section: true`; parity is enforced by
        # tools/check_cal_section_guard_parity.py.
        JIHAD_HAS_CAL_SECTION=1
        STM32H753xx
        # Application image starts at 0x08020000 (after the 128 KB PX4
        # bootloader region); firmware/main.cpp can use this constant
        # to validate that SCB->VTOR was set correctly by the loader.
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
# for the host build, OFF for cross-compile).
if(JIHAD_HAL_BUILD_TESTS AND NOT JIHAD_CROSS_COMPILE)
    add_subdirectory(tests)
endif()
