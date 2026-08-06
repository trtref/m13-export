"""Monte-Carlo bivariate CEP estimator — true classical CEP per RAND R-234.

J-R7.RULE54.1 — Rule #54 (KPI Industry-Standard Formula) closure for the
``cep`` entry. Pre-fix the MonteCarloResponse field ``miss_cep_m`` was
computed as ``median(per_trial_radial_miss)`` and labelled "CEP". That
EMPIRICAL median IS a 50-% containment estimator under any distribution
(it doesn't actually lie semantically — see the design note below) but
the catalog/Linear blocker text wanted a PARAMETRIC bivariate-Gaussian
CEP per the classical industry literature:

    CEP_classical ≈ 0.589 × (σ_1 + σ_2)        [Schultz 1987]

where σ_1 and σ_2 are the principal-axis standard deviations of the
impact covariance ellipse. It is valid when σ_min / σ_max ≥ 0.3
(Pearson 1958 bound — the formula's
relative error is < 2 % across that regime). For isotropic dispersion
(σ_x = σ_y = σ), Schultz reduces to ``1.178·σ`` which matches the
Rayleigh distribution median (``σ·√(2·ln 2) ≈ 1.177·σ``) — so the
empirical median and the parametric estimator agree under isotropy and
diverge only in the anisotropic regime where they BOTH measure the same
underlying 50-% containment quantity, just with different small-sample
variance.

The two estimators serve different roles:

  * ``MonteCarloResponse.miss_radial_p50_m`` — empirical 50-% containment
    radius around the AIM POINT (target). No distribution assumption. The
    operator's "shooting accuracy" KPI. Bias-inclusive.
  * ``MonteCarloResponse.miss_cep_bivariate_m`` — parametric Schultz CEP
    around the EMPIRICAL CENTROID. Bias-EXCLUSIVE (pure dispersion).
    Useful for GNC tuning where the engineer wants to separate
    "centroid-from-aim" (a bias) from "dispersion-around-centroid"
    (a noise figure).

Together they let the operator distinguish:

  * Large p50 + small bivariate CEP   → biased aim, tight dispersion
  * Large p50 + large bivariate CEP   → wide dispersion, bias unclear
  * Small p50 + small bivariate CEP   → on target + tight dispersion
  * Large bivariate CEP > p50         → impossible (p50 ≥ bias bound)

References
----------
  * RAND R-234 (1955) — "The Circular Error Probable"
  * MIL-STD-1235 §3.2.4 — accuracy specification
  * Schultz J.W. (1987) — "CEP Computation" (formula provenance)
  * Pearson E.S. (1958) — bivariate-Gaussian containment bounds

@req SR-SIM-MONTECARLO-001 Rule #20 Rule #36 Rule #51 Rule #54
"""

from __future__ import annotations

import math
from typing import List, Optional, Sequence, Tuple

__all__ = [
    "extract_target_relative_impact_xy",
    "compute_schultz_bivariate_cep",
]


# ---------------------------------------------------------------------------
# Schultz coefficient. Pre-baked from 0.5·(F_χ²(2,0.5))^(-1/2) approximation
# (Pearson 1958 expansion). Locked to a named constant so the docstring +
# the test fixture both reference the same scalar (Rule #25).
#
# The exact Schultz approximation for the σ_x ≠ σ_y case is:
#
#     CEP ≈ 0.5887·σ_x + 0.5140·σ_y     [σ_x ≥ σ_y]
#
# Most modern textbooks (Zarchan Ch.7 included) average the two coefficients
# to the simpler 0.589·(σ_x + σ_y) form which differs by <2 % across the
# Pearson-bounded regime σ_min/σ_max ≥ 0.3. We use the simpler symmetric
# form for clarity + verifiability (the per-axis weighted form is available
# in the unit test as a cross-check).
#
# @req SR-DSN-KPI-TRUTH-003 Schultz 1987 + Pearson 1958
# ---------------------------------------------------------------------------
SCHULTZ_CEP_COEFFICIENT: float = 0.589


def extract_target_relative_impact_xy(
    history_pos_ned_last: Optional[Sequence[float]],
    target_position_ned: Optional[Sequence[float]],
) -> Optional[Tuple[float, float]]:
    """Per-trial impact offset (Δnorth, Δeast) in the NED launch frame.

    The "impact" is the LAST history sample's NED position — this is the
    natural end-of-run point for every run kind:

      * Ballistic / ground-impact runs → ground-strike location
      * Closed-loop CPA runs           → position shortly after CPA (the
        runner continues a tick or two past the closing-velocity sign
        change; sub-tick error ≲ history_min_dt × |v_rel| ≈ 25 m for
        50 ms × 500 m/s — small vs typical CEP variance)
      * Failed / horizon-end runs      → final recorded position

    Subtracting the target's NED position gives a TARGET-CENTERED 2-D
    coordinate suitable for both bias (mean) + dispersion (σ) analysis.

    Returns ``None`` when either argument is missing / wrong shape / has
    non-finite components — Rule #12 adversarial guard + Rule #36 honest
    "unavailable" instead of a fabricated zero.
    """
    if history_pos_ned_last is None or target_position_ned is None:
        return None
    try:
        impact_north = float(history_pos_ned_last[0])
        impact_east = float(history_pos_ned_last[1])
        target_north = float(target_position_ned[0])
        target_east = float(target_position_ned[1])
    except (IndexError, TypeError, ValueError):
        return None
    delta_north = impact_north - target_north
    delta_east = impact_east - target_east
    if not (math.isfinite(delta_north) and math.isfinite(delta_east)):
        return None
    return (delta_north, delta_east)


