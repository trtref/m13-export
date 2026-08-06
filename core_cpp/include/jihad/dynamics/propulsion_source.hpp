// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential

// jihad/dynamics/propulsion_source.hpp — Unified propulsion source interface.
//
// J-PROP.A.1 (PROPULSION_ENGINE_MODELING_PLAN.md). The single abstraction the
// Simulator consumes each tick, so a static thrust curve and a live throttleable
// engine are interchangeable behind one type.
//
//   IPropulsionSource (interface)
//   ├── PropulsionModel        — static curve (throttle ignored; bit-exact legacy)
//   ├── AirBreathingDeckEngine — turbofan / turbojet (live, throttleable, lapse)
//   └── (Phase A.4 adapters)   — liquid / hybrid / ramjet / scramjet live wrappers
//
// RK4 contract (Rule #20 determinism)
// -----------------------------------
// `evaluate()` is PURE (const) — it is called once per RK4 stage (k1..k4) and
// MUST NOT mutate engine state. `advance()` integrates internal state (fuel
// burn, spool) by `dt_s` and is called ONCE per tick (zero-order hold across the
// four stages, matching how the Simulator already treats the actuator + spin
// state). Stateless curves leave `advance()` a no-op.
//
// IEEE 754 audit (Rule #12):
// - Implementations floor density / clamp throttle and use isfinite gates so an
//   adversarial input (NaN throttle, zero/negative density) yields zero thrust,
//   never a NaN that poisons the integrator.
//
#pragma once

#include "jihad/common/types.hpp"
#include "jihad/dynamics/thrust_result.hpp"

#include <algorithm>
#include <cmath>
#include <limits>
#include <optional>

namespace jihad::dynamics {

// Floating-point event-clock comparisons shared by every propulsion source
// and by the Simulator's event splitter.  The budget is expressed in ULPs,
// not mass-flow or propellant units: it only collapses representationally
// equivalent timestamps such as 4.771647579999592 and 4.771647580000000.
// It must never be reused as a residual-mass tolerance.
inline Scalar event_time_tolerance_s(Scalar lhs_s, Scalar rhs_s) noexcept {
    if (!std::isfinite(lhs_s) || !std::isfinite(rhs_s)) {
        return Scalar{0};
    }
    constexpr Scalar kEventClockUlpBudget =
        Scalar{4096} * std::numeric_limits<Scalar>::epsilon();
    const Scalar scale =
        std::max({Scalar{1}, std::abs(lhs_s), std::abs(rhs_s)});
    return kEventClockUlpBudget * scale;
}

inline bool event_times_near(Scalar lhs_s, Scalar rhs_s) noexcept {
    if (!std::isfinite(lhs_s) || !std::isfinite(rhs_s)) return false;
    return std::abs(lhs_s - rhs_s) <=
           event_time_tolerance_s(lhs_s, rhs_s);
}

inline bool event_time_strictly_before(Scalar lhs_s, Scalar rhs_s) noexcept {
    if (!std::isfinite(lhs_s) || !std::isfinite(rhs_s)) return false;
    return lhs_s < rhs_s - event_time_tolerance_s(lhs_s, rhs_s);
}

inline bool event_time_at_or_after(Scalar lhs_s, Scalar rhs_s) noexcept {
    if (!std::isfinite(lhs_s) || !std::isfinite(rhs_s)) return false;
    return lhs_s >= rhs_s - event_time_tolerance_s(lhs_s, rhs_s);
}

inline Scalar event_time_left_limit_s(Scalar boundary_s) noexcept {
    if (!std::isfinite(boundary_s)) return boundary_s;
    return boundary_s -
           Scalar{2} * event_time_tolerance_s(boundary_s, boundary_s);
}

// ---------------------------------------------------------------------------
// Per-call inputs (vary per RK4 stage for evaluate; per tick for advance).
// Unit suffixes per Rule #25.
// ---------------------------------------------------------------------------
struct PropulsionInputs {
    Scalar t_s = 0.0;                    // mission time, motor clock (post drop-delay clamp)
    Scalar dt_s = 0.0;                   // integration step (live-engine state advance)
    Scalar throttle_0_1 = 1.0;           // commanded throttle; curve engines ignore it
    Scalar ambient_pressure_Pa = 101325.0;  // altitude correction (curve) + back-pressure
    Scalar ambient_temperature_K = 288.15;  // freestream T_∞ (physics engines: inlet/combustion)
    Scalar density_kg_m3 = 1.225;        // air-breathing thrust lapse (ρ/ρ₀)^n
    Scalar mach = 0.0;                   // air-breathing ram recovery
    Scalar altitude_m = 0.0;             // diagnostic / alt-based fallback + envelope check
};

// ---------------------------------------------------------------------------
// IPropulsionSource — what the Simulator holds + calls each tick.
// ---------------------------------------------------------------------------
class IPropulsionSource {
   public:
    virtual ~IPropulsionSource() = default;  // Rule #28 virtual dtor

