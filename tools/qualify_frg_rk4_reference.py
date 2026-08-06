#!/usr/bin/env python3
"""Measure the RK4-native Phase 2.6A numerical-budget components.

This qualification lane is deliberately separate from the production table
evaluator.  It fixes the already-converged launch geometry, runs the physical
plant with one, two, and four pure-RK4 substeps inside the same fixed outer
tick, and evaluates tetac/psic/zm with a pure-Python implementation that does
not call the production authoring helpers. Launcher, phase, staging, history,
and every other discrete owner keep their original cadence.

The tool may measure all locally available components, but it must not call
the limits qualified unless the evidence contains the same case on at least
two real CPU architectures.  Compiler or runtime diversity on one
architecture is useful evidence, not a substitute for Plan §4.3's platform
matrix.
"""

from __future__ import annotations

import argparse
import bisect
import hashlib
import json
import math
import platform
import subprocess
import sys
from pathlib import Path
from typing import Any, Iterable

ROOT = Path(__file__).resolve().parents[1]
PY_GLUE = ROOT / "py_glue"
if str(PY_GLUE) not in sys.path:
    sys.path.insert(0, str(PY_GLUE))

from m13_py.server import reference_trajectory as rt  # noqa: E402
from m13_py.server.app import create_app  # noqa: E402
import m13_py  # noqa: E402

from compare_frg_generated_reference import fast_native_runner_boundary  # noqa: E402

ROCKET_ID = "rocket_canard_warhead_raj"
CASE_ID = "raj_v4_bl5t1"
BASELINE = ROOT / "data/reference_baselines/frg_generated_reference_comparison_v1.json"
DEFAULT_OUTPUT = (
    ROOT / "data/reference_baselines/frg_rk4_reference_qualification_v1.json"
)
OUTER_DT_S = 0.01
RK4_CONTINUOUS_SUBSTEPS = (1, 2, 4)
CONTINUOUS_DT_LEVELS_S = tuple(
    OUTER_DT_S / substeps for substeps in RK4_CONTINUOUS_SUBSTEPS
)
SAMPLE_FIRST_S = 1.09
SAMPLE_PERIOD_S = 0.60
SAMPLE_COUNT = 132
SERIALIZATION_HALF_ULP = 0.0005
TIME_MATCH_TOLERANCE_S = 2.0e-9


class QualificationError(RuntimeError):
    """The qualification lane could not establish a required contract."""


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _stable_sha(value: Any) -> str:
    encoded = json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _rms(values: Iterable[float]) -> float:
    materialized = [float(value) for value in values]
    if not materialized:
        raise QualificationError("cannot compute an RMS over no values")
    return math.sqrt(math.fsum(value * value for value in materialized) / len(materialized))


def _matmul(left: list[list[float]], right: list[list[float]]) -> list[list[float]]:
    return [
        [
            math.fsum(left[row][inner] * right[inner][column] for inner in range(3))
            for column in range(3)
        ]
        for row in range(3)
    ]


def _transpose(matrix: list[list[float]]) -> list[list[float]]:
    return [[matrix[column][row] for column in range(3)] for row in range(3)]


