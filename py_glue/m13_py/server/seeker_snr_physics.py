"""J-R11.2.3 — Physics-based SNR computation for seeker models.

Integrates all R11.x primitives into a single ``compute_snr_from_physics``
function that replaces the hard-coded ``nominal_snr_db`` constant in
``SeekerModel::measure`` when physics specs are provided.

Three seeker modes:

* **IR**       — ``compute_ir_signature`` → MWIR band intensity
* **Optical**  — ``compute_visual_signature`` → Visible band intensity
* **RFActive** — ``compute_rcs`` + radar range equation

Signal flow::

    signal_power = transmittance · target_intensity / range²
    noise_power  = sqrt(detector_noise² + clutter_noise²)
    SNR_dB       = 10 · log10(signal / noise)

Atmospheric transmittance and background clutter are computed Python-side
(mirroring the C++ Beer–Lambert / Schmieder models from R11.2.1 / R11.2.2)
because the pybind bindings for those two are not yet wired.  Once the
bindings land, swap the Python helpers for the C++ calls (zero API change).

Backward compatibility: if no physics specs are provided the caller falls
back to the legacy ``nominal_snr_db`` constant — existing tests and wizard
flows are unaffected.

@req SR-DSN-SNRPHY-001 SR-DSN-SNRPHY-002 SR-DSN-SNRPHY-003
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Optional

import m13_py

gnc = m13_py.gnc


# ---------------------------------------------------------------------------
# Specs — caller-supplied physics configuration
# ---------------------------------------------------------------------------
@dataclass
class IRTargetSpec:
    """Target IR signature parameters (maps to C++ IRSignatureSpec)."""
    surface_temperature_K: float = 600.0
    emissivity: float = 0.85
    projected_area_m2: float = 0.5
    cosine_exponent: float = 1.0
    plume_temperature_K: float = 0.0
    plume_emissivity: float = 0.0
    plume_area_m2: float = 0.0
    plume_view_factor: float = 1.0


@dataclass
class VisualTargetSpec:
    """Target visible-band signature parameters."""
    albedo: float = 0.3
    specular_fraction: float = 0.05
    silhouette_area_m2: float = 0.5
    cosine_exponent: float = 1.0
    solar_irradiance_W_per_m2: float = 633.0


@dataclass
class RFTargetSpec:
    """Target radar cross-section parameters."""
    rcs_m2: float = 1.0
    stealth_factor: float = 1.0
    transmit_power_W: float = 1000.0
    antenna_gain: float = 100.0
    wavelength_m: float = 0.03


@dataclass
class AtmosphereSpec:
    """Atmospheric propagation state (mirrors C++ AtmosphereState)."""
    visibility_km: float = 20.0
    humidity_fraction: float = 0.5
    altitude_m: float = 0.0
    temperature_C: float = 15.0
    rain_rate_mm_per_h: float = 0.0
    cloud_cover_fraction: float = 0.0


@dataclass
class ClutterSpec:
    """Scene background specification (mirrors C++ ClutterSpec)."""
    background_temperature_K: float = 290.0
    background_emissivity: float = 0.95
    background_albedo: float = 0.15
    texture_std_dev_relative: float = 0.10
    solar_irradiance_W_per_m2: float = 633.0


@dataclass
class DetectorSpec:
    """Seeker detector noise floor specification."""
    read_noise_e_rms: float = 10.0
    dark_current_rate_e_per_s: float = 100.0
    integration_time_s: float = 0.01
    pixel_solid_angle_sr: float = 1e-6
    aperture_diameter_m: float = 0.05
    operating_temperature_C: float = 20.0


@dataclass
class SeekerPhysicsConfig:
    """Complete physics configuration for SNR computation.

    When ``None``, the legacy ``nominal_snr_db`` fallback is used.
    """
    ir_target: Optional[IRTargetSpec] = None
    visual_target: Optional[VisualTargetSpec] = None
    rf_target: Optional[RFTargetSpec] = None
    atmosphere: Optional[AtmosphereSpec] = None
    clutter: Optional[ClutterSpec] = None
    detector: Optional[DetectorSpec] = None


# ---------------------------------------------------------------------------
# Band extinction baselines (1/km) — MODTRAN band averages, sea level,
# 50% RH (Kneizys 1996 Table 4.2).  Mirrors
# ``atmospheric_transmittance.hpp::baseline_extinction_per_km``.
# ---------------------------------------------------------------------------
_BASELINE_EXTINCTION_PER_KM = {
    "Visible": 0.10,
    "NIR":     0.05,
    "SWIR":    0.08,
    "MWIR":    0.04,
    "LWIR":    0.03,
}


_DEFAULT_VIS_KM = 20.0
_DEFAULT_HUMIDITY = 0.5


def _weather_modifier_per_km(
    band: str, atmos: AtmosphereSpec
) -> float:
    """Additional extinction from weather *beyond baseline clear-day*.

    Mirrors C++ ``weather_modifier_per_km``.  The baseline extinction
    already captures standard clear-day conditions (20 km visibility,
    50 % humidity); the modifier adds only the *excess* from degraded
    conditions.
    """
    vis_km = max(atmos.visibility_km, 0.01)
    baseline_vis = _DEFAULT_VIS_KM

    band_scale = {
        "Visible": 1.0, "NIR": 0.7, "SWIR": 0.5,
        "MWIR": 0.3, "LWIR": 0.2,
    }
    bs = band_scale.get(band, 0.3)
    delta_kosch = max(3.91 / vis_km - 3.91 / baseline_vis, 0.0)
    modifier = delta_kosch * bs

    humidity_scale = {"Visible": 0.1, "NIR": 0.15, "SWIR": 0.4,
                      "MWIR": 0.2, "LWIR": 0.1}
    delta_hum = max(atmos.humidity_fraction - _DEFAULT_HUMIDITY, 0.0)
    modifier += delta_hum * humidity_scale.get(band, 0.1)

    modifier += atmos.cloud_cover_fraction * 0.5

    rain_db_per_km = atmos.rain_rate_mm_per_h * 0.5
    modifier += rain_db_per_km / 4.343

    return modifier


def compute_transmittance(
    range_m: float,
    band: str,
    atmos: AtmosphereSpec,
) -> float:
    """Beer–Lambert transmittance τ ∈ [0, 1] for a slant path.

    Mirrors ``atmospheric_transmittance.hpp::compute_transmittance`` with
    the simplification of horizontal path (zenith = 0).
    """
    if range_m <= 0.0:
        return 1.0

    range_km = min(range_m, 1e7) / 1000.0
    alpha = _BASELINE_EXTINCTION_PER_KM.get(band, 0.04)
    alpha += _weather_modifier_per_km(band, atmos)
    alpha *= math.exp(-atmos.altitude_m / 8000.0)

    optical_depth = alpha * range_km
    tau = math.exp(-optical_depth)
    return max(min(tau, 1.0), 0.0)


def compute_background_noise(
    band: str,
    clutter: ClutterSpec,
    pixel_solid_angle_sr: float,
    sun_zenith_rad: float,
) -> float:
    """Background clutter noise power (W/sr) per pixel.

    Mirrors ``background_clutter.hpp::compute_clutter`` — mean radiance
    × texture σ × pixel solid angle.
    """
    if band in ("Visible", "NIR"):
        cos_sun = max(math.cos(sun_zenith_rad), 0.0)
        mean_radiance = (
            clutter.background_albedo
            * clutter.solar_irradiance_W_per_m2
            * cos_sun / math.pi
        )
    else:
        BOLTZMANN = 1.380649e-23
        PLANCK_H = 6.62607015e-34
        LIGHT_C = 2.99792458e8

        band_ranges = {
            "SWIR": (1.4e-6, 3.0e-6),
            "MWIR": (3.0e-6, 5.0e-6),
            "LWIR": (8.0e-6, 12.0e-6),
        }
        lmin, lmax = band_ranges.get(band, (3.0e-6, 5.0e-6))
        T = clutter.background_temperature_K
        if T <= 0:
            return 0.0
        n_samples = 128
        dl = (lmax - lmin) / n_samples
        integral = 0.0
        for i in range(n_samples + 1):
            lam = lmin + i * dl
            x = PLANCK_H * LIGHT_C / (lam * BOLTZMANN * T)
            if x > 500:
                continue
            b = (2.0 * PLANCK_H * LIGHT_C * LIGHT_C / (lam**5)) / (math.exp(x) - 1.0)
            w = 0.5 if (i == 0 or i == n_samples) else 1.0
            integral += w * b * dl
        mean_radiance = clutter.background_emissivity * integral

    clutter_sigma = mean_radiance * clutter.texture_std_dev_relative
    return clutter_sigma * pixel_solid_angle_sr


# ---------------------------------------------------------------------------
# Core SNR computation
# ---------------------------------------------------------------------------

_BAND_LAMBDA_CENTER = {
    "Visible": 0.55e-6, "NIR": 1.0e-6, "SWIR": 2.0e-6,
    "MWIR": 4.0e-6, "LWIR": 10.0e-6,
}
_ASSUMED_QE = 0.7
_ASSUMED_PIXEL_AREA_M2 = 2.25e-10  # (15 µm)²
_BOLTZMANN_K = 1.380649e-23


def _compute_ir_signal(
    ir_spec: IRTargetSpec,
    view_angle_rad: float,
    range_m: float,
    transmittance: float,
) -> float:
    """Signal irradiance [W/m²] at the aperture plane from an IR target."""
    cpp_spec = gnc.IRSignatureSpec()
    cpp_spec.surface_temperature_K = ir_spec.surface_temperature_K
    cpp_spec.emissivity = ir_spec.emissivity
    cpp_spec.projected_area_m2 = ir_spec.projected_area_m2
    cpp_spec.band = gnc.SpectralBand.MWIR
    cpp_spec.cosine_exponent = ir_spec.cosine_exponent
    cpp_spec.plume_temperature_K = ir_spec.plume_temperature_K
    cpp_spec.plume_emissivity = ir_spec.plume_emissivity
    cpp_spec.plume_area_m2 = ir_spec.plume_area_m2
    cpp_spec.plume_view_factor = ir_spec.plume_view_factor

    result = gnc.compute_ir_signature(cpp_spec, view_angle_rad)
    intensity = result.intensity_total_W_per_sr

    if range_m <= 0:
        return 0.0
    return transmittance * intensity / (range_m * range_m)


def _compute_visual_signal(
    vis_spec: VisualTargetSpec,
    view_angle_rad: float,
    sun_zenith_rad: float,
    range_m: float,
    transmittance: float,
) -> float:
    """Signal irradiance [W/m²] at the aperture from a sunlit target."""
    cpp_spec = gnc.VisualSignatureSpec()
    cpp_spec.albedo = vis_spec.albedo
    cpp_spec.specular_fraction = vis_spec.specular_fraction
    cpp_spec.silhouette_area_m2 = vis_spec.silhouette_area_m2
    cpp_spec.cosine_exponent = vis_spec.cosine_exponent
    cpp_spec.solar_irradiance_W_per_m2 = vis_spec.solar_irradiance_W_per_m2

    sun_to_observer = 0.0
    result = gnc.compute_visual_signature(
        cpp_spec, sun_zenith_rad, view_angle_rad, sun_to_observer,
    )
    intensity = result.intensity_W_per_sr

    if range_m <= 0:
        return 0.0
    return transmittance * intensity / (range_m * range_m)


def _compute_rf_signal(
    rf_spec: RFTargetSpec,
    range_m: float,
) -> float:
    """Ideal free-space received power [W] via the monostatic radar equation.

    P_r = (P_t · G² · λ² · σ) / ((4π)³ · R⁴)

    No atmospheric-loss term is applied here: ``compute_transmittance`` is an
    optical/IR Beer–Lambert model and cannot represent RF propagation. A
    frequency-specific, cited RF loss model must be introduced explicitly
    before atmospheric attenuation is added to this equation.
    """
    if range_m <= 0:
        return 0.0

    sigma = rf_spec.rcs_m2 * rf_spec.stealth_factor
    numerator = (
        rf_spec.transmit_power_W
        * rf_spec.antenna_gain ** 2
        * rf_spec.wavelength_m ** 2
        * sigma
    )
    denominator = (4.0 * math.pi) ** 3 * range_m ** 4

    return numerator / denominator


def _rf_thermal_noise(bandwidth_hz: float = 1e6,
                      system_temp_K: float = 500.0) -> float:
    """Receiver thermal noise floor [W] = k·T·B."""
    return _BOLTZMANN_K * system_temp_K * bandwidth_hz


def _detector_nei(detector: DetectorSpec, band: str) -> float:
    """Noise Equivalent Irradiance [W/m²] for the detector.

    Converts read + dark noise electrons into an equivalent irradiance
    at the aperture using photon energy and detector parameters.
    """
    lam = _BAND_LAMBDA_CENTER.get(band, 4.0e-6)
    E_photon = 6.62607015e-34 * 2.99792458e8 / lam

    dark_e = detector.dark_current_rate_e_per_s * max(detector.integration_time_s, 1e-6)
    noise_e = math.sqrt(detector.read_noise_e_rms ** 2 + dark_e)

    t_int = max(detector.integration_time_s, 1e-6)
    nei = noise_e * E_photon / (_ASSUMED_QE * _ASSUMED_PIXEL_AREA_M2 * t_int)
    return nei


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def compute_snr_from_physics(
    seeker_kind: str,
    range_m: float,
    view_angle_rad: float = 0.0,
    sun_zenith_rad: float = 0.5,
    *,
    ir_target: Optional[IRTargetSpec] = None,
    visual_target: Optional[VisualTargetSpec] = None,
    rf_target: Optional[RFTargetSpec] = None,
    atmosphere: Optional[AtmosphereSpec] = None,
    clutter: Optional[ClutterSpec] = None,
    detector: Optional[DetectorSpec] = None,
    nominal_snr_db: Optional[float] = None,
) -> float:
    """Compute physics-based SNR in dB for a given seeker mode.

    Parameters
    ----------
    seeker_kind : str
        ``"IR"``, ``"Optical"``, or ``"RFActive"``.
    range_m : float
        Slant range to target (metres).
    view_angle_rad : float
        Aspect angle from target surface normal.
    sun_zenith_rad : float
        Solar zenith angle (rad); 0 = overhead, π/2 = horizon.
    ir_target, visual_target, rf_target : spec or None
        Target signature spec for the selected mode.
    atmosphere : AtmosphereSpec or None
        Atmospheric propagation state.
    clutter : ClutterSpec or None
        Scene background spec.
    detector : DetectorSpec or None
        Detector noise floor spec.
    nominal_snr_db : float or None
        Legacy fallback — returned when no physics specs are provided.

    Returns
    -------
    float
        SNR in dB.  Falls back to ``nominal_snr_db`` when the physics
        specs required for the selected mode are absent.
    """
    atmos = atmosphere or AtmosphereSpec()
    det = detector or DetectorSpec()
    clut = clutter or ClutterSpec()

    if seeker_kind == "IR":
        if ir_target is None:
            if nominal_snr_db is not None:
                return nominal_snr_db
            return 20.0
        band = "MWIR"
        tau = compute_transmittance(range_m, band, atmos)
        signal = _compute_ir_signal(
            ir_target, view_angle_rad, range_m, tau,
        )
        bg_noise = compute_background_noise(
            band, clut, det.pixel_solid_angle_sr, sun_zenith_rad,
        )
        det_noise = _detector_nei(det, band)
        total_noise = math.sqrt(bg_noise ** 2 + det_noise ** 2)

    elif seeker_kind == "Optical":
        if visual_target is None:
            if nominal_snr_db is not None:
                return nominal_snr_db
            return 20.0
        band = "Visible"
        tau = compute_transmittance(range_m, band, atmos)
        signal = _compute_visual_signal(
            visual_target, view_angle_rad, sun_zenith_rad,
            range_m, tau,
        )
        bg_noise = compute_background_noise(
            band, clut, det.pixel_solid_angle_sr, sun_zenith_rad,
        )
        det_noise = _detector_nei(det, band)
        total_noise = math.sqrt(bg_noise ** 2 + det_noise ** 2)

    elif seeker_kind == "RFActive":
        if rf_target is None:
            if nominal_snr_db is not None:
                return nominal_snr_db
            return 20.0
        signal = _compute_rf_signal(rf_target, range_m)
        total_noise = _rf_thermal_noise()

    else:
        if nominal_snr_db is not None:
            return nominal_snr_db
        return 20.0

    if total_noise <= 0.0 or signal <= 0.0:
        return -math.inf if signal <= 0.0 else 100.0

    snr_linear = signal / total_noise
    return 10.0 * math.log10(snr_linear)


def build_seeker_physics_config(
    yaml_dict: dict,
) -> Optional[SeekerPhysicsConfig]:
    """Construct a ``SeekerPhysicsConfig`` from a rocket hardware.yaml
    or seeker config dictionary.

    Returns ``None`` if the dictionary has no ``seeker_physics`` key,
    preserving backward compatibility with rockets that lack physics
    configuration.
    """
    phys = yaml_dict.get("seeker_physics")
    if phys is None:
        return None

    config = SeekerPhysicsConfig()

    if "ir_target" in phys:
        d = phys["ir_target"]
        config.ir_target = IRTargetSpec(
            surface_temperature_K=d.get("surface_temperature_K", 600.0),
            emissivity=d.get("emissivity", 0.85),
            projected_area_m2=d.get("projected_area_m2", 0.5),
            cosine_exponent=d.get("cosine_exponent", 1.0),
            plume_temperature_K=d.get("plume_temperature_K", 0.0),
            plume_emissivity=d.get("plume_emissivity", 0.0),
            plume_area_m2=d.get("plume_area_m2", 0.0),
            plume_view_factor=d.get("plume_view_factor", 1.0),
        )

    if "visual_target" in phys:
        d = phys["visual_target"]
        config.visual_target = VisualTargetSpec(
            albedo=d.get("albedo", 0.3),
            specular_fraction=d.get("specular_fraction", 0.05),
            silhouette_area_m2=d.get("silhouette_area_m2", 0.5),
            cosine_exponent=d.get("cosine_exponent", 1.0),
            solar_irradiance_W_per_m2=d.get("solar_irradiance_W_per_m2", 633.0),
        )

    if "rf_target" in phys:
        d = phys["rf_target"]
        config.rf_target = RFTargetSpec(
            rcs_m2=d.get("rcs_m2", 1.0),
            stealth_factor=d.get("stealth_factor", 1.0),
            transmit_power_W=d.get("transmit_power_W", 1000.0),
            antenna_gain=d.get("antenna_gain", 100.0),
            wavelength_m=d.get("wavelength_m", 0.03),
        )

    if "atmosphere" in phys:
        d = phys["atmosphere"]
        config.atmosphere = AtmosphereSpec(
            visibility_km=d.get("visibility_km", 20.0),
            humidity_fraction=d.get("humidity_fraction", 0.5),
            altitude_m=d.get("altitude_m", 0.0),
            temperature_C=d.get("temperature_C", 15.0),
            rain_rate_mm_per_h=d.get("rain_rate_mm_per_h", 0.0),
            cloud_cover_fraction=d.get("cloud_cover_fraction", 0.0),
        )

    if "clutter" in phys:
        d = phys["clutter"]
        config.clutter = ClutterSpec(
            background_temperature_K=d.get("background_temperature_K", 290.0),
            background_emissivity=d.get("background_emissivity", 0.95),
            background_albedo=d.get("background_albedo", 0.15),
            texture_std_dev_relative=d.get("texture_std_dev_relative", 0.10),
            solar_irradiance_W_per_m2=d.get("solar_irradiance_W_per_m2", 633.0),
        )

    if "detector" in phys:
        d = phys["detector"]
        config.detector = DetectorSpec(
            read_noise_e_rms=d.get("read_noise_e_rms", 10.0),
            dark_current_rate_e_per_s=d.get("dark_current_rate_e_per_s", 100.0),
            integration_time_s=d.get("integration_time_s", 0.01),
            pixel_solid_angle_sr=d.get("pixel_solid_angle_sr", 1e-6),
            aperture_diameter_m=d.get("aperture_diameter_m", 0.05),
            operating_temperature_C=d.get("operating_temperature_C", 20.0),
        )

    return config
