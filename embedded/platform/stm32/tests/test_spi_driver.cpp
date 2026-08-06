// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only
// embedded/platform/stm32/tests/test_spi_driver.cpp
// @req SR-DRV-SPI-001
//
// Host-only unit tests for the STM32H7 SPI MMIO driver.  MockSpiBus
// auto-populates the SR flags so the driver's wait_flag loops see
// (TXP → RXP → EOT) for each frame; tests can override via
// `inject_sr_flag()` to exercise OVR / UDR / TIMEOUT paths.

#include <gtest/gtest.h>

#include "jihad/platform/stm32/spi_driver.hpp"

#include <cstdint>
#include <deque>
#include <unordered_map>
#include <vector>

using namespace jihad::platform::stm32::spi;
using jihad::hal::HalStatus;
using jihad::hal::SpiMode;

namespace {

constexpr uint32_t kSpi1Base = kSpi1BaseH7;
constexpr uint32_t kKernelHz = 100'000'000u;

struct WriteEvent { uint32_t addr; uint32_t value; };
struct FrameWriteEvent { uint32_t addr; uint32_t value; uint8_t width_bits; };

struct MockSpiBus {
    std::vector<WriteEvent>                writes;
    std::deque<uint32_t>                   sr_queue;
    std::deque<uint32_t>                   rxdr_queue;
    std::vector<uint32_t>                  txdr_history;
    std::vector<FrameWriteEvent>           frame_writes;
    std::vector<uint8_t>                   frame_read_widths;
    std::vector<bool>                      cs_history;
    std::unordered_map<uint32_t, uint32_t> mem;
    bool                                   suppress_auto_sr {false};
    std::size_t                            frames_remaining {0};
    bool                                   in_transfer {false};

    void clear_writes() {
        writes.clear();
        txdr_history.clear();
        frame_writes.clear();
        frame_read_widths.clear();
        cs_history.clear();
    }
    void inject_sr_flag(uint32_t flag) { sr_queue.push_back(flag); }
    void prime_rx(std::initializer_list<uint32_t> words) {
        for (auto w : words) rxdr_queue.push_back(w);
    }
    unsigned count_writes_at(uint32_t addr) const {
        unsigned n = 0;
        for (const auto& w : writes) if (w.addr == addr) ++n;
        return n;
    }
    uint32_t last_write_at(uint32_t addr) const {
        for (auto it = writes.rbegin(); it != writes.rend(); ++it) {
            if (it->addr == addr) return it->value;
        }
        return 0u;
    }
};

void mock_writer(uint32_t addr, uint32_t value, void* user)
{
    auto* bus = static_cast<MockSpiBus*>(user);
    bus->writes.push_back({addr, value});
    bus->mem[addr] = value;
    const uint32_t base = kSpi1Base;
    if (addr == base + kRegCr2) {
        bus->frames_remaining = value & kCr2TsizeMask;
    } else if (addr == base + kRegCr1 && (value & kCr1Cstart)) {
        bus->in_transfer = true;
        if (!bus->suppress_auto_sr) {
            bus->sr_queue.push_back(kSrTxp);
        }
    } else if (addr == base + kRegTxdr) {
        bus->txdr_history.push_back(value);
        if (bus->in_transfer && !bus->suppress_auto_sr) {
            bus->sr_queue.push_back(kSrRxp);
        }
    } else if (addr == base + kRegIfcr) {
        // Acknowledged by host model; no state change required for tests.
    }
}

uint32_t mock_reader(uint32_t addr, void* user)
{
    auto* bus = static_cast<MockSpiBus*>(user);
    const uint32_t base = kSpi1Base;
    if (addr == base + kRegSr) {
        if (bus->sr_queue.empty()) return 0u;
        const uint32_t f = bus->sr_queue.front();
        bus->sr_queue.pop_front();
        return f;
    }
    if (addr == base + kRegRxdr) {
        uint32_t v = 0;
        if (!bus->rxdr_queue.empty()) {
            v = bus->rxdr_queue.front();
            bus->rxdr_queue.pop_front();
        }
        if (!bus->suppress_auto_sr) {
            if (bus->frames_remaining > 0u) {
                --bus->frames_remaining;
                if (bus->frames_remaining > 0u) {
                    bus->sr_queue.push_back(kSrTxp);
                } else {
                    bus->sr_queue.push_back(kSrEot);
                    bus->in_transfer = false;
                }
            }
        }
        return v;
    }
    auto it = bus->mem.find(addr);
    return (it == bus->mem.end()) ? 0u : it->second;
}

void mock_frame_writer(uint32_t addr, uint32_t value, uint8_t width_bits,
                       void* user)
{
    auto* bus = static_cast<MockSpiBus*>(user);
    bus->frame_writes.push_back({addr, value, width_bits});
    mock_writer(addr, value, user);
}

uint32_t mock_frame_reader(uint32_t addr, uint8_t width_bits, void* user)
{
    auto* bus = static_cast<MockSpiBus*>(user);
    bus->frame_read_widths.push_back(width_bits);
    return mock_reader(addr, user);
}

void mock_cs(bool asserted, void* user)
{
    auto* bus = static_cast<MockSpiBus*>(user);
    bus->cs_history.push_back(asserted);
}

DriverConfig spi1_cfg(MockSpiBus* bus)
{
    DriverConfig c{};
    c.peripheral_base = kSpi1Base;
    c.kernel_clk_hz   = kKernelHz;
    c.cs_toggle       = mock_cs;
    c.cs_user         = bus;
    return c;
}

}  // namespace

