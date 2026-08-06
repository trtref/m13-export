// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only
// embedded/mock/mock_hal_registrations.cpp — Register mock drivers
// in the HalDriverRegistry for the MOCK platform.
// @req SR-HAL-DISP-002
// @req SR-HAL-DISP-005
//
// J-R3.15.7-ext-4 — DAL-A driver dispatch table.
//
// This TU lives alongside `mock_hal_factory.cpp` (the legacy hard-coded
// factory) and provides the *new* registration entry points. The two
// coexist intentionally: the dispatch-table path is gated behind the
// `JIHAD_HAL_USE_DISPATCH_TABLE` flag (default OFF) until DAL-A reviewer
// sign-off lands, at which point `create_mock_hal()` can delegate to
// `build_hal_from_bsp(PlatformId::MOCK, ...)` for free.
//
// Registration is **explicit** (not static-init). The hosting test or
// platform-boot code calls `register_mock_drivers()` once; this keeps
// init ordering reviewer-auditable (a known DO-178C concern with
// static-init "magic"). The function is idempotent — re-registering
// the same (driver_id, platform) is a no-op (`KindTable::insert` returns
// false on duplicate).

#include "../hal/hal_driver_registry.hpp"

#include "mock_baro.hpp"
#include "mock_comm.hpp"
#include "mock_gps.hpp"
#include "mock_imu.hpp"
#include "mock_lowlevel.hpp"
#include "mock_mag.hpp"
#include "mock_motor_esc.hpp"
#include "mock_pitot.hpp"
#include "mock_pyro.hpp"
#include "mock_seeker.hpp"
#include "mock_servo.hpp"
#include "mock_watchdog.hpp"

namespace jihad::hal::mock {

namespace {

// Each factory is a plain function pointer — no captures, no globals
// touched. Deterministic by construction.
std::unique_ptr<IIMU>      make_mock_imu()       { return std::make_unique<MockIMU>(); }
std::unique_ptr<IGPS>      make_mock_gps()       { return std::make_unique<MockGPS>(); }
std::unique_ptr<IBaro>     make_mock_baro()      { return std::make_unique<MockBaro>(); }
std::unique_ptr<IMag>      make_mock_mag()       { return std::make_unique<MockMag>(); }
std::unique_ptr<IPitot>    make_mock_pitot()     { return std::make_unique<MockPitot>(); }
std::unique_ptr<ISeeker>   make_mock_seeker()    { return std::make_unique<MockSeeker>(); }
std::unique_ptr<IServo>    make_mock_servo()     { return std::make_unique<MockServo>(); }
std::unique_ptr<IMotorESC> make_mock_motor_esc() { return std::make_unique<MockMotorESC>(); }
std::unique_ptr<IPyro>     make_mock_pyro()      { return std::make_unique<MockPyro>(); }

std::unique_ptr<IComm>     make_mock_telemetry() {
    return std::make_unique<MockComm>(LinkRole::TELEMETRY_DOWNLINK);
}
std::unique_ptr<ICanBus>   make_mock_can_bus()   { return std::make_unique<MockCanBus>(); }
std::unique_ptr<ISerial>   make_mock_serial()    { return std::make_unique<MockSerial>(); }
std::unique_ptr<ISpi>      make_mock_spi()       { return std::make_unique<MockSpi>(); }
std::unique_ptr<IGpio>     make_mock_gpio()      { return std::make_unique<MockGpio>(); }
std::unique_ptr<IAdc>      make_mock_adc()       { return std::make_unique<MockAdc>(); }
std::unique_ptr<ITimer>    make_mock_timer()     { return std::make_unique<MockTimer>(); }
std::unique_ptr<IWatchdog> make_mock_watchdog()  { return std::make_unique<MockWatchdog>(); }

}  // namespace

// Public entry point — call once before `build_hal_from_bsp(PlatformId::MOCK, ...)`.
//
// Driver ids mirror the BSP catalog naming convention (`drivers_*` /
// `stm32_*`); the `mock_*` namespace is used for fake parts that have
// no real production counterpart yet. Real flight drivers register
// themselves alongside their concrete classes (see e.g.
// `embedded/drivers/imu/icm42688p/`).
//
// Returns the number of successful new registrations. Re-invocations
// after the first return 0 (idempotent, by design).
std::size_t register_mock_drivers() noexcept
{
    auto& reg = jihad::hal::HalDriverRegistry::instance();
    constexpr jihad::hal::PlatformId P = jihad::hal::PlatformId::MOCK;
    std::size_t n = 0;

    // Sensors
    n += reg.register_imu      ("mock_imu",     P, &make_mock_imu);
    n += reg.register_gps      ("mock_gps",     P, &make_mock_gps);
    n += reg.register_baro     ("mock_baro",    P, &make_mock_baro);
    n += reg.register_mag      ("mock_mag",     P, &make_mock_mag);
    n += reg.register_pitot    ("mock_pitot",   P, &make_mock_pitot);
    n += reg.register_seeker   ("mock_seeker",  P, &make_mock_seeker);

    // Actuators
    n += reg.register_servo    ("mock_servo",     P, &make_mock_servo);
    n += reg.register_motor_esc("mock_motor_esc", P, &make_mock_motor_esc);
    n += reg.register_pyro     ("mock_pyro",      P, &make_mock_pyro);

    // Comms
    n += reg.register_telemetry("mock_telemetry", P, &make_mock_telemetry);
    n += reg.register_can_bus  ("mock_can_bus",   P, &make_mock_can_bus);
    n += reg.register_serial   ("mock_serial",    P, &make_mock_serial);

    // Low-level
    n += reg.register_spi      ("mock_spi",      P, &make_mock_spi);
    n += reg.register_gpio     ("mock_gpio",     P, &make_mock_gpio);
    n += reg.register_adc      ("mock_adc",      P, &make_mock_adc);
    n += reg.register_timer    ("mock_timer",    P, &make_mock_timer);
    n += reg.register_watchdog ("mock_watchdog", P, &make_mock_watchdog);

    return n;
}

}  // namespace jihad::hal::mock
