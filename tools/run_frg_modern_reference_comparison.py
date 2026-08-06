#!/usr/bin/env python3
"""Run modern fused-reserve GNC for BL5T1 and compare with the adopted reference."""

from __future__ import annotations

import argparse
import gzip
import json
import math
import sys
import time
from pathlib import Path
from typing import Any, Callable

import numpy as np


ROOT = Path(__file__).resolve().parents[1]
PY_GLUE = ROOT / "py_glue"
if str(PY_GLUE) not in sys.path:
    sys.path.insert(0, str(PY_GLUE))
if str(Path(__file__).resolve().parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent))

import compare_frg_replacement_reference as comparator
import m13_py.jihad_py as m13_native
from m13_py.server import catalog_scenarios
from m13_py.server import presets as preset_mod
from m13_py.server import reference_trajectory as rt
from m13_py.server import scenario_run_builder
from m13_py.server.app import create_app
from m13_py.server.fused_reserve_loader import build_fused_reserve_config
from m13_py.server.schemas import RunRequest, RunResponse


DEFAULT_CANDIDATE = ROOT / "data/reference_baselines/frg_modern_candidate_v1.json"
DEFAULT_REPORT = ROOT / "data/reference_baselines/frg_modern_comparison_v1.json"
LEGACY_CLOSED_LOOP_TRACE = (
    ROOT / "data/reference_baselines/frg_legacy_closed_loop_trace_v1.json.gz"
)
ROCKET_ID = "rocket_canard_warhead_raj"
CASE_ID = "raj_v4_bl5t1"
class ModernComparisonError(ValueError):
    """The modern comparison run cannot produce contract-valid evidence."""


def _load_json(path: Path) -> Any:
    if path.suffix == ".gz":
        with gzip.open(path, "rt", encoding="utf-8") as handle:
            return json.load(handle)
    return comparator.load_json(path)


def _public_run_endpoint() -> Callable[[RunRequest], RunResponse]:
    app = create_app()
    matches = [
        route.endpoint
        for route in app.routes
        if getattr(route, "path", None) == "/api/runs"
        and "POST" in getattr(route, "methods", set())
    ]
    if len(matches) != 1:
        raise ModernComparisonError(
            f"expected one public POST /api/runs endpoint, found {len(matches)}"
        )
    return matches[0]


def build_run_request(
    *,
    pitch_offset_deg: float,
    bearing_offset_deg: float,
    dt_s: float,
    duration_s: float,
    history_min_dt_s: float,
) -> tuple[RunRequest, dict[str, Any], Any]:
    """Build a UI-shaped request through the production scenario pipeline."""
    if pitch_offset_deg != 0.0 or bearing_offset_deg != 0.0:
        raise ModernComparisonError(
            "trajectory tuning is blocked until generated-reference and "
            "direct-fin-axis compatibility gates pass"
        )
    reference_case = rt.load_reference_trajectory(ROCKET_ID, CASE_ID)
    if reference_case.reference_inputs is None:
        raise ModernComparisonError(f"{CASE_ID} has no reference inputs")
    generation_request = rt.ExternalReferenceTrajectoryComparisonRequest(
        rocket_id=ROCKET_ID,
        case_id=CASE_ID,
    )
    context = rt._design_target_context(generation_request, reference_case)
    comparison_solve_request = {
        "rocket_model_id": ROCKET_ID,
        "reference_case_id": CASE_ID,
        "purpose": "source_compatibility_replay",
    }
    generated = rt.create_engineering_source_compatibility_reference(
        rocket_id=ROCKET_ID,
        case_id=CASE_ID,
        mission_solve_request=comparison_solve_request,
        # GUIDANCE.cpp::M_acc_yaw_command_0: k_vz = 20.
        lateral_velocity_error_weight=20.0,
        # Old firing FUR z and modern launch-NED right-perpendicular have the
        # same positive cross-track sense for this adopted source mapping.
        lateral_cross_track_sign=1.0,
    )
    generation = generated.generation or {}
    generation_sha256 = str(
        generation.get("generation_artifact_sha256", "")
    )
    if generated.rocket_id != ROCKET_ID or generated.case_id != CASE_ID:
        raise ModernComparisonError(
            "runtime acceptance artifact does not belong to the Raj BL5T1 case"
        )
    package = generated.reference_package
    completeness = package.completeness
    if not completeness.ready_for_guidance_replay:
        raise ModernComparisonError(
            "runtime acceptance artifact is not guidance-replay ready"
        )
    if package.attitude_schedule is None or package.lateral_reference is None:
        raise ModernComparisonError(
            "runtime acceptance artifact lacks attitude/lateral tables"
        )
    attitude_package = package.attitude_schedule.model_dump(mode="json")
    attitude = attitude_package["pitch_schedule"]
    lateral_package = package.lateral_reference.model_dump(mode="json")
    lateral = lateral_package["samples_data"]
    burnout_package = package.burnout_reference.model_dump(mode="json")
    burnout_rows = burnout_package.get("samples_data")
    if (
        burnout_package.get("status") != "available"
        or not isinstance(burnout_rows, list)
        or len(burnout_rows) != 1
    ):
        raise ModernComparisonError(
            "source-compatibility artifact lacks one burnout reference"
        )
    burnout_speed_mps = float(burnout_rows[0]["speed_m_s"])
    if not math.isfinite(burnout_speed_mps) or burnout_speed_mps <= 0.0:
        raise ModernComparisonError(
            "source-compatibility burnout speed is invalid"
        )
    binding = {
        "schema": "jih-m13-guidance-reference-package-binding.v1",
        "rocketId": ROCKET_ID,
        "caseId": CASE_ID,
        "artifactSha256": generation_sha256,
        "sourceArtifactSha256": generation["source_artifact_sha256"],
        "missionSolveRequestSha256": generation[
            "mission_solve_request_sha256"
        ],
        "runtimeAcceptance": generation[
            "guidance_reference_runtime_acceptance"
        ],
        "readyForGuidanceReplay": completeness.ready_for_guidance_replay,
        "readyForControlTuningReference": (
            completeness.ready_for_control_tuning_reference
        ),
        "appliedComponents": [
            "attitude_schedule",
            "lateral_reference",
            "burnout_reference",
        ],
        "missingComponents": list(completeness.missing),
    }
    frg_params = rt._authoritative_frg_reference_projection(
        generated,
        set(binding["appliedComponents"]),
    )
    scenario = catalog_scenarios.build_catalog_scenario(
        ROCKET_ID,
        catalog_scenarios.CatalogScenarioCreate(mode="reference"),
    )
    vehicle_draft = dict(scenario.vehicle_draft)
    aerodynamics = vehicle_draft.get("aerodynamics")
    if not isinstance(aerodynamics, dict):
        raise ModernComparisonError(
            "catalog comparison scenario has no aerodynamic policy draft"
        )
    reference_high_mach = context.get("enable_high_mach_corrections")
    if not isinstance(reference_high_mach, bool):
        raise ModernComparisonError(
            "reference comparison context has no typed high-Mach policy"
        )
    # The catalog scenario carries the modern operational policy.  A sealed
    # source-compatibility replay instead owns the execution policy recorded
    # by its reference case.  Apply that policy to the scenario draft before
    # the production scenario compiler runs so the RunRequest and its hash
    # preserve the complete reference -> context -> scenario -> request chain.
    # This is comparison-local: neither the catalog nor ordinary missions are
    # mutated.
    vehicle_draft["aerodynamics"] = {
        **aerodynamics,
        "enableHighMachCorrections": reference_high_mach,
    }
    gnc_draft = dict(scenario.gnc_draft)
    gnc_draft["guidanceReferencePackage"] = binding
    gnc_draft["frgParams"] = frg_params
    gnc_draft["guidance"] = {
        "pitchSchedule": [
            {
                "timeS": float(row["time_s"]),
                "pitchDeg": float(row["pitch_deg"]),
                "bearingDeg": float(row["bearing_deg"]),
            }
            for row in attitude
        ]
    }
    scenario = scenario.model_copy(
        update={
            "vehicle_draft": vehicle_draft,
            "gnc_draft": gnc_draft,
            "sim_draft": {
                "config": {
                    "dt_s": dt_s,
                    "end_time_s": duration_s,
                    # FRG-SUPPORT-047: the modern authority remains RK4.
                    # Historical Gill rows are comparison evidence only.
                    "integrator": "rk4",
                    "history_min_dt": history_min_dt_s,
                }
            },
        }
    )
    request = scenario_run_builder.build_run_request(scenario)
    return request, context, reference_case


def _with_replacement_reference_termination(
    request: RunRequest,
    context: dict[str, Any],
) -> RunRequest:
    """Isolate the legacy evaluation boundary and initial altitude.

    The adopted replacement reference ends on the first complete post-apogee
    tick below the target-altitude shell (the active Raj source condition is
    ``t > 100 && Ht > hm``).  A normal mission run instead stops on route DEM.
    Those are different physical termination surfaces: an undershooting
    candidate can hit elevated terrain before it reaches the old target shell,
    making the comparison not evaluable.

    The archived source execution also starts its atmosphere at the authored
    2200 m launch altitude.  A normal ground mission resolves the same map
    point against the installed DEM (currently about 2274 m).  Mixing that
    operational terrain truth into a source-reference comparison changes
    ambient pressure and nozzle thrust at the first powered tick.

    Mark this run as a non-flight-workflow GNC design case, pin its atmosphere
    origin to the typed reference launch altitude, and select the historical
    terminal observable.  The operational mission request remains untouched;
    vehicle, target pose, GNC, environment profile, attitude, and integration
    settings still come through catalog -> scenario -> RunRequest.
    """
    launch = context.get("launch")
    if not isinstance(launch, dict):
        raise ModernComparisonError("comparison context has no launch")
    reference_launch_msl_m = float(launch.get("altitude_m", math.nan))
    if not math.isfinite(reference_launch_msl_m):
        raise ModernComparisonError(
            "comparison launch altitude_m must be finite"
        )
    target = context.get("target")
    if not isinstance(target, dict):
        raise ModernComparisonError("comparison context has no target")
    target_hae_m = float(target.get("altitude_hae_m", math.nan))
    if not math.isfinite(target_hae_m):
        raise ModernComparisonError(
            "comparison target altitude_hae_m must be finite"
        )
    reference_target_ned = context.get("target_position_ned_m")
    if (
        not isinstance(reference_target_ned, list)
        or len(reference_target_ned) != 3
        or not all(math.isfinite(float(value)) for value in reference_target_ned)
    ):
        raise ModernComparisonError(
            "comparison context target_position_ned_m must contain three "
            "finite values"
        )
    if request.target_pose is None:
        raise ModernComparisonError(
            "replacement-reference comparison requires an effective target_pose"
        )
    minimum_time_s = float(rt._LEGACY_TARGET_SHELL_MIN_TIME_S)
    if float(request.duration) <= minimum_time_s:
        raise ModernComparisonError(
            "replacement-reference comparison duration must exceed the "
            f"historical terminal gate at {minimum_time_s:g} s"
        )
    payload = request.model_dump(mode="json", by_alias=False)
    payload["launch_altitude_m"] = reference_launch_msl_m
    # Let the public RunRequest validator derive the matching HAE from the
    # configured geoid.  The archived program's raw HAE=MSL compatibility is a
    # separate sealed ReferenceDesignRunRequest concern and must not be smuggled
    # through a public request by model_copy().
    payload["launch_altitude_hae_m"] = None
    # The catalog scenario carries the operational terrain target.  A source
    # comparison instead evaluates and controls against the sealed reference
    # target.  Keep exactly one authority on the public wire and stamp the same
    # vector into the design-case evaluator; otherwise FRG flies toward terrain
    # while the comparator judges it against the historical 40 m target.
    payload["target_geodetic"] = None
    target_pose = request.target_pose.model_dump(mode="json")
    target_pose["position_ned"] = [
        float(value) for value in reference_target_ned
    ]
    payload["target_pose"] = target_pose
    payload["stop_on_ground_impact"] = False
    payload["run_purpose"] = "gnc_design"
    payload["design_case"] = {
        "case_id": f"comparison:{CASE_ID}",
        "label": "Raj BL5T1 replacement-reference terminal comparison",
        "launch_pitch_deg": float(request.launch_pitch_deg),
        "launch_heading_deg": float(request.launch_heading_deg),
        "launch_altitude_m": reference_launch_msl_m,
        "target_position_ned": [
            float(value) for value in reference_target_ned
        ],
        "terminal_altitude_shell_hae_m": target_hae_m,
        "terminal_altitude_shell_min_time_s": minimum_time_s,
    }
    return RunRequest.model_validate(payload)


