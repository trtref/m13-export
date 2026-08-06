set(_embedded_root "${CMAKE_CURRENT_SOURCE_DIR}/../../../..")

set(GIMBAL_IR_SEEKER_TEST_SOURCES
    test_gimbal_ir_serial_driver.cpp
)

foreach(src ${GIMBAL_IR_SEEKER_TEST_SOURCES})
    get_filename_component(target ${src} NAME_WE)
    add_executable(${target} ${src})
    if(TARGET GTest::gtest_main)
        target_link_libraries(${target}
            PRIVATE jihad_drv_gimbal_ir_serial jihad_hal GTest::gtest_main)
    else()
        target_link_libraries(${target}
            PRIVATE jihad_drv_gimbal_ir_serial jihad_hal gtest_main)
    endif()
    target_include_directories(${target}
        PRIVATE ${_embedded_root})
    add_test(NAME ${target} COMMAND ${target})
endforeach()
