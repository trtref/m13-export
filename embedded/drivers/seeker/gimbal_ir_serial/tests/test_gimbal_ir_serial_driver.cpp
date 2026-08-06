// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only
// embedded/drivers/seeker/gimbal_ir_serial/tests/test_gimbal_ir_serial_driver.cpp
// @req SR-HAL-001
//
// Host GTest for the gimballed IR serial seeker driver. A MockSerial
// replays canned RX status frames and records TX gimbal commands so the
// driver logic (framing → SeekerFrame mapping, command encoding +
// saturation, mode mapping, fail-loud on CRC error) is fully exercised
// without real UART silicon.

#include <gtest/gtest.h>

#include <algorithm>
#include <cstddef>
#include <cstdint>
#include <vector>

#include "drivers/seeker/gimbal_ir_serial/gimbal_ir_serial_driver.hpp"
#include "hal/i_serial.hpp"
#include "protocols/seeker_serial_protocol.hpp"

namespace ss = jihad::protocols::seeker_serial;
namespace dv = jihad::drivers::seeker::gimbal_ir_serial;
using jihad::hal::HalStatus;

namespace {

constexpr double kDegToRad = 0.017453292519943295;

// ── MockSerial — canned RX queue + TX capture ──────────────────────────
class MockSerial : public jihad::hal::ISerial {
public:
    std::vector<std::uint8_t> rx;
    std::size_t               rx_pos {0};
    std::vector<std::uint8_t> tx;
    bool                      opened {true};

    HalStatus open(const char*, const jihad::hal::SerialConfig&) override {
        opened = true;
        return HalStatus::OK;
    }
    HalStatus close() override {
        opened = false;
        return HalStatus::OK;
    }
    HalStatus write(const std::uint8_t* data, std::size_t len, std::size_t* written) override {
        tx.insert(tx.end(), data, data + len);
        if (written) *written = len;
        return HalStatus::OK;
    }
    HalStatus read(std::uint8_t* buf, std::size_t cap, std::size_t* n) override {
        const std::size_t avail = rx.size() - rx_pos;
        const std::size_t take  = std::min(cap, avail);
        for (std::size_t i = 0; i < take; ++i) buf[i] = rx[rx_pos + i];
        rx_pos += take;
        if (n) *n = take;
        return HalStatus::OK;
    }
    std::size_t bytes_available() override { return rx.size() - rx_pos; }
    bool        is_open() const override { return opened; }
    const char* name() const override { return "mock_serial"; }
};

// Build a valid 35-byte RX status frame (sync + payload + CRC).
std::vector<std::uint8_t> make_rx_frame(std::int16_t yaw_cd, std::int16_t pitch_cd,
                                        std::uint8_t state, std::uint8_t ipu,
                                        std::uint8_t fire) {
    std::vector<std::uint8_t> f(ss::RX_FRAME_SIZE, 0);
    f[0] = ss::RX_SYNC1;
    f[1] = ss::RX_SYNC2;
    ss::write_le_i16(&f[ss::rx::YAW], yaw_cd);
    ss::write_le_i16(&f[ss::rx::PITCH], pitch_cd);
    f[ss::rx::STATE] = state;
    f[ss::rx::IPU]   = ipu;
    f[ss::rx::FIRE]  = fire;
    const std::uint16_t crc = ss::crc16_ccitt(f.data(), ss::RX_PAYLOAD_SIZE);
    f[ss::RX_PAYLOAD_SIZE]     = static_cast<std::uint8_t>(crc & 0xFFu);
    f[ss::RX_PAYLOAD_SIZE + 1] = static_cast<std::uint8_t>((crc >> 8) & 0xFFu);
    return f;
}

dv::GimbalIrSerialConfig default_cfg() {
    dv::GimbalIrSerialConfig c;
    c.centideg_per_deg = 100.0;
    c.az_min_rad = -0.5;
    c.az_max_rad =  0.5;
    c.el_min_rad = -0.5;
    c.el_max_rad =  0.5;
    return c;
}

}  // namespace

TEST(GimbalIrSeeker, InitRequiresOpenSerial) {
    dv::GimbalIrSerialDriver null_drv(nullptr, default_cfg());
    EXPECT_EQ(null_drv.init(), HalStatus::NOT_INITIALIZED);

    MockSerial serial;
    serial.close();
    dv::GimbalIrSerialDriver drv(&serial, default_cfg());
    EXPECT_EQ(drv.init(), HalStatus::DEVICE_ABSENT);

    serial.open(nullptr, jihad::hal::SerialConfig{});
    EXPECT_EQ(drv.init(), HalStatus::OK);
}

