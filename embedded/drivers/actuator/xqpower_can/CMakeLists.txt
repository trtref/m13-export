# ─────────────────────────────────────────────────────────────────────
# JIHAD XQPOWER CANopen servo driver (R2.4.1 v3, DAL B)
#
# Vendored fork from M130 PX4 fork (<px4-vendor>/PX4-Autopilot/
# src/drivers/xqpower_can/) adapted to JIHAD HAL (i_can_bus + i_servo)
# per docs/system/PX4_LEVERAGE.md v2 §2.2 + PROTOCOLS.md §1.
# Provenance: docs/system/PROVENANCE.md §4.
# ─────────────────────────────────────────────────────────────────────

set(_embedded_root "${CMAKE_CURRENT_SOURCE_DIR}/../../..")

add_library(jihad_drv_xqpower_can STATIC
    xqpower_can_driver.cpp
)

target_include_directories(jihad_drv_xqpower_can
    PUBLIC
        ${CMAKE_CURRENT_SOURCE_DIR}
        ${_embedded_root}        # for hal/i_can_bus.hpp + hal/i_servo.hpp + hal/hal_types.hpp
)

# NOTE: header-only deps on jihad_hal (consumes ICanBus + IServo
# interfaces only, no runtime helpers).  Same architectural decision
# as ICM-42688P driver — see embedded/drivers/imu/icm42688p/CMakeLists.txt
# for rationale (R2.6 freestanding RT-scheduler shim will revisit).

target_compile_definitions(jihad_drv_xqpower_can
    PUBLIC
        JIHAD_DRV_XQPOWER_CAN_DAL_TARGET_B=1
)

if(JIHAD_HAL_BUILD_TESTS AND NOT JIHAD_CROSS_COMPILE)
    add_subdirectory(tests)
endif()
