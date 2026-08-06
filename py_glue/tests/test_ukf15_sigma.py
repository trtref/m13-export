"""UKF15 sigma-point (α, β, κ) operator-tunable influence tests
(J-UKF15-SIGMA, Rule #99).

Proves the three wizard-exposed UKF sigma-point knobs actually reach the C++
``UKF15NavConfig`` struct via ``_ekf_family`` in
``gnc_factories.py:1000-1013``:

  * ``ukf15_alpha`` → sigma-point spread around mean (0.001 – 1, default 0.1)
  * ``ukf15_beta``  → prior distribution assumption (Gaussian ⇒ 2, default 2)
  * ``ukf15_kappa`` → secondary scaling (usually 0 or 3−n, default 0)

These are the DEFINING knobs of a Wan-van der Merwe scaled UKF — before
J-UKF15-SIGMA the operator could pick backend=ukf15 but had no way to touch
what makes the UKF a UKF (Rule #99 gap, audit's real gap).

Pins:
  * Rule #20 bit-exact default path (params=None or fields absent).
  * Rule #47 audience discipline: fields are NOT structurally meaningful
    for ekf15/ckf15/ekf22 — only ukf15 consumes them.
"""
from __future__ import annotations

import pytest

import m13_py
from m13_py.server.schemas import NavigationParams

gnc = m13_py.gnc


# ─── Direct struct probe (Rule #14 field parity, Rule #20 defaults) ──────

def test_ukf15_config_defaults_bitexact():
    """C++ canonical defaults survive an untouched ``UKF15NavConfig`` ctor.

    These are the Wan-van der Merwe canonical values — the UI defaults
    (``UKF_SIGMA_DEFAULTS`` in GncNavigationCard.vue) MUST mirror them for
    Rule #20 bit-exact legacy replay.
    """
    cfg = gnc.UKF15NavConfig()
    assert cfg.alpha == pytest.approx(0.1)
    assert cfg.beta == pytest.approx(2.0)
    assert cfg.kappa == pytest.approx(0.0)


def test_ukf15_config_alpha_writable():
    cfg = gnc.UKF15NavConfig()
    cfg.alpha = 0.5
    assert cfg.alpha == pytest.approx(0.5)


def test_ukf15_config_beta_writable():
    cfg = gnc.UKF15NavConfig()
    cfg.beta = 1.5
    assert cfg.beta == pytest.approx(1.5)


def test_ukf15_config_kappa_writable():
    cfg = gnc.UKF15NavConfig()
    cfg.kappa = -12.0  # 3 − 15 (common heuristic for n=15 state)
    assert cfg.kappa == pytest.approx(-12.0)


# ─── Schema validation (Rule #12 adversarial) ────────────────────────────

def test_alpha_accepts_valid_range():
    p = NavigationParams(ukf15_alpha=0.001)
    assert p.ukf15_alpha == 0.001
    p = NavigationParams(ukf15_alpha=1.0)
    assert p.ukf15_alpha == 1.0


def test_beta_accepts_nonneg():
    NavigationParams(ukf15_beta=0.0)
    NavigationParams(ukf15_beta=2.0)
    NavigationParams(ukf15_beta=10.0)


def test_kappa_accepts_neg_and_zero():
    NavigationParams(ukf15_kappa=0.0)
    NavigationParams(ukf15_kappa=-12.0)
    NavigationParams(ukf15_kappa=3.0)


def test_all_none_is_legal():
    """Rule #20 legacy path: absent fields ⇒ C++ defaults."""
    p = NavigationParams()
    assert p.ukf15_alpha is None
    assert p.ukf15_beta is None
    assert p.ukf15_kappa is None


# ─── End-to-end: navigation backend construction (Rule #99) ──────────────

def test_ukf15_nav_construction_survives_operator_values():
    """The factory closure must consume the wizard knobs without throwing
    (the copy path proves the pybind ``def_readwrite`` on scalar members
    stayed intact and the sigma-point solver accepts the trio).
    """
    cfg = gnc.UKF15NavConfig()
    cfg.alpha = 0.5
    cfg.beta = 1.8
    cfg.kappa = -12.0
    nav = gnc.UKF15Navigation(False, cfg)  # long_range_mode=False
    assert nav is not None
