# ─────────────────────────────────────────────────────────────────────
# JIHAD MS4525DO differential-pressure (pitot) driver (R2.3.8, DAL C)
#
# Vendored fork from PX4-Autopilot src/drivers/differential_pressure/ms4525do/
# adapted to JIHAD HAL (i_pitot + i_i2c) per docs/system/PX4_LEVERAGE.md v2 §2.2.
# Provenance: docs/system/PROVENANCE.md §4.
# ─────────────────────────────────────────────────────────────────────

set(_embedded_root "${CMAKE_CURRENT_SOURCE_DIR}/../../..")

add_library(jihad_drv_ms4525do STATIC
    ms4525do_driver.cpp
)

target_include_directories(jihad_drv_ms4525do
    PUBLIC
        ${CMAKE_CURRENT_SOURCE_DIR}
        ${_embedded_root}        # for hal/i_pitot.hpp + hal/i_i2c.hpp + hal/hal_types.hpp
)

target_compile_definitions(jihad_drv_ms4525do
    PUBLIC
        JIHAD_DRV_MS4525DO_DAL_TARGET_C=1
)

if(JIHAD_HAL_BUILD_TESTS AND NOT JIHAD_CROSS_COMPILE)
    add_subdirectory(tests)
endif()
