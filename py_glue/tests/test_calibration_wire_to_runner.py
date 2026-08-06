"""Wire-level integration tests for applying durable calibration evidence.

Mirrors Rule #14 wire-level discipline (FastAPI TestClient, not mocked) and
Rule #29 essential #4 (cross-boundary schema parity).

Trace:

  1. Stage 6 projects coefficients from configuration-bound, real-HAL
     evidence into ``RunRequest.calibration_override``.

  2. The C++ ``ClosedLoopRunner`` ctor reads the override and constructs
     ``CalibratedImu(*sim_imu, AccelCalibration{bias, M}, GyroBiasModel{c0=bias})``
     instead of the identity defaults.

  3. The EKF sees corrected samples — proven by the trajectory differing
     bit-for-bit from the identity run (the calibration coefficients
     reach the navigation hot path, not just the audit log).

Per Rule #29: essential #4 (wire-level schema parity) + #6
(fault-injection) + #9 (reproducibility).
"""
from __future__ import annotations

import os

import pytest
from fastapi.testclient import TestClient

os.environ.setdefault("JIHAD_AUDIT_SIGNING_KEY", "x" * 64)
os.environ.setdefault(
    "JIHAD_USERS",
    "cal:calpass:engineer|operator|flight_director|approver|viewer",
)

from m13_py.server import audit, auth  # noqa: E402
from m13_py.server.app import create_app  # noqa: E402


run_client = TestClient(create_app())


@pytest.fixture(autouse=True)
def _isolated_audit_db(tmp_path, monkeypatch) -> None:
    """Use a per-test audit DB so calibration wire tests do not depend on
    any developer-local audit_chain.db.

    Rule #66 invariants (durable evidence + corruption detection) are
    covered explicitly in test_audit_durability.py against an isolated
    database; these wire tests only need a functioning chain, not the
    operator's real ledger.
    """

    db_path = tmp_path / "audit_chain.db"
    monkeypatch.setattr(audit, "_DB_PATH", db_path)
    audit._reset_for_tests()
    try:
        yield
    finally:
        # Clear in-memory state so subsequent modules can reinitialise
        # against their own DB path without carrying our test cache.
        with audit._LOCK:  # type: ignore[attr-defined]
            audit._ENTRIES.clear()  # type: ignore[attr-defined]
            audit._COUNTER = 0  # type: ignore[attr-defined]
        audit._DB_INITIALIZED = False  # type: ignore[attr-defined]


@pytest.fixture(autouse=True)
def _auth_default_header() -> None:
    """Attach a default bearer header so the guarded probes pass auth.

    Role membership is baked into the token at login (require_role reads the
    decoded payload, not the live user table), so the header survives any
    cross-module re-seed.
    """
    os.environ["JIHAD_USERS"] = (
        "cal:calpass:engineer|operator|flight_director|approver|viewer"
    )
    auth._USERS, auth._ROLES = auth._seed_users()
    login = run_client.post(
        "/api/auth/login", json={"username": "cal", "password": "calpass"}
    )
    assert login.status_code == 200, login.text
    run_client.headers.update(
        {"Authorization": f"Bearer {login.json()['token']}"}
    )
    yield


# ---------------------------------------------------------------------------
# Layer 4 — Pydantic schema (CalibrationOverride) bounds + matrix shape
# ---------------------------------------------------------------------------

def test_calibration_override_rejects_out_of_bounds_bias() -> None:
    """Rule #13 fail-loud — bias > 5 m/s² rejected at the schema."""
    from m13_py.server.schemas import CalibrationOverride
    with pytest.raises(Exception):
        CalibrationOverride(accel_bias_x_m_s2=10.0)


def test_calibration_override_rejects_wrong_matrix_shape() -> None:
    """Rule #13 — non-3x3 matrix rejected at the schema."""
    from m13_py.server.schemas import CalibrationOverride
    with pytest.raises(Exception):
        CalibrationOverride(accel_matrix=[[1.0, 0.0], [0.0, 1.0]])


