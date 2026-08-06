// AUTO-GENERATED — do not edit by hand.
// Source: core_cpp/tests/generate_golden_geodesy.py
#pragma once
#include <array>
#include <cstdint>
#include <cstring>

namespace jihad::test::golden_geodesy {

inline double from_bits(std::uint64_t b) noexcept {
    double d;
    std::memcpy(&d, &b, sizeof(double));
    return d;
}

struct LlaEcefCase { const char* name; double lat; double lon; double alt; double ecef[3]; };
inline const LlaEcefCase k_lla_to_ecef[] = {
    { "equator_origin", from_bits(0x0000000000000000ULL), from_bits(0x0000000000000000ULL), from_bits(0x0000000000000000ULL), {from_bits(0x415854a640000000ULL), from_bits(0x0000000000000000ULL), from_bits(0x0000000000000000ULL)} },
    { "north_pole", from_bits(0x3ff921fb4f94cb87ULL), from_bits(0x0000000000000000ULL), from_bits(0x0000000000000000ULL), {from_bits(0x3fbc97fa02d7e0cdULL), from_bits(0x0000000000000000ULL), from_bits(0x41583fc4141c97d4ULL)} },
    { "riyadh", from_bits(0x3fdb9af89f135e78ULL), from_bits(0x3fea118301cffa62ULL), from_bits(0x4083200000000000ULL), {from_bits(0x414e59c85e402e46ULL), from_bits(0x415016fccbbefa59ULL), from_bits(0x414438d8473061e7ULL)} },
    { "makkah", from_bits(0x3fd7eddd9288eebfULL), from_bits(0x3fe63e3ed436b9e8ULL), from_bits(0x4071500000000000ULL), {from_bits(0x4151673eaacaa129ULL), from_bits(0x414d06d87d1fcb2cULL), from_bits(0x4141a9b1061639f9ULL)} },
    { "damascus", from_bits(0x3fe2b7b70e35a7b6ULL), from_bits(0x3fe442b7f9417052ULL), from_bits(0x4085e00000000000ULL), {from_bits(0x41505f4efed9da52ULL), from_bits(0x4148085a4a0845e1ULL), from_bits(0x414ab7d684528282ULL)} },
    { "south_lat_alt", from_bits(0xbfcbecde5da115a9ULL), from_bits(0x3ffeb7c166fdfe3aULL), from_bits(0x40c7700000000000ULL), {from_bits(0xc14048219a7ff310ULL), from_bits(0x41565dec5b0b1524ULL), from_bits(0xc134f76461e3f02eULL)} },
};

struct EcefLlaCase { const char* name; double ecef[3]; double lla[3]; };
inline const EcefLlaCase k_ecef_to_lla[] = {
    { "equator_origin", {from_bits(0x415854a640000000ULL), from_bits(0x0000000000000000ULL), from_bits(0x0000000000000000ULL)}, {from_bits(0x0000000000000000ULL), from_bits(0x0000000000000000ULL), from_bits(0x0000000000000000ULL)} },
    { "north_pole", {from_bits(0x3fbc97fa02d7e0cdULL), from_bits(0x0000000000000000ULL), from_bits(0x41583fc4141c97d4ULL)}, {from_bits(0x3ff921fb4f94cb87ULL), from_bits(0x0000000000000000ULL), from_bits(0x0000000000000000ULL)} },
    { "riyadh", {from_bits(0x414e59c85e402e46ULL), from_bits(0x415016fccbbefa59ULL), from_bits(0x414438d8473061e7ULL)}, {from_bits(0x3fdb9af89f135e7bULL), from_bits(0x3fea118301cffa62ULL), from_bits(0x4083200000002000ULL)} },
    { "makkah", {from_bits(0x4151673eaacaa129ULL), from_bits(0x414d06d87d1fcb2cULL), from_bits(0x4141a9b1061639f9ULL)}, {from_bits(0x3fd7eddd9288eec1ULL), from_bits(0x3fe63e3ed436b9e8ULL), from_bits(0x4071500000000000ULL)} },
    { "damascus", {from_bits(0x41505f4efed9da52ULL), from_bits(0x4148085a4a0845e1ULL), from_bits(0x414ab7d684528282ULL)}, {from_bits(0x3fe2b7b70e35a7b8ULL), from_bits(0x3fe442b7f9417051ULL), from_bits(0x4085e00000002000ULL)} },
    { "south_lat_alt", {from_bits(0xc14048219a7ff310ULL), from_bits(0x41565dec5b0b1524ULL), from_bits(0xc134f76461e3f02eULL)}, {from_bits(0xbfcbecde5da11648ULL), from_bits(0x3ffeb7c166fdfe3aULL), from_bits(0x40c7700000000e00ULL)} },
};

struct RotEcefNedCase { const char* name; double lat; double lon; double R[9]; };
inline const RotEcefNedCase k_rot_ecef_to_ned[] = {
    { "equator_origin", from_bits(0x0000000000000000ULL), from_bits(0x0000000000000000ULL), {from_bits(0x8000000000000000ULL), from_bits(0x8000000000000000ULL), from_bits(0x3ff0000000000000ULL), from_bits(0x8000000000000000ULL), from_bits(0x3ff0000000000000ULL), from_bits(0x0000000000000000ULL), from_bits(0xbff0000000000000ULL), from_bits(0x8000000000000000ULL), from_bits(0x8000000000000000ULL)} },
    { "north_pole", from_bits(0x3ff921fb4f94cb87ULL), from_bits(0x0000000000000000ULL), {from_bits(0xbfefffffffffffffULL), from_bits(0x8000000000000000ULL), from_bits(0x3e52bd86451a6263ULL), from_bits(0x8000000000000000ULL), from_bits(0x3ff0000000000000ULL), from_bits(0x0000000000000000ULL), from_bits(0xbe52bd86451a6263ULL), from_bits(0x8000000000000000ULL), from_bits(0xbfefffffffffffffULL)} },
    { "riyadh", from_bits(0x3fdb9af89f135e78ULL), from_bits(0x3fea118301cffa62ULL), {from_bits(0xbfd25be9c93b5c5fULL), from_bits(0xbfd3771efbd5cf33ULL), from_bits(0x3fed11afad836204ULL), from_bits(0xbfe7477debeba870ULL), from_bits(0x3fe5f4cb2859af84ULL), from_bits(0x0000000000000000ULL), from_bits(0xbfe3f1fab2434b12ULL), from_bits(0xbfe525a7e5e59cc5ULL), from_bits(0xbfdac1ddfb7a6236ULL)} },
    { "makkah", from_bits(0x3fd7eddd9288eebfULL), from_bits(0x3fe63e3ed436b9e8ULL), {from_bits(0xbfd1f3c1de9dd8ddULL), from_bits(0xbfcdf1346562f3ceULL), from_bits(0x3fedca08ebf10f40ULL), from_bits(0xbfe47ea7f68646c9ULL), from_bits(0x3fe893614f023e25ULL), from_bits(0x0000000000000000ULL), from_bits(0xbfe6e0b95fe88e82ULL), from_bits(0xbfe3142d72746286ULL), from_bits(0xbfd760219454ee5fULL)} },
    { "damascus", from_bits(0x3fe2b7b70e35a7b6ULL), from_bits(0x3fe442b7f9417052ULL), {from_bits(0xbfdc7cce286b26daULL), from_bits(0xbfd4e87e89083f82ULL), from_bits(0x3feaae1a7aca85c0ULL), from_bits(0xbfe2ef104bfc0e9eULL), from_bits(0x3fe9cc2730236e56ULL), from_bits(0x0000000000000000ULL), from_bits(0xbfe5823b450ffb5dULL), from_bits(0xbfdf9281a27ced11ULL), from_bits(0xbfe1ab1cec6a2cc3ULL)} },
    { "south_lat_alt", from_bits(0xbfcbecde5da115a9ULL), from_bits(0x3ffeb7c166fdfe3aULL), {from_bits(0xbfb2f36a10f2982dULL), from_bits(0x3fca08935dc9634dULL), from_bits(0x3fef3dd11fb974b6ULL), from_bits(0xbfee11f642522d1cULL), from_bits(0xbfd5e3a8748a0bf5ULL), from_bits(0x0000000000000000ULL), from_bits(0x3fd55ed4369b830eULL), from_bits(0xbfed5b7d50ce1596ULL), from_bits(0x3fcbb44b13b62571ULL)} },
};

struct EarthRateCase { const char* name; double lat; double omega[3]; };
inline const EarthRateCase k_earth_rotation_rate_ned[] = {
    { "lat_0", from_bits(0x0000000000000000ULL), {from_bits(0x3f131da7f8ecf4c8ULL), from_bits(0x0000000000000000ULL), from_bits(0x8000000000000000ULL)} },
    { "lat_1", from_bits(0x3fd0c152382d7365ULL), {from_bits(0x3f1276e8aa902c1eULL), from_bits(0x0000000000000000ULL), from_bits(0xbef3ca491fa2f497ULL)} },
    { "lat_2", from_bits(0x3fe0c152382d7365ULL), {from_bits(0x3f108e07d13bd868ULL), from_bits(0x0000000000000000ULL), from_bits(0xbf031da7f8ecf4c7ULL)} },
    { "lat_3", from_bits(0x3fe921fb54442d18ULL), {from_bits(0x3f0b08acc54eddf1ULL), from_bits(0x0000000000000000ULL), from_bits(0xbf0b08acc54eddf0ULL)} },
    { "lat_4", from_bits(0x3ff0c152382d7365ULL), {from_bits(0x3f031da7f8ecf4c9ULL), from_bits(0x0000000000000000ULL), from_bits(0xbf108e07d13bd867ULL)} },
    { "lat_5", from_bits(0x3ff657184ae74487ULL), {from_bits(0x3eea8e321df45944ULL), from_bits(0x0000000000000000ULL), from_bits(0xbf12d34f7d8917a7ULL)} },
};

struct NedFrameRateCase { const char* name; double lat; double lon; double alt; double vel[3]; double omega[3]; };
inline const NedFrameRateCase k_ned_frame_rotation_rate[] = {
    { "equator_n100", from_bits(0x0000000000000000ULL), from_bits(0x0000000000000000ULL), from_bits(0x0000000000000000ULL), {from_bits(0x4059000000000000ULL), from_bits(0x0000000000000000ULL), from_bits(0x0000000000000000ULL)}, {from_bits(0x3f131da7f8ecf4c8ULL), from_bits(0xbef08d0baf473ea4ULL), from_bits(0x8000000000000000ULL)} },
    { "riyadh_ne", from_bits(0x3fdb99f115e31b74ULL), from_bits(0x3fea10c103f001f1ULL), from_bits(0x40b3880000000000ULL), {from_bits(0x4072c00000000000ULL), from_bits(0x4059000000000000ULL), from_bits(0xc049000000000000ULL)}, {from_bits(0x3f15784d18189309ULL), from_bits(0xbf08c36cd4f8dedbULL), from_bits(0xbf03c25b567a76aaULL)} },
    { "polar_slow", from_bits(0x3ff7bc89cf95b8d0ULL), from_bits(0x0000000000000000ULL), from_bits(0x408f400000000000ULL), {from_bits(0x4024000000000000ULL), from_bits(0x4014000000000000ULL), from_bits(0x0000000000000000ULL)}, {from_bits(0x3eddeef7de867e9cULL), from_bits(0xbeba36c77a565bbbULL), from_bits(0xbf1562420b5725b6ULL)} },
};

struct GeodesicCase { const char* name; double lat1; double lon1; double lat2; double lon2; double dist; };
inline const GeodesicCase k_geodesic_distance[] = {
    { "identical", from_bits(0x0000000000000000ULL), from_bits(0x0000000000000000ULL), from_bits(0x0000000000000000ULL), from_bits(0x0000000000000000ULL), from_bits(0x0000000000000000ULL) },
    { "riyadh_makkah", from_bits(0x3fdb9af89f135e78ULL), from_bits(0x3fea118301cffa62ULL), from_bits(0x3fd7eddd9288eebfULL), from_bits(0x3fe63e3ed436b9e8ULL), from_bits(0x412820e2a3888073ULL) },
    { "london_paris", from_bits(0x3fecc4648875abafULL), from_bits(0xbf6245c318a590c5ULL), from_bits(0x3feb496366e29f4fULL), from_bits(0x3fa504fb648a2c77ULL), from_bits(0x4114fdcc7af90d48ULL) },
    { "equator_dx", from_bits(0x0000000000000000ULL), from_bits(0x0000000000000000ULL), from_bits(0x0000000000000000ULL), from_bits(0x3f91df46a2529d39ULL), from_bits(0x40fb2d77da49feafULL) },
};

struct GravityConstCase { double mass; double force[3]; };
inline const GravityConstCase k_gravity_constant[] = {
    { from_bits(0x3ff0000000000000ULL), {from_bits(0x0000000000000000ULL), from_bits(0x0000000000000000ULL), from_bits(0x40239d013a92a305ULL)} },
    { from_bits(0x4059000000000000ULL), {from_bits(0x0000000000000000ULL), from_bits(0x0000000000000000ULL), from_bits(0x408ea551eb851eb8ULL)} },
    { from_bits(0x40b3880000000000ULL), {from_bits(0x0000000000000000ULL), from_bits(0x0000000000000000ULL), from_bits(0x40e7f12800000000ULL)} },
};

struct GravitySomiglianaCase { double lat; double alt; double mass; double force[3]; };
inline const GravitySomiglianaCase k_gravity_somigliana[] = {
    { from_bits(0x0000000000000000ULL), from_bits(0x0000000000000000ULL), from_bits(0x4059000000000000ULL), {from_bits(0x0000000000000000ULL), from_bits(0x0000000000000000ULL), from_bits(0x408e9042a0f88893ULL)} },
    { from_bits(0x3fe921fb54442d18ULL), from_bits(0x408f400000000000ULL), from_bits(0x4059000000000000ULL), {from_bits(0x0000000000000000ULL), from_bits(0x0000000000000000ULL), from_bits(0x408ea27fb40bc498ULL)} },
    { from_bits(0x3ff0c152382d7365ULL), from_bits(0x40c3880000000000ULL), from_bits(0x4049000000000000ULL), {from_bits(0x0000000000000000ULL), from_bits(0x0000000000000000ULL), from_bits(0x407e96c46ca9d677ULL)} },
    { from_bits(0xbfe0c152382d7365ULL), from_bits(0x40e86a0000000000ULL), from_bits(0x4069000000000000ULL), {from_bits(0x0000000000000000ULL), from_bits(0x0000000000000000ULL), from_bits(0x409e21312b41e4abULL)} },
};

struct GravityEcefCase { const char* name; double pos_ecef[3]; double mass; double force_j2_ned[3]; double force_j2j3j4_ned[3]; };
inline const GravityEcefCase k_gravity_ecef_inputs[] = {
    { "riyadh_500km", {from_bits(0x41505cdbe1bc0621ULL), from_bits(0x4151594584dfea02ULL), from_bits(0x4145d0a105b187b3ULL)}, from_bits(0x408f400000000000ULL), {from_bits(0x402600d6828f4224ULL), from_bits(0xbd72fdefa820aaa8ULL), from_bits(0x40c07c243964a2f6ULL)}, {from_bits(0x4025f680c28b67b5ULL), from_bits(0xbd67784c3ada2113ULL), from_bits(0x40c07c2908aba0f2ULL)} },
    { "equator_1000km", {from_bits(0x415c253640000000ULL), from_bits(0x0000000000000000ULL), from_bits(0x0000000000000000ULL)}, from_bits(0x4059000000000000ULL), {from_bits(0x0000000000000000ULL), from_bits(0x0000000000000000ULL), from_bits(0x4086e8e7f3d78b0eULL)}, {from_bits(0xbf5d6fbf4b3b1363ULL), from_bits(0x0000000000000000ULL), from_bits(0x4086e8e568796327ULL)} },
    { "polar_2000km", {from_bits(0x4136411d39e49099ULL), from_bits(0x0000000000000000ULL), from_bits(0x415f64499de432bbULL)}, from_bits(0x407f400000000000ULL), {from_bits(0x3ff91b0035b40302ULL), from_bits(0x0000000000000000ULL), from_bits(0x40a6408801b6e5beULL)}, {from_bits(0x3ff932a2aff88678ULL), from_bits(0x0000000000000000ULL), from_bits(0x40a6407e99bf0681ULL)} },
};

struct EcefAccelCase { const char* name; double v[3]; double pos[3]; double a_coriolis[3]; double a_centrifugal[3]; };
inline const EcefAccelCase k_ecef_accel[] = {
    { "equatorial", {from_bits(0x4059000000000000ULL), from_bits(0x0000000000000000ULL), from_bits(0x0000000000000000ULL)}, {from_bits(0x415855a040000000ULL), from_bits(0x0000000000000000ULL), from_bits(0x0000000000000000ULL)}, {from_bits(0x8000000000000000ULL), from_bits(0xbf8dde5674f23e78ULL), from_bits(0x8000000000000000ULL)}, {from_bits(0x3fa15e18f4d5c664ULL), from_bits(0x8000000000000000ULL), from_bits(0x8000000000000000ULL)} },
    { "polar", {from_bits(0x0000000000000000ULL), from_bits(0x4059000000000000ULL), from_bits(0x0000000000000000ULL)}, {from_bits(0x412106146e13ffc8ULL), from_bits(0x0000000000000000ULL), from_bits(0x415828f543c17badULL)}, {from_bits(0x3f8dde5674f23e78ULL), from_bits(0x8000000000000000ULL), from_bits(0x8000000000000000ULL)}, {from_bits(0x3f684cbded129486ULL), from_bits(0x8000000000000000ULL), from_bits(0x8000000000000000ULL)} },
    { "mid_lat", {from_bits(0x4069000000000000ULL), from_bits(0x4049000000000000ULL), from_bits(0xc03e000000000000ULL)}, {from_bits(0x414ddf4929e097b1ULL), from_bits(0x41413f299a6a935eULL), from_bits(0x415121a0fc565fc5ULL)}, {from_bits(0x3f7dde5674f23e78ULL), from_bits(0xbf9dde5674f23e78ULL), from_bits(0x8000000000000000ULL)}, {from_bits(0x3f9551e2650454e6ULL), from_bits(0x3f889e38d51d1404ULL), from_bits(0x8000000000000000ULL)} },
};

}  // namespace jihad::test::golden_geodesy
