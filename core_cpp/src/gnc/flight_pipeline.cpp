/*
 *   Copyright (c) 2026
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// @req SR-RT-FLIGHT-TASKS-001 SR-PER-005 SR-GUI-REF-CONTRACT-001
// CATEGORY: flight_essential

// jihad/gnc/flight_pipeline.cpp

#include "jihad/gnc/flight_pipeline.hpp"

#include <cstddef>

namespace jihad::gnc {

namespace {

bool raw_command_matches_contract(
    const GuidanceCmd& command,
    GuidanceOutputDomain domains,
    GuidanceOutputComposition composition) noexcept {
    const GuidanceOutputDomain present =
        guidance_command_output_domains(command);
    if (domains == GuidanceOutputDomain::Dynamic) {
        return present == GuidanceOutputDomain::Dynamic;
    }
    if (present == GuidanceOutputDomain::Dynamic) {
        // A gated or not-yet-active law may intentionally coast.
        return true;
    }
    if ((present & domains) == GuidanceOutputDomain::Dynamic) {
        return false;
    }
    return composition != GuidanceOutputComposition::Compound ||
           (present & domains) == domains;
}

bool canonical_frame_is_valid(const FlightGuidanceFrame& frame) noexcept {
    if (!frame.valid ||
        !guidance_output_contract_is_valid(
            frame.active_domains, frame.active_composition,
            frame.preferred_output_domain)) {
        return false;
    }
    const GuidanceOutputDomain present =
        guidance_command_output_domains(frame.command);
    return guidance_output_domain_is_valid(present) &&
           guidance_output_domain_is_subset(present, frame.active_domains) &&
           (frame.active_composition != GuidanceOutputComposition::Compound ||
            present == GuidanceOutputDomain::Dynamic ||
            present == frame.active_domains);
}

FlightPipelineStatus select_controller_domain(
    const AutopilotGuidanceInputContract& controller,
    const FlightGuidanceFrame& frame,
    GuidanceOutputDomain available,
    GuidanceOutputDomain& selected) noexcept {
    selected = GuidanceOutputDomain::Dynamic;
    if (!autopilot_guidance_input_contract_is_valid(controller)) {
        return FlightPipelineStatus::InvalidAutopilotContract;
    }
    if (!guidance_output_composition_matches_domains(
            frame.active_domains, frame.active_composition) ||
        !guidance_output_domain_is_valid(available) ||
        !guidance_output_domain_is_subset(available, frame.active_domains)) {
        return FlightPipelineStatus::InvalidGuidanceCommand;
    }
    if (frame.active_composition == GuidanceOutputComposition::None) {
        return available == GuidanceOutputDomain::Dynamic
                   ? FlightPipelineStatus::Ok
                   : FlightPipelineStatus::InvalidGuidanceCommand;
    }
    if (available == GuidanceOutputDomain::Dynamic) {
        return FlightPipelineStatus::IncompatibleGuidanceInput;
    }
    if (frame.active_composition == GuidanceOutputComposition::Single) {
        if (available != frame.active_domains ||
            !guidance_output_domain_is_subset(
                frame.active_domains, controller.accepted_domains)) {
            return FlightPipelineStatus::IncompatibleGuidanceInput;
        }
        selected = frame.active_domains;
        return FlightPipelineStatus::Ok;
    }
    if (frame.active_composition ==
        GuidanceOutputComposition::Alternatives) {
        for (std::size_t i = 0u;
             i < static_cast<std::size_t>(
                     controller.alternative_priority_count);
             ++i) {
            const GuidanceOutputDomain candidate =
                controller.alternative_priority[i];
            if (guidance_output_domain_contains(frame.active_domains,
                                                candidate) &&
                guidance_output_domain_contains(available, candidate)) {
                selected = candidate;
                return FlightPipelineStatus::Ok;
            }
        }
        return FlightPipelineStatus::IncompatibleGuidanceInput;
    }
    if (frame.active_composition == GuidanceOutputComposition::Compound &&
        controller.accepted_compound_domains == frame.active_domains &&
        available == frame.active_domains) {
        selected = frame.active_domains;
        return FlightPipelineStatus::Ok;
    }
    return FlightPipelineStatus::IncompatibleGuidanceInput;
}

}  // namespace

const char* flight_pipeline_status_name(FlightPipelineStatus status) noexcept {
    switch (status) {
        case FlightPipelineStatus::Ok:
            return "ok";
        case FlightPipelineStatus::InvalidGuidanceContract:
            return "invalid_guidance_contract";
        case FlightPipelineStatus::InvalidGuidanceCommand:
            return "invalid_guidance_command";
        case FlightPipelineStatus::InvalidAutopilotContract:
            return "invalid_autopilot_contract";
        case FlightPipelineStatus::IncompatibleGuidanceInput:
            return "incompatible_guidance_input";
    }
    return "invalid_status";
}

FlightPipelineStatus FlightPipeline::run_guidance(
    const NavState& nav,
    const std::optional<TargetState>& target,
    FlightGuidanceFrame& out) {
    const GuidanceCmd raw =
        guidance_->compute(nav, target, nav.flight_phase);

    // Query only after compute: a phase program may transfer authority inside
    // that call. These values travel with the command to the faster task.
    const GuidanceOutputDomain domains = guidance_->active_output_domain();
    const GuidanceOutputComposition composition =
        guidance_->active_output_composition();
    const GuidanceOutputDomain preferred =
        guidance_->active_preferred_output_domain();

    if (!guidance_output_contract_is_valid(domains, composition, preferred)) {
        out = FlightGuidanceFrame{};
        return FlightPipelineStatus::InvalidGuidanceContract;
    }
    if (!raw_command_matches_contract(raw, domains, composition)) {
        out = FlightGuidanceFrame{};
        return FlightPipelineStatus::InvalidGuidanceCommand;
    }

    out.command = canonicalize_guidance_command(raw, domains, composition);
    out.active_domains = domains;
    out.active_composition = composition;
    out.preferred_output_domain = preferred;
    out.valid = true;
    return FlightPipelineStatus::Ok;
}

FlightPipelineExecution FlightPipeline::run_control(
    const NavState& nav,
    const FlightGuidanceFrame& guidance,
    bool fire_controller,
    bool fire_allocator,
    ControlCmd& control_buffer,
    ActuatorCmd& actuator_buffer,
    const FlightControlAugmentation& augmentation) {
    FlightPipelineExecution result;
    if (!canonical_frame_is_valid(guidance)) {
        result.status = FlightPipelineStatus::InvalidGuidanceCommand;
        return result;
    }

    // Guidance direct-fin authority owns the actuator surface and bypasses
    // both downstream stages. Preserve non-fin actuator channels exactly as
    // the historical ClosedLoopRunner branch did.
    if (guidance.command.has_fin_cmd_direct) {
        actuator_buffer.fin_deflections = guidance.command.fin_cmd_direct;
        control_buffer.moment_body = StoredVec3::Zero();
        control_buffer.saturated = false;
        result.guidance_direct_fin = true;
        return result;
    }

    if (fire_controller) {
        const GuidanceOutputDomain available =
            guidance_command_output_domains(guidance.command);
        GuidanceCmd controller_command = guidance.command;
        if (available != GuidanceOutputDomain::Dynamic) {
            const AutopilotGuidanceInputContract input_contract =
                autopilot_->guidance_input_contract(nav.flight_phase);
            result.status = select_controller_domain(
                input_contract, guidance, available,
                result.selected_control_domain);
            if (!result.ok()) {
                return result;
            }
            controller_command = canonicalize_guidance_command(
                guidance.command, guidance.active_domains,
                guidance.active_composition,
                guidance.active_composition ==
                        GuidanceOutputComposition::Alternatives
                    ? result.selected_control_domain
                    : GuidanceOutputDomain::Dynamic);
        }
        if (augmentation.has_thrust_cmd) {
            controller_command.thrust_cmd = augmentation.thrust_cmd;
            controller_command.has_thrust_cmd = true;
        }
        control_buffer = autopilot_->compute(
            nav, controller_command, nav.flight_phase);
        result.controller_executed = true;
    }

    if (control_buffer.has_fin_cmd_direct) {
        actuator_buffer.fin_deflections = control_buffer.fin_cmd_direct;
        result.controller_direct_fin = true;
    } else if (fire_allocator) {
        actuator_buffer = allocator_->allocate(control_buffer, nav);
        result.allocator_executed = true;
    }
    return result;
}

}  // namespace jihad::gnc
