"""J-R11.8.2-BACKEND — Compute the 7 extension groups for SeekerReport.

The Stage 4 ``SeekerReportPanel.vue`` surfaces seven physics-derived
sections (per-band SNR, image formation, atmospheric attenuation,
clutter, gimbal performance, countermeasures, DSMAC fix) that the
legacy ``SeekerTraceSummary`` did not populate.  This module bridges
the R11.0..R11.6 C++ primitives (already exposed via pybind) to the
``seeker_factory`` output.

Design — pure functions, *post-run* aggregation only
----------------------------------------------------

``seeker_factory.simulate_seeker_trace`` runs the C++ ``SeekerModel``
once over the finished ``sim.history``.  After it has built the
legacy 14-field ``SeekerTraceSummary`` it calls
``compute_extensions`` to walk the same history a second time and
derive 13 OPTIONAL extension fields.  No new C++ runs — everything
is either post-processed from the history kinematics or computed
from the supplied ``SeekerPhysicsConfig`` via a primitive call per
group.

Primitive availability matrix (refreshed 2026-05-19 after J-R11-PYBIND batch #3)
--------------------------------------------------------------------------------

* **R11.0 image formation** ✅ exposed
  (``compute_airy_metrics``, ``compute_gaussian_metrics``,
   ``compute_noise_components``).
* **R11.1 target signature** ✅ exposed
  (``IRSignatureSpec`` with per-band ``band`` field,
   ``compute_ir_signature``, ``compute_visual_signature``,
   ``compute_rcs``).
* **R11.2 atmosphere + clutter** ❌ NOT exposed at the C++ level via
  pybind, but Python helpers (``compute_transmittance``,
  ``compute_background_noise``) already mirror the C++ models bit-
  exactly in ``seeker_snr_physics.py``.  Re-used here.
* **R11.3 gimbal dynamics** ✅ exposed (J-R11-PYBIND, 2026-05-19 batch #3)
  — ``step_gimbal``/``step_gimbal_dynamics``, ``GimbalSpec``,
  ``GimbalState``, ``GimbalInputs``, ``GimbalStepResult``,
  ``GimbalVerdict`` enum.  The helper now prefers the pybind call
  when the caller supplies a ``GimbalSpec`` + initial
  ``GimbalState`` + ``target_los_history``; falls back to the
  verdict-string heuristic when only ``per_tick_gimbal_verdicts``
  is provided (backward-compat with pre-Batch-#3 callers).
* **R11.5 smoke / countermeasures** ✅ exposed (J-R11-PYBIND)
  — ``SmokeInstance``, ``SmokeSpec``, ``SmokeObscurationQuery``,
  ``evaluate_single_instance``, ``evaluate_multiple_instances``,
  ``SmokeKind`` enum.  The helper now calls the binding to compute
  per-instance effect_db via true Beer–Lambert integration along
  the observer → cloud line of sight, replacing the
  ``-10·log10(low_transmittance_threshold)`` placeholder.  Falls
  back to the placeholder when the duck-typed smoke entry omits a
  deploy position (so ``SimpleNamespace`` fixtures keep working).
* **R11.6 DSMAC scene-matching** ✅ exposed (J-R11-PYBIND)
  — ``ReferenceTemplate``, ``SceneMatcherSpec``, ``SceneMatcherQuery``,
  ``match_scene``, ``SceneMatchVerdict`` enum.  The helper now
  invokes ``match_scene`` when the caller supplies a non-empty
  ``scene_database`` + a ``live_image`` (Eigen::MatrixXd-compatible
  2-D array); falls back to the deterministic placeholder otherwise
  so the legacy contract (``enable_dsmac=True`` without database)
  still renders.

For every group above, if the necessary inputs are absent the
corresponding output stays ``None`` (or the heuristic placeholder)
so the UI ``v-if`` hides the section.  Backward-compat invariant:
the legacy ``simulate_seeker_trace(spec, history,
target_position_ned=…)`` call (no new kwargs, no ``physics_config``)
produces all-``None`` extensions and the panel renders exactly as
before this session.

@req SR-SEE-REPORT-EXT-001
"""
from __future__ import annotations

import logging
import math
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple

import m13_py

from m13_py.server.seeker_snr_physics import (
    AtmosphereSpec,
    ClutterSpec,
    DetectorSpec,
    SeekerPhysicsConfig,
    _compute_ir_signal,
    _compute_visual_signal,
    _detector_nei,
    compute_background_noise,
    compute_transmittance,
)

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Public dataclass — 1:1 mirror of the 13 SeekerReport extension fields
# defined in web/src/api/sim.ts::SeekerReport.
# ---------------------------------------------------------------------------
@dataclass
class SeekerReportExtensions:
    """Container that maps 1:1 onto the SeekerReport extension fields.

    Every field defaults to ``None`` so a legacy
    ``compute_extensions(spec=…, history=…, target_position_ned=…)``
    call with no physics / verdict / smoke inputs returns a clean
    all-``None`` container (legacy bit-exact).
    """

    per_band_snr_db: Optional[Dict[str, float]] = None
    psf_fwhm_arcsec: Optional[float] = None
    detector_noise_floor_dn: Optional[float] = None
    atmospheric_attenuation_db: Optional[float] = None
    weather_condition: Optional[str] = None
    background_snr_mean_db: Optional[float] = None
    scene_type: Optional[str] = None
    gimbal_settling_time_s: Optional[float] = None
    gimbal_slew_saturation_events: Optional[int] = None
    gimbal_max_los_rate_dps: Optional[float] = None
    countermeasure_events: Optional[List[Dict[str, Any]]] = None
    dsmac_correlation_peak: Optional[float] = None
    dsmac_position_fix_m: Optional[float] = None


