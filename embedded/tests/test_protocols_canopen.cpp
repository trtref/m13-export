// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only
// @req SR-HAL-003

#include <gtest/gtest.h>

#include "embedded/protocols/canopen_servo.hpp"

using namespace jihad::protocols::canopen;

TEST(Canopen, SdoIdsForNodeId)
{
    EXPECT_EQ(sdo_rx_id(1), 0x601u);
    EXPECT_EQ(sdo_tx_id(1), 0x581u);
    EXPECT_EQ(tpdo1_id(2),  0x182u);
}

TEST(Canopen, BuildSdoWriteInt32)
{
    auto f = build_sdo_write_int32(/*node*/3, /*idx*/0x6003, /*sub*/0, /*val*/0x12345678);
    EXPECT_EQ(f.id, 0x603u);
    EXPECT_EQ(f.dlc, 8);
    EXPECT_EQ(f.data[0], SDO_DOWNLOAD_INIT_4);
    EXPECT_EQ(f.data[1], 0x03);    // index lo
    EXPECT_EQ(f.data[2], 0x60);    // index hi
    EXPECT_EQ(f.data[3], 0x00);    // subindex
    EXPECT_EQ(f.data[4], 0x78);
    EXPECT_EQ(f.data[5], 0x56);
    EXPECT_EQ(f.data[6], 0x34);
    EXPECT_EQ(f.data[7], 0x12);
}

TEST(Canopen, ParseSdoResponseInt32)
{
    jihad::hal::CanFrame f;
    f.id  = 0x583;
    f.dlc = 8;
    f.data = {SDO_UPLOAD_RESP_4, 0x04, 0x60, 0x00, 0x78, 0x56, 0x34, 0x12};
    auto r = parse_sdo_response_int32(f);
    EXPECT_TRUE(r.ok);
    EXPECT_EQ(r.index, 0x6004u);
    EXPECT_EQ(r.subindex, 0u);
    EXPECT_EQ(r.value, 0x12345678);
}

TEST(Canopen, TargetPositionHelper)
{
    auto f = target_position_cmd(2, /*counts=*/-12345);
    EXPECT_EQ(f.id, 0x602u);
    EXPECT_EQ(f.data[0], SDO_DOWNLOAD_INIT_4);
    EXPECT_EQ(f.data[1], 0x03);
    EXPECT_EQ(f.data[2], 0x60);
}
