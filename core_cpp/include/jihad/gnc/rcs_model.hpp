/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only

//
// jihad/gnc/rcs_model.hpp — Radar Cross Section (RCS) primitive
// (J-R11.1.2).
//
// Purpose
// -------
// Second primitive in track R11.1 (Target Signature Modelling).
// Radar Cross Section models how much radar energy a target reflects
// back toward the receiver as a function of (a) the radar's
// frequency band, (b) the polarization of the transmit/receive pair,
// (c) the aspect angle at which the radar illuminates the target,
// and (d) the target's intrinsic scattering geometry (and any
// stealth-coating absorption layer).
//
// The result feeds the seeker SNR computation in R11.2.3 — the
// pulse-energy term of the radar range equation is proportional to
// σ (RCS in m²) — and replaces the present hard-coded `nominal_snr_db`
// constant in `seeker_model.cpp` for the active-radar branch.
//
// Sister primitives in `core_cpp/include/jihad/gnc/`:
//   * `camera_intrinsics.hpp`  — pixel ↔ ray geometry (R11.0.1)
//   * `psf_model.hpp`          — optical blur kernel  (R11.0.2)
//   * `ir_signature.hpp`       — IR target signature  (R11.1.1)
//   * `visual_signature.hpp`   — visual signature     (R11.1.3, parallel)
//
// Physics
// -------
// RCS is defined (Knott §1.4) as the area σ that, were it to
// scatter the incident plane wave isotropically, would produce the
// same back-scattered power density at the receiver as the real
// target:
//
//     σ = lim_{R→∞}  4 π R² · ( |E_scat|² / |E_inc|² )    [m²]
//
// Real targets are angle-, frequency-, and polarization-dependent.
// This primitive captures all three dimensions via:
//
//   1. **Frequency band** — caller supplies a baseline σ per band
//      (L / S / C / X / Ku / Ka / W). Bands left at zero fall back
//      to `fallback_rcs_m2`.
//
//   2. **Aspect angle** — caller supplies a 2-D table
//      σ_dB(azimuth ∈ [0°, 360°), elevation ∈ [−90°, +90°]) as a
//      regular grid. The lookup uses bilinear interpolation with
//      azimuth wrap-around and elevation clamping.
//
//   3. **Polarization** — three scattering ratios (HH, HV, VV)
//      relative to the VV baseline. Real targets typically follow
//      HH ≈ 1, HV ≈ 0.1, VV ≈ 1 for symmetric geometries (Skolnik
//      §11.2); anisotropic stealth shapes differ markedly.
//
//   4. **Stealth coating** — a single multiplicative factor in
//      (0, 1] applied uniformly across all bands. 1.0 = bare metal;
//      0.01 = 20 dB reduction; 0.001 = 30 dB (F-35 class).
//
// Canonical-target helper
// -----------------------
// `canonical_rcs_m2` supplies the closed-form high-frequency
// (physical-optics) RCS of the five canonical shapes most often
// used to anchor measurement tables and unit tests:
//
//     Sphere (PEC)        σ = π r²                       (a = r)
//     Flat plate          σ = 4 π (a b)² / λ²            (broadside)
//     Dihedral corner     σ = 8 π (a b)² / λ²            (orthogonal edges)
//     Trihedral corner    σ = 4 π a⁴ / (3 λ²)            (equilateral)
//     Cylinder broadside  σ = 2 π r L² / λ               (radius r, length L)
//
// All forms are the optics-limit (target ≫ λ) values; the Mie
// regime is intentionally out of scope (see Balanis Ch. 11 for the
// full series solution).
//
// References
// ----------
//   * Knott, E.F., "Radar Cross Section", 2nd ed., SciTech, 2004
//     — definitive RCS reference; Chapter 1 for the σ definition
//     and Chapters 5–7 for the canonical-target tables reproduced
//     in `canonical_rcs_m2`.
//   * Skolnik, M.I., "Radar Handbook", 3rd ed., McGraw-Hill, 2008
//     — Chapter 2 for the band-edge convention used by
//     `RadarFrequencyBand`, Chapter 11 for polarization scattering
//     matrices and typical HH/HV/VV ratios.
//   * Balanis, C.A., "Advanced Engineering Electromagnetics", 2nd
//     ed., Wiley, 2012 — Chapters 11–12 for Mie / physical-optics
//     scattering derivations behind the canonical-target formulas.
//
// Design notes
// ------------
//   * Pure value types and free functions; no internal state. Two
//     calls with identical inputs produce bit-identical outputs
//     under `-ffp-contract=off`.
//   * `design_only` per `docs/system/SOURCE_CATEGORIES.md`: RCS
//     modelling supports active-seeker simulation, signature trade
//     studies, and the R11.2.3 SNR replacement work. It never
//     enters the flight binary as-is — production seekers compile
//     hardware-specialised RCS tables baked into the front-end
//     driver, not a live bilinear interpolation.
//   * Numerical safety: `compute_rcs` clamps the final σ into
//     [0, 1e10] m² so a runaway aspect-modulation value cannot
//     overflow into IEEE-754 infinity, and `rcs_dbsm` uses
//     `max(σ, 1e-30)` inside the log so a numerically-zero σ
//     returns a finite −300 dBsm sentinel instead of −∞.
//   * The polarization model is intentionally a single scalar
//     ratio per channel — not a 2×2 scattering matrix — because
//     the downstream seeker SNR computation only consumes a
//     scalar |σ|. Callers needing full polarimetric processing
//     should sit above this primitive in the simulation stack.
//   * `make_uniform_rcs_spec` produces a baseline-flat spec
//     (same σ across all 7 bands, no aspect dependence, default
//     polarization ratios, no stealth) so unit tests and trade
//     studies can construct a sane spec in one line.
//
// @req SR-DSN-RCS-001 — Baseline RCS per frequency band (L / S /
//                       C / X / Ku / Ka / W) with fallback for
//                       bands with no measurement data.
// @req SR-DSN-RCS-002 — Bilinear aspect-angle modulation over an
//                       (azimuth × elevation) grid with azimuth
//                       wrap-around and elevation clamping;
//                       polarization scattering ratios (HH, HV,
//                       VV); stealth-coating multiplicative
//                       attenuation factor.
// @req SR-DSN-RCS-003 — Canonical-target generators (sphere, flat
//                       plate, dihedral corner, trihedral corner,
//                       broadside cylinder) and full input
//                       validation with `RCSError`.

