/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential

// jihad/dynamics/mass_properties.hpp — Time-varying mass / CG / inertia.
//
// Parity with 6DOF_v4_pure/dynamics/mass_properties.py.
//
// Computes total mass, center-of-gravity (along longitudinal X), and full 3x3
// inertia tensor of a single- or multi-stage rocket as propellant burns.
//
// Key physics
// -----------
//  * Linear (or thrust-curve-driven) propellant fraction tracking.
//  * Insulation ablates proportionally with propellant.
//  * SPD-aware inertia interpolation via Cholesky factors:
//        L(s) = (1-s)·L_full + s·L_empty
//        I(s) = L(s) · Lᵀ(s)
//    Falls back to component-wise linear interpolation if Cholesky is not
//    available for either endpoint.
//  * Smooth eigenvalue clamping recovers SPD if the interpolated tensor has
//    tiny negative eigenvalues from numerical noise.
//  * Parallel axis theorem combines per-stage tensors at the vehicle CoG.
//
// Body frame: +X nose, +Y right, +Z down  (matches the legacy Python code).
//
// File loaders, YAML parsing, caching, and per-call logging are intentionally
// kept in Python; the C++ class takes already-validated configuration.

#pragma once

#include "jihad/common/types.hpp"

#include <memory>
#include <limits>
#include <optional>
#include <stdexcept>
#include <string>
#include <tuple>
#include <vector>

