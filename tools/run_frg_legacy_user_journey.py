#!/usr/bin/env python3
"""Execute Raj's recovered old workflow from fresh authoring inputs to impact.

This is a reconstructed, hermetic source-execution lane.  It is deliberately
not a historical-oracle claim: the exact MATLAB/MEX driver and toolchain that
created the frozen BL5T1 artifact remain unrecovered.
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
from pathlib import Path
from typing import Any

import run_frg_legacy_gain_tuning as tuning
import run_frg_synthetic_legacy_chain as chain


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_RUN_ROOT = ROOT / ".run" / "frg_legacy_user_journey"
DEFAULT_REPORT = ROOT / "data/reference_baselines/frg_legacy_user_journey_v1.json"
AUTHORING_ROWS = {
    7: 565_000.014,  # mission target range, not a solved trajectory answer
    8: 67.2901658,   # mission target bearing, not a solved trajectory answer
    9: 0.0,          # Choice-3 initial aiming policy
    10: 65.0,        # Choice-3 initial elevation policy
    11: 55.0,        # Guidance_parameter initial Teta0 policy
    17: 1050.0,      # declared MaxR_stg1 system policy, km
}
DEFAULT_AIM1_MAX_ITERATIONS = 100
DEFAULT_LAUNCHER_FAR_PITCH_GAIN = 15.0
DEFAULT_BASE_PITCH_STAGE1_GAIN = 7.0


class LegacyJourneyError(ValueError):
    """A clean authoring or execution invariant failed."""


def tree_sha256(root: Path) -> str:
    digest = hashlib.sha256()
    for path in sorted(item for item in root.rglob("*") if item.is_file()):
        relative = path.relative_to(root).as_posix().encode("utf-8")
        digest.update(len(relative).to_bytes(8, "big"))
        digest.update(relative)
        digest.update(bytes.fromhex(chain.sha256(path)))
    return digest.hexdigest()


def read_indexed_table(path: Path, expected_rows: int) -> dict[int, float]:
    rows: dict[int, float] = {}
    for line_number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        fields = line.split()
        if not fields:
            continue
        if len(fields) != 2:
            raise LegacyJourneyError(f"{path}: row {line_number} must have index and value")
        try:
            index = int(fields[0])
            value = float(fields[1])
        except ValueError as exc:
            raise LegacyJourneyError(f"{path}: row {line_number} is not numeric") from exc
        if index in rows or not math.isfinite(value):
            raise LegacyJourneyError(f"{path}: duplicate or non-finite row {index}")
        rows[index] = value
    if sorted(rows) != list(range(1, expected_rows + 1)):
        raise LegacyJourneyError(f"{path}: expected indexed rows 1..{expected_rows}")
    return rows


def write_indexed_table(path: Path, rows: dict[int, float]) -> None:
    rendered = "".join(f"{index:3d}  {rows[index]:14.8e}\n" for index in sorted(rows))
    path.write_text(rendered, encoding="utf-8")


def author_fresh_inputs(work: Path) -> dict[str, Any]:
    laun = work / "LAUN.DAT"
    char = work / "CHAR.DAT"
    error = work / "ERROR.DAT"
    rows = read_indexed_table(laun, 35)
    inherited_solution = {str(index): rows[index] for index in AUTHORING_ROWS}
    rows.update(AUTHORING_ROWS)
    write_indexed_table(laun, rows)

    # Source tracing proved CHAR's parsed values are unused in this build and
    # ERROR is a dispersion envelope which Choice 3/4 zeroes.  Writing explicit
    # zeros prevents opaque garbage or a prior dispersion deck from becoming a
    # hidden clean-authoring input.
    write_indexed_table(char, {index: 0.0 for index in range(1, 14)})
    write_indexed_table(error, {index: 0.0 for index in range(1, 25)})
    return {
        "laun_seed": {str(index): value for index, value in AUTHORING_ROWS.items()},
        "discarded_laun_solution": inherited_solution,
        "char_seed": "13 explicit zeros; traced inactive in this build",
        "error_seed": "24 explicit zeros; nominal/no-dispersion authoring",
        "laun_sha256": chain.sha256(laun),
        "char_sha256": chain.sha256(char),
        "error_sha256": chain.sha256(error),
    }


def apply_aim1_iteration_budget(work: Path, maximum_iterations: int) -> dict[str, Any]:
    if maximum_iterations < 1 or maximum_iterations > 150:
        raise LegacyJourneyError("Aim=1 maximum iterations must be within 1..150")
    path = work / "M273N.CPP"
    original_hash = chain.sha256(path)
    if maximum_iterations == DEFAULT_AIM1_MAX_ITERATIONS:
        return {
            "applied": False,
            "maximum_iterations": maximum_iterations,
            "original_sha256": original_hash,
            "patched_sha256": original_hash,
        }
    text = path.read_text(encoding="utf-8")
    old = "&& tl_cnt<100 && Teta_launch<90.*d2r)"
    new = f"&& tl_cnt<{maximum_iterations} && Teta_launch<90.*d2r)"
    if text.count(old) != 1:
        raise LegacyJourneyError(
            f"Aim=1 loop-budget patch expected one source anchor, found {text.count(old)}"
        )
    path.write_text(text.replace(old, new, 1), encoding="utf-8")
    return {
        "applied": True,
        "maximum_iterations": maximum_iterations,
        "policy_change": "iteration budget only; update law/tolerance/seed unchanged",
        "original_sha256": original_hash,
        "patched_sha256": chain.sha256(path),
    }


def apply_launcher_far_pitch_gain(work: Path, gain: float) -> dict[str, Any]:
    if not math.isfinite(gain) or gain <= 0.0 or gain > 100.0:
        raise LegacyJourneyError(
            "Choice-3 far-range launcher pitch gain must be finite and within (0, 100]"
        )
    path = work / "M273N.CPP"
    original_hash = chain.sha256(path)
    if gain == DEFAULT_LAUNCHER_FAR_PITCH_GAIN:
        return {
            "applied": False,
            "gain": gain,
            "original_sha256": original_hash,
            "patched_sha256": original_hash,
        }
    text = path.read_text(encoding="utf-8")
    old = "Teta_launch += (15. / Range ) * (rtf[0] - rmf[0]) * d2r;"
    rendered_gain = format(gain, ".17g")
    new = (
        f"Teta_launch += ({rendered_gain} / Range ) "
        "* (rtf[0] - rmf[0]) * d2r;"
    )
    if text.count(old) != 1:
        raise LegacyJourneyError(
            "Choice-3 far-range launcher pitch-gain patch expected one "
            f"source anchor, found {text.count(old)}"
        )
    path.write_text(text.replace(old, new, 1), encoding="utf-8")
    return {
        "applied": True,
        "gain": gain,
        "policy_change": (
            "far-range Choice-3 launcher pitch gain only; "
            "aiming gain/tolerance/seeds unchanged"
        ),
        "original_sha256": original_hash,
        "patched_sha256": chain.sha256(path),
    }


def apply_base_pitch_stage1_gain(work: Path, gain: float) -> dict[str, Any]:
    """Change only Guidance_parameter's short-range Teta0 update in a clone."""

    if not math.isfinite(gain) or gain <= 0.0 or gain > 100.0:
        raise LegacyJourneyError(
            "Choice-3 base pitch stage-1 gain must be finite and within (0, 100]"
        )
    path = work / "M273N.CPP"
    original_hash = chain.sha256(path)
    if gain == DEFAULT_BASE_PITCH_STAGE1_GAIN:
        return {
            "applied": False,
            "gain": gain,
            "original_sha256": original_hash,
            "patched_sha256": original_hash,
        }
    text = path.read_text(encoding="utf-8")
    old = "if(Range<MaxR_stg1)  Teta0 +=(7 / Range)*(rtf[0] - rmf[0]); //$$"
    rendered_gain = format(gain, ".17g")
    new = (
        "if(Range<MaxR_stg1)  Teta0 +=("
        f"{rendered_gain} / Range)*(rtf[0] - rmf[0]); //$$"
    )
    if text.count(old) != 1:
        raise LegacyJourneyError(
            "Choice-3 base pitch stage-1 gain patch expected one source "
            f"anchor, found {text.count(old)}"
        )
    path.write_text(text.replace(old, new, 1), encoding="utf-8")
    return {
        "applied": True,
        "gain": gain,
        "policy_change": (
            "short-range Guidance_parameter Teta0 gain only; "
            "far-range RR law, tolerance, and seed unchanged"
        ),
        "original_sha256": original_hash,
        "patched_sha256": chain.sha256(path),
    }


