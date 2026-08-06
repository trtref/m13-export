set(_embedded_root "${CMAKE_CURRENT_SOURCE_DIR}/../../..")

add_library(jihad_drv_dronecan_gps STATIC
    dronecan_fix2_codec.cpp
    dronecan_gps_driver.cpp
)

target_include_directories(jihad_drv_dronecan_gps
    PUBLIC
        ${CMAKE_CURRENT_SOURCE_DIR}
        ${_embedded_root}
)

target_compile_definitions(jihad_drv_dronecan_gps
    PUBLIC JIHAD_DRV_DRONECAN_GPS_DAL_TARGET_B=1
)

if(JIHAD_HAL_BUILD_TESTS AND NOT JIHAD_CROSS_COMPILE)
    add_subdirectory(tests)
endif()
