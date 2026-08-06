set(_embedded_root "${CMAKE_CURRENT_SOURCE_DIR}/../../../..")

add_executable(test_lins688bf_driver
    test_lins688bf_driver.cpp
)

if(TARGET GTest::gtest_main)
    target_link_libraries(test_lins688bf_driver
        PRIVATE jihad_drv_lins688bf jihad_hal GTest::gtest_main)
else()
    target_link_libraries(test_lins688bf_driver
        PRIVATE jihad_drv_lins688bf jihad_hal gtest_main)
endif()

target_include_directories(test_lins688bf_driver
    PRIVATE ${_embedded_root}
)

add_test(NAME test_lins688bf_driver COMMAND test_lins688bf_driver)