// ═══════════════════════════════════════════════════════════════════
// LOGIC — compute_baudrate
// ═══════════════════════════════════════════════════════════════════

TEST(SpiBaud, OneMhzAt100MhzPicksDivisor128)
{
    BaudResult r{};
    ASSERT_TRUE(compute_baudrate(kKernelHz, 1'000'000u, &r));
    // 100 MHz / 128 ≈ 781 kHz ≤ 1 MHz; 100 MHz / 64 ≈ 1.56 MHz > 1 MHz.
    EXPECT_EQ(r.divisor, 128u);
    EXPECT_EQ(r.mbr, 6u);
    EXPECT_LE(r.actual_hz, 1'000'000u);
}

TEST(SpiBaud, TenMhzAt100MhzPicksDivisor16)
{
    BaudResult r{};
    ASSERT_TRUE(compute_baudrate(kKernelHz, 10'000'000u, &r));
    // 100 / 16 = 6.25 MHz, 100 / 8 = 12.5 MHz too fast.
    EXPECT_EQ(r.divisor, 16u);
    EXPECT_EQ(r.mbr, 3u);
}

TEST(SpiBaud, ImpossibleTargetClampsAtDivisor256)
{
    BaudResult r{};
    ASSERT_TRUE(compute_baudrate(kKernelHz, 100u, &r));   // 100 Hz target
    EXPECT_EQ(r.divisor, 256u);
    EXPECT_EQ(r.mbr, 7u);
}

TEST(SpiBaud, ZeroInputsRejected)
{
    BaudResult r{};
    EXPECT_FALSE(compute_baudrate(0, 1'000'000u, &r));
    EXPECT_FALSE(compute_baudrate(kKernelHz, 0, &r));
}

// ═══════════════════════════════════════════════════════════════════
// Lifecycle
// ═══════════════════════════════════════════════════════════════════

TEST(SpiLifecycle, NameMatchesSpec)
{
    MockSpiBus bus;
    StmSpiDriver d(spi1_cfg(&bus), mock_writer, mock_reader, &bus);
    EXPECT_STREQ(d.name(), "stm32h7-spi");
}

