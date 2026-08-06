// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential
// embedded/rt/freertos/include/jihad/rt/freertos/freertos_scheduler.hpp
// @req SR-RT-BACKEND-FRTOS-001
//
// Factory for the FreeRTOS-backed `jihad::rt::Scheduler`.
//
// Flight firmware (STM32H7 main.cpp):
//     auto sch = jihad::rt::make_freertos_scheduler();
//     sch->add_task({"control", 1000, 1000, Priority::HARD_RT, ctrl_step});
//     ...
//     sch->start();
//
// Host testing:
//     Link against `jihad_embedded_rt_freertos` +
//     `jihad_embedded_rt_freertos_host_stub` and call the same factory.
//     The scheduler source is identical; only the backing FreeRTOS
//     API differs (vendor vs std::thread stub).
//
// Not available:
//     `make_scheduler()` (POSIX backend) in
//     `core_cpp/include/jihad/rt/scheduler.hpp`.  Use the POSIX factory
//     for host GNC testing, the FreeRTOS factory for flight firmware
//     and for testing the FreeRTOS backend itself.

#pragma once

#include <memory>

#include "jihad/rt/scheduler.hpp"

namespace jihad::rt {

// Construct a FreeRTOS-backed Scheduler.  Never returns nullptr.  The
// returned object owns its internal thread-context state but does NOT
// yet register any task — callers must `add_task()` + `start()`.
std::unique_ptr<Scheduler> make_freertos_scheduler();

}  // namespace jihad::rt