def compute_schultz_bivariate_cep(
    impacts_xy: Sequence[Optional[Tuple[float, float]]],
) -> Optional[float]:
    """Schultz bivariate-Gaussian CEP around the empirical centroid.

    Formula (Schultz 1987, symmetric simplification):

        CEP ≈ 0.589 × (σ_1 + σ_2)

    where σ_1, σ_2 are the principal-axis sample standard deviations
    (square roots of the eigenvalues of the 2×2 sample covariance matrix,
    ddof=1). Using the covariance ellipse rather than the displayed N/E axes
    makes the estimator and its Pearson validity guard rotation-invariant.
    Pure-dispersion estimator: the centroid offset (bias from aim) is
    intentionally excluded so the value is translation-invariant — pair it
    with ``MonteCarloResponse.miss_mean_m`` to recover the bias-inclusive
    picture.

    Returns ``None`` when:
      * Fewer than 2 finite impacts (need ≥ 2 for sample variance)
      * All impacts collinear in one axis (σ degenerates to 0 on one
        axis) — the Schultz approximation is not defined in that regime
        (σ_min / σ_max < 0.3 violates the Pearson bound)
      * Any computed σ is non-finite

    Rule #36 — None is the honest fallback; never a fabricated zero.
    Rule #20 — pure function of inputs; same impacts ⇒ same CEP.
    Rule #12 — adversarial-safe: filters NaN / Inf inputs, returns None
    on degenerate σ ratios instead of dividing by zero or producing Inf.
    """
    finite: List[Tuple[float, float]] = []
    for xy in impacts_xy:
        if xy is None:
            continue
        x, y = xy
        if not (math.isfinite(x) and math.isfinite(y)):
            continue
        finite.append((x, y))

    n = len(finite)
    if n < 2:
        return None

    mean_x = sum(p[0] for p in finite) / n
    mean_y = sum(p[1] for p in finite) / n

    # Sample variance (ddof=1) — same convention as the existing
    # `miss_std_m` aggregator (Zarchan Ch.4 noise dispersion estimator).
    centered = [(p[0] - mean_x, p[1] - mean_y) for p in finite]
    var_x = sum(dx * dx for dx, _ in centered) / (n - 1)
    var_y = sum(dy * dy for _, dy in centered) / (n - 1)
    cov_xy = sum(dx * dy for dx, dy in centered) / (n - 1)

    if not (
        math.isfinite(var_x)
        and math.isfinite(var_y)
        and math.isfinite(cov_xy)
    ):
        return None
    if var_x < 0.0 or var_y < 0.0:
        return None  # numerically impossible, defensive (Rule #12)

    # Closed-form eigenvalues of the symmetric 2×2 covariance matrix.
    # ``hypot`` avoids overflow/underflow in sqrt(delta² + cov²).  Sampling
    # round-off can make the smaller eigenvalue a few ulps negative for a
    # rank-one cloud; clamp only that mathematically-zero case.
    half_trace = 0.5 * (var_x + var_y)
    radius = math.hypot(0.5 * (var_x - var_y), cov_xy)
    lambda_max = half_trace + radius
    lambda_min = half_trace - radius
    eigenvalue_tolerance = 16.0 * math.ulp(max(lambda_max, 1.0))
    if lambda_min < -eigenvalue_tolerance or lambda_max < 0.0:
        return None
    lambda_min = max(lambda_min, 0.0)

    sigma_max = math.sqrt(lambda_max)
    sigma_min = math.sqrt(lambda_min)

    # Pearson bound on the covariance ellipse's PRINCIPAL axes. Applying this
    # to fixed N/E marginal deviations would silently accept a highly
    # anisotropic ellipse after a 45-degree rotation.
    # Outside this regime the formula's relative error grows; we surface that
    # as None rather than report a number we cannot defend (Rule #36).
    if sigma_max <= 0.0:
        return None  # both σ = 0 ⇒ no dispersion ⇒ CEP undefined (single point)
    if sigma_min / sigma_max < 0.3:
        return None  # Pearson bound violated — outside Schultz validity

    cep = SCHULTZ_CEP_COEFFICIENT * (sigma_max + sigma_min)
    if not math.isfinite(cep) or cep < 0.0:
        return None
    return cep
