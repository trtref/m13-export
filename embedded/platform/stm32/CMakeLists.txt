# ─────────────────────────────────────────────────────────────────────
# JIHAD Platform — STM32 Reliability Primitives (Sprint B Foundation)
#
# Three DAL-A static libraries:
#   * jihad_plat_stm32_iwdg   — IWDG production driver (SR-HW-WDG-001)
#   * jihad_plat_stm32_mpu    — MPU region configuration (SR-MPU-001)
#   * jihad_plat_stm32_fault  — Fault dump + classification (SR-FAULT-001)
#
# Provenance: Layer 2.1 (hardware reference) per docs/system/PX4_LEVERAGE.md
# v2 + docs/system/PROVENANCE.md §3.  PX4/NuttX consulted as silicon
# datasheet only; no source code copied.
#
# All three libs are pure C++17 with injectable register accessors so
# host GTest can verify the LOGIC without real MMIO.  The default
# accessor compiles into real `*reinterpret_cast<volatile uint32_t*>`
# only on cross-compile (JIHAD_HAL_STM32 + __ARM_ARCH).
# ─────────────────────────────────────────────────────────────────────

set(_embedded_root "${CMAKE_CURRENT_SOURCE_DIR}/../..")

# The platform sources select real MMIO only behind JIHAD_HAL_STM32.
# Defining the CMake option on `jihad_hal` alone is not sufficient because
# these are independent static-library targets.  Keep host/aarch64 builds on
# injectable stubs, but make Cortex-M cross-builds compile the hardware path.
if(CMAKE_CROSSCOMPILING
   AND CMAKE_SYSTEM_PROCESSOR STREQUAL "arm")
    add_compile_definitions(JIHAD_HAL_STM32=1)
endif()

# IWDG ----------------------------------------------------------------
add_library(jihad_plat_stm32_iwdg STATIC
    iwdg.cpp)

target_include_directories(jihad_plat_stm32_iwdg
    PUBLIC ${CMAKE_CURRENT_SOURCE_DIR}/include)

target_compile_definitions(jihad_plat_stm32_iwdg
    PUBLIC JIHAD_PLAT_STM32_IWDG_DAL_TARGET_A=1)

# MPU ----------------------------------------------------------------
add_library(jihad_plat_stm32_mpu STATIC
    mpu.cpp)

target_include_directories(jihad_plat_stm32_mpu
    PUBLIC ${CMAKE_CURRENT_SOURCE_DIR}/include)

target_compile_definitions(jihad_plat_stm32_mpu
    PUBLIC JIHAD_PLAT_STM32_MPU_DAL_TARGET_A=1)

# Fault Dump ----------------------------------------------------------
add_library(jihad_plat_stm32_fault STATIC
    fault_dump.cpp)

target_include_directories(jihad_plat_stm32_fault
    PUBLIC ${CMAKE_CURRENT_SOURCE_DIR}/include)

target_compile_definitions(jihad_plat_stm32_fault
    PUBLIC JIHAD_PLAT_STM32_FAULT_DAL_TARGET_A=1)

# DWT (Sprint A.4 — cycle counter for WCET measurement) --------------
add_library(jihad_plat_stm32_dwt STATIC
    dwt.cpp)

target_include_directories(jihad_plat_stm32_dwt
    PUBLIC ${CMAKE_CURRENT_SOURCE_DIR}/include)

target_compile_definitions(jihad_plat_stm32_dwt
    PUBLIC JIHAD_PLAT_STM32_DWT_DAL_TARGET_B=1)

# FDCAN LOGIC layer (J-R4.7.1 part 1 — bit timing + filter/header
# encoders + Message RAM partition planner) --------------------------
add_library(jihad_plat_stm32_fdcan STATIC
    fdcan_logic.cpp)

target_include_directories(jihad_plat_stm32_fdcan
    PUBLIC ${CMAKE_CURRENT_SOURCE_DIR}/include)

target_compile_definitions(jihad_plat_stm32_fdcan
    PUBLIC JIHAD_PLAT_STM32_FDCAN_DAL_TARGET_B=1)

# FDCAN MMIO DRIVER (J-R2.4.X — wraps FdcanLogic + implements ICanBus).
# Unblocks 3 CAN drivers on STM32H7: XQPOWER (R2.4.1), L431 PUI (R2.4.8),
# STM32 GPIO Group (R2.4.9). ----------------------------------------
add_library(jihad_plat_stm32_fdcan_driver STATIC
    fdcan_driver.cpp)

target_include_directories(jihad_plat_stm32_fdcan_driver
    PUBLIC
        ${CMAKE_CURRENT_SOURCE_DIR}/include
        ${_embedded_root}    # hal/i_can_bus.hpp + hal/hal_types.hpp
)

# Inherit the public LOGIC API for compute_bit_timing / encode_*
target_link_libraries(jihad_plat_stm32_fdcan_driver
    PUBLIC jihad_plat_stm32_fdcan)

target_compile_definitions(jihad_plat_stm32_fdcan_driver
    PUBLIC JIHAD_PLAT_STM32_FDCAN_DRIVER_DAL_TARGET_B=1)

# I2C MMIO DRIVER (J-R2.4.X-i2c — implements II2c).
# Unblocks 3 I2C drivers on STM32H7: INA226 (R2.4.3), BQ40Z80 (R2.4.4),
# BMP388 (R2.3.5).  LOGIC + DRIVER live in the same TU. ----------
add_library(jihad_plat_stm32_i2c_driver STATIC
    i2c_driver.cpp)

