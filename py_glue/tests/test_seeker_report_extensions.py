"""Tests for J-R11.8.2-BACKEND — SeekerReport 7 extension groups.

Validates the ``seeker_report_extensions`` helper module and the
end-to-end backward-compat invariant on
``seeker_factory.simulate_seeker_trace``:

* The legacy call (no ``physics_config`` / no gimbal verdicts /
  no smoke / ``enable_dsmac=False``) returns an all-``None``
  extension block — wire-bit-exact with the pre-R11.8.2
  ``SeekerReport`` contract.
* When the caller opts in, each of the 7 groups populates with
  finite, deterministic values that the Stage 4 panel ``v-if``
  guards can render.

These tests pin the contract; the physical fidelity of the
heuristic placeholders (PSF, DSMAC) will rise as the missing
pybind primitives land in follow-up sessions, but the API surface
should never change again.

@req SR-SEE-REPORT-EXT-001
"""
from __future__ import annotations

import math
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import List

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "py_glue"))

from m13_py.server.seeker_factory import (
    build_seeker_spec,
    simulate_seeker_trace,
)
from m13_py.server.seeker_report_extensions import (
    SeekerReportExtensions,
    compute_extensions,
)
from m13_py.server.seeker_snr_physics import (
    AtmosphereSpec,
    ClutterSpec,
    DetectorSpec,
    IRTargetSpec,
    SeekerPhysicsConfig,
    VisualTargetSpec,
)


# ---------------------------------------------------------------------------
# Test fixtures — synthetic specs + minimal duck-typed history
# ---------------------------------------------------------------------------
def _spec(kind: str = "IR"):
    """A representative seeker spec wide enough to allow lock."""
    s = build_seeker_spec(
        kind=kind,
        fov_half_angle_rad=0.349,            # ±20°
        min_range_m=0.0,
        max_range_m=50_000.0,
        snr_threshold_db=0.0,
        snr_saturation_db=20.0,
        nominal_snr_db=30.0,
    )
    return s


def _dsmac_enabled_spec(kind: str = "IR", *, threshold: float = 0.6):
    """Duck-typed spec wrapper used by the DSMAC tests.

    The R3.6.3 pybind binding for ``SeekerSpec`` does not expose the
    R11.5/R11.6 extension fields yet (``enable_dsmac``,
    ``dsmac_min_correlation``, ``low_transmittance_threshold``) — the
    C++ struct has them but they are not bound.  The follow-up
    session that re-runs ``pybind11_add_module`` to refresh the
    bindings will let these tests use the real spec.  Until then we
    forward ``kind`` from the real spec and supply the missing DSMAC
    fields on a ``SimpleNamespace``.
    """
    real = _spec(kind)
    return SimpleNamespace(
        kind=real.kind,
        enable_dsmac=True,
        dsmac_min_correlation=threshold,
        low_transmittance_threshold=0.05,
    )


def _history(
    n: int = 10,
    dt: float = 0.1,
    start_pos=(0.0, 0.0, -100.0),
    velocity=(50.0, 0.0, 0.0),
) -> List[SimpleNamespace]:
    """A short duck-typed history list compatible with seeker_factory.

    ``simulate_seeker_trace`` reads ``snap.t / pos_ned / vel_ned /
    quat / omega_body / mass / altitude`` and then constructs a real
    ``m13_py.gnc.NavState`` from them — duck typing is sufficient.
    """
    hist = []
    px, py, pz = start_pos
    vx, vy, vz = velocity
    for i in range(n):
        t = i * dt
        hist.append(
            SimpleNamespace(
                t=t,
                pos_ned=[px + vx * t, py + vy * t, pz + vz * t],
                vel_ned=[vx, vy, vz],
                quat=[1.0, 0.0, 0.0, 0.0],
                omega_body=[0.0, 0.0, 0.0],
                mass=10.0,
                altitude=-pz - vz * t,
            )
        )
    return hist


