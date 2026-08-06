#!/usr/bin/env python3
"""Run the FRG longitudinal table/plant 2x2 isolation matrix.

This is a diagnostic, not a candidate generator and not a controller-tuning
lane.  It freezes the BL5T1 launch geometry and authored Teta0, then crosses
two attitude tables (legacy oracle / independently authored modern) with two
plants (recovered legacy source / canonical modern design runner).  No angle
solver is allowed to move the frozen inputs.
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
from pathlib import Path
from typing import Any, Iterable

ROOT = Path(__file__).resolve().parents[1]
PY_GLUE = ROOT / "py_glue"
if str(PY_GLUE) not in sys.path:
    sys.path.insert(0, str(PY_GLUE))

from m13_py.server import reference_trajectory as rt  # noqa: E402
from m13_py.server.app import create_app  # noqa: E402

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

ROCKET_ID = "rocket_canard_warhead_raj"
CASE_ID = "raj_v4_bl5t1"
LAUNCH_INDEX = 5
TARGET_INDEX = 1
ORACLE_RAW = ROOT / "data/reference_oracles/raj_v4_bl5t1/raw"
REFERENCE_JSON = (
    ROOT
    / "web/public/data/rocket_models/rocket_canard_warhead_raj"
    / "reference_trajectories/raj_v4_bl5t1.json"
)
GENERATOR_EVIDENCE = (
    ROOT / "data/reference_baselines/frg_generated_reference_equivalence_v2.json"
)
DEFAULT_OUTPUT = (
    ROOT / "data/reference_baselines/frg_longitudinal_isolation_matrix_v1.json"
)

PATH_RANGE_LIMIT_M = 100.0
PATH_ALTITUDE_LIMIT_M = 100.0
PATH_SPEED_LIMIT_M_S = 5.0
PITCH_LIMIT_DEG = 0.25
REPLAY_DURATION_S = 500.0
HISTORY_MIN_DT_S = 0.08


class MatrixDiagnosticError(ValueError):
    """A matrix precondition or execution contract failed."""


def _hash_text(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _replace_once(text: str, old: str, new: str, label: str) -> str:
    count = text.count(old)
    if count != 1:
        raise MatrixDiagnosticError(f"{label}: expected one source anchor, found {count}")
    return text.replace(old, new, 1)


def _numeric_rows(path: Path, columns: int) -> list[list[float]]:
    rows: list[list[float]] = []
    for line_number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        fields = line.split()
        if not fields:
            continue
        if len(fields) != columns:
            raise MatrixDiagnosticError(
                f"{path}: row {line_number} has {len(fields)} columns, expected {columns}"
            )
        try:
            row = [float(value) for value in fields]
        except ValueError as exc:
            raise MatrixDiagnosticError(f"{path}: non-numeric row {line_number}") from exc
        if not all(math.isfinite(value) for value in row):
            raise MatrixDiagnosticError(f"{path}: non-finite row {line_number}")
        rows.append(row)
    return rows


def _write_rows(path: Path, rows: Iterable[Iterable[float]]) -> None:
    rendered = "".join(
        " ".join(format(float(value), ".12g") for value in row) + "\n"
        for row in rows
    )
    path.write_text(rendered, encoding="utf-8")


def _rms(values: Iterable[float]) -> float:
    items = list(values)
    return math.sqrt(sum(value * value for value in items) / len(items)) if items else 0.0


def _angle_error_deg(value_deg: float, reference_deg: float) -> float:
    return ((value_deg - reference_deg + 180.0) % 360.0) - 180.0


def _path_metrics(
    candidate: list[list[float]], oracle: list[list[float]]
) -> dict[str, Any]:
    compared = min(len(candidate), len(oracle))
    if compared == 0:
        raise MatrixDiagnosticError("path comparison has no common samples")
    fields = {
        "downrange_m": (1, PATH_RANGE_LIMIT_M),
        "altitude_m": (2, PATH_ALTITUDE_LIMIT_M),
        "speed_m_s": (3, PATH_SPEED_LIMIT_M_S),
    }
    result: dict[str, Any] = {
        "candidate_samples": len(candidate),
        "oracle_samples": len(oracle),
        "compared_samples": compared,
        "sample_count_match": len(candidate) == len(oracle),
        "time_max_abs_s": max(
            abs(candidate[index][0] - oracle[index][0]) for index in range(compared)
        ),
        "fields": {},
    }
    overall = result["sample_count_match"]
    for name, (column, limit) in fields.items():
        errors = [
            candidate[index][column] - oracle[index][column]
            for index in range(compared)
        ]
        first = next((index for index, value in enumerate(errors) if value != 0.0), None)
        first_limit = next(
            (index for index, value in enumerate(errors) if abs(value) > limit), None
        )
        passed = _rms(errors) <= limit
        overall = overall and passed
        result["fields"][name] = {
            "rmse": _rms(errors),
            "max_abs": max(abs(value) for value in errors),
            "limit": limit,
            "passed": passed,
            "first_difference": (
                None
                if first is None
                else {
                    "index": first,
                    "time_s": candidate[first][0],
                    "candidate": candidate[first][column],
                    "oracle": oracle[first][column],
                    "delta": errors[first],
                }
            ),
            "first_limit_exceedance": (
                None
                if first_limit is None
                else {
                    "index": first_limit,
                    "time_s": candidate[first_limit][0],
                    "delta": errors[first_limit],
                }
            ),
        }
    result["overall_pass"] = overall
    return result


def _table_metrics(
    candidate: list[dict[str, float]], legacy_rows: list[Any]
) -> dict[str, Any]:
    compared = min(len(candidate), len(legacy_rows))
    pitch_errors = [
        float(candidate[index]["pitch_command_deg"])
        - float(legacy_rows[index].modern_pitch_command_deg)
        for index in range(compared)
    ]
    bearing_errors = [
        _angle_error_deg(
            float(candidate[index]["bearing_command_deg"]),
            float(legacy_rows[index].bearing_deg),
        )
        for index in range(compared)
    ]
    return {
        "candidate_samples": len(candidate),
        "legacy_samples": len(legacy_rows),
        "compared_samples": compared,
        "sample_count_match": len(candidate) == len(legacy_rows),
        "pitch_rmse_deg": _rms(pitch_errors),
        "pitch_max_abs_deg": max(abs(value) for value in pitch_errors),
        "pitch_limit_deg": PITCH_LIMIT_DEG,
        "pitch_pass": _rms(pitch_errors) <= PITCH_LIMIT_DEG,
        "bearing_rmse_deg": _rms(bearing_errors),
        "first_pitch_delta_deg": pitch_errors[0],
        "last_pitch_delta_deg": pitch_errors[-1],
    }


def _modern_path_rows(run: Any, context: dict[str, Any]) -> list[list[float]]:
    samples = rt._generated_position_samples(run, context)
    return [
        [
            float(row["time_s"]),
            float(row["horizontal_range_m"]),
            float(row["altitude_m"]),
            float(row["speed_m_s"]),
        ]
        for row in samples
    ]


def _legacy_schedule_files(work: Path) -> dict[str, Any]:
    records: dict[str, Any] = {}
    for name in ("tetac.dat", "psic.dat", "zm.dat"):
        source = ORACLE_RAW / name
        destination = work / f"external_{name}"
        shutil.copy2(source, destination)
        records[name] = {
            "source": str(source.relative_to(ROOT)),
            "sha256": sha256(source),
            "rows": len(_numeric_rows(source, 3 if name == "zm.dat" else 2)),
        }
    return records


def _modern_schedule_files(
    work: Path, table: dict[str, Any]
) -> dict[str, Any]:
    schedule = list(table["pitch_schedule"])
    lateral = list(table["lateral_reference"])
    if len(schedule) != 132 or len(lateral) != 132:
        raise MatrixDiagnosticError(
            f"modern table must have 132 pitch/lateral rows, got {len(schedule)}/{len(lateral)}"
        )
    paths = {
        "tetac.dat": work / "external_tetac.dat",
        "psic.dat": work / "external_psic.dat",
        "zm.dat": work / "external_zm.dat",
    }
    _write_rows(
        paths["tetac.dat"],
        (
            (row["time_s"], row["legacy_pitch_state_deg"])
            for row in schedule
        ),
    )
    _write_rows(
        paths["psic.dat"],
        (
            (row["time_s"], row["legacy_relative_heading_deg"])
            for row in schedule
        ),
    )
    _write_rows(
        paths["zm.dat"],
        (
            (row["time_s"], row["lateral_position_m"], row["lateral_velocity_m_s"])
            for row in lateral
        ),
    )
    return {
        name: {
            "source": "modern_fixed_geometry_authoring_run",
            "sha256": sha256(path),
            "rows": len(_numeric_rows(path, 3 if name == "zm.dat" else 2)),
        }
        for name, path in paths.items()
    }


def _patch_legacy_for_frozen_matrix(
    path: Path,
    *,
    base_pitch_deg: float,
    launcher_elevation_deg: float,
    aiming_angle_deg: float,
) -> dict[str, Any]:
    original = path.read_text(encoding="utf-8")
    original_hash = sha256(path)
    geometry_anchor = "\t\t   Aim = 2;"
    geometry_replacement = (
        f"\t\t   Teta_launch = {launcher_elevation_deg:.12f} * d2r;\n"
        f"\t\t   Aiming_Angle = {aiming_angle_deg:.12f} * d2r;\n"
        f"\t\t   Teta0 = {base_pitch_deg:.12f};\n"
        "\t\t   Aim = 2;"
    )
    patched = _replace_once(
        original,
        geometry_anchor,
        geometry_replacement,
        "frozen launch geometry",
    )
    copy_anchor = (
        '\t\t    fclose(m_psi);\n\n'
        '            m_tetc = fopen("tetac.dat", "r");'
    )
    copy_block = """\t\t    fclose(m_psi);

            std::error_code frg_schedule_copy_error;
            const auto frg_copy = [&](const char* source, const char* destination) {
                frg_schedule_copy_error.clear();
                const bool copied = std::filesystem::copy_file(
                    source,
                    destination,
                    std::filesystem::copy_options::overwrite_existing,
                    frg_schedule_copy_error);
                if (!copied || frg_schedule_copy_error) {
                    std::fprintf(
                        stderr,
                        "FRG_MATRIX_SCHEDULE_COPY_FAIL source=%s destination=%s error=%s\\n",
                        source,
                        destination,
                        frg_schedule_copy_error.message().c_str());
                    return false;
                }
                return true;
            };
            if (!frg_copy("external_tetac.dat", "tetac.dat")
                || !frg_copy("external_psic.dat", "psic.dat")
                || !frg_copy("external_zm.dat", "zm.dat")) {
                nchoice = 9;
                return;
            }

            m_tetc = fopen("tetac.dat", "r");"""
    patched = _replace_once(
        patched,
        copy_anchor,
        copy_block,
        "external schedule injection",
    )
    patched = _replace_once(
        patched,
        "            Guidance_parameter();",
        f"            Teta0 = {base_pitch_deg:.12f}; // FRG matrix: solver disabled",
        "base-pitch solver disable",
    )
    path.write_text(patched, encoding="utf-8")
    return {
        "source": path.name,
        "original_sha256": original_hash,
        "patched_sha256": sha256(path),
        "temporary_patch": True,
        "frozen_base_pitch_deg": base_pitch_deg,
        "frozen_launcher_elevation_deg": launcher_elevation_deg,
        "frozen_aiming_angle_deg": aiming_angle_deg,
        "external_table_injection": ["tetac.dat", "psic.dat", "zm.dat"],
        "guidance_parameter_solver_disabled": True,
    }


def _run_legacy_cells(
    *,
    modern_table: dict[str, Any],
    base_pitch_deg: float,
    launcher_elevation_deg: float,
    aiming_angle_deg: float,
    timeout_s: int,
) -> tuple[dict[str, Any], dict[str, Any]]:
    legacy = discover_legacy_root(ROOT)
    compiler = shutil.which("g++")
    if compiler is None:
        raise MatrixDiagnosticError("g++ is unavailable")
    with tempfile.TemporaryDirectory(prefix="frg_longitudinal_matrix_") as temp_name:
        temp_root = Path(temp_name)
        template = temp_root / "template"
        shutil.copytree(legacy, template, symlinks=False)
        create_case_aliases(template)
        inputs = inject_inputs(ROOT, template)
        compatibility = apply_compatibility_patches(template)
        source_patch = _patch_legacy_for_frozen_matrix(
            template / "M273N.CPP",
            base_pitch_deg=base_pitch_deg,
            launcher_elevation_deg=launcher_elevation_deg,
            aiming_angle_deg=aiming_angle_deg,
        )
        binary = temp_root / "longitudinal_matrix_legacy"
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
            raise MatrixDiagnosticError(
                f"legacy matrix build failed: {build.stderr[-4000:]}"
            )
        build_record = {
            "compiler": compiler,
            "flags": list(COMPILE_FLAGS),
            "binary_sha256": sha256(binary),
            "stdout_sha256": _hash_text(build.stdout),
            "stderr_sha256": _hash_text(build.stderr),
            "source_patch": source_patch,
            "compatibility_patches": compatibility,
            "substitute_inputs": inputs,
        }
        cells: dict[str, Any] = {}
        for table_name in ("legacy_table", "modern_table"):
            print(f"FRG matrix: running legacy plant + {table_name}", flush=True)
            work = temp_root / table_name
            shutil.copytree(template, work, symlinks=False)
            schedule_record = (
                _legacy_schedule_files(work)
                if table_name == "legacy_table"
                else _modern_schedule_files(work, modern_table)
            )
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
            wall_s = time.monotonic() - started
            path_rows = _numeric_rows(work / "position.dat", 4)
            burnout_rows = _numeric_rows(work / "BurnOutVelocity.dat", 3)
            cells[f"legacy_plant__{table_name}"] = {
                "plant": "recovered_legacy_cpp_sanitized_temporary_copy",
                "table": table_name,
                "wall_time_s": wall_s,
                "phase_result": phase["result"],
                "path_rows": path_rows,
                "burnout": {
                    "time_s": burnout_rows[-1][0],
                    "speed_m_s": burnout_rows[-1][1],
                    "body_pitch_rad": burnout_rows[-1][2],
                },
                "schedule_provenance": schedule_record,
                "output_hashes": {
                    name: sha256(work / name)
                    for name in ("position.dat", "BurnOutVelocity.dat", "guidance.dat")
                },
            }
        return cells, build_record


def _run_modern_cell(
    *,
    table_name: str,
    guidance: Any,
    request: Any,
    inputs: Any,
    context: dict[str, Any],
    launcher_elevation_deg: float,
    launch_heading_deg: float,
) -> dict[str, Any]:
    if rt._design_run_dispatcher is None:
        raise MatrixDiagnosticError("modern design dispatcher is unavailable")
    print(f"FRG matrix: running modern plant + {table_name}", flush=True)
    started = time.monotonic()
    run = rt._design_run_dispatcher(
        rt._design_run_request(
            req=request,
            context=context,
            guidance_params=guidance,
            launch_pitch_deg=launcher_elevation_deg,
            launch_heading_deg=launch_heading_deg,
            duration_s=REPLAY_DURATION_S,
            reference_design_phase="generated_table_replay",
            history_min_dt_s=HISTORY_MIN_DT_S,
            launch_mode=inputs.launch_mode,
        )
    )
    wall_s = time.monotonic() - started
    terminal = rt._target_altitude_crossing(run, context)
    burnout = rt._burnout_sample(run)
    return {
        "plant": "canonical_modern_design_runner_ideal_tracking",
        "table": table_name,
        "wall_time_s": wall_s,
        "terminal_event": terminal,
        "path_rows": _modern_path_rows(run, context),
        "burnout": burnout,
        "history_samples": len(run.history or []),
    }


def execute(timeout_s: int) -> dict[str, Any]:
    if not GENERATOR_EVIDENCE.is_file():
        raise MatrixDiagnosticError(f"missing generator evidence: {GENERATOR_EVIDENCE}")
    generator_evidence = json.loads(GENERATOR_EVIDENCE.read_text(encoding="utf-8"))
    if generator_evidence.get("case_identity", {}).get("pass") is not True:
        raise MatrixDiagnosticError("generator evidence case identity is not passing")

    create_app()
    reference = rt.load_reference_trajectory(ROCKET_ID, CASE_ID)
    inputs = reference.reference_inputs
    if inputs is None:
        raise MatrixDiagnosticError("reference case has no generation inputs")
    engagement = inputs.engagement
    base_pitch_deg = float(engagement.teta0_deg)
    launcher_elevation_deg = float(engagement.launcher_elevation_deg)
    aiming_angle_deg = float(engagement.aiming_azimuth_deg)
    firing_azimuth_deg = float(engagement.firing_azimuth_deg)
    launch_heading_deg = firing_azimuth_deg - aiming_angle_deg
    request = rt.ExternalReferenceTrajectoryComparisonRequest(
        rocket_id=ROCKET_ID,
        case_id=CASE_ID,
        refinement_tolerance_m=100.0,
        refinement_max_iterations=100,
    )
    context = rt._design_target_context(request, reference)
    frozen_launch = {
        "final_launcher_elevation_deg": launcher_elevation_deg,
        "final_launch_heading_deg": launch_heading_deg,
    }

    if rt._run_dispatcher is None:
        raise MatrixDiagnosticError("modern ordinary run dispatcher is unavailable")
    print("FRG matrix: authoring modern table at frozen legacy geometry", flush=True)
    author_started = time.monotonic()
    modern_guidance, modern_table, _author_run = rt._generate_attitude_tables(
        req=request,
        inputs=inputs,
        context=context,
        launch_geometry=frozen_launch,
        dispatcher=rt._run_dispatcher,
    )
    author_wall_s = time.monotonic() - author_started
    table_metrics = _table_metrics(
        list(modern_table["pitch_schedule"]),
        list(reference.legacy_reference.attitude_schedule),
    )

    legacy_cells, legacy_build = _run_legacy_cells(
        modern_table=modern_table,
        base_pitch_deg=base_pitch_deg,
        launcher_elevation_deg=launcher_elevation_deg,
        aiming_angle_deg=aiming_angle_deg,
        timeout_s=timeout_s,
    )
    modern_cells = {
        "modern_plant__legacy_table": _run_modern_cell(
            table_name="legacy_table",
            guidance=reference.guidance_params,
            request=request,
            inputs=inputs,
            context=context,
            launcher_elevation_deg=launcher_elevation_deg,
            launch_heading_deg=launch_heading_deg,
        ),
        "modern_plant__modern_table": _run_modern_cell(
            table_name="modern_table",
            guidance=modern_guidance,
            request=request,
            inputs=inputs,
            context=context,
            launcher_elevation_deg=launcher_elevation_deg,
            launch_heading_deg=launch_heading_deg,
        ),
    }
    cells = {**legacy_cells, **modern_cells}
    oracle_path = _numeric_rows(ORACLE_RAW / "position.dat", 4)
    raw_cell_paths = {
        name: list(cell.pop("path_rows")) for name, cell in cells.items()
    }
    for name, cell in cells.items():
        cell["path_vs_legacy_oracle"] = _path_metrics(
            raw_cell_paths[name], oracle_path
        )

    # Pairwise effects.  Each contrast changes exactly one matrix axis.
    contrasts: dict[str, Any] = {}
    for contrast_name, left, right in (
        (
            "table_effect_on_legacy_plant",
            "legacy_plant__legacy_table",
            "legacy_plant__modern_table",
        ),
        (
            "table_effect_on_modern_plant",
            "modern_plant__legacy_table",
            "modern_plant__modern_table",
        ),
        (
            "plant_effect_with_legacy_table",
            "legacy_plant__legacy_table",
            "modern_plant__legacy_table",
        ),
        (
            "plant_effect_with_modern_table",
            "legacy_plant__modern_table",
            "modern_plant__modern_table",
        ),
    ):
        contrasts[contrast_name] = {
            "left": left,
            "right": right,
            "direct_path_difference": _path_metrics(
                raw_cell_paths[right], raw_cell_paths[left]
            ),
        }

    legacy_table_modern_plant_pass = cells["modern_plant__legacy_table"][
        "path_vs_legacy_oracle"
    ]["overall_pass"]
    modern_table_modern_plant_pass = cells["modern_plant__modern_table"][
        "path_vs_legacy_oracle"
    ]["overall_pass"]
    legacy_baseline_pass = cells["legacy_plant__legacy_table"][
        "path_vs_legacy_oracle"
    ]["overall_pass"]
    if legacy_table_modern_plant_pass and not modern_table_modern_plant_pass:
        attribution = "modern_table_generator_isolated"
    elif not legacy_table_modern_plant_pass:
        attribution = "modern_plant_mismatch_remains_with_legacy_table"
    else:
        attribution = "no_path_failure_reproduced"
    if not legacy_baseline_pass:
        attribution = "matrix_invalid_legacy_baseline_did_not_reproduce_oracle"

    return {
        "schema_version": 1,
        "diagnostic_id": "J-FRG-LONGITUDINAL-TABLE-PLANT-MATRIX",
        "status": "complete" if legacy_baseline_pass else "invalid",
        "claim_class": "diagnostic_isolation_only_no_tuning_no_candidate_generation",
        "case_identity": {
            "rocket_id": ROCKET_ID,
            "case_id": CASE_ID,
            "launch_index": LAUNCH_INDEX,
            "target_index": TARGET_INDEX,
        },
        "frozen_inputs": {
            "base_pitch_deg": base_pitch_deg,
            "launcher_elevation_deg": launcher_elevation_deg,
            "aiming_angle_deg": aiming_angle_deg,
            "firing_azimuth_deg": firing_azimuth_deg,
            "launch_heading_deg": launch_heading_deg,
            "solver_enabled": False,
            "acceptance_limits_unchanged": True,
        },
        "provenance": {
            "reference_json": str(REFERENCE_JSON.relative_to(ROOT)),
            "reference_json_sha256": sha256(REFERENCE_JSON),
            "generator_evidence": str(GENERATOR_EVIDENCE.relative_to(ROOT)),
            "generator_evidence_sha256": sha256(GENERATOR_EVIDENCE),
            "runner_sha256": sha256(Path(__file__)),
            "legacy_build": legacy_build,
        },
        "modern_table_authoring": {
            "wall_time_s": author_wall_s,
            "fixed_geometry": frozen_launch,
            "metrics_vs_legacy": table_metrics,
            "first_row": modern_table["pitch_schedule"][0],
            "last_row": modern_table["pitch_schedule"][-1],
        },
        "cells": cells,
        "contrasts": contrasts,
        "verdict": {
            "attribution": attribution,
            "legacy_baseline_reproduced": legacy_baseline_pass,
            "modern_plant_with_legacy_table_pass": legacy_table_modern_plant_pass,
            "modern_plant_with_modern_table_pass": modern_table_modern_plant_pass,
            "table_generator_pitch_pass": table_metrics["pitch_pass"],
            "controller_tuning_authorized": False,
            "next_action": (
                "inspect modern plant path with exact legacy table before any table or control change"
                if not legacy_table_modern_plant_pass
                else "inspect modern table authoring equations before any control change"
            ),
        },
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--timeout-seconds", type=int, default=420)
    args = parser.parse_args(argv)
    if args.timeout_seconds < 1:
        parser.error("timeout must be positive")
    try:
        report = execute(args.timeout_seconds)
    except (
        MatrixDiagnosticError,
        SyntheticChainError,
        OSError,
        subprocess.SubprocessError,
    ) as exc:
        print(
            f"FRG longitudinal matrix: FAIL: {type(exc).__name__}: {exc}",
            file=sys.stderr,
        )
        return 1
    args.output.parent.mkdir(parents=True, exist_ok=True)
    rendered = json.dumps(report, indent=2, sort_keys=True, allow_nan=False) + "\n"
    args.output.write_text(rendered, encoding="utf-8")
    print(rendered, end="")
    return 0 if report["status"] == "complete" else 2


if __name__ == "__main__":
    raise SystemExit(main())