TEST(SpiLifecycle, OpenAt10MhzMode3ProgramsCfg1AndCfg2)
{
    MockSpiBus bus;
    StmSpiDriver d(spi1_cfg(&bus), mock_writer, mock_reader, &bus);
    ASSERT_EQ(d.open(nullptr, SpiMode::MODE_3, 10'000'000u, 8u),
              HalStatus::OK);
    EXPECT_TRUE(d.is_open());

    const uint32_t cfg1 = bus.last_write_at(kSpi1Base + kRegCfg1);
    EXPECT_EQ((cfg1 >> kCfg1MbrShift) & 0x7u, 3u);   // ÷16
    EXPECT_EQ((cfg1 >> kCfg1DsizeShift) & 0x1Fu, 7u); // 8-bit → DSIZE=7

    const uint32_t cfg2 = bus.last_write_at(kSpi1Base + kRegCfg2);
    EXPECT_NE(cfg2 & kCfg2Master, 0u);
    EXPECT_NE(cfg2 & kCfg2Cpol,   0u);
    EXPECT_NE(cfg2 & kCfg2Cpha,   0u);
    EXPECT_NE(cfg2 & kCfg2Ssm,    0u);
    EXPECT_NE(cfg2 & kCfg2Afcntr, 0u);
}

TEST(SpiLifecycle, SoftwareNssIsHighBeforeMasterModeIsSelected)
{
    MockSpiBus bus;
    StmSpiDriver d(spi1_cfg(&bus), mock_writer, mock_reader, &bus);
    ASSERT_EQ(d.open(nullptr, SpiMode::MODE_0, 1'000'000u, 8u),
              HalStatus::OK);

    std::size_t ssi_index = bus.writes.size();
    std::size_t master_index = bus.writes.size();
    for (std::size_t i = 0; i < bus.writes.size(); ++i) {
        const auto &write = bus.writes[i];
        if (write.addr == kSpi1Base + kRegCr1 &&
            write.value == kCr1Ssi && ssi_index == bus.writes.size()) {
            ssi_index = i;
        }
        if (write.addr == kSpi1Base + kRegCfg2 &&
            (write.value & kCfg2Master) != 0U) {
            master_index = i;
        }
    }
    ASSERT_LT(ssi_index, bus.writes.size());
    ASSERT_LT(master_index, bus.writes.size());
    EXPECT_LT(ssi_index, master_index);
}

TEST(SpiLifecycle, OpenAtMode0ProgramsCpolCphaZero)
{
    MockSpiBus bus;
    StmSpiDriver d(spi1_cfg(&bus), mock_writer, mock_reader, &bus);
    ASSERT_EQ(d.open(nullptr, SpiMode::MODE_0, 1'000'000u, 8u),
              HalStatus::OK);
    const uint32_t cfg2 = bus.last_write_at(kSpi1Base + kRegCfg2);
    EXPECT_EQ(cfg2 & (kCfg2Cpol | kCfg2Cpha), 0u);
}

TEST(SpiLifecycle, OpenWith16BitWordSetsDsize15)
{
    MockSpiBus bus;
    StmSpiDriver d(spi1_cfg(&bus), mock_writer, mock_reader, &bus);
    ASSERT_EQ(d.open(nullptr, SpiMode::MODE_3, 5'000'000u, 16u),
              HalStatus::OK);
    EXPECT_EQ(d.bits_per_word(), 16u);
    const uint32_t cfg1 = bus.last_write_at(kSpi1Base + kRegCfg1);
    EXPECT_EQ((cfg1 >> kCfg1DsizeShift) & 0x1Fu, 15u);
}

TEST(SpiLifecycle, OpenWithBadBitsRejected)
{
    MockSpiBus bus;
    StmSpiDriver d(spi1_cfg(&bus), mock_writer, mock_reader, &bus);
    EXPECT_EQ(d.open(nullptr, SpiMode::MODE_0, 1'000'000u, 4u),
              HalStatus::INVALID_PARAM);
    EXPECT_FALSE(d.is_open());
}

TEST(SpiLifecycle, CloseClearsSpe)
{
    MockSpiBus bus;
    StmSpiDriver d(spi1_cfg(&bus), mock_writer, mock_reader, &bus);
    ASSERT_EQ(d.open(nullptr, SpiMode::MODE_0, 1'000'000u, 8u),
              HalStatus::OK);
    EXPECT_EQ(d.close(), HalStatus::OK);
    EXPECT_FALSE(d.is_open());
    EXPECT_EQ(bus.last_write_at(kSpi1Base + kRegCr1), 0u);
}

