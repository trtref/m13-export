/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential

// jihad/dynamics/aerodynamics.hpp — 6-DOF aerodynamic forces & moments.
//
// Hybrid port (Strategy B): Python is responsible for parsing CSV / DAT
// aero tables and building the BoundedGridInterpolators; C++ owns only the
// fast runtime path (compute_state) used in simulation hot loops.
//
// Parity reference: 6DOF_v4_pure/dynamics/aerodynamics.py
// (AdvancedAerodynamicsModel.get_forces_moments).
//
// Body frame: +X nose, +Y right, +Z down.

#pragma once

#include "jihad/common/types.hpp"
#include "jihad/dynamics/aero_interp.hpp"

#include <array>
#include <cstdint>
#include <optional>
#include <stdexcept>
#include <string>
#include <vector>

namespace jihad::dynamics {

// J-FAULT.2.3 (Phase 2, taxonomy B.5) — forward declaration for the
// optional fin-loss model. AerodynamicsModel holds a non-owning const
// pointer; null = bit-exact baseline (Rule #20). Defined in
// `jihad/dynamics/fin_loss.hpp` — the include lives in the .cpp only
// so the flight binary keeps the same include graph as pre-J-FAULT.2.3.
class FinLossModel;

// ---------------------------------------------------------------------------
// Output of compute_state()
// ---------------------------------------------------------------------------
struct AeroState {
    Vector3 forces = Vector3::Zero();        // body frame N
    Vector3 moments = Vector3::Zero();       // body frame N·m
    Scalar alpha = 0.0;                      // rad
    Scalar beta = 0.0;                       // rad
    Scalar alpha_total = 0.0;                // rad
    Scalar mach = 0.0;                       // clamped to table bounds
    Scalar mach_raw = 0.0;                   // unclamped
    Scalar reynolds = 0.0;
    Scalar CA = 0.0;
    Scalar CN = 0.0;
    Scalar CM = 0.0;
    Scalar CY = 0.0;
    // J-MOC Phase 2 — wind-axis drag force (N). Pure DIAGNOSTIC output: the
    // component of the final aerodynamic force opposing the wind-relative
    // velocity, i.e. -(forces · v_hat). The energy guard (F·v ≤ 0) makes this
    // ≥ 0 by construction. NOT fed back into `forces`/`moments` — adding it to
    // the 6-DOF sum would double-count, so it stays output-only (Rule #20
    // bit-exact trajectory). Zero on the low-airspeed / rejected-input paths.
    Scalar drag_force_n = 0.0;
    Scalar Cn = 0.0;
    Scalar Cl = 0.0;
    std::array<Scalar, 4> fin_drag{0.0, 0.0, 0.0, 0.0};
    // J-CATALOG-WIRE.2.B-CPP — per-fin hinge-moment coefficient CH_d·|delta|,
    // one entry per control fin. Diagnostic ONLY (servo torque envelope) —
    // NOT folded into `moments`. All-zero when ch_delta_2d is absent (Rule
    // #20 bit-exact). Multiply by q̄·S_ref·D_body to recover N·m.
    std::array<Scalar, 4> hinge_moment_coeff{0.0, 0.0, 0.0, 0.0};
    // J-GNC-HINGE (2026-07-15) — per-fin hinge moment already in N·m: the
    // coefficient above scaled by the SAME q̄·S_ref·D_body normalisation as the
    // body moments (`torqc`). This is the aero-truth actuator load the servo
    // fights this tick (Rule #108 single-source — the closed-loop trace reads
    // THIS rather than re-deriving with a constant Ch_δ). Diagnostic only,
    // NEVER folded into `moments`. All-zero when ch_delta_2d is absent.
    std::array<Scalar, 4> hinge_moment_Nm{0.0, 0.0, 0.0, 0.0};
    // J-GNC-HINGE — true when the aero model has a ch_delta table, i.e. the
    // hinge-moment values above are real data (a legitimate zero at a
    // zero-deflection tick, NOT "no data"). False ⇒ no hinge model.
    bool has_hinge_moment = false;
    Scalar CN_control = 0.0;
    // Exact additive pitch-coefficient decomposition used to form CM. These
    // are diagnostics emitted from the live equation, never recomputed by a
    // trace consumer: CM = CM_static + CM_damping + CM_control +
    // CM_reference_transfer.
    Scalar CM_static = 0.0;
    Scalar CM_damping = 0.0;
    Scalar CM_control = 0.0;
    Scalar CM_reference_transfer = 0.0;
    Scalar CY_control = 0.0;
    Scalar Cn_control = 0.0;
    Scalar M_roll = 0.0;
    Scalar M_pitch = 0.0;
    Scalar M_yaw = 0.0;
    // Rule #12 — set to true when compute_state rejects poisoned inputs
    // (NaN/Inf velocity, q_dyn, rho, sound_speed). The caller can use
    // this flag for FDIR telemetry without inspecting every output field.
    bool rejected_inputs = false;
};

// ---------------------------------------------------------------------------
// AeroTables — pre-loaded interpolators (built in Python from CSV/DAT)
// ---------------------------------------------------------------------------
struct AeroTables {
    // Required: axial force (Mach, alpha_deg) → CA  [optional 3-D adds Re].
    //
    // Two operating modes (R3.13b.5):
    //
    //   A) Legacy single-table mode (``ca_motor_off == std::nullopt``):
    //      ``ca`` is consulted for both motor states. Plume effect is
    //      modelled by the scalar multiplier ``cfg_.CA_motor_multiplier``
    //      applied when ``motor_on == true``. This is the path for all
    //      rockets that ship only ``aero_coeffs.csv`` or a single
    //      ``ca_3d_coeffs*.csv`` table.
    //
    //   B) Motor on/off pair mode (``ca_motor_off.has_value() == true``):
    //      ``ca`` holds the motor_on table; ``ca_motor_off`` holds the
    //      motor_off table. Runtime switching selects the table by the
    //      ``motor_on`` flag and ``CA_motor_multiplier`` is suppressed —
    //      the plume effect is already baked into the wind-tunnel data.
    //      This mirrors ``_load_ca_3d_motor_pair`` /
    //      ``_get_axial_force_coeff`` in the Python reference at
    //      ``6DOF_v4_pure/dynamics/aerodynamics.py``.
    //
    // The two tables in mode (B) share schema and bounds-derivation
    // logic but need not share identical axes; the constructor takes
    // the intersection of their (Mach, alpha, Reynolds) bounds.
    BoundedGridInterpolator ca;                          // primary (motor_on in mode B)
    std::optional<BoundedGridInterpolator> ca_motor_off; // mode-B switch table
    bool ca_has_reynolds = false;

