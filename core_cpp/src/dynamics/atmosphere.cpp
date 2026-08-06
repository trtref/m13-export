/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// jihad/dynamics/atmosphere.cpp — Implementation of AtmosphereModel.
//
// CATEGORY: flight_essential
// Rule #6 (AGENTS.md §1): ISA atmosphere (ρ, T, p, a) is consumed by
// gain-scheduling, air-data validation, q-envelope checks, and every
// guidance mode — ships in every flight binary regardless of mission.

#include "jihad/dynamics/atmosphere.hpp"

#include "jihad/common/no_exceptions.hpp"
#include "jihad/common/physical_envelope.hpp"

#include <algorithm>
#include <cmath>
#include <stdexcept>
#include <string>

namespace jihad::dynamics {

namespace {
// International Gravity Formula (IGF-1967) surface gravity at latitude.
// Single source for both compute_gravity_params() (cached g0_lat_) and
// gravity_at() (per-query). J-FIX-AUDIT-2026-06-29 (Rule #23 reusability):
// the two call sites previously hand-duplicated this expression — a drift
// hazard if one were ever edited without the other. Bit-exact extraction:
// identical constants + operation order, so no numerical change (verified
// by the atmosphere parity tests).
//
// NOTE (Rule #34 / #102): this IGF series is intentionally DISTINCT from the
// closed-form WGS84 Somigliana model in core_cpp/src/math/gravity.cpp
// (gravity_somigliana). They serve different consumers — the nav gravity
// vector vs. the atmospheric model's geopotential conversion — and must NOT
// be unified without re-validating both consumers. Tracked:
// MOCK_DEBT::gravity-formula-doubled.
inline Scalar igf_surface_gravity(Scalar sin_lat_sq) noexcept {
    return 9.780327 *
           (1.0 + (0.005279 + 0.000023 * sin_lat_sq) * sin_lat_sq);
}
}  // namespace

// ===========================================================================
// Construction
// ===========================================================================
AtmosphereModel::AtmosphereModel(AtmosphereTable table, AtmosphereConfig config)
    : table_(std::move(table)), config_(config) {
    validate_table();
    compute_gravity_params();
}

void AtmosphereModel::validate_table() {
    const std::size_t n = table_.altitude_m.size();
    if (n < 2) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "AtmosphereModel: table must have at least 2 rows."));
    }
    auto require_same = [n](const std::vector<Scalar>& v, const char* name) {
        if (v.size() != n) {
            JIHAD_THROW_OR_TRAP(std::invalid_argument(
                std::string("AtmosphereModel: column ") + name +
                " has wrong length."));
        }
    };
    require_same(table_.pressure_Pa, "pressure_Pa");
    require_same(table_.temperature_K, "temperature_K");
    require_same(table_.density_kg_m3, "density_kg_m3");
    require_same(table_.speed_of_sound_m_s, "speed_of_sound_m_s");

    if (table_.has_wind) {
        require_same(table_.wind_north_m_s, "wind_north_m_s");
        require_same(table_.wind_east_m_s, "wind_east_m_s");
        require_same(table_.wind_down_m_s, "wind_down_m_s");
    }

    if (table_.legacy_layered_enabled) {
        static constexpr std::size_t kLegacyLayerCount = 158U;
        const std::size_t legacy_n =
            table_.legacy_geopotential_base_altitude_m.size();
        if (legacy_n != kLegacyLayerCount ||
            table_.legacy_base_temperature_K.size() != legacy_n ||
            table_.legacy_base_pressure_Pa.size() != legacy_n) {
            JIHAD_THROW_OR_TRAP(std::invalid_argument(
                "AtmosphereModel: legacy layered profile must contain "
                "exactly 158 aligned hb/tb/pb rows."));
        }
        for (std::size_t i = 0; i < legacy_n; ++i) {
            const Scalar hb =
                table_.legacy_geopotential_base_altitude_m[i];
            const Scalar tb = table_.legacy_base_temperature_K[i];
            const Scalar pb = table_.legacy_base_pressure_Pa[i];
            if (!std::isfinite(hb) || !std::isfinite(tb) ||
                !std::isfinite(pb) || tb <= 1.0 || pb <= 0.0) {
                JIHAD_THROW_OR_TRAP(std::invalid_argument(
                    "AtmosphereModel: legacy layered profile has a "
                    "non-finite or non-physical hb/tb/pb anchor."));
            }
            if (i > 0U &&
                !(hb > table_.legacy_geopotential_base_altitude_m[i - 1U])) {
                JIHAD_THROW_OR_TRAP(std::invalid_argument(
                    "AtmosphereModel: legacy layered hb anchors must be "
                    "strictly ascending."));
            }
        }
        for (const Scalar coefficient :
             table_.legacy_molecular_weight_coeffs) {
            if (!std::isfinite(coefficient)) {
                JIHAD_THROW_OR_TRAP(std::invalid_argument(
                    "AtmosphereModel: legacy molecular-weight coefficient "
                    "is not finite."));
            }
        }
        if (!std::isfinite(table_.legacy_earth_equatorial_radius_m) ||
            !std::isfinite(table_.legacy_earth_polar_radius_m) ||
            !std::isfinite(table_.legacy_max_geometric_altitude_m) ||
            table_.legacy_earth_equatorial_radius_m < 6.0e6 ||
            table_.legacy_earth_equatorial_radius_m > 7.0e6 ||
            table_.legacy_earth_polar_radius_m < 6.0e6 ||
            table_.legacy_earth_polar_radius_m > 7.0e6 ||
            table_.legacy_max_geometric_altitude_m != 116000.0) {
            JIHAD_THROW_OR_TRAP(std::invalid_argument(
                "AtmosphereModel: legacy layered Earth axes/ceiling are "
                "outside the Raj-v4 physical envelope."));
        }
    }

    // Verify altitude ascending (caller is expected to sort before construction).
    for (std::size_t i = 1; i < n; ++i) {
        if (table_.altitude_m[i] < table_.altitude_m[i - 1]) {
            JIHAD_THROW_OR_TRAP(std::invalid_argument(
                "AtmosphereModel: altitude_m must be sorted ascending."));
        }
    }

    // Physical-range checks (mirrors _validate_physical_ranges in Python).
    for (std::size_t i = 0; i < n; ++i) {
        if (table_.temperature_K[i] < 1.0) {
            JIHAD_THROW_OR_TRAP(std::invalid_argument(
                "AtmosphereModel: temperature_K must be > 1 K."));
        }
        if (table_.pressure_Pa[i] < 0.0) {
            JIHAD_THROW_OR_TRAP(std::invalid_argument(
                "AtmosphereModel: pressure_Pa must be >= 0 Pa."));
        }
        if (table_.density_kg_m3[i] < 0.0) {
            JIHAD_THROW_OR_TRAP(std::invalid_argument(
                "AtmosphereModel: density_kg_m3 must be >= 0 kg/m³."));
        }
        if (table_.speed_of_sound_m_s[i] < 1.0) {
            JIHAD_THROW_OR_TRAP(std::invalid_argument(
                "AtmosphereModel: speed_of_sound_m_s must be > 1 m/s."));
        }
    }

    // Wind-component magnitude envelope (Rule #32 — run-wind-component): a
    // harness / pybind / test caller building an AtmosphereTable directly
    // bypasses the Vue WIND_SPEED_MAX_MPS clamp + the Pydantic WindProfileNode
    // Field bounds, so re-assert |component| here (native-caller defense,
    // mirrors the temperature / pressure floors above). The per-component bound
    // is the SSOT helper in physical_envelope.hpp (Rule #23 — single source);
    // it also rejects a NaN component, which a bare `abs(NaN) > max` would have
    // let pass (Rule #12). The wire 422s any out-of-band node before it reaches
    // here; this is the C++ floor for direct constructors. Closes
    // MOCK_DEBT::wind-profile-cpp-envelope-assertion-pending.
    if (table_.has_wind) {
        for (std::size_t i = 0; i < n; ++i) {
            physical_envelope::assert_wind_horizontal_component_mps(
                table_.wind_north_m_s[i]);
            physical_envelope::assert_wind_horizontal_component_mps(
                table_.wind_east_m_s[i]);
            physical_envelope::assert_wind_vertical_component_mps(
                table_.wind_down_m_s[i]);
        }
    }

    // J-ENV-MSIS (Tier-2 MC): reject a density offset that would drive the
    // effective multiplier (1 + frac) non-positive — a vacuum/negative
    // atmosphere is unphysical and would divide-by-zero downstream (q, Mach).
    // The default 0.0 passes trivially (bit-exact legacy, Rule #20). NaN/Inf
    // in the offset trips the same guard (Rule #12 adversarial).
    if (!std::isfinite(config_.density_offset_frac) ||
        (1.0 + config_.density_offset_frac) < DENSITY_OFFSET_MULT_FLOOR) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "AtmosphereModel: density_offset_frac must be finite and keep "
            "(1 + frac) >= " + std::to_string(DENSITY_OFFSET_MULT_FLOOR) +
            " (a non-positive density multiplier is unphysical)."));
    }

    min_altitude_ = table_.altitude_m.front();
    max_altitude_ = table_.altitude_m.back();
}

