// SPDX-License-Identifier: Apache-2.0
// @req SR-FAULT-INJECTOR-ENGINE-001
// CATEGORY: design_only
//
// jihad/sim/fault_injection/engine_faults/engine_fault_manager.hpp
//
// J-FAULT.3.0 (Phase 3 foundation, 2026-06-06) — bridge between the
// flight_essential `IPropulsionSource` and the design_only engine
// fault injectors. Mirrors `actuator_faults::ActuatorFaultManager`
// (J-FAULT.2.1) structurally; supports BOTH injector patterns:
//
//   * **Pattern A — Direct engine mutation** (e.g. flameout C.1 via
//     `IPropulsionSource::set_burn_terminator_s`). The manager calls
//     `injector->apply(engine_, t)` each tick; the override mutates
//     the live engine state.
//
//   * **Pattern B — Scalar multiplier accumulator** (e.g.
//     combustion_instability C.7). The manager calls
//     `injector->apply_modulation(t, thrust_multiplier_, rng_)` each
//     tick; the override adds its sinusoidal + broadband
//     contribution to the accumulator. The Simulator reads
//     `thrust_modulation_multiplier()` AFTER `evaluate()` and applies
//     `thrust *= (1.0 + multiplier)`.
//
// Why a manager class (Rule #6 design)
// ────────────────────────────────────
//
// `IPropulsionSource` + every concrete engine (PropulsionModel /
// AirBreathingDeckEngine / future liquid+hybrid+ramjet+scramjet) is
// **flight_essential** — it lands in the firmware binary. The fault
// injectors are **design_only** — they must never reach flight.
// Putting `unique_ptr<IEngineFaultInjector>` directly on
// IPropulsionSource (or any subclass) would force the
// flight_essential header to include design_only types (Rule #6
// violation, even with forward declaration the destructor of the
// unique_ptr drags the type in).
//
// Solution: keep IPropulsionSource + every subclass byte-identical
// (Rule #20 — no signature change, no header pollution, no symbol
// footprint regression except the minimal default-no-op
// `set_burn_terminator_s` virtual added to support C.1 flameout —
// flight_optional) and put the fault state in a sibling
// `EngineFaultManager` that lives in `core_cpp/src/sim/...`
// (design_only territory). The Simulator owns both: the propulsion
// source produces thrust each tick, the manager applies faults to
// the engine BEFORE `propulsion_->advance()` runs AND computes a
// modulation multiplier that the Simulator applies to the
// `ThrustResult` post-evaluate.
//
// UNLIKE ActuatorFaultManager
// ───────────────────────────
//
// Engine faults target only the live IPropulsionSource (which can be
// any of {PropulsionModel curve, AirBreathingDeckEngine turbofan/jet,
// future ramjet/scramjet}). There is no "TVC model" sibling or "RCS
// model" sibling for the engine path the way ActuatorFaultManager
// has for tvc_stuck / rcs_stuck_open / rcs_failed_off. The ctor
// therefore has ONLY one target reference (the engine), not three.
//
// The added RNG complication (vs ActuatorFaultManager): Pattern B
// injectors (combustion_instability) need a deterministic RNG for
// the broadband noise component. The manager owns the RNG so all
// armed Pattern B injectors share the same stream — re-seeded on
// reset() from `original_seed_` for Monte Carlo trial independence.
//
// Lifecycle
// ─────────
//
//   * Constructed at sim setup with the cfg + a reference to the
//     live IPropulsionSource. RNG seed is derived deterministically
//     from the operator config (currently from
//     `combustion_instability->t_start_s`; future faults can
//     contribute additional bits).
//   * `step(t_now_s)` called by the Simulator BEFORE
//     `propulsion_->advance(prop_in)` each tick (canonical k1 stage,
//     out_snap != nullptr):
//       1. Zero `thrust_multiplier_` accumulator.
//       2. For every armed injector: call `apply(engine_, t)`
//          (Pattern A) AND `apply_modulation(t, multiplier_, rng_)`
//          (Pattern B). Default no-op virtuals make this cheap.
//   * `thrust_modulation_multiplier()` returns the current tick's
//     accumulated multiplier (0.0 ⇒ no Pattern B perturbation ⇒
//     thrust unchanged). The Simulator reads it after the propulsion
//     evaluate + multiplies `thrust *= (1.0 + multiplier)`.
//   * `reset()` called between Monte Carlo trials. Releases any
//     engine overrides (calls `engine.clear_burn_terminator()` etc.)
//     + re-seeds RNG to `original_seed_` + clears multiplier + resets
//     each injector's armed flag (Rule #20 — without reset, fault
//     state leaks across trials).
//
// Phase 3 sub-session table (today + planned):
//
//   * J-FAULT.3.0 + J-FAULT.3.1 (THIS SESSION) — foundation +
//     flameout C.1 (Pattern A). Adds `flameout` to EngineFaultConfig.
//   * J-FAULT.3.2 — thrust_anomaly C.2/C.3/C.4 (Pattern A — new
//     IPropulsionSource hook).
//   * J-FAULT.3.3 — nozzle_burn_through C.5 (Pattern A — same hook
//     as C.2/C.3 with time-varying scale).
//   * J-FAULT.3.4 — pogo C.6 (NOT here; permanent flight_essential
//     physics in `core_cpp/src/dynamics/pogo_*`).
//   * J-FAULT.3.5 — combustion_instability C.7 (Pattern B — uses
//     the multiplier accumulator + RNG).

