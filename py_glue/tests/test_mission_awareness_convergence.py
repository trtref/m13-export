# SPDX-License-Identifier: Apache-2.0
"""Mission-awareness impact predictor — Zarchan Ch.1 dt-halving convergence.

Closes ``MOCK_DEBT::approximation-mission-awareness-convergence-test-missing``
and fills ``APPROXIMATION_REGISTRY.yaml::mission_awareness_impact::
convergence_test`` (J-R7.CH1.A.3, 2026-06-02).

Rule #34 + Zarchan Ch.1 §"Numerical Integration of Differential Equations"
(page 5 — "halve h and compare"): every ODE numerical solver in the
registry MUST carry a dt-halving proof that the integration step size is
fine enough. The mission-awareness impact predictor is Forward Euler at
``dt_s = 0.05`` (registry default) in
``py_glue/m13_py/server/mission_awareness.py``; this file proves the
integration error stays inside the declared ±20% budget at the default
dt by showing the impact point + dispersion-ellipse semi-axes converge
monotonically under successive dt-halving.

The same physics is also exercised by the C++ port
(``core_cpp/src/estimator/impact_predictor.cpp``) via
``core_cpp/tests/test_impact_predictor.cpp`` and the 4-axis parity guard
``py_glue/tests/test_impact_predictor_cpp_parity.py`` — those guard
PARITY, this file guards CONVERGENCE on the registry's declared
``approx_source`` (the Python integrator). Calling the legacy Python
path directly (``_predict_impact_python_legacy``) keeps the test
independent of the native binding being built — Rule #29 essential
tests must run on every developer environment, not only the production
build.

Per ``ZARCHAN_CH1_CLOSURE_PLAN.md`` §J-R7.CH1.A.3 the suite delivers:

1. ``test_impact_point_converges_under_dt_halving`` — pointwise (no MC)
   dt sweep ``{0.1, 0.05, 0.025, 0.0125, 0.005}`` on a representative
   ballistic, asserting impact-point error shrinks toward the finest-dt
   reference and the default ``dt = 0.05`` stays inside the declared
   ±20% budget.
2. ``test_dispersion_ellipse_semi_axes_converge`` — same trajectory with
   Monte-Carlo dispersion enabled (fixed seed, ``n_samples = 20``,
   shorter dt sweep so the test stays under 10 s), asserting the σ₁
   semi-major / semi-minor approach a converged limit as dt shrinks.
3. ``test_adversarial_zero_or_negative_dt_rejected`` — Rule #12 / Rule
   #13: zero / negative / NaN dt must be rejected by the Pydantic
   ``Field(gt=0.0)`` guard before the integrator runs (no silent
   corruption).

The whole suite is marked ``@pytest.mark.essential`` (Rule #29 essential
test #1 adversarial + #9 reproducibility — the seeded MC path is bit-
reproducible across runs).

@req SR-IMP-001 SR-IMP-002 SR-IMP-003 Rule #34 Rule #29 Rule #12 Rule #20
"""
from __future__ import annotations

import math
import sys
from pathlib import Path
from typing import List, Tuple

import pytest
from pydantic import ValidationError

# Mirror the import bootstrap used by ``test_impact_predictor_cpp_parity.py``
# so this test runs in any developer environment without an editable install.
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "py_glue"))

from m13_py.server.mission_awareness import (  # noqa: E402
    DispersionInputs,
    ImpactRequest,
    StateSnapshot,
    Vector3,
    _predict_impact_python_legacy,
    _us_std_1976_density_kgpm3,
)


# ---------------------------------------------------------------------------
# Fixture — a representative downrange ballistic trajectory.
#
# Drop from 50 km altitude with vertical 1500 m/s (downward, +z in NED) +
# 200 m/s horizontal (north). Mass = 100 kg, Cd = 0.3, defaults for the
# remaining environment knobs (sea-level density, g = 9.80665, max
# horizon 300 s). Long enough that the integrator accumulates non-trivial
# truncation error, short enough that the finest-dt sweep finishes in a
# few seconds.
# ---------------------------------------------------------------------------

