// SPDX-License-Identifier: Apache-2.0
// @req SR-PER-005, SR-TIM-001
// CATEGORY: design_only

// jihad/dynamics/contracts/actuator_model_contract.hpp
//
//
// Liskov contract for ActuatorModel implementations (Rule #30). Every class
// that derives from `jihad::dynamics::ActuatorModel` (ActuatorWithBacklash,
// SecondOrderActuatorModel, and any future variants) MUST satisfy each
// invariant defined here.
//
// Enforced via TYPED_TEST in
// `core_cpp/tests/interfaces/test_actuator_model_contract.cpp`.

#pragma once

#include "jihad/dynamics/actuator.hpp"
#include "jihad/common/types.hpp"

#include <cmath>
#include <limits>
#include <string>
#include <vector>

namespace jihad::dynamics::contracts {

// ---------------------------------------------------------------------------
// Tolerances (Rule #25)
// ---------------------------------------------------------------------------
// Rate-limit slack: actual rate may slightly exceed limit due to encoder
// quantization + sub-tick interpolation; 5% tolerance accommodates this.
inline constexpr Scalar kRateLimitSlackPct  = 0.05;

// ---------------------------------------------------------------------------
// ActuatorModel Contract — 8 invariants
// ---------------------------------------------------------------------------
//
// I1. update() returns a vector with size == n_actuators().
// I2. Each output component within [delta_min(), delta_max()] (saturation).
// I3. Each output component finite (no NaN, no Inf).
// I4. Rate limit honored: |delta_current[i] - prev_delta[i]| / dt ≤
//     rate_max() * (1 + kRateLimitSlackPct).
// I5. get_feedback() size == n_actuators() and components match delta_current()
//     up to encoder_resolution_rad() quantization.
// I6. Adversarial NaN input → output finite (clamped to saturation OR rejected).
// I7. Determinism (Rule #20): same (delta_cmd, dt) sequence → same output sequence.
// I8. After many ticks (e.g. 1000) with zero command → settles within 0.1 rad
//     of zero (no NaN accumulation, no drift).
//
// ---------------------------------------------------------------------------

// I1 — output size.
inline bool output_size_matches(const std::vector<Scalar>& out, int n_actuators) noexcept {
    return static_cast<int>(out.size()) == n_actuators;
}

// I2 — output within saturation.
inline bool output_within_saturation(const std::vector<Scalar>& out,
                                     Scalar delta_min, Scalar delta_max) noexcept {
    for (auto v : out) {
        if (v < delta_min || v > delta_max) return false;
    }
    return true;
}

// I3 — output finite.
inline bool output_all_finite(const std::vector<Scalar>& out) noexcept {
    for (auto v : out) {
        if (!std::isfinite(v)) return false;
    }
    return true;
}

// I4 — rate-limit honored (with slack).
inline bool rate_limit_honored(const std::vector<Scalar>& prev,
                               const std::vector<Scalar>& curr,
                               Scalar dt, Scalar rate_max) noexcept {
    if (prev.size() != curr.size() || dt <= 0.0) return false;
    const Scalar bound = rate_max * (1.0 + kRateLimitSlackPct);
    for (size_t i = 0; i < prev.size(); ++i) {
        const Scalar rate = std::abs(curr[i] - prev[i]) / dt;
        if (rate > bound) return false;
    }
    return true;
}

// I5 — feedback matches state within encoder resolution.
inline bool feedback_matches_state(const std::vector<Scalar>& feedback,
                                   const std::vector<Scalar>& state,
                                   Scalar encoder_resolution_rad) noexcept {
    if (feedback.size() != state.size()) return false;
    // If encoder_resolution == 0, exact match expected; else within 1 LSB.
    const Scalar tol = (encoder_resolution_rad > 0.0) ? encoder_resolution_rad : 1.0e-15;
    for (size_t i = 0; i < state.size(); ++i) {
        if (std::abs(feedback[i] - state[i]) > tol) return false;
    }
    return true;
}

struct ContractViolation {
    bool any_failed = false;
    std::string first_failure;

    void fail(const char* msg) {
        if (!any_failed) {
            first_failure = msg;
            any_failed = true;
        }
    }
};

inline ContractViolation check_actuator_invariants(const ActuatorModel& model,
                                                   const std::vector<Scalar>& out) {
    ContractViolation v;
    if (!output_size_matches(out, model.n_actuators()))
        v.fail("I1: output size != n_actuators()");
    if (!output_all_finite(out))
        v.fail("I3: output contains non-finite component");
    if (!output_within_saturation(out, model.delta_min(), model.delta_max()))
        v.fail("I2: output outside [delta_min, delta_max]");
    return v;
}

// Canonical config for tests — 4 fins, ±15°, 300°/s.
inline ActuatorConfig make_canonical_config() {
    ActuatorConfig c;
    c.tau_servo = 0.025;
    c.n_actuators = 4;
    c.delta_max = 15.0 * 0.017453292519943295;
    c.delta_min = -15.0 * 0.017453292519943295;
    c.rate_max  = 300.0 * 0.017453292519943295;
    c.encoder_resolution_rad = 0.0;
    return c;
}

// Canonical zero command — 4 fins commanded to zero.
inline std::vector<Scalar> make_zero_command(int n_actuators) {
    return std::vector<Scalar>(static_cast<size_t>(n_actuators), 0.0);
}

// Adversarial NaN command — Rule #12 fixture.
inline std::vector<Scalar> make_adversarial_command(int n_actuators) {
    std::vector<Scalar> cmd(static_cast<size_t>(n_actuators), 0.0);
    cmd[0] = std::numeric_limits<Scalar>::quiet_NaN();
    return cmd;
}

}  // namespace jihad::dynamics::contracts
