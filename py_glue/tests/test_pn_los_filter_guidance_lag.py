"""Zarchan Ch.6 — the production PN run defaults to a REALISTIC guidance lag.

Closes the Ch.6 audit finding #1 (the headline simulation was OPTIMISTIC about
miss because the guidance loop ran with an ideal, ZERO-lag line-of-sight rate by
default). Chapter 6's central thesis: a guidance model that ignores its own
time-constant stack under-estimates the miss induced by target maneuver. The
canonical noise-filter lag of Zarchan's homing loop (§8 fading-memory smoother)
is now applied by default in the run pipeline
(``gnc_factories.DEFAULT_LOS_RATE_FILTER_CUTOFF_HZ`` = 5 Hz) instead of the
ideal zero-lag rate.

This file proves the MECHANISM at the real C++ PN law (via the binding — Rule
#14 wire-level, no re-implementation): the default filter introduces a genuine,
deterministic command LAG, and a lower cutoff (more lag) deviates further from
the optimistic zero-lag command — the direction Ch.6 says matters for miss.

Coverage split (Rule #23 — no duplication):
  * The run-pipeline DEFAULT value (None ⇒ 5 Hz, explicit 0.0 disables) is
    asserted directly on the factory in ``test_gnc_param_wiring.py``.
  * The filter's noise-jitter-reduction + determinism + struct-default-0.0 are
    proven in C++ ``test_gnc_guidance.cpp`` (PN_LosRateFilter_*).
  * THIS file proves the missing link: the *default* cutoff is a real,
    monotonic command lag in the actual PN law (not a no-op config value).

Scope honesty (Rule #36): this fixes the principled zero-lag idealization of
the DEFAULT guidance loop. It does NOT claim to change the (non-converging)
production catalog intercept miss number — a faithful convergent-intercept
"LagIncreasesMiss" remains tracked in
MOCK_DEBT::homing-intercept-autopilot-gain-scheduling (blocked on intercept
convergence, a separate problem).

@req SR-GUI-LOS-FILTER-001 SR-GUI-LOS-FILTER-002 Rule #14 Rule #20 Rule #36
"""
from __future__ import annotations

import numpy as np
import pytest

# Use the package binding (m13_py.gnc.*) — NOT a sys.path.insert + `import
# jihad_py`. The latter pollutes sys.path[0] and makes `m13_py.server` resolve
# as a namespace package, breaking `from m13_py.server import create_app` in any
# test collected afterwards (a pre-existing isolation trap in test_apn_guidance).
import m13_py  # noqa: E402

# Mirror of gnc_factories.DEFAULT_LOS_RATE_FILTER_CUTOFF_HZ — kept in sync by
# test_gnc_param_wiring.py::test_default_pn_config_applies_realistic_los_filter,
# which asserts the factory constant itself (single source of truth).
_DEFAULT_CUTOFF_HZ = 5.0


def _command_sequence(cutoff_hz: float, ticks: int = 40, dt: float = 0.01):
    """Run the REAL C++ PN law over a deterministic closing + crossing
    engagement and return the per-tick acceleration command (m/s², NED).

    Crossing target ⇒ the line-of-sight rotates ⇒ the geometric LOS rate the
    filter smooths keeps changing, so a first-order lag persistently trails it.
    accel_cmd_max is set huge so we read the raw command (no saturation) — the
    pure lag signal, not a clip artefact.
    """
    cfg = m13_py.gnc.PNConfig()
    cfg.N = 4.0
    cfg.accel_cmd_max = 1.0e9
    cfg.accept_radius_m = 1.0e-6
    cfg.terminal_phase_threshold = 0  # PN active from t=0
    cfg.los_rate_filter_cutoff_hz = cutoff_hz
    g = m13_py.gnc.ProportionalNavigationGuidance(cfg)

    m_pos = np.array([0.0, 0.0, -1000.0])
    m_vel = np.array([300.0, 0.0, 0.0])  # +North, closing
    t_pos = np.array([2000.0, 50.0, -1000.0])
    t_vel = np.array([-50.0, 60.0, 0.0])  # crossing in +East ⇒ rotating LOS

    cmds = np.zeros((ticks, 3))
    for i in range(ticks):
        nav = m13_py.gnc.NavState()
        nav.t = i * dt
        nav.pos_ned = m_pos.copy()
        nav.vel_ned = m_vel.copy()
        nav.quat = np.array([1.0, 0.0, 0.0, 0.0])
        nav.mass = 100.0
        tgt = m13_py.gnc.TargetState()
        tgt.has_pos_ned_launch = True
        tgt.pos_ned_launch = t_pos.copy()
        tgt.vel_ned = t_vel.copy()
        tgt.accel_ned = np.array([0.0, 0.0, 0.0])
        tgt.moving = True
        cmd = g.compute(nav, tgt, 11)
        if cmd.has_accel_cmd:
            cmds[i] = np.asarray(cmd.accel_cmd_ned)
        m_pos = m_pos + m_vel * dt
        t_pos = t_pos + t_vel * dt
    return cmds