TEST(SpiLifecycle, TransferBeforeOpenReturnsNotInitialised)
{
    MockSpiBus bus;
    StmSpiDriver d(spi1_cfg(&bus), mock_writer, mock_reader, &bus);
    uint8_t tx[1] = {0};
    EXPECT_EQ(d.transfer(tx, nullptr, 1), HalStatus::NOT_INITIALIZED);
}

// ═══════════════════════════════════════════════════════════════════
// CS callback
// ═══════════════════════════════════════════════════════════════════

TEST(SpiCs, AssertAndReleaseInvokeBspCallback)
{
    MockSpiBus bus;
    StmSpiDriver d(spi1_cfg(&bus), mock_writer, mock_reader, &bus);
    ASSERT_EQ(d.open(nullptr, SpiMode::MODE_0, 1'000'000u, 8u),
              HalStatus::OK);
    bus.cs_history.clear();
    EXPECT_EQ(d.assert_cs(),  HalStatus::OK);
    EXPECT_EQ(d.release_cs(), HalStatus::OK);
    ASSERT_EQ(bus.cs_history.size(), 2u);
    EXPECT_TRUE(bus.cs_history[0]);
    EXPECT_FALSE(bus.cs_history[1]);
    EXPECT_EQ(d.counters().cs_asserts,  1u);
    EXPECT_EQ(d.counters().cs_releases, 1u);
}

TEST(SpiCs, NoCallbackFailsLoud)
{
    MockSpiBus bus;
    DriverConfig cfg = spi1_cfg(&bus);
    cfg.cs_toggle = nullptr;
    cfg.cs_user   = nullptr;
    StmSpiDriver d(cfg, mock_writer, mock_reader, &bus);
    ASSERT_EQ(d.open(nullptr, SpiMode::MODE_0, 1'000'000u, 8u),
              HalStatus::OK);
    EXPECT_EQ(d.assert_cs(),  HalStatus::NOT_SUPPORTED);
    EXPECT_EQ(d.release_cs(), HalStatus::NOT_SUPPORTED);
    EXPECT_EQ(d.counters().cs_asserts, 0u);
    EXPECT_EQ(d.counters().cs_releases, 0u);
}

// ═══════════════════════════════════════════════════════════════════
// Transfer (8-bit)
// ═══════════════════════════════════════════════════════════════════

TEST(SpiTransfer, OneBytePushesTxAndPullsRx)
{
    MockSpiBus bus;
    StmSpiDriver d(spi1_cfg(&bus), mock_writer, mock_reader, &bus);
    ASSERT_EQ(d.open(nullptr, SpiMode::MODE_0, 1'000'000u, 8u),
              HalStatus::OK);
    bus.prime_rx({0x55});
    bus.clear_writes();

    const uint8_t tx[1] = {0xAB};
    uint8_t rx[1] = {0};
    ASSERT_EQ(d.transfer(tx, rx, 1), HalStatus::OK);
    EXPECT_EQ(rx[0], 0x55u);
    ASSERT_EQ(bus.txdr_history.size(), 1u);
    EXPECT_EQ(bus.txdr_history[0] & 0xFFu, 0xABu);
}

TEST(SpiTransfer, ProgramsTsizeWhileSpeIsDisabledBeforeEnabling)
{
    MockSpiBus bus;
    StmSpiDriver d(spi1_cfg(&bus), mock_writer, mock_reader, &bus);
    ASSERT_EQ(d.open(nullptr, SpiMode::MODE_0, 1'000'000u, 8u),
              HalStatus::OK);
    bus.prime_rx({0x55});
    bus.clear_writes();

    const uint8_t tx[1] = {0xAB};
    ASSERT_EQ(d.transfer(tx, nullptr, 1), HalStatus::OK);

    std::size_t disable_index = bus.writes.size();
    std::size_t tsize_index = bus.writes.size();
    std::size_t enable_index = bus.writes.size();
    for (std::size_t index = 0; index < bus.writes.size(); ++index) {
        const auto &event = bus.writes[index];
        if (event.addr == kSpi1Base + kRegCr1 &&
            event.value == kCr1Ssi && disable_index == bus.writes.size()) {
            disable_index = index;
        }
        if (event.addr == kSpi1Base + kRegCr2 &&
            tsize_index == bus.writes.size()) {
            tsize_index = index;
        }
        if (event.addr == kSpi1Base + kRegCr1 &&
            event.value == (kCr1Ssi | kCr1Spe) &&
            enable_index == bus.writes.size()) {
            enable_index = index;
        }
    }
    ASSERT_LT(disable_index, bus.writes.size());
    ASSERT_LT(tsize_index, bus.writes.size());
    ASSERT_LT(enable_index, bus.writes.size());
    EXPECT_LT(disable_index, tsize_index);
    EXPECT_LT(tsize_index, enable_index);
    EXPECT_EQ(bus.last_write_at(kSpi1Base + kRegCr1), kCr1Ssi);
}

