/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional

// jihad/dynamics/liquid_engine.hpp — R3.7.1 Liquid bipropellant engine model.
//
// Purpose
// -------
// Simulates a throttleable bipropellant rocket engine in two feed-system
// variants:
//
//   * **PressureFed** — propellants driven by tank pressure through a
//     constant-area injector.  Chamber pressure responds quasi-statically
//     to throttle command (thrust ≈ throttle · F_max).  Suitable for
//     small upper-stage / RCS-class engines.
//
//   * **PumpFed** — turbo-pump regulated, with first-order pump-spool
//     dynamics (`pump_spool_tau_s`) and a configurable throttle slew rate.
//     Suitable for medium / large engines (Merlin-class, RD-class).
//
// State
// -----
//   * thrust (N) — current realised thrust
//   * chamber_pressure_Pa
//   * mixture_ratio (O/F) — frozen at design value in this model
//   * mass_flow (kg/s)
//   * propellant_mass_remaining (kg)
//   * is_running (bool)
//   * cumulative_impulse (Ns)
//
// Physics
// -------
// 1. **Thrust at chamber pressure**
//        F = C_F · A_t · P_c · η_th
//    where C_F is the dimensionless thrust coefficient, A_t throat area,
//    P_c chamber pressure, η_th a fixed efficiency factor.
//
// 2. **Mass flow**
//        m_dot = F / (Isp · g0)
//    Isp is altitude-corrected via a 2-point linear interpolation between
//    sea-level and vacuum values; the caller passes the current ambient
//    pressure ratio.
//
// 3. **Throttle**
//    The commanded throttle [0,1] is rate-limited by `throttle_rate_per_s`
//    each step.  PumpFed variant additionally low-pass filters the result
//    with `pump_spool_tau_s` (first-order Euler).
//
// 4. **Shutoff & cutoff**
//    * `min_throttle` enforced; commands below clamp to 0.
//    * Engine is not restartable in this iteration; once cut off it stays
//      off until `arm()` is called again.
//
// Determinism
// -----------
//   * No internal RNG.
//   * No transcendentals on the hot path beyond `clamp / linear_interp`.
//   * Forward-Euler integration; deterministic under
//     `-ffp-contract=off, -fno-fast-math` (project-wide).
//
// References
// ----------
//   * Sutton & Biblarz, "Rocket Propulsion Elements" 9th ed., chs. 5, 7, 8.
//   * Huzel & Huang, "Modern Engineering for Design of Liquid-Propellant
//     Rocket Engines", AIAA, 1992.
//   * Merlin engine notes: SpaceX certification reports (public).
//
// @req SR-LE-001..006

#pragma once

#include "jihad/common/types.hpp"

#include <cstdint>
#include <string>

namespace jihad::dynamics {

// ---------------------------------------------------------------------------
// Variants
// ---------------------------------------------------------------------------
// CLOSED-ENUM (Rule #24): adding LiquidEngineMode requires:
//   - liquid_engine.cpp::liquid_engine_mode_name() switch + spool dynamics
//   - test_liquid_engine.cpp + propulsion pipeline integration
//   - DAL B reviewer pass (drives feed-system dynamics — thrust ramp)
// Rationale: 2 modes (PressureFed / PumpFed) cover the canonical liquid-
// engine feed systems. A new mode = new feed architecture (e.g.
// electric pump), an architectural research direction.
enum class LiquidEngineMode {
    PressureFed,  // tank-pressure driven; quasi-static
    PumpFed,      // turbo-pump driven; first-order spool dynamics
};

const char* liquid_engine_mode_name(LiquidEngineMode m) noexcept;

// ---------------------------------------------------------------------------
// Static design spec
// ---------------------------------------------------------------------------
struct LiquidEngineSpec {
    std::string name = "engine";
    LiquidEngineMode mode = LiquidEngineMode::PressureFed;

    // Performance @ 100% throttle, sea level
    Scalar nominal_thrust_sl_N      = 1000.0;     // sea-level thrust
    Scalar nominal_thrust_vac_N     = 1100.0;     // vacuum thrust
    Scalar isp_sl_s                 = 250.0;      // sea-level Isp
    Scalar isp_vac_s                = 280.0;      // vacuum Isp
    Scalar nominal_chamber_pressure_Pa = 2.0e6;   // 20 bar typical
    Scalar mixture_ratio            = 2.30;       // O/F

    // Throttle envelope
    Scalar min_throttle             = 0.40;       // typical 30..60%
    Scalar max_throttle             = 1.00;
    Scalar throttle_rate_per_s      = 5.0;        // 1/s slew limit