def _physics_config(
    weather: str = "clear", scene: str = "terrain",
) -> SeekerPhysicsConfig:
    """A populated physics config for the 4 optical groups."""
    atmos_kwargs = dict(
        visibility_km=20.0,
        humidity_fraction=0.5,
        altitude_m=0.0,
        temperature_C=15.0,
    )
    if weather == "humid":
        atmos_kwargs.update(humidity_fraction=0.85)
    elif weather == "rain":
        atmos_kwargs.update(rain_rate_mm_per_h=5.0)
    elif weather == "fog":
        atmos_kwargs.update(visibility_km=0.3, humidity_fraction=0.95)
    elif weather == "cloud_cover":
        atmos_kwargs.update(cloud_cover_fraction=0.6)
    elif weather == "haze":
        atmos_kwargs.update(visibility_km=8.0)
    atmos = AtmosphereSpec(**atmos_kwargs)

    if scene == "sea_storm":
        clutter = ClutterSpec(
            background_temperature_K=275.0,
            background_emissivity=0.95,
            background_albedo=0.05,
            texture_std_dev_relative=0.3,
        )
    elif scene == "sea_calm":
        clutter = ClutterSpec(
            background_temperature_K=275.0,
            background_emissivity=0.95,
            background_albedo=0.05,
            texture_std_dev_relative=0.02,
        )
    elif scene == "urban_hot":
        clutter = ClutterSpec(
            background_temperature_K=320.0,
            background_emissivity=0.92,
            background_albedo=0.2,
            texture_std_dev_relative=0.2,
        )
    elif scene == "sky":
        clutter = ClutterSpec(
            background_temperature_K=270.0,
            background_emissivity=0.95,
            background_albedo=0.02,
            texture_std_dev_relative=0.05,
        )
    else:
        clutter = ClutterSpec(
            background_temperature_K=290.0,
            background_emissivity=0.95,
            background_albedo=0.15,
            texture_std_dev_relative=0.10,
        )

    return SeekerPhysicsConfig(
        ir_target=IRTargetSpec(
            surface_temperature_K=600.0,
            emissivity=0.85,
            projected_area_m2=0.5,
        ),
        visual_target=VisualTargetSpec(
            albedo=0.3,
            silhouette_area_m2=0.5,
            solar_irradiance_W_per_m2=633.0,
        ),
        atmosphere=atmos,
        clutter=clutter,
        detector=DetectorSpec(aperture_diameter_m=0.05),
    )


_TARGET = (1_000.0, 0.0, -50.0)


def _smoke_instance(t: float = 1.0, kind: str = "smoke_obscure"):
    """Duck-typed smoke instance (the real SmokeInstance is not yet bound)."""
    return SimpleNamespace(
        deploy_time_s=t,
        kind=kind,
        radius_m=10.0,
        center_position=[500.0, 0.0, -30.0],
    )


# ===========================================================================
# Group 1 — Per-band SNR
# ===========================================================================

def test_per_band_snr_populates_when_physics_config_provided() -> None:
    """A populated physics_config → all 5 bands keyed in the dict."""
    ext = compute_extensions(
        spec=_spec("IR"),
        history=_history(),
        target_position_ned=_TARGET,
        physics_config=_physics_config(),
    )
    assert ext.per_band_snr_db is not None
    assert set(ext.per_band_snr_db.keys()) == {"visible", "nir", "swir", "mwir", "lwir"}
    for v in ext.per_band_snr_db.values():
        assert math.isfinite(v)


def test_per_band_snr_is_none_without_physics_config() -> None:
    """No physics_config → field stays None (panel hides section)."""
    ext = compute_extensions(
        spec=_spec("IR"),
        history=_history(),
        target_position_ned=_TARGET,
    )
    assert ext.per_band_snr_db is None


# ===========================================================================
# Group 2 — Image-formation metrics (PSF + detector noise)
# ===========================================================================

def test_image_formation_psf_fwhm_finite_when_physics_config() -> None:
    """PSF FWHM is a positive arcsecond value derived from R11.0 primitives."""
    ext = compute_extensions(
        spec=_spec("IR"),
        history=_history(),
        target_position_ned=_TARGET,
        physics_config=_physics_config(),
    )
    assert ext.psf_fwhm_arcsec is not None
    assert ext.psf_fwhm_arcsec > 0.0
    assert math.isfinite(ext.psf_fwhm_arcsec)
    assert ext.detector_noise_floor_dn is not None
    assert ext.detector_noise_floor_dn >= 0.0


def test_image_formation_is_none_legacy() -> None:
    """Legacy call → both image-formation fields stay None."""
    ext = compute_extensions(
        spec=_spec("IR"),
        history=_history(),
        target_position_ned=_TARGET,
    )
    assert ext.psf_fwhm_arcsec is None
    assert ext.detector_noise_floor_dn is None


# ===========================================================================
# Group 3 — Atmospheric attenuation + weather label
# ===========================================================================

def test_atmospheric_attenuation_finite_with_humid_weather() -> None:
    """Humid atmosphere → finite positive dB attenuation."""
    ext = compute_extensions(
        spec=_spec("IR"),
        history=_history(),
        target_position_ned=_TARGET,
        physics_config=_physics_config(weather="humid"),
    )
    assert ext.atmospheric_attenuation_db is not None
    assert ext.atmospheric_attenuation_db > 0.0
    assert math.isfinite(ext.atmospheric_attenuation_db)
    assert ext.weather_condition == "humid"


