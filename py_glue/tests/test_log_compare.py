#!/usr/bin/env python3
"""Tests for tools/log_compare.py — statistical flight-log comparator.

Covers:
  * Schema match detection (101-col guarantee)
  * Identical logs → all columns PASS
  * Single-cell drift → only that column reported as FAIL
  * Bool/integer invariants flagged as 'match' op
  * Float fields with within-tolerance drift flagged as 'gap' op + PASS
  * Float fields with above-tolerance drift FAIL
  * Schema mismatch → schema_match=False + early return
  * Empty logs handled gracefully

@req SR-LOG-001 SR-VER-010
"""
from __future__ import annotations

import csv
import sys
import tempfile
from pathlib import Path
from typing import Sequence

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))  # tools/ is at project root

from tools.log_compare import compare_logs  # noqa: E402


# ---------------------------------------------------------------------------
# Helpers — synthesise 101-col CSVs without depending on the C++ writer
# ---------------------------------------------------------------------------

# Matches the order in core_cpp/src/io/flight_log_writer.cpp::flight_log_column_names()
_HEADER_101 = [
    "t", "pos_ned_x", "pos_ned_y", "pos_ned_z",
    "vel_ned_x", "vel_ned_y", "vel_ned_z",
    "quat_w", "quat_x", "quat_y", "quat_z",
    "omega_x", "omega_y", "omega_z",
    "mass", "propellant_remaining",
    "altitude", "mach", "dynamic_pressure",
    "density", "temperature", "speed_of_sound", "pressure",
    "alpha", "beta", "CA", "CN", "CM",
    "force_body_x", "force_body_y", "force_body_z",
    "moment_body_x", "moment_body_y", "moment_body_z",
    "thrust", "mass_flow", "motor_on",
    "fin_cmd_0", "fin_cmd_1", "fin_cmd_2", "fin_cmd_3",
    "fin_actual_0", "fin_actual_1", "fin_actual_2", "fin_actual_3",
    "fin_pos_sat_0", "fin_pos_sat_1", "fin_pos_sat_2", "fin_pos_sat_3",
    "fin_rate_sat_0", "fin_rate_sat_1", "fin_rate_sat_2", "fin_rate_sat_3",
    "any_saturated", "motor_anomaly",
    "flight_phase", "guidance_mode", "autopilot_mode",
    "attitude_error_roll", "attitude_error_pitch", "attitude_error_yaw",
    "moment_cmd_roll", "moment_cmd_pitch", "moment_cmd_yaw",
    "pos_error_x", "pos_error_y", "pos_error_z",
    "vel_error_x", "vel_error_y", "vel_error_z",
    "est_pos_x", "est_pos_y", "est_pos_z",
    "est_vel_x", "est_vel_y", "est_vel_z",
    "est_quat_w", "est_quat_x", "est_quat_y", "est_quat_z",
    "estimator_type",
    "imm_p_boost", "imm_p_coast", "imm_p_terminal",
    "estimator_innovation_norm",
    "wcet_us", "loop_dt_actual_us", "cpu_load_pct",
    "energy_total_J", "energy_kinetic_J", "energy_potential_J",
    "accel_ned_x", "accel_ned_y", "accel_ned_z",
    "accel_body_x", "accel_body_y", "accel_body_z",
    "cg_x", "inertia_Ixx", "inertia_Iyy", "inertia_Izz",
]
assert len(_HEADER_101) == 101


