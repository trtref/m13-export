#!/usr/bin/env python3
"""Generate the independent BL5T1 reference and compare it to the old result.

This gate intentionally stops before the old ``m_flag=1`` pass.  It compares
only the target-to-launch solve and the open-loop ``tetac/psic/zm`` tables.
Position replay, burnout/guidance linearisation, PID and actuator dynamics are
deferred and cannot make this gate green or red.
"""

from __future__ import annotations

import argparse
import hashlib
import inspect
import json
import math
import sys
from pathlib import Path
from typing import Any, Callable

from fastapi import HTTPException
import yaml


ROOT = Path(__file__).resolve().parents[1]
PY_GLUE = ROOT / "py_glue"
if str(PY_GLUE) not in sys.path:
    sys.path.insert(0, str(PY_GLUE))

from m13_py.server import reference_trajectory as rt
from m13_py.server import catalog_scenarios, scenario_run_builder
from m13_py.server.app import create_app
import m13_py


ROCKET_ID = "rocket_canard_warhead_raj"
CASE_ID = "raj_v4_bl5t1"
DEFAULT_REPORT = (
    ROOT / "data/reference_baselines/frg_generated_reference_comparison_v1.json"
)
FAST_BUILD_EVIDENCE = (
    ROOT / "data/reference_baselines/frg_fast_native_build_v1.json"
)
FAST_RUNNER_PROFILE = "frg-optimized-deterministic-v1"
_ZERO_DIFFERENCE_EPS = 1.0e-12
PARITY_LIMITS_PATH = ROOT / "docs/system/FRG_PARITY_LIMITS.yaml"


def _file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _stable_json_sha256(value: Any) -> str:
    encoded = json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def phase_2_6a_limits_evidence(
    path: Path = PARITY_LIMITS_PATH,
) -> dict[str, Any]:
    """Load the frozen diagnostic limits without promoting them to acceptance."""

    if not path.is_file():
        raise ValueError(f"Phase 2.6A limits file is missing: {path}")
    payload = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError("Phase 2.6A limits root must be a mapping")
    qualification = payload.get("qualification")
    raw_limits = payload.get("diagnostic_limits")
    event_contract = payload.get("event_contract")
    if not isinstance(qualification, dict) or not isinstance(raw_limits, dict):
        raise ValueError(
            "Phase 2.6A limits require qualification and diagnostic_limits mappings"
        )
    if qualification.get("status") != "not_qualified":
        raise ValueError(
            "this gate only supports the documented not-qualified Phase 2.6A "
            "state; qualified limits require the full §4.3 derivation"
        )
    resolved: dict[str, float] = {}
    for metric, entry in raw_limits.items():
        if not isinstance(entry, dict) or not isinstance(
            entry.get("value"), (int, float)
        ):
            raise ValueError(f"diagnostic limit {metric!r} has no numeric value")
        resolved[str(metric)] = float(entry["value"])
    if resolved != {
        key: float(value)
        for key, value in rt._INDEPENDENT_REFERENCE_LIMITS.items()
    }:
        raise ValueError(
            "FRG_PARITY_LIMITS.yaml diagnostic values drifted from the runtime "
            "comparator"
        )
    return {
        "path": str(path.relative_to(ROOT)),
        "sha256": _file_sha256(path),
        "qualification": qualification,
        "diagnostic_limits": raw_limits,
        "event_contract": event_contract,
        "resolved_values": resolved,
    }


