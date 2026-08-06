"""Smart Tuner Studio backend (DESIGN_VISION §10.2.6 / §10.2.7).

Goal
----
Given a baseline diagnostic (a real or simulated flight that already
produced KPI deltas) and a configurable search space over GNC / aero /
mass / propulsion parameters, search for the candidate parameter vector
that best satisfies the operator's optimisation target while honouring
their constraints.

The MVP ships **Latin Hypercube Sampling** (LHS) over the search space:
quasi-random, well-spread, no external dependencies, perfectly
reproducible. Each candidate is *scored* analytically using the same
sensitivity model that drives `tuning.predict_improvement` — so we do
NOT need to run the C++ simulator per iteration, which keeps the search
fast (50 candidates ≈ <100 ms) and deterministic.

A future iteration can swap LHS for Bayesian (BoTorch) or PPO when the
flight library is large enough to justify a surrogate model — the public
API (`run_search`) stays identical.

Search shape
------------
- `objective` : `"minimize"` | `"maximize"` a single metric key
- `constraints` : list of `(metric, op, value)` triples, hard filters
- `search_space` : per-param `(low, high)` floats; missing knobs use the
  baseline value as both bounds (i.e. fixed)
- `iterations` : how many LHS samples to draw
- `strategy` : "lhs" only in MVP

Output shape
------------
- per-candidate gain vector + predicted KPI deltas + score
- Pareto front (non-dominated by overshoot / settling / tracking proxy)
- Top-K by score (feasible only)
- Provenance: the random seed + strategy so the run can be replayed.
"""
from __future__ import annotations

import random
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

from .tuning import BASELINE, SENSITIVITY


# ── Public surface ────────────────────────────────────────────────────────


@dataclass
class SearchKnob:
    """One row of the search space."""
    param_key: str
    low: float
    high: float

    def sample(self, u: float) -> float:
        """Map a unit-cube draw `u ∈ [0, 1]` into the knob's range."""
        return self.low + u * (self.high - self.low)


@dataclass
class Constraint:
    """Hard filter — `metric op value`. Op is one of `<=`, `<`, `>=`, `>`."""
    metric: str
    op: str
    value: float

    def check(self, x: float) -> bool:
        comparisons = {
            "<=": lambda: x <= self.value,
            "<": lambda: x < self.value,
            ">=": lambda: x >= self.value,
            ">": lambda: x > self.value,
            "==": lambda: abs(x - self.value) < 1e-9,
        }
        comparison = comparisons.get(self.op)
        if comparison is None:
            raise ValueError(f"unsupported op: {self.op}")
        return comparison()


@dataclass
class Candidate:
    """One sampled point and its predicted KPIs."""
    index: int
    gains: Dict[str, float]
    metrics: Dict[str, float]            # predicted KPI values (post-patch)
    score: float                         # objective value (lower=better OR sign-flipped if maximize)
    feasible: bool
    constraint_violations: List[str] = field(default_factory=list)
    pareto: bool = False                 # filled in by `_mark_pareto`

    def to_dict(self) -> Dict[str, Any]:
        return {
            "index": self.index,
            "gains": self.gains,
            "metrics": self.metrics,
            "score": self.score,
            "feasible": self.feasible,
            "constraintViolations": self.constraint_violations,
            "pareto": self.pareto,
        }


@dataclass
class SearchReport:
    objective_metric: str
    objective_direction: str              # "minimize" | "maximize"
    constraints: List[Constraint]
    iterations: int
    strategy: str
    seed: int
    baseline_metrics: Dict[str, float]
    candidates: List[Candidate]
    top_k: List[int]                      # indices into candidates, best first
    pareto_indices: List[int]
    note: str

    def to_dict(self) -> Dict[str, Any]:
        return {
            "objectiveMetric": self.objective_metric,
            "objectiveDirection": self.objective_direction,
            "constraints": [
                {"metric": c.metric, "op": c.op, "value": c.value}
                for c in self.constraints
            ],
            "iterations": self.iterations,
            "strategy": self.strategy,
            "seed": self.seed,
            "baselineMetrics": self.baseline_metrics,
            "candidates": [c.to_dict() for c in self.candidates],
            "topK": self.top_k,
            "paretoIndices": self.pareto_indices,
            "note": self.note,
        }


