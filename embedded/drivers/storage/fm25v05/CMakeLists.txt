# ─────────────────────────────────────────────────────────────────────
# JIHAD FM25V05 serial F-RAM driver (J-R2.1-BADR3, DAL B)
#
# IStorage implementation over one ISpi instance. Re-authored from the
# in-house badr3-h753 flight firmware (.../Core/Src/FM25V05.cpp) — silicon
# opcodes transcribed, code JIHAD-authored. The CRC-checked key/value
# layer (record_store.hpp) is device-agnostic and header-only.
# ─────────────────────────────────────────────────────────────────────

set(_embedded_root "${CMAKE_CURRENT_SOURCE_DIR}/../../..")

add_library(jihad_drv_fm25v05 STATIC
    fm25v05_driver.cpp
)

target_include_directories(jihad_drv_fm25v05
    PUBLIC
        ${CMAKE_CURRENT_SOURCE_DIR}
        ${_embedded_root}        # for hal/i_storage.hpp + hal/i_spi.hpp + hal/hal_types.hpp
)

target_compile_definitions(jihad_drv_fm25v05
    PUBLIC
        JIHAD_DRV_FM25V05_DAL_TARGET_B=1
)

if(JIHAD_HAL_BUILD_TESTS AND NOT JIHAD_CROSS_COMPILE)
    add_subdirectory(tests)
endif()
