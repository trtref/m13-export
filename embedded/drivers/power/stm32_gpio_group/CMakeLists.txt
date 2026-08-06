set(_embedded_root "${CMAKE_CURRENT_SOURCE_DIR}/../../..")

add_library(jihad_drv_stm32_gpio_group STATIC
    stm32_gpio_group_driver.cpp
)

target_include_directories(jihad_drv_stm32_gpio_group
    PUBLIC
        ${CMAKE_CURRENT_SOURCE_DIR}
        ${_embedded_root}
)

target_compile_definitions(jihad_drv_stm32_gpio_group
    PUBLIC
        JIHAD_DRV_STM32_GPIO_GROUP_DAL_TARGET_B=1
)

if(JIHAD_HAL_BUILD_TESTS AND NOT JIHAD_CROSS_COMPILE)
    add_subdirectory(tests)
endif()