# ── Latin Hypercube sampler ───────────────────────────────────────────────


def _latin_hypercube(n: int, d: int, rng: random.Random) -> List[List[float]]:
    """Return an n×d matrix of LHS samples in `[0, 1)^d`.

    Each column is a permutation of the n stratified bins, then jittered
    inside its bin with an i.i.d. uniform draw. This guarantees
    space-filling without independence-induced clustering.
    """
    if n <= 0 or d <= 0:
        return []
    out = [[0.0] * d for _ in range(n)]
    for j in range(d):
        bins = list(range(n))
        rng.shuffle(bins)
        for i in range(n):
            out[i][j] = (bins[i] + rng.random()) / n
    return out


# ── Predict KPIs from a gain dict ─────────────────────────────────────────


def _predict_metrics(
    baseline_metrics: Dict[str, float],
    gains: Dict[str, float],
) -> Dict[str, float]:
    """Apply the sensitivity model to a candidate gain vector.

    For each (param, KPI) sensitivity coefficient `c`, with the gain's
    relative change `r = (new - baseline) / baseline`, the KPI shifts by
    `c × r`. We accumulate across all params and apply the total shift
    to each KPI:
        predicted_kpi = baseline_kpi × (1 + Σ c × r)

    The same convention as `tuning.predict_improvement`, just in a single
    direction (no patch object needed).
    """
    delta_by_metric: Dict[str, float] = {}
    for param_key, value in gains.items():
        spec = BASELINE.get(param_key)
        if spec is None or spec.value == 0:
            continue
        rel = (value - spec.value) / spec.value
        sens = SENSITIVITY.get(param_key, {})
        for metric, coeff in sens.items():
            delta_by_metric[metric] = delta_by_metric.get(metric, 0.0) + coeff * rel

    predicted: Dict[str, float] = {}
    for metric, base_value in baseline_metrics.items():
        rel = delta_by_metric.get(metric, 0.0)
        predicted[metric] = base_value * (1.0 + rel)
    return predicted


# ── Pareto sweep over (overshoot, settling, tracking) ─────────────────────


# Columns considered for the multi-objective Pareto front. Lower is
# better for all of them — they're all error / cost metrics.
_PARETO_METRICS = ("maxPitchDevDeg", "rmsPitchDevDeg", "maxQpa")


def _mark_pareto(candidates: List[Candidate]) -> List[int]:
    """Assign `pareto=True` to every non-dominated feasible candidate.

    Returns the indices (into the candidate list) of the Pareto front.
    Only candidates flagged as feasible are eligible; infeasible ones
    are never marked Pareto.
    """
    feasible = [c for c in candidates if c.feasible]
    pareto: List[Candidate] = []
    for c in feasible:
        dominated = False
        for d in feasible:
            if c is d:
                continue
            # `d` dominates `c` if d ≤ c on every metric and < on at least one.
            stricter = False
            no_worse = True
            for m in _PARETO_METRICS:
                cv = c.metrics.get(m)
                dv = d.metrics.get(m)
                if cv is None or dv is None:
                    continue
                if dv > cv + 1e-9:
                    no_worse = False
                    break
                if dv < cv - 1e-9:
                    stricter = True
            if no_worse and stricter:
                dominated = True
                break
        if not dominated:
            pareto.append(c)
            c.pareto = True
    return [c.index for c in pareto]


# ── Public entry point ────────────────────────────────────────────────────