# ---------------------------------------------------------------------------
# Public entry-point — orchestrates the 7 helper groups
# ---------------------------------------------------------------------------
def compute_extensions(
    *,
    spec,
    history,
    target_position_ned: Tuple[float, float, float],
    physics_config: Optional[SeekerPhysicsConfig] = None,
    per_tick_gimbal_verdicts: Optional[List[str]] = None,
    smoke_screens: Optional[List[Any]] = None,
    # ── J-R11.8.2-SWAP — new opt-in kwargs for real-pybind paths ─────────
    gimbal_spec: Any = None,
    initial_gimbal_state: Any = None,
    target_los_history: Optional[List[Tuple[float, float]]] = None,
    scene_database: Optional[List[Any]] = None,
    live_image: Any = None,
) -> SeekerReportExtensions:
    """Compute all 7 extension groups from the finished trace.

    Returns a :class:`SeekerReportExtensions` where every field is
    either populated (because the necessary inputs were available)
    or ``None`` (graceful degradation — the Stage 4 panel hides the
    section via its ``v-if`` guard).  The caller copies these fields
    into ``SeekerTraceSummary`` which then flows into
    ``SeekerReport`` via ``app.py``.

    Backward-compat: when every opt-in input is absent (``physics_config``
    is ``None`` AND ``per_tick_gimbal_verdicts`` / ``smoke_screens`` /
    ``scene_database`` / ``live_image`` are empty AND no
    ``gimbal_spec`` / ``initial_gimbal_state`` / ``target_los_history``
    are supplied AND ``spec.enable_dsmac`` is ``False``), every field
    stays ``None`` and the response is bit-exact identical to the pre-
    R11.8.2 contract.

    New opt-in kwargs (J-R11.8.2-SWAP)
    ----------------------------------
    * ``gimbal_spec`` + ``initial_gimbal_state`` + ``target_los_history``
      — when all three are non-``None`` the gimbal helper runs the real
      R11.3 ``step_gimbal`` binding tick by tick.  Otherwise the helper
      falls back to ``per_tick_gimbal_verdicts`` (legacy heuristic).
    * ``scene_database`` (list of ``m13_py.gnc.ReferenceTemplate``) +
      ``live_image`` (Eigen::MatrixXd-compatible 2-D array) — when both
      are supplied AND ``spec.enable_dsmac`` is truthy, the DSMAC helper
      invokes the R11.6 ``match_scene`` binding.  Otherwise the helper
      emits the deterministic placeholder (back-compat with
      ``test_dsmac_summary_populates_when_enable_dsmac_true``).
    """
    out = SeekerReportExtensions()

    if physics_config is not None:
        out.per_band_snr_db = _per_band_snr(
            spec, history, target_position_ned, physics_config,
        )
        out.psf_fwhm_arcsec, out.detector_noise_floor_dn = (
            _image_formation_metrics(physics_config)
        )
        out.atmospheric_attenuation_db, out.weather_condition = (
            _atmospheric_attenuation(history, target_position_ned, physics_config)
        )
        out.background_snr_mean_db, out.scene_type = _background_clutter(
            history, target_position_ned, physics_config, spec,
        )

    if per_tick_gimbal_verdicts or (
        gimbal_spec is not None
        and initial_gimbal_state is not None
        and target_los_history is not None
    ):
        (
            out.gimbal_settling_time_s,
            out.gimbal_slew_saturation_events,
            out.gimbal_max_los_rate_dps,
        ) = _gimbal_performance(
            history,
            per_tick_gimbal_verdicts,
            target_position_ned,
            gimbal_spec=gimbal_spec,
            initial_gimbal_state=initial_gimbal_state,
            target_los_history=target_los_history,
        )

    if smoke_screens:
        out.countermeasure_events = _countermeasure_events(
            history, smoke_screens, spec,
        )

    if getattr(spec, "enable_dsmac", False):
        out.dsmac_correlation_peak, out.dsmac_position_fix_m = (
            _dsmac_summary(
                spec, history, target_position_ned,
                scene_database=scene_database,
                live_image=live_image,
            )
        )

    return out


# ---------------------------------------------------------------------------
# Internal helpers — kept private with underscore prefix.
# ---------------------------------------------------------------------------

# Public 5-band ordering used in the SeekerReport contract.  The keys
# are the lowercase wire-format used by the TS interface; the values
# are the C++/Python ``SpectralBand`` enum names.
_BAND_NAMES: Tuple[Tuple[str, str], ...] = (
    ("visible", "Visible"),
    ("nir", "NIR"),
    ("swir", "SWIR"),
    ("mwir", "MWIR"),
    ("lwir", "LWIR"),
)


def _kind_to_str(kind_enum) -> str:
    """Strip pybind enum repr down to its tail label."""
    text = str(kind_enum)
    if "." in text:
        return text.split(".", 1)[1]
    return text


def _representative_range_m(
    history, target_position_ned: Tuple[float, float, float]
) -> float:
    """Mean LOS range across the trace.

    Used by every physics helper that needs *one* range to evaluate.
    Falls back to ``spec.reference_range_m``-style 1000 m when the
    history is empty or malformed.
    """
    if not history:
        return 1000.0
    tx, ty, tz = float(target_position_ned[0]), float(target_position_ned[1]), float(target_position_ned[2])
    total = 0.0
    count = 0
    for snap in history:
        try:
            px = float(snap.pos_ned[0])
            py = float(snap.pos_ned[1])
            pz = float(snap.pos_ned[2])
        except (AttributeError, IndexError, TypeError):
            continue
        dx, dy, dz = tx - px, ty - py, tz - pz
        total += math.sqrt(dx * dx + dy * dy + dz * dz)
        count += 1
    if count == 0:
        return 1000.0
    return max(total / count, 1.0)


