# ─────────────────────────────────────────────────────────────────────
# JIHAD BMI270 single-chip 6-axis IMU driver (R2.3.X-bmi270, DAL B)
#
# Vendored fork from PX4-Autopilot src/drivers/imu/bosch/bmi270/
# adapted to JIHAD HAL (i_imu + i_spi). Primary IMU on micoair-h743.
# The config blob (~8 KB) is caller-injected — not shipped in JIHAD.
# Provenance: docs/system/PROVENANCE.md §4.
# ─────────────────────────────────────────────────────────────────────

set(_embedded_root "${CMAKE_CURRENT_SOURCE_DIR}/../../..")

add_library(jihad_drv_bmi270 STATIC
    bmi270_driver.cpp
)

target_include_directories(jihad_drv_bmi270
    PUBLIC
        ${CMAKE_CURRENT_SOURCE_DIR}
        ${_embedded_root}        # for hal/i_imu.hpp + hal/i_spi.hpp + hal/hal_types.hpp
)

target_compile_definitions(jihad_drv_bmi270
    PUBLIC
        JIHAD_DRV_BMI270_DAL_TARGET_B=1
)

if(JIHAD_HAL_BUILD_TESTS AND NOT JIHAD_CROSS_COMPILE)
    add_subdirectory(tests)
endif()
