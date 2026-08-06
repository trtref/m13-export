#!/usr/bin/env python3
"""Isolate the RK4 FRG pitch-table authoring from the frozen table.

The run freezes BL5T1 Teta0 and launch geometry, authors exactly one modern
table without executing the recovered old program, and evaluates three
integrations over the same physical history:

* the former constant-g0 equation;
* the native-J2 RK4 equation used by production;
* a left-rule counterfactual that bounds integration-scheme sensitivity.

It is an RK4-only Phase-2.6A diagnostic. It neither solves an angle, executes
Gill, nor tunes a controller, and it cannot authorize Phase 2.6B.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import sys
from pathlib import Path
from typing import Any, Callable

ROOT = Path(__file__).resolve().parents[1]
PY_GLUE = ROOT / "py_glue"
if str(PY_GLUE) not in sys.path:
    sys.path.insert(0, str(PY_GLUE))

from m13_py.server import reference_trajectory as rt  # noqa: E402
from m13_py.server.app import create_app  # noqa: E402

from compare_frg_generated_reference import fast_native_runner_boundary  # noqa: E402

ROCKET_ID = "rocket_canard_warhead_raj"
CASE_ID = "raj_v4_bl5t1"
PITCH_LIMIT_DEG = 0.25
PRODUCTION_BINDING_TOLERANCE_DEG = 1.0e-12
PRIOR_MATRIX = ROOT / "data/reference_baselines/frg_longitudinal_isolation_matrix_v1.json"
DEFAULT_OUTPUT = ROOT / "data/reference_baselines/frg_table_authoring_isolation_v1.json"


class TableAuthoringIsolationError(RuntimeError):
    """The diagnostic could not satisfy a required execution contract."""


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _rms(values: list[float]) -> float:
    return math.sqrt(sum(value * value for value in values) / len(values))


def _constant_g0_rate_rad_s(snapshot: Any) -> float:
    time_s = float(snapshot.t)
    if time_s < 1.0 or time_s >= 80.0:
        return 0.0
    speed_m_s = math.sqrt(sum(float(value) ** 2 for value in snapshot.vel_ned))
    if speed_m_s <= 1.0e-9:
        return 0.0
    pitch_rad = rt._quat_pitch_rad(list(snapshot.quat))
    return -9.80665 * math.cos(pitch_rad) / speed_m_s


def _integrate(
    history: list[Any],
    derivative: Callable[[Any], float],
    *,
    trapezoidal: bool,
) -> list[dict[str, float]]:
    if len(history) < 2:
        raise TableAuthoringIsolationError("authoring history has fewer than two rows")
    state_rad = 0.0
    previous = history[0]
    previous_rate_rad_s = derivative(previous)
    rows = [{"time_s": float(previous.t), "state_deg": 0.0}]
    for snapshot in history[1:]:
        current_rate_rad_s = derivative(snapshot)
        dt_s = float(snapshot.t) - float(previous.t)
        if dt_s < 0.0:
            raise TableAuthoringIsolationError("authoring history time is not monotonic")
        applied_rate_rad_s = (
            0.5 * (previous_rate_rad_s + current_rate_rad_s)
            if trapezoidal
            else previous_rate_rad_s
        )
        state_rad += applied_rate_rad_s * dt_s
        rows.append(
            {"time_s": float(snapshot.t), "state_deg": math.degrees(state_rad)}
        )
        previous = snapshot
        previous_rate_rad_s = current_rate_rad_s
    return rows


def _sample_states(
    rows: list[dict[str, float]], legacy_rows: list[Any]
) -> list[float]:
    return [
        rt._sample_scalar_rows(rows, float(legacy.time_s), "state_deg")
        for legacy in legacy_rows
    ]


def state_metrics(candidate_deg: list[float], legacy_rows: list[Any]) -> dict[str, Any]:
    if len(candidate_deg) != len(legacy_rows) or not candidate_deg:
        raise TableAuthoringIsolationError(
            "candidate and legacy pitch-state tables must be non-empty and equal-length"
        )
    errors_deg = [
        float(candidate) - float(legacy.legacy_y19_deg)
        for candidate, legacy in zip(candidate_deg, legacy_rows)
    ]
    return {
        "samples": len(errors_deg),
        "rmse_deg": _rms(errors_deg),
        "max_abs_deg": max(abs(value) for value in errors_deg),
        "limit_deg": PITCH_LIMIT_DEG,
        "pass": _rms(errors_deg) <= PITCH_LIMIT_DEG,
        "first": {
            "time_s": float(legacy_rows[0].time_s),
            "candidate_state_deg": float(candidate_deg[0]),
            "legacy_state_deg": float(legacy_rows[0].legacy_y19_deg),
            "error_deg": errors_deg[0],
        },
        "last": {
            "time_s": float(legacy_rows[-1].time_s),
            "candidate_state_deg": float(candidate_deg[-1]),
            "legacy_state_deg": float(legacy_rows[-1].legacy_y19_deg),
            "error_deg": errors_deg[-1],
        },
    }


def residual_verdict(
    *,
    constant_metrics: dict[str, Any],
    corrected_metrics: dict[str, Any],
    left_metrics: dict[str, Any],
) -> dict[str, Any]:
    integration_bound_deg = max(
        abs(
            float(corrected_metrics[edge]["candidate_state_deg"])
            - float(left_metrics[edge]["candidate_state_deg"])
        )
        for edge in ("first", "last")
    )
    equation_improved = (
        float(corrected_metrics["rmse_deg"])
        < float(constant_metrics["rmse_deg"])
        and float(corrected_metrics["last"]["error_deg"])
        > float(constant_metrics["last"]["error_deg"])
    )
    parity_pass = bool(corrected_metrics["pass"])
    return {
        "gravity_source_fix_improved_parity": equation_improved,
        "table_parity_pass": parity_pass,
        "integration_endpoint_sensitivity_bound_deg": integration_bound_deg,
        "controller_tuning_authorized": False,
        "status": "pass" if parity_pass else "partial",
        "attribution": (
            "table_equation_and_reference_match"
            if parity_pass
            else "gravity_source_defect_closed_residual_requires_longitudinal_plant_trace"
        ),
        "next_action": (
            "Phase 1B may be considered only after the whole generated-reference gate passes"
            if parity_pass
            else "trace modern-vs-legacy authoring plant pitch/speed/gravity inputs in Phase 2"
        ),
    }


def execute() -> dict[str, Any]:
    runner = fast_native_runner_boundary()
    if runner["status"] != "pass":
        raise TableAuthoringIsolationError(
            "fast native runner boundary failed: " + "; ".join(runner["errors"])
        )
    if not PRIOR_MATRIX.is_file():
        raise TableAuthoringIsolationError(f"prior matrix is missing: {PRIOR_MATRIX}")
    prior = json.loads(PRIOR_MATRIX.read_text(encoding="utf-8"))

    create_app()
    reference = rt.load_reference_trajectory(ROCKET_ID, CASE_ID)
    inputs = reference.reference_inputs
    if inputs is None:
        raise TableAuthoringIsolationError("reference case has no generation inputs")
    engagement = inputs.engagement
    request = rt.ExternalReferenceTrajectoryComparisonRequest(
        rocket_id=ROCKET_ID,
        case_id=CASE_ID,
        refinement_tolerance_m=100.0,
        refinement_max_iterations=100,
    )
    context = rt._design_target_context(request, reference)
    frozen_launch = {
        "final_launcher_elevation_deg": float(engagement.launcher_elevation_deg),
        "final_launch_heading_deg": float(
            engagement.firing_azimuth_deg - engagement.aiming_azimuth_deg
        ),
    }
    if rt._run_dispatcher is None:
        raise TableAuthoringIsolationError("modern run dispatcher is unavailable")

    _guidance, table, authoring_run = rt._generate_attitude_tables(
        req=request,
        inputs=inputs,
        context=context,
        launch_geometry=frozen_launch,
        dispatcher=rt._run_dispatcher,
    )
    history = list(authoring_run.history or [])
    legacy_rows = list(reference.legacy_reference.attitude_schedule)

    constant_rows = _integrate(history, _constant_g0_rate_rad_s, trapezoidal=True)
    corrected_rows = rt._rk4_y19_rows(
        history,
        launch_latitude_deg=float(inputs.launch.latitude_deg),
        firing_azimuth_deg=float(engagement.firing_azimuth_deg),
    )
    left_rows = _integrate(
        history,
        lambda snapshot: rt._legacy_y19_derivative_rad_s(
            snapshot,
            launch_latitude_deg=float(inputs.launch.latitude_deg),
            firing_azimuth_deg=float(engagement.firing_azimuth_deg),
        ),
        trapezoidal=False,
    )
    constant_states_deg = [
        rt._legacy_serialized_three_decimals(value)
        for value in _sample_states(constant_rows, legacy_rows)
    ]
    corrected_states_deg = [
        rt._legacy_serialized_three_decimals(value)
        for value in _sample_states(corrected_rows, legacy_rows)
    ]
    left_states_deg = [
        rt._legacy_serialized_three_decimals(value)
        for value in _sample_states(left_rows, legacy_rows)
    ]
    candidates = {
        "former_constant_g0_trapezoidal": state_metrics(
            constant_states_deg, legacy_rows
        ),
        "production_native_j2_rk4": state_metrics(
            corrected_states_deg, legacy_rows
        ),
        "native_j2_left_rule_counterfactual": state_metrics(
            left_states_deg, legacy_rows
        ),
    }
    production_states_deg = [
        float(row["legacy_pitch_state_deg"]) for row in table["pitch_schedule"]
    ]
    production_delta_deg = max(
        (
            abs(production - corrected)
            for production, corrected in zip(
                production_states_deg, corrected_states_deg
            )
        ),
        default=0.0,
    )
    if (
        len(production_states_deg) != len(corrected_states_deg)
        or production_delta_deg > PRODUCTION_BINDING_TOLERANCE_DEG
    ):
        raise TableAuthoringIsolationError(
            "production pitch schedule is not using the corrected native-J2 integration: "
            f"production_samples={len(production_states_deg)}, "
            f"corrected_samples={len(corrected_states_deg)}, "
            f"max_abs_delta_deg={production_delta_deg:.17g}"
        )

    verdict = residual_verdict(
        constant_metrics=candidates["former_constant_g0_trapezoidal"],
        corrected_metrics=candidates["production_native_j2_rk4"],
        left_metrics=candidates["native_j2_left_rule_counterfactual"],
    )
    verdict.update(
        {
            "attribution": (
                "production_rk4_equation_binding_verified_"
                "frozen_historical_table_mismatch_remains"
            ),
            "historical_gill_rerun_performed": False,
            "plant_correction_authorized": False,
            "next_action": (
                "qualify RK4-native numerical budgets and an independent RK4 "
                "oracle; do not restore Gill or tune control"
            ),
        }
    )
    prior_metrics = prior["modern_table_authoring"]["metrics_vs_legacy"]
    return {
        "schema_version": 1,
        "diagnostic_id": "J-FRG-TABLE-AUTHORING-EQUATION-ISOLATION",
        "status": verdict["status"],
        "claim_class": (
            "phase_2_6a_rk4_only_table_isolation_no_solver_no_gill_no_tuning"
        ),
        "case_identity": {
            "rocket_id": ROCKET_ID,
            "case_id": CASE_ID,
            "launch_index": 5,
            "target_index": 1,
        },
        "frozen_inputs": {
            "base_pitch_deg": float(engagement.teta0_deg),
            "launcher_elevation_deg": float(engagement.launcher_elevation_deg),
            "aiming_angle_deg": float(engagement.aiming_azimuth_deg),
            "launch_heading_deg": frozen_launch["final_launch_heading_deg"],
            "solver_enabled": False,
            "controller_enabled": False,
            "integrator": "rk4",
            "historical_gill_rerun_performed": False,
            "acceptance_limits_unchanged": True,
        },
        "execution": {
            "history_samples": len(history),
            "native_runner": runner,
        },
        "equation_sources": {
            "legacy": "SUBSYS.CPP: Gacc(position)->magg; dy[19]=-magg*cos(tetam)/vm",
            "former_modern": "hardcoded standard g0=9.80665",
            "corrected_modern": (
                "shared native gravity_j2(SnapshotOut.pos_ecef, mass=1) magnitude"
            ),
            "integration": (
                "system RK4 over fixed 0.01 s history; midpoint raw rate is "
                "interpolated from adjacent plant samples"
            ),
        },
        "prior_matrix": {
            "path": str(PRIOR_MATRIX.relative_to(ROOT)),
            "sha256": _sha256(PRIOR_MATRIX),
            "pitch_rmse_deg": float(prior_metrics["pitch_rmse_deg"]),
            "pitch_max_abs_deg": float(prior_metrics["pitch_max_abs_deg"]),
        },
        "candidates": candidates,
        "production_binding": {
            "verified": True,
            "max_abs_delta_deg": production_delta_deg,
            "tolerance_deg": PRODUCTION_BINDING_TOLERANCE_DEG,
            "gravity_source": table["authoring_run"]["gravity_source"],
            "first_row": table["pitch_schedule"][0],
            "last_row": table["pitch_schedule"][-1],
        },
        "verdict": verdict,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args(argv)
    try:
        report = execute()
    except (OSError, ValueError, KeyError, TableAuthoringIsolationError) as exc:
        print(
            f"FRG table-authoring isolation: FAIL: {type(exc).__name__}: {exc}",
            file=sys.stderr,
        )
        return 1
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0 if report["status"] in {"pass", "partial"} else 2


if __name__ == "__main__":
    raise SystemExit(main())