    // Optional launcher-support axial coefficient CAA(Mach, rho*V/mu).
    // This is aerodynamic catalog data, not launcher configuration.  The
    // AerodynamicsModel owns interpolation and exposes the evaluated value to
    // the launcher boundary only while the vehicle is constrained. Evaluation
    // preserves AERO.CPP::interpolm_ binary32, Mach-first, bounded arithmetic.
    // Missing preserves every existing rocket's aero path unchanged.
    std::optional<BoundedGridInterpolator> launcher_support_caa;

    // Required: normal force & pitching moment.
    //
    // Alpha convention is derived once, fail-loud, from the shared axis:
    //   * axis >= 0 only: magnitude table; runtime restores alpha's sign.
    //   * axis spans <0 and >0: signed table; runtime queries signed alpha
    //     directly, preserving authored asymmetry.
    // CN and CM must have byte-identical axes so they cannot silently select
    // different conventions. See AerodynamicsModel::uses_signed_static_alpha.
    BoundedGridInterpolator cn;       // 2-D (Mach, alpha_deg)
    BoundedGridInterpolator cm;       // 2-D (Mach, alpha_deg)

    // Optional: damping derivatives.
    std::optional<BoundedGridInterpolator> cmq;   // 2-D (Mach, alpha)
    std::optional<BoundedGridInterpolator> cnq;   // 2-D (Mach, alpha)
    std::optional<BoundedGridInterpolator> clp;   // 2-D (Mach, alpha_total)
    std::optional<BoundedGridInterpolator> clnr;  // 2-D (Mach, beta)
    std::optional<BoundedGridInterpolator> cyr;   // 2-D (Mach, beta)

  // Optional: fin effectiveness — either 2-D (Mach, delta) or 3-D (Mach, alpha,
  // delta).
    std::optional<BoundedGridInterpolator> cn_delta;   // 2-D or 3-D
    std::optional<BoundedGridInterpolator> cm_delta;   // 2-D or 3-D
    bool fin_effectiveness_3d = false;                 // true → uses 3-D table

    // Optional: per-fin drag from fin deflection.
    std::optional<BoundedGridInterpolator> cd_delta;   // 2-D (Mach, delta)