def snapshot_authoring_solution(work: Path) -> dict[str, float]:
    rows = read_indexed_table(work / "laun.dat", 35)
    return {str(index): rows[index] for index in AUTHORING_ROWS}


def collect_artifacts_if_present(
    work: Path, expected_files: tuple[str, ...]
) -> tuple[dict[str, Any], list[str]]:
    present: dict[str, Any] = {}
    missing: list[str] = []
    for name in expected_files:
        path = work / name
        if not path.is_file() or path.stat().st_size == 0:
            missing.append(name)
            continue
        present[name] = {
            "sha256": chain.sha256(path),
            "size_bytes": path.stat().st_size,
        }
    return present, missing


def author_reference_once(
    binary: Path,
    work: Path,
    launch: int,
    target: int,
    timeout_s: int,
    aim1_max_iterations: int,
) -> dict[str, Any]:
    """Run the old authoring workflow once from an explicit, controller-free seed.

    Choice 3 writes tetac/psic/zm while m_flag is still zero.  Later in the
    same call it sets m_flag=1, solves Teta0 through the longitudinal
    controller, and writes position.  Re-running Choice 3 with that solved
    Teta0 would feed a controller-dependent answer back into the supposedly
    independent tables, so a fixed-point loop is intentionally forbidden.
    """

    phase = chain.run_phase(binary, work, 3, launch, target, 0, timeout_s)
    iteration = phase.get("trajectory_iteration")
    launch_solve_converged = bool(
        isinstance(iteration, dict)
        and iteration.get("within_100_m_horizontal_criterion") is True
    )
    reference_files = ("tetac.dat", "psic.dat", "zm.dat")
    hybrid_files = ("position.dat", "sl1.dat", "BurnOutVelocity.dat")
    open_plant_tables, missing_reference_outputs = collect_artifacts_if_present(
        work, reference_files
    )
    hybrid_outputs, missing_hybrid_outputs = collect_artifacts_if_present(
        work, hybrid_files
    )
    return {
        "phase": phase,
        "launch_solve": {
            "converged": launch_solve_converged,
            "iteration": iteration,
            "loop_limit": aim1_max_iterations,
            "legacy_unreachable_failure_guard": "tl_cnt >= 150",
        },
        "open_plant_tables": open_plant_tables,
        "missing_reference_outputs": missing_reference_outputs,
        "hybrid_outputs_excluded_from_reference": hybrid_outputs,
        "missing_hybrid_outputs": missing_hybrid_outputs,
        "post_table_controller_solution": (
            snapshot_authoring_solution(work)
            if not missing_hybrid_outputs
            else None
        ),
        "authority_contract": {
            "aim1_and_aim2_m_flag": 0,
            "controller_routines_execute": True,
            "fin_and_servo_authority": "forced_zero",
            "reference_outputs": list(reference_files),
            "excluded_outputs": list(hybrid_files),
            "fixed_point_reentry_forbidden": True,
        },
    }


