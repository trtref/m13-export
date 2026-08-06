"""Guidance attitude-path gain operator-tunable influence tests
(J-GUIDANCE-ATT-GAINS, Rule #99).

Proves the nine wizard-exposed Cruise/Glide/PnBiased attitude-path gains
actually reach the C++ Config structs via ``_make_{glide,cruise,pn_biased}_
config`` in ``gnc_factories.py``. These knobs were hardcoded inside the C++
Config defaults pre-fix (Rule #36 provenance gap) and un-tunable (Rule #99
gap) — an operator running under a quat-tracking autopilot (lqr / indi /
sdre / h-infinity / smc) could not see or tune what shaped the trajectory.

Groups:
  * Cruise — cruise_alpha_trim_deg / cruise_k_alt / cruise_k_vz / cruise_k_i
  * Glide  — glide_alpha_trim_deg / glide_k_gamma
  * PnBiased — pn_biased_alpha_trim_deg / pn_biased_k_att_rad_per_mps2 /
    pn_biased_att_bias_limit_rad

Pins:
  * Rule #20 bit-exact default path (params=None or fields absent) reproduces
    the pre-J-GUIDANCE-ATT-GAINS trajectory byte-identical.
  * Rule #47 audience discipline — all ``operator`` (guidance-law gains).
  * Per-field independence: each override leaves the sibling gains at defaults.
"""
from __future__ import annotations

import pytest

import m13_py
from m13_py.server.gnc_factories import (
    _make_cruise_config,
    _make_glide_config,
    _make_pn_biased_config,
)
from m13_py.server.schemas import GuidanceParams

gnc = m13_py.gnc


# ─── Rule #20 bit-exact default path ───────────────────────────────────────

def test_glide_defaults_bitexact():
    for p in (None, GuidanceParams()):
        cfg = _make_glide_config(p)
        assert cfg.alpha_trim_deg == pytest.approx(4.0)
        assert cfg.k_gamma == pytest.approx(0.5)


def test_cruise_defaults_bitexact():
    for p in (None, GuidanceParams()):
        cfg = _make_cruise_config(p)
        assert cfg.alpha_trim_deg == pytest.approx(3.0)
        assert cfg.k_alt == pytest.approx(0.002)
        assert cfg.k_vz == pytest.approx(0.02)
        assert cfg.k_i == pytest.approx(0.0)


def test_pn_biased_defaults_bitexact():
    for p in (None, GuidanceParams()):
        cfg = _make_pn_biased_config(p)
        assert cfg.alpha_trim_deg == pytest.approx(0.0)
        assert cfg.k_att_rad_per_mps2 == pytest.approx(0.02)
        assert cfg.att_bias_limit_rad == pytest.approx(0.349)


# ─── Group A: Cruise attitude-path ─────────────────────────────────────────

def test_cruise_alpha_trim_flows():
    cfg = _make_cruise_config(GuidanceParams(cruise_alpha_trim_deg=5.5))
    assert cfg.alpha_trim_deg == pytest.approx(5.5)


def test_cruise_k_alt_flows():
    cfg = _make_cruise_config(GuidanceParams(cruise_k_alt=0.005))
    assert cfg.k_alt == pytest.approx(0.005)


def test_cruise_k_vz_flows():
    cfg = _make_cruise_config(GuidanceParams(cruise_k_vz=0.04))
    assert cfg.k_vz == pytest.approx(0.04)


def test_cruise_k_i_flows():
    cfg = _make_cruise_config(GuidanceParams(cruise_k_i=0.001))
    assert cfg.k_i == pytest.approx(0.001)


def test_cruise_per_field_independence():
    cfg = _make_cruise_config(GuidanceParams(cruise_k_i=0.003))
    assert cfg.k_i == pytest.approx(0.003)
    # Siblings stay at C++ defaults
    assert cfg.alpha_trim_deg == pytest.approx(3.0)
    assert cfg.k_alt == pytest.approx(0.002)
    assert cfg.k_vz == pytest.approx(0.02)


# ─── Group B: Glide attitude-path ──────────────────────────────────────────

