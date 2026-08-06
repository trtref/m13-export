#!/usr/bin/env python3
"""Generate bit-exact golden master data for AerodynamicsModel.

The equation assembly is independently evaluated by AdvancedAerodynamicsModel.
Coefficient queries use the system FRG-COMP-005 contract explicitly:
binary32 operands/intermediates, Mach first, then the remaining axes, and
last-interval extrapolation. The synthetic scenarios stay inside the lower
Mach boundary, whose hold/extrapolate behavior is tested separately in C++.
"""
from __future__ import annotations

import struct
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
PY_REFERENCE_ROOT = ROOT / "6DOF_v4_pure"
if not PY_REFERENCE_ROOT.is_dir():
    PY_REFERENCE_ROOT = ROOT.parent / "6DOF_v4_pure"
if not PY_REFERENCE_ROOT.is_dir():
    raise RuntimeError("6DOF_v4_pure independent aero reference is missing")
sys.path.insert(0, str(PY_REFERENCE_ROOT))

from dynamics.aerodynamics import AdvancedAerodynamicsModel  # noqa: E402


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def hex_d(x: float) -> str:
    return f"0x{struct.unpack('<Q', struct.pack('<d', float(x)))[0]:016x}ull"


def emit_doubles(name: str, values, indent: str = "    ") -> str:
    cells = [hex_d(v) for v in values]
    body = ",\n".join(indent + "    " + c for c in cells)
    return (
        f"{indent}static constexpr std::array<uint64_t, {len(cells)}> {name} = {{\n"
        f"{body}\n{indent}}};"
    )


# ---------------------------------------------------------------------------
# Synthetic, deterministic aero table
# ---------------------------------------------------------------------------
MACH_AXIS = np.array([0.5, 1.0, 1.5, 2.0, 3.0, 5.0])
ALPHA_AXIS = np.array([0.0, 5.0, 10.0, 15.0, 20.0])
DELTA_AXIS = np.array([0.0, 5.0, 10.0, 15.0])

# Smooth analytic shapes — distinct enough to catch interpolation bugs.
def f_ca(M, A):  # axial drag — peaks near M=1, declines with α
    return 0.30 + 0.20 * np.exp(-((M - 1.0) ** 2) / 0.5) - 0.002 * A

def f_cn(M, A):  # normal-force lift slope (lin-ish in α)
    return 0.05 * A * (1.5 - 0.1 * M)

def f_cm(M, A):  # pitching-moment (negative = stable)
    return -0.04 * A * (1.5 - 0.05 * M)

def f_cnd(M, A, D):  # fin-effectiveness derivative
    return 0.012 * D * (1.0 + 0.02 * A) * (1.5 - 0.1 * M)

def f_cmd(M, A, D):
    return -0.020 * D * (1.0 + 0.01 * A) * (1.5 - 0.05 * M)


def build_2d(f, mach, alpha):
    grid = np.zeros((len(mach), len(alpha)))
    for i, m in enumerate(mach):
        for j, a in enumerate(alpha):
            grid[i, j] = f(m, a)
    return grid


def build_3d(f, mach, alpha, delta):
    grid = np.zeros((len(mach), len(alpha), len(delta)))
    for i, m in enumerate(mach):
        for j, a in enumerate(alpha):
            for k, d in enumerate(delta):
                grid[i, j, k] = f(m, a, d)
    return grid