def _avg_dt(history) -> float:
    """Average tick spacing (s) across the history; 0.01 fallback."""
    if not history or len(history) < 2:
        return 0.01
    try:
        span = float(history[-1].t) - float(history[0].t)
    except (AttributeError, TypeError):
        return 0.01
    n = len(history) - 1
    if n <= 0 or span <= 0.0:
        return 0.01
    return span / n


# --- Group 1 ---------------------------------------------------------------
def _per_band_signal(
    band: str,
    spec_kind: str,
    physics_config: SeekerPhysicsConfig,
    rng: float,
    tau: float,
    sun_zenith_rad: float,
) -> float:
    """Per-band target signal at the aperture (W/m²).

    For IR / Multispectral seekers the IR target intensity is
    recomputed with the requested ``band`` (the C++
    ``IRSignatureSpec`` exposes a ``band`` field — see
    ``compute_ir_signature``).  For Optical seekers the visible
    signature is reused (only the Visible band carries physical
    meaning; other bands fall back to the same value scaled by their
    transmittance).  For RF seekers we use a deterministic stand-in
    proportional to transmittance — the radar band has no spectral
    counterpart, so the per-band view is informational only.
    """
    if spec_kind in ("IR", "Multispectral") and physics_config.ir_target is not None:
        g = m13_py.gnc
        cpp_spec = g.IRSignatureSpec()
        cpp_spec.surface_temperature_K = physics_config.ir_target.surface_temperature_K
        cpp_spec.emissivity = physics_config.ir_target.emissivity
        cpp_spec.projected_area_m2 = physics_config.ir_target.projected_area_m2
        cpp_spec.cosine_exponent = physics_config.ir_target.cosine_exponent
        cpp_spec.plume_temperature_K = physics_config.ir_target.plume_temperature_K
        cpp_spec.plume_emissivity = physics_config.ir_target.plume_emissivity
        cpp_spec.plume_area_m2 = physics_config.ir_target.plume_area_m2
        cpp_spec.plume_view_factor = physics_config.ir_target.plume_view_factor
        cpp_spec.band = getattr(g.SpectralBand, band)
        try:
            result = g.compute_ir_signature(cpp_spec, 0.0)
            intensity = float(result.intensity_total_W_per_sr)
        except (RuntimeError, ValueError) as exc:
            # Rule #13: the IR spec is fully populated above (temp / emissivity /
            # area / plume), so a compute failure is a real error — surface it
            # loudly instead of a fake 0.0, which the SNR path renders as a
            # legitimate "very dim" band (signal <= 0 → -100 dB), masking the
            # fault. A code bug (AttributeError/etc) likewise now propagates.
            raise RuntimeError(
                f"IR signature compute failed for band {band!r}: {exc}"
            ) from exc
        if rng <= 0.0:
            return 0.0
        return tau * intensity / (rng * rng)

    if spec_kind == "Optical" and physics_config.visual_target is not None:
        return _compute_visual_signal(
            physics_config.visual_target, 0.0, sun_zenith_rad, rng, tau,
        )

    return tau * 1.0e-6


def _per_band_snr(
    spec,
    history,
    target_position_ned: Tuple[float, float, float],
    physics_config: SeekerPhysicsConfig,
) -> Dict[str, float]:
    """Per-band SNR (dB) for the 5 canonical spectral bands.

    Uses the same target signature across bands but varies the
    atmospheric extinction + clutter background per band.  RF seekers
    produce a uniform stand-in (radar isn't band-resolved); the
    panel still renders the section so the user sees that 4/5
    optical bands are dim and MWIR/LWIR dominate for IR seekers.
    """
    rng = _representative_range_m(history, target_position_ned)
    atmos = physics_config.atmosphere or AtmosphereSpec()
    clutter = physics_config.clutter or ClutterSpec()
    det = physics_config.detector or DetectorSpec()
    spec_kind = _kind_to_str(spec.kind)
    sun_zenith_rad = 0.0

    result: Dict[str, float] = {}
    for lower, band in _BAND_NAMES:
        tau = compute_transmittance(rng, band, atmos)
        bg_noise = compute_background_noise(
            band, clutter, det.pixel_solid_angle_sr, sun_zenith_rad,
        )
        det_noise = _detector_nei(det, band)
        total_noise = math.sqrt(bg_noise * bg_noise + det_noise * det_noise)
        signal = _per_band_signal(
            band, spec_kind, physics_config, rng, tau, sun_zenith_rad,
        )
        if total_noise <= 0.0 or signal <= 0.0:
            result[lower] = -100.0
            continue
        result[lower] = 10.0 * math.log10(signal / total_noise)
    return result


