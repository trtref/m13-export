# ─────────────────────────────────────────────────────────────────────
# JIHAD ICP-201xx (ICP-20100) barometer driver (R2.3.6, DAL B)
#
# Vendored fork from PX4-Autopilot src/drivers/barometer/invensense/icp201xx/
# adapted to JIHAD HAL (i_baro + i_i2c) per docs/system/PX4_LEVERAGE.md v2 §2.2.
# Provenance: docs/system/PROVENANCE.md §4.
# ─────────────────────────────────────────────────────────────────────

set(_embedded_root "${CMAKE_CURRENT_SOURCE_DIR}/../../..")

add_library(jihad_drv_icp201xx STATIC
    icp201xx_driver.cpp
)

target_include_directories(jihad_drv_icp201xx
    PUBLIC
        ${CMAKE_CURRENT_SOURCE_DIR}
        ${_embedded_root}        # for hal/i_baro.hpp + hal/i_i2c.hpp + hal/hal_types.hpp
)

# Same rationale as jihad_drv_icm42688p: avoid pulling jihad_hal because
# its host implementation drags in std::thread / std::mutex which are not
# available on bare-metal cross-compile until R2.6 lands the freestanding
# RT-scheduler shim. The driver consumes only abstract HAL interfaces.

target_compile_definitions(jihad_drv_icp201xx
    PUBLIC
        JIHAD_DRV_ICP201XX_DAL_TARGET_B=1
)

# Build the driver-local tests when the parent's BUILD_TESTS option is on.
if(JIHAD_HAL_BUILD_TESTS AND NOT JIHAD_CROSS_COMPILE)
    add_subdirectory(tests)
endif()
