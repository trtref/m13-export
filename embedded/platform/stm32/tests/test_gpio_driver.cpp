// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only
// embedded/platform/stm32/tests/test_gpio_driver.cpp
// @req SR-DRV-GPIO-001

#include <gtest/gtest.h>

#include "jihad/platform/stm32/gpio_driver.hpp"

#include <cstdint>
#include <unordered_map>
#include <vector>

using namespace jihad::platform::stm32::gpio;
using jihad::hal::HalStatus;
using jihad::hal::GpioDirection;
using jihad::hal::GpioPull;
using jihad::hal::GpioEdge;

namespace {

struct WriteEvent { uint32_t addr; uint32_t value; };

struct MockGpioBus {
    std::vector<WriteEvent>                writes;
    std::unordered_map<uint32_t, uint32_t> mem;

    void prime(uint32_t addr, uint32_t value) { mem[addr] = value; }
    void clear_writes() { writes.clear(); }
    uint32_t last_write_at(uint32_t addr) const {
        for (auto it = writes.rbegin(); it != writes.rend(); ++it) {
            if (it->addr == addr) return it->value;
        }
        return 0u;
    }
};

void mock_writer(uint32_t addr, uint32_t value, void* user)
{
    auto* bus = static_cast<MockGpioBus*>(user);
    bus->writes.push_back({addr, value});
    bus->mem[addr] = value;
}

uint32_t mock_reader(uint32_t addr, void* user)
{
    auto* bus = static_cast<MockGpioBus*>(user);
    auto it = bus->mem.find(addr);
    return (it == bus->mem.end()) ? 0u : it->second;
}

constexpr unsigned kPortA = 0;
constexpr unsigned kPortC = 2;
constexpr unsigned kPortK = 10;

}  // namespace

// ═══════════════════════════════════════════════════════════════════
// LOGIC — pin packing + port_base
// ═══════════════════════════════════════════════════════════════════

TEST(GpioPacking, MakeAndUnpackRoundTrip)
{
    const uint32_t p = make_pin(kPortC, 7);
    EXPECT_EQ(port_of(p), kPortC);
    EXPECT_EQ(pin_of(p),  7u);
}

TEST(GpioPacking, PortBaseMapsAllValidPorts)
{
    EXPECT_EQ(port_base(0),  kGpioABaseH7);
    EXPECT_EQ(port_base(2),  kGpioCBaseH7);
    EXPECT_EQ(port_base(7),  kGpioHBaseH7);
    EXPECT_EQ(port_base(10), kGpioKBaseH7);
    EXPECT_EQ(port_base(11), 0u);   // out of range
}

// ═══════════════════════════════════════════════════════════════════
// configure
// ═══════════════════════════════════════════════════════════════════

TEST(GpioConfigure, OutputNoPullProgramsModerAndPupdr)
{
    MockGpioBus bus;
    StmGpioDriver d(mock_writer, mock_reader, &bus);
    const uint32_t pin = make_pin(kPortC, 5);
    ASSERT_EQ(d.configure(pin, GpioDirection::OUTPUT, GpioPull::NONE),
              HalStatus::OK);

    const uint32_t base   = kGpioCBaseH7;
    const uint32_t moder  = bus.last_write_at(base + kRegModer);
    const uint32_t pupdr  = bus.last_write_at(base + kRegPupdr);
    const uint32_t ospeed = bus.last_write_at(base + kRegOspeedr);

    EXPECT_EQ((moder >> (5 * 2)) & 0x3u, kModerOutput);
    EXPECT_EQ((pupdr >> (5 * 2)) & 0x3u, kPupNone);
    EXPECT_EQ((ospeed >> (5 * 2)) & 0x3u, kOspeedMedium);
}

