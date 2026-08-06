// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential
// embedded/adapter/gnc_pipeline_adapter.hpp — GNC ↔ HAL bridge.
// @req SR-HAL-005
// @req SR-PER-005
//
// The only translation unit that links both `jihad_core` (core_cpp/) and
// `jihad_hal` (embedded/).  See ../README.md for the rationale.
//
// Lifecycle:
//   1. Construct with shared_ptr to four GNC backends (nav/guid/ctrl/alloc).
//   2. Optionally `set_target()` and `set_flight_phase()` (re-callable).
//   3. Pass `hooks()` to a `SensorPipeline`.
//   4. Call `pipeline.step()` from the scheduler tick.
//
// Threading: the adapter is single-threaded.  All four hooks must run on
// the same thread that owns the SensorPipeline.

#pragma once

#include <memory>
#include <optional>

#include "embedded/bus/sensor_pipeline.hpp"
#include "embedded/hal/hal_factory.hpp"

#include "jihad/gnc/types.hpp"
#include "jihad/gnc/navigation.hpp"
#include "jihad/gnc/guidance.hpp"
#include "jihad/gnc/control.hpp"
#include "jihad/gnc/allocation.hpp"

namespace jihad::adapter {

class GncPipelineAdapter {
public:
    GncPipelineAdapter(
        std::shared_ptr<gnc::NavigationBackend> nav,
        std::shared_ptr<gnc::GuidanceLaw>       guidance,
        std::shared_ptr<gnc::AutopilotBackend>  control,
        std::shared_ptr<gnc::ActuatorAllocator> allocation);

    // Optional target / phase setters.  Safe to call between `step()`
    // invocations.  Not safe from another thread.
    void set_target(const gnc::TargetState& t)  { target_ = t; }
    void clear_target()                         { target_.reset(); }
    void set_flight_phase(int phase)            { phase_ = phase; }

    // Returns hooks bound to *this*.  The struct stores function pointers
    // that thunk into member methods via `user_data = this`.  The bound
    // hooks remain valid for the lifetime of the adapter.
    bus::PipelineHooks hooks();

    // Latched state — useful for telemetry / debugging.  Always reflects
    // the last successful step().  Returned by value (cheap copy).
    const gnc::NavState&       last_nav_state()    const { return nav_state_; }
    const gnc::GuidanceCmd&    last_guidance()     const { return guidance_; }
    const gnc::ControlCmd&     last_control()      const { return control_; }
    const gnc::ActuatorCmd&    last_actuator()     const { return actuator_; }
    const hal::ServoCommand&   last_servo_cmd()    const { return servo_cmd_; }

    // Counter monotonically increased every successful allocate-pass.
    uint64_t cycle() const { return cycle_; }

private:
    static void update_nav_thunk(const hal::ImuSample&,
                                 const hal::GpsFix&,
                                 const hal::BaroSample&,
                                 void* ud);
    static void compute_guidance_thunk(void* ud);
    static void compute_control_thunk(void* ud);
    static void allocate_thunk(hal::ServoCommand* out, void* ud);

    void on_sensors_(const hal::ImuSample&,
                     const hal::GpsFix&,
                     const hal::BaroSample&);
    void on_guidance_();
    void on_control_();
    void on_allocate_(hal::ServoCommand* out);

    // GNC stack (owned via shared_ptr; reusable across adapters or sims).
    std::shared_ptr<gnc::NavigationBackend> nav_;
    std::shared_ptr<gnc::GuidanceLaw>       guid_;
    std::shared_ptr<gnc::AutopilotBackend>  ctrl_;
    std::shared_ptr<gnc::ActuatorAllocator> alloc_;

    // Latched state between hooks.  Each `step()` of the pipeline writes
    // these in order: nav → guidance → control → allocation.
    gnc::SimSnapshot snap_ {};
    gnc::NavState    nav_state_ {};
    gnc::GuidanceCmd guidance_ {};
    gnc::ControlCmd  control_ {};
    gnc::ActuatorCmd actuator_ {};
    hal::ServoCommand servo_cmd_ {};

    std::optional<gnc::TargetState> target_;
    int       phase_ {0};
    uint64_t  cycle_ {0};
    double    sim_time_s_ {0.0};
    double previous_scheduler_q_dynamic_pa_ {0.0};
    bool has_previous_scheduler_q_dynamic_pa_ {false};
};

}  // namespace jihad::adapter