namespace jihad::dynamics {

// J-FAULT.2.3 (Phase 2, taxonomy B.5) — forward declaration. The
// MassPropertiesModel holds a non-owning const pointer; null = bit-
// exact baseline (Rule #20). Defined in `jihad/dynamics/fin_loss.hpp`
// — the include lives in the .cpp only so the flight binary keeps
// the same include graph as pre-J-FAULT.2.3.
class FinLossModel;

// ---------------------------------------------------------------------------
// SeparationTrigger
// ---------------------------------------------------------------------------
// CLOSED-ENUM (Rule #24): logical conditions are not enum variants here.
// They belong to the signed GncSeparationLogicConfig below.  This fallback
// enum deliberately contains only physical burnout and explicit manual hold.
enum class SeparationTrigger : int {
    Burnout = 0,
    Manual = 1,
};

// Logical GNC separation policy.  Physical stage topology remains in
// SeparationMode; this structure carries only sensor/time predicates and the
// deterministic command sequence produced by the signed GNC design.
struct GncSeparationLogicConfig {
    bool enabled = false;
    Scalar minimum_stage_elapsed_s = 0.0;
    bool dynamic_pressure_enabled = false;
    Scalar dynamic_pressure_below_pa = 0.0;
    bool elapsed_time_enabled = false;
    Scalar elapsed_time_at_least_s = 0.0;
    bool vertical_velocity_enabled = false;
    Scalar vertical_velocity_below_m_s = 0.0;
    bool burnout_enabled = false;
    Scalar stop_control_to_belt_s = 0.0;
    Scalar belt_to_push_s = 0.0;
    Scalar push_to_separation_s = 0.0;
};

// ---------------------------------------------------------------------------
// SeparationMode — J-R7.11.8 + J-R7.11.11 Phase F.8/F.11
//
// Per-stage runtime behaviour at the separation event. Pre-Phase-F.8
// every separation event dropped the full stage (mass_dry + any
// remaining propellant), advancing ``current_stage_idx_`` by one
// regardless of the operator's intent. Phase F.8 introduces a per-
// stage enum so the runtime branches correctly:
//
//   * Cold (default)  — Sequential staging. Drop the full stage,
//                       advance the active-stage cursor. Bit-exact
//                       with pre-Phase-F.8.
//   * Fairing         — Mass-only event. Drop the stage's mass_dry
//                       (interstage adapter or payload fairing) but
//                       DO NOT advance the cursor; the upper stage
//                       keeps firing through the event. Used for
//                       fairing jettison on Falcon / Atlas / SLS.
//   * DropTank        — Same semantics as Fairing — mass-only event,
//                       no cursor advance. Distinct enum value so the
//                       wizard / catalog can express operator intent;
//                       the C++ runtime treats them identically.
//                       Used for SAGE / Tomahawk / ASRAAM drop-tanks.
//   * Hot             — Sustainer ignites BEFORE booster drops (motor
//                       overlap). Captured today; the actual thrust
//                       overlap requires sum-of-curves PropulsionModel
//                       (tracked in MOCK_DEBT::hot-staging-thrust-
//                       overlap → J-R7.11.7). The C++ enum value
//                       exists so the wizard's choice round-trips and
//                       the future F.7 patch only needs to flip the
//                       branch in Simulator::step.
//   * MIRV            — Multi-trajectory bus deployment. Schema-only
//                       today; multi-trajectory simulator deferred to
//                       MOCK_DEBT::mirv-payload-bus-runtime → J-R7.11.9.
//   * Parallel        — This record is a strap-on child of the nearest
//                       preceding non-parallel core record.  It starts with
//                       that core, burns on its own clock, and drops its full
//                       remaining mass without advancing the core cursor.
//                       Multiple contiguous strap-on records may share one
//                       core.  Their CG coordinates use the core's axial
//                       origin; their axial lengths are not added to the
//                       serial vehicle length.
//
// @req SR-DSN-MULTISTAGE-FAIRING-001 SR-DSN-MULTISTAGE-DROPTANK-001
// CLOSED-ENUM (Rule #24): adding SeparationMode requires:
//   - mass_properties.cpp, simulator.cpp, wizard Page13, gnc_factories.py
//   - DAL B reviewer pass (affects mass timeline + staging physics)
// Rationale: 6 modes cover cold/hot/fairing/drop-tank/MIRV/parallel staging.
enum class SeparationMode : int {
    Cold = 0,
    Hot = 1,
    Fairing = 2,
    DropTank = 3,
    MIRV = 4,
    Parallel = 5,
};

// ---------------------------------------------------------------------------
// StageRole — J-R7.31.25 (2026-05-25), Rule #16 closure for G2.
//
// Pre-fix the wizard's Page 1.3 Advanced-staging dropdown wrote
// `stage.role` (8 enum values) into `vehicle.draft.stages[i].role`
// → `StageOverrideSpec.role` (Pydantic Literal[8]) → `StagePreset.role`
// (Python dataclass string), but the C++ side had NO `StageRole` enum
// and `StagePropertiesConfig` had no `role` field. The operator could
// pick "Payload bus" or "Kick motor" and the simulator would treat the
// stage identically to a boost stage — silent F12 fault class.
//
// This enum closes the wiring half by giving C++ a place to STORE the
// operator's choice. Storage-only today: the C++ physics regime is NOT
// branched on the role value because the existing `has_motor` +
// `mass_propellant > 0` + `separation_mode` already encode the
// behaviour for `coast`/`spacer`/`fairing`-style stages, and
// `payload_bus` needs a dedicated RCS-only regime that is still
// tracked as `MOCK_DEBT::pbv-post-boost-vehicle` (open, RCS physics
// pending). The wire surface exists so:
//   (1) telemetry includes role per stage (Rule #33 observability)
//   (2) post-flight audit can show "operator declared payload_bus, sim
//       ran it as boost because RCS regime not yet implemented"
//   (3) Python-side semantic validation can fail-loud on declared/
//       actual mismatches (Rule #13)
//   (4) future RCS implementation has a switch point ready
//
// `Implicit` is the default — preserves bit-exact behaviour for every
// legacy run (single-stage rockets + multi-stage rockets that never
// authored the role field). When set, the value matches the wizard's
// `StageRole` enum (TS) and Pydantic Literal (Python) exactly.
//
// @req SR-DSN-MULTISTAGE-ROLE-001 Rule #16 G2 closure
// CLOSED-ENUM (Rule #24): adding StageRole requires:
//   - mass_properties.hpp (this enum) + jihad_py_module.cpp (pybind)
//   - presets.py::_mass_properties (role_map mirrors mode_map pattern)
//   - schemas.py::StageOverrideSpec.role Literal (Python wire)
//   - shared/schemas/enums/vehicle.yaml → tools/enum_codegen.py
//     regenerates web/src/types/enums/vehicle.generated.ts (TS wire)
//   - Page13Stages.vue STAGE_ROLES const + Advanced staging dropdown
//   - py_glue/m13_py/server/_warnings.py if the new role needs an
//     "unimplemented physics regime" warning (Rule #34 sandbox)
//   - DAL D reviewer pass (storage-only; physics regime opt-in)
// Rationale: 8 roles cover boost/sustain/cruise/terminal/coast/
// payload_bus/spacer/kick_motor — the canonical flight-profile
// taxonomy used by aerospace catalogs (Sutton Ch. 4, Curtis Ch. 11).
// Adding `Implicit` as the default discriminates "operator did not
// declare" from any active choice (NULL-safety for the Python wire).
// CLOSED-ENUM (Rule #24): see CLOSED-ENUM comment above (already declared
// alongside StageRole's @req SR-DSN-MULTISTAGE-ROLE-001 narrative).
enum class StageRole : int {
    Implicit = 0,    // operator did not declare; runtime infers from position + propellant
    Boost = 1,       // first-stage launch motor (sea-level)
    Sustain = 2,     // mid-flight cruise motor (Atlas / Meteor pattern)
    Cruise = 3,      // long-duration low-thrust (Tomahawk turbofan)
    Terminal = 4,    // final-stage homing motor
    Coast = 5,       // unpowered phase (multi-pulse SRM gap)
    PayloadBus = 6,  // RCS-only deployment vehicle (PBV — physics regime pending)
    Spacer = 7,      // inert mass at separation (interstage adapter)
    KickMotor = 8,   // short-duration final boost
};

// ---------------------------------------------------------------------------
// MassThrustCurve — propellant-fraction tracking thrust curve
//
// This is a separate class from propulsion::PropulsionModel because it tracks
// *cumulative* impulse and *cumulative* mass for fraction calculations, while
// the propulsion model tracks instantaneous thrust + mass-flow.
// ---------------------------------------------------------------------------
class MassThrustCurve {
   public:
    // Constructor — time_points must be strictly increasing; thrust must be
    // non-negative.  mass_flow is optional but, when present, must be the
    // same length and non-negative.  propellant_mass is optional override
    // for the integrated mass-flow total.
    MassThrustCurve(std::vector<Scalar> time_points,
                    std::vector<Scalar> thrust_values,
                    std::optional<std::vector<Scalar>> mass_flow_values = std::nullopt,
                    std::optional<Scalar> propellant_mass = std::nullopt);