    // Pure per-stage thrust. Reads held state; never mutates. Called k1..k4.
    [[nodiscard]] virtual ThrustResult evaluate(const PropulsionInputs& in) const = 0;

    // Per-tick state advance (fuel burn / spool). Default: stateless no-op.
    virtual void advance(const PropulsionInputs& in) { (void)in; }

    // True for engines that consume atmospheric O₂ (turbofan/turbojet/ramjet/
    // scramjet) — drives the autothrottle applicability gate (Rule #18).
    virtual bool is_air_breathing() const noexcept = 0;

    // Short diagnostic tag: "curve", "turbofan", "turbojet", ...
    virtual const char* propulsion_kind() const noexcept = 0;

    // Exact remaining propellant for a prescribed, time-indexed mass-flow
    // schedule.  A value means the source owns an analytical cumulative-mass
    // history at `motor_time_s`; nullopt means mass must be integrated from
    // the live `ThrustResult::mass_flow` instead.
    //
    // This distinction prevents two independent fuel accounts inside the
    // Simulator. Static curves override this method and become the sole fuel
    // authority. Throttleable/live engines and curves whose mass flow is
    // altered by a runtime fault retain the default dynamic path.
    [[nodiscard]] virtual std::optional<Scalar>
    prescribed_propellant_remaining_kg(Scalar motor_time_s) const {
        (void)motor_time_s;
        return std::nullopt;
    }

    // True exactly once when a nominal finite propellant schedule crosses its
    // authored depletion boundary during (previous_motor_time_s,
    // current_motor_time_s]. The right endpoint uses the shared event-clock
    // equality band above, so accumulated floating-point roundoff cannot delay
    // burnout by one outer step. Stateful/live engines and fault-shortened
    // curves return false: their remaining propellant is owned by their live
    // state and must never be inferred from wall time.
    //
    // The Simulator uses this event only to preserve an explicit burnout
    // boundary for event-aware integration. Prescribed fuel mass itself comes
    // from `prescribed_propellant_remaining_kg()` on every boundary.
    [[nodiscard]] virtual bool nominal_depletion_boundary_crossed(
        Scalar previous_motor_time_s,
        Scalar current_motor_time_s) const noexcept {
        (void)previous_motor_time_s;
        (void)current_motor_time_s;
        return false;
    }

    // Return the nominal motor-clock depletion boundary inside
    // (previous_motor_time_s, current_motor_time_s], when the propulsion
    // source has a finite authored depletion event. Every Simulator
    // integrator uses this to split a continuous integration step at the
    // discrete burnout event. Stateful/live/fault-shortened engines return
    // nullopt.
    [[nodiscard]] virtual std::optional<Scalar> nominal_depletion_boundary_s(
        Scalar previous_motor_time_s,
        Scalar current_motor_time_s) const noexcept {
        (void)previous_motor_time_s;
        (void)current_motor_time_s;
        return std::nullopt;
    }

    // ── J-FAULT.3.1 (Phase 3, C.1 flameout) — early thrust cutoff hook.
    //
    // Force the engine to produce zero thrust + zero mass flow when the
    // motor clock crosses `t_terminate_s`. Used by
    // `engine_faults::FlameoutFaultInjector::apply()` to inject an
    // early flameout without modifying the IPropulsionSource concrete
    // type. Default implementation is a no-op (defaultable so the
    // existing PropulsionModel + AirBreathingDeckEngine + future
    // engines don't HAVE to opt in — but PropulsionModel honours it
    // from `evaluate()` for the C.1 founding instance).
    //
    // The argument is in MOTOR-CLOCK seconds (post drop-delay shift,
    // matching `PropulsionInputs::t_s`). Passing a non-finite value
    // is treated as `clear_burn_terminator()` (defensive Rule #12).
    //
    // CATEGORY classification: this addition is `flight_optional` —
    // the method is reachable from the flight binary only when an
    // engine fault has been authored AND attached via the operator
    // sim setup. Default no-op preserves the legacy Rule #20 byte-
    // exact behaviour (no-fault hot path unchanged: the engine never
    // calls this method itself, and the default no-op means the
    // base-class fallback is harmless even for non-overriding
    // subclasses like AirBreathingDeckEngine until they wire their
    // own override).
    virtual void set_burn_terminator_s(Scalar t_terminate_s) noexcept {
        (void)t_terminate_s;  // default: no-op (legacy engines stay bit-exact)
    }

    // Clear any active burn terminator. Default no-op.
    virtual void clear_burn_terminator() noexcept {}

