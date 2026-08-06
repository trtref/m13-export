#!/usr/bin/env python3
"""Phase 11 J-11.4.2 — Statistical log comparator endpoint tests.

Exercises ``py_glue/m13_py/server/logs.py``:

1. Identical inline CSVs                     — passed=true, every column ok
2. Drift in an invariant column (motor_on)   — passed=false, motor_on flagged
3. Header mismatch                           — schema_match=false (200, not 500)
4. Inline × Fleet Golden scenario            — round-trips against the synthetic
                                               manifest used by the golden tests
5. Unknown golden scenario_id                — 404 with descriptive detail
6. Custom tolerance override                 — wider profile rescues a diff that
                                               would otherwise fail the default
7. Bad tolerance group name                  — 400 with allowed-list

The golden round-trip re-uses the small ``_FAST_ROCKETS`` synthetic suite
from the fleet golden fixtures via the ``set_golden_dir`` hook so the test
never depends on the full ~40 MB on-disk corpus.

@req SR-LOG-001
@req SR-VER-010
"""
from __future__ import annotations

import csv
import io
import sys
import tempfile
from pathlib import Path
from typing import Iterator, List

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))                  # tools/, generate_fleet_v2_golden
sys.path.insert(0, str(ROOT / "py_glue"))      # m13_py.server

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402

import m13_py  # noqa: E402,F401  — bootstraps the binding before server import
from m13_py.server import golden as golden_mod  # noqa: E402
from m13_py.server.app import create_app  # noqa: E402
from tools import generate_fleet_v2_golden as gen  # noqa: E402


# ---------------------------------------------------------------------------
# 101-col header — kept in lockstep with FlightLogWriter::flight_log_column_names
# ---------------------------------------------------------------------------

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


def _ramp_row(t: float) -> List[float]:
    """Same canonical row used by ``test_log_compare.py``."""
    row = [0.0] * 101
    row[0] = t
    row[1] = 100.0 * t
    row[5] = 200.0 * t
    row[7] = 1.0
    row[14] = 130.0
    row[16] = 1000.0 * t
    row[17] = 0.5 * t
    row[28] = 50.0
    row[34] = 1900.0
    row[36] = 1.0
    return row


def _csv_text(rows: List[List[float]]) -> str:
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(_HEADER_101)
    for r in rows:
        w.writerow(["{:.12e}".format(v) for v in r])
    return buf.getvalue()


# ---------------------------------------------------------------------------
# Fixtures — synthetic Fleet v2 Golden suite
# ---------------------------------------------------------------------------
# Post-Session-4 (2026-05-19) the legacy ``generate_fleet_golden`` tool
# was deleted; the fixture now materialises a tiny ``fleet_v2`` suite
# from the SSOT via ``generate_fleet_v2_golden`` so the
# ``/api/golden/*`` endpoint can resolve scenarios without depending
# on the committed ~5 MB on-disk suite.

# Single rocket keeps the fixture cheap (~0.5 s wall time).
_FAST_FLEET_V2_ROCKET = "tow_lite"


@pytest.fixture(scope="module")
def golden_dir() -> Iterator[Path]:
    """Materialise a tiny fleet_v2 golden suite so the endpoint can resolve scenarios."""
    with tempfile.TemporaryDirectory() as td:
        out = Path(td) / "fleet_v2"
        out.mkdir(parents=True, exist_ok=True)
        entries = [
            e for e in gen.discover_fleet()
            if e.rocket_id == _FAST_FLEET_V2_ROCKET
        ]
        assert entries, (
            f"Fleet v2 SSOT missing {_FAST_FLEET_V2_ROCKET!r} — "
            "check web/public/data/rocket_models/"
        )
        results = [gen.run_scenario(entry, out) for entry in entries]
        manifest = gen._build_manifest(results)  # noqa: SLF001
        gen.write_manifest(manifest, out)
        yield out


@pytest.fixture(scope="module")
def client(golden_dir: Path) -> Iterator[TestClient]:
    golden_mod.set_golden_dir(golden_dir)
    try:
        yield TestClient(create_app())
    finally:
        golden_mod.set_golden_dir(golden_mod._DEFAULT_GOLDEN_DIR)


def _scenario_id(client: TestClient) -> str:
    """Pick the first scenario from the synthetic suite."""
    res = client.get("/api/golden/scenarios")
    assert res.status_code == 200, res.text
    return res.json()["scenarios"][0]["scenario_id"]


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


def test_identical_inline_csvs_pass_every_column(client: TestClient) -> None:
    csv_text = _csv_text([_ramp_row(i * 0.01) for i in range(20)])
    res = client.post(
        "/api/logs/compare",
        json={
            "log_a": {"kind": "inline_csv", "csv": csv_text},
            "log_b": {"kind": "inline_csv", "csv": csv_text},
        },
    )
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["schema_match"] is True
    assert body["passed"] is True
    assert body["error_count"] == 0
    assert len(body["columns"]) == 101
    assert all(c["passed"] for c in body["columns"])


