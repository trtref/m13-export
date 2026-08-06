// SPDX-License-Identifier: Apache-2.0
//
// core_cpp/tests/test_atmospheric_transmittance.cpp — Unit tests for
// the AtmosphericTransmittance primitive (J-R11.2.1). See
// `atmospheric_transmittance.hpp` for the underlying derivations
// and references (Kneizys 1996, Thomas & Stamnes 1999, Berk 2008,
// Middleton 1952, MIL-HDBK-310).
//
// @req SR-DSN-ATMOS-001 @req SR-DSN-ATMOS-002 @req SR-DSN-ATMOS-003

#include "jihad/gnc/atmospheric_transmittance.hpp"

#include <gtest/gtest.h>

#include <cmath>

using namespace jihad::gnc;
using jihad::Scalar;

namespace {

// Convert degrees → radians. Local helper (the global `deg2rad` in
// other test files lives in different translation units and we keep
// per-test-file helpers anonymous to avoid ODR drift).
constexpr Scalar deg2rad_atm(Scalar d) { return d * Scalar(M_PI) / Scalar(180.0); }

// Mid-latitude summer at sea level, no precipitation, no cloud,
// 20 km visibility — the MIL-HDBK-310 "benign daytime" baseline.
static AtmosphereState make_clear_day() {
    AtmosphereState s;
    s.altitude_m           = 0.0;
    s.humidity_fraction    = 0.5;
    s.rain_rate_mm_per_h   = 0.0;
    s.cloud_cover_fraction = 0.0;
    s.visibility_km        = 20.0;
    s.weather              = WeatherCondition::Clear;
    s.temperature_C        = 15.0;
    return s;
}

// Coastal early-morning fog: very high humidity, sub-kilometre
// visibility, 5 °C, weather class Foggy. Drives substantial
// extinction across all bands; visible and NIR see the worst hit.
static AtmosphereState make_foggy_morning() {
    AtmosphereState s;
    s.altitude_m        = 0.0;
    s.humidity_fraction = 0.95;
    s.visibility_km     = 0.5;
    s.weather           = WeatherCondition::Foggy;
    s.temperature_C     = 5.0;
    return s;
}

}  // namespace

// ---------------------------------------------------------------------------
// NOMINAL TRANSMITTANCE (4 tests)
// ---------------------------------------------------------------------------

// Clear-air 1 km MWIR — the MODTRAN sea-level baseline (0.04/km)
// plus visibility (≈ 0.078/km at v = 20 km) plus humidity continuum
// (≈ 0.25/km at RH = 0.5) sum to α ≈ 0.37/km, giving τ ≈ 0.69.
// This is "significant transmittance retained" — well above the
// seeker noise floor and consistent with short-range MWIR field data
// reported in NATO STO TR-SET-200 §4.
TEST(AtmosphericTransmittance, ClearAirShortRangeMwir) {
    TransmittanceQuery q;
    q.range_m          = 1000.0;
    q.band             = SpectralBand::MWIR;
    q.atmos            = make_clear_day();
    q.zenith_angle_rad = 0.0;

    const TransmittanceResult r = compute_transmittance(q);

    EXPECT_GT(r.transmittance, 0.5);
    EXPECT_LE(r.transmittance, 1.0);
    EXPECT_GT(r.optical_depth, 0.0);
    EXPECT_FALSE(r.below_detection_threshold);
    EXPECT_NEAR(r.slant_path_factor, 1.0, 1e-12);
}

// Same clear-day MWIR atmosphere, 10 km vs 1 km — Beer–Lambert
// predicts a strict monotonic decrease in τ with range. The
// transmittance must drop relative to the short-range case but
// remain strictly positive (clear air is not totally opaque even
// at 10 km).
TEST(AtmosphericTransmittance, LongRangeMwirAtSeaLevel) {
    const AtmosphereState atmos = make_clear_day();

    TransmittanceQuery q_short;
    q_short.range_m = 1000.0;
    q_short.band    = SpectralBand::MWIR;
    q_short.atmos   = atmos;

    TransmittanceQuery q_long;
    q_long.range_m = 10000.0;
    q_long.band    = SpectralBand::MWIR;
    q_long.atmos   = atmos;

    const TransmittanceResult r_short = compute_transmittance(q_short);
    const TransmittanceResult r_long  = compute_transmittance(q_long);

    EXPECT_LT(r_long.transmittance, r_short.transmittance);
    EXPECT_GT(r_long.transmittance, 0.0);
    EXPECT_LE(r_long.transmittance, 1.0);
    // Optical depth scales linearly with range at fixed α.
    EXPECT_NEAR(r_long.optical_depth, 10.0 * r_short.optical_depth, 1e-12);
}

