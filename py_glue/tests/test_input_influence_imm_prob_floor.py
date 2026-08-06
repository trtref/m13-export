#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""J-INFLUENCE.1.NAV-DEAD-FIELDS — Rule #99 differential test for
``ImmConfig::prob_floor`` (IMM mode-resurgence regularisation).

Before 2026-06-12 the IMM filter declared ``prob_floor = 1e-6`` in
``ImmConfig`` but clamped probabilities with the literal ``0.0`` lower bound
at three sites in ``core_cpp/src/nav/imm.cpp`` (lines 93, 108, 247 of the
pre-fix source). The field was a silent backdoor: it looked configurable to
the operator/designer but had zero behavioural influence.

This session wired the field. Default is ``0.0`` so legacy IMM scenarios
remain bit-exact (Rule #20). When set to ``1e-6`` (the conventional
Bar-Shalom IMM regularisation), a collapsed mode is preserved above zero
so it can resurrect when the regime returns.

The tests below pin the wire by setting a tiny probability against two
``Imm`` instances differing ONLY in ``ImmConfig.prob_floor`` and asserting
the read-back value differs — proof that the floor is actually consumed.

Rule #59 ≥ 5 cases: (1) floor=0 keeps tiny probs as-is, (2) floor=1e-6
clamps tiny probs up, (3) deterministic re-read, (4) negative input
clamped to floor, (5) values above the floor pass through, (6) upper
clamp at 1.0 unaffected by the floor change.
"""
from __future__ import annotations

import numpy as np

import m13_py as J


def _stationary_state(px: float, py_: float, pz: float) -> "J.nav.NavStateInternal":
    s = J.nav.NavStateInternal()
    s.pos_ned = np.array([px, py_, pz], dtype=np.float64)
    s.vel_ned = np.zeros(3)
    s.quat_body_to_ned = np.array([1.0, 0.0, 0.0, 0.0])
    return s


def _imm_with_floor(floor: float) -> "J.nav.Imm":
    cfg = J.nav.ImmConfig()
    cfg.prob_floor = float(floor)
    imm = J.nav.Imm(cfg)
    P0 = J.nav.Ekf15.default_initial_covariance()
    imm.add_mode("A", 1, _stationary_state(0, 0, 0), P0)
    imm.add_mode("B", 2, _stationary_state(0, 0, 0), P0)
    return imm


# --------------------------------------------------------------------------- #
# 1. Bit-exact legacy — floor=0 lets a tiny probability through unchanged.
# --------------------------------------------------------------------------- #
def test_prob_floor_default_zero_preserves_tiny_probability() -> None:
    imm = _imm_with_floor(0.0)
    imm.set_mode_probability(0, 1e-12)
    assert imm.mode_probability(0) == 1e-12, (
        "Rule #20: default prob_floor=0.0 must let a tiny probability pass "
        "through unchanged (bit-exact legacy)."
    )


# --------------------------------------------------------------------------- #
# 2. Influence claim — floor=1e-6 clamps a tiny probability UP (the wire).
# --------------------------------------------------------------------------- #
def test_prob_floor_clamps_tiny_probability_up() -> None:
    imm = _imm_with_floor(1e-6)
    imm.set_mode_probability(0, 1e-12)
    p = imm.mode_probability(0)
    assert p == 1e-6, (
        f"Rule #99 violation: with prob_floor=1e-6, a tiny probability must "
        f"be clamped UP to the floor; got {p}. The field is likely still "
        "ignored by imm.cpp."
    )


# --------------------------------------------------------------------------- #
# 3. Differential — same input, different floors ⇒ different observables.
# --------------------------------------------------------------------------- #
def test_prob_floor_differential_under_identical_input() -> None:
    imm_zero  = _imm_with_floor(0.0)
    imm_floor = _imm_with_floor(1e-6)
    imm_zero.set_mode_probability(0, 1e-12)
    imm_floor.set_mode_probability(0, 1e-12)
    p0 = imm_zero.mode_probability(0)
    pf = imm_floor.mode_probability(0)
    assert abs(pf - p0) >= 1e-6 - 1e-12, (
        f"Rule #99 differential violation: identical input under different "
        f"prob_floor must produce different probability ({p0} vs {pf})."
    )


# --------------------------------------------------------------------------- #
# 4. Negative input is clamped to floor (not silently let through as 0).
# --------------------------------------------------------------------------- #
def test_prob_floor_clamps_negative_input_to_floor() -> None:
    imm = _imm_with_floor(1e-6)
    imm.set_mode_probability(0, -0.5)
    assert imm.mode_probability(0) == 1e-6, (
        "negative input must be clamped to the floor, not let through."
    )


# --------------------------------------------------------------------------- #
# 5. Values above the floor pass through unchanged.
# --------------------------------------------------------------------------- #
def test_prob_floor_passthrough_for_normal_values() -> None:
    imm = _imm_with_floor(1e-6)
    imm.set_mode_probability(0, 0.42)
    assert imm.mode_probability(0) == 0.42, (
        "the floor must not perturb values already above it (Rule #20)."
    )


# --------------------------------------------------------------------------- #
# 6. Upper clamp at 1.0 unaffected by the floor change.
# --------------------------------------------------------------------------- #
def test_prob_floor_upper_clamp_unchanged() -> None:
    imm = _imm_with_floor(1e-6)
    imm.set_mode_probability(0, 1.7)
    assert imm.mode_probability(0) == 1.0, (
        "the upper clamp at 1.0 must remain regardless of the floor setting."
    )


# --------------------------------------------------------------------------- #
# 7. Determinism — same call twice yields the same result (Rule #20).
# --------------------------------------------------------------------------- #
def test_prob_floor_determinism() -> None:
    imm_a = _imm_with_floor(1e-6)
    imm_b = _imm_with_floor(1e-6)
    imm_a.set_mode_probability(0, 1e-12)
    imm_b.set_mode_probability(0, 1e-12)
    assert imm_a.mode_probability(0) == imm_b.mode_probability(0), (
        "determinism: identical configurations + identical calls must produce "
        "identical results."
    )
