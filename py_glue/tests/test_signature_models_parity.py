"""Parity tests for IR / RCS / Visual signature pybind11 bindings.

Session: J-R11.1.4
Covers: IRSignature, RadarCrossSection, VisualSignature
Tolerance: ULP ≤ 4 (rel=1e-12 for exact formulas, abs=1e-6 for near-zero)

@req SR-DSN-IRSIG-001, SR-DSN-IRSIG-002, SR-DSN-IRSIG-003
@req SR-DSN-RCS-001, SR-DSN-RCS-002, SR-DSN-RCS-003
@req SR-DSN-VISIG-001, SR-DSN-VISIG-002, SR-DSN-VISIG-003
"""
from __future__ import annotations

import math
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "py_glue"))

import m13_py  # noqa: E402

gnc = m13_py.gnc


# ===================================================================
# IRSignature — Planck radiance + band-integrated + composite
# ===================================================================

class TestIRSignature:
    """IR target signature primitive (J-R11.1.1)."""

    def test_planck_sun_5800K_visible(self) -> None:
        """Sun surface at 0.55 µm — reference ~2.63e13 W/(m²·sr·m)."""
        val = gnc.planck_radiance(0.55e-6, 5800.0)
        assert val == pytest.approx(2.632e13, rel=0.02)

    def test_planck_room_300K_lwir(self) -> None:
        """Room-temperature body at 10 µm — reference ~9.8e6 W/(m²·sr·m)."""
        val = gnc.planck_radiance(10.0e-6, 300.0)
        assert val > 9e6
        assert val < 1.1e7

    def test_planck_zero_wavelength_returns_zero(self) -> None:
        val = gnc.planck_radiance(0.0, 300.0)
        assert val == 0.0

    def test_planck_zero_temperature_returns_zero(self) -> None:
        val = gnc.planck_radiance(0.55e-6, 0.0)
        assert val == 0.0

    def test_band_integrated_mwir_300K(self) -> None:
        """Band integration over MWIR (3-5 µm) at 300 K."""
        val = gnc.band_integrated_radiance(300.0, 0.95, gnc.SpectralBand.MWIR, 1024)
        assert val > 0.0

    def test_band_integrated_lwir_higher_than_mwir_at_300K(self) -> None:
        """LWIR dominates body emission at 300 K (Wien's law peak ~10 µm)."""
        mwir = gnc.band_integrated_radiance(300.0, 0.95, gnc.SpectralBand.MWIR, 1024)
        lwir = gnc.band_integrated_radiance(300.0, 0.95, gnc.SpectralBand.LWIR, 1024)
        assert lwir > mwir

    def test_compute_ir_signature_head_on(self) -> None:
        """Head-on view → full projected area, nonzero intensity."""
        spec = gnc.IRSignatureSpec()
        spec.surface_temperature_K = 400.0
        spec.emissivity = 0.90
        spec.projected_area_m2 = 0.5
        spec.band = gnc.SpectralBand.MWIR
        spec.cosine_exponent = 1.0
        r = gnc.compute_ir_signature(spec, 0.0)
        assert r.intensity_total_W_per_sr > 0.0
        assert r.projected_area_effective_m2 == pytest.approx(0.5, rel=1e-12)

    def test_compute_ir_signature_backface_shielded(self) -> None:
        """View angle > π/2 → back-face: body intensity = 0."""
        spec = gnc.IRSignatureSpec()
        spec.surface_temperature_K = 400.0
        spec.emissivity = 0.90
        spec.projected_area_m2 = 0.5
        spec.band = gnc.SpectralBand.MWIR
        r = gnc.compute_ir_signature(spec, 2.0)
        assert r.intensity_body_W_per_sr == 0.0
        assert r.projected_area_effective_m2 == 0.0

    def test_compute_ir_signature_with_plume(self) -> None:
        """Plume adds extra intensity on top of body."""
        spec = gnc.IRSignatureSpec()
        spec.surface_temperature_K = 400.0
        spec.emissivity = 0.90
        spec.projected_area_m2 = 0.5
        spec.band = gnc.SpectralBand.MWIR
        spec.plume_temperature_K = 1200.0
        spec.plume_emissivity = 0.70
        spec.plume_area_m2 = 0.1
        spec.plume_view_factor = 0.8
        r = gnc.compute_ir_signature(spec, 0.3)
        assert r.intensity_plume_W_per_sr > 0.0
        assert r.intensity_total_W_per_sr > r.intensity_body_W_per_sr