def terminal_position_in_reference_axes(
    terminal: dict[str, Any], reference: dict[str, Any]
) -> list[float]:
    """Project modern down/cross-range errors onto the legacy reference axes.

    The reconstructed result stores its downrange in the first two axes (the
    Earth-curved firing plane) and crossrange in the third axis.  The modern
    terminal evaluator reports signed downrange/crossrange errors on the same
    target-altitude shell.  Translating those two signed errors at the frozen
    legacy target gives a comparable 3-vector without pretending the two raw
    coordinate frames are identical.
    """
    target = reference["reference_result"]["target_position_m"]
    if not isinstance(target, list) or len(target) != 3:
        raise ModernComparisonError("reference target_position_m must be a 3-vector")
    x_m, y_m, z_m = (float(value) for value in target)
    planar_norm_m = math.hypot(x_m, y_m)
    if not math.isfinite(planar_norm_m) or planar_norm_m <= 0.0:
        raise ModernComparisonError("reference target firing-plane norm is invalid")
    downrange_error_m = float(terminal["downrange_error_m"])
    crossrange_error_m = float(terminal["crossrange_error_m"])
    if not all(math.isfinite(value) for value in (downrange_error_m, crossrange_error_m)):
        raise ModernComparisonError("modern terminal errors must be finite")
    return [
        x_m + downrange_error_m * x_m / planar_norm_m,
        y_m + downrange_error_m * y_m / planar_norm_m,
        z_m + crossrange_error_m,
    ]


def comparison_termination_contract(run: RunResponse) -> dict[str, Any]:
    """Return the typed, hashed design-case termination provenance."""
    snapshot = getattr(run, "run_snapshot", None)
    design_case = getattr(snapshot, "design_case", None)
    target_shell_hae_m = getattr(
        design_case, "terminal_altitude_shell_hae_m", None
    )
    minimum_time_s = getattr(
        design_case, "terminal_altitude_shell_min_time_s", None
    )
    if target_shell_hae_m is None or minimum_time_s is None:
        raise ModernComparisonError(
            "comparison run snapshot has no target-altitude termination contract"
        )
    return {
        "semantic_role": "replacement_reference_evaluation_surface",
        "means": (
            "first complete post-apogee tick below the historical "
            "target-altitude shell"
        ),
        "does_not_mean": (
            "operational terrain-impact policy"
        ),
        "ground_impact_enabled": False,
        "target_altitude_shell_hae_m": float(target_shell_hae_m),
        "minimum_time_s": float(minimum_time_s),
    }


def flight_diagnostics(run: RunResponse) -> dict[str, Any]:
    """Summarize the control/plant state needed to explain a comparison."""
    history = list(getattr(run, "history", []) or [])
    if not history:
        return {}

    def norm(values: Any) -> float:
        return math.sqrt(sum(float(value) ** 2 for value in values))

    legacy_burnout_time_s = 23.6
    burnout_row = min(history, key=lambda row: abs(float(row.t) - legacy_burnout_time_s))
    max_roll_rate_rad_s = max(abs(float(row.omega_body[0])) for row in history)
    max_pitch_rate_rad_s = max(abs(float(row.omega_body[1])) for row in history)
    max_yaw_rate_rad_s = max(abs(float(row.omega_body[2])) for row in history)
    max_body_rate_rad_s = max(norm(row.omega_body) for row in history)
    max_fin_deflection_rad = max(
        (abs(float(value)) for row in history for value in row.fin_deflections),
        default=0.0,
    )
    saturated = [row for row in history if bool(row.any_saturated)]
    phase_stats: dict[str, dict[str, Any]] = {}
    for row in list(getattr(run, "gnc_trace", []) or []):
        frg = getattr(row.guidance, "frg_reference", None)
        if frg is None:
            continue
        # A trace row is emitted after the plant step: row.t is the endpoint,
        # while the FRG decision was made from the pre-step nav state.  New
        # traces expose that causal clock explicitly; retain row.t only as the
        # backward-compatible fallback for persisted pre-clock artifacts.
        gnc_time_s = float(getattr(row, "gnc_input_time_s", row.t))
        phase = str(int(frg.phase))
        stats = phase_stats.setdefault(
            phase,
            {
                "first_time_s": gnc_time_s,
                "last_time_s": gnc_time_s,
                "first_plant_time_s": float(row.t),
                "last_plant_time_s": float(row.t),
                "samples": 0,
                "saturated_samples": 0,
                "max_body_rate_rad_s": 0.0,
                "max_abs_pitch_rate_rad_s": 0.0,
                "max_abs_yaw_rate_rad_s": 0.0,
                "max_virtual_fin_rad": 0.0,
                "max_k_rate": 0.0,
                "pitch_rate_feedback_modes": [],
                "terminal_yaw_laws": [],
                "terminal_bias_limit_g_range": [None, None],
                "terminal_pitch_limit_g_range": [None, None],
                "terminal_yaw_limit_g_range": [None, None],
                "terminal_pitch_gate_blocked_samples": 0,
                "terminal_yaw_gate_blocked_samples": 0,
                "terminal_signed_downrange_m_range": [None, None],
                "terminal_forward_velocity_mps_range": [None, None],
            },
        )
        stats["last_time_s"] = gnc_time_s
        stats["last_plant_time_s"] = float(row.t)
        stats["samples"] += 1
        stats["saturated_samples"] += int(bool(row.actual.any_saturated))
        stats["max_body_rate_rad_s"] = max(
            float(stats["max_body_rate_rad_s"]), norm(row.nav.omega_body)
        )
        stats["max_abs_pitch_rate_rad_s"] = max(
            float(stats["max_abs_pitch_rate_rad_s"]),
            abs(float(row.nav.omega_body[1])),
        )
        stats["max_abs_yaw_rate_rad_s"] = max(
            float(stats["max_abs_yaw_rate_rad_s"]),
            abs(float(row.nav.omega_body[2])),
        )
        stats["max_virtual_fin_rad"] = max(
            float(stats["max_virtual_fin_rad"]),
            max((abs(float(value)) for value in frg.virtual_fin_cmd), default=0.0),
        )
        stats["max_k_rate"] = max(
            float(stats["max_k_rate"]),
            abs(float(frg.active_gains[1]))
            if len(frg.active_gains) > 1
            else 0.0,
        )
        mode = int(frg.pitch_rate_feedback_mode)
        if mode not in stats["pitch_rate_feedback_modes"]:
            stats["pitch_rate_feedback_modes"].append(mode)
        yaw_law = int(frg.terminal_yaw_law)
        if yaw_law not in stats["terminal_yaw_laws"]:
            stats["terminal_yaw_laws"].append(yaw_law)
        for key, value in (
            ("terminal_bias_limit_g_range", frg.terminal_bias_limit_g),
            ("terminal_pitch_limit_g_range", frg.terminal_pitch_limit_g),
            ("terminal_yaw_limit_g_range", frg.terminal_yaw_limit_g),
        ):
            numeric = float(value)
            bounds = stats[key]
            bounds[0] = numeric if bounds[0] is None else min(bounds[0], numeric)
            bounds[1] = numeric if bounds[1] is None else max(bounds[1], numeric)
        stats["terminal_pitch_gate_blocked_samples"] += int(
            bool(frg.terminal_pitch_gate_blocked)
        )
        stats["terminal_yaw_gate_blocked_samples"] += int(
            bool(frg.terminal_yaw_gate_blocked)
        )
        for key, value in (
            (
                "terminal_signed_downrange_m_range",
                frg.terminal_signed_downrange_m,
            ),
            (
                "terminal_forward_velocity_mps_range",
                frg.terminal_forward_velocity_mps,
            ),
        ):
            numeric = float(value)
            bounds = stats[key]
            bounds[0] = numeric if bounds[0] is None else min(bounds[0], numeric)
            bounds[1] = numeric if bounds[1] is None else max(bounds[1], numeric)
    final = history[-1]
    return {
        "legacy_burnout_probe": {
            "sample_time_s": float(burnout_row.t),
            "speed_mps": norm(burnout_row.vel_ned),
            "altitude_m": float(burnout_row.altitude),
            "current_stage": int(burnout_row.current_stage),
        },
        "max_abs_roll_rate_rad_s": max_roll_rate_rad_s,
        "max_abs_pitch_rate_rad_s": max_pitch_rate_rad_s,
        "max_abs_yaw_rate_rad_s": max_yaw_rate_rad_s,
        "max_body_rate_rad_s": max_body_rate_rad_s,
        "max_abs_fin_deflection_rad": max_fin_deflection_rad,
        "first_saturation_time_s": (
            float(saturated[0].t) if saturated else None
        ),
        "saturated_history_rows": len(saturated),
        "history_rows": len(history),
        "final_time_s": float(final.t),
        "final_ground_clearance_m": (
            None
            if getattr(final, "ground_clearance_m", None) is None
            else float(final.ground_clearance_m)
        ),
        "impact_event": (
            None
            if getattr(run, "impact_event", None) is None
            else run.impact_event.model_dump(mode="json")
        ),
        "peak_lateral_g": float(getattr(run, "peak_lateral_g", 0.0)),
        "phase_stats": phase_stats,
    }