class SystemMachFirstInterpolator:
    """Independent FRG-COMP-005 oracle for the generated golden."""

    def __init__(self, axes, values):
        self.axes = tuple(np.asarray(axis, dtype=np.float32) for axis in axes)
        self.values = np.asarray(values, dtype=np.float32)

    @staticmethod
    def _interval(axis, query):
        upper = 1
        while upper + 1 < len(axis) and query > axis[upper]:
            upper += 1
        return upper - 1

    @staticmethod
    def _lerp(query, x0, x1, y0, y1):
        return np.float32(
            np.float32(y0)
            + np.float32(np.float32(y1) - np.float32(y0))
            * np.float32(np.float32(query) - np.float32(x0))
            / np.float32(np.float32(x1) - np.float32(x0))
        )

    def __call__(self, point):
        query = tuple(np.float32(value) for value in point)
        index = tuple(
            self._interval(axis, value)
            for axis, value in zip(self.axes, query)
        )
        if len(self.axes) == 2:
            im, ia = index
            mach_low = self._lerp(
                query[0],
                self.axes[0][im],
                self.axes[0][im + 1],
                self.values[im, ia],
                self.values[im + 1, ia],
            )
            mach_high = self._lerp(
                query[0],
                self.axes[0][im],
                self.axes[0][im + 1],
                self.values[im, ia + 1],
                self.values[im + 1, ia + 1],
            )
            return self._lerp(
                query[1],
                self.axes[1][ia],
                self.axes[1][ia + 1],
                mach_low,
                mach_high,
            )
        if len(self.axes) == 3:
            im, ia, i3 = index

            def mach_first(angle_index, third_index):
                return self._lerp(
                    query[0],
                    self.axes[0][im],
                    self.axes[0][im + 1],
                    self.values[im, angle_index, third_index],
                    self.values[im + 1, angle_index, third_index],
                )

            low_3 = self._lerp(
                query[1],
                self.axes[1][ia],
                self.axes[1][ia + 1],
                mach_first(ia, i3),
                mach_first(ia + 1, i3),
            )
            high_3 = self._lerp(
                query[1],
                self.axes[1][ia],
                self.axes[1][ia + 1],
                mach_first(ia, i3 + 1),
                mach_first(ia + 1, i3 + 1),
            )
            return self._lerp(
                query[2],
                self.axes[2][i3],
                self.axes[2][i3 + 1],
                low_3,
                high_3,
            )
        raise ValueError("system aero golden supports only 2-D/3-D tables")


CA_GRID = build_2d(f_ca, MACH_AXIS, ALPHA_AXIS)
CN_GRID = build_2d(f_cn, MACH_AXIS, ALPHA_AXIS)
CM_GRID = build_2d(f_cm, MACH_AXIS, ALPHA_AXIS)
CN_DELTA_3D = build_3d(f_cnd, MACH_AXIS, ALPHA_AXIS, DELTA_AXIS)
CM_DELTA_3D = build_3d(f_cmd, MACH_AXIS, ALPHA_AXIS, DELTA_AXIS)


# ---------------------------------------------------------------------------
# Build the legacy Python model from the same pre-built tables
# ---------------------------------------------------------------------------


def make_aero_coeffs_df():
    """Construct an aero_coeffs DataFrame the legacy loader understands."""
    rows = []
    for i, m in enumerate(MACH_AXIS):
        for j, a in enumerate(ALPHA_AXIS):
            rows.append({
                "Mach": float(m),
                "alpha_deg": float(a),
                "Reynolds": 1e6,
                "CA": float(CA_GRID[i, j]),
                "CN": float(CN_GRID[i, j]),
                "CM": float(CM_GRID[i, j]),
            })
    return pd.DataFrame(rows)


def make_fin_coeffs_df():
    rows = []
    for i, m in enumerate(MACH_AXIS):
        for j, a in enumerate(ALPHA_AXIS):
            for k, d in enumerate(DELTA_AXIS):
                rows.append({
                    "Mach": float(m),
                    "alpha_deg": float(a),
                    "delta_deg": float(d),
                    "CN_delta": float(CN_DELTA_3D[i, j, k]),
                    "CM_delta": float(CM_DELTA_3D[i, j, k]),
                })
    return pd.DataFrame(rows)