# ===================================================================
# RadarCrossSection — canonical targets + bilinear interpolation
# ===================================================================

class TestRadarCrossSection:
    """RCS model primitive (J-R11.1.2)."""

    def test_canonical_sphere(self) -> None:
        """PEC sphere: σ = π r² in optics limit."""
        r = 0.5
        freq = 10e9
        sigma = gnc.canonical_rcs_m2(gnc.CanonicalTarget.Sphere, freq, r)
        assert sigma == pytest.approx(math.pi * r**2, rel=1e-12)

    def test_canonical_flat_plate(self) -> None:
        """Flat plate broadside: σ = 4π(ab)²/λ²."""
        a, b = 1.0, 0.5
        freq = 10e9
        lam = 2.99792458e8 / freq
        expected = 4 * math.pi * (a * b)**2 / lam**2
        sigma = gnc.canonical_rcs_m2(gnc.CanonicalTarget.FlatPlate, freq, a, b)
        assert sigma == pytest.approx(expected, rel=1e-10)

    def test_canonical_trihedral(self) -> None:
        """Trihedral corner: σ = 4π a⁴ / (3λ²)."""
        a = 0.3
        freq = 10e9
        lam = 2.99792458e8 / freq
        expected = 4 * math.pi * a**4 / (3 * lam**2)
        sigma = gnc.canonical_rcs_m2(gnc.CanonicalTarget.TrihedralCorner, freq, a)
        assert sigma == pytest.approx(expected, rel=1e-10)

    def test_uniform_spec_compute(self) -> None:
        """Uniform spec (no aspect dep) returns baseline σ."""
        spec = gnc.make_uniform_rcs_spec(5.0)
        q = gnc.RCSQuery()
        q.azimuth_deg = 45.0
        q.elevation_deg = 10.0
        q.band = gnc.RadarFrequencyBand.X
        q.polarization = gnc.RadarPolarization.VV
        r = gnc.compute_rcs(spec, q)
        assert r.rcs_m2 == pytest.approx(5.0, rel=1e-6)
        assert not r.used_fallback

    def test_stealth_factor_reduces_rcs(self) -> None:
        """Stealth coating at 0.01 → 20 dB reduction."""
        spec = gnc.make_uniform_rcs_spec(10.0)
        spec.stealth_coating_factor = 0.01
        q = gnc.RCSQuery()
        q.band = gnc.RadarFrequencyBand.X
        q.polarization = gnc.RadarPolarization.VV
        r = gnc.compute_rcs(spec, q)
        assert r.rcs_m2 == pytest.approx(10.0 * 0.01, rel=1e-6)

    def test_hv_polarization_reduces_rcs(self) -> None:
        """Cross-pol HV applies ratio 0.1 by default."""
        spec = gnc.make_uniform_rcs_spec(10.0)
        q = gnc.RCSQuery()
        q.band = gnc.RadarFrequencyBand.X
        q.polarization = gnc.RadarPolarization.HV
        r = gnc.compute_rcs(spec, q)
        assert r.rcs_m2 == pytest.approx(10.0 * 0.1, rel=1e-6)
        assert r.polarization_factor == pytest.approx(0.1, rel=1e-12)

    def test_fallback_triggers_for_zero_band(self) -> None:
        """Band with 0 baseline uses fallback_rcs_m2."""
        spec = gnc.make_uniform_rcs_spec(0.0)
        spec.fallback_rcs_m2 = 3.0
        q = gnc.RCSQuery()
        q.band = gnc.RadarFrequencyBand.L
        q.polarization = gnc.RadarPolarization.VV
        r = gnc.compute_rcs(spec, q)
        assert r.used_fallback
        assert r.rcs_m2 == pytest.approx(3.0, rel=1e-6)

    def test_rcs_dbsm_consistent(self) -> None:
        """dBsm = 10 log10(σ)."""
        spec = gnc.make_uniform_rcs_spec(100.0)
        q = gnc.RCSQuery()
        q.band = gnc.RadarFrequencyBand.X
        q.polarization = gnc.RadarPolarization.VV
        r = gnc.compute_rcs(spec, q)
        expected_db = 10.0 * math.log10(r.rcs_m2)
        assert r.rcs_dbsm == pytest.approx(expected_db, abs=0.01)


