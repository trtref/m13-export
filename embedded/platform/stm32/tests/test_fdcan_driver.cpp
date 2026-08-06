// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only
// embedded/platform/stm32/tests/test_fdcan_driver.cpp
// @req SR-DRV-FDCAN-001, SR-DRV-FDCAN-002
//
// Host-only unit tests for the STM32H7 FDCAN MMIO driver.  A MockBus
// fixture stands in for the FDCAN peripheral + Message RAM: every
// (addr, value) the driver writes is recorded, every read is satisfied
// from a backing std::unordered_map so the driver can interrogate its
// own previous writes (TXFQS, CCCR, etc.).

#include <gtest/gtest.h>

#include "jihad/platform/stm32/fdcan_driver.hpp"

#include <cstdint>
#include <unordered_map>
#include <vector>

using namespace jihad::platform::stm32::fdcan;
using jihad::hal::CanFrame;
using jihad::hal::HalStatus;

namespace {

constexpr uint32_t kPixhawkClk = 100'000'000u;
constexpr uint32_t kFdcan1Base = kFdcan1BaseH7;
constexpr uint32_t kRamBase    = kCanRamBaseH7;

// ─────────────────────────────────────────────────────────────────────
// MockBus — records every write, serves reads from a backing map.
// Tests `prime()` registers (TXFQS / RXF0S / a RAM element) before
// invoking a driver method.
// ─────────────────────────────────────────────────────────────────────
struct WriteEvent {
    uint32_t addr;
    uint32_t value;
};

struct MockBus {
    std::vector<WriteEvent>                writes;
    std::unordered_map<uint32_t, uint32_t> mem;

    void prime(uint32_t addr, uint32_t value) { mem[addr] = value; }
    void clear_writes() { writes.clear(); }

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
    auto* bus = static_cast<MockBus*>(user);
    bus->writes.push_back({addr, value});
    bus->mem[addr] = value;
}

uint32_t mock_reader(uint32_t addr, void* user)
{
    auto* bus = static_cast<MockBus*>(user);
    auto it = bus->mem.find(addr);
    return (it == bus->mem.end()) ? 0u : it->second;
}

DriverConfig fdcan1_cfg()
{
    DriverConfig c{};
    c.instance_base   = kFdcan1Base;
    c.instance_index  = 0;
    c.kernel_clock_hz = kPixhawkClk;
    c.sample_point_permil = 875;
    c.accept_unmatched_into_fifo0 = true;
    return c;
}

// Element byte addresses (default Message RAM layout, instance 0).
uint32_t tx_elem_addr(const FdcanDriver& d, uint8_t idx)
{
    const auto& ram = d.ram_layout();
    return kRamBase + (ram.txfifo_word_offset + idx * kFifoElemWords) * 4u;
}

uint32_t rx_elem_addr(const FdcanDriver& d, uint8_t idx)
{
    const auto& ram = d.ram_layout();
    return kRamBase + (ram.rxfifo0_word_offset + idx * kFifoElemWords) * 4u;
}

uint32_t std_filter_addr(const FdcanDriver& d, unsigned idx)
{
    const auto& ram = d.ram_layout();
    return kRamBase + (ram.std_filter_word_offset + idx) * 4u;
}

}  // namespace

// ═════════════════════════════════════════════════════════════════════
// Lifecycle
// ═════════════════════════════════════════════════════════════════════

TEST(FdcanDriverLifecycle, NameMatchesSpec)
{
    MockBus bus;
    FdcanDriver d(fdcan1_cfg(), mock_writer, mock_reader, &bus);
    EXPECT_STREQ(d.name(), "stm32h7-fdcan");
}

TEST(FdcanDriverLifecycle, InitRejectsZeroBitrate)
{
    MockBus bus;
    FdcanDriver d(fdcan1_cfg(), mock_writer, mock_reader, &bus);
    EXPECT_EQ(d.init(0), HalStatus::INVALID_PARAM);
    EXPECT_EQ(d.counters().init_failures, 1u);
    EXPECT_FALSE(d.initialised());
}

