// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only
// embedded/platform/stm32/tests/test_uart_driver.cpp
// @req SR-DRV-UART-001

#include <gtest/gtest.h>

#include "jihad/platform/stm32/uart_driver.hpp"

#include <cstdint>
#include <deque>
#include <unordered_map>
#include <vector>

using namespace jihad::platform::stm32::uart;
using jihad::hal::HalStatus;
using jihad::hal::SerialConfig;
using jihad::hal::Parity;
using jihad::hal::StopBits;

namespace {

constexpr uint32_t kUsart2Base = kUsart2BaseH7;
constexpr uint32_t kKernelHz   = 64'000'000u;

struct WriteEvent { uint32_t addr; uint32_t value; };

struct MockUartBus {
    std::vector<WriteEvent>                writes;
    std::deque<uint32_t>                   isr_queue;
    std::deque<uint8_t>                    rx_data;
    std::vector<uint8_t>                   tx_data;
    std::unordered_map<uint32_t, uint32_t> mem;
    bool                                   tx_auto {true};

    void prime_rx(std::initializer_list<uint8_t> bytes) {
        for (auto b : bytes) {
            rx_data.push_back(b);
            isr_queue.push_back(kIsrRxne);
        }
    }
    void inject_isr(uint32_t flag) { isr_queue.push_back(flag); }
    void clear_writes() { writes.clear(); tx_data.clear(); }

    uint32_t last_write_at(uint32_t addr) const {
        for (auto it = writes.rbegin(); it != writes.rend(); ++it) {
            if (it->addr == addr) return it->value;
        }
        return 0u;
    }
};

void mock_writer(uint32_t addr, uint32_t value, void* user)
{
    auto* bus = static_cast<MockUartBus*>(user);
    bus->writes.push_back({addr, value});
    bus->mem[addr] = value;
    if (addr == kUsart2Base + kRegTdr) {
        bus->tx_data.push_back(static_cast<uint8_t>(value & 0xFFu));
        if (bus->tx_auto) {
            // Re-arm TXE for the next byte.
            bus->isr_queue.push_back(kIsrTxe);
        }
    }
}

uint32_t mock_reader(uint32_t addr, void* user)
{
    auto* bus = static_cast<MockUartBus*>(user);
    if (addr == kUsart2Base + kRegIsr) {
        if (bus->isr_queue.empty()) {
            // Default: TXE high so the first poll succeeds.  Tests that
            // need empty (timeout) flush the queue + set tx_auto=false.
            return bus->tx_auto ? kIsrTxe : 0u;
        }
        const uint32_t f = bus->isr_queue.front();
        bus->isr_queue.pop_front();
        return f;
    }
    if (addr == kUsart2Base + kRegRdr) {
        if (bus->rx_data.empty()) return 0u;
        const uint8_t b = bus->rx_data.front();
        bus->rx_data.pop_front();
        return static_cast<uint32_t>(b);
    }
    auto it = bus->mem.find(addr);
    return (it == bus->mem.end()) ? 0u : it->second;
}

DriverConfig usart2_cfg()
{
    DriverConfig c{};
    c.peripheral_base = kUsart2Base;
    c.kernel_clk_hz   = kKernelHz;
    return c;
}

SerialConfig default_8n1(uint32_t baud)
{
    SerialConfig s{};
    s.baud_rate  = baud;
    s.data_bits  = 8;
    s.parity     = Parity::NONE;
    s.stop_bits  = StopBits::ONE;
    s.hw_flow_control = false;
    return s;
}

}  // namespace

// ═══════════════════════════════════════════════════════════════════
// LOGIC — compute_brr
// ═══════════════════════════════════════════════════════════════════

TEST(UartBrr, Baud38400At64MhzGivesBrr1667)
{
    BaudResult r{};
    ASSERT_TRUE(compute_brr(kKernelHz, 38400u, &r));
    // 64'000'000 / 38400 = 1666.66... → rounds half-up to 1667.
    EXPECT_EQ(r.brr, 1667u);
    EXPECT_NEAR(static_cast<double>(r.actual_baud), 38400.0, 38400.0 * 0.005);
}

