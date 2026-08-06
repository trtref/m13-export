# JIHAD — FreeRTOS backend for jihad::rt::Scheduler
# @req SR-RT-BACKEND-FRTOS-001
# Sprint A.1 + A.3 of EMBEDDED_RUNTIME_PLAN.md.
#
# Produces two libraries:
#   * jihad_embedded_rt_freertos_host_stub
#       std::thread-backed emulation of the FreeRTOS public API surface
#       used by the scheduler.  Host-only; selected via
#       JIHAD_FREERTOS_USE_HOST_STUB (default ON when building on Linux).
#   * jihad_embedded_rt_freertos
#       The scheduler implementation (freertos_scheduler.cpp) compiled
#       against the chosen FreeRTOS API source.  Always built when
#       JIHAD_RT_BUILD_FREERTOS=ON.

# ---------------------------------------------------------------------------
# Options
# ---------------------------------------------------------------------------
option(JIHAD_FREERTOS_USE_HOST_STUB
    "Build the std::thread-backed host stub (enables host GTest of the \
FreeRTOS scheduler without a real STM32 board)."
    ON)

option(JIHAD_FREERTOS_USE_VENDOR
    "Link against vendor-supplied FreeRTOS kernel (Sprint A.2). \
Mutually exclusive with JIHAD_FREERTOS_USE_HOST_STUB."
    OFF)

if(JIHAD_FREERTOS_USE_HOST_STUB AND JIHAD_FREERTOS_USE_VENDOR)
    message(FATAL_ERROR
        "JIHAD_FREERTOS_USE_HOST_STUB and JIHAD_FREERTOS_USE_VENDOR are "
        "mutually exclusive. Pick exactly one.")
endif()

if(NOT JIHAD_FREERTOS_USE_HOST_STUB AND NOT JIHAD_FREERTOS_USE_VENDOR)
    message(FATAL_ERROR
        "Enable either JIHAD_FREERTOS_USE_HOST_STUB (host dev + tests) or "
        "JIHAD_FREERTOS_USE_VENDOR (flight build, Sprint A.2).")
endif()

# ---------------------------------------------------------------------------
# jihad_core dependency — reused from adapter/CMakeLists.txt pattern.
# The FreeRTOS scheduler implements `jihad::rt::Scheduler` declared in
# core_cpp/include/jihad/rt/scheduler.hpp, so we need jihad_core in scope.
# ---------------------------------------------------------------------------
set(_JIHAD_CORE_FOUND FALSE)

if(TARGET jihad_core_flight)
    set(_JIHAD_CORE_FOUND TRUE)
    set(_JIHAD_CORE_TARGET jihad_core_flight)
elseif(TARGET jihad_core)
    set(_JIHAD_CORE_FOUND TRUE)
    set(_JIHAD_CORE_TARGET jihad_core)
endif()

if(NOT _JIHAD_CORE_FOUND)
    set(_jihad_core_dir ${CMAKE_CURRENT_SOURCE_DIR}/../../../core_cpp)
    if(EXISTS ${_jihad_core_dir}/CMakeLists.txt)
        set(JIHAD_BUILD_TESTS  OFF CACHE BOOL "" FORCE)
        set(JIHAD_BUILD_PYBIND OFF CACHE BOOL "" FORCE)
        add_subdirectory(${_jihad_core_dir} ${CMAKE_BINARY_DIR}/_jihad_core_build_rt)
        if(TARGET jihad_core_flight)
            set(_JIHAD_CORE_FOUND TRUE)
            set(_JIHAD_CORE_TARGET jihad_core_flight)
        else()
            set(_JIHAD_CORE_FOUND TRUE)
            set(_JIHAD_CORE_TARGET jihad_core)
        endif()
    endif()
endif()

if(NOT _JIHAD_CORE_FOUND)
    find_package(jihad_core QUIET)
    if(jihad_core_FOUND)
        set(_JIHAD_CORE_FOUND TRUE)
        if(TARGET jihad_core::jihad_core_flight)
            set(_JIHAD_CORE_TARGET jihad_core::jihad_core_flight)
        else()
            set(_JIHAD_CORE_TARGET jihad_core::jihad_core)
        endif()
    endif()
endif()

if(NOT _JIHAD_CORE_FOUND)
    message(STATUS
        "jihad_core not found — FreeRTOS scheduler backend disabled "
        "(needs core_cpp/ alongside embedded/ or an installed jihad_core).")
    return()
endif()

# ---------------------------------------------------------------------------
# Library 1 — Host stub of the FreeRTOS public API (optional).
# ---------------------------------------------------------------------------
if(JIHAD_FREERTOS_USE_HOST_STUB)
    add_library(jihad_embedded_rt_freertos_host_stub STATIC
        host_stub/freertos_host_stub.cpp)

    target_include_directories(jihad_embedded_rt_freertos_host_stub
        PUBLIC ${CMAKE_CURRENT_SOURCE_DIR}/include)

    find_package(Threads REQUIRED)
    target_link_libraries(jihad_embedded_rt_freertos_host_stub
        PUBLIC Threads::Threads)

    set_target_properties(jihad_embedded_rt_freertos_host_stub
        PROPERTIES POSITION_INDEPENDENT_CODE ON)

    message(STATUS "FreeRTOS backend: host stub (std::thread) enabled.")
