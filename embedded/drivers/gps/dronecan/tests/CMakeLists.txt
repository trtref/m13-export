add_executable(test_dronecan_gps_driver test_dronecan_gps_driver.cpp)
target_link_libraries(test_dronecan_gps_driver
    PRIVATE jihad_drv_dronecan_gps GTest::gtest GTest::gtest_main)
add_test(NAME test_dronecan_gps_driver COMMAND test_dronecan_gps_driver)
