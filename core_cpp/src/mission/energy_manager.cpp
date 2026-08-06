// SPDX-License-Identifier: Apache-2.0
// jihad/mission/energy_manager.cpp — implementation.
//
// CATEGORY: design_only

#include "jihad/mission/energy_manager.hpp"

#include <algorithm>
#include <cmath>

namespace jihad::mission {

const char* disposal_strategy_name(DisposalStrategy s) noexcept {
    switch (s) {
        case DisposalStrategy::None:        return "none";
        case DisposalStrategy::Sturn:       return "sturn";
        case DisposalStrategy::PitchUp:     return "pitch_up";
        case DisposalStrategy::LateIgnition: return "late_ignition";
    }
    return "unknown";
}

DisposalSchedule plan_disposal(Scalar over_pct,
                                 Scalar max_q_margin,
                                 Scalar max_g_margin,
                                 Scalar tof_s,
                                 const MissionConstraints& cons) {
    DisposalSchedule sch;

    // Ignore tiny over-energy (< 0.5 %) — let guidance correct trim.
    if (over_pct < 0.005) {
        sch.strategy = DisposalStrategy::None;
        sch.feasible = true;
        return sch;
    }

    // SR-MIS-007 caps the maximum disposable over-energy at 15 %.
    if (over_pct > 0.15) {
        sch.strategy = DisposalStrategy::None;
        sch.feasible = false;
        sch.reason = "over-energy exceeds 15% — cannot dispose safely";
        return sch;
    }

    // Strategy selection:
    //   * Small over-energy (≤ 3 %): pitch-up brief maneuver during coast.
    //   * Medium (3-10 %): S-turn during coast.
    //   * Large (10-15 %): late ignition (assumes multi-stage; falls back
    //     to S-turn otherwise — caller decides if hardware supports it).
    if (over_pct <= 0.03) {
        sch.strategy = DisposalStrategy::PitchUp;
        sch.amplitude_rad = std::min(Scalar{8.0 * M_PI / 180.0},
                                       Scalar{30.0 * over_pct
                                                * M_PI / 180.0});
        sch.t_start_s = 0.20 * tof_s;
        sch.t_end_s   = 0.30 * tof_s;
    } else if (over_pct <= 0.10) {
        sch.strategy = DisposalStrategy::Sturn;
        // Cap amplitude at 30° — beyond that yaw rates exceed structural.
        sch.amplitude_rad = std::min(Scalar{30.0 * M_PI / 180.0},
                                       Scalar{15.0 + 200.0 * over_pct})
                              * M_PI / 180.0;
        sch.period_s = std::max(Scalar{20.0}, 0.1 * tof_s);
        sch.t_start_s = 0.15 * tof_s;
        sch.t_end_s   = 0.55 * tof_s;
    } else {
        sch.strategy = DisposalStrategy::LateIgnition;
        // No specific schedule — caller defers ignition by Δt computed
        // separately. We store amplitude_rad as Δt for now.
        sch.amplitude_rad = (over_pct - 0.10) * 50.0;   // ~ 5 s per % over 10
    }

    // Approximate Δv loss (m/s) — 30 % of over-energy gets bled.
    sch.predicted_dv_loss_mps = over_pct * 1000.0 * 0.30;

    // Constraint check.
    if (max_q_margin < 0.0 || max_g_margin < 0.0) {
        sch.feasible = false;
        sch.reason = "no margin available for disposal";
        return sch;
    }

    // S-turn pulls extra g — verify max_g_margin sufficient.
    if (sch.strategy == DisposalStrategy::Sturn) {
        const Scalar required_g = sch.amplitude_rad * 5.0;   // crude proxy
        if (required_g > max_g_margin) {
            sch.feasible = false;
            sch.reason = "S-turn exceeds available G margin";
        }
    }

    if (cons.max_g <= 0.0) {
        sch.feasible = false;
        sch.reason = "no structural G budget";
    }
    return sch;
}

}  // namespace jihad::mission