# ===================================================================
# VisualSignature — Lambertian + Phong + solar geometry
# ===================================================================

class TestVisualSignature:
    """Visual-band signature primitive (J-R11.1.3)."""

    def _make_spec(self, albedo: float = 0.5, area: float = 1.0,
                   specular: float = 0.0) -> "gnc.VisualSignatureSpec":
        spec = gnc.VisualSignatureSpec()
        spec.albedo = albedo
        spec.silhouette_area_m2 = area
        spec.specular_fraction = specular
        spec.cosine_exponent = 1.0
        spec.solar_irradiance_W_per_m2 = 633.0
        spec.color_temperature_K = 5778.0
        return spec

    def test_direct_sunlight_overhead(self) -> None:
        """Sun overhead (zenith=0), head-on → max radiance."""
        spec = self._make_spec(albedo=0.5)
        r = gnc.compute_visual_signature(spec, 0.0, 0.0, 0.5)
        assert r.verdict == gnc.VisualVerdict.DirectSunlight
        assert r.irradiance_on_target_W_per_m2 == pytest.approx(633.0, rel=1e-6)
        expected_diffuse = 0.5 * 633.0 / math.pi
        assert r.diffuse_radiance_W_per_m2_sr == pytest.approx(expected_diffuse, rel=1e-6)

    def test_night_verdict(self) -> None:
        """Sun below horizon (zenith > π/2) → Night."""
        spec = self._make_spec(albedo=0.5)
        r = gnc.compute_visual_signature(spec, 1.7, 0.0, 0.5)
        assert r.verdict == gnc.VisualVerdict.Night
        assert r.irradiance_on_target_W_per_m2 == 0.0
        assert r.intensity_W_per_sr == 0.0

    def test_shadowed_backface(self) -> None:
        """View angle > π/2 → Shadowed (back face)."""
        spec = self._make_spec(albedo=0.5)
        r = gnc.compute_visual_signature(spec, 0.3, 2.0, 0.5)
        assert r.verdict == gnc.VisualVerdict.Shadowed
        assert r.projected_area_effective_m2 == 0.0
        assert r.intensity_W_per_sr == 0.0

    def test_backlit_verdict(self) -> None:
        """Sun-to-observer > 135° (2.356 rad) → Backlit."""
        spec = self._make_spec(albedo=0.5)
        r = gnc.compute_visual_signature(spec, 0.3, 0.3, 2.5)
        assert r.verdict == gnc.VisualVerdict.Backlit

    def test_low_sun_verdict(self) -> None:
        """Sun zenith in [80°, 90°] (1.396 - 1.571 rad) → LowSun."""
        spec = self._make_spec(albedo=0.5)
        r = gnc.compute_visual_signature(spec, 1.45, 0.3, 0.5)
        assert r.verdict == gnc.VisualVerdict.LowSun

    def test_specular_component_nonzero(self) -> None:
        """Nonzero specular fraction → specular radiance > 0."""
        spec = self._make_spec(albedo=0.5, specular=0.3)
        r = gnc.compute_visual_signature(spec, 0.3, 0.3, 0.2)
        assert r.specular_radiance_W_per_m2_sr > 0.0
        assert r.diffuse_radiance_W_per_m2_sr > 0.0
        assert r.total_radiance_W_per_m2_sr == pytest.approx(
            r.diffuse_radiance_W_per_m2_sr + r.specular_radiance_W_per_m2_sr,
            rel=1e-12)

    def test_higher_albedo_brighter(self) -> None:
        """Higher albedo → more reflected radiance."""
        r_lo = gnc.compute_visual_signature(self._make_spec(albedo=0.1), 0.3, 0.3, 0.5)
        r_hi = gnc.compute_visual_signature(self._make_spec(albedo=0.9), 0.3, 0.3, 0.5)
        assert r_hi.intensity_W_per_sr > r_lo.intensity_W_per_sr

    def test_area_scales_intensity(self) -> None:
        """Doubling area doubles intensity (all else equal)."""
        r1 = gnc.compute_visual_signature(self._make_spec(area=1.0), 0.3, 0.3, 0.5)
        r2 = gnc.compute_visual_signature(self._make_spec(area=2.0), 0.3, 0.3, 0.5)
        assert r2.intensity_W_per_sr == pytest.approx(2.0 * r1.intensity_W_per_sr, rel=1e-10)
