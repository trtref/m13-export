# ─────────────────────────────────────────────────────────────────────
# badr3-h753 board target (custom flight target — draft).
#
# Included by embedded/CMakeLists.txt when -DJIHAD_BOARD=badr3-h753.
# Produces an OBJECT library `jihad_board_badr3_h753`.
#
# Same STM32H753 die as pixhawk-6x, but a custom PCB running 400 MHz /
# VOS1 (vs 480 MHz / VOS0). The shared jihad::platform::stm32::clock
# configurator absorbs the operating-point difference (Rule #23).
#
# Scope: clock layer (clock_init.cpp) + peripheral bring-up orchestrator
# (board_init.cpp, J-R2.1-BADR3.6) + startup.S vector table. The foundation
# (clock + flight_boot[IWDG+MPU+fault] + brown-out) is host-tested; the
# application drivers (FM25V05 / INA228 / pyro) are injected into
# board_init() so the MMIO bus construction stays a HIL follow-up.
# manifest/pin_map/linker fully describe the hardware.
# ─────────────────────────────────────────────────────────────────────

set(_embedded_root "${CMAKE_CURRENT_SOURCE_DIR}/../..")

add_library(jihad_board_badr3_h753 OBJECT
    clock_init.cpp
    board_init.cpp          # J-R2.1-BADR3.6 — peripheral bring-up orchestrator
    sensor_buses_init.cpp
    stm32_sensor_bus_factory.cpp
)

target_include_directories(jihad_board_badr3_h753
    PUBLIC
        ${CMAKE_CURRENT_SOURCE_DIR}
        ${_embedded_root}
        ${_embedded_root}/hal
        ${_embedded_root}/platform/stm32/include   # clock.hpp + iwdg/mpu/fault_dump
        ${_embedded_root}/runtime/include          # flight_boot.hpp + brownout_monitor.hpp
)

# Foundation wire-up (J-R2.1-BADR3.6): board_init.cpp uses the real
# Iwdg + Mpu + Stm32H7FaultDumpDriver via flight_boot() (same H7 family
# pattern as micoair-h743 / pixhawk-6x), plus the brown-out scaffold.
# The application drivers (FM25V05 / INA228 / pyro) are INJECTED, so the
# board lib does NOT link them — firmware main() constructs them from the
# stm32 bus drivers + pin_map and passes them to board_init().
# Forward-references to targets defined later in embedded/CMakeLists.txt
# are resolved at generate time (same as micoair-h743).
# @req SR-BRD-BADR3-H753-001 SR-BOOT-001 SR-DRV-015 SR-DRV-FAULT-DUMP-001
target_link_libraries(jihad_board_badr3_h753
    PUBLIC
        jihad_hardware_configuration_runtime
        jihad_plat_stm32_clock           # clock_init() configurator
        jihad_plat_stm32_iwdg
        jihad_plat_stm32_mpu
        jihad_plat_stm32_fault
        jihad_embedded_runtime           # jihad::runtime::flight_boot() + brownout
        jihad_drv_stm32h7_fault_dump
        # J-PIPELINE.E2E.BADR3-MAIN-DISPATCH — confirmed
        # Badr3 peripheral buses: FM25V05/SPI5, INA228/I2C1,
        # BMP388/I2C2. IMU/GPS/servo/seeker/FDCAN remain in the
        # wider DRIVER-COVERAGE-AUDIT scope.
        # @req SR-HW-BADR3-SENSOR-BUS-001
        jihad_drv_fm25v05
        jihad_drv_ina228
        jihad_drv_bmp388
        jihad_plat_stm32_spi_driver
        jihad_plat_stm32_i2c_driver
)

target_compile_definitions(jihad_board_badr3_h753
    PUBLIC
        JIHAD_BOARD_BADR3_H753=1
        # J-CRT Phase 4B: linker.ld exports CAL_SECTION → real flash loader via
        # `defined(JIHAD_HAS_CAL_SECTION)`. Mirrored by board.yaml
        # `capabilities.cal_section: true`; parity enforced by
        # tools/check_cal_section_guard_parity.py. (Phase 4A first added badr3
        # to the old explicit guard after it shipped calibration-blind.)
        JIHAD_HAS_CAL_SECTION=1
        STM32H753xx
        # Custom board: no vendor bootloader — application owns all FLASH
        # from 0x08000000 (direct SWD flash).
        JIHAD_BOARD_FLASH_APP_ORIGIN=0x08000000UL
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

# Host-side board tests (clock constants + shared-configurator acceptance).
if(JIHAD_HAL_BUILD_TESTS AND NOT JIHAD_CROSS_COMPILE)
    add_subdirectory(tests)
endif()