def early_closed_loop_causal_diagnostics(
    run: RunResponse,
    *,
    launch_latitude_deg: float,
    horizon_s: float = 6.0,
) -> dict[str, Any]:
    """Align Raj law time and plant time without a one-step clock error.

    The reconstructed trace records the old law and endpoint plant channels at
    each 0.01 s tick. A modern GNC trace row contains both clocks explicitly:
    ``gnc_input_time_s`` owns the command/state comparison, while ``t`` owns
    the aerodynamic response. This diagnostic never changes the run; it only
    locates the first causal layer whose values materially differ.
    """

    traces = list(getattr(run, "gnc_trace", []) or [])
    if not traces:
        return {"status": "unavailable", "reason": "modern_gnc_trace_empty"}
    legacy = _load_json(LEGACY_CLOSED_LOOP_TRACE)
    summary = legacy.get("trace_summary")
    if not isinstance(summary, dict):
        raise ModernComparisonError("legacy trace has no trace_summary")
    old_rows = summary.get("startup_window")
    if not isinstance(old_rows, list) or not old_rows:
        raise ModernComparisonError("legacy trace has no startup_window")

    def centisecond(value: float) -> int:
        return int(round(float(value) * 100.0))

    old_by_tick = {
        centisecond(float(row["time_s"])): row
        for row in old_rows
        if isinstance(row, dict) and float(row.get("time_s", horizon_s + 1.0))
        <= horizon_s + 0.01
    }
    # Compare the source equation itself.  Plant caches such as alpha/CM/qbar
    # can be produced at a different sub-step inside the modern integrator;
    # ranking them beside controller terms created false "first causes".  The
    # law fields below are all owned by the same GNC-input clock and are direct
    # homologues of the values emitted by PILOT.CPP.
    thresholds = {
        "phase": 0.0,
        "pitch_attitude_deg": 0.01,
        "roll_attitude_deg": 0.001,
        "effective_control_pressure_pa": 0.5,
        "accel_feedback_output_semantics": 0.0,
        "pitch_guidance_raw_rad": 1.0e-5,
        "pitch_command_applied_rad": 1.0e-5,
        "pitch_integrand_applied_rad": 1.0e-5,
        "pitch_rate_feedback_rad_s": 1.0e-4,
        "pitch_gain_att": 1.0e-4,
        "pitch_gain_rate": 1.0e-5,
        "pitch_gain_int": 1.0e-7,
        "pitch_outer_integrator_rad": 1.0e-6,
        "pitch_attitude_term_rad": 1.0e-4,
        "pitch_rate_term_rad": 1.0e-4,
        "pitch_inner_integrator_term_rad": 1.0e-6,
        "pitch_output_pre_rotation_rad": 1.0e-4,
        "yaw_guidance_raw_rad": 1.0e-5,
        "yaw_command_applied_rad": 1.0e-5,
        "yaw_integrand_applied_rad": 1.0e-5,
        "yaw_rate_feedback_rad_s": 1.0e-4,
        "yaw_lateral_pos_cmd_m": 1.0e-6,
        "yaw_lateral_vel_cmd_mps": 1.0e-6,
        "yaw_lateral_pos_measured_m": 1.0e-6,
        "yaw_lateral_vel_measured_mps": 1.0e-6,
        "yaw_lateral_pos_error_m": 1.0e-6,
        "yaw_lateral_vel_error_mps": 1.0e-6,
        "yaw_lateral_vel_error_weighted_m": 2.0e-5,
        "yaw_lateral_gain": 1.0e-12,
        "yaw_lateral_limit_g": 1.0e-9,
        "yaw_lateral_accel_reference_g": 1.0e-5,
        "yaw_lateral_feedback_at_guidance_g": 1.0e-5,
        "yaw_gain_att": 1.0e-4,
        "yaw_gain_rate": 1.0e-5,
        "yaw_gain_int": 1.0e-7,
        "yaw_outer_integrator_rad": 1.0e-6,
        "yaw_attitude_term_rad": 1.0e-4,
        "yaw_rate_term_rad": 1.0e-4,
        "yaw_inner_integrator_term_rad": 1.0e-6,
        "yaw_output_pre_rotation_rad": 1.0e-4,
        "yaw_command_limit_rad": 1.0e-5,
        "yaw_lateral_pos_cmd_m": 1.0e-6,
        "yaw_lateral_vel_cmd_mps": 1.0e-6,
        "yaw_lateral_pos_measured_m": 1.0e-3,
        "yaw_lateral_vel_measured_mps": 1.0e-3,
        "yaw_lateral_pos_error_m": 1.0e-3,
        "yaw_lateral_vel_error_mps": 1.0e-3,
        "yaw_lateral_vel_error_weighted_m": 0.02,
        "yaw_lateral_gain": 1.0e-8,
        "yaw_lateral_limit_g": 1.0e-5,
        "yaw_lateral_accel_reference_g": 1.0e-5,
        "yaw_lateral_feedback_at_guidance_g": 1.0e-5,
    }
    response_thresholds = {
        "pitch_actual_fin_max_deg": 0.05,
        "pitch_accel_body_mps2": 1.0e-3,
        "yaw_accel_body_mps2": 1.0e-3,
        "pitch_rate_body_rad_s": 1.0e-5,
        "yaw_rate_body_rad_s": 1.0e-5,
        "alpha_deg": 1.0e-4,
        "mach": 1.0e-5,
        "physical_dynamic_pressure_pa": 1.0,
        "pitch_aero_force_n": 0.01,
        "yaw_aero_force_n": 0.01,
        "pitch_cm_static": 1.0e-5,
        "pitch_cm_control": 1.0e-5,
        "pitch_cm_damping": 1.0e-5,
        "pitch_cm_reference_transfer": 1.0e-5,
        "pitch_cm_total": 1.0e-5,
        "pitch_moment_nm": 0.25,
        "yaw_moment_nm": 0.01,
    }
    first_material: dict[str, dict[str, Any] | None] = {
        field: None for field in thresholds
    }
    first_response: dict[str, dict[str, Any] | None] = {
        field: None for field in response_thresholds
    }
    selected_ticks = {50, 55, 60, 100, 200, 500, 600}
    selected_samples: list[dict[str, Any]] = []
    aligned_count = 0
    if not math.isfinite(float(launch_latitude_deg)):
        raise ModernComparisonError(
            "early closed-loop diagnostics require a finite launch latitude "
            "to compare inertial body rates"
        )
    launch_earth_rate_ned = np.array(
        m13_native.geodesy.earth_rotation_rate_ned(
            math.radians(float(launch_latitude_deg))
        )
    )

    for trace in traces:
        command_time_s = float(getattr(trace, "gnc_input_time_s", trace.t))
        plant_time_s = float(trace.t)
        if command_time_s > horizon_s + 1.0e-9:
            continue
        frg = getattr(trace.guidance, "frg_reference", None)
        if frg is None:
            continue
        old_command = old_by_tick.get(centisecond(command_time_s))
        old_plant = old_by_tick.get(centisecond(plant_time_s))
        if old_command is None or old_plant is None:
            continue
        # `trace.actual` is the post-step plant endpoint, while `trace.nav`
        # is the GNC-law input boundary.  Compare law/nav channels to the
        # current Raj command row and actual/aero producer channels to the
        # Raj plant row at `time_s + dt`; otherwise a correct endpoint
        # snapshot looks like a false alpha/q/aero mismatch.
        old_producer = old_plant
        # Both implementations intentionally zero/hold their controllers on
        # the launcher.  Do not rank zero-valued held diagnostics as attitude
        # disagreement; begin equation comparison only when both old and
        # modern laws have selected an active gain page.
        modern_gains = [float(value) for value in frg.active_gains]
        old_gain_att = float(old_command["pitch_gain_att"])
        law_active = (
            not bool(frg.launch_gate_held)
            and abs(old_gain_att) > 0.0
            and len(modern_gains) >= 3
        )
        if not law_active:
            continue
        modern_equation_residual = float(frg.pitch_equation_residual_rad)
        legacy_equation_residual = float(
            old_command["pitch_equation_residual_rad"]
        )
        if (
            abs(modern_equation_residual) > 1.0e-12
            or abs(legacy_equation_residual) > 1.0e-12
        ):
            raise ModernComparisonError(
                "pitch equation diagnostic residual is non-zero at "
                f"t={command_time_s:.2f}s: modern={modern_equation_residual}, "
                f"legacy={legacy_equation_residual}"
            )
        modern_yaw_equation_residual = float(frg.yaw_equation_residual_rad)
        legacy_yaw_equation_residual = float(
            old_command["yaw_equation_residual_rad"]
        )
        if (
            abs(modern_yaw_equation_residual) > 1.0e-12
            or abs(legacy_yaw_equation_residual) > 1.0e-12
        ):
            raise ModernComparisonError(
                "yaw equation diagnostic residual is non-zero at "
                f"t={command_time_s:.2f}s: modern="
                f"{modern_yaw_equation_residual}, "
                f"legacy={legacy_yaw_equation_residual}"
            )
        # Raj's executed yaw channels are FUR +left; the modern trace is FRD
        # +right.  Apply the typed convention once to every signed yaw-axis
        # quantity.  Gains and symmetric limits are magnitudes and therefore
        # do not change sign.
        yaw_axis_sign = (
            -1.0 if int(frg.yaw_command_axis_convention) == 1 else 1.0
        )
        body_to_ned = np.array(
            m13_native.math.quaternion_to_rotation_matrix(trace.nav.quat)
        )
        # The modern navigation state owns body-relative-to-launch-fixed
        # angular rate. Raj's Wb source trace owns body-relative-inertial
        # angular rate. Compare one physical quantity by restoring the
        # launch-frame Earth rate in body axes; otherwise the diagnostic
        # falsely reports the initial Earth-rate projection as plant drift.
        modern_inertial_rate_body = (
            np.asarray(trace.nav.omega_body, dtype=float)
            + body_to_ned.T @ launch_earth_rate_ned
        )
        aligned_count += 1
        modern_fins_deg = [
            math.degrees(float(value))
            for value in trace.actual.fin_deflections
        ]
        old_fins_deg = [
            float(old_plant[f"fin_actual_{index}_deg"])
            for index in range(1, 5)
        ]
        fin_delta = max(
            abs(modern - old)
            for modern, old in zip(modern_fins_deg, old_fins_deg)
        )
        values = {
            "phase": (
                float(frg.phase),
                float(old_command["phase"]),
            ),
            "pitch_attitude_deg": (
                math.degrees(float(frg.pitch_measured_rad)),
                float(old_command["pitch_deg"]),
            ),
            "roll_attitude_deg": (
                math.degrees(float(frg.control_bank_angle_rad)),
                float(old_command["roll_deg"]),
            ),
            "effective_control_pressure_pa": (
                float(frg.effective_qbar_pa),
                float(old_command["control_q_native_n_cm2"]) * 1.0e4,
            ),
            "accel_feedback_output_semantics": (
                float(frg.accel_feedback_output_semantics),
                1.0,
            ),
            "pitch_guidance_raw_rad": (
                float(frg.control_input_cmd[0]),
                float(old_command["pitch_guidance_raw_rad"]),
            ),
            "pitch_command_applied_rad": (
                float(frg.pitch_command_applied_rad),
                float(old_command["pitch_command_applied_rad"]),
            ),
            "pitch_integrand_applied_rad": (
                float(frg.pitch_integrand_applied_rad),
                float(old_command["pitch_integrand_applied_rad"]),
            ),
            "pitch_rate_filter_body_z_rad_s": (
                float(frg.pitch_rate_filter_body_z_rad_s),
                float(old_command["pitch_rate_filter_body_z_rad_s"]),
            ),
            "pitch_rate_feedback_rad_s": (
                float(frg.pitch_rate_feedback_rad_s),
                float(old_command["pitch_rate_feedback_rad_s"]),
            ),
            "pitch_gain_att": (
                modern_gains[0],
                old_gain_att,
            ),
            "pitch_gain_rate": (
                modern_gains[1],
                float(old_command["pitch_gain_rate"]),
            ),
            "pitch_gain_int": (
                modern_gains[2],
                float(old_command["pitch_gain_int"]),
            ),
            "pitch_outer_integrator_rad": (
                float(frg.pitch_outer_integrator_rad),
                float(old_command["pitch_outer_integrator_rad"]),
            ),
            "pitch_attitude_term_rad": (
                float(frg.pitch_attitude_term_rad),
                float(old_command["pitch_attitude_term_rad"]),
            ),
            "pitch_rate_term_rad": (
                float(frg.pitch_rate_term_rad),
                float(old_command["pitch_rate_term_rad"]),
            ),
            "pitch_inner_integrator_term_rad": (
                float(frg.pitch_inner_integrator_term_rad),
                float(old_command["pitch_inner_integrator_term_rad"]),
            ),
            "pitch_output_pre_rotation_rad": (
                float(frg.pitch_output_pre_rotation_rad),
                float(old_command["pitch_output_pre_rotation_rad"]),
            ),
            "yaw_guidance_raw_rad": (
                float(frg.control_input_cmd[1]),
                yaw_axis_sign * float(old_command["yaw_guidance_raw_rad"]),
            ),
            "yaw_command_applied_rad": (
                float(frg.yaw_command_applied_rad),
                yaw_axis_sign * float(old_command["yaw_command_applied_rad"]),
            ),
            "yaw_integrand_applied_rad": (
                float(frg.yaw_integrand_applied_rad),
                yaw_axis_sign * float(old_command["yaw_integrand_applied_rad"]),
            ),
            "yaw_rate_filter_body_y_rad_s": (
                float(frg.yaw_rate_filter_body_y_rad_s),
                yaw_axis_sign
                * float(old_command["yaw_rate_filter_body_y_rad_s"]),
            ),
            "yaw_rate_feedback_rad_s": (
                float(frg.yaw_rate_feedback_rad_s),
                yaw_axis_sign * float(old_command["yaw_rate_feedback_rad_s"]),
            ),
            "yaw_gain_att": (
                float(frg.yaw_gain_att),
                float(old_command["yaw_gain_att"]),
            ),
            "yaw_gain_rate": (
                float(frg.yaw_gain_rate),
                float(old_command["yaw_gain_rate"]),
            ),
            "yaw_gain_int": (
                float(frg.yaw_gain_int),
                float(old_command["yaw_gain_int"]),
            ),
            "yaw_outer_integrator_rad": (
                float(frg.yaw_outer_integrator_rad),
                yaw_axis_sign
                * float(old_command["yaw_outer_integrator_rad"]),
            ),
            "yaw_attitude_term_rad": (
                float(frg.yaw_attitude_term_rad),
                yaw_axis_sign * float(old_command["yaw_attitude_term_rad"]),
            ),
            "yaw_rate_term_rad": (
                float(frg.yaw_rate_term_rad),
                yaw_axis_sign * float(old_command["yaw_rate_term_rad"]),
            ),
            "yaw_inner_integrator_term_rad": (
                float(frg.yaw_inner_integrator_term_rad),
                yaw_axis_sign
                * float(old_command["yaw_inner_integrator_term_rad"]),
            ),
            "yaw_output_pre_rotation_rad": (
                float(frg.yaw_output_pre_rotation_rad),
                yaw_axis_sign
                * float(old_command["yaw_output_pre_rotation_rad"]),
            ),
            "yaw_command_limit_rad": (
                float(frg.yaw_command_limit_rad),
                float(old_command["yaw_command_limit_rad"]),
            ),
            "yaw_lateral_pos_cmd_m": (
                float(frg.lateral_pos_cmd_m),
                float(old_command["yaw_lateral_pos_cmd_m"]),
            ),
            "yaw_lateral_vel_cmd_mps": (
                float(frg.lateral_vel_cmd_mps),
                float(old_command["yaw_lateral_vel_cmd_mps"]),
            ),
            "yaw_lateral_pos_measured_m": (
                float(frg.lateral_pos_measured_m),
                float(old_command["yaw_lateral_pos_measured_m"]),
            ),
            "yaw_lateral_vel_measured_mps": (
                float(frg.lateral_vel_measured_mps),
                float(old_command["yaw_lateral_vel_measured_mps"]),
            ),
            "yaw_lateral_pos_error_m": (
                float(frg.lateral_pos_error_m),
                float(old_command["yaw_lateral_pos_error_m"]),
            ),
            "yaw_lateral_vel_error_mps": (
                float(frg.lateral_vel_error_mps),
                float(old_command["yaw_lateral_vel_error_mps"]),
            ),
            "yaw_lateral_vel_error_weighted_m": (
                float(frg.lateral_vel_error_weighted_m),
                float(old_command["yaw_lateral_vel_error_weighted_m"]),
            ),
            "yaw_lateral_gain": (
                float(frg.lateral_gain),
                float(old_command["yaw_lateral_gain"]),
            ),
            "yaw_lateral_limit_g": (
                float(frg.lateral_limit_g),
                float(old_command["yaw_lateral_limit_g"]),
            ),
            "yaw_lateral_accel_reference_g": (
                float(frg.lateral_accel_cmd_g),
                float(old_command["yaw_lateral_accel_reference_g"]),
            ),
            "yaw_lateral_feedback_at_guidance_g": (
                float(frg.accel_feedback_yaw_g),
                float(old_command["yaw_lateral_feedback_at_guidance_g"]),
            ),
        }
        deltas = {
            field: modern - old for field, (modern, old) in values.items()
        }
        for field, limit in thresholds.items():
            if first_material[field] is not None:
                continue
            if abs(deltas[field]) > limit:
                first_material[field] = {
                    "command_time_s": command_time_s,
                    "plant_time_s": plant_time_s,
                    "modern": values[field][0],
                    "legacy": values[field][1],
                    "delta": deltas[field],
                }
        response_values = {
            "pitch_actual_fin_max_deg": (fin_delta, 0.0),
            "pitch_accel_body_mps2": (
                -float(trace.nav.accel_body[2]),
                float(old_command["accel_body_y_mps2"]),
            ),
            "yaw_accel_body_mps2": (
                float(trace.nav.accel_body[1]),
                float(old_command["accel_body_z_mps2"]),
            ),
            "pitch_rate_body_rad_s": (
                float(modern_inertial_rate_body[1]),
                float(old_command["pitch_rate_rad_s"]),
            ),
            "yaw_rate_body_rad_s": (
                float(modern_inertial_rate_body[2]),
                -float(old_command["yaw_rate_rad_s"]),
            ),
            "alpha_deg": (
                math.degrees(float(trace.actual.alpha)),
                float(old_producer["alpha_deg"]),
            ),
            "mach": (
                float(trace.actual.mach),
                float(old_producer["mach"]),
            ),
            "physical_dynamic_pressure_pa": (
                float(trace.actual.dynamic_pressure),
                float(old_producer["dynamic_pressure_native"]),
            ),
            "pitch_aero_force_n": (
                -float(trace.actual.forces_body[2]),
                float(old_producer["aero_force_y_n"]),
            ),
            "yaw_aero_force_n": (
                float(trace.actual.forces_body[1]),
                float(old_producer["aero_force_z_n"]),
            ),
            "pitch_cm_static": (
                float(trace.actual.CM_static),
                float(old_producer["cm_static"]),
            ),
            "pitch_cm_control": (
                float(trace.actual.CM_control),
                float(old_producer["cm_control"]),
            ),
            "pitch_cm_damping": (
                float(trace.actual.CM_damping),
                float(old_producer["cm_pitch_damping"]),
            ),
            "pitch_cm_reference_transfer": (
                float(trace.actual.CM_reference_transfer),
                float(old_producer["pitch_aero_reference_transfer_cm"]),
            ),
            "pitch_cm_total": (
                float(trace.actual.CM),
                float(old_producer["cm_total"])
                + float(old_producer["pitch_aero_reference_transfer_cm"]),
            ),
            "pitch_moment_nm": (
                float(trace.actual.moments_body[1]),
                float(old_producer["pitch_effective_aero_moment_nm"]),
            ),
            "yaw_moment_nm": (
                float(trace.actual.moments_body[2]),
                float(old_producer["yaw_effective_aero_moment_nm"]),
            ),
        }
        for field, limit in response_thresholds.items():
            if first_response[field] is not None:
                continue
            modern, old = response_values[field]
            if abs(modern - old) > limit:
                first_response[field] = {
                    "command_time_s": command_time_s,
                    "plant_time_s": plant_time_s,
                    "modern": modern,
                    "legacy": old,
                    "delta": modern - old,
                }
        if centisecond(command_time_s) in selected_ticks:
            selected_samples.append(
                {
                    "command_time_s": command_time_s,
                    "plant_time_s": plant_time_s,
                    "modern_phase": int(frg.phase),
                    "legacy_phase": int(old_command["phase"]),
                    "modern_pressure_coordinate_semantics": int(
                        frg.pressure_coordinate_semantics
                    ),
                    "modern_angular_rate_reference": int(
                        frg.angular_rate_reference
                    ),
                    "modern_roll_attitude_reference": int(
                        frg.roll_attitude_reference
                    ),
                    "modern_control_bank_angle_deg": math.degrees(
                        float(frg.control_bank_angle_rad)
                    ),
                    "legacy_control_bank_angle_deg": float(
                        old_command["roll_deg"]
                    ),
                    "modern_effective_control_pressure_pa": values[
                        "effective_control_pressure_pa"
                    ][0],
                    "legacy_effective_control_pressure_pa": values[
                        "effective_control_pressure_pa"
                    ][1],
                    "modern_pitch_guidance_raw_rad": values[
                        "pitch_guidance_raw_rad"
                    ][0],
                    "legacy_pitch_guidance_raw_rad": values[
                        "pitch_guidance_raw_rad"
                    ][1],
                    "modern_pitch_rate_feedback_rad_s": values[
                        "pitch_rate_feedback_rad_s"
                    ][0],
                    "legacy_pitch_rate_feedback_rad_s": values[
                        "pitch_rate_feedback_rad_s"
                    ][1],
                    "modern_pitch_gain_rate": values["pitch_gain_rate"][0],
                    "legacy_pitch_gain_rate": values["pitch_gain_rate"][1],
                    "modern_pitch_rate_term_rad": values[
                        "pitch_rate_term_rad"
                    ][0],
                    "legacy_pitch_rate_term_rad": values[
                        "pitch_rate_term_rad"
                    ][1],
                    "modern_pitch_output_pre_rotation_rad": values[
                        "pitch_output_pre_rotation_rad"
                    ][0],
                    "legacy_pitch_output_pre_rotation_rad": values[
                        "pitch_output_pre_rotation_rad"
                    ][1],
                    "modern_pitch_equation_residual_rad": float(
                        modern_equation_residual
                    ),
                    "legacy_pitch_equation_residual_rad": float(
                        legacy_equation_residual
                    ),
                    "modern_yaw_guidance_raw_rad": values[
                        "yaw_guidance_raw_rad"
                    ][0],
                    "legacy_yaw_guidance_raw_rad_canonical": values[
                        "yaw_guidance_raw_rad"
                    ][1],
                    "modern_yaw_rate_feedback_rad_s": values[
                        "yaw_rate_feedback_rad_s"
                    ][0],
                    "legacy_yaw_rate_feedback_rad_s_canonical": values[
                        "yaw_rate_feedback_rad_s"
                    ][1],
                    "modern_yaw_gain_rate": values["yaw_gain_rate"][0],
                    "legacy_yaw_gain_rate": values["yaw_gain_rate"][1],
                    "modern_yaw_rate_term_rad": values[
                        "yaw_rate_term_rad"
                    ][0],
                    "legacy_yaw_rate_term_rad_canonical": values[
                        "yaw_rate_term_rad"
                    ][1],
                    "modern_yaw_output_pre_rotation_rad": values[
                        "yaw_output_pre_rotation_rad"
                    ][0],
                    "legacy_yaw_output_pre_rotation_rad_canonical": values[
                        "yaw_output_pre_rotation_rad"
                    ][1],
                    "modern_yaw_equation_residual_rad": float(
                        modern_yaw_equation_residual
                    ),
                    "legacy_yaw_equation_residual_rad": float(
                        legacy_yaw_equation_residual
                    ),
                    "modern_yaw_lateral_pos_measured_m": values[
                        "yaw_lateral_pos_measured_m"
                    ][0],
                    "legacy_yaw_lateral_pos_measured_m": values[
                        "yaw_lateral_pos_measured_m"
                    ][1],
                    "modern_yaw_lateral_vel_measured_mps": values[
                        "yaw_lateral_vel_measured_mps"
                    ][0],
                    "legacy_yaw_lateral_vel_measured_mps": values[
                        "yaw_lateral_vel_measured_mps"
                    ][1],
                    "modern_yaw_lateral_accel_reference_g": values[
                        "yaw_lateral_accel_reference_g"
                    ][0],
                    "legacy_yaw_lateral_accel_reference_g": values[
                        "yaw_lateral_accel_reference_g"
                    ][1],
                    "modern_yaw_lateral_feedback_at_guidance_g": values[
                        "yaw_lateral_feedback_at_guidance_g"
                    ][0],
                    "legacy_yaw_lateral_feedback_at_guidance_g": values[
                        "yaw_lateral_feedback_at_guidance_g"
                    ][1],
                    "modern_pitch_moment_nm": response_values[
                        "pitch_moment_nm"
                    ][0],
                    "legacy_pitch_moment_nm": response_values[
                        "pitch_moment_nm"
                    ][1],
                    "max_physical_fin_delta_deg": fin_delta,
                    "modern_pitch_accel_body_mps2": response_values[
                        "pitch_accel_body_mps2"
                    ][0],
                    "legacy_pitch_accel_body_mps2": response_values[
                        "pitch_accel_body_mps2"
                    ][1],
                    "modern_yaw_accel_body_mps2": response_values[
                        "yaw_accel_body_mps2"
                    ][0],
                    "legacy_yaw_accel_body_mps2": response_values[
                        "yaw_accel_body_mps2"
                    ][1],
                    "modern_yaw_rate_body_rad_s": response_values[
                        "yaw_rate_body_rad_s"
                    ][0],
                    "legacy_yaw_rate_body_rad_s": response_values[
                        "yaw_rate_body_rad_s"
                    ][1],
                    "modern_yaw_aero_force_n": response_values[
                        "yaw_aero_force_n"
                    ][0],
                    "legacy_yaw_aero_force_n": response_values[
                        "yaw_aero_force_n"
                    ][1],
                    "modern_yaw_moment_nm": response_values["yaw_moment_nm"][0],
                    "legacy_yaw_moment_nm": response_values["yaw_moment_nm"][1],
                    "legacy_yaw_coefficient_moment_nm": float(
                        old_producer["yaw_coefficient_moment_nm"]
                    ),
                    "legacy_yaw_reference_transfer_moment_nm": float(
                        old_producer[
                            "yaw_aero_reference_transfer_moment_nm"
                        ]
                    ),
                    "modern_alpha_deg": response_values["alpha_deg"][0],
                    "legacy_alpha_deg": response_values["alpha_deg"][1],
                    "modern_pitch_cm_static": response_values[
                        "pitch_cm_static"
                    ][0],
                    "legacy_pitch_cm_static": response_values[
                        "pitch_cm_static"
                    ][1],
                    "modern_pitch_cm_control": response_values[
                        "pitch_cm_control"
                    ][0],
                    "legacy_pitch_cm_control": response_values[
                        "pitch_cm_control"
                    ][1],
                    "modern_pitch_cm_damping": response_values[
                        "pitch_cm_damping"
                    ][0],
                    "legacy_pitch_cm_damping": response_values[
                        "pitch_cm_damping"
                    ][1],
                    "modern_pitch_cm_reference_transfer": response_values[
                        "pitch_cm_reference_transfer"
                    ][0],
                    "legacy_pitch_cm_reference_transfer": response_values[
                        "pitch_cm_reference_transfer"
                    ][1],
                    "modern_pitch_cm_total": response_values[
                        "pitch_cm_total"
                    ][0],
                    "legacy_pitch_cm_total": response_values[
                        "pitch_cm_total"
                    ][1],
                }
            )

    if aligned_count == 0:
        raise ModernComparisonError(
            "no old/modern early closed-loop samples align on the causal clock"
        )
    ranked = sorted(
        (
            {"field": field, **sample}
            for field, sample in first_material.items()
            if sample is not None
        ),
        key=lambda item: (
            float(item["command_time_s"]),
            float(item["plant_time_s"]),
            str(item["field"]),
        ),
    )
    return {
        "status": "evaluated",
        "clock_contract": {
            "law_and_consumed_state": "legacy time_s == modern gnc_input_time_s",
            "aerodynamic_producer": (
                "legacy time_s == modern gnc_input_time_s; modern actual "
                "aero is k1/current-boundary cache on the post-step row"
            ),
            "integrated_actuator_state": "legacy time_s == modern t",
        },
        "horizon_s": horizon_s,
        "aligned_samples": aligned_count,
        "material_thresholds": thresholds,
        "first_material_by_field": first_material,
        "ranked_first_material": ranked,
        "plant_response_thresholds": response_thresholds,
        "first_material_plant_response_by_field": first_response,
        "selected_samples": selected_samples,
    }


