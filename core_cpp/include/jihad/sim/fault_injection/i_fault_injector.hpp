// SPDX-License-Identifier: Apache-2.0
// @req SR-FAULT-INJECTOR-BASE-001
// CATEGORY: design_only
//
// jihad/sim/fault_injection/i_fault_injector.hpp
//
// Base interface for all 56 fault injectors + helper marker for the
// 39 dispersion samplers in the JIHAD simulation. Founded as the
// architectural seed for FAULT_INJECTION_MASTER_PLAN v1.2 Phase 0
// (J-FAULT.0.3, 2026-06-06).
//
// Design notes
// ────────────
//
// The 56 fault types span 10 distinct subsystems (sensors, actuators,
// propulsion, separation, structural, comms, power, FCS, environment,
// software). Each subsystem reads + writes a different state type:
//
//   * Sensor faults    corrupt  IMU / GPS / mag / baro / pitot samples
//   * Actuator faults  corrupt  servo / TVC / RCS commands
//   * Engine faults    modify   scalar thrust + thrust-vector body angle
//   * Separation faults modify  mass / CG / event flags
//   * Comms faults     drop    bus frames + corrupt payloads
//   * Power faults     modify   electrical bus voltage / current
//   * FCS faults       inject   NaN / WCET / ECC / watchdog events
//   * Environment      modify   atmospheric profile + wind / EMI
//   * Software faults  trigger  fallback paths in algorithms
//
// A single `apply(state, t_now_s, rng)` virtual would force `state` to
// be either (a) a `void*` (type-erased, loses type safety + Rule #28),
// or (b) the union of all subsystem states (massive coupling, breaks
// Rule #6 source-set classification because flight_essential dynamics
// would depend on design_only fault headers).
//
// **Decision (J-FAULT.0.3)**: this header carries ONLY the cross-cutting
// concerns shared by every fault type — lifecycle, timing, diagnostics,
// determinism contract. Each category gets its own derived interface in
// a sibling header that adds the category-specific `apply(...)` signature:
//
//   sensor_fault_injector.hpp       → virtual void apply_imu(...)
//   actuator_fault_injector.hpp     → virtual ServoCommand apply(...)
//   engine_fault_injector.hpp       → virtual double apply_thrust(...)
//   ...
//
// This keeps the foundation header minimal (compiles in milliseconds,
// no transitive Eigen / Pydantic dependencies), satisfies Rule #23
// (single source of truth for the cross-cutting concerns), and lets
// each phase ship its category-specific interface independently without
// touching this file.
//
// Rule compliance
// ───────────────
//
// * Rule #6  — `design_only` header tag; the fault injectors NEVER ship
//   in a flight binary. The 9 permanent-physics entries (E.1-E.4, C.6
//   pogo, D.1-D.3 separation physics, B.5 fin loss) are NOT subclasses
//   of `IFaultInjector` — they live in `core_cpp/src/dynamics/` and are
//   integrated into the flight model directly (separate Rule #6
//   classification: flight_essential).
//
// * Rule #20 — every `apply(...)` derived method MUST take a
//   `std::mt19937_64&` parameter so the caller owns the seed and the
//   fault behaviour is bit-exact reproducible across runs. The base
//   interface does NOT carry the RNG parameter because the category-
//   specific apply signatures introduce it.
//
// * Rule #23 — every fault injector inherits this base. No copy-paste
//   of the lifecycle / timing / diagnostic boilerplate across 56
//   implementations.
//
// * Rule #30 — Liskov contracts are checked via a TYPED_TEST_SUITE in
//   `core_cpp/include/jihad/sim/fault_injection/contracts/fault_injector_contract.hpp`
//   (added later this session). Every derived class registers itself
//   in the typed test list so any new fault is auto-verified against
//   the invariants.
//
// * Rule #59 — this header has a smoke test in
//   `core_cpp/tests/test_i_fault_injector.cpp` that exercises the
//   `NullFaultInjector` no-op stub + verifies the interface compiles.

#pragma once

#include <cstdint>
#include <string>
#include <string_view>