#pragma once

#include "jihad/common/types.hpp"

#include <array>
#include <stdexcept>

namespace jihad::gnc {

// ---------------------------------------------------------------------------
// RadarFrequencyBand — IEEE / NATO standard radar band labels.
//
// Centre-frequency ranges in parentheses follow the IEEE Std 521-2002
// convention also adopted by Skolnik §2.2. Each enumerator's integer
// value is the index into `RCSSpec::baseline_rcs_m2_by_band` so the
// std::array can be initialised positionally without a runtime map
// lookup.
//
//     L  : 1 – 2  GHz   long-range search (ATC, weather)
//     S  : 2 – 4  GHz   air search (naval, AEW&C)
//     C  : 4 – 8  GHz   weather, some seekers
//     X  : 8 – 12 GHz   fire-control, most missile seekers
//     Ku : 12 – 18 GHz  precision fire-control, SATCOM uplink
//     Ka : 27 – 40 GHz  terminal seekers, narrow-beam, automotive
//     W  : 75 – 110 GHz millimetre-wave, anti-tank, imaging radar
// ---------------------------------------------------------------------------
// CLOSED-ENUM (Rule #24): adding RadarFrequencyBand requires:
//   - rcs_model.cpp band-specific σ lookup + `RCSSpec::baseline_rcs_m2_by_band`
//   - test_rcs_model.cpp + R11 wizard radar picker
//   - DAL D reviewer pass (design-time radar scene generator)
// Rationale: 7 bands cover the IEEE 521 / NATO standard radar frequency
// classification (L through W). The integer values map to IEEE band
// indices — renumbering breaks the table lookup. A new value would
// require an IEEE update (extremely rare).
enum class RadarFrequencyBand {
    L  = 0,
    S  = 1,
    C  = 2,
    X  = 3,
    Ku = 4,
    Ka = 5,
    W  = 6
};

// ---------------------------------------------------------------------------
// RadarPolarization — transmit/receive polarization pair.
//
// VV is the conventional reference for air targets so the
// polarization ratios in `RCSSpec` are normalised to it.
//
//     HH : horizontal Tx, horizontal Rx — typical sea surveillance
//     HV : horizontal Tx, vertical   Rx — cross-pol channel for
//                                          clutter rejection
//     VV : vertical   Tx, vertical   Rx — typical air target
// ---------------------------------------------------------------------------
// CLOSED-ENUM (Rule #24): adding RadarPolarization requires:
//   - rcs_model.cpp polarization ratio normalisation (VV is reference)
//   - test_rcs_model.cpp + R11 wizard polarization picker
//   - DAL D reviewer pass (design-time radar scene generator)
// Rationale: 3 standard pairs (HH/HV/VV) cover the polarimetric radar
// taxonomy (Knott Ch.5). A new value = a new physical antenna geometry
// (e.g. circular), an architectural extension.
enum class RadarPolarization {
    HH,
    HV,
    VV
};

// ---------------------------------------------------------------------------
// CanonicalTarget — labels for `canonical_rcs_m2` shape generators.
//
// Each shape has a closed-form high-frequency RCS (target ≫ λ).
// See `canonical_rcs_m2` for the formulas and Knott Chapters 5–7
// for the derivations.
// ---------------------------------------------------------------------------
// CLOSED-ENUM (Rule #24): adding CanonicalTarget requires:
//   - rcs_model.cpp::canonical_rcs_m2 closed-form branch (Knott Ch.5-7)
//   - test_rcs_model.cpp + R11 wizard target-shape picker
//   - DAL D reviewer pass (design-time radar scene generator)
// Rationale: 5 shapes cover the canonical high-frequency RCS taxonomy
// (Knott §5.2-7.4) — Sphere, FlatPlate, Dihedral/Trihedral corners,
// CylinderBroadside. A new value = a new closed-form geometry with its
// own σ derivation, an architectural research direction.
enum class CanonicalTarget {
    Sphere,            ///< PEC sphere; σ = π r² in the optics limit.
    FlatPlate,         ///< σ = 4 π A² / λ² broadside specular spike.
    DihedralCorner,    ///< σ = 8 π a² b² / λ²; sea-clutter spike source.
    TrihedralCorner,   ///< σ = 4 π a⁴ / (3 λ²); SAR-calibration standard.
    CylinderBroadside  ///< σ = 2 π r L² / λ; rocket-body broadside model.
};

// ---------------------------------------------------------------------------
// RCSSpec — caller-supplied target descriptor.
//
// The caller seeds `baseline_rcs_m2_by_band` from measurement
// tables or `canonical_rcs_m2`; bands that have no entry are left
// at 0 and the lookup uses `fallback_rcs_m2`. `aspect_modulation_db`
// is a regular (elevation × azimuth) grid evaluated by bilinear
// interpolation; the polarization ratios apply uniformly across all
// bands and aspects; and `stealth_coating_factor` is a single
// multiplicative attenuator in (0, 1].
// ---------------------------------------------------------------------------
struct RCSSpec {
    /// Baseline RCS per band (m²). Index = `RadarFrequencyBand` value.
    /// Entries left at 0 trigger the `fallback_rcs_m2` substitution.
    std::array<Scalar, 7> baseline_rcs_m2_by_band{};

