# ─────────────────────────────────────────────────────────────────────
# JIHAD BMP388 dual-bus baro driver (R2.3.5, DAL B)
#
# Vendored fork from PX4-Autopilot src/drivers/barometer/bmp388/
# adapted to JIHAD HAL (i_baro + i_i2c + i_spi). First dual-bus
# driver in JIHAD — opens the BSP `bus selector` pattern.
# Provenance: docs/system/PROVENANCE.md §4.
# ─────────────────────────────────────────────────────────────────────

set(_embedded_root "${CMAKE_CURRENT_SOURCE_DIR}/../../..")

add_library(jihad_drv_bmp388 STATIC
    bmp388_buses.cpp
    bmp388_driver.cpp
)

target_include_directories(jihad_drv_bmp388
    PUBLIC
        ${CMAKE_CURRENT_SOURCE_DIR}
        ${_embedded_root}        # for hal/i_baro.hpp + hal/i_i2c.hpp + hal/i_spi.hpp + hal/hal_types.hpp
)

target_compile_definitions(jihad_drv_bmp388
    PUBLIC
        JIHAD_DRV_BMP388_DAL_TARGET_B=1
)

if(JIHAD_HAL_BUILD_TESTS AND NOT JIHAD_CROSS_COMPILE)
    add_subdirectory(tests)
endif()