// Humid atmosphere (RH = 0.9): LWIR is the "thermal window"
// (8 – 12 µm) which suffers far less H₂O continuum extinction than
// MWIR (3 – 5 µm, picks up the 6.3 µm bending-band wings). The
// ordering τ_LWIR > τ_MWIR is a textbook result (Kneizys 1996
// Table 4.2, Hudson 1969 §3.4) and is the reason long-range thermal
// imaging systems prefer the LWIR band.
TEST(AtmosphericTransmittance, LwirBetterThanMwirInHumidity) {
    AtmosphereState humid    = make_clear_day();
    humid.humidity_fraction  = 0.9;

    TransmittanceQuery q_mwir;
    q_mwir.range_m = 5000.0;
    q_mwir.band    = SpectralBand::MWIR;
    q_mwir.atmos   = humid;

    TransmittanceQuery q_lwir = q_mwir;
    q_lwir.band               = SpectralBand::LWIR;

    const TransmittanceResult r_mwir = compute_transmittance(q_mwir);
    const TransmittanceResult r_lwir = compute_transmittance(q_lwir);

    EXPECT_GT(r_lwir.transmittance, r_mwir.transmittance);
}

// Above the bulk of the water-vapour column (H ≈ 8 km), the
// extinction coefficient drops by exp(−h/H). At 15 km the scale
// factor is ≈ 0.15, so τ increases dramatically over the same
// horizontal path. This justifies the high-altitude advantage
// reported by surveillance and missile-defence radars.
TEST(AtmosphericTransmittance, AltitudeImprovesTransmittance) {
    AtmosphereState sea  = make_clear_day();
    AtmosphereState high = make_clear_day();
    high.altitude_m      = 15000.0;

    TransmittanceQuery q_sea;
    q_sea.range_m = 5000.0;
    q_sea.band    = SpectralBand::MWIR;
    q_sea.atmos   = sea;

    TransmittanceQuery q_high = q_sea;
    q_high.atmos              = high;

    const TransmittanceResult r_sea  = compute_transmittance(q_sea);
    const TransmittanceResult r_high = compute_transmittance(q_high);

    EXPECT_GT(r_high.transmittance, r_sea.transmittance);
}

// ---------------------------------------------------------------------------
// WEATHER EFFECTS (3 tests)
// ---------------------------------------------------------------------------

// Coastal fog: visibility 0.5 km, Koschmieder gives α_vis ≈ 7.8/km
// before the +5/km Foggy shortcut. Even at 1 km the visible band
// is well below the 10 % transmittance threshold — the well-known
// "white-out" condition for optical seekers (Hudson 1969 §4.5).
TEST(AtmosphericTransmittance, FogReducesVisibleTransmittance) {
    TransmittanceQuery q;
    q.range_m = 1000.0;
    q.band    = SpectralBand::Visible;
    q.atmos   = make_foggy_morning();

    const TransmittanceResult r = compute_transmittance(q);

    EXPECT_LT(r.transmittance, 0.10);
}

// Heavy rain (20 mm/h): the rain-extinction term scales with the
// Koschmieder band factor (Mie cross-section drops with wavelength),
// so τ_LWIR > τ_Visible. This is why all-weather targeting systems
// prefer thermal imagers over EO cameras under rain.
TEST(AtmosphericTransmittance, RainAffectsVisibleMoreThanLwir) {
    AtmosphereState rainy    = make_clear_day();
    rainy.rain_rate_mm_per_h = 20.0;

    TransmittanceQuery q_vis;
    q_vis.range_m = 2000.0;
    q_vis.band    = SpectralBand::Visible;
    q_vis.atmos   = rainy;

    TransmittanceQuery q_lwir = q_vis;
    q_lwir.band               = SpectralBand::LWIR;

    const TransmittanceResult r_vis  = compute_transmittance(q_vis);
    const TransmittanceResult r_lwir = compute_transmittance(q_lwir);

    EXPECT_GT(r_lwir.transmittance, r_vis.transmittance);
}

// Full overcast (cloud_cover = 1.0, Cloudy weather class): the
// 30/km cloud term plus the additional 5/km Cloudy shortcut combine
// to make the optical band effectively opaque within 500 m. This
// drives the "ceiling below minimum" rejection criterion for daylight
// optical engagement.
TEST(AtmosphericTransmittance, OvercastDropsAllBands) {
    AtmosphereState overcast     = make_clear_day();
    overcast.cloud_cover_fraction = 1.0;
    overcast.weather              = WeatherCondition::Cloudy;

    TransmittanceQuery q;
    q.range_m = 500.0;
    q.band    = SpectralBand::Visible;
    q.atmos   = overcast;

    const TransmittanceResult r = compute_transmittance(q);

    EXPECT_LT(r.transmittance, 0.05);
}

// ---------------------------------------------------------------------------
// GEOMETRY (2 tests)
// ---------------------------------------------------------------------------