TEST(FdcanDriverLifecycle, InitRejectsImpossibleBitrate)
{
    MockBus bus;
    DriverConfig c = fdcan1_cfg();
    c.kernel_clock_hz = 12'345u;     // not an integer multiple of 500k
    FdcanDriver d(c, mock_writer, mock_reader, &bus);
    EXPECT_EQ(d.init(500'000u), HalStatus::INVALID_PARAM);
    EXPECT_FALSE(d.initialised());
}

TEST(FdcanDriverLifecycle, InitAt500kbpsSucceeds)
{
    MockBus bus;
    FdcanDriver d(fdcan1_cfg(), mock_writer, mock_reader, &bus);
    ASSERT_EQ(d.init(500'000u), HalStatus::OK);
    EXPECT_TRUE(d.initialised());
    EXPECT_EQ(d.counters().init_calls,    1u);
    EXPECT_EQ(d.counters().init_failures, 0u);
    EXPECT_EQ(d.bit_timing().actual_bitrate_bps, 500'000u);
}

TEST(FdcanDriverLifecycle, InitPopulatesMessageRamLayoutForInstance0)
{
    MockBus bus;
    FdcanDriver d(fdcan1_cfg(), mock_writer, mock_reader, &bus);
    ASSERT_EQ(d.init(500'000u), HalStatus::OK);
    const auto& ram = d.ram_layout();
    EXPECT_EQ(ram.std_filter_word_offset, 0u);
    EXPECT_EQ(ram.std_filter_count,       128u);
    EXPECT_EQ(ram.rxfifo0_count,          64u);
    EXPECT_EQ(ram.txfifo_count,           32u);
}

TEST(FdcanDriverLifecycle, InitPopulatesMessageRamLayoutForInstance1)
{
    MockBus bus;
    DriverConfig c = fdcan1_cfg();
    c.instance_index = 1;
    c.instance_base  = kFdcan2BaseH7;
    FdcanDriver d(c, mock_writer, mock_reader, &bus);
    ASSERT_EQ(d.init(500'000u), HalStatus::OK);
    EXPECT_EQ(d.ram_layout().std_filter_word_offset, kRamWordsPerInstance);
}

// ═════════════════════════════════════════════════════════════════════
// Init MMIO sequence
// ═════════════════════════════════════════════════════════════════════

TEST(FdcanInitSeq, FinalCccrLeavesInitAndCceClear)
{
    MockBus bus;
    FdcanDriver d(fdcan1_cfg(), mock_writer, mock_reader, &bus);
    ASSERT_EQ(d.init(500'000u), HalStatus::OK);
    const uint32_t cccr_final = bus.last_write_at(kFdcan1Base + kCccrOffset);
    EXPECT_EQ(cccr_final & kCccrInit, 0u);
    EXPECT_EQ(cccr_final & kCccrCce,  0u);
    // enter (INIT + CCE) + exit (clear CCE + clear INIT) = ≥ 4 writes.
    EXPECT_GE(bus.count_writes_at(kFdcan1Base + kCccrOffset), 4u);
}

TEST(FdcanInitSeq, NbtpAndDbtpReceiveSameEncodedValue)
{
    MockBus bus;
    FdcanDriver d(fdcan1_cfg(), mock_writer, mock_reader, &bus);
    ASSERT_EQ(d.init(500'000u), HalStatus::OK);
    const uint32_t nbtp = bus.last_write_at(kFdcan1Base + kNbtpOffset);
    const uint32_t dbtp = bus.last_write_at(kFdcan1Base + kDbtpOffset);
    EXPECT_EQ(nbtp, dbtp);
    EXPECT_EQ(nbtp, nbtp_register_value(d.bit_timing()));
    EXPECT_NE(nbtp, 0u);
}

TEST(FdcanInitSeq, SidfcCarriesFilterCount128)
{
    MockBus bus;
    FdcanDriver d(fdcan1_cfg(), mock_writer, mock_reader, &bus);
    ASSERT_EQ(d.init(500'000u), HalStatus::OK);
    const uint32_t sidfc = bus.last_write_at(kFdcan1Base + kSidfcOffset);
    EXPECT_EQ((sidfc >> kSidfcLssShift) & 0xFFu, 128u);
}

TEST(FdcanInitSeq, Rxf0cAndTxbcCarryConfiguredCounts)
{
    MockBus bus;
    FdcanDriver d(fdcan1_cfg(), mock_writer, mock_reader, &bus);
    ASSERT_EQ(d.init(500'000u), HalStatus::OK);
    const uint32_t rxf0c = bus.last_write_at(kFdcan1Base + kRxf0cOffset);
    const uint32_t txbc  = bus.last_write_at(kFdcan1Base + kTxbcOffset);
    EXPECT_EQ((rxf0c >> kRxf0cF0sShift) & 0x7Fu, 64u);
    EXPECT_EQ((txbc  >> kTxbcTfqsShift) & 0x3Fu, 32u);
    EXPECT_EQ(bus.last_write_at(kFdcan1Base + kRxescOffset), 0u);
    EXPECT_EQ(bus.last_write_at(kFdcan1Base + kTxescOffset), 0u);
}

TEST(FdcanInitSeq, GfcAcceptsUnmatchedFramesByDefault)
{
    MockBus bus;
    FdcanDriver d(fdcan1_cfg(), mock_writer, mock_reader, &bus);
    ASSERT_EQ(d.init(500'000u), HalStatus::OK);
    EXPECT_EQ(bus.last_write_at(kFdcan1Base + kGfcOffset),
              kGfcAnfsAcceptF0 | kGfcAnfeAcceptF0);
}

TEST(FdcanInitSeq, GfcRejectsUnmatchedFramesWhenConfigured)
{
    MockBus bus;
    DriverConfig c = fdcan1_cfg();
    c.accept_unmatched_into_fifo0 = false;
    FdcanDriver d(c, mock_writer, mock_reader, &bus);
    ASSERT_EQ(d.init(500'000u), HalStatus::OK);
    EXPECT_EQ(bus.last_write_at(kFdcan1Base + kGfcOffset),
              kGfcAnfsReject | kGfcAnfeReject);
}

// ═════════════════════════════════════════════════════════════════════
// Filters
// ═════════════════════════════════════════════════════════════════════

TEST(FdcanFilters, SetFilterBeforeInitReturnsNotInitialised)
{
    MockBus bus;
    FdcanDriver d(fdcan1_cfg(), mock_writer, mock_reader, &bus);
    EXPECT_EQ(d.set_filter(0x123, 0x7FF, /*extended=*/false),
              HalStatus::NOT_INITIALIZED);
}

TEST(FdcanFilters, ExtendedFiltersNotSupportedInR2_4_X)
{
    MockBus bus;
    FdcanDriver d(fdcan1_cfg(), mock_writer, mock_reader, &bus);
    ASSERT_EQ(d.init(500'000u), HalStatus::OK);
    EXPECT_EQ(d.set_filter(0x1234, 0x1FFFFFFFu, /*extended=*/true),
              HalStatus::NOT_SUPPORTED);
}

TEST(FdcanFilters, OutOfRangeStdIdRejected)
{
    MockBus bus;
    FdcanDriver d(fdcan1_cfg(), mock_writer, mock_reader, &bus);
    ASSERT_EQ(d.init(500'000u), HalStatus::OK);
    EXPECT_EQ(d.set_filter(0x800, 0x7FF, /*extended=*/false),
              HalStatus::INVALID_PARAM);
    EXPECT_EQ(d.set_filter(0x123, 0x800, /*extended=*/false),
              HalStatus::INVALID_PARAM);
}

TEST(FdcanFilters, FirstFilterWritesClassicMaskAtSlotZero)
{
    MockBus bus;
    FdcanDriver d(fdcan1_cfg(), mock_writer, mock_reader, &bus);
    ASSERT_EQ(d.init(500'000u), HalStatus::OK);
    bus.clear_writes();
    ASSERT_EQ(d.set_filter(0x180, 0x780, /*extended=*/false), HalStatus::OK);

    const uint32_t addr = std_filter_addr(d, 0);
    const uint32_t s0   = bus.last_write_at(addr);
    EXPECT_EQ(s0, encode_std_filter(0x180, 0x780,
                                    StdFilterAction::StoreInFifo0,
                                    StdFilterType::ClassicMask));
    EXPECT_EQ(d.filter_count(), 1u);
}

TEST(FdcanFilters, MultipleFiltersAdvanceTheSlotIndex)
{
    MockBus bus;
    FdcanDriver d(fdcan1_cfg(), mock_writer, mock_reader, &bus);
    ASSERT_EQ(d.init(500'000u), HalStatus::OK);
    bus.clear_writes();
    ASSERT_EQ(d.set_filter(0x100, 0x7FF, false), HalStatus::OK);
    ASSERT_EQ(d.set_filter(0x200, 0x7FF, false), HalStatus::OK);
    ASSERT_EQ(d.set_filter(0x300, 0x7FF, false), HalStatus::OK);
    EXPECT_EQ(d.filter_count(), 3u);
    EXPECT_NE(bus.last_write_at(std_filter_addr(d, 0)), 0u);
    EXPECT_NE(bus.last_write_at(std_filter_addr(d, 1)), 0u);
    EXPECT_NE(bus.last_write_at(std_filter_addr(d, 2)), 0u);
}

TEST(FdcanFilters, OverflowReturnsOverflowErr)
{
    MockBus bus;
    FdcanDriver d(fdcan1_cfg(), mock_writer, mock_reader, &bus);
    ASSERT_EQ(d.init(500'000u), HalStatus::OK);
    for (unsigned i = 0; i < kMaxStdFilters; ++i) {
        ASSERT_EQ(d.set_filter(0x100 + i, 0x7FFu, false), HalStatus::OK);
    }
    EXPECT_EQ(d.set_filter(0x500, 0x7FF, false), HalStatus::OVERFLOW_ERR);
    EXPECT_GE(d.counters().filter_overflow, 1u);
}

// ═════════════════════════════════════════════════════════════════════
// Send
// ═════════════════════════════════════════════════════════════════════

TEST(FdcanSend, SendBeforeInitReturnsNotInitialised)
{
    MockBus bus;
    FdcanDriver d(fdcan1_cfg(), mock_writer, mock_reader, &bus);
    CanFrame f{};
    f.id = 0x123;
    EXPECT_EQ(d.send_frame(f), HalStatus::NOT_INITIALIZED);
}

TEST(FdcanSend, DlcGreaterThanEightRejected)
{
    MockBus bus;
    FdcanDriver d(fdcan1_cfg(), mock_writer, mock_reader, &bus);
    ASSERT_EQ(d.init(500'000u), HalStatus::OK);
    CanFrame f{};
    f.id = 0x123;
    f.dlc = 9;
    EXPECT_EQ(d.send_frame(f), HalStatus::INVALID_PARAM);
}

TEST(FdcanSend, FifoFullReturnsBusyAndCountsTxBusy)
{
    MockBus bus;
    FdcanDriver d(fdcan1_cfg(), mock_writer, mock_reader, &bus);
    ASSERT_EQ(d.init(500'000u), HalStatus::OK);
    bus.prime(kFdcan1Base + kTxfqsOffset, kTxfqsTfqf);
    CanFrame f{};
    f.id = 0x100;
    f.dlc = 4;
    EXPECT_EQ(d.send_frame(f), HalStatus::BUSY);
    EXPECT_EQ(d.counters().tx_busy, 1u);
    EXPECT_EQ(d.counters().tx_frames, 0u);
}

TEST(FdcanSend, FirstFrameWritesT0T1AtPutIndexZero)
{
    MockBus bus;
    FdcanDriver d(fdcan1_cfg(), mock_writer, mock_reader, &bus);
    ASSERT_EQ(d.init(500'000u), HalStatus::OK);
    bus.prime(kFdcan1Base + kTxfqsOffset, 0u);   // put index 0, not full
    bus.clear_writes();

    CanFrame f{};
    f.id = 0x123;
    f.dlc = 4;
    f.data = {{0x11, 0x22, 0x33, 0x44, 0, 0, 0, 0}};
    ASSERT_EQ(d.send_frame(f), HalStatus::OK);

    const uint32_t elem = tx_elem_addr(d, 0);
    const uint32_t t0   = bus.last_write_at(elem + 0u);
    const uint32_t t1   = bus.last_write_at(elem + 4u);
    const uint32_t d0   = bus.last_write_at(elem + 8u);
    const uint32_t d1   = bus.last_write_at(elem + 12u);

    // T0 / T1 match the LOGIC encoder.
    const TxHeaderWords expected = encode_tx_header(0x123, false, false, 4);
    EXPECT_EQ(t0, expected.t0);
    EXPECT_EQ(t1, expected.t1);
    // Little-endian data packing.
    EXPECT_EQ(d0, 0x44332211u);
    EXPECT_EQ(d1, 0u);
    EXPECT_EQ(d.counters().tx_frames, 1u);
}

TEST(FdcanSend, TxbarBitMatchesPutIndex)
{
    MockBus bus;
    FdcanDriver d(fdcan1_cfg(), mock_writer, mock_reader, &bus);
    ASSERT_EQ(d.init(500'000u), HalStatus::OK);
    // Put index 5 → TXBAR must set bit 5.
    bus.prime(kFdcan1Base + kTxfqsOffset, 5u << kTxfqsTfqpiShift);
    bus.clear_writes();

    CanFrame f{};
    f.id = 0x010;
    f.dlc = 1;
    f.data[0] = 0xAB;
    ASSERT_EQ(d.send_frame(f), HalStatus::OK);

    EXPECT_EQ(bus.last_write_at(kFdcan1Base + kTxbarOffset), 1u << 5);
}

TEST(FdcanSend, ExtendedIdEncodesXtdBit)
{
    MockBus bus;
    FdcanDriver d(fdcan1_cfg(), mock_writer, mock_reader, &bus);
    ASSERT_EQ(d.init(500'000u), HalStatus::OK);
    bus.prime(kFdcan1Base + kTxfqsOffset, 0u);
    bus.clear_writes();

    CanFrame f{};
    f.id = 0x1ABCDEF;
    f.extended = true;
    f.dlc = 0;
    ASSERT_EQ(d.send_frame(f), HalStatus::OK);

    const uint32_t t0 = bus.last_write_at(tx_elem_addr(d, 0) + 0u);
    EXPECT_NE(t0 & kTxT0Xtd, 0u);
    EXPECT_EQ(t0 & kTxT0IdExtMask, 0x1ABCDEFu);
}

// ═════════════════════════════════════════════════════════════════════
// Recv
// ═════════════════════════════════════════════════════════════════════

TEST(FdcanRecv, RecvBeforeInitReturnsNotInitialised)
{
    MockBus bus;
    FdcanDriver d(fdcan1_cfg(), mock_writer, mock_reader, &bus);
    CanFrame f{};
    EXPECT_EQ(d.recv_frame(&f), HalStatus::NOT_INITIALIZED);
}

TEST(FdcanRecv, NullOutFrameRejected)
{
    MockBus bus;
    FdcanDriver d(fdcan1_cfg(), mock_writer, mock_reader, &bus);
    ASSERT_EQ(d.init(500'000u), HalStatus::OK);
    EXPECT_EQ(d.recv_frame(nullptr), HalStatus::INVALID_PARAM);
}

TEST(FdcanRecv, EmptyFifoReturnsTimeoutAndCountsEmpty)
{
    MockBus bus;
    FdcanDriver d(fdcan1_cfg(), mock_writer, mock_reader, &bus);
    ASSERT_EQ(d.init(500'000u), HalStatus::OK);
    bus.prime(kFdcan1Base + kRxf0sOffset, 0u);   // fill level = 0
    CanFrame f{};
    EXPECT_EQ(d.recv_frame(&f), HalStatus::TIMEOUT);
    EXPECT_EQ(d.counters().rx_empty, 1u);
    EXPECT_EQ(d.counters().rx_frames, 0u);
}

TEST(FdcanRecv, OnePendingFrameRoundTripsThroughDecoder)
{
    MockBus bus;
    FdcanDriver d(fdcan1_cfg(), mock_writer, mock_reader, &bus);
    ASSERT_EQ(d.init(500'000u), HalStatus::OK);

    // Stage one frame at get index 2: standard ID 0x456, DLC 3,
    // payload {0xDE, 0xAD, 0xBE, ...}.
    const uint8_t get_idx = 2;
    bus.prime(kFdcan1Base + kRxf0sOffset,
              (1u /*F0FL*/) | (get_idx << kRxf0sF0giShift));
    const uint32_t elem = rx_elem_addr(d, get_idx);
    bus.prime(elem + 0u, (0x456u << kTxT0IdStdShift));
    bus.prime(elem + 4u, (3u << kRxR1DlcShift));
    bus.prime(elem + 8u,  0x00BEADDEu);   // little-endian
    bus.prime(elem + 12u, 0u);
    bus.clear_writes();

    CanFrame out{};
    ASSERT_EQ(d.recv_frame(&out), HalStatus::OK);
    EXPECT_EQ(out.id,       0x456u);
    EXPECT_FALSE(out.extended);
    EXPECT_FALSE(out.remote);
    EXPECT_EQ(out.dlc,      3u);
    EXPECT_EQ(out.data[0],  0xDE);
    EXPECT_EQ(out.data[1],  0xAD);
    EXPECT_EQ(out.data[2],  0xBE);

    // Driver must ACK with the same get index.
    EXPECT_EQ(bus.last_write_at(kFdcan1Base + kRxf0aOffset),
              static_cast<uint32_t>(get_idx));
    EXPECT_EQ(d.counters().rx_frames, 1u);
}

TEST(FdcanRecv, ExtendedFrameDecodes29BitId)
{
    MockBus bus;
    FdcanDriver d(fdcan1_cfg(), mock_writer, mock_reader, &bus);
    ASSERT_EQ(d.init(500'000u), HalStatus::OK);
    bus.prime(kFdcan1Base + kRxf0sOffset, 1u);   // 1 frame, get idx 0
    const uint32_t elem = rx_elem_addr(d, 0);
    bus.prime(elem + 0u, 0x1ABCDEFu | kTxT0Xtd);
    bus.prime(elem + 4u, (0u << kRxR1DlcShift));

    CanFrame out{};
    ASSERT_EQ(d.recv_frame(&out), HalStatus::OK);
    EXPECT_TRUE(out.extended);
    EXPECT_EQ(out.id, 0x1ABCDEFu);
}

TEST(FdcanRecv, TestHookCanForceEmpty)
{
    MockBus bus;
    FdcanDriver d(fdcan1_cfg(), mock_writer, mock_reader, &bus);
    ASSERT_EQ(d.init(500'000u), HalStatus::OK);
    // Stage a frame the driver would normally see ...
    bus.prime(kFdcan1Base + kRxf0sOffset, 1u);
    // ... but force the empty path.
    d.test_force_rx_empty(true);
    CanFrame out{};
    EXPECT_EQ(d.recv_frame(&out), HalStatus::TIMEOUT);
}

// ═════════════════════════════════════════════════════════════════════
// Counter accounting
// ═════════════════════════════════════════════════════════════════════

TEST(FdcanCounters, RxAndTxCountsExposedViaIcanBus)
{
    MockBus bus;
    FdcanDriver d(fdcan1_cfg(), mock_writer, mock_reader, &bus);
    ASSERT_EQ(d.init(500'000u), HalStatus::OK);
    // Stage a single RX, then drain it.
    bus.prime(kFdcan1Base + kRxf0sOffset, 1u);
    const uint32_t elem = rx_elem_addr(d, 0);
    bus.prime(elem + 0u, (0x111u << kTxT0IdStdShift));
    bus.prime(elem + 4u, 0u);
    CanFrame out{};
    ASSERT_EQ(d.recv_frame(&out), HalStatus::OK);
    EXPECT_EQ(d.rx_count(), 1u);

    // TX: prime put-index 0, send one frame, verify tx_count.
    bus.prime(kFdcan1Base + kTxfqsOffset, 0u);
    CanFrame f{};
    f.id = 0x222;
    ASSERT_EQ(d.send_frame(f), HalStatus::OK);
    EXPECT_EQ(d.tx_count(), 1u);
}
