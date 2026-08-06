"""Binomial homing-loop design tools — pybind binding regression (Rule #10/#14).

Crosses the C++ → Python boundary for the fifth-order binomial PN homing-loop
design analysis (the multi-lag miss theory the single-lag adjoint cannot model).
Anchored to the reference's published figures + worked examples — the same
external anchors the C++ tests use (test_binomial_homing_{adjoint,engagement}).

design_only (Rule #6 — never flies). This file is the Python consumer surface
(Rule #10) plus a determinism + book-parity regression (Rule #20/#19).
"""
from __future__ import annotations

import math
from pathlib import Path

import m13_py

D = m13_py.design

# Frozen Ch.6 baseline fixtures (Rule #19). Repo root = py_glue/tests → parents[2].
_BASELINE_DIR = (
    Path(__file__).resolve().parents[2]
    / "core_cpp" / "tests" / "baselines" / "binomial_homing"
)


def _read_anchor_csv(name: str) -> list[list[str]]:
    """Read a frozen baseline CSV, skipping comment (#) + blank lines."""
    rows: list[list[str]] = []
    with open(_BASELINE_DIR / name, encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            rows.append([c.strip() for c in line.split(",")])
    return rows


def _sample_at(samples, nt: float):
    """The adjoint sample nearest a normalized flight time t_F/T."""
    return min(samples, key=lambda x: abs(x.normalized_flight_time - nt))


def _step_lobes_sorted(nav_ratio: int) -> list[float]:
    """Ascending-sorted |lobe extrema| of the step miss-sensitivity curve —
    mirrors optimal_evasive_miss's turning-point extraction."""
    c = D.BinomialAdjointConfig()
    c.nav_ratio = nav_ratio
    s = D.run_binomial_adjoint(c)
    lobes: list[float] = []
    for i in range(1, len(s) - 1):
        left = s[i].step_miss - s[i - 1].step_miss
        right = s[i + 1].step_miss - s[i].step_miss
        v = s[i].step_miss
        if left * right < 0 and abs(v) > 1.0:
            lobes.append(abs(v))
    return sorted(lobes)


class TestBinomialAdjoint:
    def test_step_miss_peak_matches_published_curve(self) -> None:
        c = D.BinomialAdjointConfig()
        c.nav_ratio = 3
        s = D.run_binomial_adjoint(c)
        assert s, "adjoint sweep must not be empty"
        peak = max(x.step_miss for x in s)
        assert abs(peak - 41.4) < 0.05 * 41.4  # published peak ~41.4

    def test_optimal_evasive_coefficients(self) -> None:
        # Published optimal evasive-maneuver miss coefficients (Miss = C·T²·n_T).
        assert abs(D.optimal_evasive_miss(3) - 82.8) < 0.03 * 82.8
        assert abs(D.optimal_evasive_miss(4) - 97.8) < 0.03 * 97.8
        assert abs(D.optimal_evasive_miss(5) - 124.6) < 0.03 * 124.6

    def test_optimal_miss_grows_with_nav_ratio(self) -> None:
        assert D.optimal_evasive_miss(4) > D.optimal_evasive_miss(3)
        assert D.optimal_evasive_miss(5) > D.optimal_evasive_miss(4)

    def test_step_miss_decays_at_long_flight_time(self) -> None:
        c = D.BinomialAdjointConfig()
        c.nav_ratio = 3
        s = D.run_binomial_adjoint(c)
        assert abs(s[-1].step_miss) < 3.0  # → 0 at t_F/T = 10

    def test_rejects_bad_config(self) -> None:
        c = D.BinomialAdjointConfig()
        c.tau_s = 0.0
        assert D.run_binomial_adjoint(c) == []
        assert math.isnan(D.optimal_evasive_miss(0))

    def test_deterministic(self) -> None:
        c = D.BinomialAdjointConfig()
        c.nav_ratio = 4
        a = D.run_binomial_adjoint(c)
        b = D.run_binomial_adjoint(c)
        assert [x.step_miss for x in a] == [x.step_miss for x in b]


def _sat_miss(accel_limit_g: float) -> float:
    c = D.EngagementConfig()
    c.nav_ratio = 3
    c.tau_s = 0.5
    c.maneuver.amplitude_g = 4.0
    c.accel_limit_g = accel_limit_g
    return abs(D.engagement_miss(2.5, c))


class TestBinomialEngagement:
    def test_saturation_table_matches_published(self) -> None:
        assert abs(_sat_miss(0.0) - 12.0) < 0.20 * 12.0   # unlimited (linear)
        assert abs(_sat_miss(20.0) - 18.9) < 0.05 * 18.9
        assert abs(_sat_miss(16.0) - 31.1) < 0.05 * 31.1
        assert abs(_sat_miss(12.0) - 58.1) < 0.05 * 58.1
        assert abs(_sat_miss(8.0) - 112.0) < 0.05 * 112.0

    def test_tighter_limit_increases_miss(self) -> None:
        assert _sat_miss(8.0) > _sat_miss(12.0) > _sat_miss(16.0) > _sat_miss(20.0)

    def test_radome_turning_rate_stability(self) -> None:
        def late(ta: float) -> float:
            c = D.EngagementConfig()
            c.nav_ratio = 3
            c.tau_s = 0.5
            c.radome_slope = -0.01
            c.turning_rate_tau_s = ta
            return abs(D.engagement_miss(10.0, c))
        assert late(0.0) < 2.0      # stable, decaying
        assert late(10.0) > 12.0    # parasitic loop unstable

    def test_turning_rate_time_constants(self) -> None:
        ta_tvc = D.turning_rate_time_constant_tvc(1.0, 20000.0, 57.3, 32.2)
        assert abs(ta_tvc - 10.8) < 0.2
        ta_aero = D.turning_rate_time_constant_aero(
            5.0 * math.pi / 180.0, 5.0 * 32.2 / 20000.0)
        assert abs(ta_aero - ta_tvc) < 0.2

    def test_vertical_s_worse_than_barrel_roll(self) -> None:
        def peak(kind) -> float:
            best = 0.0
            tf = 0.3
            while tf <= 10.0:
                c = D.EngagementConfig()
                c.nav_ratio = 3
                c.tau_s = 0.5
                c.maneuver.kind = kind
                c.maneuver.amplitude_g = 4.0
                best = max(best, abs(D.engagement_miss(tf, c)))
                tf += 0.1
            return best
        vs = peak(D.ManeuverKind.VerticalS)
        br = peak(D.ManeuverKind.BarrelRoll)
        assert vs > br
        assert 70.0 < vs < 95.0  # approaches the 82.8 optimal

    def test_rejects_bad_config(self) -> None:
        c = D.EngagementConfig()
        c.tau_s = 0.0
        assert math.isnan(D.engagement_miss(2.0, c))


# ── Rule #19 frozen baseline anchor (GAP #4 closure) ──────────────────────────
# The binomial adjoint + engagement now carry frozen Ch.6 CSV fixtures in
# BASELINE_REGISTRY.yaml. This crosses pybind → exercises the real C++ math
# against the PUBLISHED figure reads / worked examples (genuine external anchor,
# not a self-generated fixture — Rule #19 / F15).
class TestBinomialBaselineAnchor:
    def test_adjoint_csv_anchor(self) -> None:
        rows = _read_anchor_csv("binomial_homing_adjoint.csv")
        assert rows, "adjoint baseline CSV must not be empty"
        lobe_cache: dict[int, list[float]] = {}
        checked = 0
        for quantity, nav_s, idx_s, published_s, tol_s in rows:
            nav = int(nav_s)
            idx = int(idx_s)
            published = float(published_s)
            tol = float(tol_s) / 100.0 * abs(published)
            c = D.BinomialAdjointConfig()
            c.nav_ratio = nav
            if quantity == "optimal_evasive_coeff":
                got = D.optimal_evasive_miss(nav)
            elif quantity == "step_peak_norm":
                got = max(x.step_miss for x in D.run_binomial_adjoint(c))
            elif quantity == "step_miss_norm_tf5":
                got = _sample_at(D.run_binomial_adjoint(c), 5.0).step_miss
            elif quantity == "ramp_miss_norm_tf5":
                got = abs(_sample_at(D.run_binomial_adjoint(c), 5.0).ramp_miss)
            elif quantity == "parabolic_miss_norm_tf5":
                got = abs(_sample_at(D.run_binomial_adjoint(c), 5.0).parabolic_miss)
            elif quantity == "optimal_lobe":
                if nav not in lobe_cache:
                    lobe_cache[nav] = _step_lobes_sorted(nav)
                lobes = lobe_cache[nav]
                assert idx < len(lobes), (
                    f"{quantity} N={nav} idx={idx}: only {len(lobes)} lobes"
                )
                got = lobes[idx]
            else:
                raise AssertionError(f"unknown CSV quantity {quantity!r}")
            assert abs(got - published) <= tol, (
                f"{quantity} N={nav} idx={idx}: got {got:.3f} vs published "
                f"{published} (tol ±{tol:.3f})"
            )
            checked += 1
        assert checked == len(rows)
        # Lobe COUNTS match Ch.6 (one maxima per N' increment: 1/2/3).
        assert len(lobe_cache.get(3, _step_lobes_sorted(3))) == 1
        assert len(lobe_cache.get(4, _step_lobes_sorted(4))) == 2
        assert len(lobe_cache.get(5, _step_lobes_sorted(5))) == 3

    def test_engagement_csv_anchor(self) -> None:
        rows = _read_anchor_csv("binomial_homing_engagement.csv")
        assert rows, "engagement baseline CSV must not be empty"
        for quantity, arg_s, published_s, tol_s in rows:
            arg = float(arg_s)
            published = float(published_s)
            tol = float(tol_s) / 100.0 * abs(published)
            if quantity == "saturation_miss_ft":
                c = D.EngagementConfig()
                c.nav_ratio = 3
                c.tau_s = 0.5
                c.maneuver.amplitude_g = 4.0
                c.accel_limit_g = arg
                got = abs(D.engagement_miss(2.5, c))
            elif quantity == "tvc_turning_rate_tau_s":
                got = D.turning_rate_time_constant_tvc(1.0, 20000.0, 57.3, 32.2)
            else:
                raise AssertionError(f"unknown CSV quantity {quantity!r}")
            assert abs(got - published) <= tol, (
                f"{quantity} arg={arg}: got {got:.3f} vs published "
                f"{published} (tol ±{tol:.3f})"
            )


# ── Rule #34 dt-halving convergence (GAP #4 closure) ──────────────────────────
class TestBinomialConvergence:
    def test_optimal_evasive_converges(self) -> None:
        cc = D.optimal_evasive_miss(3, 4000.0, 10.0, 0.02)
        cm = D.optimal_evasive_miss(3, 4000.0, 10.0, 0.01)
        cf = D.optimal_evasive_miss(3, 4000.0, 10.0, 0.005)
        assert abs(cf - cm) < abs(cm - cc)  # successive halvings shrink the change
        assert abs(cf - 82.8) <= 0.03 * 82.8  # converges to the published value

    def test_saturation_miss_converges(self) -> None:
        def miss(h: float) -> float:
            c = D.EngagementConfig()
            c.nav_ratio = 3
            c.tau_s = 0.5
            c.maneuver.amplitude_g = 4.0
            c.accel_limit_g = 12.0
            c.step_s = h
            return abs(D.engagement_miss(2.5, c))

        d1 = abs(miss(0.02) - miss(0.01))
        d2 = abs(miss(0.01) - miss(0.005))
        assert d2 < d1
        assert abs(miss(0.005) - 58.1) <= 0.05 * 58.1
