#!/usr/bin/env python3
"""Generate golden-master test data for C++ quaternion bit-exact validation.

Reads from 6DOF_v4_pure/dynamics/quaternion_utils.py to produce an exhaustive
set of (input, expected_output) pairs. Outputs hex-encoded IEEE 754 doubles so
the C++ side reproduces values exactly (no decimal-string conversion losses).

Output file: golden_quaternion.hpp (auto-generated header).
"""
from __future__ import annotations

import struct
import sys
from pathlib import Path

# Add Python implementation to path
HERE = Path(__file__).resolve().parent
PYROOT = HERE.parent.parent / "6DOF_v4_pure"
if str(PYROOT) not in sys.path:
    sys.path.insert(0, str(PYROOT))

import numpy as np

from dynamics.quaternion_utils import (
    degrees_to_quaternion,
    ensure_quaternion_sign_continuity,
    euler_to_quaternion,
    normalize_quaternion,
    quaternion_conjugate,
    quaternion_multiply,
    quaternion_slerp,
    quaternion_to_euler,
    quaternion_to_rotation_matrix,
    rotation_matrix_to_quaternion_raw,
    compute_velocity_aligned_quaternion,
)


def f64_hex(x: float) -> str:
    """Encode a float64 to its uint64 bit pattern as 0xHHHHHHHHHHHHHHHH."""
    bits = struct.unpack("<Q", struct.pack("<d", float(x)))[0]
    return f"0x{bits:016x}ULL"


def f64_arr(xs) -> str:
    return "{" + ", ".join(f"static_cast<double>(std::bit_cast<double>({f64_hex(v)}))" for v in xs) + "}"


def f64_lit(x: float) -> str:
    """Single-line literal: bit-exact double from hex bits."""
    return f"std::bit_cast<double>({f64_hex(x)})"


def emit_header() -> str:
    out = []
    out.append("// AUTO-GENERATED — do not edit by hand.")
    out.append("// Source: core_cpp/tests/generate_golden.py")
    out.append("// Each value is a hex-encoded IEEE 754 double for bit-exact parity.")
    out.append("#pragma once")
    out.append("#include <array>")
    out.append("#include <cstdint>")
    out.append("#include <cstring>")
    out.append("")
    out.append("namespace jihad::test::golden {")
    out.append("")
    out.append("// Bit-exact double from uint64 bit pattern (C++17 compatible).")
    out.append("inline double from_bits(std::uint64_t b) noexcept {")
    out.append("    double d;")
    out.append("    std::memcpy(&d, &b, sizeof(double));")
    out.append("    return d;")
    out.append("}")
    out.append("")
    return out


def emit_pair(out, name, in_vals, out_vals):
    out.append(f"// --- {name} ---")
    out.append(f"inline const std::array<std::uint64_t, {len(in_vals)}> {name}_in_bits = {{")
    out.append("    " + ", ".join(f64_hex(v) for v in in_vals))
    out.append("};")
    out.append(f"inline const std::array<std::uint64_t, {len(out_vals)}> {name}_out_bits = {{")
    out.append("    " + ", ".join(f64_hex(v) for v in out_vals))
    out.append("};")
    out.append("")