class TestDefaultGuidanceLagIsReal:
    def test_default_filter_changes_pn_command_vs_zero_lag(self) -> None:
        """The default 5 Hz filter is a REAL lag — its command sequence differs
        materially from the zero-lag (ideal geometric) command. If this were a
        no-op the default change would be cosmetic (Rule #36)."""
        a_zero = _command_sequence(0.0)
        a_default = _command_sequence(_DEFAULT_CUTOFF_HZ)
        deviation = np.linalg.norm(a_default - a_zero, axis=1)
        # Observed peak ≈ 0.86 m/s²; 0.5 keeps comfortable margin (not weak).
        assert deviation.max() > 0.5, (
            f"default LOS filter barely changed the PN command "
            f"(max|Δa| = {deviation.max():.3f} m/s²) — the default is a no-op"
        )

    def test_seed_tick_matches_zero_lag(self) -> None:
        """The fading-memory filter seeds to the raw rate on the first sample,
        so tick 0 is bit-identical to zero-lag (no startup transient)."""
        a_zero = _command_sequence(0.0)
        a_default = _command_sequence(_DEFAULT_CUTOFF_HZ)
        np.testing.assert_allclose(a_default[0], a_zero[0], rtol=0, atol=0)

    def test_more_lag_deviates_further(self) -> None:
        """Zarchan Ch.6 — a LOWER cutoff (more guidance lag) drives the command
        FURTHER from the optimistic zero-lag command. Monotonic in the lag."""
        a_zero = _command_sequence(0.0)
        a_default = _command_sequence(_DEFAULT_CUTOFF_HZ)  # 5 Hz, τ ≈ 31.8 ms
        a_heavy = _command_sequence(2.0)                   # 2 Hz, τ ≈ 79.6 ms
        dev_default = np.linalg.norm(a_default - a_zero, axis=1).max()
        dev_heavy = np.linalg.norm(a_heavy - a_zero, axis=1).max()
        assert dev_heavy > dev_default + 0.3, (
            f"more lag did not deviate further: heavy(2 Hz)={dev_heavy:.3f} "
            f"vs default(5 Hz)={dev_default:.3f} m/s²"
        )

    def test_filtered_command_trails_during_rising_los_rate(self) -> None:
        """Lag signature — while the LOS rate is rising (closing crossing
        target) the filtered command magnitude TRAILS the zero-lag command
        (the response is delayed), i.e. the loop is no longer instantaneous."""
        a_zero = _command_sequence(0.0)
        a_default = _command_sequence(_DEFAULT_CUTOFF_HZ)
        mag_zero = np.linalg.norm(a_zero[2:], axis=1)
        mag_default = np.linalg.norm(a_default[2:], axis=1)
        ratio = np.mean(mag_default / mag_zero)
        assert ratio < 0.999, (
            f"filtered command did not trail zero-lag (mean |a5|/|a0| = "
            f"{ratio:.4f}) — no measurable guidance lag"
        )

    def test_deterministic(self) -> None:
        """Rule #20 — identical config + script ⇒ bit-identical command
        history (the filter introduces lag, never non-determinism)."""
        a = _command_sequence(_DEFAULT_CUTOFF_HZ)
        b = _command_sequence(_DEFAULT_CUTOFF_HZ)
        np.testing.assert_array_equal(a, b)