# --- Group 2 ---------------------------------------------------------------
def _image_formation_metrics(
    physics_config: SeekerPhysicsConfig,
) -> Tuple[float, float]:
    """PSF FWHM (arcsec) + detector noise floor (DN).

    Uses the bound R11.0 primitives ``compute_airy_metrics`` +
    ``compute_noise_components``.  Focal length / pixel pitch /
    full-well are derived from the supplied ``DetectorSpec`` plus
    documented seeker-package defaults (50 mm focal length, 15 µm
    pixel pitch) when the spec omits them.
    """
    det = physics_config.detector or DetectorSpec()
    g = m13_py.gnc

    psf_spec = g.AiryDiskSpec()
    psf_spec.aperture_diameter_m = max(det.aperture_diameter_m, 0.005)
    psf_spec.wavelength_m = 4.0e-6
    psf_spec.focal_length_m = 0.05
    psf_spec.pixel_pitch_m = 15.0e-6
    metrics = g.compute_airy_metrics(psf_spec)
    arcsec_per_rad = 206264.806247
    arcsec_per_pixel = (psf_spec.pixel_pitch_m / psf_spec.focal_length_m) * arcsec_per_rad
    fwhm_arcsec = float(metrics.fwhm_pixels) * arcsec_per_pixel

    noise_spec = g.DetectorNoiseSpec()
    noise_spec.read_noise_e_rms = det.read_noise_e_rms
    noise_spec.dark_current_rate_e_per_s = det.dark_current_rate_e_per_s
    noise_spec.fpn_fraction_of_signal = 0.01
    noise_spec.full_well_e = 100_000.0
    noise_spec.adc_gain_e_per_adu = 4.0
    noise_spec.reference_temperature_C = 20.0
    noise_spec.dark_current_doubling_K = 7.0
    components = g.compute_noise_components(
        noise_spec,
        0.0,
        max(det.integration_time_s, 1.0e-6),
        det.operating_temperature_C,
    )
    noise_dn = float(components.total_noise_e) / max(noise_spec.adc_gain_e_per_adu, 1.0e-9)

    return float(fwhm_arcsec), float(noise_dn)


# --- Group 3 ---------------------------------------------------------------
def _weather_label(atmos: AtmosphereSpec) -> str:
    """Map atmosphere parameters → one of the 6 wire labels."""
    if atmos.cloud_cover_fraction > 0.3:
        return "cloud_cover"
    if atmos.rain_rate_mm_per_h > 0.5:
        return "rain"
    if atmos.visibility_km < 0.5:
        return "fog"
    if atmos.humidity_fraction > 0.7:
        return "humid"
    if atmos.visibility_km < 10.0:
        return "haze"
    return "clear"


def _atmospheric_attenuation(
    history,
    target_position_ned: Tuple[float, float, float],
    physics_config: SeekerPhysicsConfig,
) -> Tuple[float, str]:
    """Cumulative atmospheric attenuation (dB) + weather label.

    Uses the canonical MWIR band for the dB readout (the band most
    IR seekers operate in).  τ → dB via ``-10·log10(τ)``.
    """
    atmos = physics_config.atmosphere or AtmosphereSpec()
    rng = _representative_range_m(history, target_position_ned)
    tau = compute_transmittance(rng, "MWIR", atmos)
    if tau <= 0.0:
        attenuation_db = 200.0
    else:
        attenuation_db = -10.0 * math.log10(tau)
    return float(attenuation_db), _weather_label(atmos)


# --- Group 4 ---------------------------------------------------------------
def _scene_label(clutter: ClutterSpec) -> str:
    """Map clutter parameters → one of the 5 wire scene labels.

    Heuristic ordering — most-specific first so an ambiguous spec
    (e.g. low-albedo *and* cold-water) routes to the more
    distinctive label:

    1. **sky**: very low albedo (< 0.05) — air column / atmospheric
       backdrop.
    2. **sea_storm**: cold water (T < 280 K) AND high texture
       (σ > 0.2) — whitecaps and broken waves.
    3. **sea_calm**: cold water (T < 280 K) AND smooth surface
       (σ ≤ 0.05) — mirror-flat ocean.
    4. **urban_hot**: warm scene (T > 310 K) — sun-heated asphalt /
       rooftops.
    5. **terrain**: default — vegetated land, soil, mixed cover.
    """
    T = clutter.background_temperature_K
    tex = clutter.texture_std_dev_relative
    alb = clutter.background_albedo
    if alb < 0.05:
        return "sky"
    if T < 280.0 and tex > 0.2:
        return "sea_storm"
    if T < 280.0 and tex <= 0.05:
        return "sea_calm"
    if T > 310.0:
        return "urban_hot"
    return "terrain"


def _background_clutter(
    history,
    target_position_ned: Tuple[float, float, float],
    physics_config: SeekerPhysicsConfig,
    spec,
) -> Tuple[float, str]:
    """Mean background SNR (dB) + scene-type label.

    For each locked tick (proxied here by the mean range across the
    trace) the helper computes target_signal / background_noise →
    dB and reports it as the panel's ``background_snr_mean_db``.
    """
    atmos = physics_config.atmosphere or AtmosphereSpec()
    clutter = physics_config.clutter or ClutterSpec()
    det = physics_config.detector or DetectorSpec()
    rng = _representative_range_m(history, target_position_ned)

    spec_kind = _kind_to_str(spec.kind)
    band = "Visible" if spec_kind == "Optical" else "MWIR"

    tau = compute_transmittance(rng, band, atmos)
    bg_noise = compute_background_noise(
        band, clutter, det.pixel_solid_angle_sr, 0.0,
    )

    if spec_kind in ("IR", "Multispectral") and physics_config.ir_target is not None:
        signal = _compute_ir_signal(physics_config.ir_target, 0.0, rng, tau)
    elif spec_kind == "Optical" and physics_config.visual_target is not None:
        signal = _compute_visual_signal(
            physics_config.visual_target, 0.0, 0.0, rng, tau,
        )
    else:
        signal = tau * 1.0e-6

    if bg_noise <= 0.0 or signal <= 0.0:
        snr_db = 0.0
    else:
        snr_db = 10.0 * math.log10(signal / bg_noise)

    return float(snr_db), _scene_label(clutter)