    // Optional: roll moment from fin roll deflection.
  std::optional<BoundedGridInterpolator>
      cll_roll; // 3-D (Mach, alpha_total, def_roll)

    // J-CATALOG-WIRE.2.B-CPP — fin Cl_d / CH_d runtime wire (closes the C++
    // half of the catalog Cl_d/CH_d capture; the Python parser side landed
    // in J-CATALOG-WIRE.2.FIN-CL-CH).
    //
    //   cll_delta_2d — rolling moment from a PITCH-channel fin deflection
    //     (cross-coupling), 2-D (Mach, |delta|_deg). Semantically DISTINCT
    //     from cll_roll (roll from a ROLL deflection): on an asymmetric fin
    //     set (e.g. single-tail BTT airframes) a pitch command leaks a
    //     parasitic roll moment. Folded into the BODY roll moment in
    //     compute_state. nullopt ⇒ no cross-coupling (Rule #20 bit-exact for
    //     every airframe shipping the 4-col canonical fin table).
    std::optional<BoundedGridInterpolator> cll_delta_2d;  // 2-D (Mach, delta)
    //   ch_delta_2d — HINGE moment per fin deflection (servo torque), 2-D
    //     (Mach, |delta|_deg). This is the actuator load the servo must
    //     hold, NOT an airframe body moment — it is exposed per fin in
    //     AeroState.hinge_moment_coeff for servo-torque-envelope checks and
    //     is NEVER added to the body moments (adding an internal reaction to
    //     the 6-DOF moment sum would be a physics error). nullopt ⇒ all-zero.
    std::optional<BoundedGridInterpolator> ch_delta_2d;   // 2-D (Mach, delta)
};

// ---------------------------------------------------------------------------
// Configuration
// ---------------------------------------------------------------------------
// CLOSED-ENUM (Rule #24): adding FinConfig requires:
//   - aerodynamics.cpp fin-mixing path + allocation.hpp::FinLayout (mirror)
//   - presets.py fin-layout decoding + wizard YAML enum
//   - DAL B reviewer pass (drives control-surface mixing on every tick)
// Rationale: 2 layouts (X / Plus) cover cruciform missiles industry-wide.
// A new value = new airframe class, an architectural decision.
enum class FinConfig { X, Plus };
// CLOSED-ENUM (Rule #24): adding FinLocation requires:
//   - aerodynamics.cpp (CL/CN/CM branch per fin location)
//   - allocation.hpp::FinLocation (mirror enum) kept in lock-step
//   - shared/schemas/enums/vehicle.yaml::FinLocation + UI codegen
//   - aerodynamics.py::allowed_fin_locations (Python 6DoF)
//   - Rule #18 stability derivation (response_type depends on this)
//   - DAL B reviewer pass (drives stability classification + sign math)
// Rationale: 3 placements (Tail, Canard, Both) exhaust the fixed-fin
// missile taxonomy. New value = new airframe family, not an extension.
// FinLocation: where control fins are mounted on the airframe. `Both`
// (tail + canard) is used by blended-allocation tactical missiles and is
// kept in lock-step with `shared/schemas/enums/vehicle.yaml::FinLocation`
// (UI codegen) and `aerodynamics.py::allowed_fin_locations` (Python 6DoF).
enum class FinLocation { Tail, Canard, Both };

// Policy for coefficient queries below the first authored Mach station.
// HoldLowestSlice is the fleet-safe default. LinearExtrapolateFirstInterval
// reproduces legacy decks whose executed interpolation contract extends the
// first two Mach slices down to Mach 0; it must be explicitly catalog-authored.
enum class LowMachTablePolicy {
    HoldLowestSlice,
    LinearExtrapolateFirstInterval,
};

// Policy for static CN/CM queries outside the authored alpha axis.  Holding the
// envelope is the fleet-safe default.  Boundary-interval extrapolation is an
// explicit source-deck contract: the first/last two authored alpha stations
// remain authoritative and are extended linearly by lookup_2d().
enum class StaticAlphaTablePolicy {
    HoldAuthoredEnvelope,
    LinearExtrapolateBoundaryIntervals,
};

// Definition of aerodynamic sideslip beta from body-axis air velocity.
// ThreeDimensionalVelocity is the conventional
// atan2(v, sqrt(u^2 + w^2)) definition and remains the fleet-safe default.
// AxialYawPlane is the independent-plane source-deck definition atan2(v, u);
// it is appropriate only when the CN/CM deck was reduced independently in
// the pitch and yaw planes.
enum class SideslipAnglePolicy {
    ThreeDimensionalVelocity,
    AxialYawPlane,
};

// Policy for converting aerodynamic coefficients into body-axis forces.
// CrossflowEnergyGuard is the fleet-safe modern default.  DirectBodyCoefficient
// forces preserve source decks that apply Fx/Fy/Fz = q*S*C directly at every
// angle and do not contain a separate high-alpha crossflow/energy projection.
enum class ForceApplicationPolicy {
    CrossflowEnergyGuard,
    DirectBodyCoefficients,
};

// Angle used when querying CA tables.  TotalAngle is the fleet-safe default
// for 3-D aero reductions.  PitchPlaneAlpha preserves source decks whose
// axial coefficient was authored as CA(Mach, |alpha_pitch|, Reynolds) while
// yaw/beta were reduced independently.
enum class CAAnglePolicy {
    TotalAngle,
    PitchPlaneAlpha,
};

// Coordinate carried by the third axis of a Reynolds-aware CA table.
//
// Dimensionless is the physical Reynolds number rho*V*L_ref/mu and remains
// the fleet-safe default.  RhoVelocityOverMuPerMeter preserves source decks
// whose authored axis is rho*V/mu [1/m].  The latter is not a vehicle special
// case: it is an explicit table-domain contract and therefore applies to any
// catalog that declares the same reduction convention.
enum class CAReynoldsCoordinate {
    Dimensionless,
    RhoVelocityOverMuPerMeter,
};

// CLOSED-ENUM (Rule #24): adding DampingUnits requires:
//   - aerodynamics.cpp::compute_damping unit-conversion branch
//   - aerodynamics.py mirror unit handling
//   - DAL B reviewer pass (units error in damping = silent NaN in EKF)
// Rationale: 2 units (PerRad / PerDeg) cover the industry standard
// (SI vs degrees). A new value = new unit system, an architectural
// decision (rare).
enum class DampingUnits { PerRad, PerDeg };

// Reference frame used when the authored damping deck multiplies body rates.
// CoordinateRelative is the physical default for a vehicle state whose
// quaternion/rates are relative to its integration frame.  Inertial supports
// recovered decks that were reduced against inertial p/q/r; callers then
// supply the coordinate-frame angular velocity so the conversion is explicit.
enum class DampingRateReference { CoordinateRelative, Inertial };

struct AerodynamicsConfig {
    Scalar S_ref = 0.0;           // reference area (m²)
    // Axial characteristic length (m), used for Reynolds number. It is not
    // the pitch/yaw moment-coefficient reference length; that is D_body.
    Scalar L_ref = 0.0;
    // Caliber (m), used by pitch/yaw/roll moment dimensionalisation,
    // reference-point moment transfer, and rotational damping.
    Scalar D_body = 0.0;

