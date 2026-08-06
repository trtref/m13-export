// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential
// @req SR-HW-IMU-WIRE-001
//
// Physical FMUv6X identity input: PG0 resistor-ladder drive, ADC3 channels
// 14/15, and the PX4 MTD_MFT_REV record in the I2C4 24LC64T EEPROM.

#include "stm32_board_revision_io.hpp"

#include <cstddef>
#include <cstdint>

#include "hal/hal_types.hpp"
#include "jihad/platform/stm32/dwt.hpp"
#include "jihad/platform/stm32/gpio_driver.hpp"
#include "jihad/platform/stm32/i2c_driver.hpp"
#include "peripheral_bringup.hpp"
#include "pin_map.hpp"

namespace jihad::boards::pixhawk_6x {
namespace {

constexpr std::uint32_t kCpuHz = 480'000'000U;
constexpr std::uint32_t kI2cKernelHz = 120'000'000U;
constexpr std::uint8_t kRevisionEepromAddress = 0x50U;
constexpr std::uint16_t kRevisionPartitionOffset = 240U * 32U;
constexpr std::size_t kRevisionRecordBytes = 6U;
constexpr std::uint16_t kMftVersion0 = 0U;
constexpr std::uint16_t kMinimumExtendedId = 16U;
constexpr unsigned kAdcPollLimit = 100'000U;

constexpr std::uint32_t kAdc3Base = 0x58026000U;
constexpr std::uint32_t kAdcIsr = kAdc3Base + 0x00U;
constexpr std::uint32_t kAdcCr = kAdc3Base + 0x08U;
constexpr std::uint32_t kAdcSmpr1 = kAdc3Base + 0x14U;
constexpr std::uint32_t kAdcPcsel = kAdc3Base + 0x1CU;
constexpr std::uint32_t kAdcSqr1 = kAdc3Base + 0x30U;
constexpr std::uint32_t kAdcDr = kAdc3Base + 0x40U;

constexpr std::uint32_t kAdcReady = 1U << 0U;
constexpr std::uint32_t kAdcEndOfConversion = 1U << 2U;
constexpr std::uint32_t kAdcEnable = 1U << 0U;
constexpr std::uint32_t kAdcStart = 1U << 2U;
constexpr std::uint32_t kAdcRegulatorEnable = 1U << 28U;
constexpr std::uint32_t kAdcDeepPowerDown = 1U << 29U;
constexpr std::uint32_t kAdcDifferentialCalibration = 1U << 30U;
constexpr std::uint32_t kAdcCalibration = 1U << 31U;
constexpr unsigned kAdcSequenceFirstShift = 6U;

constexpr std::uint32_t packed_pin(PinDesc pin) noexcept {
    return platform::stm32::gpio::make_pin(
        static_cast<unsigned>(pin.port), static_cast<unsigned>(pin.pin));
}

#if defined(JIHAD_HAL_STM32) && \
    (defined(__ARM_ARCH) || defined(__ARM_ARCH_7EM__))
std::uint32_t mmio_read(std::uint32_t address) noexcept {
    return *reinterpret_cast<volatile std::uint32_t*>(address);
}
void mmio_write(std::uint32_t address, std::uint32_t value) noexcept {
    *reinterpret_cast<volatile std::uint32_t*>(address) = value;
}
#endif

class Stm32BoardRevisionIo final : public BoardRevisionIo {
public:
    Stm32BoardRevisionIo() noexcept
        : dwt_{kCpuHz},
          i2c4_{{platform::stm32::i2c::kI2c4BaseH7, kI2cKernelHz}} {}

    bool set_common_drive(bool high) noexcept override {
        if (!ensure_peripherals()) return false;
        const std::uint32_t pin = packed_pin(HW_VER_REV_DRIVE);
        if (gpio_.configure(pin, hal::GpioDirection::OUTPUT,
                            hal::GpioPull::NONE) != hal::HalStatus::OK) {
            return false;
        }
        return gpio_.set(pin, high) == hal::HalStatus::OK;
    }

    void delay_us(std::uint32_t microseconds) noexcept override {
        if (!dwt_.is_enabled() && !dwt_.enable()) return;
        const std::uint64_t requested =
            (static_cast<std::uint64_t>(microseconds) * kCpuHz)
            / 1'000'000ULL;
        std::uint64_t remaining = requested;
        while (remaining != 0U) {
            const std::uint32_t chunk = remaining > 0x7fffffffULL
                ? 0x7fffffffU : static_cast<std::uint32_t>(remaining);
            const std::uint32_t begin = dwt_.cycles();
            while (static_cast<std::uint32_t>(dwt_.cycles() - begin) < chunk) {
            }
            remaining -= chunk;
        }
    }

    std::uint32_t adc_full_count() const noexcept override { return 65535U; }

    bool sample_adc(std::uint8_t channel,
                    std::uint32_t& sample_dn) noexcept override {
#if defined(JIHAD_HAL_STM32) && \
    (defined(__ARM_ARCH) || defined(__ARM_ARCH_7EM__))
        if ((channel != 14U && channel != 15U) || !ensure_adc()) return false;
        mmio_write(kAdcSqr1,
                   static_cast<std::uint32_t>(channel)
                       << kAdcSequenceFirstShift);
        mmio_write(kAdcIsr, kAdcEndOfConversion);
        mmio_write(kAdcCr, mmio_read(kAdcCr) | kAdcStart);
        if (!wait_for(kAdcIsr, kAdcEndOfConversion, true)) return false;
        sample_dn = mmio_read(kAdcDr) & 0xffffU;
        return true;
#else
        (void)channel;
        (void)sample_dn;
        return false;
#endif
    }