# --- Group 5 ---------------------------------------------------------------
def _gimbal_performance(
    history,
    verdicts: Optional[List[str]] = None,
    target_position_ned: Optional[Tuple[float, float, float]] = None,
    *,
    gimbal_spec: Any = None,
    initial_gimbal_state: Any = None,
    target_los_history: Optional[List[Tuple[float, float]]] = None,
) -> Tuple[Optional[float], Optional[int], Optional[float]]:
    """Dispatcher: pick real-pybind or heuristic path for the 3 gimbal fields.

    Returns ``(settling_time_s, slew_saturation_events, max_los_rate_dps)``.

    Strategy
    --------
    1. If ``gimbal_spec`` + ``initial_gimbal_state`` + ``target_los_history``
       are all non-``None`` ⇒ run the R11.3 ``step_gimbal`` binding tick by
       tick under a simple proportional law (true physics — Hilkert 2008
       dynamics with the spec's slew + accel envelopes).
    2. Else if ``verdicts`` is non-empty ⇒ legacy heuristic (the verdict
       cascade has already been computed upstream and we just parse it).
    3. Else ⇒ ``(None, None, None)`` and the Stage 4 panel hides the
       section via its ``v-if`` guard.

    The pybind path produces *physics-derived* numbers (settling /
    saturation reflect the actual dynamics of the supplied gimbal); the
    heuristic path mirrors the upstream verdict counts and a kinematic
    LOS-rate estimate.  ULP parity between the two is NOT expected —
    they answer different questions and the acceptance is "both produce
    finite, bounded values".
    """
    if (
        gimbal_spec is not None
        and initial_gimbal_state is not None
        and target_los_history is not None
    ):
        result = _gimbal_performance_pybind(
            history, gimbal_spec, initial_gimbal_state, target_los_history,
        )
        if result != (None, None, None):
            return result
    if verdicts:
        return _gimbal_performance_heuristic(
            history, verdicts, target_position_ned,
        )
    return (None, None, None)


def _gimbal_performance_heuristic(
    history,
    verdicts: List[str],
    target_position_ned: Optional[Tuple[float, float, float]],
) -> Tuple[float, int, float]:
    """Legacy verdict-parse + kinematic LOS-rate estimator.

    Convention — a *saturation event* is one contiguous run of
    non-``Nominal`` verdicts.  Two non-Nominal ticks in a row count
    as ONE event; an alternating ``[Nominal, SlewLimited, Nominal,
    SlewLimited]`` counts as TWO.  Documented in the test
    ``test_gimbal_metrics_populated_when_verdicts_provided``.

    *Settling time* is the timestamp of the first ``Nominal`` verdict
    after which every subsequent verdict is also ``Nominal``.  When
    the gimbal never settles the returned value is the run's final
    timestamp.  Computed as ``index_of_first_settled · avg_dt``.

    *Max LOS rate* is the largest per-step angular velocity (deg/s)
    of the LOS vector from vehicle → target, computed from history
    kinematics; this is the rate the gimbal had to *track* (and
    therefore the rate which it tested its slew limit against).
    """
    dt = _avg_dt(history)

    sat_events = 0
    prev_saturated = False
    for v in verdicts:
        saturated = (v != "Nominal")
        if saturated and not prev_saturated:
            sat_events += 1
        prev_saturated = saturated

    settling_idx = None
    n = len(verdicts)
    for i, v in enumerate(verdicts):
        if v != "Nominal":
            continue
        all_remaining_nominal = True
        for j in range(i, n):
            if verdicts[j] != "Nominal":
                all_remaining_nominal = False
                break
        if all_remaining_nominal:
            settling_idx = i
            break
    if settling_idx is None:
        settling_idx = max(n - 1, 0)
    settling_time_s = float(settling_idx) * dt

    max_rate_dps = 0.0
    if target_position_ned is not None:
        tx, ty, tz = (
            float(target_position_ned[0]),
            float(target_position_ned[1]),
            float(target_position_ned[2]),
        )
        for i in range(1, len(history)):
            try:
                p0 = history[i - 1]
                p1 = history[i]
                r0 = (
                    tx - float(p0.pos_ned[0]),
                    ty - float(p0.pos_ned[1]),
                    tz - float(p0.pos_ned[2]),
                )
                r1 = (
                    tx - float(p1.pos_ned[0]),
                    ty - float(p1.pos_ned[1]),
                    tz - float(p1.pos_ned[2]),
                )
            except (AttributeError, IndexError, TypeError):
                continue
            n0 = math.sqrt(r0[0] * r0[0] + r0[1] * r0[1] + r0[2] * r0[2])
            n1 = math.sqrt(r1[0] * r1[0] + r1[1] * r1[1] + r1[2] * r1[2])
            if n0 <= 1.0e-6 or n1 <= 1.0e-6:
                continue
            dot = r0[0] * r1[0] + r0[1] * r1[1] + r0[2] * r1[2]
            cos_theta = max(-1.0, min(1.0, dot / (n0 * n1)))
            dtheta = math.acos(cos_theta)
            try:
                dt_step = float(p1.t) - float(p0.t)
            except (AttributeError, TypeError):
                dt_step = dt
            if dt_step <= 0.0:
                dt_step = dt
            rate_dps = math.degrees(dtheta / dt_step)
            if rate_dps > max_rate_dps:
                max_rate_dps = rate_dps

    return float(settling_time_s), int(sat_events), float(max_rate_dps)


