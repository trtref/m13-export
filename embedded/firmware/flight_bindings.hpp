// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential
// embedded/firmware/flight_bindings.hpp
// @req SR-RT-FLIGHT-TASKS-001
// @req SR-DEP-001
// @req SR-FLIGHT-PACKAGE-002
// @req SR-CTL-LQR-FLIGHT-READY-001
// Production GNC binding boundary. It accepts only a decoded, independently
// signed FlightGnc runtime package. Design vehicles, simulation scenarios,
// operational missions, event plans, hardware bindings, and retired aggregate
// payloads are not representable in this API. Unknown or unavailable backends
// leave a required binding null so registration fails closed.

#pragma once

#include <cstddef>
#include <cstdint>
#include <memory>

#include "hal/i_seeker.hpp"
#include "jihad/gnc/allocation.hpp"
#include "jihad/gnc/control.hpp"
#include "jihad/gnc/guidance.hpp"
#include "jihad/gnc/navigation.hpp"
#include "jihad/runtime/actuator_sink.hpp"
#include "jihad/runtime/flight_tasks.hpp"
#include "jihad/runtime/flight_package_semantic_adapter.hpp"
#include "jihad/runtime/seeker_source.hpp"

namespace jihad::firmware {

enum class GainScheduleBindStatus : std::uint8_t {
    NotRequested = 0u,
    Ready,
    Missing,
    BackendMismatch,
    FormatMismatch,
    LengthRejected,
    DigestRejected,
    TimingRejected,
    TableRejected,
    ScheduleRejected,
};

// ---------------------------------------------------------------------------
// Dispatch diagnostic — populated by build_flight_bindings to tell the
// caller WHICH dispatch path each axis took. The 4 fields record the id
// that was used to construct each backend; on a successful dispatch they
// match the selected FlightGncPackage backend ids. Unknown or unavailable
// ids leave the corresponding required binding null and block arming.
//
// Field `fallback_count` counts how many axes fell back (range [0, 4]).
// Zero on a fully matched dispatch.
// ---------------------------------------------------------------------------
struct DispatchReport {
    char nav_id[runtime::kSemanticIdBytes]       = "passthrough";
    char guidance_id[runtime::kSemanticIdBytes]  = "passthrough";
    char autopilot_id[runtime::kSemanticIdBytes] = "passthrough";
    char allocator_id[runtime::kSemanticIdBytes] = "passthrough";
    int  fallback_count                                = 0;

    // Actuation is a required physical binding. A missing driver leaves the
    // sink null (never a fabricated adapter around nullptr). A non-measured
    // feedback path is reported separately so the registrar can refuse the
    // physical flight path while command-echo hardware remains testable.
    bool actuator_driver_missing = false;
    bool actuator_feedback_unverified = false;

    // J-SEEKER-ACTIVATION — the HAL DRIVER id `dispatch_seeker` resolved
    // for `FlightGncPackage.seeker.kind` (for example gimbal_ir_serial).
    // Sized to `kBackendIdCap` (32) like the other dispatch-report ids —
    // the resolved DRIVER id can be longer than the seeker KIND id (the
    // longest driver id "gimbal_ir_serial" is 16 chars, > the longest kind
    // "RF_semi_active" = 14). Empty when the package has no seeker. When
    // the package requests a seeker
    // but the registry has no matching driver for this platform,
    // `seeker_dispatch_missing` is set true (the seeker stays absent — the
    // seeker is OPTIONAL so the flight still builds, Rule #13: the gap is
    // recorded, not silently swallowed).
    char seeker_id[runtime::kSemanticIdBytes] = "";
    bool seeker_dispatch_missing                    = false;