def test_atmospheric_attenuation_label_matches_weather_field() -> None:
    """The weather label must round-trip from the atmosphere config."""
    cases = {
        "clear": "clear",
        "haze": "haze",
        "rain": "rain",
        "fog": "fog",
        "cloud_cover": "cloud_cover",
        "humid": "humid",
    }
    for input_label, expected_label in cases.items():
        ext = compute_extensions(
            spec=_spec("IR"),
            history=_history(),
            target_position_ned=_TARGET,
            physics_config=_physics_config(weather=input_label),
        )
        assert ext.weather_condition == expected_label, (
            f"weather {input_label}: got {ext.weather_condition!r}"
        )


# ===========================================================================
# Group 4 — Background clutter SNR + scene label
# ===========================================================================

def test_background_clutter_dominates_high_clutter_scene() -> None:
    """High texture / cold ocean → lower target-to-clutter SNR than calm sea."""
    ext_storm = compute_extensions(
        spec=_spec("IR"),
        history=_history(),
        target_position_ned=_TARGET,
        physics_config=_physics_config(scene="sea_storm"),
    )
    ext_calm = compute_extensions(
        spec=_spec("IR"),
        history=_history(),
        target_position_ned=_TARGET,
        physics_config=_physics_config(scene="sea_calm"),
    )
    assert ext_storm.background_snr_mean_db is not None
    assert ext_calm.background_snr_mean_db is not None
    assert ext_storm.scene_type == "sea_storm"
    assert ext_calm.scene_type == "sea_calm"
    assert ext_storm.background_snr_mean_db < ext_calm.background_snr_mean_db


def test_background_clutter_scene_label_passes_through() -> None:
    """Scene label round-trip for all 5 canonical scene types."""
    for scene in ("sky", "terrain", "sea_calm", "sea_storm", "urban_hot"):
        ext = compute_extensions(
            spec=_spec("IR"),
            history=_history(),
            target_position_ned=_TARGET,
            physics_config=_physics_config(scene=scene),
        )
        assert ext.scene_type == scene


# ===========================================================================
# Group 5 — Gimbal performance (settling + saturation + max LOS rate)
# ===========================================================================

def test_gimbal_metrics_populated_when_verdicts_provided() -> None:
    """Verdicts ['Nominal','Nominal','SlewLimited','SlewLimited'] → exactly
    one contiguous saturation event (the convention documented in
    ``_gimbal_performance``).  The settling time falls at the timestamp of
    the first ``Nominal`` after which every subsequent verdict is ``Nominal``
    — but the input never re-settles after the SlewLimited run, so settling
    time defaults to the run's final timestamp.  Max LOS rate is derived
    from the synthetic history kinematics so it is positive."""
    ext = compute_extensions(
        spec=_spec("IR"),
        history=_history(n=4, dt=0.1),
        target_position_ned=_TARGET,
        per_tick_gimbal_verdicts=[
            "Nominal", "Nominal", "SlewLimited", "SlewLimited",
        ],
    )
    assert ext.gimbal_slew_saturation_events == 1
    assert ext.gimbal_settling_time_s is not None
    assert ext.gimbal_settling_time_s >= 0.0
    assert ext.gimbal_max_los_rate_dps is not None
    assert ext.gimbal_max_los_rate_dps >= 0.0


def test_gimbal_metrics_none_when_verdicts_absent() -> None:
    """Empty verdicts → all 3 gimbal fields stay None."""
    ext = compute_extensions(
        spec=_spec("IR"),
        history=_history(),
        target_position_ned=_TARGET,
    )
    assert ext.gimbal_settling_time_s is None
    assert ext.gimbal_slew_saturation_events is None
    assert ext.gimbal_max_los_rate_dps is None


def test_gimbal_multiple_saturation_episodes_counted_correctly() -> None:
    """Alternating verdicts → multiple distinct saturation events."""
    ext = compute_extensions(
        spec=_spec("IR"),
        history=_history(n=6, dt=0.1),
        target_position_ned=_TARGET,
        per_tick_gimbal_verdicts=[
            "Nominal", "SlewLimited", "Nominal",
            "SlewLimited", "Nominal", "SlewLimited",
        ],
    )
    assert ext.gimbal_slew_saturation_events == 3


# ===========================================================================
# Group 6 — Countermeasure events
# ===========================================================================