def _quat_from_zyx_deg(
    roll_deg: float, pitch_deg: float, yaw_deg: float
) -> np.ndarray:
    """Return the body-to-local quaternion for one recovered Raj attitude."""

    roll, pitch, yaw = map(
        math.radians, (roll_deg, pitch_deg, yaw_deg)
    )
    cr, sr = math.cos(roll * 0.5), math.sin(roll * 0.5)
    cp, sp = math.cos(pitch * 0.5), math.sin(pitch * 0.5)
    cy, sy = math.cos(yaw * 0.5), math.sin(yaw * 0.5)
    return np.array(
        [
            cr * cp * cy + sr * sp * sy,
            sr * cp * cy - cr * sp * sy,
            cr * sp * cy + sr * cp * sy,
            cr * cp * sy - sr * sp * cy,
        ]
    )


def _quat_exp(rotation_vector_rad: np.ndarray) -> np.ndarray:
    """Mirror jihad::math::quaternion_exp for diagnostic frame conversion."""

    theta = float(np.linalg.norm(rotation_vector_rad))
    if theta < 1.0e-8:
        scale = 0.5 - (theta * theta) / 48.0
        return np.array(
            [
                1.0 - (theta * theta) / 8.0,
                scale * rotation_vector_rad[0],
                scale * rotation_vector_rad[1],
                scale * rotation_vector_rad[2],
            ],
            dtype=float,
        )
    half = 0.5 * theta
    scale = math.sin(half) / theta
    return np.array(
        [
            math.cos(half),
            scale * rotation_vector_rad[0],
            scale * rotation_vector_rad[1],
            scale * rotation_vector_rad[2],
        ],
        dtype=float,
    )


