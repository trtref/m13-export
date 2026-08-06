# ─────────────────────────────────────────────────────────────────────
# JIHAD DPS310 I²C baro driver (R2.3.X-dps310, DAL B)
#
# Vendored fork from PX4-Autopilot src/drivers/barometer/dps310/
# adapted to JIHAD HAL (i_baro + i_i2c). Primary baro on micoair-h743.
# Provenance: docs/system/PROVENANCE.md §4.
# ─────────────────────────────────────────────────────────────────────

set(_embedded_root "${CMAKE_CURRENT_SOURCE_DIR}/../../..")

add_library(jihad_drv_dps310 STATIC
    dps310_driver.cpp
)

target_include_directories(jihad_drv_dps310
    PUBLIC
        ${CMAKE_CURRENT_SOURCE_DIR}
        ${_embedded_root}        # for hal/i_baro.hpp + hal/i_i2c.hpp + hal/hal_types.hpp
)

target_compile_definitions(jihad_drv_dps310
    PUBLIC
        JIHAD_DRV_DPS310_DAL_TARGET_B=1
)

if(JIHAD_HAL_BUILD_TESTS AND NOT JIHAD_CROSS_COMPILE)
    add_subdirectory(tests)
endif()