    // PumpFed only — first-order spool
    Scalar pump_spool_tau_s         = 0.20;       // 0 → ideal pressure-fed

    // Geometry / efficiency (used for chamber pressure scaling)
    Scalar throat_area_m2           = 5.0e-4;     // 5 cm² typical small engine
    Scalar thrust_coefficient_cf    = 1.55;
    Scalar thermal_efficiency       = 1.0;
};

// ---------------------------------------------------------------------------
// Live state
// ---------------------------------------------------------------------------
struct LiquidEngineState {
    bool   armed                 = false;
    bool   is_running            = false;
    Scalar throttle_command      = 0.0;
    Scalar throttle_actual       = 0.0;
    Scalar pump_speed_norm       = 0.0;          // 0..1 (PumpFed only)
    Scalar thrust_N              = 0.0;
    Scalar chamber_pressure_Pa   = 0.0;
    Scalar mass_flow_kg_s        = 0.0;
    Scalar propellant_mass_kg    = 0.0;
    Scalar cumulative_impulse_Ns = 0.0;
    Scalar elapsed_burn_s        = 0.0;
    std::uint64_t restart_count  = 0;            // diagnostic counter
};

// ---------------------------------------------------------------------------
// Per-step inputs
// ---------------------------------------------------------------------------
struct LiquidEngineInputs {
    Scalar throttle_command = 0.0;               // 0..1, clamped internally
    Scalar ambient_pressure_Pa = 101325.0;       // for Isp interpolation
};

// ---------------------------------------------------------------------------
// Verdict
// ---------------------------------------------------------------------------
// CLOSED-ENUM (Rule #24): adding LiquidEngineVerdict requires:
//   - liquid_engine.cpp::liquid_engine_verdict_label() switch
//   - test_liquid_engine.cpp + propulsion pipeline cascade
//   - DAL B reviewer pass (drives liquid-engine health reporting)
// Rationale: 4 verdicts cover the liquid-engine operational lattice
// (Idle / Nominal / LowThrottle chugging risk / Depleted). A new value
// = new failure mode requiring physics model + SR.
enum class LiquidEngineVerdict {
    Idle,           // armed=false OR running=false
    Nominal,        // running, throttle in nominal band
    LowThrottle,    // running but throttle ≤ min_throttle (chugging risk)
    Depleted,       // propellant_mass_kg ≈ 0
};

const char* liquid_engine_verdict_label(LiquidEngineVerdict v) noexcept;

// ---------------------------------------------------------------------------
// LiquidEngine model
// ---------------------------------------------------------------------------
class LiquidEngine {
   public:
    explicit LiquidEngine(LiquidEngineSpec spec);

    // Charge the engine with a propellant load.  Throws std::invalid_argument
    // on non-positive mass.
    void load_propellant(Scalar propellant_mass_kg);

    // Arm the engine (allow throttle commands to take effect).  Engine
    // must be armed before throttle commands produce thrust.  Idempotent.
    void arm() noexcept;

    // Disarm (zero throttle, no thrust until rearmed).
    void disarm() noexcept;

    // Forward-Euler step.  Throws std::invalid_argument on invalid dt.
    const LiquidEngineState& step(const LiquidEngineInputs& inputs, Scalar dt);

    // Synthetic verdict for downstream constraint / UI badges.
    LiquidEngineVerdict verdict() const noexcept;

    // ---- Pure helpers (testable in isolation) -------------------------

    // Linear interp Isp at a given ambient pressure.
    static Scalar isp_at_ambient_pressure(Scalar isp_sl_s,
                                          Scalar isp_vac_s,
                                          Scalar ambient_pa) noexcept;

    // Thrust at given throttle, ambient pressure, and nominal SL/VAC values.
    static Scalar thrust_at_ambient(Scalar throttle,
                                    Scalar nominal_thrust_sl_N,
                                    Scalar nominal_thrust_vac_N,
                                    Scalar ambient_pa) noexcept;

    // Slew-limited throttle update: advances actual toward command at
    // ≤ rate_per_s · dt magnitude.
    static Scalar slew_throttle(Scalar actual,
                                Scalar command,
                                Scalar rate_per_s,
                                Scalar dt) noexcept;

    // ---- Accessors ----------------------------------------------------
    const LiquidEngineSpec&   spec()  const noexcept { return spec_; }
    const LiquidEngineState&  state() const noexcept { return state_; }

   private:
    LiquidEngineSpec  spec_;
    LiquidEngineState state_;
    bool              loaded_ = false;
};

}  // namespace jihad::dynamics
