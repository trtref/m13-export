// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only
// embedded/drivers/storage/fm25v05/tests/test_fm25v05_driver.cpp
// @req SR-DRV-FRAM-001
//
// ─────────────────────────────────────────────────────────────────────
// Host-side tests for the FM25V05 F-RAM driver (J-R2.1-BADR3).
//
// A `FakeFram` ISpi slave models the FM25V05 SPI command set across the
// driver's CS-framed multi-transfer transactions (opcode/address in one
// transfer, payload in the next). Coverage:
//   * WEL-toggle presence probe (happy + stuck-latch failure).
//   * Raw write/read round-trip, out-of-bounds rejection, null guards,
//     not-initialised guard, bus-error propagation (Rule #13 fail-loud).
//   * RecordStore key/value layer: write/read by id, in-place overwrite,
//     resize rejection, CRC corruption detection, store-full overflow,
//     bounded scan (Rule #26), and byte-for-byte layout compatibility
//     with the native firmware record format.
//   * CRC-16/CCITT-FALSE known-answer vector ("123456789" → 0x29B1).
// ─────────────────────────────────────────────────────────────────────

#include <gtest/gtest.h>

#include "drivers/storage/fm25v05/fm25v05_driver.hpp"
#include "drivers/storage/record_store.hpp"
#include "hal/hal_types.hpp"
#include "hal/i_spi.hpp"

#include <array>
#include <cstdint>
#include <cstring>
#include <vector>

using jihad::hal::HalStatus;
using jihad::hal::ISpi;
using jihad::hal::SpiMode;
using namespace jihad::drivers::fm25v05;
namespace storage = jihad::drivers::storage;

namespace {

// ─────────────────────────────────────────────────────────────────────
// FakeFram — SPI slave emulating an FM25V05. Maintains a 64 KB array,
// a write-enable latch, and a 9-byte JEDEC ID. Bytes are interpreted by
// a per-CS-frame state machine so the driver's split (cmd | data)
// transfers decode correctly.
// ─────────────────────────────────────────────────────────────────────
class FakeFram final : public ISpi {
public:
    FakeFram() : mem_(kCapacityBytes, 0) {}

    HalStatus open(const char*, SpiMode, uint32_t, uint8_t) override {
        is_open_ = true; return HalStatus::OK;
    }
    HalStatus close() override { is_open_ = false; return HalStatus::OK; }
    bool is_open() const override { return is_open_; }
    const char* name() const override { return "fake-fram"; }

    HalStatus assert_cs() override {
        phase_ = Phase::OPCODE;
        op_ = 0; addr_ = 0; addr_idx_ = 0; data_idx_ = 0; wrote_ = false;
        ++cs_frames_;
        return HalStatus::OK;
    }
    HalStatus release_cs() override {
        // WEL self-clears after a completed WRITE (datasheet).
        if (op_ == static_cast<uint8_t>(Opcode::WRITE) && wrote_) wel_ = false;
        return HalStatus::OK;
    }

    HalStatus transfer(const uint8_t* tx, uint8_t* rx, std::size_t len) override {
        if (force_bus_error_) return HalStatus::BUS_ERROR;
        for (std::size_t i = 0; i < len; ++i) {
            const uint8_t in = (tx != nullptr) ? tx[i] : 0;
            uint8_t out = 0;
            process_byte_(in, &out);
            if (rx != nullptr) rx[i] = out;
        }
        return HalStatus::OK;
    }

    // Test helpers.
    void     force_bus_error(bool v) { force_bus_error_ = v; }
    uint8_t  mem(uint32_t a) const   { return mem_[a & 0xFFFF]; }
    void     poke(uint32_t a, uint8_t v) { mem_[a & 0xFFFF] = v; }
    void     set_device_id(const std::array<uint8_t, 9>& id) { id_ = id; }
    void     break_wren(bool v) { wren_broken_ = v; }   // WREN no longer sets WEL
    uint32_t cs_frames() const { return cs_frames_; }

private:
    enum class Phase : uint8_t { OPCODE, ADDR, DATA, DONE };

