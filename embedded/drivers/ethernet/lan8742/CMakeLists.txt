set(_embedded_root "${CMAKE_CURRENT_SOURCE_DIR}/../../..")

add_library(jihad_drv_lan8742 STATIC lan8742_driver.cpp)

target_include_directories(jihad_drv_lan8742
    PUBLIC
        ${CMAKE_CURRENT_SOURCE_DIR}
        ${_embedded_root}
)

target_compile_definitions(jihad_drv_lan8742
    PUBLIC JIHAD_DRV_LAN8742_DAL_TARGET_B=1
)

if(JIHAD_HAL_BUILD_TESTS AND NOT JIHAD_CROSS_COMPILE)
    add_subdirectory(tests)
endif()
