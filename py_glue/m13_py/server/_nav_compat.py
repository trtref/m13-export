# SPDX-License-Identifier: Apache-2.0
# py_glue/m13_py/server/_nav_compat.py
"""Navigation estimator ↔ vehicle-dynamics compatibility (Rule #18 estimator scope).

Rule #18 ("Physics-Architecture Coupling") mandates that estimators declare
which vehicle classes they suit. For controllers the discriminator is static
margin (stable / marginal / unstable). For *estimators* the genuinely
defensible discriminator is the **flight regime** the airframe operates in,
because that sets how strongly the navigation dynamics are nonlinear — the one
axis that distinguishes an extended (linearized) Kalman filter from a
sigma-point filter:

  * Endoatmospheric, mild-nonlinearity flight → the EKF linearization about the
    current estimate is valid; EKF-15 is the regime-optimal (lowest-compute)
    choice (Groves, "Principles of GNSS, Inertial, and Multisensor Integrated
    Navigation Systems", 2013, §3; Brown & Hwang, "Introduction to Random
    Signals and Applied Kalman Filtering").
  * Endoatmospheric *agile / harsh-atmosphere* flight (high-g intercept,
    sea-skim, supersonic) → the extra wind + magnetometer + baro-bias states of
    EKF-22 improve observability; EKF-22 is regime-optimal, EKF-15 still works.
  * Exoatmospheric / reentry / hypersonic flight → the dynamics are strongly
    nonlinear and the EKF linearization error grows; a sigma-point filter
    (UKF-15 / CKF-15) is regime-optimal (Crassidis & Markley, "Unscented
    Filtering for Spacecraft Attitude Estimation", JGCD 2003;
    Arasaratnam & Haykin, "Cubature Kalman Filters", IEEE TAC 2009). EKF-15 is
    *not recommended* here.

## What this module does NOT decide

* **Board / compute compatibility** is a separate, already-shipped dimension —
  ``applicable_profiles`` in each estimator's ``*.deps.yaml`` +
  ``selection_validator.py`` (run path) + ``algorithmCompatibility.ts`` (picker
  grey-out). EKF-22 / UKF-15 / CKF-15 already exclude the ``mcu`` profile there.
  This module is orthogonal: it never re-checks the board.
* **Control-system coupling** is intentionally absent. By the LQG separation
  principle (certainty equivalence — Athans 1971; Bryson & Ho, "Applied Optimal
  Control") the estimator feeds state to *any* controller; the only real
  estimator↔controller couplings are (a) shared compute budget — covered by the
  board dimension above — and (b) observability of the states the controller
  needs (e.g. a wind-feedforward controller wants EKF-22). The shipped
  controllers impose no additional estimator restriction, so adding a fabricated
  control rule would violate Rule #36 (no fabricated coupling). Tracked as an
  honest deferral in ``MOCK_DEBT.yaml::nav-control-observability-coupling``.

## Policy-free by design (Rule #13 + #34)

This module classifies; it does not decide reject-vs-warn. The run-path caller
(``_warnings.collect_navigation_compatibility_warnings``) downgrades a
``not_recommended`` pick to a ``RunWarning`` in sandbox (the run proceeds, the
operator sees the consequence in Stage 4) and ``maybe_raise_on_strict``
escalates it to HTTP 422 only under ``RunRequest.strict_physics_check`` (cert
pipeline). This module is the sole compatibility table; its family coverage and
runtime warning behaviour are pinned by ``test_nav_compat.py``.

@req SR-NAV-COMPAT-001 Rule #13 Rule #14 Rule #18 Rule #34
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, FrozenSet, Literal, Optional

# ---------------------------------------------------------------------------
# Flight regimes (the estimator-relevant nonlinearity axis).
# ---------------------------------------------------------------------------
NavRegime = Literal[
    "endoatmospheric",        # mild nonlinearity → EKF-15 sufficient
    "endoatmospheric_agile",  # high-g / harsh atmosphere → EKF-22 favoured
    "exoatmospheric_reentry", # strongly nonlinear → sigma-point favoured
]

# Per-family regime. The keys MUST be exactly
# ``vehicle_taxonomy_generated.CANONICAL_FAMILIES`` — the coverage test in
# ``test_nav_compat.py`` asserts that, so a new family fails CI until classified
# (Rule #18 F14 "physics-blind picker": no family may fall open un-classified).
NAV_REGIME_BY_FAMILY: Dict[str, NavRegime] = {
    # Endoatmospheric, mild-nonlinearity, low-α tactical flight.
    "anti_tank_atgm":            "endoatmospheric",
    "air_to_ground_atgm":        "endoatmospheric",
    "manpads":                   "endoatmospheric",
    "artillery_rocket":          "endoatmospheric",
    "loitering_munition":        "endoatmospheric",
    "single_stage_tactical":     "endoatmospheric",
    "cruise_missile":            "endoatmospheric",
    # Endoatmospheric but high-agility / harsh atmosphere (wind + bias matter).
    "air_to_air_short_range":    "endoatmospheric_agile",
    "air_to_air_medium_range":   "endoatmospheric_agile",
    "surface_to_air_atbm":       "endoatmospheric_agile",
    "surface_to_air_long_range": "endoatmospheric_agile",
    "surface_to_air_multirole":  "endoatmospheric_agile",
    "anti_ship_missile":         "endoatmospheric_agile",
    "anti_radiation_missile":    "endoatmospheric_agile",
    # Exoatmospheric ballistic apogee / hypersonic reentry glide (strongly
    # nonlinear navigation dynamics → sigma-point filter favoured).
    "tactical_ballistic_missile": "exoatmospheric_reentry",
    "hypersonic_glide_vehicle":   "exoatmospheric_reentry",
}

# The Kalman-family estimators this coupling reasons about. The other nav
# backends carry no SINGLE regime recommendation, so they return ``acceptable``
# (neutral) — the picker shows no badge and the run path emits no warning:
#   * truth / noisy   — debug oracles (runnable, but no real estimator dynamics).
#   * chain           — RUNNABLE composite (J-GNC-STRUCT.1): it sequences the
#                       Kalman children PER phase, so the regime fit lives in its
#                       children, not in a single top-level verdict.
#   * mht / factor-graph — not runnable as a standalone primary nav
#                       (mht feeds guidance; factor-graph is an offline smoother).
KALMAN_NAV_BACKENDS: FrozenSet[str] = frozenset(
    {"ekf15", "ekf22", "ukf15", "ckf15"}
)

RecommendationStatus = Literal["recommended", "acceptable", "not_recommended"]

# Per-regime estimator suitability. ``recommended`` = regime-optimal;
# ``acceptable`` = works but not optimal; any Kalman backend absent from BOTH
# sets for a regime is ``not_recommended``. Engineering judgment (Rule #18:
# estimator declarations are hand-authored, not derived) anchored to the
# citations in the module docstring (Rule #19).
_REGIME_RECOMMENDED: Dict[NavRegime, FrozenSet[str]] = {
    "endoatmospheric":        frozenset({"ekf15"}),
    "endoatmospheric_agile":  frozenset({"ekf22"}),
    "exoatmospheric_reentry": frozenset({"ukf15", "ckf15"}),
}
_REGIME_ACCEPTABLE: Dict[NavRegime, FrozenSet[str]] = {
    "endoatmospheric":        frozenset({"ekf22", "ukf15", "ckf15"}),
    "endoatmospheric_agile":  frozenset({"ekf15", "ukf15", "ckf15"}),
    # EKF-15 deliberately omitted here ⇒ ``not_recommended`` for reentry.
    "exoatmospheric_reentry": frozenset({"ekf22"}),
}

_REGIME_LABEL: Dict[NavRegime, str] = {
    "endoatmospheric": "endoatmospheric, mild-nonlinearity",
    "endoatmospheric_agile": "endoatmospheric agile / harsh-atmosphere",
    "exoatmospheric_reentry": "exoatmospheric / reentry (strongly nonlinear)",
}


@dataclass(frozen=True)
class NavRecommendation:
    """One estimator's suitability for one vehicle (regime-derived).

    ``status`` drives both the wizard badge and the run-path warning;
    ``reason`` is the operator-facing one-liner (carries the citation).
    ``regime`` is included so callers can group / explain without re-deriving.
    """

    backend: str
    status: RecommendationStatus
    regime: Optional[NavRegime]
    reason: str


def _reason_for(
    *, backend: str, regime: NavRegime, status: RecommendationStatus
) -> str:
    """Operator-facing one-liner with the regime + (for the strong cases) the
    published anchor. No wall clock / RNG — deterministic (Rule #20)."""
    regime_label = _REGIME_LABEL[regime]
    if status == "recommended":
        if regime == "endoatmospheric":
            return (
                f"Recommended: EKF-15 linearization is valid for "
                f"{regime_label} flight and uses the least compute "
                "(Groves 2013; Brown & Hwang)."
            )
        if regime == "endoatmospheric_agile":
            return (
                "Recommended: EKF-22 adds wind + magnetometer + baro-bias "
                f"states that improve observability in {regime_label} flight."
            )
        return (
            "Recommended: a sigma-point filter handles the strong "
            f"nonlinearity of {regime_label} flight where EKF linearization "
            "degrades (Crassidis & Markley 2003; Arasaratnam & Haykin 2009)."
        )
    if status == "not_recommended":
        return (
            f"Not recommended for {regime_label} flight: EKF-15 linearizes "
            "about the current estimate, so its error grows in strongly "
            "nonlinear reentry/hypersonic dynamics — prefer a sigma-point "
            "filter (UKF-15 / CKF-15) (Crassidis & Markley 2003)."
        )
    # acceptable
    rec = sorted(_REGIME_RECOMMENDED[regime])
    return (
        f"Workable for {regime_label} flight; the regime-optimal choice is "
        f"{' / '.join(rec)}."
    )


def recommend_navigation_backend(
    family: Optional[str],
    backend: Optional[str],
) -> NavRecommendation:
    """Classify ``backend`` for the vehicle ``family``'s flight regime.

    ``family=None`` or an unknown family ⇒ ``acceptable`` (neutral): we do not
    fabricate a regime, so the wizard shows no badge and the run path emits no
    warning (bit-exact with pre-feature behaviour — Rule #34 sandbox, Rule #36
    no fabrication). A non-Kalman backend ⇒ ``acceptable`` (it carries no
    regime recommendation). Deterministic; no wall clock, no RNG (Rule #20).
    """
    bk = (backend or "").lower()
    if family is None:
        return NavRecommendation(bk, "acceptable", None,
                                 "No vehicle family selected — no regime "
                                 "recommendation.")
    regime = NAV_REGIME_BY_FAMILY.get(family)
    if regime is None:
        return NavRecommendation(bk, "acceptable", None,
                                 f"Family {family!r} has no regime mapping — "
                                 "no recommendation.")
    if bk not in KALMAN_NAV_BACKENDS:
        return NavRecommendation(bk, "acceptable", regime,
                                 "Non-Kalman backend — no regime "
                                 "recommendation.")
    if bk in _REGIME_RECOMMENDED[regime]:
        status: RecommendationStatus = "recommended"
    elif bk in _REGIME_ACCEPTABLE[regime]:
        status = "acceptable"
    else:
        status = "not_recommended"
    return NavRecommendation(
        bk, status, regime,
        _reason_for(backend=bk, regime=regime, status=status),
    )
