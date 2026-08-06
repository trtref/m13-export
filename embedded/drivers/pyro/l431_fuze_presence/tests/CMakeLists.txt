add_executable(test_l431_fuze_presence_driver
    test_l431_fuze_presence_driver.cpp
)

if(TARGET GTest::gtest_main)
    target_link_libraries(test_l431_fuze_presence_driver
        PRIVATE jihad_drv_l431_fuze_presence jihad_hal
                GTest::gtest GTest::gtest_main)
else()
    target_link_libraries(test_l431_fuze_presence_driver
        PRIVATE jihad_drv_l431_fuze_presence jihad_hal gtest gtest_main)
endif()

add_test(NAME test_l431_fuze_presence_driver
         COMMAND test_l431_fuze_presence_driver)