def _quat_conjugate(q: np.ndarray) -> np.ndarray:
    return np.array([q[0], -q[1], -q[2], -q[3]], dtype=float)


def _quat_multiply(q1: np.ndarray, q2: np.ndarray) -> np.ndarray:
    w1, x1, y1, z1 = map(float, q1)
    w2, x2, y2, z2 = map(float, q2)
    return np.array(
        [
            w1 * w2 - x1 * x2 - y1 * y2 - z1 * z2,
            w1 * x2 + x1 * w2 + y1 * z2 - z1 * y2,
            w1 * y2 - x1 * z2 + y1 * w2 + z1 * x2,
            w1 * z2 + x1 * y2 - y1 * x2 + z1 * w2,
        ],
        dtype=float,
    )


def legacy_same_state_gain_diagnostics(
    request: RunRequest,
) -> dict[str, Any]:
    """Replay the modern gain law on Raj's exact executed boost states.

    This deliberately does not free-run either plant. Every modern tick gets
    the old position, velocity, attitude, body rates, acceleration and air
    data at the same source time. Therefore a reported delta belongs to the
    pressure/gain law or its memory, not to Gill-vs-RK4 trajectory drift.
    """

    legacy = _load_json(LEGACY_CLOSED_LOOP_TRACE)
    summary = legacy.get("trace_summary")
    if not isinstance(summary, dict):
        raise ModernComparisonError("legacy trace has no trace_summary")
    rows = summary.get("boost_same_state_window")
    if not isinstance(rows, list) or not rows:
        raise ModernComparisonError(
            "legacy trace has no causally complete boost_same_state_window"
        )
    startup_rows = summary.get("startup_window")
    if not isinstance(startup_rows, list) or not startup_rows:
        raise ModernComparisonError(
            "legacy trace has no startup_window for roll-law comparison"
        )
    startup_by_tick = {
        int(round(float(row["time_s"]) * 100.0)): row
        for row in startup_rows
        if isinstance(row, dict) and "time_s" in row
    }

    cfg = build_fused_reserve_config(
        request.preset,
        m13_native,
        frg_params=request.frg_params,
        launch_latitude_deg=request.launch_latitude_deg,
    )
    law = m13_native.gnc.FusedGnc(cfg)
    firing_azimuth_deg = float(
        getattr(
            request.frg_params,
            "boost_lateral_firing_azimuth_deg",
            math.nan,
        )
    )
    if not math.isfinite(firing_azimuth_deg):
        raise ModernComparisonError(
            "same-state replay requires the adopted firing azimuth"
        )
    firing_azimuth_rad = math.radians(firing_azimuth_deg)
    firing_cos = math.cos(firing_azimuth_rad)
    firing_sin = math.sin(firing_azimuth_rad)
    launch_earth_rate_ned = np.array(
        m13_native.geodesy.earth_rotation_rate_ned(
            math.radians(float(request.launch_latitude_deg))
        )
    )
    thresholds = {
        "effective_control_pressure_pa": 1.0e-6,
        "pressure_regime": 0.0,
        "pressure_peak_latched": 0.0,
        "pitch_gain_att": 1.0e-9,
        "pitch_gain_rate": 1.0e-9,
        "pitch_gain_int": 1.0e-9,
        "pitch_guidance_raw_rad": 1.0e-5,
        "pitch_command_applied_rad": 1.0e-5,
        "pitch_integrand_applied_rad": 1.0e-5,
        "pitch_rate_feedback_rad_s": 1.0e-4,
        "pitch_outer_integrator_rad": 1.0e-6,
        "pitch_attitude_term_rad": 1.0e-4,
        "pitch_rate_term_rad": 1.0e-4,
        "pitch_inner_integrator_term_rad": 1.0e-6,
        "pitch_output_pre_rotation_rad": 1.0e-4,
        "yaw_gain_att": 1.0e-9,
        "yaw_gain_rate": 1.0e-9,
        "yaw_gain_int": 1.0e-9,
        "yaw_guidance_raw_rad": 1.0e-5,
        "yaw_command_applied_rad": 1.0e-5,
        "yaw_integrand_applied_rad": 1.0e-5,
        "yaw_rate_feedback_rad_s": 1.0e-4,
        "yaw_lateral_pos_cmd_m": 1.0e-6,
        "yaw_lateral_vel_cmd_mps": 1.0e-6,
        "yaw_lateral_pos_measured_m": 1.0e-6,
        "yaw_lateral_vel_measured_mps": 1.0e-6,
        "yaw_lateral_pos_error_m": 1.0e-6,
        "yaw_lateral_vel_error_mps": 1.0e-6,
        "yaw_lateral_vel_error_weighted_m": 2.0e-5,
        "yaw_lateral_gain": 1.0e-12,
        "yaw_lateral_limit_g": 1.0e-9,
        "yaw_lateral_accel_reference_g": 1.0e-5,
        "yaw_lateral_feedback_at_guidance_g": 1.0e-5,
        "yaw_outer_integrator_rad": 1.0e-6,
        "yaw_attitude_term_rad": 1.0e-4,
        "yaw_rate_term_rad": 1.0e-4,
        "yaw_inner_integrator_term_rad": 1.0e-6,
        "yaw_output_pre_rotation_rad": 1.0e-4,
        "yaw_command_limit_rad": 1.0e-9,
        "roll_output_pre_rotation_rad": 1.0e-4,
    }
    first_material: dict[str, dict[str, float] | None] = {
        field: None for field in thresholds
    }
    selected_samples: list[dict[str, Any]] = []
    previous_expected_regime: int | None = None
    evaluated = 0

    for raw_row in rows:
        if not isinstance(raw_row, dict):
            raise ModernComparisonError(
                "legacy boost_same_state_window contains a non-object row"
            )
        row = {key: float(value) for key, value in raw_row.items()}
        nav = m13_native.gnc.NavState()
        nav.t = row["time_s"]
        nav.flight_phase = int(round(row["phase"]))
        nav.stage_index = 0
        nav.pos_ned = np.array(
            [
                row["position_x_m"] * firing_cos
                - row["position_z_m"] * firing_sin,
                row["position_x_m"] * firing_sin
                + row["position_z_m"] * firing_cos,
                -row["position_y_m"],
            ]
        )
        nav.vel_ned = np.array(
            [
                row["velocity_x_mps"] * firing_cos
                - row["velocity_z_mps"] * firing_sin,
                row["velocity_x_mps"] * firing_sin
                + row["velocity_z_mps"] * firing_cos,
                -row["velocity_y_mps"],
            ]
        )
        # Raj is FUR (+yaw left); modern is FRD (+yaw right).
        old_body_to_inertial = _quat_from_zyx_deg(
            row["roll_deg"],
            row["pitch_deg"],
            firing_azimuth_deg - row["yaw_deg"],
        )
        launch_fixed_to_inertial = _quat_exp(
            launch_earth_rate_ned * row["time_s"]
        )
        nav.quat = _quat_multiply(
            _quat_conjugate(launch_fixed_to_inertial),
            old_body_to_inertial,
        )
        old_inertial_rate_body = np.array(
            [
                row["roll_rate_rad_s"],
                row["pitch_rate_rad_s"],
                -row["yaw_rate_rad_s"],
            ]
        )
        body_to_ned = np.array(
            m13_native.math.quaternion_to_rotation_matrix(nav.quat)
        )
        # NavState owns body-relative-to-launch-fixed rates. Raj's Wb trace is
        # body-relative-inertial. Subtract the launch-frame Earth rate here;
        # the typed modern frame contract adds it once inside FrgThreeLoop.
        nav.omega_body = (
            old_inertial_rate_body - body_to_ned.T @ launch_earth_rate_ned
        )
        nav.accel_body = np.array(
            [
                row["accel_body_x_mps2"],
                row["accel_body_z_mps2"],
                -row["accel_body_y_mps2"],
            ]
        )
        nav.has_accel_body = True
        nav.air_data.valid = True
        nav.air_data.source = (
            m13_native.gnc.AirDataSource.ProfileDensityGroundSpeed
        )
        nav.air_data.mach = row["mach"]
        nav.air_data.altitude_msl_m = row["altitude_m"]
        nav.air_data.density_kg_m3 = row["density_kg_m3"]
        nav.air_data.speed_of_sound_mps = row["sound_speed_m_s"]
        nav.air_data.q_dynamic_pa = row["dynamic_pressure_native"]
        law.compute(nav, None, nav.flight_phase)
        diag = law.diagnostics_snapshot()
        if bool(diag.frg_launch_gate_held):
            continue
        source_tick = int(round(row["time_s"] * 100.0))
        startup_row = startup_by_tick.get(source_tick)

        old_q_pa = row["control_q_native_n_cm2"] * 1.0e4
        expected_regime = (
            4
            if int(round(row["pressure_peak_latched"])) == 1
            else (2 if old_q_pa < 160000.0 else 3)
        )
        modern_pitch = [float(value) for value in diag.frg_active_gains]
        if len(modern_pitch) < 3:
            raise ModernComparisonError(
                "modern same-state diagnostics expose fewer than three gains"
            )
        yaw_axis_sign = (
            -1.0 if int(diag.frg_yaw_command_axis_convention) == 1 else 1.0
        )
        values = {
            "effective_control_pressure_pa": (
                float(diag.frg_effective_qbar_pa),
                old_q_pa,
            ),
            "pressure_regime": (
                float(diag.frg_pressure_regime),
                float(expected_regime),
            ),
            "pressure_peak_latched": (
                float(bool(diag.frg_boost_peak_latched)),
                float(int(round(row["pressure_peak_latched"]))),
            ),
            "pitch_gain_att": (modern_pitch[0], row["pitch_gain_att"]),
            "pitch_gain_rate": (modern_pitch[1], row["pitch_gain_rate"]),
            "pitch_gain_int": (modern_pitch[2], row["pitch_gain_int"]),
            "pitch_guidance_raw_rad": (
                float(diag.frg_control_input_cmd[0]),
                row["pitch_guidance_raw_rad"],
            ),
            "pitch_command_applied_rad": (
                float(diag.frg_pitch_command_applied_rad),
                row["pitch_command_applied_rad"],
            ),
            "pitch_integrand_applied_rad": (
                float(diag.frg_pitch_integrand_applied_rad),
                row["pitch_integrand_applied_rad"],
            ),
            "pitch_rate_feedback_rad_s": (
                float(diag.frg_pitch_rate_feedback_rad_s),
                row["pitch_rate_feedback_rad_s"],
            ),
            "pitch_outer_integrator_rad": (
                float(diag.frg_pitch_outer_integrator_rad),
                row["pitch_outer_integrator_rad"],
            ),
            "pitch_attitude_term_rad": (
                float(diag.frg_pitch_attitude_term_rad),
                row["pitch_attitude_term_rad"],
            ),
            "pitch_rate_term_rad": (
                float(diag.frg_pitch_rate_term_rad),
                row["pitch_rate_term_rad"],
            ),
            "pitch_inner_integrator_term_rad": (
                float(diag.frg_pitch_inner_integrator_term_rad),
                row["pitch_inner_integrator_term_rad"],
            ),
            "pitch_output_pre_rotation_rad": (
                float(diag.frg_pitch_output_pre_rotation_rad),
                row["pitch_output_pre_rotation_rad"],
            ),
            "yaw_gain_att": (
                float(diag.frg_yaw_gain_att), row["yaw_gain_att"]
            ),
            "yaw_gain_rate": (
                float(diag.frg_yaw_gain_rate), row["yaw_gain_rate"]
            ),
            "yaw_gain_int": (
                float(diag.frg_yaw_gain_int), row["yaw_gain_int"]
            ),
            "yaw_guidance_raw_rad": (
                float(diag.frg_control_input_cmd[1]),
                yaw_axis_sign * row["yaw_guidance_raw_rad"],
            ),
            "yaw_command_applied_rad": (
                float(diag.frg_yaw_command_applied_rad),
                yaw_axis_sign * row["yaw_command_applied_rad"],
            ),
            "yaw_integrand_applied_rad": (
                float(diag.frg_yaw_integrand_applied_rad),
                yaw_axis_sign * row["yaw_integrand_applied_rad"],
            ),
            "yaw_rate_feedback_rad_s": (
                float(diag.frg_yaw_rate_feedback_rad_s),
                yaw_axis_sign * row["yaw_rate_feedback_rad_s"],
            ),
            "yaw_lateral_pos_cmd_m": (
                float(diag.frg_lateral_pos_cmd_m),
                row["yaw_lateral_pos_cmd_m"],
            ),
            "yaw_lateral_vel_cmd_mps": (
                float(diag.frg_lateral_vel_cmd_mps),
                row["yaw_lateral_vel_cmd_mps"],
            ),
            "yaw_lateral_pos_measured_m": (
                float(diag.frg_lateral_pos_measured_m),
                row["yaw_lateral_pos_measured_m"],
            ),
            "yaw_lateral_vel_measured_mps": (
                float(diag.frg_lateral_vel_measured_mps),
                row["yaw_lateral_vel_measured_mps"],
            ),
            "yaw_lateral_pos_error_m": (
                float(diag.frg_lateral_pos_error_m),
                row["yaw_lateral_pos_error_m"],
            ),
            "yaw_lateral_vel_error_mps": (
                float(diag.frg_lateral_vel_error_mps),
                row["yaw_lateral_vel_error_mps"],
            ),
            "yaw_lateral_vel_error_weighted_m": (
                float(diag.frg_lateral_vel_error_weighted_m),
                row["yaw_lateral_vel_error_weighted_m"],
            ),
            "yaw_lateral_gain": (
                float(diag.frg_lateral_gain),
                row["yaw_lateral_gain"],
            ),
            "yaw_lateral_limit_g": (
                float(diag.frg_lateral_limit_g),
                row["yaw_lateral_limit_g"],
            ),
            "yaw_lateral_accel_reference_g": (
                float(diag.frg_lateral_accel_cmd_g),
                row["yaw_lateral_accel_reference_g"],
            ),
            "yaw_lateral_feedback_at_guidance_g": (
                float(diag.frg_accel_feedback_yaw_g),
                row["yaw_lateral_feedback_at_guidance_g"],
            ),
            "yaw_outer_integrator_rad": (
                float(diag.frg_yaw_outer_integrator_rad),
                yaw_axis_sign * row["yaw_outer_integrator_rad"],
            ),
            "yaw_attitude_term_rad": (
                float(diag.frg_yaw_attitude_term_rad),
                yaw_axis_sign * row["yaw_attitude_term_rad"],
            ),
            "yaw_rate_term_rad": (
                float(diag.frg_yaw_rate_term_rad),
                yaw_axis_sign * row["yaw_rate_term_rad"],
            ),
            "yaw_inner_integrator_term_rad": (
                float(diag.frg_yaw_inner_integrator_term_rad),
                yaw_axis_sign * row["yaw_inner_integrator_term_rad"],
            ),
            "yaw_output_pre_rotation_rad": (
                float(diag.frg_yaw_output_pre_rotation_rad),
                yaw_axis_sign * row["yaw_output_pre_rotation_rad"],
            ),
            "yaw_command_limit_rad": (
                float(diag.frg_yaw_command_limit_rad),
                row["yaw_command_limit_rad"],
            ),
        }
        if startup_row is not None:
            values["roll_output_pre_rotation_rad"] = (
                float(diag.frg_virtual_fin_cmd[2]),
                math.radians(float(startup_row["roll_command_deg"])),
            )
        evaluated += 1
        for field, (modern_value, legacy_value) in values.items():
            limit = thresholds[field]
            delta = modern_value - legacy_value
            if first_material[field] is None and abs(delta) > limit:
                first_material[field] = {
                    "time_s": row["time_s"],
                    "modern": modern_value,
                    "legacy": legacy_value,
                    "delta": delta,
                }
        if (
            expected_regime != previous_expected_regime
            or int(round(row["time_s"] * 100.0))
            in {50, 51, 52, 583, 1050, 1051, 1815, 1864, 1865, 1866, 2264}
        ):
            selected_samples.append(
                {
                    "time_s": row["time_s"],
                    "legacy_pressure_regime": expected_regime,
                    "modern_pressure_regime": int(diag.frg_pressure_regime),
                    "legacy_control_pressure_pa": old_q_pa,
                    "modern_control_pressure_pa": float(
                        diag.frg_effective_qbar_pa
                    ),
                    "legacy_pitch_gains": [
                        row["pitch_gain_att"],
                        row["pitch_gain_rate"],
                        row["pitch_gain_int"],
                    ],
                    "modern_pitch_gains": modern_pitch[:3],
                    "legacy_yaw_gains": [
                        row["yaw_gain_att"],
                        row["yaw_gain_rate"],
                        row["yaw_gain_int"],
                    ],
                    "modern_yaw_gains": [
                        float(diag.frg_yaw_gain_att),
                        float(diag.frg_yaw_gain_rate),
                        float(diag.frg_yaw_gain_int),
                    ],
                    "law_values": {
                        field: {"modern": pair[0], "legacy": pair[1]}
                        for field, pair in values.items()
                        if field not in {
                            "effective_control_pressure_pa",
                            "pressure_regime",
                            "pressure_peak_latched",
                        }
                    },
                }
            )
        previous_expected_regime = expected_regime

    if evaluated == 0:
        raise ModernComparisonError(
            "legacy same-state gain diagnostic found no active-law rows"
        )
    ranked = sorted(
        (
            {"field": field, **sample}
            for field, sample in first_material.items()
            if sample is not None
        ),
        key=lambda item: (float(item["time_s"]), str(item["field"])),
    )
    return {
        "status": "match" if not ranked else "mismatch",
        "method": "modern FRG law replayed on exact executed Raj states",
        "evaluated_samples": evaluated,
        "source_window_samples": len(rows),
        "thresholds": thresholds,
        "first_material_by_field": first_material,
        "ranked_first_material": ranked,
        "selected_samples": selected_samples,
    }


