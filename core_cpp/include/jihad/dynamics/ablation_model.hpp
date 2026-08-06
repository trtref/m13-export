/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only

//
// jihad/dynamics/ablation_model.hpp — Thermal Protection System (TPS)
// ablation model: stagnation-point heat-flux ↔ mass loss ↔ nose-tip
// recession ↔ CG shift on a hypersonic glide vehicle.
//
// J-R3.8.2 (DAL B). Closes vaporware: `dart_lite`-class hypersonic
// vehicles had aero + thermal models but no mass-flow / CG migration
// from a charring nose tip.
//
// Physical model
// --------------
// At each control cycle the caller supplies the **stagnation-point
// convective heat flux** `q_aero` (W/m²) — typically computed from
// `ThermalModel::sutton_graves_flux(...)` — and the model integrates
// three coupled state variables:
//
//   1. Cumulative mass loss            Δm   (kg)
//   2. Nose-tip recession depth        s    (m)
//   3. Effective heat-shield enthalpy  Q*   (J/kg)   ← const, set by spec
//
// Two ablation regimes are supported (Anderson "Hypersonic and High-
// Temperature Gas Dynamics" 2nd ed. §17, Tauber NASA-TM-103178 §4):
//
//   (a) **Sublimation-limited** (graphite, carbon-carbon): the
//       material removes mass at the rate
//
//           ṁ_subl  =  η · q_aero / Q_ablation
//
//       where η is the blockage-corrected ablation efficiency
//       (typically 0.6–0.8 — Tauber Table 2) and Q_ablation is the
//       material's effective heat of ablation (J/kg).  No latent-heat
//       threshold — onset is gradual.
//
//   (b) **Charring** (PICA, AVCOAT, Phenolic): mass is removed only
//       when the surface is hotter than the pyrolysis threshold
//       `t_pyrolysis_K`.  Below that, the heat soaks into the matrix.
//       Once above, ṁ obeys (a) with the material's char Q_ablation.
//
// Mass loss → recession via constant material density:
//
//           ṡ  =  ṁ / ( ρ_TPS · A_exposed )
//
// CG shift is computed assuming the lost mass came from the nose
// region (`x_nose_m`, the body-X coordinate of the original tip in
// the vehicle frame), not redistributed:
//
//           Δx_CG  =  − (Δm · x_nose) / m_total_initial
//
// (negative because the nose tip is in front of the original CG, so
// burning it off shifts CG aft — known stability concern on slender
// hypersonic gliders).  This is a first-order linearisation valid
// while Δm ≪ m_total — fine for tactical ranges.  For sounding-rocket
// scale where the TPS is a non-trivial fraction of total mass, the
// caller must integrate against the running mass.
//
// The model exposes a `step(dt)` that takes a `StepInputs` block
// (stag flux, surface temperature) and an explicit `dt` (seconds).
// Forward Euler is used because the TPS time constants (1–100 s) are
// well-separated from typical sim-step rates (1–10 ms).
//
// Stateless / determinism
// -----------------------
//   * No internal RNG.
//   * No allocation after construction.
//   * `step()` modifies private state in place; constructor validates
//     all inputs and rejects non-physical values (negative density,
//     missing heat of ablation, etc.) via `AblationError`.
//
// References
// ----------
// * Anderson, "Hypersonic and High-Temperature Gas Dynamics", AIAA,
//   2nd ed., 2006, §17 (TPS).
// * Tauber, "A Review of High-Speed, Convective, Heat-Transfer
//   Computation Methods", NASA-TM-103178, 1989, §4.
// * Williams & Curry, "Thermal Protection Materials Handbook",
//   NASA-RP-1390, 1992.
// * NASA SP-8014, "Entry Thermal Protection", 1968.
//
// @req SR-AER-ABL-001, SR-AER-ABL-002, SR-AER-ABL-003, SR-AER-ABL-004

#pragma once

#include "jihad/common/types.hpp"

#include <stdexcept>

namespace jihad::dynamics {

// ---------------------------------------------------------------------------
// AblationError — invariant violations.
// ---------------------------------------------------------------------------
class AblationError : public std::invalid_argument {
   public:
    using std::invalid_argument::invalid_argument;
};

// ---------------------------------------------------------------------------
// Material spec — all properties of the heat-shield in one place.
// ---------------------------------------------------------------------------
// CLOSED-ENUM (Rule #24): adding AblationMode requires:
//   - ablation_model.cpp recession-rate branch per mode
//   - test_ablation_model.cpp + per-stage thermal swap (J-R7.11.13c)
//   - DAL B reviewer pass (drives heat-shield mass timeline)
// Rationale: 2 modes (Sublimation / Charring) cover the existing TPS
// material catalog (graphite / C-C vs PICA / AVCOAT / Phenolic). A new
// mode = new physics model (e.g. spallation, radiative).
enum class AblationMode {
    Sublimation,   // (a) graphite / C-C
    Charring,      // (b) PICA / AVCOAT / Phenolic
};

struct AblationMaterial {
    // Heat of ablation [J/kg].  Carbon: 2.0e7; PICA: 4.5e7; AVCOAT: 6.0e7.
    Scalar heat_of_ablation_J_kg = 2.0e7;

