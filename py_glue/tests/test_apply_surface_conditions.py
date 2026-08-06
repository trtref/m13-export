"""Unit coverage of presets._apply_surface_conditions (R7.PAGE27).

Direct test of the atmosphere-table physics that closes the Page 2.7 F12 gap:
a constant temperature offset (hot/cold day) + a surface-pressure ratio scale
the standard-atmosphere columns with the ideal-gas recompute ρ ∝ P/T, a ∝ √T.

Companion to the wire-level `test_run_surface_conditions.py` — this pins the
maths + the fail-loud guard in isolation (fast, no FastAPI / Simulator).

@req Rule #12 Rule #13 Rule #20 Rule #31 Rule #32
"""
from __future__ import annotations

import math
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
PY_GLUE = REPO_ROOT / "py_glue"
if str(PY_GLUE) not in sys.path:
    sys.path.insert(0, str(PY_GLUE))

import pytest

from m13_py.server import presets


# A 2-row toy table (sea level + a cold high-altitude row) is enough to pin the
# per-row recompute without depending on the real _STD_* values.
_P = [101325.0, 5529.3]      # Pa
_T = [288.15, 216.65]        # K
_RHO = [1.225, 0.0889]       # kg/m³
_A = [340.29, 295.07]        # m/s


def _apply(temp_c, press_hpa, humidity_pct=None):
    return presets._apply_surface_conditions(
        _P, _T, _RHO, _A, temp_c, press_hpa, humidity_pct
    )


def test_none_none_is_identity_same_objects() -> None:
    """No authored conditions ⇒ the SAME list objects flow through (bit-exact,
    Rule #20 — the caller passes the shared _STD_* constants straight on)."""
    p, t, rho, a = _apply(None, None)
    assert p is _P and t is _T and rho is _RHO and a is _A


def test_isa_reference_is_identity() -> None:
    """Authoring exactly ISA sea level (15 °C, 1013.25 hPa) ⇒ ΔT=0, k_P=1 ⇒
    the no-op fast path (identity), so an ISA-default page is bit-exact."""
    p, t, rho, a = _apply(15.0, 1013.25)
    assert p is _P and t is _T and rho is _RHO and a is _A


def test_hot_day_thins_air_and_raises_speed_of_sound() -> None:
    """+35 K ΔT (50 °C) ⇒ ρ' = ρ·T/T' < ρ (thinner), a' = a·√(T'/T) > a."""
    delta = 50.0 - 15.0
    p, t, rho, a = _apply(50.0, None)
    for i in range(len(_T)):
        t_new = _T[i] + delta
        assert t[i] == pytest.approx(t_new)
        assert p[i] == pytest.approx(_P[i])  # pressure untouched (k_P = 1)
        assert rho[i] == pytest.approx(_RHO[i] * (_T[i] / t_new))
        assert a[i] == pytest.approx(_A[i] * math.sqrt(t_new / _T[i]))
        assert rho[i] < _RHO[i]   # hot day ⇒ thinner
        assert a[i] > _A[i]       # hot day ⇒ faster sound


def test_pressure_ratio_scales_pressure_and_density() -> None:
    """k_P = 950/1013.25 ⇒ P' = P·k_P, ρ' = ρ·k_P (T unchanged)."""
    k_p = 950.0 / 1013.25
    p, t, rho, a = _apply(None, 950.0)
    for i in range(len(_T)):
        assert t[i] == pytest.approx(_T[i])           # T untouched (ΔT = 0)
        assert a[i] == pytest.approx(_A[i])           # a untouched (ΔT = 0)
        assert p[i] == pytest.approx(_P[i] * k_p)
        assert rho[i] == pytest.approx(_RHO[i] * k_p)


def test_surface_density_ratio_matches_mission_solve_density_factor() -> None:
    """The h=0 density ratio ρ'(0)/ρ(0) = k_P·T₀/(T₀+ΔT) must equal the
    mission-solve density_factor = (P/T)/(P_ISA/T_ISA) so the run and the
    Page 2.6 preview agree on the same surface air (Rule #31 invariant)."""
    temp_c, press_hpa = 35.0, 980.0
    _p, _t, rho, _a = _apply(temp_c, press_hpa)
    run_surface_ratio = rho[0] / _RHO[0]
    # mission-solve density_factor (api/mission.ts isaDensityRatio), ideal gas.
    t_k = temp_c + 273.15
    isa_t_k = 15.0 + 273.15
    solve_factor = (press_hpa / t_k) / (1013.25 / isa_t_k)
    assert run_surface_ratio == pytest.approx(solve_factor, rel=1e-9)


