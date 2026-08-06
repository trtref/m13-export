# ─────────────────────────────────────────────────────────────────────
# JIHAD STM32H7 IWDG production driver (J-R2.4.5, DAL A)
#
# Implements `jihad::hal::IWatchdog` by composing two existing JIHAD
# primitives:
#   * `jihad::platform::stm32::iwdg::Iwdg`  — MMIO chip-level IWDG (SR-HW-WDG-001)
#   * `jihad::runtime::RtWatchdog`           — channel decision logic   (SR-RT-WDG-001)
#
# Provenance: docs/system/PROVENANCE.md §3 — JIHAD-authored glue over
# Layer 2.1 hand-authored primitives (PX4/NuttX consulted as datasheet
# only, no source copied).
#
# Closes SR-DRV-015 (Watchdog reset within 200 ms).
# ─────────────────────────────────────────────────────────────────────

set(_embedded_root "${CMAKE_CURRENT_SOURCE_DIR}/../../..")

add_library(jihad_drv_stm32h7_iwdg STATIC
    stm32h7_iwdg.cpp
)

target_include_directories(jihad_drv_stm32h7_iwdg
    PUBLIC
        ${CMAKE_CURRENT_SOURCE_DIR}
        ${_embedded_root}                                  # hal/, drivers/
        ${_embedded_root}/platform/stm32/include           # jihad/platform/stm32/iwdg.hpp
        ${_embedded_root}/runtime/include                  # jihad/runtime/rt_watchdog.hpp
)

target_link_libraries(jihad_drv_stm32h7_iwdg
    PUBLIC
        jihad_plat_stm32_iwdg
        jihad_embedded_runtime
        jihad_hal
)

target_compile_definitions(jihad_drv_stm32h7_iwdg
    PUBLIC
        JIHAD_DRV_STM32H7_IWDG_DAL_TARGET_A=1
)

if(JIHAD_HAL_BUILD_TESTS AND NOT JIHAD_CROSS_COMPILE)
    add_subdirectory(tests)
endif()