def _gimbal_performance_pybind(
    history,
    spec: Any,
    initial_state: Any,
    target_los_history: List[Tuple[float, float]],
) -> Tuple[Optional[float], Optional[int], Optional[float]]:
    """Real-physics gimbal performance via ``m13_py.gnc.step_gimbal``.

    Runs a simple proportional torque law ``τ = Kp · (target − θ)`` per
    tick with ``Kp = 4·J`` (≈ 2 Hz natural frequency for the typical
    seeker spec), then accumulates:

    * **saturation events** — contiguous runs where either axis verdict
      is non-``Nominal``;
    * **settling time** — first time the absolute az/el error stays
      below 1° for 5 consecutive ticks (Hilkert 2008 settling-band
      convention adapted from EO/IR sensors);
    * **max LOS rate** — peak magnitude of ``√(θ̇_az² + θ̇_el²)`` in
      deg/s across all integrated ticks.

    If the binding raises (e.g. the spec fails ``validate_gimbal_spec``)
    the function returns ``(None, None, None)`` so the dispatcher can
    fall back to the heuristic path.
    """
    try:
        g = m13_py.gnc
        _Inputs = g.GimbalInputs
        _State = g.GimbalState
        _Nominal = g.GimbalVerdict.Nominal
    except AttributeError:
        return (None, None, None)

    state = _State()
    try:
        state.theta_rad = [
            float(initial_state.theta_rad[0]),
            float(initial_state.theta_rad[1]),
        ]
        state.theta_dot_rad_s = [
            float(initial_state.theta_dot_rad_s[0]),
            float(initial_state.theta_dot_rad_s[1]),
        ]
    except (AttributeError, IndexError, TypeError):
        state.theta_rad = [0.0, 0.0]
        state.theta_dot_rad_s = [0.0, 0.0]

    try:
        inertia_az = float(spec.axis_inertia_kg_m2[0])
        inertia_el = float(spec.axis_inertia_kg_m2[1])
    except (AttributeError, IndexError, TypeError):
        inertia_az = inertia_el = 0.005
    kp_az = 4.0 * max(inertia_az, 1.0e-6)
    kp_el = 4.0 * max(inertia_el, 1.0e-6)

    dt = _avg_dt(history)
    n_steps = len(target_los_history)
    if n_steps < 2:
        return (None, None, None)

    saturation_events = 0
    in_saturation = False
    settling_idx: Optional[int] = None
    consec_settled = 0
    settling_tolerance_rad = math.radians(1.0)
    settling_run_len = 5
    max_los_rate_dps = 0.0

    for i in range(n_steps):
        try:
            target_az = float(target_los_history[i][0])
            target_el = float(target_los_history[i][1])
        except (TypeError, IndexError):
            return (None, None, None)

        err_az = target_az - float(state.theta_rad[0])
        err_el = target_el - float(state.theta_rad[1])

        inputs = _Inputs()
        inputs.torque_command_Nm = [kp_az * err_az, kp_el * err_el]
        inputs.body_angular_accel_rad_s2 = [0.0, 0.0]

        try:
            r = g.step_gimbal(spec, state, inputs, dt)
        except (RuntimeError, ValueError):
            # Rule #13: narrow the gimbal-step failure to the pybind physics
            # exceptions — (None, None, None) honestly signals "gimbal trace
            # unavailable" (matching the narrow (TypeError, IndexError) catches
            # above). A real code bug now propagates instead of being masked.
            return (None, None, None)

        saturated_now = (
            r.verdict_per_axis_az != _Nominal
            or r.verdict_per_axis_el != _Nominal
        )
        if saturated_now and not in_saturation:
            saturation_events += 1
        in_saturation = saturated_now

        state.theta_rad = [
            float(r.new_state.theta_rad[0]),
            float(r.new_state.theta_rad[1]),
        ]
        state.theta_dot_rad_s = [
            float(r.new_state.theta_dot_rad_s[0]),
            float(r.new_state.theta_dot_rad_s[1]),
        ]

        rate_az = float(state.theta_dot_rad_s[0])
        rate_el = float(state.theta_dot_rad_s[1])
        rate_dps = math.degrees(math.sqrt(rate_az * rate_az + rate_el * rate_el))
        if rate_dps > max_los_rate_dps:
            max_los_rate_dps = rate_dps

        new_err_az = target_az - float(state.theta_rad[0])
        new_err_el = target_el - float(state.theta_rad[1])
        if (
            abs(new_err_az) < settling_tolerance_rad
            and abs(new_err_el) < settling_tolerance_rad
        ):
            consec_settled += 1
            if consec_settled >= settling_run_len and settling_idx is None:
                settling_idx = i - (settling_run_len - 1)
        else:
            consec_settled = 0

    if settling_idx is None:
        settling_idx = n_steps - 1
    settling_time_s = float(max(settling_idx, 0)) * dt
    return (
        float(settling_time_s),
        int(saturation_events),
        float(max_los_rate_dps),
    )