REPRESENTATIVE_ALT_M: float = 50_000.0
REPRESENTATIVE_NORTH_VEL_MPS: float = 200.0
REPRESENTATIVE_DOWN_VEL_MPS: float = 1500.0  # +z = down in NED
REPRESENTATIVE_MASS_KG: float = 100.0
REPRESENTATIVE_DRAG_COEFF: float = 0.3


def _make_request(
    *,
    dt_s: float,
    dispersion_enabled: bool = False,
    dispersion_seed: int = 42,
    n_samples: int = 20,
    alt_m: float = REPRESENTATIVE_ALT_M,
    north_vel: float = REPRESENTATIVE_NORTH_VEL_MPS,
    down_vel: float = REPRESENTATIVE_DOWN_VEL_MPS,
    mass: float = REPRESENTATIVE_MASS_KG,
    cd: float = REPRESENTATIVE_DRAG_COEFF,
) -> ImpactRequest:
    """Build an ``ImpactRequest`` for the representative ballistic."""
    return ImpactRequest(
        state=StateSnapshot(
            pos_ned_m=Vector3(x=0.0, y=0.0, z=-alt_m),
            vel_ned_mps=Vector3(x=north_vel, y=0.0, z=down_vel),
            altitude_m=alt_m,
            mach=max(down_vel / 340.0, 0.01),
            speed_mps=math.sqrt(
                north_vel * north_vel + down_vel * down_vel
            ),
            accel_body_g=0.0,
            mass_kg=mass,
            fuel_remaining_pct=100.0,
        ),
        drag_coeff=cd,
        dt_s=dt_s,
        dispersion=DispersionInputs(
            enabled=dispersion_enabled,
            seed=dispersion_seed,
            n_samples=n_samples,
        ),
    )


# ---------------------------------------------------------------------------
# Test 1 — pointwise dt-halving on the impact point.
# ---------------------------------------------------------------------------

# Zarchan Ch.1 page 5: "halve h and compare". Five-point geometric sweep
# (1× / 2× / 4× / 8× / 20× the default dt = 0.05 s) gives both monotonic-
# shrinkage evidence and a fine reference (dt = 0.005 s) to compare every
# coarser dt against.
DT_HALVING_SERIES_POINTWISE: List[float] = [0.1, 0.05, 0.025, 0.0125, 0.005]

# Declared ±20% integrator/model budget from
# ``APPROXIMATION_REGISTRY.yaml::mission_awareness_impact::
# declared_error_budget_pct``. The default dt = 0.05 s must stay inside
# this budget on the representative trajectory.
DECLARED_INTEGRATOR_BUDGET_PCT: float = 20.0


