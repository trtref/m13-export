set(_embedded_root "${CMAKE_CURRENT_SOURCE_DIR}/../../..")

add_library(jihad_drv_ac160_uart STATIC
    ac160_uart_driver.cpp
)

target_include_directories(jihad_drv_ac160_uart
    PUBLIC
        ${CMAKE_CURRENT_SOURCE_DIR}
        ${_embedded_root}
)

target_compile_definitions(jihad_drv_ac160_uart
    PUBLIC JIHAD_DRV_AC160_UART_DAL_TARGET_B=1
)

if(JIHAD_HAL_BUILD_TESTS AND NOT JIHAD_CROSS_COMPILE)
    add_subdirectory(tests)
endif()