    // Default damping derivatives (used when tables are absent).
    Scalar CMq_default = -5.0;
    Scalar Cnq_default = -5.0;
    Scalar Clp_default = -0.5;

    // Multipliers (domain-randomization knobs).
    Scalar CA_motor_multiplier = 1.05;
    Scalar CA_multiplier = 1.0;
    Scalar CN_multiplier = 1.0;
    Scalar CM_multiplier = 1.0;

    // ---- Phase 16 K Tier-2 — additional aero MC dispersion multipliers -----
    // 9 NEW linear scaling multipliers (default 1.0 / 0.0 ⇒ bit-exact baseline
    // — Rule #20). Each represents a Rule #34 approximation: a single scalar
    // captures the dispersion of the underlying coefficient/term. The
    // declared error budget vs. CFD/wind-tunnel ground truth is ±15% for
    // each (matches the Phase 16 K Tier-1 cn_alpha + cm_q multipliers).
    //
    // Wired in compute_state() unless noted otherwise:
    //
    //   CY_multiplier            — side-force coefficient (sideslip)
    //   Clp_multiplier           — roll damping derivative
    //   Cnr_multiplier           — yaw damping derivative (named Clnr in the
    //                              codebase; the multiplier name follows the
    //                              MC dispersion field convention)
    //   CN_delta_multiplier      — fin normal control authority (pitch fin)
    //   CM_delta_multiplier      — fin pitch control authority
    //   CP_shift_m               — longitudinal CP offset (m, additive on
    //                              moment_reference_point); only takes effect
    //                              when moment_reference_point is set
    //   base_drag_multiplier     — scales CA only when motor_on = false (base
    //                              drag dominates motor-off CA in tactical
    //                              missiles; Pisacane & Moore §5.4.3
    //                              approximation, Rule #34)
    //   compressibility_multiplier — scales CA only when mach_raw > 0.8
    //                                (transonic/supersonic drag-rise band)
    //   fin_effectiveness_multiplier — uniform scale on all 4 fins (control
    //                                 authority CN/CM/CY/Cn_control AND
    //                                 per-fin drag); represents ice/debris/
    //                                 vibration-induced authority loss
    //
    // NOT wired in compute_state() — see test header for the deferred path:
    //
    //   Magnus_multiplier        — Magnus moment is computed in
    //                              SpinStabilizationModel (separate class),
    //                              NOT in AerodynamicsModel::compute_state.
    //                              The field is exposed here for pybind
    //                              symmetry with the other 9 multipliers so
    //                              the MC dispersion plumbing has a single
    //                              attach surface. Wiring inside
    //                              SpinStabilizationModel is deferred to
    //                              J-FAULT.16.K-MAGNUS-WIRE (wider sweep).
    //                              Rule #36 honest disclosure: this field
    //                              does NOT affect compute_state output.
    Scalar CY_multiplier = 1.0;
    Scalar Clp_multiplier = 1.0;
    Scalar Cnr_multiplier = 1.0;
    Scalar CN_delta_multiplier = 1.0;
    Scalar CM_delta_multiplier = 1.0;
    Scalar CP_shift_m = 0.0;
    Scalar Magnus_multiplier = 1.0;  // captured-but-inert (see comment above)
    Scalar base_drag_multiplier = 1.0;
    Scalar compressibility_multiplier = 1.0;
    Scalar fin_effectiveness_multiplier = 1.0;

