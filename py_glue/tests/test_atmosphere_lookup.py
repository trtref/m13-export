# SPDX-License-Identifier: Apache-2.0
# py_glue/tests/test_atmosphere_lookup.py
"""J-ATM-UNIFY.4 — acceptance for the shared ``atmosphere_lookup`` helper.

Pins that the offline design lookup:
  * returns the SAME density + speed-of-sound the runtime C++ ``AtmosphereModel``
    produces (parity-by-construction — Rule #108 / Rule #64), NOT a Python
    reimplementation that could drift;
  * is DISTINCT from the legacy ``1.225·exp(-h/8500)`` / ``a=340`` fits it
    replaces (migration proof — otherwise the test would pass even if the old
    formula were still in use);
  * fails loud on non-finite / unknown-profile inputs (Rule #12 / #13);
  * is deterministic (Rule #20).
"""

from __future__ import annotations

import math

import pytest

import m13_py  # noqa: F401 - ABI-fingerprint import guard
from m13_py.server import atmosphere_lookup as al
from m13_py.server import presets as P

# Altitudes spanning troposphere → stratosphere, incl. the bands where the
# exp fit diverges hardest (20 km +31 %, 30 km +95 %).
_ALTS_M = [0.0, 2500.0, 5000.0, 11000.0, 20000.0, 30000.0]


def _legacy_exp_density(h: float) -> float:
    return 1.225 * math.exp(-max(h, 0.0) / 8500.0)


# ---------------------------------------------------------------------------
# Parity-by-construction — the lookup IS the runtime C++ model (Rule #108).
# ---------------------------------------------------------------------------
def test_delegates_to_cpp_atmosphere_model_bit_exact():
    model = P._atmosphere_from_profile("isa_standard")
    for h in _ALTS_M:
        props = model.get_properties(h)
        assert al.density(h) == props.density
        assert al.speed_of_sound(h) == props.speed_of_sound


def test_sea_level_anchor():
    # Densified US-Std-1976 sea-level ρ = 1.224978 (J-ATM-UNIFY.0b), a = 340.3.
    assert al.density(0.0) == pytest.approx(1.225, abs=1e-3)
    assert al.speed_of_sound(0.0) == pytest.approx(340.3, abs=0.1)


# ---------------------------------------------------------------------------
# Migration proof — DISTINCT from the legacy exp / a=340 fits.
# ---------------------------------------------------------------------------
def test_density_differs_from_legacy_exp_at_altitude():
    # At 20 km the exp fit over-estimates ρ by ~+31 %; at 30 km by ~+95 %.
    rho_20 = al.density(20000.0)
    rho_30 = al.density(30000.0)
    assert _legacy_exp_density(20000.0) / rho_20 == pytest.approx(1.31, abs=0.05)
    assert _legacy_exp_density(30000.0) / rho_30 == pytest.approx(1.95, abs=0.10)
    # And the values themselves are clearly not the exp curve.
    assert rho_20 != pytest.approx(_legacy_exp_density(20000.0), rel=0.05)


def test_speed_of_sound_is_table_not_constant_340():
    # a falls into the stratosphere — held at 340 this would be a ~13 % error.
    a_20 = al.speed_of_sound(20000.0)
    assert a_20 < 320.0
    assert a_20 != pytest.approx(340.0, abs=1.0)
    # Mach at altitude therefore uses the real a(h), not the sea-level constant.
    v = 600.0
    assert al.mach(v, 20000.0) == pytest.approx(v / a_20, rel=1e-12)
    assert al.mach(v, 20000.0) != pytest.approx(v / 340.0, rel=1e-3)


# ---------------------------------------------------------------------------
# q̄ / Mach algebra.
# ---------------------------------------------------------------------------
def test_q_bar_matches_half_rho_v_squared():
    v = 250.0
    for h in _ALTS_M:
        assert al.q_bar(h, v) == pytest.approx(0.5 * al.density(h) * v * v, rel=1e-12)


def test_mach_matches_v_over_a():
    v = 410.0
    for h in _ALTS_M:
        assert al.mach(v, h) == pytest.approx(v / al.speed_of_sound(h), rel=1e-12)


# ---------------------------------------------------------------------------
# Default profile.
# ---------------------------------------------------------------------------
def test_default_profile_is_isa_standard():
    assert al.DEFAULT_PROFILE_ID == "isa_standard"
    assert al.density(7500.0) == al.density(7500.0, "isa_standard")
    assert al.speed_of_sound(7500.0) == al.speed_of_sound(7500.0, "isa_standard")


# ---------------------------------------------------------------------------
# Fail-loud (Rule #12 / #13).
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("bad", [float("nan"), float("inf"), float("-inf")])
def test_non_finite_altitude_fails_loud(bad):
    with pytest.raises(al.AtmosphereLookupError):
        al.density(bad)
    with pytest.raises(al.AtmosphereLookupError):
        al.speed_of_sound(bad)


@pytest.mark.parametrize("bad", [float("nan"), float("inf")])
def test_non_finite_velocity_fails_loud(bad):
    with pytest.raises(al.AtmosphereLookupError):
        al.mach(bad, 1000.0)
    with pytest.raises(al.AtmosphereLookupError):
        al.q_bar(1000.0, bad)


def test_unknown_profile_fails_loud():
    with pytest.raises(al.AtmosphereLookupError):
        al.density(0.0, "does_not_exist_xyz")


# ---------------------------------------------------------------------------
# Determinism (Rule #20).
# ---------------------------------------------------------------------------
def test_deterministic_repeat_calls():
    for h in _ALTS_M:
        assert al.density(h) == al.density(h)
        assert al.speed_of_sound(h) == al.speed_of_sound(h)
        assert al.q_bar(h, 300.0) == al.q_bar(h, 300.0)


# ---------------------------------------------------------------------------
# profile_sha256 — provenance seal for gain-table sidecars (J-ATM-UNIFY.4.4).
# ---------------------------------------------------------------------------
def test_profile_sha256_matches_committed_seal():
    """The helper returns the SAME sha256 the sealed loader verifies (Rule
    #67/#68) — no second hashing that could drift (Rule #64)."""
    _cols, prov = P._load_atmosphere_profile_raw("isa_standard")
    sealed = str(prov["sha256"]).strip().lower()
    got = al.profile_sha256("isa_standard")
    assert got == sealed
    assert len(got) == 64 and got == got.lower()
    # default arg resolves to isa_standard
    assert al.profile_sha256() == got


def test_profile_sha256_deterministic():
    assert al.profile_sha256("isa_standard") == al.profile_sha256("isa_standard")


def test_profile_sha256_rejects_legacy_sentinel():
    """``isa_legacy_exp`` is a formula, not a sealed table — it is a reader-side
    default, never a stampable profile (Rule #38 honesty)."""
    with pytest.raises(al.AtmosphereLookupError):
        al.profile_sha256(al.LEGACY_EXP_PROFILE_ID)


def test_profile_sha256_unknown_profile_fails_loud():
    with pytest.raises(al.AtmosphereLookupError):
        al.profile_sha256("does_not_exist_xyz")