TEST(UartBrr, Baud115200At64MhzGivesBrr556)
{
    BaudResult r{};
    ASSERT_TRUE(compute_brr(kKernelHz, 115200u, &r));
    // 64'000'000 / 115200 ≈ 555.55 → 556.
    EXPECT_EQ(r.brr, 556u);
}

TEST(UartBrr, Baud57600At64MhzGivesBrr1111)
{
    BaudResult r{};
    ASSERT_TRUE(compute_brr(kKernelHz, 57600u, &r));
    EXPECT_EQ(r.brr, 1111u);
}

TEST(UartBrr, ZeroInputsRejected)
{
    BaudResult r{};
    EXPECT_FALSE(compute_brr(0,         115200u, &r));
    EXPECT_FALSE(compute_brr(kKernelHz, 0u,      &r));
}

TEST(UartBrr, BaudHigherThanClockRejected)
{
    BaudResult r{};
    EXPECT_FALSE(compute_brr(kKernelHz, kKernelHz * 2u, &r));
}

// ═══════════════════════════════════════════════════════════════════
// Lifecycle
// ═══════════════════════════════════════════════════════════════════

TEST(UartLifecycle, NameMatchesSpec)
{
    MockUartBus bus;
    StmUartDriver d(usart2_cfg(), mock_writer, mock_reader, &bus);
    EXPECT_STREQ(d.name(), "stm32h7-uart");
}

TEST(UartLifecycle, OpenAt38400ProgramsBrr)
{
    MockUartBus bus;
    StmUartDriver d(usart2_cfg(), mock_writer, mock_reader, &bus);
    ASSERT_EQ(d.open(nullptr, default_8n1(38400)), HalStatus::OK);
    EXPECT_TRUE(d.is_open());
    EXPECT_EQ(bus.last_write_at(kUsart2Base + kRegBrr), 1667u);
    // CR1 final write must include UE + TE + RE.
    const uint32_t cr1_final = bus.last_write_at(kUsart2Base + kRegCr1);
    EXPECT_NE(cr1_final & kCr1Ue, 0u);
    EXPECT_NE(cr1_final & kCr1Te, 0u);
    EXPECT_NE(cr1_final & kCr1Re, 0u);
}

TEST(UartLifecycle, OpenWithEvenParitySetsPceClearPs)
{
    MockUartBus bus;
    StmUartDriver d(usart2_cfg(), mock_writer, mock_reader, &bus);
    SerialConfig s = default_8n1(115200);
    s.parity = Parity::EVEN;
    ASSERT_EQ(d.open(nullptr, s), HalStatus::OK);
    const uint32_t cr1 = bus.last_write_at(kUsart2Base + kRegCr1);
    EXPECT_NE(cr1 & kCr1Pce, 0u);
    EXPECT_EQ(cr1 & kCr1Ps,  0u);
}

TEST(UartLifecycle, OpenWithOddParitySetsBoth)
{
    MockUartBus bus;
    StmUartDriver d(usart2_cfg(), mock_writer, mock_reader, &bus);
    SerialConfig s = default_8n1(115200);
    s.parity = Parity::ODD;
    ASSERT_EQ(d.open(nullptr, s), HalStatus::OK);
    const uint32_t cr1 = bus.last_write_at(kUsart2Base + kRegCr1);
    EXPECT_NE(cr1 & kCr1Pce, 0u);
    EXPECT_NE(cr1 & kCr1Ps,  0u);
}

TEST(UartLifecycle, TwoStopBitsEncodedInCr2)
{
    MockUartBus bus;
    StmUartDriver d(usart2_cfg(), mock_writer, mock_reader, &bus);
    SerialConfig s = default_8n1(115200);
    s.stop_bits = StopBits::TWO;
    ASSERT_EQ(d.open(nullptr, s), HalStatus::OK);
    const uint32_t cr2 = bus.last_write_at(kUsart2Base + kRegCr2);
    EXPECT_EQ((cr2 >> kCr2StopShift) & 0x3u, 0x2u);
}

