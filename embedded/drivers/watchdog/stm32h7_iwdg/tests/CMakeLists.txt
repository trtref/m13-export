set(_embedded_root "${CMAKE_CURRENT_SOURCE_DIR}/../../../..")

set(STM32H7_IWDG_TEST_SOURCES
    test_stm32h7_iwdg.cpp
)

foreach(src ${STM32H7_IWDG_TEST_SOURCES})
    get_filename_component(target ${src} NAME_WE)
    add_executable(${target} ${src})
    if(TARGET GTest::gtest_main)
        target_link_libraries(${target}
            PRIVATE jihad_drv_stm32h7_iwdg jihad_hal GTest::gtest_main)
    else()
        target_link_libraries(${target}
            PRIVATE jihad_drv_stm32h7_iwdg jihad_hal gtest_main)
    endif()
    target_include_directories(${target}
        PRIVATE ${_embedded_root})
    add_test(NAME ${target} COMMAND ${target})
endforeach()
