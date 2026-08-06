# ─────────────────────────────────────────────────────────────────────
# JIHAD u-blox UBX GPS driver (R2.3.4, DAL B)
#
# Vendored fork from PX4-Autopilot src/drivers/gps/devices/src/ubx.{h,cpp}
# adapted to JIHAD HAL (i_gps + i_serial). Scope: UBX parser +
# Fletcher-16 checksum + NAV-PVT consumption + UBX-CFG-VALSET (F9 only).
# RTK / HPPOSLLH / MON-* / multi-GNSS deferred to R2.3.4-ext.
# Provenance: docs/system/PROVENANCE.md §4.
# ─────────────────────────────────────────────────────────────────────

set(_embedded_root "${CMAKE_CURRENT_SOURCE_DIR}/../../..")

add_library(jihad_drv_ubx_gps STATIC
    ubx_parser.cpp
    ubx_driver.cpp
)

target_include_directories(jihad_drv_ubx_gps
    PUBLIC
        ${CMAKE_CURRENT_SOURCE_DIR}
        ${_embedded_root}        # hal/i_gps.hpp + hal/i_serial.hpp + hal/hal_types.hpp
)

target_compile_definitions(jihad_drv_ubx_gps
    PUBLIC
        JIHAD_DRV_UBX_GPS_DAL_TARGET_B=1
)

if(JIHAD_HAL_BUILD_TESTS AND NOT JIHAD_CROSS_COMPILE)
    add_subdirectory(tests)
endif()