TEST(UartLifecycle, HwFlowControlNotSupported)
{
    MockUartBus bus;
    StmUartDriver d(usart2_cfg(), mock_writer, mock_reader, &bus);
    SerialConfig s = default_8n1(115200);
    s.hw_flow_control = true;
    EXPECT_EQ(d.open(nullptr, s), HalStatus::NOT_SUPPORTED);
}

TEST(UartLifecycle, NonEightBitDataRejected)
{
    MockUartBus bus;
    StmUartDriver d(usart2_cfg(), mock_writer, mock_reader, &bus);
    SerialConfig s = default_8n1(115200);
    s.data_bits = 9;
    EXPECT_EQ(d.open(nullptr, s), HalStatus::INVALID_PARAM);
}

TEST(UartLifecycle, CloseClearsCr1)
{
    MockUartBus bus;
    StmUartDriver d(usart2_cfg(), mock_writer, mock_reader, &bus);
    ASSERT_EQ(d.open(nullptr, default_8n1(38400)), HalStatus::OK);
    EXPECT_EQ(d.close(), HalStatus::OK);
    EXPECT_FALSE(d.is_open());
    EXPECT_EQ(bus.last_write_at(kUsart2Base + kRegCr1), 0u);
}

// ═══════════════════════════════════════════════════════════════════
// Write
// ═══════════════════════════════════════════════════════════════════

TEST(UartWrite, OneBytePushesToTdr)
{
    MockUartBus bus;
    StmUartDriver d(usart2_cfg(), mock_writer, mock_reader, &bus);
    ASSERT_EQ(d.open(nullptr, default_8n1(115200)), HalStatus::OK);
    bus.clear_writes();
    const uint8_t payload = 0x55;
    std::size_t w = 0;
    EXPECT_EQ(d.write(&payload, 1, &w), HalStatus::OK);
    EXPECT_EQ(w, 1u);
    ASSERT_EQ(bus.tx_data.size(), 1u);
    EXPECT_EQ(bus.tx_data[0], 0x55u);
}

TEST(UartWrite, MultiByteEmittedInOrder)
{
    MockUartBus bus;
    StmUartDriver d(usart2_cfg(), mock_writer, mock_reader, &bus);
    ASSERT_EQ(d.open(nullptr, default_8n1(115200)), HalStatus::OK);
    bus.clear_writes();
    const uint8_t payload[4] = {0x01, 0x02, 0x03, 0x04};
    std::size_t w = 0;
    EXPECT_EQ(d.write(payload, 4, &w), HalStatus::OK);
    EXPECT_EQ(w, 4u);
    ASSERT_EQ(bus.tx_data.size(), 4u);
    for (uint8_t i = 0; i < 4; ++i) {
        EXPECT_EQ(bus.tx_data[i], payload[i]);
    }
}

TEST(UartWrite, NullDataRejected)
{
    MockUartBus bus;
    StmUartDriver d(usart2_cfg(), mock_writer, mock_reader, &bus);
    ASSERT_EQ(d.open(nullptr, default_8n1(115200)), HalStatus::OK);
    std::size_t w = 0;
    EXPECT_EQ(d.write(nullptr, 1, &w), HalStatus::INVALID_PARAM);
    EXPECT_EQ(w, 0u);
}

TEST(UartWrite, BeforeOpenReturnsNotInitialised)
{
    MockUartBus bus;
    StmUartDriver d(usart2_cfg(), mock_writer, mock_reader, &bus);
    const uint8_t b = 0xAA;
    EXPECT_EQ(d.write(&b, 1, nullptr), HalStatus::NOT_INITIALIZED);
}

TEST(UartWrite, TxeStarvationTimesOut)
{
    MockUartBus bus;
    StmUartDriver d(usart2_cfg(), mock_writer, mock_reader, &bus);
    ASSERT_EQ(d.open(nullptr, default_8n1(115200)), HalStatus::OK);
    bus.tx_auto = false;
    bus.isr_queue.clear();
    const uint8_t b = 0xAA;
    EXPECT_EQ(d.write(&b, 1, nullptr), HalStatus::TIMEOUT);
    EXPECT_GE(d.counters().timeouts, 1u);
}

// ═══════════════════════════════════════════════════════════════════
// Read
// ═══════════════════════════════════════════════════════════════════

