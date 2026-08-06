// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential
// embedded/rt/freertos/include/jihad/rt/freertos/freertos_api.hpp
//
// One-stop forwarding header.  Selects the FreeRTOS API source based
// on the build toggle:
//
//   JIHAD_FREERTOS_USE_VENDOR    → real FreeRTOS kernel sources (Sprint A.2).
//   JIHAD_FREERTOS_USE_HOST_STUB → std::thread-backed stub (host tests).
//
// Exactly one must be defined.  The scheduler source file
// (`freertos_scheduler.cpp`) includes only this header and therefore
// compiles unchanged on both targets.

#pragma once

#if defined(JIHAD_FREERTOS_USE_VENDOR) && defined(JIHAD_FREERTOS_USE_HOST_STUB)
#  error "JIHAD_FREERTOS_USE_VENDOR and JIHAD_FREERTOS_USE_HOST_STUB are mutually exclusive."
#endif

#if defined(JIHAD_FREERTOS_USE_VENDOR)
#  include <FreeRTOS.h>
#  include <task.h>
#elif defined(JIHAD_FREERTOS_USE_HOST_STUB)
#  include "jihad/rt/freertos/freertos_host_stub.hpp"
#else
#  error "Pick a FreeRTOS backend: define JIHAD_FREERTOS_USE_VENDOR or JIHAD_FREERTOS_USE_HOST_STUB."
#endif