namespace jihad::sim::fault_injection {

// ─────────────────────────────────────────────────────────────────────
// Category enum — mirrors FAULT_TAXONOMY.yaml::categories[].id.
//
// The single-letter encoding A-O matches the IDs in the canonical
// taxonomy YAML so a future tool that ingests both can correlate.
// Categories K-O are dispersion samplers, NOT faults — they extend
// `IDispersionSampler` (a sibling interface added in Phase 15) rather
// than `IFaultInjector`. Including them in this enum lets diagnostic
// code identify any fault/dispersion by a single character.
// ─────────────────────────────────────────────────────────────────────
enum class FaultCategory : char {
    Sensor               = 'A',  // 8 types (J-SENSOR-FAULT-INJECTION + Phase 1)
    Actuator             = 'B',  // 7 types (Phase 2)
    Propulsion           = 'C',  // 7 types (Phase 3)
    Separation           = 'D',  // 7 types (Phase 4 + Phase 5)
    Structural           = 'E',  // 4 types (Phase 6 — all permanent physics)
    Comms                = 'F',  // 6 types (Phase 7)
    Power                = 'G',  // 4 types (Phase 8)
    Fcs                  = 'H',  // 5 types (Phase 9)
    Environment          = 'I',  // 4 types (Phase 10)
    Software             = 'J',  // RESERVED — Phase 11 removed 2026-06-07
                                 // (master plan v1.22 → v1.23). Value
                                 // kept to preserve enum stability
                                 // (Rule #24 closed-enum + ABI). No
                                 // injectors map to this category;
                                 // the 4 originally-planned J.x cases
                                 // (ekf_divergence / controller_
                                 // saturation / mode_transition_failure
                                 // / algorithm_fallback) are duplications
                                 // of Rule #12 adversarial fixtures
                                 // (J.1) + anti-windup mechanism + Rule
                                 // #17 acceptance (J.2) + Rule #41
                                 // QUANTITY_HANDOFF (J.3) + Phase 12
                                 // FDIR fault_response_registry (J.4).
    // ─── Dispersions (use IDispersionSampler instead) ────────────────
    AeroDispersion       = 'K',  // 12 types (Phase 16)
    MassInertiaDispersion = 'L', // 8 types (Phase 17)
    InitialConditions    = 'M',  // 7 types (Phase 17)
    ThrustVector         = 'N',  // 6 types (Phase 17)
    Atmospheric          = 'O',  // 6 types (Phase 18)
};

// Sub-kind discriminates injection-style faults (state-machine that
// activates at t_start) from permanent physics (always-on once the
// rocket configuration includes them) and dispersion samples (drawn
// once per Monte Carlo trial). Matches FAULT_TAXONOMY.yaml::entries[].sub_kind.
enum class FaultSubKind : std::uint8_t {
    Injected = 0,  // discrete event triggered at t_start_s
    Physics  = 1,  // permanent dynamics change (NOT IFaultInjector — see header note)
    Sampled  = 2,  // dispersion sample drawn at trial setup (uses IDispersionSampler)
};

// ─────────────────────────────────────────────────────────────────────
// IFaultInjector — base interface for all 47 injection-style faults.
//
// What this interface DOES carry:
//   * Lifecycle (reset between Monte Carlo trials, Rule #20)
//   * Timing predicate (is the fault armed at t_now?)
//   * Diagnostics (name + describe for telemetry + audit log)
//   * Category tag (for telemetry classification)
//
// What it does NOT carry:
//   * apply(state, ...) — the state type varies by category, so this
//     virtual lives on the category-specific sub-interface. See header
//     note above for the rationale.
//   * RNG — same reason. Each category's apply() takes the RNG.
//   * Config struct — each fault has its own POD config struct passed
//     to the constructor; the base interface doesn't constrain shape.
//
// Inheritance graph (target end-state after all 19 phases land):
//
//   IFaultInjector  (this header)
//      ├── ISensorFaultInjector  (sensor_fault_injector.hpp, Phase 1)
//      ├── IActuatorFaultInjector  (actuator_fault_injector.hpp, Phase 2)
//      ├── IEngineFaultInjector  (engine_fault_injector.hpp, Phase 3)
//      ├── ISeparationFaultInjector  (separation_fault_injector.hpp, Phase 5)
//      ├── ICommsFaultInjector  (comms_fault_injector.hpp, Phase 7)
//      ├── IPowerFaultInjector  (power_fault_injector.hpp, Phase 8)
//      ├── IFcsFaultInjector  (fcs_fault_injector.hpp, Phase 9)
//      └── IEnvironmentFaultInjector  (environment_fault_injector.hpp, Phase 10)
//
// Phase 11 (ISoftwareFaultInjector) was REMOVED 2026-06-07 (master plan
// v1.22 → v1.23). The 4 originally-planned J.x sub-faults were scope-
// misclassified duplications: ekf_divergence is covered by Rule #12
// adversarial fixtures; controller_saturation by anti-windup mechanism
// + Rule #17 acceptance metrics; mode_transition_failure by Rule #41
// QUANTITY_HANDOFF.yaml; algorithm_fallback by Phase 12 FDIR
// fault_response_registry. The 7 wired families above (sensor +
// actuator + engine + separation + comms + power + fcs + environment)
// constitute the complete fault-injection surface — external
// perturbations only. Internal algorithm misbehaviour is fixed via
// Rule #15 root-cause, not injected.
//
// Today the 7 wired families above + the smoke-test `NullFaultInjector`
// derive from this base.
// ─────────────────────────────────────────────────────────────────────
class IFaultInjector {
public:
    virtual ~IFaultInjector() = default;

