// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional
// embedded/stm32/stm32_hal_factory.cpp — Provides create_stm32_hal{,_from_bsp}().
// @req SR-HAL-001
// @req SR-HAL-004
// @req SR-HAL-DISP-002  (J-HAL-STM32-WIRE — DAL-A BSP dispatch path)
// @req SR-HAL-DISP-005
//
// Two factory entries:
//
//   * create_stm32_hal(variant)
//       Legacy single-arg path. Returns a HalBundle wired with stubs (no
//       real chip drivers). EMITS A RULE #13 STDERR WARNING so the operator
//       sees that the production wiring path was bypassed. Existing
//       callers (boot scaffolds, tests) keep working unchanged.
//
//   * create_stm32_hal_from_bsp(variant, components, peripherals)
//       DAL-A dispatch path (J-R3.15.7-ext-4 + J-HAL-STM32-WIRE). Calls
//       `register_stm32_drivers(variant)` (idempotent) then delegates to
//       `build_hal_from_bsp(variant, components, peripherals)`. Every
//       canonical BSP slot from a Pixhawk-6X-style manifest resolves to a
//       driver in the registry; missing entries throw HalDispatchError
//       (Rule #13 fail-loud — never silent nullptr).

#include "../hal/hal_factory.hpp"
#include "../hal/hal_driver_registry.hpp"

#include "../linux/linux_stubs.hpp"
#include "../linux/linux_watchdog.hpp"
#include "stm32_hal_registrations.hpp"
#include "stm32_hal_stubs.hpp"

#include <atomic>
#include <cstdio>

namespace jihad::hal {

namespace {

// J-HAL-STM32-WIRE / Rule #13 — single static guard so we don't spam the
// warning on every invocation (some boot scaffolds call create_stm32_hal()
// multiple times during init). The guard is process-global by design: one
// audit line per process lifetime is enough to flag the legacy path.
//
// Uses stderr per Rule #42 STDLIB_ALLOW_LIST (fprintf in boot diagnostics
// pending J-R7.33.4 structured_logger migration).
void warn_legacy_path_once(PlatformId variant)
{
    static std::atomic<bool> warned{false};
    bool expected = false;
    if (!warned.compare_exchange_strong(expected, true)) {
        return;
    }
    std::fprintf(
        stderr,
        "[hal][warn] create_stm32_hal(variant=%d) used the legacy stub path. "
        "Sensors/actuators will report DEVICE_ABSENT until the board's "
        "sensor_buses_init.cpp swaps in real drivers, OR the caller switches "
        "to create_stm32_hal_from_bsp() with the board's BSP slot list. "
        "(J-HAL-STM32-WIRE / Rule #13)\n",
        static_cast<int>(variant));
}

}  // namespace

HalBundle create_stm32_hal(PlatformId variant)
{
    // J-HAL-STM32-WIRE (Rule #13 fail-loud) — operator must see that the
    // legacy stub path was taken instead of the BSP-driven dispatch.
    warn_legacy_path_once(variant);

    HalBundle b;
    b.platform = variant;

    // J-HAL-STM32-WIRE: every sensor/actuator pointer is now a fail-loud
    // stub (no more silent nullptr). Reads return DEVICE_ABSENT so
    // downstream nav backends reject the sample explicitly. Production
    // wiring lives in embedded/boards/<board>/sensor_buses_init.cpp.
    b.imu      = std::make_unique<linux_impl::LinuxImuStub>();
    b.gps      = std::make_unique<linux_impl::LinuxGpsStub>();
    b.baro     = std::make_unique<linux_impl::LinuxBaroStub>();
    b.mag      = std::make_unique<linux_impl::LinuxMagStub>();
    b.pitot    = std::make_unique<linux_impl::LinuxPitotStub>();
    b.seeker   = std::make_unique<linux_impl::LinuxSeekerStub>();

    b.servo    = std::make_unique<linux_impl::LinuxServoStub>();
    b.motor    = std::make_unique<linux_impl::LinuxMotorEscStub>();
    b.pyro     = std::make_unique<linux_impl::LinuxPyroStub>();

    // Communications.
    b.telemetry= nullptr;   // no shipping stub class for IComm yet
    b.can_bus  = std::make_unique<stm32_impl::StmCan>();
    b.serial   = std::make_unique<stm32_impl::StmUart>();

    // Low-level peripherals.
    b.spi      = std::make_unique<stm32_impl::StmSpi>();
    b.gpio     = std::make_unique<stm32_impl::StmGpio>();
    b.adc      = std::make_unique<stm32_impl::StmAdc>();
    b.timer    = std::make_unique<stm32_impl::StmTimer>();

    // Real STM32 builds replace this with an IWDG/WWDG-backed driver.
    b.watchdog = std::make_unique<linux_impl::LinuxWatchdog>();

    return b;
}

HalBundle create_stm32_hal_from_bsp(
    PlatformId                          variant,
    const std::vector<BspSlotEntry>&    component_slots,
    const std::vector<BspSlotEntry>&    peripheral_slots)
{
    // Idempotent — the registry's duplicate guard suppresses repeats.
    // Safe to call from every invocation; first one populates, the rest
    // are no-ops.
    (void)stm32::register_stm32_drivers(variant);

    // DAL-A dispatch: every component slot must resolve to a registered
    // driver. HalDispatchError thrown on miss — fail-loud (Rule #13).
    return build_hal_from_bsp(variant, component_slots, peripheral_slots);
}

}  // namespace jihad::hal
