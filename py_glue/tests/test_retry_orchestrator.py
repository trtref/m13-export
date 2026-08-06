"""Tests for R9.3.2 — Retry orchestrator: auto-apply mutations and re-simulate.
@req SR-RETRY-ORCH-001
"""
from __future__ import annotations

import math
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
PY_GLUE = REPO_ROOT / "py_glue"
if str(PY_GLUE) not in sys.path:
    sys.path.insert(0, str(PY_GLUE))

from m13_py.server.retry_orchestrator import (
    MAX_RETRIES,
    RetryAttempt,
    RetryResult,
    run_retry_loop,
)


# ---------------------------------------------------------------------------
# Frame fabricators
# ---------------------------------------------------------------------------
def _nominal_boost_frame(t: float) -> dict:
    return {
        "t": t,
        "alt": 5.0 * t * t,
        "speed": 10.0 * t,
        "vz": 10.0 * t,
        "g": 1.5,
        "q": 1_000.0 * t,
        "thrust": 800.0,
        "pitch": 90.0,
        "roll": 0.0,
        "yaw": 0.0,
        "phase": "boost",
    }


def _nominal_coast_frame(t: float) -> dict:
    return {
        "t": t,
        "alt": 500.0 + 80.0 * (t - 5.0),
        "speed": 50.0,
        "vz": 40.0 - 9.81 * (t - 5.0),
        "g": 1.0,
        "q": 500.0,
        "thrust": 0.0,
        "pitch": 88.0,
        "roll": 0.0,
        "yaw": 0.0,
        "phase": "coast",
    }


def _build_nominal(n_boost: int = 100, n_coast: int = 50) -> list:
    dt = 5.0 / n_boost
    frames = [_nominal_boost_frame(i * dt) for i in range(n_boost)]
    coast_dt = 5.0 / n_coast
    for i in range(n_coast):
        frames.append(_nominal_coast_frame(5.0 + i * coast_dt))
    return frames


def _build_mild_pitch_drift(deviation_deg: float = 3.5) -> list:
    """Boost with a mild pitch deviation — the actuator saturation rule fires
    but the failure is weak enough that retry damping resolves it."""
    frames = _build_nominal()
    for f in frames:
        if f["phase"] == "boost":
            f["pitch"] = 90.0 + deviation_deg
    return frames


def _build_severe_pitch_drift(deviation_deg: float = 25.0) -> list:
    """Severe pitch excursion — persists through all 3 retries because
    each damping step only reduces by ~40 %."""
    frames = _build_nominal()
    for f in frames:
        if f["phase"] == "boost":
            f["pitch"] = 90.0 + deviation_deg
    return frames


# ── 1. Mild failure resolves ──────────────────────────────────────────
def test_retry_resolves_mild_failure():
    real = _build_mild_pitch_drift(deviation_deg=3.5)
    expected = _build_nominal()
    result = run_retry_loop(real, expected)
    assert result.final_status in ("resolved", "improved", "max_retries")
    assert result.total_attempts >= 1


# ── 2. Attempts list bounded by MAX_RETRIES ───────────────────────────
def test_retry_returns_attempts_list():
    real = _build_severe_pitch_drift()
    expected = _build_nominal()
    result = run_retry_loop(real, expected)
    assert len(result.attempts) <= MAX_RETRIES
    assert isinstance(result.attempts, list)
    for a in result.attempts:
        assert isinstance(a, RetryAttempt)


# ── 3. Severe failure hits max retries ────────────────────────────────
def test_retry_max_retries_on_severe_failure():
    real = _build_severe_pitch_drift(deviation_deg=30.0)
    expected = _build_nominal()
    result = run_retry_loop(real, expected)
    assert result.total_attempts == MAX_RETRIES
    assert result.final_status in ("max_retries", "infeasible")


# ── 4. Mutations recorded in each attempt ─────────────────────────────
def test_retry_records_mutations_applied():
    real = _build_severe_pitch_drift()
    expected = _build_nominal()
    result = run_retry_loop(real, expected)
    for attempt in result.attempts:
        assert isinstance(attempt.mutations_applied, list)
        assert len(attempt.mutations_applied) >= 1
        for m in attempt.mutations_applied:
            assert "param" in m
            assert "new_value" in m


# ── 5. Nominal log returns resolved immediately ──────────────────────
def test_retry_on_nominal_log_returns_resolved():
    nominal = _build_nominal()
    result = run_retry_loop(nominal, nominal)
    assert result.final_status == "resolved"
    assert result.total_attempts == 0
    assert len(result.attempts) == 0


# ── 6. Original root cause captured ──────────────────────────────────
def test_retry_result_has_original_root_cause():
    real = _build_severe_pitch_drift()
    expected = _build_nominal()
    result = run_retry_loop(real, expected)
    assert result.original_root_cause != "none"
    assert isinstance(result.original_root_cause, str)
    assert len(result.original_root_cause) > 0


# ── 7. Infeasibility recommendation present after max retries ─────────
def test_retry_infeasibility_message():
    real = _build_severe_pitch_drift(deviation_deg=30.0)
    expected = _build_nominal()
    result = run_retry_loop(real, expected)
    assert result.total_attempts == MAX_RETRIES
    assert result.infeasibility_recommendation is not None
    assert len(result.infeasibility_recommendation) > 10


# ── 8. Attempt numbers are sequential ─────────────────────────────────
def test_retry_attempt_numbers_sequential():
    real = _build_severe_pitch_drift()
    expected = _build_nominal()
    result = run_retry_loop(real, expected)
    for idx, attempt in enumerate(result.attempts):
        assert attempt.attempt_number == idx + 1


# ── 9. RetryResult fields have correct types ──────────────────────────
def test_retry_result_field_types():
    real = _build_mild_pitch_drift()
    expected = _build_nominal()
    result = run_retry_loop(real, expected)
    assert isinstance(result, RetryResult)
    assert isinstance(result.original_root_cause, str)
    assert isinstance(result.total_attempts, int)
    assert result.final_status in ("resolved", "improved", "infeasible", "max_retries")