    // ── J-FAULT.3.2 (Phase 3 sub-session C.2/C.3) — thrust scale override.
    //
    // Scale the engine's thrust + mass flow by a constant factor over the
    // window [t_start_s, t_end_s] (motor clock). Used by
    // `engine_faults::ThrustScaleFaultInjector::apply()` to inject
    // under-performance (scale < 1.0 — C.2) OR over-performance (scale >
    // 1.0 — C.3) without modifying the IPropulsionSource concrete type.
    // Default implementation is a no-op (defaultable so existing engines
    // don't HAVE to opt in — but PropulsionModel honours it from
    // `evaluate()` for the C.2/C.3 founding instance).
    //
    // Arguments are in MOTOR-CLOCK seconds (post drop-delay shift,
    // matching `PropulsionInputs::t_s`). `t_end_s == 0` is the
    // persistent / no-end-time sentinel (matches the wire contract +
    // mirrors C.7 `t_end_s == 0` semantics). `scale` MUST be finite +
    // positive (the C++ side defends via std::isfinite; the loud refusal
    // for invalid `scale` lives at the Pydantic `_FaultThrustScale`
    // validator — Rule #13). The Isp is preserved because both thrust
    // AND mass flow scale by the same factor (Isp = F / (m_dot · g0)).
    //
    // CATEGORY classification: same as `set_burn_terminator_s` — this
    // addition is `flight_optional`. The method is reachable from the
    // flight binary only when an engine fault has been authored AND
    // attached via the operator sim setup. Default no-op preserves the
    // legacy Rule #20 byte-exact behaviour (no-fault hot path
    // unchanged: the engine never calls this method itself, and the
    // default no-op means the base-class fallback is harmless even for
    // non-overriding subclasses like AirBreathingDeckEngine until they
    // wire their own override).
    virtual void set_thrust_scale_override(Scalar t_start_s,
                                            Scalar t_end_s,
                                            Scalar scale) noexcept {
        (void)t_start_s;
        (void)t_end_s;
        (void)scale;  // default: no-op (legacy engines stay bit-exact)
    }

    // Clear any active thrust scale override. Default no-op.
    virtual void clear_thrust_scale_override() noexcept {}

    // ── J-FAULT.3.3 (Phase 3, C.5 nozzle_burn_through) — Isp degradation hook.
    //
    // Schedule a time-varying thrust degradation that starts at
    // `t_start_s` (motor-clock seconds, matching `PropulsionInputs::t_s`)
    // and accumulates LINEARLY at `rate_per_s` fractional thrust loss
    // per second. Models nozzle erosion / heat damage that reduces
    // exhaust velocity (Isp) progressively — DISTINCT from:
    //
    //   * C.1 flameout (Pattern A — set_burn_terminator_s) which is an
    //     instantaneous cutoff at one t_terminate_s motor-clock instant
    //     ⇒ thrust + mass_flow drop to zero from the same tick onward.
    //   * C.2/C.3 thrust_scale (Pattern A — set_thrust_scale_override)
    //     which scales by a CONSTANT factor over a window ⇒ Isp is
    //     preserved (both thrust + mass_flow scale by same constant).
    //
    // C.5 is the "engine keeps firing but at declining effective
    // thrust" case — the nozzle erodes, exhaust velocity drops, both
    // thrust + mass_flow scale by (1 - cumulative_drop) where
    // cumulative_drop = min(0.99, rate_per_s · max(0, t - t_start_s)).
    // The 0.99 ceiling stops at "1% nominal" because beyond that the
    // model breaks — pintle/throat structural collapse is a different
    // physics regime not captured by linear progressive erosion.
    //
    // Used by ``engine_faults::NozzleBurnThroughFaultInjector::apply()``
    // to inject the time-varying loss without modifying the
    // IPropulsionSource concrete type. Default no-op so legacy engines
    // stay bit-exact (Rule #20 — no-fault hot path preserved).
    //
    // Non-finite `t_start_s` OR `rate_per_s` is treated as
    // `clear_isp_degradation()` (defensive Rule #12 — NaN/Inf inputs
    // must not silently arm a degradation that would never trigger or
    // would trigger uncontrolled). `rate_per_s <= 0` likewise clears
    // (a zero or negative rate is a silent no-op — Rule #13 the loud
    // refusal is at the Pydantic `_FaultNozzleBurnThrough.rate_per_s
    // gt=0` validator).
    //
    // CATEGORY classification: same as `set_burn_terminator_s` +
    // `set_thrust_scale_override` — `flight_optional`. The method is
    // reachable from the flight binary only when an engine fault has
    // been authored AND attached via the operator sim setup. Default
    // no-op preserves the legacy Rule #20 byte-exact behaviour for
    // non-overriding subclasses (AirBreathingDeckEngine, etc.).
    virtual void set_isp_degradation_rate(Scalar t_start_s,
                                          Scalar rate_per_s) noexcept {
        (void)t_start_s;
        (void)rate_per_s;  // default: no-op (legacy engines stay bit-exact)
    }

    // Clear any active Isp degradation schedule. Default no-op.
    virtual void clear_isp_degradation() noexcept {}
};

}  // namespace jihad::dynamics
