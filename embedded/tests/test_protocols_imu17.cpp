// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only
// @req SR-HAL-003

#include <gtest/gtest.h>

#include "embedded/protocols/imu_17byte.hpp"

using namespace jihad::protocols;

TEST(Imu17, BuildAndParseRoundTrip)
{
    int16_t in[7] = {100, -200, 300, -400, 500, -600, 700};
    uint8_t buf[imu17::FRAME_SIZE];
    imu17::build_frame(in, buf);
    EXPECT_EQ(buf[0], imu17::SYNC1);
    EXPECT_EQ(buf[1], imu17::SYNC2);

    auto out = imu17::parse_frame(buf);
    ASSERT_TRUE(out.valid);
    for (int i = 0; i < 7; ++i) EXPECT_EQ(out.raw[i], in[i]);
}

TEST(Imu17, RejectsBadSync)
{
    int16_t in[7] = {1, 2, 3, 4, 5, 6, 7};
    uint8_t buf[imu17::FRAME_SIZE];
    imu17::build_frame(in, buf);
    buf[0] = 0x00;
    auto out = imu17::parse_frame(buf);
    EXPECT_FALSE(out.valid);
}

TEST(Imu17, RejectsBadXor)
{
    int16_t in[7] = {1, 2, 3, 4, 5, 6, 7};
    uint8_t buf[imu17::FRAME_SIZE];
    imu17::build_frame(in, buf);
    buf[16] ^= 0xFF;
    EXPECT_FALSE(imu17::parse_frame(buf).valid);
}

TEST(Imu17, StreamingParserAlignsAfterDesync)
{
    int16_t in[7] = {10, 20, 30, 40, 50, 60, 70};
    uint8_t frame[imu17::FRAME_SIZE];
    imu17::build_frame(in, frame);

    imu17::FrameParser p;
    int hits = 0;
    p.set_callback([](const imu17::ParsedSample&, void* ud) {
        (*static_cast<int*>(ud))++;
    }, &hits);

    // garbage prefix
    uint8_t junk[5] = {0x12, 0x34, 0x56, 0x78, 0x9A};
    p.feed(junk, sizeof(junk));
    p.feed(frame, sizeof(frame));
    p.feed(frame, sizeof(frame));
    EXPECT_EQ(hits, 2);
    EXPECT_EQ(p.messages_ok(), 2u);
}

TEST(Imu17, EngineeringConversion)
{
    int16_t raw[7] = {1, 0, 0, 0, 0, 1250, 0};
    double gyro[3] = {0}, accel[3] = {0}, t = 0;
    imu17::to_engineering(raw, gyro, accel, &t);
    // gyro x: 1 LSB * 0.02 °/s * (pi/180)
    EXPECT_NEAR(gyro[0], 0.02 * 0.017453292519943295, 1e-12);
    // accel z: 1250 LSB * 0.0008 g * 9.80665
    EXPECT_NEAR(accel[2], 1250.0 * 0.0008 * 9.80665, 1e-9);
}
