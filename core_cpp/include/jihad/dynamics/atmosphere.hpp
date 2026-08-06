/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential

// jihad/dynamics/atmosphere.hpp — Table-based atmosphere model.
//
// Parity with 6DOF_v4_pure/dynamics/atmosphere.py.
//
// Provides smooth atmospheric properties up to 400 km via linear interpolation
// from a precomputed table, avoiding ISA discontinuities above 86 km. The table
// ceiling is dynamic (``table.back()``): the legacy default carries a truncated
// 7-point US-Std-1976 grid to 100 km, while a frozen MSIS/NRLMSISE-00 profile
// (J-ENV-MSIS, web/public/data/atmosphere_profiles/) extends the SAME schema to
// 400 km. No code change is needed to consume the taller table — the model reads
// whatever grid it is constructed with.
//
// Required table columns: altitude_m, pressure_Pa, temperature_K,
//                         density_kg_m3, speed_of_sound_m_s
// Optional wind:          wind_north_m_s, wind_east_m_s, wind_down_m_s
//
// D4 RAREFIED-FLOW CAVEAT (Rule #34, J-ENV-MSIS): above ~100 km the Knudsen
// number exceeds ~0.01 and the CONTINUUM assumption breaks down. ``speed_of_sound``
// (and by extension Mach + continuum dynamic pressure) is then a table-continuity
// value, NOT a physical acoustic speed — free-molecular aerothermodynamics is out
// of scope for this table-based model. JIHAD's tactical envelope is generally
// < 100 km so the caveat is bounded and declared; ballistic runs that transit the
// upper table (100–400 km) should treat ``a``/Mach there as diagnostic only.
// Tracked: APPROXIMATION_REGISTRY.yaml::msis-rarefied-speed-of-sound.

#pragma once

#include "jihad/common/types.hpp"
#include "jihad/math/geodesy.hpp"  // F-ENV-2: wgs84::EARTH_MEAN_RADIUS_M

#include <array>
#include <stdexcept>
#include <vector>

namespace jihad::dynamics {

// ---------------------------------------------------------------------------
// Output: atmosphere properties at a given altitude
// ---------------------------------------------------------------------------
struct AtmosphereProperties {
    Scalar temperature;             // K
    Scalar pressure;                // Pa
    Scalar density;                 // kg/m³
    Scalar speed_of_sound;          // m/s
    Vector3 wind_ned;               // m/s, NED frame
    Scalar dynamic_viscosity;       // kg/(m·s)
    Scalar gravity;                 // m/s² (latitude+altitude corrected)
    Scalar molecular_weight;        // kg/kmol
    Scalar geopotential_altitude;   // m
};

// ---------------------------------------------------------------------------
// Input table — column-oriented (matches CSV schema)
// ---------------------------------------------------------------------------
struct AtmosphereTable {
    std::vector<Scalar> altitude_m;
    std::vector<Scalar> pressure_Pa;
    std::vector<Scalar> temperature_K;
    std::vector<Scalar> density_kg_m3;
    std::vector<Scalar> speed_of_sound_m_s;

    // Optional wind data — same length as altitude_m if present
    std::vector<Scalar> wind_north_m_s;
    std::vector<Scalar> wind_east_m_s;
    std::vector<Scalar> wind_down_m_s;
    bool has_wind = false;

    // Optional exact evaluator for the Raj-v4 layered atmosphere oracle.
    // The ordinary sampled columns remain available to UI/WASM consumers;
    // runtime thermodynamics use these original float32 layer anchors.
    bool legacy_layered_enabled = false;
    std::vector<Scalar> legacy_geopotential_base_altitude_m;
    std::vector<Scalar> legacy_base_temperature_K;
    std::vector<Scalar> legacy_base_pressure_Pa;
    std::array<Scalar, 5> legacy_molecular_weight_coeffs{{0, 0, 0, 0, 0}};
    Scalar legacy_earth_equatorial_radius_m = 6378178.0;
    Scalar legacy_earth_polar_radius_m = 6356798.0;
    Scalar legacy_max_geometric_altitude_m = 116000.0;
};

// ---------------------------------------------------------------------------
// Configuration (latitude + wind override)
// ---------------------------------------------------------------------------
struct AtmosphereConfig {
    Scalar latitude_rad = 0.0;

