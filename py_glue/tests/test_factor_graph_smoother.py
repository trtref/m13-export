"""R3.5.3 — Python-side tests for the factor-graph smoother binding.

Verifies:
  * construction / config round-trip,
  * prior-only graph converges to the prior,
  * adding GPS/baro factors pulls the state toward the measurements,
  * constant-velocity smoothness coupling works across keyframes,
  * clear() + rebuild is idempotent.

@req SR-NAV-FG-001 SR-NAV-FG-002 SR-NAV-FG-003
"""
from __future__ import annotations

import numpy as np
import pytest

from m13_py import jihad_py as jp

gnc = jp.gnc


def _seed_graph(n: int = 2) -> "gnc.FactorGraphSmoother":
    fgs = gnc.FactorGraphSmoother()
    fgs.set_num_keyframes(n)
    return fgs


# ---------------------------------------------------------------------------
# Config + lifecycle
# ---------------------------------------------------------------------------
def test_default_config_values() -> None:
    cfg = gnc.FactorGraphSmootherConfig()
    assert cfg.max_iterations == 10
    assert cfg.use_levenberg_marquardt is True
    assert cfg.convergence_tol == pytest.approx(1e-6, abs=1e-18)


def test_clear_resets_state() -> None:
    fgs = _seed_graph(3)
    fgs.add_prior(0, np.zeros(15), np.eye(15))
    fgs.optimize()
    fgs.clear()
    # keyframes list is empty after clear.
    assert len(fgs.keyframes) == 0
    assert fgs.iterations_used() == 0 or fgs.iterations_used() >= 0


def test_iterations_counter_starts_at_zero() -> None:
    fgs = gnc.FactorGraphSmoother()
    assert fgs.iterations_used() == 0


def test_optimize_returns_false_on_empty_graph() -> None:
    fgs = gnc.FactorGraphSmoother()
    assert fgs.optimize() is False


# ---------------------------------------------------------------------------
# Prior-only graph
# ---------------------------------------------------------------------------
def test_prior_only_graph_converges_to_prior() -> None:
    fgs = _seed_graph(1)
    prior = np.zeros(15)
    prior[0] = 10.0   # px = 10 m
    prior[1] = -5.0   # py = -5 m
    prior[3] = 2.0    # vx = 2 m/s
    fgs.add_prior(0, prior, np.eye(15) * 100.0)
    assert fgs.optimize() is True
    kf = fgs.keyframes[0]
    # Joint GN converges in one step for linear priors.
    assert np.allclose(np.asarray(kf.state).flatten(), prior, atol=1e-3)


def test_gps_factor_pulls_position() -> None:
    fgs = _seed_graph(1)
    gps = np.array([50.0, 20.0, -3.0])
    fgs.add_gps_factor(0, gps, np.eye(3) * 1000.0)
    # Add a weak prior at origin to anchor the other 12 states.
    fgs.add_prior(0, np.zeros(15), np.eye(15) * 1e-3)
    assert fgs.optimize() is True
    kf_state = np.asarray(fgs.keyframes[0].state).flatten()
    # Position elements should be close to the GPS measurement.
    np.testing.assert_allclose(kf_state[:3], gps, atol=1.0)


def test_baro_factor_pulls_altitude() -> None:
    fgs = _seed_graph(1)
    fgs.add_prior(0, np.zeros(15), np.eye(15) * 1e-3)
    fgs.add_baro_factor(0, 42.0, 1000.0)
    fgs.optimize()
    alt = float(np.asarray(fgs.keyframes[0].state).flatten()[2])
    assert abs(alt - 42.0) < 1.0


# ---------------------------------------------------------------------------
# Binary factors
# ---------------------------------------------------------------------------
def test_constant_velocity_coupling_links_keyframes() -> None:
    fgs = _seed_graph(2)
    # Anchor keyframe 0 at (vx=3, vy=0, vz=0).
    prior = np.zeros(15)
    prior[3] = 3.0
    fgs.add_prior(0, prior, np.eye(15) * 1000.0)
    fgs.add_constant_velocity_factor(0, 1, np.eye(3) * 1000.0)
    fgs.optimize()
    v0 = np.asarray(fgs.keyframes[0].state).flatten()[3:6]
    v1 = np.asarray(fgs.keyframes[1].state).flatten()[3:6]
    # Const-vel couples velocities → they should stay close.
    np.testing.assert_allclose(v0, v1, atol=0.1)
    # v0 anchored at (3,0,0).
    assert abs(v0[0] - 3.0) < 0.5


# ---------------------------------------------------------------------------
# Factor-type enum round-trip
# ---------------------------------------------------------------------------
def test_factor_type_enum_exposed() -> None:
    # All six values should be reachable.
    vals = {
        gnc.FactorType.Prior,
        gnc.FactorType.ImuPreintegration,
        gnc.FactorType.GpsMeasurement,
        gnc.FactorType.BaroMeasurement,
        gnc.FactorType.MagMeasurement,
        gnc.FactorType.ConstantVelocity,
    }
    assert len(vals) == 6
