#!/usr/bin/env python3
"""Generate golden-master test data for C++ geodesy + gravity bit-exact validation.

Reads Python EarthModel from `equations_of_motion.py` and emits a C++ header
with bit-exact (hex-encoded IEEE-754) inputs/outputs.
"""
from __future__ import annotations

import struct
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
PYROOT = HERE.parent.parent / "6DOF_v4_pure"
if str(PYROOT) not in sys.path:
    sys.path.insert(0, str(PYROOT))

import numpy as np
from dynamics.equations_of_motion import EarthModel


def f64_hex(x) -> str:
    bits = struct.unpack("<Q", struct.pack("<d", float(x)))[0]
    return f"0x{bits:016x}ULL"


def emit_header() -> list[str]:
    out: list[str] = []
    out.append("// AUTO-GENERATED — do not edit by hand.")
    out.append("// Source: core_cpp/tests/generate_golden_geodesy.py")
    out.append("#pragma once")
    out.append("#include <array>")
    out.append("#include <cstdint>")
    out.append("#include <cstring>")
    out.append("")
    out.append("namespace jihad::test::golden_geodesy {")
    out.append("")
    out.append("inline double from_bits(std::uint64_t b) noexcept {")
    out.append("    double d;")
    out.append("    std::memcpy(&d, &b, sizeof(double));")
    out.append("    return d;")
    out.append("}")
    out.append("")
    return out


def fmt_v3(v):
    v = np.asarray(v).flatten()
    parts = ", ".join(f"from_bits({f64_hex(x)})" for x in v)
    return "{" + parts + "}"


def fmt_m3(m):
    flat = np.asarray(m).flatten()
    parts = ", ".join(f"from_bits({f64_hex(x)})" for x in flat)
    return "{" + parts + "}"