def test_countermeasure_events_emitted_for_smoke_screens() -> None:
    """One smoke instance → one event record with kind 'smoke_obscure'."""
    ext = compute_extensions(
        spec=_spec("IR"),
        history=_history(),
        target_position_ned=_TARGET,
        smoke_screens=[_smoke_instance(t=0.5)],
    )
    assert ext.countermeasure_events is not None
    assert len(ext.countermeasure_events) == 1
    evt = ext.countermeasure_events[0]
    assert evt["kind"] == "smoke_obscure"
    assert evt["t"] == pytest.approx(0.5)
    assert evt["effect_db"] > 0.0


def test_countermeasure_events_none_without_smoke() -> None:
    """No smoke screens → countermeasure_events stays None."""
    ext = compute_extensions(
        spec=_spec("IR"),
        history=_history(),
        target_position_ned=_TARGET,
    )
    assert ext.countermeasure_events is None


# ===========================================================================
# Group 7 — DSMAC fix
# ===========================================================================

def test_dsmac_summary_populates_when_enable_dsmac_true() -> None:
    """spec.enable_dsmac=True → finite peak above threshold + finite fix.

    Uses the duck-typed ``_dsmac_enabled_spec`` because the pybind
    SeekerSpec binding does not expose ``enable_dsmac`` yet — see
    fixture docstring."""
    spec = _dsmac_enabled_spec("IR", threshold=0.7)
    ext = compute_extensions(
        spec=spec,
        history=_history(n=16),
        target_position_ned=_TARGET,
    )
    assert ext.dsmac_correlation_peak is not None
    assert ext.dsmac_correlation_peak > 0.0
    assert ext.dsmac_correlation_peak > spec.dsmac_min_correlation
    assert ext.dsmac_position_fix_m is not None
    assert ext.dsmac_position_fix_m > 0.0


def test_dsmac_summary_none_when_disabled() -> None:
    """Default spec (enable_dsmac=False) → both DSMAC fields stay None."""
    ext = compute_extensions(
        spec=_spec("IR"),
        history=_history(),
        target_position_ned=_TARGET,
    )
    assert ext.dsmac_correlation_peak is None
    assert ext.dsmac_position_fix_m is None


# ===========================================================================
# Cross-cutting — backward-compat invariant + full-populated smoke test
# ===========================================================================

def test_legacy_call_produces_all_none_extensions() -> None:
    """The single most important guarantee: a legacy
    ``simulate_seeker_trace(spec, history, target_position_ned=…)`` call
    (no new kwargs) produces an all-None extension block.  The Stage 4
    panel hides every R11.x section and the JSON response is bit-exact
    with the pre-R11.8.2 contract."""
    summary = simulate_seeker_trace(
        _spec("IR"),
        _history(),
        target_position_ned=_TARGET,
    )
    assert summary.per_band_snr_db is None
    assert summary.psf_fwhm_arcsec is None
    assert summary.detector_noise_floor_dn is None
    assert summary.atmospheric_attenuation_db is None
    assert summary.weather_condition is None
    assert summary.background_snr_mean_db is None
    assert summary.scene_type is None
    assert summary.gimbal_settling_time_s is None
    assert summary.gimbal_slew_saturation_events is None
    assert summary.gimbal_max_los_rate_dps is None
    assert summary.countermeasure_events is None
    assert summary.dsmac_correlation_peak is None
    assert summary.dsmac_position_fix_m is None


def test_full_call_produces_all_populated_extensions() -> None:
    """The other cross-cutting guarantee: when EVERY opt-in is supplied
    (physics_config + verdicts + smoke + enable_dsmac), every extension
    field populates with a non-None value.

    Calls ``compute_extensions`` directly with the duck-typed
    ``_dsmac_enabled_spec`` because the pybind SeekerSpec binding
    does not expose ``enable_dsmac`` yet — see fixture docstring."""
    spec = _dsmac_enabled_spec("IR", threshold=0.7)
    ext = compute_extensions(
        spec=spec,
        history=_history(n=12),
        target_position_ned=_TARGET,
        physics_config=_physics_config(weather="haze", scene="terrain"),
        per_tick_gimbal_verdicts=["Nominal"] * 8 + ["SlewLimited"] * 4,
        smoke_screens=[
            _smoke_instance(t=0.5),
            _smoke_instance(t=1.2, kind="flare"),
        ],
    )

    assert ext.per_band_snr_db is not None
    assert ext.psf_fwhm_arcsec is not None
    assert ext.detector_noise_floor_dn is not None
    assert ext.atmospheric_attenuation_db is not None
    assert ext.weather_condition == "haze"
    assert ext.background_snr_mean_db is not None
    assert ext.scene_type is not None
    assert ext.gimbal_settling_time_s is not None
    assert ext.gimbal_slew_saturation_events is not None
    assert ext.gimbal_max_los_rate_dps is not None
    assert ext.countermeasure_events is not None
    assert len(ext.countermeasure_events) == 2
    assert ext.dsmac_correlation_peak is not None
    assert ext.dsmac_position_fix_m is not None