def test_calibration_override_rejects_non_finite_matrix() -> None:
    """Rule #12 adversarial — NaN/Inf in matrix rejected at the schema."""
    from m13_py.server.schemas import CalibrationOverride
    with pytest.raises(Exception):
        CalibrationOverride(
            accel_matrix=[[float("nan"), 0.0, 0.0], [0.0, 1.0, 0.0], [0.0, 0.0, 1.0]]
        )


# ---------------------------------------------------------------------------
# Layer 6 — C++ ClosedLoopRunner consumes the override via CalibratedImu
# ---------------------------------------------------------------------------

def test_calibration_config_reaches_runner_via_pybind() -> None:
    """The C++ side accepts the override and reports has_nonidentity."""
    import m13_py  # type: ignore
    cc = m13_py.sim.CalibrationConfig()
    assert not cc.has_nonidentity()

    cc.accel_bias = [0.05, -0.02, 0.10]
    cc.gyro_bias = [0.001, -0.0005, 0.0008]
    assert cc.has_nonidentity()

    # Round-trip the values (Rule #20 determinism).
    assert abs(cc.accel_bias[0] - 0.05) < 1e-12
    assert abs(cc.gyro_bias[2] - 0.0008) < 1e-12


# ---------------------------------------------------------------------------
# Layer 7 — End-to-end EKF integration (the "EKF integration" deliverable)
#
# Proves the calibration_override actually reaches the navigation hot path
# (not just the pybind boundary). The methodology:
#
#   * Same `imu_config` (which constructs SimulatedImu adding noise to
#     truth) in both runs.
#   * Run A: no calibration_override → CalibratedImu uses identity
#     accel + identity gyro → EKF sees raw noisy samples.
#   * Run B: calibration_override with non-zero accel_bias + gyro_bias
#     → CalibratedImu subtracts those biases before the EKF sees the
#     sample → the EKF history differs measurably from Run A.
#
# If the override were ignored (the pre-J-R7.CAL-WIRE-1 bug — CalibratedImu
# always built with identity_*()), Run A and Run B would be bit-identical.
# Any measurable divergence on the SAME RNG seed confirms the calibration
# reached the navigation backend through the EKF predict step.
# ---------------------------------------------------------------------------

_RUN_REQUEST_TEMPLATE = {
    # Canonical RunRequest wire names. `target` was a Burn-board field and
    # `rocketId`/`duration_s` were retired aliases; extra="forbid" must catch
    # them instead of letting this integration test exercise a stale payload.
    "preset": "aim9_lite",
    "duration": 2.0,
    # This test isolates calibration influence from round-earth/geoid/terrain
    # dependencies; ECEF behavior is covered by its dedicated endpoint tests.
    "integration_frame": "flat_ned",
    # RunRequest schema uses FLAT backend fields (NOT a nested `gnc` block).
    # Without these, `gnc_specified` is False and the run takes the legacy
    # `sim.run()` open-loop path that bypasses ClosedLoopRunner entirely —
    # the override would be carried on the request but never reach the
    # runner's CalibratedImu construction (Rule #16 failure mode that
    # WOULD have made this test silently pass even with a broken wire).
    "navigation_backend": "ekf15",
    "guidance_backend":   "pn",
    "control_backend":    "three-loop",
    "allocation_backend": "fins",
    "target_pose": {
        "position_ned": [5000.0, 0.0, -1000.0],
        "velocity_ned": [0.0, 0.0, 0.0],
    },
    # Stage 3.1 sensors block — REQUIRED to trigger the runner's
    # imu_config / SimulatedImu / CalibratedImu construction path
    # (app.py:1524 builds imu_config only when req.sensors is present).
    # Without this, the override would be passed to the runner but
    # there would be no CalibratedImu to apply it to.
    "sensors": {
        "mode": "custom",
        "perPhase": {
            "boost":    {"imu": True, "gps": False, "baro": False, "mag": False},
            "coast":    {"imu": True, "gps": False, "baro": False, "mag": False},
            "terminal": {"imu": True, "gps": False, "baro": False, "mag": False},
        },
        "noiseMultipliers": {"imu": 1.0, "gps": 1.0, "baro": 1.0, "mag": 1.0},
        # bmi088 chip baseline (real bias-stability + noise-density values)
        # makes the SimulatedImu inject realistic per-axis bias each tick;
        # the CalibratedImu wrapper then subtracts the override before the
        # EKF sees the sample, producing a measurably different trajectory.
        "imu": {"chipRef": "bmi088"},
    },
}


