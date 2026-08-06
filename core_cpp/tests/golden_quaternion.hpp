// AUTO-GENERATED — do not edit by hand.
// Source: core_cpp/tests/generate_golden.py
// Each value is a hex-encoded IEEE 754 double for bit-exact parity.
#pragma once
#include <array>
#include <cstdint>
#include <cstring>

namespace jihad::test::golden {

// Bit-exact double from uint64 bit pattern (C++17 compatible).
inline double from_bits(std::uint64_t b) noexcept {
    double d;
    std::memcpy(&d, &b, sizeof(double));
    return d;
}

// euler_to_quaternion(roll,pitch,yaw)->q[w,x,y,z]
struct EulerQuatCase { const char* name; double rpy[3]; double q[4]; };
inline const EulerQuatCase k_euler_to_quat[] = {
    { "zero", {from_bits(0x0000000000000000ULL), from_bits(0x0000000000000000ULL), from_bits(0x0000000000000000ULL)}, {from_bits(0x3ff0000000000000ULL), from_bits(0x0000000000000000ULL), from_bits(0x0000000000000000ULL), from_bits(0x0000000000000000ULL)} },
    { "pitch_45", {from_bits(0x0000000000000000ULL), from_bits(0x3fe921fb54442d18ULL), from_bits(0x0000000000000000ULL)}, {from_bits(0x3fed906bcf328d46ULL), from_bits(0x0000000000000000ULL), from_bits(0x3fd87de2a6aea963ULL), from_bits(0x0000000000000000ULL)} },
    { "yaw_90", {from_bits(0x0000000000000000ULL), from_bits(0x0000000000000000ULL), from_bits(0x3ff921fb54442d18ULL)}, {from_bits(0x3fe6a09e667f3bcdULL), from_bits(0x0000000000000000ULL), from_bits(0x0000000000000000ULL), from_bits(0x3fe6a09e667f3bccULL)} },
    { "roll_30", {from_bits(0x3fe0c152382d7365ULL), from_bits(0x0000000000000000ULL), from_bits(0x0000000000000000ULL)}, {from_bits(0x3feee8dd4748bf15ULL), from_bits(0x3fd0907dc1930690ULL), from_bits(0x0000000000000000ULL), from_bits(0x0000000000000000ULL)} },
    { "rpy_mixed", {from_bits(0x3fb999999999999aULL), from_bits(0x3fc999999999999aULL), from_bits(0x3fd3333333333333ULL)}, {from_bits(0x3fef77950eac853cULL), from_bits(0x3fa18bf12df6d910ULL), from_bits(0x3fbb242903b732c5ULL), from_bits(0x3fc26092b22ddaaeULL)} },
    { "rpy_neg", {from_bits(0xbfe0000000000000ULL), from_bits(0x3fe6666666666666ULL), from_bits(0xbff3333333333333ULL)}, {from_bits(0x3fe99233291a87aeULL), from_bits(0xbf7144e12b738640ULL), from_bits(0x3fd9f29e69b0a7eeULL), from_bits(0xbfdc68eb9b544a3eULL)} },
    { "rpy_large", {from_bits(0x4004000000000000ULL), from_bits(0xbff6666666666666ULL), from_bits(0x4008000000000000ULL)}, {from_bits(0xbfe2f7e6c6087702ULL), from_bits(0x3fd0410bd425bd00ULL), from_bits(0x3fe6b556867c552aULL), from_bits(0x3fd229fe5abd47d1ULL)} },
};

// quaternion_to_euler(q)->[roll,pitch,yaw]
struct QuatEulerCase { const char* name; double q[4]; double rpy[3]; };
inline const QuatEulerCase k_quat_to_euler[] = {
    { "zero", {from_bits(0x3ff0000000000000ULL), from_bits(0x0000000000000000ULL), from_bits(0x0000000000000000ULL), from_bits(0x0000000000000000ULL)}, {from_bits(0x0000000000000000ULL), from_bits(0x0000000000000000ULL), from_bits(0x0000000000000000ULL)} },
    { "pitch_45", {from_bits(0x3fed906bcf328d46ULL), from_bits(0x0000000000000000ULL), from_bits(0x3fd87de2a6aea963ULL), from_bits(0x0000000000000000ULL)}, {from_bits(0x0000000000000000ULL), from_bits(0x3fe921fb54442d19ULL), from_bits(0x0000000000000000ULL)} },
    { "yaw_90", {from_bits(0x3fe6a09e667f3bcdULL), from_bits(0x0000000000000000ULL), from_bits(0x0000000000000000ULL), from_bits(0x3fe6a09e667f3bccULL)}, {from_bits(0x0000000000000000ULL), from_bits(0x0000000000000000ULL), from_bits(0x3ff921fb54442d17ULL)} },
    { "roll_30", {from_bits(0x3feee8dd4748bf15ULL), from_bits(0x3fd0907dc1930690ULL), from_bits(0x0000000000000000ULL), from_bits(0x0000000000000000ULL)}, {from_bits(0x3fe0c152382d7365ULL), from_bits(0x0000000000000000ULL), from_bits(0x0000000000000000ULL)} },
    { "rpy_mixed", {from_bits(0x3fef77950eac853cULL), from_bits(0x3fa18bf12df6d910ULL), from_bits(0x3fbb242903b732c5ULL), from_bits(0x3fc26092b22ddaaeULL)}, {from_bits(0x3fb9999999999999ULL), from_bits(0x3fc999999999999aULL), from_bits(0x3fd3333333333334ULL)} },
    { "rpy_neg", {from_bits(0x3fe99233291a87aeULL), from_bits(0xbf7144e12b738640ULL), from_bits(0x3fd9f29e69b0a7eeULL), from_bits(0xbfdc68eb9b544a3eULL)}, {from_bits(0xbfdffffffffffffeULL), from_bits(0x3fe6666666666665ULL), from_bits(0xbff3333333333333ULL)} },
    { "rpy_large", {from_bits(0xbfe2f7e6c6087702ULL), from_bits(0x3fd0410bd425bd00ULL), from_bits(0x3fe6b556867c552aULL), from_bits(0x3fd229fe5abd47d1ULL)}, {from_bits(0x4004000000000000ULL), from_bits(0xbff6666666666662ULL), from_bits(0x4007ffffffffffffULL)} },
};

struct DegQuatCase { const char* name; double rpy_deg[3]; double q[4]; };
inline const DegQuatCase k_degrees_to_quat[] = {
    { "d_zero", {from_bits(0x0000000000000000ULL), from_bits(0x0000000000000000ULL), from_bits(0x0000000000000000ULL)}, {from_bits(0x3ff0000000000000ULL), from_bits(0x0000000000000000ULL), from_bits(0x0000000000000000ULL), from_bits(0x0000000000000000ULL)} },
    { "d_15deg_pitch", {from_bits(0x0000000000000000ULL), from_bits(0x402e000000000000ULL), from_bits(0x0000000000000000ULL)}, {from_bits(0x3fefb9ea92ec689bULL), from_bits(0x0000000000000000ULL), from_bits(0x3fc0b5150f6da2d0ULL), from_bits(0x0000000000000000ULL)} },
    { "d_45_30_60", {from_bits(0x4046800000000000ULL), from_bits(0x403e000000000000ULL), from_bits(0x404e000000000000ULL)}, {from_bits(0x3fea50cc9218acccULL), from_bits(0x3fc9ac0503920a00ULL), from_bits(0x3fd914f3d52059afULL), from_bits(0x3fd7112d54fecc50ULL)} },
    { "d_negative", {from_bits(0xc024000000000000ULL), from_bits(0xc039000000000000ULL), from_bits(0x4056800000000000ULL)}, {from_bits(0x3fe66f0fe5761c3fULL), from_bits(0x3fb7a0b52f08429fULL), from_bits(0xbfcb377f07b857a9ULL), from_bits(0x3fe59484c9084186ULL)} },
};

struct MulCase { const char* name; double a[4]; double b[4]; double r[4]; };
inline const MulCase k_quat_multiply[] = {
    { "ident_x_ident", {from_bits(0x3ff0000000000000ULL), from_bits(0x0000000000000000ULL), from_bits(0x0000000000000000ULL), from_bits(0x0000000000000000ULL)}, {from_bits(0x3ff0000000000000ULL), from_bits(0x0000000000000000ULL), from_bits(0x0000000000000000ULL), from_bits(0x0000000000000000ULL)}, {from_bits(0x3ff0000000000000ULL), from_bits(0x0000000000000000ULL), from_bits(0x0000000000000000ULL), from_bits(0x0000000000000000ULL)} },
    { "rot_x_ident", {from_bits(0x3fef77950eac853cULL), from_bits(0x3fa18bf12df6d910ULL), from_bits(0x3fbb242903b732c5ULL), from_bits(0x3fc26092b22ddaaeULL)}, {from_bits(0x3ff0000000000000ULL), from_bits(0x0000000000000000ULL), from_bits(0x0000000000000000ULL), from_bits(0x0000000000000000ULL)}, {from_bits(0x3fef77950eac853cULL), from_bits(0x3fa18bf12df6d910ULL), from_bits(0x3fbb242903b732c5ULL), from_bits(0x3fc26092b22ddaaeULL)} },
    { "two_general", {from_bits(0x3fee140d2490d9a6ULL), from_bits(0x3fcb9d508bcc649bULL), from_bits(0xbfa77fa2a2114a4aULL), from_bits(0x3fd0abacf9648e33ULL)}, {from_bits(0x3fee42a5e9c931a2ULL), from_bits(0xbf696d85015c2650ULL), from_bits(0x3fc41ec7522b2388ULL), from_bits(0xbfd2388c69d65a2fULL)}, {from_bits(0x3fef118931e64047ULL), from_bits(0x3fc62be48401cce2ULL), from_bits(0x3fc51d768301fdc0ULL), from_bits(0x3f89905d9b93fa40ULL)} },
    { "rotation_compose", {from_bits(0x3fed906bcf328d46ULL), from_bits(0x3fd87de2a6aea963ULL), from_bits(0x0000000000000000ULL), from_bits(0x0000000000000000ULL)}, {from_bits(0x3fed906bcf328d46ULL), from_bits(0x0000000000000000ULL), from_bits(0x3fd87de2a6aea963ULL), from_bits(0x0000000000000000ULL)}, {from_bits(0x3feb504f333f9de6ULL), from_bits(0x3fd6a09e667f3bcdULL), from_bits(0x3fd6a09e667f3bcdULL), from_bits(0x3fc2bec333018867ULL)} },
};

struct QuatRotCase { const char* name; double q[4]; double R[9]; };
inline const QuatRotCase k_quat_to_rotmat[] = {
    { "ident", {from_bits(0x3ff0000000000000ULL), from_bits(0x0000000000000000ULL), from_bits(0x0000000000000000ULL), from_bits(0x0000000000000000ULL)}, {from_bits(0x3ff0000000000000ULL), from_bits(0x0000000000000000ULL), from_bits(0x0000000000000000ULL), from_bits(0x0000000000000000ULL), from_bits(0x3ff0000000000000ULL), from_bits(0x0000000000000000ULL), from_bits(0x0000000000000000ULL), from_bits(0x0000000000000000ULL), from_bits(0x3ff0000000000000ULL)} },
    { "pitch_45", {from_bits(0x3fed906bcf328d46ULL), from_bits(0x0000000000000000ULL), from_bits(0x3fd87de2a6aea963ULL), from_bits(0x0000000000000000ULL)}, {from_bits(0x3fe6a09e667f3bccULL), from_bits(0x0000000000000000ULL), from_bits(0x3fe6a09e667f3bcdULL), from_bits(0x0000000000000000ULL), from_bits(0x3ff0000000000000ULL), from_bits(0x0000000000000000ULL), from_bits(0xbfe6a09e667f3bcdULL), from_bits(0x0000000000000000ULL), from_bits(0x3fe6a09e667f3bccULL)} },
    { "rpy_general", {from_bits(0x3fef77950eac853cULL), from_bits(0x3fa18bf12df6d910ULL), from_bits(0x3fbb242903b732c5ULL), from_bits(0x3fc26092b22ddaaeULL)}, {from_bits(0x3fedf61d8001ca88ULL), from_bits(0xbfd19b2b9cdfd336ULL), from_bits(0x3fcbf2ea1ea2ff64ULL), from_bits(0x3fd2894a1396fc5eULL), from_bits(0x3fee9b08c8197c7cULL), from_bits(0xbfa2ec0798e4667bULL), from_bits(0xbfc96dff233dd2bcULL), from_bits(0x3fb90c43c5af8ed0ULL), from_bits(0x3fef349866eb90bdULL)} },
    { "rpy_neg", {from_bits(0x3fe99233291a87aeULL), from_bits(0xbf7144e12b738640ULL), from_bits(0x3fd9f29e69b0a7eeULL), from_bits(0xbfdc68eb9b544a3eULL)}, {from_bits(0x3fd1bcc4a9c15a78ULL), from_bits(0x3fe697c2b3682dc4ULL), from_bits(0x3fe4dac1f96405c7ULL), from_bits(0xbfe6cfc5ac9fddaaULL), from_bits(0x3fe3633b48de084dULL), from_bits(0xbfd69af87cb70229ULL), from_bits(0xbfe49d6e694619b9ULL), from_bits(0xbfd777c3d94ae117ULL), from_bits(0x3fe57a91efca8fb2ULL)} },
};

struct RotQuatCase { const char* name; double R[9]; double q[4]; };
inline const RotQuatCase k_rotmat_to_quat[] = {
    { "ident", {from_bits(0x3ff0000000000000ULL), from_bits(0x0000000000000000ULL), from_bits(0x0000000000000000ULL), from_bits(0x0000000000000000ULL), from_bits(0x3ff0000000000000ULL), from_bits(0x0000000000000000ULL), from_bits(0x0000000000000000ULL), from_bits(0x0000000000000000ULL), from_bits(0x3ff0000000000000ULL)}, {from_bits(0x3ff0000000000000ULL), from_bits(0x0000000000000000ULL), from_bits(0x0000000000000000ULL), from_bits(0x0000000000000000ULL)} },
    { "pitch_45", {from_bits(0x3fe6a09e667f3bccULL), from_bits(0x0000000000000000ULL), from_bits(0x3fe6a09e667f3bcdULL), from_bits(0x0000000000000000ULL), from_bits(0x3ff0000000000000ULL), from_bits(0x0000000000000000ULL), from_bits(0xbfe6a09e667f3bcdULL), from_bits(0x0000000000000000ULL), from_bits(0x3fe6a09e667f3bccULL)}, {from_bits(0x3fed906bcf328d46ULL), from_bits(0x0000000000000000ULL), from_bits(0x3fd87de2a6aea963ULL), from_bits(0x0000000000000000ULL)} },
    { "rpy_general", {from_bits(0x3fedf61d8001ca88ULL), from_bits(0xbfd19b2b9cdfd336ULL), from_bits(0x3fcbf2ea1ea2ff64ULL), from_bits(0x3fd2894a1396fc5eULL), from_bits(0x3fee9b08c8197c7cULL), from_bits(0xbfa2ec0798e4667bULL), from_bits(0xbfc96dff233dd2bcULL), from_bits(0x3fb90c43c5af8ed0ULL), from_bits(0x3fef349866eb90bdULL)}, {from_bits(0x3fef77950eac853cULL), from_bits(0x3fa18bf12df6d911ULL), from_bits(0x3fbb242903b732c6ULL), from_bits(0x3fc26092b22ddaafULL)} },
    { "rpy_neg", {from_bits(0x3fd1bcc4a9c15a78ULL), from_bits(0x3fe697c2b3682dc4ULL), from_bits(0x3fe4dac1f96405c7ULL), from_bits(0xbfe6cfc5ac9fddaaULL), from_bits(0x3fe3633b48de084dULL), from_bits(0xbfd69af87cb70229ULL), from_bits(0xbfe49d6e694619b9ULL), from_bits(0xbfd777c3d94ae117ULL), from_bits(0x3fe57a91efca8fb2ULL)}, {from_bits(0x3fe99233291a87aeULL), from_bits(0xbf7144e12b738639ULL), from_bits(0x3fd9f29e69b0a7f0ULL), from_bits(0xbfdc68eb9b544a40ULL)} },
};

struct VelAlignedCase { const char* name; double v[3]; double q[4]; };
inline const VelAlignedCase k_velocity_aligned[] = {
    { "vel_north", {from_bits(0x4059000000000000ULL), from_bits(0x0000000000000000ULL), from_bits(0x0000000000000000ULL)}, {from_bits(0x3ff0000000000000ULL), from_bits(0x0000000000000000ULL), from_bits(0x0000000000000000ULL), from_bits(0x0000000000000000ULL)} },
    { "vel_north_east", {from_bits(0x4059000000000000ULL), from_bits(0x4049000000000000ULL), from_bits(0x0000000000000000ULL)}, {from_bits(0x3fef24db1094205bULL), from_bits(0x0000000000000000ULL), from_bits(0x0000000000000000ULL), from_bits(0x3fcd688b2ff4a8d9ULL)} },
    { "vel_climbing", {from_bits(0x4059000000000000ULL), from_bits(0x0000000000000000ULL), from_bits(0xc03e000000000000ULL)}, {from_bits(0x3fefa92b04a9f4fcULL), from_bits(0x0000000000000000ULL), from_bits(0x3fc2965825afc2b8ULL), from_bits(0x0000000000000000ULL)} },
    { "vel_diving", {from_bits(0x4059000000000000ULL), from_bits(0x0000000000000000ULL), from_bits(0x403e000000000000ULL)}, {from_bits(0x3fefa92b04a9f4fcULL), from_bits(0x0000000000000000ULL), from_bits(0xbfc2965825afc2b8ULL), from_bits(0x0000000000000000ULL)} },
    { "vel_below_threshold", {from_bits(0x4024000000000000ULL), from_bits(0x0000000000000000ULL), from_bits(0x0000000000000000ULL)}, {from_bits(0x3ff0000000000000ULL), from_bits(0x0000000000000000ULL), from_bits(0x0000000000000000ULL), from_bits(0x0000000000000000ULL)} },
};

}  // namespace jihad::test::golden
