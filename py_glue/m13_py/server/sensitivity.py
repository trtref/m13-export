"""Empirical sensitivity sweeps (DESIGN_VISION §10.2.6 — data-fit coefficients).

The `tuning.SENSITIVITY` table is hand-curated. This module replaces those
with coefficients fitted from actual simulator runs by sweeping each
selected parameter over a small grid and measuring the resulting change
in headline KPIs.

Today the JIHAD simulator only accepts a small set of overridable
parameters at construction (`launch_pitch_deg`, `launch_heading_deg`,
`initial_speed_m_s`, `wind_ned`). We document that limitation in the
report so the operator knows which entries are "data-fit" vs "hand-set"
and we don't silently ship fake coefficients.

Once the C++17 GNC layer exposes its full param surface to pybind11,
adding more sweepable knobs becomes a one-line change in `_KNOBS`.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Tuple

import numpy as np

from .analysis import analyse


@dataclass
class SensitivityCoefficient:
    param_key: str
    metric: str
    coefficient: float           # ΔKPI%/Δparam% (slope of linear fit)
    r_squared: float             # quality of the fit (0..1)
    samples: int


@dataclass
class SensitivitySweepReport:
    param_key: str
    baseline_value: float
    grid: List[float]
    metric_responses: Dict[str, List[float]]   # KPI → values per grid point
    coefficients: List[SensitivityCoefficient]

    def to_dict(self) -> Dict[str, Any]:
        return {
            "paramKey": self.param_key,
            "baselineValue": self.baseline_value,
            "grid": self.grid,
            "metricResponses": self.metric_responses,
            "coefficients": [
                {
                    "paramKey": c.param_key,
                    "metric": c.metric,
                    "coefficient": c.coefficient,
                    "rSquared": c.r_squared,
                    "samples": c.samples,
                }
                for c in self.coefficients
            ],
        }


# ── Sweepable knobs ───────────────────────────────────────────────────────
# Each entry: baseline value + ±span used to construct the grid (in %).
# The simulator must already accept these in `build_simulator()` /
# `sim.initialize()`. The map ties the public param key (used in the
# tuning patch) to the kwargs the run loop expects.
_KNOBS: Dict[str, Dict[str, Any]] = {
    "launch_pitch_deg": {
        "baseline": 90.0,
        "span_pct": 0.10,        # ±10 %
        "kwargs_key": "launch_pitch_deg",
    },
    "launch_heading_deg": {
        "baseline": 0.0,
        "span_pct": None,        # absolute deltas: {0, 30, 60, 90}
        "absolute_grid": [0.0, 30.0, 60.0, 90.0],
        "kwargs_key": "launch_heading_deg",
    },
    "initial_speed_m_s": {
        "baseline": 0.0,
        "span_pct": None,
        "absolute_grid": [0.0, 5.0, 15.0, 30.0],
        "kwargs_key": "initial_speed_m_s",
    },
}

# Headline KPIs measured by every sweep.
_TRACKED_METRICS = (
    "peakAltitudeM",
    "apogeeT",
    "maxSpeedMps",
    "maxQpa",
    "boostDurationS",
    "coastDurationS",
    "impulseProxy",
)


def _build_grid(spec: Dict[str, Any], samples: int) -> List[float]:
    if spec.get("absolute_grid"):
        return list(spec["absolute_grid"])
    base = spec["baseline"]
    span = spec["span_pct"]
    half = max(1, samples // 2)
    grid = [base * (1.0 + span * (i / half)) for i in range(-half, half + 1)]
    return grid


def _linear_fit(xs: List[float], ys: List[float]) -> Tuple[float, float]:
    """Plain OLS slope + R² for `y = a + b·x`."""
    if len(xs) < 2:
        return 0.0, 0.0
    x_arr = np.asarray(xs, dtype=float)
    y_arr = np.asarray(ys, dtype=float)
    x_mean = x_arr.mean()
    y_mean = y_arr.mean()
    denom = ((x_arr - x_mean) ** 2).sum()
    if denom == 0:
        return 0.0, 0.0
    slope = ((x_arr - x_mean) * (y_arr - y_mean)).sum() / denom
    ss_res = ((y_arr - (y_mean + slope * (x_arr - x_mean))) ** 2).sum()
    ss_tot = ((y_arr - y_mean) ** 2).sum()
    r2 = 1.0 - (ss_res / ss_tot) if ss_tot != 0 else 0.0
    return float(slope), float(max(0.0, min(1.0, r2)))


def run_sweep(
    param_key: str,
    *,
    samples_per_side: int = 2,
    run_callback: Callable[[Dict[str, Any]], List[Dict[str, Any]]],
    base_run_kwargs: Dict[str, Any],
) -> SensitivitySweepReport:
    """Sweep a single parameter and fit per-KPI sensitivity coefficients.

    `run_callback(kwargs)` must return a list of telemetry frames for the
    given simulator config — the GCS router supplies a closure that
    invokes its existing `_run_expected()` helper. This module stays
    framework-agnostic so it can be unit-tested with a stub callback.
    """
    if param_key not in _KNOBS:
        raise ValueError(
            f"param '{param_key}' not in sweepable knob set: {list(_KNOBS)}"
        )
    spec = _KNOBS[param_key]
    grid = _build_grid(spec, samples_per_side * 2 + 1)
    baseline = spec["baseline"]
    kw_key = spec["kwargs_key"]

    metric_responses: Dict[str, List[float]] = {m: [] for m in _TRACKED_METRICS}

    for v in grid:
        run_kwargs = dict(base_run_kwargs)
        run_kwargs[kw_key] = v
        frames = run_callback(run_kwargs)
        report = analyse(frames).to_dict()
        for metric in _TRACKED_METRICS:
            metric_responses[metric].append(float(report.get(metric) or 0.0))

    # Compute % change vs baseline for both x and y, then fit slope.
    coefficients: List[SensitivityCoefficient] = []
    if baseline == 0:
        # For zero-baseline knobs (heading, initial speed) we use absolute
        # x but normalise y vs the first grid point.
        x_pcts = [v - baseline for v in grid]
    else:
        x_pcts = [(v - baseline) / abs(baseline) * 100 for v in grid]

    for metric in _TRACKED_METRICS:
        ys = metric_responses[metric]
        if not ys:
            continue
        anchor = ys[len(ys) // 2] if len(ys) > 1 else ys[0]
        if anchor == 0:
            y_pcts = [0.0 for _ in ys]
        else:
            y_pcts = [(y - anchor) / abs(anchor) * 100 for y in ys]
        slope, r2 = _linear_fit(x_pcts, y_pcts)
        coefficients.append(
            SensitivityCoefficient(
                param_key=param_key,
                metric=metric,
                coefficient=slope,
                r_squared=r2,
                samples=len(ys),
            )
        )

    return SensitivitySweepReport(
        param_key=param_key,
        baseline_value=baseline,
        grid=list(grid),
        metric_responses=metric_responses,
        coefficients=coefficients,
    )


def sweepable_knobs() -> List[str]:
    """Public list of parameter keys the simulator currently supports."""
    return list(_KNOBS.keys())