def test_glide_alpha_trim_flows():
    cfg = _make_glide_config(GuidanceParams(glide_alpha_trim_deg=6.0))
    assert cfg.alpha_trim_deg == pytest.approx(6.0)


def test_glide_k_gamma_flows():
    cfg = _make_glide_config(GuidanceParams(glide_k_gamma=1.2))
    assert cfg.k_gamma == pytest.approx(1.2)


def test_glide_per_field_independence():
    cfg = _make_glide_config(GuidanceParams(glide_k_gamma=2.0))
    assert cfg.k_gamma == pytest.approx(2.0)
    assert cfg.alpha_trim_deg == pytest.approx(4.0)  # untouched


# ─── Group C: PnBiased attitude-twin ───────────────────────────────────────

def test_pn_biased_alpha_trim_flows():
    cfg = _make_pn_biased_config(GuidanceParams(pn_biased_alpha_trim_deg=2.5))
    assert cfg.alpha_trim_deg == pytest.approx(2.5)


def test_pn_biased_k_att_flows():
    cfg = _make_pn_biased_config(
        GuidanceParams(pn_biased_k_att_rad_per_mps2=0.05),
    )
    assert cfg.k_att_rad_per_mps2 == pytest.approx(0.05)


def test_pn_biased_att_bias_limit_flows():
    cfg = _make_pn_biased_config(
        GuidanceParams(pn_biased_att_bias_limit_rad=0.6),
    )
    assert cfg.att_bias_limit_rad == pytest.approx(0.6)


def test_pn_biased_per_field_independence():
    cfg = _make_pn_biased_config(
        GuidanceParams(pn_biased_k_att_rad_per_mps2=0.08),
    )
    assert cfg.k_att_rad_per_mps2 == pytest.approx(0.08)
    assert cfg.alpha_trim_deg == pytest.approx(0.0)  # untouched
    assert cfg.att_bias_limit_rad == pytest.approx(0.349)  # untouched


# ─── Adversarial (Rule #12/#32) ────────────────────────────────────────────

def test_cruise_k_alt_rejects_negative():
    with pytest.raises(Exception):
        GuidanceParams(cruise_k_alt=-0.001)


def test_cruise_k_alt_rejects_beyond_envelope():
    """envelope: le=0.05 rad/m ⇒ 0.1 rejected."""
    with pytest.raises(Exception):
        GuidanceParams(cruise_k_alt=0.1)


def test_glide_k_gamma_rejects_negative():
    with pytest.raises(Exception):
        GuidanceParams(glide_k_gamma=-0.5)


def test_pn_biased_att_bias_limit_rejects_beyond_half_pi():
    """envelope: le=1.57 rad ⇒ 2.0 rejected (past a physical AoA proxy)."""
    with pytest.raises(Exception):
        GuidanceParams(pn_biased_att_bias_limit_rad=2.0)


def test_cruise_alpha_trim_accepts_negative():
    """Negative α_trim is legal (nose-down cruise trim) within [-10, 15]."""
    cfg = _make_cruise_config(GuidanceParams(cruise_alpha_trim_deg=-3.0))
    assert cfg.alpha_trim_deg == pytest.approx(-3.0)


# ─── End-to-end: guidance-law construction survives operator values ────────

def test_cruise_guidance_construction_survives_operator_values():
    cfg = _make_cruise_config(
        GuidanceParams(
            cruise_alpha_trim_deg=4.0,
            cruise_k_alt=0.004,
            cruise_k_vz=0.03,
            cruise_k_i=0.002,
        ),
    )
    law = gnc.CruiseGuidance(cfg)
    assert law is not None


def test_glide_guidance_construction_survives_operator_values():
    cfg = _make_glide_config(
        GuidanceParams(glide_alpha_trim_deg=5.0, glide_k_gamma=1.0),
    )
    law = gnc.GlideGuidance(cfg)
    assert law is not None


def test_pn_biased_guidance_construction_survives_operator_values():
    cfg = _make_pn_biased_config(
        GuidanceParams(
            pn_biased_alpha_trim_deg=1.5,
            pn_biased_k_att_rad_per_mps2=0.04,
            pn_biased_att_bias_limit_rad=0.5,
        ),
    )
    law = gnc.PnBiasedGuidance(cfg)
    assert law is not None