def _write_csv(path: Path, rows: Sequence[Sequence[float]]) -> None:
    with path.open("w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(_HEADER_101)
        for row in rows:
            w.writerow(["{:.12e}".format(v) for v in row])


def _ramp_row(t: float) -> list:
    """A representative row: monotonic time + altitude + finite forces."""
    row = [0.0] * 101
    row[0] = t                 # t
    row[1] = 100.0 * t          # pos_ned_x
    row[5] = 200.0 * t          # vel_ned_x
    row[7] = 1.0                # quat_w (unit)
    row[14] = 130.0             # mass
    row[16] = 1000.0 * t        # altitude
    row[17] = 0.5 * t           # mach
    row[28] = 50.0              # force_body_x
    row[34] = 1900.0            # thrust
    row[36] = 1.0               # motor_on
    return row


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------

@pytest.fixture
def workdir() -> Path:
    with tempfile.TemporaryDirectory() as td:
        yield Path(td)


def test_identical_logs_all_pass(workdir: Path) -> None:
    log = workdir / "a.csv"
    _write_csv(log, [_ramp_row(i * 0.01) for i in range(20)])
    rep = compare_logs(log, log)
    assert rep.schema_match is True
    assert rep.passed is True
    assert rep.error_count == 0
    assert all(c.passed for c in rep.columns)
    assert len(rep.columns) == 101


def test_schema_mismatch_returns_early(workdir: Path) -> None:
    a = workdir / "a.csv"
    b = workdir / "b.csv"
    _write_csv(a, [_ramp_row(i * 0.01) for i in range(5)])
    # Write a file with a different header length
    with b.open("w", encoding="utf-8") as f:
        f.write("col1,col2\n0,0\n")
    rep = compare_logs(a, b)
    assert rep.schema_match is False
    assert rep.passed is False
    assert rep.error_count == 1
    assert rep.columns == []


def test_drift_in_invariant_column_is_flagged(workdir: Path) -> None:
    a = workdir / "a.csv"
    b = workdir / "b.csv"
    rows_a = [_ramp_row(i * 0.01) for i in range(10)]
    rows_b = [list(r) for r in rows_a]
    # Flip one motor_on bit (index 36) — invariant column → must FAIL
    rows_b[5][36] = 0.0
    _write_csv(a, rows_a)
    _write_csv(b, rows_b)
    rep = compare_logs(a, b)
    assert rep.schema_match is True
    assert rep.passed is False
    motor_col = next(c for c in rep.columns if c.column == "motor_on")
    assert motor_col.op == "match"
    assert motor_col.passed is False
    assert motor_col.group == "invariant"


def test_small_drift_in_mild_column_passes(workdir: Path) -> None:
    a = workdir / "a.csv"
    b = workdir / "b.csv"
    rows_a = [_ramp_row(i * 0.01) for i in range(10)]
    rows_b = [list(r) for r in rows_a]
    # 1e-9 drift in mass (mild group, abs tol 1e-6)
    for r in rows_b:
        r[14] = r[14] + 1.0e-9
    _write_csv(a, rows_a)
    _write_csv(b, rows_b)
    rep = compare_logs(a, b)
    assert rep.passed is True
    mass_col = next(c for c in rep.columns if c.column == "mass")
    assert mass_col.passed is True
    assert mass_col.max_abs == pytest.approx(1.0e-9)


def test_large_drift_in_mild_column_fails(workdir: Path) -> None:
    a = workdir / "a.csv"
    b = workdir / "b.csv"
    rows_a = [_ramp_row(i * 0.01) for i in range(10)]
    rows_b = [list(r) for r in rows_a]
    # 1.0 kg drift in mass (mild group, abs tol 1e-6) — fail
    for r in rows_b:
        r[14] = r[14] + 1.0
    _write_csv(a, rows_a)
    _write_csv(b, rows_b)
    rep = compare_logs(a, b)
    assert rep.passed is False
    mass_col = next(c for c in rep.columns if c.column == "mass")
    assert mass_col.passed is False


def test_high_group_tolerance_is_looser(workdir: Path) -> None:
    """Force_body, q_dyn, alpha etc. allow ~1e-3 abs drift."""
    a = workdir / "a.csv"
    b = workdir / "b.csv"
    rows_a = [_ramp_row(i * 0.01) for i in range(10)]
    rows_b = [list(r) for r in rows_a]
    # 1e-4 drift in force_body_x — well below 1e-3 abs threshold
    for r in rows_b:
        r[28] = r[28] + 1.0e-4
    _write_csv(a, rows_a)
    _write_csv(b, rows_b)
    rep = compare_logs(a, b)
    assert rep.passed is True
    fbx = next(c for c in rep.columns if c.column == "force_body_x")
    assert fbx.group == "high"
    assert fbx.passed is True


def test_zero_group_catches_nonzero_attitude_error(workdir: Path) -> None:
    """attitude_error_roll is 'zero' group — non-zero values must fail."""
    a = workdir / "a.csv"
    b = workdir / "b.csv"
    rows_a = [_ramp_row(i * 0.01) for i in range(10)]
    rows_b = [list(r) for r in rows_a]
    # Inject 1e-3 attitude error (column 58 — attitude_error_roll;
    # 59 was attitude_error_pitch which silently passed the test).
    ATTITUDE_ERROR_ROLL_COL = 58
    for r in rows_b:
        r[ATTITUDE_ERROR_ROLL_COL] = 1.0e-3
    _write_csv(a, rows_a)
    _write_csv(b, rows_b)
    rep = compare_logs(a, b)
    assert rep.passed is False
    err_col = next(c for c in rep.columns if c.column == "attitude_error_roll")
    assert err_col.group == "zero"
    assert err_col.op == "sanity"
    assert err_col.passed is False


def test_empty_log_returns_failed_report(workdir: Path) -> None:
    a = workdir / "empty.csv"
    b = workdir / "empty2.csv"
    with a.open("w") as f:
        f.write(",".join(_HEADER_101) + "\n")
    with b.open("w") as f:
        f.write(",".join(_HEADER_101) + "\n")
    rep = compare_logs(a, b)
    assert rep.schema_match is True
    assert rep.passed is False
    assert rep.n_rows_a == 0
    assert rep.n_rows_b == 0


def test_unequal_row_counts_truncate_to_minimum(workdir: Path) -> None:
    a = workdir / "a.csv"
    b = workdir / "b.csv"
    _write_csv(a, [_ramp_row(i * 0.01) for i in range(20)])
    _write_csv(b, [_ramp_row(i * 0.01) for i in range(10)])
    rep = compare_logs(a, b)
    assert rep.passed is True
    # All columns should report 10 rows compared
    for col in rep.columns:
        assert col.n_rows == 10
