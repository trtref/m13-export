/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional

//
// jihad/gnc/smoke_obscuration.hpp — Smoke screen obscuration primitive
// (J-R11.5.1-NEW, replacement for the deleted IR/RF countermeasure
// models after the 2026-05-18 visible-light-only scope cut).
//
// Purpose
// -------
// The seeker is now visible-light only (Spice / Switchblade / Lancet
// pattern); the dominant battlefield countermeasure against such a
// seeker is the *smoke screen* — CS canister, white-phosphorus (WP)
// shell, HC mortar smoke, or diesel-fuel fog generator — not flares
// or chaff. This primitive models a *localised, time-varying*
// extinction medium that sits on top of the global atmospheric
// transmittance computed by the sister primitive
// `atmospheric_transmittance.hpp` (J-R11.2.1, P19b track R11.2).
//
// Physics
// -------
// Beer–Lambert exponential attenuation, identical in form to the
// atmospheric primitive (Vincent 2016 §11; Thomas & Stamnes 1999 §2):
//
//     τ_smoke = exp( − α_smoke · L_through_cloud )
//
// where α_smoke [1/m] = (visible-band mass extinction coefficient
// [m²/kg]) × (local mass density [kg/m³]). For the four canonical
// battlefield obscurants the mass extinction coefficients in the
// visible band are tabulated in:
//
//   * CS               : ~3.0 m²/kg  (Lentz & Hubbard 1985)
//   * White-phosphorus : ~5.0 m²/kg  (Pfannenstiel 1994 — WP also
//                                     self-emits in the NIR; the
//                                     visible-only seeker sees the
//                                     obscuration component only)
//   * HC mortar smoke  : ~4.0 m²/kg  (FM 3-50 §3, Lentz 1985)
//   * Diesel fog       : ~2.5 m²/kg  (Hagan 2007 — droplet Mie
//                                     scattering, low-end of the
//                                     organic-fog distribution)
//
// Cloud evolution model (FM 3-50 §2 "Smoke Behaviour"):
//
//   * Radius grows linearly at `expansion_rate_m_s` until clipped at
//     `max_radius_m` (turbulent diffusion + buoyancy plateau).
//   * Centre drifts with the local wind plus a vertical-axis
//     buoyancy bias (most chemical smokes are warmer than ambient
//     and rise at ≈ 0.5 m/s in still air).
//   * Mass density decays exponentially with time constant
//     `density_decay_tau_s` (CS ≈ 60 s, HC ≈ 180 s, WP ≈ 300 s,
//     diesel fog several thousand seconds) as particles disperse
//     and fall out.
//
// Cloud profile is *uniform* within the radius (sphere of constant
// density). A Gaussian radial profile is a future refinement;
// adequate for visible-band LOS attenuation since the soft-edge
// effects average out over typical LOS chord lengths.
//
// Line-of-sight obscuration is computed by stepping along the LOS
// from observer to target in `integration_step_m` increments and
// accumulating optical depth for the segments whose centre lies
// inside the (time-evolved) cloud sphere. Multiple instances combine
// *multiplicatively* (Beer–Lambert: parallel slabs of attenuator
// stack as a product of transmittances and a sum of optical depths)
// in the multi-instance entry point.
//
// References
// ----------
//   * Vincent, J. D., "Fundamentals of Infrared Detector Operation
//     and Testing", 2nd ed., Wiley, 2016 — §11 covers smoke as a
//     visible / NIR attenuator: Beer–Lambert form, mass extinction
//     coefficient tables, and the deployment-time evolution model
//     adopted here.
//   * US Army TRADOC FM 3-50, "Smoke Operations", 1986 — operational
//     smoke doctrine: deployment patterns, CS / HC / WP canister
//     yields, wind-driven cloud lifetimes, and area-screening
//     tactics.
//   * Lentz, K. & Hubbard, B., "Optical properties of CS and HC
//     smokes", US Army Edgewood Arsenal Tech. Rpt. CRDC-TR-85096,
//     1985 — laboratory mass-extinction measurements that anchor the
//     CS / HC defaults used here.
//   * Pfannenstiel, T. J., "WP smoke characterisation", Proc. SPIE
//     2222, 1994 — white-phosphorus burning-smoke optical
//     properties, including the higher visible-band extinction
//     relative to CS.
//   * Hagan, L. M. et al., "Diesel fog screening — visible band
//     attenuation", Proc. SPIE 6553, 2007 — diesel-fuel fog mass
//     extinction in the visible band (droplet Mie scattering).
//
// Design notes
// ------------
//   * `flight_optional` per `docs/system/SOURCE_CATEGORIES.md`
//     (reclassified from `design_only` in J-R11.5.2-INTEGRATION,
//     2026-05-19, when `seeker_model.cpp` started consuming this
//     primitive on the visible-light optical hot path).  The
//     `applicable_profiles` field of the deps manifest restricts
//     this TU to `[linux, accelerated]` because the validator uses
//     raw `throw SmokeObscurationError` which does not compile
//     under the mcu `-fno-exceptions` ARM canary.  Operators
//     deploying onto a Cortex-M flight controller must therefore
//     omit `SmokeInstance`s from `SeekerInputs::smoke_screens`
//     (the seeker's empty-vector short-circuit preserves the
//     pre-J-R11.5.2 behaviour).
//   * Sister primitive to `atmospheric_transmittance.hpp`
//     (J-R11.2.1): atmosphere = global slab extinction, smoke =
//     local cloud extinction additive on top. Both use Beer–Lambert
//     and both surface the `below_detection_threshold` flag at
//     τ < 1e-4.
//   * Pure value types; no internal state. Two calls with identical
//     inputs produce bit-identical outputs under `-ffp-contract=off`.
//   * Throws `SmokeObscurationError` on invalid input (mirroring
//     `AtmosphericTransmittanceError`). `JIHAD_THROW_OR_TRAP` is
//     reserved for flight-essential code under the `mcu` profile
//     and is therefore NOT used here.
//
// @req SR-DSN-SMOKE-001 — Beer–Lambert visible-band extinction with
//                          per-kind default mass extinction
//                          coefficients (CS / WP / HC / diesel,
//                          anchored by Lentz 1985 / Pfannenstiel
//                          1994 / Hagan 2007) and full input
//                          validation via `SmokeObscurationError`.
// @req SR-DSN-SMOKE-002 — Time-evolving cloud model: linear radius
//                          expansion clipped at `max_radius_m`,
//                          exponential density decay with time
//                          constant `density_decay_tau_s`, and
//                          wind-driven centre drift with vertical
//                          buoyancy bias (FM 3-50 §2).
// @req SR-DSN-SMOKE-003 — LOS line integration with explicit step
//                          size, multiplicative Beer–Lambert
//                          composition across multiple
//                          `SmokeInstance`s, and a below-detection
//                          threshold flag at τ < 1e-4 (parity with
//                          the atmospheric transmittance primitive).

