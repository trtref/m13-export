#!/usr/bin/env python3
"""Tune the three gains declared by the recovered old stage-6 controller lane."""

from __future__ import annotations

import argparse
import json
import math
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

import run_frg_synthetic_legacy_chain as chain


ROOT = Path(__file__).resolve().parents[1]
PILOT_SHA256 = "95c08c6ec6710d1edc22b7b28c645a8a07d1288795c83c17edb16b868a4a1d3e"
OLD_GAIN_NAMES = ("K_w_pitch", "K_i_integ_acc", "K_p_integ_acc")
OLD_GAIN_MINIMUM = 1.0e-5
OLD_GAIN_MAXIMUM = 10.0
OLD_INITIAL_ACTION = (3.5, 3.5, 3.5)
OLD_STAGE = 6
OLD_CHANNEL = 2
COARSE_VALUES = (1.0e-5, 0.1, 0.5, 1.0, 2.0, 3.5, 5.0, 7.5, 10.0)
REFINEMENT_RATIOS = (0.25, 0.10, 0.05, 0.02, 0.01, 0.005, 0.002, 0.001)
OLD_ANGLE_OFFSET_MINIMUM_DEG = -1.0
OLD_ANGLE_OFFSET_MAXIMUM_DEG = 1.0
ANGLE_DERIVATIVE_STEP_DEG = 0.001
ANGLE_MAXIMUM_UPDATE_DEG = 0.25
ANGLE_LINE_SEARCH_SCALES = (1.0, 0.5, 0.25, 0.1)
ANGLE_MAXIMUM_ITERATIONS = 6
ANGLE_LOCAL_GRID_STEPS_DEG = (0.02, 0.01, 0.005, 0.002, 0.001, 0.0005, 0.0002, 0.0001)
AIMPOINT_BIAS_LIMIT_M = 100.0
AIMPOINT_DERIVATIVE_STEP_M = 1.0
AIMPOINT_MAXIMUM_UPDATE_M = 25.0
AIMPOINT_LINE_SEARCH_SCALES = (1.0, 0.5, 0.25, 1.5)
AIMPOINT_MAXIMUM_ITERATIONS = 6
JOINT_AIMING_STEPS_DEG = (0.001, 0.0005, 0.0002, 0.0001, 0.00005)
JOINT_AIMPOINT_STEPS_M = (1.0, 0.5, 0.25, 0.1, 0.05)
REFERENCE_ACCURACY_THRESHOLD_M = 1.0
ENGINEERING_REFERENCE_ADOPTION_THRESHOLD_M = 3.0
PROVENANCE_SOURCES = {
    "gain_application": (
        Path(
            "/home/yoga/FULL/sim/hgv/hgv/R2000_Rl/R2000_Rl/"
            "simulator_2 - mex - Copy/RDL_MainMex_v01.CPP"
        ),
        "47c669d91bf3e5e2ff519bc33e5e8cb7784daa6c4c23a88037022c4e5355f8fa",
    ),
    "action_dimension_and_bounds": (
        Path(
            "/home/yoga/FULL/sim/hgv/hgv/R2000_Rl/R2000_Rl/"
            "simulator_2 - mex - Copy/RL_R2000_main_v02.m"
        ),
        "7eec0c6b4219ffa66967aefe8a82b106f653cdda4626dff8a79c10beb6345199",
    ),
    "initial_action": (
        Path(
            "/home/yoga/FULL/sim/hgv/hgv/R2000_Rl/R2000_Rl/"
            "simulator_2 - mex - Copy/Sim_mex_step_v03.m"
        ),
        "a0fb91e9c993e32343c34510bac435d839e6a6048282d9958305c453a31e33d6",
    ),
    "stage_channel_selection": (
        Path(
            "/home/yoga/FULL/sim/hgv/hgv/R2000_Rl/R2000_Rl/"
            "simulator_2 - mex - Copy/Sim_mex_step_v06.m"
        ),
        "0cb799b22ba835cce22d54c01962356c40fa40644691273456983c8e417c4193",
    ),
}


def clamp_old_gain(value: float) -> float:
    return min(OLD_GAIN_MAXIMUM, max(OLD_GAIN_MINIMUM, value))


def patch_pilot_old_gain_channel(text: str) -> tuple[str, dict[str, Any]]:
    declaration_anchor = '#include "qCond_V4.H"'
    declaration = (
        declaration_anchor
        + "\n\nextern int pid_tune, tune_stg, chnl, ng;"
        + "\nextern double* gains;"
    )
    declaration_index = text.find(declaration_anchor)
    if declaration_index < 0:
        raise chain.SyntheticChainError("old gain-channel declaration anchor is missing")
    text = (
        text[:declaration_index]
        + declaration
        + text[declaration_index + len(declaration_anchor):]
    )
    function_start = text.find("void PilotGain(void)")
    marker = "// ------------------------End of PilotGain"
    function_end = text.find(marker, function_start)
    if function_start < 0 or function_end < 0:
        raise chain.SyntheticChainError("cannot isolate the active PilotGain function")
    body = text[function_start:function_end]
    closing = body.rfind("\n}")
    if closing < 0:
        raise chain.SyntheticChainError("cannot locate the active PilotGain closing brace")
    old_channel = """

   // Recovered old stage-6/channel-2 action semantics (RDL_MainMex_v01.CPP).
   if (pid_tune == 1 && s_s == tune_stg && chnl == 2)
   {
      if (gains == nullptr || ng < 3)
      {
         fprintf(stderr, "FRG_OLD_GAIN_CHANNEL_INVALID ng=%d\\n", ng);
         abort();
      }
      K_w_pitch = gains[0] / q;
      K_i_integ_acc = gains[1] / q;
      K_p_integ_acc = gains[2] / q;
      K_w_yaw = K_w_pitch;
   }
"""
    body = body[:closing] + old_channel + body[closing:]
    text = text[:function_start] + body + text[function_end:]
    return text, {
        "patch_id": "recovered_old_stage6_channel2_gain_application",
        "stage": OLD_STAGE,
        "channel": OLD_CHANNEL,
        "gain_order": list(OLD_GAIN_NAMES),
        "formula": ["gain[0]/q", "gain[1]/q", "gain[2]/q"],
    }