TEST(UartRead, DrainsAvailableBytes)
{
    MockUartBus bus;
    StmUartDriver d(usart2_cfg(), mock_writer, mock_reader, &bus);
    ASSERT_EQ(d.open(nullptr, default_8n1(115200)), HalStatus::OK);
    bus.prime_rx({0xAB, 0xCD, 0xEF});
    uint8_t buf[8] = {0};
    std::size_t got = 0;
    EXPECT_EQ(d.read(buf, sizeof(buf), &got), HalStatus::OK);
    EXPECT_EQ(got, 3u);
    EXPECT_EQ(buf[0], 0xAB);
    EXPECT_EQ(buf[1], 0xCD);
    EXPECT_EQ(buf[2], 0xEF);
}

TEST(UartRead, EmptyReturnsTimeout)
{
    MockUartBus bus;
    StmUartDriver d(usart2_cfg(), mock_writer, mock_reader, &bus);
    ASSERT_EQ(d.open(nullptr, default_8n1(115200)), HalStatus::OK);
    bus.tx_auto = false;
    bus.isr_queue.clear();
    uint8_t buf[1] = {0};
    std::size_t got = 0;
    EXPECT_EQ(d.read(buf, sizeof(buf), &got), HalStatus::TIMEOUT);
    EXPECT_EQ(got, 0u);
}

TEST(UartRead, OverrunReturnsOverflowAndCounts)
{
    MockUartBus bus;
    StmUartDriver d(usart2_cfg(), mock_writer, mock_reader, &bus);
    ASSERT_EQ(d.open(nullptr, default_8n1(115200)), HalStatus::OK);
    bus.tx_auto = false;
    bus.isr_queue.clear();
    bus.inject_isr(kIsrOre);
    uint8_t buf[1] = {0};
    EXPECT_EQ(d.read(buf, 1, nullptr), HalStatus::OVERFLOW_ERR);
    EXPECT_EQ(d.counters().overruns, 1u);
}

TEST(UartRead, FrameErrorReturnsBusError)
{
    MockUartBus bus;
    StmUartDriver d(usart2_cfg(), mock_writer, mock_reader, &bus);
    ASSERT_EQ(d.open(nullptr, default_8n1(115200)), HalStatus::OK);
    bus.tx_auto = false;
    bus.isr_queue.clear();
    bus.inject_isr(kIsrFe);
    uint8_t buf[1] = {0};
    EXPECT_EQ(d.read(buf, 1, nullptr), HalStatus::BUS_ERROR);
    EXPECT_EQ(d.counters().frame_errors, 1u);
}

TEST(UartRead, ParityErrorReturnsBusError)
{
    MockUartBus bus;
    StmUartDriver d(usart2_cfg(), mock_writer, mock_reader, &bus);
    ASSERT_EQ(d.open(nullptr, default_8n1(115200)), HalStatus::OK);
    bus.tx_auto = false;
    bus.isr_queue.clear();
    bus.inject_isr(kIsrPe);
    uint8_t buf[1] = {0};
    EXPECT_EQ(d.read(buf, 1, nullptr), HalStatus::BUS_ERROR);
    EXPECT_EQ(d.counters().parity_errors, 1u);
}

TEST(UartBytesAvailable, ReturnsOneOnRxneSet)
{
    MockUartBus bus;
    StmUartDriver d(usart2_cfg(), mock_writer, mock_reader, &bus);
    ASSERT_EQ(d.open(nullptr, default_8n1(115200)), HalStatus::OK);
    bus.tx_auto = false;
    bus.isr_queue.clear();
    bus.inject_isr(kIsrRxne);
    EXPECT_EQ(d.bytes_available(), 1u);
}

TEST(UartBytesAvailable, ReturnsZeroWhenIdle)
{
    MockUartBus bus;
    StmUartDriver d(usart2_cfg(), mock_writer, mock_reader, &bus);
    ASSERT_EQ(d.open(nullptr, default_8n1(115200)), HalStatus::OK);
    bus.tx_auto = false;
    bus.isr_queue.clear();
    EXPECT_EQ(d.bytes_available(), 0u);
}
