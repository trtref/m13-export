set(_embedded_root "${CMAKE_CURRENT_SOURCE_DIR}/../../../..")

set(INA226_BROWNOUT_TEST_SOURCES
    test_ina226_brownout.cpp
)

foreach(src ${INA226_BROWNOUT_TEST_SOURCES})
    get_filename_component(target ${src} NAME_WE)
    add_executable(${target} ${src})
    if(TARGET GTest::gtest_main)
        target_link_libraries(${target}
            PRIVATE jihad_drv_ina226_brownout GTest::gtest_main)
    else()
        target_link_libraries(${target}
            PRIVATE jihad_drv_ina226_brownout gtest_main)
    endif()
    target_include_directories(${target}
        PRIVATE ${_embedded_root})
    add_test(NAME ${target} COMMAND ${target})
endforeach()