def test_humidity_thins_air_density_only() -> None:
    """100 % RH at 30 °C ⇒ f_h ≈ 0.984 (≈1.6 % lighter) applied to ρ only;
    T, P, a are humidity-independent (speed-of-sound effect omitted)."""
    dry = _apply(30.0, None, humidity_pct=0)
    humid = _apply(30.0, None, humidity_pct=100)
    # Dry RH=0 ⇒ same as no-humidity (temp-only) path.
    for i in range(len(_T)):
        assert dry[2][i] == pytest.approx(_RHO[i] * (_T[i] / (_T[i] + 15.0)))
    # Humid ρ is uniformly scaled by f_h < 1; T/P/a untouched by humidity.
    f_h = humid[2][0] / dry[2][0]
    assert f_h < 1.0
    assert f_h == pytest.approx(0.984, abs=3e-3)
    for i in range(len(_T)):
        assert humid[2][i] == pytest.approx(dry[2][i] * f_h)   # ρ scaled
        assert humid[1][i] == pytest.approx(dry[1][i])         # T same
        assert humid[0][i] == pytest.approx(dry[0][i])         # P same
        assert humid[3][i] == pytest.approx(dry[3][i])         # a same


def test_humidity_none_or_zero_is_identity() -> None:
    """RH None / 0 ⇒ f_h = 1 (US-Standard-1976 is dry); pure ISA stays the
    same-object no-op even with an explicit humidity=0."""
    assert presets._humidity_density_factor(None, 15.0, 1013.25) == 1.0
    assert presets._humidity_density_factor(0.0, 30.0, 1013.25) == 1.0
    p, t, rho, a = _apply(15.0, 1013.25, humidity_pct=0)
    assert p is _P and t is _T and rho is _RHO and a is _A


def test_humidity_factor_monotonic_and_matches_magnus() -> None:
    """f_h decreases with RH and matches the closed-form Magnus value."""
    import math as _m
    t_c, p_hpa = 25.0, 1000.0
    e_s = 6.1078 * (10.0 ** (7.5 * t_c / (t_c + 237.3)))
    for rh in (10.0, 50.0, 90.0):
        expected = 1.0 - 0.378 * ((rh / 100.0) * e_s / p_hpa)
        assert presets._humidity_density_factor(rh, t_c, p_hpa) == pytest.approx(
            expected, rel=1e-12
        )
    assert presets._humidity_density_factor(90.0, t_c, p_hpa) < (
        presets._humidity_density_factor(10.0, t_c, p_hpa)
    )
    assert not _m.isnan(presets._humidity_density_factor(100.0, 60.0, 300.0))


def test_returns_copies_never_mutates_shared_constants() -> None:
    """A modifying call must not corrupt the shared _STD_* module constants for
    subsequent runs (the founding aliasing-bug guard)."""
    std_t_before = list(presets._STD_TEMPERATURE_K)
    presets._apply_surface_conditions(
        presets._STD_PRESSURE_PA,
        presets._STD_TEMPERATURE_K,
        presets._STD_DENSITY_KG_M3,
        presets._STD_SPEED_OF_SOUND_M_S,
        50.0,
        980.0,
    )
    assert list(presets._STD_TEMPERATURE_K) == std_t_before


def test_sub_floor_temperature_fails_loud() -> None:
    """ΔT that drives a table row below the 1 K floor ⇒ ValueError, not a
    silent vacuum atmosphere (Rule #13 fail-loud native-caller defense). The
    216.65 K row needs ΔT < -215.65 K; we bypass the wire bound here to prove
    the direct-caller guard fires."""
    with pytest.raises(ValueError, match="below"):
        _apply(-250.0, None)   # ΔT = -265 K ⇒ 216.65 - 265 < 1 K


def test_non_positive_pressure_fails_loud() -> None:
    """k_P ≤ 0 ⇒ ValueError before it can zero/negate the density column."""
    with pytest.raises(ValueError, match="positive"):
        _apply(None, 0.0)
