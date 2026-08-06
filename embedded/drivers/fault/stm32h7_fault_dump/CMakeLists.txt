# ─────────────────────────────────────────────────────────────────────
# JIHAD STM32H7 Fault Dump production driver (J-R2.4.8-fault, DAL A)
#
# Glues the SR-FAULT-001 capture primitive (Sprint v1.12) to the
# STM32H7 Backup SRAM (4 KB @ 0x38800000, D3 power domain) via the
# new `IFaultPersist` abstraction + a singleton bridge that lets
# `jihad_fault_dispatch` (in flight_boot.cpp) reach this driver.
#
# Closes SR-DRV-FAULT-DUMP-001. Last item in Sprint B (IWDG + brown-out
# + fault dump). PX4 parity: NuttX board_crashdump.c does the same via
# `stm32_bbsram_savepanic()` — JIHAD skips the file-system layer.
# ─────────────────────────────────────────────────────────────────────

set(_embedded_root "${CMAKE_CURRENT_SOURCE_DIR}/../../..")

add_library(jihad_drv_stm32h7_fault_dump STATIC
    stm32h7_fault_dump.cpp
)

target_include_directories(jihad_drv_stm32h7_fault_dump
    PUBLIC
        ${CMAKE_CURRENT_SOURCE_DIR}
        ${_embedded_root}                            # platform/, runtime/
        ${_embedded_root}/runtime/include            # jihad/runtime/i_fault_persist.hpp
        ${_embedded_root}/platform/stm32/include     # jihad/platform/stm32/fault_dump.hpp
)

target_link_libraries(jihad_drv_stm32h7_fault_dump
    PUBLIC
        jihad_plat_stm32_fault           # fault::capture / is_dump_valid / format_dump
)

target_compile_definitions(jihad_drv_stm32h7_fault_dump
    PUBLIC
        JIHAD_DRV_STM32H7_FAULT_DUMP_DAL_TARGET_A=1
)

if(JIHAD_HAL_BUILD_TESTS AND NOT JIHAD_CROSS_COMPILE)
    add_subdirectory(tests)
endif()
