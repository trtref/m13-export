// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential
// embedded/hal/hal_factory.cpp — Top-level HAL dispatcher.
// @req SR-HAL-004

#include "hal_factory.hpp"

namespace jihad::hal {

HalBundle create_hal(PlatformId platform)
{
    switch (platform) {
#ifdef JIHAD_HAL_MOCK
        case PlatformId::MOCK:
            return create_mock_hal();
#endif

#ifdef JIHAD_HAL_LINUX
        case PlatformId::LINUX:
        case PlatformId::JETSON:
            return create_linux_hal();
#endif

#ifdef JIHAD_HAL_STM32
        case PlatformId::STM32_F4:
        case PlatformId::STM32_L4:
        case PlatformId::STM32_H7:
            return create_stm32_hal(platform);
#endif

        default:
#ifdef JIHAD_HAL_MOCK
            {
                // Host-only graceful degradation: unsupported platform
                // falls back to mocks so bench/test callers keep running.
                HalBundle b = create_mock_hal();
                b.platform = platform;   // preserve caller's intent
                return b;
            }
#else
            // Flight/cross build (J-AUDIT-GREEN, Rule #13 fail-loud +
            // Rule #6): mocks are NOT compiled in — silently flying on
            // mock sensors is the exact failure MOCK_DEBT exists to stop.
            // Return an all-null bundle; every consumer already must
            // null-check per the HalBundle contract, so the failure
            // surfaces at init (DEVICE_ABSENT), not mid-flight.
            {
                HalBundle b;
                b.platform = platform;
                return b;
            }
#endif
    }
}

}  // namespace jihad::hal