def independent_inertial_attitude_rad(
    snapshot: Any,
    *,
    launch_latitude_deg: float,
    firing_azimuth_deg: float,
) -> tuple[float, float, float]:
    """Independent pure-Python evaluation of the documented frame contract."""

    quaternion = [float(value) for value in snapshot.quat]
    if len(quaternion) != 4 or not all(math.isfinite(value) for value in quaternion):
        raise QualificationError("snapshot quaternion must contain four finite values")
    norm = math.sqrt(math.fsum(value * value for value in quaternion))
    if norm <= 1.0e-12:
        raise QualificationError("snapshot quaternion has zero norm")
    w, x, y, z = (value / norm for value in quaternion)
    body_to_ned = [
        [1 - 2 * (y * y + z * z), 2 * (x * y - w * z), 2 * (x * z + w * y)],
        [2 * (x * y + w * z), 1 - 2 * (x * x + z * z), 2 * (y * z - w * x)],
        [2 * (x * z - w * y), 2 * (y * z + w * x), 1 - 2 * (x * x + y * y)],
    ]
    azimuth = math.radians(float(firing_azimuth_deg))
    ned_to_local = [
        [math.cos(azimuth), math.sin(azimuth), 0.0],
        [-math.sin(azimuth), math.cos(azimuth), 0.0],
        [0.0, 0.0, 1.0],
    ]
    local_from_body = _matmul(ned_to_local, body_to_ned)
    old_firing_to_local = [[1.0, 0.0, 0.0], [0.0, 0.0, 1.0], [0.0, -1.0, 0.0]]
    modern_body_to_old = [[1.0, 0.0, 0.0], [0.0, 0.0, -1.0], [0.0, 1.0, 0.0]]
    old_body_to_old_firing = _matmul(
        _matmul(_transpose(old_firing_to_local), local_from_body),
        _transpose(modern_body_to_old),
    )

    rotation = 0.5 * 7.29211533e-5 * float(snapshot.t)
    latitude = math.radians(float(launch_latitude_deg))
    sin_rotation = math.sin(rotation)
    ew = math.cos(rotation)
    ex = math.cos(latitude) * math.cos(azimuth) * sin_rotation
    ey = math.sin(latitude) * sin_rotation
    ez = -math.cos(latitude) * math.sin(azimuth) * sin_rotation
    inertial_to_firing = [
        [
            ew * ew + ex * ex - ey * ey - ez * ez,
            2 * (ex * ey + ew * ez),
            2 * (ex * ez - ew * ey),
        ],
        [
            2 * (ex * ey - ew * ez),
            ew * ew - ex * ex + ey * ey - ez * ez,
            2 * (ew * ex + ey * ez),
        ],
        [
            2 * (ex * ez + ew * ey),
            2 * (ey * ez - ew * ex),
            ew * ew - ex * ex - ey * ey + ez * ez,
        ],
    ]
    inertial_to_body = _matmul(
        _transpose(old_body_to_old_firing),
        inertial_to_firing,
    )
    pitch = math.asin(max(-1.0, min(1.0, inertial_to_body[0][1])))
    if abs(pitch) <= math.radians(80.0):
        roll = -math.atan2(inertial_to_body[2][1], inertial_to_body[1][1])
        yaw = -math.atan2(inertial_to_body[0][2], inertial_to_body[0][0])
    else:
        roll = math.atan2(inertial_to_body[1][2], inertial_to_body[2][2])
        pitch = math.atan2(inertial_to_body[0][1], inertial_to_body[0][0])
        yaw = -math.asin(max(-1.0, min(1.0, inertial_to_body[0][2])))
    return roll, pitch, yaw


def independent_y19_rate_rad_s(
    snapshot: Any,
    *,
    launch_latitude_deg: float,
    firing_azimuth_deg: float,
) -> float:
    time_s = float(snapshot.t)
    if time_s < 1.0 or time_s >= 80.0:
        return 0.0
    speed = math.sqrt(math.fsum(float(value) ** 2 for value in snapshot.vel_ned))
    if speed <= 1.0e-9:
        return 0.0
    gravity = getattr(snapshot, "gravity_ned_m_s2", None)
    if gravity is None or len(gravity) != 3:
        raise QualificationError("snapshot does not expose active plant gravity")
    gravity_magnitude = math.sqrt(math.fsum(float(value) ** 2 for value in gravity))
    _roll, pitch, _yaw = independent_inertial_attitude_rad(
        snapshot,
        launch_latitude_deg=launch_latitude_deg,
        firing_azimuth_deg=firing_azimuth_deg,
    )
    return -gravity_magnitude * math.cos(pitch) / speed


def fourth_order_uniform_integral(values: list[float], step_s: float) -> float:
    """Composite Simpson 1/3, with a Simpson 3/8 tail for odd interval counts."""

    intervals = len(values) - 1
    if intervals < 0:
        raise QualificationError("integral input cannot be empty")
    if intervals == 0:
        return 0.0

    def simpson_one_third(end_interval: int) -> float:
        if end_interval == 0:
            return 0.0
        if end_interval % 2:
            raise QualificationError("Simpson 1/3 requires an even interval count")
        odd = math.fsum(values[index] for index in range(1, end_interval, 2))
        even = math.fsum(values[index] for index in range(2, end_interval, 2))
        return step_s * (
            values[0] + values[end_interval] + 4.0 * odd + 2.0 * even
        ) / 3.0

    if intervals % 2 == 0:
        return simpson_one_third(intervals)
    if intervals < 3:
        return 0.5 * step_s * (values[0] + values[-1])
    prefix_intervals = intervals - 3
    tail = values[prefix_intervals:]
    return simpson_one_third(prefix_intervals) + 3.0 * step_s * (
        tail[0] + 3.0 * tail[1] + 3.0 * tail[2] + tail[3]
    ) / 8.0


