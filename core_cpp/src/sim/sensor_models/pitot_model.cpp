/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// jihad/sim/sensor_models/pitot_model.cpp — pitot corruption + fault
// injection (the first .cpp file for PitotModel — pre-J-FAULT.1.8 the
// model was header-only-inline; the unique_ptr<IPitotFaultInjector>
// member added in J-FAULT.1.8 requires out-of-line ctor + dtor + move).
//
// CATEGORY: design_only
//
// J-FAULT.1.8 (Phase 1 sub-session 4 of 4, 2026-06-06) — symmetric
// mirror of baro_model.cpp's J-FAULT.1.7 wire-up. Fault injection
// hook landed AHEAD of the J-R7.9.6 noise + bias pipeline.

#include "jihad/sim/sensor_models/pitot_model.hpp"

// J-FAULT.1.8 — concrete injector header for the pitot_blocked fault.
#include "jihad/sim/fault_injection/sensor_faults/pitot_blocked_fault_injector.hpp"

namespace jihad::sim::sensor_models {

namespace fi_sensor = jihad::sim::fault_injection::sensor_faults;

PitotModel::PitotModel(PitotConfig cfg) : cfg_(cfg) {
    // J-FAULT.1.8 — build the blockage injector lazily from
    // cfg.blocked_fault. Null when unset (default identity path —
    // sample() skips the apply() call entirely, Rule #20 bit-exact).
    if (cfg_.blocked_fault.has_value()) {
        blocked_inj_ =
            std::make_unique<fi_sensor::PitotBlockedFaultInjector>(
                *cfg_.blocked_fault);
    }
}

// J-FAULT.1.8 — out-of-line destructor for unique_ptr-to-incomplete-type.
PitotModel::~PitotModel() = default;

// J-FAULT.1.8 — out-of-line move ctor/op (same reason as the dtor).
PitotModel::PitotModel(PitotModel&&) noexcept            = default;
PitotModel& PitotModel::operator=(PitotModel&&) noexcept = default;

PitotSample PitotModel::sample(Scalar t,
                               Scalar diff_pressure_truth_pa,
                               std::mt19937_64& /*rng*/) {
    // J-R7.9.5 passthrough — noise + bias + rate-gating pipeline
    // deferred to J-R7.9.6.
    PitotSample s;
    s.diff_pressure_pa = diff_pressure_truth_pa;
    s.is_new = true;

    // J-FAULT.1.8 — apply the blockage injector AFTER the passthrough
    // write. The blockage REPLACES the diff-pressure value (FORCE-VALUE
    // semantics, not additive), so any future noise pipeline that adds
    // sigma to the truth value before this point is OVERRIDDEN by the
    // blockage — which is the physically-honest behaviour (a blocked
    // static line doesn't get noisier, it just reads zero).
    if (blocked_inj_) blocked_inj_->apply(s, t);

    return s;
}

}  // namespace jihad::sim::sensor_models
