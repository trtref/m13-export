# ─────────────────────────────────────────────────────────────────────
# JIHAD ICM-42688-P driver (R2.3.1, DAL B)
#
# Vendored fork from PX4-Autopilot src/drivers/imu/invensense/icm42688p/
# adapted to JIHAD HAL (i_imu + i_spi) per docs/system/PX4_LEVERAGE.md v2 §2.2.
# Provenance: docs/system/PROVENANCE.md §4.
# ─────────────────────────────────────────────────────────────────────

set(_embedded_root "${CMAKE_CURRENT_SOURCE_DIR}/../../..")

add_library(jihad_drv_icm42688p STATIC
    icm42688p_driver.cpp
)

target_include_directories(jihad_drv_icm42688p
    PUBLIC
        ${CMAKE_CURRENT_SOURCE_DIR}
        ${_embedded_root}        # for hal/i_imu.hpp + hal/i_spi.hpp + hal/hal_types.hpp
)

# NOTE: do NOT link against jihad_hal — that target pulls in std::thread
# / std::mutex which are not available on bare-metal cross-compile
# (R2.6 will introduce a freestanding RT-scheduler shim).  Headers from
# embedded/hal/ are sufficient: the driver consumes only the abstract
# IIMU / ISpi interfaces, not the runtime helpers.

target_compile_definitions(jihad_drv_icm42688p
    PUBLIC
        JIHAD_DRV_ICM42688P_DAL_TARGET_B=1
)

# Build the driver-local tests when the parent's BUILD_TESTS option is on.
if(JIHAD_HAL_BUILD_TESTS AND NOT JIHAD_CROSS_COMPILE)
    add_subdirectory(tests)
endif()
