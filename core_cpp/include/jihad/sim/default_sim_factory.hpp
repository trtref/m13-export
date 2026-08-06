// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only

// jihad/sim/default_sim_factory.hpp — Self-contained "default rocket" sim
// builder shared between R4.1 WASM bindings and the native parity runner.
//
// Mirrors the Qabthah1-equivalent rocket used by `presets.build_simulator(
// "single_stage_tactical")`, but with a synthetic 2-D aero table baked into
// the C++ source so we never depend on the YAML loader. Single source of
// truth for both the browser-side simulator and the host-side parity test.
//
// Header-only on purpose: emits ~6 inline functions; no separate .cpp,
// keeps it usable from any TU including the Embind one without dragging
// in the full presets module.
//
// @req SR-PER-WASM-001 native ↔ WASM parity (ULP ≤ 4 over 1000 steps)

#pragma once

#include <cmath>
#include <memory>
#include <optional>
#include <utility>
#include <vector>

#include "jihad/common/types.hpp"
#include "jihad/design/design_spec.hpp"
#include "jihad/dynamics/actuator.hpp"
#include "jihad/dynamics/aerodynamics.hpp"
#include "jihad/dynamics/atmosphere.hpp"
#include "jihad/dynamics/us_std_1976_table.hpp"
#include "jihad/dynamics/equations_of_motion.hpp"
#include "jihad/dynamics/flight_phase.hpp"
#include "jihad/dynamics/mass_properties.hpp"
#include "jihad/dynamics/propulsion.hpp"
#include "jihad/sim/simulator.hpp"

namespace jihad::sim {

// Synthetic fin-effectiveness slopes (per degree of deflection) used by
// build_default_simulator(with_fin_control=true). Exposed at namespace scope so
// a closed-loop allocator can reuse the SAME values (Rule #23 — single source of
// truth for the aero↔allocator sign/magnitude contract). Per-radian equivalents
// (× 180/π) are what FinAllocatorParams::{cm_delta,cn_delta} expect.
// Signs mirror a real tail-controlled catalog rocket (Cnd > 0, Cmd < 0).
inline constexpr Scalar kFinCnDeltaPerDeg = 0.03;    // +normal force per deg
inline constexpr Scalar kFinCmDeltaPerDeg = -0.05;   // −pitch moment per deg

struct DefaultSimBundle {
    std::shared_ptr<dynamics::AtmosphereModel> atmosphere;
    std::shared_ptr<dynamics::PropulsionModel> propulsion;
    std::shared_ptr<dynamics::MassPropertiesModel> mass_properties;
    std::shared_ptr<dynamics::AerodynamicsModel> aerodynamics;
    std::shared_ptr<dynamics::ActuatorModel> actuator;
    std::shared_ptr<dynamics::FlightPhaseManager> flight_phase;
    std::shared_ptr<dynamics::RocketDynamics> dynamics;
    std::shared_ptr<Simulator> simulator;
};

// ---------------------------------------------------------------------------
// DefaultSimOverrides (J-CINEMA.1.1, option (د) pragmatic-swap) — the four
// scalars the Cinema's WASM DesignSpec carries through to the in-browser
// Simulator so the Live-mode physics tracks the user's vehicle instead of
// the 80 kg default. Each field is std::optional so an empty struct yields a
// BIT-EXACT legacy factory (Rule #20). The aero grid + inertia tensor are
// intentionally NOT overridden here — that closure lives in
// DefaultSimAeroOverrides below (J-CINEMA.1.1-AERO-C).
// ---------------------------------------------------------------------------
struct DefaultSimOverrides {
    std::optional<Scalar> mass_dry_kg;        // total static dry (warhead included)
    std::optional<Scalar> mass_propellant_kg;
    std::optional<Scalar> thrust_max_N;       // peak of the thrust profile
    std::optional<Scalar> burn_time_s;        // total burn duration
};

// ---------------------------------------------------------------------------
// DefaultSimAeroOverrides (J-CINEMA.1.1-AERO-C, Option C closure) — the
// catalog-truth aero grid + reference areas + inertia tensor + CG positions
// that the Cinema's WASM SimulatorFromSpecAndAero carries through so the
// in-browser Simulator runs against the SAME data the REST /api/runs path
// consumes (Rule #51 KPI truth source + Rule #85 visual-physics coupling
// promoted from `advisory_banner` → `spec_in_constructor`).
//
// When this struct is empty (default-constructed) `build_default_simulator`
// is BIT-EXACT identical to the pre-AERO-C factory (Rule #20). When the
// aero grid is provided every other field is required (we never want a
// half-overridden aero — that's a worse hazard than no override at all):
// the WASM caller (createSimulatorFromSpecAndAero) populates everything
// in one atomic build.
//
// Grid layout matches the catalog `aero_coeffs.csv` convention:
//   * `mach_axis` strictly increasing Mach numbers
//   * `alpha_axis_deg` angle-of-attack samples in degrees
//   * `ca_grid` / `cn_grid` / `cm_grid` row-major Mach-major flat arrays
//     (index = mach_idx * alpha_axis_deg.size() + alpha_idx)
// Identical to `presets._AeroGrid` so the host parity test can cross-check
// the WASM build against the REST run path's AerodynamicsModel.
// ---------------------------------------------------------------------------
struct DefaultSimAeroOverrides {
    // Aero grid (Mach × alpha → CA / CN / CM) — all-or-nothing
    std::vector<Scalar> mach_axis;
    std::vector<Scalar> alpha_axis_deg;
    std::vector<Scalar> ca_grid;     // row-major, Mach-major
    std::vector<Scalar> cn_grid;
    std::vector<Scalar> cm_grid;
    // Reference geometry (zero ⇒ keep factory default)
    Scalar s_ref_m2 = 0.0;
    Scalar l_ref_m  = 0.0;
    Scalar d_body_m = 0.0;
    // Mass inertia + CG migration (zero ⇒ keep factory default)
    Scalar ixx_full_kg_m2 = 0.0;
    Scalar iyy_full_kg_m2 = 0.0;
    Scalar izz_full_kg_m2 = 0.0;
    Scalar ixx_empty_kg_m2 = 0.0;
    Scalar iyy_empty_kg_m2 = 0.0;
    Scalar izz_empty_kg_m2 = 0.0;
    Scalar xcg_full_m = 0.0;
    Scalar xcg_empty_m = 0.0;