endif()

# ---------------------------------------------------------------------------
# Library 2 — the scheduler implementation.
# Sprint A.4 adds `wcet_trace.cpp` (per-task WCET tracker forwarded by
# the FreeRTOS `traceTASK_SWITCHED_IN/OUT` macros — SR-RT-WCET-TRACE-001).
# ---------------------------------------------------------------------------
add_library(jihad_embedded_rt_freertos STATIC
    freertos_scheduler.cpp
    wcet_trace.cpp
    # Sprint D follow-up — FreeRTOS stack-overflow hook forwarder.
    # @req SR-STACK-GUARD-001
    stack_overflow_hook.cpp)

target_include_directories(jihad_embedded_rt_freertos
    PUBLIC ${CMAKE_CURRENT_SOURCE_DIR}/include)

# Select the FreeRTOS API source at compile time.  Propagates to
# freertos_api.hpp through the PUBLIC compile definition, so every
# translation unit that includes our headers sees the same choice.
if(JIHAD_FREERTOS_USE_HOST_STUB)
    target_compile_definitions(jihad_embedded_rt_freertos
        PUBLIC JIHAD_FREERTOS_USE_HOST_STUB=1)
    target_link_libraries(jihad_embedded_rt_freertos
        PUBLIC jihad_embedded_rt_freertos_host_stub)
elseif(JIHAD_FREERTOS_USE_VENDOR)
    target_compile_definitions(jihad_embedded_rt_freertos
        PUBLIC JIHAD_FREERTOS_USE_VENDOR=1)

    # FreeRTOS-Kernel via FetchContent (J-15.4 / Sprint A.2 closure).
    include(FetchContent)
    FetchContent_Declare(freertos_kernel
        URL https://github.com/FreeRTOS/FreeRTOS-Kernel/archive/refs/tags/V11.1.0.tar.gz)
    FetchContent_GetProperties(freertos_kernel)
    if(NOT freertos_kernel_POPULATED)
        FetchContent_Populate(freertos_kernel)
    endif()

    set(_frk "${freertos_kernel_SOURCE_DIR}")

    # Cortex-M7 port with FPU (r0p1 variant).
    add_library(freertos_kernel STATIC
        ${_frk}/tasks.c
        ${_frk}/queue.c
        ${_frk}/list.c
        ${_frk}/timers.c
        ${_frk}/event_groups.c
        ${_frk}/stream_buffer.c
        ${_frk}/portable/GCC/ARM_CM7/r0p1/port.c
        ${_frk}/portable/MemMang/heap_4.c)

    # FreeRTOS is an external C dependency whose public macros intentionally
    # use C-style casts (for example pdTRUE).  Keep Rule #28 strict on our
    # scheduler while treating vendor headers as system headers so their
    # implementation style is not misattributed to JIHAD source.
    target_include_directories(freertos_kernel SYSTEM
        PUBLIC
            ${_frk}/include
            ${_frk}/portable/GCC/ARM_CM7/r0p1)

    # FreeRTOSConfig.h lives in the firmware project directory; the
    # caller must add it to the include path via JIHAD_FREERTOS_CONFIG_DIR.
    if(JIHAD_FREERTOS_CONFIG_DIR)
        target_include_directories(freertos_kernel
            PUBLIC ${JIHAD_FREERTOS_CONFIG_DIR})
    endif()

    target_compile_options(freertos_kernel PRIVATE
        -Wno-cast-qual -Wno-redundant-decls -Wno-sign-compare)

    target_link_libraries(jihad_embedded_rt_freertos
        PUBLIC freertos_kernel)

    message(STATUS "FreeRTOS backend: vendor kernel V11.1.0 (Cortex-M7/r0p1).")
endif()

# jihad_core provides the abstract Scheduler interface + priority_name().
# jihad_embedded_runtime provides `jihad_stack_overflow_trip()` (SR-STACK-GUARD-001)
# that `stack_overflow_hook.cpp` forwards to.
target_link_libraries(jihad_embedded_rt_freertos
    PUBLIC ${_JIHAD_CORE_TARGET} jihad_embedded_runtime)

set_target_properties(jihad_embedded_rt_freertos
    PROPERTIES POSITION_INDEPENDENT_CODE ON)

message(STATUS "FreeRTOS scheduler target: jihad_embedded_rt_freertos "
               "(linked against ${_JIHAD_CORE_TARGET}).")

# ---------------------------------------------------------------------------
# Tests — GoogleTest harness, host-only.
# ---------------------------------------------------------------------------
if(JIHAD_HAL_BUILD_TESTS AND JIHAD_FREERTOS_USE_HOST_STUB)
    add_subdirectory(tests)
endif()