void AtmosphereModel::compute_gravity_params() {
    const Scalar lat = config_.latitude_rad;
    // Rule #32 physical envelope (J-R7.59.6): geodetic latitude must be finite
    // and within ±90° (±π/2 rad). A value outside the band — or NaN/Inf from a
    // corrupt caller — is physically impossible and would silently produce a
    // wrong latitude-dependent surface gravity g0_lat_. The /api/runs wire is
    // already guarded (RunRequest.launch_latitude_deg Field ge=-90 le=90 + the
    // Page 2.2 clampLat); this is the native-caller defense (mirrors
    // validate_table()). The small tolerance admits an exact pole launch
    // (±90° = ±π/2) under floating-point round-trip from degrees.
    static constexpr Scalar kHalfPiRad = static_cast<Scalar>(1.5707963267948966);
    static constexpr Scalar kLatToleranceRad = static_cast<Scalar>(1e-6);
    if (!std::isfinite(lat) || lat < -(kHalfPiRad + kLatToleranceRad) ||
        lat > (kHalfPiRad + kLatToleranceRad)) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "AtmosphereModel: latitude_rad must be finite and within "
            "[-pi/2, pi/2]."));
    }
    const Scalar sin_lat = std::sin(lat);
    const Scalar sin_lat_sq = sin_lat * sin_lat;
    g0_lat_ = igf_surface_gravity(sin_lat_sq);
}