def _linear_sample(times: list[float], values: list[float], time_s: float) -> tuple[float, float]:
    index = bisect.bisect_left(times, time_s)
    if index < len(times) and abs(times[index] - time_s) <= TIME_MATCH_TOLERANCE_S:
        return values[index], abs(times[index] - time_s)
    if index == 0 or index >= len(times):
        raise QualificationError(f"history does not cover sample time {time_s:.12g}")
    left = index - 1
    span = times[index] - times[left]
    fraction = (time_s - times[left]) / span
    value = values[left] + fraction * (values[index] - values[left])
    return value, min(abs(times[left] - time_s), abs(times[index] - time_s))


def independent_tables(
    history: list[Any],
    *,
    step_s: float,
    launch_latitude_deg: float,
    firing_azimuth_deg: float,
) -> dict[str, Any]:
    if not history:
        raise QualificationError("authoring run returned no history")
    times = [float(snapshot.t) for snapshot in history]
    if any(right <= left for left, right in zip(times, times[1:])):
        raise QualificationError("authoring history is not strictly ordered")
    observed_steps = [right - left for left, right in zip(times, times[1:])]
    if max((abs(value - step_s) for value in observed_steps), default=0.0) > 1.0e-8:
        raise QualificationError("authoring history does not use the requested fixed step")

    rates = [0.0] + [
        independent_y19_rate_rad_s(
            snapshot,
            launch_latitude_deg=launch_latitude_deg,
            firing_azimuth_deg=firing_azimuth_deg,
        )
        for snapshot in history
    ]
    integration_times = [0.0] + times
    yaw_deg = [
        math.degrees(
            independent_inertial_attitude_rad(
                snapshot,
                launch_latitude_deg=launch_latitude_deg,
                firing_azimuth_deg=firing_azimuth_deg,
            )[2]
        )
        for snapshot in history
    ]
    north = [float(snapshot.pos_ned[0]) for snapshot in history]
    east = [float(snapshot.pos_ned[1]) for snapshot in history]
    north_velocity = [float(snapshot.vel_ned[0]) for snapshot in history]
    east_velocity = [float(snapshot.vel_ned[1]) for snapshot in history]
    azimuth = math.radians(firing_azimuth_deg)
    sample_times = [SAMPLE_FIRST_S + index * SAMPLE_PERIOD_S for index in range(SAMPLE_COUNT)]
    rows: list[dict[str, float]] = []
    maximum_node_offset_s = 0.0
    for sample_time in sample_times:
        insertion = bisect.bisect_left(integration_times, sample_time)
        candidate_indices = [
            index
            for index in (insertion - 1, insertion)
            if 0 <= index < len(integration_times)
        ]
        if not candidate_indices:
            raise QualificationError("integration history does not cover the table grid")
        endpoint = min(
            candidate_indices,
            key=lambda index: abs(integration_times[index] - sample_time),
        )
        if abs(integration_times[endpoint] - sample_time) > TIME_MATCH_TOLERANCE_S:
            raise QualificationError(
                f"table time {sample_time:.12g} is not a node for dt={step_s:.12g}"
            )
        pitch_state_deg = math.degrees(
            fourth_order_uniform_integral(rates[: endpoint + 1], step_s)
        )
        sampled_yaw, yaw_offset = _linear_sample(times, yaw_deg, sample_time)
        sampled_north, north_offset = _linear_sample(times, north, sample_time)
        sampled_east, east_offset = _linear_sample(times, east, sample_time)
        sampled_vn, vn_offset = _linear_sample(times, north_velocity, sample_time)
        sampled_ve, ve_offset = _linear_sample(times, east_velocity, sample_time)
        maximum_node_offset_s = max(
            maximum_node_offset_s,
            yaw_offset,
            north_offset,
            east_offset,
            vn_offset,
            ve_offset,
            abs(integration_times[endpoint] - sample_time),
        )
        rows.append(
            {
                "time_s": sample_time,
                "tetac_state_deg": pitch_state_deg,
                "psic_relative_heading_deg": sampled_yaw,
                "zm_position_m": (
                    -sampled_north * math.sin(azimuth)
                    + sampled_east * math.cos(azimuth)
                ),
                "zm_velocity_m_s": (
                    -sampled_vn * math.sin(azimuth)
                    + sampled_ve * math.cos(azimuth)
                ),
            }
        )
    return {
        "rows": rows,
        "maximum_sample_node_offset_s": maximum_node_offset_s,
        "history_samples": len(history),
        "history_first_time_s": times[0],
        "history_last_time_s": times[-1],
    }


