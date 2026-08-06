// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only
// embedded/platform/stm32/tests/test_i2c_driver.cpp
// @req SR-DRV-I2C-001
//
// Host-only unit tests for the STM32H7 I²C MMIO driver.  The
// MockI2cBus simulates the peripheral's state machine: every CR2
// write triggers the next ISR flag in the read/write sequence, and
// register reads/writes are recorded so tests can inspect the
// on-the-wire byte order.
//
// Test taxonomy:
//   Timing         — pure-LOGIC compute_timing for 100k / 400k / 1M
//   Lifecycle      — open / close / set_slave preconditions
//   ReadRegister   — 1-byte and N-byte sequences
//   WriteRegister  — 0-byte (command) and N-byte sequences
//   Errors         — NACK / BERR / ARLO surface as HalStatus
//   Counters       — read/write counts, error counts

#include <gtest/gtest.h>

#include "jihad/platform/stm32/i2c_driver.hpp"

#include <cstdint>
#include <deque>
#include <unordered_map>
#include <vector>

using namespace jihad::platform::stm32::i2c;
using jihad::hal::HalStatus;

namespace {

constexpr uint32_t kI2c1Base = kI2c1BaseH7;
constexpr uint32_t kI2cClk   = 64'000'000u;

// ─────────────────────────────────────────────────────────────────────
// MockI2cBus — stateful peripheral simulator.
//
//   * Every write is captured into `writes`.
//   * Reads of ISR return a flag from a programmed FIFO; the FIFO is
//     auto-populated by the mock based on CR2 transitions and TXDR
//     writes (happy-path).  Tests that need a specific ISR sequence
//     (NACK, BERR, ARLO) call `inject_isr_flag()` to override.
//   * Reads of RXDR return bytes from `rx_data`.
// ─────────────────────────────────────────────────────────────────────

struct WriteEvent {
    uint32_t addr;
    uint32_t value;
};

struct MockI2cBus {
    std::vector<WriteEvent>                writes;
    std::deque<uint32_t>                   isr_queue;
    std::deque<uint8_t>                    rx_data;
    std::vector<uint8_t>                   tx_data;
    std::unordered_map<uint32_t, uint32_t> mem;
    uint32_t                               last_cr2 {0};
    bool                                   in_read_phase {false};
    std::size_t                            tx_remaining  {0};
    std::size_t                            rx_remaining  {0};
    bool                                   read_after_tc {false};
    // When false, mock_writer skips the auto-population of
    // `isr_queue` on CR2.START / TXDR writes. Tests that need
    // `wait_isr` to actually time out (no flag ever appears) set
    // this to false BEFORE invoking the driver call. Default true
    // preserves the happy-path behaviour of all pre-existing tests.
    bool                                   auto_populate {true};

    void prime_rx(std::initializer_list<uint8_t> data)
    {
        for (auto b : data) rx_data.push_back(b);
    }
    void inject_isr_flag(uint32_t flag) { isr_queue.push_back(flag); }
    void clear_writes() { writes.clear(); tx_data.clear(); }

    unsigned count_writes_at(uint32_t addr) const
    {
        unsigned n = 0;
        for (const auto& w : writes) if (w.addr == addr) ++n;
        return n;
    }