    // ---- J-CAH.FIX — asymmetric (wing incidence / camber) zero-alpha offsets --
    // A fixed-incidence WING makes lift at alpha = 0. These constant offsets
    // remain separate from both supported static-table contracts (signed alpha
    // and non-negative magnitude) and are added to TOTAL CN/CM after lookup.
    // Sign follows the sim
    // convention (F_normal = q·S·CN in +body-z = DOWN ⇒ lift-up is NEGATIVE CN).
    // 0 ⇒ bit-exact for every symmetric (wingless / zero-incidence) airframe.
  Scalar wing_cn0_incidence =
      0.0; // zero-alpha normal-force offset (lift-up < 0)
    Scalar wing_cm0_incidence = 0.0;  // zero-alpha pitch-moment offset (about CG)

    // ---- R3.8.7 — Hypersonic / real-gas correction toggle -----------------
    // When ``true`` and freestream Mach > 5, ``get_axial_force_coeff`` blends
    // the table-extrapolated CA with a modified-Newtonian estimate
    //
    //     CA_newton = Cp_max(M, γ_eff) · sin²(θ_cone)
    //
    // where ``Cp_max`` comes from
    // :cpp:class:`jihad::dynamics::HighMachAero` (R3.8.1) using the
    // real-gas effective γ at the local stagnation temperature. The blend
    // ramps linearly from 0 % at Mach 5 to 100 % at Mach 7 to avoid a
    // trajectory discontinuity at the cross-over.
    //
    // Default ``false`` keeps every legacy run bit-exact. The toggle is
    // surfaced in the wizard as Page17 ``enableHighMachCorrections``
    // (J-R3.8.7) and propagated server-side via
    // ``RunRequest.enable_high_mach_corrections``.
    //
    // @req SR-AER-HMA-003
    bool apply_high_mach_correction = false;

    /// Half-angle of the equivalent Newtonian cone (degrees). 12° is a
    /// reasonable default for tactical-missile slender bodies; tactical
    /// boost-glide with sharper noses use 8°, blunt re-entry shapes 30+°.
    /// Only consulted when ``apply_high_mach_correction == true``.
    Scalar high_mach_cone_half_angle_deg = 12.0;

    /// Mach number at which the modified-Newtonian blend begins (and from
    /// which it ramps to 100 % over the next 2 Mach). ``nullopt`` keeps the
    /// legacy hard-coded cross-over of Mach 5 — every pre-existing run stays
    /// bit-exact (Rule #20). When set, the cross-over is moved to this Mach so
    /// the correction can activate exactly where a rocket's CA/CN/CM table
    /// stops being valid (its upper Mach bound, ``mach_max()``) rather than at
    /// an arbitrary fleet-wide 5. Tables top out at Mach 3–5, so the value is
    /// always ≥ 3 ≥ 1 and ``HighMachAero::cp_max_modified_newtonian`` (valid
    /// for Mach ≥ 1) never traps. Only consulted when
    /// ``apply_high_mach_correction == true``.
    /// @req SR-AER-HMA-003
    std::optional<Scalar> mach_high_correction_crossover;