    Scalar get_thrust(Scalar t) const;
    Scalar get_mass_flow(Scalar t) const;
    Scalar get_propellant_fraction_consumed(Scalar t) const;
    Scalar get_propellant_consumption_rate(Scalar t) const;

    Scalar get_depletion_time() const noexcept {
        return time_points_.empty() ? 0.0 : time_points_.back();
    }
    Scalar get_burnout_time() const;
    Scalar get_burn_time() const noexcept { return get_depletion_time(); }
    Scalar total_impulse() const noexcept { return total_impulse_; }
    bool has_mass_flow_data() const noexcept { return has_mass_flow_; }

    const std::vector<Scalar>& time_points() const noexcept { return time_points_; }
    const std::vector<Scalar>& thrust_values() const noexcept { return thrust_values_; }
    const std::vector<Scalar>& mass_flow_values() const noexcept {
        return mass_flow_values_;
    }

   private:
    std::vector<Scalar> time_points_;
    std::vector<Scalar> thrust_values_;
    std::vector<Scalar> mass_flow_values_;
    bool has_mass_flow_ = false;

    Scalar total_impulse_ = 0.0;
    Scalar total_propellant_from_mdot_ = 0.0;
    std::optional<Scalar> propellant_mass_override_;

    std::vector<Scalar> cumulative_impulse_;        // size = N
    std::vector<Scalar> cumulative_mass_consumed_;  // size = N (only if has_mass_flow_)
};

// ---------------------------------------------------------------------------
// StageProperties — single stage, body frame inertia & geometry
// ---------------------------------------------------------------------------
enum class InertiaInterpolation {
    /// Interpolate lower-triangular factors and reconstruct L*L^T. This keeps
    /// every intermediate tensor SPD even for non-coaxial endpoint tensors.
    CholeskyFactors,
    /// Convex component-wise tensor interpolation. A convex combination of
    /// SPD endpoints is SPD and matches many legacy variable-mass decks.
    LinearTensor,
};

struct StagePropertiesConfig {
    int stage_id = 1;
    std::string name = "Stage 1";