TEST(GpioConfigure, InputPullUpProgramsCorrectFields)
{
    MockGpioBus bus;
    StmGpioDriver d(mock_writer, mock_reader, &bus);
    const uint32_t pin = make_pin(kPortA, 11);
    ASSERT_EQ(d.configure(pin, GpioDirection::INPUT, GpioPull::UP),
              HalStatus::OK);
    const uint32_t base  = kGpioABaseH7;
    const uint32_t moder = bus.last_write_at(base + kRegModer);
    const uint32_t pupdr = bus.last_write_at(base + kRegPupdr);
    EXPECT_EQ((moder >> (11 * 2)) & 0x3u, kModerInput);
    EXPECT_EQ((pupdr >> (11 * 2)) & 0x3u, kPupUp);
}

TEST(GpioConfigure, InputPullDownEncodesPupdr)
{
    MockGpioBus bus;
    StmGpioDriver d(mock_writer, mock_reader, &bus);
    const uint32_t pin = make_pin(kPortK, 0);
    ASSERT_EQ(d.configure(pin, GpioDirection::INPUT, GpioPull::DOWN),
              HalStatus::OK);
    const uint32_t base  = kGpioKBaseH7;
    const uint32_t pupdr = bus.last_write_at(base + kRegPupdr);
    EXPECT_EQ(pupdr & 0x3u, kPupDown);
}

TEST(GpioConfigure, ConfigurePreservesNeighbourPinFields)
{
    MockGpioBus bus;
    StmGpioDriver d(mock_writer, mock_reader, &bus);
    const uint32_t base = kGpioABaseH7;
    // Pre-load: pin 0 in alt-func mode (binary 10), pin 4 unused.
    bus.prime(base + kRegModer, 0x2u /* PA0 = ALT */);

    const uint32_t pin = make_pin(kPortA, 4);
    ASSERT_EQ(d.configure(pin, GpioDirection::OUTPUT, GpioPull::NONE),
              HalStatus::OK);

    const uint32_t moder = bus.last_write_at(base + kRegModer);
    EXPECT_EQ(moder & 0x3u, 0x2u);              // PA0 unchanged
    EXPECT_EQ((moder >> 8) & 0x3u, kModerOutput);  // PA4 now output
}

TEST(GpioConfigure, OutOfRangePinRejected)
{
    MockGpioBus bus;
    StmGpioDriver d(mock_writer, mock_reader, &bus);
    EXPECT_EQ(d.configure(make_pin(11, 0), GpioDirection::OUTPUT,
                          GpioPull::NONE),
              HalStatus::INVALID_PARAM);
    EXPECT_EQ(d.counters().invalid_pins, 1u);
}

// ═══════════════════════════════════════════════════════════════════
// set / get / toggle
// ═══════════════════════════════════════════════════════════════════

TEST(GpioSet, HighWritesSetBitInBsrr)
{
    MockGpioBus bus;
    StmGpioDriver d(mock_writer, mock_reader, &bus);
    const uint32_t pin = make_pin(kPortC, 13);
    ASSERT_EQ(d.set(pin, true), HalStatus::OK);
    const uint32_t bsrr = bus.last_write_at(kGpioCBaseH7 + kRegBsrr);
    EXPECT_EQ(bsrr, 1u << 13);
}

TEST(GpioSet, LowWritesResetBitInBsrr)
{
    MockGpioBus bus;
    StmGpioDriver d(mock_writer, mock_reader, &bus);
    const uint32_t pin = make_pin(kPortC, 13);
    ASSERT_EQ(d.set(pin, false), HalStatus::OK);
    const uint32_t bsrr = bus.last_write_at(kGpioCBaseH7 + kRegBsrr);
    EXPECT_EQ(bsrr, 1u << (13 + 16));
}

TEST(GpioSet, BsrrIsAtomicNotReadModifyWrite)
{
    MockGpioBus bus;
    StmGpioDriver d(mock_writer, mock_reader, &bus);
    bus.prime(kGpioCBaseH7 + kRegOdr, 0xDEADu);   // unrelated state
    const uint32_t pin = make_pin(kPortC, 0);
    ASSERT_EQ(d.set(pin, true), HalStatus::OK);
    // Single BSRR write only — no read of ODR.
    EXPECT_EQ(bus.last_write_at(kGpioCBaseH7 + kRegBsrr), 1u);
}

