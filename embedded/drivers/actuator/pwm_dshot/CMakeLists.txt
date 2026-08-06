# ─────────────────────────────────────────────────────────────────────
# JIHAD PWM / DShot servo driver (R2.4.2 v3, DAL B)
#
# Alternate transport for Pixhawk 6X benches that lack the XQPOWER
# CAN bus (J-R2.4.1 v3 primary path).  Adapted from PX4 vendored fork
# per docs/system/PX4_LEVERAGE.md v2 §2.2.  Provenance row:
# docs/system/PROVENANCE.md §4 (R2.4.2 entry).
# ─────────────────────────────────────────────────────────────────────

set(_embedded_root "${CMAKE_CURRENT_SOURCE_DIR}/../../..")

add_library(jihad_drv_pwm_dshot STATIC
    pwm_dshot_driver.cpp
)

target_include_directories(jihad_drv_pwm_dshot
    PUBLIC
        ${CMAKE_CURRENT_SOURCE_DIR}
        ${_embedded_root}        # hal/i_pwm_out.hpp + hal/i_servo.hpp
)

# Header-only dependency on jihad_hal (consumes IPwmOut + IServo
# interfaces only — no runtime helpers).  Same pattern as the XQPOWER
# driver.
target_compile_definitions(jihad_drv_pwm_dshot
    PUBLIC
        JIHAD_DRV_PWM_DSHOT_DAL_TARGET_B=1
)

if(JIHAD_HAL_BUILD_TESTS AND NOT JIHAD_CROSS_COMPILE)
    add_subdirectory(tests)
endif()