def fast_native_runner_boundary(
    *,
    build_evidence_path: Path = FAST_BUILD_EVIDENCE,
    native_module: Any | None = None,
) -> dict[str, Any]:
    """Fail closed unless the active module is the sealed optimized build."""

    module = native_module if native_module is not None else m13_py.jihad_py
    module_path = Path(str(getattr(module, "__file__", "")))
    profile = str(getattr(module, "__reference_runner_profile__", "standard"))
    errors: list[str] = []
    module_sha256: str | None = None
    if not module_path.is_file():
        errors.append("active native module path is missing")
    else:
        module_sha256 = _file_sha256(module_path)
    if profile != FAST_RUNNER_PROFILE:
        errors.append(
            f"active native profile is {profile!r}, expected {FAST_RUNNER_PROFILE!r}"
        )

    evidence: dict[str, Any] = {}
    if not build_evidence_path.is_file():
        errors.append(f"build evidence is missing: {build_evidence_path}")
    else:
        try:
            loaded = json.loads(build_evidence_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                evidence = loaded
            else:
                errors.append("build evidence root is not an object")
        except (OSError, json.JSONDecodeError) as exc:
            errors.append(f"build evidence is unreadable: {exc}")
    if evidence:
        if evidence.get("status") != "pass":
            errors.append("build evidence status is not pass")
        if evidence.get("profile") != FAST_RUNNER_PROFILE:
            errors.append("build evidence profile does not match the required profile")
        sealed_sha256 = (evidence.get("module") or {}).get("sha256")
        if sealed_sha256 != module_sha256:
            errors.append("active native module hash does not match build evidence")

    return {
        "status": "pass" if not errors else "fail",
        "required_profile": FAST_RUNNER_PROFILE,
        "active_profile": profile,
        "active_module_path": str(module_path),
        "active_module_sha256": module_sha256,
        "build_evidence_path": str(build_evidence_path),
        "errors": errors,
    }


def _angle_delta_deg(candidate: float, oracle: float) -> float:
    return (candidate - oracle + 180.0) % 360.0 - 180.0


def _scalar_delta(candidate: float, oracle: float) -> float:
    return candidate - oracle


def _compare_rows(
    *,
    candidate_rows: list[dict[str, Any]],
    oracle_rows: list[dict[str, Any]],
    fields: list[
        tuple[
            str,
            str,
            str,
            float | None,
            Callable[[float, float], float],
        ]
    ],
) -> dict[str, Any]:
    compared = min(len(candidate_rows), len(oracle_rows))
    field_reports: dict[str, Any] = {}
    for label, candidate_key, oracle_key, limit, delta_fn in fields:
        deltas: list[float] = []
        first_difference: dict[str, Any] | None = None
        first_limit_exceedance: dict[str, Any] | None = None
        for index in range(compared):
            candidate = float(candidate_rows[index][candidate_key])
            oracle = float(oracle_rows[index][oracle_key])
            delta = float(delta_fn(candidate, oracle))
            deltas.append(delta)
            row = {
                "index": index,
                "time_s": float(
                    candidate_rows[index].get(
                        "time_s", oracle_rows[index].get("time_s", math.nan)
                    )
                ),
                "candidate": candidate,
                "oracle": oracle,
                "delta": delta,
            }
            if first_difference is None and abs(delta) > _ZERO_DIFFERENCE_EPS:
                first_difference = row
            if (
                limit is not None
                and first_limit_exceedance is None
                and abs(delta) > limit
            ):
                first_limit_exceedance = row
        field_reports[label] = {
            "limit": limit,
            "rmse": (
                math.sqrt(sum(delta * delta for delta in deltas) / len(deltas))
                if deltas
                else None
            ),
            "max_abs": max((abs(delta) for delta in deltas), default=None),
            "first_difference": first_difference,
            "first_limit_exceedance": first_limit_exceedance,
        }
    return {
        "candidate_samples": len(candidate_rows),
        "oracle_samples": len(oracle_rows),
        "compared_samples": compared,
        "sample_count_match": len(candidate_rows) == len(oracle_rows),
        "first_missing_or_extra_index": (
            None if len(candidate_rows) == len(oracle_rows) else compared
        ),
        "fields": field_reports,
    }


def generation_dependency_boundary() -> dict[str, Any]:
    """Prove that candidate producers cannot receive the saved output arrays."""

    producers = (
        rt._solve_launch_geometry,
        rt._generate_attitude_tables,
    )
    reports: list[dict[str, Any]] = []
    forbidden_tokens = (".legacy_reference", "_attitude_table_parity", "ref.")
    for producer in producers:
        signature = inspect.signature(producer)
        source = inspect.getsource(producer)
        violations = [token for token in forbidden_tokens if token in source]
        reports.append(
            {
                "producer": producer.__name__,
                "parameters": list(signature.parameters),
                "receives_case_inputs_only": (
                    "inputs" in signature.parameters
                    and "ref" not in signature.parameters
                ),
                "forbidden_oracle_accesses": violations,
            }
        )
    passed = all(
        row["receives_case_inputs_only"] and not row["forbidden_oracle_accesses"]
        for row in reports
    )
    return {
        "status": "pass" if passed else "fail",
        "policy": (
            "candidate producers receive ReferenceCaseInputs; saved legacy arrays "
            "enter only the post-generation comparator"
        ),
        "producers": reports,
    }


def compare_generated_response(response: rt.ReferenceTrajectoryResponse) -> dict[str, Any]:
    generation = response.generation
    if not isinstance(generation, dict):
        raise ValueError("modern generator returned no generation payload")
    generated = generation.get("generated_reference")
    if not isinstance(generated, dict):
        raise ValueError("modern generator returned no generated_reference payload")

    legacy = response.legacy_reference.model_dump(mode="json")
    target_site = generation.get("target_site") or {}
    firing_azimuth_deg = float(target_site["azimuth_deg"])
    oracle_attitude = []
    for row in legacy.get("attitude_schedule") or []:
        oracle_attitude.append(
            {
                **row,
                "legacy_relative_heading_deg": rt._legacy_serialized_three_decimals(
                    _angle_delta_deg(firing_azimuth_deg, float(row["bearing_deg"]))
                ),
            }
        )
    limits = phase_2_6a_limits_evidence()
    diagnostic = limits["resolved_values"]
    candidate_attitude = list(
        generated.get("authored_attitude_state_table") or []
    )
    candidate_lateral = list(generated.get("lateral_samples") or [])
    oracle_lateral = list(legacy.get("zm_samples") or [])
    attitude = _compare_rows(
        candidate_rows=candidate_attitude,
        oracle_rows=oracle_attitude,
        fields=[
            (
                "time_s",
                "time_s",
                "time_s",
                diagnostic["time_max_abs_s"],
                _scalar_delta,
            ),
            (
                "tetac_deg",
                "legacy_pitch_state_deg",
                "legacy_y19_deg",
                diagnostic["tetac_rmse_deg"],
                _scalar_delta,
            ),
            (
                "psic_deg",
                "legacy_relative_heading_deg",
                "legacy_relative_heading_deg",
                diagnostic["psic_rmse_deg"],
                _scalar_delta,
            ),
        ],
    )
    lateral = _compare_rows(
        candidate_rows=candidate_lateral,
        oracle_rows=oracle_lateral,
        fields=[
            (
                "time_s",
                "time_s",
                "time_s",
                diagnostic["time_max_abs_s"],
                _scalar_delta,
            ),
            (
                "crossrange_position_m",
                "lateral_position_m",
                "zm_col2",
                diagnostic["zm_position_rmse_m"],
                _scalar_delta,
            ),
            (
                "crossrange_velocity_m_s",
                "lateral_velocity_m_s",
                "zm_col3",
                diagnostic["zm_velocity_rmse_m_s"],
                _scalar_delta,
            ),
        ],
    )
    row_count = min(
        len(candidate_attitude),
        len(oracle_attitude),
        len(candidate_lateral),
        len(oracle_lateral),
    )
    row_evaluations: list[dict[str, Any]] = []
    for index in range(row_count):
        candidate_attitude_row = candidate_attitude[index]
        oracle_attitude_row = oracle_attitude[index]
        candidate_lateral_row = candidate_lateral[index]
        oracle_lateral_row = oracle_lateral[index]
        candidate_time_s = float(candidate_attitude_row["time_s"])
        oracle_time_s = float(oracle_attitude_row["time_s"])
        candidate_tetac = float(
            candidate_attitude_row["legacy_pitch_state_deg"]
        )
        oracle_tetac = float(oracle_attitude_row["legacy_y19_deg"])
        candidate_psic = float(
            candidate_attitude_row["legacy_relative_heading_deg"]
        )
        oracle_psic = float(
            oracle_attitude_row["legacy_relative_heading_deg"]
        )
        candidate_zm_position = float(
            candidate_lateral_row["lateral_position_m"]
        )
        oracle_zm_position = float(oracle_lateral_row["zm_col2"])
        candidate_zm_velocity = float(
            candidate_lateral_row["lateral_velocity_m_s"]
        )
        oracle_zm_velocity = float(oracle_lateral_row["zm_col3"])
        row_evaluations.append(
            {
                "index": index,
                "time_s": {
                    "candidate": candidate_time_s,
                    "oracle": oracle_time_s,
                    "delta": candidate_time_s - oracle_time_s,
                },
                "tetac_deg": {
                    "candidate": candidate_tetac,
                    "oracle": oracle_tetac,
                    "delta": candidate_tetac - oracle_tetac,
                },
                "psic_deg": {
                    "candidate": candidate_psic,
                    "oracle": oracle_psic,
                    "delta": _angle_delta_deg(candidate_psic, oracle_psic),
                },
                "zm_position_m": {
                    "candidate": candidate_zm_position,
                    "oracle": oracle_zm_position,
                    "delta": candidate_zm_position - oracle_zm_position,
                },
                "zm_velocity_m_s": {
                    "candidate": candidate_zm_velocity,
                    "oracle": oracle_zm_velocity,
                    "delta": candidate_zm_velocity - oracle_zm_velocity,
                },
            }
        )
    dependency = generation_dependency_boundary()
    acceptance = generation.get("acceptance") or {}
    authority = generation.get("actuator_authority_and_events") or {}
    identity_pass = response.rocket_id == ROCKET_ID and response.case_id == CASE_ID
    overall_pass = (
        bool(acceptance.get("overall_pass"))
        and identity_pass
        and dependency["status"] == "pass"
        and authority.get("overall_pass") is True
    )
    return {
        "schema_version": 2,
        "gate_id": "J-FRG-INDEPENDENT-REFERENCE-EQUIVALENCE",
        "status": "pass" if overall_pass else "fail",
        "case_identity": {
            "rocket_id": response.rocket_id,
            "case_id": response.case_id,
            "legacy_case": response.legacy_case,
            "expected_rocket_id": ROCKET_ID,
            "expected_case_id": CASE_ID,
            "pass": identity_pass,
        },
        "dependency_boundary": dependency,
        "limits_evidence": limits,
        "generation_status": generation.get("status"),
        "authoring_pass_sequence": generation.get("authoring_pass_sequence"),
        "launch_geometry_solution": generation.get("launch_geometry_solution"),
        "parity": generation.get("parity"),
        "acceptance": acceptance,
        "actuator_authority_and_events": authority,
        "component_first_differences": {
            "attitude_schedule": attitude,
            "lateral_reference": lateral,
        },
        "all_row_evaluations": {
            "evaluated_rows": row_count,
            "complete_132_row_contract": (
                row_count == 132
                and attitude["sample_count_match"]
                and lateral["sample_count_match"]
            ),
            "rows_sha256": _stable_json_sha256(row_evaluations),
            "rows": row_evaluations,
        },
        "deferred_closed_loop": {
            "status": "excluded_from_this_gate",
            "components": [
                "Teta0 refinement",
                "position.dat",
                "BurnOutVelocity.dat",
                "guidance.dat",
                "PID/PilotGain/AutoPilot",
                "fin/servo actuation",
            ],
            "source": generation.get("closed_loop_replay"),
        },
    }


def _catalog_ui_generation_inputs(
    *,
    max_iterations: int,
) -> tuple[
    rt.ReferenceTrajectoryGenerateRequest,
    rt.ReferenceTrajectoryGenerateRequest,
    dict[str, Any],
]:
    """Compile locked catalog and untouched UI fork through production paths."""

    reference = catalog_scenarios.build_catalog_scenario(
        ROCKET_ID,
        catalog_scenarios.CatalogScenarioCreate(mode="reference"),
    )
    forked = catalog_scenarios.build_catalog_scenario(
        ROCKET_ID,
        catalog_scenarios.CatalogScenarioCreate(mode="customize"),
    )
    reference_run = scenario_run_builder.build_run_request(reference)
    forked_run = scenario_run_builder.build_run_request(forked)
    reference_run_json = reference_run.model_dump(mode="json")
    forked_run_json = forked_run.model_dump(mode="json")
    run_differences = sorted(
        key
        for key in set(reference_run_json) | set(forked_run_json)
        if reference_run_json.get(key) != forked_run_json.get(key)
    )
    if run_differences:
        raise ValueError(
            "locked catalog and untouched UI fork compile different RunRequest "
            f"fields: {run_differences}"
        )

    def mission_request(scenario: Any, compiled: Any) -> dict[str, Any]:
        mission = scenario.mission_draft
        launch = mission.get("launchSite") or {}
        target = mission.get("target") or {}
        pose = compiled.target_pose.model_dump(mode="json")
        return {
            "rocket_model_id": ROCKET_ID,
            "mission_type": "ballistic",
            "launch_site": {
                "lat_rad": math.radians(float(launch["lat_deg"])),
                "lon_rad": math.radians(float(launch["lon_deg"])),
                "alt_m": float(launch["alt_m"]),
            },
            "target": {
                "kind": "stationary",
                "lat_rad": math.radians(float(target["lat_deg"])),
                "lon_rad": math.radians(float(target["lon_deg"])),
                "alt_m": float(target["alt_m"]),
            },
            "target_pose": pose,
            "env": {
                "atmosphere_profile_id": compiled.atmosphere_profile_id,
            },
            # The operational generator consumes the mission-owned launcher
            # selection and physical configuration.  Omitting this field made
            # the comparison helper exercise an obsolete pre-Page-2.3 shape
            # even though the real UI already forwards launch_mode.
            "launch_mode": mission.get("launchMode"),
        }

    def generation_request(scenario: Any, compiled: Any) -> Any:
        return rt.ReferenceTrajectoryGenerateRequest(
            rocket_id=ROCKET_ID,
            case_id=CASE_ID,
            mission_solve_request=mission_request(scenario, compiled),
            refinement_tolerance_m=100.0,
            refinement_max_iterations=max_iterations,
            enable_high_mach_corrections=(
                compiled.enable_high_mach_corrections
            ),
        )

    reference_generation = generation_request(reference, reference_run)
    fork_generation = generation_request(forked, forked_run)
    reference_generation_json = reference_generation.model_dump(mode="json")
    fork_generation_json = fork_generation.model_dump(mode="json")
    generation_equal = reference_generation_json == fork_generation_json
    if not generation_equal:
        raise ValueError(
            "locked catalog and untouched UI fork produce different reference "
            "generation inputs"
        )
    input_hash = _stable_json_sha256(reference_generation_json)
    return (
        reference_generation,
        fork_generation,
        {
            "status": "input_match",
            "production_scenario_compiler": (
                "catalog_scenarios.build_catalog_scenario -> "
                "scenario_run_builder.build_run_request"
            ),
            "run_request_sha256": _stable_json_sha256(reference_run_json),
            "run_request_differences": run_differences,
            "reference_generation_request_sha256": input_hash,
            "reference_generation_inputs_exact": generation_equal,
            "reference_mode": reference.kind,
            "fork_mode": forked.kind,
            "fork_unmodified": True,
        },
    )


def _execute_generation(
    request: (
        rt.ReferenceTrajectoryGenerateRequest
        | rt.ExternalReferenceTrajectoryComparisonRequest
    ),
) -> rt.ReferenceTrajectoryResponse:
    if isinstance(
        request,
        rt.ExternalReferenceTrajectoryComparisonRequest,
    ):
        return rt.generate_external_reference_comparison(request)
    return rt.generate_reference_trajectory(request)


def _catalog_ui_fork_execution_proof(
    *,
    max_iterations: int,
) -> dict[str, Any]:
    reference_request, fork_request, proof = _catalog_ui_generation_inputs(
        max_iterations=max_iterations
    )
    reference_response = _execute_generation(reference_request)
    fork_response = _execute_generation(fork_request)
    reference_json = reference_response.model_dump(mode="json")
    fork_json = fork_response.model_dump(mode="json")
    reference_hash = _stable_json_sha256(reference_json)
    fork_hash = _stable_json_sha256(fork_json)
    exact = reference_json == fork_json
    reference_generation = reference_response.generation or {}
    fork_generation = fork_response.generation or {}
    solution_equal = (
        reference_generation.get("launch_geometry_solution")
        == fork_generation.get("launch_geometry_solution")
    )
    tables_equal = (
        reference_generation.get("generated_reference")
        == fork_generation.get("generated_reference")
    )
    verdict_equal = (
        reference_generation.get("acceptance")
        == fork_generation.get("acceptance")
    )
    passed = exact and solution_equal and tables_equal and verdict_equal
    return {
        **proof,
        "status": "pass" if passed else "fail",
        "responses_exact": exact,
        "reference_response_sha256": reference_hash,
        "fork_response_sha256": fork_hash,
        "launch_solution_exact": solution_equal,
        "tables_exact": tables_equal,
        "verdict_exact": verdict_equal,
        "reference_launch_solution": reference_generation.get(
            "launch_geometry_solution"
        ),
        "fork_launch_solution": fork_generation.get(
            "launch_geometry_solution"
        ),
        "reference_verdict": reference_generation.get("acceptance"),
        "fork_verdict": fork_generation.get("acceptance"),
    }


def run_generation(*, max_iterations: int = 100) -> dict[str, Any]:
    fast_runner = fast_native_runner_boundary()
    if fast_runner["status"] != "pass":
        raise RuntimeError(
            "FRG reference gate requires the sealed optimized native runner; "
            "run: python3 tools/build_frg_fast_native.py; "
            + "; ".join(fast_runner["errors"])
        )
    create_app()  # Installs the ordinary and isolated design dispatchers.
    canonical_request = rt.ExternalReferenceTrajectoryComparisonRequest(
        rocket_id=ROCKET_ID,
        case_id=CASE_ID,
        refinement_tolerance_m=100.0,
        refinement_max_iterations=max_iterations,
    )
    response = _execute_generation(canonical_request)
    report = compare_generated_response(response)
    catalog_ui = _catalog_ui_fork_execution_proof(
        max_iterations=max_iterations
    )
    generation = response.generation or {}
    parity = generation.get("parity") or {}
    diagnostic = parity.get("engineering_acceptance") or {}
    exact_gill = parity.get("exact_acceptance") or {}
    authority = generation.get("actuator_authority_and_events") or {}
    limits = report["limits_evidence"]
    launch = generation.get("launch_geometry_solution") or {}
    row_contract = parity.get("sample_contract") or {}
    blockers: list[str] = []
    if launch.get("status") != "converged":
        blockers.append("target_to_launch_not_converged")
    if not bool(diagnostic.get("overall_pass")):
        blockers.append("frozen_diagnostic_limits_failed")
    if not bool(authority.get("overall_pass")):
        blockers.append("m_flag_zero_authority_not_proven")
    if catalog_ui.get("status") != "pass":
        blockers.append("catalog_ui_fork_parity_failed")
    qualification = limits["qualification"]
    if not bool(qualification.get("acceptance_eligible")):
        blockers.append("qualified_numerical_limits_not_available")
    phase_pass = not blockers
    report["phase_2_6a_verdict"] = {
        "status": "pass" if phase_pass else "fail",
        "overall_pass": phase_pass,
        "formal_numerical_parity_evaluation_status": qualification.get(
            "formal_evaluation_status"
        ),
        "blockers": blockers,
        "launch_solution_converged": launch.get("status") == "converged",
        "all_table_rows_and_times_evaluated": (
            row_contract.get("time_grid_exact") is not None
            and all(
                value == row_contract.get("expected_samples")
                for value in (row_contract.get("lengths") or {}).values()
            )
        ),
        "zero_actuator_authority_pass": authority.get("overall_pass") is True,
        "catalog_ui_fork_parity_pass": catalog_ui.get("status") == "pass",
        "historical_gill_exact_comparison": {
            "status": exact_gill.get("status"),
            "overall_pass": exact_gill.get("overall_pass"),
            "controls_verdict": False,
            "policy": "historical evidence only; Gill runtime remains removed",
        },
    }
    report["catalog_locked_vs_untouched_ui_fork"] = catalog_ui
    report["status"] = "pass" if phase_pass else "fail"
    report["execution"] = {
        "requested_max_iterations": max_iterations,
        "generator": "POST /api/reference-trajectories/generate implementation",
        "total_physical_generations": 3,
        "wall_clock_fields": "excluded_for_byte_reproducible_evidence",
    }
    report["fast_native_runner"] = fast_runner
    return report


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(payload, indent=2, sort_keys=True, allow_nan=False) + "\n",
        encoding="utf-8",
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--max-iterations", type=int, default=100)
    parser.add_argument("--output", type=Path, default=DEFAULT_REPORT)
    args = parser.parse_args(argv)
    try:
        report = run_generation(max_iterations=args.max_iterations)
    except HTTPException as exc:
        report = {
            "schema_version": 1,
            "gate_id": "J-FRG-INDEPENDENT-REFERENCE-EQUIVALENCE",
            "status": "error",
            "error": {
                "type": "HTTPException",
                "status_code": exc.status_code,
                "detail": exc.detail,
            },
            "dependency_boundary": generation_dependency_boundary(),
        }
    except Exception as exc:  # allow-silent-except: error report is persisted and exit code is nonzero (J-AUTH-SECURITY-CLOSURE)
        report = {
            "schema_version": 1,
            "gate_id": "J-FRG-INDEPENDENT-REFERENCE-EQUIVALENCE",
            "status": "error",
            "error": {"type": type(exc).__name__, "detail": str(exc)},
            "dependency_boundary": generation_dependency_boundary(),
        }
    _write_json(args.output, report)
    print(json.dumps(report, indent=2, sort_keys=True, allow_nan=False))
    return 0 if report["status"] == "pass" else 1


if __name__ == "__main__":
    raise SystemExit(main())
