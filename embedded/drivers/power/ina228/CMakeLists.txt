# ─────────────────────────────────────────────────────────────────────
# JIHAD INA228 power-monitor driver (J-R2.1-BADR3, DAL B)
#
# IPower implementation over one II2c instance. Re-authored from the
# badr3-h753 native firmware (Core/Src/INA226.cpp — misnamed; INA228
# silicon). Sibling of jihad_drv_ina226; consumes only abstract HAL
# interfaces (no jihad_hal dependency for bare-metal cross-compile).
# @req SR-DRV-INA228-001
# ─────────────────────────────────────────────────────────────────────

set(_embedded_root "${CMAKE_CURRENT_SOURCE_DIR}/../../..")

add_library(jihad_drv_ina228 STATIC
    ina228_driver.cpp
)

target_include_directories(jihad_drv_ina228
    PUBLIC
        ${CMAKE_CURRENT_SOURCE_DIR}
        ${_embedded_root}        # for hal/i_power.hpp + hal/i_i2c.hpp + hal/hal_types.hpp
)

target_compile_definitions(jihad_drv_ina228
    PUBLIC
        JIHAD_DRV_INA228_DAL_TARGET_B=1
)

if(JIHAD_HAL_BUILD_TESTS AND NOT JIHAD_CROSS_COMPILE)
    add_subdirectory(tests)
endif()
