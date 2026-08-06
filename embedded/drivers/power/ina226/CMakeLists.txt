# ─────────────────────────────────────────────────────────────────────
# JIHAD INA226 power-monitor driver (R2.4.3, DAL B)
#
# Vendored fork from PX4-Autopilot src/drivers/power_monitor/ina226/
# adapted to JIHAD HAL (i_power + i_i2c) per docs/system/PX4_LEVERAGE.md v2 §2.2.
# Provenance: docs/system/PROVENANCE.md §4.
# ─────────────────────────────────────────────────────────────────────

set(_embedded_root "${CMAKE_CURRENT_SOURCE_DIR}/../../..")

add_library(jihad_drv_ina226 STATIC
    ina226_driver.cpp
)

target_include_directories(jihad_drv_ina226
    PUBLIC
        ${CMAKE_CURRENT_SOURCE_DIR}
        ${_embedded_root}        # for hal/i_power.hpp + hal/i_i2c.hpp + hal/hal_types.hpp
)

# Same rationale as jihad_drv_icp201xx + sibling drivers: avoid pulling
# jihad_hal because its host implementation drags in std::thread /
# std::mutex which are not available on bare-metal cross-compile until
# R2.6 lands the freestanding RT-scheduler shim. The driver consumes
# only abstract HAL interfaces.

target_compile_definitions(jihad_drv_ina226
    PUBLIC
        JIHAD_DRV_INA226_DAL_TARGET_B=1
)

# Build the driver-local tests when the parent's BUILD_TESTS option is on.
if(JIHAD_HAL_BUILD_TESTS AND NOT JIHAD_CROSS_COMPILE)
    add_subdirectory(tests)
endif()