def full_closed_loop_checkpoint_diagnostics(
    run: RunResponse,
) -> dict[str, Any]:
    """Locate the first *material* post-startup plant divergence.

    The startup diagnostic above uses the dense 0.01 s source window to prove
    command causality.  This companion consumes the reconstructed source's
    full-flight 0.10 s checkpoints and compares invariant or already-mapped
    quantities only.  It deliberately starts after 6 s: the documented
    Gill-vs-RK4 truncation delta is an intentional execution difference under
    FRG-SUPPORT-047, so repeatedly reporting its first microunit at release
    would hide a later, actionable law/plant mismatch.
    """

    traces = list(getattr(run, "gnc_trace", []) or [])
    if not traces:
        return {"status": "unavailable", "reason": "modern_gnc_trace_empty"}
    legacy = _load_json(LEGACY_CLOSED_LOOP_TRACE)
    summary = legacy.get("trace_summary")
    if not isinstance(summary, dict):
        raise ModernComparisonError("legacy trace has no trace_summary")
    old_rows = summary.get("comparison_samples")
    if not isinstance(old_rows, list) or not old_rows:
        raise ModernComparisonError("legacy trace has no comparison_samples")
    old_plant_rows = summary.get("plant_comparison_samples")
    if not isinstance(old_plant_rows, list) or not old_plant_rows:
        return {
            "status": "unavailable",
            "reason": "legacy_trace_predates_command_plant_clock_split",
        }
    old_previous_rows = summary.get("previous_comparison_samples")
    if not isinstance(old_previous_rows, list) or not old_previous_rows:
        return {
            "status": "unavailable",
            "reason": "legacy_trace_predates_previous_producer_clock_split",
        }

    def centisecond(value: float) -> int:
        return int(round(float(value) * 100.0))

    modern_by_input_tick = {
        centisecond(float(getattr(row, "gnc_input_time_s", row.t))): row
        for row in traces
    }
    modern_history_by_tick = {
        centisecond(float(row.t)): row
        for row in list(getattr(run, "history", []) or [])
    }
    if not modern_history_by_tick:
        return {"status": "unavailable", "reason": "modern_history_empty"}
    old_plant_by_tick = {
        centisecond(float(row["time_s"])): row
        for row in old_plant_rows
        if isinstance(row, dict)
    }
    old_previous_by_tick = {
        centisecond(float(row["time_s"])): row
        for row in old_previous_rows
        if isinstance(row, dict)
    }
    thresholds = {
        "mass_kg": 0.01,
        "thrust_n": 1.0,
        "pitch_inertia_kg_m2": 0.01,
        "speed_mps": 0.10,
        "altitude_m": 0.10,
        "pitch_attitude_deg": 0.05,
        "pitch_rate_feedback_rad_s": 0.005,
        "dynamic_pressure_pa": 50.0,
        "alpha_deg": 0.05,
        "pitch_output_pre_rotation_rad": 0.005,
        "pitch_accel_feedback_g": 0.01,
        "actual_fin_max_delta_deg": 0.10,
        "cm_static": 0.01,
        "cm_control": 0.01,
        "cm_damping": 0.01,
        "pitch_moment_nm": 5.0,
    }
    first_material: dict[str, dict[str, Any] | None] = {
        field: None for field in thresholds
    }
    aligned = 0
    checkpoint_times = {
        6.10,
        10.10,
        20.10,
        23.60,
        45.10,
        72.10,
        100.10,
        200.10,
        315.10,
        344.10,
        350.10,
        400.10,
        429.10,
    }
    checkpoint_times.update(
        23.10 + float(offset) for offset in range(25)
    )
    checkpoint_ticks = {centisecond(value) for value in checkpoint_times}
    checkpoints: list[dict[str, Any]] = []
    for old in old_rows:
        if not isinstance(old, dict):
            continue
        time_s = float(old["time_s"])
        if time_s < 6.0:
            continue
        tick = centisecond(time_s)
        trace = modern_by_input_tick.get(tick)
        modern_plant = (
            None
            if trace is None
            else modern_history_by_tick.get(
                centisecond(float(trace.t))
            )
        )
        old_plant = old_plant_by_tick.get(tick + 1)
        old_previous = old_previous_by_tick.get(tick - 1)
        if (
            trace is None
            or modern_plant is None
            or old_plant is None
            or old_previous is None
        ):
            continue
        frg = getattr(trace.guidance, "frg_reference", None)
        if frg is None:
            continue
        aligned += 1
        modern_speed = math.sqrt(
            sum(float(value) ** 2 for value in trace.nav.vel_ned)
        )
        legacy_speed = math.sqrt(
            float(old["velocity_x_mps"]) ** 2
            + float(old["velocity_y_mps"]) ** 2
            + float(old["velocity_z_mps"]) ** 2
        )
        modern_fins_deg = [
            math.degrees(float(value))
            for value in trace.nav.actuator_positions
        ]
        # The actual-fin telemetry in the archived Raj comparison row is
        # already stamped at the same endpoint time as the modern nav
        # actuator readout.  ``old_plant`` is intentionally one centisecond
        # later for producer/plant boundary fields; using it here compares
        # modern t against Raj t+dt and creates a false actuator divergence at
        # stage transitions.
        legacy_fins_deg = [
            float(old[f"fin_actual_{index}_deg"])
            for index in range(1, 5)
        ]
        actual_fin_max_delta_deg = max(
            abs(modern - source)
            for modern, source in zip(modern_fins_deg, legacy_fins_deg)
        )
        values = {
            "mass_kg": (
                float(trace.nav.mass),
                float(old["mass_kg"]),
            ),
            # `trace.nav` is the state consumed by the GNC law at `time_s`.
            # After J-SIM-SNAPSHOT-ENDPOINT-AUTHORITY it is no longer the
            # previous k1 producer cache, so thrust must compare to the
            # current legacy law/consumed row, not to `time_s - dt`.
            "thrust_n": (
                float(trace.nav.thrust),
                float(old["thrust_n"]),
            ),
            "pitch_inertia_kg_m2": (
                float(modern_plant.pitch_inertia_kg_m2),
                float(old_plant["pitch_inertia_kg_m2"]),
            ),
            "speed_mps": (modern_speed, legacy_speed),
            "altitude_m": (
                float(trace.nav.alt),
                float(old["altitude_m"]),
            ),
            "pitch_attitude_deg": (
                math.degrees(float(frg.pitch_measured_rad)),
                float(old["pitch_deg"]),
            ),
            "pitch_rate_feedback_rad_s": (
                float(frg.pitch_rate_feedback_rad_s),
                float(old["pitch_rate_feedback_rad_s"]),
            ),
            "dynamic_pressure_pa": (
                float(trace.actual.dynamic_pressure),
                float(old_plant["dynamic_pressure_native"]),
            ),
            "alpha_deg": (
                math.degrees(float(trace.actual.alpha)),
                float(old_plant["alpha_deg"]),
            ),
            "pitch_output_pre_rotation_rad": (
                float(frg.pitch_output_pre_rotation_rad),
                float(old["pitch_output_pre_rotation_rad"]),
            ),
            "pitch_accel_feedback_g": (
                float(frg.accel_feedback_pitch_g),
                float(old_previous["pitch_accel_feedback_g"]),
            ),
            # This channel is already an absolute difference, so its source
            # comparison baseline is exactly zero.
            "actual_fin_max_delta_deg": (
                actual_fin_max_delta_deg,
                0.0,
            ),
            "cm_static": (
                float(trace.actual.CM_static),
                float(old_plant["cm_static"]),
            ),
            "cm_control": (
                float(trace.actual.CM_control),
                float(old_plant["cm_control"]),
            ),
            "cm_damping": (
                float(trace.actual.CM_damping),
                float(old_plant["cm_pitch_damping"]),
            ),
            "pitch_moment_nm": (
                float(trace.actual.moments_body[1]),
                float(old_plant["pitch_effective_aero_moment_nm"]),
            ),
        }
        for field, limit in thresholds.items():
            if first_material[field] is not None:
                continue
            modern, source = values[field]
            delta = modern - source
            if abs(delta) > limit:
                first_material[field] = {
                    "time_s": time_s,
                    "modern": modern,
                    "legacy": source,
                    "delta": delta,
                    "threshold": limit,
                    "legacy_phase": int(old["phase"]),
                    "modern_phase": int(frg.phase),
                }
        if tick in checkpoint_ticks:
            checkpoints.append(
                {
                    "time_s": time_s,
                    "legacy_phase": int(old["phase"]),
                    "modern_phase": int(frg.phase),
                    "deltas": {
                        field: modern - source
                        for field, (modern, source) in values.items()
                    },
                }
            )

    ranked = sorted(
        (
            {"field": field, **sample}
            for field, sample in first_material.items()
            if sample is not None
        ),
        key=lambda item: (float(item["time_s"]), str(item["field"])),
    )
    return {
        "status": "evaluated" if aligned else "unavailable",
        "reason": None if aligned else "no_exact_full_flight_clock_alignment",
        "clock_contract": "legacy time_s == modern gnc_input_time_s",
        "intentional_difference_budget_boundary_s": 6.0,
        "aligned_samples": aligned,
        "material_thresholds": thresholds,
        "first_material_by_field": first_material,
        "ranked_first_material": ranked,
        "checkpoints": checkpoints,
    }


