/*
 *   Copyright (c) 2026
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// @req SR-RT-FLIGHT-TASKS-001 SR-PER-005 SR-GUI-REF-CONTRACT-001
// CATEGORY: flight_essential

// jihad/gnc/flight_pipeline.hpp
//
// Shared, scheduler-independent Guidance -> Autopilot -> Allocator executive.
// Simulation and firmware own their clocks, navigation inputs, zero-order-hold
// buffers and I/O; this class owns only the stage-order and authority contract.

#pragma once

#include "jihad/gnc/allocation.hpp"
#include "jihad/gnc/control.hpp"
#include "jihad/gnc/guidance.hpp"
#include "jihad/gnc/types.hpp"

#include <cstdint>
#include <optional>

namespace jihad::gnc {

enum class FlightPipelineStatus : std::uint8_t {
    Ok = 0,
    InvalidGuidanceContract = 1,
    InvalidGuidanceCommand = 2,
    InvalidAutopilotContract = 3,
    IncompatibleGuidanceInput = 4,
};

const char* flight_pipeline_status_name(FlightPipelineStatus status) noexcept;

// The command and the active authority contract are captured atomically after
// GuidanceLaw::compute(). Composite laws may transfer authority during compute,
// so querying the law again later (for example on a faster control task) is not
// equivalent to carrying this frame across the task boundary.
struct FlightGuidanceFrame {
    GuidanceCmd command{};
    GuidanceOutputDomain active_domains = GuidanceOutputDomain::Dynamic;
    GuidanceOutputComposition active_composition =
        GuidanceOutputComposition::None;
    GuidanceOutputDomain preferred_output_domain =
        GuidanceOutputDomain::Dynamic;
    bool valid = false;
};

// Control-layer augmentation is deliberately separate from GuidanceCmd's
// authority contract. The current on-board autothrottle uses this seam to pass
// its bounded thrust value to controllers without falsifying the guidance law's
// declared output domains.
struct FlightControlAugmentation {
    Scalar thrust_cmd = Scalar{0};
    bool has_thrust_cmd = false;
};

struct FlightPipelineExecution {
    FlightPipelineStatus status = FlightPipelineStatus::Ok;
    GuidanceOutputDomain selected_control_domain =
        GuidanceOutputDomain::Dynamic;
    bool controller_executed = false;
    bool allocator_executed = false;
    bool guidance_direct_fin = false;
    bool controller_direct_fin = false;

    [[nodiscard]] bool ok() const noexcept {
        return status == FlightPipelineStatus::Ok;
    }
};

class FlightPipeline {
   public:
    FlightPipeline(GuidanceLaw& guidance,
                   AutopilotBackend& autopilot,
                   ActuatorAllocator& allocator) noexcept
        : guidance_(&guidance), autopilot_(&autopilot), allocator_(&allocator) {}

    // Executes guidance once and captures the post-compute active contract.
    // Contract failures clear `out` and return a typed fail-closed status.
    FlightPipelineStatus run_guidance(
        const NavState& nav,
        const std::optional<TargetState>& target,
        FlightGuidanceFrame& out);

    // Executes the controller/allocator portion against caller-owned ZOH
    // buffers. A false fire flag retains the corresponding prior buffer. Direct
    // fin authority bypasses downstream stages exactly as it does in flight.
    FlightPipelineExecution run_control(
        const NavState& nav,
        const FlightGuidanceFrame& guidance,
        bool fire_controller,
        bool fire_allocator,
        ControlCmd& control_buffer,
        ActuatorCmd& actuator_buffer,
        const FlightControlAugmentation& augmentation = {});

   private:
    GuidanceLaw* guidance_;
    AutopilotBackend* autopilot_;
    ActuatorAllocator* allocator_;
};

}  // namespace jihad::gnc