#pragma once

#include "jihad/common/types.hpp"

#include <stdexcept>
#include <vector>

namespace jihad::gnc {

// ---------------------------------------------------------------------------
// SmokeKind — battlefield obscurant taxonomy.
//
//   * CS              : Chlorobenzylidene-malononitrile (CS gas
//                       canister). Fast deploy, ~60 s effective
//                       lifetime, riot-control dual use.
//   * WhitePhosphorus : WP shell. Burns for 5 – 10 min and
//                       self-emits in the IR; the visible seeker
//                       sees the obscuration component only.
//   * HC              : Hexachloroethane mortar smoke. Standard
//                       battlefield mass screening, ~3 min
//                       lifetime, large clouds (≈ 100 m radius).
//   * DieselFog       : Vehicle-mounted diesel-fuel fog generator.
//                       Hours of duration; the longest persistence
//                       smoke in the catalog.
//   * Custom          : Caller supplies the visible-band mass
//                       extinction coefficient via
//                       `SmokeSpec::visible_extinction_per_density`.
// ---------------------------------------------------------------------------
// CLOSED-ENUM (Rule #24): adding SmokeKind requires:
//   - smoke_obscuration.cpp (extinction-coefficient lookup branch)
//   - test_smoke_obscuration.cpp + seeker_model FailReason wiring
//   - DAL C reviewer pass (R11 design-time scene generator; no flight
//     binary dependency yet)
// Rationale: 5 kinds cover the standard battlefield smoke catalog
// (CS gas, white phosphorus, hexachloroethane, diesel fog, plus Custom
// escape hatch for operator-specified extinction). A new value = new
// chemistry with bespoke extinction profile, not an enum extension.
enum class SmokeKind {
    CS,
    WhitePhosphorus,
    HC,
    DieselFog,
    Custom
};

// ---------------------------------------------------------------------------
// SmokeSpec — physical parameters of one smoke release.
//
// Defaults describe a CS canister: 0.5 kg/m³ initial mass density at
// the cloud centre, ~1.5 m/s radial growth, 30 m maximum radius,
// 60 s exponential density decay, and a 0.5 m/s buoyancy-driven
// vertical drift. Callers may override any field; the `Custom` kind
// requires `visible_extinction_per_density > 0` (validated).
// ---------------------------------------------------------------------------
struct SmokeSpec {
    SmokeKind kind = SmokeKind::CS;

