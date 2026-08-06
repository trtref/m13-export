// SPDX-License-Identifier: Apache-2.0
// @req SR-FAULT-INJECTOR-ENGINE-001
// CATEGORY: design_only
//
// jihad/sim/fault_injection/engine_faults/i_engine_fault_injector.hpp
//
// Phase 3 sub-interface for Category-C engine / propulsion faults (C.1
// flameout, C.2-C.4 thrust anomaly, C.5 nozzle burn-through, C.7
// combustion instability — and the permanent-physics C.6 pogo
// oscillation which lives in `core_cpp/src/dynamics/` NOT here per
// Rule #6).
//
// First extension of the fault-injector family OUTSIDE the sensor +
// actuator sub-domains (Phase 1 = A.1-A.8, Phase 2 = B.1-B.7). UNLIKE
// the sensor + actuator sub-interfaces (which carry ONE apply()
// signature), the engine family supports TWO dispatch styles because
// the engine-fault taxonomy splits cleanly along that axis. The two
// methods are given DISTINCT names (no overloading) so the dispatch
// site is unambiguous to readers + the override resolution is
// trivially correct (no ADL / overload-set surprises):
//
//   * `apply(IPropulsionSource& engine, t)` — for injectors that mutate
//     the engine's internal state via the existing IPropulsionSource
//     hooks (flameout flips `set_burn_terminator_s`; future thrust
//     anomaly may flip `set_thrust_scale_override`). The Simulator
//     passes the live engine reference; the injector calls a method.
//
//   * `apply_modulation(t, out_thrust_multiplier, rng)` — for
//     injectors that compose a per-tick scalar thrust multiplier that
//     the Simulator applies as `thrust *= (1.0 + multiplier)` AFTER
//     the engine's `evaluate()` returns. Examples:
//     combustion_instability (acoustic mode + broadband noise), future
//     bounded thrust pulsing. These need RNG (sometimes) but never
//     need to mutate the engine.
//
// Each concrete injector overrides ONLY the method that matches its
// mechanism — the other inherits a no-op default. This lets a single
// `EngineFaultManager` dispatch heterogeneous injectors without forcing
// every injector to handle parameters it doesn't need (Rule #6 design
// + Rule #28 Liskov non-pure interface).
//
// Design notes
// ────────────
//
// 1. **Founding instance (J-FAULT.3.1, 2026-06-06)** — `flameout` uses
//    the engine-mutation dispatch. It forces the propulsion source to
//    stop producing thrust via the existing ``IPropulsionSource::set_
//    burn_terminator_s()`` hook. Concrete sources that care (today:
//    ``PropulsionModel`` static-curve, which covers all 38/38 catalog
//    rockets per AGENTS.md §6.3) honour the hook from `evaluate()`.
//
// 2. **C.5 combustion_instability (J-FAULT.3.5)** — uses the
//    multiplier dispatch. Sinusoidal acoustic mode + broadband random
//    noise contribute to the per-tick `out_thrust_multiplier`; the
//    Simulator scales the engine's nominal thrust accordingly.
//
// 3. **C.2/C.3 thrust anomaly (planned, J-FAULT.3.2)** — under-/over-
//    perform by a scalar multiplier on the curve thrust. Likely uses
//    the multiplier dispatch (compose a constant fractional offset).
//
// 4. **C.4 thrust asymmetry (planned, J-FAULT.3.2)** — multi-nozzle
//    differential producing a side-force. NEW mechanism (the curve is
//    a scalar; asymmetry needs a body-vector side-force injection) —
//    will probably target the Simulator-level thrust-vector path
//    rather than either of the two dispatch styles here.
//
// Rule compliance
// ───────────────
//
// * Rule #6 — `design_only` header. The flight binary never sees this
//   file (the fault is constructed only when the operator opts in via
//   the GncFaultInjectionPanel; flight builds pass an empty
//   ``EngineFaultConfig`` so ``EngineFaultManager`` is never built).
//
// * Rule #13 — `apply()` returns void + the injector lifecycle (reset)
//   never silently swallows errors. Misconfiguration is caught at the
//   Pydantic boundary (`_FaultFlameout` / `_FaultCombustionInstability`
//   validators), not here.
//
// * Rule #20 — both dispatch methods are deterministic given the same
//   inputs. The multiplier-style `apply_modulation()` accepts an
//   explicit RNG reference (caller-owned seed); the engine-mutation
//   `apply()` never touches RNG.
//
// * Rule #23 — reuses `IFaultInjector` lifecycle + diagnostics. Concrete
//   injectors inherit this sub-interface, not the base directly. This
//   is the THIRD sub-interface (Phase 1 sensor + Phase 2 actuator +
//   Phase 3 engine) and the pattern is now standardised.
//
// * Rule #28 — both dispatch methods have default no-op implementations
//   so subclasses are NOT forced to override both (this matches Liskov:
//   inheriting a no-op default is a valid behavioural specialisation).
//
// * Rule #30 — Liskov contract: BOTH `apply()` AND `apply_modulation()`
//   MUST be a no-op when `!is_active(t_now_s)`. Concrete injectors
//   guard with an early return before touching the engine OR the RNG.

#pragma once

#include "jihad/common/types.hpp"
#include "jihad/sim/fault_injection/i_fault_injector.hpp"

#include <random>

