"""R3.5.4 — Python-side tests for the MHT binding.

Mirrors the C++ gtest suite but exercises the pybind11 boundary:
enum/struct round-trip, Eigen conversions, std::vector<Measurement>
input, and the returned hypothesis/track lists.

@req SR-NAV-MHT-001 SR-NAV-MHT-002 SR-NAV-MHT-003 SR-NAV-MHT-004
"""
from __future__ import annotations

import math

import numpy as np
import pytest

from m13_py import jihad_py as jp

gnc = jp.gnc


def _meas(t: float, pos: tuple[float, float, float], sigma: float = 1.0) -> "gnc.MhtMeasurement":
    m = gnc.MhtMeasurement()
    m.t = t
    m.pos = np.array(pos, dtype=float)
    m.covariance = np.eye(3) * (sigma * sigma)
    return m


# ---------------------------------------------------------------------------
# Construction + config
# ---------------------------------------------------------------------------
def test_default_config_values() -> None:
    cfg = gnc.MhtConfig()
    assert cfg.max_hypotheses == 16
    assert cfg.pd == pytest.approx(0.9, abs=1e-12)
    assert cfg.confirm_hits == 3
    assert cfg.delete_after_misses == 3


def test_tracker_starts_empty() -> None:
    mht = gnc.MultipleHypothesisTracker()
    assert mht.scans_processed() == 0
    assert mht.next_track_id() == 1
    assert len(mht.confirmed_tracks()) == 0


def test_config_is_reflected_from_constructor() -> None:
    cfg = gnc.MhtConfig()
    cfg.max_hypotheses = 7
    cfg.confirm_hits = 5
    mht = gnc.MultipleHypothesisTracker(cfg)
    out = mht.config()
    assert out.max_hypotheses == 7
    assert out.confirm_hits == 5


# ---------------------------------------------------------------------------
# Tracking
# ---------------------------------------------------------------------------
def test_single_target_confirms_and_velocity_learned() -> None:
    cfg = gnc.MhtConfig()
    cfg.confirm_hits = 3
    cfg.confirm_within_scans = 5
    mht = gnc.MultipleHypothesisTracker(cfg)
    # Constant-velocity target at 10 m/s along +x.
    for k in range(5):
        t = 0.1 * (k + 1)
        mht.step(t, [_meas(t, (10.0 * t, 0.0, 0.0))])
    confirmed = mht.confirmed_tracks()
    assert len(confirmed) >= 1
    tr = confirmed[0]
    assert tr.status == gnc.TrackStatus.Confirmed
    assert abs(tr.pos[0] - 5.0) < 2.0
    assert tr.vel[0] > 5.0  # velocity learned in +x
    assert tr.hits >= 3


def test_two_separated_targets_confirm() -> None:
    cfg = gnc.MhtConfig()
    cfg.confirm_hits = 3
    cfg.max_hypotheses = 32
    mht = gnc.MultipleHypothesisTracker(cfg)
    for k in range(5):
        t = 0.1 * (k + 1)
        mht.step(
            t,
            [
                _meas(t, (100.0 + 5.0 * t, 0.0, 0.0)),
                _meas(t, (-100.0 - 5.0 * t, 10.0, 0.0)),
            ],
        )
    confirmed = mht.confirmed_tracks()
    assert len(confirmed) >= 2


def test_clutter_does_not_confirm() -> None:
    cfg = gnc.MhtConfig()
    cfg.confirm_hits = 3
    cfg.delete_after_misses = 2
    mht = gnc.MultipleHypothesisTracker(cfg)
    positions = [
        (50, 20, 0), (-80, -40, 10), (120, -60, -30), (-30, 60, 40),
        (200, -10, 5), (-150, 70, -20), (0, -90, 15), (80, 30, -50),
        (-200, 0, 25), (60, -70, 35),
    ]
    for k, p in enumerate(positions):
        t = 0.1 * (k + 1)
        mht.step(t, [_meas(t, p)])
    assert len(mht.confirmed_tracks()) == 0


# ---------------------------------------------------------------------------
# Probability / pruning contract
# ---------------------------------------------------------------------------
def test_hypothesis_probabilities_sum_to_one() -> None:
    mht = gnc.MultipleHypothesisTracker()
    mht.step(0.1, [_meas(0.1, (10, 0, 0)), _meas(0.1, (0, 10, 0))])
    total = sum(h.probability for h in mht.hypotheses)
    assert total == pytest.approx(1.0, abs=1e-9)


def test_hypothesis_cap_honoured() -> None:
    cfg = gnc.MhtConfig()
    cfg.max_hypotheses = 5
    mht = gnc.MultipleHypothesisTracker(cfg)
    for k in range(10):
        t = 0.1 * (k + 1)
        mht.step(
            t,
            [
                _meas(t, (100.0 + 5.0 * t, 0.0, 0.0)),
                _meas(t, (0.0, 50.0, 0.0)),
                _meas(t, (-100.0, 0.0, 0.0)),
            ],
        )
        assert len(mht.hypotheses) <= cfg.max_hypotheses


# ---------------------------------------------------------------------------
# Lifecycle
# ---------------------------------------------------------------------------
def test_reset_restores_initial_state() -> None:
    mht = gnc.MultipleHypothesisTracker()
    mht.step(0.1, [_meas(0.1, (1, 2, 3))])
    assert mht.scans_processed() >= 1
    mht.reset()
    assert mht.scans_processed() == 0
    assert mht.next_track_id() == 1
    assert len(mht.confirmed_tracks()) == 0


def test_covariance_is_positive_semidefinite_after_updates() -> None:
    mht = gnc.MultipleHypothesisTracker()
    for k in range(4):
        t = 0.1 * (k + 1)
        mht.step(t, [_meas(t, (10.0 * t, 0.0, 0.0))])
        for h in mht.hypotheses:
            for tr in h.tracks:
                cov = np.asarray(tr.covariance)
                eigs = np.linalg.eigvalsh(cov)
                assert float(eigs.min()) > -1e-9


def test_track_pos_vel_accessors_match_state_split() -> None:
    mht = gnc.MultipleHypothesisTracker()
    mht.step(0.1, [_meas(0.1, (7, -3, 2), sigma=0.5)])
    tr = mht.hypotheses[0].tracks[0]
    state = np.asarray(tr.state).flatten()
    assert np.allclose(np.asarray(tr.pos).flatten(), state[:3])
    assert np.allclose(np.asarray(tr.vel).flatten(), state[3:])
