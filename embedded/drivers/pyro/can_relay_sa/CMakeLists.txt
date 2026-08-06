# ─────────────────────────────────────────────────────────────────────
# JIHAD CAN-relay safe-and-arm pyro driver (J-R2.1-BADR3.5, DAL A logic)
#
# IPyro implementation over one ICanBus (relay command) + one IGpio
# (feedback + continuity). Re-authored from the badr3-h753 native
# firmware (ctrl.h CmdDriverBox + CTRL.cpp), completing + hardening the
# two-key S&A design. Consumes only abstract HAL interfaces.
#
# SAFETY (Rule #2): logic is host-verified by tests/. A flight claim
# additionally requires HIL on the real relay box + an independent DAL-A
# reviewer (PENDING_PLAN.md J-R2.1-BADR3.5). The board stays draft.
# @req SR-DRV-PYRO-001
# ─────────────────────────────────────────────────────────────────────

set(_embedded_root "${CMAKE_CURRENT_SOURCE_DIR}/../../..")

add_library(jihad_drv_can_relay_sa STATIC
    can_relay_sa_driver.cpp
)

target_include_directories(jihad_drv_can_relay_sa
    PUBLIC
        ${CMAKE_CURRENT_SOURCE_DIR}
        ${_embedded_root}        # for hal/i_pyro.hpp + hal/i_can_bus.hpp + hal/i_gpio.hpp + hal/hal_types.hpp
)

target_compile_definitions(jihad_drv_can_relay_sa
    PUBLIC
        JIHAD_DRV_CAN_RELAY_SA_DAL_TARGET_A=1
)

if(JIHAD_HAL_BUILD_TESTS AND NOT JIHAD_CROSS_COMPILE)
    add_subdirectory(tests)
endif()