def _run_endpoint(*, with_override: bool) -> dict:
    """POST /api/runs with (or without) calibration_override; return body."""
    body = dict(_RUN_REQUEST_TEMPLATE)
    if with_override:
        body["calibration_override"] = {
            "accel_bias_x_m_s2": 0.05,
            "accel_bias_y_m_s2": -0.02,
            "accel_bias_z_m_s2": 0.10,
            "accel_matrix": [
                [1.0, 0.0, 0.0],
                [0.0, 1.0, 0.0],
                [0.0, 0.0, 1.0],
            ],
            "gyro_bias_x_rad_s": 0.001,
            "gyro_bias_y_rad_s": -0.0005,
            "gyro_bias_z_rad_s": 0.0008,
        }
    response = run_client.post("/api/runs", json=body)
    assert response.status_code == 200, response.text
    return response.json()


def test_calibration_override_changes_run_history() -> None:
    """Layer 7 EKF integration — override actually reaches the nav hot path.

    The same RNG seed + same noisy IMU config in both runs. The override
    must produce a measurably different trajectory because CalibratedImu
    subtracts the bias before the EKF predict step.

    If the runner ignored the override (the pre-J-R7.CAL-WIRE-1 bug
    where CalibratedImu always used identity_*()), the two histories
    would be bit-identical (Rule #20 determinism on the same seed).
    Any divergence confirms the wire is alive.
    """
    run_baseline = _run_endpoint(with_override=False)
    run_corrected = _run_endpoint(with_override=True)

    # Same duration + dt SHOULD produce comparable histories; small
    # numerical differences (e.g. abort conditions) may trim 1-2 tail
    # samples. Guard against degenerate runs but compare over the
    # overlapping prefix.
    hist_base = run_baseline["history"]
    hist_corr = run_corrected["history"]
    assert len(hist_base) > 0 and len(hist_corr) > 0

    # Sample a mid-run snapshot. With identity calibration, the EKF integrates
    # raw noisy samples; with the override, the bias is subtracted before
    # integration. The trajectories must differ on SOME sample.
    mid = min(len(hist_base), len(hist_corr)) // 2
    base_sample = hist_base[mid]
    corr_sample = hist_corr[mid]

    # Quaternion or position must diverge by some measurable amount.
    # We don't pin the exact delta (it depends on the sim, EKF tuning,
    # and bias magnitude) — only that ≥ 1 nav field differs from baseline.
    diff_fields: list[str] = []
    for field in ("quat", "pos_ned", "vel_ned", "omega_body"):
        a = base_sample.get(field)
        b = corr_sample.get(field)
        if a is None or b is None:
            continue
        if isinstance(a, list) and isinstance(b, list):
            for ai, bi in zip(a, b):
                if abs(float(ai) - float(bi)) > 1e-9:
                    diff_fields.append(field)
                    break

    assert diff_fields, (
        "EKF integration BROKEN: history with calibration_override is "
        "bit-identical to baseline. The override did not reach the "
        "navigation hot path — CalibratedImu is still constructed with "
        "identity_*() instead of the supplied AccelCalibration + GyroBiasModel. "
        "(J-R7.CAL-WIRE-1 regression — Rule #16 reach gap re-opened.)"
    )


def test_calibration_override_reproducible_across_runs() -> None:
    """Rule #20 — same seed + same override → bit-identical history."""
    run_a = _run_endpoint(with_override=True)
    run_b = _run_endpoint(with_override=True)

    hist_a = run_a["history"]
    hist_b = run_b["history"]
    assert len(hist_a) == len(hist_b)

    # Spot-check a deterministic field across the entire history.
    for i, (sa, sb) in enumerate(zip(hist_a, hist_b)):
        a_pos = sa.get("pos_ned")
        b_pos = sb.get("pos_ned")
        if a_pos and b_pos:
            for j, (ai, bi) in enumerate(zip(a_pos, b_pos)):
                assert ai == bi, \
                    f"Determinism break at sample {i} pos_ned[{j}]: {ai} vs {bi}"