    uint32_t last_write_at(uint32_t addr) const
    {
        for (auto it = writes.rbegin(); it != writes.rend(); ++it) {
            if (it->addr == addr) return it->value;
        }
        return 0u;
    }
};

void mock_writer(uint32_t addr, uint32_t value, void* user)
{
    auto* bus = static_cast<MockI2cBus*>(user);
    bus->writes.push_back({addr, value});
    bus->mem[addr] = value;

    const uint32_t base = kI2c1Base;
    if (addr == base + kRegCr2) {
        bus->last_cr2 = value;
        if (value & kCr2Start) {
            const std::size_t nbytes =
                (value >> kCr2NbytesShift) & 0xFFu;
            const bool is_read = (value & kCr2RdWrn) != 0u;
            if (is_read) {
                bus->in_read_phase = true;
                bus->rx_remaining  = nbytes;
                if (bus->auto_populate) {
                    // First RXNE will pop on the wait_isr poll.
                    bus->isr_queue.push_back(kIsrRxne);
                }
            } else {
                bus->in_read_phase = false;
                bus->tx_remaining  = nbytes;
                if (bus->auto_populate) {
                    // Driver will need TXIS for the first byte to clock out.
                    bus->isr_queue.push_back(kIsrTxis);
                    if (nbytes == 0u) {
                        // No bytes to send — STOPF lands directly.
                        bus->isr_queue.push_back(kIsrStopf);
                    }
                }
            }
        }
    } else if (addr == base + kRegTxdr) {
        bus->tx_data.push_back(static_cast<uint8_t>(value & 0xFFu));
        if (bus->tx_remaining > 0u) --bus->tx_remaining;
        if (!bus->auto_populate) return;
        if (bus->tx_remaining > 0u) {
            // Another byte to clock out → next TXIS.
            bus->isr_queue.push_back(kIsrTxis);
        } else {
            // Last byte sent — what comes next depends on whether
            // AUTOEND was set.  If yes → STOPF; if no (register-write
            // phase of a read transaction) → TC.
            if (bus->last_cr2 & kCr2Autoend) {
                bus->isr_queue.push_back(kIsrStopf);
            } else {
                bus->isr_queue.push_back(kIsrTc);
            }
        }
    }
}

uint32_t mock_reader(uint32_t addr, void* user)
{
    auto* bus = static_cast<MockI2cBus*>(user);
    const uint32_t base = kI2c1Base;
    if (addr == base + kRegIsr) {
        if (bus->isr_queue.empty()) return 0u;
        const uint32_t f = bus->isr_queue.front();
        bus->isr_queue.pop_front();
        return f;
    }
    if (addr == base + kRegRxdr) {
        if (bus->rx_data.empty()) return 0u;
        const uint8_t b = bus->rx_data.front();
        bus->rx_data.pop_front();
        if (bus->rx_remaining > 0u) --bus->rx_remaining;
        if (bus->rx_remaining > 0u) {
            bus->isr_queue.push_back(kIsrRxne);
        } else {
            // Last byte read → STOPF (AUTOEND was set on the read).
            bus->isr_queue.push_back(kIsrStopf);
        }
        return static_cast<uint32_t>(b);
    }
    auto it = bus->mem.find(addr);
    return (it == bus->mem.end()) ? 0u : it->second;
}

DriverConfig i2c1_cfg()
{
    DriverConfig c{};
    c.peripheral_base = kI2c1Base;
    c.i2c_clk_hz      = kI2cClk;
    return c;
}

}  // namespace

// ═════════════════════════════════════════════════════════════════════
// LOGIC — compute_timing
// ═════════════════════════════════════════════════════════════════════