def run_search(
    *,
    baseline_metrics: Dict[str, float],
    search_space: List[SearchKnob],
    constraints: List[Constraint],
    objective_metric: str,
    objective_direction: str = "minimize",
    iterations: int = 50,
    strategy: str = "lhs",
    seed: Optional[int] = None,
) -> SearchReport:
    """Run an LHS search and return the scored candidate set.

    Parameters
    ----------
    baseline_metrics : the KPIs of the *current* flight (real or sim);
        every candidate's KPIs are predicted relative to these.
    search_space : list of `SearchKnob`. Knobs not in this list are held
        at their baseline value and don't contribute to the search.
    constraints : hard filters; candidates that violate any are marked
        infeasible (still kept in the report so the UI can show them).
    objective_metric : KPI key to optimise (must be a key in
        `baseline_metrics`).
    objective_direction : `"minimize"` (default) or `"maximize"`.
    iterations : number of LHS samples.
    strategy : MVP only supports `"lhs"`.
    seed : optional deterministic seed; auto-generated if omitted.
    """
    if strategy != "lhs":
        raise ValueError(f"strategy '{strategy}' not supported in MVP — use 'lhs'")
    if objective_direction not in ("minimize", "maximize"):
        raise ValueError("objective_direction must be 'minimize' or 'maximize'")
    if objective_metric not in baseline_metrics:
        raise ValueError(
            f"objective metric '{objective_metric}' not in baseline_metrics"
        )

    seed = int(seed) if seed is not None else random.randint(0, 2**31 - 1)
    rng = random.Random(seed)

    # Validate the search space against the registry — silently drop
    # unknown knobs, and clamp bounds to the param's hard limits.
    valid_space: List[SearchKnob] = []
    for knob in search_space:
        spec = BASELINE.get(knob.param_key)
        if spec is None:
            continue
        low = max(knob.low, spec.min_value)
        high = min(knob.high, spec.max_value)
        if high <= low:
            continue
        valid_space.append(SearchKnob(param_key=knob.param_key, low=low, high=high))

    samples = _latin_hypercube(iterations, len(valid_space), rng)

    candidates: List[Candidate] = []
    for i, row in enumerate(samples):
        gains: Dict[str, float] = {}
        for knob, u in zip(valid_space, row):
            gains[knob.param_key] = knob.sample(u)
        # Knobs outside the search space stay at baseline so the
        # sensitivity prediction sees them as unchanged.
        predicted = _predict_metrics(baseline_metrics, gains)

        # Score = objective metric, sign-flipped if maximizing.
        raw = predicted.get(objective_metric, 0.0)
        score = raw if objective_direction == "minimize" else -raw

        # Constraint check.
        violations: List[str] = []
        for c in constraints:
            v = predicted.get(c.metric)
            if v is None:
                continue
            if not c.check(v):
                violations.append(f"{c.metric} {c.op} {c.value} (got {v:.3f})")
        feasible = len(violations) == 0

        candidates.append(
            Candidate(
                index=i,
                gains=gains,
                metrics=predicted,
                score=score,
                feasible=feasible,
                constraint_violations=violations,
            )
        )

    # Always include the baseline candidate (gains == defaults) so the UI
    # can plot it as the reference point on the Pareto chart.
    baseline_gains = {k: spec.value for k, spec in BASELINE.items()}
    candidates.append(
        Candidate(
            index=len(candidates),
            gains=baseline_gains,
            metrics=dict(baseline_metrics),
            score=(
                baseline_metrics[objective_metric]
                if objective_direction == "minimize"
                else -baseline_metrics[objective_metric]
            ),
            feasible=all(
                c.check(baseline_metrics[c.metric])
                for c in constraints
                if c.metric in baseline_metrics
            ),
            constraint_violations=[],
        )
    )

    # Rank by score — lower is better (already sign-flipped for maximize).
    feasible_sorted = sorted(
        (c for c in candidates if c.feasible),
        key=lambda c: c.score,
    )
    top_k = [c.index for c in feasible_sorted[: min(10, len(feasible_sorted))]]

    pareto_indices = _mark_pareto(candidates)

    if not feasible_sorted:
        note = "No feasible candidates — relax constraints or widen the search space."
    elif feasible_sorted[0].score >= candidates[-1].score:
        note = "Best candidate doesn't beat baseline — try different knobs."
    else:
        improvement = (
            (candidates[-1].score - feasible_sorted[0].score)
            / abs(candidates[-1].score)
            * 100
            if candidates[-1].score
            else 0.0
        )
        note = (
            f"Best feasible candidate improves the objective by "
            f"{improvement:+.1f}% vs baseline."
        )

    return SearchReport(
        objective_metric=objective_metric,
        objective_direction=objective_direction,
        constraints=list(constraints),
        iterations=iterations,
        strategy=strategy,
        seed=seed,
        baseline_metrics=dict(baseline_metrics),
        candidates=candidates,
        top_k=top_k,
        pareto_indices=pareto_indices,
        note=note,
    )


