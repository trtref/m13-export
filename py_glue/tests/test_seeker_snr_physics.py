"""Tests for J-R11.2.3 — Physics-based seeker SNR computation.

Validates the ``seeker_snr_physics`` module across IR / Optical / RF
modes, atmospheric effects, range scaling, and backward compatibility.

@req SR-DSN-SNRPHY-001 SR-DSN-SNRPHY-002 SR-DSN-SNRPHY-003
"""
from __future__ import annotations

import math
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "py_glue"))

from m13_py.server.seeker_snr_physics import (
    AtmosphereSpec,
    ClutterSpec,
    DetectorSpec,
    IRTargetSpec,
    RFTargetSpec,
    SeekerPhysicsConfig,
    VisualTargetSpec,
    build_seeker_physics_config,
    compute_background_noise,
    compute_snr_from_physics,
    compute_transmittance,
)


# ===================================================================
# Atmospheric transmittance
# ===================================================================

class TestAtmosphericTransmittance:
    """Beer–Lambert transmittance primitive (Python mirror of R11.2.1)."""

    def test_zero_range_returns_one(self) -> None:
        tau = compute_transmittance(0.0, "MWIR", AtmosphereSpec())
        assert tau == 1.0

    def test_clear_day_short_range(self) -> None:
        """1 km clear day MWIR: τ should be very close to 1."""
        tau = compute_transmittance(1000.0, "MWIR", AtmosphereSpec(visibility_km=20.0))
        assert 0.9 < tau < 1.0

    def test_foggy_drops_transmittance(self) -> None:
        """Fog (visibility 0.5 km) at 5 km range should heavily attenuate."""
        clear = compute_transmittance(
            5000.0, "MWIR", AtmosphereSpec(visibility_km=20.0),
        )
        foggy = compute_transmittance(
            5000.0, "MWIR", AtmosphereSpec(visibility_km=0.5),
        )
        assert foggy < clear * 0.5

    def test_longer_range_lower_transmittance(self) -> None:
        atmos = AtmosphereSpec(visibility_km=10.0)
        tau_1k = compute_transmittance(1000.0, "Visible", atmos)
        tau_10k = compute_transmittance(10000.0, "Visible", atmos)
        assert tau_10k < tau_1k


# ===================================================================
# Background clutter
# ===================================================================

class TestBackgroundClutter:
    """Scene clutter noise (Python mirror of R11.2.2)."""

    def test_visible_daytime_nonzero(self) -> None:
        noise = compute_background_noise(
            "Visible", ClutterSpec(), pixel_solid_angle_sr=1e-6,
            sun_zenith_rad=0.0,
        )
        assert noise > 0.0

    def test_visible_nighttime_zero(self) -> None:
        """Sun below horizon → zero reflected solar → zero clutter."""
        noise = compute_background_noise(
            "Visible", ClutterSpec(), pixel_solid_angle_sr=1e-6,
            sun_zenith_rad=math.pi,
        )
        assert noise == pytest.approx(0.0, abs=1e-20)

    def test_mwir_thermal_nonzero(self) -> None:
        noise = compute_background_noise(
            "MWIR", ClutterSpec(background_temperature_K=290.0),
            pixel_solid_angle_sr=1e-6, sun_zenith_rad=0.0,
        )
        assert noise > 0.0


# ===================================================================
# IR mode
# ===================================================================