def _snapshot_fingerprint(history: list[Any]) -> str:
    digest = hashlib.sha256()
    for snapshot in history:
        row = {
            "t": float(snapshot.t),
            "pos_ned": [float(value) for value in snapshot.pos_ned],
            "vel_ned": [float(value) for value in snapshot.vel_ned],
            "quat": [float(value) for value in snapshot.quat],
            "gravity_ned_m_s2": [
                float(value) for value in snapshot.gravity_ned_m_s2
            ],
            "flight_phase": int(snapshot.flight_phase),
            "current_stage": int(snapshot.current_stage),
            "separation": bool(snapshot.stage_separation_event),
            "fins": [float(value) for value in snapshot.fin_deflections],
        }
        digest.update(
            json.dumps(
                row,
                sort_keys=True,
                separators=(",", ":"),
                allow_nan=False,
            ).encode("utf-8")
        )
        digest.update(b"\n")
    return digest.hexdigest()


def _event_rows(history: list[Any]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    previous_phase: int | None = None
    previous_stage: int | None = None
    for snapshot in history:
        phase = int(snapshot.flight_phase)
        stage = int(snapshot.current_stage)
        if previous_phase is None or phase != previous_phase:
            rows.append({"event": f"phase:{phase}", "time_s": float(snapshot.t)})
            previous_phase = phase
        if previous_stage is None or stage != previous_stage:
            rows.append({"event": f"stage:{stage}", "time_s": float(snapshot.t)})
            previous_stage = stage
    return rows


def _field(rows: list[dict[str, float]], key: str) -> list[float]:
    return [float(row[key]) for row in rows]


def _difference(left: list[float], right: list[float]) -> dict[str, float]:
    if len(left) != len(right) or not left:
        raise QualificationError("refinement vectors must be equal and non-empty")
    errors = [a - b for a, b in zip(left, right)]
    return {"rmse": _rms(errors), "max_abs": max(abs(value) for value in errors)}


def refinement_assessment(
    coarse: list[float],
    medium: list[float],
    fine: list[float],
) -> dict[str, Any]:
    if not (len(coarse) == len(medium) == len(fine)) or not coarse:
        raise QualificationError("refinement vectors must be equal and non-empty")
    coarse_medium_vector = [a - b for a, b in zip(coarse, medium)]
    medium_fine_vector = [a - b for a, b in zip(medium, fine)]
    coarse_medium = _difference(coarse, medium)
    medium_fine = _difference(medium, fine)
    dot_product = math.fsum(
        left * right
        for left, right in zip(coarse_medium_vector, medium_fine_vector)
    )
    vector_norm_product = math.sqrt(
        math.fsum(value * value for value in coarse_medium_vector)
        * math.fsum(value * value for value in medium_fine_vector)
    )
    cosine_similarity = (
        dot_product / vector_norm_product if vector_norm_product > 0.0 else 1.0
    )
    signed_leading_error_consistent = dot_product >= 0.0
    numerator = coarse_medium["rmse"]
    denominator = medium_fine["rmse"]
    if denominator == 0.0:
        observed_order = math.inf if numerator > 0.0 else math.inf
    elif numerator <= 0.0:
        observed_order = -math.inf
    else:
        observed_order = math.log2(numerator / denominator)
    decreasing = medium_fine["rmse"] <= coarse_medium["rmse"]
    # Richardson assumes that the same leading error term dominates the
    # successive grids. A negative vector dot product means the error has
    # reversed direction, so a norm-only "observed order" would manufacture
    # a bound from an oscillatory sequence.
    evaluable = (
        decreasing
        and observed_order > 0.0
        and signed_leading_error_consistent
    )
    if math.isinf(observed_order) and decreasing:
        richardson_factor = 1.0
    elif evaluable:
        richardson_factor = 1.0 / (1.0 - 2.0 ** (-observed_order))
    else:
        richardson_factor = None
    bound = (
        coarse_medium["rmse"] * float(richardson_factor)
        if richardson_factor is not None
        else None
    )
    return {
        "coarse_medium": coarse_medium,
        "medium_fine": medium_fine,
        "errors_decrease": decreasing,
        "successive_error_cosine_similarity": cosine_similarity,
        "signed_leading_error_consistent": signed_leading_error_consistent,
        "observed_order": (
            "infinite_with_zero_fine_difference"
            if math.isinf(observed_order) and observed_order > 0.0
            else observed_order
        ),
        "richardson_factor_from_observed_order": richardson_factor,
        "dt_refinement_bound": bound,
        "formal_component_evaluable": evaluable,
    }


def platform_matrix_status(
    rows: list[dict[str, Any]],
    *,
    case_hash: str,
    expected_result_hash: str,
) -> dict[str, Any]:
    covered = [
        row
        for row in rows
        if (
            row.get("case_hash") == case_hash
            and row.get("case_coverage") is True
            and isinstance(row.get("result_hash"), str)
        )
    ]
    architectures = sorted({str(row.get("architecture")) for row in covered})
    result_hashes = sorted({str(row["result_hash"]) for row in covered})
    exact_results = result_hashes == [expected_result_hash]
    complete = len(architectures) >= 2 and exact_results
    return {
        "required_distinct_architectures": 2,
        "covered_architectures": architectures,
        "covered_result_hashes": result_hashes,
        "required_result_hash": expected_result_hash,
        "exact_result_hash_across_platforms": exact_results,
        "complete": complete,
        "rows": rows,
        "reason": (
            "same RK4 Raj case is byte-exact on at least two CPU architectures"
            if complete
            else (
                "same-case platform results differ; a measured non-zero spread "
                "contract is not implemented"
                if len(architectures) >= 2 and not exact_results
                else "no second real CPU architecture executed the same RK4 Raj case"
            )
        ),
    }


def compose_worst_case_budget(components: dict[str, float | None]) -> dict[str, Any]:
    missing = [name for name, value in components.items() if value is None]
    return {
        "composition": "worst_case_sum",
        "components": components,
        "missing_components": missing,
        "acceptance_limit": (
            math.fsum(float(value) for value in components.values() if value is not None)
            if not missing
            else None
        ),
        "acceptance_eligible": not missing,
    }


def hybrid_invariance_assessment(levels: list[dict[str, Any]]) -> dict[str, Any]:
    """Require the refinement seam to leave discrete ownership unchanged."""

    if len(levels) < 2:
        raise QualificationError("hybrid invariance needs at least two levels")
    event_sequences = [
        [row["event"] for row in level["run"]["events"]] for level in levels
    ]
    event_order_exact = all(
        sequence == event_sequences[0] for sequence in event_sequences[1:]
    )
    event_time_differences: list[dict[str, Any]] = []
    if event_order_exact:
        for rows in zip(*(level["run"]["events"] for level in levels)):
            base = float(rows[0]["time_s"])
            event_time_differences.append(
                {
                    "event": rows[0]["event"],
                    "maximum_abs_s": max(
                        abs(float(row["time_s"]) - base) for row in rows[1:]
                    ),
                }
            )
    event_timeline_exact = event_order_exact and all(
        float(row["maximum_abs_s"]) <= TIME_MATCH_TOLERANCE_S
        for row in event_time_differences
    )
    launcher_rows = [level["run"]["launcher"] for level in levels]
    launcher_metrics_exact = all(
        row == launcher_rows[0] for row in launcher_rows[1:]
    )
    return {
        "outer_dt_s": OUTER_DT_S,
        "continuous_substeps": list(RK4_CONTINUOUS_SUBSTEPS),
        "event_order_exact": event_order_exact,
        "event_timeline_exact": event_timeline_exact,
        "event_sequences": event_sequences,
        "event_time_differences": event_time_differences,
        "launcher_metrics_exact": launcher_metrics_exact,
        "launcher_metrics": launcher_rows,
        "pass": event_timeline_exact and launcher_metrics_exact,
    }


def _run_authoring_case(
    *,
    request: Any,
    context: dict[str, Any],
    inputs: Any,
    launch: dict[str, float],
    rk4_continuous_substeps: int,
) -> tuple[Any, dict[str, Any]]:
    guidance = rt.GuidanceParams(
        pitch_program_mode="tabulated",
        pitch_program_schedule_s=[0.0, 80.0],
        pitch_program_schedule_deg=[float(inputs.engagement.teta0_deg)] * 2,
        pitch_program_bearing_schedule_deg=[
            float(context["target"]["azimuth_deg"])
        ] * 2,
    )
    run_request = rt._design_run_request(
        req=request,
        context=context,
        guidance_params=guidance,
        launch_pitch_deg=float(launch["final_launcher_elevation_deg"]),
        launch_heading_deg=float(launch["final_launch_heading_deg"]),
        duration_s=80.0,
        reference_design_phase="choice3_open_plant_authoring",
        history_min_dt_s=OUTER_DT_S,
        control_backend="passthrough",
        allocation_backend="ballistic-passthrough",
        zero_surface_mode=True,
        launch_mode=inputs.launch_mode,
        integrator=inputs.integrator,
        reference_rk4_continuous_substeps=rk4_continuous_substeps,
    ).model_copy(update={"dt": OUTER_DT_S, "history_min_dt": OUTER_DT_S})
    if rt._run_dispatcher is None:
        raise QualificationError("physical run dispatcher is unavailable")
    run = rt._run_dispatcher(run_request)
    history = list(run.history or [])
    authority = rt._authoring_run_authority_and_events(run)
    launcher = (
        run.launcher.model_dump(mode="json", exclude_none=False)
        if run.launcher is not None
        else None
    )
    return run, {
        "request_sha256": rt._stable_sha256(
            run_request.model_dump(mode="json", exclude_none=False)
        ),
        "history_sha256": _snapshot_fingerprint(history),
        "events": _event_rows(history),
        "launcher": launcher,
        "numerical_protocol": {
            "outer_dt_s": OUTER_DT_S,
            "rk4_continuous_substeps": rk4_continuous_substeps,
            "continuous_substep_dt_s": (
                OUTER_DT_S / rk4_continuous_substeps
            ),
        },
        "authority": {
            "overall_pass": authority["overall_pass"],
            "max_commanded_fin_abs_rad": authority["observations"][
                "max_commanded_fin_abs_rad"
            ],
            "max_history_actual_fin_abs_rad": authority["observations"][
                "max_history_actual_fin_abs_rad"
            ],
            "max_trace_actual_fin_abs_rad": authority["observations"][
                "max_trace_actual_fin_abs_rad"
            ],
        },
    }


def _git_output(args: list[str]) -> str:
    process = subprocess.run(
        args,
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    return process.stdout.strip() if process.returncode == 0 else "unavailable"


def execute(platform_rows: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    runner = fast_native_runner_boundary()
    if runner["status"] != "pass":
        raise QualificationError(
            "fast native runner boundary failed: " + "; ".join(runner["errors"])
        )
    if not BASELINE.is_file():
        raise QualificationError(f"Phase 2.6A baseline is missing: {BASELINE}")
    baseline = json.loads(BASELINE.read_text(encoding="utf-8"))
    launch = baseline.get("launch_geometry_solution")
    if not isinstance(launch, dict) or launch.get("status") != "converged":
        raise QualificationError("baseline does not contain a converged launch solution")

    create_app()
    reference = rt.load_reference_trajectory(ROCKET_ID, CASE_ID)
    inputs = reference.reference_inputs
    if inputs is None:
        raise QualificationError("reference case has no generation inputs")
    request = rt.ExternalReferenceTrajectoryComparisonRequest(
        rocket_id=ROCKET_ID,
        case_id=CASE_ID,
        refinement_tolerance_m=100.0,
        refinement_max_iterations=100,
    )
    context = rt._design_target_context(request, reference)
    case_identity = {
        "rocket_id": ROCKET_ID,
        "case_id": CASE_ID,
        "launch_geometry": {
            "final_launcher_elevation_deg": float(
                launch["final_launcher_elevation_deg"]
            ),
            "final_aiming_angle_deg": float(launch["final_aiming_angle_deg"]),
            "final_launch_heading_deg": float(launch["final_launch_heading_deg"]),
            "final_miss_m": float(launch["final_miss_m"]),
        },
        "reference_artifact_sha256": reference.artifact_sha256,
        # Hash only the physical launch-solution input. The wider comparison
        # report also embeds this limits artifact, so hashing the whole file
        # here would create a provenance cycle on every limits refresh.
        "baseline_launch_solution_sha256": _stable_sha(launch),
    }
    case_hash = _stable_sha(case_identity)

    levels: list[dict[str, Any]] = []
    runs: list[Any] = []
    for substeps in RK4_CONTINUOUS_SUBSTEPS:
        run, run_evidence = _run_authoring_case(
            request=request,
            context=context,
            inputs=inputs,
            launch=launch,
            rk4_continuous_substeps=substeps,
        )
        tables = independent_tables(
            list(run.history or []),
            step_s=OUTER_DT_S,
            launch_latitude_deg=float(inputs.launch.latitude_deg),
            firing_azimuth_deg=float(context["target"]["azimuth_deg"]),
        )
        levels.append(
            {
                "outer_dt_s": OUTER_DT_S,
                "rk4_continuous_substeps": substeps,
                "continuous_substep_dt_s": OUTER_DT_S / substeps,
                "run": run_evidence,
                "tables": {
                    "sha256": _stable_sha(tables["rows"]),
                    "rows": tables["rows"],
                    "history_samples": tables["history_samples"],
                    "history_first_time_s": tables["history_first_time_s"],
                    "history_last_time_s": tables["history_last_time_s"],
                    "maximum_sample_node_offset_s": tables[
                        "maximum_sample_node_offset_s"
                    ],
                },
            }
        )
        runs.append(run)

    repeated_run, repeated_evidence = _run_authoring_case(
        request=request,
        context=context,
        inputs=inputs,
        launch=launch,
        rk4_continuous_substeps=RK4_CONTINUOUS_SUBSTEPS[0],
    )
    repeated_tables = independent_tables(
        list(repeated_run.history or []),
        step_s=OUTER_DT_S,
        launch_latitude_deg=float(inputs.launch.latitude_deg),
        firing_azimuth_deg=float(context["target"]["azimuth_deg"]),
    )
    first_level = levels[0]
    repeatability = {
        "request_sha256_equal": (
            first_level["run"]["request_sha256"]
            == repeated_evidence["request_sha256"]
        ),
        "history_sha256_equal": (
            first_level["run"]["history_sha256"]
            == repeated_evidence["history_sha256"]
        ),
        "table_sha256_equal": (
            first_level["tables"]["sha256"]
            == _stable_sha(repeated_tables["rows"])
        ),
    }
    repeatability["bound"] = 0.0 if all(repeatability.values()) else None

    metric_keys = {
        "tetac_rmse_deg": "tetac_state_deg",
        "psic_rmse_deg": "psic_relative_heading_deg",
        "zm_position_rmse_m": "zm_position_m",
        "zm_velocity_rmse_m_s": "zm_velocity_m_s",
    }
    refinements: dict[str, Any] = {}
    provisional: dict[str, Any] = {}
    budgets: dict[str, Any] = {}
    coarse_rows = levels[0]["tables"]["rows"]
    medium_rows = levels[1]["tables"]["rows"]
    fine_rows = levels[2]["tables"]["rows"]

    local_platform_row = {
        "architecture": platform.machine(),
        "os": platform.system().lower(),
        "python": platform.python_version(),
        "native_module_sha256": runner["active_module_sha256"],
        "case_hash": case_hash,
        "case_coverage": True,
        "result_hash": levels[0]["tables"]["sha256"],
    }
    matrix = platform_matrix_status(
        [local_platform_row, *(platform_rows or [])],
        case_hash=case_hash,
        expected_result_hash=levels[0]["tables"]["sha256"],
    )
    cross_platform_bound = 0.0 if matrix["complete"] else None

    for metric, key in metric_keys.items():
        coarse = _field(coarse_rows, key)
        medium = _field(medium_rows, key)
        fine = _field(fine_rows, key)
        refinement = refinement_assessment(coarse, medium, fine)
        candidate_vs_oracle = _difference(coarse, fine)
        alignment_bound = max(
            float(level["tables"]["maximum_sample_node_offset_s"])
            for level in levels
        )
        refinements[metric] = refinement
        provisional[metric] = {
            "candidate": (
                "independent evaluator over one RK4 continuous substep "
                "inside outer dt=0.01"
            ),
            "oracle": (
                "independent evaluator over four RK4 continuous substeps "
                "inside the same outer dt=0.01"
            ),
            **candidate_vs_oracle,
        }
        budgets[metric] = compose_worst_case_budget(
            {
                "source_precision_bound": SERIALIZATION_HALF_ULP,
                "replay_repeatability_bound": repeatability["bound"],
                "dt_refinement_bound": (
                    refinement["dt_refinement_bound"]
                    if refinement["formal_component_evaluable"]
                    else None
                ),
                "cross_platform_bound": cross_platform_bound,
                # The sample grid is an exact node at all three declared dt
                # levels.  Floating timestamp drift is retained separately.
                "alignment_bound": 0.0 if alignment_bound <= TIME_MATCH_TOLERANCE_S else None,
            }
        )

    hybrid_invariance = hybrid_invariance_assessment(levels)

    missing_components = sorted(
        {
            component
            for budget in budgets.values()
            for component in budget["missing_components"]
        }
    )
    if not hybrid_invariance["pass"]:
        missing_components.append("frozen_hybrid_event_and_launcher_contract")
        missing_components = sorted(set(missing_components))
    all_refinements_evaluable = all(
        item["formal_component_evaluable"] for item in refinements.values()
    )
    qualified = (
        not missing_components
        and all_refinements_evaluable
        and hybrid_invariance["pass"]
        and repeatability["bound"] == 0.0
    )
    return {
        "schema": "jih-m13-frg-rk4-reference-qualification.v2",
        "qualification_id": "J-FRG-RK4-NATIVE-NUMERICAL-BUDGETS",
        "status": "qualified" if qualified else "not_qualified",
        "acceptance_eligible": qualified,
        "formal_evaluation_status": "evaluated" if qualified else "not_evaluable",
        "case_identity": case_identity,
        "case_hash": case_hash,
        "predeclared_method": {
            "outer_dt_s": OUTER_DT_S,
            "rk4_continuous_substeps": list(RK4_CONTINUOUS_SUBSTEPS),
            "continuous_substep_dt_levels_s": list(
                CONTINUOUS_DT_LEVELS_S
            ),
            "frozen_discrete_owners": [
                "launcher",
                "actuator",
                "phase",
                "staging",
                "history",
            ],
            "repeatability_runs_at_h": 2,
            "sample_grid": {
                "first_s": SAMPLE_FIRST_S,
                "period_s": SAMPLE_PERIOD_S,
                "count": SAMPLE_COUNT,
            },
            "oracle": (
                "pure-Python frame evaluation plus composite Simpson 1/3 "
                "with Simpson 3/8 odd tail; no production table helper calls"
            ),
            "dt_bound": (
                "Richardson factor 1/(1-2^-p) derived from measured RMS order"
            ),
            "composition": "worst_case_sum",
            "rounding": "outward serialization half-ULP",
            "required_platform_matrix": "same case on at least two CPU architectures",
        },
        "provenance": {
            "tool": str(Path(__file__).relative_to(ROOT)),
            "tool_sha256": _sha256(Path(__file__)),
            "reference_module": str(Path(rt.__file__).relative_to(ROOT)),
            "reference_module_sha256": _sha256(Path(rt.__file__)),
            "native_module_path": str(Path(m13_py.jihad_py.__file__)),
            "native_module_sha256": runner["active_module_sha256"],
            "git_head": _git_output(["git", "rev-parse", "HEAD"]),
        },
        "levels": levels,
        "repeatability": repeatability,
        "refinement": refinements,
        "provisional_candidate_vs_finest_oracle": provisional,
        "budgets": budgets,
        "hybrid_invariance": hybrid_invariance,
        "platform_matrix": matrix,
        "missing_components": missing_components,
        "verdict": {
            "status": "pass" if qualified else "blocked",
            "phase_2_6a_authorized": qualified,
            "phase_2_6b_authorized": False,
            "historical_gill_rerun_performed": False,
            "reason": (
                "all RK4-native numerical-budget components are qualified"
                if qualified
                else "formal qualification remains fail-closed until every §4.3 component is measured"
            ),
        },
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument(
        "--platform-evidence",
        type=Path,
        help="optional JSON array of same-case results from other architectures",
    )
    args = parser.parse_args(argv)
    platform_rows: list[dict[str, Any]] = []
    if args.platform_evidence is not None:
        loaded = json.loads(args.platform_evidence.read_text(encoding="utf-8"))
        if not isinstance(loaded, list) or not all(isinstance(row, dict) for row in loaded):
            raise SystemExit("--platform-evidence must contain a JSON array of objects")
        platform_rows = loaded
    try:
        report = execute(platform_rows)
    except (OSError, ValueError, KeyError, QualificationError) as exc:
        print(
            f"FRG RK4 qualification: FAIL: {type(exc).__name__}: {exc}",
            file=sys.stderr,
        )
        return 1
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        json.dumps(report, indent=2, sort_keys=True, allow_nan=False) + "\n",
        encoding="utf-8",
    )
    print(
        json.dumps(
            {
                "status": report["status"],
                "formal_evaluation_status": report["formal_evaluation_status"],
                "missing_components": report["missing_components"],
                "output": str(args.output),
                "sha256": _sha256(args.output),
            },
            indent=2,
            sort_keys=True,
        )
    )
    return 0 if report["status"] in {"qualified", "not_qualified"} else 2


if __name__ == "__main__":
    raise SystemExit(main())