#pragma once

#include "jihad/common/types.hpp"
#include "jihad/sim/fault_injection/engine_faults/combustion_instability_fault_injector.hpp"
#include "jihad/sim/fault_injection/engine_faults/flameout_fault_injector.hpp"
#include "jihad/sim/fault_injection/engine_faults/nozzle_burn_through_fault_injector.hpp"  // J-FAULT.3.3 (C.5)
#include "jihad/sim/fault_injection/engine_faults/thrust_asymmetry_fault_injector.hpp"  // J-FAULT.3.2 (C.4)
#include "jihad/sim/fault_injection/engine_faults/thrust_scale_fault_injector.hpp"  // J-FAULT.3.2 (C.2/C.3)

#include <cstdint>
#include <memory>
#include <optional>
#include <random>

namespace jihad::dynamics {
class IPropulsionSource;
}  // namespace jihad::dynamics

namespace jihad::sim::fault_injection::engine_faults {

// ── EngineFaultConfig (design_only POD) ─────────────────────────────
//
// Operator-supplied fault configuration for one IPropulsionSource.
// Bundles every engine fault type the wizard can enable. Each field
// is optional + defaults to absent (no-fault baseline = Rule #20 byte
// identical to pre-J-FAULT.3.0 behaviour).
//
// Lives in design_only because `FlameoutFault` (and the future
// thrust_anomaly / nozzle_burn_through cfgs) are design_only types —
// the wizard supplies them only during operator-facing sim runs,
// never during flight.
//
// Layout note: `flameout` is the FIRST field per J-FAULT.3.1 founding
// convention (the founding session adds the first field, future
// sub-sessions append).
struct EngineFaultConfig {
    /// C.1 flameout (J-FAULT.3.1, 2026-06-06) — engine quits before
    /// the curve naturally completes. Pattern A — direct engine
    /// mutation via `IPropulsionSource::set_burn_terminator_s`.
    std::optional<jihad::dynamics::FlameoutFault> flameout;

    /// C.7 combustion_instability (J-FAULT.3.5, 2026-06-06) —
    /// high-frequency chamber-pressure oscillation. Pattern B —
    /// scalar multiplier accumulator + RNG.
    std::optional<jihad::propulsion::CombustionInstabilityFault>
        combustion_instability;

    /// C.2 under-performance + C.3 over-performance (J-FAULT.3.2,
    /// 2026-06-06) — combined into ONE injector parameterised by a
    /// scale factor (scale<1 = C.2, scale>1 = C.3, scale==1 = no-op
    /// degenerate). Pattern A — direct engine mutation via
    /// ``IPropulsionSource::set_thrust_scale_override``.
    std::optional<jihad::dynamics::ThrustScaleFault> thrust_scale;