TEST(SpiTransfer, WritesFirstFrameImmediatelyAfterCstart)
{
    MockSpiBus bus;
    StmSpiDriver d(spi1_cfg(&bus), mock_writer, mock_reader, &bus);
    ASSERT_EQ(d.open(nullptr, SpiMode::MODE_3, 1'000'000u, 16u),
              HalStatus::OK);
    bus.prime_rx({0x4056});
    bus.clear_writes();

    const uint8_t tx[2] = {0x00, 0x72};
    ASSERT_EQ(d.transfer(tx, nullptr, 2), HalStatus::OK);

    std::size_t txdr_index = bus.writes.size();
    std::size_t cstart_index = bus.writes.size();
    for (std::size_t index = 0; index < bus.writes.size(); ++index) {
        const auto &event = bus.writes[index];
        if (event.addr == kSpi1Base + kRegTxdr &&
            txdr_index == bus.writes.size()) {
            txdr_index = index;
        }
        if (event.addr == kSpi1Base + kRegCr1 &&
            (event.value & kCr1Cstart) != 0u &&
            cstart_index == bus.writes.size()) {
            cstart_index = index;
        }
    }
    ASSERT_LT(txdr_index, bus.writes.size());
    ASSERT_LT(cstart_index, bus.writes.size());
    EXPECT_LT(cstart_index, txdr_index);
}

TEST(SpiTransfer, MultiByteFullDuplex)
{
    MockSpiBus bus;
    StmSpiDriver d(spi1_cfg(&bus), mock_writer, mock_reader, &bus);
    ASSERT_EQ(d.open(nullptr, SpiMode::MODE_0, 1'000'000u, 8u),
              HalStatus::OK);
    bus.prime_rx({0x10, 0x20, 0x30, 0x40});

    const uint8_t tx[4] = {0xA0, 0xA1, 0xA2, 0xA3};
    uint8_t rx[4] = {0};
    ASSERT_EQ(d.transfer(tx, rx, 4), HalStatus::OK);
    EXPECT_EQ(rx[0], 0x10u);
    EXPECT_EQ(rx[1], 0x20u);
    EXPECT_EQ(rx[2], 0x30u);
    EXPECT_EQ(rx[3], 0x40u);
    ASSERT_EQ(bus.txdr_history.size(), 4u);
    EXPECT_EQ(bus.txdr_history[3] & 0xFFu, 0xA3u);
}

TEST(SpiTransfer, EightBitFramesUseByteWideTxdrAndRxdrAccess)
{
    MockSpiBus bus;
    StmSpiDriver d(spi1_cfg(&bus), mock_writer, mock_reader, &bus,
                   mock_frame_writer, mock_frame_reader);
    ASSERT_EQ(d.open(nullptr, SpiMode::MODE_0, 1'000'000u, 8u),
              HalStatus::OK);
    bus.prime_rx({0x10, 0x20});
    const uint8_t tx[2] = {0xA0, 0xA1};
    uint8_t rx[2] = {};

    ASSERT_EQ(d.transfer(tx, rx, 2), HalStatus::OK);
    ASSERT_EQ(bus.frame_writes.size(), 2u);
    ASSERT_EQ(bus.frame_read_widths.size(), 2u);
    EXPECT_EQ(bus.frame_writes[0].width_bits, 8u);
    EXPECT_EQ(bus.frame_writes[1].width_bits, 8u);
    EXPECT_EQ(bus.frame_read_widths[0], 8u);
    EXPECT_EQ(bus.frame_read_widths[1], 8u);
}

