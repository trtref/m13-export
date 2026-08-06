#!/usr/bin/env python3
"""Execute the adopted Raj v4 closed loop and trace its real fin states.

This is a measurement-only diagnostic.  It runs the same reconstructed
legacy Phase 3 -> 4 -> 5 chain used to adopt
``frg_reconstructed_legacy_v1``.  The trace is emitted by the hermetic
harness after the old ``Telemetry()`` call; no old plant or control equation
is changed.
"""

from __future__ import annotations

import argparse
import csv
import gzip
import hashlib
import json
import math
import shutil
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
TOOLS = ROOT / "tools"
if str(TOOLS) not in sys.path:
    sys.path.insert(0, str(TOOLS))

import run_frg_legacy_gain_tuning as tuning  # noqa: E402
import run_frg_synthetic_legacy_chain as chain  # noqa: E402
from convert_legacy_roll_aero import (  # noqa: E402
    normalize_arabic_decimal_tokens,
)

REFERENCE_PATH = (
    ROOT / "data/reference_baselines/frg_reconstructed_legacy_v1.json"
)
DEFAULT_OUT = (
    ROOT / "data/reference_baselines/frg_legacy_closed_loop_trace_v1.json.gz"
)
TRACE_NAME = "frg_legacy_actuator_trace.csv"
PRE_TERMINAL_ROWS = 40
TERMINAL_WINDOW_ROWS = 500
STARTUP_WINDOW_ROWS = 1000
COMPARISON_STRIDE_ROWS = 10
BOOST_PEAK_PRE_ROWS = 50
BOOST_PEAK_POST_ROWS = 400
DEPARTURE_RATE_RAD_S = math.radians(90.0)

# Minimal, causally complete source-state lane for replaying the modern law on
# the exact Raj states from launch through the first falling-q transition.  A
# projected lane is deliberate: the full trace row also carries plant/aero
# evidence that is irrelevant to controller-state reconstruction and would
# duplicate tens of megabytes in the durable JSON artifact.
BOOST_SAME_STATE_FIELDS = (
    "time_s",
    "phase",
    "position_x_m",
    "position_y_m",
    "position_z_m",
    "altitude_m",
    "velocity_x_mps",
    "velocity_y_mps",
    "velocity_z_mps",
    "roll_deg",
    "pitch_deg",
    "yaw_deg",
    "roll_rate_rad_s",
    "pitch_rate_rad_s",
    "yaw_rate_rad_s",
    "accel_body_x_mps2",
    "accel_body_y_mps2",
    "accel_body_z_mps2",
    "mach",
    "density_kg_m3",
    "sound_speed_m_s",
    "dynamic_pressure_native",
    "control_q_native_n_cm2",
    "pressure_peak_latched",
    "pitch_gain_att",
    "pitch_gain_rate",
    "pitch_gain_int",
    "pitch_guidance_raw_rad",
    "pitch_command_applied_rad",
    "pitch_integrand_applied_rad",
    "pitch_rate_feedback_rad_s",
    "yaw_gain_att",
    "yaw_gain_rate",
    "yaw_gain_int",
    "yaw_guidance_raw_rad",
    "yaw_command_applied_rad",
    "yaw_integrand_applied_rad",
    "yaw_rate_feedback_rad_s",
    "yaw_lateral_pos_cmd_m",
    "yaw_lateral_vel_cmd_mps",
    "yaw_lateral_pos_measured_m",
    "yaw_lateral_vel_measured_mps",
    "yaw_lateral_pos_error_m",
    "yaw_lateral_vel_error_mps",
    "yaw_lateral_vel_error_weighted_m",
    "yaw_lateral_gain",
    "yaw_lateral_limit_g",
    "yaw_lateral_accel_reference_g",
    "yaw_lateral_feedback_at_guidance_g",
    "pitch_outer_integrator_rad",
    "pitch_attitude_term_rad",
    "pitch_rate_term_rad",
    "pitch_inner_integrator_term_rad",
    "yaw_outer_integrator_rad",
    "yaw_attitude_term_rad",
    "yaw_rate_term_rad",
    "yaw_inner_integrator_term_rad",
    "pitch_output_pre_rotation_rad",
    "yaw_output_pre_rotation_rad",
    "yaw_command_limit_rad",
)


