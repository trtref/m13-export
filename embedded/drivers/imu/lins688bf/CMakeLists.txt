# LINS688BF primary IMU driver (mPilot STM32H753, DAL B).

set(_embedded_root "${CMAKE_CURRENT_SOURCE_DIR}/../../..")

add_library(jihad_drv_lins688bf STATIC
    lins688bf_driver.cpp
)

target_include_directories(jihad_drv_lins688bf
    PUBLIC
        ${CMAKE_CURRENT_SOURCE_DIR}
        ${_embedded_root}
)

target_compile_definitions(jihad_drv_lins688bf
    PUBLIC
        JIHAD_DRV_LINS688BF_DAL_TARGET_B=1
)

if(JIHAD_HAL_BUILD_TESTS AND NOT JIHAD_CROSS_COMPILE)
    add_subdirectory(tests)
endif()
