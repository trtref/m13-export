# ─────────────────────────────────────────────────────────────────────
# JIHAD gimballed IR serial seeker driver (ISeeker, DAL B / flight_optional)
#
# Maps the jihad::protocols::seeker_serial wire protocol (RX status +
# TX gimbal command) onto the generic jihad::hal::ISeeker contract over an
# injected jihad::hal::ISerial. Clean re-implementation of a flight-proven
# OC753RS-family gimballed IR-seeker serial link — no source code copied;
# the byte layout + CRC are protocol facts and a HIL-verification target.
# Provenance: docs/system/PROVENANCE.md §4 + MOCK_DEBT seeker-serial-*.
# ─────────────────────────────────────────────────────────────────────

set(_embedded_root "${CMAKE_CURRENT_SOURCE_DIR}/../../..")

add_library(jihad_drv_gimbal_ir_serial STATIC
    gimbal_ir_serial_driver.cpp
)

target_include_directories(jihad_drv_gimbal_ir_serial
    PUBLIC
        ${CMAKE_CURRENT_SOURCE_DIR}
        ${_embedded_root}    # hal/i_seeker.hpp + hal/i_serial.hpp + hal/hal_types.hpp
                             # + protocols/seeker_serial_protocol.hpp
)

target_compile_definitions(jihad_drv_gimbal_ir_serial
    PUBLIC
        JIHAD_DRV_GIMBAL_IR_SEEKER_DAL_TARGET_B=1
)

if(JIHAD_HAL_BUILD_TESTS AND NOT JIHAD_CROSS_COMPILE)
    add_subdirectory(tests)
endif()