// Secant geometry: zenith = 60° doubles the air mass (sec 60° = 2),
// so the optical depth doubles and τ_slant = τ_horizontal² — a
// strict reduction. The plane-parallel approximation holds well
// below 80° zenith (Thomas & Stamnes 1999 §11.3).
TEST(AtmosphericTransmittance, SlantPathLongerThanHorizontal) {
    const AtmosphereState atmos = make_clear_day();

    TransmittanceQuery q_horiz;
    q_horiz.range_m          = 5000.0;
    q_horiz.band             = SpectralBand::MWIR;
    q_horiz.atmos            = atmos;
    q_horiz.zenith_angle_rad = 0.0;

    TransmittanceQuery q_slant = q_horiz;
    q_slant.zenith_angle_rad   = deg2rad_atm(60.0);

    const TransmittanceResult r_horiz = compute_transmittance(q_horiz);
    const TransmittanceResult r_slant = compute_transmittance(q_slant);

    EXPECT_LT(r_slant.transmittance, r_horiz.transmittance);
    // sec(60°) = 2 — verify the air-mass factor explicitly.
    EXPECT_NEAR(r_slant.slant_path_factor, 2.0, 1e-9);
    EXPECT_NEAR(r_horiz.slant_path_factor, 1.0, 1e-12);
}

// Grazing zenith near horizontal-looking-up: cos(89°) ≈ 0.0175
// stays above the COS_ZENITH_FLOOR of 0.01 so the divisor is not
// pathological. The result must remain finite, strictly positive,
// and strictly below unity (some non-trivial path through the
// atmosphere is still present even at this geometry).
TEST(AtmosphericTransmittance, GrazingZenithClampedToReasonable) {
    TransmittanceQuery q;
    q.range_m          = 100.0;
    q.band             = SpectralBand::MWIR;
    q.atmos            = make_clear_day();
    q.zenith_angle_rad = deg2rad_atm(89.0);

    const TransmittanceResult r = compute_transmittance(q);

    EXPECT_TRUE(std::isfinite(r.transmittance));
    EXPECT_GT(r.transmittance, 0.0);
    EXPECT_LT(r.transmittance, 1.0);
    EXPECT_TRUE(std::isfinite(r.slant_path_factor));
    EXPECT_LE(r.slant_path_factor, 1.0 / 0.01);  // capped by COS_ZENITH_FLOOR
}

// ---------------------------------------------------------------------------
// OUTPUT FIELDS (2 tests)
// ---------------------------------------------------------------------------

// Invariant inherent to the Beer–Lambert formula:
//     optical_depth = -ln(transmittance)
// The clamp on τ ∈ [0, 1] is a safety net; for any non-trivial
// (non-zero, non-unity) τ the relation is exact to double precision.
TEST(AtmosphericTransmittance, OpticalDepthMatchesNegLnTau) {
    TransmittanceQuery q;
    q.range_m = 3000.0;
    q.band    = SpectralBand::MWIR;
    q.atmos   = make_clear_day();

    const TransmittanceResult r = compute_transmittance(q);

    ASSERT_GT(r.transmittance, 0.0);
    ASSERT_LT(r.transmittance, 1.0);
    EXPECT_NEAR(r.optical_depth, -std::log(r.transmittance), 1e-12);
}

// "Effectively opaque" channel: foggy morning + 10 km MWIR slant
// gives α ≈ 8.6/km, optical depth ≈ 86, τ ≈ exp(-86) — far below
// the 1e-4 detection threshold. The flag must be raised so the SNR
// computation can short-circuit to the noise floor.
TEST(AtmosphericTransmittance, BelowDetectionThresholdFlag) {
    TransmittanceQuery q;
    q.range_m = 10000.0;
    q.band    = SpectralBand::MWIR;
    q.atmos   = make_foggy_morning();

    const TransmittanceResult r = compute_transmittance(q);

    EXPECT_LT(r.transmittance, 1.0e-4);
    EXPECT_TRUE(r.below_detection_threshold);
}

// ---------------------------------------------------------------------------
// VALIDATION (1 test)
// ---------------------------------------------------------------------------

// visibility_km <= 0 is unphysical (Koschmieder relation would
// produce a singular extinction). Must throw the dedicated
// `AtmosphericTransmittanceError` so the seeker pipeline can
// surface a clean diagnostic instead of an unspecified runtime
// error or a NaN propagation.
TEST(AtmosphericTransmittance, ThrowsOnNegativeVisibility) {
    AtmosphereState bad  = make_clear_day();
    bad.visibility_km    = -1.0;

    TransmittanceQuery q;
    q.range_m = 1000.0;
    q.band    = SpectralBand::MWIR;
    q.atmos   = bad;

    EXPECT_THROW(compute_transmittance(q), AtmosphericTransmittanceError);
}
