// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only

// jihad/dynamics/air_breathing_reference.hpp — IPropulsionSource adapters for
// the physics-based ramjet / scramjet engines. J-PROP.A.4
// (PROPULSION_ENGINE_MODELING_PLAN.md).
//
// Why these exist
// ---------------
// `RamjetEngine` / `ScramjetEngine` (R10 design track) are full thermo-fluid
// models (inlet → air-capture → combustor → nozzle) exposed as free functions
// (`compute_ramjet_thrust` + `step_ramjet_state`). This adapter wraps that
// compute/step pair behind the unified `IPropulsionSource` so the Simulator can
// run a LIVE ramjet/scramjet sustainer per tick — closing the Rule #10 consumer
// reach gap (they were modelled + tested but never reachable from a run).
//
//   The underlying models are design_only (R10 — not flight-validated). These
//   adapters make them reachable in the SIMULATOR (design-time what-if), NOT in
//   a flight binary. Flight use waits on HW-validated maps + fixed-point math
//   (Rule #2 / Rule #6 — see MOCK_DEBT::ramjet-scramjet-orphan-runtime).
//
// Reference geometry (Rule #19 — published, never fabricated)
//   * Ramjet  : Meteor-class kerosene ramjet (Heiser & Pratt; 2-shock cone,
//               subsonic Rayleigh combustor, Mach 2–5 envelope).
//   * Scramjet: X-43A-class hydrogen scramjet (AIAA-2005-3370/3334; 2-D ramp,
//               supersonic combustor, Mach 5–15 envelope).
//   `fuel_mass_kg` + `capture_area_m2` are the operator knobs; the rest is the
//   reference geometry.
//
// IEEE 754 / hot-path audit (Rule #12 + Rule #26):
//   evaluate() pre-gates non-finite/out-of-range inputs to zero thrust BEFORE
//   calling the physics solver, and wraps the solver in a catch so a malformed
//   input can never throw across the RK4 boundary (Rule #26 no-exceptions hot
//   path) — a failed engine reads as zero thrust (visible as no acceleration).
//
// Determinism (Rule #20): caller-owned fuel state; evaluate() pure; advance()
// forward-Euler fuel burn.

#pragma once

#include "jihad/common/types.hpp"
#include "jihad/dynamics/propulsion_source.hpp"
#include "jihad/dynamics/ramjet_engine.hpp"
#include "jihad/dynamics/scramjet_engine.hpp"

namespace jihad::dynamics {

// ---------------------------------------------------------------------------
// Reference-geometry spec builders.
// ---------------------------------------------------------------------------
RamjetEngineSpec reference_meteor_ramjet_spec(Scalar fuel_mass_kg,
                                              Scalar capture_area_m2);
ScramjetEngineSpec reference_x43_scramjet_spec(Scalar fuel_mass_kg,
                                               Scalar capture_area_m2);

// ---------------------------------------------------------------------------
// RamjetEngineSource — live IPropulsionSource over the physics ramjet model.
// ---------------------------------------------------------------------------
class RamjetEngineSource : public IPropulsionSource {
   public:
    explicit RamjetEngineSource(RamjetEngineSpec spec);

    [[nodiscard]] ThrustResult evaluate(const PropulsionInputs& in) const override;
    void advance(const PropulsionInputs& in) override;
    bool is_air_breathing() const noexcept override { return true; }
    const char* propulsion_kind() const noexcept override { return "ramjet"; }

    Scalar fuel_remaining_kg() const noexcept { return state_.fuel_remaining_kg; }
    const RamjetEngineSpec& spec() const noexcept { return spec_; }
    void reset() noexcept {
        state_ = RamjetEngineState{};
        state_.fuel_remaining_kg = spec_.fuel_mass_total_kg;
    }

   private:
    RamjetEngineInputs make_inputs_(const PropulsionInputs& in) const noexcept;

    RamjetEngineSpec spec_;
    RamjetEngineState state_;
};

// ---------------------------------------------------------------------------
// ScramjetEngineSource — live IPropulsionSource over the physics scramjet model.
// ---------------------------------------------------------------------------
class ScramjetEngineSource : public IPropulsionSource {
   public:
    explicit ScramjetEngineSource(ScramjetEngineSpec spec);

    [[nodiscard]] ThrustResult evaluate(const PropulsionInputs& in) const override;
    void advance(const PropulsionInputs& in) override;
    bool is_air_breathing() const noexcept override { return true; }
    const char* propulsion_kind() const noexcept override { return "scramjet"; }

    Scalar fuel_remaining_kg() const noexcept { return state_.fuel_remaining_kg; }
    const ScramjetEngineSpec& spec() const noexcept { return spec_; }
    void reset() noexcept {
        state_ = ScramjetEngineState{};
        state_.fuel_remaining_kg = spec_.fuel_mass_total_kg;
    }

   private:
    ScramjetEngineInputs make_inputs_(const PropulsionInputs& in) const noexcept;

    ScramjetEngineSpec spec_;
    ScramjetEngineState state_;
};

}  // namespace jihad::dynamics
