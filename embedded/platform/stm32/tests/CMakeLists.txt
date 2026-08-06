# Tests for jihad::platform::stm32 reliability primitives.
# Sprint B Foundation (DAL A).

set(STM32_PLAT_TEST_SOURCES
    test_iwdg.cpp
    test_mpu.cpp
    test_fault_dump.cpp
    test_dwt.cpp
    test_fdcan_logic.cpp
    test_fdcan_driver.cpp
    test_i2c_driver.cpp
    test_spi_driver.cpp
    test_uart_driver.cpp
    test_mdio_driver.cpp
    test_gpio_driver.cpp
    test_pwm_dshot.cpp
    test_stm32h7_clock.cpp
)

foreach(src ${STM32_PLAT_TEST_SOURCES})
    get_filename_component(target ${src} NAME_WE)
    add_executable(${target} ${src})

    # Each test links the corresponding production lib.
    if(target STREQUAL "test_iwdg")
        target_link_libraries(${target} PRIVATE jihad_plat_stm32_iwdg)
    elseif(target STREQUAL "test_mpu")
        target_link_libraries(${target} PRIVATE jihad_plat_stm32_mpu)
    elseif(target STREQUAL "test_fault_dump")
        target_link_libraries(${target} PRIVATE jihad_plat_stm32_fault)
    elseif(target STREQUAL "test_dwt")
        target_link_libraries(${target} PRIVATE jihad_plat_stm32_dwt)
    elseif(target STREQUAL "test_fdcan_logic")
        target_link_libraries(${target} PRIVATE jihad_plat_stm32_fdcan)
    elseif(target STREQUAL "test_fdcan_driver")
        target_link_libraries(${target} PRIVATE jihad_plat_stm32_fdcan_driver)
    elseif(target STREQUAL "test_i2c_driver")
        target_link_libraries(${target} PRIVATE jihad_plat_stm32_i2c_driver)
    elseif(target STREQUAL "test_spi_driver")
        target_link_libraries(${target} PRIVATE jihad_plat_stm32_spi_driver)
    elseif(target STREQUAL "test_uart_driver")
        target_link_libraries(${target} PRIVATE jihad_plat_stm32_uart_driver)
    elseif(target STREQUAL "test_mdio_driver")
        target_link_libraries(${target} PRIVATE jihad_plat_stm32_mdio_driver)
    elseif(target STREQUAL "test_gpio_driver")
        target_link_libraries(${target} PRIVATE jihad_plat_stm32_gpio_driver)
    elseif(target STREQUAL "test_pwm_dshot")
        target_link_libraries(${target} PRIVATE jihad_plat_stm32_pwm_dshot)
    elseif(target STREQUAL "test_stm32h7_clock")
        target_link_libraries(${target} PRIVATE jihad_plat_stm32_clock)
    endif()

    if(TARGET GTest::gtest_main)
        target_link_libraries(${target} PRIVATE GTest::gtest_main)
    else()
        target_link_libraries(${target} PRIVATE gtest_main)
    endif()

    add_test(NAME ${target} COMMAND ${target})
    set_tests_properties(${target} PROPERTIES TIMEOUT 30)
endforeach()