// Forward-declare IPropulsionSource — we only need a reference type
// in the apply() signature. The concrete type comes via
// `<jihad/dynamics/propulsion_source.hpp>` in the call site + the
// concrete injector header.
namespace jihad::dynamics {
class IPropulsionSource;
}  // namespace jihad::dynamics

namespace jihad::sim::fault_injection::engine_faults {

class IEngineFaultInjector : public IFaultInjector {
public:
    /// Apply the fault to the live IPropulsionSource mid-tick.
    ///
    /// Default: no-op (override in injectors that mutate the engine
    /// via an `IPropulsionSource` setter — flameout, future thrust-
    /// scale-override, etc.).
    ///
    /// Called from ``EngineFaultManager::step(engine, t_now_s)`` BEFORE
    /// the per-tick ``propulsion_->evaluate(prop_in)`` query so the
    /// injector's effect (flameout flips the burn-terminator flag)
    /// takes hold before the thrust computation runs.
    ///
    /// MUST be a no-op when `!is_active(t_now_s)` (Rule #30 Liskov
    /// contract). Concrete injectors guard with an early return.
    virtual void apply(jihad::dynamics::IPropulsionSource& engine,
                       Scalar t_now_s) noexcept {
        (void)engine;
        (void)t_now_s;
    }

    /// Compose into the per-tick thrust multiplier.
    ///
    /// Default: no-op (override in injectors that don't mutate the
    /// engine but DO contribute a fractional thrust modulation —
    /// combustion_instability, future bounded pulsing).
    ///
    /// Named DISTINCTLY from `apply()` (NOT an overload) so the
    /// dispatch site is unambiguous to readers + the override
    /// resolution is trivially correct (no overload-set surprises
    /// across the heterogeneous Pattern A / Pattern B injectors).
    ///
    /// Called from ``EngineFaultManager::step(t_now_s)`` AFTER the
    /// engine-mutation `apply(engine_, t)` pass. The accumulated
    /// `out_thrust_multiplier` is applied by the Simulator as
    /// `thrust *= (1.0 + multiplier)` AFTER the engine's `evaluate()`
    /// returns.
    ///
    /// The RNG reference is caller-owned (Rule #20 determinism — the
    /// manager seeds it deterministically from `t_start_s` so two runs
    /// with the same operator-authored cfg produce bit-identical
    /// modulation waveforms).
    ///
    /// MUST be a no-op when `!is_active(t_now_s)` AND MUST NOT draw
    /// from the RNG when inactive (a stray draw would silently advance
    /// the global RNG state and desynchronise every later sample —
    /// Rule #30 + Rule #20).
    virtual void apply_modulation(Scalar t_now_s,
                                  Scalar& out_thrust_multiplier,
                                  std::mt19937_64& rng) noexcept {
        (void)t_now_s;
        (void)out_thrust_multiplier;
        (void)rng;
    }

    /// Compose into the per-tick side-force accumulator (body frame, N).
    ///
    /// Default: no-op (override in C.4 ``ThrustAsymmetryFaultInjector``
    /// — the only injector today that produces a body-frame side
    /// force vector). Added J-FAULT.3.2 (Phase 3 sub-session C.4,
    /// 2026-06-06).
    ///
    /// THIRD dispatch style after Pattern A (`apply()`) and Pattern B
    /// (`apply_modulation()`). The taxonomy splits along this axis
    /// because thrust asymmetry is fundamentally a VECTOR (body-axis
    /// y/z N), not a scalar — folding it into `apply_modulation()`
    /// would force the manager + every other injector to accept a
    /// Vector3 output even though only ONE concrete injector
    /// contributes (Rule #28 Liskov non-pure interface — default no-op
    /// keeps the contract clean for the existing Pattern A + Pattern B
    /// injectors).
    ///
    /// Called from ``EngineFaultManager::step()`` AFTER `apply()` and
    /// `apply_modulation()`. The accumulated `out_side_force_body_N`
    /// is exposed via `EngineFaultManager::side_force_body_N()` for
    /// the Simulator to read post-evaluate. The Simulator-side
    /// consumption of this vector (adding it to the body-frame force
    /// before RK4 integration) is the open scope for J-FAULT.3.2 — the
    /// MOCK_DEBT entry tracks the wiring (see `MOCK_DEBT.yaml::
    /// thrust-asymmetry-simulator-wire-pending`). The injector,
    /// manager accumulator, Pydantic, pybind, and Vue UI are all
    /// closed end-to-end; only the final Simulator body-force
    /// addition is deferred to keep parallel-agent scope clean.
    ///
    /// MUST be a no-op when `!is_active(t_now_s)` (Rule #30 Liskov
    /// contract). Concrete injectors guard with an early return.
    /// The RNG reference is caller-owned (Rule #20 determinism).
    virtual void apply_side_force(Scalar t_now_s,
                                   jihad::Vector3& out_side_force_body_N,
                                   std::mt19937_64& rng) noexcept {
        (void)t_now_s;
        (void)out_side_force_body_N;
        (void)rng;
    }

    /// Propulsion fault category — sub-interface owns the override so
    /// concrete derived classes inherit the right tag without each
    /// overriding individually. Maps to ``FaultCategory::Propulsion``
    /// = 'C' per the canonical taxonomy (`FAULT_TAXONOMY.yaml` +
    /// ``i_fault_injector.hpp`` enum).
    [[nodiscard]] FaultCategory category() const noexcept override {
        return FaultCategory::Propulsion;
    }
};

}  // namespace jihad::sim::fault_injection::engine_faults
