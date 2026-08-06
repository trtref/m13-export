add_executable(test_framed_servo_can_driver
    test_framed_servo_can_driver.cpp
)

if(TARGET GTest::gtest_main)
    target_link_libraries(test_framed_servo_can_driver
        PRIVATE jihad_drv_framed_servo_can GTest::gtest_main)
else()
    target_link_libraries(test_framed_servo_can_driver
        PRIVATE jihad_drv_framed_servo_can gtest_main)
endif()

add_test(NAME test_framed_servo_can_driver
         COMMAND test_framed_servo_can_driver)
