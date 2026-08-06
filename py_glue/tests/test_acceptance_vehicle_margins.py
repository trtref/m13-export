"""Plan §E.1 (J-MARGINS-MIGRATE) — vehicle-derived GM/PM swap on the
post-run AcceptanceReport.

`app.py` calls `apply_vehicle_trajectory_margins` after every REST run:
when the run has catalog lineage + a sweepable controller, the canonical-
plant gain/phase margins are REPLACED with the worst-case margins of the
RUN VEHICLE's linearised loop at critical trajectory (Mach, altitude)
points, and `margin_source` stamps the origin (Rule #34/#36/#90).

Covered:
  * critical-point selection (filter M<0.15, dedupe, ≤4 points)
  * the swap on Qabthah1 + pid-cascade catalog tune (PM overridden,
    GM → 1e308 unbounded sentinel when no -180° crossover exists)
  * honest canonical fallbacks: unknown preset / INDI / passthrough /
    no lineage / too few points
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from m13_py.server import acceptance as acc
from m13_py.server.schemas import ControlParams

PRESET = "Qabthah1"

# Qabthah1 catalog tune (recommended_gnc.control_tuning) — Jackson-passing.
_CATALOG_TUNE = ControlParams(
    kp_pitch=5.0, ki_pitch=0.05, kd_pitch=0.05, k_att_pitch=4.0
)


def _snap(mach: float, alt: float, q: float) -> SimpleNamespace:
    return SimpleNamespace(
        mach=mach,
        altitude=alt,
        altitude_msl_m=None,
        has_altitude_msl=False,
        dynamic_pressure=q,
    )


def _hist() -> list:
    return [
        _snap(0.05, 10.0, 100.0),     # below Mach floor — filtered
        _snap(0.4, 900.0, 8e3),
        _snap(1.2, 4000.0, 5e4),      # max q̄
        _snap(1.6, 9000.0, 3e4),      # max Mach + max altitude
        _snap(0.9, 2000.0, 2e4),      # terminal point
    ]


# ---------------------------------------------------------------------------
# Point selection
# ---------------------------------------------------------------------------
def test_selector_picks_critical_points_and_filters_low_mach():
    pts = acc.select_trajectory_margin_points(_hist())
    assert 2 <= len(pts) <= 4
    assert all(m >= 0.15 for m, _a in pts)
    # max Mach + max q̄ + terminal point are all represented
    assert (1.6, 9000.0) in pts
    assert (1.2, 4000.0) in pts
    assert (0.9, 2000.0) in pts


def test_selector_dedupes_identical_extremes():
    # one sample is simultaneously max-Mach / max-q̄ / max-alt / terminal
    pts = acc.select_trajectory_margin_points([_snap(1.5, 5000.0, 4e4)])
    assert pts == [(1.5, 5000.0)]


def test_selector_empty_for_subsonic_pad_hop():
    pts = acc.select_trajectory_margin_points(
        [_snap(0.05, 3.0, 10.0), _snap(0.1, 8.0, 40.0)]
    )
    assert pts == []


# ---------------------------------------------------------------------------
# The swap
# ---------------------------------------------------------------------------
@pytest.fixture(scope="module")
def canonical():
    rep = acc.compute_acceptance_report("pid-cascade")
    assert rep is not None
    assert rep.margin_source == "canonical"
    return rep


def test_swap_replaces_margins_with_vehicle_truth(canonical):
    swapped = acc.apply_vehicle_trajectory_margins(
        canonical,
        preset_id=PRESET,
        control_backend="pid-cascade",
        control_params=_CATALOG_TUNE,
        hist=_hist(),
    )
    assert swapped is not canonical
    assert swapped.margin_source == "vehicle_trajectory"
    assert swapped.margin_points_swept and swapped.margin_points_swept >= 2
    # PM is the vehicle's worst-case, not the canonical value
    assert swapped.phase_margin_deg != canonical.phase_margin_deg
    assert swapped.phase_margin_deg > 0.0
    assert swapped.margin_worst_pm_mach is not None
    # Qabthah1 pid-cascade loop has no -180° crossover → unbounded GM sentinel
    if swapped.margin_gm_crossover_found is False:
        assert swapped.gain_margin_db == acc.GM_UNBOUNDED_SENTINEL_DB
    else:
        assert swapped.gain_margin_db != canonical.gain_margin_db
    # the 6 time-domain metrics stay canonical (unchanged)
    assert swapped.rise_time_s == canonical.rise_time_s
    assert swapped.overshoot_pct == canonical.overshoot_pct


def test_swap_is_memoised(canonical):
    acc._vehicle_margin_sweep_cached.cache_clear()
    kwargs = dict(
        preset_id=PRESET,
        control_backend="pid-cascade",
        control_params=_CATALOG_TUNE,
        hist=_hist(),
    )
    acc.apply_vehicle_trajectory_margins(canonical, **kwargs)
    h1 = acc._vehicle_margin_sweep_cached.cache_info().hits
    acc.apply_vehicle_trajectory_margins(canonical, **kwargs)
    h2 = acc._vehicle_margin_sweep_cached.cache_info().hits
    assert h2 == h1 + 1


def test_vehicle_composite_does_not_run_discarded_canonical_margin_sweep(
    monkeypatch,
):
    """Successful vehicle GM/PM replacement uses only the fast step harness."""
    acc._acceptance_fields.cache_clear()
    acc._vehicle_margin_sweep_cached.cache_clear()

    def forbidden_full_fallback(*_args, **_kwargs):
        raise AssertionError("full canonical frequency sweep must not run")

    monkeypatch.setattr(acc, "compute_acceptance_report", forbidden_full_fallback)
    report = acc.compute_vehicle_trajectory_acceptance(
        "pid-cascade",
        preset_id=PRESET,
        control_params=_CATALOG_TUNE,
        hist=_hist(),
    )

    assert report is not None
    assert report.margin_source == "vehicle_trajectory"
    assert report.margin_points_swept and report.margin_points_swept >= 2


def test_vehicle_composite_accepts_analytic_three_loop_fields(monkeypatch):
    """The analytic three-loop tuple may include margins before replacement."""
    acc._vehicle_margin_sweep_cached.cache_clear()

    def forbidden_full_fallback(*_args, **_kwargs):
        raise AssertionError("vehicle sweep unexpectedly fell back")

    monkeypatch.setattr(acc, "compute_acceptance_report", forbidden_full_fallback)
    report = acc.compute_vehicle_trajectory_acceptance(
        "three-loop",
        preset_id=PRESET,
        control_params=None,
        hist=_hist(),
    )

    assert report is not None
    assert report.margin_source == "vehicle_trajectory"


# ---------------------------------------------------------------------------
# Honest canonical fallbacks (report unchanged, source stays 'canonical')
# ---------------------------------------------------------------------------
def test_unknown_preset_keeps_canonical(canonical):
    out = acc.apply_vehicle_trajectory_margins(
        canonical,
        preset_id="no_such_rocket_xyz",
        control_backend="pid-cascade",
        control_params=_CATALOG_TUNE,
        hist=_hist(),
    )
    assert out.margin_source == "canonical"
    assert out.gain_margin_db == canonical.gain_margin_db


def test_indi_keeps_canonical():
    rep = acc.compute_acceptance_report("dynamic-inversion")
    assert rep is not None
    out = acc.apply_vehicle_trajectory_margins(
        rep,
        preset_id=PRESET,
        control_backend="dynamic-inversion",
        control_params=None,
        hist=_hist(),
    )
    # MOCK_DEBT::margins-indi-discrete-linearization — sweep raises ValueError
    assert out.margin_source == "canonical"


def test_no_lineage_keeps_canonical(canonical):
    out = acc.apply_vehicle_trajectory_margins(
        canonical,
        preset_id=None,
        control_backend="pid-cascade",
        control_params=_CATALOG_TUNE,
        hist=_hist(),
    )
    assert out is canonical


def test_too_few_points_keeps_canonical(canonical):
    out = acc.apply_vehicle_trajectory_margins(
        canonical,
        preset_id=PRESET,
        control_backend="pid-cascade",
        control_params=_CATALOG_TUNE,
        hist=[_snap(1.5, 5000.0, 4e4)],  # dedupes to a single point
    )
    assert out is canonical


def test_none_report_passthrough():
    assert (
        acc.apply_vehicle_trajectory_margins(
            None,
            preset_id=PRESET,
            control_backend="passthrough",
            control_params=None,
            hist=_hist(),
        )
        is None
    )
