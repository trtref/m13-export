# FreeRTOS backend for `jihad::rt::Scheduler`

> Layer 3 (Embedded Runtime) — Sprint A.1 + A.3 of
> `EMBEDDED_RUNTIME_PLAN.md` (see §7).
> SR-RT-BACKEND-FRTOS-001 (DAL A).

## What this directory provides

A concrete `jihad::rt::Scheduler` implementation that uses the **FreeRTOS
public API** (`xTaskCreate`, `vTaskDelete`, `vTaskDelayUntil`,
`xTaskGetTickCount`, `pdMS_TO_TICKS`) instead of POSIX `pthread`.

The factory `jihad::rt::make_freertos_scheduler()` returns a
`unique_ptr<Scheduler>` that satisfies the same contract as
`jihad::rt::make_scheduler()` (POSIX) declared in
`core_cpp/include/jihad/rt/scheduler.hpp`.

## Why a separate factory (not a backend swap)

`make_scheduler()` in `core_cpp/src/rt/posix_scheduler.cpp` stays
POSIX-only. The FreeRTOS factory is **explicit** so production firmware
makes a conscious choice:

```cpp
// On flight firmware (STM32H7 main.cpp):
#include "jihad/rt/freertos/freertos_scheduler.hpp"
auto sch = jihad::rt::make_freertos_scheduler();

// On host tests + dev:
#include "jihad/rt/scheduler.hpp"
auto sch = jihad::rt::make_scheduler();  // POSIX backend
```

No #define magic. No silent backend swap. The 957 POSIX tests never
exercise FreeRTOS code, and the FreeRTOS tests never exercise POSIX
code — both backends are independently DAL-classified.

## How the host build can test it without an STM32

`freertos_scheduler.cpp` includes one header — `freertos_api.hpp` —
which forwards to either:

- **Real FreeRTOS** (`JIHAD_FREERTOS_USE_VENDOR` defined): `#include <FreeRTOS.h>` + `#include <task.h>`. Used by Sprint A.2 once vendor-supplied FreeRTOS sources are wired in.
- **Host stub** (`JIHAD_FREERTOS_USE_HOST_STUB` defined): pulls in `freertos_host_stub.hpp` which declares the same surface backed by `std::thread`, `std::chrono`, and `std::atomic`. Used by the host GTest suite + dev linking today.

The scheduler source code is **identical** for both targets. Only the
backing implementation of `xTaskCreate` etc. changes. This means:

1. The host tests exercise the **exact same source lines** that will run
   on the STM32H7 — no #ifdef branches inside `freertos_scheduler.cpp`.
2. Sprint A.2 (FreeRTOS vendor port) is purely a build-system task —
   swap the stub library for vendor sources, re-link, re-run.
3. No regression risk to the 957 POSIX scheduler tests — that backend
   is untouched.

## Files

```
embedded/rt/freertos/
├── CMakeLists.txt                                    — option-gated; builds the
│                                                       library + host stub + tests.
├── README.md                                         — this file.
├── include/jihad/rt/freertos/
│   ├── freertos_api.hpp                              — API surface (vendor vs stub).
│   ├── freertos_host_stub.hpp                        — host stub typedefs + decls.
│   └── freertos_scheduler.hpp                        — make_freertos_scheduler() decl.
├── freertos_scheduler.cpp                            — the implementation.
├── host_stub/freertos_host_stub.cpp                  — std::thread-backed API.
└── tests/
    ├── CMakeLists.txt                                — GTest harness.
    └── test_freertos_scheduler.cpp                   — mirror of test_rt_scheduler.
```

## Build flags

| Option | Default | Purpose |
|---|---|---|
| `JIHAD_RT_BUILD_FREERTOS` | `ON` (host) | Build the FreeRTOS scheduler + host stub. |
| `JIHAD_FREERTOS_USE_HOST_STUB` | `ON` (host) | Use the std::thread-backed API stub. |
| `JIHAD_FREERTOS_USE_VENDOR` | `OFF` | Use vendor-supplied FreeRTOS (Sprint A.2). |

`JIHAD_FREERTOS_USE_HOST_STUB` and `JIHAD_FREERTOS_USE_VENDOR` are
mutually exclusive — exactly one must be ON when
`JIHAD_RT_BUILD_FREERTOS=ON`.

## Limits of the host stub

The host stub is a **functional** substitute, not a timing-accurate
emulator:

- `configTICK_RATE_HZ` = 1 000 000 on host (1 µs/tick) — plenty for
  test-side scheduling.
- Real FreeRTOS on STM32H7 typically uses `configTICK_RATE_HZ=1000`
  (1 ms/tick). Sub-millisecond jitter requires either a higher tick
  rate or DWT-counter measurements — that work belongs to Sprint A.4
  (WCET monitor) + A.7 (HIL measurements), not A.3.
- Stack sizes are ignored on host — `std::thread` uses the host's
  default stack. Real FreeRTOS allocates from heap-4. Stack overruns
  on STM32H7 surface only on the real target.
- `vTaskStartScheduler()` is a no-op in the host stub (we never `_main`
  on Linux). The scheduler integration tests instead drive the loop
  directly via `start()` + `stop()`.

These caveats are listed in `EMBEDDED_RUNTIME_PLAN.md` §10 (Risks).

## Next sessions

| Session | Closes |
|---|---|
| **A.2** | Pull in vendor-supplied FreeRTOS kernel sources for STM32H7; wire to `JIHAD_FREERTOS_USE_VENDOR`. |
| **A.4** | WCET monitor hooks (`traceTASK_SWITCHED_IN/OUT`) — DAL-A timing budget. |
| **A.5** | HeapGuard + RtLogger + RtWatchdog FreeRTOS ports. |
| **A.6** | `embedded/runtime/flight_tasks.cpp` registers real EKF + control + nav tasks. |
| **A.7** | HIL bench measurements on real Pixhawk H753 — closes SR-TIM-001/002. |
| **A.8** | Logic analyzer external timing capture — closes the DAL-A jitter claim. |
