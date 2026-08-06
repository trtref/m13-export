/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// jihad/sim/sensor_models/baro_model.cpp — barometer corruption + fault
// injection (the first .cpp file for BaroModel — pre-J-FAULT.1.7 the
// model was header-only-inline; the unique_ptr<IBaroFaultInjector>
// member added in J-FAULT.1.7 requires out-of-line ctor + dtor + move
// because the injector type is only forward-declared in the header).
//
// CATEGORY: design_only
//
// J-FAULT.1.7 (Phase 1 sub-session 3 of 4, 2026-06-06) — fault wiring
// landed AHEAD of the J-R7.9.6 noise pipeline. The body still returns
// passthrough today; the fault injector apply() runs AFTER the
// passthrough write so when J-R7.9.6 adds rate-gating + noise the
// fault composes cleanly (same pattern as imu_model.cpp::ImuModel::corrupt
// where bias_walk runs FIRST in the IMU corruption chain).

#include "jihad/sim/sensor_models/baro_model.hpp"

// J-FAULT.1.7 — concrete injector header for the baro_drift fault.
// Provides the complete IBaroFaultInjector type needed by
// std::unique_ptr's destructor + std::make_unique<...> in the ctor.
#include "jihad/sim/fault_injection/sensor_faults/baro_drift_fault_injector.hpp"

namespace jihad::sim::sensor_models {

namespace fi_sensor = jihad::sim::fault_injection::sensor_faults;

namespace {
// Sea-level barometric altitude sensitivity |dh/dp| = 1/(ρ0·g0), used ONLY to
// propagate the single pressure-noise draw into a self-consistent altitude
// perturbation on this design_only sim sensor (a +dp over-pressure reads as a
// LOWER altitude). ρ0 = 1.225 kg/m³ (ISA sea level), g0 = 9.80665 m/s². This is
// a LOCAL hydrostatic slope constant — NOT the exp(−h/H) scale-height fit the
// J-ATM-UNIFY plan is retiring; the exact altitude-dependent pressure→altitude
// inversion belongs to the EKF/atmosphere consumer, not a datasheet corruption
// model (Rule #25 named constant + rationale).
constexpr Scalar kBaroAltPerPa_m =
    Scalar{1.0} / (Scalar{1.225} * Scalar{9.80665});  // ≈ 0.08324 m/Pa
}  // namespace

BaroModel::BaroModel(BaroConfig cfg) : cfg_(cfg) {
    // J-FAULT.1.7 — build the drift injector lazily from cfg.drift_fault.
    // Null when cfg.drift_fault is unset (default identity path — sample()
    // skips the apply() call entirely, Rule #20 bit-exact).
    if (cfg_.drift_fault.has_value()) {
        drift_inj_ =
            std::make_unique<fi_sensor::BaroDriftFaultInjector>(
                *cfg_.drift_fault);
    }
}

// J-FAULT.1.7 — out-of-line destructor for unique_ptr-to-incomplete-type.
BaroModel::~BaroModel() = default;

// J-FAULT.1.7 — out-of-line move ctor/op (same reason as the dtor).
BaroModel::BaroModel(BaroModel&&) noexcept            = default;
BaroModel& BaroModel::operator=(BaroModel&&) noexcept = default;

BaroSample BaroModel::sample(Scalar t,
                             Scalar pressure_truth_pa,
                             Scalar altitude_truth_m,
                             std::mt19937_64& rng) {
    // Rate-gating (J-ATM-UNIFY.5.2a): when update_hz > 0 hold the previously
    // emitted reading between updates (is_new=false) — the sensor cadence.
    // update_hz == 0 ⇒ emit every tick. Rule #20 bit-exact: with update_hz==0
    // AND noise_rms_pa==0 the model is byte-identical to the J-R7.9.5
    // passthrough (gauss(rng, 0) advances nothing).
    if (cfg_.update_hz > Scalar{0} && has_emitted_) {
        const Scalar period_s = Scalar{1.0} / cfg_.update_hz;
        if ((t - last_emit_t_) < period_s) {
            BaroSample held = last_sample_;
            held.is_new = false;
            // The drift fault tracks wall-time even on a held (cached) read.
            if (drift_inj_) drift_inj_->apply(held, t);
            return held;
        }
    }

    // ONE physical noise draw on the pressure channel, propagated to the
    // altitude channel via the local hydrostatic slope so the reading is
    // self-consistent (Rule #20: gauss returns 0 + no draw when sigma == 0).
    const Scalar dp_pa = gauss(rng, cfg_.noise_rms_pa);

    BaroSample s;
    s.pressure_pa = pressure_truth_pa + dp_pa;
    s.altitude_m  = altitude_truth_m - kBaroAltPerPa_m * dp_pa;
    s.is_new = true;

    // J-FAULT.1.7 — the drift injector runs LAST (matches imu_model
    // composition order), observing the fully-noised sample.
    if (drift_inj_) drift_inj_->apply(s, t);

    if (cfg_.update_hz > Scalar{0}) {
        last_sample_ = s;
        last_emit_t_ = t;
        has_emitted_ = true;
    }
    return s;
}

}  // namespace jihad::sim::sensor_models