    void process_byte_(uint8_t in, uint8_t* out) {
        switch (phase_) {
            case Phase::OPCODE:
                op_ = in;
                if (op_ == static_cast<uint8_t>(Opcode::READ) ||
                    op_ == static_cast<uint8_t>(Opcode::WRITE) ||
                    op_ == static_cast<uint8_t>(Opcode::FSTRD)) {
                    phase_ = Phase::ADDR;
                } else if (op_ == static_cast<uint8_t>(Opcode::WREN)) {
                    if (!wren_broken_) wel_ = true;
                    phase_ = Phase::DONE;
                } else if (op_ == static_cast<uint8_t>(Opcode::WRDI)) {
                    wel_ = false;
                    phase_ = Phase::DONE;
                } else {
                    phase_ = Phase::DATA;   // RDSR / RDID / SLEEP
                }
                break;
            case Phase::ADDR:
                addr_ = static_cast<uint16_t>((addr_ << 8) | in);
                if (++addr_idx_ >= 2) { phase_ = Phase::DATA; data_idx_ = 0; }
                break;
            case Phase::DATA:
                handle_data_(in, out);
                break;
            case Phase::DONE:
                break;
        }
    }

    void handle_data_(uint8_t in, uint8_t* out) {
        if (op_ == static_cast<uint8_t>(Opcode::READ) ||
            op_ == static_cast<uint8_t>(Opcode::FSTRD)) {
            *out = mem_[(addr_ + data_idx_) & 0xFFFF];
            ++data_idx_;
        } else if (op_ == static_cast<uint8_t>(Opcode::WRITE)) {
            if (wel_) { mem_[(addr_ + data_idx_) & 0xFFFF] = in; wrote_ = true; }
            ++data_idx_;
        } else if (op_ == static_cast<uint8_t>(Opcode::RDSR)) {
            *out = static_cast<uint8_t>(wel_ ? kStatusWEL : 0);
        } else if (op_ == static_cast<uint8_t>(Opcode::RDID)) {
            *out = (data_idx_ < id_.size()) ? id_[data_idx_] : 0;
            ++data_idx_;
        }
    }

    std::vector<uint8_t>   mem_;
    std::array<uint8_t, 9> id_ {0x7F, 0x7F, 0x7F, 0x7F, 0x7F, 0x7F, 0xC2, 0x25, 0x08};
    bool     is_open_        {false};
    bool     force_bus_error_{false};
    bool     wren_broken_    {false};
    bool     wel_            {false};
    bool     wrote_          {false};
    Phase    phase_          {Phase::OPCODE};
    uint8_t  op_             {0};
    uint16_t addr_           {0};
    uint8_t  addr_idx_       {0};
    uint32_t data_idx_       {0};
    uint32_t cs_frames_      {0};
};

Fm25v05Config make_cfg(FakeFram& fram) {
    Fm25v05Config cfg;
    cfg.spi = &fram;
    cfg.delay_us = &delay_us_noop;
    return cfg;
}

}  // namespace

// ─── Probe + init ────────────────────────────────────────────────────
TEST(Fm25v05, InitProbesAndReadsManufacturer) {
    FakeFram fram;
    Fm25v05Driver drv(make_cfg(fram));
    EXPECT_EQ(drv.init(), HalStatus::OK);
    EXPECT_TRUE(drv.is_initialised());
    EXPECT_EQ(drv.manufacturer_id(), kManufacturerCypress);
    EXPECT_EQ(drv.counters().bad_manufacturer, 0u);
    EXPECT_EQ(drv.counters().probe_failures, 0u);
    EXPECT_EQ(drv.capacity_bytes(), kCapacityBytes);
    EXPECT_STREQ(drv.name(), "fm25v05");
}

TEST(Fm25v05, InitFailsWhenWriteEnableLatchStuck) {
    FakeFram fram;
    fram.break_wren(true);   // WREN never sets WEL → device looks absent
    Fm25v05Driver drv(make_cfg(fram));
    EXPECT_EQ(drv.init(), HalStatus::DEVICE_ABSENT);
    EXPECT_FALSE(drv.is_initialised());
    EXPECT_GT(drv.counters().probe_failures, 0u);
}