    bool compute_fin_drag = true;

    LowMachTablePolicy low_mach_table_policy =
        LowMachTablePolicy::HoldLowestSlice;

    StaticAlphaTablePolicy static_alpha_table_policy =
        StaticAlphaTablePolicy::HoldAuthoredEnvelope;

    SideslipAnglePolicy sideslip_angle_policy =
        SideslipAnglePolicy::ThreeDimensionalVelocity;

    ForceApplicationPolicy force_application_policy =
        ForceApplicationPolicy::CrossflowEnergyGuard;

    CAAnglePolicy ca_angle_policy = CAAnglePolicy::TotalAngle;

    // Interpretation of the third coordinate in a Reynolds-aware CA table.
    // This affects only CA lookup; L_ref remains the physical axial geometry
    // used by all other consumers.
    CAReynoldsCoordinate ca_reynolds_coordinate =
        CAReynoldsCoordinate::Dimensionless;

    // CG-shift moment-transfer reference point (m from nose).  nullopt = none.
    std::optional<Scalar> moment_reference_point;

    bool negate_Cnq = true;
    DampingUnits damping_units = DampingUnits::PerRad;
    DampingRateReference damping_rate_reference =
        DampingRateReference::CoordinateRelative;

    // Fin-channel mapping (1-indexed permutation of [1,2,3,4]).
    std::array<int, 4> fin_channel_mapping{1, 2, 3, 4};

    FinConfig fin_config = FinConfig::X;
    FinLocation fin_location = FinLocation::Tail;

    // Rule #31 — Number of fins (Barrowman: CN ∝ n_fins). Default 4
    // for backward compatibility. 3/6/8 fins scale CN_control and
    // fin drag proportionally.
    int n_fins = 4;

    // Bound overrides (rare — defaults derived from loaded tables).
    std::optional<Scalar> mach_min;
    std::optional<Scalar> mach_max;
    std::optional<Scalar> alpha_min_deg;
    std::optional<Scalar> alpha_max_deg;
    std::optional<Scalar> delta_min_deg;
    std::optional<Scalar> delta_max_deg;
    std::optional<Scalar> reynolds_min;
    std::optional<Scalar> reynolds_max;
};

// ---------------------------------------------------------------------------
// AerodynamicsModel
// ---------------------------------------------------------------------------
class AerodynamicsModel {
   public:
    AerodynamicsModel(AerodynamicsConfig config, AeroTables tables);

    // ----- Runtime hot path -------------------------------------------------
    // Inputs:
    //   velocity_ned          — m/s, NED frame
    //   angular_velocity_body — p,q,r in rad/s, body frame
    //   quaternion            — [w,x,y,z] body-to-NED
    //   q_dyn                 — 0.5 ρ V² (Pa); typically computed by EOM
    //   rho                   — air density (kg/m³)
    //   control_input         — 4 fin angles (rad)
    //   motor_on              — selects motor_on/motor_off CA table when
    //                           AeroTables::ca_motor_off is provided;
    //                           else multiplies CA by CA_motor_multiplier
    //                           in single-table legacy mode (R3.13b.5).
    //   sound_speed           — m/s
    //   dynamic_viscosity     — Pa·s; if nullopt, derived from sound_speed
    //   cg_position           — m from nose; needed if moment_reference_point set
    //   coordinate_frame_angular_velocity_ned — rad/s; used only when the
    //                           authored damping deck selects Inertial rates
  AeroState
  compute_state(const Vector3 &velocity_ned,
                const Vector3 &angular_velocity_body, const Vector4 &quaternion,
                Scalar q_dyn, Scalar rho,
                            const std::array<Scalar, 4>& control_input,
                bool motor_on = false, Scalar sound_speed = 340.0,
                            std::optional<Scalar> dynamic_viscosity = std::nullopt,
                            std::optional<Scalar> cg_position = std::nullopt,
                const Vector3 &coordinate_frame_angular_velocity_ned =
                                    Vector3::Zero(),
                bool preserve_quaternion_norm = false) const;

    // ----- Read-only accessors ---------------------------------------------
    const AerodynamicsConfig& config() const noexcept { return cfg_; }
    const AeroTables& tables() const noexcept { return tables_; }