def legacy_same_state_aero_diagnostics() -> dict[str, Any]:
    """Evaluate the production aero model on Raj's executed boundary state.

    A free-running old/new comparison cannot distinguish a constitutive-model
    error from the same model receiving already-diverged states.  This replay
    holds Raj's air-relative body velocity, inertial body rates, atmosphere,
    live fin positions, motor state and CG offset fixed.  Only the aerodynamic
    implementation changes.  It is therefore the source-derived gate for the
    signed Cnd/Cmd contract; terminal miss distance is deliberately absent.
    """

    legacy = _load_json(LEGACY_CLOSED_LOOP_TRACE)
    summary = legacy.get("trace_summary")
    if not isinstance(summary, dict):
        raise ModernComparisonError("legacy trace has no trace_summary")
    rows = summary.get("comparison_samples")
    if not isinstance(rows, list) or not rows:
        raise ModernComparisonError("legacy trace has no comparison_samples")

    required = {
        "time_s",
        "separation_flag",
        "dynamic_pressure_native",
        "density_kg_m3",
        "sound_speed_m_s",
        "dynamic_viscosity_pa_s",
        "air_velocity_old_x_mps",
        "air_velocity_old_y_mps",
        "air_velocity_old_z_mps",
        "motor_on",
        "roll_rate_rad_s",
        "yaw_rate_rad_s",
        "pitch_rate_rad_s",
        "pitch_aero_reference_arm_m",
        "aero_force_x_n",
        "aero_force_y_n",
        "cm_static",
        "cm_control",
        "cm_pitch_damping",
        "cm_total",
        "cn_static",
        "cn_control",
        "cn_pitch_damping",
        "cn_total",
        "pitch_aero_reference_transfer_cm",
        "pitch_effective_aero_moment_nm",
        "aero_force_z_n",
        "yaw_effective_aero_moment_nm",
        "aero_moment_x_nm",
        *(f"fin_actual_{index}_deg" for index in range(1, 5)),
    }
    first = rows[0]
    if not isinstance(first, dict):
        raise ModernComparisonError("legacy comparison sample is not an object")
    missing = sorted(required - set(first))
    if missing:
        return {
            "status": "unavailable",
            "reason": "legacy_trace_predates_complete_aero_boundary_capture",
            "missing_fields": missing,
        }

    preset = preset_mod.get_preset(ROCKET_ID)
    catalog_root = ROOT / "web/public/data/rocket_models" / ROCKET_ID
    stage_models: list[tuple[Any, Any]] = []
    for stage_index, stage in enumerate(preset.stages):
        stage_contract = preset_mod._stage_aero_preset(preset, stage_index)
        stage_yaml = (
            catalog_root / "stages" / str(stage.name) / "rocket_properties.yaml"
        )
        model, _report = preset_mod._make_aero(
            stage_contract,
            catalog_yaml_path=stage_yaml,
        )
        stage_models.append((stage_contract, model))

    thresholds = {
        "axial_force_body_n": 2.0e-2,
        "pitch_normal_force_body_n": 2.0e-2,
        "pitch_cn_total_body": 2.0e-6,
        "pitch_cn_static_body": 1.0e-6,
        "pitch_cn_control_body": 1.0e-6,
        "pitch_cn_damping_body": 1.0e-6,
        "cm_static": 1.0e-6,
        "cm_control": 1.0e-6,
        "cm_damping": 1.0e-6,
        "cm_reference_transfer": 1.0e-6,
        "cm_total": 2.0e-6,
        "pitch_effective_moment_nm": 2.0e-2,
        "yaw_side_force_body_n": 2.0e-2,
        "yaw_effective_moment_nm": 2.0e-2,
        "roll_effective_moment_nm": 2.0e-2,
    }
    channels: dict[str, list[dict[str, float]]] = {
        field: [] for field in thresholds
    }
    checkpoint_ticks = {
        int(round(value * 100.0))
        for value in (0.59, 6.09, 13.69, 23.09, 23.59, 24.09, 44.09)
    }
    checkpoints: list[dict[str, Any]] = []

    for old in rows:
        if not isinstance(old, dict):
            continue
        time_s = float(old["time_s"])
        if time_s < 0.5:
            continue
        separated = float(old["separation_flag"]) > 0.5
        stage_index = 1 if separated and len(stage_models) > 1 else 0
        stage_contract, model = stage_models[stage_index]

        # Archived Raj axes are forward/up/right.  The canonical simulator is
        # forward/right/down, so vectors map [x,y,z] -> [x,z,-y].  This is the
        # same right-handed reflection proved from AERO.CPP::cy/cz/cm/cln.
        velocity_frd = np.asarray(
            [
                float(old["air_velocity_old_x_mps"]),
                float(old["air_velocity_old_z_mps"]),
                -float(old["air_velocity_old_y_mps"]),
            ],
            dtype=float,
        )
        omega_frd = np.asarray(
            [
                float(old["roll_rate_rad_s"]),
                float(old["pitch_rate_rad_s"]),
                -float(old["yaw_rate_rad_s"]),
            ],
            dtype=float,
        )
        actual_fins_rad = [
            math.radians(float(old[f"fin_actual_{index}_deg"]))
            for index in range(1, 5)
        ]
        cg_position: float | None = None
        if stage_contract.moment_reference_semantics == "fixed_reference_station":
            reference_point = stage_contract.moment_reference_point_m
            if reference_point is None:
                raise ModernComparisonError(
                    "fixed-reference aero stage has no reference point"
                )
            cg_position = float(reference_point) - float(
                old["pitch_aero_reference_arm_m"]
            )

        shadow = model.compute_state(
            velocity_ned=velocity_frd,
            angular_velocity_body=omega_frd,
            quaternion=np.asarray([1.0, 0.0, 0.0, 0.0], dtype=float),
            q_dyn=float(old["dynamic_pressure_native"]),
            rho=float(old["density_kg_m3"]),
            control_input=actual_fins_rad,
            motor_on=float(old["motor_on"]) > 0.5,
            sound_speed=float(old["sound_speed_m_s"]),
            dynamic_viscosity=float(old["dynamic_viscosity_pa_s"]),
            cg_position=cg_position,
            coordinate_frame_angular_velocity_ned=np.zeros(3, dtype=float),
        )
        static_shadow = model.compute_state(
            velocity_ned=velocity_frd,
            angular_velocity_body=np.zeros(3, dtype=float),
            quaternion=np.asarray([1.0, 0.0, 0.0, 0.0], dtype=float),
            q_dyn=float(old["dynamic_pressure_native"]),
            rho=float(old["density_kg_m3"]),
            control_input=[0.0, 0.0, 0.0, 0.0],
            motor_on=float(old["motor_on"]) > 0.5,
            sound_speed=float(old["sound_speed_m_s"]),
            dynamic_viscosity=float(old["dynamic_viscosity_pa_s"]),
            cg_position=cg_position,
            coordinate_frame_angular_velocity_ned=np.zeros(3, dtype=float),
        )
        legacy_total_cm = float(old["cm_total"]) + float(
            old["pitch_aero_reference_transfer_cm"]
        )
        values = {
            "axial_force_body_n": (
                float(old["aero_force_x_n"]),
                float(shadow.forces[0]),
            ),
            "pitch_normal_force_body_n": (
                -float(old["aero_force_y_n"]),
                float(shadow.forces[2]),
            ),
            "pitch_cn_total_body": (
                -float(old["cn_total"]),
                float(shadow.CN),
            ),
            "pitch_cn_static_body": (
                -float(old["cn_static"]),
                float(static_shadow.CN),
            ),
            "pitch_cn_control_body": (
                -float(old["cn_control"]),
                float(shadow.CN_control),
            ),
            "pitch_cn_damping_body": (
                -float(old["cn_pitch_damping"]),
                float(shadow.CN - static_shadow.CN - shadow.CN_control),
            ),
            "cm_static": (float(old["cm_static"]), float(shadow.CM_static)),
            "cm_control": (float(old["cm_control"]), float(shadow.CM_control)),
            "cm_damping": (
                float(old["cm_pitch_damping"]),
                float(shadow.CM_damping),
            ),
            "cm_reference_transfer": (
                float(old["pitch_aero_reference_transfer_cm"]),
                float(shadow.CM_reference_transfer),
            ),
            "cm_total": (legacy_total_cm, float(shadow.CM)),
            "pitch_effective_moment_nm": (
                float(old["pitch_effective_aero_moment_nm"]),
                float(shadow.moments[1]),
            ),
            "yaw_side_force_body_n": (
                float(old["aero_force_z_n"]),
                float(shadow.forces[1]),
            ),
            "yaw_effective_moment_nm": (
                float(old["yaw_effective_aero_moment_nm"]),
                float(shadow.moments[2]),
            ),
            "roll_effective_moment_nm": (
                float(old["aero_moment_x_nm"]),
                float(shadow.moments[0]),
            ),
        }
        sample_deltas: dict[str, float] = {}
        for field, (legacy_value, modern_value) in values.items():
            delta = modern_value - legacy_value
            channels[field].append(
                {
                    "time_s": time_s,
                    "legacy": legacy_value,
                    "modern_same_state": modern_value,
                    "delta": delta,
                }
            )
            sample_deltas[field] = delta
        if int(round(time_s * 100.0)) in checkpoint_ticks:
            checkpoints.append(
                {
                    "time_s": time_s,
                    "stage_index": stage_index,
                    "deltas": sample_deltas,
                }
            )

    rendered: dict[str, Any] = {}
    for field, samples in channels.items():
        if not samples:
            raise ModernComparisonError(
                f"same-state aero replay produced no samples for {field}"
            )
        threshold = thresholds[field]
        first_material = next(
            (sample for sample in samples if abs(sample["delta"]) > threshold),
            None,
        )
        maximum = max(samples, key=lambda sample: abs(sample["delta"]))
        rendered[field] = {
            "material_threshold": threshold,
            "first_material": first_material,
            "max_abs": abs(maximum["delta"]),
            "max_abs_sample": maximum,
        }

    signed_control_closed = rendered["cm_control"]["first_material"] is None
    axial_force_closed = (
        rendered["axial_force_body_n"]["first_material"] is None
    )
    normal_force_closed = (
        rendered["pitch_normal_force_body_n"]["first_material"] is None
    )
    effective_moment_closed = (
        rendered["pitch_effective_moment_nm"]["first_material"] is None
    )
    yaw_force_closed = (
        rendered["yaw_side_force_body_n"]["first_material"] is None
    )
    yaw_moment_closed = (
        rendered["yaw_effective_moment_nm"]["first_material"] is None
    )
    roll_moment_closed = (
        rendered["roll_effective_moment_nm"]["first_material"] is None
    )
    return {
        "status": "pass"
        if (
            signed_control_closed
            and axial_force_closed
            and normal_force_closed
            and effective_moment_closed
            and yaw_force_closed
            and yaw_moment_closed
            and roll_moment_closed
        )
        else "fail",
        "method": "production_aero_on_complete_executed_legacy_boundary_state",
        "axis_map": "legacy_forward_up_right_to_modern_forward_right_down",
        "evaluated_samples": len(channels["cm_total"]),
        "signed_control_table_contract_closed": signed_control_closed,
        "axial_force_contract_closed": axial_force_closed,
        "normal_force_axis_contract_closed": normal_force_closed,
        "effective_pitch_moment_contract_closed": effective_moment_closed,
        "yaw_side_force_contract_closed": yaw_force_closed,
        "effective_yaw_moment_contract_closed": yaw_moment_closed,
        "effective_roll_moment_contract_closed": roll_moment_closed,
        "channels": rendered,
        "checkpoints": checkpoints,
    }