    // J-RULE112.TRUTH-SCALAR-LEAK (Rule #112 oracle-isolation + Rule #13
    // fail-closed, Finding F2). True when the built allocator steers by
    // gimballing thrust (`tvc` or `blended`) but the sensor-only flight
    // target has NO thrust source: `FlightNavInput` carries no thrust
    // channel and `update_flight()` never populates `NavState::thrust`, so
    // the allocator's `nav.thrust` denominator reads a silent 0.0 on the
    // board while the sim feeds real plant thrust (a simulation-oracle
    // scalar that leaks green in sim but flies a dead gimbal on hardware).
    // A permanently sub-floor denominator zeroes the gimbal → the vehicle
    // flies open-loop on its primary actuator. Until a real thrust source
    // (feedforward from the authored thrust curve at ignition time) is
    // wired (MOCK_DEBT::flight-thrust-source-feedforward), main.cpp checks
    // this flag and REFUSES TO ARM. Fin / RCS / ballistic-passthrough
    // allocators never read `nav.thrust` and leave this false.
    bool thrust_source_unavailable                  = false;

    // Authority-separated production adapter diagnostics. No design artifact
    // or internal adapter view crosses the public production boundary. Any
    // unsupported or unconsumed signed field blocks task registration.
    bool package_translation_invalid                = false;
    bool unsupported_derived_runtime_model          = false;

    // Exact signed scheduled-gain binding. `Ready` means the separately
    // stored artifact matched the signed format/length/SHA-256/design-dt and
    // its anchors were installed on the selected controller. Every other
    // requested status leaves the controller unbound (no static fallback).
    GainScheduleBindStatus gain_schedule_status =
        GainScheduleBindStatus::NotRequested;
    int gain_schedule_anchor_count = 0;

    bool gain_schedule_blocks_arming() const noexcept {
        return gain_schedule_status != GainScheduleBindStatus::NotRequested &&
               gain_schedule_status != GainScheduleBindStatus::Ready;
    }
};

// ---------------------------------------------------------------------------
// FlightBindingsOwnership — RAII container for the heap-instantiated GNC
// objects whose pointers populate `runtime::FlightTaskBindings`.
//
// `register_flight_tasks` stores raw pointers; the bindings must
// outlive the scheduler. Holding them in this struct + keeping it alive
// in `main()` for the lifetime of the firmware satisfies the contract.
//
// All members are typed unique_ptrs so the destruction is automatic
// (in practice the destructor never runs: the firmware loops forever
// after sched->start()).
//
// J-BPI.5.3: added `dispatch_report` so the caller can observe what
// the dispatch actually built (vs what the packages requested).
// ---------------------------------------------------------------------------
struct FlightBindingsOwnership {
    std::unique_ptr<runtime::IActuatorSink>   sink;
    std::unique_ptr<gnc::NavigationBackend>   nav;
    std::unique_ptr<gnc::GuidanceLaw>         guidance;
    std::unique_ptr<gnc::AutopilotBackend>    autopilot;
    std::unique_ptr<gnc::ActuatorAllocator>   allocator;
    // J-SEEKER-ACTIVATION — the HAL seeker driver (when FlightGncPackage
    // equips one) + the runtime adapter that wraps it as an
    // `ISeekerSource`. Both null when the package has no seeker (kind
    // empty). The adapter holds a raw pointer into `seeker_driver` so the
    // driver MUST outlive the adapter — both live in this struct and are
    // destroyed together (in practice never, the firmware loops forever).
    std::unique_ptr<hal::ISeeker>             seeker_driver;
    std::unique_ptr<runtime::ISeekerSource>   seeker_source;

    // The bindings struct itself — populated with raw pointers into the
    // owned objects above. Pass by value to `register_flight_tasks`.
    runtime::FlightTaskBindings bindings {};

    // J-BPI.5.3 — dispatch diagnostic (Rule #38 honest scope: the
    // caller sees what was built, not what was requested).
    DispatchReport dispatch_report {};

    // Diagnostic: how many of the 6 required bindings are non-null.
    // Returns 6 on a fully-populated set, < 6 on partial wiring.
    int populated_count() const noexcept;
};

// Build the GNC-owned bindings directly from the verified GNC authority. Event,
// operational-mission, hardware-release, and physical phase activation are
// separate owners and cannot be supplied through this API. On any translation,
// dispatch, allocation, or physical-driver failure a required pointer remains
// null and task registration refuses to arm.
FlightBindingsOwnership build_flight_bindings(
    const runtime::FlightGncRuntimePackage& gnc) noexcept;

}  // namespace jihad::firmware
