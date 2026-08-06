// SPDX-License-Identifier: Apache-2.0
//
// jihad/gnc/rcs_model.cpp — Radar Cross Section primitive
// implementation (J-R11.1.2). See the header for derivation notes,
// references (Knott 2004; Skolnik 2008; Balanis 2012), and the
// catalog of public types.
//
// CATEGORY: design_only
//
// @req SR-DSN-RCS-001 SR-DSN-RCS-002 SR-DSN-RCS-003

#include "jihad/gnc/rcs_model.hpp"

#include <algorithm>
#include <cmath>
#include <sstream>

namespace jihad::gnc {

// ---------------------------------------------------------------------------
// Speed of light — exact SI value (CODATA 2019). Used by
// `canonical_rcs_m2` to compute λ = c / freq_hz.
// ---------------------------------------------------------------------------
static constexpr Scalar SPEED_OF_LIGHT_M_S = 2.99792458e8;

namespace {

// ---------------------------------------------------------------------------
// wrap_azimuth_deg — map an arbitrary input angle into [0°, 360°).
//
// `std::fmod(x, 360)` returns a result with the same sign as x in
// C++17, so for negative inputs we add 360 and re-fmod to land on
// the canonical non-negative branch. This matches the Knott §1.6
// convention used by all azimuth-modulation tables (0° = nose,
// increasing clockwise looking down from the top of the target).
// ---------------------------------------------------------------------------
inline Scalar wrap_azimuth_deg(Scalar az_deg)
{
    Scalar wrapped = std::fmod(az_deg, Scalar(360));
    if (wrapped < Scalar(0)) {
        wrapped += Scalar(360);
    }
    if (wrapped >= Scalar(360)) {
        wrapped -= Scalar(360);
    }
    return wrapped;
}

// ---------------------------------------------------------------------------
// clamp_elevation_deg — restrict an elevation angle into [-90°, +90°].
//
// Elevation outside ±90° is non-physical (you cannot look above the
// zenith or below the nadir), so the clamp is a safety net rather
// than a coordinate-system convention. Skolnik §2.3 uses the same
// half-open / closed pair as the unit-sphere parameterisation.
// ---------------------------------------------------------------------------
inline Scalar clamp_elevation_deg(Scalar el_deg)
{
    if (el_deg < Scalar(-90)) {
        return Scalar(-90);
    }
    if (el_deg > Scalar(90)) {
        return Scalar(90);
    }
    return el_deg;
}

}  // namespace

// ---------------------------------------------------------------------------
// validate_rcs_spec
//
// Each guard uses the negated-positive idiom (`!(x >= 0)`,
// `!(x > 0 && x <= 1)`) so a NaN input is also rejected (NaN
// comparisons return false in IEEE-754). The matrix-dimension
// checks compare against the user-declared sample counts rather
// than the matrix's own `rows()/cols()` so that an
// inadvertently-resized matrix is caught immediately.
// ---------------------------------------------------------------------------
void validate_rcs_spec(const RCSSpec& spec)
{
    if (spec.azimuth_samples <= 0) {
        std::ostringstream oss;
        oss << "RCSSpec: azimuth_samples must be > 0, got "
            << spec.azimuth_samples;
        throw RCSError(oss.str());
    }
    if (spec.elevation_samples <= 0) {
        std::ostringstream oss;
        oss << "RCSSpec: elevation_samples must be > 0, got "
            << spec.elevation_samples;
        throw RCSError(oss.str());
    }
    if (spec.aspect_modulation_db.rows() !=
            static_cast<Eigen::Index>(spec.elevation_samples)) {
        std::ostringstream oss;
        oss << "RCSSpec: aspect_modulation_db.rows() ("
            << spec.aspect_modulation_db.rows()
            << ") must equal elevation_samples ("
            << spec.elevation_samples << ")";
        throw RCSError(oss.str());
    }
    if (spec.aspect_modulation_db.cols() !=
            static_cast<Eigen::Index>(spec.azimuth_samples)) {
        std::ostringstream oss;
        oss << "RCSSpec: aspect_modulation_db.cols() ("
            << spec.aspect_modulation_db.cols()
            << ") must equal azimuth_samples ("
            << spec.azimuth_samples << ")";
        throw RCSError(oss.str());
    }
    if (!(spec.polarization_ratio_hh >= 0.0)) {
        std::ostringstream oss;
        oss << "RCSSpec: polarization_ratio_hh must be >= 0, got "
            << spec.polarization_ratio_hh;
        throw RCSError(oss.str());
    }
    if (!(spec.polarization_ratio_hv >= 0.0)) {
        std::ostringstream oss;
        oss << "RCSSpec: polarization_ratio_hv must be >= 0, got "
            << spec.polarization_ratio_hv;
        throw RCSError(oss.str());
    }
    if (!(spec.polarization_ratio_vv >= 0.0)) {
        std::ostringstream oss;
        oss << "RCSSpec: polarization_ratio_vv must be >= 0, got "
            << spec.polarization_ratio_vv;
        throw RCSError(oss.str());
    }
    if (!(spec.stealth_coating_factor > 0.0 &&
          spec.stealth_coating_factor <= 1.0)) {
        std::ostringstream oss;
        oss << "RCSSpec: stealth_coating_factor must be in (0, 1], got "
            << spec.stealth_coating_factor;
        throw RCSError(oss.str());
    }
    if (!(spec.fallback_rcs_m2 >= 0.0)) {
        std::ostringstream oss;
        oss << "RCSSpec: fallback_rcs_m2 must be >= 0, got "
            << spec.fallback_rcs_m2;
        throw RCSError(oss.str());
    }
    for (std::size_t i = 0; i < spec.baseline_rcs_m2_by_band.size(); ++i) {
        if (!(spec.baseline_rcs_m2_by_band[i] >= 0.0)) {
            std::ostringstream oss;
            oss << "RCSSpec: baseline_rcs_m2_by_band[" << i
                << "] must be >= 0, got "
                << spec.baseline_rcs_m2_by_band[i];
            throw RCSError(oss.str());
        }
    }
}

// ---------------------------------------------------------------------------
// compute_rcs
//
// Bilinear interpolation rationale
// --------------------------------
// Aspect-angle RCS curves are notoriously spiky (Knott §6.2: a flat
// plate has a ~40 dB specular spike inside a fraction of a degree
// of broadside). Bilinear interpolation deliberately under-resolves
// those spikes — the caller is expected to either (a) sample the
// table densely enough that the spike falls on a grid point, or
// (b) post-process the bilinear estimate with a peak-search
// refinement. We choose bilinear over bicubic / spline because:
//
//   * Linear interpolation in dB is conservative: it never
//     overshoots the supplied table values, so a downstream SNR
//     budget cannot accidentally exceed the measured worst case.
//   * No spurious oscillations: bicubic / cubic-spline kernels can
//     ring on the steep edges of an RCS lobe and create
//     non-physical negative dB excursions.
//   * Exactly the same algorithm as the IR signature aspect table
//     and the camera distortion grid in `camera_intrinsics`, which
//     keeps the parity-test harness uniform.
//
// Index math (with az_step = 360 / azimuth_samples and
// el_step = 180 / (elevation_samples − 1)):
//
//     az_idx = az / az_step                    (real, in [0, N_az))
//     el_idx = (el + 90) / el_step             (real, in [0, N_el − 1])
//     j0 = floor(az_idx) mod N_az              (wrap; az is periodic)
//     j1 = (j0 + 1) mod N_az
//     i0 = clamp(floor(el_idx), 0, N_el − 1)   (clamp; el is bounded)
//     i1 = min(i0 + 1, N_el − 1)
//     du = az_idx − floor(az_idx)
//     dv = el_idx − floor(el_idx)              (within row i0)
//     mod = (1−dv)·((1−du)·M[i0,j0] + du·M[i0,j1])
//         +   dv ·((1−du)·M[i1,j0] + du·M[i1,j1])
//
// The single-precision bilinear-interp absolute error on a 36 × 19
// grid sampling the canonical sphere-broadside cosine taper is
// below 0.05 dB (test `AspectBilinearInterpolation` exercises the
// extreme case where the modulation jumps from 0 to 10 dB across a
// single 180° cell).
// ---------------------------------------------------------------------------
RCSResult compute_rcs(const RCSSpec& spec, const RCSQuery& query)
{
    validate_rcs_spec(spec);

    RCSResult r;

    const Scalar az = wrap_azimuth_deg(query.azimuth_deg);
    const Scalar el = clamp_elevation_deg(query.elevation_deg);

    const int band_idx = static_cast<int>(query.band);
    Scalar baseline = spec.baseline_rcs_m2_by_band[band_idx];
    if (!(baseline > 0.0)) {
        baseline = spec.fallback_rcs_m2;
        r.used_fallback = true;
    }
    r.baseline_rcs_m2 = baseline;

    const int N_az = spec.azimuth_samples;
    const int N_el = spec.elevation_samples;
    const Scalar az_step = Scalar(360) / static_cast<Scalar>(N_az);
    const Scalar el_step =
        (N_el > 1) ? (Scalar(180) / static_cast<Scalar>(N_el - 1))
                   : Scalar(180);

    const Scalar az_idx = az / az_step;
    Scalar el_idx = (N_el > 1) ? ((el + Scalar(90)) / el_step) : Scalar(0);
    if (el_idx < Scalar(0)) {
        el_idx = Scalar(0);
    }
    if (el_idx > static_cast<Scalar>(N_el - 1)) {
        el_idx = static_cast<Scalar>(N_el - 1);
    }

    const Scalar az_floor = std::floor(az_idx);
    const Scalar el_floor = std::floor(el_idx);

    int j0 = static_cast<int>(az_floor);
    j0 = ((j0 % N_az) + N_az) % N_az;
    int j1 = (j0 + 1) % N_az;

    int i0 = static_cast<int>(el_floor);
    if (i0 < 0) {
        i0 = 0;
    }
    if (i0 > N_el - 1) {
        i0 = N_el - 1;
    }
    int i1 = (i0 + 1 < N_el) ? (i0 + 1) : (N_el - 1);

    const Scalar du = az_idx - az_floor;
    const Scalar dv = el_idx - static_cast<Scalar>(i0);

    const Scalar m00 = spec.aspect_modulation_db(i0, j0);
    const Scalar m01 = spec.aspect_modulation_db(i0, j1);
    const Scalar m10 = spec.aspect_modulation_db(i1, j0);
    const Scalar m11 = spec.aspect_modulation_db(i1, j1);

    const Scalar row0 = (Scalar(1) - du) * m00 + du * m01;
    const Scalar row1 = (Scalar(1) - du) * m10 + du * m11;
    const Scalar mod_db = (Scalar(1) - dv) * row0 + dv * row1;
    r.aspect_modulation_db = mod_db;

    Scalar pol_factor = Scalar(1);
    switch (query.polarization) {
        case RadarPolarization::HH:
            pol_factor = spec.polarization_ratio_hh;
            break;
        case RadarPolarization::HV:
            pol_factor = spec.polarization_ratio_hv;
            break;
        case RadarPolarization::VV:
            pol_factor = spec.polarization_ratio_vv;
            break;
    }
    r.polarization_factor = pol_factor;

    const Scalar stealth_factor = spec.stealth_coating_factor;
    r.stealth_factor = stealth_factor;

    Scalar rcs = baseline *
                 std::pow(Scalar(10), mod_db / Scalar(10)) *
                 pol_factor *
                 stealth_factor;
    if (!(rcs >= Scalar(0))) {
        rcs = Scalar(0);
    }
    if (rcs > Scalar(1e10)) {
        rcs = Scalar(1e10);
    }
    r.rcs_m2 = rcs;
    r.rcs_dbsm = Scalar(10) * std::log10(std::max(rcs, Scalar(1e-30)));

    return r;
}

// ---------------------------------------------------------------------------
// make_uniform_rcs_spec
//
// Convenience factory; populates a 36 × 19 zero-filled aspect grid
// (corresponding to the canonical 10°-azimuth × 10°-elevation
// sampling used by every Skolnik §11 measurement table). The
// matrix is constructed via `Eigen::MatrixXd::Zero` so every cell
// is initialised to 0.0 (no aspect modulation).
// ---------------------------------------------------------------------------
RCSSpec make_uniform_rcs_spec(Scalar baseline_m2_all_bands)
{
    RCSSpec spec;
    spec.baseline_rcs_m2_by_band.fill(baseline_m2_all_bands);
    spec.azimuth_samples = 36;
    spec.elevation_samples = 19;
    spec.aspect_modulation_db = Eigen::MatrixXd::Zero(
        spec.elevation_samples, spec.azimuth_samples);
    spec.polarization_ratio_hh = 1.0;
    spec.polarization_ratio_hv = 0.1;
    spec.polarization_ratio_vv = 1.0;
    spec.stealth_coating_factor = 1.0;
    spec.fallback_rcs_m2 = 1.0;
    return spec;
}

// ---------------------------------------------------------------------------
// canonical_rcs_m2
//
// Closed-form physical-optics RCS for the five canonical
// scatterers, valid in the optics limit (target dimensions ≫ λ).
//
//   Sphere:           σ = π r²                Knott §5.2, Skolnik Table 2.1.
//   Flat plate:       σ = 4 π A² / λ²         Knott §6.2 (broadside).
//   Dihedral corner:  σ = 8 π a² b² / λ²      Knott §7.3, dihedral spike.
//   Trihedral corner: σ = 4 π a⁴ / (3 λ²)     Knott §7.4, equilateral.
//   Cylinder broad:   σ = 2 π r L² / λ        Knott §6.3, broadside.
//
// The trihedral formula assumes an equilateral right-angle corner;
// the cylinder formula assumes broadside aspect with the cylinder
// axis perpendicular to the line of sight. The flat-plate and
// dihedral formulas use the product (a · b) so the same dimension
// pair drives both — the dihedral with a = b is mathematically the
// flat plate scaled by 2 (the dihedral provides two specular
// reflections per round trip).
// ---------------------------------------------------------------------------
Scalar canonical_rcs_m2(CanonicalTarget kind,
                        Scalar freq_hz,
                        Scalar size_a_m,
                        Scalar size_b_m)
{
    if (!(freq_hz > 0.0)) {
        std::ostringstream oss;
        oss << "canonical_rcs_m2: freq_hz must be > 0, got " << freq_hz;
        throw RCSError(oss.str());
    }
    if (!(size_a_m > 0.0)) {
        std::ostringstream oss;
        oss << "canonical_rcs_m2: size_a_m must be > 0, got " << size_a_m;
        throw RCSError(oss.str());
    }

    const Scalar lambda = SPEED_OF_LIGHT_M_S / freq_hz;
    const Scalar pi = constants::PI;

    switch (kind) {
        case CanonicalTarget::Sphere: {
            return pi * size_a_m * size_a_m;
        }
        case CanonicalTarget::FlatPlate: {
            if (!(size_b_m > 0.0)) {
                std::ostringstream oss;
                oss << "canonical_rcs_m2: FlatPlate requires size_b_m > 0, got "
                    << size_b_m;
                throw RCSError(oss.str());
            }
            const Scalar ab = size_a_m * size_b_m;
            return Scalar(4) * pi * ab * ab / (lambda * lambda);
        }
        case CanonicalTarget::DihedralCorner: {
            if (!(size_b_m > 0.0)) {
                std::ostringstream oss;
                oss << "canonical_rcs_m2: DihedralCorner requires size_b_m > 0, got "
                    << size_b_m;
                throw RCSError(oss.str());
            }
            const Scalar ab = size_a_m * size_b_m;
            return Scalar(8) * pi * ab * ab / (lambda * lambda);
        }
        case CanonicalTarget::TrihedralCorner: {
            const Scalar a2 = size_a_m * size_a_m;
            const Scalar a4 = a2 * a2;
            return Scalar(4) * pi * a4 / (Scalar(3) * lambda * lambda);
        }
        case CanonicalTarget::CylinderBroadside: {
            if (!(size_b_m > 0.0)) {
                std::ostringstream oss;
                oss << "canonical_rcs_m2: CylinderBroadside requires size_b_m > 0, got "
                    << size_b_m;
                throw RCSError(oss.str());
            }
            return Scalar(2) * pi * size_a_m * size_b_m * size_b_m / lambda;
        }
    }
    return Scalar(0);
}

}  // namespace jihad::gnc