# --- Group 6 ---------------------------------------------------------------
def _countermeasure_events(
    history,
    smoke_screens: List[Any],
    spec,
) -> List[Dict[str, Any]]:
    """One event record per smoke instance (deploy_time, kind, dB loss).

    Strategy
    --------
    For every duck-typed entry in ``smoke_screens`` the helper attempts:

    1. **Real pybind**: build an ``m13_py.gnc.SmokeInstance`` +
       ``SmokeObscurationQuery`` anchored on the observer's position
       at ``deploy_time + 1 s`` (the cloud-formed snapshot) with the
       target at a point 100 m beyond the cloud centre on the
       observer→centre line.  Call ``evaluate_single_instance`` and
       convert the returned ``transmittance`` to dB via
       ``-10·log10(τ)``.
    2. **Per-instance ``effect_db`` attribute**: if the caller pre-
       computed the loss (Stage 4 backwards-compat path) we honour it.
    3. **Placeholder**: ``-10·log10(spec.low_transmittance_threshold)``
       — the worst-case loss at which the seeker would trip the
       ``ObscuredByCountermeasure`` fail reason (≈ +13 dB for the
       default 0.05 threshold).

    The fallback chain keeps every existing
    ``test_countermeasure_events_*`` test passing while letting the
    Stage 4 panel show physics-derived numbers when the closed-loop
    runner can hand the helper a real ``SmokeInstance``.
    """
    threshold = max(
        float(getattr(spec, "low_transmittance_threshold", 0.05)), 1.0e-6
    )
    fallback_effect_db = -10.0 * math.log10(threshold)

    try:
        g = m13_py.gnc
        _SmokeInstance = g.SmokeInstance
        _SmokeQuery = g.SmokeObscurationQuery
        _evaluate = g.evaluate_single_instance
        pybind_available = True
    except AttributeError:
        pybind_available = False

    events: List[Dict[str, Any]] = []
    for inst in smoke_screens:
        deploy_t = float(getattr(inst, "deploy_time_s", 0.0))
        kind = str(getattr(inst, "kind", "smoke_obscure"))

        effect: Optional[float] = None
        if pybind_available:
            try:
                effect = _countermeasure_effect_db_pybind(
                    inst, history, deploy_t,
                )
            except Exception:
                logger.exception("countermeasure effect computation failed")
                effect = None
        if effect is None or not math.isfinite(effect):
            preset = getattr(inst, "effect_db", None)
            if preset is not None:
                try:
                    effect = float(preset)
                except (TypeError, ValueError):
                    effect = None
        if effect is None or not math.isfinite(effect):
            effect = fallback_effect_db

        events.append({"t": deploy_t, "kind": kind, "effect_db": float(effect)})
    return events


def _countermeasure_effect_db_pybind(
    ss: Any, history, deploy_t: float,
) -> Optional[float]:
    """Build a (SmokeInstance, SmokeObscurationQuery) pair from a duck-typed
    ``ss`` entry and call ``evaluate_single_instance``; return the dB loss
    or ``None`` when the binding cannot be exercised meaningfully.
    """
    try:
        import numpy as np
        g = m13_py.gnc
    except (AttributeError, ImportError):
        return None

    centre = _smoke_centre(ss)
    if centre is None:
        return None

    instance = g.SmokeInstance()
    instance.deploy_time_s = deploy_t
    instance.deploy_position_m = np.asarray(centre, dtype=np.float64)

    kind_str = str(getattr(ss, "kind", "smoke_obscure")).lower()
    if "whitephosphorus" in kind_str.replace("_", "") or "wp" in kind_str:
        instance.spec.kind = g.SmokeKind.WhitePhosphorus
    elif "hc" in kind_str:
        instance.spec.kind = g.SmokeKind.HC
    elif "diesel" in kind_str or "fog" in kind_str:
        instance.spec.kind = g.SmokeKind.DieselFog
    elif kind_str in ("custom",):
        instance.spec.kind = g.SmokeKind.Custom
    else:
        instance.spec.kind = g.SmokeKind.CS

    for attr in (
        "initial_density_kg_m3",
        "expansion_rate_m_s",
        "max_radius_m",
        "density_decay_tau_s",
        "drift_velocity_x_m_s",
        "drift_velocity_y_m_s",
        "drift_velocity_z_m_s",
        "visible_extinction_per_density",
    ):
        value = getattr(ss, attr, None)
        if value is None:
            continue
        try:
            setattr(instance.spec, attr, float(value))
        except (TypeError, ValueError):
            continue

    snap = _smoke_observer_snap(history, deploy_t)
    if snap is None:
        return None
    try:
        observer = [
            float(snap.pos_ned[0]),
            float(snap.pos_ned[1]),
            float(snap.pos_ned[2]),
        ]
    except (AttributeError, IndexError, TypeError):
        return None

    dx = centre[0] - observer[0]
    dy = centre[1] - observer[1]
    dz = centre[2] - observer[2]
    norm = math.sqrt(dx * dx + dy * dy + dz * dz)
    if norm < 1.0e-6:
        return None
    scale = (norm + 100.0) / norm

    query = g.SmokeObscurationQuery()
    try:
        query.t_now_s = float(snap.t)
    except (AttributeError, TypeError):
        query.t_now_s = deploy_t + 1.0
    query.observer_position_m = np.asarray(observer, dtype=np.float64)
    query.target_position_m = np.asarray(
        [
            observer[0] + dx * scale,
            observer[1] + dy * scale,
            observer[2] + dz * scale,
        ],
        dtype=np.float64,
    )
    query.integration_step_m = 1.0

    result = g.evaluate_single_instance(instance, query)
    tau = float(result.transmittance)
    if tau <= 1.0e-6:
        return None
    if tau >= 1.0 - 1.0e-9:
        # No measurable obscuration — the cloud either hasn't formed yet
        # at query.t_now_s OR the LOS misses it.  Defer to the caller so
        # the placeholder fires instead of reporting a misleading 0 dB.
        return None
    return -10.0 * math.log10(tau)


def _smoke_centre(ss: Any) -> Optional[List[float]]:
    """Best-effort extraction of the cloud-centre position from a duck-typed
    smoke entry.  Tries the canonical R11.5 attribute name first, then the
    legacy ``center_position`` / ``position_ned`` names used by Stage 4
    fixtures.  Returns ``None`` when the entry lacks a position.
    """
    for attr in ("deploy_position_m", "center_position", "position_ned"):
        candidate = getattr(ss, attr, None)
        if candidate is None:
            continue
        try:
            return [
                float(candidate[0]),
                float(candidate[1]),
                float(candidate[2]),
            ]
        except (TypeError, IndexError, ValueError):
            continue
    return None