    Scalar mach_min() const noexcept { return mach_min_; }
    Scalar mach_max() const noexcept { return mach_max_; }
    Scalar alpha_min_deg() const noexcept { return alpha_min_deg_; }
    Scalar alpha_max_deg() const noexcept { return alpha_max_deg_; }
    Scalar delta_min_deg() const noexcept { return delta_min_deg_; }
    Scalar delta_max_deg() const noexcept { return delta_max_deg_; }
    Scalar reynolds_min() const noexcept { return reynolds_min_; }
    Scalar reynolds_max() const noexcept { return reynolds_max_; }

    /// True when CN/CM span negative and positive alpha and are therefore
    /// queried with signed alpha. False means a non-negative magnitude table
    /// whose direction is restored outside the interpolator.
    bool uses_signed_static_alpha() const noexcept {
        return static_coefficients_use_signed_alpha_;
    }

    /// @return true when the model is in motor on/off pair mode
    /// (``AeroTables::ca_motor_off.has_value()``); ``CA_motor_multiplier``
    /// is suppressed in this mode. R3.13b.5.
    bool has_motor_pair() const noexcept {
        return tables_.ca_motor_off.has_value();
    }

    /// True when the catalog supplies the optional launcher-support CAA
    /// surface.  Absence is valid for rockets whose launcher does not select
    /// that aerodynamic contract.
    bool has_launcher_support_axial_table() const noexcept {
        return tables_.launcher_support_caa.has_value();
    }

    /// Evaluate the catalog-owned launcher-support CAA surface at
    /// (Mach, rho*V/mu [1/m]).  The interpolator applies its declared bounded
    /// edge policy.  Calling this without a table is a configuration error.
    Scalar launcher_support_axial_coefficient(
        Scalar mach, Scalar reynolds_per_m) const;

    /// Update reference length mid-flight (multi-stage L_ref recompute).
    /// Validates Rule #32 envelope before applying.
    /// @req SR-DSN-MULTISTAGE-LENGTH-001
    void set_reference_length(Scalar L_ref);

    /// J-FAULT.2.3 (Phase 2, taxonomy B.5) — attach an optional
    /// FinLossModel. The aero compute path multiplies CN_α / CM_q /
    /// Cnr by the model's per-tick `cn_alpha_multiplier()` etc when
    /// any fin is lost (Rule #34 linear approximation). Null = bit-
    /// exact baseline (Rule #20 — no fault path stays byte-identical).
    /// Non-owning; the Simulator owns the unique_ptr<FinLossModel>.
    /// Idempotent: calling again replaces the reference; passing null
    /// detaches.
    /// @req SR-DYN-FIN-LOSS-001
    void set_fin_loss_model(const FinLossModel* model) noexcept {
        fin_loss_ = model;
    }
    [[nodiscard]] bool has_fin_loss_model() const noexcept {
        return fin_loss_ != nullptr;
    }

    /// F-AERO-1 (J-R-AERO-1) — diagnostic counter that increments once per
    /// `compute_state()` call when the freestream Mach exceeds the table
    /// upper bound (`mach_raw > mach_max_`) AND the high-Mach correction
  /// is OFF (`cfg_.apply_high_mach_correction == false`). FRG-COMP-005
  /// extrapolates the last authored Mach interval rather than clamping it;
  /// the counter therefore means "table-envelope extrapolation without a
  /// high-Mach physics correction", not "silent clamp".
    ///
    /// The counter is auditable from tools/check_* via the pybind
    /// `envelope_exceeded_count` property on `AerodynamicsModel`.
    /// Defaults to 0 on construction; never decreases except via
    /// `reset_envelope_exceeded_count()`.
    ///
  /// Rule #36 (output provenance): operators reading `AeroState.mach_raw`
  /// can correlate a non-zero counter delta with coefficient extrapolation
  /// outside the authored Mach envelope.
    std::uint64_t envelope_exceeded_count() const noexcept {
        return envelope_exceeded_count_;
    }
    /// Reset hook — exposed for per-tick rebaselining without rebuilding
    /// the model. `const` because the counter is mutable diagnostic state.
    void reset_envelope_exceeded_count() const noexcept {
        envelope_exceeded_count_ = 0;
    }

    // J-R7.72 (Zarchan Ch.5) — near-trim linear pitch-moment-coefficient slope
    // C_mα = ∂C_M/∂α (per rad) at the given Mach, finite-differenced from the
    // static moment table. This is the airframe short-period stiffness term: the
    // Simulator forms ω_af = √|C_mα · q̄ · S_ref · D_body / I_yy| (the dimensional
    // pitch moment uses D_body — see compute_state's torqc = q̄·S_ref·D_body) to
    // fold the airframe fast mode into the dt-step guard.
    Scalar cm_alpha_per_rad(Scalar mach) const;

