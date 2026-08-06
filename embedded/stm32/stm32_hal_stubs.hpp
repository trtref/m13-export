// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional
// embedded/stm32/stm32_hal_stubs.hpp — Host-buildable stubs for STM32 backends.
// @req SR-HAL-001
//
// The real implementations require the vendor STM32 HAL (`stm32f4xx_hal.h`,
// etc.) and are conditionally compiled inside the cross build only.  These
// stubs provide a clean *symbol* presence on the host so the factory can
// link.  When the cross toolchain is selected, the user replaces these
// stubs with the corresponding `stm32_xxxx.cpp` from the same directory.

#pragma once

#include "../hal/i_adc.hpp"
#include "../hal/i_can_bus.hpp"
#include "../hal/i_gpio.hpp"
#include "../hal/i_serial.hpp"
#include "../hal/i_spi.hpp"
#include "../hal/i_timer.hpp"

namespace jihad::hal::stm32_impl {

// ---------------------------------------------------------------------------
// SPI — wraps HAL_SPI_TransmitReceive on real hardware.
// ---------------------------------------------------------------------------
class StmSpi : public ISpi {
public:
    HalStatus open(const char*, SpiMode, uint32_t, uint8_t) override
    { return HalStatus::DEVICE_ABSENT; }
    HalStatus close() override { return HalStatus::OK; }
    HalStatus transfer(const uint8_t*, uint8_t*, std::size_t) override { return HalStatus::DEVICE_ABSENT; }
    HalStatus assert_cs() override { return HalStatus::OK; }
    HalStatus release_cs() override { return HalStatus::OK; }
    bool is_open() const override { return false; }
    const char* name() const override { return "stm32-spi"; }
};

// ---------------------------------------------------------------------------
// UART — wraps HAL_UART_Transmit_DMA + HAL_UART_Receive_IT on hardware.
// ---------------------------------------------------------------------------
class StmUart : public ISerial {
public:
    HalStatus open(const char*, const SerialConfig&) override { return HalStatus::DEVICE_ABSENT; }
    HalStatus close() override { return HalStatus::OK; }
    HalStatus write(const uint8_t*, std::size_t, std::size_t* w) override
    { if (w) *w = 0; return HalStatus::DEVICE_ABSENT; }
    HalStatus read(uint8_t*, std::size_t, std::size_t* n) override
    { if (n) *n = 0; return HalStatus::DEVICE_ABSENT; }
    std::size_t bytes_available() override { return 0; }
    bool is_open() const override { return false; }
    const char* name() const override { return "stm32-uart"; }
};

// ---------------------------------------------------------------------------
// CAN — wraps bxCAN (F4/F1/L4) or FDCAN (G4/H7).
// ---------------------------------------------------------------------------
class StmCan : public ICanBus {
public:
    HalStatus init(uint32_t) override { return HalStatus::DEVICE_ABSENT; }
    HalStatus send_frame(const CanFrame&) override { return HalStatus::DEVICE_ABSENT; }
    HalStatus recv_frame(CanFrame*) override { return HalStatus::DEVICE_ABSENT; }
    HalStatus set_filter(uint32_t, uint32_t, bool) override { return HalStatus::DEVICE_ABSENT; }
    uint32_t rx_count() const override { return 0; }
    uint32_t tx_count() const override { return 0; }
    uint32_t error_count() const override { return 0; }
    const char* name() const override { return "stm32-can"; }
};

// ---------------------------------------------------------------------------
// GPIO — wraps HAL_GPIO_ReadPin/WritePin + HAL_GPIO_EXTI_Callback.
// ---------------------------------------------------------------------------
class StmGpio : public IGpio {
public:
    HalStatus configure(uint32_t, GpioDirection, GpioPull) override { return HalStatus::DEVICE_ABSENT; }
    HalStatus set(uint32_t, bool) override { return HalStatus::DEVICE_ABSENT; }
    HalStatus get(uint32_t, bool*) override { return HalStatus::DEVICE_ABSENT; }
    HalStatus toggle(uint32_t) override { return HalStatus::DEVICE_ABSENT; }
    HalStatus register_interrupt(uint32_t, GpioEdge, GpioCallback, void*) override { return HalStatus::NOT_SUPPORTED; }
    HalStatus unregister_interrupt(uint32_t) override { return HalStatus::NOT_SUPPORTED; }
    const char* name() const override { return "stm32-gpio"; }
};

// ---------------------------------------------------------------------------
// Timer — uses DWT->CYCCNT (or SysTick) for µs resolution on hardware.
// ---------------------------------------------------------------------------
class StmTimer : public ITimer {
public:
    HalStatus init() override { return HalStatus::DEVICE_ABSENT; }
    Timestamp now_us() override { return 0; }
    HalStatus sleep_us(uint64_t) override { return HalStatus::DEVICE_ABSENT; }
    HalStatus set_periodic(uint64_t, PeriodicCallback, void*) override { return HalStatus::NOT_SUPPORTED; }
    HalStatus cancel_periodic() override { return HalStatus::NOT_SUPPORTED; }
    const char* name() const override { return "stm32-timer"; }
};

// ---------------------------------------------------------------------------
// ADC — wraps HAL_ADC_PollForConversion + scaling to volts.
// ---------------------------------------------------------------------------
class StmAdc : public IAdc {
public:
    HalStatus init() override { return HalStatus::DEVICE_ABSENT; }
    HalStatus read_voltage(uint8_t, double*) override { return HalStatus::DEVICE_ABSENT; }
    HalStatus read_raw(uint8_t, uint32_t*) override   { return HalStatus::DEVICE_ABSENT; }
    unsigned num_channels() const override { return 16; }
    double v_ref() const override { return 3.3; }
    unsigned resolution_bits() const override { return 12; }
    const char* name() const override { return "stm32-adc"; }
};

}  // namespace jihad::hal::stm32_impl