AtmosphereModel::LegacyThermoProperties
AtmosphereModel::evaluate_legacy_layered(Scalar altitude_m) const {
    // Bit-oriented port of simulator_rajeh_v4/ATMOSP.CPP::atmosp. Constants,
    // float Expo narrowing and operation order are intentional oracle traits.
    static constexpr Scalar kStandardGravityMps2 = 9.80665;
    static constexpr Scalar kUniversalGasJPerKmolK = 8.31432e3;
    static constexpr Scalar kSeaLevelMolecularWeightKgKmol = 28.9644;
    static constexpr Scalar kMolecularWeightTransitionAltitudeM = 90000.0;
    static constexpr Scalar kGammaAir = 1.4;
    static constexpr Scalar kSlopeIsothermalThresholdKPerM = 1.0e-3;

    if (!std::isfinite(altitude_m)) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "AtmosphereModel: legacy layered altitude must be finite."));
    }
    Scalar geometric_altitude_m = altitude_m;
    if (geometric_altitude_m < 0.0) geometric_altitude_m = 0.0;
    if (geometric_altitude_m > table_.legacy_max_geometric_altitude_m) {
        geometric_altitude_m = table_.legacy_max_geometric_altitude_m;
    }

    const Scalar lat_rad = config_.latitude_rad;
    const float sin_lat_f = static_cast<float>(std::sin(lat_rad));
    const Scalar cos_lat = std::cos(lat_rad);
    const Scalar equatorial_m = table_.legacy_earth_equatorial_radius_m;
    const Scalar polar_m = table_.legacy_earth_polar_radius_m;
    const Scalar earth_radius_m = std::sqrt(
        1.0 /
        (std::pow(cos_lat / equatorial_m, 2.0) +
         std::pow(static_cast<Scalar>(sin_lat_f) / polar_m, 2.0)));
    const Scalar sin_lat_sq = static_cast<Scalar>(sin_lat_f) *
                              static_cast<Scalar>(sin_lat_f);
    const Scalar legacy_g0_lat =
        9.780327 *
        (1.0 + (0.005279 + 0.000023 * sin_lat_sq) * sin_lat_sq);
    const Scalar geopotential_altitude_m =
        (legacy_g0_lat / kStandardGravityMps2) *
        (earth_radius_m * geometric_altitude_m /
         (earth_radius_m + geometric_altitude_m));

    int layer_index = 156;
    if (geopotential_altitude_m < 11000.0) {
        layer_index = static_cast<int>(geopotential_altitude_m / 250.0);
    } else if (geopotential_altitude_m < 32000.0) {
        layer_index = static_cast<int>(
            (geopotential_altitude_m - 11000.0) / 500.0 + 44.0);
    } else if (geopotential_altitude_m < 90000.0) {
        layer_index = static_cast<int>(
            (geopotential_altitude_m - 32000.0) / 1000.0 + 86.0);
    } else if (geopotential_altitude_m < 116000.0) {
        layer_index = static_cast<int>(
            (geopotential_altitude_m - 90000.0) / 2000.0 + 144.0);
    }

    Scalar molecular_weight_kg_kmol = kSeaLevelMolecularWeightKgKmol;
    if (geometric_altitude_m >= kMolecularWeightTransitionAltitudeM) {
        molecular_weight_kg_kmol = 0.0;
        for (int i = 0; i < 5; ++i) {
            molecular_weight_kg_kmol +=
                table_.legacy_molecular_weight_coeffs[
                    static_cast<std::size_t>(i)] *
                std::pow(geometric_altitude_m / 1000.0, i);
        }
    }

    const std::size_t n = static_cast<std::size_t>(layer_index);
    const Scalar hb0 = table_.legacy_geopotential_base_altitude_m[n];
    const Scalar hb1 = table_.legacy_geopotential_base_altitude_m[n + 1U];
    const Scalar tb0 = table_.legacy_base_temperature_K[n];
    const Scalar tb1 = table_.legacy_base_temperature_K[n + 1U];
    const Scalar pb0 = table_.legacy_base_pressure_Pa[n];
    // ATMOSP.CPP stores every layer anchor in a struct of ``float`` members.
    // Consequently both operands and the division itself are evaluated in
    // float before the result is promoted into the global double ``slipe``.
    // Keeping only float-originated anchors in Scalar is not equivalent: the
    // division then runs in double and changes pressure from the very first
    // propulsion sample through the nozzle ambient-pressure term.
    const float slope_f = static_cast<float>(
        (static_cast<float>(tb1) - static_cast<float>(tb0)) /
        (static_cast<float>(hb1) - static_cast<float>(hb0)));
    const Scalar slope_K_per_m = static_cast<Scalar>(slope_f);
    const Scalar temperature_K =
        tb0 + slope_K_per_m * (geopotential_altitude_m - hb0);

    Scalar pressure_Pa = 0.0;
    if (std::fabs(slope_K_per_m) > kSlopeIsothermalThresholdKPerM) {
        const float expo_f = static_cast<float>(
            legacy_g0_lat * molecular_weight_kg_kmol /
            (kUniversalGasJPerKmolK * slope_K_per_m));
        pressure_Pa = pb0 * std::pow(
            tb0 / temperature_K, static_cast<Scalar>(expo_f));
    } else {
        pressure_Pa = pb0 * std::exp(
            -legacy_g0_lat * molecular_weight_kg_kmol *
            (geopotential_altitude_m - hb0) /
            (kUniversalGasJPerKmolK * tb0));
    }
    const Scalar density_kg_m3 =
        molecular_weight_kg_kmol * pressure_Pa /
        (kUniversalGasJPerKmolK * temperature_K);
    const Scalar speed_of_sound_m_s = std::sqrt(
        kGammaAir * kUniversalGasJPerKmolK * temperature_K /
        molecular_weight_kg_kmol);

    if (!std::isfinite(temperature_K) || !std::isfinite(pressure_Pa) ||
        !std::isfinite(density_kg_m3) ||
        !std::isfinite(speed_of_sound_m_s) || temperature_K <= 1.0 ||
        pressure_Pa <= 0.0 || density_kg_m3 <= 0.0 ||
        speed_of_sound_m_s <= 1.0) {
        JIHAD_THROW_OR_TRAP(std::runtime_error(
            "AtmosphereModel: legacy layered evaluator produced a "
            "non-physical thermodynamic state."));
    }
    return {temperature_K,
            pressure_Pa,
            density_kg_m3,
            speed_of_sound_m_s,
            molecular_weight_kg_kmol,
            geopotential_altitude_m,
            earth_radius_m,
            legacy_g0_lat};
}

