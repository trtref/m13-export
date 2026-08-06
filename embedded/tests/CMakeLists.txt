# JIHAD HAL — GoogleTest suite
# @req SR-HAL-001 .. SR-HAL-005

set(_embedded_root "${CMAKE_CURRENT_SOURCE_DIR}/..")

set(HAL_TEST_SOURCES
    test_mock_hal.cpp
    test_protocols_imu17.cpp
    test_protocols_canopen.cpp
    test_protocols_bridge_v1.cpp
    test_protocols_ubx.cpp
    test_protocols_seeker_serial.cpp
    test_ring_buffer.cpp
    test_message_bus.cpp
    test_sensor_pipeline.cpp
    test_hal_factory.cpp
    test_hal_driver_registry.cpp
    test_stm32_hal_factory_bsp_wiring.cpp
    test_watchdog.cpp
    test_wcet_pipeline.cpp
)

foreach(src ${HAL_TEST_SOURCES})
    get_filename_component(target ${src} NAME_WE)
    add_executable(${target} ${src})
    if(TARGET GTest::gtest_main)
        target_link_libraries(${target}
            PRIVATE jihad_hal GTest::gtest_main)
    else()
        target_link_libraries(${target}
            PRIVATE jihad_hal gtest_main)
    endif()
    target_include_directories(${target}
        PRIVATE ${_embedded_root}/..)
    add_test(NAME ${target} COMMAND ${target})
endforeach()

# Stage-6 authored hardware manifest validation/selection.  Kept separate from
# the HAL loop because it is freestanding firmware infrastructure and has no
# dependency on the host HAL registry.
add_executable(test_hardware_configuration_runtime
    test_hardware_configuration_runtime.cpp)
if(TARGET GTest::gtest_main)
    target_link_libraries(test_hardware_configuration_runtime
        PRIVATE jihad_hardware_configuration_runtime GTest::gtest_main)
else()
    target_link_libraries(test_hardware_configuration_runtime
        PRIVATE jihad_hardware_configuration_runtime gtest_main)
endif()
target_include_directories(test_hardware_configuration_runtime
    PRIVATE ${_embedded_root})
add_test(NAME test_hardware_configuration_runtime
         COMMAND test_hardware_configuration_runtime)
