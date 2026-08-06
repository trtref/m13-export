from __future__ import annotations

import math
import shutil
import sys
from pathlib import Path

TOOLS = Path(__file__).resolve().parents[1]
if str(TOOLS) not in sys.path:
    sys.path.insert(0, str(TOOLS))

import run_frg_legacy_closed_loop_trace as trace


def _row(time_s: float, phase: float) -> dict[str, float]:
    row = {
        "time_s": time_s,
        "phase": phase,
        "roll_rate_rad_s": 0.0,
        "yaw_rate_rad_s": 0.0,
        "pitch_rate_rad_s": 0.0,
        "control_q_native_n_cm2": 0.0,
        "dynamic_pressure_native": 0.0,
        "vertical_velocity_up_mps": 0.0,
        "altitude_m": 0.0,
        "pressure_peak_latched": 0.0,
    }
    for index in range(1, 5):
        row[f"fin_command_{index}_deg"] = 0.0
        row[f"fin_actual_{index}_deg"] = 0.0
        row[f"fin_velocity_{index}_dps"] = 0.0
    for field in trace.BOOST_SAME_STATE_FIELDS:
        row.setdefault(field, 0.0)
    return row


def test_summary_distinguishes_command_actual_and_departure() -> None:
    rows = [_row(1.0, 5.0), _row(1.1, 6.0), _row(1.2, 6.0)]
    rows[0]["fin_command_1_deg"] = 2.0
    rows[1]["fin_actual_1_deg"] = 1.0
    rows[1]["fin_velocity_1_dps"] = 12.0
    rows[2]["pitch_rate_rad_s"] = math.radians(91.0)
    rows[1]["pressure_peak_latched"] = 1.0

    summary = trace.summarize_rows(rows)

    assert summary["terminal_entry_time_s"] == 1.1
    assert math.isclose(summary["sample_dt_s"], 0.1)
    assert summary["phase_transitions"] == [
        {
            "phase": 5,
            "time_s": 1.0,
            "control_q_native_n_cm2": 0.0,
            "dynamic_pressure_pa": 0.0,
            "vertical_velocity_up_mps": 0.0,
            "altitude_m": 0.0,
        },
        {
            "phase": 6,
            "time_s": 1.1,
            "control_q_native_n_cm2": 0.0,
            "dynamic_pressure_pa": 0.0,
            "vertical_velocity_up_mps": 0.0,
            "altitude_m": 0.0,
        },
    ]
    assert summary["first_nonzero_fin_command_time_s"] == 1.0
    assert summary["first_nonzero_actual_fin_time_s"] == 1.1
    assert summary["first_body_rate_departure_time_s"] == 1.2
    assert summary["max_abs_fin_command_deg"] == 2.0
    assert summary["max_abs_fin_actual_deg"] == 1.0
    assert summary["max_abs_fin_velocity_dps"] == 12.0
    assert summary["boost_peak_entry_window"] == rows
    assert len(summary["boost_same_state_window"]) == len(rows)
    assert set(summary["boost_same_state_window"][0]) == set(
        trace.BOOST_SAME_STATE_FIELDS
    )


def test_comparison_samples_follow_time_clock_after_duplicate_zero() -> None:
    rows = [_row(0.0, 5.0), _row(0.0, 5.0)]
    rows.extend(
        _row(tick / 100.0, 6.0 if tick >= 10 else 5.0)
        for tick in range(1, 21)
    )

    summary = trace.summarize_rows(rows)

    assert [row["time_s"] for row in summary["comparison_samples"]] == [
        0.0,
        0.1,
        0.2,
    ]
    assert [row["time_s"] for row in summary["previous_comparison_samples"]] == [
        0.09,
        0.19,
    ]
    assert [row["time_s"] for row in summary["plant_comparison_samples"]] == [
        0.01,
        0.11,
    ]


def test_stage2_roll_normalization_is_explicit_and_temp_scoped(
    tmp_path: Path,
) -> None:
    source = (
        trace.ROOT
        / "\u200f\u200f\u200f\u200f\u200f\u200fsimulator_rajeh_v4"
        / "RAJEH_CO_ROLL_S2.dat"
    )
    work = tmp_path / "legacy"
    work.mkdir()
    target = work / source.name
    shutil.copy2(source, target)
    archived_before = trace._sha256(source)

    record = trace._normalize_stage2_roll_numeric_tokens(work)

    assert record["policy"] == "explicit_normalized_numeric_source"
    assert record["runtime_scope"] == "isolated_temporary_clone_only"
    assert record["replacement_count"] == 210
    assert record["changes_legacy_consumed_physics"] is True
    assert "\u066b" not in target.read_text(encoding="utf-8")
    assert trace._sha256(source) == archived_before