TEST(GimbalIrSeeker, ReadDecodesLosAnglesAndLock) {
    MockSerial serial;
    // yaw = 45.00°, pitch = -10.00°, lock bit set (ipu bit6).
    serial.rx = make_rx_frame(/*yaw_cd*/ 4500, /*pitch_cd*/ -1000,
                              /*state*/ 0x01, /*ipu*/ (1u << 6), /*fire*/ 0);
    dv::GimbalIrSerialDriver drv(&serial, default_cfg());
    ASSERT_EQ(drv.init(), HalStatus::OK);

    const auto f = drv.read();
    EXPECT_EQ(f.type, jihad::hal::SeekerType::IR);
    EXPECT_TRUE(f.gimballed);
    EXPECT_EQ(f.status, HalStatus::OK);
    EXPECT_NEAR(f.los_az_rad, 45.0 * kDegToRad, 1e-9);
    EXPECT_NEAR(f.los_el_rad, -10.0 * kDegToRad, 1e-9);
    EXPECT_TRUE(f.lock);
    EXPECT_EQ(drv.frames_ok(), 1u);
    EXPECT_EQ(drv.crc_errors(), 0u);
}

TEST(GimbalIrSeeker, ReadResyncsAfterLeadingGarbage) {
    MockSerial serial;
    serial.rx = {0x12, 0x00, 0xAA, 0x34};  // stray bytes before a real frame
    const auto frame = make_rx_frame(100, 200, 0x00, 0x00, 0);
    serial.rx.insert(serial.rx.end(), frame.begin(), frame.end());

    dv::GimbalIrSerialDriver drv(&serial, default_cfg());
    ASSERT_EQ(drv.init(), HalStatus::OK);
    const auto f = drv.read();
    EXPECT_EQ(f.status, HalStatus::OK);
    EXPECT_EQ(drv.frames_ok(), 1u);
    EXPECT_NEAR(f.los_az_rad, 1.0 * kDegToRad, 1e-9);   // 100 centideg = 1.00°
}

TEST(GimbalIrSeeker, CrcErrorIsRejectedFailLoud) {
    MockSerial serial;
    auto frame = make_rx_frame(1000, 0, 0x00, 0x00, 0);
    frame[ss::RX_PAYLOAD_SIZE] ^= 0xFFu;   // corrupt the CRC low byte
    serial.rx = frame;

    dv::GimbalIrSerialDriver drv(&serial, default_cfg());
    ASSERT_EQ(drv.init(), HalStatus::OK);
    const auto f = drv.read();
    EXPECT_EQ(drv.frames_ok(), 0u);
    EXPECT_GE(drv.crc_errors(), 1u);
    EXPECT_EQ(f.status, HalStatus::NOT_INITIALIZED);   // no valid frame yet
}

TEST(GimbalIrSeeker, SetGimbalCommandEmitsValidFrame) {
    MockSerial serial;
    dv::GimbalIrSerialDriver drv(&serial, default_cfg());
    ASSERT_EQ(drv.init(), HalStatus::OK);
    ASSERT_EQ(drv.set_mode(jihad::hal::SeekerMode::TRACK), HalStatus::OK);

    jihad::hal::GimbalCommand cmd;
    cmd.az_rad = 10.0 * kDegToRad;   // → 1000 centideg
    cmd.el_rad = -5.0 * kDegToRad;   // → -500 centideg
    cmd.slew_to_position = true;
    ASSERT_EQ(drv.set_gimbal_command(cmd), HalStatus::OK);

    ASSERT_EQ(serial.tx.size(), ss::TX_FRAME_SIZE);
    EXPECT_EQ(serial.tx[0], ss::TX_HEADER1);
    EXPECT_EQ(serial.tx[1], ss::TX_HEADER2);
    EXPECT_EQ(serial.tx[ss::tx::MODE],
              static_cast<std::uint8_t>(ss::SeekerProtoMode::Position));
    EXPECT_EQ(ss::read_le_i16(&serial.tx[ss::tx::YAW_VAL]), 1000);
    EXPECT_EQ(ss::read_le_i16(&serial.tx[ss::tx::PITCH_VAL]), -500);
    // control field (low 3 bits) reflects TRACK.
    EXPECT_EQ(serial.tx[ss::tx::CTRL] & 0x07u,
              static_cast<std::uint8_t>(ss::SeekerControl::Track));
    // CRC over bytes [0..17] must match the appended CRC.
    const std::uint16_t crc = ss::crc16_ccitt(serial.tx.data(), ss::TX_CRC_OFFSET);
    EXPECT_EQ(serial.tx[ss::TX_CRC_OFFSET],     static_cast<std::uint8_t>(crc & 0xFFu));
    EXPECT_EQ(serial.tx[ss::TX_CRC_OFFSET + 1], static_cast<std::uint8_t>((crc >> 8) & 0xFFu));
}

TEST(GimbalIrSeeker, GimbalCommandSaturatesToLimits) {
    MockSerial serial;
    dv::GimbalIrSerialDriver drv(&serial, default_cfg());
    ASSERT_EQ(drv.init(), HalStatus::OK);

    jihad::hal::GimbalCommand cmd;
    cmd.az_rad = 10.0;    // far beyond az_max_rad = 0.5 rad → must saturate
    cmd.el_rad = -10.0;   // far below el_min_rad = -0.5 rad
    ASSERT_EQ(drv.set_gimbal_command(cmd), HalStatus::OK);

    // 0.5 rad → 28.6479° → 2865 centideg (rounded).
    EXPECT_EQ(ss::read_le_i16(&serial.tx[ss::tx::YAW_VAL]), 2865);
    EXPECT_EQ(ss::read_le_i16(&serial.tx[ss::tx::PITCH_VAL]), -2865);
}