    Scalar mass_dry = 0.0;        // kg
    Scalar mass_propellant = 0.0; // kg
    Scalar mass_insulation = 0.0; // kg, ablates proportionally with propellant

    // Diagonal moments (kg·m²) at full and empty propellant load.
    Scalar Ixx_full = 0.0, Iyy_full = 0.0, Izz_full = 0.0;
    Scalar Ixx_empty = 0.0, Iyy_empty = 0.0, Izz_empty = 0.0;

    // Products of inertia (kg·m²)
    Scalar Ixy_full = 0.0, Ixz_full = 0.0, Iyz_full = 0.0;
    Scalar Ixy_empty = 0.0, Ixz_empty = 0.0, Iyz_empty = 0.0;

    // CG longitudinal location (m, from reference, +X nose).
    Scalar xcg_full = 0.0;
    Scalar xcg_empty = 0.0;

    Scalar burn_time = 0.0;       // s; overridden by thrust_curve if present
    bool has_motor = true;
    bool has_fins = true;

    // Burnout is the physical fallback for unsigned/native fixtures; Manual
    // disables automatic release.  Authored time/qbar/vertical-velocity
    // conditions live exclusively in gnc_separation_logic.
    SeparationTrigger separation_trigger = SeparationTrigger::Burnout;
    GncSeparationLogicConfig gnc_separation_logic{};
    // J-R7.11.8 + J-R7.11.11 Phase F.8/F.11 — Per-stage separation mode.
    // Default `Cold` keeps every pre-Phase-F.8 run bit-exact (drop the
    // full stage, advance current_stage_idx_). `Fairing`/`DropTank`
    // become mass-only events; the runtime drops mass_dry but does
    // NOT advance the stage cursor — the upper stage keeps firing
    // through the event. See enum docstring for the full semantics.
    //
    // @req SR-DSN-MULTISTAGE-FAIRING-001 SR-DSN-MULTISTAGE-DROPTANK-001
    SeparationMode separation_mode = SeparationMode::Cold;
    // J-R7.31.25 (2026-05-25) — Per-stage role declared by the operator.
    // Default `Implicit` preserves bit-exact behaviour for every legacy
    // run. Storage-only today: the C++ physics regime does NOT branch
    // on the role (the existing `has_motor` + `separation_mode` already
    // encode the behaviour for `coast`/`spacer`-style stages). The
    // field exists so telemetry + audit + post-flight analysis can
    // surface the operator's declared intent + Python-side validation
    // (`_validate_role_propellant_coherence` in presets.py) can
    // fail-loud on declared/actual mismatches (e.g. role=coast but
    // propellant > 0). The `PayloadBus` value additionally triggers a
    // wizard warning (`payload-bus-rcs-physics-unimplemented` in
    // `_warnings.py`) because the RCS-only physics regime it implies
    // is still tracked as `MOCK_DEBT::pbv-post-boost-vehicle`.
    //
    // @req SR-DSN-MULTISTAGE-ROLE-001 Rule #16 G2 closure
    StageRole role = StageRole::Implicit;

