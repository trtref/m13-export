add_executable(test_navdata160_driver test_navdata160_driver.cpp)
target_link_libraries(test_navdata160_driver
    PRIVATE jihad_drv_navdata160_gps GTest::gtest GTest::gtest_main)
add_test(NAME test_navdata160_driver COMMAND test_navdata160_driver)
