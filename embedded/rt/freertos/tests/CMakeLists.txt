# Tests for jihad::rt::make_freertos_scheduler()
# @req SR-RT-BACKEND-FRTOS-001

set(FREERTOS_TEST_SOURCES
    test_freertos_scheduler.cpp
    test_wcet_trace.cpp
)

# Sprint A.6.3 — flight_tasks on FreeRTOS scheduler.  Needs the runtime
# library (jihad_embedded_runtime) which provides register_flight_tasks().
# Added as a separate target because it links a different library set.
#
# Sprint A.5 — same applies to test_reliability_freertos: it pulls in
# the four reliability primitives (WcetMonitor, RtWatchdog, RtLogger,
# HeapGuard) from jihad_embedded_runtime AND exercises them against
# the FreeRTOS-backed scheduler from jihad_embedded_rt_freertos.
if(TARGET jihad_embedded_runtime)
    list(APPEND FREERTOS_TEST_SOURCES test_flight_tasks_freertos.cpp)
    list(APPEND FREERTOS_TEST_SOURCES test_reliability_freertos.cpp)
    # Sprint D follow-up — stack overflow hook forwarder test.
    # @req SR-STACK-GUARD-001
    list(APPEND FREERTOS_TEST_SOURCES test_stack_overflow_hook.cpp)
endif()

foreach(src ${FREERTOS_TEST_SOURCES})
    get_filename_component(target ${src} NAME_WE)
    add_executable(${target} ${src})
    if(target STREQUAL "test_flight_tasks_freertos"
       OR target STREQUAL "test_reliability_freertos"
       OR target STREQUAL "test_stack_overflow_hook")
        if(TARGET GTest::gtest_main)
            target_link_libraries(${target}
                PRIVATE jihad_embedded_runtime jihad_embedded_rt_freertos GTest::gtest_main)
        else()
            target_link_libraries(${target}
                PRIVATE jihad_embedded_runtime jihad_embedded_rt_freertos gtest_main)
        endif()
    elseif(TARGET GTest::gtest_main)
        target_link_libraries(${target}
            PRIVATE jihad_embedded_rt_freertos GTest::gtest_main)
    else()
        target_link_libraries(${target}
            PRIVATE jihad_embedded_rt_freertos gtest_main)
    endif()
    # J-R7.43.1 — host tests use design_only sim helpers (TruthNavigation),
    # split out of the flight lib by J-R7.9.7. A test executable is not the
    # flight binary, so linking the design superset is Rule #6-correct (fixes
    # the post-J-R7.9.7 undefined-vtable link break).
    if(TARGET jihad_core_design)
        target_link_libraries(${target} PRIVATE jihad_core_design)
    endif()
    # Longer timeout — some tests run the scheduler for ~500 ms and
    # assert on tick counts.
    add_test(NAME ${target} COMMAND ${target})
    set_tests_properties(${target} PROPERTIES TIMEOUT 30)
endforeach()
