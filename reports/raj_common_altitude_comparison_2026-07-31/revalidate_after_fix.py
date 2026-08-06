"""Revalidate the repaired Raj UI-shaped generation and full-run path.

The legacy source tree is read-only.  New modern artifacts are written beside
the pre-existing temporary evidence under distinct ``*_after_fix`` names, so
the earlier comparison remains available byte-for-byte.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import time
from pathlib import Path
from statistics import fmean
from typing import Any

from fastapi.testclient import TestClient

from m13_py.server import catalog_scenarios, rockets, scenario_run_builder
from m13_py.server.app import create_app
from m13_py.server.reference_trajectory import ReferenceTrajectoryResponse
from m13_py.server.reference_trajectory import RajChoice3GeneratorSettings


ROCKET_ID = "rocket_canard_warhead_raj"
CASE_ID = "mission_generated_v1"
REPORT_ROOT = Path(__file__).resolve().parent
EXECUTION_ROOT = Path(
    os.environ.get(
        "RAJ_COMPARISON_OUTPUT_ROOT",
        str(REPORT_ROOT / "evidence_after_fix"),
    )
)
GENERATED_PATH = EXECUTION_ROOT / "modern_generated_after_fix.json"
RUN_RESULT_PATH = EXECUTION_ROOT / "modern_full_result_after_fix.json"
COMPARISON_PATH = EXECUTION_ROOT / "post_fix_comparison.json"
LEGACY_ROOT = Path(
    os.environ.get(
        "RAJ_COMPARISON_LEGACY_ROOT",
        str(EXECUTION_ROOT / "legacy"),
    )
)
PRIOR_COMPARISON_PATH = REPORT_ROOT / "comparison.json"


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _read_numeric_rows(path: Path) -> list[list[float]]:
    return [
        [float(value) for value in line.split()]
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def _channel_metrics(
    legacy: list[float], modern: list[float]
) -> dict[str, float]:
    if len(legacy) != len(modern) or not legacy:
        raise RuntimeError("comparison channels must be non-empty and aligned")
    errors = [new - old for old, new in zip(legacy, modern, strict=True)]
    rmse = math.sqrt(fmean(value * value for value in errors))
    span = max(legacy) - min(legacy)
    similarity = 100.0 if span == 0.0 and rmse == 0.0 else 0.0
    if span > 0.0:
        similarity = max(0.0, 100.0 * (1.0 - rmse / span))
    return {
        "similarity_pct": similarity,
        "rmse": rmse,
        "max_abs_difference": max(abs(value) for value in errors),
        "mean_signed_difference": fmean(errors),
    }


def _build_reference_request() -> tuple[dict[str, Any], dict[str, Any]]:
    scenario = catalog_scenarios.build_catalog_scenario(
        ROCKET_ID,
        catalog_scenarios.CatalogScenarioCreate(mode="customize"),
    )
    draft = scenario.mission_draft
    launch = draft["launchSite"]
    target = draft["target"]
    launch_setup = draft["launchSetup"]
    profile_id = draft["environment"]["atmosphereProfileId"]
    reference_input = {
        "rocket_model_id": ROCKET_ID,
        "launch_site": {
            "lat_rad": math.radians(float(launch["lat_deg"])),
            "lon_rad": math.radians(float(launch["lon_deg"])),
            "alt_m": float(launch["alt_m"]),
        },
        "launch_setup": {
            "elevation_deg": float(launch_setup["elevation_deg"]),
            "azimuth_mode": launch_setup.get("azimuth_mode", "target"),
            "azimuth_deg": float(launch_setup["azimuth_deg"]),
            "aiming_azimuth_offset_deg": float(
                launch_setup["aiming_azimuth_offset_deg"]
            ),
        },
        "target": {
            "kind": "stationary",
            "lat_rad": math.radians(float(target["lat_deg"])),
            "lon_rad": math.radians(float(target["lon_deg"])),
            "alt_m": float(target["alt_m"]),
            "cep_required_m": float(target["cep_m"]),
            "facility": target.get("facility", ""),
        },
        "mission_type": "ballistic",
        "env": {
            "wind_ned": [0.0, 0.0, 0.0],
            "density_factor": 1.0,
            "temperature_offset_K": 0.0,
            "atmosphere_profile_id": profile_id,
        },
        "constraints": {
            "max_q_pa": 0.0,
            "max_g": 0.0,
            "geofence_radius_m": 0.0,
        },
        "mass_override": None,
        "stages_override": None,
        "reference_authoring": {
            "cp_shift_m": float(
                rockets.get_properties(ROCKET_ID).reference_authoring_cp_shift_m
            )
        },
        "launch_mode": draft["launchMode"],
    }
    # Preserve the two operator changes used by the legacy comparison without
    # depending on an ephemeral /tmp response.  All other values come from the
    # same request/UI defaults that the production endpoint validates.
    settings = RajChoice3GeneratorSettings(
        launcher_far_pitch_gain=16.5,
        base_pitch_stage1_gain=7.7,
    ).model_dump(mode="json")
    request = {
        "rocket_id": ROCKET_ID,
        "case_id": CASE_ID,
        "mission_solve_request": reference_input,
        "enable_high_mach_corrections": False,
        "refinement_tolerance_m": 100.0,
        "refinement_max_iterations": 100,
        "generator_settings": settings,
        "stages_override": None,
        "geometry_override": None,
        "wing_override": None,
        "mass_override": None,
    }
    return request, draft


def _project_reference_into_scenario(
    reference: ReferenceTrajectoryResponse,
    draft: dict[str, Any],
) -> catalog_scenarios.CatalogScenarioResponse:
    generation = reference.generation
    package = reference.reference_package
    if generation is None or package is None:
        raise RuntimeError("generated reference package is incomplete")
    times = list(reference.guidance_params.pitch_program_schedule_s)
    pitches = list(reference.guidance_params.pitch_program_schedule_deg)
    bearings = list(
        reference.guidance_params.pitch_program_bearing_schedule_deg
    )
    lateral = package.lateral_reference
    lateral_samples = lateral.samples_data
    burnout_samples = package.burnout_reference.samples_data
    completeness = package.completeness
    runtime_acceptance = generation["guidance_reference_runtime_acceptance"]
    binding = {
        "schema": "jih-m13-guidance-reference-package-binding.v1",
        "rocketId": reference.rocket_id,
        "caseId": reference.case_id,
        "artifactSha256": generation["generation_artifact_sha256"],
        "sourceArtifactSha256": generation["source_artifact_sha256"],
        "missionSolveRequestSha256": generation[
            "mission_solve_request_sha256"
        ],
        "runtimeAcceptance": runtime_acceptance,
        "readyForGuidanceReplay": completeness.ready_for_guidance_replay,
        "readyForControlTuningReference": (
            completeness.ready_for_control_tuning_reference
        ),
        "appliedComponents": [
            "attitude_schedule",
            "lateral_reference",
            "burnout_reference",
        ],
        "missingComponents": list(completeness.partial)
        + list(completeness.missing),
    }
    scenario = catalog_scenarios.build_catalog_scenario(
        ROCKET_ID,
        catalog_scenarios.CatalogScenarioCreate(mode="customize"),
    )
    if scenario.mission_draft != draft:
        raise RuntimeError("catalog mission changed during reference generation")
    gnc_draft = dict(scenario.gnc_draft)
    guidance = dict(gnc_draft.get("guidance") or {})
    if not guidance:
        guidance = {
            "program": [
                {
                    "lawId": "pitch-program",
                    "guard": "burnout",
                    "guardValue": None,
                },
                {
                    "lawId": "passthrough",
                    "guard": "flight_phase_reached",
                    "guardValue": 11,
                },
                {"lawId": "apn", "guard": "manual", "guardValue": None},
            ],
            "pnGain": 4,
        }
    guidance.update(
        {
            "pitchProgramMode": "tabulated",
            "pitchSchedule": [
                {"timeS": t, "pitchDeg": p, "bearingDeg": b}
                for t, p, b in zip(times, pitches, bearings, strict=True)
            ],
        }
    )
    # This mirrors buildMissionGuidanceReferencePatch(): generated tables are
    # merged into the existing UI-authored FRG policy.  Replacing the object
    # would silently discard stage-machine causal semantics and control gains.
    frg_params = dict(gnc_draft.get("frgParams") or {})
    frg_params.update(
        {
            "boost_pitch_schedule_s": times,
            "boost_pitch_schedule_deg": pitches,
            "boost_bearing_schedule_deg": bearings,
            "boost_pre_table_pitch_hold_deg": (
                package.attitude_schedule.pre_table_pitch_hold_deg
            ),
            "boost_pre_table_bearing_hold_deg": (
                package.attitude_schedule.pre_table_bearing_hold_deg
            ),
            "boost_lateral_schedule_s": [
                value["time_s"] for value in lateral_samples
            ],
            "boost_lateral_position_m": [
                value["lateral_position_m"] for value in lateral_samples
            ],
            "boost_lateral_velocity_m_s": [
                value["lateral_velocity_m_s"] for value in lateral_samples
            ],
            "boost_lateral_k_vz": lateral.k_vz,
            "boost_lateral_firing_azimuth_deg": lateral.firing_azimuth_deg,
            "boost_lateral_cross_track_sign": lateral.cross_track_sign,
            "boost_burnout_reference_speed_mps": burnout_samples[0][
                "speed_m_s"
            ],
        }
    )
    gnc_draft.update(
        {
            "guidanceReferencePackage": binding,
            "guidance": guidance,
            "frgParams": frg_params,
        }
    )
    return scenario.model_copy(update={"gnc_draft": gnc_draft})


def _trace_transition_evidence(trace: list[dict[str, Any]]) -> list[dict[str, Any]]:
    evidence: list[dict[str, Any]] = []
    previous_phase: int | None = None
    for index, row in enumerate(trace):
        frg = (row.get("guidance") or {}).get("frg_reference")
        if not isinstance(frg, dict):
            continue
        phase = int(frg["phase"])
        if previous_phase is not None and phase != previous_phase:
            for probe_index in range(max(0, index - 1), min(len(trace), index + 2)):
                probe = trace[probe_index]
                probe_frg = (probe.get("guidance") or {}).get("frg_reference")
                if not isinstance(probe_frg, dict):
                    continue
                evidence.append(
                    {
                        "transition_index": index,
                        "sample_index": probe_index,
                        "t_s": probe.get("t"),
                        "flight_phase": probe.get("flight_phase"),
                        "frg_phase": probe_frg.get("phase"),
                        "effective_qbar_pa": probe_frg.get("effective_qbar_pa"),
                        "guidance_qbar_pa": probe_frg.get("guidance_qbar_pa"),
                        "guidance_qbar_sample_boundary": probe_frg.get(
                            "guidance_qbar_sample_boundary"
                        ),
                        "pressure_regime": probe_frg.get("pressure_regime"),
                        "active_gains": probe_frg.get("active_gains"),
                    }
                )
            if len(evidence) >= 18:
                break
        previous_phase = phase
    return evidence


def _generator_comparison(reference: ReferenceTrajectoryResponse) -> dict[str, Any]:
    required = [LEGACY_ROOT / name for name in ("tetac.dat", "psic.dat", "zm.dat")]
    missing = [str(path) for path in required if not path.is_file()]
    if missing:
        return {
            "status": "not_performed",
            "reason": (
                "no same-input isolated legacy table bundle was supplied; "
                "the preserved external comparison remains in comparison.json"
            ),
            "missing_inputs": missing,
            "generated_artifact_sha256": reference.generation[
                "generation_artifact_sha256"
            ],
        }
    legacy_tetac = _read_numeric_rows(LEGACY_ROOT / "tetac.dat")
    legacy_psic = _read_numeric_rows(LEGACY_ROOT / "psic.dat")
    legacy_zm = _read_numeric_rows(LEGACY_ROOT / "zm.dat")
    teta0 = float(reference.reference_inputs.engagement.teta0_deg)
    firing = float(reference.reference_inputs.engagement.firing_azimuth_deg)
    modern_tetac = [
        value - teta0
        for value in reference.guidance_params.pitch_program_schedule_deg
    ]
    modern_psic = [
        firing - value
        for value in reference.guidance_params.pitch_program_bearing_schedule_deg
    ]
    lateral = reference.reference_package.lateral_reference.samples_data
    channels = {
        "tetac": _channel_metrics(
            [row[1] for row in legacy_tetac], modern_tetac
        ),
        "psic": _channel_metrics(
            [row[1] for row in legacy_psic], modern_psic
        ),
        "zm_position": _channel_metrics(
            [row[1] for row in legacy_zm],
            [float(row["lateral_position_m"]) for row in lateral],
        ),
        "zm_velocity": _channel_metrics(
            [row[2] for row in legacy_zm],
            [float(row["lateral_velocity_m_s"]) for row in lateral],
        ),
    }
    modern_times = list(reference.guidance_params.pitch_program_schedule_s)
    legacy_times = [row[0] for row in legacy_tetac]
    return {
        "status": "performed",
        "sample_count": len(modern_times),
        "time_alignment_max_abs_s": max(
            abs(old - new)
            for old, new in zip(legacy_times, modern_times, strict=True)
        ),
        "channels": channels,
    }


def main() -> None:
    EXECUTION_ROOT.mkdir(parents=True, exist_ok=True)
    request, mission_draft = _build_reference_request()
    with TestClient(create_app()) as client:
        generation_started = time.monotonic()
        generated_response = client.post(
            "/api/reference-trajectories/generate", json=request
        )
        generation_wall_time_s = time.monotonic() - generation_started
        if generated_response.status_code != 200:
            raise RuntimeError(
                "reference generation failed "
                f"{generated_response.status_code}: {generated_response.text}"
            )
        generated_payload = generated_response.json()
        GENERATED_PATH.write_text(
            json.dumps(generated_payload, indent=2, sort_keys=True),
            encoding="utf-8",
        )
        reference = ReferenceTrajectoryResponse.model_validate(
            generated_payload
        )
        scenario = _project_reference_into_scenario(reference, mission_draft)
        run_request = scenario_run_builder.build_run_request(scenario)
        request_dump = run_request.model_dump(mode="json", by_alias=True)
        # RunRequest derives an internal NED target_pose while validating the
        # authoritative geographic target.  A fresh HTTP request must send the
        # geographic authority only; the receiving schema derives NED again.
        if request_dump.get("target_geodetic") is not None:
            request_dump["target_pose"] = None
        run_started = time.monotonic()
        run_response = client.post("/api/runs", json=request_dump)
        run_wall_time_s = time.monotonic() - run_started
        if run_response.status_code != 200:
            raise RuntimeError(
                f"full run failed {run_response.status_code}: {run_response.text}"
            )
        run = run_response.json()

    history = run.get("history") or []
    final = history[-1] if history else {}
    target = run.get("target_pose_at_run") or request_dump.get("target_pose")
    target_position = None if target is None else target.get("position_ned")
    final_position = final.get("pos_ned")
    final_target_distance = (
        None
        if target_position is None or final_position is None
        else math.dist(final_position, target_position)
    )
    trace = run.get("gnc_trace") or []
    run_summary = {
        "request": {
            "launch_alt_msl_m": mission_draft["launchSite"]["alt_m"],
            "target": mission_draft["target"],
            "target_pose": request_dump.get("target_pose"),
            "target_geodetic": request_dump.get("target_geodetic"),
            "gnc_mode": request_dump.get("gnc_mode"),
            "stage_machine": (request_dump.get("frg_params") or {}).get(
                "stage_machine"
            ),
        },
        "generation": {
            "status": reference.generation["status"],
            "wall_time_s": generation_wall_time_s,
            "generation_artifact_sha256": reference.generation[
                "generation_artifact_sha256"
            ],
            "launch_geometry_solution": reference.generation[
                "launch_geometry_solution"
            ],
            "base_angle_refinement": reference.generation[
                "base_angle_refinement"
            ],
            "target_position_ned_m": reference.generation[
                "target_position_ned_m"
            ],
            "target_site": reference.generation["target_site"],
        },
        "run": {
            "wall_time_s": run_wall_time_s,
            "duration": run.get("duration"),
            "steps": run.get("steps"),
            "final_time": run.get("final_time"),
            "max_altitude": run.get("max_altitude"),
            "peak_q_pa": run.get("peak_q_pa"),
            "peak_lateral_g": run.get("peak_lateral_g"),
            "impact_event": run.get("impact_event"),
            "miss": run.get("miss"),
            "reliable": run.get("reliable"),
            "reliability": run.get("reliability"),
            "atmosphere_provenance": run.get("atmosphere_provenance"),
            "guidance_reference_package": run.get(
                "guidance_reference_package"
            ),
            "history_samples": len(history),
            "gnc_trace_samples": len(trace),
            "final_position_ned": final_position,
            "target_position_ned": target_position,
            "final_target_distance_m": final_target_distance,
            "stage_transition_evidence": _trace_transition_evidence(trace),
        },
    }
    RUN_RESULT_PATH.write_text(
        json.dumps(run_summary, indent=2, sort_keys=True), encoding="utf-8"
    )
    miss = run.get("miss") or {}
    modern_miss = miss.get("miss_distance_m")
    legacy_miss = 15.317052110730595
    comparison = {
        "schema": "jih-m13-raj-old-modern-post-fix-comparison.v1",
        "legacy_source_tree_modified": False,
        "preserved_prior_artifacts": {
            "prior_comparison_path": str(PRIOR_COMPARISON_PATH),
            "prior_comparison_sha256": _sha256(PRIOR_COMPARISON_PATH),
        },
        "generator": _generator_comparison(reference),
        "wall_time_s": {
            "reference_generation": generation_wall_time_s,
            "full_simulation": run_wall_time_s,
            "total": generation_wall_time_s + run_wall_time_s,
        },
        "full_simulation": {
            "legacy_terminal_miss_m": legacy_miss,
            "legacy_terminal_time_s": 399.596712773,
            "modern_terminal_miss_m": modern_miss,
            "modern_final_target_distance_m": final_target_distance,
            "modern_final_time_s": run.get("final_time"),
            "miss_difference_m": (
                None if modern_miss is None else modern_miss - legacy_miss
            ),
            "modern_miss_multiple_of_legacy": (
                None if modern_miss is None else modern_miss / legacy_miss
            ),
        },
        "artifacts": {
            "modern_generated_after_fix": str(GENERATED_PATH),
            "modern_generated_after_fix_sha256": _sha256(GENERATED_PATH),
            "modern_full_result_after_fix": str(RUN_RESULT_PATH),
            "modern_full_result_after_fix_sha256": _sha256(RUN_RESULT_PATH),
        },
    }
    COMPARISON_PATH.write_text(
        json.dumps(comparison, indent=2, sort_keys=True), encoding="utf-8"
    )
    print(json.dumps(comparison, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
