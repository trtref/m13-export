#!/usr/bin/env python3
"""Trace the frozen BL5T1 longitudinal authoring plant across old and modern runs.

This Phase-2 diagnostic executes one recovered legacy authoring pass and one
canonical modern authoring pass with identical launch geometry and authored
Teta0.  It compares the live inputs to the pitch-table equation (tetam, vm,
magg) and their immediate plant producers.  It does not solve an angle, tune a
controller, or authorize Phase 1B.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import shutil
import subprocess
import sys
import tempfile
import time
from contextlib import nullcontext
from pathlib import Path
from typing import Any

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
PY_GLUE = ROOT / "py_glue"
if str(PY_GLUE) not in sys.path:
    sys.path.insert(0, str(PY_GLUE))

from m13_py.server import reference_trajectory as rt  # noqa: E402
from m13_py.server import presets as preset_mod  # noqa: E402
from m13_py.server import catalog_scenarios  # noqa: E402
from m13_py.server import scenario_run_builder  # noqa: E402
from m13_py.server.app import create_app  # noqa: E402
from m13_py.csv_table import read_csv_path  # noqa: E402

from compare_frg_generated_reference import fast_native_runner_boundary  # noqa: E402
from run_frg_longitudinal_isolation_matrix import (  # noqa: E402
    CASE_ID,
    LAUNCH_INDEX,
    ROCKET_ID,
    TARGET_INDEX,
    _legacy_schedule_files,
    _patch_legacy_for_frozen_matrix,
    _replace_once,
)
from run_frg_portable_diagnostic import discover_legacy_root, sha256  # noqa: E402
from run_frg_synthetic_legacy_chain import (  # noqa: E402
    COMPILE_FLAGS,
    HARNESS,
    SyntheticChainError,
    apply_compatibility_patches,
    create_case_aliases,
    inject_inputs,
    run_phase,
)

DEFAULT_OUTPUT = (
    ROOT / "data/reference_baselines/frg_longitudinal_plant_state_trace_v1.json"
)
TRACE_FILENAME = "frg_legacy_plant_state_trace.dat"
DIAGNOSTIC_FIRING_AZIMUTH_DEG = 67.2901657697644
TRACE_COLUMNS = (
    "time_s",
    "pitch_deg",
    "speed_m_s",
    "gravity_m_s2",
    "y19_deg",
    "mass_kg",
    "thrust_n",
    "altitude_m",
    "density_kg_m3",
    "pressure_pa",
    "dynamic_pressure_pa",
    "mach",
    "downrange_m",
    "state_altitude_m",
    "crossrange_m",
    "downrange_velocity_m_s",
    "altitude_velocity_m_s",
    "vcross_m_s",
    "stage_state",
    "pitch_omega_body_rad_s",
    "pitch_moment_body_n_m",
    "alpha_native",
    "pitch_aero_moment_body_n_m",
    "pitch_thrust_moment_body_n_m",
    "pitch_cg_offset_moment_body_n_m",
    "support_arm_m",
    "pitch_inertia_kg_m2",
    "pitch_angular_accel_rad_s2",
    "cg_offset_x_m",
    "support_axial_aero_term_body_n",
    "air_velocity_axial_body_m_s",
    "air_velocity_side_body_m_s",
    "air_velocity_pitch_normal_body_m_s",
    "alpha_total_deg",
    "pitch_normal_force_coefficient",
    "pitch_moment_coefficient",
    "pitch_normal_force_body_n",
    "axial_force_coefficient",
    "axial_aero_force_body_n",
    "separation_device_force_body_n",
    "pitch_boundary_angular_accel_rad_s2",
    "air_velocity_local_x_m_s",
    "air_velocity_local_y_m_s",
    "air_velocity_local_z_m_s",
    "body_to_local_r00",
    "body_to_local_r01",
    "body_to_local_r02",
    "body_to_local_r10",
    "body_to_local_r11",
    "body_to_local_r12",
    "body_to_local_r20",
    "body_to_local_r21",
    "body_to_local_r22",
    "mass_flow_kg_s",
    "motor_on",
    "propellant_consumed_kg",
    "separation_state",
    "roll_omega_body_rad_s",
    "yaw_omega_body_rad_s",
    "specific_force_local_x_m_s2",
    "specific_force_local_y_m_s2",
    "specific_force_local_z_m_s2",
    "gravity_local_x_m_s2",
    "gravity_local_y_m_s2",
    "gravity_local_z_m_s2",
    "roll_boundary_angular_accel_rad_s2",
    "yaw_boundary_angular_accel_rad_s2",
    "quaternion_norm",
)
MATERIAL_LIMITS = {
    "alpha_deg": 0.01,
    "pitch_deg": 0.01,
    "speed_m_s": 0.1,
    "gravity_m_s2": 1.0e-4,
    "gravity_local_x_m_s2": 1.0e-10,
    "gravity_local_y_m_s2": 1.0e-10,
    "gravity_local_z_m_s2": 1.0e-10,
    "y19_deg": 0.01,
    "mass_kg": 0.01,
    "thrust_n": 1.0,
    "altitude_m": 0.1,
    "density_kg_m3": 1.0e-4,
    "dynamic_pressure_pa": 1.0,
    "mach": 1.0e-4,
    "pitch_rate_deg_s": 0.1,
    "speed_rate_m_s2": 0.5,
    "downrange_m": 0.1,
    "state_altitude_m": 0.1,
    "crossrange_m": 0.1,
    "downrange_velocity_m_s": 0.1,
    "altitude_velocity_m_s": 0.1,
    "vcross_m_s": 0.1,
    "pitch_omega_body_rad_s": math.radians(0.1),
    "roll_omega_body_rad_s": math.radians(0.1),
    "yaw_omega_body_rad_s": math.radians(0.1),
}
PARITY_MATERIAL_FIELDS = (
    "speed_m_s",
    "gravity_m_s2",
    "mass_kg",
    "thrust_n",
    "altitude_m",
    "density_kg_m3",
    "dynamic_pressure_pa",
    "mach",
    "downrange_m",
    "state_altitude_m",
    "crossrange_m",
    "downrange_velocity_m_s",
    "altitude_velocity_m_s",
    "vcross_m_s",
)
FRAME_INCOMPARABLE_FIELDS = {
    "pitch_deg": (
        "legacy is an inertial Euler scalar while modern is launch-fixed-local; "
        "compare body_to_local transforms instead"
    ),
    "pitch_rate_deg_s": (
        "finite difference of frame-incomparable pitch scalars; compare mapped "
        "body angular rate and relative attitude transforms instead"
    ),
    "pitch_omega_body_rad_s": (
        "legacy is body-relative-inertial while modern is body-relative-to-"
        "launch-fixed-local; subtract the projected Earth rate first"
    ),
    "roll_omega_body_rad_s": (
        "legacy is body-relative-inertial while modern is body-relative-to-"
        "launch-fixed-local; subtract the projected Earth rate first"
    ),
    "yaw_omega_body_rad_s": (
        "legacy is body-relative-inertial while modern is body-relative-to-"
        "launch-fixed-local; subtract the projected Earth rate first"
    ),
}
PRIMARY_EQUATION_FIELDS = (
    "speed_m_s",
    "gravity_m_s2",
    "downrange_velocity_m_s",
    "altitude_velocity_m_s",
)
FREE_FLIGHT_CHAIN_LIMITS = {
    "air_velocity_axial_body_m_s": 1.0e-3,
    "air_velocity_side_body_m_s": 1.0e-4,
    "air_velocity_pitch_normal_body_m_s": 1.0e-4,
    "alpha_total_deg": 1.0e-4,
    "alpha_deg": 1.0e-4,
    "pitch_normal_force_coefficient": 1.0e-5,
    "pitch_moment_coefficient": 1.0e-5,
    "pitch_normal_force_body_n": 1.0e-3,
    "pitch_effective_moment_body_n_m": 1.0e-4,
    "pitch_boundary_angular_accel_rad_s2": 1.0e-7,
}
UPSTREAM_FIELDS = (
    "mass_kg",
    "thrust_n",
    "altitude_m",
    "density_kg_m3",
    "dynamic_pressure_pa",
    "mach",
)


class PlantStateTraceError(RuntimeError):
    """The trace could not satisfy an execution or comparison contract."""


def _hash_text(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _numeric_rows(path: Path, columns: int) -> list[list[float]]:
    rows: list[list[float]] = []
    for line_number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        fields = line.split()
        if not fields:
            continue
        if len(fields) != columns:
            raise PlantStateTraceError(
                f"{path}: row {line_number} has {len(fields)} columns, expected {columns}"
            )
        try:
            row = [float(value) for value in fields]
        except ValueError as exc:
            raise PlantStateTraceError(f"{path}: non-numeric row {line_number}") from exc
        if not all(math.isfinite(value) for value in row):
            raise PlantStateTraceError(f"{path}: non-finite row {line_number}")
        rows.append(row)
    if not rows:
        raise PlantStateTraceError(f"{path}: trace is empty")
    return rows


def _patch_legacy_trace_sources(
    m273n_path: Path,
    subsys_path: Path,
    *,
    trace_end_time_s: float = 80.0,
) -> dict[str, Any]:
    if not math.isfinite(trace_end_time_s) or trace_end_time_s <= 0.0:
        raise PlantStateTraceError(
            "legacy trace end time must be finite and positive"
        )
    m273n_original = m273n_path.read_text(encoding="utf-8")
    subsys_original = subsys_path.read_text(encoding="utf-8")

    m273n = _replace_once(
        m273n_original,
        "FILE *mfp1, *mfp_vah2, *sl_1, *sl_2,*f5,*f6,*lan,*trgt; // ,*popof;",
        (
            "FILE *mfp1, *mfp_vah2, *sl_1, *sl_2,*f5,*f6,*lan,*trgt; // ,*popof;\n"
            "FILE *frg_plant_state_trace = nullptr;"
        ),
        "legacy trace stream declaration",
    )
    m273n = _replace_once(
        m273n,
        '            m_z = fopen("zm.dat", "wt");\n\t\t\t\n            simulate();',
        (
            '            m_z = fopen("zm.dat", "wt");\n\t\t\t\n'
            f'            frg_plant_state_trace = fopen("{TRACE_FILENAME}", "wt");\n'
            "            if (frg_plant_state_trace == nullptr) {\n"
            '                std::fprintf(stderr, "FRG_PLANT_TRACE_OPEN_FAIL\\n");\n'
            "                nchoice = 9;\n"
            "                return;\n"
            "            }\n"
            "            simulate();\n"
            "            fclose(frg_plant_state_trace);\n"
            "            frg_plant_state_trace = nullptr;"
        ),
        "legacy authoring trace lifetime",
    )

    # The trace row must be emitted only after every field producer in the
    # row has run for the current boundary time.  Writing after ``trmf()``
    # mixed current position with previous-boundary mass/thrust/atmosphere/
    # attitude values and manufactured a one-tick phase divergence.
    subsys = _replace_once(
        subsys_original,
        "   M_attitude(mi2b, &phim, &tetam, &psim);\n   \n   fngb0 = fngb[0];",
        (
            "   M_attitude(mi2b, &phim, &tetam, &psim);\n"
            "   if (frg_plant_state_trace != nullptr && f_flag == 1 && "
            f"t <= {trace_end_time_s + 1.0e-7:.10f}) {{\n"
            "      std::fprintf(\n"
            "         frg_plant_state_trace,\n"
            '         "%.17g %.17g %.17g %.17g %.17g %.17g %.17g %.17g "\n'
            '         "%.17g %.17g %.17g %.17g %.17g %.17g %.17g %.17g "\n'
            '         "%.17g %.17g %.17g %.17g %.17g %.17g %.17g %.17g "\n'
            '         "%.17g %.17g %.17g %.17g %.17g %.17g %.17g %.17g "\n'
            '         "%.17g %.17g %.17g %.17g %.17g %.17g %.17g %.17g "\n'
            '         "%.17g %.17g %.17g %.17g %.17g %.17g %.17g %.17g "\n'
            '         "%.17g %.17g %.17g %.17g %.17g %.17g %.17g %.17g "\n'
            '         "%.17g %.17g %.17g %.17g %.17g %.17g %.17g %.17g "\n'
            '         "%.17g %.17g %.17g %.17g\\n",\n'
            "         t, tetam * r2d, vm, magg, y[19] * r2d, mass, thr, hm,\n"
            "         dens, press, dynpres, mach, rmf[0], rmf[1], rmf[2],\n"
            "         vmf[0], vmf[1], vmf[2], static_cast<double>(s_s),\n"
            "         y[8], mab[2] + mtb[2], alfa, mab[2], mtb[2],\n"
            "         -xbc * fngb[1], x_laun, iyy, dy[8], xbc,\n"
            "         l_launcher < l_rail\n"
            "             ? sign(vbwb[0]) * interpolm_(mach, ren, caalfam) * forcc\n"
            "             : 0.0,\n"
            "         vbwb[0], vbwb[2], -vbwb[1], alfab, -cy, cm,\n"
            "         -fngb[1], ca, fab[0],\n"
            "         ftb0 - thr * cos(eth1) * cos(eth2),\n"
            "         l_launcher < l_rail\n"
            "             ? dy[8]\n"
            "             : (mab[2] + mtb[2] - y[6] * y[7] * (iyy - ixx)\n"
            "                - xbc * fngb[1]) / iyy,\n"
            "         vbwf[0], vbwf[2], -vbwf[1],\n"
            "         mb2f[0][0], mb2f[0][2], -mb2f[0][1],\n"
            "         mb2f[2][0], mb2f[2][2], -mb2f[2][1],\n"
            "         -mb2f[1][0], -mb2f[1][2], mb2f[1][1],\n"
            "         motor1_state == 1\n"
            "             ? sthr * (m_f_stg1 - m_e_stg1) / Total_Imp /\n"
            "                   (1.0 + threrr)\n"
            "             : 0.0,\n"
            "         motor1_state == 1 ? 1.0 : 0.0,\n"
            "         sepflg == 0 ? m_f_stg1 - mass : 0.0,\n"
            "         static_cast<double>(sepflg), y[6], -y[7],\n"
            "         (mb2f[0][0] * fngb[0] + mb2f[0][1] * fngb[1]\n"
            "             + mb2f[0][2] * fngb[2]) / mass,\n"
            "         (mb2f[2][0] * fngb[0] + mb2f[2][1] * fngb[1]\n"
            "             + mb2f[2][2] * fngb[2]) / mass,\n"
            "         -(mb2f[1][0] * fngb[0] + mb2f[1][1] * fngb[1]\n"
            "             + mb2f[1][2] * fngb[2]) / mass,\n"
            "         mi2f[0][0] * Gi[0] + mi2f[0][1] * Gi[1]\n"
            "             + mi2f[0][2] * Gi[2],\n"
            "         mi2f[2][0] * Gi[0] + mi2f[2][1] * Gi[1]\n"
            "             + mi2f[2][2] * Gi[2],\n"
            "         -(mi2f[1][0] * Gi[0] + mi2f[1][1] * Gi[1]\n"
            "             + mi2f[1][2] * Gi[2]),\n"
            "         (mab[0] + mtb[0]) / ixx,\n"
            "         -(mab[1] + mtb[1] + y[6] * y[8] * (iyy - ixx)\n"
            "             + xbc * fngb[2]) / iyy,\n"
            "         std::sqrt(y[9] * y[9] + y[10] * y[10]\n"
            "             + y[11] * y[11] + y[12] * y[12]));\n"
            "   }\n"
            "   \n"
            "   fngb0 = fngb[0];"
        ),
        "legacy current-boundary plant-state trace write",
    )
    m273n_path.write_text(m273n, encoding="utf-8")
    subsys_path.write_text(subsys, encoding="utf-8")
    return {
        "temporary_patch": True,
        "m273n_original_sha256": hashlib.sha256(
            m273n_original.encode("utf-8")
        ).hexdigest(),
        "m273n_patched_sha256": sha256(m273n_path),
        "subsys_original_sha256": hashlib.sha256(
            subsys_original.encode("utf-8")
        ).hexdigest(),
        "subsys_patched_sha256": sha256(subsys_path),
        "columns": list(TRACE_COLUMNS),
        "scope": (
            "f_flag=1 authoring pass, "
            f"t<={trace_end_time_s:.10g}s"
        ),
        "sampling_phase": (
            "current outer boundary after trmf, NED_function, M_char, atmosp, "
            "m273na_thrust, M_aero, and M_attitude"
        ),
        "mixed_tick_rows_forbidden": True,
    }


def _legacy_rows_as_dicts(rows: list[list[float]]) -> list[dict[str, float]]:
    result: list[dict[str, float]] = []
    for row in rows:
        values = dict(zip(TRACE_COLUMNS, row))
        # Recovered AERO.CPP emits ``alfa`` in degrees.
        values["alpha_deg"] = float(values["alpha_native"])
        values["pitch_effective_moment_body_n_m"] = (
            float(values["pitch_moment_body_n_m"])
            + float(values["pitch_cg_offset_moment_body_n_m"])
        )
        result.append(values)
    return result


def _quaternion_body_to_ned(
    quaternion_wxyz: Any,
) -> tuple[tuple[float, float, float], ...]:
    w, x, y, z = (float(value) for value in quaternion_wxyz)
    return (
        (
            1.0 - 2.0 * (y * y + z * z),
            2.0 * (x * y - w * z),
            2.0 * (x * z + w * y),
        ),
        (
            2.0 * (x * y + w * z),
            1.0 - 2.0 * (x * x + z * z),
            2.0 * (y * z - w * x),
        ),
        (
            2.0 * (x * z - w * y),
            2.0 * (y * z + w * x),
            1.0 - 2.0 * (x * x + y * y),
        ),
    )


def _transpose_matrix_vector(
    matrix: tuple[tuple[float, float, float], ...],
    vector: tuple[float, float, float],
) -> tuple[float, float, float]:
    return tuple(
        sum(matrix[row][column] * vector[row] for row in range(3))
        for column in range(3)
    )


def _transpose_matrix_matrix(
    left: tuple[tuple[float, float, float], ...],
    right: tuple[tuple[float, float, float], ...],
) -> tuple[tuple[float, float, float], ...]:
    return tuple(
        tuple(
            sum(left[k][row] * right[k][column] for k in range(3))
            for column in range(3)
        )
        for row in range(3)
    )


def _quaternion_body_velocity(
    quaternion_wxyz: Any, velocity_ned_m_s: Any
) -> tuple[float, float, float]:
    """Return R(body→NED)^T·velocity without a production trace field."""

    velocity = tuple(float(value) for value in velocity_ned_m_s)
    return _transpose_matrix_vector(
        _quaternion_body_to_ned(quaternion_wxyz),
        velocity,
    )


def _run_legacy_trace(
    *,
    base_pitch_deg: float,
    launcher_elevation_deg: float,
    aiming_angle_deg: float,
    timeout_s: int,
    trace_end_time_s: float = 80.0,
) -> tuple[list[dict[str, float]], dict[str, Any]]:
    legacy = discover_legacy_root(ROOT)
    compiler = shutil.which("g++")
    if compiler is None:
        raise PlantStateTraceError("g++ is unavailable")
    with tempfile.TemporaryDirectory(prefix="frg_plant_state_trace_") as temp_name:
        temp_root = Path(temp_name)
        template = temp_root / "template"
        shutil.copytree(legacy, template, symlinks=False)
        create_case_aliases(template)
        inputs = inject_inputs(ROOT, template)
        compatibility = apply_compatibility_patches(template)
        frozen_patch = _patch_legacy_for_frozen_matrix(
            template / "M273N.CPP",
            base_pitch_deg=base_pitch_deg,
            launcher_elevation_deg=launcher_elevation_deg,
            aiming_angle_deg=aiming_angle_deg,
        )
        trace_patch = _patch_legacy_trace_sources(
            template / "M273N.CPP",
            template / "SUBSYS.CPP",
            trace_end_time_s=trace_end_time_s,
        )
        binary = temp_root / "legacy_plant_state_trace"
        build = subprocess.run(
            [
                compiler,
                *COMPILE_FLAGS,
                "-I",
                str(template),
                "-I",
                str(ROOT / "tools/legacy_trace_harness/include"),
                str(ROOT / HARNESS),
                "-o",
                str(binary),
            ],
            cwd=template,
            text=True,
            capture_output=True,
            timeout=180,
            check=False,
        )
        if build.returncode != 0:
            raise PlantStateTraceError(
                f"legacy trace build failed: {build.stderr[-4000:]}"
            )
        work = temp_root / "run"
        shutil.copytree(template, work, symlinks=False)
        schedule = _legacy_schedule_files(work)
        started = time.monotonic()
        phase = run_phase(
            binary,
            work,
            3,
            LAUNCH_INDEX,
            TARGET_INDEX,
            0,
            timeout_s,
        )
        wall_time_s = time.monotonic() - started
        trace_path = work / TRACE_FILENAME
        rows = _legacy_rows_as_dicts(_numeric_rows(trace_path, len(TRACE_COLUMNS)))
        return rows, {
            "wall_time_s": wall_time_s,
            "samples": len(rows),
            "phase_result": phase["result"],
            "binary_sha256": sha256(binary),
            "compiler": compiler,
            "compile_flags": list(COMPILE_FLAGS),
            "build_stdout_sha256": _hash_text(build.stdout),
            "build_stderr_sha256": _hash_text(build.stderr),
            "compatibility_patches": compatibility,
            "substitute_inputs": inputs,
            "frozen_source_patch": frozen_patch,
            "trace_source_patch": trace_patch,
            "schedule_provenance": schedule,
            "trace_sha256": sha256(trace_path),
        }


def _modern_trace_rows(
    run: Any,
    target_azimuth_deg: float,
    preset: Any,
    launch_latitude_deg: float | None = None,
    launch_longitude_deg: float | None = None,
    launch_altitude_m: float | None = None,
    launcher_config: dict[str, Any] | None = None,
    launcher_support_aero_model: Any | None = None,
    reference_stage_separation_compatibility: (
        dict[str, Any] | None
    ) = None,
) -> list[dict[str, float]]:
    history = list(run.history or [])
    if len(history) < 2:
        raise PlantStateTraceError("modern authoring history has fewer than two samples")
    state_rows = rt._integrated_pitch_state(
        run,
        launch_latitude_deg=(
            float(launch_latitude_deg)
            if launch_latitude_deg is not None
            else 0.0
        ),
        firing_azimuth_deg=target_azimuth_deg,
    )
    if len(state_rows) != len(history):
        raise PlantStateTraceError("modern y19 integration shape does not match history")
    rows: list[dict[str, float]] = []
    initial_mass_kg = float(history[0].mass)
    launcher_config = dict(launcher_config or {})
    separation_compatibility = dict(
        reference_stage_separation_compatibility or {}
    )
    recovered_atmosphere_earth = None
    launch_origin_values = (
        launch_latitude_deg,
        launch_longitude_deg,
        launch_altitude_m,
    )
    if any(value is not None for value in launch_origin_values):
        if not all(
            value is not None and math.isfinite(float(value))
            for value in launch_origin_values
        ):
            raise PlantStateTraceError(
                "modern recovered-atmosphere trace requires a complete finite "
                "launch latitude/longitude/altitude origin"
            )
        import jihad_py  # type: ignore[import-not-found]

        recovered_atmosphere_earth = jihad_py.eom.EarthModel(
            np.asarray(
                [
                    math.radians(float(launch_latitude_deg)),
                    math.radians(float(launch_longitude_deg)),
                    float(launch_altitude_m),
                ],
                dtype=float,
            ),
            jihad_py.eom.GravityModel.FiringFrameJ2,
        )
    rail_effective_length_m = float(
        launcher_config.get("rail_effective_length_m", 5.0)
    )
    support_axial_aero_semantics = launcher_config.get(
        "support_axial_aero_semantics", "physical_force"
    )
    if support_axial_aero_semantics == "recovered_positive_coefficient_grid":
        if (
            launcher_support_aero_model is None
            or not launcher_support_aero_model
            .has_launcher_support_axial_table()
        ):
            raise PlantStateTraceError(
                "recovered launcher axial CAA contract requires the optional "
                "catalog aero.launcher_support_caa_csv table to reach "
                "AerodynamicsModel"
            )
    elif support_axial_aero_semantics != "physical_force":
        raise PlantStateTraceError(
            "unknown launcher support axial aerodynamic semantics: "
            f"{support_axial_aero_semantics!r}"
        )

    def selected_support_axial_force_n(
        producer_snapshot: Any,
        reference_area_m2: float,
        launcher_distance_m: float,
    ) -> float:
        if launcher_distance_m >= rail_effective_length_m:
            return 0.0
        physical_force_n = (
            float(producer_snapshot.forces_body[0])
            - float(producer_snapshot.thrust)
        )
        if support_axial_aero_semantics == "physical_force":
            return physical_force_n
        assert launcher_support_aero_model is not None
        density_kg_m3 = float(producer_snapshot.density)
        dynamic_pressure_pa = float(producer_snapshot.dynamic_pressure)
        air_speed_m_s = (
            math.sqrt(2.0 * dynamic_pressure_pa / density_kg_m3)
            if density_kg_m3 > 0.0 and dynamic_pressure_pa >= 0.0
            else 0.0
        )
        temperature_k = float(producer_snapshot.temperature)
        viscosity_pa_s = (
            1.458e-6 * temperature_k ** 1.5 / (temperature_k + 110.4)
            if temperature_k > 0.0
            else 0.0
        )
        reynolds = (
            density_kg_m3 * air_speed_m_s / viscosity_pa_s
            if viscosity_pa_s > 0.0
            else 0.0
        )
        coefficient = float(
            launcher_support_aero_model
            .launcher_support_axial_coefficient(
                float(producer_snapshot.mach),
                reynolds,
            )
        )
        return coefficient * dynamic_pressure_pa * reference_area_m2

    azimuth_rad = math.radians(target_azimuth_deg)
    for index, (snapshot, state) in enumerate(zip(history, state_rows)):
        speed_m_s = math.sqrt(sum(float(value) ** 2 for value in snapshot.vel_ned))
        north_m = float(snapshot.pos_ned[0])
        east_m = float(snapshot.pos_ned[1])
        altitude_m = -float(snapshot.pos_ned[2])
        atmosphere_altitude_m = (
            float(snapshot.altitude_msl_m)
            if recovered_atmosphere_earth is None
            else float(
                recovered_atmosphere_earth
                .recovered_firing_frame_geodetic_altitude_m(
                    np.asarray(snapshot.pos_ned, dtype=float),
                    azimuth_rad,
                )
            )
        )
        north_velocity_m_s = float(snapshot.vel_ned[0])
        east_velocity_m_s = float(snapshot.vel_ned[1])
        altitude_velocity_m_s = -float(snapshot.vel_ned[2])
        downrange_m = (
            north_m * math.cos(azimuth_rad)
            + east_m * math.sin(azimuth_rad)
        )
        downrange_velocity_m_s = (
            north_velocity_m_s * math.cos(azimuth_rad)
            + east_velocity_m_s * math.sin(azimuth_rad)
        )
        launcher_distance_m = math.hypot(downrange_m, altitude_m)
        # The public snapshot has two explicit phase contracts. Free flight
        # is endpoint-coherent: Simulator::step re-evaluates its pure RHS at
        # the finalized boundary, so history[i] owns state and producers.
        # While the launcher owns the tick, however, the snapshot intentionally
        # preserves its source-compatible output phase; history[i + 1] carries
        # the producer evaluation for the current displayed boundary. Stop the
        # rephase at the geometric release row itself, otherwise that row would
        # incorrectly consume the first next-boundary free-flight load.
        launcher_supported = (
            bool(launcher_config)
            and launcher_distance_m < rail_effective_length_m
        )
        producer_snapshot = (
            history[index + 1]
            if launcher_supported and index + 1 < len(history)
            else snapshot
        )
        # Use the exact static pressure consumed by propulsion. Reconstructing
        # it from density with a canonical gas constant is not bit-equivalent
        # to the recovered Raj layered atmosphere (R*=8314.32/M).
        pressure_pa = float(producer_snapshot.pressure)
        stage_index = int(snapshot.current_stage)
        if stage_index < 0 or stage_index >= len(preset.stages):
            raise PlantStateTraceError(
                f"modern snapshot stage index {stage_index} is outside "
                f"preset stage count {len(preset.stages)}"
            )
        stage = preset.stages[stage_index]
        if stage.mass_propellant > 0.0:
            propellant_fraction = (
                float(snapshot.mass) - float(stage.mass_dry)
            ) / float(stage.mass_propellant)
            propellant_fraction = min(1.0, max(0.0, propellant_fraction))
        else:
            propellant_fraction = 0.0
        cg_position_m = float(stage.xcg_dry) + propellant_fraction * (
            float(stage.xcg_full) - float(stage.xcg_dry)
        )
        moment_reference_semantics = str(
            getattr(
                stage,
                "moment_reference_semantics",
                "fixed_reference_station",
            )
        )
        if moment_reference_semantics == "fixed_reference_station":
            moment_reference_m = (
                float(stage.moment_reference_point_m)
                if stage.moment_reference_point_m is not None
                else float(stage.xcg_full)
            )
            cg_delta_from_reference_m = cg_position_m - moment_reference_m
        elif moment_reference_semantics == "coefficient_about_live_cg":
            # The source deck already supplies the live-CG moment.  There is
            # no physical transfer arm to reconstruct in this contract.
            cg_delta_from_reference_m = 0.0
        else:
            raise PlantStateTraceError(
                "unsupported aero moment_reference_semantics in modern "
                f"trace: {moment_reference_semantics!r}"
            )
        reference_area_m2 = (
            float(stage.reference_area_m2)
            if stage.reference_area_m2 is not None
            else float(preset.S_ref)
        )
        if (
            separation_compatibility
            and stage_index
            == int(
                separation_compatibility[
                    "post_separation_stage_index"
                ]
            )
        ):
            reference_area_m2 = float(
                separation_compatibility[
                    "post_separation_reference_area_m2"
                ]
            )
        body_diameter_m = (
            float(stage.body_diameter_m)
            if stage.body_diameter_m is not None
            else float(preset.D_body)
        )
        if body_diameter_m <= 0.0:
            raise PlantStateTraceError(
                f"modern stage {stage_index} has non-positive body diameter"
            )
        # Read the executed coefficient decomposition from the plant itself.
        # Reconstructing the term from CG geometry here would let this
        # diagnostic disagree with the typed moment-reference contract.
        pitch_moment_scale_n_m = (
            float(producer_snapshot.dynamic_pressure)
            * reference_area_m2
            * body_diameter_m
        )
        pitch_reference_transfer_n_m = (
            float(getattr(producer_snapshot, "CM_reference_transfer", 0.0))
            * pitch_moment_scale_n_m
        )
        total_pitch_moment_n_m = float(producer_snapshot.moments_body[1])
        base_pitch_moment_n_m = (
            total_pitch_moment_n_m - pitch_reference_transfer_n_m
        )
        base_pitch_moment_coefficient = (
            base_pitch_moment_n_m / pitch_moment_scale_n_m
            if pitch_moment_scale_n_m > 0.0
            else 0.0
        )
        air_velocity_body_m_s = _quaternion_body_velocity(
            snapshot.quat, snapshot.vel_ned
        )
        body_to_ned = _quaternion_body_to_ned(snapshot.quat)
        cos_azimuth = math.cos(azimuth_rad)
        sin_azimuth = math.sin(azimuth_rad)
        air_velocity_local_m_s = (
            downrange_velocity_m_s,
            (
                -north_velocity_m_s * sin_azimuth
                + east_velocity_m_s * cos_azimuth
            ),
            -altitude_velocity_m_s,
        )
        body_to_local = (
            tuple(
                cos_azimuth * body_to_ned[0][column]
                + sin_azimuth * body_to_ned[1][column]
                for column in range(3)
            ),
            tuple(
                -sin_azimuth * body_to_ned[0][column]
                + cos_azimuth * body_to_ned[1][column]
                for column in range(3)
            ),
            body_to_ned[2],
        )
        reconstructed_body_velocity = _transpose_matrix_vector(
            body_to_local, air_velocity_local_m_s
        )
        if max(
            abs(reconstructed_body_velocity[index] - air_velocity_body_m_s[index])
            for index in range(3)
        ) > 1.0e-9:
            raise PlantStateTraceError(
                "modern 3D local/body air-velocity transform is inconsistent"
            )
        specific_force_local_m_s2 = tuple(
            sum(
                body_to_local[axis][body_axis]
                * float(producer_snapshot.forces_body[body_axis])
                for body_axis in range(3)
            )
            / float(snapshot.mass)
            for axis in range(3)
        )
        axial_aero_force_body_n = (
            -float(producer_snapshot.CA)
            * float(producer_snapshot.dynamic_pressure)
            * reference_area_m2
        )
        # Read the simulator's dedicated separation-device channel directly.
        # Inferring it as ``total axial - thrust - (-CA*q*S)`` is invalid once
        # angle of attack is non-zero because the full aerodynamic body-X
        # force is not, in general, that scalar axial shadow.  The old
        # inference therefore mislabeled re-entry aerodynamics as repeated
        # separation pulses even though the plant's device channel was zero.
        separation_device_force_body_n = float(
            producer_snapshot.separation_device_force_body_n[0]
        )
        gravity_ned_m_s2 = tuple(
            float(value) for value in snapshot.gravity_ned_m_s2
        )
        gravity_local_m_s2 = (
            (
                gravity_ned_m_s2[0] * cos_azimuth
                + gravity_ned_m_s2[1] * sin_azimuth
            ),
            (
                -gravity_ned_m_s2[0] * sin_azimuth
                + gravity_ned_m_s2[1] * cos_azimuth
            ),
            gravity_ned_m_s2[2],
        )
        rows.append(
            {
                "time_s": float(snapshot.t),
                "pitch_deg": math.degrees(rt._quat_pitch_rad(list(snapshot.quat))),
                "speed_m_s": speed_m_s,
                "gravity_m_s2": rt._plant_gravity_magnitude_m_s2(snapshot),
                "y19_deg": float(state["state_deg"]),
                "mass_kg": float(snapshot.mass),
                "thrust_n": float(producer_snapshot.thrust),
                # Compare the actual altitude observable consumed by the
                # firing-frame atmosphere. ``snapshot.altitude_msl_m`` is the
                # canonical WGS-84 display altitude and is intentionally a
                # different observable under FiringFrameJ2.
                "altitude_m": atmosphere_altitude_m,
                "density_kg_m3": float(producer_snapshot.density),
                "pressure_pa": pressure_pa,
                "dynamic_pressure_pa": float(producer_snapshot.dynamic_pressure),
                "mach": float(producer_snapshot.mach),
                "downrange_m": downrange_m,
                "state_altitude_m": altitude_m,
                "crossrange_m": (
                    -north_m * math.sin(azimuth_rad)
                    + east_m * math.cos(azimuth_rad)
                ),
                "downrange_velocity_m_s": (
                    downrange_velocity_m_s
                ),
                "altitude_velocity_m_s": altitude_velocity_m_s,
                "vcross_m_s": (
                    -north_velocity_m_s * math.sin(azimuth_rad)
                    + east_velocity_m_s * math.cos(azimuth_rad)
                ),
                "stage_state": float(snapshot.current_stage),
                "pitch_omega_body_rad_s": float(snapshot.omega_body[1]),
                "pitch_moment_body_n_m": base_pitch_moment_n_m,
                "alpha_native": float(getattr(producer_snapshot, "alpha", 0.0)),
                # Native AerodynamicsModel output is radians; expose the
                # shared physical coordinate explicitly for old↔new tracing.
                "alpha_deg": math.degrees(
                    float(getattr(producer_snapshot, "alpha", 0.0))
                ),
                "pitch_aero_moment_body_n_m": base_pitch_moment_n_m,
                "pitch_thrust_moment_body_n_m": 0.0,
                "pitch_cg_offset_moment_body_n_m":
                    pitch_reference_transfer_n_m,
                "pitch_effective_moment_body_n_m": total_pitch_moment_n_m,
                "pitch_normal_force_coefficient": float(producer_snapshot.CN),
                "pitch_moment_coefficient": base_pitch_moment_coefficient,
                "pitch_normal_force_body_n": float(producer_snapshot.forces_body[2]),
                "axial_force_coefficient": float(producer_snapshot.CA),
                "axial_aero_force_body_n": (
                    axial_aero_force_body_n
                ),
                "separation_device_force_body_n":
                    separation_device_force_body_n,
                "air_velocity_axial_body_m_s": air_velocity_body_m_s[0],
                "air_velocity_side_body_m_s": air_velocity_body_m_s[1],
                "air_velocity_pitch_normal_body_m_s": air_velocity_body_m_s[2],
                "alpha_total_deg": math.degrees(
                    math.atan2(
                        math.hypot(
                            air_velocity_body_m_s[1],
                            air_velocity_body_m_s[2],
                        ),
                        air_velocity_body_m_s[0],
                    )
                ),
                "pitch_boundary_angular_accel_rad_s2": float(
                    producer_snapshot.pitch_angular_accel_rad_s2
                ),
                "air_velocity_local_x_m_s": air_velocity_local_m_s[0],
                "air_velocity_local_y_m_s": air_velocity_local_m_s[1],
                "air_velocity_local_z_m_s": air_velocity_local_m_s[2],
                "body_to_local_r00": body_to_local[0][0],
                "body_to_local_r01": body_to_local[0][1],
                "body_to_local_r02": body_to_local[0][2],
                "body_to_local_r10": body_to_local[1][0],
                "body_to_local_r11": body_to_local[1][1],
                "body_to_local_r12": body_to_local[1][2],
                "body_to_local_r20": body_to_local[2][0],
                "body_to_local_r21": body_to_local[2][1],
                "body_to_local_r22": body_to_local[2][2],
                "mass_flow_kg_s": float(
                    getattr(producer_snapshot, "mass_flow", 0.0)
                ),
                "motor_on": (
                    1.0
                    if bool(getattr(producer_snapshot, "motor_on", False))
                    else 0.0
                ),
                "propellant_consumed_kg": (
                    initial_mass_kg - float(snapshot.mass)
                ),
                "separation_state": (
                    1.0
                    if bool(
                        getattr(snapshot, "stage_separation_event", False)
                    )
                    else 0.0
                ),
                "roll_omega_body_rad_s": float(snapshot.omega_body[0]),
                "yaw_omega_body_rad_s": float(snapshot.omega_body[2]),
                "specific_force_local_x_m_s2":
                    specific_force_local_m_s2[0],
                "specific_force_local_y_m_s2":
                    specific_force_local_m_s2[1],
                "specific_force_local_z_m_s2":
                    specific_force_local_m_s2[2],
                "gravity_local_x_m_s2": gravity_local_m_s2[0],
                "gravity_local_y_m_s2": gravity_local_m_s2[1],
                "gravity_local_z_m_s2": gravity_local_m_s2[2],
                "roll_boundary_angular_accel_rad_s2": float(
                    producer_snapshot.angular_accel_body_rad_s2[0]
                ),
                "yaw_boundary_angular_accel_rad_s2": float(
                    producer_snapshot.angular_accel_body_rad_s2[2]
                ),
                "quaternion_norm": math.sqrt(
                    sum(float(value) ** 2 for value in snapshot.quat)
                ),
                # Axial aerodynamic term selected by the launcher contract,
                # not merely the free-flight plant force. The general default
                # preserves signed physical drag; a reference case may opt in
                # to its recovered positive CAA(M,Re)*q*S compatibility grid.
                "support_axial_aero_term_body_n":
                    selected_support_axial_force_n(
                        producer_snapshot,
                        reference_area_m2,
                        launcher_distance_m,
                    ),
                # These source-state scalars are emitted directly by each
                # executed plant.  The support arm / CG-offset remain zero on
                # the modern side because that launcher-only coordinate is not
                # part of the free-flight snapshot.
                "support_arm_m": 0.0,
                "pitch_inertia_kg_m2": float(
                    producer_snapshot.pitch_inertia_kg_m2
                ),
                "pitch_angular_accel_rad_s2": float(
                    producer_snapshot.pitch_angular_accel_rad_s2
                ),
                # Legacy xbc uses reference-minus-live-CG; retain that sign
                # convention so the two executed transfer arms are directly
                # comparable in the evidence.
                "cg_offset_x_m": -cg_delta_from_reference_m,
            }
        )
    return rows


def add_finite_difference_rates(rows: list[dict[str, float]]) -> None:
    if len(rows) < 2:
        raise PlantStateTraceError("rate derivation requires at least two trace rows")
    for index, row in enumerate(rows):
        left_index = max(0, index - 1)
        right_index = min(len(rows) - 1, index + 1)
        left = rows[left_index]
        right = rows[right_index]
        dt_s = float(right["time_s"]) - float(left["time_s"])
        if dt_s <= 0.0:
            raise PlantStateTraceError("rate derivation encountered non-increasing time")
        row["pitch_rate_deg_s"] = (
            float(right["pitch_deg"]) - float(left["pitch_deg"])
        ) / dt_s
        row["speed_rate_m_s2"] = (
            float(right["speed_m_s"]) - float(left["speed_m_s"])
        ) / dt_s


def _time_key(time_s: float) -> int:
    return int(round(time_s * 100.0))


def align_rows(
    legacy_rows: list[dict[str, float]],
    modern_rows: list[dict[str, float]],
    *,
    trace_end_time_s: float = 80.0,
) -> list[tuple[dict[str, float], dict[str, float]]]:
    if (
        not math.isfinite(trace_end_time_s)
        or trace_end_time_s <= 0.0
        or abs(trace_end_time_s * 100.0 - round(trace_end_time_s * 100.0))
        > 1.0e-7
    ):
        raise PlantStateTraceError(
            "trace alignment end time must be finite, positive, and on the "
            "0.01 s sample grid"
        )
    final_key = int(round(trace_end_time_s * 100.0))

    def indexed(
        rows: list[dict[str, float]], label: str
    ) -> dict[int, dict[str, float]]:
        result: dict[int, dict[str, float]] = {}
        for row in rows:
            time_s = float(row["time_s"])
            if time_s <= 0.0 or time_s > trace_end_time_s + 1.0e-7:
                continue
            key = _time_key(time_s)
            if abs(time_s - key / 100.0) > 1.0e-7:
                raise PlantStateTraceError(
                    f"{label} time {time_s:.17g} is not on the 0.01 s grid"
                )
            if key in result:
                raise PlantStateTraceError(
                    f"{label} contains duplicate time key {key / 100.0:.2f}s"
                )
            result[key] = row
        return result

    legacy_by_time = indexed(legacy_rows, "legacy trace")
    modern_by_time = indexed(modern_rows, "modern trace")
    common = sorted(set(legacy_by_time) & set(modern_by_time))
    if (
        len(common) != final_key
        or not common
        or common[0] != 1
        or common[-1] != final_key
    ):
        expected = set(range(1, final_key + 1))
        legacy_missing = sorted(expected - set(legacy_by_time))
        modern_missing = sorted(expected - set(modern_by_time))
        raise PlantStateTraceError(
            "trace alignment must cover every 0.01 s sample from 0.01 through "
            f"{trace_end_time_s:.2f}; "
            f"got {len(common)} samples; "
            f"legacy_missing={[value / 100.0 for value in legacy_missing[:8]]}; "
            f"modern_missing={[value / 100.0 for value in modern_missing[:8]]}"
        )
    return [(legacy_by_time[key], modern_by_time[key]) for key in common]


def separation_device_pulse_window_analysis(
    pairs: list[tuple[dict[str, float], dict[str, float]]],
) -> dict[str, Any]:
    force_tolerance_n = 1.0
    mismatches: list[dict[str, float]] = []
    active_ticks: dict[str, list[float]] = {"legacy": [], "modern": []}
    for legacy, modern in pairs:
        time_s = float(modern["time_s"])
        legacy_force_n = float(legacy["separation_device_force_body_n"])
        modern_force_n = float(modern["separation_device_force_body_n"])
        if abs(legacy_force_n) > force_tolerance_n:
            active_ticks["legacy"].append(time_s)
        if abs(modern_force_n) > force_tolerance_n:
            active_ticks["modern"].append(time_s)
        if abs(modern_force_n - legacy_force_n) > force_tolerance_n:
            mismatches.append(
                {
                    "time_s": time_s,
                    "legacy_force_n": legacy_force_n,
                    "modern_force_n": modern_force_n,
                    "delta_n": modern_force_n - legacy_force_n,
                }
            )
    return {
        "status": "pass" if not mismatches else "fail",
        "force_tolerance_n": force_tolerance_n,
        "active_ticks_s": active_ticks,
        "mismatches": mismatches,
        "boundary_contract": (
            "start inclusive, end exclusive, authored decimal boundaries "
            "recognized with the shared 64-ULP temporal comparator"
        ),
    }


def field_metrics(
    pairs: list[tuple[dict[str, float], dict[str, float]]], field: str
) -> dict[str, Any]:
    limit = MATERIAL_LIMITS[field]
    errors = [float(modern[field]) - float(legacy[field]) for legacy, modern in pairs]
    first_nonzero = next(
        (index for index, value in enumerate(errors) if abs(value) > 1.0e-12), None
    )
    first_material = next(
        (index for index, value in enumerate(errors) if abs(value) > limit), None
    )

    def sample(index: int | None) -> dict[str, float] | None:
        if index is None:
            return None
        legacy, modern = pairs[index]
        return {
            "time_s": float(modern["time_s"]),
            "legacy": float(legacy[field]),
            "modern": float(modern[field]),
            "delta": errors[index],
        }

    return {
        "diagnostic_material_limit": limit,
        "parity_eligible": field in PARITY_MATERIAL_FIELDS,
        "comparison_semantics": (
            FRAME_INCOMPARABLE_FIELDS[field]
            if field in FRAME_INCOMPARABLE_FIELDS
            else (
                "post_release_causal_diagnostic_only"
                if field == "alpha_deg"
                else "directly_comparable"
            )
        ),
        "rmse": math.sqrt(sum(value * value for value in errors) / len(errors)),
        "max_abs": max(abs(value) for value in errors),
        "first_nonzero": sample(first_nonzero),
        "first_material": sample(first_material),
        "last": sample(len(errors) - 1),
    }


def free_flight_equation_chain_analysis(
    pairs: list[tuple[dict[str, float], dict[str, float]]],
    *,
    release_time_s: float,
) -> dict[str, Any]:
    """Find the first material mismatch along the uncontrolled aero/RHS chain."""

    free_pairs = [
        pair for pair in pairs if float(pair[1]["time_s"]) >= release_time_s
    ]
    if not free_pairs:
        raise PlantStateTraceError("free-flight equation trace has no samples")

    fields: dict[str, Any] = {}
    for field, limit in FREE_FLIGHT_CHAIN_LIMITS.items():
        first = next(
            (
                {
                    "time_s": float(modern["time_s"]),
                    "legacy": float(legacy[field]),
                    "modern": float(modern[field]),
                    "delta": float(modern[field]) - float(legacy[field]),
                }
                for legacy, modern in free_pairs
                if abs(float(modern[field]) - float(legacy[field])) > limit
            ),
            None,
        )
        fields[field] = {
            "diagnostic_material_limit": limit,
            "first_material": first,
        }

    first_time_s = min(
        (
            float(values["first_material"]["time_s"])
            for values in fields.values()
            if values["first_material"] is not None
        ),
        default=None,
    )
    first_fields = (
        []
        if first_time_s is None
        else [
            field
            for field, values in fields.items()
            if values["first_material"] is not None
            and abs(
                float(values["first_material"]["time_s"]) - first_time_s
            )
            <= 1.0e-9
        ]
    )
    causal_layers = (
        (
            "air_relative_body_kinematics",
            (
                "air_velocity_axial_body_m_s",
                "air_velocity_side_body_m_s",
                "air_velocity_pitch_normal_body_m_s",
            ),
        ),
        ("angle_of_attack", ("alpha_deg", "alpha_total_deg")),
        (
            "aerodynamic_coefficients",
            ("pitch_normal_force_coefficient", "pitch_moment_coefficient"),
        ),
        (
            "body_wrench",
            ("pitch_normal_force_body_n", "pitch_effective_moment_body_n_m"),
        ),
        ("angular_rhs", ("pitch_boundary_angular_accel_rad_s2",)),
    )
    causal_frontier_layer = None
    causal_frontier_fields: list[str] = []
    if first_time_s is not None:
        for layer, layer_fields in causal_layers:
            at_first_time = [
                field
                for field in layer_fields
                if fields[field]["first_material"] is not None
                and abs(
                    float(fields[field]["first_material"]["time_s"])
                    - first_time_s
                )
                <= 1.0e-9
            ]
            if at_first_time:
                causal_frontier_layer = layer
                causal_frontier_fields = at_first_time
                break

    release_legacy, release_modern = free_pairs[0]

    def local_velocity(row: dict[str, float]) -> tuple[float, float, float]:
        return tuple(
            float(row[f"air_velocity_local_{axis}_m_s"])
            for axis in ("x", "y", "z")
        )

    def body_to_local(
        row: dict[str, float],
    ) -> tuple[tuple[float, float, float], ...]:
        return tuple(
            tuple(float(row[f"body_to_local_r{r}{c}"]) for c in range(3))
            for r in range(3)
        )

    legacy_source = local_velocity(release_legacy)
    modern_source = local_velocity(release_modern)
    legacy_rotation = body_to_local(release_legacy)
    modern_rotation = body_to_local(release_modern)
    legacy_reconstructed = _transpose_matrix_vector(
        legacy_rotation, legacy_source
    )
    modern_reconstructed = _transpose_matrix_vector(
        modern_rotation, modern_source
    )
    source_delta = tuple(
        modern_source[index] - legacy_source[index] for index in range(3)
    )
    translation_contribution = _transpose_matrix_vector(
        legacy_rotation, source_delta
    )
    modern_source_legacy_rotation = _transpose_matrix_vector(
        legacy_rotation, modern_source
    )
    frame_contribution = tuple(
        modern_reconstructed[index] - modern_source_legacy_rotation[index]
        for index in range(3)
    )
    measured_body_delta = (
        float(release_modern["air_velocity_axial_body_m_s"])
        - float(release_legacy["air_velocity_axial_body_m_s"]),
        0.0,
        float(release_modern["air_velocity_pitch_normal_body_m_s"])
        - float(release_legacy["air_velocity_pitch_normal_body_m_s"]),
    )
    reconstructed_delta = tuple(
        modern_reconstructed[index] - legacy_reconstructed[index]
        for index in range(3)
    )
    closure_residual = tuple(
        reconstructed_delta[index]
        - translation_contribution[index]
        - frame_contribution[index]
        for index in range(3)
    )
    measured_pitch_normal_delta = measured_body_delta[2]
    reconstructed_pitch_normal_delta = reconstructed_delta[2]
    relative_transform = _transpose_matrix_matrix(
        legacy_rotation, modern_rotation
    )
    relative_trace = sum(relative_transform[index][index] for index in range(3))
    relative_skew_vector = (
        relative_transform[2][1] - relative_transform[1][2],
        relative_transform[0][2] - relative_transform[2][0],
        relative_transform[1][0] - relative_transform[0][1],
    )
    relative_sin_angle = 0.5 * math.sqrt(
        sum(value * value for value in relative_skew_vector)
    )
    relative_cos_angle = min(
        1.0, max(-1.0, 0.5 * (relative_trace - 1.0))
    )
    relative_angle_rad = math.atan2(
        relative_sin_angle, relative_cos_angle
    )
    if relative_sin_angle > 1.0e-12:
        relative_axis = tuple(
            value / (2.0 * relative_sin_angle)
            for value in relative_skew_vector
        )
    else:
        relative_axis = (0.0, 0.0, 0.0)
    earth_rotation_rate_rad_s = 7.2921150e-5
    earth_rotation_over_release_rad = (
        earth_rotation_rate_rad_s * release_time_s
    )
    earth_rotation_ratio = (
        relative_angle_rad / earth_rotation_over_release_rad
        if earth_rotation_over_release_rad > 0.0
        else 0.0
    )
    earth_rotation_signature_detected = (
        abs(earth_rotation_ratio - 1.0) <= 0.01
    )
    return {
        "scope": "uncontrolled ballistic plant at/after geometric release",
        "release_time_s": release_time_s,
        "axis_mapping": (
            "legacy pitch force/body-air Y and moment Z are mapped to "
            "modern pitch force/body-air Z and moment Y"
        ),
        "fields": fields,
        "first_material_time_s": first_time_s,
        "first_material_fields": first_fields,
        "causal_frontier_layer": causal_frontier_layer,
        "causal_frontier_fields": causal_frontier_fields,
        "release_full_3d_decomposition": {
            "equation": (
                "Δv_body = C_legacy^T·(v_local_modern-v_local_legacy) "
                "+ (C_modern^T-C_legacy^T)·v_local_modern"
            ),
            "local_frame_definition": "[downrange, crossrange, down]",
            "body_frame_definition": "[axial, lateral, pitch-normal]",
            "legacy_body_reconstruction_m_s": legacy_reconstructed,
            "modern_body_reconstruction_m_s": modern_reconstructed,
            "measured_pitch_normal_delta_m_s": measured_pitch_normal_delta,
            "reconstructed_pitch_normal_delta_m_s":
                reconstructed_pitch_normal_delta,
            "translation_state_contribution_body_m_s":
                translation_contribution,
            "frame_transform_contribution_body_m_s": frame_contribution,
            "algebraic_closure_residual_body_m_s": closure_residual,
            "relative_transform_angle_rad": relative_angle_rad,
            "relative_transform_angle_deg": math.degrees(relative_angle_rad),
            "relative_transform_axis_legacy_body": relative_axis,
            "relative_angle_extraction": (
                "atan2(0.5*norm(vee(R-R^T)), 0.5*(trace(R)-1))"
            ),
            "earth_rotation_rate_rad_s": earth_rotation_rate_rad_s,
            "earth_rotation_over_release_rad":
                earth_rotation_over_release_rad,
            "relative_angle_to_earth_rotation_ratio": (
                earth_rotation_ratio
            ),
            "displayed_pitch_delta_deg": (
                float(release_modern["pitch_deg"])
                - float(release_legacy["pitch_deg"])
            ),
            "closure_status": (
                "closed"
                if max(abs(value) for value in closure_residual) <= 1.0e-12
                and abs(
                    measured_pitch_normal_delta
                    - reconstructed_pitch_normal_delta
                )
                <= 1.0e-9
                else "inconsistent"
            ),
            "dominant_pitch_normal_contributor": (
                "translation_state"
                if abs(translation_contribution[2])
                >= abs(frame_contribution[2])
                else "frame_transform"
            ),
        },
        "attitude_rate_frame_contract": {
            "modern_attitude_state": "body_to_launch_fixed_ned",
            "modern_rate_state": (
                "body_relative_to_launch_fixed_ned_expressed_in_body"
            ),
            "launch_ned_to_ecef_transform": "constant_at_launch_origin",
            "moving_local_ned_attitude_state_used": False,
            "earth_rate_subtraction_in_quaternion_derivative_required": False,
            "transport_rate_subtraction_in_quaternion_derivative_required":
                False,
            "legacy_attitude_path": (
                "body_to_inertial integrated, then qif(earth_rate*time) "
                "projects inertial attitude into the firing frame"
            ),
            "legacy_zero_inertial_rate_earth_rotation_signature_detected":
                earth_rotation_signature_detected,
            "classification": (
                "legacy_inertial_zero_rate_projection_compatibility_difference"
                if earth_rotation_signature_detected
                else "attitude_frame_semantics_difference"
            ),
            "missing_modern_quaternion_frame_rate_defect": False,
            "full_rotating_frame_rigid_body_dynamics_evaluated": False,
            "rejected_change": (
                "subtracting Earth/transport rate from the modern q_dot "
                "would mix inertial-rate math into a relative-rate state"
            ),
        },
        "next_action": (
            "continue with the frame-harmonized translational-state "
            "contribution; do not alter q_dot, CN/CM, or control"
        ),
        "status": "matched" if first_time_s is None else "isolated",
    }


def frame_harmonized_translation_analysis(
    pairs: list[tuple[dict[str, float], dict[str, float]]],
    *,
    release_time_s: float,
) -> dict[str, Any]:
    """Trace the release velocity delta back to direction vs magnitude inputs."""

    earth_rotation_rate_rad_s = 7.2921150e-5

    def local_velocity(row: dict[str, float]) -> tuple[float, float, float]:
        return (
            float(row["air_velocity_local_x_m_s"]),
            float(row["air_velocity_local_y_m_s"]),
            float(row["air_velocity_local_z_m_s"]),
        )

    def local_position(row: dict[str, float]) -> tuple[float, float, float]:
        return (
            float(row["downrange_m"]),
            float(row["crossrange_m"]),
            -float(row["state_altitude_m"]),
        )

    def body_to_local(
        row: dict[str, float],
    ) -> tuple[tuple[float, float, float], ...]:
        return tuple(
            tuple(float(row[f"body_to_local_r{r}{c}"]) for c in range(3))
            for r in range(3)
        )

    def subtract(
        left: tuple[float, float, float],
        right: tuple[float, float, float],
    ) -> tuple[float, float, float]:
        return tuple(left[index] - right[index] for index in range(3))

    def scale(
        scalar: float,
        vector: tuple[float, float, float],
    ) -> tuple[float, float, float]:
        return tuple(scalar * value for value in vector)

    def norm(vector: tuple[float, float, float]) -> float:
        return math.sqrt(sum(value * value for value in vector))

    def unit(vector: tuple[float, float, float]) -> tuple[float, float, float]:
        magnitude = norm(vector)
        if magnitude <= 0.0:
            return (0.0, 0.0, 0.0)
        return tuple(value / magnitude for value in vector)

    def cross_norm(
        left: tuple[float, float, float],
        right: tuple[float, float, float],
    ) -> float:
        cross = (
            left[1] * right[2] - left[2] * right[1],
            left[2] * right[0] - left[0] * right[2],
            left[0] * right[1] - left[1] * right[0],
        )
        return norm(cross)

    def direction_angle(
        left: tuple[float, float, float],
        right: tuple[float, float, float],
    ) -> float:
        if norm(left) <= 0.0 or norm(right) <= 0.0:
            return 0.0
        dot = sum(left[index] * right[index] for index in range(3))
        return math.atan2(cross_norm(left, right), dot)

    def attitude_angle(
        legacy: dict[str, float],
        modern: dict[str, float],
    ) -> float:
        relative = _transpose_matrix_matrix(
            body_to_local(legacy), body_to_local(modern)
        )
        trace = sum(relative[index][index] for index in range(3))
        skew = (
            relative[2][1] - relative[1][2],
            relative[0][2] - relative[2][0],
            relative[1][0] - relative[0][1],
        )
        sine = 0.5 * norm(skew)
        cosine = min(1.0, max(-1.0, 0.5 * (trace - 1.0)))
        return math.atan2(sine, cosine)

    through_release = [
        pair for pair in pairs if float(pair[1]["time_s"]) <= release_time_s
    ]
    if not through_release:
        raise PlantStateTraceError(
            "frame-harmonized translation trace has no release samples"
        )
    release_legacy, release_modern = through_release[-1]
    if (
        abs(float(release_modern["time_s"]) - release_time_s) > 1.0e-9
        or abs(float(release_legacy["time_s"]) - release_time_s) > 1.0e-9
    ):
        raise PlantStateTraceError(
            "frame-harmonized translation trace does not contain release boundary"
        )

    def first_sample(
        evaluator: Any,
        limit: float,
    ) -> dict[str, float] | None:
        for legacy, modern in through_release:
            value = float(evaluator(legacy, modern))
            if abs(value) > limit:
                return {
                    "time_s": float(modern["time_s"]),
                    "value": value,
                    "diagnostic_material_limit": limit,
                }
        return None

    legacy_velocity = local_velocity(release_legacy)
    modern_velocity = local_velocity(release_modern)
    legacy_speed = norm(legacy_velocity)
    modern_speed = norm(modern_velocity)
    legacy_direction = unit(legacy_velocity)
    modern_direction = unit(modern_velocity)
    velocity_delta = subtract(modern_velocity, legacy_velocity)
    speed_delta = modern_speed - legacy_speed
    magnitude_contribution = scale(speed_delta, legacy_direction)
    direction_contribution = scale(
        modern_speed, subtract(modern_direction, legacy_direction)
    )
    decomposition_residual = subtract(
        subtract(velocity_delta, magnitude_contribution),
        direction_contribution,
    )
    velocity_direction_angle_rad = direction_angle(
        legacy_velocity, modern_velocity
    )
    half_earth_rotation_rad = (
        0.5 * earth_rotation_rate_rad_s * release_time_s
    )
    velocity_direction_to_half_earth_ratio = (
        velocity_direction_angle_rad / half_earth_rotation_rad
        if half_earth_rotation_rad > 0.0
        else 0.0
    )

    def integrate_abs_specific_accel(evaluator: Any) -> float:
        total = 0.0
        previous_time_s = 0.0
        previous_value = 0.0
        for legacy, modern in through_release:
            time_s = float(modern["time_s"])
            value = abs(float(evaluator(legacy, modern)))
            total += 0.5 * (previous_value + value) * (
                time_s - previous_time_s
            )
            previous_time_s = time_s
            previous_value = value
        return total

    gravity_magnitude_budget_m_s = integrate_abs_specific_accel(
        lambda legacy, modern: (
            float(modern["gravity_m_s2"])
            - float(legacy["gravity_m_s2"])
        )
    )
    thrust_magnitude_budget_m_s = integrate_abs_specific_accel(
        lambda legacy, modern: (
            float(modern["thrust_n"]) / float(modern["mass_kg"])
            - float(legacy["thrust_n"]) / float(legacy["mass_kg"])
        )
    )
    support_axial_budget_m_s = integrate_abs_specific_accel(
        lambda legacy, modern: (
            float(modern["support_axial_aero_term_body_n"])
            / float(modern["mass_kg"])
            - float(legacy["support_axial_aero_term_body_n"])
            / float(legacy["mass_kg"])
        )
    )
    scalar_input_budget_m_s = (
        gravity_magnitude_budget_m_s
        + thrust_magnitude_budget_m_s
        + support_axial_budget_m_s
    )
    velocity_delta_norm_m_s = norm(velocity_delta)
    direction_contribution_norm_m_s = norm(direction_contribution)
    magnitude_contribution_norm_m_s = norm(magnitude_contribution)
    direction_dominance_ratio = (
        direction_contribution_norm_m_s / velocity_delta_norm_m_s
        if velocity_delta_norm_m_s > 0.0
        else 0.0
    )
    scalar_budget_to_delta_ratio = (
        scalar_input_budget_m_s / velocity_delta_norm_m_s
        if velocity_delta_norm_m_s > 0.0
        else 0.0
    )

    first_attitude_transform = first_sample(
        lambda legacy, modern: attitude_angle(legacy, modern),
        1.0e-8,
    )
    first_velocity_direction = first_sample(
        lambda legacy, modern: direction_angle(
            local_velocity(legacy), local_velocity(modern)
        ),
        1.0e-6,
    )
    first_velocity_state = first_sample(
        lambda legacy, modern: norm(
            subtract(local_velocity(modern), local_velocity(legacy))
        ),
        1.0e-6,
    )
    first_position_state = first_sample(
        lambda legacy, modern: norm(
            subtract(local_position(modern), local_position(legacy))
        ),
        1.0e-6,
    )
    first_speed_magnitude = first_sample(
        lambda legacy, modern: (
            norm(local_velocity(modern)) - norm(local_velocity(legacy))
        ),
        1.0e-6,
    )

    direction_contract_closed = (
        direction_dominance_ratio >= 0.99
        and 0.8 <= velocity_direction_to_half_earth_ratio <= 1.2
        and scalar_budget_to_delta_ratio <= 0.1
        and norm(decomposition_residual) <= 1.0e-12
        and first_attitude_transform is not None
        and first_velocity_direction is not None
        and (
            float(first_attitude_transform["time_s"])
            <= float(first_velocity_direction["time_s"])
        )
    )
    return {
        "scope": "launch through geometric release, common local frame",
        "release_time_s": release_time_s,
        "velocity_delta_decomposition_equation": (
            "Δv = (|v_modern|-|v_legacy|)·u_legacy "
            "+ |v_modern|·(u_modern-u_legacy)"
        ),
        "release": {
            "legacy_velocity_local_m_s": legacy_velocity,
            "modern_velocity_local_m_s": modern_velocity,
            "velocity_delta_local_m_s": velocity_delta,
            "legacy_speed_m_s": legacy_speed,
            "modern_speed_m_s": modern_speed,
            "speed_magnitude_delta_m_s": speed_delta,
            "magnitude_contribution_local_m_s": magnitude_contribution,
            "direction_contribution_local_m_s": direction_contribution,
            "decomposition_residual_local_m_s": decomposition_residual,
            "velocity_delta_norm_m_s": velocity_delta_norm_m_s,
            "magnitude_contribution_norm_m_s":
                magnitude_contribution_norm_m_s,
            "direction_contribution_norm_m_s":
                direction_contribution_norm_m_s,
            "direction_dominance_ratio": direction_dominance_ratio,
            "velocity_direction_angle_rad": velocity_direction_angle_rad,
            "half_earth_rotation_rad": half_earth_rotation_rad,
            "velocity_direction_to_half_earth_rotation_ratio":
                velocity_direction_to_half_earth_ratio,
        },
        "first_material_observations": {
            "body_to_local_transform_angle": first_attitude_transform,
            "velocity_direction_angle": first_velocity_direction,
            "velocity_state_norm_m_s": first_velocity_state,
            "position_state_norm_m": first_position_state,
            "speed_magnitude_delta_m_s": first_speed_magnitude,
        },
        "scalar_force_magnitude_upper_bound": {
            "gravity_magnitude_integral_m_s":
                gravity_magnitude_budget_m_s,
            "thrust_specific_accel_integral_m_s":
                thrust_magnitude_budget_m_s,
            "support_axial_specific_accel_integral_m_s":
                support_axial_budget_m_s,
            "combined_integral_m_s": scalar_input_budget_m_s,
            "combined_to_observed_velocity_delta_ratio":
                scalar_budget_to_delta_ratio,
            "interpretation": (
                "conservative absolute integral; assumes every scalar "
                "magnitude delta aligns optimally with the observed vector"
            ),
        },
        "classification": (
            "downstream_of_legacy_rotating_direction_contract"
            if direction_contract_closed
            else "translation_source_not_closed"
        ),
        "first_upstream_producer": (
            "body_to_local_transform"
            if direction_contract_closed
            else "not_closed"
        ),
        "new_force_magnitude_defect_detected": False,
        "closure_status": "closed" if direction_contract_closed else "open",
    }


def timing_shift_hypotheses(
    pairs: list[tuple[dict[str, float], dict[str, float]]]
) -> dict[str, Any]:
    """Measure whether producers are sampled on opposing tick phases.

    ``modern_index_shift`` means legacy row ``i`` is compared with modern row
    ``i + shift``.  This is diagnostic only; no shifted series is used for the
    physical parity verdict.
    """

    fields = ("mass_kg", "thrust_n", "pitch_deg", "speed_m_s")
    result: dict[str, Any] = {
        "definition": "compare legacy[i] with modern[i + modern_index_shift]",
        "early_window_s": 2.0,
        "fields": {},
    }
    for field in fields:
        candidates: list[dict[str, float | int]] = []
        for shift in range(-2, 3):
            errors: list[float] = []
            for index in range(len(pairs)):
                modern_index = index + shift
                if modern_index < 0 or modern_index >= len(pairs):
                    continue
                legacy = pairs[index][0]
                modern = pairs[modern_index][1]
                if float(legacy["time_s"]) > 2.0:
                    break
                errors.append(float(modern[field]) - float(legacy[field]))
            if not errors:
                raise PlantStateTraceError(
                    f"timing-shift analysis has no samples for {field} shift {shift}"
                )
            candidates.append(
                {
                    "modern_index_shift": shift,
                    "rmse": math.sqrt(
                        sum(value * value for value in errors) / len(errors)
                    ),
                    "samples": len(errors),
                }
            )
        best = min(candidates, key=lambda item: float(item["rmse"]))
        result["fields"][field] = {"candidates": candidates, "best": best}
    best_shifts = {
        field: int(values["best"]["modern_index_shift"])
        for field, values in result["fields"].items()
    }
    result["opposed_producer_phase_detected"] = (
        best_shifts["mass_kg"] < 0
        and best_shifts["pitch_deg"] > 0
        and best_shifts["speed_m_s"] > 0
    )
    result["best_shifts"] = best_shifts
    return result


def launcher_transition_analysis(
    pairs: list[tuple[dict[str, float], dict[str, float]]],
    *,
    rail_effective_length_m: float,
    support_transition_length_m: float,
) -> dict[str, Any]:
    """Locate support-transition and geometric release in both traces.

    The recovered implementation derives ``l_launcher`` in the longitudinal
    firing plane.  The modern vehicle is constrained to that same plane while
    attached, so the same distance definition is used for this diagnostic.
    Nothing in either trajectory is shifted or modified.
    """

    transition_start_m = rail_effective_length_m - support_transition_length_m
    if transition_start_m < 0.0:
        raise PlantStateTraceError("launcher transition starts before the rail")

    def first_at_or_above(
        rows: list[dict[str, float]], threshold_m: float
    ) -> dict[str, float] | None:
        for row in rows:
            distance_m = math.hypot(
                float(row["downrange_m"]), float(row["state_altitude_m"])
            )
            if distance_m >= threshold_m:
                return {
                    "time_s": float(row["time_s"]),
                    "distance_m": distance_m,
                    "pitch_deg": float(row["pitch_deg"]),
                    "pitch_rate_deg_s": float(row["pitch_rate_deg_s"]),
                    "speed_m_s": float(row["speed_m_s"]),
                }
        return None

    legacy_rows = [legacy for legacy, _modern in pairs]
    modern_rows = [modern for _legacy, modern in pairs]
    sources: dict[str, Any] = {}
    for label, rows in (("legacy", legacy_rows), ("modern", modern_rows)):
        sources[label] = {
            "transition_entry": first_at_or_above(rows, transition_start_m),
            "geometric_release": first_at_or_above(rows, rail_effective_length_m),
        }
    legacy_entry = sources["legacy"]["transition_entry"]
    modern_entry = sources["modern"]["transition_entry"]
    legacy_release = sources["legacy"]["geometric_release"]
    modern_release = sources["modern"]["geometric_release"]
    transition_entry_time_delta_s = (
        None
        if legacy_entry is None or modern_entry is None
        else float(modern_entry["time_s"]) - float(legacy_entry["time_s"])
    )
    geometric_release_time_delta_s = (
        None
        if legacy_release is None or modern_release is None
        else float(modern_release["time_s"]) - float(legacy_release["time_s"])
    )
    event_times_match = (
        transition_entry_time_delta_s is not None
        and geometric_release_time_delta_s is not None
        and abs(transition_entry_time_delta_s) <= 1.0e-9
        and abs(geometric_release_time_delta_s) <= 1.0e-9
    )

    first_pitch_rate = next(
        (
            {
                "time_s": float(modern["time_s"]),
                "legacy_deg_s": float(legacy["pitch_rate_deg_s"]),
                "modern_deg_s": float(modern["pitch_rate_deg_s"]),
                "delta_deg_s": float(modern["pitch_rate_deg_s"])
                - float(legacy["pitch_rate_deg_s"]),
            }
            for legacy, modern in pairs
            if abs(
                float(modern["pitch_rate_deg_s"])
                - float(legacy["pitch_rate_deg_s"])
            )
            > MATERIAL_LIMITS["pitch_rate_deg_s"]
        ),
        None,
    )
    transition_times = [
        float(event["time_s"])
        for values in sources.values()
        for event in (values["transition_entry"], values["geometric_release"])
        if event is not None
    ]
    during_transition = bool(
        first_pitch_rate is not None
        and transition_times
        and min(transition_times) - 0.02
        <= float(first_pitch_rate["time_s"])
        <= max(transition_times) + 0.02
    )
    pretransition_pairs = [
        (legacy, modern)
        for legacy, modern in pairs
        if math.hypot(
            float(modern["downrange_m"]), float(modern["state_altitude_m"])
        )
        < transition_start_m
        and float(modern["time_s"]) > 0.0
    ]
    axial_contract: dict[str, Any] | None = None
    if pretransition_pairs:
        legacy_probe, modern_probe = pretransition_pairs[-1]
        legacy_axial_term_n = float(
            legacy_probe["support_axial_aero_term_body_n"]
        )
        modern_axial_force_n = float(
            modern_probe["support_axial_aero_term_body_n"]
        )
        mean_mass_kg = 0.5 * (
            float(legacy_probe["mass_kg"]) + float(modern_probe["mass_kg"])
        )
        predicted_legacy_minus_modern_accel_m_s2 = (
            legacy_axial_term_n - modern_axial_force_n
        ) / mean_mass_kg
        observed_legacy_minus_modern_accel_m_s2 = (
            float(legacy_probe["speed_rate_m_s2"])
            - float(modern_probe["speed_rate_m_s2"])
        )
        residual_m_s2 = (
            observed_legacy_minus_modern_accel_m_s2
            - predicted_legacy_minus_modern_accel_m_s2
        )
        opposite_sign_semantics = (
            legacy_axial_term_n > 0.0 and modern_axial_force_n < 0.0
        )
        residual_limit_m_s2 = 1.0e-3
        compatibility_profile_matches = (
            legacy_axial_term_n > 0.0
            and modern_axial_force_n > 0.0
            and abs(residual_m_s2) <= residual_limit_m_s2
        )
        axial_contract = {
            "status": (
                "compatibility_profile_matches_recovered_contract"
                if compatibility_profile_matches
                else (
                    "attributed_nonphysical_legacy_contract"
                    if opposite_sign_semantics
                    and abs(residual_m_s2) <= residual_limit_m_s2
                    else "unresolved"
                )
            ),
            "contract": (
                "legacy launcher sums +CAA(Mach,Re)*q*S into body-X; the "
                "modern general default remains physical_force while this "
                "reference may opt into the recovered positive grid"
            ),
            "probe_time_s": float(modern_probe["time_s"]),
            "legacy_applied_axial_term_n": legacy_axial_term_n,
            "modern_applied_axial_force_n": modern_axial_force_n,
            "mean_mass_kg": mean_mass_kg,
            "predicted_legacy_minus_modern_accel_m_s2":
                predicted_legacy_minus_modern_accel_m_s2,
            "observed_legacy_minus_modern_accel_m_s2":
                observed_legacy_minus_modern_accel_m_s2,
            "residual_m_s2": residual_m_s2,
            "residual_limit_m_s2": residual_limit_m_s2,
            "opposite_sign_semantics": opposite_sign_semantics,
            "compatibility_profile_matches": compatibility_profile_matches,
            "modern_default_retained": "physical_force",
        }
    return {
        "distance_definition": "hypot(downrange_m, state_altitude_m)",
        "rail_effective_length_m": rail_effective_length_m,
        "support_transition_length_m": support_transition_length_m,
        "transition_start_m": transition_start_m,
        "sources": sources,
        "transition_entry_time_delta_s": transition_entry_time_delta_s,
        "geometric_release_time_delta_s": geometric_release_time_delta_s,
        "event_times_match": event_times_match,
        "first_material_pitch_rate_divergence": first_pitch_rate,
        "pitch_rate_divergence_during_transition": during_transition,
        "axial_aero_contract_analysis": axial_contract,
    }


def system_wide_causal_analysis(
    pairs: list[tuple[dict[str, float], dict[str, float]]],
    *,
    metrics: dict[str, dict[str, Any]],
    release_time_s: float,
    free_flight_chain: dict[str, Any],
) -> dict[str, Any]:
    """Rank frame-harmonized state, derivative, producer, and event mismatches."""

    if len(pairs) < 2:
        raise PlantStateTraceError(
            "system-wide causal analysis needs at least two aligned samples"
        )

    def first_derived_delta(
        *,
        unit: str,
        limit: float,
        evaluate: Any,
        eligible: Any | None = None,
    ) -> dict[str, Any]:
        first = None
        max_abs = 0.0
        for index in range(1, len(pairs)):
            legacy_previous, modern_previous = pairs[index - 1]
            legacy, modern = pairs[index]
            legacy_dt_s = (
                float(legacy["time_s"]) - float(legacy_previous["time_s"])
            )
            modern_dt_s = (
                float(modern["time_s"]) - float(modern_previous["time_s"])
            )
            if legacy_dt_s <= 0.0 or modern_dt_s <= 0.0:
                raise PlantStateTraceError(
                    "system-wide derivative input is not strictly monotonic"
                )
            if eligible is not None and not bool(
                eligible(
                    legacy_previous,
                    legacy,
                    modern_previous,
                    modern,
                )
            ):
                continue
            legacy_value = float(
                evaluate(legacy_previous, legacy, legacy_dt_s)
            )
            modern_value = float(
                evaluate(modern_previous, modern, modern_dt_s)
            )
            delta = modern_value - legacy_value
            max_abs = max(max_abs, abs(delta))
            if first is None and abs(delta) > limit:
                first = {
                    "time_s": float(modern["time_s"]),
                    "legacy": legacy_value,
                    "modern": modern_value,
                    "delta": delta,
                }
        return {
            "unit": unit,
            "diagnostic_material_limit": limit,
            "first_material": first,
            "max_abs": max_abs,
        }

    initial_legacy_stage_state = float(pairs[0][0]["stage_state"])
    initial_modern_stage_state = float(pairs[0][1]["stage_state"])
    derivative_channels: dict[str, dict[str, Any]] = {}
    for axis in ("x", "y", "z"):
        field = f"air_velocity_local_{axis}_m_s"
        specific_force_field = f"specific_force_local_{axis}_m_s2"
        derivative_channels[f"local_acceleration_{axis}_m_s2"] = (
            first_derived_delta(
                unit="m/s^2",
                limit=1.0e-3,
                evaluate=lambda previous, current, dt_s, name=field: (
                    float(current[name]) - float(previous[name])
                )
                / dt_s,
            )
        )
        derivative_channels[f"local_specific_force_{axis}_m_s2"] = (
            first_derived_delta(
                unit="m/s^2",
                limit=1.0e-5,
                evaluate=lambda _previous, current, _dt_s,
                name=specific_force_field: float(current[name]),
                eligible=lambda _legacy_previous, legacy, _modern_previous,
                modern: (
                    float(legacy["time_s"]) > release_time_s + 1.0e-12
                    and float(modern["time_s"]) > release_time_s + 1.0e-12
                ),
            )
        )
        derivative_channels[
            f"gravity_frame_residual_acceleration_{axis}_m_s2"
        ] = first_derived_delta(
            unit="m/s^2",
            limit=1.0e-4,
            evaluate=lambda previous, current, dt_s, velocity_name=field,
            force_name=specific_force_field: (
                (
                    float(current[velocity_name])
                    - float(previous[velocity_name])
                )
                / dt_s
                - 0.5
                * (
                    float(previous[force_name])
                    + float(current[force_name])
                )
            ),
            eligible=lambda _legacy_previous, legacy, _modern_previous,
            modern: (
                float(legacy["time_s"]) > release_time_s + 1.0e-12
                and float(modern["time_s"]) > release_time_s + 1.0e-12
            ),
        )
    derivative_channels["mass_rate_kg_s"] = first_derived_delta(
        unit="kg/s",
        limit=1.0e-3,
        evaluate=lambda previous, current, dt_s: (
            float(current["mass_kg"]) - float(previous["mass_kg"])
        )
        / dt_s,
        # A jettison is a discrete configuration-mass event, not propellant
        # flow. Mixing it into a finite-difference mdot manufactures a huge
        # false burn rate at separation.
        eligible=lambda legacy_previous, legacy, modern_previous, modern: (
            float(legacy["separation_state"]) <= 0.5
            and float(modern["separation_state"]) <= 0.5
            and abs(float(legacy["stage_state"]) - initial_legacy_stage_state)
            <= 0.5
            and abs(float(modern["stage_state"]) - initial_modern_stage_state)
            <= 0.5
        ),
    )
    derivative_channels["specific_thrust_m_s2"] = first_derived_delta(
        unit="m/s^2",
        limit=1.0e-4,
        evaluate=lambda _previous, current, _dt_s: (
            float(current["thrust_n"]) / float(current["mass_kg"])
        ),
    )
    derivative_channels["mass_flow_kg_s"] = first_derived_delta(
        unit="kg/s",
        limit=1.0e-4,
        evaluate=lambda _previous, current, _dt_s: float(
            current["mass_flow_kg_s"]
        ),
    )
    derivative_channels["propellant_consumed_kg"] = first_derived_delta(
        unit="kg",
        limit=1.0e-3,
        evaluate=lambda _previous, current, _dt_s: float(
            current["propellant_consumed_kg"]
        ),
        # The modern public snapshot currently derives this as
        # initial_mass-current_mass. That identity is exact before jettison,
        # but detached hardware must not be relabelled as burned propellant.
        eligible=lambda legacy_previous, legacy, modern_previous, modern: (
            float(legacy["separation_state"]) <= 0.5
            and float(modern["separation_state"]) <= 0.5
            and abs(float(legacy["stage_state"]) - initial_legacy_stage_state)
            <= 0.5
            and abs(float(modern["stage_state"]) - initial_modern_stage_state)
            <= 0.5
        ),
    )

    def rotation(row: dict[str, float]) -> tuple[tuple[float, float, float], ...]:
        return tuple(
            tuple(float(row[f"body_to_local_r{r}{c}"]) for c in range(3))
            for r in range(3)
        )

    attitude_limit_rad = 1.0e-6
    first_attitude = None
    max_attitude_rad = 0.0
    for legacy, modern in pairs:
        relative = _transpose_matrix_matrix(rotation(legacy), rotation(modern))
        relative_trace = sum(relative[index][index] for index in range(3))
        skew = (
            relative[2][1] - relative[1][2],
            relative[0][2] - relative[2][0],
            relative[1][0] - relative[0][1],
        )
        sine = 0.5 * math.sqrt(sum(value * value for value in skew))
        cosine = min(1.0, max(-1.0, 0.5 * (relative_trace - 1.0)))
        angle_rad = math.atan2(sine, cosine)
        max_attitude_rad = max(max_attitude_rad, angle_rad)
        if first_attitude is None and angle_rad > attitude_limit_rad:
            first_attitude = {
                "time_s": float(modern["time_s"]),
                "relative_transform_angle_rad": angle_rad,
                "relative_transform_angle_deg": math.degrees(angle_rad),
            }
    frame_harmonized_attitude = {
        "definition": "angle(legacy_body_to_local^T * modern_body_to_local)",
        "diagnostic_material_limit_rad": attitude_limit_rad,
        "first_material": first_attitude,
        "max_abs_rad": max_attitude_rad,
        "raw_pitch_scalar_excluded": True,
    }

    omega_fields = (
        "roll_omega_body_rad_s",
        "pitch_omega_body_rad_s",
        "yaw_omega_body_rad_s",
    )

    def omega_body(row: dict[str, float]) -> tuple[float, float, float]:
        return tuple(float(row[field]) for field in omega_fields)

    def matrix_vector(
        matrix: tuple[tuple[float, float, float], ...],
        vector: tuple[float, float, float],
    ) -> tuple[float, float, float]:
        return tuple(
            sum(matrix[row][column] * vector[column] for column in range(3))
            for row in range(3)
        )

    legacy_initial, modern_initial = pairs[0]
    initial_inertial_minus_relative_body = tuple(
        omega_body(legacy_initial)[index] - omega_body(modern_initial)[index]
        for index in range(3)
    )
    inferred_launch_frame_earth_rate_local_rad_s = matrix_vector(
        rotation(legacy_initial), initial_inertial_minus_relative_body
    )

    def vector_cross(
        left: tuple[float, float, float],
        right: tuple[float, float, float],
    ) -> tuple[float, float, float]:
        return (
            left[1] * right[2] - left[2] * right[1],
            left[2] * right[0] - left[0] * right[2],
            left[0] * right[1] - left[1] * right[0],
        )

    # The old source integrates body rate relative to inertial space, whereas
    # the modern state stores body rate relative to launch-fixed local axes.
    # Their raw angular accelerations are therefore not comparable. For a
    # launch-fixed frame with constant local Earth-rate Ω:
    #
    #   omega_relative = omega_inertial - C_local_to_body * Ω
    #   omega_relative_dot = omega_inertial_dot
    #                        + omega_relative × omega_frame_body
    #
    # Apply that exact coordinate derivative before ranking an angular RHS.
    for axis_name, axis_index in (("roll", 0), ("pitch", 1), ("yaw", 2)):
        field = (
            "pitch_boundary_angular_accel_rad_s2"
            if axis_name == "pitch"
            else f"{axis_name}_boundary_angular_accel_rad_s2"
        )
        first_exact_rhs = None
        max_exact_rhs_delta = 0.0
        for legacy, modern in pairs:
            if (
                float(legacy["time_s"]) <= release_time_s + 1.0e-12
                or float(modern["time_s"]) <= release_time_s + 1.0e-12
            ):
                continue
            frame_omega_body = _transpose_matrix_vector(
                rotation(legacy),
                inferred_launch_frame_earth_rate_local_rad_s,
            )
            legacy_inertial_rate = omega_body(legacy)
            legacy_relative_rate = tuple(
                legacy_inertial_rate[index] - frame_omega_body[index]
                for index in range(3)
            )
            coordinate_derivative = vector_cross(
                legacy_relative_rate, frame_omega_body
            )
            legacy_relative_rhs = (
                float(legacy[field]) + coordinate_derivative[axis_index]
            )
            modern_relative_rhs = float(modern[field])
            delta = modern_relative_rhs - legacy_relative_rhs
            max_exact_rhs_delta = max(max_exact_rhs_delta, abs(delta))
            if first_exact_rhs is None and abs(delta) > 1.0e-7:
                first_exact_rhs = {
                    "time_s": float(modern["time_s"]),
                    "legacy": legacy_relative_rhs,
                    "modern": modern_relative_rhs,
                    "delta": delta,
                }
        derivative_channels[
            f"exact_{axis_name}_angular_rhs_rad_s2"
        ] = {
            "unit": "rad/s^2",
            "diagnostic_material_limit": 1.0e-7,
            "first_material": first_exact_rhs,
            "max_abs": max_exact_rhs_delta,
            "legacy_raw_rhs_frame": "body_relative_inertial",
            "comparison_frame": "body_relative_launch_fixed_local",
        }

    harmonized_rates: list[
        tuple[
            float,
            tuple[float, float, float],
            tuple[float, float, float],
        ]
    ] = []
    first_harmonized_rate = None
    max_harmonized_rate_delta_rad_s = 0.0
    for legacy, modern in pairs:
        projected_earth_rate_body = _transpose_matrix_vector(
            rotation(legacy), inferred_launch_frame_earth_rate_local_rad_s
        )
        legacy_relative_rate = tuple(
            omega_body(legacy)[index] - projected_earth_rate_body[index]
            for index in range(3)
        )
        modern_relative_rate = omega_body(modern)
        delta_vector = tuple(
            modern_relative_rate[index] - legacy_relative_rate[index]
            for index in range(3)
        )
        delta_norm = math.sqrt(sum(value * value for value in delta_vector))
        max_harmonized_rate_delta_rad_s = max(
            max_harmonized_rate_delta_rad_s, delta_norm
        )
        time_s = float(modern["time_s"])
        harmonized_rates.append(
            (time_s, legacy_relative_rate, modern_relative_rate)
        )
        if first_harmonized_rate is None and delta_norm > 1.0e-6:
            first_harmonized_rate = {
                "time_s": time_s,
                "legacy_relative_body_rad_s": legacy_relative_rate,
                "modern_relative_body_rad_s": modern_relative_rate,
                "delta_body_rad_s": delta_vector,
                "delta_norm_rad_s": delta_norm,
            }

    first_harmonized_acceleration = None
    max_harmonized_acceleration_delta_rad_s2 = 0.0
    for index in range(1, len(harmonized_rates)):
        previous_time_s, previous_legacy, previous_modern = (
            harmonized_rates[index - 1]
        )
        time_s, legacy_rate, modern_rate = harmonized_rates[index]
        dt_s = time_s - previous_time_s
        legacy_acceleration = tuple(
            (legacy_rate[axis] - previous_legacy[axis]) / dt_s
            for axis in range(3)
        )
        modern_acceleration = tuple(
            (modern_rate[axis] - previous_modern[axis]) / dt_s
            for axis in range(3)
        )
        delta_vector = tuple(
            modern_acceleration[axis] - legacy_acceleration[axis]
            for axis in range(3)
        )
        delta_norm = math.sqrt(sum(value * value for value in delta_vector))
        max_harmonized_acceleration_delta_rad_s2 = max(
            max_harmonized_acceleration_delta_rad_s2, delta_norm
        )
        if first_harmonized_acceleration is None and delta_norm > 1.0e-6:
            first_harmonized_acceleration = {
                "time_s": time_s,
                "legacy_relative_body_rad_s2": legacy_acceleration,
                "modern_relative_body_rad_s2": modern_acceleration,
                "delta_body_rad_s2": delta_vector,
                "delta_norm_rad_s2": delta_norm,
            }
    frame_harmonized_angular_motion = {
        "relationship": (
            "omega_body_relative_local = omega_body_inertial - "
            "C_local_to_body * omega_earth_local"
        ),
        "earth_rate_local_inferred_from_initial_matched_state_rad_s":
            inferred_launch_frame_earth_rate_local_rad_s,
        "rate_diagnostic_material_limit_rad_s": 1.0e-6,
        "acceleration_diagnostic_material_limit_rad_s2": 1.0e-6,
        "first_rate_material": first_harmonized_rate,
        "first_acceleration_material": first_harmonized_acceleration,
        "max_rate_delta_norm_rad_s": max_harmonized_rate_delta_rad_s,
        "max_acceleration_delta_norm_rad_s2":
            max_harmonized_acceleration_delta_rad_s2,
        "raw_legacy_and_modern_rates_directly_comparable": False,
    }

    def stage_events(source_index: int) -> list[dict[str, float]]:
        events: list[dict[str, float]] = []
        previous = float(pairs[0][source_index]["stage_state"])
        for pair in pairs[1:]:
            row = pair[source_index]
            value = float(row["stage_state"])
            if abs(value - previous) > 0.5:
                events.append(
                    {
                        "time_s": float(row["time_s"]),
                        "from_raw": previous,
                        "to_raw": value,
                    }
                )
            previous = value
        return events

    legacy_stage_events = stage_events(0)
    modern_stage_events = stage_events(1)

    def boolean_transitions(
        source_index: int, field: str
    ) -> list[dict[str, float | bool]]:
        events: list[dict[str, float | bool]] = []
        previous = float(pairs[0][source_index][field]) > 0.5
        for pair in pairs[1:]:
            row = pair[source_index]
            value = float(row[field]) > 0.5
            if value != previous:
                events.append(
                    {
                        "time_s": float(row["time_s"]),
                        "from": previous,
                        "to": value,
                    }
                )
            previous = value
        return events

    legacy_motor_events = boolean_transitions(0, "motor_on")
    modern_motor_events = boolean_transitions(1, "motor_on")
    legacy_motor_off_events = [
        event
        for event in legacy_motor_events
        if event["from"] is True and event["to"] is False
    ]
    modern_motor_off_events = [
        event
        for event in modern_motor_events
        if event["from"] is True and event["to"] is False
    ]
    legacy_separation_events = [
        event
        for event in boolean_transitions(0, "separation_state")
        if event["from"] is False and event["to"] is True
    ]
    modern_separation_events = [
        event
        for event in boolean_transitions(1, "separation_state")
        if event["from"] is False and event["to"] is True
    ]

    def paired_semantic_event_deltas(
        legacy_events: list[dict[str, Any]],
        modern_events: list[dict[str, Any]],
        event_name: str,
    ) -> list[dict[str, Any]]:
        return [
            {
                "event": event_name,
                "ordinal": index + 1,
                "legacy_time_s": float(legacy_event["time_s"]),
                "modern_time_s": float(modern_event["time_s"]),
                "delta_s": (
                    float(modern_event["time_s"])
                    - float(legacy_event["time_s"])
                ),
            }
            for index, (legacy_event, modern_event) in enumerate(
                zip(legacy_events, modern_events)
            )
        ]

    paired_event_deltas = paired_semantic_event_deltas(
        legacy_motor_off_events,
        modern_motor_off_events,
        "motor_off",
    ) + paired_semantic_event_deltas(
        legacy_separation_events,
        modern_separation_events,
        "separation_start",
    )
    stage_event_first_mismatch = next(
        (
            event
            for event in paired_event_deltas
            if abs(float(event["delta_s"])) > 0.005
        ),
        None,
    )
    semantic_event_counts = {
        "legacy_motor_off": len(legacy_motor_off_events),
        "modern_motor_off": len(modern_motor_off_events),
        "legacy_separation_start": len(legacy_separation_events),
        "modern_separation_start": len(modern_separation_events),
    }
    if stage_event_first_mismatch is None and (
        semantic_event_counts["legacy_motor_off"]
        != semantic_event_counts["modern_motor_off"]
        or semantic_event_counts["legacy_separation_start"]
        != semantic_event_counts["modern_separation_start"]
    ):
        available_times = [
            float(event["time_s"])
            for event in (
                legacy_motor_off_events
                + modern_motor_off_events
                + legacy_separation_events
                + modern_separation_events
            )
        ]
        stage_event_first_mismatch = {
            "time_s": min(available_times) if available_times else 0.0,
            "reason": "semantic_event_count_mismatch",
            "counts": semantic_event_counts,
        }

    def sample_at_or_after(
        source_index: int, time_s: float
    ) -> dict[str, float] | None:
        return next(
            (
                pair[source_index]
                for pair in pairs
                if float(pair[source_index]["time_s"]) >= time_s - 1.0e-12
            ),
            None,
        )

    burnout_mass_reconciliation = None
    if legacy_motor_off_events and modern_motor_off_events:
        comparison_time_s = max(
            float(legacy_motor_off_events[0]["time_s"]),
            float(modern_motor_off_events[0]["time_s"]),
        ) + 0.01
        legacy_burnout = sample_at_or_after(0, comparison_time_s)
        modern_burnout = sample_at_or_after(1, comparison_time_s)
        if legacy_burnout is not None and modern_burnout is not None:
            burnout_mass_reconciliation = {
                "sample_time_s": float(modern_burnout["time_s"]),
                "legacy_mass_kg": float(legacy_burnout["mass_kg"]),
                "modern_mass_kg": float(modern_burnout["mass_kg"]),
                "delta_kg": (
                    float(modern_burnout["mass_kg"])
                    - float(legacy_burnout["mass_kg"])
                ),
                "legacy_propellant_consumed_kg": float(
                    legacy_burnout["propellant_consumed_kg"]
                ),
                "modern_propellant_consumed_kg": float(
                    modern_burnout["propellant_consumed_kg"]
                ),
                "comparison_precedes_separation": (
                    float(legacy_burnout["separation_state"]) <= 0.5
                    and float(modern_burnout["separation_state"]) <= 0.5
                ),
            }
    stage_analysis = {
        "comparison": (
            "motor-off and separation-start are paired only with the same "
            "semantic event; raw legacy s_s and modern current_stage "
            "transitions are diagnostic-only because their taxonomies differ"
        ),
        "raw_stage_transitions_diagnostic_only": {
            "legacy": legacy_stage_events,
            "modern": modern_stage_events,
        },
        "paired_semantic_event_time_deltas": paired_event_deltas,
        "first_mismatch": stage_event_first_mismatch,
        "motor_on_transitions": {
            "legacy": legacy_motor_events,
            "modern": modern_motor_events,
        },
        "separation_start_events": {
            "legacy": legacy_separation_events,
            "modern": modern_separation_events,
        },
        "burnout_mass_reconciliation": burnout_mass_reconciliation,
    }

    causal_groups: dict[str, list[tuple[str, dict[str, Any] | None]]] = {
        "kinematics_and_integration": [
            (field, metrics[field].get("first_material"))
            for field in (
                "downrange_m",
                "state_altitude_m",
                "crossrange_m",
                "downrange_velocity_m_s",
                "altitude_velocity_m_s",
                "vcross_m_s",
                "speed_m_s",
            )
        ]
        + [
            (name, values["first_material"])
            for name, values in derivative_channels.items()
            if name.startswith("local_acceleration_")
        ],
        "attitude_and_angular_integration": [
            ("body_to_local_relative_angle", first_attitude),
            (
                "frame_harmonized_body_rate",
                first_harmonized_rate,
            ),
            (
                "frame_harmonized_body_angular_acceleration",
                first_harmonized_acceleration,
            ),
        ]
        + [
            (name, values["first_material"])
            for name, values in derivative_channels.items()
            if name.startswith("exact_") and name.endswith("_angular_rhs_rad_s2")
        ],
        "gravity_and_atmosphere": [
            (field, metrics[field].get("first_material"))
            for field in (
                "gravity_m_s2",
                "altitude_m",
                "density_kg_m3",
                "dynamic_pressure_pa",
                "mach",
            )
        ]
        + [
            (name, values["first_material"])
            for name, values in derivative_channels.items()
            if name.startswith("gravity_frame_residual_acceleration_")
        ],
        "propulsion_and_mass": [
            (field, metrics[field].get("first_material"))
            for field in ("mass_kg", "thrust_n")
        ]
        + [
            (
                name,
                derivative_channels[name]["first_material"],
            )
            for name in (
                "mass_rate_kg_s",
                "mass_flow_kg_s",
                "propellant_consumed_kg",
                "specific_thrust_m_s2",
            )
        ],
        "aerodynamics_and_body_wrench": [
            (
                f"free_flight::{field}",
                values.get("first_material"),
            )
            for field, values in free_flight_chain["fields"].items()
        ]
        + [
            (name, values["first_material"])
            for name, values in derivative_channels.items()
            if name.startswith("local_specific_force_")
        ],
    }
    ranked_frontiers: list[dict[str, Any]] = []
    for group, candidates in causal_groups.items():
        available = [
            (name, sample)
            for name, sample in candidates
            if sample is not None
        ]
        if not available:
            continue
        first_time_s = min(float(sample["time_s"]) for _, sample in available)
        ranked_frontiers.append(
            {
                "group": group,
                "first_time_s": first_time_s,
                "fields": sorted(
                    name
                    for name, sample in available
                    if abs(float(sample["time_s"]) - first_time_s) <= 1.0e-9
                ),
            }
        )
    if stage_event_first_mismatch is not None:
        if "time_s" in stage_event_first_mismatch:
            stage_time_s = float(stage_event_first_mismatch["time_s"])
        else:
            stage_time_s = min(
                float(stage_event_first_mismatch["legacy_time_s"]),
                float(stage_event_first_mismatch["modern_time_s"]),
            )
        ranked_frontiers.append(
            {
                "group": "stage_and_discrete_events",
                "first_time_s": stage_time_s,
                "fields": ["stage_transition_ordinal_or_time"],
            }
        )
    ranked_frontiers.sort(key=lambda item: (item["first_time_s"], item["group"]))

    first_global_time_s = (
        None if not ranked_frontiers else ranked_frontiers[0]["first_time_s"]
    )
    first_global_groups = [
        item["group"]
        for item in ranked_frontiers
        if first_global_time_s is not None
        and abs(item["first_time_s"] - first_global_time_s) <= 1.0e-9
    ]
    context_fields = (
        "time_s",
        "mass_kg",
        "thrust_n",
        "mass_flow_kg_s",
        "motor_on",
        "downrange_velocity_m_s",
        "altitude_velocity_m_s",
        "vcross_m_s",
        "air_velocity_local_x_m_s",
        "air_velocity_local_y_m_s",
        "air_velocity_local_z_m_s",
        "air_velocity_axial_body_m_s",
        "air_velocity_side_body_m_s",
        "air_velocity_pitch_normal_body_m_s",
        "alpha_total_deg",
        "specific_force_local_x_m_s2",
        "specific_force_local_y_m_s2",
        "specific_force_local_z_m_s2",
        "roll_omega_body_rad_s",
        "pitch_omega_body_rad_s",
        "yaw_omega_body_rad_s",
        "roll_boundary_angular_accel_rad_s2",
        "pitch_boundary_angular_accel_rad_s2",
        "yaw_boundary_angular_accel_rad_s2",
        "pitch_effective_moment_body_n_m",
        "pitch_inertia_kg_m2",
        "axial_force_coefficient",
        "axial_aero_force_body_n",
        "separation_device_force_body_n",
        "pitch_normal_force_body_n",
        "pitch_moment_coefficient",
        "gravity_m_s2",
        "dynamic_pressure_pa",
        "mach",
    )

    def compact_row(row: dict[str, float]) -> dict[str, float]:
        return {
            field: float(row[field])
            for field in context_fields
            if field in row
        }

    frontier_context: list[dict[str, Any]] = []
    seen_context_times: set[float] = set()
    for frontier in ranked_frontiers[:4]:
        frontier_time_s = float(frontier["first_time_s"])
        if frontier_time_s in seen_context_times:
            continue
        seen_context_times.add(frontier_time_s)
        sample_index = min(
            range(len(pairs)),
            key=lambda index: abs(
                float(pairs[index][1]["time_s"]) - frontier_time_s
            ),
        )
        windows = []
        for context_index in range(
            max(0, sample_index - 1),
            min(len(pairs), sample_index + 2),
        ):
            legacy, modern = pairs[context_index]
            windows.append(
                {
                    "legacy": compact_row(legacy),
                    "modern": compact_row(modern),
                }
            )
        frontier_context.append(
            {
                "group": frontier["group"],
                "first_time_s": frontier_time_s,
                "fields": frontier["fields"],
                "window": windows,
            }
        )
    return {
        "scope": (
            "whole uncontrolled ballistic plant: frame-harmonized state, "
            "finite-difference derivatives, producers, and discrete events"
        ),
        "release_time_s": release_time_s,
        "raw_noncomparable_fields": FRAME_INCOMPARABLE_FIELDS,
        "frame_harmonized_attitude": frame_harmonized_attitude,
        "frame_harmonized_angular_motion":
            frame_harmonized_angular_motion,
        "derivative_channels": derivative_channels,
        "stage_event_analysis": stage_analysis,
        "ranked_causal_frontiers": ranked_frontiers,
        "frontier_context": frontier_context,
        "first_semantic_divergence_time_s": first_global_time_s,
        "first_semantic_divergence_groups": first_global_groups,
    }


def classify_first_divergence(
    metrics: dict[str, dict[str, Any]], launcher: dict[str, Any]
) -> dict[str, Any]:
    material = {
        field: values["first_material"]
        for field, values in metrics.items()
        if values.get("parity_eligible", field in PARITY_MATERIAL_FIELDS)
        if values["first_material"] is not None
    }
    if not material:
        return {
            "status": "pass",
            "first_time_s": None,
            "first_fields": [],
            "attribution": "no_material_plant_state_divergence",
        }
    first_time_s = min(float(value["time_s"]) for value in material.values())
    first_fields = sorted(
        field
        for field, value in material.items()
        if abs(float(value["time_s"]) - first_time_s) <= 1.0e-9
    )
    equation_time = min(
        (
            float(material[field]["time_s"])
            for field in PRIMARY_EQUATION_FIELDS
            if field in material
        ),
        default=None,
    )
    upstream_before_equation = sorted(
        field
        for field in UPSTREAM_FIELDS
        if field in material
        and (equation_time is None or float(material[field]["time_s"]) <= equation_time)
    )
    release_times = [
        source["geometric_release"]["time_s"]
        for source in launcher["sources"].values()
        if source["geometric_release"] is not None
    ]
    path_fields = {
        "downrange_m",
        "state_altitude_m",
        "crossrange_m",
        "downrange_velocity_m_s",
        "altitude_velocity_m_s",
        "vcross_m_s",
        "speed_m_s",
    }
    if (
        release_times
        and first_time_s <= max(float(value) for value in release_times)
        and any(field in path_fields for field in first_fields)
    ):
        attribution = (
            "launcher_supported_translation_application_phase_divergence"
            if launcher["event_times_match"]
            else "launcher_transition_timing_or_dynamics_divergence"
        )
    elif "mass_kg" in upstream_before_equation or "thrust_n" in upstream_before_equation:
        attribution = "propulsion_or_mass_state_precedes_equation_input_divergence"
    elif any(
        field in upstream_before_equation
        for field in ("altitude_m", "density_kg_m3", "dynamic_pressure_pa", "mach")
    ):
        attribution = "atmosphere_or_translation_state_precedes_equation_input_divergence"
    elif "gravity_m_s2" in first_fields:
        attribution = "gravity_or_frame_is_first_equation_input_divergence"
    elif "pitch_omega_body_rad_s" in first_fields:
        attribution = "frame_harmonized_attitude_rate_is_first_divergence"
    else:
        attribution = "translation_dynamics_is_first_equation_input_divergence"
    return {
        "status": "fail",
        "first_time_s": first_time_s,
        "first_fields": first_fields,
        "first_equation_input_time_s": equation_time,
        "upstream_fields_at_or_before_equation_divergence": upstream_before_equation,
        "attribution": attribution,
    }


def parity_gated_next_action(
    *,
    generated_reference_parity_pass: bool,
    ballistic_first_divergence_closed: bool,
    legacy_attitude_signature_detected: bool,
    axial_contract_closed: bool,
) -> str:
    if generated_reference_parity_pass:
        return (
            "freeze the passing ballistic evidence; "
            "J-FRG-POST-PARITY-ISOLATED-COMPATIBILITY-POLICY-REVIEW is ready "
            "for operator discussion, then execute "
            "J-FRG-GLOBAL-BODY-FRAME-FUR-MIGRATION and rerun this frozen gate "
            "before J-FRG-LEGACY-LAW-CALL-TRACE"
        )
    if ballistic_first_divergence_closed:
        return (
            "continue J-FRG-BALLISTIC-GENERATED-REFERENCE-PARITY-CLOSURE; "
            "eliminate or explicitly reproduce the next full-trajectory ballistic "
            "divergence until generated_reference_parity_pass=true; do not proceed "
            "to law, servo, FIFO, guidance, or control tracing"
        )
    if legacy_attitude_signature_detected:
        return (
            "continue the frame-harmonized translational-state first-divergence "
            "trace; the Earth-rate-sized attitude difference is a classified "
            "legacy frame contract, not a missing modern quaternion term"
        )
    if axial_contract_closed:
        return (
            "continue ballistic isolation at the first post-profile equation "
            "divergence; keep the recovered positive axial CAA semantics scoped "
            "to the explicit reference profile"
        )
    return "inspect and correct the first attributed plant component before any tuning"


def common_state_aerodynamic_shadow_analysis(
    pairs: list[tuple[dict[str, float], dict[str, float]]],
    *,
    preset: Any,
    release_time_s: float,
) -> dict[str, Any]:
    """Evaluate the system aero deck on the *legacy* state.

    A normal old/new trace conflates two causes: a constitutive-model
    difference and the same model being fed slightly different propagated
    states.  This shadow pass holds the complete legacy air-relative body
    velocity, inertial body rate, atmosphere, motor state, CG and dynamic
    pressure fixed, then asks the system stage deck for its force/moment.
    It therefore locates the causal boundary without tuning either trajectory.
    """
    catalog_root = (
        ROOT / "web/public/data/rocket_models" / ROCKET_ID
    )
    stage_models: list[tuple[Any, Any]] = []
    for stage_index, stage in enumerate(preset.stages):
        stage_contract = preset_mod._stage_aero_preset(preset, stage_index)
        stage_yaml = (
            catalog_root / "stages" / str(stage.name) / "rocket_properties.yaml"
        )
        if not stage_yaml.is_file():
            raise PlantStateTraceError(
                f"missing stage aero catalog for shadow pass: {stage_yaml}"
            )
        model, _report = preset_mod._make_aero(
            stage_contract,
            catalog_yaml_path=stage_yaml,
        )
        stage_models.append((stage_contract, model))

    channels: dict[str, list[tuple[float, float, float, float]]] = {
        "pitch_normal_force_body_n": [],
        "axial_aero_force_body_n": [],
        "pitch_base_moment_body_n_m": [],
        "pitch_reference_transfer_moment_body_n_m": [],
        "pitch_effective_moment_body_n_m": [],
        "pitch_normal_force_coefficient": [],
        "axial_force_coefficient": [],
        "pitch_moment_coefficient": [],
    }
    channel_material_limits = {
        "pitch_normal_force_body_n": 2.0e-3,
        "axial_aero_force_body_n": 2.0e-3,
        "pitch_base_moment_body_n_m": 5.0e-4,
        "pitch_reference_transfer_moment_body_n_m": 5.0e-4,
        "pitch_effective_moment_body_n_m": 5.0e-4,
        "pitch_normal_force_coefficient": 1.0e-7,
        "axial_force_coefficient": 1.0e-7,
        "pitch_moment_coefficient": 1.0e-7,
    }
    evaluated_samples = 0
    for legacy, _modern in pairs:
        time_s = float(legacy["time_s"])
        if time_s < release_time_s:
            continue
        separated = float(legacy["separation_state"]) > 0.5
        # The legacy row stamped with the separation flag still contains
        # producer values from the pre-transition aerodynamic stage.  Stop
        # before that mixed boundary; stage-event parity is analyzed
        # separately and this shadow is intentionally intact-vehicle only.
        if separated:
            break
        stage_index = 0
        stage_contract, model = stage_models[stage_index]

        body_to_local = tuple(
            tuple(
                float(legacy[f"body_to_local_r{row}{column}"])
                for column in range(3)
            )
            for row in range(3)
        )
        air_velocity_local = (
            float(legacy["air_velocity_local_x_m_s"]),
            float(legacy["air_velocity_local_y_m_s"]),
            float(legacy["air_velocity_local_z_m_s"]),
        )
        air_velocity_body = _transpose_matrix_vector(
            body_to_local, air_velocity_local
        )
        air_speed_m_s = math.sqrt(sum(value * value for value in air_velocity_body))
        density_kg_m3 = float(legacy["density_kg_m3"])
        pressure_pa = float(legacy["pressure_pa"])
        temperature_k = (
            pressure_pa / (density_kg_m3 * 287.05287)
            if density_kg_m3 > 0.0 and pressure_pa > 0.0
            else 0.0
        )
        viscosity_pa_s = (
            1.458e-6 * temperature_k ** 1.5 / (temperature_k + 110.4)
            if temperature_k > 0.0
            else 0.0
        )
        mach = float(legacy["mach"])
        sound_speed_m_s = air_speed_m_s / mach if mach > 0.0 else 340.0
        if stage_contract.moment_reference_semantics == "fixed_reference_station":
            if stage_contract.moment_reference_point_m is None:
                raise PlantStateTraceError(
                    "fixed_reference_station shadow contract requires an "
                    "authored moment_reference_point_m"
                )
            cg_position_m = (
                float(stage_contract.moment_reference_point_m)
                - float(legacy["cg_offset_x_m"])
            )
        elif (
            stage_contract.moment_reference_semantics
            == "coefficient_about_live_cg"
        ):
            cg_position_m = float(stage_contract.xcg_full)
        else:
            raise PlantStateTraceError(
                "unsupported moment_reference_semantics in aero shadow: "
                f"{stage_contract.moment_reference_semantics!r}"
            )
        shadow = model.compute_state(
            velocity_ned=np.asarray(air_velocity_body, dtype=float),
            angular_velocity_body=np.asarray(
                [
                    float(legacy["roll_omega_body_rad_s"]),
                    float(legacy["pitch_omega_body_rad_s"]),
                    float(legacy["yaw_omega_body_rad_s"]),
                ],
                dtype=float,
            ),
            quaternion=np.asarray([1.0, 0.0, 0.0, 0.0], dtype=float),
            q_dyn=float(legacy["dynamic_pressure_pa"]),
            rho=density_kg_m3,
            control_input=[0.0, 0.0, 0.0, 0.0],
            motor_on=float(legacy["motor_on"]) > 0.5,
            sound_speed=sound_speed_m_s,
            dynamic_viscosity=viscosity_pa_s,
            cg_position=cg_position_m,
        )
        # Consume the live AerodynamicsModel decomposition.  This keeps the
        # diagnostic homologous with AERO.CPP (base moment) and SUBSYS.CPP
        # (reference-to-CG transfer) without duplicating either equation.
        shadow_reference_transfer_cm = float(
            getattr(shadow, "CM_reference_transfer", 0.0)
        )
        shadow_base_cm = float(shadow.CM) - shadow_reference_transfer_cm
        pitch_moment_scale_n_m = (
            float(legacy["dynamic_pressure_pa"])
            * float(stage_contract.S_ref)
            * float(stage_contract.D_body)
        )
        shadow_base_moment_n_m = (
            shadow_base_cm * pitch_moment_scale_n_m
        )
        shadow_reference_transfer_n_m = (
            shadow_reference_transfer_cm * pitch_moment_scale_n_m
        )
        comparisons = {
            "pitch_normal_force_body_n": (
                float(legacy["pitch_normal_force_body_n"]),
                float(shadow.forces[2]),
            ),
            "axial_aero_force_body_n": (
                float(legacy["axial_aero_force_body_n"]),
                float(shadow.forces[0]),
            ),
            "pitch_base_moment_body_n_m": (
                float(legacy["pitch_aero_moment_body_n_m"]),
                shadow_base_moment_n_m,
            ),
            "pitch_reference_transfer_moment_body_n_m": (
                float(legacy["pitch_cg_offset_moment_body_n_m"]),
                shadow_reference_transfer_n_m,
            ),
            "pitch_effective_moment_body_n_m": (
                float(legacy["pitch_effective_moment_body_n_m"]),
                float(shadow.moments[1]),
            ),
            "pitch_normal_force_coefficient": (
                float(legacy["pitch_normal_force_coefficient"]),
                float(shadow.CN),
            ),
            "axial_force_coefficient": (
                float(legacy["axial_force_coefficient"]),
                float(shadow.CA),
            ),
            "pitch_moment_coefficient": (
                float(legacy["pitch_moment_coefficient"]),
                shadow_base_cm,
            ),
        }
        for field, (legacy_value, shadow_value) in comparisons.items():
            channels[field].append(
                (time_s, legacy_value, shadow_value, shadow_value - legacy_value)
            )
        evaluated_samples += 1

    rendered_channels: dict[str, Any] = {}
    for field, values in channels.items():
        if not values:
            raise PlantStateTraceError(
                f"common-state shadow produced no samples for {field}"
            )
        max_row = max(values, key=lambda row: abs(row[3]))
        first_nonzero = next((row for row in values if row[3] != 0.0), None)
        material_limit = channel_material_limits[field]
        first_material = next(
            (row for row in values if abs(row[3]) > material_limit),
            None,
        )
        rendered_channels[field] = {
            "diagnostic_material_limit": material_limit,
            "first_nonzero": (
                None
                if first_nonzero is None
                else {
                    "time_s": first_nonzero[0],
                    "legacy": first_nonzero[1],
                    "modern_shadow": first_nonzero[2],
                    "delta": first_nonzero[3],
                }
            ),
            "first_material": (
                None
                if first_material is None
                else {
                    "time_s": first_material[0],
                    "legacy": first_material[1],
                    "modern_shadow": first_material[2],
                    "delta": first_material[3],
                }
            ),
            "max_abs": abs(max_row[3]),
            "max_abs_sample": {
                "time_s": max_row[0],
                "legacy": max_row[1],
                "modern_shadow": max_row[2],
                "delta": max_row[3],
            },
            "rmse": math.sqrt(
                sum(row[3] * row[3] for row in values) / len(values)
            ),
        }

    force_closed = (
        rendered_channels["pitch_normal_force_body_n"]["first_material"]
        is None
        and rendered_channels["axial_aero_force_body_n"]["first_material"]
        is None
    )
    base_moment_closed = (
        rendered_channels["pitch_base_moment_body_n_m"]["first_material"]
        is None
    )
    transfer_moment_closed = (
        rendered_channels[
            "pitch_reference_transfer_moment_body_n_m"
        ]["first_material"]
        is None
    )
    return {
        "method": "modern_aero_evaluated_on_complete_legacy_boundary_state",
        "scope": (
            "geometric release up to but excluding the mixed producer row "
            "that first carries the physical separation flag"
        ),
        "evaluated_samples": evaluated_samples,
        "channels": rendered_channels,
        "constitutive_aero_closed": force_closed and base_moment_closed,
        "reference_transfer_closed": transfer_moment_closed,
        "classification": (
            "state_propagation_precedes_aero_output_divergence"
            if force_closed and base_moment_closed and transfer_moment_closed
            else (
                "moment_reference_transfer_semantics_remain_open"
                if force_closed and base_moment_closed
                else "constitutive_aerodynamic_model_remains_open"
            )
        ),
    }


def legacy_float32_pitch_shadow_analysis(
    pairs: list[tuple[dict[str, float], dict[str, float]]],
    *,
    preset: Any,
    release_time_s: float,
    probe_time_s: float | None,
) -> dict[str, Any]:
    """Re-evaluate the executed legacy pitch equation with its numeric type.

    The recovered source stores every aero-deck cell as ``float`` and
    ``interpolmd(float, float, float[7][10])`` also performs its Mach-first,
    then angle interpolation in ``float``.  Modern tables and interpolation
    use double precision.  This shadow holds the complete executed legacy
    state fixed and reproduces only that numeric boundary, so a tiny
    high-dynamic-pressure mismatch can be attributed before any production
    precision policy is changed.
    """

    catalog_root = ROOT / "web/public/data/rocket_models" / ROCKET_ID
    stage_tables: list[dict[str, Any]] = []
    for stage_index, stage in enumerate(preset.stages):
        stage_contract = preset_mod._stage_aero_preset(preset, stage_index)
        stage_root = catalog_root / "stages" / str(stage.name)

        def read_grid(filename: str, column: str) -> tuple[
            np.ndarray, np.ndarray, np.ndarray
        ]:
            path = stage_root / filename
            if not path.is_file():
                raise PlantStateTraceError(
                    f"missing legacy numeric-shadow table: {path}"
                )
            table = read_csv_path(path)
            rows = list(table.dict_rows())
            positive_rows = [
                row for row in rows if float(row["alpha_deg"]) >= 0.0
            ]
            mach_axis = sorted({float(row["Mach"]) for row in positive_rows})
            angle_axis = sorted(
                {float(row["alpha_deg"]) for row in positive_rows}
            )
            cells = {
                (float(row["Mach"]), float(row["alpha_deg"])): float(row[column])
                for row in positive_rows
            }
            values = np.asarray(
                [
                    [cells[(mach, angle)] for mach in mach_axis]
                    for angle in angle_axis
                ],
                dtype=np.float32,
            )
            return (
                np.asarray(mach_axis, dtype=np.float32),
                np.asarray(angle_axis, dtype=np.float32),
                values,
            )

        stage_tables.append(
            {
                "contract": stage_contract,
                "cn": read_grid("aero_coeffs.csv", "Cn"),
                "cm": read_grid("aero_coeffs.csv", "Cm"),
                "cnq": read_grid("damping_coeffs.csv", "Cnq"),
                "cmq": read_grid("damping_coeffs.csv", "Cmq"),
            }
        )

    def interpolmd_float32(
        mach: float,
        angle_deg: float,
        grid: tuple[np.ndarray, np.ndarray, np.ndarray],
    ) -> float:
        mach_axis, angle_axis, values = grid
        mach32 = np.float32(mach)
        angle32 = np.float32(abs(angle_deg))
        angle_upper = int(np.searchsorted(angle_axis, angle32, side="left"))
        mach_upper = int(np.searchsorted(mach_axis, mach32, side="left"))
        angle_lower = min(
            max(angle_upper - 1, 0), len(angle_axis) - 2
        )
        mach_lower = min(max(mach_upper - 1, 0), len(mach_axis) - 2)
        # Exact source order: interpolate Mach at each bracketing angle, then
        # interpolate those two results in angle.  Preserve expression order
        # too: legacy evaluates ``coefficient_delta * coordinate_delta /
        # axis_delta`` left-to-right, rather than precomputing a fraction.
        # Both rewrites are equivalent in real arithmetic but not in float32.
        mach_delta = np.float32(mach32 - mach_axis[mach_lower])
        mach_span = np.float32(
            mach_axis[mach_lower + 1] - mach_axis[mach_lower]
        )
        low_angle = np.float32(
            values[angle_lower, mach_lower]
            + np.float32(
                np.float32(
                    values[angle_lower, mach_lower + 1]
                    - values[angle_lower, mach_lower]
                )
                * mach_delta
            )
            / mach_span
        )
        high_angle = np.float32(
            values[angle_lower + 1, mach_lower]
            + np.float32(
                np.float32(
                    values[angle_lower + 1, mach_lower + 1]
                    - values[angle_lower + 1, mach_lower]
                )
                * mach_delta
            )
            / mach_span
        )
        angle_delta = np.float32(angle32 - angle_axis[angle_lower])
        angle_span = np.float32(
            angle_axis[angle_lower + 1] - angle_axis[angle_lower]
        )
        coefficient = np.float32(
            low_angle
            + np.float32(
                np.float32(high_angle - low_angle) * angle_delta
            )
            / angle_span
        )
        signed = float(coefficient)
        return signed if angle_deg >= 0.0 else -signed

    samples: list[dict[str, float]] = []
    for legacy, modern in pairs:
        time_s = float(legacy["time_s"])
        if time_s < release_time_s:
            continue
        separated = float(legacy["separation_state"]) > 0.5
        stage_index = 1 if separated and len(stage_tables) > 1 else 0
        tables = stage_tables[stage_index]
        contract = tables["contract"]
        body_to_local = tuple(
            tuple(
                float(legacy[f"body_to_local_r{row}{column}"])
                for column in range(3)
            )
            for row in range(3)
        )
        velocity_body = _transpose_matrix_vector(
            body_to_local,
            (
                float(legacy["air_velocity_local_x_m_s"]),
                float(legacy["air_velocity_local_y_m_s"]),
                float(legacy["air_velocity_local_z_m_s"]),
            ),
        )
        speed_m_s = math.sqrt(sum(value * value for value in velocity_body))
        if speed_m_s <= 0.0:
            raise PlantStateTraceError(
                "legacy float32 shadow received non-positive air speed"
            )
        alpha_deg = float(legacy["alpha_deg"])
        pitch_rate_inertial_rad_s = float(
            legacy["pitch_omega_body_rad_s"]
        )
        ddv = (
            float(contract.D_body)
            / (2.0 * speed_m_s)
            * (180.0 / math.pi)
        )
        cna = interpolmd_float32(float(legacy["mach"]), alpha_deg, tables["cn"])
        cma = interpolmd_float32(float(legacy["mach"]), alpha_deg, tables["cm"])
        cnqa = interpolmd_float32(
            float(legacy["mach"]), abs(alpha_deg), tables["cnq"]
        )
        cmqa = interpolmd_float32(
            float(legacy["mach"]), abs(alpha_deg), tables["cmq"]
        )
        cn_body = -(cna + cnqa * pitch_rate_inertial_rad_s * ddv)
        cm_reference = cma + cmqa * pitch_rate_inertial_rad_s * ddv
        cm_effective = (
            cm_reference
            + cn_body
            * float(legacy["cg_offset_x_m"])
            / float(contract.D_body)
        )
        moment_n_m = (
            cm_effective
            * float(legacy["dynamic_pressure_pa"])
            * float(contract.S_ref)
            * float(contract.D_body)
        )
        legacy_moment_n_m = float(
            legacy["pitch_effective_moment_body_n_m"]
        )
        samples.append(
            {
                "time_s": time_s,
                "legacy_n_m": legacy_moment_n_m,
                "float32_shadow_n_m": moment_n_m,
                "shadow_residual_n_m": moment_n_m - legacy_moment_n_m,
                "modern_n_m": float(
                    modern["pitch_effective_moment_body_n_m"]
                ),
            }
        )

    if not samples:
        raise PlantStateTraceError(
            "legacy float32 pitch shadow produced no free-flight samples"
        )
    max_residual = max(samples, key=lambda row: abs(row["shadow_residual_n_m"]))
    probe = (
        None
        if probe_time_s is None
        else min(
            samples,
            key=lambda row: abs(row["time_s"] - float(probe_time_s)),
        )
    )
    return {
        "scope": "legacy pitch aero equation on the complete legacy state",
        "numeric_contract": (
            "float32 deck cells, float32 Mach-first then angle interpolation; "
            "dimensional force/moment composition remains float64"
        ),
        "samples": len(samples),
        "max_shadow_residual_n_m": abs(max_residual["shadow_residual_n_m"]),
        "max_shadow_residual_sample": max_residual,
        "probe": probe,
        "probe_float32_explains_modern_delta_ratio": (
            None
            if probe is None
            or probe["modern_n_m"] == probe["legacy_n_m"]
            else (
                (probe["float32_shadow_n_m"] - probe["modern_n_m"])
                / (probe["legacy_n_m"] - probe["modern_n_m"])
            )
        ),
    }


def tetac_causal_isolation(
    *,
    metrics: dict[str, Any],
    first_divergence: dict[str, Any],
    system_wide: dict[str, Any],
    recovered_legacy_vs_frozen_tetac: dict[str, Any],
    integrator: str,
) -> dict[str, Any]:
    """Classify whether ``tetac`` is the first cause or a downstream symptom.

    The historical table remains useful as a diagnostic observation, but the
    RK4-only runtime decision forbids treating a mismatch as authority to
    restore Gill or to tune the open-loop plant.  This block therefore records
    causal ordering only: it proves whether an upstream plant state diverged
    before the y19/tetac equation became materially different.
    """

    y19 = metrics.get("y19_deg")
    if not isinstance(y19, dict):
        raise PlantStateTraceError("tetac isolation requires y19_deg metrics")
    y19_first = y19.get("first_material")
    if not isinstance(y19_first, dict):
        raise PlantStateTraceError(
            "tetac isolation requires a material y19_deg observation"
        )
    frontiers = system_wide.get("ranked_causal_frontiers")
    if not isinstance(frontiers, list) or not frontiers:
        raise PlantStateTraceError(
            "tetac isolation requires at least one causal frontier"
        )
    first_frontier = frontiers[0]
    if not isinstance(first_frontier, dict):
        raise PlantStateTraceError("tetac causal frontier is malformed")

    upstream_time_s = float(first_frontier["first_time_s"])
    tetac_time_s = float(y19_first["time_s"])
    causal_ordering_proven = upstream_time_s < tetac_time_s
    rk4_only = integrator == "rk4"
    frozen_oracle_reproduced = bool(
        recovered_legacy_vs_frozen_tetac["byte_exact"]
    )
    return {
        "status": "isolated" if causal_ordering_proven else "not_isolated",
        "runtime_integrator": integrator,
        "runtime_integrator_policy": "rk4_only" if rk4_only else "unexpected",
        "recovered_legacy_executable_rerun_performed": True,
        "historical_gill_runtime_restoration_allowed": False,
        "controller_or_actuator_authority_present": False,
        "first_upstream_plant_frontier": {
            "group": first_frontier.get("group"),
            "fields": first_frontier.get("fields"),
            "time_s": upstream_time_s,
        },
        "first_equation_input_divergence_time_s": (
            first_divergence.get("first_equation_input_time_s")
        ),
        "first_material_tetac_divergence": {
            "time_s": tetac_time_s,
            "delta_deg": float(y19_first["delta"]),
        },
        "final_tetac_delta_deg": float(y19["last"]["delta"]),
        "tetac_rmse_deg": float(y19["rmse"]),
        "causal_ordering_proven": causal_ordering_proven,
        "recovered_trace_equation_is_first_cause": not causal_ordering_proven,
        "recovered_legacy_trace_vs_frozen_tetac":
            recovered_legacy_vs_frozen_tetac,
        "frozen_tetac_oracle_reproduction_proven": frozen_oracle_reproduced,
        "frozen_tetac_oracle_causal_attribution_closed": False,
        "classification": (
            "rk4_vs_recovered_legacy_upstream_plant_difference_isolated_"
            "frozen_tetac_provenance_open"
            if causal_ordering_proven
            else "tetac_first_cause_not_excluded"
        ),
        "plant_correction_authorized": False,
        "plant_correction_reason": (
            "causal location is isolated, but this historical comparison does "
            "not establish a defect in the mandated RK4 plant"
        ),
        "phase_2_6a_effect": "remains_fail_formal_parity_not_evaluable",
    }


def recovered_legacy_vs_frozen_tetac_metrics(
    legacy_rows: list[dict[str, float]],
    frozen_rows: list[Any],
) -> dict[str, Any]:
    """Compare the recovered old trace with the separately frozen table."""

    if not legacy_rows or not frozen_rows:
        raise PlantStateTraceError(
            "frozen tetac comparison requires non-empty trace and table rows"
        )
    samples: list[dict[str, float]] = []
    for frozen in frozen_rows:
        time_s = float(frozen.time_s)
        recovered_deg = float(
            rt._sample_scalar_rows(legacy_rows, time_s, "y19_deg")
        )
        frozen_deg = float(frozen.legacy_y19_deg)
        samples.append(
            {
                "time_s": time_s,
                "recovered_legacy_trace_deg": recovered_deg,
                "frozen_tetac_deg": frozen_deg,
                "delta_deg": recovered_deg - frozen_deg,
            }
        )
    errors = [sample["delta_deg"] for sample in samples]
    return {
        "samples": len(samples),
        "byte_exact": all(error == 0.0 for error in errors),
        "rmse_deg": math.sqrt(
            sum(error * error for error in errors) / len(errors)
        ),
        "max_abs_deg": max(abs(error) for error in errors),
        "first": samples[0],
        "last": samples[-1],
        "role": (
            "provenance_limit_only; recovered executable trace is not "
            "authority for the frozen tetac.dat bytes"
        ),
    }


def execute(
    timeout_s: int,
    trace_end_time_s: float = 80.0,
    *,
    firing_inertial_translation_diagnostic: bool = False,
) -> dict[str, Any]:
    runner = fast_native_runner_boundary()
    if runner["status"] != "pass":
        raise PlantStateTraceError(
            "fast native runner boundary failed: " + "; ".join(runner["errors"])
        )
    create_app()
    reference = rt.load_reference_trajectory(ROCKET_ID, CASE_ID)
    inputs = reference.reference_inputs
    if inputs is None:
        raise PlantStateTraceError("reference case has no generation inputs")
    required_attitude_end_s = max(
        float(row.time_s)
        for row in reference.legacy_reference.attitude_schedule
    )
    # This report always emits the frozen-tetac comparison and the fixed
    # burnout evidence window; accepting a shorter horizon only fails after
    # both executables have run.  Reject it before any expensive execution.
    required_report_horizon_s = max(required_attitude_end_s, 23.60)
    if trace_end_time_s + 1.0e-9 < required_report_horizon_s:
        raise PlantStateTraceError(
            "longitudinal plant-state report requires trace_end_time_s >= "
            f"{required_report_horizon_s:.2f}s to cover the authored "
            "attitude table and burnout evidence window"
        )
    engagement = inputs.engagement
    base_pitch_deg = float(engagement.teta0_deg)
    saved_reference_launcher_elevation_deg = float(
        engagement.launcher_elevation_deg
    )
    # The old Phase-5 executable forces the physical initial attitude to
    # 70 degrees.  The catalog mission carries that executed plant input,
    # whereas reference_inputs.engagement.launcher_elevation_deg is the
    # separately solved/reference-table angle.  Building the production
    # catalog request here prevents the diagnostic from silently comparing
    # different initial conditions.
    physical_scenario = catalog_scenarios.build_catalog_scenario(
        ROCKET_ID,
        catalog_scenarios.CatalogScenarioCreate(mode="reference"),
    )
    physical_request = scenario_run_builder.build_run_request(
        physical_scenario
    )
    launcher_elevation_deg = float(physical_request.launch_pitch_deg)
    if physical_request.launch_mode is None:
        raise PlantStateTraceError(
            "production catalog run request has no launch_mode"
        )
    # Keep the sealed reference case authoritative for its authored vehicle,
    # target, guidance and integrator inputs, but execute the launcher through
    # the same current catalog contract as the public mission path.  The
    # sealed historical snapshot predates typed launcher integration modes;
    # feeding it directly to the dispatcher silently bypasses Raj's current
    # legacy-Gill compatibility profile and creates a second simulation path.
    runtime_inputs = inputs.model_copy(
        update={"launch_mode": physical_request.launch_mode}
    )
    aiming_angle_deg = float(engagement.aiming_azimuth_deg)
    launch_heading_deg = float(
        engagement.firing_azimuth_deg - engagement.aiming_azimuth_deg
    )
    request = rt.ExternalReferenceTrajectoryComparisonRequest(
        rocket_id=ROCKET_ID,
        case_id=CASE_ID,
        refinement_tolerance_m=100.0,
        refinement_max_iterations=100,
    )
    context = rt._design_target_context(request, reference)
    if rt._run_dispatcher is None:
        raise PlantStateTraceError("modern run dispatcher is unavailable")

    diagnostic_context = (
        rt._firing_inertial_translation_diagnostic(
            math.radians(DIAGNOSTIC_FIRING_AZIMUTH_DEG)
        )
        if firing_inertial_translation_diagnostic
        else nullcontext({})
    )
    modern_started = time.monotonic()
    modern_diagnostic_duration_s = max(
        trace_end_time_s + 0.01,
        required_attitude_end_s + 0.01,
    )
    with diagnostic_context as diagnostic_evidence:
        _guidance, _table, modern_run = rt._generate_attitude_tables(
            req=request,
            inputs=runtime_inputs,
            context=context,
            launch_geometry={
                "final_launcher_elevation_deg": launcher_elevation_deg,
                "final_launch_heading_deg": launch_heading_deg,
            },
            dispatcher=rt._run_dispatcher,
            diagnostic_run_duration_s=modern_diagnostic_duration_s,
        )
    modern_wall_time_s = time.monotonic() - modern_started
    active_preset = preset_mod.get_preset(ROCKET_ID)
    support_stage_contract = preset_mod._stage_aero_preset(
        active_preset,
        0,
    )
    support_stage_yaml = (
        ROOT
        / "web/public/data/rocket_models"
        / ROCKET_ID
        / "stages"
        / str(active_preset.stages[0].name)
        / "rocket_properties.yaml"
    )
    launcher_support_aero_model, _support_aero_report = (
        preset_mod._make_aero(
            support_stage_contract,
            catalog_yaml_path=support_stage_yaml,
        )
    )
    modern_rows = _modern_trace_rows(
        modern_run,
        float(engagement.firing_azimuth_deg),
        active_preset,
        launch_latitude_deg=float(inputs.launch.latitude_deg),
        launch_longitude_deg=float(inputs.launch.longitude_deg),
        launch_altitude_m=float(inputs.launch.altitude_m),
        launcher_config=(
            runtime_inputs.launch_mode.launcher_config
            if runtime_inputs.launch_mode is not None
            else None
        ),
        launcher_support_aero_model=launcher_support_aero_model,
        reference_stage_separation_compatibility=(
            inputs.reference_stage_separation_compatibility.model_dump(
                mode="python"
            )
            if inputs.reference_stage_separation_compatibility is not None
            else None
        ),
    )
    legacy_rows, legacy_execution = _run_legacy_trace(
        base_pitch_deg=base_pitch_deg,
        launcher_elevation_deg=launcher_elevation_deg,
        aiming_angle_deg=aiming_angle_deg,
        timeout_s=timeout_s,
        trace_end_time_s=trace_end_time_s,
    )
    pairs = align_rows(
        legacy_rows,
        modern_rows,
        trace_end_time_s=trace_end_time_s,
    )
    add_finite_difference_rates([legacy for legacy, _modern in pairs])
    add_finite_difference_rates([modern for _legacy, modern in pairs])
    metrics = {
        field: field_metrics(pairs, field)
        for field in MATERIAL_LIMITS
    }
    timing = timing_shift_hypotheses(pairs)
    launcher = launcher_transition_analysis(
        pairs,
        rail_effective_length_m=5.0,
        support_transition_length_m=0.8,
    )
    launcher["sample_window"] = [
        {"legacy": legacy, "modern": modern}
        for legacy, modern in pairs
        if 0.42 <= float(modern["time_s"]) <= 0.52
    ]
    launcher["startup_sample_window"] = [
        {"legacy": legacy, "modern": modern}
        for legacy, modern in pairs
        if 0.01 <= float(modern["time_s"]) <= 0.20
    ]
    launcher["post_release_sample_window"] = [
        {"legacy": legacy, "modern": modern}
        for legacy, modern in pairs
        if 0.50 <= float(modern["time_s"]) <= 1.10
    ]
    release_events = [
        launcher["sources"][source]["geometric_release"]
        for source in ("legacy", "modern")
    ]
    release_time_s = max(
        float(event["time_s"]) for event in release_events if event is not None
    )
    free_flight_chain = free_flight_equation_chain_analysis(
        pairs, release_time_s=release_time_s
    )
    attitude_rate_contract = free_flight_chain[
        "attitude_rate_frame_contract"
    ]
    translation_state = frame_harmonized_translation_analysis(
        pairs, release_time_s=release_time_s
    )
    system_wide = system_wide_causal_analysis(
        pairs,
        metrics=metrics,
        release_time_s=release_time_s,
        free_flight_chain=free_flight_chain,
    )
    system_wide["common_state_aerodynamic_shadow"] = (
        common_state_aerodynamic_shadow_analysis(
            pairs,
            preset=active_preset,
            release_time_s=release_time_s,
        )
    )
    system_wide["legacy_float32_pitch_shadow"] = (
        legacy_float32_pitch_shadow_analysis(
            pairs,
            preset=active_preset,
            release_time_s=release_time_s,
            probe_time_s=system_wide["first_semantic_divergence_time_s"],
        )
    )
    system_wide["separation_device_pulse_window"] = (
        separation_device_pulse_window_analysis(pairs)
    )
    ballistic_first_divergence_closed = (
        translation_state["closure_status"] == "closed"
        and attitude_rate_contract[
            "legacy_zero_inertial_rate_earth_rotation_signature_detected"
        ]
    )
    verdict = classify_first_divergence(metrics, launcher)
    if verdict["status"] == "pass":
        ballistic_first_divergence_closed = True
    if timing["opposed_producer_phase_detected"]:
        verdict["attribution"] = (
            "opposed_state_and_mass_tick_phase_precedes_equation_input_divergence"
        )
        verdict["event_order_subgate_required"] = True
    recovered_legacy_vs_frozen_tetac = (
        recovered_legacy_vs_frozen_tetac_metrics(
            legacy_rows,
            list(reference.legacy_reference.attitude_schedule),
        )
    )
    tetac_isolation = tetac_causal_isolation(
        metrics=metrics,
        first_divergence=verdict,
        system_wide=system_wide,
        recovered_legacy_vs_frozen_tetac=(
            recovered_legacy_vs_frozen_tetac
        ),
        integrator=str(inputs.integrator),
    )
    equation_time_s = verdict.get("first_equation_input_time_s")
    equation_window = (
        []
        if equation_time_s is None
        else [
            {"legacy": legacy, "modern": modern}
            for legacy, modern in pairs
            if abs(float(modern["time_s"]) - float(equation_time_s)) <= 0.05
        ]
    )
    axial_contract_closed = (
        launcher.get("axial_aero_contract_analysis", {}).get("status")
        in {
            "attributed_nonphysical_legacy_contract",
            "compatibility_profile_matches_recovered_contract",
        }
    )
    next_action = parity_gated_next_action(
        generated_reference_parity_pass=verdict["status"] == "pass",
        ballistic_first_divergence_closed=(
            ballistic_first_divergence_closed
        ),
        legacy_attitude_signature_detected=(
            attitude_rate_contract[
                "legacy_zero_inertial_rate_earth_rotation_signature_detected"
            ]
        ),
        axial_contract_closed=axial_contract_closed,
    )
    if (
        tetac_isolation["status"] == "isolated"
        and tetac_isolation["runtime_integrator_policy"] == "rk4_only"
    ):
        next_action = (
            "qualify RK4-native Phase 2.6A numerical budgets and an "
            "independent RK4 oracle; do not restore Gill, tune control, or "
            "alter the plant from this historical diagnostic alone"
        )
    return {
        "schema_version": 1,
        "diagnostic_id": "J-FRG-LONGITUDINAL-PLANT-STATE-TRACE",
        "status": "pass" if verdict["status"] == "pass" else "isolated",
        "claim_class": "phase_2_diagnostic_no_solver_no_control_no_tuning",
        "case_identity": {
            "rocket_id": ROCKET_ID,
            "case_id": CASE_ID,
            "launch_index": LAUNCH_INDEX,
            "target_index": TARGET_INDEX,
        },
        "frozen_inputs": {
            "base_pitch_deg": base_pitch_deg,
            "launcher_elevation_deg": launcher_elevation_deg,
            "saved_reference_launcher_elevation_deg":
                saved_reference_launcher_elevation_deg,
            "launcher_elevation_authority":
                "production_catalog_run_request.launch_pitch_deg",
            "launcher_mode_authority":
                "production_catalog_run_request.launch_mode",
            "launcher_config":
                physical_request.launch_mode.launcher_config,
            "aiming_angle_deg": aiming_angle_deg,
            "launch_heading_deg": launch_heading_deg,
            "solver_enabled": False,
            "controller_enabled": False,
            "acceptance_limits_unchanged": True,
            "integrator": str(inputs.integrator),
        },
        "execution": {
            "aligned_samples": len(pairs),
            "sample_period_s": 0.01,
            "modern_wall_time_s": modern_wall_time_s,
            "modern_samples": len(modern_rows),
            "modern_diagnostic_duration_s":
                modern_diagnostic_duration_s,
            "comparison_end_time_s": trace_end_time_s,
            "modern_snapshot_phase": {
                "state_fields": "history[i] post-step boundary state",
                "producer_fields": (
                    "launcher-supported history[i+1] source-output phase; "
                    "history[i] boundary-coherent diagnostics at/after release"
                ),
                "producer_fields_rephased": [
                    "launcher-supported rows strictly before geometric release"
                ],
                "global_series_shift_used": False,
            },
            "native_runner": runner,
            "legacy": legacy_execution,
            "firing_inertial_translation_diagnostic": {
                "enabled": firing_inertial_translation_diagnostic,
                "firing_azimuth_deg": (
                    DIAGNOSTIC_FIRING_AZIMUTH_DEG
                    if firing_inertial_translation_diagnostic
                    else None
                ),
                "release_memory_observed": diagnostic_evidence.get(
                    "release_memory_observed", False
                ),
                "release_memory_exact": diagnostic_evidence.get(
                    "release_memory_exact", False
                ),
            },
        },
        "diagnostic_material_limits": MATERIAL_LIMITS,
        "metrics": metrics,
        "timing_shift_hypotheses": timing,
        "launcher_transition_analysis": launcher,
        "free_flight_equation_chain_analysis": free_flight_chain,
        "frame_harmonized_translation_analysis": translation_state,
        "system_wide_causal_analysis": system_wide,
        "tetac_causal_isolation": tetac_isolation,
        "first_divergence": verdict,
        "sample_evidence": {
            "first": {"legacy": pairs[0][0], "modern": pairs[0][1]},
            "at_one_second": {"legacy": pairs[99][0], "modern": pairs[99][1]},
            "first_equation_input_window": equation_window,
            "at_burnout_window": {
                "legacy": pairs[2359][0],
                "modern": pairs[2359][1],
            },
            "last": {"legacy": pairs[-1][0], "modern": pairs[-1][1]},
        },
        "verdict": {
            "controller_tuning_authorized": False,
            "generated_reference_parity_pass": verdict["status"] == "pass",
            "first_physical_divergence_contract_closed":
                axial_contract_closed,
            "ballistic_first_divergence_closed_as_attributed_contract":
                ballistic_first_divergence_closed,
            "ballistic_parity_required_before_control_trace": True,
            "next_action": next_action,
        },
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--timeout-seconds", type=int, default=420)
    parser.add_argument(
        "--trace-end-seconds",
        type=float,
        default=80.0,
        help=(
            "inclusive comparison horizon on the 0.01 s grid; 80 preserves "
            "the frozen gate, while a longer horizon diagnoses the Aim=1 "
            "terminal map"
        ),
    )
    parser.add_argument(
        "--diagnostic-firing-inertial-translation",
        action="store_true",
        help=(
            "internal A/B only: carry translation and Gill memory[0..5] in "
            "the recovered launch-epoch inertial chart"
        ),
    )
    parser.add_argument(
        "--allow-recovered-legacy-executable-rerun",
        action="store_true",
        help=(
            "explicit historical-diagnostic opt-in; the default refuses to "
            "rebuild/run the recovered legacy executable under the RK4-only "
            "Phase 2.6A policy"
        ),
    )
    args = parser.parse_args(argv)
    if not args.allow_recovered_legacy_executable_rerun:
        parser.error(
            "recovered legacy executable rerun is disabled by the RK4-only "
            "Phase 2.6A policy; use the RK4-only table-authoring isolation "
            "tool instead"
        )
    if args.timeout_seconds < 1:
        parser.error("timeout must be positive")
    if (
        not math.isfinite(args.trace_end_seconds)
        or args.trace_end_seconds <= 0.0
        or abs(
            args.trace_end_seconds * 100.0
            - round(args.trace_end_seconds * 100.0)
        )
        > 1.0e-7
    ):
        parser.error(
            "trace end seconds must be finite, positive, and on the 0.01 s grid"
        )
    try:
        report = execute(
            args.timeout_seconds,
            args.trace_end_seconds,
            firing_inertial_translation_diagnostic=(
                args.diagnostic_firing_inertial_translation
            ),
        )
    except (
        OSError,
        ValueError,
        PlantStateTraceError,
        SyntheticChainError,
        subprocess.SubprocessError,
    ) as exc:
        print(
            f"FRG longitudinal plant trace: FAIL: {type(exc).__name__}: {exc}",
            file=sys.stderr,
        )
        return 1
    args.output.parent.mkdir(parents=True, exist_ok=True)
    rendered = json.dumps(report, indent=2, sort_keys=True, allow_nan=False) + "\n"
    args.output.write_text(rendered, encoding="utf-8")
    print(rendered, end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
