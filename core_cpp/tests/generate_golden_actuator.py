#!/usr/bin/env python3
"""Generate golden master data for ActuatorModel C++ port."""
from __future__ import annotations

import struct
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "6DOF_v4_pure"))

from dynamics.actuator import (  # noqa: E402
    ActuatorModel,
    ActuatorWithBacklash,
    SecondOrderActuatorModel,
)


def hex_d(x: float) -> str:
    return f"0x{struct.unpack('<Q', struct.pack('<d', float(x)))[0]:016x}ull"


def emit_doubles(name: str, values, indent: str = "    ") -> str:
    cells = [hex_d(v) for v in values]
    body = ",\n".join(indent + "    " + c for c in cells)
    return f"{indent}static constexpr std::array<uint64_t, {len(cells)}> {name} = {{\n{body}\n{indent}}};"


# ---------------------------------------------------------------------------
# Common test commands: 200-step trajectory at dt=0.005 s exercising rate
# limit, deflection limit, and direction reversals.
# ---------------------------------------------------------------------------
N_STEPS = 200
DT = 0.005


def build_command_traj(n_act: int) -> np.ndarray:
    cmds = np.zeros((N_STEPS, n_act))
    for k in range(N_STEPS):
        t = k * DT
        for i in range(n_act):
            phase = (i * np.pi / 4.0)
            # Step + ramp + sinusoid + saturating step at the end
            base = 0.05 if t < 0.1 else (0.18 if t < 0.4 else -0.22)
            ripple = 0.05 * np.sin(2 * np.pi * 8.0 * t + phase)
            cmds[k, i] = base + ripple
            if t > 0.7:
                cmds[k, i] = 0.6 * (-1) ** i  # exceeds delta_max=0.262
    return cmds


def run_first_order(model: ActuatorModel, cmds: np.ndarray):
    deltas = []
    rate_lim = []
    defl_lim = []
    feedback = []
    for k in range(N_STEPS):
        out = model.update(cmds[k], DT)
        deltas.append(out.copy())
        rate_lim.append(model.rate_limited.copy())
        defl_lim.append(model.deflection_limited.copy())
        feedback.append(model.get_feedback())
    return (np.array(deltas), np.array(rate_lim), np.array(defl_lim),
            np.array(feedback))


def run_second_order(model: SecondOrderActuatorModel, cmds: np.ndarray):
    deltas = []
    velocities = []
    rate_lim = []
    defl_lim = []
    feedback = []
    for k in range(N_STEPS):
        out = model.update(cmds[k], DT)
        deltas.append(out.copy())
        velocities.append(model.velocity.copy())
        rate_lim.append(model.rate_limited.copy())
        defl_lim.append(model.deflection_limited.copy())
        feedback.append(model.get_feedback())
    return (np.array(deltas), np.array(velocities), np.array(rate_lim),
            np.array(defl_lim), np.array(feedback))