    /// Initial mass density at deploy time (kg/m³, cloud centre).
    Scalar initial_density_kg_m3 = 0.5;

    /// Cloud-radius growth rate (m/s). Typical 1 – 3 m/s for
    /// wind-driven obscurants (FM 3-50 §2). Capped at `max_radius_m`.
    Scalar expansion_rate_m_s = 1.5;

    /// Maximum cloud radius (m). CS ≈ 30 m; HC mortar ≈ 100 m.
    Scalar max_radius_m = 30.0;

    /// Exponential density decay time constant (s). CS ≈ 60 s;
    /// HC ≈ 180 s; WP ≈ 300 s; diesel fog several thousand seconds.
    Scalar density_decay_tau_s = 60.0;

    /// Wind-driven drift, ground-frame x component (m/s).
    Scalar drift_velocity_x_m_s = 0.0;

    /// Wind-driven drift, ground-frame y component (m/s).
    Scalar drift_velocity_y_m_s = 0.0;

    /// Vertical drift (m/s). Most chemical smokes are warmer than
    /// ambient and rise at ≈ 0.5 m/s in still air (buoyancy bias).
    Scalar drift_velocity_z_m_s = 0.5;

    /// Visible-band mass extinction coefficient (m² / kg, equivalent
    /// to 1/m per kg/m³). Set to 0 to use the per-kind default from
    /// `default_visible_extinction`. Required > 0 for `Custom`.
    Scalar visible_extinction_per_density = 0.0;
};

// ---------------------------------------------------------------------------
// SmokeInstance — one deployed smoke release in the world frame.
//
// Time is measured in seconds since some caller-chosen reference t0
// (the same t0 used in `SmokeObscurationQuery::t_now_s`). The frame
// of `deploy_position_m` is the same as `query.observer_position_m`
// — typically a local ground / world frame.
// ---------------------------------------------------------------------------
struct SmokeInstance {
    Scalar          deploy_time_s     = 0.0;
    Eigen::Vector3d deploy_position_m = Eigen::Vector3d::Zero();
    SmokeSpec       spec;
};

// ---------------------------------------------------------------------------
// SmokeObscurationQuery — single LOS query against one or more
// `SmokeInstance`s.
//
// `integration_step_m` controls the LOS discretisation; smaller =
// more accurate, larger = faster. 1.0 m is adequate for cloud radii
// of tens of metres (~1 % truncation error in the chord length); use
// 0.1 – 0.5 m for grazing-edge geometries where the chord is small
// compared to the step.
// ---------------------------------------------------------------------------
struct SmokeObscurationQuery {
    Scalar          t_now_s             = 0.0;
    Eigen::Vector3d observer_position_m = Eigen::Vector3d::Zero();
    Eigen::Vector3d target_position_m   = Eigen::Vector3d::Zero();
    Scalar          integration_step_m  = 1.0;
};

// ---------------------------------------------------------------------------
// SmokeObscurationResult — output of `evaluate_single_instance` and
// `evaluate_multiple_instances`.
//
//   * transmittance                     fraction of incident
//                                       radiance surviving propagation
//                                       through *all* smoke instances
//                                       along the LOS (0 = opaque,
//                                       1 = no obscuration).
//   * optical_depth                     −ln(transmittance), summed
//                                       across instances.
//   * accumulated_path_through_smoke_m  total LOS path length [m]
//                                       inside any smoke instance.
//   * below_detection_threshold         τ < 1e-4 (parity with the
//                                       atmospheric transmittance
//                                       flag).
//   * instances_intersected             count of `SmokeInstance`s
//                                       whose cloud sphere the LOS
//                                       actually crossed.
// ---------------------------------------------------------------------------
struct SmokeObscurationResult {
    Scalar transmittance                    = 1.0;
    Scalar optical_depth                    = 0.0;
    Scalar accumulated_path_through_smoke_m = 0.0;
    bool   below_detection_threshold        = false;
    int    instances_intersected            = 0;
};

// ---------------------------------------------------------------------------
// SmokeObscurationError — thrown on invalid `SmokeSpec` or invalid
// `SmokeObscurationQuery` (e.g. non-positive integration step).
//
// `design_only` code uses `std::runtime_error` subclasses directly;
// `JIHAD_THROW_OR_TRAP` is reserved for flight-essential code under
// the `mcu` profile where exceptions are forbidden.
// ---------------------------------------------------------------------------
class SmokeObscurationError : public std::runtime_error {
   public:
    using std::runtime_error::runtime_error;
};

// ---------------------------------------------------------------------------
// validate_smoke_spec — range-check every `SmokeSpec` field.
//
// Throws `SmokeObscurationError` on:
//   * initial_density_kg_m3            ≤ 0
//   * expansion_rate_m_s               < 0
//   * max_radius_m                     ≤ 0
//   * density_decay_tau_s              ≤ 0
//   * SmokeKind::Custom AND
//     visible_extinction_per_density   ≤ 0
// ---------------------------------------------------------------------------
void validate_smoke_spec(const SmokeSpec& spec);

// ---------------------------------------------------------------------------
// default_visible_extinction — visible-band mass extinction
// coefficient (m² / kg ≡ 1/m per kg/m³) for each `SmokeKind`.
//
//   * CS               : 3.0  (Lentz & Hubbard 1985)
//   * WhitePhosphorus  : 5.0  (Pfannenstiel 1994)
//   * HC               : 4.0  (Lentz 1985, FM 3-50 §3)
//   * DieselFog        : 2.5  (Hagan 2007)
//   * Custom           : 0.0  (caller must supply
//                              `SmokeSpec::visible_extinction_per_density`)
// ---------------------------------------------------------------------------
Scalar default_visible_extinction(SmokeKind kind);

// ---------------------------------------------------------------------------
// CloudStateAtTime — snapshot of one cloud at a given time.
//
//   * centre_position_m     deploy position + drift_velocity · dt.
//   * current_radius_m      min(expansion_rate_m_s · dt, max_radius_m).
//   * current_density_kg_m3 initial_density_kg_m3 · exp(−dt / tau).
//
// For dt < 0 (cloud not yet released) the snapshot is
// {deploy_position, 0, 0} — zero radius, zero density.
// ---------------------------------------------------------------------------
struct CloudStateAtTime {
    Eigen::Vector3d centre_position_m     = Eigen::Vector3d::Zero();
    Scalar          current_radius_m      = 0.0;
    Scalar          current_density_kg_m3 = 0.0;
};
CloudStateAtTime evaluate_cloud_at(const SmokeInstance& instance, Scalar t_now_s);

// ---------------------------------------------------------------------------
// evaluate_single_instance — LOS obscuration from a single
// `SmokeInstance`.
//
// Algorithm:
//   1. validate_smoke_spec(instance.spec) — throws on bad input.
//   2. Throw on `integration_step_m` ≤ 0.
//   3. snap = evaluate_cloud_at(instance, query.t_now_s).
//   4. If radius == 0 or density == 0 → return transmittance = 1.
//   5. Step along observer → target in `integration_step_m`
//      increments; for each step centre lying inside the cloud
//      sphere accumulate α · step into the optical depth.
//   6. τ = clamp( exp(−optical_depth), [0, 1] ).
//   7. below_detection_threshold = (τ < 1e-4).
//   8. instances_intersected = (accumulated_path > 0) ? 1 : 0.
// ---------------------------------------------------------------------------
[[nodiscard]] SmokeObscurationResult evaluate_single_instance(
    const SmokeInstance& instance,
    const SmokeObscurationQuery& query);

// ---------------------------------------------------------------------------
// evaluate_multiple_instances — LOS obscuration from any number of
// independent `SmokeInstance`s, combined multiplicatively
// (Beer–Lambert: parallel slabs of attenuator stack as a product of
// transmittances and a sum of optical depths). An instance
// contributes to `instances_intersected` only when the LOS actually
// passes through its cloud (accumulated_path > 0).
// ---------------------------------------------------------------------------
[[nodiscard]] SmokeObscurationResult evaluate_multiple_instances(
    const std::vector<SmokeInstance>& instances,
    const SmokeObscurationQuery& query);

}  // namespace jihad::gnc