    bool read_extended_revision_id(
        std::uint16_t& extended_id) noexcept override {
        if (!ensure_peripherals()) return false;
        if (i2c4_.open("pixhawk-6x-revision-eeprom", 100'000U)
                != hal::HalStatus::OK
            || i2c4_.set_slave(kRevisionEepromAddress)
                != hal::HalStatus::OK) {
            return false;
        }
        const std::uint8_t address[] = {
            static_cast<std::uint8_t>(kRevisionPartitionOffset >> 8U),
            static_cast<std::uint8_t>(kRevisionPartitionOffset & 0xffU),
        };
        std::uint8_t record[kRevisionRecordBytes]{};
        const bool read_ok =
            i2c4_.write_raw(address, sizeof(address)) == hal::HalStatus::OK
            && i2c4_.read_raw(record, sizeof(record)) == hal::HalStatus::OK;
        (void)i2c4_.close();
        return read_ok
            && decode_px4_revision_record(record, sizeof(record), extended_id);
    }

private:
    bool ensure_peripherals() noexcept {
        if (!peripherals_attempted_) {
            peripherals_attempted_ = true;
            peripherals_ok_ = revision_peripheral_bringup()
                == PeripheralBringupStatus::Ok;
        }
        return peripherals_ok_;
    }

    bool ensure_adc() noexcept {
#if defined(JIHAD_HAL_STM32) && \
    (defined(__ARM_ARCH) || defined(__ARM_ARCH_7EM__))
        if (adc_initialized_) return true;
        if (!ensure_peripherals()) return false;
        std::uint32_t control = mmio_read(kAdcCr);
        control &= ~kAdcDeepPowerDown;
        control |= kAdcRegulatorEnable;
        mmio_write(kAdcCr, control);
        delay_us(1000U);
        control = mmio_read(kAdcCr) & ~kAdcDifferentialCalibration;
        mmio_write(kAdcCr, control | kAdcCalibration);
        if (!wait_for(kAdcCr, kAdcCalibration, false)) return false;
        mmio_write(kAdcIsr, kAdcReady);
        mmio_write(kAdcCr, mmio_read(kAdcCr) | kAdcEnable);
        if (!wait_for(kAdcIsr, kAdcReady, true)) return false;

        // Long sample time on channels 14 and 15, then preselect both.
        constexpr std::uint32_t sampleMask =
            (7U << ((14U - 10U) * 3U)) | (7U << ((15U - 10U) * 3U));
        mmio_write(kAdcSmpr1, mmio_read(kAdcSmpr1) | sampleMask);
        mmio_write(kAdcPcsel,
                   mmio_read(kAdcPcsel) | (1U << 14U) | (1U << 15U));
        adc_initialized_ = true;
        return true;
#else
        return false;
#endif
    }

    static bool wait_for(std::uint32_t address, std::uint32_t mask,
                         bool requested_set) noexcept {
#if defined(JIHAD_HAL_STM32) && \
    (defined(__ARM_ARCH) || defined(__ARM_ARCH_7EM__))
        for (unsigned iteration = 0U; iteration < kAdcPollLimit; ++iteration) {
            const bool is_set = (mmio_read(address) & mask) == mask;
            if (is_set == requested_set) return true;
        }
#else
        (void)address;
        (void)mask;
        (void)requested_set;
#endif
        return false;
    }

    platform::stm32::gpio::StmGpioDriver gpio_;
    platform::stm32::dwt::Dwt dwt_;
    platform::stm32::i2c::StmI2cDriver i2c4_;
    bool peripherals_attempted_{false};
    bool peripherals_ok_{false};
    bool adc_initialized_{false};
};

}  // namespace

std::uint16_t px4_mft_crc16(const std::uint8_t* bytes,
                            std::size_t size) noexcept {
    if (bytes == nullptr && size != 0U) return 0U;
    std::uint16_t crc = 0xffffU;
    for (std::size_t byte_index = 0U; byte_index < size; ++byte_index) {
        crc ^= static_cast<std::uint16_t>(bytes[byte_index]) << 8U;
        for (unsigned bit = 0U; bit < 8U; ++bit) {
            crc = (crc & 0x8000U) != 0U
                ? static_cast<std::uint16_t>((crc << 1U) ^ 0x1021U)
                : static_cast<std::uint16_t>(crc << 1U);
        }
    }
    return crc;
}

bool decode_px4_revision_record(const std::uint8_t* bytes, std::size_t size,
                                std::uint16_t& extended_id) noexcept {
    if (bytes == nullptr || size != kRevisionRecordBytes) return false;
    const std::uint16_t version = static_cast<std::uint16_t>(bytes[0])
        | (static_cast<std::uint16_t>(bytes[1]) << 8U);
    const std::uint16_t candidate = static_cast<std::uint16_t>(bytes[2])
        | (static_cast<std::uint16_t>(bytes[3]) << 8U);
    const std::uint16_t stored_crc = static_cast<std::uint16_t>(bytes[4])
        | (static_cast<std::uint16_t>(bytes[5]) << 8U);
    if (version != kMftVersion0 || candidate < kMinimumExtendedId
        || px4_mft_crc16(bytes, 4U) != stored_crc) {
        return false;
    }
    extended_id = candidate;
    return true;
}

BoardRevisionIo* production_board_revision_io() noexcept {
    static Stm32BoardRevisionIo io; // allow-nondeterminism: pre-scheduler BSP singleton
    return &io;
}

}  // namespace jihad::boards::pixhawk_6x