def main() -> None:
    n_act = 4
    delta_max = np.deg2rad(15.0)  # 0.2618 rad
    delta_min = -delta_max
    rate_max = np.deg2rad(300.0)
    cmds = build_command_traj(n_act)

    # ---- (1) First-order, scalar τ ----
    fo_basic = ActuatorModel({
        "tau_servo": 0.025, "delta_max": delta_max, "delta_min": delta_min,
        "rate_max": rate_max, "n_actuators": n_act,
    })
    fo_d, fo_rl, fo_dl, fo_fb = run_first_order(fo_basic, cmds)

    # ---- (2) First-order, per-fin τ + encoder quantization ----
    fo_perfin = ActuatorModel({
        "tau_servo": 0.025,
        "tau_servo_per_fin": [0.020, 0.030, 0.025, 0.035],
        "delta_max": delta_max, "delta_min": delta_min, "rate_max": rate_max,
        "n_actuators": n_act,
        "encoder_resolution_deg": 1.0 / 18.0,   # XQ-BLS8145C measured
    })
    fo2_d, fo2_rl, fo2_dl, fo2_fb = run_first_order(fo_perfin, cmds)

    # ---- (3) First-order with trim/scale ----
    fo_trim = ActuatorModel({
        "tau_servo": 0.025, "delta_max": delta_max, "delta_min": delta_min,
        "rate_max": rate_max, "n_actuators": n_act,
        "delta_trim": [0.005, -0.005, 0.0, 0.01],
        "delta_scale": [1.0, 0.95, 1.05, 0.98],
    })
    fo3_d, _, _, _ = run_first_order(fo_trim, cmds)

    # ---- (4) Backlash ----
    bl_model = ActuatorWithBacklash({
        "tau_servo": 0.025, "delta_max": delta_max, "delta_min": delta_min,
        "rate_max": rate_max, "n_actuators": n_act,
        "backlash": 0.5, "units": "deg",
    })
    bl_d, bl_rl, bl_dl, bl_fb = run_first_order(bl_model, cmds)

    # ---- (5) Second-order, underdamped ----
    so_under = SecondOrderActuatorModel({
        "wn": 80.0, "zeta_wn": 56.0,    # ζ = 0.7
        "delta_max": delta_max, "delta_min": delta_min, "rate_max": rate_max,
        "n_actuators": n_act, "delay_steps": 0, "delay_buffer_size": 1,
    })
    so1_d, so1_v, so1_rl, so1_dl, so1_fb = run_second_order(so_under, cmds)

    # ---- (6) Second-order, critically damped + delay ----
    so_crit = SecondOrderActuatorModel({
        "wn": 100.0, "zeta_wn": 100.0,  # ζ = 1.0
        "delta_max": delta_max, "delta_min": delta_min, "rate_max": rate_max,
        "n_actuators": n_act, "delay_steps": 2, "delay_buffer_size": 4,
    })
    so2_d, so2_v, so2_rl, so2_dl, so2_fb = run_second_order(so_crit, cmds)

    # ---- (7) Second-order, overdamped + per-fin τ ----
    so_over = SecondOrderActuatorModel({
        "wn": 60.0, "zeta_wn": 90.0,  # ζ = 1.5
        "tau_servo": 0.025,
        "tau_servo_per_fin": [0.020, 0.030, 0.025, 0.035],
        "delta_max": delta_max, "delta_min": delta_min, "rate_max": rate_max,
        "n_actuators": n_act, "delay_steps": 0, "delay_buffer_size": 1,
    })
    so3_d, so3_v, so3_rl, so3_dl, so3_fb = run_second_order(so_over, cmds)

    # ---- Emit ----
    out = Path(__file__).parent / "golden_actuator.hpp"
    lines = [
        "// Auto-generated by generate_golden_actuator.py — DO NOT EDIT.",
        "#pragma once",
        "",
        "#include <array>",
        "#include <cstdint>",
        "",
        f"#define ACT_N_STEPS {N_STEPS}",
        f"#define ACT_N_ACT {n_act}",
        "",
        "namespace jihad::test::golden::actuator {",
        "",
        emit_doubles("CMD", cmds.flatten()),
    ]

    def emit_2d(prefix: str, deltas, rate_lim, defl_lim, feedback,
                vel=None):
        lines.append("")
        lines.append(emit_doubles(f"{prefix}_DELTA", deltas.flatten()))
        if vel is not None:
            lines.append(emit_doubles(f"{prefix}_VEL", vel.flatten()))
        lines.append(emit_doubles(f"{prefix}_FEEDBACK", feedback.flatten()))
        # Saturation flags as 0.0/1.0
        lines.append(emit_doubles(f"{prefix}_RATE_LIM",
                                   rate_lim.astype(float).flatten()))
        lines.append(emit_doubles(f"{prefix}_DEFL_LIM",
                                   defl_lim.astype(float).flatten()))

    emit_2d("FO_BASIC", fo_d, fo_rl, fo_dl, fo_fb)
    emit_2d("FO_PERFIN", fo2_d, fo2_rl, fo2_dl, fo2_fb)
    lines.append("")
    lines.append(emit_doubles("FO_TRIM_DELTA", fo3_d.flatten()))
    emit_2d("BL", bl_d, bl_rl, bl_dl, bl_fb)
    emit_2d("SO_UNDER", so1_d, so1_rl, so1_dl, so1_fb, vel=so1_v)
    emit_2d("SO_CRIT", so2_d, so2_rl, so2_dl, so2_fb, vel=so2_v)
    emit_2d("SO_OVER", so3_d, so3_rl, so3_dl, so3_fb, vel=so3_v)

    lines.append("")
    lines.append("}  // namespace jihad::test::golden::actuator")
    lines.append("")

    out.write_text("\n".join(lines))
    print(f"Wrote {out} ({len(lines)} lines, {N_STEPS}×{n_act}×7 trajectories)")


if __name__ == "__main__":
    main()