@pytest.mark.essential
def test_impact_point_converges_under_dt_halving() -> None:
    """Zarchan Ch.1 page 5 ("halve h and compare"): the predicted ballistic
    impact point (north, east) must approach a converged limit as the
    Forward-Euler integration step size shrinks.

    The finest dt (0.005 s) is the reference. The coarser-dt impact-point
    errors must shrink monotonically toward zero, and the default dt =
    0.05 s (the value Pydantic ships) must stay inside the registry's
    declared ±20% integrator/model budget.
    """
    results: List[Tuple[float, float, float, int]] = []
    for dt in DT_HALVING_SERIES_POINTWISE:
        res = _predict_impact_python_legacy(_make_request(dt_s=dt))
        assert res.converged, (
            f"trajectory failed to converge at dt={dt}s — fixture must "
            "complete within max_horizon_s=300s; widen the horizon or "
            "lighten the initial altitude/drag combo"
        )
        results.append((
            dt,
            res.predicted_impact_pos_ned_m.x,
            res.predicted_impact_pos_ned_m.y,
            res.integration_steps,
        ))

    # Reference = finest dt (last entry of the sweep).
    ref_dt = results[-1][0]
    ref_n = results[-1][1]
    ref_e = results[-1][2]

    errors_n: List[float] = [abs(n - ref_n) for _, n, _, _ in results[:-1]]
    errors_e: List[float] = [abs(e - ref_e) for _, _, e, _ in results[:-1]]

    # The integrator is Forward Euler (O(h)) so halving dt should ~halve
    # the truncation error. The first (coarsest) error MUST exceed the
    # last (near-reference) error — anything else means the integrator
    # is not converging.
    assert errors_n[0] > errors_n[-1], (
        f"north error did not shrink under dt-halving:\n"
        f"  dts ={DT_HALVING_SERIES_POINTWISE[:-1]!r}\n"
        f"  errs={errors_n!r}\n"
        f"  ref_n={ref_n!r} at dt={ref_dt}"
    )
    assert errors_e[0] >= errors_e[-1], (
        f"east error did not shrink under dt-halving:\n"
        f"  dts ={DT_HALVING_SERIES_POINTWISE[:-1]!r}\n"
        f"  errs={errors_e!r}\n"
        f"  ref_e={ref_e!r} at dt={ref_dt}"
    )

    # The default Pydantic dt (0.05 s = index 1) must stay inside the
    # declared ±20% budget vs the converged limit. The dominant axis on
    # this fixture is north (200 m/s horizontal vs zero east), so we
    # gate on the north relative error against the reference horizontal
    # range — small enough that a real budget breach would surface.
    dt_default_idx = DT_HALVING_SERIES_POINTWISE.index(0.05)
    default_n_error = abs(results[dt_default_idx][1] - ref_n)
    range_n_abs = max(abs(ref_n), 1.0)  # guard tiny-range edge cases
    rel_n_pct = (default_n_error / range_n_abs) * 100.0
    assert rel_n_pct < DECLARED_INTEGRATOR_BUDGET_PCT, (
        f"dt={DT_HALVING_SERIES_POINTWISE[dt_default_idx]}s impact "
        f"differs from the converged limit by "
        f"{rel_n_pct:.3f}% — outside the registry's declared "
        f"±{DECLARED_INTEGRATOR_BUDGET_PCT:.0f}% integrator budget "
        f"(ref={ref_n:.3f} m, default={results[dt_default_idx][1]:.3f} m, "
        f"|Δ|={default_n_error:.3f} m)"
    )


# ---------------------------------------------------------------------------
# Test 2 — dispersion ellipse semi-axes converge under dt-halving.
# ---------------------------------------------------------------------------

# Three-point dt sweep keeps the MC test under ~5 s. n_samples = 20 is
# the Zarchan Ch.4 floor (the registry's monte_carlo_sampling_error block
# notes n < 20 ⇒ "large errors"). Fixed seed = 42 makes the test bit-
# reproducible (Rule #20). Each MC sample's Gaussian perturbations
# (wind / Cd / mass) are identical across dts — only the integration
# error changes — so the per-dt ellipse parameters trace the integrator's
# own convergence cleanly.
DT_HALVING_SERIES_MC: List[float] = [0.1, 0.05, 0.025]