class LegacyClosedLoopTraceError(RuntimeError):
    """The adopted legacy run could not produce a trustworthy trace."""


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _tree_sha256(root: Path) -> str:
    digest = hashlib.sha256()
    for path in sorted(item for item in root.rglob("*") if item.is_file()):
        relative = path.relative_to(root).as_posix().encode("utf-8")
        digest.update(len(relative).to_bytes(8, "big"))
        digest.update(relative)
        digest.update(bytes.fromhex(chain.sha256(path)))
    return digest.hexdigest()


def _write_json(path: Path, payload: Any) -> None:
    text = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    if path.suffix == ".gz":
        with path.open("wb") as raw:
            with gzip.GzipFile(
                filename="", mode="wb", fileobj=raw, mtime=0
            ) as handle:
                handle.write(text.encode("utf-8"))
        return
    path.write_text(text, encoding="utf-8")


def _apply_control_input_measurement_patch(work: Path) -> dict[str, Any]:
    """Capture Guidance's yaw output before AutoPilot mutates it.

    The patch is applied only to the byte-identical temporary clone.  It adds
    one assignment between the two archived calls and changes neither call,
    branch, nor state consumed by Raj.  This gives the causal comparator the
    exact producer-side value instead of reconstructing it after saturation.
    """

    path = work / "SUBSYS.CPP"
    original_hash = _sha256(path)
    text = path.read_text(encoding="utf-8")
    anchor = "\tGuidance();"
    if text.count(anchor) != 1:
        raise LegacyClosedLoopTraceError(
            "old Guidance control-input capture anchor is not unique"
        )
    replacement = (
        "\tGuidance();\n"
        "\tlegacy_yaw_guidance_raw_rad = du_yaw;\n"
        "\tlegacy_yaw_guidance_accel_reference_g = ayc;\n"
        "\tlegacy_yaw_guidance_feedback_g = Azb_filter;"
    )
    path.write_text(text.replace(anchor, replacement, 1), encoding="utf-8")
    return {
        "patch_id": "old_guidance_yaw_output_capture",
        "measurement_only": True,
        "physics_or_control_modified": False,
        "method": "copy du_yaw immediately after Guidance and before PilotGain/AutoPilot",
        "original_sha256": original_hash,
        "patched_sha256": _sha256(path),
    }


def _normalize_stage2_roll_numeric_tokens(work: Path) -> dict[str, Any]:
    """Repair the known U+066B tokens in the isolated legacy clone only.

    This is not measurement instrumentation: it changes which coefficient
    values the old ``fscanf(\"%f\")`` calls consume.  The caller must opt in,
    and the returned record is sealed into the artifact provenance so a
    normalized intended-source run cannot be confused with the raw executed
    archive.
    """

    path = work / "RAJEH_CO_ROLL_S2.dat"
    original_hash = _sha256(path)
    raw = path.read_text(encoding="utf-8")
    normalized, count = normalize_arabic_decimal_tokens(raw)
    if count <= 0:
        raise LegacyClosedLoopTraceError(
            "stage-2 roll normalization was requested but no U+066B tokens "
            "were present"
        )
    path.write_text(normalized, encoding="utf-8")
    return {
        "policy": "explicit_normalized_numeric_source",
        "runtime_scope": "isolated_temporary_clone_only",
        "source_file": path.name,
        "replacement": "U+066B -> U+002E",
        "replacement_count": count,
        "measurement_only": False,
        "changes_legacy_consumed_physics": True,
        "original_sha256": original_hash,
        "normalized_sha256": _sha256(path),
    }