def apply_pilot_patch(work: Path) -> dict[str, Any]:
    path = work / "PILOT.CPP"
    actual = chain.sha256(path)
    if actual != PILOT_SHA256:
        raise chain.SyntheticChainError(
            f"PILOT.CPP source drift: expected {PILOT_SHA256}, found {actual}"
        )
    patched, record = patch_pilot_old_gain_channel(path.read_text(encoding="utf-8"))
    path.write_text(patched, encoding="utf-8")
    return {
        **record,
        "original_sha256": actual,
        "patched_sha256": chain.sha256(path),
    }


def patch_old_aiming_correction(text: str) -> tuple[str, dict[str, Any]]:
    declaration_anchor = '#include "M273NH.H"'
    declaration = (
        declaration_anchor
        + "\n\nextern double legacy_aiming_offset_deg;"
        + "\nextern double legacy_launch_elevation_offset_deg;"
        + "\nextern double legacy_aimpoint_bias_m[3];"
        + "\nextern double legacy_true_target_m[3];"
        + "\nextern bool legacy_true_target_valid;"
        + "\nextern int pid_tune;"
    )
    declaration_index = text.find(declaration_anchor)
    if declaration_index < 0:
        raise chain.SyntheticChainError("old aiming-correction declaration anchor is missing")
    text = (
        text[:declaration_index]
        + declaration
        + text[declaration_index + len(declaration_anchor):]
    )
    choice5_start = text.find("else if(nchoice==5)")
    application_anchor = "if (rocket == 1)\tTeta_launch = Teta_launch_roket * d2r;"
    application_index = text.find(application_anchor, choice5_start)
    if choice5_start < 0 or application_index < 0:
        raise chain.SyntheticChainError("old choice-5 aiming-correction anchor is missing")
    application_end = application_index + len(application_anchor)
    application = (
        application_anchor
        + "\n            // Residual calibration of the existing old-system aiming parameter."
        + "\n            Aiming_Angle += legacy_aiming_offset_deg * d2r;"
        + "\n            Teta_launch += legacy_launch_elevation_offset_deg * d2r;"
    )
    text = text[:application_index] + application + text[application_end:]
    target_anchor = "Xtrgt=rtf[0];\tYtrgt=rtf[1];\tZtrgt=rtf[2];"
    target_index = text.find(target_anchor)
    if target_index < 0:
        raise chain.SyntheticChainError("old target-initialization anchor is missing")
    target_end = target_index + len(target_anchor)
    target_application = (
        target_anchor
        + "\n        if (pid_tune == 1 && nchoice == 5)"
        + "\n        {"
        + "\n            legacy_true_target_m[0] = Xtrgt;"
        + "\n            legacy_true_target_m[1] = Ytrgt;"
        + "\n            legacy_true_target_m[2] = Ztrgt;"
        + "\n            legacy_true_target_valid = true;"
        + "\n            Xtrgt += legacy_aimpoint_bias_m[0];"
        + "\n            Ytrgt += legacy_aimpoint_bias_m[1];"
        + "\n            Ztrgt += legacy_aimpoint_bias_m[2];"
        + "\n            rtf[0] = Xtrgt;"
        + "\n            rtf[1] = Ytrgt;"
        + "\n            rtf[2] = Ztrgt;"
        + "\n        }"
    )
    text = text[:target_index] + target_application + text[target_end:]
    return text, {
        "patch_id": "existing_old_aiming_angle_residual_calibration",
        "parameters": ["Aiming_Angle", "Teta_launch"],
        "application": [
            "Aiming_Angle += aiming_offset_deg * d2r",
            "Teta_launch += launch_elevation_offset_deg * d2r",
            "Xtrgt/Ytrgt/Ztrgt += aimpoint_bias_m",
        ],
        "minimum_deg": OLD_ANGLE_OFFSET_MINIMUM_DEG,
        "maximum_deg": OLD_ANGLE_OFFSET_MAXIMUM_DEG,
    }


def apply_aiming_patch(work: Path) -> dict[str, Any]:
    path = work / "M273N.CPP"
    original_hash = chain.sha256(path)
    patched, record = patch_old_aiming_correction(path.read_text(encoding="utf-8"))
    path.write_text(patched, encoding="utf-8")
    return {
        **record,
        "original_sha256": original_hash,
        "patched_sha256": chain.sha256(path),
    }


