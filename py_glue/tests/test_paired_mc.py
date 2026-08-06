"""Unit tests for m13_py.server.paired_mc (R3.11.4 statistics module).

Pure-logic coverage — no FastAPI / network. Server-route tests live in
``test_comparison_paired_mc_endpoint.py``.

@req SR-CMP-PMC-001 SR-CMP-PMC-002 SR-CMP-PMC-003
"""
from __future__ import annotations

import math
from typing import Any, Dict, List

import pytest
from scipy import stats as scipy_stats

from m13_py.server.paired_mc import (
    KPI_KEYS,
    KPI_LABELS,
    PairedKpiResult,
    PairedMcReport,
    _is_finite,
    _paired_kpi,
    _sample_std,
    compute_paired_report,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _flight_report(**kwargs: float) -> Dict[str, Any]:
    """Build a minimal FlightAnalysis-shaped dict with all 10 KPIs filled."""
    base = {
        "peakAltitudeM":   1000.0,
        "apogeeT":           30.0,
        "maxSpeedMps":      300.0,
        "maxG":               6.0,
        "maxQpa":         30000.0,
        "maxPitchDevDeg":     2.0,
        "rmsPitchDevDeg":     0.8,
        "boostDurationS":     5.0,
        "impulseProxy":     150.0,
    }
    base.update(kwargs)
    return base


def _flat_pairs(n: int) -> tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """Identical flights × n pairs — every delta must be exactly 0."""
    a = [_flight_report() for _ in range(n)]
    b = [_flight_report() for _ in range(n)]
    return a, b


# ---------------------------------------------------------------------------
# Module-surface invariants
# ---------------------------------------------------------------------------

class TestModuleSurface:
    def test_kpi_keys_match_labels(self) -> None:
        assert set(KPI_KEYS) == set(KPI_LABELS.keys())

    def test_kpi_keys_count_is_ten(self) -> None:
        # The comparison endpoint exposes exactly 10 KPIs; this keeps them
        # locked across paired_mc / gcs._COMPARISON_METRIC_KEYS / the UI.
        assert len(KPI_KEYS) == 10

    def test_better_directions_are_well_formed(self) -> None:
        for k, label in KPI_LABELS.items():
            assert label.better in {"higher", "lower", "neutral"}, k


# ---------------------------------------------------------------------------
# Numerical primitives
# ---------------------------------------------------------------------------

class TestSampleStd:
    def test_zero_samples_returns_zero(self) -> None:
        assert _sample_std([]) == 0.0

    def test_single_sample_returns_zero(self) -> None:
        assert _sample_std([42.0]) == 0.0

    def test_matches_numpy_ddof_1(self) -> None:
        import numpy as np
        xs = [1.0, 2.0, 4.0, 8.0, 16.0]
        assert _sample_std(xs) == pytest.approx(float(np.std(xs, ddof=1)), rel=1e-12)


class TestIsFinite:
    @pytest.mark.parametrize("v", [0.0, -3.14, 1e9, 42])
    def test_finite_numbers(self, v: Any) -> None:
        assert _is_finite(v)

    @pytest.mark.parametrize("v", [None, "1.0", True, False, math.nan, math.inf, -math.inf])
    def test_non_numbers(self, v: Any) -> None:
        assert not _is_finite(v)


# ---------------------------------------------------------------------------
# Paired-KPI core
# ---------------------------------------------------------------------------

class TestPairedKpiCore:
    def test_identical_pairs_yield_zero_delta(self) -> None:
        result = _paired_kpi("peakAltitudeM", [1000.0, 1100.0, 950.0], [1000.0, 1100.0, 950.0])
        assert result.n == 3
        assert result.mean_delta == 0.0
        assert result.std_delta == 0.0
        # std==0 + mean==0 → degenerate but well-defined: p=1, t=0.
        assert result.p_value == 1.0
        assert result.t_stat == 0.0
        assert result.significant_5pct is False

    def test_constant_offset_pairs_yield_perfect_signal(self) -> None:
        result = _paired_kpi("peakAltitudeM", [1000.0, 1100.0, 950.0], [1010.0, 1110.0, 960.0])
        # Every per-pair delta is exactly +10 → std_delta=0, signal perfect.
        assert result.n == 3
        assert result.mean_delta == pytest.approx(10.0)
        assert result.std_delta == 0.0
        assert result.t_stat == math.inf
        assert result.p_value == 0.0
        assert result.significant_5pct is True
        assert result.ci95_low == pytest.approx(10.0)
        assert result.ci95_high == pytest.approx(10.0)

    def test_matches_scipy_ttest_rel_on_real_pairs(self) -> None:
        a = [1000.0, 1050.0,  950.0, 1100.0,  980.0]
        b = [1010.0, 1075.0,  945.0, 1120.0,  990.0]
        ref = scipy_stats.ttest_rel(b, a)
        result = _paired_kpi("peakAltitudeM", a, b)
        assert result.n == 5
        assert result.df == 4
        assert result.t_stat == pytest.approx(float(ref.statistic), rel=1e-10)
        assert result.p_value == pytest.approx(float(ref.pvalue), rel=1e-10)

    def test_confidence_interval_contains_mean_delta(self) -> None:
        a = [100.0, 110.0, 95.0, 120.0, 98.0, 105.0]
        b = [101.0, 113.0, 94.0, 122.0, 100.0, 108.0]
        result = _paired_kpi("peakAltitudeM", a, b)
        assert result.ci95_low is not None and result.ci95_high is not None
        assert result.ci95_low < result.mean_delta < result.ci95_high
        # CI half-width derives from the same SE the t-stat uses.
        se = result.std_delta / math.sqrt(result.n)
        t_crit = float(scipy_stats.t.ppf(0.975, result.df))
        assert result.ci95_high - result.mean_delta == pytest.approx(t_crit * se, rel=1e-10)

    def test_nan_pair_is_skipped_both_sides(self) -> None:
        a = [100.0, math.nan, 95.0, 120.0]
        b = [110.0, 105.0,    99.0, math.nan]
        result = _paired_kpi("peakAltitudeM", a, b)
        # Pairs surviving: (100,110), (95,99). Two pairs total, two skipped.
        assert result.n == 2
        assert result.skipped_pairs == 2
        assert result.mean_delta == pytest.approx(((110 - 100) + (99 - 95)) / 2.0)

    def test_none_values_are_skipped(self) -> None:
        a = [100.0, None, 95.0]
        b = [110.0, 105.0, None]
        result = _paired_kpi("peakAltitudeM", a, b)
        assert result.n == 1
        assert result.skipped_pairs == 2
        # Single pair → mean only, no inferential stats.
        assert result.mean_delta == pytest.approx(10.0)
        assert result.t_stat is None
        assert result.p_value is None

    def test_all_nan_yields_empty_result(self) -> None:
        result = _paired_kpi("peakAltitudeM", [math.nan, math.nan], [None, None])
        assert result.n == 0
        assert result.mean_a is None
        assert result.mean_b is None
        assert result.mean_delta is None
        assert result.skipped_pairs == 2

    def test_n_equals_one_returns_partial(self) -> None:
        result = _paired_kpi("peakAltitudeM", [1000.0], [1010.0])
        assert result.n == 1
        assert result.mean_delta == pytest.approx(10.0)
        # Single-pair inferential stats are undefined.
        assert result.std_delta is None
        assert result.t_stat is None
        assert result.p_value is None
        assert result.df is None
        assert result.significant_5pct is None

    def test_length_mismatch_raises(self) -> None:
        with pytest.raises(ValueError, match="length mismatch"):
            _paired_kpi("peakAltitudeM", [1.0, 2.0], [1.0])

    def test_to_dict_includes_label_and_unit(self) -> None:
        result = _paired_kpi("peakAltitudeM", [100.0, 110.0], [101.0, 112.0])
        d = result.to_dict()
        assert d["label"] == "peak altitude"
        assert d["unit"] == "m"
        assert d["n"] == 2
        assert "tStat" in d
        assert "ci95Low" in d


# ---------------------------------------------------------------------------
# Report aggregator
# ---------------------------------------------------------------------------

class TestComputePairedReport:
    def test_basic_three_pair_report(self) -> None:
        a, b = _flat_pairs(3)
        # Bump challenger's peak altitude by +50 m, leave others identical.
        for r in b:
            r["peakAltitudeM"] += 50.0
        report = compute_paired_report(a, b, ["a1", "a2", "a3"], ["b1", "b2", "b3"])
        assert report.n_pairs_requested == 3
        assert report.n_pairs_used == 3
        assert len(report.kpis) == 10
        # peakAltitudeM has a constant +50 delta → perfect-signal degenerate.
        peak = next(k for k in report.kpis if k.key == "peakAltitudeM")
        assert peak.mean_delta == pytest.approx(50.0)
        assert peak.significant_5pct is True
        # Untouched KPIs: zero delta, p=1.
        max_g = next(k for k in report.kpis if k.key == "maxG")
        assert max_g.mean_delta == 0.0
        assert max_g.p_value == 1.0
        assert max_g.significant_5pct is False

    def test_warns_on_single_pair(self) -> None:
        a, b = _flat_pairs(1)
        report = compute_paired_report(a, b, ["a"], ["b"])
        assert report.n_pairs_requested == 1
        assert any("1 pair" in w for w in report.warnings)

    def test_empty_groups_raise(self) -> None:
        with pytest.raises(ValueError, match="empty"):
            compute_paired_report([], [], [], [])

    def test_unequal_lengths_raise(self) -> None:
        a, b = _flat_pairs(3)
        b.pop()
        with pytest.raises(ValueError, match="equal length"):
            compute_paired_report(a, b, ["a1", "a2", "a3"], ["b1", "b2"])

    def test_id_length_mismatch_raises(self) -> None:
        a, b = _flat_pairs(3)
        with pytest.raises(ValueError, match="ids length"):
            compute_paired_report(a, b, ["a1"], ["b1", "b2", "b3"])

    def test_n_pairs_used_drops_when_kpi_has_nans(self) -> None:
        a, b = _flat_pairs(5)
        # Knock out maxQpa on one pair → that KPI sees 4 paired observations,
        # others still see 5. Report.n_pairs_used reflects the worst KPI.
        a[2]["maxQpa"] = None
        report = compute_paired_report(a, b, [f"a{i}" for i in range(5)], [f"b{i}" for i in range(5)])
        assert report.n_pairs_used == 4
        q = next(k for k in report.kpis if k.key == "maxQpa")
        assert q.n == 4
        assert q.skipped_pairs == 1

    def test_to_dict_round_trip(self) -> None:
        a, b = _flat_pairs(3)
        report = compute_paired_report(a, b, ["a1", "a2", "a3"], ["b1", "b2", "b3"])
        d = report.to_dict()
        assert d["nPairsRequested"] == 3
        assert d["nPairsUsed"] == 3
        assert d["groupAIds"] == ["a1", "a2", "a3"]
        assert d["groupBIds"] == ["b1", "b2", "b3"]
        assert len(d["kpis"]) == 10
        assert all("key" in k for k in d["kpis"])

    def test_variance_reduction_vs_unpaired(self) -> None:
        """Sanity-check the paired test actually finds signal that an
        unpaired test would miss in matched-seed simulation noise.

        Seeded synthetic experiment: 12 paired runs. Within each pair both
        sides share the same large random offset (seed effect) and differ
        only by a small constant +3 m effect (algorithm). The paired test
        cleanly recovers the +3 m signal even though the per-run std is
        huge.
        """
        import numpy as np
        rng = np.random.default_rng(20260512)
        n = 12
        seed_noise = rng.normal(0.0, 200.0, size=n)   # large dispersion
        algo_effect = 3.0                              # tiny systematic Δ
        a_vals = (1000.0 + seed_noise).tolist()
        b_vals = (1000.0 + seed_noise + algo_effect).tolist()
        a = [_flight_report(peakAltitudeM=v) for v in a_vals]
        b = [_flight_report(peakAltitudeM=v) for v in b_vals]
        report = compute_paired_report(
            a, b, [f"a{i}" for i in range(n)], [f"b{i}" for i in range(n)],
        )
        peak = next(k for k in report.kpis if k.key == "peakAltitudeM")
        # std_delta should be ~0 (pure noise cancellation); paired test recovers signal.
        assert peak.std_delta == pytest.approx(0.0, abs=1e-9)
        assert peak.mean_delta == pytest.approx(algo_effect, abs=1e-9)
        assert peak.significant_5pct is True