TEST(SpiTransfer, SixteenBitFramesUseHalfwordWideTxdrAndRxdrAccess)
{
    MockSpiBus bus;
    StmSpiDriver d(spi1_cfg(&bus), mock_writer, mock_reader, &bus,
                   mock_frame_writer, mock_frame_reader);
    ASSERT_EQ(d.open(nullptr, SpiMode::MODE_3, 1'000'000u, 16u),
              HalStatus::OK);
    bus.prime_rx({0x4056});
    const uint8_t tx[2] = {0x00, 0x72};
    uint8_t rx[2] = {};

    ASSERT_EQ(d.transfer(tx, rx, 2), HalStatus::OK);
    ASSERT_EQ(bus.frame_writes.size(), 1u);
    ASSERT_EQ(bus.frame_read_widths.size(), 1u);
    EXPECT_EQ(bus.frame_writes[0].width_bits, 16u);
    EXPECT_EQ(bus.frame_writes[0].value, 0x7200u);
    EXPECT_EQ(bus.frame_read_widths[0], 16u);
    EXPECT_EQ(rx[0], 0x56u);
    EXPECT_EQ(rx[1], 0x40u);
}

TEST(SpiTransfer, OneWayWriteAcceptsNullRx)
{
    MockSpiBus bus;
    StmSpiDriver d(spi1_cfg(&bus), mock_writer, mock_reader, &bus);
    ASSERT_EQ(d.open(nullptr, SpiMode::MODE_0, 1'000'000u, 8u),
              HalStatus::OK);
    const uint8_t tx[2] = {0x77, 0x88};
    ASSERT_EQ(d.transfer(tx, nullptr, 2), HalStatus::OK);
    EXPECT_EQ(d.counters().transfers, 1u);
}

TEST(SpiTransfer, OneWayReadAcceptsNullTx)
{
    MockSpiBus bus;
    StmSpiDriver d(spi1_cfg(&bus), mock_writer, mock_reader, &bus);
    ASSERT_EQ(d.open(nullptr, SpiMode::MODE_0, 1'000'000u, 8u),
              HalStatus::OK);
    bus.prime_rx({0xCC, 0xDD});
    uint8_t rx[2] = {0};
    ASSERT_EQ(d.transfer(nullptr, rx, 2), HalStatus::OK);
    EXPECT_EQ(rx[0], 0xCCu);
    EXPECT_EQ(rx[1], 0xDDu);
}

TEST(SpiTransfer, BothNullPointersRejected)
{
    MockSpiBus bus;
    StmSpiDriver d(spi1_cfg(&bus), mock_writer, mock_reader, &bus);
    ASSERT_EQ(d.open(nullptr, SpiMode::MODE_0, 1'000'000u, 8u),
              HalStatus::OK);
    EXPECT_EQ(d.transfer(nullptr, nullptr, 4), HalStatus::INVALID_PARAM);
}

TEST(SpiTransfer, ZeroLenRejected)
{
    MockSpiBus bus;
    StmSpiDriver d(spi1_cfg(&bus), mock_writer, mock_reader, &bus);
    ASSERT_EQ(d.open(nullptr, SpiMode::MODE_0, 1'000'000u, 8u),
              HalStatus::OK);
    uint8_t tx[1] = {0};
    EXPECT_EQ(d.transfer(tx, nullptr, 0), HalStatus::INVALID_PARAM);
}

TEST(SpiTransfer, SixteenBitBytesMustBeEven)
{
    MockSpiBus bus;
    StmSpiDriver d(spi1_cfg(&bus), mock_writer, mock_reader, &bus);
    ASSERT_EQ(d.open(nullptr, SpiMode::MODE_3, 1'000'000u, 16u),
              HalStatus::OK);
    uint8_t tx[3] = {0xAA, 0xBB, 0xCC};   // odd
    EXPECT_EQ(d.transfer(tx, nullptr, 3), HalStatus::INVALID_PARAM);
}