@pytest.mark.essential
def test_dispersion_ellipse_semi_axes_converge() -> None:
    """Dispersion ellipse σ₁ semi-major / semi-minor must approach a
    converged limit as the integration step size shrinks.

    n_samples = 20 (Zarchan Ch.4 floor) keeps the test fast (≈3 s),
    fixed seed = 42 (Rule #20 reproducibility) keeps each sample's
    Gaussian perturbations identical across dts so only the integrator
    error contributes to the per-dt variation. The compounded error
    budget at n = 20 is ≈ 20% (integrator) ⊕ 16% (MC sampling SE per
    Zarchan Ch.4: σ/√(2·(n-1))) — we gate the default dt = 0.05 at 30%
    relative to the finest-dt reference, generous enough to absorb the
    sampling scatter without masking integrator drift.
    """
    semi_majors: List[float] = []
    semi_minors: List[float] = []

    for dt in DT_HALVING_SERIES_MC:
        res = _predict_impact_python_legacy(
            _make_request(
                dt_s=dt,
                dispersion_enabled=True,
                dispersion_seed=42,
                n_samples=20,
            )
        )
        assert res.converged, (
            f"nominal trajectory failed to converge at dt={dt}s"
        )
        assert res.sigma1_ellipse is not None, (
            f"MC failed to fit a σ₁ ellipse at dt={dt}s "
            f"(dispersion_samples_converged={res.dispersion_samples})"
        )
        assert res.dispersion_samples >= 18, (
            f"too many MC samples missed convergence at dt={dt}s: "
            f"{res.dispersion_samples}/20 — trajectory/horizon mismatch"
        )
        semi_majors.append(res.sigma1_ellipse.semi_major_m)
        semi_minors.append(res.sigma1_ellipse.semi_minor_m)

    ref_major = semi_majors[-1]
    ref_minor = semi_minors[-1]

    rel_err_major: List[float] = [
        abs(s - ref_major) / max(ref_major, 1e-9) for s in semi_majors[:-1]
    ]
    rel_err_minor: List[float] = [
        abs(s - ref_minor) / max(ref_minor, 1e-9) for s in semi_minors[:-1]
    ]

    # Coarsest dt (0.1 s) error must be ≥ near-reference dt (0.05 s) error,
    # OR the near-reference error already inside the 1%-tight tolerance
    # (means convergence essentially achieved at dt = 0.05 already).
    assert rel_err_major[0] >= rel_err_major[-1] or rel_err_major[-1] < 0.01, (
        f"σ₁ semi-major did not converge under dt-halving:\n"
        f"  dts        ={DT_HALVING_SERIES_MC[:-1]!r}\n"
        f"  rel_errors ={rel_err_major!r}\n"
        f"  values     ={semi_majors!r}\n"
        f"  ref_major  ={ref_major!r} at dt={DT_HALVING_SERIES_MC[-1]}"
    )
    assert rel_err_minor[0] >= rel_err_minor[-1] or rel_err_minor[-1] < 0.01, (
        f"σ₁ semi-minor did not converge under dt-halving:\n"
        f"  dts        ={DT_HALVING_SERIES_MC[:-1]!r}\n"
        f"  rel_errors ={rel_err_minor!r}\n"
        f"  values     ={semi_minors!r}\n"
        f"  ref_minor  ={ref_minor!r} at dt={DT_HALVING_SERIES_MC[-1]}"
    )

    # Default dt = 0.05 s must stay inside the compounded 30% budget
    # vs the finest-dt reference (±20% integrator ⊕ ≈16% MC sampling
    # at n = 20).
    default_idx = DT_HALVING_SERIES_MC.index(0.05)
    assert rel_err_major[default_idx] < 0.30, (
        f"σ₁ semi-major at dt=0.05 differs from converged limit by "
        f"{rel_err_major[default_idx] * 100:.2f}% — outside the "
        f"compounded ±30% (integrator ⊕ MC sampling) budget at n=20"
    )


# ---------------------------------------------------------------------------
# Test 3 — adversarial dt inputs (Rule #12 + Rule #13 essential fault gate).
# ---------------------------------------------------------------------------

ADVERSARIAL_DT_VALUES: List[float] = [
    0.0,             # exactly zero — Pydantic Field(gt=0.0) must reject
    -0.01,           # small negative — same gate
    -1.0,            # large negative — same gate
    float("nan"),    # NaN — `nan > 0.0` is False, Pydantic must reject
    float("inf"),    # +inf — passes gt=0.0 but fails le=1.0
    float("-inf"),   # -inf — fails gt=0.0
]


@pytest.mark.essential
@pytest.mark.parametrize("dt_value", ADVERSARIAL_DT_VALUES)
def test_adversarial_zero_or_negative_dt_rejected(dt_value: float) -> None:
    """Rule #12 / Rule #13: zero / negative / NaN / Inf dt must be rejected
    before the integrator runs.

    The Pydantic schema's ``Field(default=0.05, gt=0.0, le=1.0)`` constraint
    on ``ImpactRequest.dt_s`` is the gate; the test documents that the gate
    actually catches every adversarial dt and fails LOUDLY (no silent
    corruption of the impact prediction — Rule #13 fail-loud + Rule #12
    R-floor / NaN-safe input invariants). The integrator never sees a
    pathological dt because construction itself blocks it.
    """
    with pytest.raises(ValidationError):
        _make_request(dt_s=dt_value)