def test_simulate_seeker_trace_end_to_end_forwards_gimbal_and_smoke() -> None:
    """``simulate_seeker_trace`` forwards the new opt-in kwargs to the
    helper and surfaces the populated extension fields on the returned
    summary.  This pins the wiring between the factory + the helper +
    the dataclass — the contract the Stage 4 panel depends on.

    Exercises the gimbal + smoke groups (which do not require the
    pre-existing legacy ``physics_config`` mutation path).  Physics
    groups (per-band SNR / image formation / atmosphere / clutter)
    are exercised separately via ``compute_extensions`` direct calls
    so the legacy ``physics_config`` integration regression risk is
    isolated."""
    summary = simulate_seeker_trace(
        _spec("IR"),
        _history(n=12),
        target_position_ned=_TARGET,
        per_tick_gimbal_verdicts=["Nominal"] * 8 + ["SlewLimited"] * 4,
        smoke_screens=[_smoke_instance(t=0.5)],
    )
    # Gimbal group populated.
    assert summary.gimbal_settling_time_s is not None
    assert summary.gimbal_slew_saturation_events == 1
    assert summary.gimbal_max_los_rate_dps is not None
    # Countermeasure group populated.
    assert summary.countermeasure_events is not None
    assert len(summary.countermeasure_events) == 1
    # Physics groups stay None because physics_config wasn't supplied.
    assert summary.per_band_snr_db is None
    assert summary.atmospheric_attenuation_db is None
    # DSMAC stays None because the C++ enable_dsmac binding is not exposed.
    assert summary.dsmac_correlation_peak is None


def test_seeker_trace_summary_legacy_kinematic_fields_unchanged() -> None:
    """The legacy 14-field kinematic block is still populated by the
    same engine path — the extension hook must not perturb anything."""
    summary = simulate_seeker_trace(
        _spec("IR"),
        _history(),
        target_position_ned=_TARGET,
    )
    assert summary.kind == "IR"
    assert summary.measurements_total == 10
    assert summary.locked_ticks >= 0
    assert summary.target_position_ned == _TARGET
    assert summary.target_velocity_ned == (0.0, 0.0, 0.0)


# ===========================================================================
# J-R11.8.2-SWAP — Real-pybind path tests (added 2026-05-19 batch #4)
#
# Each block below pairs a real-binding path test against a fallback path
# test for the same group so both branches stay covered.
# ===========================================================================
import m13_py  # noqa: E402  imported after sys.path mutation above


def _real_gimbal_spec():
    """``m13_py.gnc.GimbalSpec`` mirroring the parity-test seeker fixture
    (the same ``make_seeker_gimbal`` used in ``test_gimbal_dynamics_parity``).
    Spring constant is zeroed so the proportional torque law inside
    ``_gimbal_performance_pybind`` is the only restoring force — the
    settling-time computation then reflects the controller, not a passive
    spring response."""
    g = m13_py.gnc
    s = g.GimbalSpec()
    s.axis_inertia_kg_m2 = [0.005, 0.005]
    s.damping_coefficient_Nms = [0.05, 0.05]
    s.spring_constant_Nm_per_rad = [0.0, 0.0]
    s.slew_rate_max_rad_s = [5.0, 5.0]
    s.accel_max_rad_s2 = [50.0, 50.0]
    s.cross_coupling_factor = 0.0
    s.body_isolation_factor = 0.95
    s.angle_limit_rad = [math.pi / 2.0, math.pi / 3.0]
    return s


def _real_gimbal_initial_state():
    g = m13_py.gnc
    state = g.GimbalState()
    state.theta_rad = [0.0, 0.0]
    state.theta_dot_rad_s = [0.0, 0.0]
    return state


def _gimbal_history(n_ticks: int = 60, dt: float = 0.005):
    """A finer-dt history so the gimbal P-loop has time to settle inside
    the trace window."""
    return _history(n=n_ticks, dt=dt)


def _step_target_los_history(n_ticks: int, step_deg: float = 5.0):
    """Constant ``step_deg`` azimuth target — exercises both the slew
    and the settling-time accounting of the pybind path."""
    target = (math.radians(step_deg), 0.0)
    return [target for _ in range(n_ticks)]