def patch_old_impact_measurement(text: str) -> tuple[str, dict[str, Any]]:
    declaration_anchor = '#include "guidance.h"'
    declarations = (
        declaration_anchor
        + "\nextern double legacy_interpolated_impact_m[3];"
        + "\nextern double legacy_interpolated_impact_time_s;"
        + "\nextern bool legacy_interpolated_impact_valid;"
    )
    if text.count(declaration_anchor) != 1:
        raise chain.SyntheticChainError("old impact declaration anchor is not unique")
    text = text.replace(declaration_anchor, declarations, 1)
    function_anchor = "   double magq, /*xer, zer,*/ magr, dt;\n   trmf();"
    state = (
        "   double magq, /*xer, zer,*/ magr, dt;"
        "\n   static bool legacy_previous_impact_sample_valid = false;"
        "\n   static double legacy_previous_hm_m = 0.0;"
        "\n   static double legacy_previous_rmf_m[3] = {0.0, 0.0, 0.0};"
        "\n   static double legacy_previous_time_s = 0.0;"
        "\n   trmf();"
        "\n   if (legacy_previous_impact_sample_valid && t <= legacy_previous_time_s)"
        "\n      legacy_previous_impact_sample_valid = false;"
    )
    if text.count(function_anchor) != 1:
        raise chain.SyntheticChainError("old impact state anchor is not unique")
    text = text.replace(function_anchor, state, 1)
    crossing_anchor = "   if (t > 100. && Ht > hm) \n"
    crossing = (
        "\n      const double legacy_height_span_m = hm - legacy_previous_hm_m;"
        + "\n      if (legacy_previous_impact_sample_valid && fabs(legacy_height_span_m) > 1.0e-12)"
        + "\n      {"
        + "\n         const double legacy_fraction = (Ht - legacy_previous_hm_m) / legacy_height_span_m;"
        + "\n         if (legacy_fraction >= 0.0 && legacy_fraction <= 1.0)"
        + "\n         {"
        + "\n            for (int legacy_axis = 0; legacy_axis < 3; ++legacy_axis)"
        + "\n               legacy_interpolated_impact_m[legacy_axis] = legacy_previous_rmf_m[legacy_axis]"
        + "\n                  + legacy_fraction * (rmf[legacy_axis] - legacy_previous_rmf_m[legacy_axis]);"
        + "\n            legacy_interpolated_impact_time_s = legacy_previous_time_s"
        + "\n               + legacy_fraction * (t - legacy_previous_time_s);"
        + "\n            legacy_interpolated_impact_valid = true;"
        + "\n         }"
        + "\n      }"
        + "\n"
    )
    if text.count(crossing_anchor) != 1:
        raise chain.SyntheticChainError("old impact crossing anchor is not unique")
    crossing_index = text.find(crossing_anchor)
    brace_index = text.find("\n   {", crossing_index)
    if brace_index < 0 or brace_index - crossing_index > 400:
        raise chain.SyntheticChainError("old impact crossing brace is missing")
    insertion_index = brace_index + len("\n   {")
    text = text[:insertion_index] + crossing + text[insertion_index:]
    update_anchor = "   hold = hm;"
    update = (
        "   legacy_previous_hm_m = hm;"
        "\n   legacy_previous_rmf_m[0] = rmf[0];"
        "\n   legacy_previous_rmf_m[1] = rmf[1];"
        "\n   legacy_previous_rmf_m[2] = rmf[2];"
        "\n   legacy_previous_time_s = t;"
        "\n   legacy_previous_impact_sample_valid = true;"
        "\n   hold = hm;"
    )
    if text.count(update_anchor) != 1:
        raise chain.SyntheticChainError("old impact sample-update anchor is not unique")
    text = text.replace(update_anchor, update, 1)
    return text, {
        "patch_id": "old_terminal_altitude_crossing_interpolation",
        "measurement_only": True,
        "physics_or_control_modified": False,
        "method": "linear interpolation between samples bracketing target altitude",
    }


def apply_impact_measurement_patch(work: Path) -> dict[str, Any]:
    path = work / "SUBSYS.CPP"
    original_hash = chain.sha256(path)
    patched, record = patch_old_impact_measurement(path.read_text(encoding="utf-8"))
    path.write_text(patched, encoding="utf-8")
    return {
        **record,
        "original_sha256": original_hash,
        "patched_sha256": chain.sha256(path),
    }


def provenance_manifest() -> dict[str, Any]:
    manifest: dict[str, Any] = {}
    for role, (path, expected_hash) in PROVENANCE_SOURCES.items():
        if not path.is_file():
            raise chain.SyntheticChainError(f"old tuning provenance is missing: {path}")
        actual = chain.sha256(path)
        if expected_hash is not None and actual != expected_hash:
            raise chain.SyntheticChainError(
                f"old tuning provenance drift for {path}: expected {expected_hash}, found {actual}"
            )
        manifest[role] = {"path": str(path), "sha256": actual}
    return manifest


def build_harness(root: Path, work: Path, temp_root: Path) -> tuple[Path, dict[str, Any]]:
    compiler = shutil.which("g++")
    if compiler is None:
        raise chain.SyntheticChainError("g++ is unavailable")
    binary = temp_root / "synthetic_tuning_chain"
    completed = subprocess.run(
        [
            compiler,
            *chain.COMPILE_FLAGS,
            "-I",
            str(work),
            "-I",
            str(root / "tools/legacy_trace_harness/include"),
            str(root / chain.HARNESS),
            "-o",
            str(binary),
        ],
        cwd=work,
        text=True,
        capture_output=True,
        timeout=180,
        check=False,
    )
    record = {
        "returncode": completed.returncode,
        "stdout_sha256": chain._hash_text(completed.stdout),
        "stderr_sha256": chain._hash_text(completed.stderr),
        "binary_sha256": chain.sha256(binary) if binary.is_file() else None,
    }
    if completed.returncode != 0:
        errors = "\n".join(
            line for line in completed.stderr.splitlines() if "error:" in line
        )
        detail = errors if errors else completed.stderr[-4000:]
        raise chain.SyntheticChainError(
            f"sanitized tuning build failed: {detail}"
        )
    return binary, record