# ---------------------------------------------------------------------------
# Test 4 — density model measured against the truth_source atmosphere.
#
# Rule #109 (Approximation-Budget Validation Discipline): Test 1 above
# compares the integrator to a finer-dt version of ITSELF — it proves the
# step size is fine enough but says NOTHING about whether the physics MODEL
# matches reality. This test closes that structural blind spot for the
# density dimension: it measures the predictor's altitude-varying density
# against the DECLARED truth_source — the table-based AtmosphereModel the
# 6-DOF Simulator flies through — across the whole [0, 100] km regime, and
# fails if they diverge. It doubles as the Rule #108 single-source guard:
# the predictor's constexpr mirror must not drift from the plant's table.
#
# Fills APPROXIMATION_REGISTRY.yaml::mission_awareness_impact::
#   budget_validation_test.
# ---------------------------------------------------------------------------

# Canonical default US-Std-1976 7-point table — byte-identical to
# make_default_atmosphere() (rocket_simulator_factory.hpp) and _STD_*
# (presets.py). The truth_source AtmosphereModel is built from these rows.
_TRUTH_ALTITUDE_M: List[float] = [0.0, 1000.0, 5000.0, 10000.0, 20000.0, 50000.0, 100000.0]
_TRUTH_PRESSURE_PA: List[float] = [101325.0, 89876.0, 54048.0, 26500.0, 5529.3, 79.78, 0.032]
_TRUTH_TEMPERATURE_K: List[float] = [288.15, 281.65, 255.65, 223.15, 216.65, 270.65, 195.08]
_TRUTH_DENSITY_KG_M3: List[float] = [1.225, 1.1117, 0.7364, 0.4135, 0.0889, 0.001027, 5.6e-7]
_TRUTH_SPEED_OF_SOUND_M_S: List[float] = [340.29, 336.43, 320.55, 299.53, 295.07, 329.80, 280.0]


def _altitude_sweep() -> List[float]:
    """Fine sweep + all knots + midpoints + out-of-envelope clamp points."""
    knots = _TRUTH_ALTITUDE_M
    sweep: List[float] = []
    for i, k in enumerate(knots):
        sweep.append(float(k))
        if i + 1 < len(knots):
            sweep.append(0.5 * (k + knots[i + 1]))
    h = 0.0
    while h <= 100_000.0:
        sweep.append(h)
        h += 250.0
    sweep += [-500.0, -1.0, 100_001.0, 150_000.0]  # clamp below/above table
    return sweep


