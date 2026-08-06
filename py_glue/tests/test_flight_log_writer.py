#!/usr/bin/env python3
"""Phase 11 — Python smoke tests for the unified 101-col flight log writer.

Bit-exact correctness is enforced by ``core_cpp/tests/test_flight_log_writer.cpp``
(10 cases). This file confirms that the pybind11 wrapper exposes the same
symbols and that a Python pipeline (Stage 4.5 download, log_compare tool)
can drive the writer end-to-end.

@req SR-LOG-001 SR-CTRL-007 SR-VER-010
"""
from __future__ import annotations

import csv
import math
import sys
import tempfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "py_glue"))

import m13_py  # noqa: E402

D2R = math.pi / 180.0


# ---------------------------------------------------------------------------
# Schema invariants — exposed as constants
# ---------------------------------------------------------------------------

def test_io_submodule_exposes_column_count() -> None:
    assert hasattr(m13_py, "io")
    assert m13_py.io.kFlightLogColumnCount == 101


def test_column_names_are_unique_and_correctly_ordered() -> None:
    names = m13_py.io.flight_log_column_names()
    assert len(names) == 101
    assert len(set(names)) == 101
    # Spot-check a few well-known positions.
    assert names[0] == "t"
    assert names[-1] == "inertia_Izz"
    assert "any_saturated" in names
    assert "motor_anomaly" in names


# ---------------------------------------------------------------------------
# Round-trip — write a row from Python, read it back with csv.DictReader
# ---------------------------------------------------------------------------

def _populate_demo_row() -> "m13_py.io.FlightLogRow":
    r = m13_py.io.FlightLogRow()
    r.t = 1.234
    r.pos_ned = [10.0, 20.0, -30.0]
    r.vel_ned = [1.0, 2.0, 3.0]
    r.quat = [0.7071, 0.0, 0.7071, 0.0]
    r.omega_body = [0.01, 0.02, 0.03]
    r.mass = 130.0
    r.altitude = 5000.0
    r.mach = 1.5
    r.dynamic_pressure = 80000.0
    r.thrust = 1900.0
    r.mass_flow = 8.3
    r.motor_on = True
    r.fin_cmd = [0.1, -0.1, 0.05, -0.05]
    r.fin_actual = [0.099, -0.099, 0.049, -0.049]
    r.fin_pos_saturated = [True, False, True, False]
    r.fin_rate_saturated = [False, True, False, True]
    r.any_saturated = True
    r.motor_anomaly = False
    r.flight_phase = 3
    r.guidance_mode = 1
    r.autopilot_mode = 2
    r.estimator_type = 1
    r.imm_p_boost = 0.7
    r.imm_p_coast = 0.2
    r.imm_p_terminal = 0.1
    r.energy_total = 1.0e6
    return r


def test_writer_round_trip_through_csv_dictreader() -> None:
    with tempfile.TemporaryDirectory() as td:
        path = Path(td) / "demo.csv"
        w = m13_py.io.FlightLogWriter(str(path))
        w.append_row(_populate_demo_row())
        assert w.row_count == 1
        w.close()

        with path.open("r", encoding="utf-8") as f:
            reader = csv.DictReader(f)
            rows = list(reader)
            assert reader.fieldnames is not None
            assert len(reader.fieldnames) == 101

        assert len(rows) == 1
        row = rows[0]
        assert float(row["t"]) == pytest.approx(1.234)
        assert float(row["pos_ned_x"]) == pytest.approx(10.0)
        assert int(row["motor_on"]) == 1
        assert int(row["fin_pos_sat_0"]) == 1
        assert int(row["fin_pos_sat_1"]) == 0
        assert int(row["fin_rate_sat_1"]) == 1
        assert int(row["any_saturated"]) == 1
        assert int(row["motor_anomaly"]) == 0
        assert int(row["flight_phase"]) == 3
        assert int(row["estimator_type"]) == 1
        assert float(row["imm_p_boost"]) == pytest.approx(0.7)


def test_writer_appends_multiple_rows_in_order() -> None:
    with tempfile.TemporaryDirectory() as td:
        path = Path(td) / "multi.csv"
        w = m13_py.io.FlightLogWriter(str(path))
        for i in range(5):
            r = m13_py.io.FlightLogRow()
            r.t = i * 0.01
            r.altitude = i * 100.0
            w.append_row(r)
        assert w.row_count == 5
        w.close()

        with path.open("r", encoding="utf-8") as f:
            rows = list(csv.DictReader(f))
        assert len(rows) == 5
        for i, row in enumerate(rows):
            assert float(row["t"]) == pytest.approx(i * 0.01)
            assert float(row["altitude"]) == pytest.approx(i * 100.0)


def test_writer_close_blocks_further_writes() -> None:
    with tempfile.TemporaryDirectory() as td:
        path = Path(td) / "closed.csv"
        w = m13_py.io.FlightLogWriter(str(path))
        w.close()
        with pytest.raises(Exception):
            w.append_row(m13_py.io.FlightLogRow())


# ---------------------------------------------------------------------------
# Adapter — SimSnapshot → FlightLogRow
# ---------------------------------------------------------------------------

def test_from_sim_snapshot_copies_saturation_telemetry() -> None:
    snap = m13_py.sim.SimSnapshot()
    snap.t = 0.5
    snap.pos_ned = [1.0, 2.0, 3.0]
    snap.flight_phase = 4
    snap.any_saturated = True
    snap.motor_anomaly = True

    row = m13_py.io.from_sim_snapshot(snap)
    assert row.t == pytest.approx(0.5)
    assert list(row.pos_ned) == pytest.approx([1.0, 2.0, 3.0])
    assert row.flight_phase == 4
    assert row.any_saturated is True
    assert row.motor_anomaly is True


# ---------------------------------------------------------------------------
# Saturation flag invariants on the row
# ---------------------------------------------------------------------------

def test_saturation_flag_setters_validate_length() -> None:
    r = m13_py.io.FlightLogRow()
    with pytest.raises(Exception):
        r.fin_pos_saturated = [True, False, True]  # length 3 — should fail
    with pytest.raises(Exception):
        r.fin_rate_saturated = [False, True, False, True, False]  # length 5