def make_python_model():
    cfg = {
        "reference_area": 0.05,
        "reference_length": 0.20,
        "use_aero_tables": False,
        "compute_hinge_moments": False,
        "compute_fin_drag": False,
        "config_type": "X",
        "fin_location": "tail",
        "negate_Cnq": True,
        "damping_coefficients_units": "per_rad",
        "CA_motor_multiplier": 1.05,
        "CA_multiplier": 1.0,
        "CN_multiplier": 1.0,
        "CM_multiplier": 1.0,
    }
    # Bypass file loading: feed AeroTables-equivalent state directly.
    model = AdvancedAerodynamicsModel.__new__(AdvancedAerodynamicsModel)
    model.S_ref = cfg["reference_area"]
    model.L_ref = cfg["reference_length"]
    model.D_body = cfg["reference_length"]
    model.rocket_length = None
    model.use_tables = True
    model.tables_path = Path(".")
    model._mach_min = float(MACH_AXIS[0])
    model._mach_max = float(MACH_AXIS[-1])
    model._alpha_min = float(ALPHA_AXIS[0])
    model._alpha_max = float(ALPHA_AXIS[-1])
    model._delta_min = -float(DELTA_AXIS[-1])
    model._delta_max = float(DELTA_AXIS[-1])
    model._reynolds_min = 1e5
    model._reynolds_max = 6e7
    model._ca_interp = None
    model._cn_cm_interp = True
    model._damping_interp = None
    model._clnr_interp = None
    model._cyr_interp = None
    model._fin_drag_interp = None
    model._hinge_bending_interp = None
    model._fin_effectiveness_interp = None
    model._roll_aero_interp = None
    model._ca_motor_on_interp = None
    model._ca_motor_off_interp = None
    model._use_ca_motor_pair = False
    model._fin_effectiveness_source = None
    model._fin_deflection_coeffs_3d = True
    model._fin_deflection_coeffs_mach_delta = False
    model._cn_interp = SystemMachFirstInterpolator(
        (MACH_AXIS, ALPHA_AXIS), CN_GRID)
    model._cm_interp = SystemMachFirstInterpolator(
        (MACH_AXIS, ALPHA_AXIS), CM_GRID)
    model._ca_interp = None
    # Implement get_axial_force_coeff via injected 2D CA interpolator.
    ca_interp_2d = SystemMachFirstInterpolator(
        (MACH_AXIS, ALPHA_AXIS), CA_GRID)
    model._cn_delta_3d_interp = SystemMachFirstInterpolator(
        (MACH_AXIS, ALPHA_AXIS, DELTA_AXIS), CN_DELTA_3D)
    model._cm_delta_3d_interp = SystemMachFirstInterpolator(
        (MACH_AXIS, ALPHA_AXIS, DELTA_AXIS), CM_DELTA_3D)

    # Patch _get_axial_force_coeff to use our 2-D CA interpolator (matches the
    # C++ AeroTables.ca being 2-D in this test fixture).
    def _ca_override(self, mach, alpha_deg, reynolds, motor_on):
        ca = float(ca_interp_2d((mach, alpha_deg)))
        if motor_on:
            ca *= self.CA_motor_multiplier
        ca *= self.CA_multiplier
        return ca

    import types
    model._get_axial_force_coeff = types.MethodType(_ca_override, model)

    model.CMq_default = -5.0
    model.Cnq_default = -5.0
    model.Clp_default = -0.5
    model.CA_motor_multiplier = cfg["CA_motor_multiplier"]
    model.CA_multiplier = cfg["CA_multiplier"]
    model.CN_multiplier = cfg["CN_multiplier"]
    model.CM_multiplier = cfg["CM_multiplier"]
    model.compute_hinge_moments = False
    model.compute_fin_drag = False
    model.moment_reference_point = None
    model.negate_Cnq = True
    model.damping_coefficients_units = "per_rad"
    model._fin_channel_mapping = [0, 1, 2, 3]
    model._needs_fin_remapping = False
    model.config_type = "X"
    model.fin_location = "tail"
    model.on_rail = False
    model.rail_distance = 0.0
    model.max_hinge_moment = np.zeros(4)
    model.max_bending_moment = np.zeros(4)
    return model


# ---------------------------------------------------------------------------
# Test scenarios
# ---------------------------------------------------------------------------
SCENARIOS = [
    # name, vel_ned (m/s), omega (rad/s), quat (wxyz), q_dyn (Pa), rho, ctrl (rad), motor_on, sound
    ("baseline",
     [200.0, 0.0, 0.0],
     [0.0, 0.0, 0.0],
     [1.0, 0.0, 0.0, 0.0],
     0.5 * 1.225 * 200.0 ** 2, 1.225,
     [0.0, 0.0, 0.0, 0.0], False, 340.0),
    ("alpha5_pitch",
     [200.0, 0.0, 17.5],   # ~5° α
     [0.0, 0.5, 0.0],
     [1.0, 0.0, 0.0, 0.0],
     0.5 * 1.225 * 200.5 ** 2, 1.225,
     [0.05, 0.05, -0.05, -0.05], False, 340.0),
    ("yaw_motor_on",
     [180.0, 9.0, 0.0],   # ~3° β
     [0.0, 0.0, 0.4],
     [1.0, 0.0, 0.0, 0.0],
     0.5 * 1.225 * 180.5 ** 2, 1.225,
     [0.05, -0.05, -0.05, 0.05], True, 340.0),
    ("supersonic",
     [800.0, 20.0, 50.0],
     [0.1, 0.2, 0.05],
     [0.9988, 0.0, 0.0490, 0.0],   # small pitch quaternion (~5.6°)
     0.5 * 1.225 * 803.6 ** 2, 1.225,
     [0.05, 0.0, -0.05, 0.0], True, 340.0),
    ("low_speed",
     [3.0, 0.0, 0.0],     # below MIN_AIRSPEED → returns minimal state
     [0.0, 0.0, 0.0],
     [1.0, 0.0, 0.0, 0.0],
     0.5 * 1.225 * 9.0, 1.225,
     [0.0, 0.0, 0.0, 0.0], False, 340.0),
]