def candidate_key(gains: tuple[float, float, float]) -> tuple[float, float, float]:
    return tuple(round(value, 12) for value in gains)


def is_safe_result(result: dict[str, Any], baseline_time_s: float) -> tuple[bool, str]:
    error_m = result["terminal_error_m"]
    time_s = result["time"]
    if not math.isfinite(error_m) or not math.isfinite(time_s):
        return False, "nonfinite_result"
    if time_s < max(350.0, baseline_time_s - 75.0) or time_s > baseline_time_s + 75.0:
        return False, "flight_time_outside_bounded_window"
    if error_m > 10_000.0:
        return False, "terminal_error_above_10km_guard"
    return True, "accepted"


def evaluate_candidate(
    binary: Path,
    work: Path,
    launch: int,
    target: int,
    gains: tuple[float, float, float],
    baseline_time_s: float,
    timeout_s: int,
    aiming_offset_deg: float | None = None,
    launch_elevation_offset_deg: float | None = None,
    aimpoint_bias_m: tuple[float, float, float] | None = None,
) -> dict[str, Any]:
    record = chain.run_phase(
        binary,
        work,
        5,
        launch,
        target,
        1,
        timeout_s,
        tuning_gains=gains,
        aiming_offset_deg=aiming_offset_deg,
        launch_elevation_offset_deg=launch_elevation_offset_deg,
        aimpoint_bias_m=aimpoint_bias_m,
    )
    result = record["result"]
    safe, reason = is_safe_result(result, baseline_time_s)
    return {
        "gains": dict(zip(OLD_GAIN_NAMES, gains, strict=True)),
        "aiming_offset_deg": aiming_offset_deg or 0.0,
        "launch_elevation_offset_deg": launch_elevation_offset_deg or 0.0,
        "aimpoint_bias_m": list(aimpoint_bias_m or (0.0, 0.0, 0.0)),
        "safe": safe,
        "reason": reason,
        "terminal_error_m": result["terminal_error_m"],
        "simulated_time_s": result["time"],
        "stdout_sha256": record["stdout_sha256"],
        "stderr_sha256": record["stderr_sha256"],
        "sanitizer_findings": record["sanitizer_findings"],
        "result": result,
    }


