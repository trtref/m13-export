// SPDX-License-Identifier: Apache-2.0
// jihad/mission/boost_cutoff.cpp — implementation.
//
// CATEGORY: design_only

#include "jihad/mission/boost_cutoff.hpp"

#include <algorithm>
#include <cmath>

namespace jihad::mission {

const char* cutoff_mode_name(CutoffMode m) noexcept {
    switch (m) {
        case CutoffMode::Mass:     return "mass";
        case CutoffMode::Velocity: return "velocity";
        case CutoffMode::Gamma:    return "gamma";
        case CutoffMode::Ibar:     return "ibar";
    }
    return "unknown";
}

CutoffSpec pick_cutoff(const LaunchParams& tgt,
                        Scalar initial_mass_kg,
                        Scalar propellant_mass_kg,
                        Scalar total_impulse_ns,
                        bool prefer_gamma) {
    CutoffSpec out;

    // Always populate every field so guidance can use any criterion.
    out.target_velocity_mps = tgt.v_cutoff_mps;
    out.target_gamma_rad    = tgt.gamma_cutoff_rad;
    // Mass remaining at cutoff = initial mass − propellant burned.
    // For a propellant-mass target, we need:
    //   propellant_remaining = propellant_mass − propellant_burned
    // For velocity target, propellant_burned ≈ Tsiolkovsky:
    //   m_burned = m_init × (1 − exp(-v / Isp·g₀))
    constexpr Scalar ISP_TYPICAL_S = 230.0;
    constexpr Scalar G0 = jihad::constants::G0;
    if (propellant_mass_kg > 0.0 && initial_mass_kg > 0.0) {
        const Scalar dv = std::max(Scalar{0.0}, tgt.v_cutoff_mps);
        const Scalar mass_ratio = std::exp(-dv / (ISP_TYPICAL_S * G0));
        const Scalar mass_at_cutoff = initial_mass_kg * mass_ratio;
        const Scalar prop_burned = std::max(Scalar{0.0},
                                                initial_mass_kg - mass_at_cutoff);
        out.target_propellant_remaining_kg = std::max(
            Scalar{0.0}, propellant_mass_kg - prop_burned);
    } else {
        out.target_propellant_remaining_kg = 0.0;
    }
    // Impulse target: total_impulse_ns × velocity_fraction.
    if (total_impulse_ns > 0.0 && tgt.v_cutoff_mps > 0.0) {
        // Approximate Δv = I_total / m_avg → fraction needed = v / Δv_max.
        const Scalar m_avg = initial_mass_kg
                              - 0.5 * propellant_mass_kg;
        const Scalar dv_max = total_impulse_ns
                                 / std::max(m_avg, Scalar{1.0});
        const Scalar frac = std::clamp(tgt.v_cutoff_mps / std::max(dv_max,
                                                                       Scalar{1.0}),
                                          Scalar{0.0}, Scalar{1.0});
        out.target_impulse_ns = total_impulse_ns * frac;
    } else {
        out.target_impulse_ns = 0.0;
    }

    // Mode selection.
    if (prefer_gamma) {
        out.mode = CutoffMode::Gamma;
    } else if (tgt.v_cutoff_mps <= 0.0) {
        out.mode = CutoffMode::Mass;
    } else if (out.target_propellant_remaining_kg <= 0.0
                && propellant_mass_kg > 0.0) {
        // Velocity target unreachable with available propellant → mass mode.
        out.mode = CutoffMode::Mass;
    } else {
        out.mode = CutoffMode::Velocity;
    }
    return out;
}

bool cutoff_reached(const CutoffSpec& spec,
                     Scalar live_speed,
                     Scalar live_gamma,
                     Scalar live_prop_remaining,
                     Scalar live_impulse) {
    switch (spec.mode) {
        case CutoffMode::Velocity:
            return live_speed >= spec.target_velocity_mps;
        case CutoffMode::Gamma:
            // Gamma target reached when descending past target γ. Use
            // *less than or equal* because flight-path angle decreases
            // during ascent for lofted trajectories.
            return live_gamma <= spec.target_gamma_rad;
        case CutoffMode::Mass:
            return live_prop_remaining
                    <= spec.target_propellant_remaining_kg;
        case CutoffMode::Ibar:
            return live_impulse >= spec.target_impulse_ns;
    }
    return false;
}

}  // namespace jihad::mission