// ===========================================================================
// Pure helpers
// ===========================================================================
Scalar AtmosphereModel::compute_dynamic_viscosity(Scalar T) {
    if (T <= 0.0) return 0.0;
    return SUTHERLAND_C1 * std::pow(T, 1.5) / (T + SUTHERLAND_S);
}

Scalar AtmosphereModel::gravity_at(Scalar lat_rad, Scalar h) {
    const Scalar sin_lat = std::sin(lat_rad);
    const Scalar sin_lat_sq = sin_lat * sin_lat;
    const Scalar g0_lat = igf_surface_gravity(sin_lat_sq);
    const Scalar ratio = R_EARTH / (R_EARTH + h);
    return g0_lat * ratio * ratio;
}

Scalar AtmosphereModel::geopotential_altitude(Scalar g0_lat_value, Scalar h) {
    return (g0_lat_value / G0_STANDARD) * (R_EARTH * h) / (R_EARTH + h);
}

// Linear interpolation matching scipy.interp1d(kind='linear',
//                                              bounds_error=False,
//                                              fill_value=(ys[0], ys[-1])).
Scalar AtmosphereModel::linear_interp(const std::vector<Scalar>& xs,
                                      const std::vector<Scalar>& ys,
                                      Scalar x) {
    if (xs.empty()) return 0.0;
    if (x <= xs.front()) return ys.front();
    if (x >= xs.back()) return ys.back();

    // upper_bound returns first element strictly greater than x.
    auto it = std::upper_bound(xs.begin(), xs.end(), x);
    const std::size_t i_upper = static_cast<std::size_t>(it - xs.begin());
    const std::size_t i_lower = i_upper - 1;

    const Scalar x0 = xs[i_lower];
    const Scalar x1 = xs[i_upper];
    const Scalar y0 = ys[i_lower];
    const Scalar y1 = ys[i_upper];

    const Scalar t = (x - x0) / (x1 - x0);
    return y0 + t * (y1 - y0);
}

