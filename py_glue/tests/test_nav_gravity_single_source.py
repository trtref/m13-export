"""Rule #108 (F2 fix) — nav-filter gravity is single-sourced from the plant.

Before this fix the 6-DOF plant flew latitude-dependent WGS-84 gravity
(Somigliana on the flat-NED path, J2 in ECEF) while every navigation filter
(EKF15/EKF22/UKF15/CKF15) mechanized a hardcoded flat ``(0, 0, 9.80665)``. The
±0.27 % mismatch (9.7803 at the equator ↔ 9.8322 at the pole) was silently
absorbed as a phantom accelerometer bias — an undeclared, latitude-dependent
error.

These tests lock the contract that:

1. The plant's launch-site gravity now reaches the filter config
   (``gravity_ned``) through ``build_navigation_backend`` /
   ``build_chain_for_request`` — Rule #99 per-consumer influence.
2. The legacy path (flat-NED, no launch latitude) stays **bit-exact**
   ``(0, 0, 9.80665)`` so every frozen baseline is unchanged — Rule #20.
3. ``resolve_launch_site_gravity_ned`` equals the plant's own ``EarthModel``
   gravity at the origin — Rule #108 single source (no re-derivation drift).

@req SR-NAV-GRAV-SINGLE-SOURCE-001
"""
from __future__ import annotations

import numpy as np
import pytest

import m13_py
from m13_py.server import gnc_factories as factories
from m13_py.server.presets import (
    _resolve_gravity_model_and_origin,
    build_simulator,
    resolve_launch_site_gravity_ned,
)

_FILTER_IDS = ["ekf15", "ekf22", "ukf15", "ckf15"]

# Standard-gravity default baked into every filter config header.
_G0 = 9.80665
# Somigliana closed-form endpoints (WGS-84): γe (equator), γp (pole).
_GAMMA_EQUATOR = 9.7803253359
_GAMMA_POLE = 9.8321849378


def _config_gravity(nav) -> np.ndarray:
    return np.asarray(nav.config.gravity_ned, dtype=float)


@pytest.mark.parametrize("nav_id", _FILTER_IDS)
def test_legacy_default_is_bit_exact_9_80665(nav_id):
    """No launch site + no explicit gravity ⇒ exactly (0, 0, 9.80665).

    This is the Rule #20 determinism guard: every pre-fix baseline must stay
    byte-identical, so the default gravity the filter mechanizes may not drift
    off the standard-gravity constant.
    """
    nav = factories.build_navigation_backend(nav_id)
    g = _config_gravity(nav)
    assert g.tolist() == [0.0, 0.0, _G0]


@pytest.mark.parametrize("nav_id", _FILTER_IDS)
def test_explicit_gravity_reaches_filter_config(nav_id):
    """Rule #99 per-consumer influence: gravity_ned passed to the factory must
    actually land in the inner filter config (not silently dropped)."""
    g_in = np.array([0.12, -0.05, 9.79], dtype=float)
    nav = factories.build_navigation_backend(nav_id, gravity_ned=g_in)
    g_out = _config_gravity(nav)
    assert np.allclose(g_out, g_in, atol=0.0, rtol=0.0)
    # And it must be DIFFERENT from the hardcoded default (the mask, Rule #9).
    assert not np.allclose(g_out, [0.0, 0.0, _G0])


@pytest.mark.parametrize("nav_id", _FILTER_IDS)
def test_build_chain_threads_gravity(nav_id):
    """The run-pipeline entry point (build_chain_for_request) threads the
    launch-site gravity all the way to the filter config."""
    g_in = np.array([0.0, 0.0, _GAMMA_POLE], dtype=float)
    nav, _guid, _ap, _alloc = factories.build_chain_for_request(
        nav_id, "passthrough", "passthrough", "ballistic-passthrough",
        gravity_ned=g_in,
    )
    assert np.allclose(_config_gravity(nav), g_in)


def test_resolve_legacy_no_latitude_bit_exact():
    """flat-NED + no launch latitude ⇒ Constant model ⇒ exactly 9.80665."""
    g = resolve_launch_site_gravity_ned(
        is_ecef=False,
        launch_latitude_deg=None,
        launch_longitude_deg=None,
        launch_altitude_m=0.0,
        launch_altitude_hae_m=None,
    )
    assert g.tolist() == [0.0, 0.0, _G0]


