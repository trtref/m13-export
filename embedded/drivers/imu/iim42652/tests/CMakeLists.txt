set(_embedded_root "${CMAKE_CURRENT_SOURCE_DIR}/../../../..")

add_executable(test_iim42652_driver
    test_iim42652_driver.cpp
)

if(TARGET GTest::gtest_main)
    target_link_libraries(test_iim42652_driver
        PRIVATE jihad_drv_iim42652 jihad_hal GTest::gtest_main)
else()
    target_link_libraries(test_iim42652_driver
        PRIVATE jihad_drv_iim42652 jihad_hal gtest_main)
endif()

target_include_directories(test_iim42652_driver
    PRIVATE ${_embedded_root})

add_test(NAME test_iim42652_driver COMMAND test_iim42652_driver)