    /// C.4 thrust asymmetry (J-FAULT.3.2, 2026-06-06) — multi-nozzle
    /// differential producing a body-frame side force vector that the
    /// autopilot must trim via fin/TVC/RCS. Pattern C (new) —
    /// `apply_side_force` vector accumulator. The Simulator-side
    /// consumption of the accumulated vector is the open scope for
    /// J-FAULT.3.2; tracked in
    /// `MOCK_DEBT.yaml::thrust-asymmetry-simulator-wire-pending`.
    std::optional<jihad::dynamics::ThrustAsymmetryFault> thrust_asymmetry;

    /// C.5 nozzle_burn_through (J-FAULT.3.3, 2026-06-07) — nozzle
    /// erosion / heat soak progressively reduces effective thrust
    /// at `rate_per_s` per second from `t_start_s` onward, clamped
    /// at 99% cumulative loss. Pattern A — direct engine mutation
    /// via `IPropulsionSource::set_isp_degradation_rate`. DISTINCT
    /// from C.1 flameout (instantaneous cutoff) + C.2/C.3 thrust
    /// scale (constant factor): C.5 is the "engine still firing
    /// but degrading" case — Isp drops as exhaust velocity falls.
    std::optional<jihad::dynamics::NozzleBurnThroughFault>
        nozzle_burn_through;

    // Future fields land here as Phase 3 sub-sessions close:
    // C.6 pogo is PERMANENT physics — NOT in this config (lives in
    //   core_cpp/src/dynamics/pogo_*.cpp per fault_taxonomy.yaml
    //   sub_kind=physics).

    /// True if any fault is configured. Caller can skip manager
    /// construction entirely when this is false (saves one unique_ptr
    /// allocation + every per-tick `step()` early-return cost on
    /// the no-fault hot path).
    [[nodiscard]] bool any() const noexcept {
        return flameout.has_value() || combustion_instability.has_value() ||
               thrust_scale.has_value() || thrust_asymmetry.has_value() ||
               nozzle_burn_through.has_value();
    }
};

// ── EngineFaultManager ─────────────────────────────────────────────
class EngineFaultManager {
public:
    /// Construct from a config + a reference to the live propulsion
    /// source. The manager does NOT take ownership of the engine —
    /// the Simulator keeps the shared_ptr<IPropulsionSource>.
    ///
    /// UNLIKE ActuatorFaultManager which has 2 optional nullable
    /// targets (TvcModel + ColdGasRcsModel), the engine path has
    /// only ONE target (the IPropulsionSource) and that target is
    /// always present (the Simulator constructs a PropulsionModel
    /// even for unpowered stages — `PropulsionModel::make_unpowered`).
    /// So the ctor takes a single non-nullable reference.
    ///
    /// The RNG is seeded deterministically from the operator config
    /// so two runs with the same cfg produce bit-identical modulation
    /// waveforms (Rule #20). When `combustion_instability` is
    /// configured the seed is derived from its `t_start_s` cast to
    /// microseconds; when only Pattern A faults are configured the
    /// RNG is initialised but never consumed.
    EngineFaultManager(jihad::dynamics::IPropulsionSource& engine,
                       const EngineFaultConfig& cfg);
    ~EngineFaultManager();

    // Non-copyable, non-movable — the back-reference + unique_ptr
    // members make safe move semantics non-trivial, and the Simulator
    // never needs to move this object after construction. Holding a
    // unique_ptr<EngineFaultManager> on the Simulator gives identical
    // ownership ergonomics without the move boilerplate.
    EngineFaultManager(const EngineFaultManager&) = delete;
    EngineFaultManager& operator=(const EngineFaultManager&) = delete;
    EngineFaultManager(EngineFaultManager&&) = delete;
    EngineFaultManager& operator=(EngineFaultManager&&) = delete;

    /// Apply every armed fault. For each injector:
    ///
    ///   1. `apply(engine_, t)` — Pattern A direct engine mutation
    ///      (default no-op for Pattern B injectors).
    ///   2. `apply_modulation(t, thrust_multiplier_, rng_)` — Pattern
    ///      B scalar accumulator (default no-op for Pattern A
    ///      injectors).
    ///
    /// Called BEFORE `propulsion_->advance()` each tick. The
    /// thrust_multiplier_ accumulator is zeroed at the top of step()
    /// so it reflects only the current tick's contribution.
    ///
    /// The injector internally guards on `is_active(t_now_s)`, so
    /// this is cheap when no fault has activated yet.
    void step(double t_now_s) noexcept;