def _read_rows(path: Path) -> list[dict[str, float]]:
    if not path.is_file() or path.stat().st_size == 0:
        raise LegacyClosedLoopTraceError("legacy actuator trace is missing or empty")
    with path.open("r", encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        if not reader.fieldnames:
            raise LegacyClosedLoopTraceError("legacy actuator trace has no header")
        rows: list[dict[str, float]] = []
        for line_number, raw in enumerate(reader, start=2):
            try:
                row = {name: float(value) for name, value in raw.items()}
            except (TypeError, ValueError) as exc:
                raise LegacyClosedLoopTraceError(
                    f"legacy actuator trace row {line_number} is non-numeric"
                ) from exc
            if not all(math.isfinite(value) for value in row.values()):
                raise LegacyClosedLoopTraceError(
                    f"legacy actuator trace row {line_number} is non-finite"
                )
            rows.append(row)
    if len(rows) < 2:
        raise LegacyClosedLoopTraceError(
            "legacy actuator trace has fewer than two samples"
        )
    return rows


def _first_index(
    rows: list[dict[str, float]],
    predicate: Any,
) -> int | None:
    return next((index for index, row in enumerate(rows) if predicate(row)), None)


def _project_same_state_row(row: dict[str, float]) -> dict[str, float]:
    """Retain every input/state needed for deterministic law replay."""

    missing = [field for field in BOOST_SAME_STATE_FIELDS if field not in row]
    if missing:
        raise LegacyClosedLoopTraceError(
            "legacy same-state row lacks required fields: " + ", ".join(missing)
        )
    return {field: row[field] for field in BOOST_SAME_STATE_FIELDS}


def summarize_rows(rows: list[dict[str, float]]) -> dict[str, Any]:
    fin_command_fields = tuple(
        f"fin_command_{index}_deg" for index in range(1, 5)
    )
    fin_actual_fields = tuple(
        f"fin_actual_{index}_deg" for index in range(1, 5)
    )
    fin_velocity_fields = tuple(
        f"fin_velocity_{index}_dps" for index in range(1, 5)
    )
    body_rate_fields = (
        "roll_rate_rad_s",
        "yaw_rate_rad_s",
        "pitch_rate_rad_s",
    )
    terminal_index = _first_index(
        rows, lambda row: int(round(row["phase"])) == 6
    )
    if terminal_index is None:
        raise LegacyClosedLoopTraceError(
            "adopted legacy run never entered stage 6"
        )
    boost_peak_index = _first_index(
        rows,
        lambda row: int(round(row.get("pressure_peak_latched", 0.0))) == 1,
    )
    first_command_index = _first_index(
        rows,
        lambda row: max(abs(row[name]) for name in fin_command_fields)
        > 1.0e-9,
    )
    first_actual_index = _first_index(
        rows,
        lambda row: max(abs(row[name]) for name in fin_actual_fields)
        > 1.0e-9,
    )
    departure_index = _first_index(
        rows,
        lambda row: math.sqrt(
            sum(row[name] * row[name] for name in body_rate_fields)
        )
        > DEPARTURE_RATE_RAD_S,
    )
    terminal_rows = rows[terminal_index:]
    lo = max(0, terminal_index - PRE_TERMINAL_ROWS)
    hi = min(len(rows), terminal_index + TERMINAL_WINDOW_ROWS)
    peak_lo = (
        0 if boost_peak_index is None
        else max(0, boost_peak_index - BOOST_PEAK_PRE_ROWS)
    )
    peak_hi = (
        0 if boost_peak_index is None
        else min(len(rows), boost_peak_index + BOOST_PEAK_POST_ROWS)
    )
    positive_steps = [
        current["time_s"] - previous["time_s"]
        for previous, current in zip(rows, rows[1:])
        if current["time_s"] > previous["time_s"]
    ]
    if not positive_steps:
        raise LegacyClosedLoopTraceError(
            "legacy actuator trace has no positive time step"
        )
    phase_transitions: list[dict[str, float | int]] = []
    previous_phase: int | None = None
    for row in rows:
        phase = int(round(row["phase"]))
        if phase != previous_phase:
            phase_transitions.append(
                {
                    "phase": phase,
                    "time_s": row["time_s"],
                    "control_q_native_n_cm2": row[
                        "control_q_native_n_cm2"
                    ],
                    "dynamic_pressure_pa": row["dynamic_pressure_native"],
                    "vertical_velocity_up_mps": row[
                        "vertical_velocity_up_mps"
                    ],
                    "altitude_m": row["altitude_m"],
                }
            )
            previous_phase = phase

    def time_at(index: int | None) -> float | None:
        return None if index is None else rows[index]["time_s"]

    # The source emits the initialized t=0 boundary twice. Row-index
    # decimation would therefore produce 0.09, 0.19, ... and cannot align with
    # the modern 0.10 s diagnostic clock. Select by executed centisecond time
    # and retain one deterministic row per tenth-second boundary instead.
    comparison_by_tick: dict[int, dict[str, float]] = {}
    previous_comparison_by_tick: dict[int, dict[str, float]] = {}
    plant_comparison_by_tick: dict[int, dict[str, float]] = {}
    for row in rows:
        tick = int(round(float(row["time_s"]) * 100.0))
        if tick % COMPARISON_STRIDE_ROWS == 0:
            comparison_by_tick.setdefault(tick, row)
        if tick % COMPARISON_STRIDE_ROWS == 9:
            previous_comparison_by_tick.setdefault(tick, row)
        if tick % COMPARISON_STRIDE_ROWS == 1:
            plant_comparison_by_tick.setdefault(tick, row)

    return {
        "samples": len(rows),
        # PrintOutput2 can be called more than once at a boundary.  The first
        # two rows can therefore share a timestamp; report the real positive
        # integration cadence rather than the duplicate boundary delta.
        "sample_dt_s": min(positive_steps),
        "first_time_s": rows[0]["time_s"],
        "last_time_s": rows[-1]["time_s"],
        "terminal_entry_time_s": rows[terminal_index]["time_s"],
        "terminal_entry_state": {
            "control_q_native_n_cm2": rows[terminal_index][
                "control_q_native_n_cm2"
            ],
            "dynamic_pressure_pa": rows[terminal_index][
                "dynamic_pressure_native"
            ],
            "vertical_velocity_up_mps": rows[terminal_index][
                "vertical_velocity_up_mps"
            ],
            "altitude_m": rows[terminal_index]["altitude_m"],
        },
        "phase_transitions": phase_transitions,
        "first_nonzero_fin_command_time_s": time_at(first_command_index),
        "first_nonzero_actual_fin_time_s": time_at(first_actual_index),
        "first_body_rate_departure_time_s": time_at(departure_index),
        "max_abs_fin_command_deg": max(
            abs(row[name])
            for row in rows
            for name in fin_command_fields
        ),
        "max_abs_fin_actual_deg": max(
            abs(row[name])
            for row in rows
            for name in fin_actual_fields
        ),
        "max_abs_fin_velocity_dps": max(
            abs(row[name])
            for row in rows
            for name in fin_velocity_fields
        ),
        "max_body_rate_rad_s": max(
            math.sqrt(sum(row[name] * row[name] for name in body_rate_fields))
            for row in rows
        ),
        "terminal_max_abs_fin_command_deg": max(
            abs(row[name])
            for row in terminal_rows
            for name in fin_command_fields
        ),
        "terminal_max_abs_fin_actual_deg": max(
            abs(row[name])
            for row in terminal_rows
            for name in fin_actual_fields
        ),
        "terminal_max_body_rate_rad_s": max(
            math.sqrt(sum(row[name] * row[name] for name in body_rate_fields))
            for row in terminal_rows
        ),
        "window_contract": {
            "startup_rows": STARTUP_WINDOW_ROWS,
            "pre_terminal_rows": PRE_TERMINAL_ROWS,
            "terminal_rows": TERMINAL_WINDOW_ROWS,
            "comparison_stride_rows": COMPARISON_STRIDE_ROWS,
            "first_row_index": lo,
            "last_row_index_exclusive": hi,
            "boost_peak_pre_rows": BOOST_PEAK_PRE_ROWS,
            "boost_peak_post_rows": BOOST_PEAK_POST_ROWS,
            "boost_peak_first_row_index": peak_lo,
            "boost_peak_last_row_index_exclusive": peak_hi,
        },
        # The startup window preserves the first activation transient at the
        # source cadence.  The full-flight lane is decimated only for compact
        # cross-run alignment; transition windows remain undecimated.
        "startup_window": rows[:STARTUP_WINDOW_ROWS],
        "comparison_samples": [
            comparison_by_tick[tick] for tick in sorted(comparison_by_tick)
        ],
        "previous_comparison_samples": [
            previous_comparison_by_tick[tick]
            for tick in sorted(previous_comparison_by_tick)
        ],
        "plant_comparison_samples": [
            plant_comparison_by_tick[tick]
            for tick in sorted(plant_comparison_by_tick)
        ],
        "terminal_entry_window": rows[lo:hi],
        # Dense executed-source states around the first pik_q==1 tick.  This
        # is the authoritative same-state window for isolating K_*11 latches,
        # partial k_ramp channels and inner-rate integrator gains without
        # contaminating the comparison with free-running Gill/RK4 drift.
        "boost_peak_entry_window": rows[peak_lo:peak_hi],
        # Unlike the local peak window, this lane begins at launch so every
        # pressure-regime latch and controller memory cell is initialized by
        # the same executed history before the falling-q edge is compared.
        "boost_same_state_window": [
            _project_same_state_row(row) for row in rows[:peak_hi]
        ],
    }


def execute(
    timeout_s: int,
    *,
    normalize_stage2_roll_numeric_tokens: bool = False,
) -> dict[str, Any]:
    reference = json.loads(REFERENCE_PATH.read_text(encoding="utf-8"))
    case = reference["case_identity"]
    selected = reference["selected_configuration"]
    gains = tuple(float(value) for value in selected["gains"])
    if len(gains) != 3:
        raise LegacyClosedLoopTraceError(
            "adopted legacy reference must carry exactly three gains"
        )

    legacy = chain.discover_legacy_root(ROOT)
    archived_before = _tree_sha256(legacy)
    with tempfile.TemporaryDirectory(
        prefix="frg_legacy_closed_loop_trace_"
    ) as temporary:
        temp_root = Path(temporary)
        work = temp_root / "legacy"
        shutil.copytree(legacy, work, symlinks=False)
        clone_before = _tree_sha256(work)
        if clone_before != archived_before:
            raise LegacyClosedLoopTraceError(
                "legacy diagnostic clone is not byte-identical to archive"
            )

        numeric_source_normalization = (
            _normalize_stage2_roll_numeric_tokens(work)
            if normalize_stage2_roll_numeric_tokens
            else {
                "policy": "raw_archived_execution",
                "runtime_scope": "isolated_temporary_clone_only",
                "source_file": "RAJEH_CO_ROLL_S2.dat",
                "replacement_count": 0,
                "measurement_only": True,
                "changes_legacy_consumed_physics": False,
            }
        )

        quarantine = chain.quarantine_generated_answers(
            work, temp_root / "quarantine"
        )
        chain.create_case_aliases(work)
        inputs = chain.inject_inputs(ROOT, work)
        compatibility = chain.apply_compatibility_patches(work)
        gain_patch = tuning.apply_pilot_patch(work)
        aiming_patch = tuning.apply_aiming_patch(work)
        impact_patch = tuning.apply_impact_measurement_patch(work)
        control_input_patch = _apply_control_input_measurement_patch(work)
        binary, build = tuning.build_harness(ROOT, work, temp_root)

        launch = int(case["launch_index"])
        target = int(case["target_index"])
        phase3 = chain.run_phase(
            binary, work, 3, launch, target, 0, timeout_s
        )
        phase4 = chain.run_phase(
            binary, work, 4, launch, target, 0, timeout_s
        )
        started = time.monotonic()
        phase5 = chain.run_phase(
            binary,
            work,
            5,
            launch,
            target,
            1,
            timeout_s,
            tuning_gains=gains,
            aiming_offset_deg=float(selected["aiming_offset_deg"]),
            launch_elevation_offset_deg=float(
                selected["launch_elevation_offset_deg"]
            ),
            actuator_trace_path=TRACE_NAME,
        )
        wall_time_s = time.monotonic() - started
        trace_path = work / TRACE_NAME
        rows = _read_rows(trace_path)
        summary = summarize_rows(rows)

        archived_after = _tree_sha256(legacy)
        if archived_after != archived_before:
            raise LegacyClosedLoopTraceError(
                "archived legacy source changed during diagnostic"
            )
        return {
            "schema_version": 1,
            "artifact_id": (
                "frg_legacy_closed_loop_trace_normalized_roll_v1"
                if normalize_stage2_roll_numeric_tokens
                else "frg_legacy_closed_loop_trace_v1"
            ),
            "status": "complete",
            "claim": (
                (
                    "execution of the reconstructed legacy chain after an "
                    "explicit numeric-token repair in the isolated clone; "
                    "intended-source diagnostic, not raw-execution parity"
                )
                if normalize_stage2_roll_numeric_tokens
                else (
                    "measurement of the adopted reconstructed legacy "
                    "execution; not a historical-oracle claim"
                )
            ),
            "reference_id": reference["reference_id"],
            "case_identity": case,
            "selected_configuration": selected,
            "execution": {
                "sequence": [3, 4, 5],
                "phase3_result": phase3["result"],
                "phase4_result": phase4["result"],
                "phase5_result": phase5["result"],
                "phase5_wall_time_s": wall_time_s,
                "trace_sha256": _sha256(trace_path),
                "trace_bytes": trace_path.stat().st_size,
                "binary_sha256": chain.sha256(binary),
                "build": build,
            },
            "source_provenance": {
                "archived_tree_sha256_before": archived_before,
                "archived_tree_sha256_after": archived_after,
                "clone_tree_sha256_before": clone_before,
                "numeric_source_normalization": numeric_source_normalization,
                "quarantined_stale_answers": quarantine,
                "substitute_inputs": inputs,
                "compatibility_patches": compatibility,
                "gain_patch": gain_patch,
                "aiming_patch": aiming_patch,
                "impact_measurement_patch": impact_patch,
                "control_input_measurement_patch": control_input_patch,
                "harness_sha256": _sha256(
                    ROOT / chain.HARNESS
                ),
            },
            "trace_summary": summary,
        }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--timeout-s", type=int, default=180)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    parser.add_argument(
        "--normalize-stage2-roll-numeric-tokens",
        action="store_true",
        help=(
            "repair U+066B decimals in RAJEH_CO_ROLL_S2.dat inside the "
            "temporary clone; output is an intended-source diagnostic, not "
            "the raw archived execution"
        ),
    )
    args = parser.parse_args()
    if args.timeout_s <= 0:
        parser.error("--timeout-s must be positive")
    try:
        payload = execute(
            args.timeout_s,
            normalize_stage2_roll_numeric_tokens=(
                args.normalize_stage2_roll_numeric_tokens
            ),
        )
        args.out.parent.mkdir(parents=True, exist_ok=True)
        _write_json(args.out, payload)
    except Exception as exc:  # allow-silent-except: stderr plus exit code 1 is the CLI failure contract (J-AUTH-SECURITY-CLOSURE)
        print(
            f"FRG legacy closed-loop trace: FAIL: "
            f"{type(exc).__name__}: {exc}",
            file=sys.stderr,
        )
        return 1
    summary = payload["trace_summary"]
    print(
        "FRG legacy closed-loop trace: COMPLETE "
        f"(terminal={summary['terminal_entry_time_s']:.3f}s, "
        f"max_terminal_rate={summary['terminal_max_body_rate_rad_s']:.6f}rad/s)"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