TEST(Fm25v05, UnknownManufacturerIsSoftFlagNotFailure) {
    FakeFram fram;
    fram.set_device_id({0x7F, 0x7F, 0x7F, 0x7F, 0x7F, 0x7F, 0x55, 0x00, 0x00});
    Fm25v05Driver drv(make_cfg(fram));
    EXPECT_EQ(drv.init(), HalStatus::OK);          // WEL toggle still proves presence
    EXPECT_EQ(drv.manufacturer_id(), 0x55);
    EXPECT_EQ(drv.counters().bad_manufacturer, 1u);
}

// ─── Raw read / write ────────────────────────────────────────────────
TEST(Fm25v05, RawWriteReadRoundTrip) {
    FakeFram fram;
    Fm25v05Driver drv(make_cfg(fram));
    ASSERT_EQ(drv.init(), HalStatus::OK);

    const std::array<uint8_t, 8> payload {0xDE, 0xAD, 0xBE, 0xEF, 0x01, 0x02, 0x03, 0x04};
    EXPECT_EQ(drv.write(0x1234, payload.data(), payload.size()), HalStatus::OK);

    std::array<uint8_t, 8> readback {};
    EXPECT_EQ(drv.read(0x1234, readback.data(), readback.size()), HalStatus::OK);
    EXPECT_EQ(readback, payload);
    EXPECT_EQ(drv.counters().writes_ok, 1u);
    EXPECT_EQ(drv.counters().reads_ok, 1u);
}

TEST(Fm25v05, OutOfBoundsRejected) {
    FakeFram fram;
    Fm25v05Driver drv(make_cfg(fram));
    ASSERT_EQ(drv.init(), HalStatus::OK);

    std::array<uint8_t, 32> buf {};
    // address + length exceeds the 64 KB array.
    EXPECT_EQ(drv.write(kCapacityBytes - 16, buf.data(), 32), HalStatus::INVALID_PARAM);
    EXPECT_EQ(drv.read(kCapacityBytes - 16, buf.data(), 32), HalStatus::INVALID_PARAM);
    // Exact-fit boundary is allowed.
    EXPECT_EQ(drv.write(kCapacityBytes - 32, buf.data(), 32), HalStatus::OK);
}

TEST(Fm25v05, NullAndZeroLengthGuards) {
    FakeFram fram;
    Fm25v05Driver drv(make_cfg(fram));
    ASSERT_EQ(drv.init(), HalStatus::OK);
    std::array<uint8_t, 4> buf {};
    EXPECT_EQ(drv.read(0, nullptr, 4), HalStatus::INVALID_PARAM);
    EXPECT_EQ(drv.write(0, nullptr, 4), HalStatus::INVALID_PARAM);
    EXPECT_EQ(drv.read(0, buf.data(), 0), HalStatus::OK);   // no-op
}

TEST(Fm25v05, NotInitialisedRejected) {
    FakeFram fram;
    Fm25v05Driver drv(make_cfg(fram));
    std::array<uint8_t, 4> buf {0, 1, 2, 3};
    EXPECT_EQ(drv.read(0, buf.data(), 4), HalStatus::NOT_INITIALIZED);
    EXPECT_EQ(drv.write(0, buf.data(), 4), HalStatus::NOT_INITIALIZED);
}

TEST(Fm25v05, BusErrorPropagatesFailLoud) {
    FakeFram fram;
    Fm25v05Driver drv(make_cfg(fram));
    ASSERT_EQ(drv.init(), HalStatus::OK);
    fram.force_bus_error(true);
    std::array<uint8_t, 4> buf {1, 2, 3, 4};
    EXPECT_EQ(drv.write(0x10, buf.data(), 4), HalStatus::BUS_ERROR);
    EXPECT_EQ(drv.read(0x10, buf.data(), 4), HalStatus::BUS_ERROR);
    EXPECT_GT(drv.counters().writes_failed, 0u);
    EXPECT_GT(drv.counters().reads_failed, 0u);
}

