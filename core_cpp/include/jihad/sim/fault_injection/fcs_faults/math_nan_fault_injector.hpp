// SPDX-License-Identifier: Apache-2.0
// @req SR-FAULT-INJECTOR-FCS-NAN-001
// CATEGORY: design_only
//
// jihad/sim/fault_injection/fcs_faults/math_nan_fault_injector.hpp
//
// H.2 math_nan — J-FAULT.9.2 (Phase 9, 2026-06-07).
//
// Injects a NaN (Not-a-Number IEEE-754 special value) into a chosen
// SimSnapshot field at `t_start_s`. NaN has the catastrophic
// "infectious" property that ANY arithmetic touching it produces NaN
// (NaN + 5 = NaN, NaN * 0 = NaN), and ALL comparisons against NaN
// return false (NaN > 0 = false, NaN == NaN = false). This tests
// whether the downstream EKF + controller + allocator have Rule #12
// `isfinite()` sanitisation barriers that catch + recover BEFORE the
// actuator receives a NaN command.
//
// Target field selector (operator chooses one):
//
//   * Position   — corrupts SimSnapshot.pos_ned (Tests EKF position
//     gate. The healthy EKF should reject the corrupted measurement
//     via chi-squared gate + fall back to dead-reckoning until GPS
//     recovers.)
//
//   * Velocity   — corrupts SimSnapshot.vel_ned. Tests velocity
//     consistency check.
//
//   * Attitude   — corrupts SimSnapshot.quat. The most dangerous
//     target: the attitude feeds the controller directly, and a NaN
//     attitude command would saturate every fin actuator to its
//     extreme. The autopilot MUST have an attitude sanity check
//     (quaternion norm in [0.99, 1.01]) before consuming.
//
//   * AngularRate — corrupts SimSnapshot.omega_body. Tests the rate
//     gyro consistency check + integrator anti-windup.
//
// One-shot: corrupts exactly once at the trigger tick. The Simulator
// observes whether the NaN propagates to the actuator command (the
// failure mode) or is caught by a sanitisation barrier (the recovery
// path being tested).
//
// HONEST SCOPE (Rule #36):
//   * This injector mutates ONLY the SimSnapshot the EKF + controller
//     see. The underlying truth state vector is untouched (the
//     physical rocket cannot have a NaN position; it's a measurement
//     / estimation artefact).
//
// Rule compliance:
//   * Rule #12 — guards on isfinite(t) before activation.
//   * Rule #20 — deterministic: same t_start_s + target ⇒ same outcome.
//   * Rule #30 — apply_nan is a no-op when !is_active or after firing.

#pragma once

#include "jihad/common/types.hpp"
#include "jihad/sim/fault_injection/fcs_faults/i_fcs_fault_injector.hpp"

#include <cmath>
#include <string>
#include <string_view>

namespace jihad::sim::fault_injection::fcs_faults {

/// Which SimSnapshot field to poison.
enum class NanTarget : char {
    Position = 'P',
    Velocity = 'V',
    Attitude = 'A',
    AngularRate = 'R',
};

/// POD config (operator-supplied).
struct MathNanFault {
    Scalar t_start_s = 0.0;
    NanTarget target = NanTarget::Velocity;
};

class MathNanFaultInjector final : public IFcsFaultInjector {
public:
    explicit MathNanFaultInjector(const MathNanFault& cfg) noexcept : cfg_(cfg) {}

    // Out-of-line in `fcs_fault_manager.cpp` so we can include the
    // FULL `simulator.hpp` SimSnapshot definition there without a
    // header circular include (this injector header is pulled BY
    // simulator.hpp's include chain via the manager).
    void apply_nan(Scalar t_now_s, SimSnapshot& snap) noexcept override;

    void reset() noexcept override { fired_ = false; }

    [[nodiscard]] bool is_active(double t_now_s) const noexcept override {
        return std::isfinite(t_now_s) && t_now_s >= cfg_.t_start_s;
    }

    [[nodiscard]] std::string_view name() const noexcept override {
        return "math_nan";
    }
    [[nodiscard]] std::string describe() const override {
        const char target_char = static_cast<char>(cfg_.target);
        return std::string("H.2 math_nan — NaN injection at t_start_s target=") +
               target_char;
    }

    [[nodiscard]] const MathNanFault& cfg() const noexcept { return cfg_; }
    [[nodiscard]] bool has_fired() const noexcept { return fired_; }

private:
    MathNanFault cfg_;
    bool fired_ = false;
};

}  // namespace jihad::sim::fault_injection::fcs_faults
