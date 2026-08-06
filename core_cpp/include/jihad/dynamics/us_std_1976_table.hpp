/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential

// jihad/dynamics/us_std_1976_table.hpp — single source of truth for the
// truncated 7-point US Standard Atmosphere 1976 table.
//
// F8 closure (Rule #23 shared-helper-first + Rule #64 cross-language parity +
// Rule #108 physical-truth single-source): before this header the identical
// 7-point grid was hand-copied in THREE production sites —
//   core_cpp/include/jihad/sim/default_sim_factory.hpp
//   core_cpp/include/jihad/fleet/rocket_simulator_factory.hpp
//   py_glue/m13_py/server/presets.py (_STD_* module constants)
// — with no cross-pinning test, so a one-digit edit in any copy would drift
// silently. Both C++ factories now build their AtmosphereModel from this
// header; the Python copy is pinned against these values by
// py_glue/tests/test_us_std_table_parity.py, and the web HUD fallback
// (web/src/lib/atmosphere/index.ts EarthIsa1976) interpolates the same grid.
//
// Source: US Standard Atmosphere 1976 (NASA-TM-X-74335), sampled at
// {0, 1, 5, 10, 20, 50, 100} km. Values are the exact literals the legacy
// factories carried (bit-exact, Rule #20).

#pragma once

#include "jihad/dynamics/atmosphere.hpp"

#include <array>

namespace jihad::dynamics {

// Column arrays — exposed individually so tests (C++ and, via pybind probes,
// Python) can pin each column without constructing a model.
inline constexpr std::array<Scalar, 7> kUsStd1976AltitudeM = {
    0.0, 1000.0, 5000.0, 10000.0, 20000.0, 50000.0, 100000.0};
inline constexpr std::array<Scalar, 7> kUsStd1976PressurePa = {
    101325.0, 89876.0, 54048.0, 26500.0, 5529.3, 79.78, 0.032};
inline constexpr std::array<Scalar, 7> kUsStd1976TemperatureK = {
    288.15, 281.65, 255.65, 223.15, 216.65, 270.65, 195.08};
inline constexpr std::array<Scalar, 7> kUsStd1976DensityKgM3 = {
    1.225, 1.1117, 0.7364, 0.4135, 0.0889, 0.001027, 5.6e-7};
inline constexpr std::array<Scalar, 7> kUsStd1976SpeedOfSoundMS = {
    340.29, 336.43, 320.55, 299.53, 295.07, 329.80, 280.0};

/// Build the truncated US-Std-1976 AtmosphereTable (7 rows, no wind columns).
inline AtmosphereTable make_us_std_1976_table() {
    AtmosphereTable t;
    t.altitude_m.assign(kUsStd1976AltitudeM.begin(),
                        kUsStd1976AltitudeM.end());
    t.pressure_Pa.assign(kUsStd1976PressurePa.begin(),
                         kUsStd1976PressurePa.end());
    t.temperature_K.assign(kUsStd1976TemperatureK.begin(),
                           kUsStd1976TemperatureK.end());
    t.density_kg_m3.assign(kUsStd1976DensityKgM3.begin(),
                           kUsStd1976DensityKgM3.end());
    t.speed_of_sound_m_s.assign(kUsStd1976SpeedOfSoundMS.begin(),
                                kUsStd1976SpeedOfSoundMS.end());
    return t;
}

/// Linear interpolation of the US-Std-1976 density column at ``altitude_m``,
/// clamped at the table ends. Mirrors ``AtmosphereModel::linear_interp``
/// semantics for the density column only — a cheap hook for consumers that
/// need ρ(h) without constructing a full model (e.g. the baro noise Pa→m
/// conversion in the Kalman wrappers, F10 closure).
inline Scalar us_std_1976_density_kg_m3(Scalar altitude_m) {
    const auto& alt = kUsStd1976AltitudeM;
    const auto& rho = kUsStd1976DensityKgM3;
    if (altitude_m <= alt.front()) return rho.front();
    if (altitude_m >= alt.back()) return rho.back();
    for (std::size_t i = 1; i < alt.size(); ++i) {
        if (altitude_m <= alt[i]) {
            const Scalar f = (altitude_m - alt[i - 1]) / (alt[i] - alt[i - 1]);
            return rho[i - 1] + f * (rho[i] - rho[i - 1]);
        }
    }
    return rho.back();
}

}  // namespace jihad::dynamics