def search_old_gains(
    binary: Path,
    work: Path,
    launch: int,
    target: int,
    baseline: dict[str, Any],
    timeout_s: int,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    evaluations: list[dict[str, Any]] = []
    cache: dict[tuple[float, float, float], dict[str, Any]] = {}

    def evaluate(gains: tuple[float, float, float]) -> dict[str, Any]:
        normalized = tuple(clamp_old_gain(value) for value in gains)
        key = candidate_key(normalized)
        if key not in cache:
            record = evaluate_candidate(
                binary,
                work,
                launch,
                target,
                normalized,
                baseline["time"],
                timeout_s,
            )
            cache[key] = record
            evaluations.append(record)
        return cache[key]

    starting_records = [evaluate(OLD_INITIAL_ACTION)]
    starting_records.extend(evaluate((value, value, value)) for value in COARSE_VALUES)
    safe_starting_records = [record for record in starting_records if record["safe"]]
    if not safe_starting_records:
        raise chain.SyntheticChainError("no safe old-system starting gain vector was found")
    best = min(safe_starting_records, key=lambda item: item["terminal_error_m"])
    for coordinate in range(3):
        base_tuple = tuple(best["gains"][name] for name in OLD_GAIN_NAMES)
        candidates = [best]
        for value in COARSE_VALUES:
            trial = list(base_tuple)
            trial[coordinate] = value
            candidates.append(evaluate(tuple(trial)))
        safe_candidates = [record for record in candidates if record["safe"]]
        if safe_candidates:
            coordinate_best = min(safe_candidates, key=lambda item: item["terminal_error_m"])
            if coordinate_best["terminal_error_m"] < best["terminal_error_m"]:
                best = coordinate_best

    best_tuple = tuple(best["gains"][name] for name in OLD_GAIN_NAMES)
    for ratio in REFINEMENT_RATIOS:
        for coordinate in range(3):
            candidates = [best]
            for direction in (-1.0, 1.0):
                trial = list(best_tuple)
                trial[coordinate] = clamp_old_gain(trial[coordinate] * (1.0 + direction * ratio))
                candidates.append(evaluate(tuple(trial)))
            safe_candidates = [record for record in candidates if record["safe"]]
            best = min(safe_candidates, key=lambda item: item["terminal_error_m"])
            best_tuple = tuple(best["gains"][name] for name in OLD_GAIN_NAMES)
    return evaluations, best


def search_old_angle_offsets(
    binary: Path,
    work: Path,
    launch: int,
    target: int,
    gains: tuple[float, float, float],
    baseline_time_s: float,
    timeout_s: int,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    evaluations: list[dict[str, Any]] = []
    cache: dict[tuple[float, float], dict[str, Any]] = {}

    def bound(value: float) -> float:
        return min(
            OLD_ANGLE_OFFSET_MAXIMUM_DEG,
            max(OLD_ANGLE_OFFSET_MINIMUM_DEG, value),
        )

    def evaluate(aiming_deg: float, elevation_deg: float) -> dict[str, Any]:
        bounded_aiming = bound(aiming_deg)
        bounded_elevation = bound(elevation_deg)
        key = (round(bounded_aiming, 12), round(bounded_elevation, 12))
        if key not in cache:
            cache[key] = evaluate_candidate(
                binary,
                work,
                launch,
                target,
                gains,
                baseline_time_s,
                timeout_s,
                aiming_offset_deg=bounded_aiming,
                launch_elevation_offset_deg=bounded_elevation,
            )
            evaluations.append(cache[key])
        return cache[key]

    best = evaluate(0.0, 0.0)
    if not best["safe"]:
        raise chain.SyntheticChainError("the zero-offset old-system angle configuration is unsafe")
    for _ in range(ANGLE_MAXIMUM_ITERATIONS):
        if best["terminal_error_m"] < REFERENCE_ACCURACY_THRESHOLD_M:
            break
        center = (
            best["aiming_offset_deg"],
            best["launch_elevation_offset_deg"],
        )
        residual = tuple(
            best["result"][f"rmf_{axis}"] - best["result"][f"rtf_{axis}"]
            for axis in ("x", "y", "z")
        )
        perturbed_aiming = evaluate(center[0] + ANGLE_DERIVATIVE_STEP_DEG, center[1])
        perturbed_elevation = evaluate(center[0], center[1] + ANGLE_DERIVATIVE_STEP_DEG)
        if not perturbed_aiming["safe"] or not perturbed_elevation["safe"]:
            raise chain.SyntheticChainError("old-system angle derivative evaluation is unsafe")
        jacobian = []
        for axis in ("x", "y", "z"):
            base_value = best["result"][f"rmf_{axis}"]
            jacobian.append(
                (
                    (perturbed_aiming["result"][f"rmf_{axis}"] - base_value)
                    / ANGLE_DERIVATIVE_STEP_DEG,
                    (perturbed_elevation["result"][f"rmf_{axis}"] - base_value)
                    / ANGLE_DERIVATIVE_STEP_DEG,
                )
            )
        normal_00 = sum(row[0] * row[0] for row in jacobian)
        normal_01 = sum(row[0] * row[1] for row in jacobian)
        normal_11 = sum(row[1] * row[1] for row in jacobian)
        rhs_0 = -sum(row[0] * value for row, value in zip(jacobian, residual, strict=True))
        rhs_1 = -sum(row[1] * value for row, value in zip(jacobian, residual, strict=True))
        determinant = normal_00 * normal_11 - normal_01 * normal_01
        if not math.isfinite(determinant) or abs(determinant) < 1.0e-12:
            raise chain.SyntheticChainError("old-system angle response is singular")
        delta = (
            (rhs_0 * normal_11 - rhs_1 * normal_01) / determinant,
            (normal_00 * rhs_1 - normal_01 * rhs_0) / determinant,
        )
        delta = tuple(
            min(ANGLE_MAXIMUM_UPDATE_DEG, max(-ANGLE_MAXIMUM_UPDATE_DEG, value))
            for value in delta
        )
        candidates = [best]
        candidates.extend(
            evaluate(center[0] + scale * delta[0], center[1] + scale * delta[1])
            for scale in ANGLE_LINE_SEARCH_SCALES
        )
        safe_candidates = [record for record in candidates if record["safe"]]
        updated = min(safe_candidates, key=lambda item: item["terminal_error_m"])
        if updated["terminal_error_m"] >= best["terminal_error_m"]:
            break
        best = updated
    for step_deg in ANGLE_LOCAL_GRID_STEPS_DEG:
        center = (
            best["aiming_offset_deg"],
            best["launch_elevation_offset_deg"],
        )
        candidates = [best]
        for aiming_direction in (-1.0, 0.0, 1.0):
            for elevation_direction in (-1.0, 0.0, 1.0):
                if aiming_direction == 0.0 and elevation_direction == 0.0:
                    continue
                candidates.append(
                    evaluate(
                        center[0] + aiming_direction * step_deg,
                        center[1] + elevation_direction * step_deg,
                    )
                )
        safe_candidates = [record for record in candidates if record["safe"]]
        best = min(safe_candidates, key=lambda item: item["terminal_error_m"])
    return evaluations, best


def solve_linear_3x3(
    matrix: list[list[float]], rhs: tuple[float, float, float]
) -> tuple[float, float, float]:
    augmented = [row[:] + [rhs[index]] for index, row in enumerate(matrix)]
    for column in range(3):
        pivot = max(range(column, 3), key=lambda row: abs(augmented[row][column]))
        if abs(augmented[pivot][column]) < 1.0e-12:
            raise chain.SyntheticChainError("old-system aimpoint response is singular")
        augmented[column], augmented[pivot] = augmented[pivot], augmented[column]
        pivot_value = augmented[column][column]
        augmented[column] = [value / pivot_value for value in augmented[column]]
        for row in range(3):
            if row == column:
                continue
            factor = augmented[row][column]
            augmented[row] = [
                augmented[row][index] - factor * augmented[column][index]
                for index in range(4)
            ]
    solution = tuple(augmented[index][3] for index in range(3))
    if not all(math.isfinite(value) for value in solution):
        raise chain.SyntheticChainError("old-system aimpoint solution is non-finite")
    return solution


def solve_damped_least_squares_3x3(
    jacobian: list[list[float]], residual: tuple[float, float, float]
) -> tuple[float, float, float]:
    """Solve J*delta=-residual even when the response is rank deficient.

    The legacy target geometry can make one commanded aimpoint direction
    unobservable.  A direct inverse then rejects a physically valid
    two-dimensional correction.  The small scale-relative Tikhonov term
    chooses the minimum-norm correction in the controllable subspace without
    inventing authority in the null space.
    """

    normal = [
        [
            sum(jacobian[row][left] * jacobian[row][right] for row in range(3))
            for right in range(3)
        ]
        for left in range(3)
    ]
    rhs = tuple(
        -sum(jacobian[row][column] * residual[row] for row in range(3))
        for column in range(3)
    )
    scale = max((normal[index][index] for index in range(3)), default=0.0)
    if not math.isfinite(scale) or scale <= 0.0:
        raise chain.SyntheticChainError("old-system aimpoint response has no controllable axis")
    damping = max(1.0e-12, scale * 1.0e-10)
    for index in range(3):
        normal[index][index] += damping
    return solve_linear_3x3(normal, rhs)


def search_old_aimpoint_bias(
    binary: Path,
    work: Path,
    launch: int,
    target: int,
    gains: tuple[float, float, float],
    aiming_offset_deg: float,
    launch_elevation_offset_deg: float,
    baseline_time_s: float,
    timeout_s: int,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    evaluations: list[dict[str, Any]] = []
    cache: dict[tuple[float, float, float], dict[str, Any]] = {}

    def evaluate(bias_m: tuple[float, float, float]) -> dict[str, Any]:
        bounded = tuple(
            min(AIMPOINT_BIAS_LIMIT_M, max(-AIMPOINT_BIAS_LIMIT_M, value))
            for value in bias_m
        )
        key = tuple(round(value, 9) for value in bounded)
        if key not in cache:
            cache[key] = evaluate_candidate(
                binary,
                work,
                launch,
                target,
                gains,
                baseline_time_s,
                timeout_s,
                aiming_offset_deg=aiming_offset_deg,
                launch_elevation_offset_deg=launch_elevation_offset_deg,
                aimpoint_bias_m=bounded,
            )
            evaluations.append(cache[key])
        return cache[key]

    best = evaluate((0.0, 0.0, 0.0))
    for _ in range(AIMPOINT_MAXIMUM_ITERATIONS):
        if best["terminal_error_m"] < REFERENCE_ACCURACY_THRESHOLD_M:
            break
        residual = tuple(
            best["result"][f"rmf_{axis}"] - best["result"][f"rtf_{axis}"]
            for axis in ("x", "y", "z")
        )
        center = tuple(best["aimpoint_bias_m"])
        jacobian = [[0.0, 0.0, 0.0] for _ in range(3)]
        for coordinate in range(3):
            perturbed_bias = list(center)
            perturbed_bias[coordinate] += AIMPOINT_DERIVATIVE_STEP_M
            perturbed = evaluate(tuple(perturbed_bias))
            if not perturbed["safe"]:
                raise chain.SyntheticChainError("old-system aimpoint derivative evaluation is unsafe")
            for output_axis, axis in enumerate(("x", "y", "z")):
                jacobian[output_axis][coordinate] = (
                    perturbed["result"][f"rmf_{axis}"]
                    - best["result"][f"rmf_{axis}"]
                ) / AIMPOINT_DERIVATIVE_STEP_M
        delta = solve_damped_least_squares_3x3(jacobian, residual)
        delta = tuple(
            min(AIMPOINT_MAXIMUM_UPDATE_M, max(-AIMPOINT_MAXIMUM_UPDATE_M, value))
            for value in delta
        )
        candidates = [best]
        candidates.extend(
            evaluate(
                tuple(
                    center[index] + scale * delta[index]
                    for index in range(3)
                )
            )
            for scale in AIMPOINT_LINE_SEARCH_SCALES
        )
        safe_candidates = [record for record in candidates if record["safe"]]
        updated = min(safe_candidates, key=lambda item: item["terminal_error_m"])
        if updated["terminal_error_m"] >= best["terminal_error_m"]:
            break
        best = updated
    return evaluations, best


def search_old_joint_calibration(
    binary: Path,
    work: Path,
    launch: int,
    target: int,
    gains: tuple[float, float, float],
    baseline_time_s: float,
    timeout_s: int,
    initial: dict[str, Any],
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Polish the coupled old aiming and observable aimpoint direction.

    The sequential angle-then-aimpoint searches can stop at a coordinate-wise
    minimum even though a small coupled move improves the terminal error.  The
    old BL5T1 response has one unobservable aimpoint axis, so the bounded local
    search follows the observable direction already identified by the
    aimpoint solve and varies the existing aiming parameter with it.
    """

    evaluations: list[dict[str, Any]] = []
    cache: dict[tuple[float, float, float, float, float], dict[str, Any]] = {}
    initial_bias = tuple(float(value) for value in initial["aimpoint_bias_m"])
    bias_scale = max(abs(value) for value in initial_bias)
    bias_direction = (
        tuple(value / bias_scale for value in initial_bias)
        if bias_scale > 0.0
        else (1.0, -1.0, 0.0)
    )

    def evaluate(aiming_deg: float, bias_m: tuple[float, float, float]) -> dict[str, Any]:
        bounded_aiming = min(
            OLD_ANGLE_OFFSET_MAXIMUM_DEG,
            max(OLD_ANGLE_OFFSET_MINIMUM_DEG, aiming_deg),
        )
        bounded_bias = tuple(
            min(AIMPOINT_BIAS_LIMIT_M, max(-AIMPOINT_BIAS_LIMIT_M, value))
            for value in bias_m
        )
        key = (
            round(bounded_aiming, 9),
            round(bounded_bias[0], 9),
            round(bounded_bias[1], 9),
            round(bounded_bias[2], 9),
            round(float(initial["launch_elevation_offset_deg"]), 9),
        )
        if key not in cache:
            cache[key] = evaluate_candidate(
                binary,
                work,
                launch,
                target,
                gains,
                baseline_time_s,
                timeout_s,
                aiming_offset_deg=bounded_aiming,
                launch_elevation_offset_deg=float(
                    initial["launch_elevation_offset_deg"]
                ),
                aimpoint_bias_m=bounded_bias,
            )
            evaluations.append(cache[key])
        return cache[key]

    best = initial
    for aiming_step_deg, aimpoint_step_m in zip(
        JOINT_AIMING_STEPS_DEG, JOINT_AIMPOINT_STEPS_M, strict=True
    ):
        center_aiming = float(best["aiming_offset_deg"])
        center_bias = tuple(float(value) for value in best["aimpoint_bias_m"])
        candidates = [best]
        for aiming_direction in (-1.0, 0.0, 1.0):
            for aimpoint_direction in (-1.0, 0.0, 1.0):
                if aiming_direction == 0.0 and aimpoint_direction == 0.0:
                    continue
                candidates.append(
                    evaluate(
                        center_aiming + aiming_direction * aiming_step_deg,
                        tuple(
                            center_bias[index]
                            + aimpoint_direction
                            * aimpoint_step_m
                            * bias_direction[index]
                            for index in range(3)
                        ),
                    )
                )
        safe_candidates = [record for record in candidates if record["safe"]]
        best = min(safe_candidates, key=lambda item: item["terminal_error_m"])
    return evaluations, best


def execute(root: Path, launch: int, target: int, timeout_s: int) -> dict[str, Any]:
    if launch < 0 or launch >= 28 or target < 0 or target >= 194:
        raise chain.SyntheticChainError("launch must be 0..27 and target must be 0..193")
    legacy = chain.discover_legacy_root(root)
    report: dict[str, Any] = {
        "schema_version": 1,
        "experiment_id": "J-FRG-RECONSTRUCTED-LEGACY-TUNING",
        "lane": "reconstructed_legacy_execution",
        "claim_class": "replacement_engineering_reference_candidate",
        "oracle_eligible": False,
        "parity_eligible": False,
        "comparison_reference_eligible": True,
        "historical_equivalence_claimed": False,
        "invocation": {"launch_index": launch, "target_index": target},
        "old_system_contract": {
            "stage": OLD_STAGE,
            "channel": OLD_CHANNEL,
            "action_dimension": 3,
            "gain_order": list(OLD_GAIN_NAMES),
            "application": ["gain[0]/q", "gain[1]/q", "gain[2]/q"],
            "minimum": OLD_GAIN_MINIMUM,
            "maximum": OLD_GAIN_MAXIMUM,
            "initial_action": list(OLD_INITIAL_ACTION),
            "provenance": provenance_manifest(),
        },
        "search": {
            "method": "deterministic_bounded_coordinate_search",
            "coarse_values": list(COARSE_VALUES),
            "refinement_ratios": list(REFINEMENT_RATIOS),
            "objective": "terminal_error_3d_m",
            "angle_method": "bounded_gauss_newton_with_line_search",
            "angle_derivative_step_deg": ANGLE_DERIVATIVE_STEP_DEG,
            "angle_maximum_update_deg": ANGLE_MAXIMUM_UPDATE_DEG,
            "angle_line_search_scales": list(ANGLE_LINE_SEARCH_SCALES),
            "angle_maximum_iterations": ANGLE_MAXIMUM_ITERATIONS,
            "angle_local_grid_steps_deg": list(ANGLE_LOCAL_GRID_STEPS_DEG),
            "reference_accuracy_threshold_m": REFERENCE_ACCURACY_THRESHOLD_M,
            "engineering_reference_adoption_threshold_m": ENGINEERING_REFERENCE_ADOPTION_THRESHOLD_M,
        },
        "status": "started",
    }
    with tempfile.TemporaryDirectory(prefix="frg_old_gain_tuning_") as temporary:
        temp_root = Path(temporary)
        work = temp_root / "legacy"
        shutil.copytree(legacy, work, symlinks=False)
        report["quarantined_stale_answers"] = chain.quarantine_generated_answers(
            work, temp_root / "quarantine"
        )
        chain.create_case_aliases(work)
        report["substitute_inputs"] = chain.inject_inputs(root, work)
        report["temporary_compatibility_patches"] = chain.apply_compatibility_patches(work)
        report["old_gain_channel_patch"] = apply_pilot_patch(work)
        report["old_aiming_correction_patch"] = apply_aiming_patch(work)
        report["old_impact_measurement_patch"] = apply_impact_measurement_patch(work)
        binary, report["build"] = build_harness(root, work, temp_root)

        phase3 = chain.run_phase(binary, work, 3, launch, target, 0, timeout_s)
        phase4 = chain.run_phase(binary, work, 4, launch, target, 0, timeout_s)
        baseline_phase = chain.run_phase(binary, work, 5, launch, target, 0, timeout_s)
        baseline = baseline_phase["result"]
        report["preparation"] = {
            "phase3": phase3,
            "phase4": phase4,
            "artifacts": chain.artifact_manifest(work),
        }
        report["baseline"] = baseline

        evaluations, best = search_old_gains(
            binary, work, launch, target, baseline, timeout_s
        )
        best_gains = tuple(best["gains"][name] for name in OLD_GAIN_NAMES)
        angle_evaluations, best_angles = search_old_angle_offsets(
            binary,
            work,
            launch,
            target,
            best_gains,
            baseline["time"],
            timeout_s,
        )
        candidate_improvement_m = baseline["terminal_error_m"] - best["terminal_error_m"]
        calibrated_improvement_m = baseline["terminal_error_m"] - best_angles["terminal_error_m"]
        if calibrated_improvement_m > 0.0:
            verification_a = evaluate_candidate(
                binary, work, launch, target, best_gains, baseline["time"], timeout_s,
                aiming_offset_deg=best_angles["aiming_offset_deg"],
                launch_elevation_offset_deg=best_angles["launch_elevation_offset_deg"],
            )
            verification_b = evaluate_candidate(
                binary, work, launch, target, best_gains, baseline["time"], timeout_s,
                aiming_offset_deg=best_angles["aiming_offset_deg"],
                launch_elevation_offset_deg=best_angles["launch_elevation_offset_deg"],
            )
            selected = {
                "mode": "old_gain_channel_plus_angles_with_interpolated_impact",
                "gains": best["gains"],
                "aiming_offset_deg": best_angles["aiming_offset_deg"],
                "launch_elevation_offset_deg": best_angles["launch_elevation_offset_deg"],
                "terminal_error_m": best_angles["terminal_error_m"],
            }
        else:
            baseline_a = chain.run_phase(binary, work, 5, launch, target, 0, timeout_s)
            baseline_b = chain.run_phase(binary, work, 5, launch, target, 0, timeout_s)
            verification_a = {
                "mode": "original_hardcoded_schedule",
                "result": baseline_a["result"],
                "stdout_sha256": baseline_a["stdout_sha256"],
                "stderr_sha256": baseline_a["stderr_sha256"],
                "sanitizer_findings": baseline_a["sanitizer_findings"],
            }
            verification_b = {
                "mode": "original_hardcoded_schedule",
                "result": baseline_b["result"],
                "stdout_sha256": baseline_b["stdout_sha256"],
                "stderr_sha256": baseline_b["stderr_sha256"],
                "sanitizer_findings": baseline_b["sanitizer_findings"],
            }
            selected = {
                "mode": "original_hardcoded_schedule",
                "gains": None,
                "terminal_error_m": baseline["terminal_error_m"],
            }
        repeatable = verification_a["result"] == verification_b["result"]
        if not repeatable:
            raise chain.SyntheticChainError("best old-gain result is not exactly repeatable")
        report["evaluations"] = evaluations
        report["best_old_gain_candidate"] = best
        report["angle_evaluations"] = angle_evaluations
        report["best_old_angle_candidate"] = best_angles
        report["selected_configuration"] = selected
        report["verification"] = {
            "independent_runs": 2,
            "exact_result_repeatability": repeatable,
            "run_a": verification_a,
            "run_b": verification_b,
        }
        report["improvement"] = {
            "baseline_terminal_error_m": baseline["terminal_error_m"],
            "best_old_gain_candidate_terminal_error_m": best["terminal_error_m"],
            "selected_terminal_error_m": selected["terminal_error_m"],
            "candidate_absolute_m": candidate_improvement_m,
            "selected_absolute_m": baseline["terminal_error_m"] - selected["terminal_error_m"],
            "candidate_percent": (
                100.0 * candidate_improvement_m / baseline["terminal_error_m"]
            ),
            "selected_percent": (
                100.0 * (baseline["terminal_error_m"] - selected["terminal_error_m"])
                / baseline["terminal_error_m"]
            ),
        }
        report["reference_accuracy"] = {
            "threshold_m": REFERENCE_ACCURACY_THRESHOLD_M,
            "achieved": selected["terminal_error_m"] < REFERENCE_ACCURACY_THRESHOLD_M,
        }
        report["engineering_reference_adoption"] = {
            "threshold_m": ENGINEERING_REFERENCE_ADOPTION_THRESHOLD_M,
            "achieved": selected["terminal_error_m"] <= ENGINEERING_REFERENCE_ADOPTION_THRESHOLD_M,
        }
        if report["reference_accuracy"]["achieved"]:
            report["status"] = (
                "tuning_complete_improved"
                if calibrated_improvement_m > 0.0
                else "tuning_complete_original_retained"
            )
        elif report["engineering_reference_adoption"]["achieved"]:
            report["status"] = "tuning_complete_engineering_reference_ready"
        else:
            report["status"] = "tuning_complete_accuracy_not_met"
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--launch", type=int, default=5)
    parser.add_argument("--target", type=int, default=1)
    parser.add_argument("--timeout-seconds", type=int, default=420)
    args = parser.parse_args(argv)
    try:
        report = execute(args.root.resolve(), args.launch, args.target, args.timeout_seconds)
    except (OSError, chain.SyntheticChainError, subprocess.SubprocessError) as exc:
        print(f"FRG old gain tuning: FAIL: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0 if report["status"].startswith("tuning_complete_") else 2


if __name__ == "__main__":
    raise SystemExit(main())