def test_resolve_latitude_gravity_varies():
    """Somigliana: equator < 9.80665 < pole, matching the WGS-84 endpoints."""
    ge = resolve_launch_site_gravity_ned(
        is_ecef=False, launch_latitude_deg=0.0, launch_longitude_deg=0.0,
        launch_altitude_m=0.0, launch_altitude_hae_m=None,
    )
    gp = resolve_launch_site_gravity_ned(
        is_ecef=False, launch_latitude_deg=90.0, launch_longitude_deg=0.0,
        launch_altitude_m=0.0, launch_altitude_hae_m=None,
    )
    assert ge[2] == pytest.approx(_GAMMA_EQUATOR, abs=1e-6)
    assert gp[2] == pytest.approx(_GAMMA_POLE, abs=1e-6)
    assert ge[2] < _G0 < gp[2]


def test_firing_frame_gravity_uses_datum_resolved_ecef_origin():
    """The firing-frame law changes gravity, not the ECEF height datum.

    Public missions resolve MSL to HAE before reaching this helper.  A sealed
    legacy-reference dispatcher that needs the recovered source-deck raw
    height supplies that raw value explicitly as ``launch_altitude_hae_m``;
    the gravity-model selector must not silently reinterpret every mission's
    MSL scalar as ellipsoidal height.
    """

    model, origin_lla = _resolve_gravity_model_and_origin(
        is_ecef=True,
        round_earth_gravity_model="firing_frame_j2",
        launch_latitude_deg=15.333333,
        launch_longitude_deg=44.2,
        launch_altitude_m=2200.0,
        # Deliberately different so the assertion detects a regression back to
        # treating the MSL field as an ECEF ellipsoidal height.
        launch_altitude_hae_m=2243.0,
    )
    assert model == m13_py.eom.GravityModel.FiringFrameJ2
    assert origin_lla[2] == 2243.0
    g = resolve_launch_site_gravity_ned(
        is_ecef=True,
        round_earth_gravity_model="firing_frame_j2",
        launch_latitude_deg=15.333333,
        launch_longitude_deg=44.2,
        launch_altitude_m=2200.0,
        launch_altitude_hae_m=2243.0,
    )
    expected = np.asarray(
        m13_py.eom.EarthModel(origin_lla).compute_gravity(
            np.zeros(3, dtype=float),
            1.0,
            model,
        ),
        dtype=float,
    )
    assert np.array_equal(g, expected)


def test_reference_firing_frame_gravity_rejects_flat_earth_path():
    with pytest.raises(ValueError, match="integration_frame='ecef'"):
        _resolve_gravity_model_and_origin(
            is_ecef=False,
            round_earth_gravity_model="firing_frame_j2",
            launch_latitude_deg=15.333333,
            launch_longitude_deg=44.2,
            launch_altitude_m=2200.0,
            launch_altitude_hae_m=2243.0,
        )


def test_snapshot_reports_exact_active_reference_gravity():
    """Behavioral cross-layer guard: the emitted sample carries the gravity
    selected by the plant, rather than a diagnostic-side reconstruction."""

    simulator = build_simulator(
        "rocket_canard_warhead_raj",
        dt=0.01,
        duration=0.02,
        history_min_dt=0.01,
        stop_on_ground_impact=False,
        integration_frame="ecef",
        round_earth_gravity_model="firing_frame_j2",
        launch_latitude_deg=15.333333,
        launch_longitude_deg=44.2,
        launch_altitude_m=2200.0,
        launch_altitude_hae_m=2243.0,
    )
    simulator.initialize(
        np.zeros(3, dtype=float),
        np.zeros(3, dtype=float),
        np.asarray([1.0, 0.0, 0.0, 0.0], dtype=float),
        np.zeros(3, dtype=float),
    )
    simulator.step([0.0, 0.0, 0.0, 0.0])

    emitted_snapshot = simulator.snapshot
    emitted = np.asarray(emitted_snapshot.gravity_ned_m_s2, dtype=float)
    model, origin_lla = _resolve_gravity_model_and_origin(
        is_ecef=True,
        round_earth_gravity_model="firing_frame_j2",
        launch_latitude_deg=15.333333,
        launch_longitude_deg=44.2,
        launch_altitude_m=2200.0,
        launch_altitude_hae_m=2243.0,
    )
    expected = np.asarray(
        m13_py.eom.EarthModel(origin_lla).compute_gravity(
            np.asarray(emitted_snapshot.pos_ned, dtype=float), 1.0, model
        ),
        dtype=float,
    )
    assert np.array_equal(emitted, expected)