def collect(model, scn):
    name, v, w, q, qd, rho, ctrl, mon, ss = scn
    s = model.get_forces_moments(
        velocity_ned=np.array(v),
        angular_velocity_body=np.array(w),
        quaternion=np.array(q),
        q_dyn=qd, rho=rho,
        control_input=np.array(ctrl),
        motor_on=mon, sound_speed=ss,
    )
    # The independent Python model returns Cnd in its authored
    # aerodynamic-normal axes.  The C++ system body is FRD, so the proper
    # right-handed source→body rotation is
    #   [x_body, y_body, z_body] = [x_source, z_source, -y_source].
    # Static Cn already receives this reflection in both implementations.
    # Apply the same rotation here to the independently assembled fin
    # force/moment contributions before freezing the system golden. Source Cmd
    # is a moment about source +Y for yaw, which becomes body -Z; therefore yaw
    # control moment is -Cmd while pitch remains +Cmd.
    old_cn_control = float(s.CN_control)
    old_cy_control = float(s.CY_control)
    old_yaw_moment_control = float(s.Cn_control)
    cn_control = -old_cn_control
    cy_control = -old_cy_control
    yaw_moment_control = -old_yaw_moment_control
    cn_total = float(s.CN) - 2.0 * old_cn_control
    cy_total = float(s.CY) - 2.0 * old_cy_control
    yaw_moment_total = float(s.Cn) - 2.0 * old_yaw_moment_control
    q_s = float(qd) * float(model.S_ref)
    q_sd = q_s * float(model.D_body)
    force_y = float(s.forces[1]) - 2.0 * q_s * old_cy_control
    force_z = float(s.forces[2]) - 2.0 * q_s * old_cn_control
    moment_yaw = float(s.moments[2]) - 2.0 * q_sd * old_yaw_moment_control

    return [s.forces[0], force_y, force_z,
            s.moments[0], s.moments[1], moment_yaw,
            s.alpha, s.beta, s.alpha_total,
            s.mach, s.mach_raw, s.reynolds,
            s.CA, cn_total, s.CM, cy_total, yaw_moment_total, s.Cl,
            cn_control, s.CM_control, cy_control, yaw_moment_control,
            s.M_roll, s.M_pitch, moment_yaw]


def main() -> None:
    model = make_python_model()
    out = Path(__file__).parent / "golden_aerodynamics.hpp"

    lines = [
        "// Auto-generated by generate_golden_aerodynamics.py — DO NOT EDIT.",
        "#pragma once",
        "",
        "#include <array>",
        "#include <cstdint>",
        "",
        "namespace jihad::test::golden::aerodynamics {",
        "",
        "// --- Synthetic table axes (must match C++ test fixture) ---",
        emit_doubles("MACH_AXIS", MACH_AXIS),
        emit_doubles("ALPHA_AXIS", ALPHA_AXIS),
        emit_doubles("DELTA_AXIS", DELTA_AXIS),
        emit_doubles("CA_GRID", CA_GRID.flatten()),
        emit_doubles("CN_GRID", CN_GRID.flatten()),
        emit_doubles("CM_GRID", CM_GRID.flatten()),
        emit_doubles("CN_DELTA_3D", CN_DELTA_3D.flatten()),
        emit_doubles("CM_DELTA_3D", CM_DELTA_3D.flatten()),
        "",
    ]

    for scn in SCENARIOS:
        name = scn[0]
        result = collect(model, scn)
        lines.append(emit_doubles(f"{name.upper()}_RESULT", result))

    lines.append("")
    lines.append("}  // namespace jihad::test::golden::aerodynamics")
    lines.append("")
    out.write_text("\n".join(lines))
    print(f"Wrote {out} ({len(lines)} lines, {len(SCENARIOS)} scenarios)")


if __name__ == "__main__":
    main()
