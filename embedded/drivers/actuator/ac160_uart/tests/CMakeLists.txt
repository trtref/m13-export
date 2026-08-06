add_executable(test_ac160_uart_driver
    test_ac160_uart_driver.cpp
)
if(TARGET GTest::gtest_main)
    target_link_libraries(test_ac160_uart_driver
        PRIVATE jihad_drv_ac160_uart GTest::gtest_main)
else()
    target_link_libraries(test_ac160_uart_driver
        PRIVATE jihad_drv_ac160_uart gtest_main)
endif()
add_test(NAME test_ac160_uart_driver COMMAND test_ac160_uart_driver)
