# JIHAD HAL ↔ GNC Adapter
# @req SR-HAL-005
# @req SR-PER-005
#
# Optional add-on. Built only when both `jihad_hal` and `jihad_core` are
# in scope.  See README.md for the layering rationale.

set(_embedded_root "${CMAKE_CURRENT_SOURCE_DIR}/..")

# Try to find jihad_core via three escalating strategies.
set(_JIHAD_CORE_FOUND FALSE)

# 1) Already a target (parent build added core_cpp/ via add_subdirectory)
if(TARGET jihad_core)
    set(_JIHAD_CORE_FOUND TRUE)
    set(_JIHAD_CORE_TARGET jihad_core)
endif()

# 2) Sibling source tree (../core_cpp) — bring it in.
if(NOT _JIHAD_CORE_FOUND)
    set(_jihad_core_dir ${CMAKE_CURRENT_SOURCE_DIR}/../../core_cpp)
    if(EXISTS ${_jihad_core_dir}/CMakeLists.txt)
        # Disable tests/pybind for the embedded build; they pull in extras
        # we don't need here.
        set(JIHAD_BUILD_TESTS  OFF CACHE BOOL "" FORCE)
        set(JIHAD_BUILD_PYBIND OFF CACHE BOOL "" FORCE)
        add_subdirectory(${_jihad_core_dir} ${CMAKE_BINARY_DIR}/_jihad_core_build)
        set(_JIHAD_CORE_FOUND TRUE)
        set(_JIHAD_CORE_TARGET jihad_core)
    endif()
endif()

# 3) Installed package — last resort.
if(NOT _JIHAD_CORE_FOUND)
    find_package(jihad_core QUIET)
    if(jihad_core_FOUND)
        set(_JIHAD_CORE_FOUND TRUE)
        set(_JIHAD_CORE_TARGET jihad_core::jihad_core)
    endif()
endif()

if(NOT _JIHAD_CORE_FOUND)
    message(STATUS "jihad_core not found — GNC adapter disabled "
                   "(set up core_cpp/ alongside embedded/ or install jihad_core).")
    return()
endif()

add_library(jihad_hal_gnc_adapter STATIC
    gnc_pipeline_adapter.cpp)

target_include_directories(jihad_hal_gnc_adapter
    PUBLIC ${_embedded_root}/..)        # so headers can use embedded/...

target_link_libraries(jihad_hal_gnc_adapter
    PUBLIC jihad_hal ${_JIHAD_CORE_TARGET})

message(STATUS "GNC adapter target: jihad_hal_gnc_adapter "
               "(linked against ${_JIHAD_CORE_TARGET}).")

# ---------------------------------------------------------------------------
# Adapter test (only when the parent build enabled embedded tests AND
# GoogleTest is in scope).
# ---------------------------------------------------------------------------
if(JIHAD_HAL_BUILD_TESTS AND (TARGET GTest::gtest_main OR TARGET gtest_main))
    add_executable(test_gnc_pipeline_adapter tests/test_gnc_pipeline_adapter.cpp)
    target_include_directories(test_gnc_pipeline_adapter
        PRIVATE ${_embedded_root}/..)
    if(TARGET GTest::gtest_main)
        target_link_libraries(test_gnc_pipeline_adapter
            PRIVATE jihad_hal_gnc_adapter GTest::gtest_main)
    else()
        target_link_libraries(test_gnc_pipeline_adapter
            PRIVATE jihad_hal_gnc_adapter gtest_main)
    endif()
    add_test(NAME test_gnc_pipeline_adapter COMMAND test_gnc_pipeline_adapter)
endif()