    // Wind selection:
    //   wind_override_enabled = true → use constant wind_override_*
    //   wind_table_enabled    = true → use altitude-varying wind from table
    //   neither              → wind = (0, 0, 0)
    bool wind_override_enabled = false;
    bool wind_table_enabled = false;

    Scalar wind_override_speed = 0.0;      // m/s
    Scalar wind_override_direction = 0.0;  // rad (caller converts from deg)

    // J-R-ENV-6 (F-ENV-3): opt-in Rule #13 fail-loud envelope guard. When
    // ``true``, ``get_properties(h)`` throws ``std::out_of_range`` if ``h``
    // is more than ``strict_envelope_tolerance_m`` above ``max_altitude_``
    // (or symmetrically below ``min_altitude_``), instead of silently
    // clamping to the boundary value. The default ``false`` preserves the
    // legacy clamp behaviour bit-exactly (Rule #20) for every existing
    // caller — strict mode is opt-in by the ISA-extended baseline model
    // and any other call site that wants explicit envelope enforcement
    // (e.g. flight planners that should refuse a vehicle whose mission
    // profile would exit the modelled altitude band).
    bool strict_envelope = false;

    // Tolerance band for ``strict_envelope`` rejections. ``0.5`` m keeps
    // the gate from tripping on a floating-point round-trip of the table
    // boundary itself (a caller asking for exactly ``max_altitude_`` will
    // always succeed). Configurable to absorb mission-specific safety
    // margins; default ``0.5`` mirrors the per-row precision of the
    // baseline CSV (4 sig figs).
    Scalar strict_envelope_tolerance_m = 0.5;

    // J-ENV-MSIS (Tier-2 MC): a uniform fractional density offset applied to
    // the interpolated ``density`` before it leaves ``get_properties`` — the
    // model-level knob the Monte Carlo Tier-2 sweep needs (global ISA/MSIS
    // density-bias dispersion, unblocking
    // MOCK_DEBT::mc-dispersion-atmosphere-phase18-wider-sweep). ``0.0`` is the
    // legacy identity (ρ unchanged, bit-exact — Rule #20). A value of ``+0.10``
    // thickens the whole column by 10 %, ``-0.10`` thins it by 10 %. Distinct
    // from the runtime ``ThermalLayerFault.density_multiplier`` (a time+altitude
    // *localised* disturbance applied in ``Simulator::compute_derivative``):
    // this is a *global, steady* profile-level bias that belongs to the
    // atmosphere model itself so every consumer of ``get_properties`` (aero,
    // q-envelope, HUD) sees the same perturbed air. The effective multiplier is
    // ``max(1 + density_offset_pct/100 · 0, 1 + density_offset_frac)`` — see
    // ``density_offset_frac`` below (we store a fraction, not a percent, so the
    // hot-path multiply is a bare ``(1 + f)`` with no /100).
    //
    // Envelope (Rule #32): a fraction ≤ -1 would zero/negate the density; the
    // constructor rejects anything ≤ -1 + kDensityOffsetFloor (a vacuum/negative
    // atmosphere is unphysical). No upper clamp beyond the finite check — a
    // dense-atmosphere study may legitimately request large positive bias.
    Scalar density_offset_frac = 0.0;
};

// ---------------------------------------------------------------------------
// AtmosphereModel — main class
// ---------------------------------------------------------------------------
class AtmosphereModel {
   public:
    // Sutherland's law constants
    static constexpr Scalar SUTHERLAND_C1 = 1.458e-6;  // kg/(m·s·K^0.5)
    static constexpr Scalar SUTHERLAND_S  = 110.4;     // K