class TestIRMode:
    """IR seeker SNR using compute_ir_signature (MWIR band)."""

    def _ir_defaults(self) -> dict:
        return dict(
            seeker_kind="IR",
            ir_target=IRTargetSpec(
                surface_temperature_K=600.0,
                emissivity=0.9,
                projected_area_m2=0.5,
            ),
            atmosphere=AtmosphereSpec(visibility_km=20.0),
            clutter=ClutterSpec(background_temperature_K=290.0),
            detector=DetectorSpec(aperture_diameter_m=0.05),
        )

    def test_known_range_gives_finite_snr(self) -> None:
        snr = compute_snr_from_physics(range_m=2000.0, **self._ir_defaults())
        assert math.isfinite(snr)
        assert snr > -100.0

    def test_range_doubling_drops_snr(self) -> None:
        """Doubling range should drop SNR by ~12 dB (inverse square on
        intensity → R⁻² signal, plus range in noise is small)."""
        snr_1k = compute_snr_from_physics(range_m=1000.0, **self._ir_defaults())
        snr_2k = compute_snr_from_physics(range_m=2000.0, **self._ir_defaults())
        drop = snr_1k - snr_2k
        assert 4.0 < drop < 20.0

    def test_hot_target_higher_snr(self) -> None:
        """A hotter target emits more → higher SNR."""
        kw = self._ir_defaults()
        kw_hot = self._ir_defaults()
        kw["ir_target"] = IRTargetSpec(
            surface_temperature_K=400.0, emissivity=0.9,
            projected_area_m2=0.5,
        )
        kw_hot["ir_target"] = IRTargetSpec(
            surface_temperature_K=1200.0, emissivity=0.9,
            projected_area_m2=0.5,
        )
        snr_cool = compute_snr_from_physics(range_m=3000.0, **kw)
        snr_hot = compute_snr_from_physics(range_m=3000.0, **kw_hot)
        assert snr_hot > snr_cool


# ===================================================================
# Optical mode
# ===================================================================

class TestOpticalMode:
    """Visible-band seeker SNR."""

    def _vis_defaults(self, sun_zenith: float = 0.3) -> dict:
        return dict(
            seeker_kind="Optical",
            sun_zenith_rad=sun_zenith,
            visual_target=VisualTargetSpec(
                albedo=0.3,
                silhouette_area_m2=0.5,
                solar_irradiance_W_per_m2=633.0,
            ),
            atmosphere=AtmosphereSpec(visibility_km=20.0),
            clutter=ClutterSpec(background_albedo=0.15),
            detector=DetectorSpec(aperture_diameter_m=0.05),
        )

    def test_daytime_finite_snr(self) -> None:
        snr = compute_snr_from_physics(
            range_m=2000.0, **self._vis_defaults(sun_zenith=0.3),
        )
        assert math.isfinite(snr)
        assert snr > -100.0

    def test_night_vs_day_drops(self) -> None:
        """Night (sun below horizon) → dramatically lower SNR than day."""
        snr_day = compute_snr_from_physics(
            range_m=2000.0, **self._vis_defaults(sun_zenith=0.3),
        )
        snr_night = compute_snr_from_physics(
            range_m=2000.0, **self._vis_defaults(sun_zenith=math.pi * 0.6),
        )
        assert snr_day > snr_night + 5.0


# ===================================================================
# RF Active mode
# ===================================================================

class TestRFMode:
    """Active radar seeker SNR via the radar range equation."""

    def _rf_defaults(self) -> dict:
        return dict(
            seeker_kind="RFActive",
            rf_target=RFTargetSpec(
                rcs_m2=1.0,
                transmit_power_W=1000.0,
                antenna_gain=100.0,
                wavelength_m=0.03,
            ),
            atmosphere=AtmosphereSpec(visibility_km=20.0),
            detector=DetectorSpec(),
        )

    def test_rf_finite_snr(self) -> None:
        snr = compute_snr_from_physics(range_m=5000.0, **self._rf_defaults())
        assert math.isfinite(snr)

    def test_stealth_reduces_snr(self) -> None:
        """Stealth coating (factor 0.01 = 20 dB reduction) should drop SNR."""
        kw_bare = self._rf_defaults()
        kw_stealth = self._rf_defaults()
        kw_stealth["rf_target"] = RFTargetSpec(
            rcs_m2=1.0, stealth_factor=0.01,
            transmit_power_W=1000.0, antenna_gain=100.0, wavelength_m=0.03,
        )
        snr_bare = compute_snr_from_physics(range_m=5000.0, **kw_bare)
        snr_stealth = compute_snr_from_physics(range_m=5000.0, **kw_stealth)
        assert snr_bare > snr_stealth + 10.0

    def test_rf_range_scaling(self) -> None:
        """RF uses R⁴ in the radar equation; doubling range → 12.041 dB drop."""
        snr_1k = compute_snr_from_physics(range_m=1000.0, **self._rf_defaults())
        snr_2k = compute_snr_from_physics(range_m=2000.0, **self._rf_defaults())
        drop = snr_1k - snr_2k
        expected_drop_db = 40.0 * math.log10(2.0)
        assert drop == pytest.approx(expected_drop_db, abs=1e-12)

    def test_rf_does_not_use_optical_visibility(self) -> None:
        """Optical visibility must not leak into the RF propagation model."""
        clear = self._rf_defaults()
        obscured = self._rf_defaults()
        clear["atmosphere"] = AtmosphereSpec(visibility_km=100.0)
        obscured["atmosphere"] = AtmosphereSpec(
            visibility_km=0.01,
            humidity_fraction=1.0,
            rain_rate_mm_per_h=100.0,
            cloud_cover_fraction=1.0,
        )

        clear_snr = compute_snr_from_physics(range_m=5000.0, **clear)
        obscured_snr = compute_snr_from_physics(range_m=5000.0, **obscured)
        assert obscured_snr == clear_snr