    // Inertia-curve shape: effective_fraction = fraction^gamma.  1.0 = linear.
    Scalar inertia_gamma = 1.0;
    InertiaInterpolation inertia_interpolation =
        InertiaInterpolation::CholeskyFactors;

    // Optional non-linear thrust curve for accurate fraction tracking.
    std::shared_ptr<const MassThrustCurve> thrust_curve;

    // Per-stage authored axial length (m). 0 => not specified.
    // @req SR-DSN-MULTISTAGE-LENGTH-001
    Scalar axial_length_m = 0.0;
};

class StageProperties {
   public:
    explicit StageProperties(StagePropertiesConfig cfg);

    // Read-only
    const StagePropertiesConfig& config() const noexcept { return cfg_; }
    Scalar burn_time() const noexcept { return burn_time_; }
    bool has_cholesky() const noexcept { return chol_valid_; }
    const Matrix3& chol_full() const noexcept { return chol_full_; }
    const Matrix3& chol_empty() const noexcept { return chol_empty_; }

    Scalar get_propellant_fraction_consumed(Scalar local_t) const;
    Scalar get_propellant_consumption_rate(Scalar local_t) const;
    Scalar get_burnout_time() const;

    // Returns Cholesky-interpolated SPD inertia tensor (or nullopt if
    // Cholesky factors unavailable).
    std::optional<Matrix3> inertia_from_cholesky(Scalar fraction) const;

   private:
    StagePropertiesConfig cfg_;
    Scalar burn_time_;
    Matrix3 chol_full_;
    Matrix3 chol_empty_;
    bool chol_valid_ = false;

    void compute_cholesky();
};

// ---------------------------------------------------------------------------
// MassPropertiesModel — multi-stage time-varying mass / CG / inertia
// ---------------------------------------------------------------------------
struct MassPropertiesSnapshot {
    Scalar mass = 0.0;          // kg
    Scalar cg = 0.0;            // m, longitudinal
    Matrix3 inertia = Matrix3::Zero();  // kg·m², about combined CG
    Scalar mass_flow = 0.0;     // kg/s
    Scalar Ixx = 0.0;
    Scalar Iyy = 0.0;
    Scalar Izz = 0.0;
    int current_stage = 0;      // 1-indexed when valid
    int num_stages = 0;
    bool has_motor = false;
    bool has_fins = false;
    Scalar separated_mass = 0.0;
    // J-R7.11.2 Phase C — Per-stage live state for the run telemetry.
    // ``stage_propellant_remaining_kg`` = active stage's propellant
    // mass still to burn at time t. ``stage_burn_time_remaining_s`` =
    // active stage's seconds-to-burnout (always >= 0).
    Scalar stage_propellant_remaining_kg = 0.0;
    Scalar stage_burn_time_remaining_s = 0.0;
};

// Interpretation of the ordered stage records.
//
// ComponentStack is the legacy model: every remaining record is a physical
// component and their masses/tensors are combined. ConfigurationSnapshots is
// the authored two-stage convention used by the project: record 0 is the
// complete intact vehicle and record 1 is the complete post-separation
// vehicle. Snapshot records are mutually exclusive and are never summed.
enum class StageMassSemantics {
    ComponentStack,
    ConfigurationSnapshots,
};

struct MassPropertiesConfig {
    std::vector<StagePropertiesConfig> stages;
    Scalar inertia_spd_tol = 1e-10;  // scale-aware SPD tolerance
    StageMassSemantics stage_mass_semantics = StageMassSemantics::ComponentStack;
};

class MassPropertiesModel {
   public:
    explicit MassPropertiesModel(MassPropertiesConfig config);