TEST(GpioGet, ReadsIdrAndReturnsLevel)
{
    MockGpioBus bus;
    StmGpioDriver d(mock_writer, mock_reader, &bus);
    bus.prime(kGpioABaseH7 + kRegIdr, 1u << 7);
    const uint32_t pin = make_pin(kPortA, 7);
    bool level = false;
    EXPECT_EQ(d.get(pin, &level), HalStatus::OK);
    EXPECT_TRUE(level);

    bus.prime(kGpioABaseH7 + kRegIdr, 0u);
    EXPECT_EQ(d.get(pin, &level), HalStatus::OK);
    EXPECT_FALSE(level);
}

TEST(GpioGet, NullOutLevelRejected)
{
    MockGpioBus bus;
    StmGpioDriver d(mock_writer, mock_reader, &bus);
    EXPECT_EQ(d.get(make_pin(kPortA, 0), nullptr),
              HalStatus::INVALID_PARAM);
}

TEST(GpioToggle, FromHighToLowEmitsResetBit)
{
    MockGpioBus bus;
    StmGpioDriver d(mock_writer, mock_reader, &bus);
    bus.prime(kGpioBBaseH7 + kRegOdr, 1u << 4);
    const uint32_t pin = make_pin(1 /*B*/, 4);
    ASSERT_EQ(d.toggle(pin), HalStatus::OK);
    EXPECT_EQ(bus.last_write_at(kGpioBBaseH7 + kRegBsrr),
              1u << (4 + 16));
}

TEST(GpioToggle, FromLowToHighEmitsSetBit)
{
    MockGpioBus bus;
    StmGpioDriver d(mock_writer, mock_reader, &bus);
    bus.prime(kGpioBBaseH7 + kRegOdr, 0u);
    const uint32_t pin = make_pin(1, 9);
    ASSERT_EQ(d.toggle(pin), HalStatus::OK);
    EXPECT_EQ(bus.last_write_at(kGpioBBaseH7 + kRegBsrr), 1u << 9);
}

TEST(GpioErrors, OutOfRangePortRejectedOnAllOps)
{
    MockGpioBus bus;
    StmGpioDriver d(mock_writer, mock_reader, &bus);
    const uint32_t bad = make_pin(11, 0);
    bool level = false;
    EXPECT_EQ(d.set(bad, true),    HalStatus::INVALID_PARAM);
    EXPECT_EQ(d.get(bad, &level),  HalStatus::INVALID_PARAM);
    EXPECT_EQ(d.toggle(bad),       HalStatus::INVALID_PARAM);
    EXPECT_GE(d.counters().invalid_pins, 3u);
}

TEST(GpioInterrupts, RegisterReturnsNotSupported)
{
    MockGpioBus bus;
    StmGpioDriver d(mock_writer, mock_reader, &bus);
    EXPECT_EQ(d.register_interrupt(make_pin(0, 0), GpioEdge::RISING,
                                   nullptr, nullptr),
              HalStatus::NOT_SUPPORTED);
    EXPECT_EQ(d.unregister_interrupt(make_pin(0, 0)),
              HalStatus::NOT_SUPPORTED);
}

TEST(GpioCounters, CountsIncrementOnEachOperation)
{
    MockGpioBus bus;
    StmGpioDriver d(mock_writer, mock_reader, &bus);
    const uint32_t pin = make_pin(kPortA, 0);
    ASSERT_EQ(d.configure(pin, GpioDirection::OUTPUT, GpioPull::NONE),
              HalStatus::OK);
    ASSERT_EQ(d.set(pin, true), HalStatus::OK);
    ASSERT_EQ(d.set(pin, false), HalStatus::OK);
    bool level = false;
    ASSERT_EQ(d.get(pin, &level), HalStatus::OK);
    ASSERT_EQ(d.toggle(pin),     HalStatus::OK);
    EXPECT_EQ(d.counters().configures, 1u);
    EXPECT_EQ(d.counters().sets,       2u);
    EXPECT_EQ(d.counters().gets,       1u);
    EXPECT_EQ(d.counters().toggles,    1u);
}
