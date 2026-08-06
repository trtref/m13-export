# ─────────────────────────────────────────────────────────────────────
# JIHAD BQ40Z80 BMS driver (R2.4.4, DAL B)
#
# JIHAD-authored against SBS rev 1.1 + TI BQ40Z80 TRM (no PX4 reference).
# Provenance: docs/system/PROVENANCE.md §4.
# ─────────────────────────────────────────────────────────────────────

set(_embedded_root "${CMAKE_CURRENT_SOURCE_DIR}/../../..")

add_library(jihad_drv_bq40z80 STATIC
    bq40z80_driver.cpp
)

target_include_directories(jihad_drv_bq40z80
    PUBLIC
        ${CMAKE_CURRENT_SOURCE_DIR}
        ${_embedded_root}        # for hal/i_battery.hpp + hal/i_i2c.hpp + hal/hal_types.hpp
)

target_compile_definitions(jihad_drv_bq40z80
    PUBLIC
        JIHAD_DRV_BQ40Z80_DAL_TARGET_B=1
)

# Build the driver-local tests when the parent's BUILD_TESTS option is on.
if(JIHAD_HAL_BUILD_TESTS AND NOT JIHAD_CROSS_COMPILE)
    add_subdirectory(tests)
endif()