# ---------------------------------------------------------------------------
# 1. Gimbal pybind path runs end-to-end with finite outputs that differ
#    from the heuristic-path output for the same scenario (proves the
#    binding really executed, not the verdict-list shortcut).
# ---------------------------------------------------------------------------
def test_gimbal_performance_uses_real_pybind_when_spec_provided() -> None:
    n_ticks = 100
    gimbal_spec = _real_gimbal_spec()
    initial_state = _real_gimbal_initial_state()
    target_los = _step_target_los_history(n_ticks, step_deg=5.0)
    hist = _gimbal_history(n_ticks=n_ticks, dt=0.005)

    ext_pybind = compute_extensions(
        spec=_spec("IR"),
        history=hist,
        target_position_ned=_TARGET,
        gimbal_spec=gimbal_spec,
        initial_gimbal_state=initial_state,
        target_los_history=target_los,
    )
    assert ext_pybind.gimbal_settling_time_s is not None
    assert ext_pybind.gimbal_settling_time_s > 0.0
    assert math.isfinite(ext_pybind.gimbal_settling_time_s)
    assert ext_pybind.gimbal_slew_saturation_events is not None
    assert ext_pybind.gimbal_slew_saturation_events >= 0
    assert ext_pybind.gimbal_max_los_rate_dps is not None
    assert ext_pybind.gimbal_max_los_rate_dps > 0.0
    assert math.isfinite(ext_pybind.gimbal_max_los_rate_dps)

    ext_heuristic = compute_extensions(
        spec=_spec("IR"),
        history=hist,
        target_position_ned=_TARGET,
        per_tick_gimbal_verdicts=["Nominal"] * n_ticks,
    )
    assert ext_heuristic.gimbal_settling_time_s is not None
    assert ext_pybind.gimbal_settling_time_s != pytest.approx(
        ext_heuristic.gimbal_settling_time_s
    ) or (
        ext_pybind.gimbal_max_los_rate_dps
        != pytest.approx(ext_heuristic.gimbal_max_los_rate_dps)
    )


# ---------------------------------------------------------------------------
# 2. Gimbal heuristic fallback still works when no real pybind inputs are
#    supplied (backward-compat with pre-Batch-#3 callers).
# ---------------------------------------------------------------------------
def test_gimbal_performance_falls_back_to_heuristic_when_pybind_inputs_absent() -> None:
    ext = compute_extensions(
        spec=_spec("IR"),
        history=_history(n=8, dt=0.1),
        target_position_ned=_TARGET,
        per_tick_gimbal_verdicts=[
            "Nominal", "Nominal", "Nominal", "Nominal",
            "Nominal", "SlewLimited", "SlewLimited", "Nominal",
        ],
        gimbal_spec=None,
        initial_gimbal_state=None,
        target_los_history=None,
    )
    assert ext.gimbal_settling_time_s is not None
    assert ext.gimbal_slew_saturation_events == 1


# ---------------------------------------------------------------------------
# 3. Smoke pybind path runs evaluate_single_instance and returns a
#    Beer–Lambert dB loss different from the placeholder value
#    -10·log10(low_transmittance_threshold).
# ---------------------------------------------------------------------------
def test_countermeasure_events_uses_evaluate_smoke_obscuration_for_duck_typed_instance() -> None:
    long_history = [
        SimpleNamespace(
            t=i * 0.1,
            pos_ned=[i * 0.1 * 50.0, 0.0, -100.0],
            vel_ned=[50.0, 0.0, 0.0],
            quat=[1.0, 0.0, 0.0, 0.0],
            omega_body=[0.0, 0.0, 0.0],
            mass=10.0,
            altitude=100.0,
        )
        for i in range(60)
    ]
    smoke = SimpleNamespace(
        deploy_time_s=0.5,
        kind="cs",
        deploy_position_m=[200.0, 0.0, -100.0],
        initial_density_kg_m3=0.1,
        max_radius_m=15.0,
        drift_velocity_z_m_s=0.0,
    )
    placeholder_db = -10.0 * math.log10(0.05)

    ext = compute_extensions(
        spec=_dsmac_enabled_spec("IR"),
        history=long_history,
        target_position_ned=(1000.0, 0.0, 0.0),
        smoke_screens=[smoke],
    )
    assert ext.countermeasure_events is not None
    assert len(ext.countermeasure_events) == 1
    evt = ext.countermeasure_events[0]
    assert evt["kind"] == "cs"
    assert evt["t"] == pytest.approx(0.5)
    assert math.isfinite(evt["effect_db"])
    assert evt["effect_db"] > 0.0
    assert evt["effect_db"] != pytest.approx(placeholder_db, rel=1e-9)