// ─── RecordStore (CRC-checked key/value layer) ───────────────────────
TEST(RecordStore, WriteThenReadById) {
    FakeFram fram;
    Fm25v05Driver drv(make_cfg(fram));
    ASSERT_EQ(drv.init(), HalStatus::OK);
    storage::RecordStore store(drv, 0, kCapacityBytes, 256);

    const std::array<uint8_t, 6> cal {11, 22, 33, 44, 55, 66};
    EXPECT_EQ(store.write(0x0042, cal.data(), cal.size()), HalStatus::OK);

    std::array<uint8_t, 6> out {};
    bool crc_ok = false;
    EXPECT_EQ(store.read(0x0042, out.data(), out.size(), &crc_ok), HalStatus::OK);
    EXPECT_TRUE(crc_ok);
    EXPECT_EQ(out, cal);
}

TEST(RecordStore, UnknownIdIsDeviceAbsent) {
    FakeFram fram;
    Fm25v05Driver drv(make_cfg(fram));
    ASSERT_EQ(drv.init(), HalStatus::OK);
    storage::RecordStore store(drv, 0, kCapacityBytes, 256);
    std::array<uint8_t, 4> out {};
    bool crc_ok = true;
    EXPECT_EQ(store.read(0x9999, out.data(), out.size(), &crc_ok), HalStatus::DEVICE_ABSENT);
    EXPECT_FALSE(crc_ok);
}

TEST(RecordStore, InPlaceOverwriteSameLength) {
    FakeFram fram;
    Fm25v05Driver drv(make_cfg(fram));
    ASSERT_EQ(drv.init(), HalStatus::OK);
    storage::RecordStore store(drv, 0, kCapacityBytes, 256);

    const std::array<uint8_t, 4> v1 {1, 2, 3, 4};
    const std::array<uint8_t, 4> v2 {9, 8, 7, 6};
    EXPECT_EQ(store.write(0x0001, v1.data(), v1.size()), HalStatus::OK);
    EXPECT_EQ(store.write(0x0001, v2.data(), v2.size()), HalStatus::OK);

    std::array<uint8_t, 4> out {};
    bool crc_ok = false;
    EXPECT_EQ(store.read(0x0001, out.data(), out.size(), &crc_ok), HalStatus::OK);
    EXPECT_TRUE(crc_ok);
    EXPECT_EQ(out, v2);
}

TEST(RecordStore, ResizeExistingIdRejected) {
    FakeFram fram;
    Fm25v05Driver drv(make_cfg(fram));
    ASSERT_EQ(drv.init(), HalStatus::OK);
    storage::RecordStore store(drv, 0, kCapacityBytes, 256);

    const std::array<uint8_t, 4> small {1, 2, 3, 4};
    const std::array<uint8_t, 8> big {1, 2, 3, 4, 5, 6, 7, 8};
    EXPECT_EQ(store.write(0x0007, small.data(), small.size()), HalStatus::OK);
    EXPECT_EQ(store.write(0x0007, big.data(), big.size()), HalStatus::INVALID_PARAM);
}

TEST(RecordStore, CrcDetectsCorruption) {
    FakeFram fram;
    Fm25v05Driver drv(make_cfg(fram));
    ASSERT_EQ(drv.init(), HalStatus::OK);
    storage::RecordStore store(drv, 0, kCapacityBytes, 256);

    const std::array<uint8_t, 5> data {0x10, 0x20, 0x30, 0x40, 0x50};
    EXPECT_EQ(store.write(0x0003, data.data(), data.size()), HalStatus::OK);

    // Flip one payload byte directly in the array (header is 8 bytes, so
    // payload starts at offset 8 of the first record).
    fram.poke(storage::kHeaderSize + 2, fram.mem(storage::kHeaderSize + 2) ^ 0xFF);

    std::array<uint8_t, 5> out {};
    bool crc_ok = true;
    EXPECT_EQ(store.read(0x0003, out.data(), out.size(), &crc_ok), HalStatus::OK);
    EXPECT_FALSE(crc_ok);   // corruption surfaced, not silently accepted
}