    // True iff the aero grid is populated. The factory branches on this
    // flag rather than checking every vector for emptiness independently.
    bool has_aero_grid() const noexcept {
        return !mach_axis.empty()
            && !alpha_axis_deg.empty()
            && ca_grid.size() == mach_axis.size() * alpha_axis_deg.size()
            && cn_grid.size() == ca_grid.size()
            && cm_grid.size() == ca_grid.size();
    }

    // True iff the inertia + CG block is populated (all six diagonal
    // moments > 0 and both CG values > 0). Same all-or-nothing contract.
    bool has_inertia_block() const noexcept {
        return ixx_full_kg_m2  > 0.0 && iyy_full_kg_m2  > 0.0 && izz_full_kg_m2  > 0.0
            && ixx_empty_kg_m2 > 0.0 && iyy_empty_kg_m2 > 0.0 && izz_empty_kg_m2 > 0.0
            && xcg_full_m > 0.0 && xcg_empty_m > 0.0;
    }
};

// ``with_fin_control`` (MAJOR-B closure, Zarchan Ch.3 Fig 3.1): when true the
// synthetic aero gains fin-effectiveness tables (cn_delta / cm_delta) so a
// deflected fin produces a real control moment ⇒ the 6-DOF homing loop CLOSES
// (the missile actually steers). Default (false) keeps the legacy 2-D ballistic
// aero with NO fin-control derivatives — every existing caller (WASM parity
// SR-PER-005, host parity, ~25 closed-loop tests) stays bit-exact (Rule #14 /
// Rule #20). The signs mirror a real tail-controlled catalog rocket
// (``fin_deflection_coeffs.csv``: Cnd > 0, Cmd < 0 — a positive deflection
// gives positive normal force and a nose-down [statically restoring-balancing]
// pitching moment); a closed-loop allocator MUST use the same negative cm_delta
// slope or the loop is positive feedback (see test_closed_loop_guided_intercept).
// ``servo_tau`` (Zarchan Ch.3 flight-control lag): the first-order fin-servo
// time constant. Default 0.025 s = bit-exact legacy. A larger value lengthens
// the achieved-vs-commanded acceleration lag that CAUSES miss distance. NOTE
// (Ch.3 re-audit, J-R7.45): a faithful "longer τ ⇒ larger miss" 6-DOF test is
// NOT yet writable on this synthetic factory — its thrust-to-weight (~1.49)
// never trips the FlightPhaseManager 2·G0 liftoff gate, so the phase stays at
// Armed(2) and ProportionalNavigation (gated to flight_phase ≥ 5) never
// commands ⇒ every PN run here is ballistic. Needs a launch-capable / catalog
// scenario; recorded in MOCK_DEBT::homing-intercept-autopilot-gain-scheduling.
inline DefaultSimBundle build_default_simulator(SimConfig cfg,
                                                bool with_fin_control = false,
                                                Scalar servo_tau = 0.025,
                                                const DefaultSimOverrides& ov = {},
                                                const DefaultSimAeroOverrides& aero_ov = {}) {
    namespace dyn = dynamics;
    constexpr Scalar D2R = 0.017453292519943295;

    // ---- Option (د) pragmatic-swap scalars (J-CINEMA.1.1) --------------
    // When ``ov`` is empty every value_or() returns the legacy Qabthah1
    // constant and every scale factor is exactly 1.0, so the bundle is
    // BIT-EXACT identical to the pre-J-CINEMA factory (Rule #20). Only the
    // four scalars the Cinema's DesignSpec carries are swapped; the aero
    // grid + inertia tensor stay Qabthah1 synthetic when aero_ov is empty
    // (documented at MOCK_DEBT::cinema-live-aero-from-default-factory-
    // synthetic). When aero_ov is populated (J-CINEMA.1.1-AERO-C Option C
    // closure), the aero grid + reference areas + inertia tensor are
    // ALSO swapped from the catalog truth.
    const Scalar ov_mass_dry   = ov.mass_dry_kg.value_or(80.0);
    const Scalar ov_mass_prop  = ov.mass_propellant_kg.value_or(50.0);
    const Scalar ov_thrust_max = ov.thrust_max_N.value_or(1900.0);
    const Scalar ov_burn_time  = ov.burn_time_s.value_or(6.0);
    const Scalar thrust_scale  = ov_thrust_max / 1900.0;  // 1.0 when default
    const Scalar time_scale    = ov_burn_time / 6.0;      // 1.0 when default

    // ---- Atmosphere (US Standard 1976 truncated) -----------------------
    // F8 closure: table now sourced from the shared SSOT header instead of
    // an inline copy (Rule #23 / #64 / #108). Bit-exact same numbers.
    dyn::AtmosphereTable atm_tbl = dyn::make_us_std_1976_table();
    dyn::AtmosphereConfig atm_cfg;
    atm_cfg.latitude_rad = 24.5 * D2R;
    auto atm = std::make_shared<dyn::AtmosphereModel>(std::move(atm_tbl), atm_cfg);

    // ---- Propulsion (Qabthah1 thrust profile) --------------------------
    dyn::PropulsionConfig prop_cfg;
    prop_cfg.propellant_mass = ov_mass_prop;
    auto prop = std::make_shared<dyn::PropulsionModel>(
        std::vector<Scalar>{0.0, 0.1 * time_scale, 1.0 * time_scale,
                            4.0 * time_scale, 5.5 * time_scale,
                            6.0 * time_scale},
        std::vector<Scalar>{0.0, 1500.0 * thrust_scale, 1900.0 * thrust_scale,
                            1700.0 * thrust_scale, 200.0 * thrust_scale, 0.0},
        std::nullopt, std::move(prop_cfg));

    // ---- Mass properties -----------------------------------------------
    // J-CINEMA.1.1-AERO-C: when the aero override carries inertia + CG
    // overrides, swap them in for catalog truth; otherwise use Qabthah1
    // synthetic constants (bit-exact backward compat with pre-AERO-C).
    dyn::StagePropertiesConfig stage;
    stage.mass_dry          = ov_mass_dry;
    stage.mass_propellant   = ov_mass_prop;
    if (aero_ov.has_inertia_block()) {
        stage.Ixx_full      = aero_ov.ixx_full_kg_m2;
        stage.Iyy_full      = aero_ov.iyy_full_kg_m2;
        stage.Izz_full      = aero_ov.izz_full_kg_m2;
        stage.Ixx_empty     = aero_ov.ixx_empty_kg_m2;
        stage.Iyy_empty     = aero_ov.iyy_empty_kg_m2;
        stage.Izz_empty     = aero_ov.izz_empty_kg_m2;
        stage.xcg_full      = aero_ov.xcg_full_m;
        stage.xcg_empty     = aero_ov.xcg_empty_m;
    } else {
        stage.Ixx_full      = 5.0;
        stage.Iyy_full      = 60.0;
        stage.Izz_full      = 60.0;
        stage.Ixx_empty     = 3.5;
        stage.Iyy_empty     = 35.0;
        stage.Izz_empty     = 35.0;
        stage.xcg_full      = 1.5;
        stage.xcg_empty     = 1.2;
    }
    stage.burn_time         = ov_burn_time;
    dyn::MassPropertiesConfig mass_cfg;
    mass_cfg.stages.push_back(std::move(stage));
    auto mass = std::make_shared<dyn::MassPropertiesModel>(std::move(mass_cfg));

    // ---- Aerodynamics --------------------------------------------------
    // J-CINEMA.1.1-AERO-C: when aero_ov carries a populated grid, build
    // the AerodynamicsModel from catalog tables (Rule #51 cross-source
    // KPI parity); otherwise fall back to the Qabthah1 synthetic grid.
    dyn::AeroTables tables;
    if (aero_ov.has_aero_grid()) {
        // Catalog truth path — use the operator's vehicle's actual aero.
        tables.ca = dyn::BoundedGridInterpolator(
            {aero_ov.mach_axis, aero_ov.alpha_axis_deg}, aero_ov.ca_grid);
        tables.cn = dyn::BoundedGridInterpolator(
            {aero_ov.mach_axis, aero_ov.alpha_axis_deg}, aero_ov.cn_grid);
        tables.cm = dyn::BoundedGridInterpolator(
            {aero_ov.mach_axis, aero_ov.alpha_axis_deg}, aero_ov.cm_grid);
    } else {
        // Qabthah1 synthetic baseline — bit-exact backward compat.
        std::vector<Scalar> mach  = {0.5, 1.0, 1.5, 2.0, 3.0, 5.0};
        std::vector<Scalar> alpha = {0.0, 5.0, 10.0, 15.0, 20.0};
        auto build_2d = [&](auto fn) {
            std::vector<Scalar> v;
            v.reserve(mach.size() * alpha.size());
            for (auto m : mach) for (auto a : alpha) v.push_back(fn(m, a));
            return v;
        };
        auto ca = build_2d([](Scalar m, Scalar a) {
            return 0.30 + 0.20 * std::exp(-((m - 1.0) * (m - 1.0)) / 0.5)
                        - 0.002 * a;
        });
        auto cn = build_2d([](Scalar m, Scalar a) {
            return 0.05 * a * (1.5 - 0.1 * m);
        });
        auto cm = build_2d([](Scalar m, Scalar a) {
            return -0.04 * a * (1.5 - 0.05 * m);
        });
        tables.ca = dyn::BoundedGridInterpolator({mach, alpha}, ca);
        tables.cn = dyn::BoundedGridInterpolator({mach, alpha}, cn);
        tables.cm = dyn::BoundedGridInterpolator({mach, alpha}, cm);
        // MAJOR-B — optional fin-control derivatives (Mach × deflection)
        // belong to the synthetic baseline only. Catalog aero rockets get
        // fin-control via a separate Phase-2 follow-up
        // (J-R7.RULE85.AERO-PHASE-2 — fin_deflection_coeffs.csv consumption).
        if (with_fin_control) {
            std::vector<Scalar> dfin = {0.0, 4.0, 8.0, 12.0, 16.0, 20.0};
            auto build_fin = [&](auto fn) {
                std::vector<Scalar> v;
                v.reserve(mach.size() * dfin.size());
                for (auto m : mach) for (auto d : dfin) v.push_back(fn(m, d));
                return v;
            };
            auto cnd = build_fin([](Scalar, Scalar d) { return kFinCnDeltaPerDeg * d; });
            auto cmd = build_fin([](Scalar, Scalar d) { return kFinCmDeltaPerDeg * d; });
            tables.cn_delta = dyn::BoundedGridInterpolator({mach, dfin}, cnd);
            tables.cm_delta = dyn::BoundedGridInterpolator({mach, dfin}, cmd);
        }
    }
    dyn::AerodynamicsConfig aero_cfg;
    // J-CINEMA.1.1-AERO-C: catalog-truth reference areas when supplied,
    // else the Qabthah1 synthetic 0.05 m² / 0.20 m / 0.20 m defaults.
    if (aero_ov.s_ref_m2 > 0.0 && aero_ov.l_ref_m > 0.0 && aero_ov.d_body_m > 0.0) {
        aero_cfg.S_ref  = aero_ov.s_ref_m2;
        aero_cfg.L_ref  = aero_ov.l_ref_m;
        aero_cfg.D_body = aero_ov.d_body_m;
    } else {
        aero_cfg.S_ref  = 0.05;
        aero_cfg.L_ref  = 0.20;
        aero_cfg.D_body = 0.20;
    }
    aero_cfg.compute_fin_drag = false;
    auto aero = std::make_shared<dyn::AerodynamicsModel>(
        std::move(aero_cfg), std::move(tables));

    // ---- Actuator ------------------------------------------------------
    dyn::ActuatorConfig act_cfg;
    act_cfg.tau_servo  = servo_tau;
    act_cfg.delta_max  = 15.0 * D2R;
    act_cfg.delta_min  = -act_cfg.delta_max;
    act_cfg.rate_max   = 300.0 * D2R;
    act_cfg.n_actuators = 4;
    auto act = std::make_shared<dyn::ActuatorModel>(act_cfg);

    // ---- Flight phase --------------------------------------------------
    dyn::FlightPhaseConfig phase_cfg;
    phase_cfg.auto_arm = true;
    phase_cfg.launch_hold_s = 0.0;
    phase_cfg.burnout_phase_hold_s = 0.0;
    phase_cfg.burnout_time = ov_burn_time;
    auto phase = std::make_shared<dyn::FlightPhaseManager>(std::move(phase_cfg));

    // ---- Dynamics ------------------------------------------------------
    dyn::RocketDynamicsConfig dyn_cfg;
    dyn_cfg.mass_dry = ov_mass_dry;
    dyn_cfg.mass_propellant = ov_mass_prop;
    dyn_cfg.gravity_model = dyn::GravityModel::Constant;
    dyn_cfg.use_inertia_derivative = true;
    dyn_cfg.inertia_derivative_max_norm = 0.0;
    dyn_cfg.inertia_derivative_dt = 1e-3;
    auto dyn_model = std::make_shared<dyn::RocketDynamics>(
        std::move(dyn_cfg),
        std::shared_ptr<const dyn::MassPropertiesModel>(mass));

    // ---- Simulator -----------------------------------------------------
    // Pass the shared mass model for ablation, separation/fault effects,
    // and mass-property telemetry.
    auto sim = std::make_shared<Simulator>(
        cfg, dyn_model, atm, prop, aero, act, phase, mass);

    return DefaultSimBundle{
        std::move(atm), std::move(prop), std::move(mass), std::move(aero),
        std::move(act), std::move(phase), std::move(dyn_model), std::move(sim),
    };
}

// ---------------------------------------------------------------------------
// design_spec_to_overrides (J-CINEMA.1.1, Rule #23 single source of truth)
// Maps the Embind ``DesignSpec`` the wizard emits (via
// web/src/composers/draftToDesignSpec.ts) into the four scalar overrides the
// factory understands. Shared by the WASM binding (createSimulatorFromSpec)
// and the host parity test so both paths agree by construction. ``mass_dry``
// uses total_dry_mass_kg (warhead included in mass_dry_kg) to match the
// liftoff mass the design badges already show.
// ---------------------------------------------------------------------------
inline DefaultSimOverrides design_spec_to_overrides(
        const jihad::design::DesignSpec& spec) {
    DefaultSimOverrides ov;
    ov.mass_dry_kg        = jihad::design::total_dry_mass_kg(spec);
    ov.mass_propellant_kg = spec.mass_propellant_kg;
    ov.thrust_max_N       = spec.thrust_max_N;
    ov.burn_time_s        = spec.burn_time_s;
    return ov;
}

}  // namespace jihad::sim