def emit_cases(out: list[str]):
    em = EarthModel()  # origin = (0,0,0)

    # 1. lla_to_ecef cases
    lla_cases = [
        ("equator_origin", 0.0, 0.0, 0.0),
        ("north_pole",     np.radians(89.999999), 0.0, 0.0),
        ("riyadh",         np.radians(24.7136), np.radians(46.6753), 612.0),
        ("makkah",         np.radians(21.4225), np.radians(39.8262), 277.0),
        ("damascus",       np.radians(33.5138), np.radians(36.2765), 700.0),
        ("south_lat_alt",  np.radians(-12.5), np.radians(110.0), 12000.0),
    ]
    out.append("struct LlaEcefCase { const char* name; double lat; double lon; double alt; double ecef[3]; };")
    out.append("inline const LlaEcefCase k_lla_to_ecef[] = {")
    for name, lat, lon, alt in lla_cases:
        ecef = em.lla_to_ecef(lat, lon, alt)
        out.append(f"    {{ \"{name}\", from_bits({f64_hex(lat)}), from_bits({f64_hex(lon)}), from_bits({f64_hex(alt)}), {fmt_v3(ecef)} }},")
    out.append("};")
    out.append("")

    # 2. ecef_to_lla (round-trip from above)
    out.append("struct EcefLlaCase { const char* name; double ecef[3]; double lla[3]; };")
    out.append("inline const EcefLlaCase k_ecef_to_lla[] = {")
    for name, lat, lon, alt in lla_cases:
        ecef = em.lla_to_ecef(lat, lon, alt)
        lla_back = em.ecef_to_lla(ecef[0], ecef[1], ecef[2])
        out.append(f"    {{ \"{name}\", {fmt_v3(ecef)}, {fmt_v3(lla_back)} }},")
    out.append("};")
    out.append("")

    # 3. rot_ecef_to_ned cases
    out.append("struct RotEcefNedCase { const char* name; double lat; double lon; double R[9]; };")
    out.append("inline const RotEcefNedCase k_rot_ecef_to_ned[] = {")
    for name, lat, lon, _ in lla_cases:
        R = em.rot_ecef_to_ned(lat, lon)
        out.append(f"    {{ \"{name}\", from_bits({f64_hex(lat)}), from_bits({f64_hex(lon)}), {fmt_m3(R)} }},")
    out.append("};")
    out.append("")

    # 4. earth_rotation_rate_ned
    out.append("struct EarthRateCase { const char* name; double lat; double omega[3]; };")
    out.append("inline const EarthRateCase k_earth_rotation_rate_ned[] = {")
    lat_samples = [0.0, np.radians(15.0), np.radians(30.0), np.radians(45.0), np.radians(60.0), np.radians(80.0)]
    for i, lat in enumerate(lat_samples):
        omega = em.earth_rotation_rate_ned(lat)
        out.append(f"    {{ \"lat_{i}\", from_bits({f64_hex(lat)}), {fmt_v3(omega)} }},")
    out.append("};")
    out.append("")

    # 5. ned_frame_rotation_rate
    out.append("struct NedFrameRateCase { const char* name; double lat; double lon; double alt; double vel[3]; double omega[3]; };")
    out.append("inline const NedFrameRateCase k_ned_frame_rotation_rate[] = {")
    rate_cases = [
        ("equator_n100",   0.0, 0.0, 0.0, np.array([100.0, 0.0, 0.0])),
        ("riyadh_ne",      np.radians(24.71), np.radians(46.67), 5000.0, np.array([300.0, 100.0, -50.0])),
        ("polar_slow",     np.radians(85.0), np.radians(0.0), 1000.0, np.array([10.0, 5.0, 0.0])),
    ]
    for name, lat, lon, alt, vel in rate_cases:
        omega = em.ned_frame_rotation_rate(lat, lon, alt, vel)
        out.append(f"    {{ \"{name}\", from_bits({f64_hex(lat)}), from_bits({f64_hex(lon)}), from_bits({f64_hex(alt)}), {fmt_v3(vel)}, {fmt_v3(omega)} }},")
    out.append("};")
    out.append("")

    # 6. geodesic_distance (Vincenty)
    out.append("struct GeodesicCase { const char* name; double lat1; double lon1; double lat2; double lon2; double dist; };")
    out.append("inline const GeodesicCase k_geodesic_distance[] = {")
    geo_cases = [
        ("identical",      0.0, 0.0, 0.0, 0.0),
        ("riyadh_makkah",  np.radians(24.7136), np.radians(46.6753), np.radians(21.4225), np.radians(39.8262)),
        ("london_paris",   np.radians(51.5074), np.radians(-0.1278), np.radians(48.8566), np.radians(2.3522)),
        ("equator_dx",     0.0, 0.0, 0.0, np.radians(1.0)),
    ]
    for name, lat1, lon1, lat2, lon2 in geo_cases:
        d = em.geodesic_distance(lat1, lon1, lat2, lon2)
        out.append(f"    {{ \"{name}\", from_bits({f64_hex(lat1)}), from_bits({f64_hex(lon1)}), from_bits({f64_hex(lat2)}), from_bits({f64_hex(lon2)}), from_bits({f64_hex(d)}) }},")
    out.append("};")
    out.append("")

    # 7. gravity_constant
    out.append("struct GravityConstCase { double mass; double force[3]; };")
    out.append("inline const GravityConstCase k_gravity_constant[] = {")
    for mass in [1.0, 100.0, 5000.0]:
        f = em.gravity_constant(mass)
        out.append(f"    {{ from_bits({f64_hex(mass)}), {fmt_v3(f)} }},")
    out.append("};")
    out.append("")

    # 8. gravity_somigliana
    out.append("struct GravitySomiglianaCase { double lat; double alt; double mass; double force[3]; };")
    out.append("inline const GravitySomiglianaCase k_gravity_somigliana[] = {")
    soms = [
        (0.0, 0.0, 100.0),
        (np.radians(45.0), 1000.0, 100.0),
        (np.radians(60.0), 10000.0, 50.0),
        (np.radians(-30.0), 50000.0, 200.0),
    ]
    for lat, alt, mass in soms:
        f = em.gravity_somigliana(lat, alt, mass)
        out.append(f"    {{ from_bits({f64_hex(lat)}), from_bits({f64_hex(alt)}), from_bits({f64_hex(mass)}), {fmt_v3(f)} }},")
    out.append("};")
    out.append("")

    # 9. gravity_j2 (NED) and gravity_j2_j3_j4
    out.append("struct GravityEcefCase { const char* name; double pos_ecef[3]; double mass; double force_j2_ned[3]; double force_j2j3j4_ned[3]; };")
    out.append("inline const GravityEcefCase k_gravity_ecef_inputs[] = {")
    altitudes = [
        ("riyadh_500km",  np.radians(24.7136), np.radians(46.6753), 500_000.0, 1000.0),
        ("equator_1000km", 0.0, 0.0, 1_000_000.0, 100.0),
        ("polar_2000km",   np.radians(80.0), 0.0, 2_000_000.0, 500.0),
    ]
    for name, lat, lon, alt, mass in altitudes:
        ecef = em.lla_to_ecef(lat, lon, alt)
        f_j2 = em.gravity_j2(ecef, mass)
        f_jall = em.gravity_j2_j3_j4(ecef, mass)
        out.append(f"    {{ \"{name}\", {fmt_v3(ecef)}, from_bits({f64_hex(mass)}), {fmt_v3(f_j2)}, {fmt_v3(f_jall)} }},")
    out.append("};")
    out.append("")

    # 10. coriolis & centrifugal accelerations (ECEF)
    out.append("struct EcefAccelCase { const char* name; double v[3]; double pos[3]; double a_coriolis[3]; double a_centrifugal[3]; };")
    out.append("inline const EcefAccelCase k_ecef_accel[] = {")
    accel_cases = [
        ("equatorial", np.array([100.0, 0.0, 0.0]), em.lla_to_ecef(0.0, 0.0, 1000.0)),
        ("polar",      np.array([0.0, 100.0, 0.0]), em.lla_to_ecef(np.radians(85.0), 0.0, 1000.0)),
        ("mid_lat",    np.array([200.0, 50.0, -30.0]), em.lla_to_ecef(np.radians(45.0), np.radians(30.0), 5000.0)),
    ]
    for name, v, p in accel_cases:
        a_c = em.coriolis_acceleration(v)
        a_cf = em.centrifugal_acceleration(p)
        out.append(f"    {{ \"{name}\", {fmt_v3(v)}, {fmt_v3(p)}, {fmt_v3(a_c)}, {fmt_v3(a_cf)} }},")
    out.append("};")
    out.append("")


def main():
    out = emit_header()
    emit_cases(out)
    out.append("}  // namespace jihad::test::golden_geodesy")
    out.append("")

    target = HERE / "golden_geodesy.hpp"
    target.write_text("\n".join(out))
    print(f"Wrote {target}")


if __name__ == "__main__":
    main()
