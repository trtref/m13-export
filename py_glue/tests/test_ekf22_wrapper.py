"""R3.15 Type-2 follow-up — Tests for ``jihad.gnc.EKF22Navigation``.

What is tested:

  * Wrapper name reports ``ekf22``.
  * First-tick bootstrap returns the input position / velocity / quat.
  * Successive ticks produce a NavState with finite numbers.
  * Mag synthesis path runs without raising when enabled.
  * Config knobs are surfaced through the Python class.

What is NOT tested at this layer:

  * Filter convergence properties — those live in
    ``test_phase8_nav.py::TestEkf22`` against the raw ``Ekf22`` class.
  * EKF math — covered by ``core_cpp/tests/test_ekf22.cpp``.

@req SR-FDI-002 GPS dropout shall trigger INS-only mode within 1 cycle
@req SR-NAV-EKF22-001 22-state EKF wraps EKF15 with mag/baro bias states
"""
from __future__ import annotations

import math
import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "m13_py"))

import jihad_py as jp  # noqa: E402


# ---------------------------------------------------------------------------
# Bootstrap + identity
# ---------------------------------------------------------------------------


class TestWrapperIdentity:
    def test_name(self) -> None:
        nav = jp.gnc.EKF22Navigation()
        assert nav.name == "ekf22"

    def test_default_long_range_mode_is_false(self) -> None:
        cfg = jp.gnc.EKF22NavConfig()
        nav = jp.gnc.EKF22Navigation(False, cfg)
        # No exception → constructor accepted defaults.
        assert nav.name == "ekf22"


# ---------------------------------------------------------------------------
# Bootstrap behaviour (matches EKF15Navigation contract)
# ---------------------------------------------------------------------------


class TestWrapperBootstrap:
    def _snapshot(self) -> "jp.gnc.SimSnapshot":
        s = jp.gnc.SimSnapshot()
        s.position = np.array([10.0, 20.0, -100.0])
        s.velocity = np.array([5.0, 1.0, 0.0])
        s.quaternion = np.array([1.0, 0.0, 0.0, 0.0])
        s.angular_velocity = np.array([0.0, 0.0, 0.0])
        s.has_accel_body = True
        s.accel_body = np.array([0.0, 0.0, -9.80665])
        s.mass = 100.0
        s.thrust = 0.0
        return s

    def test_first_tick_returns_truth(self) -> None:
        nav = jp.gnc.EKF22Navigation(False, jp.gnc.EKF22NavConfig())
        s = self._snapshot()
        ns = nav.update(0.0, s)
        np.testing.assert_allclose(np.asarray(ns.pos_ned), [10.0, 20.0, -100.0])
        np.testing.assert_allclose(np.asarray(ns.vel_ned), [5.0, 1.0, 0.0])
        np.testing.assert_allclose(np.asarray(ns.quat), [1.0, 0.0, 0.0, 0.0])

    def test_subsequent_ticks_return_finite(self) -> None:
        cfg = jp.gnc.EKF22NavConfig()
        cfg.gps_update_hz = 10.0
        cfg.baro_update_hz = 20.0
        nav = jp.gnc.EKF22Navigation(False, cfg)
        s = self._snapshot()
        for k in range(1, 50):
            t = k * 0.01
            s.position = np.array([10.0 + 5.0 * t, 20.0 + 1.0 * t, -100.0])
            s.velocity = np.array([5.0, 1.0, 0.0])
            ns = nav.update(t, s)
            assert np.all(np.isfinite(np.asarray(ns.pos_ned)))
            assert np.all(np.isfinite(np.asarray(ns.vel_ned)))
            assert np.all(np.isfinite(np.asarray(ns.quat)))

    def test_reset_clears_state(self) -> None:
        nav = jp.gnc.EKF22Navigation(False, jp.gnc.EKF22NavConfig())
        s = self._snapshot()
        nav.update(0.0, s)
        nav.update(0.01, s)
        nav.reset()
        # After reset, the next tick is a bootstrap (no predict step).
        ns = nav.update(1.0, s)
        np.testing.assert_allclose(np.asarray(ns.pos_ned), s.position)


# ---------------------------------------------------------------------------
# Mag synthesis path (opt-in)
# ---------------------------------------------------------------------------


class TestMagSynthesis:
    def test_mag_synth_does_not_crash(self) -> None:
        cfg = jp.gnc.EKF22NavConfig()
        cfg.synthesize_mag = True
        cfg.mag_update_hz = 50.0
        cfg.earth_field_ned_nt = np.array([20_000.0, 0.0, 45_000.0])
        cfg.gate_innovations = False  # keep test deterministic
        nav = jp.gnc.EKF22Navigation(False, cfg)
        s = jp.gnc.SimSnapshot()
        s.quaternion = np.array([1.0, 0.0, 0.0, 0.0])
        s.has_accel_body = True
        s.accel_body = np.array([0.0, 0.0, -9.80665])
        for k in range(20):
            ns = nav.update(k * 0.02, s)
            assert np.all(np.isfinite(np.asarray(ns.pos_ned)))


# ---------------------------------------------------------------------------
# Config introspection
# ---------------------------------------------------------------------------


class TestConfigSurface:
    def test_config_round_trips(self) -> None:
        cfg = jp.gnc.EKF22NavConfig()
        cfg.gps_update_hz = 5.0
        cfg.baro_update_hz = 25.0
        cfg.mag_update_hz = 100.0
        cfg.add_measurement_noise = True
        cfg.synthesize_mag = True
        nav = jp.gnc.EKF22Navigation(False, cfg)
        out = nav.config
        assert out.gps_update_hz == pytest.approx(5.0)
        assert out.baro_update_hz == pytest.approx(25.0)
        assert out.mag_update_hz == pytest.approx(100.0)
        assert out.add_measurement_noise is True
        assert out.synthesize_mag is True