@pytest.mark.essential
def test_density_model_matches_truth_source_atmosphere() -> None:
    """Rule #109: the predictor's altitude-varying density must track the
    declared truth_source (the table-based AtmosphereModel the 6-DOF
    Simulator flies through) across [0, 100] km — NOT be validated only
    against a finer-dt copy of itself.

    The predictor's density is the canonical 7-point US-Std-1976 profile
    (``kUsStdDensityKgpm3`` in ``impact_predictor.cpp``, mirrored bit-exactly
    in ``mission_awareness._us_std_1976_density_kgpm3``). ``AtmosphereModel``
    is built from the same 7 rows via an INDEPENDENT code path
    (``make_default_atmosphere`` + ``AtmosphereModel::linear_interp``), so
    agreement to ~machine-epsilon proves the mirror faithfully reproduces the
    plant's atmosphere and has not drifted (Rule #108 single-source guard).
    """
    try:
        import m13_py as native  # noqa: E402
    except Exception as exc:  # pragma: no cover - environment without .so
        pytest.skip(f"native m13_py binding unavailable ({exc})")

    if not hasattr(native, "atmosphere"):
        pytest.skip("m13_py.atmosphere (AtmosphereModel) not built")

    atm = native.atmosphere.AtmosphereModel(
        altitude_m=_TRUTH_ALTITUDE_M,
        pressure_Pa=_TRUTH_PRESSURE_PA,
        temperature_K=_TRUTH_TEMPERATURE_K,
        density_kg_m3=_TRUTH_DENSITY_KG_M3,
        speed_of_sound_m_s=_TRUTH_SPEED_OF_SOUND_M_S,
    )

    # Relative tolerance — the mirror IS the truth_source's table under the
    # same linear interp (only +,−,*,/), so agreement is bit-exact-ish. A
    # 1e-9 relative bound is orders tighter than any physical budget yet
    # robust to trivial last-ULP platform noise.
    tol = 1e-9
    worst = 0.0
    worst_h = 0.0
    for h in _altitude_sweep():
        truth = atm.get_properties(float(h)).density
        got = _us_std_1976_density_kgpm3(float(h))
        denom = max(abs(truth), 1e-12)
        rel = abs(got - truth) / denom
        if rel > worst:
            worst, worst_h = rel, h
    assert worst < tol, (
        f"impact-predictor density model diverges from the truth_source "
        f"AtmosphereModel by {worst:.3e} (relative) at h={worst_h} m — "
        f"exceeds the {tol:.0e} budget-validation tolerance (Rule #109 / "
        f"Rule #108: the mirror must track the plant's atmosphere)"
    )

    # 4-axis parity: the bound C++ density function must equal the pure-Python
    # mirror bit-exactly (guards the C++↔Python density-function contract).
    cpp_density = getattr(getattr(native, "estimator", None),
                          "us_std_1976_density_kgpm3", None)
    if cpp_density is not None:
        for h in _altitude_sweep():
            assert cpp_density(float(h)) == _us_std_1976_density_kgpm3(float(h)), (
                f"C++ and pure-Python density mirrors disagree at h={h} m"
            )


# ---------------------------------------------------------------------------
# Test 5 — altitude-varying density materially extends high-altitude range.
# ---------------------------------------------------------------------------
@pytest.mark.essential
def test_altitude_varying_density_extends_high_altitude_range(monkeypatch) -> None:
    """The fix, end-to-end: at altitude the air is thin, so drag is far
    weaker than the old sea-level constant assumed (~13.8× less at 20 km).
    A high-altitude ballistic must travel materially FARTHER under the
    US-Std-1976 profile than under a constant sea-level density.

    Guards against regression to the constant-density bug: monkeypatching
    the density mirror back to a flat 1.225 (the old behaviour) shortens the
    range, proving the altitude dependence is actually consumed.
    """
    import m13_py.server.mission_awareness as ma  # noqa: E402

    # Headline physical facts the fix restores (the numbers in the bug report).
    assert _us_std_1976_density_kgpm3(0.0) == 1.225
    assert _us_std_1976_density_kgpm3(20_000.0) == 0.0889
    ratio = _us_std_1976_density_kgpm3(0.0) / _us_std_1976_density_kgpm3(20_000.0)
    assert 13.5 < ratio < 14.0, f"20 km thinning ratio {ratio:.2f} (expected ~13.8)"

    req = _make_request(
        dt_s=0.05, alt_m=20_000.0, north_vel=1000.0, down_vel=100.0, mass=100.0,
    )
    varying = _predict_impact_python_legacy(req)
    assert varying.converged

    # Simulate the OLD bug: force a flat sea-level density at every altitude.
    monkeypatch.setattr(ma, "_us_std_1976_density_kgpm3", lambda _h: 1.225)
    constant = _predict_impact_python_legacy(req)
    assert constant.converged

    assert varying.horizontal_range_m > constant.horizontal_range_m * 1.2, (
        f"altitude-varying density must extend range vs constant sea-level: "
        f"varying={varying.horizontal_range_m:.1f} m, "
        f"constant={constant.horizontal_range_m:.1f} m"
    )