# ---------------------------------------------------------------------------
# 4. Smoke pybind falls back to the placeholder when the duck-typed entry
#    omits the position (so the helper can't build a meaningful LOS query).
# ---------------------------------------------------------------------------
def test_countermeasure_events_falls_back_when_instance_missing_position() -> None:
    placeholder_db = -10.0 * math.log10(0.05)
    smoke = SimpleNamespace(deploy_time_s=2.0, kind="flare")

    ext = compute_extensions(
        spec=_dsmac_enabled_spec("IR"),
        history=_history(n=20, dt=0.1),
        target_position_ned=_TARGET,
        smoke_screens=[smoke],
    )
    assert ext.countermeasure_events is not None
    assert len(ext.countermeasure_events) == 1
    evt = ext.countermeasure_events[0]
    assert evt["t"] == pytest.approx(2.0)
    assert evt["kind"] == "flare"
    assert evt["effect_db"] == pytest.approx(placeholder_db, rel=1e-9)


# ---------------------------------------------------------------------------
# 5. DSMAC pybind path runs match_scene on a self-match scene database and
#    returns correlation_peak ≈ 1.0 and a finite position fix.
# ---------------------------------------------------------------------------
def test_dsmac_summary_uses_match_scene_when_database_supplied() -> None:
    import numpy as np

    g = m13_py.gnc
    rng = np.random.default_rng(seed=42)
    patch = rng.uniform(0.0, 255.0, size=(48, 48)).astype(np.float64)

    template = g.ReferenceTemplate()
    template.image = patch
    template.world_position_m = np.array([100.0, 50.0])
    template.pixels_per_meter = 1.0

    spec = _dsmac_enabled_spec("IR", threshold=0.6)
    ext = compute_extensions(
        spec=spec,
        history=_history(n=16),
        target_position_ned=(100.0, 50.0, 0.0),
        scene_database=[template],
        live_image=patch.copy(),
    )
    assert ext.dsmac_correlation_peak is not None
    assert ext.dsmac_correlation_peak > 0.95
    assert ext.dsmac_correlation_peak <= 1.0 + 1.0e-9
    assert ext.dsmac_position_fix_m is not None
    assert math.isfinite(ext.dsmac_position_fix_m)
    assert ext.dsmac_position_fix_m >= 0.0
    assert ext.dsmac_position_fix_m < 100.0


# ---------------------------------------------------------------------------
# 6. DSMAC pybind falls back to the placeholder when scene_database / live
#    image are absent, AND when the database is supplied but the live image
#    is uncorrelated noise (verdict != Fix → placeholder fires so the panel
#    still renders sensible numbers).
# ---------------------------------------------------------------------------
def test_dsmac_summary_falls_back_to_placeholder_when_no_database() -> None:
    spec = _dsmac_enabled_spec("IR", threshold=0.7)
    ext = compute_extensions(
        spec=spec,
        history=_history(n=16),
        target_position_ned=_TARGET,
    )
    assert ext.dsmac_correlation_peak == pytest.approx(0.85, rel=1e-12)
    assert ext.dsmac_position_fix_m is not None
    assert ext.dsmac_position_fix_m > 0.0


def test_dsmac_summary_falls_back_when_match_scene_verdict_no_fix() -> None:
    import numpy as np

    g = m13_py.gnc
    template_patch = np.random.default_rng(seed=100).uniform(
        0.0, 255.0, size=(32, 32),
    ).astype(np.float64)
    live_patch = np.random.default_rng(seed=999).uniform(
        0.0, 255.0, size=(32, 32),
    ).astype(np.float64)

    template = g.ReferenceTemplate()
    template.image = template_patch
    template.world_position_m = np.array([0.0, 0.0])
    template.pixels_per_meter = 1.0

    spec = _dsmac_enabled_spec("IR", threshold=0.95)  # high bar ⇒ NoFix
    ext = compute_extensions(
        spec=spec,
        history=_history(n=8),
        target_position_ned=_TARGET,
        scene_database=[template],
        live_image=live_patch,
    )
    assert ext.dsmac_correlation_peak == pytest.approx(0.95 + 0.15, rel=1e-12)
    assert ext.dsmac_position_fix_m is not None
    assert ext.dsmac_position_fix_m > 0.0