    // ── Lifecycle ────────────────────────────────────────────────
    //
    // Reset all internal state to the value it had at construction.
    // Called between Monte Carlo trials so successive trials are
    // independent (Rule #20 — without reset, fault state leaks
    // across trials + the per-trial seed loses its effect).
    virtual void reset() noexcept = 0;

    // ── Timing predicate ─────────────────────────────────────────
    //
    // Returns true if the fault SHOULD currently affect the system.
    // Most faults have a one-shot activation at t_start_s; some have
    // a window [t_start_s, t_end_s]; a few (rare) are always-on once
    // armed.
    //
    // The caller is expected to skip the category-specific apply()
    // when this returns false — saves the dispatch cost on the
    // ~99% of ticks where no fault is active.
    [[nodiscard]] virtual bool is_active(double t_now_s) const noexcept = 0;

    // ── Diagnostics ──────────────────────────────────────────────
    //
    // `name()` returns the canonical fault id (e.g. "gyro_stuck" — the
    // `name` field from FAULT_TAXONOMY.yaml). Used in logs, telemetry
    // tags, and audit rows. Must NOT allocate (returns a static string
    // baked into the derived class).
    [[nodiscard]] virtual std::string_view name() const noexcept = 0;

    // `describe()` returns a human-readable summary of the current
    // configuration ("gyro stuck on axis x from t=1.5s"). Allocates
    // because the summary is rarely needed (only on audit/log emission).
    [[nodiscard]] virtual std::string describe() const = 0;

    // ── Category tag ─────────────────────────────────────────────
    //
    // Returns the single-letter category id (A-J for faults; K-O for
    // dispersions when implemented as IFaultInjector decorators).
    // Matches FAULT_TAXONOMY.yaml::categories[].id.
    [[nodiscard]] virtual FaultCategory category() const noexcept = 0;

    // ── Sub-kind tag ─────────────────────────────────────────────
    //
    // Returns Injected for the 47 fault types that derive from this
    // interface. Physics and Sampled are NOT subclasses — this method
    // is defined for diagnostic completeness only.
    [[nodiscard]] virtual FaultSubKind sub_kind() const noexcept {
        return FaultSubKind::Injected;
    }
};

// ─────────────────────────────────────────────────────────────────────
// NullFaultInjector — no-op stub used by tests + as a fail-safe
// default when a fault factory cannot find the requested fault id.
//
// Rule #13 fail-loud: a missing fault should NOT silently become a
// no-op in production — the factory raises. NullFaultInjector exists
// only so tests can construct an IFaultInjector* without depending on
// a real category implementation.
// ─────────────────────────────────────────────────────────────────────
class NullFaultInjector final : public IFaultInjector {
public:
    void reset() noexcept override {}
    [[nodiscard]] bool is_active(double /*t_now_s*/) const noexcept override {
        return false;
    }
    [[nodiscard]] std::string_view name() const noexcept override {
        return "null_fault_injector";
    }
    [[nodiscard]] std::string describe() const override {
        return "no-op fault injector (smoke-test stub)";
    }
    [[nodiscard]] FaultCategory category() const noexcept override {
        // 'A' is a placeholder — the null injector belongs to no real
        // category. Tests that read this value should treat 'A' on a
        // NullFaultInjector as "diagnostic-only".
        return FaultCategory::Sensor;
    }
};

}  // namespace jihad::sim::fault_injection