    /// The per-tick thrust modulation multiplier from Pattern B
    /// injectors (additive on the perturbation; the caller applies
    /// `thrust *= (1.0 + multiplier)`). 0.0 means no perturbation ⇒
    /// thrust unchanged. Pattern A injectors don't contribute here
    /// (their effect is in the engine state itself).
    [[nodiscard]] Scalar thrust_modulation_multiplier() const noexcept {
        return thrust_multiplier_;
    }

    /// The per-tick body-frame side force accumulator from Pattern C
    /// injectors (today: only C.4 thrust_asymmetry contributes). The
    /// X component is always 0 (body X is the primary thrust axis,
    /// scaled by C.2/C.3 not C.4). Y + Z are the lateral perturbations
    /// in Newtons. The Simulator-side consumption (adding this to the
    /// body-frame force before RK4 integration) is the open scope for
    /// J-FAULT.3.2; tracked in
    /// `MOCK_DEBT.yaml::thrust-asymmetry-simulator-wire-pending`.
    [[nodiscard]] const jihad::Vector3& side_force_body_N() const noexcept {
        return side_force_body_N_;
    }

    /// Release any engine overrides (Pattern A) + re-seed RNG to
    /// `original_seed_` + clear multiplier + clear side-force + reset
    /// each injector's armed flag. Called between Monte Carlo trials
    /// to guarantee independence (Rule #20).
    void reset() noexcept;

    /// Const accessors for diagnostics + tests. Return nullptr when
    /// the corresponding fault is not configured.
    [[nodiscard]] const FlameoutFaultInjector* flameout() const noexcept {
        return flameout_.get();
    }
    [[nodiscard]] const CombustionInstabilityFaultInjector*
    combustion_instability() const noexcept {
        return combustion_instability_.get();
    }
    [[nodiscard]] const ThrustScaleFaultInjector*
    thrust_scale() const noexcept {
        return thrust_scale_.get();
    }
    [[nodiscard]] const ThrustAsymmetryFaultInjector*
    thrust_asymmetry() const noexcept {
        return thrust_asymmetry_.get();
    }
    [[nodiscard]] const NozzleBurnThroughFaultInjector*
    nozzle_burn_through() const noexcept {
        return nozzle_burn_through_.get();
    }

    /// The deterministic seed derived from the configuration. Useful
    /// for diagnostics + parity tests (verifying that two configs
    /// with the same `t_start_s` produce the same RNG sequence).
    [[nodiscard]] std::uint64_t seed() const noexcept { return original_seed_; }

    /// Read-only access to the engine reference (used by tests +
    /// audit log). Always non-null by construction (the ctor takes a
    /// reference, not a pointer).
    [[nodiscard]] const jihad::dynamics::IPropulsionSource& engine()
        const noexcept {
        return engine_;
    }

private:
    jihad::dynamics::IPropulsionSource& engine_;
    std::unique_ptr<FlameoutFaultInjector> flameout_;
    std::unique_ptr<CombustionInstabilityFaultInjector> combustion_instability_;
    std::unique_ptr<ThrustScaleFaultInjector> thrust_scale_;  // J-FAULT.3.2 (C.2/C.3)
    std::unique_ptr<ThrustAsymmetryFaultInjector> thrust_asymmetry_;  // J-FAULT.3.2 (C.4)
    std::unique_ptr<NozzleBurnThroughFaultInjector> nozzle_burn_through_;  // J-FAULT.3.3 (C.5)
    Scalar thrust_multiplier_ = 0.0;
    jihad::Vector3 side_force_body_N_ = jihad::Vector3::Zero();  // J-FAULT.3.2 (C.4 accumulator)
    std::uint64_t original_seed_ = 0;
    std::mt19937_64 rng_;
};

}  // namespace jihad::sim::fault_injection::engine_faults