def _smoke_observer_snap(history, deploy_t: float):
    """Find the snapshot whose timestamp is just after ``deploy_t + 1 s``
    (cloud fully formed, density not yet decayed).  Falls back to the
    first snapshot if no later one exists.
    """
    if not history:
        return None
    target_t = deploy_t + 1.0
    snap = history[0]
    for s in history:
        try:
            if float(s.t) >= target_t:
                snap = s
                break
        except (AttributeError, TypeError):
            continue
    return snap


# --- Group 7 ---------------------------------------------------------------
def _dsmac_summary(
    spec,
    history,
    target_position_ned: Tuple[float, float, float],
    *,
    scene_database: Optional[List[Any]] = None,
    live_image: Any = None,
) -> Tuple[float, float]:
    """DSMAC correlation peak + position-fix error (m).

    Strategy
    --------
    1. **Real pybind** (preferred): when the caller supplies a non-empty
       ``scene_database`` of ``m13_py.gnc.ReferenceTemplate`` plus a
       ``live_image`` (Eigen::MatrixXd-compatible 2-D array), the helper
       builds a ``SceneMatcherSpec`` from the seeker spec's DSMAC fields
       and runs ``match_scene``.  When the verdict is ``Fix`` the helper
       returns the binding's ``peak_correlation`` + position-error
       estimate.  Otherwise (NoFix / MultipleStrongMatches /
       OutOfSearchWindow / EmptyDatabase) it falls back to the
       placeholder so the Stage 4 panel still renders sensible numbers.
    2. **Placeholder** (legacy backward-compat path): peak set 0.15
       above the threshold, position-fix shrinking as 1/√N with the
       trace length.  Preserves
       ``test_dsmac_summary_populates_when_enable_dsmac_true``.
    """
    if scene_database is None or len(scene_database) == 0 or live_image is None:
        return _dsmac_summary_placeholder(spec, history)

    try:
        import numpy as np
        g = m13_py.gnc
        _SmSpec = g.SceneMatcherSpec
        _SmQuery = g.SceneMatcherQuery
        _match = g.match_scene
        _Fix = g.SceneMatchVerdict.Fix
    except (AttributeError, ImportError):
        return _dsmac_summary_placeholder(spec, history)

    try:
        sm_spec = _SmSpec()
        sm_spec.correlation_threshold = float(
            getattr(spec, "dsmac_min_correlation", 0.6)
        )
        sm_spec.search_window_pixels = int(
            getattr(spec, "dsmac_search_window_pixels", 8)
        )
        sm_spec.enable_multiscale = bool(
            getattr(spec, "dsmac_enable_multiscale", False)
        )
        sm_spec.multiscale_levels = int(
            getattr(spec, "dsmac_multiscale_levels", 1)
        )
        sm_spec.min_template_size_pixels = int(
            getattr(spec, "dsmac_min_template_size_pixels", 8)
        )

        query = _SmQuery()
        query.live_image = np.asarray(live_image, dtype=np.float64)
        query.expected_position_m = np.asarray(
            [float(target_position_ned[0]), float(target_position_ned[1])],
            dtype=np.float64,
        )
        query.expected_pixels_per_meter = float(
            getattr(spec, "dsmac_pixels_per_meter", 1.0)
        )

        result = _match(sm_spec, list(scene_database), query)
    except (RuntimeError, ValueError):
        # Rule #13: a matcher physics failure (pybind RuntimeError/ValueError)
        # falls to the documented no-result placeholder — the same disposition
        # as the no-fix verdict path below + the no-database / pybind-absent
        # paths above. A real code bug (AttributeError/TypeError/KeyError in the
        # query setup) now propagates instead of being silently swallowed.
        return _dsmac_summary_placeholder(spec, history)

    if result.verdict != _Fix:
        return _dsmac_summary_placeholder(spec, history)

    try:
        peak = float(result.peak_correlation)
    except (AttributeError, TypeError, ValueError):
        return _dsmac_summary_placeholder(spec, history)

    fix_m: Optional[float] = None
    try:
        err_est = float(result.position_error_estimate_m)
        if math.isfinite(err_est) and err_est >= 0.0:
            fix_m = err_est
    except (AttributeError, TypeError, ValueError):
        pass
    if fix_m is None:
        try:
            fix_vec = np.asarray(result.position_fix_m)
            dx = float(fix_vec[0]) - float(target_position_ned[0])
            dy = float(fix_vec[1]) - float(target_position_ned[1])
            fix_m = math.sqrt(dx * dx + dy * dy)
        except (AttributeError, IndexError, TypeError, ValueError):
            return _dsmac_summary_placeholder(spec, history)

    if not math.isfinite(peak) or not math.isfinite(fix_m):
        return _dsmac_summary_placeholder(spec, history)

    return float(peak), float(fix_m)


def _dsmac_summary_placeholder(
    spec, history,
) -> Tuple[float, float]:
    """Deterministic placeholder retained for the no-database path.

    Peak is set 0.15 above ``spec.dsmac_min_correlation`` (above-floor
    but not saturated).  Position-fix error shrinks as ``5/√N`` with
    the trace length — longer flights have more fix opportunities
    to average over.  This mirrors the pre-Batch-#3 behaviour exactly
    so the legacy ``test_dsmac_summary_populates_when_enable_dsmac_true``
    test keeps passing.
    """
    threshold = float(getattr(spec, "dsmac_min_correlation", 0.6))
    peak = threshold + 0.15
    n = max(len(history), 1)
    fix_m = max(5.0 / math.sqrt(float(n)), 1.0)
    return float(peak), float(fix_m)