@pytest.mark.parametrize("lat_deg", [0.0, 33.5, 45.0, 60.0, 90.0])
def test_resolve_matches_plant_earth_model(lat_deg):
    """Rule #108 single source: resolve_launch_site_gravity_ned must equal the
    plant's own EarthModel gravity at the origin — the filter and the plant
    read the SAME number, they do not independently re-derive it."""
    model, origin_lla = _resolve_gravity_model_and_origin(
        is_ecef=False,
        launch_latitude_deg=lat_deg,
        launch_longitude_deg=0.0,
        launch_altitude_m=0.0,
        launch_altitude_hae_m=None,
    )
    plant_g = np.asarray(
        m13_py.eom.EarthModel(origin_lla).compute_gravity(
            np.zeros(3, dtype=float), 1.0, model
        ),
        dtype=float,
    )
    bridge_g = resolve_launch_site_gravity_ned(
        is_ecef=False, launch_latitude_deg=lat_deg, launch_longitude_deg=0.0,
        launch_altitude_m=0.0, launch_altitude_hae_m=None,
    )
    assert np.array_equal(plant_g, bridge_g)


# Declared budget for APPROXIMATION_REGISTRY::nav-filter-static-launch-site-gravity
_ALTITUDE_BUDGET_PCT = 1.0
# Declared applicable regime ceiling for the tactical launch-to-apogee band.
_REGIME_CEILING_M = 30_000.0


@pytest.mark.parametrize("lat_deg", [0.0, 33.5, 90.0])
def test_altitude_residual_within_budget(lat_deg):
    """Rule #109 budget validation for the launch-site-anchored static gravity.

    The filter mechanizes ``cfg.gravity_ned`` anchored ONCE to the plant's
    launch-site gravity, then holds it constant for the whole run. The declared
    residual (APPROXIMATION_REGISTRY::nav-filter-static-launch-site-gravity,
    ``declared_error_budget_pct: 1.0``) is that it does not track the
    altitude-dependent decrease g(h) = g0·(Re/(Re+h))². Measure the max
    residual against the repo-callable plant ``EarthModel`` truth over the
    declared [0, 30 km] regime and assert it stays within budget.
    """
    model, origin_lla = _resolve_gravity_model_and_origin(
        is_ecef=False,
        launch_latitude_deg=lat_deg,
        launch_longitude_deg=0.0,
        launch_altitude_m=0.0,
        launch_altitude_hae_m=None,
    )
    earth = m13_py.eom.EarthModel(origin_lla)

    # Static value the filter carries for the whole run (launch site, alt 0).
    g_static = float(
        np.asarray(
            earth.compute_gravity(np.zeros(3, dtype=float), 1.0, model), float
        )[2]
    )

    max_residual_pct = 0.0
    for h_m in np.linspace(0.0, _REGIME_CEILING_M, 61):
        # NED z is down: altitude +h ⇒ pos_ned.z = -h.
        pos_ned = np.array([0.0, 0.0, -float(h_m)], dtype=float)
        g_plant = float(
            np.asarray(earth.compute_gravity(pos_ned, 1.0, model), float)[2]
        )
        residual_pct = abs(g_static - g_plant) / abs(g_plant) * 100.0
        max_residual_pct = max(max_residual_pct, residual_pct)

    # At altitude 0 the residual is EXACTLY zero (Rule #108 single source).
    assert max_residual_pct <= _ALTITUDE_BUDGET_PCT, (
        f"altitude residual {max_residual_pct:.4f}% exceeds declared budget "
        f"{_ALTITUDE_BUDGET_PCT}% at lat={lat_deg}°"
    )
    # Sanity: the residual must be non-trivial at the regime ceiling (proves the
    # test actually exercises the altitude decrease, not a no-op).
    assert max_residual_pct > 0.5, (
        "expected a measurable altitude residual near the 30 km ceiling; got "
        f"{max_residual_pct:.4f}% — the test may not be reaching altitude"
    )
