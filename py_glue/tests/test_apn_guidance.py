"""R3.15 Type-2 follow-up — Tests for ``jihad.gnc.AugmentedPnGuidance``.

What is tested:

  * Wrapper name reports ``apn`` (distinct from ``pn``).
  * Constructor accepts ``PNConfig`` with default and custom values.
  * Class is a subclass of ``ProportionalNavigationGuidance`` (LSP).
  * ``compute()`` produces a finite GuidanceCmd for a non-trivial setup.
  * The augmented term changes the command relative to plain PN when the
    target accelerates (Zarchan §2.7).

What is NOT tested at this layer:

  * Numerical convergence to the optimal trajectory — covered by
    ``test_pn_guidance.py`` against the raw PN class with use_apn=true.

@req SR-GUI-APN-001 APN shall augment PN with the target acceleration supplied
  in TargetState.accel_ned (stateless — no internal TargetTracker)
@req SR-GUI-APN-002 AugmentedPnGuidance::name() shall return "apn"
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "m13_py"))

import jihad_py as jp  # noqa: E402


# ---------------------------------------------------------------------------
# Identity + class hierarchy
# ---------------------------------------------------------------------------


class TestIdentity:
    def test_name_is_apn(self) -> None:
        g = jp.gnc.AugmentedPnGuidance()
        assert g.name == "apn"

    def test_is_subclass_of_pn(self) -> None:
        # LSP: AugmentedPnGuidance must be a ProportionalNavigationGuidance.
        assert issubclass(jp.gnc.AugmentedPnGuidance,
                          jp.gnc.ProportionalNavigationGuidance)

    def test_default_construction(self) -> None:
        # Default-constructible — no required args beyond PNConfig.
        g = jp.gnc.AugmentedPnGuidance()
        assert g.name == "apn"

    def test_custom_pn_gain(self) -> None:
        cfg = jp.gnc.PNConfig()
        cfg.N = 5.0
        cfg.accel_cmd_max = 50.0
        g = jp.gnc.AugmentedPnGuidance(cfg)
        assert g.name == "apn"


# ---------------------------------------------------------------------------
# compute() — basic behavioural sanity
# ---------------------------------------------------------------------------


def _make_nav_state() -> "jp.gnc.NavState":
    ns = jp.gnc.NavState()
    ns.t = 0.0
    ns.pos_ned = np.array([0.0, 0.0, -100.0])
    ns.vel_ned = np.array([200.0, 0.0, 0.0])
    ns.quat = np.array([1.0, 0.0, 0.0, 0.0])
    ns.mass = 100.0
    return ns


def _make_target(accel_ned: np.ndarray) -> "jp.gnc.TargetState":
    t = jp.gnc.TargetState()
    t.lat = 0.0
    t.lon = 0.0
    t.alt = 0.0
    t.has_pos_ned_launch = True
    t.pos_ned_launch = np.array([2000.0, 100.0, -100.0])
    t.vel_ned = np.array([-50.0, 0.0, 0.0])
    t.accel_ned = accel_ned
    t.moving = True
    return t


class TestComputeBehaviour:
    def test_compute_returns_finite_cmd_at_terminal_phase(self) -> None:
        cfg = jp.gnc.PNConfig()
        cfg.terminal_phase_threshold = 0  # always treat as terminal
        g = jp.gnc.AugmentedPnGuidance(cfg)
        nav = _make_nav_state()
        tgt = _make_target(np.array([0.0, 0.0, 0.0]))
        # flight_phase >= terminal_phase_threshold triggers PN compute path.
        cmd = g.compute(nav, tgt, 11)
        assert cmd is not None
        if cmd.has_accel_cmd:
            arr = np.asarray(cmd.accel_cmd_ned)
            assert np.all(np.isfinite(arr))

    def test_apn_differs_from_pn_when_target_accelerates(self) -> None:
        # The defining property of APN: when the target has nonzero
        # lateral acceleration, APN's command should differ from plain
        # PN's. We compare two laws on identical inputs.
        cfg_pn = jp.gnc.PNConfig()
        cfg_pn.terminal_phase_threshold = 0
        cfg_pn.use_apn = False
        pn = jp.gnc.ProportionalNavigationGuidance(cfg_pn)

        cfg_apn = jp.gnc.PNConfig()
        cfg_apn.terminal_phase_threshold = 0
        # AugmentedPnGuidance forces use_apn=true regardless.
        apn = jp.gnc.AugmentedPnGuidance(cfg_apn)

        # APN is stateless w.r.t. target acceleration: it reads accel_ned
        # directly each tick (no TargetTracker priming needed). Target
        # accelerates laterally at 30 m/s².
        nav = _make_nav_state()
        tgt0 = _make_target(np.array([0.0, 30.0, 0.0]))
        pn.compute(nav, tgt0, 11)
        apn.compute(nav, tgt0, 11)

        nav.t = 0.1
        nav.pos_ned = np.array([20.0, 0.0, -100.0])
        tgt1 = _make_target(np.array([0.0, 30.0, 0.0]))
        # Move target along its velocity + 0.5·a·t² lateral offset
        tgt1.pos_ned_launch = np.array(
            [2000.0 - 50.0 * 0.1, 100.0 + 0.5 * 30.0 * 0.1**2, -100.0]
        )
        cmd_pn = pn.compute(nav, tgt1, 11)
        cmd_apn = apn.compute(nav, tgt1, 11)

        # Both commands must be finite.
        assert cmd_pn.has_accel_cmd and cmd_apn.has_accel_cmd
        a_pn = np.asarray(cmd_pn.accel_cmd_ned)
        a_apn = np.asarray(cmd_apn.accel_cmd_ned)
        assert np.all(np.isfinite(a_pn))
        assert np.all(np.isfinite(a_apn))

        # The augmented term ½·N·a_T,perp shifts the APN command relative
        # to plain PN. The shift must be non-trivial (bigger than 1 m/s²)
        # given a 30 m/s² target accel.
        delta = np.linalg.norm(a_apn - a_pn)
        assert delta > 1.0, (
            f"APN and PN produced near-identical commands "
            f"(|Δa| = {delta:.3f} m/s²) — augmented term is not engaging"
        )

    def test_apn_is_stateless_single_tick_engages(self) -> None:
        # Contract (SR-GUI-APN-001, Rule #14/#15): APN reads accel_ned
        # DIRECTLY from the supplied TargetState — it does NOT run an
        # internal TargetTracker that must be primed over multiple ticks.
        # Therefore a SINGLE compute() call (no prior history) must already
        # produce the ½·N·a_T,perp augmentation. A tracker-based design would
        # need ≥ 2 ticks to estimate a_T and would match PN on the first call.
        cfg_pn = jp.gnc.PNConfig()
        cfg_pn.terminal_phase_threshold = 0
        cfg_pn.use_apn = False
        pn = jp.gnc.ProportionalNavigationGuidance(cfg_pn)

        cfg_apn = jp.gnc.PNConfig()
        cfg_apn.terminal_phase_threshold = 0
        apn = jp.gnc.AugmentedPnGuidance(cfg_apn)

        nav = _make_nav_state()
        tgt = _make_target(np.array([0.0, 30.0, 0.0]))  # 30 m/s² lateral

        # FIRST and ONLY call for each — no priming tick.
        cmd_pn = pn.compute(nav, tgt, 11)
        cmd_apn = apn.compute(nav, tgt, 11)
        assert cmd_pn.has_accel_cmd and cmd_apn.has_accel_cmd
        a_pn = np.asarray(cmd_pn.accel_cmd_ned)
        a_apn = np.asarray(cmd_apn.accel_cmd_ned)

        # Expected augmentation: ½·N·a_T,perp. With R nearly along +N and a_T
        # purely lateral (+E), a_T is already ~LOS-perpendicular, so the shift
        # magnitude ≈ 0.5 · N · |a_T| = 0.5 · 4 · 30 = 60 m/s² (before the
        # accel_cmd_max cap). It must be clearly non-zero on the first tick.
        delta = np.linalg.norm(a_apn - a_pn)
        assert delta > 1.0, (
            f"APN augmentation did not engage on a single stateless tick "
            f"(|Δa| = {delta:.3f} m/s²) — would indicate a tracker dependency"
        )