def build_candidate(
    *,
    request: RunRequest,
    run: RunResponse,
    terminal: dict[str, Any],
    reference: dict[str, Any],
    pitch_offset_deg: float,
    bearing_offset_deg: float,
    dt_s: float,
    wall_time_s: float,
) -> dict[str, Any]:
    return {
        "schema_version": 1,
        "candidate_id": "frg_modern_fused_reserve_bl5t1_v1",
        "reference_id": reference["reference_id"],
        "case_identity": dict(reference["case_identity"]),
        "execution": {
            "rocket_id": ROCKET_ID,
            "case_id": CASE_ID,
            "gnc_mode": "fused_reserve",
            "public_run_path": "POST /api/runs",
            "run_purpose": run.run_snapshot.run_purpose,
            "flight_workflow_eligible": (
                run.run_snapshot.flight_workflow_eligible
            ),
            "termination_contract": comparison_termination_contract(run),
            "dt_s": dt_s,
            "pitch_table_offset_deg": pitch_offset_deg,
            "bearing_table_offset_deg": bearing_offset_deg,
            "wall_time_s": wall_time_s,
            "run_steps": int(run.steps),
            "run_request_sha256": run.run_snapshot.request_hash,
        },
        "result": {
            "simulated_impact_time_s": float(terminal["time_s"]),
            "terminal_position_m": terminal_position_in_reference_axes(
                terminal, reference
            ),
            "target_position_m": list(
                reference["reference_result"]["target_position_m"]
            ),
            "terminal_error_3d_m": float(terminal["miss_m"]),
            "impact_measurement": terminal["event"],
        },
        "modern_terminal_event": terminal,
        "flight_diagnostics": flight_diagnostics(run),
        "early_closed_loop_causal_diagnostics": (
            early_closed_loop_causal_diagnostics(
                run,
                launch_latitude_deg=float(request.launch_latitude_deg),
            )
        ),
        "full_closed_loop_checkpoint_diagnostics": (
            full_closed_loop_checkpoint_diagnostics(run)
        ),
        "legacy_same_state_aero_diagnostics": (
            legacy_same_state_aero_diagnostics()
        ),
        "legacy_same_state_gain_diagnostics": (
            legacy_same_state_gain_diagnostics(request)
        ),
        "coordinate_mapping": {
            "downrange": "legacy target firing-plane radial axis",
            "crossrange": "legacy target third axis",
            "vertical": "zero at the shared target-altitude shell",
        },
    }


def run_comparison(
    *,
    pitch_offset_deg: float,
    bearing_offset_deg: float,
    dt_s: float,
    duration_s: float,
    history_min_dt_s: float,
    endpoint: Callable[[RunRequest], RunResponse] | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    reference = comparator.load_json(comparator.DEFAULT_REFERENCE)
    request, context, _reference_case = build_run_request(
        pitch_offset_deg=pitch_offset_deg,
        bearing_offset_deg=bearing_offset_deg,
        dt_s=dt_s,
        duration_s=duration_s,
        history_min_dt_s=history_min_dt_s,
    )
    request = _with_replacement_reference_termination(request, context)
    execute = endpoint or _public_run_endpoint()
    started = time.monotonic()
    run = execute(request)
    wall_time_s = time.monotonic() - started
    try:
        terminal = rt._target_altitude_crossing(run, context)
    except rt.ReferenceTrajectoryInvalid as exc:
        diagnostics = flight_diagnostics(run)
        candidate = {
            "schema_version": 1,
            "candidate_id": "frg_modern_fused_reserve_bl5t1_v1",
            "reference_id": reference["reference_id"],
            "case_identity": dict(reference["case_identity"]),
            "execution": {
                "rocket_id": ROCKET_ID,
                "case_id": CASE_ID,
                "gnc_mode": "fused_reserve",
                "public_run_path": "POST /api/runs",
                "run_purpose": run.run_snapshot.run_purpose,
                "flight_workflow_eligible": (
                    run.run_snapshot.flight_workflow_eligible
                ),
                "termination_contract": comparison_termination_contract(run),
                "dt_s": dt_s,
                "wall_time_s": wall_time_s,
                "run_steps": int(run.steps),
                "run_request_sha256": run.run_snapshot.request_hash,
            },
            "comparison_status": "not_evaluable",
            "comparison_reason": str(exc),
            "flight_diagnostics": diagnostics,
            "early_closed_loop_causal_diagnostics": (
                early_closed_loop_causal_diagnostics(
                    run,
                    launch_latitude_deg=float(request.launch_latitude_deg),
                )
            ),
            "full_closed_loop_checkpoint_diagnostics": (
                full_closed_loop_checkpoint_diagnostics(run)
            ),
            "legacy_same_state_aero_diagnostics": (
                legacy_same_state_aero_diagnostics()
            ),
            "legacy_same_state_gain_diagnostics": (
                legacy_same_state_gain_diagnostics(request)
            ),
        }
        report = {
            "schema_version": 1,
            "status": "fail",
            "reason": "target_altitude_crossing_unavailable",
            "message": str(exc),
            "candidate_id": candidate["candidate_id"],
            "run_request_sha256": candidate["execution"][
                "run_request_sha256"
            ],
            "flight_diagnostics": diagnostics,
        }
        return candidate, report
    candidate = build_candidate(
        request=request,
        run=run,
        terminal=terminal,
        reference=reference,
        pitch_offset_deg=pitch_offset_deg,
        bearing_offset_deg=bearing_offset_deg,
        dt_s=dt_s,
        wall_time_s=wall_time_s,
    )
    report = comparator.compare(candidate, reference)
    report["candidate_id"] = candidate["candidate_id"]
    report["run_request_sha256"] = candidate["execution"]["run_request_sha256"]
    return candidate, report


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pitch-offset-deg", type=float, default=0.0)
    parser.add_argument("--bearing-offset-deg", type=float, default=0.0)
    parser.add_argument("--dt-s", type=float, default=0.01)
    parser.add_argument("--duration-s", type=float, default=500.0)
    parser.add_argument("--history-min-dt-s", type=float, default=0.05)
    parser.add_argument("--candidate-out", type=Path, default=DEFAULT_CANDIDATE)
    parser.add_argument("--report-out", type=Path, default=DEFAULT_REPORT)
    args = parser.parse_args(argv)
    try:
        candidate, report = run_comparison(
            pitch_offset_deg=args.pitch_offset_deg,
            bearing_offset_deg=args.bearing_offset_deg,
            dt_s=args.dt_s,
            duration_s=args.duration_s,
            history_min_dt_s=args.history_min_dt_s,
        )
        _write_json(args.candidate_out, candidate)
        _write_json(args.report_out, report)
    except (OSError, KeyError, TypeError, ValueError) as exc:
        print(f"FRG modern replacement comparison: FAIL: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0 if report["status"] == "pass" else 1


if __name__ == "__main__":
    raise SystemExit(main())