def emit_quat_test_cases(out):
    """Emit several quaternion test cases with their expected results."""

    # 1. euler_to_quaternion: (roll, pitch, yaw) [rad] -> q[w,x,y,z]
    cases_euler2q = [
        ("zero",       0.0, 0.0, 0.0),
        ("pitch_45",   0.0, np.pi / 4, 0.0),
        ("yaw_90",     0.0, 0.0, np.pi / 2),
        ("roll_30",    np.pi / 6, 0.0, 0.0),
        ("rpy_mixed",  0.1, 0.2, 0.3),
        ("rpy_neg",    -0.5, 0.7, -1.2),
        ("rpy_large",  2.5, -1.4, 3.0),
    ]
    out.append("// euler_to_quaternion(roll,pitch,yaw)->q[w,x,y,z]")
    out.append("struct EulerQuatCase { const char* name; double rpy[3]; double q[4]; };")
    out.append("inline const EulerQuatCase k_euler_to_quat[] = {")
    for name, r, p, y in cases_euler2q:
        q = euler_to_quaternion(r, p, y)
        out.append(f"    {{ \"{name}\","
                   f" {{from_bits({f64_hex(r)}), from_bits({f64_hex(p)}), from_bits({f64_hex(y)})}},"
                   f" {{from_bits({f64_hex(q[0])}), from_bits({f64_hex(q[1])}), from_bits({f64_hex(q[2])}), from_bits({f64_hex(q[3])})}} }},")
    out.append("};")
    out.append("")

    # 2. quaternion_to_euler (round-trip-safe)
    cases_q2e = []
    for name, r, p, y in cases_euler2q:
        q = euler_to_quaternion(r, p, y)
        e = quaternion_to_euler(q)
        cases_q2e.append((name, q, e))

    out.append("// quaternion_to_euler(q)->[roll,pitch,yaw]")
    out.append("struct QuatEulerCase { const char* name; double q[4]; double rpy[3]; };")
    out.append("inline const QuatEulerCase k_quat_to_euler[] = {")
    for name, q, e in cases_q2e:
        out.append(f"    {{ \"{name}\","
                   f" {{from_bits({f64_hex(q[0])}), from_bits({f64_hex(q[1])}), from_bits({f64_hex(q[2])}), from_bits({f64_hex(q[3])})}},"
                   f" {{from_bits({f64_hex(e[0])}), from_bits({f64_hex(e[1])}), from_bits({f64_hex(e[2])})}} }},")
    out.append("};")
    out.append("")

    # 3. degrees_to_quaternion
    cases_deg = [
        ("d_zero", 0.0, 0.0, 0.0),
        ("d_15deg_pitch", 0.0, 15.0, 0.0),
        ("d_45_30_60", 45.0, 30.0, 60.0),
        ("d_negative", -10.0, -25.0, 90.0),
    ]
    out.append("struct DegQuatCase { const char* name; double rpy_deg[3]; double q[4]; };")
    out.append("inline const DegQuatCase k_degrees_to_quat[] = {")
    for name, r, p, y in cases_deg:
        q = degrees_to_quaternion(r, p, y)
        out.append(f"    {{ \"{name}\","
                   f" {{from_bits({f64_hex(r)}), from_bits({f64_hex(p)}), from_bits({f64_hex(y)})}},"
                   f" {{from_bits({f64_hex(q[0])}), from_bits({f64_hex(q[1])}), from_bits({f64_hex(q[2])}), from_bits({f64_hex(q[3])})}} }},")
    out.append("};")
    out.append("")

    # 4. quaternion_multiply
    pairs_mul = [
        ("ident_x_ident",
         np.array([1.0, 0.0, 0.0, 0.0]), np.array([1.0, 0.0, 0.0, 0.0])),
        ("rot_x_ident",
         euler_to_quaternion(0.1, 0.2, 0.3), np.array([1.0, 0.0, 0.0, 0.0])),
        ("two_general",
         euler_to_quaternion(0.4, -0.2, 0.5), euler_to_quaternion(-0.1, 0.3, -0.6)),
        ("rotation_compose",
         euler_to_quaternion(np.pi / 4, 0, 0), euler_to_quaternion(0, np.pi / 4, 0)),
    ]
    out.append("struct MulCase { const char* name; double a[4]; double b[4]; double r[4]; };")
    out.append("inline const MulCase k_quat_multiply[] = {")
    for name, a, b in pairs_mul:
        r = quaternion_multiply(a, b)
        out.append(f"    {{ \"{name}\","
                   f" {{from_bits({f64_hex(a[0])}), from_bits({f64_hex(a[1])}), from_bits({f64_hex(a[2])}), from_bits({f64_hex(a[3])})}},"
                   f" {{from_bits({f64_hex(b[0])}), from_bits({f64_hex(b[1])}), from_bits({f64_hex(b[2])}), from_bits({f64_hex(b[3])})}},"
                   f" {{from_bits({f64_hex(r[0])}), from_bits({f64_hex(r[1])}), from_bits({f64_hex(r[2])}), from_bits({f64_hex(r[3])})}} }},")
    out.append("};")
    out.append("")

    # 5. quaternion_to_rotation_matrix
    cases_q2R = [
        ("ident", np.array([1.0, 0.0, 0.0, 0.0])),
        ("pitch_45", euler_to_quaternion(0, np.pi / 4, 0)),
        ("rpy_general", euler_to_quaternion(0.1, 0.2, 0.3)),
        ("rpy_neg", euler_to_quaternion(-0.5, 0.7, -1.2)),
    ]
    out.append("struct QuatRotCase { const char* name; double q[4]; double R[9]; };")
    out.append("inline const QuatRotCase k_quat_to_rotmat[] = {")
    for name, q in cases_q2R:
        R = quaternion_to_rotation_matrix(q)
        Rflat = R.flatten()
        out.append(f"    {{ \"{name}\","
                   f" {{from_bits({f64_hex(q[0])}), from_bits({f64_hex(q[1])}), from_bits({f64_hex(q[2])}), from_bits({f64_hex(q[3])})}},"
                   f" {{" +
                   ", ".join(f"from_bits({f64_hex(v)})" for v in Rflat) +
                   "} },")
    out.append("};")
    out.append("")

    # 6. rotation_matrix_to_quaternion (uses scipy internally — the trickiest parity)
    out.append("struct RotQuatCase { const char* name; double R[9]; double q[4]; };")
    out.append("inline const RotQuatCase k_rotmat_to_quat[] = {")
    for name, q in cases_q2R:
        R = quaternion_to_rotation_matrix(q)
        q_back = rotation_matrix_to_quaternion_raw(R)
        Rflat = R.flatten()
        out.append(f"    {{ \"{name}\","
                   f" {{" + ", ".join(f"from_bits({f64_hex(v)})" for v in Rflat) + "},"
                   f" {{from_bits({f64_hex(q_back[0])}), from_bits({f64_hex(q_back[1])}), from_bits({f64_hex(q_back[2])}), from_bits({f64_hex(q_back[3])})}} }},")
    out.append("};")
    out.append("")

    # 7. compute_velocity_aligned_quaternion
    velocities = [
        ("vel_north", np.array([100.0, 0.0, 0.0])),
        ("vel_north_east", np.array([100.0, 50.0, 0.0])),
        ("vel_climbing", np.array([100.0, 0.0, -30.0])),  # NED: -z = up
        ("vel_diving", np.array([100.0, 0.0, 30.0])),
        ("vel_below_threshold", np.array([10.0, 0.0, 0.0])),  # < 50 m/s
    ]
    out.append("struct VelAlignedCase { const char* name; double v[3]; double q[4]; };")
    out.append("inline const VelAlignedCase k_velocity_aligned[] = {")
    for name, v in velocities:
        q = compute_velocity_aligned_quaternion(v)
        out.append(f"    {{ \"{name}\","
                   f" {{from_bits({f64_hex(v[0])}), from_bits({f64_hex(v[1])}), from_bits({f64_hex(v[2])})}},"
                   f" {{from_bits({f64_hex(q[0])}), from_bits({f64_hex(q[1])}), from_bits({f64_hex(q[2])}), from_bits({f64_hex(q[3])})}} }},")
    out.append("};")
    out.append("")


def main():
    out = emit_header()
    emit_quat_test_cases(out)
    out.append("}  // namespace jihad::test::golden")
    out.append("")

    target = HERE / "golden_quaternion.hpp"
    target.write_text("\n".join(out))
    print(f"Wrote {target}")


if __name__ == "__main__":
    main()