target_include_directories(jihad_plat_stm32_i2c_driver
    PUBLIC
        ${CMAKE_CURRENT_SOURCE_DIR}/include
        ${_embedded_root}    # hal/i_i2c.hpp + hal/hal_types.hpp
)

target_compile_definitions(jihad_plat_stm32_i2c_driver
    PUBLIC JIHAD_PLAT_STM32_I2C_DRIVER_DAL_TARGET_B=1)

# SPI MMIO DRIVER (J-R2.4.X-spi — implements ISpi).
# Unblocks 3 IMU drivers on STM32H7: ICM-42688P (R2.3.1), ICM-45686
# (R2.3.2), and BMI088 (R2.3.3). ----------
add_library(jihad_plat_stm32_spi_driver STATIC
    spi_driver.cpp)

target_include_directories(jihad_plat_stm32_spi_driver
    PUBLIC
        ${CMAKE_CURRENT_SOURCE_DIR}/include
        ${_embedded_root}    # hal/i_spi.hpp + hal/hal_types.hpp
)

target_compile_definitions(jihad_plat_stm32_spi_driver
    PUBLIC JIHAD_PLAT_STM32_SPI_DRIVER_DAL_TARGET_B=1)

# UART/USART MMIO DRIVER (J-R2.4.X-uart — implements ISerial).
# Unblocks UBX GPS (R2.3.4) + telemetry downlink. ----------
add_library(jihad_plat_stm32_uart_driver STATIC
    uart_driver.cpp)

target_include_directories(jihad_plat_stm32_uart_driver
    PUBLIC
        ${CMAKE_CURRENT_SOURCE_DIR}/include
        ${_embedded_root}    # hal/i_serial.hpp + hal/hal_types.hpp
)

target_compile_definitions(jihad_plat_stm32_uart_driver
    PUBLIC JIHAD_PLAT_STM32_UART_DRIVER_DAL_TARGET_B=1)

# Ethernet MAC MDIO owner. This is deliberately separate from any network
# stack: it provides bounded Clause-22 access for an onboard PHY probe.
add_library(jihad_plat_stm32_mdio_driver STATIC
    mdio_driver.cpp)

target_include_directories(jihad_plat_stm32_mdio_driver
    PUBLIC
        ${CMAKE_CURRENT_SOURCE_DIR}/include
        ${_embedded_root}
)

target_compile_definitions(jihad_plat_stm32_mdio_driver
    PUBLIC JIHAD_PLAT_STM32_MDIO_DRIVER_DAL_TARGET_B=1)

# GPIO MMIO DRIVER (J-R2.4.X-gpio — implements IGpio).
# Unblocks pyro arming, LEDs, arm-switch sense, sensor DRDY pins,
# and the BSP-supplied CS toggler used by jihad_plat_stm32_spi_driver.
add_library(jihad_plat_stm32_gpio_driver STATIC
    gpio_driver.cpp)

target_include_directories(jihad_plat_stm32_gpio_driver
    PUBLIC
        ${CMAKE_CURRENT_SOURCE_DIR}/include
        ${_embedded_root}    # hal/i_gpio.hpp + hal/hal_types.hpp
)

target_compile_definitions(jihad_plat_stm32_gpio_driver
    PUBLIC JIHAD_PLAT_STM32_GPIO_DRIVER_DAL_TARGET_B=1)

# PWM/DShot STM32H7 backend (J-R2.4.2-ext — IPwmOut MMIO impl)
# LOGIC: PWM timing + DShot bit timing + DMA buffer pack.
# DRIVER: StmPwmDshotH7 (TIM1/TIM4/TIM5 OC channels) --------------
add_library(jihad_plat_stm32_pwm_dshot STATIC
    pwm_dshot.cpp)

target_include_directories(jihad_plat_stm32_pwm_dshot
    PUBLIC
        ${CMAKE_CURRENT_SOURCE_DIR}/include
        ${_embedded_root}  # hal/i_pwm_out.hpp + hal/hal_types.hpp
)

target_compile_definitions(jihad_plat_stm32_pwm_dshot
    PUBLIC JIHAD_PLAT_STM32_PWM_DSHOT_DAL_TARGET_B=1)

# CLOCK TREE configurator (clock_init for every STM32H7 board — shared by
# pixhawk-6x + micoair-h743 per Rule #23). LOGIC: compute_registers
# (PLL/divider/VOS encoding). DRIVER: ClockTree (PWR->VOS->HSE->PLL->FLASH
# ->SYSCLK switch with bounded ready-bit polls). SR-BRD-005 / SR-BRD-013.
add_library(jihad_plat_stm32_clock STATIC
    clock.cpp)

target_include_directories(jihad_plat_stm32_clock
    PUBLIC ${CMAKE_CURRENT_SOURCE_DIR}/include)

target_compile_definitions(jihad_plat_stm32_clock
    PUBLIC JIHAD_PLAT_STM32_CLOCK_DAL_TARGET_B=1)

# Tests ---------------------------------------------------------------
if(JIHAD_HAL_BUILD_TESTS AND NOT JIHAD_CROSS_COMPILE)
    add_subdirectory(tests)
endif()