def test_drift_in_invariant_column_fails(client: TestClient) -> None:
    rows_a = [_ramp_row(i * 0.01) for i in range(10)]
    rows_b = [list(r) for r in rows_a]
    rows_b[5][36] = 0.0  # motor_on flip

    res = client.post(
        "/api/logs/compare",
        json={
            "log_a": {"kind": "inline_csv", "csv": _csv_text(rows_a)},
            "log_b": {"kind": "inline_csv", "csv": _csv_text(rows_b)},
        },
    )
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["schema_match"] is True
    assert body["passed"] is False
    assert body["error_count"] >= 1
    motor = next(c for c in body["columns"] if c["column"] == "motor_on")
    assert motor["op"] == "match"
    assert motor["passed"] is False


def test_schema_mismatch_returns_200_with_flag(client: TestClient) -> None:
    """A header-shape disagreement is data, not a server error."""
    bad = "col1,col2\n0,0\n"
    good = _csv_text([_ramp_row(0.0)])
    res = client.post(
        "/api/logs/compare",
        json={
            "log_a": {"kind": "inline_csv", "csv": good},
            "log_b": {"kind": "inline_csv", "csv": bad},
        },
    )
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["schema_match"] is False
    assert body["passed"] is False
    assert body["columns"] == []
    assert body["error_count"] >= 1


def test_golden_scenario_against_itself_passes(client: TestClient) -> None:
    """Pin a scenario, fetch its CSV, then diff it against the same id."""
    sid = _scenario_id(client)
    csv_text = client.get(f"/api/golden/{sid}/log.csv").text
    res = client.post(
        "/api/logs/compare",
        json={
            "log_a": {"kind": "golden_scenario", "scenario_id": sid},
            "log_b": {"kind": "inline_csv", "csv": csv_text},
        },
    )
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["schema_match"] is True
    assert body["passed"] is True
    assert body["n_rows_a"] == body["n_rows_b"]
    assert body["n_rows_a"] > 0


def test_unknown_golden_scenario_returns_404(client: TestClient) -> None:
    res = client.post(
        "/api/logs/compare",
        json={
            "log_a": {"kind": "golden_scenario", "scenario_id": "does_not_exist"},
            "log_b": {"kind": "inline_csv", "csv": _csv_text([_ramp_row(0.0)])},
        },
    )
    assert res.status_code == 404
    assert "does_not_exist" in res.json()["detail"]


def test_tolerance_override_can_rescue_mild_drift(client: TestClient) -> None:
    """A 1.0-kg mass drift busts the default mild tolerance — but a 10-kg
    abs allowance must let it through."""
    rows_a = [_ramp_row(i * 0.01) for i in range(8)]
    rows_b = [list(r) for r in rows_a]
    for r in rows_b:
        r[14] += 1.0  # mass drift well above default 1e-6 abs

    payload = {
        "log_a": {"kind": "inline_csv", "csv": _csv_text(rows_a)},
        "log_b": {"kind": "inline_csv", "csv": _csv_text(rows_b)},
    }
    # Default tolerance: must FAIL on the mass column.
    res_default = client.post("/api/logs/compare", json=payload)
    assert res_default.status_code == 200
    assert res_default.json()["passed"] is False

    # Wide override on the ``mild`` group rescues it.
    res_wide = client.post(
        "/api/logs/compare",
        json={**payload, "tolerance": {"mild": {"abs": 10.0, "rel": 0.0}}},
    )
    assert res_wide.status_code == 200, res_wide.text
    body = res_wide.json()
    assert body["passed"] is True
    mass = next(c for c in body["columns"] if c["column"] == "mass")
    assert mass["passed"] is True
    assert mass["max_abs"] == pytest.approx(1.0)


def test_bad_tolerance_group_returns_400(client: TestClient) -> None:
    res = client.post(
        "/api/logs/compare",
        json={
            "log_a": {"kind": "inline_csv", "csv": _csv_text([_ramp_row(0.0)])},
            "log_b": {"kind": "inline_csv", "csv": _csv_text([_ramp_row(0.0)])},
            "tolerance": {"hi": {"abs": 1.0, "rel": 0.0}},
        },
    )
    assert res.status_code == 400
    detail = res.json()["detail"]
    assert "unknown tolerance group 'hi'" in detail
    # Help the operator: the allowed names should be listed.
    for group in ("invariant", "mild", "high", "zero"):
        assert group in detail


def test_default_response_shape_is_stable(client: TestClient) -> None:
    """Sanity: the wire schema the front-end binds to does not regress."""
    csv_text = _csv_text([_ramp_row(0.0), _ramp_row(0.01)])
    res = client.post(
        "/api/logs/compare",
        json={
            "log_a": {"kind": "inline_csv", "csv": csv_text},
            "log_b": {"kind": "inline_csv", "csv": csv_text},
        },
    )
    body = res.json()
    # Top-level fields the UI reads.
    for key in (
        "schema_match", "n_rows_a", "n_rows_b", "columns",
        "error_count", "warning_count", "passed",
    ):
        assert key in body, f"missing top-level key: {key}"
    # Per-column shape.
    sample = body["columns"][0]
    for key in (
        "column", "group", "op", "passed", "n_rows",
        "max_abs", "rms", "rel_p99", "note",
    ):
        assert key in sample, f"missing column field: {key}"