# ── Apply: turn a candidate into a YAML-friendly diff ─────────────────────


def gains_to_yaml_diff(gains: Dict[str, float]) -> str:
    """Render a candidate's gain vector as a human-readable YAML diff.

    Format:
        gnc:
          pitch_rate_kp: 5.20  # was 4.50 (+15.6 %)
          pitch_rate_kd: 0.91  # was 0.85 (+7.1 %)

    Knobs that match the baseline are omitted so the diff stays small.
    """
    by_category: Dict[str, List[Tuple[str, float, float]]] = {}
    for key, value in gains.items():
        spec = BASELINE.get(key)
        if spec is None:
            continue
        if abs(value - spec.value) < 1e-9:
            continue
        category = spec.category
        # Strip the leading "{category}." prefix so the YAML nests cleanly.
        leaf = key.split(".", 1)[1] if "." in key else key
        by_category.setdefault(category, []).append((leaf, spec.value, value))

    if not by_category:
        return "# Candidate matches the baseline — no diff to apply.\n"

    lines: List[str] = []
    for category, rows in sorted(by_category.items()):
        lines.append(f"{category}:")
        for leaf, before, after in rows:
            pct = (after - before) / before * 100 if before else 0.0
            lines.append(
                f"  {leaf}: {after:.4f}  # was {before:.4f} ({pct:+.1f} %)"
            )
    return "\n".join(lines) + "\n"


def list_baseline_knobs() -> List[Dict[str, Any]]:
    """Expose the BASELINE registry to the frontend for slider bounds."""
    out: List[Dict[str, Any]] = []
    for key, spec in BASELINE.items():
        out.append({
            "paramKey": key,
            "label": spec.label,
            "unit": spec.unit,
            "category": spec.category,
            "value": spec.value,
            "minValue": spec.min_value,
            "maxValue": spec.max_value,
            "step": spec.step,
            "sensitiveTo": list(SENSITIVITY.get(key, {}).keys()),
        })
    return out


def list_objective_metrics() -> List[Dict[str, str]]:
    """Public list of KPI keys the operator can optimise / constrain."""
    # Built from the union of keys present in the SENSITIVITY table.
    seen: Dict[str, str] = {}
    for sens in SENSITIVITY.values():
        for metric in sens.keys():
            if metric not in seen:
                seen[metric] = _humanise(metric)
    return [{"key": k, "label": v} for k, v in sorted(seen.items())]


def _humanise(metric: str) -> str:
    """`maxPitchDevDeg` → `Max pitch deviation (deg)`."""
    SUFFIX = {
        "Deg": " (deg)",
        "Mps": " (m/s)",
        "Kg": " (kg)",
        "Pa": " (Pa)",
        "S": " (s)",
        "M": " (m)",
    }
    out = metric
    suffix = ""
    for k, v in SUFFIX.items():
        if out.endswith(k):
            out = out[: -len(k)]
            suffix = v
            break
    # camelCase → Title Case
    spaced = "".join(" " + c.lower() if c.isupper() else c for c in out).strip()
    return spaced.capitalize() + suffix
