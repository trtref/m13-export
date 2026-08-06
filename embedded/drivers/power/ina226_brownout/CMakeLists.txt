# ─────────────────────────────────────────────────────────────────────
# JIHAD INA226 brown-out adapter (J-R2.4.7, DAL A)
#
# Bridges INA226 battery-voltage reads (J-R2.4.3, jihad::hal::IPower)
# into the `jihad::runtime::IPwrDriver` consumed by
# `jihad::runtime::BrownoutMonitor` (Sprint v1.12, SR-PWR-BROWNOUT-001).
#
# Closes SR-DRV-INA226-BO-001. The chip-level PVD adapter is a
# separate optional session (J-R2.4.7-ext-PVD) — PX4 itself uses
# battery-level monitoring only, so this is the production path.
# ─────────────────────────────────────────────────────────────────────

set(_embedded_root "${CMAKE_CURRENT_SOURCE_DIR}/../../..")

add_library(jihad_drv_ina226_brownout STATIC
    ina226_brownout.cpp
)

target_include_directories(jihad_drv_ina226_brownout
    PUBLIC
        ${CMAKE_CURRENT_SOURCE_DIR}
        ${_embedded_root}                            # hal/, drivers/
        ${_embedded_root}/runtime/include            # jihad/runtime/brownout_monitor.hpp
)

target_link_libraries(jihad_drv_ina226_brownout
    PUBLIC
        jihad_embedded_runtime
)

target_compile_definitions(jihad_drv_ina226_brownout
    PUBLIC
        JIHAD_DRV_INA226_BROWNOUT_DAL_TARGET_A=1
)

if(JIHAD_HAL_BUILD_TESTS AND NOT JIHAD_CROSS_COMPILE)
    add_subdirectory(tests)
endif()
