// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional

//
// jihad/gnc/accel_to_attitude_autopilot.hpp — acceleration→attitude adapter.
//
// Rule #6: ships only when an attitude-regulator controller is the selected
// autopilot for a guided mission.
//
// PN / APN / optimal-PN guidance emit an ACCELERATION command (accel_cmd_ned).
// The attitude-regulator family — LqrController, SlidingModeController,
// HInfController, LinearMpcController, NonlinearMpcController — consumes ONLY a
// quat_cmd (an attitude). With no converter between the two, those controllers
// receive no command they understand and regulate to the CURRENT attitude
// (hold the launch attitude → never steer → miss). This thin wrapper applies the
// SAME accel→attitude conversion the PIDCascadeAutopilot already uses in its
// outer loop — quat_from_body_x(accel_cmd_ned, nav.quat) (see control.cpp) —
// then delegates to the inner attitude controller, so the proven conversion is
// SHARED (Rule #23), not duplicated across five controllers. INDI
// (dynamic-inversion) is NOT wrapped: it consumes an angular-acceleration
// command, a different bridge.
//
// @req SR-CTL-ACCEL-ATTITUDE-001 Rule #16 Rule #18 Rule #23

#pragma once

#include <memory>
#include <utility>

#include "jihad/gnc/control.hpp"   // AutopilotBackend, ControlCmd
#include "jihad/gnc/guidance.hpp"  // quat_from_body_x
#include "jihad/gnc/types.hpp"     // GuidanceCmd, NavState

namespace jihad::gnc {

class AccelToAttitudeAutopilot : public AutopilotBackend {
   public:
    explicit AccelToAttitudeAutopilot(std::shared_ptr<AutopilotBackend> inner)
        : inner_(std::move(inner)) {}

    ControlCmd compute(const NavState& nav, const GuidanceCmd& cmd,
                       int flight_phase) override {
        // Synthesise a quat_cmd only in the PN/APN case (acceleration command,
        // no attitude command). If an attitude / rate command is already
        // present, pass the command through untouched (the inner controller's
        // native path is preserved — bit-exact for an attitude-driven run).
        if (cmd.has_accel_cmd && !cmd.has_quat_cmd && inner_) {
            GuidanceCmd c = cmd;
            c.quat_cmd = quat_from_body_x(cmd.accel_cmd_ned, nav.quat);
            c.has_quat_cmd = true;
            return inner_->compute(nav, c, flight_phase);
        }
        return inner_ ? inner_->compute(nav, cmd, flight_phase) : ControlCmd{};
    }

    void reset() override {
        if (inner_) inner_->reset();
    }

    // Transparent: report the wrapped controller's id so the registry, the
    // acceptance report, and telemetry see "lqr" / "h-infinity" / ... unchanged.
    const char* name() const noexcept override {
        return inner_ ? inner_->name() : "accel-to-attitude";
    }

    AutopilotGuidanceInputContract guidance_input_contract(
        int flight_phase) const noexcept override {
        AutopilotGuidanceInputContract contract =
            inner_ ? inner_->guidance_input_contract(flight_phase)
                   : AutopilotGuidanceInputContract{};
        if (!guidance_output_domain_contains(
                contract.accepted_domains,
                GuidanceOutputDomain::AccelerationNed)) {
            contract.accepted_domains =
                contract.accepted_domains |
                GuidanceOutputDomain::AccelerationNed;
            if (contract.alternative_priority_count <
                kMaxGuidanceInputPriority) {
                // Preserve the inner controller's native-domain preference;
                // acceleration is the adapter fallback.
                contract.alternative_priority
                    [contract.alternative_priority_count++] =
                        GuidanceOutputDomain::AccelerationNed;
            }
        }
        return contract;
    }

    // J-GS.1.6 — expose the wrapped controller so a runtime gain-schedule
    // installer (Python-side ``_install_gain_schedule_if_available``) can
    // reach the inner LqrController / HInfController + call its
    // ``set_schedule(...)`` member AFTER the wrap is built. The wrap owns
    // the shared_ptr so returning a const reference keeps the
    // ref-count semantics simple at the call site.
    [[nodiscard]] const std::shared_ptr<AutopilotBackend>&
    inner_backend() const noexcept {
        return inner_;
    }

   private:
    std::shared_ptr<AutopilotBackend> inner_;
};

}  // namespace jihad::gnc
