# ─────────────────────────────────────────────────────────────────────
# JIHAD ICM-45686 IMU driver (R2.3.2, DAL B)
#
# Vendored fork from PX4-Autopilot src/drivers/imu/invensense/icm45686/
# adapted to JIHAD HAL (i_imu + i_spi) per docs/system/PX4_LEVERAGE.md v2 §2.2.
# Provenance: docs/system/PROVENANCE.md §4.
# ─────────────────────────────────────────────────────────────────────

set(_embedded_root "${CMAKE_CURRENT_SOURCE_DIR}/../../..")

add_library(jihad_drv_icm45686 STATIC
    icm45686_driver.cpp
)

target_include_directories(jihad_drv_icm45686
    PUBLIC
        ${CMAKE_CURRENT_SOURCE_DIR}
        ${_embedded_root}        # for hal/i_imu.hpp + hal/i_spi.hpp + hal/hal_types.hpp
)

# Same rationale as jihad_drv_icm42688p: avoid pulling jihad_hal because
# its host implementation drags in std::thread / std::mutex which are not
# available on bare-metal cross-compile until R2.6 lands the freestanding
# RT-scheduler shim. The driver consumes only abstract HAL interfaces.

target_compile_definitions(jihad_drv_icm45686
    PUBLIC
        JIHAD_DRV_ICM45686_DAL_TARGET_B=1
)

if(JIHAD_HAL_BUILD_TESTS AND NOT JIHAD_CROSS_COMPILE)
    add_subdirectory(tests)
endif()