TEST(RecordStore, StoreFullReturnsOverflow) {
    FakeFram fram;
    Fm25v05Driver drv(make_cfg(fram));
    ASSERT_EQ(drv.init(), HalStatus::OK);
    // Tiny region: 8-byte header + payload. Two 4-byte records = 24 bytes;
    // a 32-byte region holds exactly one (12 bytes) with no room for a
    // second.
    storage::RecordStore store(drv, 0, 20, 16);
    const std::array<uint8_t, 4> a {1, 2, 3, 4};
    const std::array<uint8_t, 4> b {5, 6, 7, 8};
    EXPECT_EQ(store.write(0x0001, a.data(), a.size()), HalStatus::OK);
    EXPECT_EQ(store.write(0x0002, b.data(), b.size()), HalStatus::OVERFLOW_ERR);
}

TEST(RecordStore, ScanIsBoundedByMaxRecords) {
    FakeFram fram;
    Fm25v05Driver drv(make_cfg(fram));
    ASSERT_EQ(drv.init(), HalStatus::OK);

    // Write three records, but cap the scan at two: the third must be
    // unreachable (DEVICE_ABSENT), proving the loop honours its bound.
    storage::RecordStore writer(drv, 0, kCapacityBytes, 256);
    const std::array<uint8_t, 2> p {0xAA, 0xBB};
    ASSERT_EQ(writer.write(0x0001, p.data(), p.size()), HalStatus::OK);
    ASSERT_EQ(writer.write(0x0002, p.data(), p.size()), HalStatus::OK);
    ASSERT_EQ(writer.write(0x0003, p.data(), p.size()), HalStatus::OK);

    storage::RecordStore capped(drv, 0, kCapacityBytes, /*max_records=*/2);
    uint32_t addr = 0;
    EXPECT_EQ(capped.find_address(0x0003, &addr), HalStatus::DEVICE_ABSENT);
    EXPECT_EQ(capped.find_address(0x0002, &addr), HalStatus::OK);
}

TEST(RecordStore, ReadsNativeFirmwareLayout) {
    // Lay a record using the documented big-endian wire format directly,
    // then confirm RecordStore reads it back with a valid CRC — proving
    // byte-for-byte compatibility with records written by the native
    // badr3 firmware.
    FakeFram fram;
    Fm25v05Driver drv(make_cfg(fram));
    ASSERT_EQ(drv.init(), HalStatus::OK);

    const std::array<uint8_t, 4> payload {0xCA, 0xFE, 0xBA, 0xBE};
    const uint16_t id  = 0x1357;
    const uint16_t len = static_cast<uint16_t>(payload.size());
    const uint16_t crc = storage::crc16_ccitt(payload.data(), payload.size());

    auto be = [&](uint32_t off, uint16_t v) {
        fram.poke(off,     static_cast<uint8_t>((v >> 8) & 0xFF));
        fram.poke(off + 1, static_cast<uint8_t>(v & 0xFF));
    };
    be(0, storage::kRecordMagic);
    be(2, id);
    be(4, len);
    be(6, crc);
    for (uint32_t i = 0; i < payload.size(); ++i) {
        fram.poke(storage::kHeaderSize + i, payload[i]);
    }

    storage::RecordStore store(drv, 0, kCapacityBytes, 256);
    std::array<uint8_t, 4> out {};
    bool crc_ok = false;
    EXPECT_EQ(store.read(id, out.data(), out.size(), &crc_ok), HalStatus::OK);
    EXPECT_TRUE(crc_ok);
    EXPECT_EQ(out, payload);
}

// ─── CRC known-answer (CRC-16/CCITT-FALSE) ───────────────────────────
TEST(RecordStore, Crc16KnownAnswerVector) {
    const char* check = "123456789";
    const uint16_t crc = storage::crc16_ccitt(
        reinterpret_cast<const uint8_t*>(check), 9);
    EXPECT_EQ(crc, 0x29B1);   // canonical CRC-16/CCITT-FALSE test vector
}
