// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional
// @req SR-HW-IMU-WIRE-001
//
// STM32H753 SPI1/2/3 RCC and GPIO alternate-function bring-up.  Pin/AF
// values mirror the pinned PX4 fmu-v6x board definition.  Every write is
// read back before a sensor transport can be returned.

#include "peripheral_bringup.hpp"

#include <cstdint>

#include "pin_map.hpp"

namespace jihad::boards::pixhawk_6x {
namespace {

constexpr std::uint32_t kRccBase = 0x58024400U;
constexpr std::uint32_t kRccAhb4Enr = kRccBase + 0xE0U;
constexpr std::uint32_t kRccApb1lEnr = kRccBase + 0xE8U;
constexpr std::uint32_t kRccApb1hEnr = kRccBase + 0xECU;
constexpr std::uint32_t kRccApb2Enr = kRccBase + 0xF0U;
constexpr std::uint32_t kRccApb4Enr = kRccBase + 0xF4U;
constexpr std::uint32_t kRccD3Ccipr = kRccBase + 0x58U;
constexpr std::uint32_t kRccD2Ccip1r = kRccBase + 0x4CU;

constexpr std::uint32_t kGpioABase = 0x58020000U;
constexpr std::uint32_t kGpioPortStride = 0x400U;
constexpr std::uint32_t kGpioModer = 0x00U;
constexpr std::uint32_t kGpioOtyper = 0x04U;
constexpr std::uint32_t kGpioOspeedr = 0x08U;
constexpr std::uint32_t kGpioPupdr = 0x0CU;
constexpr std::uint32_t kGpioAfrLow = 0x20U;
constexpr std::uint32_t kGpioAfrHigh = 0x24U;

constexpr std::uint32_t kGpioClocks =
    (1U << 0U) | (1U << 1U) | (1U << 2U) | (1U << 6U) |
    (1U << 7U) | (1U << 8U);
constexpr std::uint32_t kSpi2And3Clocks = (1U << 14U) | (1U << 15U);
constexpr std::uint32_t kSpi1Clock = 1U << 12U;
constexpr std::uint32_t kI2c4Clock = 1U << 7U;
constexpr std::uint32_t kAdc3Clock = 1U << 24U;
constexpr std::uint32_t kAdcClockSelectMask = 3U << 16U;
constexpr std::uint32_t kAdcClockSelectPerCk = 2U << 16U;
constexpr std::uint32_t kExternalGpioClocks =
    (1U << static_cast<std::uint32_t>(Port::B))
    | (1U << static_cast<std::uint32_t>(Port::D))
    | (1U << static_cast<std::uint32_t>(Port::E))
    | (1U << static_cast<std::uint32_t>(Port::F))
    | (1U << static_cast<std::uint32_t>(Port::H))
    | (1U << static_cast<std::uint32_t>(Port::I));
constexpr std::uint32_t kExternalApb1lClocks =
    (1U << 3U) | (1U << 21U) | (1U << 30U) | (1U << 31U);
constexpr std::uint32_t kFdcanClock = 1U << 8U;
constexpr std::uint32_t kUsart1Clock = 1U << 4U;
constexpr std::uint32_t kFdcanClockSelectMask = 3U << 28U;
constexpr std::uint32_t kFdcanClockSelectHse = 2U << 28U;

struct PinConfiguration {
    PinDesc pin;
    std::uint8_t alternate_function;
    std::uint8_t output_type;
    std::uint8_t speed;
    std::uint8_t pull;
    std::uint8_t mode;
};

constexpr PinConfiguration kSensorPins[] = {
    {SPI1_SCK, 5U, 0U, 3U, 0U, 2U},
    {SPI1_MISO, 5U, 0U, 3U, 0U, 2U},
    {SPI1_MOSI, 5U, 0U, 3U, 0U, 2U},
    {SPI2_SCK, 5U, 0U, 3U, 0U, 2U},
    {SPI2_MISO, 5U, 0U, 3U, 0U, 2U},
    {SPI2_MOSI, 5U, 0U, 3U, 0U, 2U},
    {SPI3_SCK, 6U, 0U, 3U, 0U, 2U},
    {SPI3_MISO, 6U, 0U, 3U, 0U, 2U},
    {SPI3_MOSI, 7U, 0U, 3U, 0U, 2U},
};

constexpr PinConfiguration kRevisionPins[] = {
    // I2C4 is open-drain with pull-up; the ADC sense pins are analog mode.
    {I2C4_SCL, 4U, 1U, 0U, 1U, 2U},
    {I2C4_SDA, 4U, 1U, 0U, 1U, 2U},
    {HW_VERSION_SENSE, 0U, 0U, 0U, 0U, 3U},
    {HW_REVISION_SENSE, 0U, 0U, 0U, 0U, 3U},
};

constexpr PinConfiguration kExternalPins[] = {
    {I2C1_SCL, 4U, 1U, 0U, 1U, 2U},
    {I2C1_SDA, 4U, 1U, 0U, 1U, 2U},
    {GPS1_USART1_TX, 7U, 0U, 3U, 0U, 2U},
    {GPS1_USART1_RX, 7U, 0U, 3U, 0U, 2U},
    {TELEM1_UART7_TX, 7U, 0U, 3U, 0U, 2U},
    {TELEM1_UART7_RX, 7U, 0U, 3U, 0U, 2U},
    {GPS2_UART8_TX, 8U, 0U, 3U, 0U, 2U},
    {GPS2_UART8_RX, 8U, 0U, 3U, 0U, 2U},
    {FDCAN1_TX, 9U, 0U, 3U, 0U, 2U},
    {FDCAN1_RX, 9U, 0U, 3U, 0U, 2U},
    {PWM_FMU_CH1, 2U, 0U, 3U, 0U, 2U},
    {PWM_FMU_CH2, 2U, 0U, 3U, 0U, 2U},
    {PWM_FMU_CH3, 2U, 0U, 3U, 0U, 2U},
    {PWM_FMU_CH4, 2U, 0U, 3U, 0U, 2U},
};

bool set_mask(const PeripheralMmioAccess& access, std::uint32_t address,
              std::uint32_t mask) noexcept {
    const std::uint32_t requested = access.read(address, access.user) | mask;
    access.write(address, requested, access.user);
    return (access.read(address, access.user) & mask) == mask;
}

bool set_field(const PeripheralMmioAccess& access, std::uint32_t address,
               std::uint32_t mask, std::uint32_t bits) noexcept {
    const std::uint32_t current = access.read(address, access.user);
    const std::uint32_t requested = (current & ~mask) | (bits & mask);
    access.write(address, requested, access.user);
    return (access.read(address, access.user) & mask) == (bits & mask);
}

PeripheralBringupStatus configure_pin(
    const PeripheralMmioAccess& access,
    const PinConfiguration& configuration) noexcept {
    const auto port = static_cast<std::uint32_t>(configuration.pin.port);
    const auto pin = static_cast<std::uint32_t>(configuration.pin.pin);
    if (port > static_cast<std::uint32_t>(Port::I) || pin > 15U
        || configuration.alternate_function > 15U
        || configuration.output_type > 1U || configuration.speed > 3U
        || configuration.pull > 2U || configuration.mode > 3U) {
        return PeripheralBringupStatus::InvalidPinConfiguration;
    }
    const std::uint32_t base = kGpioABase + (port * kGpioPortStride);
    const std::uint32_t one_bit_mask = 1U << pin;
    if (!set_field(
            access, base + kGpioOtyper, one_bit_mask,
            static_cast<std::uint32_t>(configuration.output_type) << pin)) {
        return PeripheralBringupStatus::GpioOutputTypeReadbackFailed;
    }
    const std::uint32_t shift2 = pin * 2U;
    const std::uint32_t mask2 = 3U << shift2;
    if (!set_field(
            access, base + kGpioOspeedr, mask2,
            static_cast<std::uint32_t>(configuration.speed) << shift2)) {
        return PeripheralBringupStatus::GpioSpeedReadbackFailed;
    }
    if (!set_field(
            access, base + kGpioPupdr, mask2,
            static_cast<std::uint32_t>(configuration.pull) << shift2)) {
        return PeripheralBringupStatus::GpioPullReadbackFailed;
    }
    if (configuration.mode == 2U) {
        const std::uint32_t shift4 = (pin & 7U) * 4U;
        const std::uint32_t mask4 = 0xFU << shift4;
        const std::uint32_t afr =
            base + (pin < 8U ? kGpioAfrLow : kGpioAfrHigh);
        if (!set_field(
                access, afr, mask4,
                static_cast<std::uint32_t>(
                    configuration.alternate_function) << shift4)) {
            return PeripheralBringupStatus::GpioAlternateFunctionReadbackFailed;
        }
    }
    if (!set_field(
            access, base + kGpioModer, mask2,
            static_cast<std::uint32_t>(configuration.mode) << shift2)) {
        return PeripheralBringupStatus::GpioModeReadbackFailed;
    }
    return PeripheralBringupStatus::Ok;
}

#if defined(JIHAD_HAL_STM32) && \
    (defined(__ARM_ARCH) || defined(__ARM_ARCH_7EM__))
void direct_write(std::uint32_t address, std::uint32_t value, void*) noexcept {
    *reinterpret_cast<volatile std::uint32_t*>(address) = value;
}
std::uint32_t direct_read(std::uint32_t address, void*) noexcept {
    return *reinterpret_cast<volatile std::uint32_t*>(address);
}
#endif

}  // namespace

PeripheralBringupStatus configure_sensor_peripherals(
    const PeripheralMmioAccess& access) noexcept {
    if (access.write == nullptr || access.read == nullptr) {
        return PeripheralBringupStatus::InvalidAccessors;
    }
    if (!set_mask(access, kRccAhb4Enr, kGpioClocks)) {
        return PeripheralBringupStatus::RccAhb4ReadbackFailed;
    }
    if (!set_mask(access, kRccApb1lEnr, kSpi2And3Clocks)) {
        return PeripheralBringupStatus::RccApb1lReadbackFailed;
    }
    if (!set_mask(access, kRccApb2Enr, kSpi1Clock)) {
        return PeripheralBringupStatus::RccApb2ReadbackFailed;
    }
    for (const auto& pin : kSensorPins) {
        const auto status = configure_pin(access, pin);
        if (status != PeripheralBringupStatus::Ok) {
            return status;
        }
    }
    return PeripheralBringupStatus::Ok;
}

PeripheralBringupStatus sensor_peripheral_bringup() noexcept {
#if defined(JIHAD_HAL_STM32) && \
    (defined(__ARM_ARCH) || defined(__ARM_ARCH_7EM__))
    const PeripheralMmioAccess access{&direct_write, &direct_read, nullptr};
    return configure_sensor_peripherals(access);
#else
    return PeripheralBringupStatus::MmioUnavailable;
#endif
}

PeripheralBringupStatus configure_revision_peripherals(
    const PeripheralMmioAccess& access) noexcept {
    if (access.write == nullptr || access.read == nullptr) {
        return PeripheralBringupStatus::InvalidAccessors;
    }
    const std::uint32_t gpioAndAdcClocks =
        (1U << static_cast<std::uint32_t>(Port::F))
        | (1U << static_cast<std::uint32_t>(Port::G))
        | (1U << static_cast<std::uint32_t>(Port::H)) | kAdc3Clock;
    if (!set_mask(access, kRccAhb4Enr, gpioAndAdcClocks)) {
        return PeripheralBringupStatus::RccAhb4ReadbackFailed;
    }
    if (!set_mask(access, kRccApb4Enr, kI2c4Clock)) {
        return PeripheralBringupStatus::RccApb4ReadbackFailed;
    }
    if (!set_field(access, kRccD3Ccipr, kAdcClockSelectMask,
                   kAdcClockSelectPerCk)) {
        return PeripheralBringupStatus::AdcClockSelectReadbackFailed;
    }
    for (const auto& pin : kRevisionPins) {
        const auto status = configure_pin(access, pin);
        if (status != PeripheralBringupStatus::Ok) return status;
    }
    return PeripheralBringupStatus::Ok;
}

PeripheralBringupStatus revision_peripheral_bringup() noexcept {
#if defined(JIHAD_HAL_STM32) && \
    (defined(__ARM_ARCH) || defined(__ARM_ARCH_7EM__))
    const PeripheralMmioAccess access{&direct_write, &direct_read, nullptr};
    return configure_revision_peripherals(access);
#else
    return PeripheralBringupStatus::MmioUnavailable;
#endif
}

PeripheralBringupStatus configure_external_peripherals(
    const PeripheralMmioAccess& access) noexcept {
    if (access.write == nullptr || access.read == nullptr) {
        return PeripheralBringupStatus::InvalidAccessors;
    }
    if (!set_mask(access, kRccAhb4Enr, kExternalGpioClocks)) {
        return PeripheralBringupStatus::RccAhb4ReadbackFailed;
    }
    if (!set_mask(access, kRccApb1lEnr, kExternalApb1lClocks)) {
        return PeripheralBringupStatus::RccApb1lReadbackFailed;
    }
    if (!set_mask(access, kRccApb1hEnr, kFdcanClock)) {
        return PeripheralBringupStatus::RccApb1hReadbackFailed;
    }
    if (!set_mask(access, kRccApb2Enr, kUsart1Clock)) {
        return PeripheralBringupStatus::RccApb2ReadbackFailed;
    }
    if (!set_field(access, kRccD2Ccip1r, kFdcanClockSelectMask,
                   kFdcanClockSelectHse)) {
        return PeripheralBringupStatus::FdcanClockSelectReadbackFailed;
    }
    for (const auto& pin : kExternalPins) {
        const auto status = configure_pin(access, pin);
        if (status != PeripheralBringupStatus::Ok) return status;
    }
    return PeripheralBringupStatus::Ok;
}

PeripheralBringupStatus external_peripheral_bringup() noexcept {
#if defined(JIHAD_HAL_STM32) && \
    (defined(__ARM_ARCH) || defined(__ARM_ARCH_7EM__))
    const PeripheralMmioAccess access{&direct_write, &direct_read, nullptr};
    return configure_external_peripherals(access);
#else
    return PeripheralBringupStatus::MmioUnavailable;
#endif
}

}  // namespace jihad::boards::pixhawk_6x