// ===========================================================================
// Main query
// ===========================================================================
AtmosphereProperties AtmosphereModel::get_properties(Scalar altitude) const {
    Scalar h = altitude;
    // J-R-ENV-6 (F-ENV-3): opt-in Rule #13 fail-loud envelope guard.
    // ``strict_envelope`` mode rejects queries more than
    // ``strict_envelope_tolerance_m`` outside the table band (default
    // 0.5 m). The legacy path is bit-exact when ``strict_envelope`` is
    // ``false`` (the default): clamp silently, no throw. NaN/Inf in the
    // query altitude trips the strict guard too (Rule #12 adversarial).
    if (config_.strict_envelope) {
        if (!std::isfinite(h)) {
            JIHAD_THROW_OR_TRAP(std::out_of_range(
                "AtmosphereModel::get_properties: altitude is not finite "
                "(strict_envelope active)."));
        }
        const Scalar tol = config_.strict_envelope_tolerance_m;
        if (h < min_altitude_ - tol || h > max_altitude_ + tol) {
            JIHAD_THROW_OR_TRAP(std::out_of_range(
                std::string("AtmosphereModel::get_properties: altitude ") +
                std::to_string(h) + " m is outside the modelled ISA layer band "
                "[" + std::to_string(min_altitude_) + ", " +
                std::to_string(max_altitude_) + "] m geopotential "
                "(strict_envelope active; tolerance ±" +
                std::to_string(tol) + " m)."));
        }
    }
    if (h < min_altitude_) h = min_altitude_;
    else if (h > max_altitude_) h = max_altitude_;

    Scalar T = 0.0;
    Scalar P = 0.0;
    Scalar rho = 0.0;
    Scalar a = 0.0;
    Scalar molecular_weight = M_SEA_LEVEL;
    Scalar h_geopotential = 0.0;
    Scalar earth_radius_m = R_EARTH;
    Scalar surface_gravity_m_s2 = g0_lat_;
    if (table_.legacy_layered_enabled) {
        const LegacyThermoProperties legacy = evaluate_legacy_layered(h);
        T = legacy.temperature_K;
        P = legacy.pressure_Pa;
        rho = legacy.density_kg_m3;
        a = legacy.speed_of_sound_m_s;
        molecular_weight = legacy.molecular_weight_kg_kmol;
        h_geopotential = legacy.geopotential_altitude_m;
        earth_radius_m = legacy.earth_radius_m;
        surface_gravity_m_s2 = legacy.surface_gravity_m_s2;
    } else {
        T = linear_interp(table_.altitude_m, table_.temperature_K, h);
        P = linear_interp(table_.altitude_m, table_.pressure_Pa, h);
        rho = linear_interp(table_.altitude_m, table_.density_kg_m3, h);
        a = linear_interp(table_.altitude_m, table_.speed_of_sound_m_s, h);
    }

    // J-ENV-MSIS (Tier-2 MC): apply the uniform density bias AFTER interpolation
    // so the whole column is scaled consistently. ``density_offset_frac == 0.0``
    // (the default) leaves ``rho`` bit-exact (Rule #20). The multiplier is
    // guaranteed positive by the constructor envelope check. Note we deliberately
    // do NOT rescale P/T/a: this knob models a density-bias uncertainty (MSIS ±10 %
    // envelope, Picone 2002), not a thermodynamically consistent re-solve — the
    // surface-condition path (_apply_surface_conditions, Python) is the
    // consistent-re-solve model. Keeping them separate is intentional (Rule #34).
    if (config_.density_offset_frac != 0.0) {
        rho *= (1.0 + config_.density_offset_frac);
    }

    const Scalar ratio = earth_radius_m / (earth_radius_m + h);
    const Scalar g = surface_gravity_m_s2 * ratio * ratio;
    const Scalar mu = compute_dynamic_viscosity(T);

    Vector3 wind_ned = Vector3::Zero();
    if (config_.wind_override_enabled) {
        wind_ned[0] = config_.wind_override_speed *
                      std::cos(config_.wind_override_direction);
        wind_ned[1] = config_.wind_override_speed *
                      std::sin(config_.wind_override_direction);
        wind_ned[2] = 0.0;
    } else if (table_.has_wind && config_.wind_table_enabled) {
        wind_ned[0] = linear_interp(table_.altitude_m, table_.wind_north_m_s, h);
        wind_ned[1] = linear_interp(table_.altitude_m, table_.wind_east_m_s, h);
        wind_ned[2] = linear_interp(table_.altitude_m, table_.wind_down_m_s, h);
    }

    if (!table_.legacy_layered_enabled) {
        h_geopotential =
            (g0_lat_ / G0_STANDARD) * (R_EARTH * h) / (R_EARTH + h);
    }

    if (!table_.legacy_layered_enabled) {
        if (P > 1e-6 && rho > 1e-12) {
            molecular_weight = (rho * R_UNIVERSAL * T) / P;
            if (molecular_weight < 2.0) molecular_weight = 2.0;
            else if (molecular_weight > 40.0) molecular_weight = 40.0;
        } else {
            molecular_weight = M_SEA_LEVEL;
        }
    }

    return {T, P, rho, a, wind_ned, mu, g, molecular_weight, h_geopotential};
}

}  // namespace jihad::dynamics
