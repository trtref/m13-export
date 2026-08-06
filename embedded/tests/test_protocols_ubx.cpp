// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only
// @req SR-HAL-003

#include <cstring>
#include <gtest/gtest.h>

#include "embedded/protocols/ubx_parser.hpp"

using namespace jihad::protocols::ubx;

namespace {

void put_u32(uint8_t* p, uint32_t v) { std::memcpy(p, &v, 4); }
void put_i32(uint8_t* p, int32_t v)  { std::memcpy(p, &v, 4); }
void put_u16(uint8_t* p, uint16_t v) { std::memcpy(p, &v, 2); }

}  // namespace

TEST(Ubx, DecodeNavPvt)
{
    uint8_t pl[92] = {};
    put_u32(pl + 0,  123456);                 // iTOW
    put_u16(pl + 4,  2026);                   // year
    pl[6] = 5; pl[7] = 1; pl[8] = 12; pl[9] = 30; pl[10] = 0;
    pl[20] = 3;                               // fix_type 3D
    pl[23] = 12;                              // num_sv
    put_i32(pl + 24, 514560000);              // lon = 51.456 deg
    put_i32(pl + 28, 321230000);              // lat = 32.123 deg
    put_i32(pl + 32, 1500000);                // height ellipsoid
    put_i32(pl + 36, 1480000);                // height MSL
    put_u32(pl + 40, 1500);                   // hAcc
    put_u32(pl + 44, 2000);                   // vAcc
    put_i32(pl + 48, 1000);                   // velN  = 1.0 m/s
    put_i32(pl + 52, 2000);                   // velE
    put_i32(pl + 56, -3000);                  // velD
    put_u16(pl + 76, 250);                    // pDOP = 2.50

    auto v = decode_pvt(pl, sizeof(pl));
    ASSERT_TRUE(v.valid);
    EXPECT_EQ(v.fix_type, 3u);
    EXPECT_NEAR(v.lon_deg, 51.456, 1e-7);
    EXPECT_NEAR(v.lat_deg, 32.123, 1e-7);
    EXPECT_NEAR(v.height_msl_m, 1480.0, 1e-3);
    EXPECT_NEAR(v.vel_n_m_s, 1.0, 1e-6);
    EXPECT_NEAR(v.vel_d_m_s, -3.0, 1e-6);
    EXPECT_EQ(v.num_sv, 12u);
    EXPECT_NEAR(v.pdop, 2.5, 1e-9);
}

TEST(Ubx, DecodeNavDop)
{
    uint8_t pl[18] = {};
    put_u16(pl + 4, 100);     // gDOP=1.00
    put_u16(pl + 6, 250);     // pDOP=2.50
    put_u16(pl + 12, 150);    // hDOP=1.50
    put_u16(pl + 10, 200);    // vDOP=2.00
    auto d = decode_dop(pl, sizeof(pl));
    ASSERT_TRUE(d.valid);
    EXPECT_NEAR(d.gdop, 1.0, 1e-9);
    EXPECT_NEAR(d.pdop, 2.5, 1e-9);
    EXPECT_NEAR(d.hdop, 1.5, 1e-9);
    EXPECT_NEAR(d.vdop, 2.0, 1e-9);
}