    // ----- Time-driven evaluators -------------------------------------------
    Scalar get_mass(Scalar t) const;
    Scalar get_cg_location(Scalar t) const;
    Matrix3 get_inertia_matrix(Scalar t) const;
    Scalar get_mass_flow_rate(Scalar t) const;
    std::tuple<Scalar, Scalar, Scalar> get_inertia_diagonal(Scalar t) const;
    MassPropertiesSnapshot get_properties(Scalar t) const;

    // ----- Mass-driven evaluators (integrators whose mass is a live state) --
    // These keep inertia and CG on the exact same consumed-propellant state as
    // the EOM mass state.  A sequential active stage has one burn fraction.
    // A core with parallel children instead inverts the monotone aggregate
    // mass schedule with a fixed-iteration search, then evaluates every body
    // on its own curve at that equivalent time.  This prevents the core and a
    // shorter-lived strap-on from being assigned one fictitious fraction.
    Scalar get_cg_location_from_mass(Scalar current_mass) const;
    Matrix3 get_inertia_matrix_from_mass(Scalar current_mass) const;

    // ----- Multi-stage control ---------------------------------------------
    bool check_separation(
        Scalar t,
        Scalar dynamic_pressure_pa = std::numeric_limits<Scalar>::infinity(),
        Scalar vertical_velocity_m_s = std::numeric_limits<Scalar>::infinity()) const;
    bool execute_separation(
        Scalar t,
        Scalar dynamic_pressure_pa = std::numeric_limits<Scalar>::infinity(),
        Scalar vertical_velocity_m_s = std::numeric_limits<Scalar>::infinity());
    /// True after a signed logical condition has latched and until the
    /// corresponding physical separation is executed.  The simulator uses
    /// this to stop aerodynamic control during the belt/push sequence.
    bool separation_sequence_active(Scalar t) const noexcept;
    /// Whether one stage's signed GNC sequence has reached the Push command.
    /// This is the event-relative activation source for a physical separation
    /// device; Vehicle/catalog data never supplies an absolute firing time.
    bool separation_push_command_reached(int stage_idx,
                                         Scalar t) const noexcept;
    /// Physical record that owns the next due event, or -1 when none.
    /// Parallel children are considered before their active core so fault
    /// dispatch and audit provenance name the body that actually separates.
    int pending_separation_stage_index(
        Scalar t,
        Scalar dynamic_pressure_pa = std::numeric_limits<Scalar>::infinity(),
        Scalar vertical_velocity_m_s = std::numeric_limits<Scalar>::infinity()) const;
    void set_stage_start_time(Scalar t);
    void reset();

    // ----- Accumulated CG shift (ablation/separation/fault effects) --------
    // Shift the reported CG by ``(dx, dy, dz)`` metres in body frame
    // (+X nose, +Y right, +Z down). Permanent until ``reset_cg_shift()``
    // is called — ``reset()`` intentionally does NOT clear the shift
    // (physical shifts persist across sub-sim resets).
    //
    // Effects:
    //   * ``get_cg_location(t)`` and ``get_cg_location_from_mass(mass)`` add
    //     ``cg_shift.x()`` to the scalar longitudinal CG (downstream
    //     aerodynamic moment arms change).
    //   * ``get_inertia_matrix(t)`` and ``get_inertia_matrix_from_mass``
    //     apply the parallel-axis theorem with the 3-D shift — inertia
    //     about the shifted (non-CM) reference is larger by
    //     ``m·(‖shift‖² I − shift·shiftᵀ)``.
    // @req SR-PHYS-DIST-002
    void shift_cg(Scalar dx, Scalar dy, Scalar dz);

    // Reset the CG shift to zero. Idempotent.
    // @req SR-PHYS-DIST-002
    void reset_cg_shift() noexcept;