    // ----- Static helpers exposed for tests --------------------------------
    static Matrix3 quaternion_to_rotation_matrix(const Vector4& q);

   private:
    AerodynamicsConfig cfg_;
    AeroTables tables_;

    // Derived bounds (populated from tables ∩ config overrides).
    Scalar mach_min_ = 0.3;
    Scalar mach_max_ = 11.0;
    Scalar alpha_min_deg_ = 0.0;
    Scalar alpha_max_deg_ = 20.0;
    Scalar delta_min_deg_ = -20.0;
    Scalar delta_max_deg_ = 20.0;
    Scalar reynolds_min_ = 1e5;
    Scalar reynolds_max_ = 6e7;

    // Derived exactly once in the constructor from the common CN/CM alpha
    // axis. Keeping this as immutable model state avoids per-tick inference
    // and makes the hot-path branch deterministic (Rules #20/#26).
    bool static_coefficients_use_signed_alpha_ = false;
    // The catalog's ZO_n booster contains a signed (anti-symmetric) Cnq
    // column. Preserve its authored negative-alpha rows; other damping
    // columns retain their historical magnitude-table contract.
    bool cnq_uses_signed_alpha_ = false;

    std::array<int, 4> fin_remap_{0, 1, 2, 3};  // 0-indexed
    bool needs_fin_remap_ = false;

  // F-AERO-1 (J-R-AERO-1) — out-of-envelope extrapolation counter.
    // Incremented in `compute_state()` whenever mach_raw exceeds mach_max_
  // AND the high-Mach Newtonian correction is OFF.
    // Mutable because the counter is diagnostic state — compute_state stays
    // logically const (does not alter the tables or config).
    mutable std::uint64_t envelope_exceeded_count_ = 0;

    // J-FAULT.2.3 — optional non-owning FinLossModel reference. Null
    // (default) ⇒ bit-exact pre-J-FAULT.2.3 baseline (Rule #20). When
    // non-null the compute_state path multiplies CN_α / damping by the
    // model's `cn_alpha_multiplier()` etc to model the lost authority.
    const FinLossModel* fin_loss_ = nullptr;

    // Helpers
    //
  // ``mach`` is the FRG-COMP-005 coefficient coordinate and may lie outside
  // the authored axis, in which case the last source interval is
  // extrapolated. ``mach_raw`` is also passed to the R3.8.7 hypersonic
  // correction so it can blend above the table envelope.
    Scalar get_axial_force_coeff(Scalar mach, Scalar alpha_deg, Scalar reynolds,
                                 bool motor_on, Scalar mach_raw) const;
    void get_normal_moment_coeffs(Scalar mach, Scalar alpha_deg, Scalar& CN,
                                  Scalar& CM) const;
    void get_damping_derivatives(Scalar mach, Scalar alpha_deg, Scalar beta_deg,
                                 Scalar alpha_total_deg, Scalar alpha_deg_signed,
                               Scalar &CMq, Scalar &CNq, Scalar &Clp,
                               Scalar &Clnr, Scalar &Cyr) const;
    void get_fin_effectiveness(Scalar mach, Scalar alpha_deg, Scalar delta_deg,
                               Scalar& CN_delta, Scalar& CM_delta) const;
    Scalar get_fin_drag_coeff(Scalar mach, Scalar delta_deg) const;
    std::optional<Scalar> get_roll_moment_coeff(Scalar mach,
                                                 Scalar alpha_total_deg,
                                                 Scalar def_roll_deg) const;
    // J-CATALOG-WIRE.2.B-CPP — 2-D (Mach, |delta|_deg) lookups; both return
    // 0.0 when their table is absent (Rule #20 bit-exact baseline).
    Scalar get_roll_cross_coupling_coeff(Scalar mach, Scalar delta_deg) const;
    Scalar get_hinge_moment_coeff(Scalar mach, Scalar delta_deg) const;
    Scalar lookup_2d(const BoundedGridInterpolator& table, Scalar axis0,
                     Scalar axis1) const;
  Scalar lookup_3d_mach_first(const BoundedGridInterpolator &table, Scalar mach,
                              Scalar axis1, Scalar axis2,
                              bool clamp_axis2) const;
};

}  // namespace jihad::dynamics