TEST(SpiTransfer, OversizedRejected)
{
    MockSpiBus bus;
    StmSpiDriver d(spi1_cfg(&bus), mock_writer, mock_reader, &bus);
    ASSERT_EQ(d.open(nullptr, SpiMode::MODE_0, 1'000'000u, 8u),
              HalStatus::OK);
    static uint8_t big[kMaxTransferBytes + 1u] = {0};
    EXPECT_EQ(d.transfer(big, nullptr, kMaxTransferBytes + 1u),
              HalStatus::INVALID_PARAM);
}

// ═══════════════════════════════════════════════════════════════════
// Errors
// ═══════════════════════════════════════════════════════════════════

TEST(SpiErrors, OverrunReturnsOverflow)
{
    MockSpiBus bus;
    StmSpiDriver d(spi1_cfg(&bus), mock_writer, mock_reader, &bus);
    ASSERT_EQ(d.open(nullptr, SpiMode::MODE_0, 1'000'000u, 8u),
              HalStatus::OK);
    bus.suppress_auto_sr = true;
    bus.sr_queue.clear();
    bus.inject_sr_flag(kSrOvr);
    uint8_t tx[1] = {0};
    EXPECT_EQ(d.transfer(tx, nullptr, 1), HalStatus::OVERFLOW_ERR);
    EXPECT_EQ(d.counters().overruns, 1u);
}

TEST(SpiErrors, ModeFaultFailsLoudAndClearsTheHardwareFlag)
{
    MockSpiBus bus;
    StmSpiDriver d(spi1_cfg(&bus), mock_writer, mock_reader, &bus);
    ASSERT_EQ(d.open(nullptr, SpiMode::MODE_0, 1'000'000u, 8u),
              HalStatus::OK);
    bus.suppress_auto_sr = true;
    bus.sr_queue.clear();
    bus.clear_writes();
    bus.inject_sr_flag(kSrModf);
    uint8_t tx[1] = {0};
    EXPECT_EQ(d.transfer(tx, nullptr, 1), HalStatus::BUS_ERROR);
    EXPECT_EQ(d.counters().mode_faults, 1u);
    bool mode_fault_cleared = false;
    for (const auto &event : bus.writes) {
        if (event.addr == kSpi1Base + kRegIfcr &&
            event.value == kIfcrModfc) {
            mode_fault_cleared = true;
        }
    }
    EXPECT_TRUE(mode_fault_cleared);
    EXPECT_EQ(d.counters().recoveries, 1u);
    EXPECT_EQ(bus.last_write_at(kSpi1Base + kRegCr1) & kCr1Spe, 0u);
}

TEST(SpiErrors, EmptySrTimesOut)
{
    MockSpiBus bus;
    StmSpiDriver d(spi1_cfg(&bus), mock_writer, mock_reader, &bus);
    ASSERT_EQ(d.open(nullptr, SpiMode::MODE_0, 1'000'000u, 8u),
              HalStatus::OK);
    bus.suppress_auto_sr = true;
    bus.sr_queue.clear();
    uint8_t tx[1] = {0};
    EXPECT_EQ(d.transfer(tx, nullptr, 1), HalStatus::TIMEOUT);
    EXPECT_GE(d.counters().timeouts, 1u);
    EXPECT_EQ(d.counters().recoveries, 1u);
    EXPECT_EQ(bus.last_write_at(kSpi1Base + kRegCr1) & kCr1Spe, 0u);
    EXPECT_TRUE(d.is_open());
}

TEST(SpiCounters, OpenAndTransferCountsIncrement)
{
    MockSpiBus bus;
    StmSpiDriver d(spi1_cfg(&bus), mock_writer, mock_reader, &bus);
    ASSERT_EQ(d.open(nullptr, SpiMode::MODE_0, 1'000'000u, 8u),
              HalStatus::OK);
    bus.prime_rx({0x11, 0x22});
    uint8_t rx[2] = {0};
    ASSERT_EQ(d.transfer(nullptr, rx, 2), HalStatus::OK);
    EXPECT_EQ(d.counters().opens,     1u);
    EXPECT_EQ(d.counters().transfers, 1u);
}