    /// Number of azimuth grid columns (typically 36 for 10° steps).
    int azimuth_samples = 0;

    /// Number of elevation grid rows (typically 19 for 10° steps).
    int elevation_samples = 0;

    /// Aspect-angle modulation (dB offset from baseline; 0 = on-baseline).
    /// Shape: (elevation_samples × azimuth_samples).
    Eigen::MatrixXd aspect_modulation_db;

    /// HH scattering ratio relative to VV. Typical: 1.0.
    Scalar polarization_ratio_hh = 1.0;
    /// HV (cross-pol) scattering ratio relative to VV. Typical: 0.1.
    Scalar polarization_ratio_hv = 0.1;
    /// VV scattering ratio relative to VV. By convention: 1.0.
    Scalar polarization_ratio_vv = 1.0;

    /// Stealth-coating attenuation in (0, 1]. 1.0 = no coating;
    /// 0.01 = 20 dB reduction; 0.001 = 30 dB (F-35 class).
    Scalar stealth_coating_factor = 1.0;

    /// Fallback baseline (m²) used when the queried band entry is 0.
    Scalar fallback_rcs_m2 = 1.0;
};

// ---------------------------------------------------------------------------
// RCSQuery — geometry / frequency / polarization at which to sample.
//
// `azimuth_deg` is wrapped into [0°, 360°) and `elevation_deg` is
// clamped into [−90°, +90°] internally; callers can pass raw
// sensor values without pre-normalising.
// ---------------------------------------------------------------------------
struct RCSQuery {
    Scalar azimuth_deg = 0.0;
    Scalar elevation_deg = 0.0;
    RadarFrequencyBand band = RadarFrequencyBand::X;
    RadarPolarization  polarization = RadarPolarization::VV;
};

// ---------------------------------------------------------------------------
// RCSResult — output of `compute_rcs`.
//
// All intermediate factors are echoed back so the caller (and the
// unit tests) can verify which term dominated the result.
// `rcs_dbsm` uses the standard `10 log10(σ / 1 m²)` convention.
// ---------------------------------------------------------------------------
struct RCSResult {
    Scalar rcs_m2 = 0.0;                  ///< Final scalar σ.
    Scalar rcs_dbsm = 0.0;                ///< 10 log10(σ / 1 m²).
    Scalar baseline_rcs_m2 = 0.0;         ///< Pre-modulation baseline.
    Scalar aspect_modulation_db = 0.0;    ///< Applied aspect dB offset.
    Scalar polarization_factor = 1.0;     ///< Applied polarization ratio.
    Scalar stealth_factor = 1.0;          ///< Applied stealth attenuation.
    bool   used_fallback = false;         ///< True ⇒ baseline came from fallback.
};

// ---------------------------------------------------------------------------
// RCSError — thrown on invalid `RCSSpec` or `canonical_rcs_m2` inputs.
//
// `design_only` code uses `std::runtime_error` subclasses directly
// — NOT the `JIHAD_THROW_OR_TRAP` macro (which is reserved for
// flight code under the `mcu` profile where exceptions are
// forbidden).
// ---------------------------------------------------------------------------
class RCSError : public std::runtime_error {
   public:
    using std::runtime_error::runtime_error;
};

// ---------------------------------------------------------------------------
// validate_rcs_spec — range-check all parameters.
//
// Throws `RCSError` on:
//   * azimuth_samples   ≤ 0
//   * elevation_samples ≤ 0
//   * aspect_modulation_db.rows() != elevation_samples
//   * aspect_modulation_db.cols() != azimuth_samples
//   * any polarization_ratio_{hh,hv,vv} < 0
//   * stealth_coating_factor outside (0, 1]
//   * fallback_rcs_m2 < 0
//   * any baseline_rcs_m2_by_band[i] < 0
// ---------------------------------------------------------------------------
void validate_rcs_spec(const RCSSpec& spec);

// ---------------------------------------------------------------------------
// compute_rcs — sample the spec at the requested geometry / band /
// polarization.
//
// Algorithm (see implementation for the full bilinear lookup):
//   1. validate_rcs_spec(spec)
//   2. Wrap azimuth into [0°, 360°); clamp elevation into [-90°, +90°].
//   3. Pick baseline σ for the queried band; substitute
//      `fallback_rcs_m2` and set `used_fallback = true` when the
//      band entry is 0.
//   4. Bilinear lookup of the dB modulation table with azimuth
//      wrap-around and elevation clamp.
//   5. Apply polarization ratio (selected by `query.polarization`).
//   6. Apply stealth-coating factor.
//   7. σ_final = baseline · 10^(mod_db / 10) · pol · stealth,
//      clamped into [0, 1e10] m² as a numerical guard.
//   8. σ_dBsm = 10 log10(max(σ_final, 1e-30)).
// ---------------------------------------------------------------------------
[[nodiscard]] RCSResult compute_rcs(const RCSSpec& spec, const RCSQuery& query);

// ---------------------------------------------------------------------------
// make_uniform_rcs_spec — convenience factory for tests and trade
// studies.
//
// Produces a spec with:
//   * `baseline_m2_all_bands` copied into all 7 band slots,
//   * a 36×19 zero-filled aspect modulation grid (no angular
//     dependence — every cell is 0 dB),
//   * default polarization ratios (HH = 1.0, HV = 0.1, VV = 1.0),
//   * `stealth_coating_factor = 1.0` (bare metal),
//   * `fallback_rcs_m2 = 1.0` (irrelevant because every band has
//     an explicit baseline ≥ 0).
//
// `baseline_m2_all_bands < 0` is accepted here without throwing
// (the value will fail `validate_rcs_spec` later). The factory
// does no validation of its own.
// ---------------------------------------------------------------------------
RCSSpec make_uniform_rcs_spec(Scalar baseline_m2_all_bands);

// ---------------------------------------------------------------------------
// canonical_rcs_m2 — closed-form high-frequency optics RCS for the
// five canonical scatterers.
//
//   Sphere            : σ = π · a²                    (a = radius)
//   FlatPlate         : σ = 4 π (a b)² / λ²           (broadside)
//   DihedralCorner    : σ = 8 π (a b)² / λ²           (orthogonal edges)
//   TrihedralCorner   : σ = 4 π a⁴ / (3 λ²)           (equilateral)
//   CylinderBroadside : σ = 2 π a · b² / λ            (radius a, length b)
//
// λ = c / freq_hz with c = 2.99792458e8 m/s. Throws `RCSError` on
// `freq_hz <= 0` or any required dimension `<= 0` (the sphere ignores
// `size_b_m`).
// ---------------------------------------------------------------------------
Scalar canonical_rcs_m2(CanonicalTarget kind,
                        Scalar freq_hz,
                        Scalar size_a_m,
                        Scalar size_b_m = 0.0);

}  // namespace jihad::gnc
