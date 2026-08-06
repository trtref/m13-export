set(_embedded_root "${CMAKE_CURRENT_SOURCE_DIR}/../../../..")

set(MS4525DO_TEST_SOURCES
    test_ms4525do_driver.cpp
)

foreach(src ${MS4525DO_TEST_SOURCES})
    get_filename_component(target ${src} NAME_WE)
    add_executable(${target} ${src})
    if(TARGET GTest::gtest_main)
        target_link_libraries(${target}
            PRIVATE jihad_drv_ms4525do jihad_hal GTest::gtest_main)
    else()
        target_link_libraries(${target}
            PRIVATE jihad_drv_ms4525do jihad_hal gtest_main)
    endif()
    target_include_directories(${target}
        PRIVATE ${_embedded_root})
    add_test(NAME ${target} COMMAND ${target})
endforeach()