    // Current accumulated CG shift (body frame, metres).
    Vector3 cg_shift() const noexcept { return cg_shift_; }

    // ----- J-FAULT.2.3 — Fin loss permanent physics hook --------------------
    //
    // Attach an optional FinLossModel. When set + any fin is lost,
    // `get_cg_location(t)` adds the model's `cg_offset_m(total_mass)`
    // along body-X (the longitudinal scalar CG path) on top of the
    // accumulated `cg_shift_`. The body Y/Z components ride through the
    // existing `apply_cg_shift_correction` lateral inertia path (the
    // same parallel-axis machinery that handles other accumulated CG
    // shifts). Null model (default) ⇒ bit-exact baseline (Rule #20
    // — no fault path stays byte-identical).
    //
    // Non-owning; the Simulator owns the unique_ptr<FinLossModel>.
    // Idempotent: calling again replaces the reference; passing null
    // detaches.
    // @req SR-DYN-FIN-LOSS-001
    void set_fin_loss_model(const FinLossModel* model) noexcept {
        fin_loss_ = model;
    }
    [[nodiscard]] bool has_fin_loss_model() const noexcept {
        return fin_loss_ != nullptr;
    }

    // ----- Read-only state --------------------------------------------------
    int current_stage_idx() const noexcept { return current_stage_idx_; }
    int num_stages() const noexcept { return static_cast<int>(stages_.size()); }
    int remaining_stages() const noexcept {
        return num_stages() - current_stage_idx_;
    }
    bool is_multi_stage() const noexcept { return num_stages() > 1; }
    bool has_parallel_stages() const noexcept { return has_parallel_stages_; }
    Scalar stage_start_time(int idx) const noexcept {
        return stage_start_times_.at(idx);
    }
    Scalar total_separation_mass() const noexcept { return total_separation_mass_; }
    Scalar total_mass_initial() const noexcept { return total_mass_initial_; }
    StageMassSemantics stage_mass_semantics() const noexcept {
        return stage_mass_semantics_;
    }
    int spd_correction_count() const noexcept { return spd_correction_count_; }

    const std::vector<Scalar>& separation_times() const noexcept {
        return separation_times_;
    }

    Scalar get_stage_local_time(Scalar t) const noexcept {
        return t - stage_start_times_[current_stage_idx_];
    }

    const StageProperties& stage(int idx) const { return stages_.at(idx); }

    /// Sum ``axial_length_m`` for stages [current_stage_idx_, num_stages).
    /// Returns nullopt when any remaining stage omits the field (<= 0).
    /// @req SR-DSN-MULTISTAGE-LENGTH-001
    std::optional<Scalar> remaining_authored_axial_length_m() const;

    // ----- Static helpers (testable, mirrors Python staticmethods) ---------
    static Matrix3 parallel_axis_theorem(const Matrix3& I_cm, Scalar mass,
                                         const Vector3& offset);