    // Standard physical constants (must match Python verbatim for bit-exact)
    static constexpr Scalar G0_STANDARD = 9.80665;
    // F-ENV-2 (J-R-ENV-4): route through canonical `wgs84::EARTH_MEAN_RADIUS_M`
    // (= 6371000.0). Kept as a local alias for source-level back-compat —
    // every use site downstream resolves identically by the linker.
    static constexpr Scalar R_EARTH     = jihad::math::wgs84::EARTH_MEAN_RADIUS_M;
    static constexpr Scalar R_UNIVERSAL = 8314.462618;
    static constexpr Scalar M_SEA_LEVEL = 28.9644;

    // J-ENV-MSIS: smallest admissible ``1 + density_offset_frac`` multiplier.
    // A fraction of exactly -1 would zero the density; we require the resulting
    // multiplier to stay strictly positive with a small margin so ρ never
    // reaches 0 (which would divide by zero in downstream q/Mach). 1e-3 ⇒ the
    // offset can thin the air to at most 0.1 % of nominal.
    static constexpr Scalar DENSITY_OFFSET_MULT_FLOOR = 1e-3;

    AtmosphereModel(AtmosphereTable table, AtmosphereConfig config = {});

    // Read-only accessors
    Scalar min_altitude() const noexcept { return min_altitude_; }
    Scalar max_altitude() const noexcept { return max_altitude_; }
    bool has_wind_data() const noexcept { return table_.has_wind; }
    bool uses_legacy_layered_evaluator() const noexcept {
        return table_.legacy_layered_enabled;
    }
    Scalar latitude_rad() const noexcept { return config_.latitude_rad; }
    Scalar g0_lat() const noexcept { return g0_lat_; }
    const AtmosphereTable& table() const noexcept { return table_; }
    const AtmosphereConfig& config() const noexcept { return config_; }

    // Main query — returns properties at given altitude (m).
    //
    // Default (``strict_envelope=false`` in ``AtmosphereConfig``):
    //   Clamps to [min_altitude, max_altitude] (no warning printed),
    //   bit-exact with the pre-J-R-ENV-6 behaviour.
    //
    // Strict mode (``strict_envelope=true``, J-R-ENV-6 / F-ENV-3):
    //   Throws ``std::out_of_range`` when ``altitude`` is more than
    //   ``strict_envelope_tolerance_m`` outside the table band, so a
    //   caller cannot silently extrapolate beyond the modelled ISA
    //   layers (Rule #13 fail-loud + Rule #32 envelope discipline).
    AtmosphereProperties get_properties(Scalar altitude) const;

    // ----- Pure helper functions (static, easy to test in isolation) ------

    // Dynamic viscosity via Sutherland's law. Returns 0.0 if T <= 0.
    static Scalar compute_dynamic_viscosity(Scalar temperature_K);

    // Latitude-dependent gravity (Somigliana surface) reduced via inverse-square
    // altitude correction.  Matches Python g0_lat × (R / (R+h))².
    static Scalar gravity_at(Scalar latitude_rad, Scalar altitude_m);

    // Geopotential altitude conversion (matches Python).
    static Scalar geopotential_altitude(Scalar g0_lat, Scalar altitude_m);

    // Linear interpolation matching scipy.interpolate.interp1d:
    //   - bounds_error=False
    //   - fill_value=(ys.front(), ys.back())
    // Assumes xs is sorted ascending and the same length as ys (≥ 2).
    static Scalar linear_interp(const std::vector<Scalar>& xs,
                                const std::vector<Scalar>& ys,
                                Scalar x);

   private:
    AtmosphereTable table_;
    AtmosphereConfig config_;

    Scalar min_altitude_ = 0.0;
    Scalar max_altitude_ = 0.0;
    Scalar g0_lat_ = 0.0;

    struct LegacyThermoProperties {
        Scalar temperature_K;
        Scalar pressure_Pa;
        Scalar density_kg_m3;
        Scalar speed_of_sound_m_s;
        Scalar molecular_weight_kg_kmol;
        Scalar geopotential_altitude_m;
        Scalar earth_radius_m;
        Scalar surface_gravity_m_s2;
    };

    void validate_table();
    void compute_gravity_params();
    LegacyThermoProperties evaluate_legacy_layered(Scalar altitude_m) const;
};

}  // namespace jihad::dynamics