    // Material density [kg/m³].  C-C: 1750; PICA: 240; AVCOAT: 530.
    Scalar density_kg_m3 = 1750.0;

    // Blockage-corrected ablation efficiency η  ∈ (0, 1].  Tauber Table 2:
    // C-C ≈ 0.7; PICA ≈ 0.6; AVCOAT ≈ 0.5.  Captures the fact that
    // chemical reactions in the boundary layer absorb a fraction of the
    // incoming heat before it reaches the wall.
    Scalar efficiency = 0.7;

    AblationMode mode = AblationMode::Sublimation;

    // Pyrolysis temperature [K] — only used in `Charring` mode.
    // Below this, no mass loss; above this, ṁ as in sublimation.
    // PICA: ~870 K; AVCOAT: ~810 K; C-C: not applicable.
    Scalar t_pyrolysis_K = 870.0;
};

// ---------------------------------------------------------------------------
// Geometry — original-state TPS configuration of the vehicle.
// ---------------------------------------------------------------------------
struct AblationGeometry {
    // Initial nose-tip position in body frame: x is along the body
    // axis, with +X forward.  +x_nose_m is the distance from the body
    // origin to the tip *before* any recession.  Used to compute CG
    // shift (∝ x_nose · Δm).
    Scalar x_nose_m = 0.50;

    // Exposed area of the ablating surface [m²] — typically the
    // stagnation-region projected area on the body axis.  Used to
    // convert ṁ → ṡ via the material density.
    Scalar exposed_area_m2 = 0.01;

    // Initial vehicle mass [kg] — used for the linearised CG shift.
    Scalar total_mass_initial_kg = 100.0;
};

// ---------------------------------------------------------------------------
// Per-step inputs (caller supplies these every sim cycle).
// ---------------------------------------------------------------------------
struct AblationStepInputs {
    Scalar stagnation_heat_flux_W_m2 = 0.0;   // q_aero from Sutton-Graves
    Scalar surface_temperature_K = 288.15;    // current wall temperature
};

// ---------------------------------------------------------------------------
// Live state of the ablating TPS.
// ---------------------------------------------------------------------------
struct AblationState {
    Scalar mass_loss_kg = 0.0;        // cumulative ablated mass
    Scalar recession_m = 0.0;         // cumulative tip recession depth
    Scalar cg_shift_x_m = 0.0;        // body-X CG shift (negative = aft)
    Scalar last_mdot_kg_s = 0.0;      // diagnostic from previous step
    Scalar simulation_time_s = 0.0;
};

// ---------------------------------------------------------------------------
// AblationModel — main class.
// ---------------------------------------------------------------------------
class AblationModel {
   public:
    AblationModel(AblationMaterial material, AblationGeometry geometry);

    // Forward-Euler advance the ablation state by `dt` seconds.
    // Returns the new state (also stored internally).  Throws if `dt
    // <= 0` or any input is non-finite.
    const AblationState& step(const AblationStepInputs& inputs, Scalar dt);

    // Reset all integrators back to t=0, Δm=0, s=0.
    void reset();

    // Static helper exposed for unit tests / parity checks.  Returns
    // the per-area mass flux at the wall (kg/(s·m²)):
    //
    //     ṁ" = η · q_aero / Q_ablation     (sublimation)
    //     ṁ" = 0                            (charring, T_w < T_pyrolysis)
    //
    // To convert to total kg/s the caller multiplies by the exposed
    // ablating area (`AblationGeometry::exposed_area_m2`).  This is
    // what `step()` does internally.  Throws on non-physical inputs.
    [[nodiscard]] static Scalar mass_flux_kg_s_m2(
        const AblationMaterial& material, Scalar stagnation_flux_W_m2,
        Scalar surface_temperature_K);

    // Read-only accessors.
    const AblationState& state() const noexcept { return state_; }
    const AblationMaterial& material() const noexcept { return material_; }
    const AblationGeometry& geometry() const noexcept { return geometry_; }

    // Convenience: current TPS thickness remaining as a fraction of
    // the maximum allowable recession (from spec's `recession_limit_m`).
    // Caller-supplied limit; not stored on the model.
    [[nodiscard]] Scalar fraction_remaining(Scalar recession_limit_m) const;

   private:
    AblationMaterial material_;
    AblationGeometry geometry_;
    AblationState state_;

    void validate_material(const AblationMaterial& m);
    void validate_geometry(const AblationGeometry& g);
};

}  // namespace jihad::dynamics
