# ─────────────────────────────────────────────────────────────────────
# JIHAD BMI088 dual-chip IMU driver (R2.3.3, DAL B)
#
# Vendored fork from PX4-Autopilot src/drivers/imu/bosch/bmi088/
# adapted to JIHAD HAL (i_imu + i_spi). One driver class owns two
# ISpi instances (one per CS line — accel + gyro chips are separate).
# Provenance: docs/system/PROVENANCE.md §4.
# ─────────────────────────────────────────────────────────────────────

set(_embedded_root "${CMAKE_CURRENT_SOURCE_DIR}/../../..")

add_library(jihad_drv_bmi088 STATIC
    bmi088_driver.cpp
)

target_include_directories(jihad_drv_bmi088
    PUBLIC
        ${CMAKE_CURRENT_SOURCE_DIR}
        ${_embedded_root}        # for hal/i_imu.hpp + hal/i_spi.hpp + hal/hal_types.hpp
)

target_compile_definitions(jihad_drv_bmi088
    PUBLIC
        JIHAD_DRV_BMI088_DAL_TARGET_B=1
)

if(JIHAD_HAL_BUILD_TESTS AND NOT JIHAD_CROSS_COMPILE)
    add_subdirectory(tests)
endif()