TEST(I2cTiming, StandardModeFitsIn8bitCounts)
{
    Timing t{};
    TimingConfig cfg{kI2cClk, 100'000u};
    EXPECT_EQ(compute_timing(cfg, &t), TimingError::Ok);
    EXPECT_LE(t.scl_l, 0xFFu);
    EXPECT_LE(t.scl_h, 0xFFu);
    EXPECT_LE(t.presc, 0x0Fu);
    // Realised SCL must land within ±5 % of the request.
    EXPECT_NEAR(static_cast<double>(t.actual_scl_hz), 100'000.0,
                100'000.0 * 0.05);
}

TEST(I2cTiming, FastModeFitsIn8bitCounts)
{
    Timing t{};
    TimingConfig cfg{kI2cClk, 400'000u};
    EXPECT_EQ(compute_timing(cfg, &t), TimingError::Ok);
    EXPECT_LE(t.scl_l, 0xFFu);
    EXPECT_LE(t.scl_h, 0xFFu);
    EXPECT_NEAR(static_cast<double>(t.actual_scl_hz), 400'000.0,
                400'000.0 * 0.05);
}

TEST(I2cTiming, FastModePlusFitsIn8bitCounts)
{
    Timing t{};
    TimingConfig cfg{kI2cClk, 1'000'000u};
    EXPECT_EQ(compute_timing(cfg, &t), TimingError::Ok);
    EXPECT_LE(t.scl_l, 0xFFu);
    EXPECT_LE(t.scl_h, 0xFFu);
    // FM+ uses 1:1 SCLL:SCLH split.
    EXPECT_LE(std::abs(static_cast<int>(t.scl_l) - static_cast<int>(t.scl_h)),
              1);
}

TEST(I2cTiming, ZeroClockOrZeroSclRejected)
{
    Timing t{};
    EXPECT_EQ(compute_timing({0u, 100'000u}, &t),
              TimingError::InvalidConfig);
    EXPECT_EQ(compute_timing({kI2cClk, 0u}, &t),
              TimingError::InvalidConfig);
}

TEST(I2cTiming, OutOfRangeSclRejected)
{
    Timing t{};
    EXPECT_EQ(compute_timing({kI2cClk, 5'000'000u}, &t),
              TimingError::UnsupportedFreq);
}

TEST(I2cTiming, RegisterEncodingPlacesFieldsCorrectly)
{
    Timing t{};
    t.presc   = 0x1;
    t.scl_l   = 0xC7;
    t.scl_h   = 0xC3;
    t.sda_del = 0x2;
    t.scl_del = 0x4;
    const uint32_t r = timingr_register_value(t);
    EXPECT_EQ((r >> kTimingrSclLShift)  & 0xFFu, 0xC7u);
    EXPECT_EQ((r >> kTimingrSclHShift)  & 0xFFu, 0xC3u);
    EXPECT_EQ((r >> kTimingrSdaDelShift)& 0x0Fu, 0x2u);
    EXPECT_EQ((r >> kTimingrSclDelShift)& 0x0Fu, 0x4u);
    EXPECT_EQ((r >> kTimingrPrescShift) & 0x0Fu, 0x1u);
}

// ═════════════════════════════════════════════════════════════════════
// Lifecycle
// ═════════════════════════════════════════════════════════════════════

TEST(I2cLifecycle, NameMatchesSpec)
{
    MockI2cBus bus;
    StmI2cDriver d(i2c1_cfg(), mock_writer, mock_reader, &bus);
    EXPECT_STREQ(d.name(), "stm32h7-i2c");
}

TEST(I2cLifecycle, OpenAt400kbpsProgramsTimingr)
{
    MockI2cBus bus;
    StmI2cDriver d(i2c1_cfg(), mock_writer, mock_reader, &bus);
    EXPECT_EQ(d.open(nullptr, 400'000u), HalStatus::OK);
    EXPECT_TRUE(d.is_open());
    EXPECT_NE(bus.last_write_at(kI2c1Base + kRegTimingr), 0u);
    // PE bit must be the last CR1 value written so the slave sees a
    // clean SCL line after configuration.
    EXPECT_EQ(bus.last_write_at(kI2c1Base + kRegCr1), kCr1Pe);
}

TEST(I2cLifecycle, OpenWithBadFreqRejected)
{
    MockI2cBus bus;
    StmI2cDriver d(i2c1_cfg(), mock_writer, mock_reader, &bus);
    EXPECT_EQ(d.open(nullptr, 5'000'000u), HalStatus::INVALID_PARAM);
    EXPECT_FALSE(d.is_open());
}

TEST(I2cLifecycle, CloseClearsPe)
{
    MockI2cBus bus;
    StmI2cDriver d(i2c1_cfg(), mock_writer, mock_reader, &bus);
    ASSERT_EQ(d.open(nullptr, 400'000u), HalStatus::OK);
    EXPECT_EQ(d.close(), HalStatus::OK);
    EXPECT_FALSE(d.is_open());
    EXPECT_EQ(bus.last_write_at(kI2c1Base + kRegCr1), 0u);
}

TEST(I2cLifecycle, SetSlaveRejectsZeroAndAbove7Bit)
{
    MockI2cBus bus;
    StmI2cDriver d(i2c1_cfg(), mock_writer, mock_reader, &bus);
    EXPECT_EQ(d.set_slave(0),     HalStatus::INVALID_PARAM);
    EXPECT_EQ(d.set_slave(0x80),  HalStatus::INVALID_PARAM);
    EXPECT_EQ(d.set_slave(0x40),  HalStatus::OK);
    EXPECT_EQ(d.slave_addr(),     0x40u);
}

TEST(I2cLifecycle, ReadBeforeOpenReturnsNotInitialised)
{
    MockI2cBus bus;
    StmI2cDriver d(i2c1_cfg(), mock_writer, mock_reader, &bus);
    uint8_t buf[1] = {0};
    EXPECT_EQ(d.read_register(0x00, buf, 1), HalStatus::NOT_INITIALIZED);
}

// ═════════════════════════════════════════════════════════════════════
// ReadRegister
// ═════════════════════════════════════════════════════════════════════

TEST(I2cRead, RegisterReadEmitsTwoStartConditions)
{
    MockI2cBus bus;
    StmI2cDriver d(i2c1_cfg(), mock_writer, mock_reader, &bus);
    ASSERT_EQ(d.open(nullptr, 400'000u), HalStatus::OK);
    ASSERT_EQ(d.set_slave(0x40), HalStatus::OK);
    bus.prime_rx({0xAB});
    bus.clear_writes();

    uint8_t buf[1] = {0};
    ASSERT_EQ(d.read_register(0x05, buf, 1), HalStatus::OK);
    EXPECT_EQ(buf[0], 0xABu);

    // Two CR2 writes with START bit set: phase 1 (write reg) + phase 2 (read).
    unsigned starts = 0;
    for (const auto& w : bus.writes) {
        if (w.addr == kI2c1Base + kRegCr2 && (w.value & kCr2Start)) ++starts;
    }
    EXPECT_EQ(starts, 2u);
}

TEST(I2cRead, RegisterByteIsTransmittedFirst)
{
    MockI2cBus bus;
    StmI2cDriver d(i2c1_cfg(), mock_writer, mock_reader, &bus);
    ASSERT_EQ(d.open(nullptr, 400'000u), HalStatus::OK);
    ASSERT_EQ(d.set_slave(0x40), HalStatus::OK);
    bus.prime_rx({0xDE, 0xAD});
    bus.clear_writes();

    uint8_t buf[2] = {0, 0};
    ASSERT_EQ(d.read_register(0x12, buf, 2), HalStatus::OK);
    ASSERT_FALSE(bus.tx_data.empty());
    EXPECT_EQ(bus.tx_data[0], 0x12u);   // register byte
    EXPECT_EQ(buf[0], 0xDEu);
    EXPECT_EQ(buf[1], 0xADu);
}

TEST(I2cRead, MultiByteReadDrainsRxdrInOrder)
{
    MockI2cBus bus;
    StmI2cDriver d(i2c1_cfg(), mock_writer, mock_reader, &bus);
    ASSERT_EQ(d.open(nullptr, 400'000u), HalStatus::OK);
    ASSERT_EQ(d.set_slave(0x40), HalStatus::OK);
    bus.prime_rx({1, 2, 3, 4, 5, 6, 7, 8});

    uint8_t buf[8] = {0};
    ASSERT_EQ(d.read_register(0x00, buf, 8), HalStatus::OK);
    for (uint8_t i = 0; i < 8; ++i) {
        EXPECT_EQ(buf[i], i + 1);
    }
}

TEST(I2cRead, NullBufRejected)
{
    MockI2cBus bus;
    StmI2cDriver d(i2c1_cfg(), mock_writer, mock_reader, &bus);
    ASSERT_EQ(d.open(nullptr, 400'000u), HalStatus::OK);
    ASSERT_EQ(d.set_slave(0x40), HalStatus::OK);
    EXPECT_EQ(d.read_register(0x00, nullptr, 1), HalStatus::INVALID_PARAM);
}

// ═════════════════════════════════════════════════════════════════════
// WriteRegister
// ═════════════════════════════════════════════════════════════════════

TEST(I2cWrite, RegisterWriteOneByteEmitsTwoTxBytes)
{
    MockI2cBus bus;
    StmI2cDriver d(i2c1_cfg(), mock_writer, mock_reader, &bus);
    ASSERT_EQ(d.open(nullptr, 400'000u), HalStatus::OK);
    ASSERT_EQ(d.set_slave(0x42), HalStatus::OK);
    bus.clear_writes();

    const uint8_t payload = 0xC3;
    ASSERT_EQ(d.write_register(0x09, &payload, 1), HalStatus::OK);
    ASSERT_EQ(bus.tx_data.size(), 2u);
    EXPECT_EQ(bus.tx_data[0], 0x09u);   // register
    EXPECT_EQ(bus.tx_data[1], 0xC3u);   // payload
}

TEST(I2cWrite, ZeroLengthIsCommandRegister)
{
    MockI2cBus bus;
    StmI2cDriver d(i2c1_cfg(), mock_writer, mock_reader, &bus);
    ASSERT_EQ(d.open(nullptr, 400'000u), HalStatus::OK);
    ASSERT_EQ(d.set_slave(0x42), HalStatus::OK);
    bus.clear_writes();

    ASSERT_EQ(d.write_register(0x05, nullptr, 0), HalStatus::OK);
    ASSERT_EQ(bus.tx_data.size(), 1u);
    EXPECT_EQ(bus.tx_data[0], 0x05u);
}

TEST(I2cWrite, MultiBytePayloadFollowsRegister)
{
    MockI2cBus bus;
    StmI2cDriver d(i2c1_cfg(), mock_writer, mock_reader, &bus);
    ASSERT_EQ(d.open(nullptr, 400'000u), HalStatus::OK);
    ASSERT_EQ(d.set_slave(0x42), HalStatus::OK);
    bus.clear_writes();

    const uint8_t payload[3] = {0xAA, 0xBB, 0xCC};
    ASSERT_EQ(d.write_register(0x10, payload, 3), HalStatus::OK);
    ASSERT_EQ(bus.tx_data.size(), 4u);
    EXPECT_EQ(bus.tx_data[0], 0x10u);
    EXPECT_EQ(bus.tx_data[1], 0xAAu);
    EXPECT_EQ(bus.tx_data[2], 0xBBu);
    EXPECT_EQ(bus.tx_data[3], 0xCCu);
}

TEST(I2cWrite, NullBufWithLenRejected)
{
    MockI2cBus bus;
    StmI2cDriver d(i2c1_cfg(), mock_writer, mock_reader, &bus);
    ASSERT_EQ(d.open(nullptr, 400'000u), HalStatus::OK);
    ASSERT_EQ(d.set_slave(0x42), HalStatus::OK);
    EXPECT_EQ(d.write_register(0x10, nullptr, 1), HalStatus::INVALID_PARAM);
}

TEST(I2cWrite, OversizedLenRejected)
{
    MockI2cBus bus;
    StmI2cDriver d(i2c1_cfg(), mock_writer, mock_reader, &bus);
    ASSERT_EQ(d.open(nullptr, 400'000u), HalStatus::OK);
    ASSERT_EQ(d.set_slave(0x42), HalStatus::OK);
    uint8_t big_buf[1] = {0};
    EXPECT_EQ(d.write_register(0x00, big_buf, kMaxTransferBytes + 1u),
              HalStatus::INVALID_PARAM);
}

// ═════════════════════════════════════════════════════════════════════
// Errors
// ═════════════════════════════════════════════════════════════════════

TEST(I2cErrors, NackReturnsDeviceAbsent)
{
    MockI2cBus bus;
    StmI2cDriver d(i2c1_cfg(), mock_writer, mock_reader, &bus);
    ASSERT_EQ(d.open(nullptr, 400'000u), HalStatus::OK);
    ASSERT_EQ(d.set_slave(0x77), HalStatus::OK);
    // Override the auto-populated TXIS with NACKF on the very first poll.
    bus.isr_queue.clear();
    bus.inject_isr_flag(kIsrNackf);

    uint8_t buf[1] = {0};
    EXPECT_EQ(d.read_register(0x00, buf, 1), HalStatus::DEVICE_ABSENT);
    EXPECT_EQ(d.counters().nacks, 1u);
    EXPECT_EQ(d.counters().recoveries, 1u);
    EXPECT_EQ(bus.last_write_at(kI2c1Base + kRegCr1), kCr1Pe);
    EXPECT_NE(bus.last_write_at(kI2c1Base + kRegTimingr), 0u);
}

TEST(I2cErrors, BusErrorReturnsBusError)
{
    MockI2cBus bus;
    StmI2cDriver d(i2c1_cfg(), mock_writer, mock_reader, &bus);
    ASSERT_EQ(d.open(nullptr, 400'000u), HalStatus::OK);
    ASSERT_EQ(d.set_slave(0x40), HalStatus::OK);
    bus.isr_queue.clear();
    bus.inject_isr_flag(kIsrBerr);

    const uint8_t payload = 0x55;
    EXPECT_EQ(d.write_register(0x00, &payload, 1), HalStatus::BUS_ERROR);
    EXPECT_EQ(d.counters().bus_errors, 1u);
    EXPECT_EQ(d.counters().recoveries, 1u);
    EXPECT_EQ(bus.last_write_at(kI2c1Base + kRegCr1), kCr1Pe);
}

TEST(I2cErrors, ArbitrationLossReturnsBusy)
{
    MockI2cBus bus;
    StmI2cDriver d(i2c1_cfg(), mock_writer, mock_reader, &bus);
    ASSERT_EQ(d.open(nullptr, 400'000u), HalStatus::OK);
    ASSERT_EQ(d.set_slave(0x40), HalStatus::OK);
    bus.isr_queue.clear();
    bus.inject_isr_flag(kIsrArlo);

    uint8_t buf[1] = {0};
    EXPECT_EQ(d.read_register(0x00, buf, 1), HalStatus::BUSY);
    EXPECT_EQ(d.counters().arbitration_lost, 1u);
    EXPECT_EQ(d.counters().recoveries, 1u);
}

TEST(I2cErrors, EmptyIsrQueueTimesOut)
{
    MockI2cBus bus;
    StmI2cDriver d(i2c1_cfg(), mock_writer, mock_reader, &bus);
    ASSERT_EQ(d.open(nullptr, 400'000u), HalStatus::OK);
    ASSERT_EQ(d.set_slave(0x40), HalStatus::OK);
    // Disable the mock's auto-populate behaviour BEFORE the driver
    // call so wait_isr never sees a flag and spins until the poll cap.
    bus.auto_populate = false;
    bus.isr_queue.clear();
    const uint8_t p = 0;
    EXPECT_EQ(d.write_register(0x00, &p, 1), HalStatus::TIMEOUT);
    EXPECT_GE(d.counters().timeouts, 1u);
    EXPECT_EQ(d.counters().recoveries, 1u);
    EXPECT_EQ(bus.last_write_at(kI2c1Base + kRegCr1), kCr1Pe);
}

// ═════════════════════════════════════════════════════════════════════
// Counters
// ═════════════════════════════════════════════════════════════════════

TEST(I2cCounters, OpenAndReadCountsTrackOps)
{
    MockI2cBus bus;
    StmI2cDriver d(i2c1_cfg(), mock_writer, mock_reader, &bus);
    ASSERT_EQ(d.open(nullptr, 400'000u), HalStatus::OK);
    ASSERT_EQ(d.set_slave(0x40), HalStatus::OK);

    bus.prime_rx({0x01, 0x02});
    uint8_t buf[2] = {0};
    ASSERT_EQ(d.read_register(0x00, buf, 2), HalStatus::OK);
    EXPECT_EQ(d.counters().reads, 1u);

    const uint8_t payload = 0x77;
    ASSERT_EQ(d.write_register(0x10, &payload, 1), HalStatus::OK);
    EXPECT_EQ(d.counters().writes, 1u);
    EXPECT_EQ(d.counters().opens,  1u);
}