   private:
    std::vector<StageProperties> stages_;
    int current_stage_idx_ = 0;
    std::vector<Scalar> stage_start_times_;
    std::vector<Scalar> separation_times_;
    // Per-stage latch timestamp for the signed GNC separation command.
    // -1 means no predicate has latched. Mutable because trigger evaluation is
    // observational to callers while latching the first deterministic event.
    mutable std::vector<Scalar> gnc_separation_latch_times_;
    Scalar total_separation_mass_ = 0.0;
    Scalar total_mass_initial_ = 0.0;
    Scalar inertia_spd_tol_ = 1e-10;
    StageMassSemantics stage_mass_semantics_ = StageMassSemantics::ComponentStack;
    mutable int spd_correction_count_ = 0;
    // J-R7.11.8 + J-R7.11.11 Phase F.8/F.11 — Per-stage "fairing fired"
    // one-shot flags. Fairing / DropTank events leave
    // current_stage_idx_ unchanged so the upper stage keeps firing
    // through the event; without this flag check_separation would
    // re-fire the same event on every subsequent tick. Size matches
    // num_stages(); only flipped from false to true by
    // execute_separation when mode == Fairing/DropTank.
    std::vector<bool> fairing_fired_;
    // J-R7.11.10b Phase F.10 closure (2026-06-02) — Total mass dropped
    // by strap-on parallel jettison events so far. Kept SEPARATE from
    // fairing_mass_dropped_ so post-flight audits can distinguish
    // "X kg fairing" from "Y kg strap-on" (operator-facing telemetry +
    // mission audit clarity). get_mass() subtracts BOTH accumulators
    // after the per-stage sum. Reset to 0.0 by reset(). Reuses
    // fairing_fired_[idx] as the one-shot guard (the same idx can only
    // host EITHER a fairing-class event OR a parallel separation, never
    // both — the SeparationMode enum value picks exactly one branch).
    Scalar parallel_dropped_ = 0.0;
    bool has_parallel_stages_ = false;

    // Total mass dropped by fairing / drop-tank events so far. The
    // stage's mass_dry leaves the rocket but the stage's cfg stays
    // intact (so the upper stage's motor keeps firing). get_mass()
    // subtracts this accumulator after summing the per-stage masses
    // so the operator sees the correct post-fairing total. CG and
    // inertia stay at the parent stage's nominal values (a fine-
    // grained per-fairing CG/inertia adjustment is registered as
    // a follow-up MOCK_DEBT for the rare cases where the fairing
    // mass is large relative to the stage).
    Scalar fairing_mass_dropped_ = 0.0;

    // Accumulated physical CG shift (body frame). Default zero.
    Vector3 cg_shift_ = Vector3::Zero();

    // J-FAULT.2.3 — optional non-owning FinLossModel reference. Null
    // (default) ⇒ bit-exact pre-J-FAULT.2.3 baseline (Rule #20). When
    // non-null + a fin is lost, `get_cg_location` adds the model's
    // body-X CG offset; the body Y/Z components fold into the
    // existing apply_cg_shift_correction lateral path.
    const FinLossModel* fin_loss_ = nullptr;

    Scalar compute_combined_cg_at_time(Scalar t) const;
    Scalar compute_combined_cg_from_fraction(Scalar fraction) const;
    bool is_parallel_stage(int stage_idx) const noexcept;
    int parallel_owner_index(int stage_idx) const noexcept;
    int next_sequential_stage_index(int stage_idx) const noexcept;
    bool stage_is_attached(int stage_idx) const noexcept;
    bool stage_is_in_active_group(int stage_idx) const noexcept;
    Scalar stage_local_time(int stage_idx, Scalar t) const noexcept;
    bool stage_trigger_reached(int stage_idx, Scalar t,
                               Scalar dynamic_pressure_pa,
                               Scalar vertical_velocity_m_s) const;
    Scalar stage_cg_in_active_frame(int stage_idx, Scalar local_cg) const
        noexcept;
    void set_active_group_start_time(int stage_idx, Scalar t) noexcept;
    Scalar equivalent_active_group_time_from_mass(Scalar current_mass) const;
    int contributing_stage_end_exclusive() const noexcept {
        return stage_mass_semantics_ == StageMassSemantics::ConfigurationSnapshots
                   ? current_stage_idx_ + 1
                   : num_stages();
    }
    Matrix3 validate_positive_definite(const Matrix3& I) const;

    // R4.4.2 helper — parallel-axis correction ``m·(‖s‖² I − s sᵀ)``
    // applied after the stage-sum inertia to move the reference point
    // from the nominal combined CG to the shifted CG. Zero when the
    // shift is zero so the fast path is preserved.
    Matrix3 apply_cg_shift_correction(const Matrix3& I_at_nominal_cg,
                                       Scalar total_mass) const;
};

}  // namespace jihad::dynamics
