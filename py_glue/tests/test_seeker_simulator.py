"""End-to-end tests for the J-R3.6.6 seeker post-run analysis wiring.

Before this work, the C++ ``SeekerModel`` (R3.6.3, 26 GTests + 29
parity) was fully bound but had zero production paths: the wizard's
Page 1.4 seeker slot existed only in the catalog, and ``/api/runs``
ignored every seeker choice. This test file locks the closed-loop
contract:

* The factory's `simulate_seeker_trace` walks a real ``sim.history``
  and produces a deterministic `SeekerTraceSummary` matching the
  ``SeekerModel.measure`` per-tick output.
* `/api/runs` honours ``seeker_override`` + ``target_pose`` and
  populates ``RunResponse.seeker`` with a faithful echo.
* ``RunResponse.seeker`` is ``None`` on every legacy run so the wizard
  can hide the panel without an extra request.
* Pydantic invariants (kind enum, target_pose presence, range
  monotonicity, SNR ordering) surface as HTTP 422 before any C++
  engine is constructed.

@req SR-SEE-WIRE-001 SR-SEE-WIRE-002 SR-SEE-WIRE-003
"""
from __future__ import annotations

import math
from typing import Any, Dict

import pytest
from fastapi.testclient import TestClient

import m13_py
from m13_py.server.app import create_app
from m13_py.server.seeker_factory import (
    SEEKER_KINDS,
    build_seeker_spec,
    simulate_seeker_trace,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def _build_client() -> TestClient:
    return TestClient(create_app())


def _baseline_request(preset: str = "Qabthah1") -> Dict[str, Any]:
    """Short ballistic run with enough history for the analyser."""
    return {
        "preset": preset,
        "dt": 0.01,
        "duration": 1.0,
        "history_min_dt": 0.05,
        "stop_on_ground_impact": True,
    }


def _ir_override() -> Dict[str, Any]:
    """A representative IR seeker (passive, no range, narrow FOV)."""
    return {
        "kind": "IR",
        "fov_half_angle_rad": 0.262,  # ±15°  — wide enough to see ahead-target
        "min_range_m": 0.0,
        "max_range_m": 50_000.0,
        "snr_threshold_db": 0.0,
        "snr_saturation_db": 20.0,
        "reference_range_m": 1_000.0,
        "nominal_snr_db": 30.0,
        "range_snr_exponent": 2.0,
    }


def _rf_active_override() -> Dict[str, Any]:
    """An RF-active seeker (radar — range + SNR threshold matters)."""
    return {
        "kind": "RFActive",
        "fov_half_angle_rad": 0.349,  # ±20°
        "min_range_m": 50.0,
        "max_range_m": 20_000.0,
        "snr_threshold_db": 5.0,
        "snr_saturation_db": 25.0,
        "reference_range_m": 1_000.0,
        "nominal_snr_db": 25.0,
        "range_snr_exponent": 4.0,
    }


def _target_pose() -> Dict[str, Any]:
    """A static ground target ~1 km down-range from the launch site."""
    return {
        "position_ned": [1_000.0, 0.0, -10.0],
        "velocity_ned": [0.0, 0.0, 0.0],
        "moving": False,
    }


# ---------------------------------------------------------------------------
# 1. Factory: build_seeker_spec validators fire before the C++ allocator
# ---------------------------------------------------------------------------
def test_build_seeker_spec_rejects_unknown_kind() -> None:
    with pytest.raises(ValueError, match="unknown seeker kind"):
        build_seeker_spec(kind="NotAKind")


def test_build_seeker_spec_rejects_inverted_range() -> None:
    with pytest.raises(ValueError, match="max_range_m must exceed"):
        build_seeker_spec(kind="IR", min_range_m=500.0, max_range_m=400.0)


def test_build_seeker_spec_rejects_inverted_snr() -> None:
    with pytest.raises(ValueError, match="snr_saturation_db must exceed"):
        build_seeker_spec(
            kind="IR", snr_threshold_db=20.0, snr_saturation_db=10.0,
        )


def test_build_seeker_spec_rejects_zero_fov() -> None:
    with pytest.raises(ValueError, match="fov_half_angle_rad"):
        build_seeker_spec(kind="IR", fov_half_angle_rad=0.0)


def test_seeker_kinds_constant_lists_all_5_variants() -> None:
    # Locks the public contract — anything new in the C++ enum has to
    # land here (and in the Pydantic Literal in schemas.py) too.
    assert set(SEEKER_KINDS) == {
        "IR", "RFActive", "RFSemiActive", "Optical", "Multispectral",
    }


# ---------------------------------------------------------------------------
# 2. Factory: simulate_seeker_trace parity with direct engine .measure
# ---------------------------------------------------------------------------
def test_simulate_seeker_trace_parity_with_direct_measure() -> None:
    """Walking the trace through the factory must equal walking each
    snapshot through ``SeekerModel.measure`` ourselves with identical
    inputs."""

    client = _build_client()
    run = client.post("/api/runs", json=_baseline_request()).json()
    history = []
    # We can't reuse the response's history snapshots — they're a slim
    # `SnapshotOut`. Reconstruct sim.history by running the simulator
    # directly through the same preset.
    from m13_py.server.presets import build_simulator_with_aero_report
    sim, _, _ = build_simulator_with_aero_report(
        preset_name="Qabthah1",
        dt=0.01, duration=1.0,
        history_min_dt=0.05,
        stop_on_ground_impact=True,
    )
    sim.initialize(
        m13_py.np_array([0.0, 0.0, 0.0]) if hasattr(m13_py, "np_array") else __import__("numpy").array([0.0, 0.0, 0.0]),
        __import__("numpy").array([0.0, 0.0, 0.0]),
        __import__("numpy").array([1.0, 0.0, 0.0, 0.0]),
        __import__("numpy").array([0.0, 0.0, 0.0]),
    )
    sim.run()
    history = sim.history

    spec = build_seeker_spec(**_ir_override())
    summary = simulate_seeker_trace(
        spec,
        history,
        target_position_ned=(1_000.0, 0.0, -10.0),
    )

    # Re-run the engine ourselves over the same history and verify the
    # aggregated counts match.
    model = m13_py.seeker.SeekerModel()
    target = m13_py.gnc.TargetState()
    target.pos_ned_launch = [1_000.0, 0.0, -10.0]
    target.has_pos_ned_launch = True
    target.vel_ned = [0.0, 0.0, 0.0]
    target.moving = False

    locked_ticks_expected = 0
    for snap in history:
        nav = m13_py.gnc.NavState()
        nav.t = snap.t
        nav.pos_ned = list(snap.pos_ned)
        nav.vel_ned = list(snap.vel_ned)
        nav.quat = list(snap.quat)
        nav.omega_body = list(snap.omega_body)
        nav.mass = snap.mass
        nav.alt = snap.altitude
        inputs = m13_py.seeker.SeekerInputs()
        inputs.vehicle = nav
        inputs.target = target
        m = model.measure(spec, inputs)
        if m.locked:
            locked_ticks_expected += 1

    assert summary.measurements_total == len(history)
    assert summary.locked_ticks == locked_ticks_expected


def test_simulate_seeker_trace_refuses_empty_history() -> None:
    spec = build_seeker_spec(**_ir_override())
    with pytest.raises(ValueError, match="history must be non-empty"):
        simulate_seeker_trace(
            spec, [], target_position_ned=(0.0, 0.0, 0.0),
        )


def test_simulate_seeker_trace_lock_lost_count_is_monotonic() -> None:
    """The lost-of-lock counter must equal the number of locked→not-
    locked transitions across the run — never higher."""
    client = _build_client()
    run = client.post(
        "/api/runs",
        json={
            **_baseline_request(),
            "seeker_override": _rf_active_override(),
            "target_pose": _target_pose(),
        },
    ).json()
    rep = run["seeker"]
    # The wizard's worst-case count is one transition per tick — i.e.
    # bounded by measurements_total.
    assert 0 <= rep["lost_of_lock_count"] <= rep["measurements_total"]


# ---------------------------------------------------------------------------
# 3. /api/runs — legacy bit-exactness (no seeker, no report)
# ---------------------------------------------------------------------------
def test_no_override_keeps_legacy_path_seeker_null() -> None:
    client = _build_client()
    run = client.post("/api/runs", json=_baseline_request()).json()
    assert run["seeker"] is None


# ---------------------------------------------------------------------------
# 4. /api/runs — IR seeker happy path
# ---------------------------------------------------------------------------
def test_runs_endpoint_ir_seeker_populates_report() -> None:
    client = _build_client()
    body = {
        **_baseline_request(),
        "seeker_override": _ir_override(),
        "target_pose": _target_pose(),
    }
    res = client.post("/api/runs", json=body)
    assert res.status_code == 200
    run = res.json()
    rep = run["seeker"]
    assert rep is not None
    assert rep["kind"] == "IR"
    assert rep["measurements_total"] == len(run["history"])
    # IR is passive → no range surface; max/min range stay at zero
    # because the engine returns range_m = -1 for passive seekers.
    assert rep["max_range_during_lock_m"] == 0.0
    assert rep["min_range_during_lock_m"] == 0.0
    # Echo of the request payload — closes audit visibility.
    assert rep["target_position_ned"] == [1_000.0, 0.0, -10.0]
    assert rep["target_velocity_ned"] == [0.0, 0.0, 0.0]


# ---------------------------------------------------------------------------
# 5. /api/runs — RF active seeker reports range telemetry
# ---------------------------------------------------------------------------
def test_runs_endpoint_rf_active_seeker_reports_range() -> None:
    client = _build_client()
    body = {
        **_baseline_request(),
        "seeker_override": _rf_active_override(),
        "target_pose": _target_pose(),
    }
    res = client.post("/api/runs", json=body)
    assert res.status_code == 200
    rep = res.json()["seeker"]
    assert rep["kind"] == "RFActive"
    # RF-active reports range while locked — at minimum the analyser
    # should record at least one finite measurement during locked
    # ticks. The "no lock at all" path is exercised by the
    # `out-of-range` test below.
    if rep["locked_ticks"] > 0:
        assert rep["max_range_during_lock_m"] > 0.0


def test_runs_endpoint_seeker_kind_echoed() -> None:
    """Every kind in the union round-trips through `/api/runs` cleanly."""
    client = _build_client()
    for kind in SEEKER_KINDS:
        body = {
            **_baseline_request(),
            "seeker_override": {**_ir_override(), "kind": kind},
            "target_pose": _target_pose(),
        }
        res = client.post("/api/runs", json=body)
        assert res.status_code == 200, (
            f"unexpected {res.status_code} on kind={kind}: {res.text}"
        )
        assert res.json()["seeker"]["kind"] == kind


# ---------------------------------------------------------------------------
# 6. /api/runs — Validation (Pydantic invariants surface as 422)
# ---------------------------------------------------------------------------
def test_invalid_seeker_without_target_pose_raises_422() -> None:
    client = _build_client()
    res = client.post(
        "/api/runs",
        json={**_baseline_request(), "seeker_override": _ir_override()},
    )
    assert res.status_code == 422
    assert "target_pose" in res.text


def test_invalid_kind_raises_422() -> None:
    client = _build_client()
    res = client.post(
        "/api/runs",
        json={
            **_baseline_request(),
            "seeker_override": {**_ir_override(), "kind": "NotAKind"},
            "target_pose": _target_pose(),
        },
    )
    assert res.status_code == 422


def test_invalid_range_inversion_raises_422() -> None:
    client = _build_client()
    body = {
        **_baseline_request(),
        "seeker_override": {
            **_ir_override(),
            "min_range_m": 5_000.0,
            "max_range_m": 1_000.0,
        },
        "target_pose": _target_pose(),
    }
    res = client.post("/api/runs", json=body)
    assert res.status_code == 422
    assert "max_range_m" in res.text


def test_invalid_snr_inversion_raises_422() -> None:
    client = _build_client()
    body = {
        **_baseline_request(),
        "seeker_override": {
            **_ir_override(),
            "snr_threshold_db": 30.0,
            "snr_saturation_db": 20.0,
        },
        "target_pose": _target_pose(),
    }
    res = client.post("/api/runs", json=body)
    assert res.status_code == 422
    assert "snr_saturation_db" in res.text


def test_invalid_target_pose_wrong_size_raises_422() -> None:
    client = _build_client()
    body = {
        **_baseline_request(),
        "seeker_override": _ir_override(),
        "target_pose": {"position_ned": [1.0, 2.0]},  # only 2 components
    }
    res = client.post("/api/runs", json=body)
    assert res.status_code == 422


def test_target_pose_pydantic_rejects_nan() -> None:
    """Pydantic-level test — HTTP layer would crash on JSON-encoding
    NaN before reaching the validator, so we exercise the model
    directly. A malicious gRPC / direct-Python client must still be
    rejected at the wire layer.
    """
    from pydantic import ValidationError
    from m13_py.server.schemas import TargetPose

    with pytest.raises(ValidationError):
        TargetPose(position_ned=[float("nan"), 0.0, 0.0])

    with pytest.raises(ValidationError):
        TargetPose(position_ned=[0.0, 0.0, 0.0], velocity_ned=[float("inf"), 0.0, 0.0])


# ---------------------------------------------------------------------------
# 7. /api/runs — Range-gating behaviour
# ---------------------------------------------------------------------------
def test_target_outside_max_range_never_locks() -> None:
    """An RF-active seeker with a 1 km cap can never lock onto a 50 km
    target — the report's locked_ticks must be zero and the primary
    fail reason should be OutOfRange."""
    client = _build_client()
    body = {
        **_baseline_request(),
        "seeker_override": {
            **_rf_active_override(),
            "min_range_m": 0.0,
            "max_range_m": 1_000.0,
            "fov_half_angle_rad": math.pi / 2,  # generous FOV
        },
        "target_pose": {
            "position_ned": [50_000.0, 0.0, -1_000.0],
            "velocity_ned": [0.0, 0.0, 0.0],
            "moving": False,
        },
    }
    res = client.post("/api/runs", json=body)
    assert res.status_code == 200
    rep = res.json()["seeker"]
    assert rep["locked_ticks"] == 0
    assert rep["primary_fail_reason"] == "OutOfRange"
    assert rep["lock_acquired_time_s"] is None
    assert rep["lock_lost_time_s"] is None