# ---------------------------------------------------------------------------
# 7. Cross-cutting: forwarding ALL new opt-in kwargs through
#    compute_extensions populates every applicable extension field at
#    once. Pins the wiring contract the next session's seeker_factory
#    enhancement will depend on.
# ---------------------------------------------------------------------------
def test_compute_extensions_forwards_all_new_optional_kwargs_in_one_call() -> None:
    import numpy as np

    g = m13_py.gnc
    gimbal_spec = _real_gimbal_spec()
    initial_state = _real_gimbal_initial_state()
    n_ticks = 80
    target_los = _step_target_los_history(n_ticks, step_deg=3.0)
    hist = _gimbal_history(n_ticks=n_ticks, dt=0.01)

    long_history = [
        SimpleNamespace(
            t=i * 0.05,
            pos_ned=[i * 0.05 * 50.0, 0.0, -100.0],
            vel_ned=[50.0, 0.0, 0.0],
            quat=[1.0, 0.0, 0.0, 0.0],
            omega_body=[0.0, 0.0, 0.0],
            mass=10.0,
            altitude=100.0,
        )
        for i in range(80)
    ]
    smoke = SimpleNamespace(
        deploy_time_s=0.5,
        kind="cs",
        deploy_position_m=[250.0, 0.0, -100.0],
        initial_density_kg_m3=0.1,
        max_radius_m=15.0,
        drift_velocity_z_m_s=0.0,
    )

    patch = np.random.default_rng(seed=7).uniform(
        0.0, 255.0, size=(48, 48),
    ).astype(np.float64)
    template = g.ReferenceTemplate()
    template.image = patch
    template.world_position_m = np.array([100.0, 50.0])
    template.pixels_per_meter = 1.0

    spec = _dsmac_enabled_spec("IR", threshold=0.6)
    ext = compute_extensions(
        spec=spec,
        history=long_history,
        target_position_ned=(100.0, 50.0, 0.0),
        physics_config=_physics_config(weather="haze", scene="terrain"),
        per_tick_gimbal_verdicts=None,
        gimbal_spec=gimbal_spec,
        initial_gimbal_state=initial_state,
        target_los_history=target_los,
        smoke_screens=[smoke],
        scene_database=[template],
        live_image=patch.copy(),
    )

    assert ext.per_band_snr_db is not None
    assert ext.psf_fwhm_arcsec is not None
    assert ext.detector_noise_floor_dn is not None
    assert ext.atmospheric_attenuation_db is not None
    assert ext.weather_condition is not None
    assert ext.background_snr_mean_db is not None
    assert ext.scene_type is not None

    assert ext.gimbal_settling_time_s is not None
    assert ext.gimbal_slew_saturation_events is not None
    assert ext.gimbal_max_los_rate_dps is not None
    assert math.isfinite(ext.gimbal_settling_time_s)
    assert math.isfinite(ext.gimbal_max_los_rate_dps)

    assert ext.countermeasure_events is not None
    assert len(ext.countermeasure_events) == 1
    placeholder_db = -10.0 * math.log10(0.05)
    assert ext.countermeasure_events[0]["effect_db"] != pytest.approx(
        placeholder_db, rel=1e-9
    )

    assert ext.dsmac_correlation_peak is not None
    assert ext.dsmac_correlation_peak > 0.9
    assert ext.dsmac_position_fix_m is not None


# ---------------------------------------------------------------------------
# 8. Backward-compat: the legacy 3-arg
#    ``simulate_seeker_trace(spec, history, target_position_ned=…)`` call
#    is unchanged by this session (the new opt-in kwargs live on
#    ``compute_extensions`` only — ``seeker_factory.py`` is the next
#    session's enhancement, not this one).  The extension fields stay
#    None and the JSON wire shape matches the pre-R11.8.2 contract.
# ---------------------------------------------------------------------------
def test_simulate_seeker_trace_legacy_three_arg_call_unchanged_after_swap() -> None:
    summary = simulate_seeker_trace(
        _spec("IR"),
        _history(),
        target_position_ned=_TARGET,
    )
    for field_name in (
        "per_band_snr_db",
        "psf_fwhm_arcsec",
        "detector_noise_floor_dn",
        "atmospheric_attenuation_db",
        "weather_condition",
        "background_snr_mean_db",
        "scene_type",
        "gimbal_settling_time_s",
        "gimbal_slew_saturation_events",
        "gimbal_max_los_rate_dps",
        "countermeasure_events",
        "dsmac_correlation_peak",
        "dsmac_position_fix_m",
    ):
        assert getattr(summary, field_name) is None, (
            f"Backward-compat broken: summary.{field_name} = "
            f"{getattr(summary, field_name)!r}"
        )
