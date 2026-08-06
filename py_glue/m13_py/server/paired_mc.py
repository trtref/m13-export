"""Paired Monte Carlo statistics for the Compare Workbench (R3.11.4).

Given two groups of N flights each — group A (baseline) and group B (challenger)
— where flight A[i] and B[i] share the same Monte Carlo dispersion seed, this
module computes paired statistics per KPI:

  * ``n``                — pairs with both KPIs finite
  * ``mean_a``, ``mean_b``
  * ``std_a``, ``std_b`` (sample std, ddof=1)
  * ``mean_delta``       — mean(b − a) over paired observations
  * ``std_delta``        — sample std of per-pair deltas
  * ``t_stat``           — paired t-statistic (mean_delta / SE)
  * ``df``               — n − 1
  * ``p_value``          — two-tailed Student t p-value
  * ``cohens_d_paired``  — mean_delta / std_delta (effect size)
  * ``ci95_low/high``    — 95 % CI on mean_delta
  * ``significant_5pct`` — bool, ``p_value < 0.05``

The point of pairing: when both flights in a pair share the same wind, IMU
bias, target jitter (i.e. same dispersion seed), the variance from random
disturbances **cancels** in the per-pair delta. A paired t-test on the deltas
isolates the algorithm/configuration effect from the noise that would dominate
an unpaired comparison. Statistical power is ~10× better than unpaired for
the same sample size.

Pairing convention: **positional** — caller passes lists of equal length and
A[i] is paired with B[i]. The server endpoint enforces equal length. Callers
are responsible for ensuring the dispersion seeds match across A[i] and B[i].

Pure logic module — no FastAPI / network deps. Trivially unit-testable.

@req SR-CMP-PMC-001 SR-CMP-PMC-002 SR-CMP-PMC-003
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence

from scipy import stats as _scipy_stats  # type: ignore[import-untyped]


# ---------------------------------------------------------------------------
# KPI registry — mirrors web/src/views/GcsCompareView.vue::kpiLabels.
# Keep in sync with ``analysis.FlightAnalysis.to_dict`` and the server-side
# ``metric_keys`` tuple in ``gcs.get_comparison``. The "better" direction is
# informational only: paired stats don't depend on it, but downstream tooling
# (PDF render, UI delta colours) can re-use the same labels.
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class KpiLabel:
    label: str
    unit: str
    better: str  # "higher" | "lower" | "neutral"


KPI_LABELS: Dict[str, KpiLabel] = {
    "peakAltitudeM":    KpiLabel("peak altitude",    "m",   "higher"),
    "apogeeT":          KpiLabel("apogee t",         "s",   "neutral"),
    "maxSpeedMps":      KpiLabel("max speed",        "m/s", "higher"),
    "maxG":             KpiLabel("max g",            "",    "lower"),
    "maxQpa":           KpiLabel("max dyn-Q",        "Pa",  "lower"),
    "maxPitchDevDeg":   KpiLabel("pitch dev (peak)", "deg", "lower"),
    "rmsPitchDevDeg":   KpiLabel("pitch dev (rms)",  "deg", "lower"),
    "boostDurationS":   KpiLabel("boost duration",   "s",   "neutral"),
    "coastDurationS":   KpiLabel("coast duration",   "s",   "higher"),
    "impulseProxy":     KpiLabel("impulse",          "m",   "higher"),
}

KPI_KEYS: tuple = tuple(KPI_LABELS.keys())


# ---------------------------------------------------------------------------
# Result dataclasses
# ---------------------------------------------------------------------------

@dataclass
class PairedKpiResult:
    """Per-KPI paired statistics. Fields that cannot be computed are None.

    ``n`` is the count of pairs where **both** A and B values were finite.
    If ``n < 2`` we surface mean_delta only (when n == 1) and leave t/p None
    — Student's t is undefined with one observation.
    If all per-pair deltas are identical (``std_delta == 0``) and the mean
    is finite, the test is technically degenerate: we surface ``p_value=0.0``
    when mean_delta is non-zero (signal is perfect, noise is zero) and ``1.0``
    when mean_delta is also zero (no evidence of effect). This matches the
    SciPy ``ttest_rel`` convention.
    """

    key: str
    n: int
    mean_a: Optional[float]
    std_a: Optional[float]
    mean_b: Optional[float]
    std_b: Optional[float]
    mean_delta: Optional[float]
    std_delta: Optional[float]
    t_stat: Optional[float]
    df: Optional[int]
    p_value: Optional[float]
    cohens_d_paired: Optional[float]
    ci95_low: Optional[float]
    ci95_high: Optional[float]
    significant_5pct: Optional[bool]
    skipped_pairs: int  # how many input pairs had a missing/NaN value

    def to_dict(self) -> Dict[str, Any]:
        label = KPI_LABELS.get(self.key)
        return {
            "key": self.key,
            "label": label.label if label else self.key,
            "unit": label.unit if label else "",
            "n": self.n,
            "meanA": self.mean_a,
            "stdA": self.std_a,
            "meanB": self.mean_b,
            "stdB": self.std_b,
            "meanDelta": self.mean_delta,
            "stdDelta": self.std_delta,
            "tStat": self.t_stat,
            "df": self.df,
            "pValue": self.p_value,
            "cohensDPaired": self.cohens_d_paired,
            "ci95Low": self.ci95_low,
            "ci95High": self.ci95_high,
            "significant5pct": self.significant_5pct,
            "skippedPairs": self.skipped_pairs,
        }


@dataclass
class PairedMcReport:
    """Full report — top-level metadata + one ``PairedKpiResult`` per KPI."""

    n_pairs_requested: int
    n_pairs_used: int  # min(n) across KPIs that retained at least 2 finite pairs
    group_a_ids: List[str]
    group_b_ids: List[str]
    kpis: List[PairedKpiResult] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "nPairsRequested": self.n_pairs_requested,
            "nPairsUsed": self.n_pairs_used,
            "groupAIds": list(self.group_a_ids),
            "groupBIds": list(self.group_b_ids),
            "kpis": [k.to_dict() for k in self.kpis],
            "warnings": list(self.warnings),
        }


# ---------------------------------------------------------------------------
# Core stats
# ---------------------------------------------------------------------------

def _is_finite(v: Any) -> bool:
    return isinstance(v, (int, float)) and math.isfinite(v) and not isinstance(v, bool)


def _sample_std(xs: Sequence[float]) -> float:
    """Sample std with ddof=1. Returns 0.0 for n < 2."""
    n = len(xs)
    if n < 2:
        return 0.0
    mean = sum(xs) / n
    var = sum((x - mean) ** 2 for x in xs) / (n - 1)
    return math.sqrt(var)


def _paired_kpi(
    key: str,
    a_vals: Sequence[Any],
    b_vals: Sequence[Any],
) -> PairedKpiResult:
    """Compute paired stats for a single KPI across the matched pair list."""
    if len(a_vals) != len(b_vals):
        raise ValueError(
            f"_paired_kpi: a/b length mismatch for {key} "
            f"({len(a_vals)} vs {len(b_vals)})"
        )

    # Drop pairs where either side is missing/NaN/inf. Pairing convention
    # requires both observations to be valid; one-sided drops would bias
    # the delta estimate.
    a_kept: List[float] = []
    b_kept: List[float] = []
    skipped = 0
    for a, b in zip(a_vals, b_vals):
        if _is_finite(a) and _is_finite(b):
            a_kept.append(float(a))
            b_kept.append(float(b))
        else:
            skipped += 1

    n = len(a_kept)
    if n == 0:
        return PairedKpiResult(
            key=key, n=0, mean_a=None, std_a=None, mean_b=None, std_b=None,
            mean_delta=None, std_delta=None, t_stat=None, df=None,
            p_value=None, cohens_d_paired=None, ci95_low=None, ci95_high=None,
            significant_5pct=None, skipped_pairs=skipped,
        )

    mean_a = sum(a_kept) / n
    mean_b = sum(b_kept) / n
    std_a = _sample_std(a_kept)
    std_b = _sample_std(b_kept)
    deltas = [b - a for a, b in zip(a_kept, b_kept)]
    mean_delta = sum(deltas) / n

    if n < 2:
        # One pair: report mean_delta, leave the inferential stats blank.
        return PairedKpiResult(
            key=key, n=n,
            mean_a=mean_a, std_a=std_a, mean_b=mean_b, std_b=std_b,
            mean_delta=mean_delta, std_delta=None,
            t_stat=None, df=None, p_value=None,
            cohens_d_paired=None, ci95_low=None, ci95_high=None,
            significant_5pct=None, skipped_pairs=skipped,
        )

    std_delta = _sample_std(deltas)
    df = n - 1

    # Degenerate case: all deltas identical (std_delta == 0). The t-stat is
    # technically infinite (or 0/0) — we follow SciPy's ``ttest_rel``
    # convention: p=1 if mean_delta also zero, else p=0 (perfect signal).
    if std_delta == 0.0:
        if mean_delta == 0.0:
            return PairedKpiResult(
                key=key, n=n,
                mean_a=mean_a, std_a=std_a, mean_b=mean_b, std_b=std_b,
                mean_delta=0.0, std_delta=0.0,
                t_stat=0.0, df=df, p_value=1.0,
                cohens_d_paired=0.0,
                ci95_low=0.0, ci95_high=0.0,
                significant_5pct=False, skipped_pairs=skipped,
            )
        # Non-zero delta, zero std → perfect separation.
        return PairedKpiResult(
            key=key, n=n,
            mean_a=mean_a, std_a=std_a, mean_b=mean_b, std_b=std_b,
            mean_delta=mean_delta, std_delta=0.0,
            t_stat=math.inf if mean_delta > 0 else -math.inf,
            df=df, p_value=0.0,
            cohens_d_paired=math.inf if mean_delta > 0 else -math.inf,
            ci95_low=mean_delta, ci95_high=mean_delta,
            significant_5pct=True, skipped_pairs=skipped,
        )

    se = std_delta / math.sqrt(n)
    t_stat = mean_delta / se
    # Two-tailed p-value via SciPy survival function (more numerically stable
    # than 1 - cdf for large |t|).
    p_value = 2.0 * float(_scipy_stats.t.sf(abs(t_stat), df))
    cohens_d = mean_delta / std_delta
    t_crit = float(_scipy_stats.t.ppf(0.975, df))
    half_width = t_crit * se
    return PairedKpiResult(
        key=key, n=n,
        mean_a=mean_a, std_a=std_a, mean_b=mean_b, std_b=std_b,
        mean_delta=mean_delta, std_delta=std_delta,
        t_stat=t_stat, df=df, p_value=p_value,
        cohens_d_paired=cohens_d,
        ci95_low=mean_delta - half_width,
        ci95_high=mean_delta + half_width,
        significant_5pct=bool(p_value < 0.05),
        skipped_pairs=skipped,
    )


def compute_paired_report(
    group_a: Sequence[Dict[str, Any]],
    group_b: Sequence[Dict[str, Any]],
    group_a_ids: Sequence[str],
    group_b_ids: Sequence[str],
    kpi_keys: Sequence[str] = KPI_KEYS,
) -> PairedMcReport:
    """Build the full paired Monte Carlo report.

    ``group_a`` / ``group_b`` are lists of FlightAnalysis dicts (the
    ``report`` payload of each column in ``/api/gcs/comparison``). They are
    paired positionally: ``group_a[i]`` ↔ ``group_b[i]``.

    Raises
    ------
    ValueError
        If group lengths disagree, if any group is empty, or if the
        ``group_*_ids`` lists don't match their dataframe length.
    """
    n_pairs = len(group_a)
    if n_pairs == 0:
        raise ValueError("compute_paired_report: groups are empty")
    if len(group_b) != n_pairs:
        raise ValueError(
            f"group A and B must have equal length "
            f"(got {n_pairs} vs {len(group_b)})"
        )
    if len(group_a_ids) != n_pairs or len(group_b_ids) != n_pairs:
        raise ValueError("group_*_ids length must match the data length")

    warnings: List[str] = []
    if n_pairs == 1:
        warnings.append(
            "Only 1 pair supplied: inferential statistics (t, p, CI) require "
            "n ≥ 2 — only mean values are reported."
        )

    kpis: List[PairedKpiResult] = []
    n_pairs_used = n_pairs
    for key in kpi_keys:
        a_vals = [rep.get(key) for rep in group_a]
        b_vals = [rep.get(key) for rep in group_b]
        result = _paired_kpi(key, a_vals, b_vals)
        kpis.append(result)
        # n_pairs_used reflects the worst-case retention across KPIs that
        # produced inferential stats — engineers can tell at a glance how
        # many of the requested pairs survived NaN filtering.
        if result.n >= 2 and result.n < n_pairs_used:
            n_pairs_used = result.n

    return PairedMcReport(
        n_pairs_requested=n_pairs,
        n_pairs_used=n_pairs_used,
        group_a_ids=list(group_a_ids),
        group_b_ids=list(group_b_ids),
        kpis=kpis,
        warnings=warnings,
    )