def execute(
    root: Path,
    run_root: Path,
    launch: int,
    target: int,
    timeout_s: int,
    reference_only: bool,
    aim1_max_iterations: int,
    launcher_far_pitch_gain: float,
    base_pitch_stage1_gain: float,
) -> dict[str, Any]:
    legacy = chain.discover_legacy_root(root)
    run_root.mkdir(parents=True, exist_ok=True)
    journey_root = Path(tempfile.mkdtemp(prefix="raj_bl5t1_", dir=run_root))
    work = journey_root / "source_work"
    quarantine = journey_root / "quarantine"
    shutil.copytree(legacy, work, symlinks=False)
    original_before = tree_sha256(legacy)
    clone_before = tree_sha256(work)
    if original_before != clone_before:
        raise LegacyJourneyError("the operational clone is not byte-identical to the old source")

    report: dict[str, Any] = {
        "schema_version": 1,
        "journey_id": "J-FRG-LEGACY-USER-JOURNEY-FRESH-AUTHORING",
        "lane": "reconstructed_hermetic_legacy_source_execution",
        "claim_class": "engineering_observation_only",
        "historical_equivalence_claimed": False,
        "oracle_eligible": False,
        "workspace": str(journey_root),
        "invocation": {"launch_index": launch, "target_index": target},
        "source": {
            "path": str(legacy),
            "original_tree_sha256_before": original_before,
            "clone_tree_sha256_before": clone_before,
        },
        "status": "started",
    }
    report["quarantined_stale_answers"] = chain.quarantine_generated_answers(
        work, quarantine
    )
    report["fresh_inputs"] = author_fresh_inputs(work)
    chain.create_case_aliases(work)
    report["substitute_inputs"] = chain.inject_inputs(root, work)
    report["temporary_compatibility_patches"] = chain.apply_compatibility_patches(work)
    report["aim1_iteration_budget"] = apply_aim1_iteration_budget(
        work, aim1_max_iterations
    )
    report["launcher_far_pitch_gain"] = apply_launcher_far_pitch_gain(
        work, launcher_far_pitch_gain
    )
    report["base_pitch_stage1_gain"] = apply_base_pitch_stage1_gain(
        work, base_pitch_stage1_gain
    )
    if not reference_only:
        report["old_gain_channel_patch"] = tuning.apply_pilot_patch(work)
        report["old_aiming_correction_patch"] = tuning.apply_aiming_patch(work)
        report["old_impact_measurement_patch"] = tuning.apply_impact_measurement_patch(work)
    binary, report["build"] = tuning.build_harness(root, work, journey_root)

    report["reference_authoring"] = author_reference_once(
        binary, work, launch, target, timeout_s, aim1_max_iterations
    )
    if reference_only:
        report["source"]["original_tree_sha256_after"] = tree_sha256(legacy)
        if report["source"]["original_tree_sha256_after"] != original_before:
            raise LegacyJourneyError("the archived old source changed during the journey")
        report["status"] = (
            "reference_authoring_complete"
            if report["reference_authoring"]["launch_solve"]["converged"]
            else "reference_authoring_incomplete_launch_solve"
        )
        return report

    phase4 = chain.run_phase(binary, work, 4, launch, target, 0, timeout_s)
    report["ballistic_sensitivity"] = phase4
    report["authored_artifacts"] = chain.artifact_manifest(work)

    baseline_phase = chain.run_phase(binary, work, 5, launch, target, 0, timeout_s)
    baseline = baseline_phase["result"]
    report["closed_loop_baseline"] = baseline
    gain_evaluations, best_gain = tuning.search_old_gains(
        binary, work, launch, target, baseline, timeout_s
    )
    best_gains = tuple(best_gain["gains"][name] for name in tuning.OLD_GAIN_NAMES)
    angle_evaluations, best_angles = tuning.search_old_angle_offsets(
        binary, work, launch, target, best_gains, baseline["time"], timeout_s
    )
    aimpoint_evaluations: list[dict[str, Any]] = []
    selected = best_angles
    if best_angles["terminal_error_m"] >= tuning.REFERENCE_ACCURACY_THRESHOLD_M:
        aimpoint_evaluations, selected = tuning.search_old_aimpoint_bias(
            binary,
            work,
            launch,
            target,
            best_gains,
            best_angles["aiming_offset_deg"],
            best_angles["launch_elevation_offset_deg"],
            baseline["time"],
            timeout_s,
        )
    sequential_selected = selected
    joint_calibration_evaluations, selected = tuning.search_old_joint_calibration(
        binary,
        work,
        launch,
        target,
        best_gains,
        baseline["time"],
        timeout_s,
        sequential_selected,
    )

    verification = [
        tuning.evaluate_candidate(
            binary,
            work,
            launch,
            target,
            best_gains,
            baseline["time"],
            timeout_s,
            aiming_offset_deg=selected["aiming_offset_deg"],
            launch_elevation_offset_deg=selected["launch_elevation_offset_deg"],
            aimpoint_bias_m=tuple(selected["aimpoint_bias_m"]),
        )
        for _ in range(2)
    ]
    if verification[0]["result"] != verification[1]["result"]:
        raise LegacyJourneyError("selected closed-loop result is not exactly repeatable")
    selected_error = verification[0]["terminal_error_m"]
    report["control_tuning"] = {
        "method": "bounded deterministic old gain, angle, then aimpoint search",
        "initial_gains": list(tuning.OLD_INITIAL_ACTION),
        "gain_evaluations": gain_evaluations,
        "angle_evaluations": angle_evaluations,
        "aimpoint_evaluations": aimpoint_evaluations,
        "joint_calibration_evaluations": joint_calibration_evaluations,
        "best_gain": best_gain,
        "best_angles": best_angles,
        "sequential_selected": sequential_selected,
        "selected": selected,
        "verification": verification,
        "baseline_terminal_error_m": baseline["terminal_error_m"],
        "selected_terminal_error_m": selected_error,
        "accuracy_threshold_m": tuning.REFERENCE_ACCURACY_THRESHOLD_M,
        "accuracy_achieved": selected_error < tuning.REFERENCE_ACCURACY_THRESHOLD_M,
    }
    report["source"]["original_tree_sha256_after"] = tree_sha256(legacy)
    if report["source"]["original_tree_sha256_after"] != original_before:
        raise LegacyJourneyError("the archived old source changed during the journey")
    report["status"] = (
        "journey_complete_target_hit"
        if report["control_tuning"]["accuracy_achieved"]
        else "journey_complete_accuracy_not_met"
    )
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--run-root", type=Path, default=DEFAULT_RUN_ROOT)
    parser.add_argument("--output", type=Path, default=DEFAULT_REPORT)
    parser.add_argument("--launch", type=int, default=5)
    parser.add_argument("--target", type=int, default=1)
    parser.add_argument("--timeout-seconds", type=int, default=420)
    parser.add_argument(
        "--reference-only",
        action="store_true",
        help="stop after the Aim=1/Aim=2 open-plant tables; exclude m_flag=1 artifacts",
    )
    parser.add_argument(
        "--base-pitch-stage1-gain",
        type=float,
        default=DEFAULT_BASE_PITCH_STAGE1_GAIN,
        help=(
            "clone-only Choice-3 short-range Guidance_parameter Teta0 gain; "
            "7 reproduces the active old source"
        ),
    )
    parser.add_argument(
        "--aim1-max-iterations",
        type=int,
        default=DEFAULT_AIM1_MAX_ITERATIONS,
        help="clone-only Aim=1 iteration budget; 100 reproduces source, 150 tests its guard",
    )
    parser.add_argument(
        "--launcher-far-pitch-gain",
        type=float,
        default=DEFAULT_LAUNCHER_FAR_PITCH_GAIN,
        help=(
            "clone-only Choice-3 far-range launcher pitch gain; "
            "15 reproduces the active old source"
        ),
    )
    args = parser.parse_args(argv)
    if args.timeout_seconds < 1:
        parser.error("timeout must be positive")
    try:
        report = execute(
            args.root.resolve(),
            args.run_root.resolve(),
            args.launch,
            args.target,
            args.timeout_seconds,
            args.reference_only,
            args.aim1_max_iterations,
            args.launcher_far_pitch_gain,
            args.base_pitch_stage1_gain,
        )
    except (OSError, LegacyJourneyError, chain.SyntheticChainError, subprocess.SubprocessError) as exc:
        print(f"FRG legacy user journey: FAIL: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    args.output.parent.mkdir(parents=True, exist_ok=True)
    rendered = json.dumps(report, indent=2, sort_keys=True) + "\n"
    args.output.write_text(rendered, encoding="utf-8")
    summary = {"status": report["status"], "workspace": report["workspace"], "output": str(args.output)}
    if report["status"].startswith("reference_authoring_"):
        summary["reference_outputs"] = report["reference_authoring"]["authority_contract"][
            "reference_outputs"
        ]
        summary["controller_authority"] = report["reference_authoring"]["authority_contract"][
            "fin_and_servo_authority"
        ]
    else:
        summary.update(
            {
                "baseline_terminal_error_m": report["control_tuning"][
                    "baseline_terminal_error_m"
                ],
                "selected_terminal_error_m": report["control_tuning"][
                    "selected_terminal_error_m"
                ],
                "accuracy_achieved": report["control_tuning"]["accuracy_achieved"],
            }
        )
    print(json.dumps(summary, indent=2, sort_keys=True))
    return 0 if report["status"] in {
        "reference_authoring_complete",
        "journey_complete_target_hit",
    } else 2


if __name__ == "__main__":
    raise SystemExit(main())