# ===================================================================
# Atmospheric effects
# ===================================================================

class TestAtmosphericEffect:
    """Atmosphere visibility affects SNR."""

    def test_clear_vs_foggy_ir(self) -> None:
        base = dict(
            seeker_kind="IR",
            ir_target=IRTargetSpec(surface_temperature_K=600.0, emissivity=0.9,
                                   projected_area_m2=0.5),
            detector=DetectorSpec(),
        )
        snr_clear = compute_snr_from_physics(
            range_m=5000.0,
            atmosphere=AtmosphereSpec(visibility_km=20.0),
            **base,
        )
        snr_fog = compute_snr_from_physics(
            range_m=5000.0,
            atmosphere=AtmosphereSpec(visibility_km=0.5),
            **base,
        )
        assert snr_clear > snr_fog


# ===================================================================
# Backward compatibility
# ===================================================================

class TestBackwardCompat:
    """No physics specs → falls back to nominal_snr_db."""

    def test_no_ir_target_falls_back(self) -> None:
        snr = compute_snr_from_physics(
            seeker_kind="IR", range_m=1000.0, nominal_snr_db=42.0,
        )
        assert snr == pytest.approx(42.0)

    def test_no_visual_target_falls_back(self) -> None:
        snr = compute_snr_from_physics(
            seeker_kind="Optical", range_m=1000.0, nominal_snr_db=15.0,
        )
        assert snr == pytest.approx(15.0)

    def test_no_rf_target_falls_back(self) -> None:
        snr = compute_snr_from_physics(
            seeker_kind="RFActive", range_m=1000.0, nominal_snr_db=18.5,
        )
        assert snr == pytest.approx(18.5)

    def test_unknown_kind_falls_back(self) -> None:
        snr = compute_snr_from_physics(
            seeker_kind="Multispectral", range_m=1000.0, nominal_snr_db=12.0,
        )
        assert snr == pytest.approx(12.0)

    def test_no_specs_no_fallback_returns_default(self) -> None:
        """No specs and no explicit fallback → internal 20 dB default."""
        snr = compute_snr_from_physics(seeker_kind="IR", range_m=1000.0)
        assert snr == pytest.approx(20.0)


# ===================================================================
# build_seeker_physics_config
# ===================================================================

class TestBuildConfig:
    """YAML dict → SeekerPhysicsConfig construction."""

    def test_empty_dict_returns_none(self) -> None:
        assert build_seeker_physics_config({}) is None

    def test_minimal_ir_config(self) -> None:
        cfg = build_seeker_physics_config({
            "seeker_physics": {
                "ir_target": {"surface_temperature_K": 800.0},
            },
        })
        assert cfg is not None
        assert cfg.ir_target is not None
        assert cfg.ir_target.surface_temperature_K == 800.0
        assert cfg.visual_target is None

    def test_full_config(self) -> None:
        cfg = build_seeker_physics_config({
            "seeker_physics": {
                "ir_target": {"surface_temperature_K": 700.0},
                "visual_target": {"albedo": 0.5},
                "rf_target": {"rcs_m2": 2.0},
                "atmosphere": {"visibility_km": 10.0},
                "clutter": {"background_temperature_K": 300.0},
                "detector": {"read_noise_e_rms": 5.0},
            },
        })
        assert cfg is not None
        assert cfg.ir_target.surface_temperature_K == 700.0
        assert cfg.visual_target.albedo == 0.5
        assert cfg.rf_target.rcs_m2 == 2.0
        assert cfg.atmosphere.visibility_km == 10.0
        assert cfg.clutter.background_temperature_K == 300.0
        assert cfg.detector.read_noise_e_rms == 5.0
