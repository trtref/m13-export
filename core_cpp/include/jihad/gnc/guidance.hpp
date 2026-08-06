/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// @req SR-PER-001, SR-PER-005
// CATEGORY: flight_essential

// jihad/gnc/guidance.hpp — Guidance laws + helpers.
//
// Parity with 6DOF_v4_pure/gnc/guidance/*.py.

#pragma once

#include "jihad/common/types.hpp"
#include "jihad/gnc/altitude_hold.hpp"
#include "jihad/gnc/altitude_hold_pid.hpp"
#include "jihad/gnc/closure_phase.hpp"
#include "jihad/gnc/first_order_iir.hpp"
#include "jihad/gnc/types.hpp"
#include "jihad/math/geodesy.hpp"  // F-ENV-2: canonical wgs84::EARTH_MEAN_RADIUS_M

#include <array>
#include <cstdint>
#include <limits>
#include <map>
#include <memory>
#include <optional>
#include <string>
#include <unordered_map>

namespace jihad::gnc {

// ---------------------------------------------------------------------------
// Geodesy helpers (lla ↔ NED-launch, range/bearing, ground range)
// ---------------------------------------------------------------------------
namespace geodesy {

// F-ENV-2 (J-R-ENV-4): single canonical mean Earth radius. Previously
// duplicated as a local `6371000.0` literal here; now resolves to the
// project-wide `wgs84::EARTH_MEAN_RADIUS_M` (= 6371000.0) so any future
// change is made in exactly one place.
inline constexpr Scalar EARTH_R = jihad::math::wgs84::EARTH_MEAN_RADIUS_M;

// Convert (lat, lon, alt) → NED relative to launch (lat0, lon0, alt0).
Vector3 lla_to_ned_launch(Scalar lat, Scalar lon, Scalar alt,
                          Scalar lat0, Scalar lon0, Scalar alt0);

// Inverse of lla_to_ned_launch — used for diagnostics.
struct LLA {
    Scalar lat;
    Scalar lon;
    Scalar alt;
};
LLA ned_launch_to_lla(const Vector3& ned, Scalar lat0, Scalar lon0, Scalar alt0);

// Range/bearing → NED-launch offset.
Vector3 range_bearing_to_ned_launch(Scalar range_m, Scalar bearing_rad,
                                     Scalar alt_diff_m = 0.0);

// Horizontal great-circle range from a NED offset.
inline Scalar ground_range_m(const Vector3& ned) {
    return std::hypot(ned(0), ned(1));
}

}  // namespace geodesy

// ---------------------------------------------------------------------------
// TargetTracker — constant-velocity or constant-acceleration extrapolator.
//
// This is a STANDALONE utility (exercised by unit tests + the pybind parity
// surface). It EXTRAPOLATES a stored target state forward using the supplied
// `accel_ned`; it does NOT estimate acceleration from a measurement history.
// It is deliberately NOT wired into ProportionalNavigationGuidance /
// AugmentedPnGuidance / OptimalPnGuidance: those laws resolve the target with
// the stateless `target_state_at()` helper and read `accel_ned` directly
// (Rule #15 — earlier docs wrongly claimed APN "runs the CA tracker").
// ---------------------------------------------------------------------------
class TargetTracker {
   public:
    // CLOSED-ENUM (Rule #24): adding TargetTracker::Model requires:
    //   - guidance.cpp::TargetTracker::update + extrapolate branches
    //   - test_guidance.cpp + pybind binding (if exposed)
    //   - DAL B reviewer pass (target dynamics model selection)
    // Rationale: 2 models cover the existing constant-velocity / constant-
    // acceleration extrapolation pair (Blackman Ch.3). A new value would
    // require a new dynamics model (e.g. Singer, IMM) and is an
    // architectural change, not an enum extension.
    enum class Model { CV, CA };
    explicit TargetTracker(Model model = Model::CV) : model_(model) {}

    void update(Scalar t, const TargetState& target);
    std::optional<TargetState> extrapolate(Scalar t) const;

    Model model() const noexcept { return model_; }

   private:
    Model model_;
    std::optional<Scalar> t_last_;
    std::optional<TargetState> target_last_;
};

// ---------------------------------------------------------------------------
// Abstract guidance law
// ---------------------------------------------------------------------------
// The mathematical execution contract is owned by the law.  The authored
// segment repeats these values for provenance, but cannot silently override a
// fixed law contract.  This separates reference capture/state evolution from
// command authority while keeping the operator-authored sequencer.
struct GuidanceExecutionContract {
    GuidanceReferenceEpoch reference_epoch = GuidanceReferenceEpoch::SegmentEntry;
    GuidancePreactivationPolicy preactivation =
        GuidancePreactivationPolicy::None;
    GuidanceResetPolicy reset_policy = GuidanceResetPolicy::MissionStart;
    GuidanceOutputDomain output_domain = GuidanceOutputDomain::Dynamic;
    std::uint32_t required_inputs = GuidanceInputNavigation;
    GuidanceOutputComposition output_composition =
        GuidanceOutputComposition::None;
    GuidanceOutputDomain preferred_output_domain =
        GuidanceOutputDomain::Dynamic;
};

class GuidanceLaw {
   public:
    virtual ~GuidanceLaw() = default;
    virtual GuidanceCmd compute(const NavState& nav,
                                 const std::optional<TargetState>& target,
                                 int flight_phase) = 0;
    virtual void reset() {}
    virtual const char* name() const noexcept { return "abstract"; }
    virtual GuidanceExecutionContract execution_contract() const noexcept {
        return {};
    }
    // Composite laws override this to return the currently authoritative
    // child domain.  Simple laws inherit their fixed execution contract.
    virtual GuidanceOutputDomain active_output_domain() const noexcept {
        return execution_contract().output_domain;
    }
    virtual GuidanceOutputComposition active_output_composition() const noexcept {
        return execution_contract().output_composition;
    }
    virtual GuidanceOutputDomain active_preferred_output_domain() const noexcept {
        return execution_contract().preferred_output_domain;
    }
    // Capture reference-epoch state without granting command authority.  The
    // default implementation is sufficient for stateless laws.
    virtual bool initialize_reference(
        const NavState&, const std::optional<TargetState>&, int) {
        return true;
    }
    virtual GuidanceDiagnostics diagnostics_snapshot() const noexcept {
        return {};
    }
};

// Return the authority channels physically present in a command, then reduce
// a law's raw output to its declared contract.  Diagnostic fields (LOS rate,
// time-to-go and mode) survive canonicalization; command twins do not.
GuidanceOutputDomain guidance_command_output_domains(
    const GuidanceCmd& command) noexcept;
GuidanceCmd canonicalize_guidance_command(
    const GuidanceCmd& command, GuidanceOutputDomain authoritative_domains,
    GuidanceOutputComposition composition,
    GuidanceOutputDomain selected_alternative = GuidanceOutputDomain::Dynamic);
bool guidance_crossfade_domains_compatible(GuidanceOutputDomain from,
                                           GuidanceOutputDomain to) noexcept;
bool guidance_crossfade_contracts_compatible(
    GuidanceOutputDomain from, GuidanceOutputComposition from_composition,
    GuidanceOutputDomain to, GuidanceOutputComposition to_composition) noexcept;

// ---------------------------------------------------------------------------
// PassthroughGuidance — empty STANDBY command (used for ballistic-passthrough)
// ---------------------------------------------------------------------------
class PassthroughGuidance : public GuidanceLaw {
   public:
    GuidanceCmd compute(const NavState&, const std::optional<TargetState>&,
                        int) override {
        GuidanceCmd c;
        c.mode = MissionMode::Standby;
        return c;
    }
    const char* name() const noexcept override { return "passthrough"; }
    GuidanceExecutionContract execution_contract() const noexcept override {
        return {GuidanceReferenceEpoch::SegmentEntry,
                GuidancePreactivationPolicy::None,
                GuidanceResetPolicy::MissionStart,
                GuidanceOutputDomain::Dynamic,
                GuidanceInputNavigation,
                GuidanceOutputComposition::None,
                GuidanceOutputDomain::Dynamic};
    }
};

// ---------------------------------------------------------------------------
// BallisticGuidance — velocity-aligned attitude during powered ascent
// ---------------------------------------------------------------------------
class BallisticGuidance : public GuidanceLaw {
   public:
    explicit BallisticGuidance(Scalar min_airspeed = 5.0)
        : min_airspeed_(min_airspeed) {}

    GuidanceCmd compute(const NavState& nav, const std::optional<TargetState>&,
                        int flight_phase) override;
    void reset() override { last_quat_.reset(); }
    const char* name() const noexcept override { return "ballistic"; }
    GuidanceExecutionContract execution_contract() const noexcept override {
        return {GuidanceReferenceEpoch::SegmentEntry,
                GuidancePreactivationPolicy::None,
                GuidanceResetPolicy::MissionStart,
                GuidanceOutputDomain::AttitudeQuaternion,
                GuidanceInputNavigation,
                GuidanceOutputComposition::Single,
                GuidanceOutputDomain::AttitudeQuaternion};
    }

   private:
    Scalar min_airspeed_;
    std::optional<Vector4> last_quat_;
};

// ---------------------------------------------------------------------------
// PitchProgramGuidance — open-loop boost-phase ascent pitch program
// ---------------------------------------------------------------------------
// A REAL ascent pitch program, replacing the legacy fixed-45° attitude hold
// (Rule #36/#37 — a hardcoded constant that ignored both the rocket and the
// operator's launch angle). Two reference-grounded modes:
//
//   GravityTurn (default) — Zarchan, "Tactical and Strategic Missile Guidance",
//     6th ed., Ch.12 ("Gravity Turn"): align the thrust vector with the velocity
//     vector (zero angle of attack) so gravity naturally turns the trajectory
//     over. The flight-path angle starts from the launch value γ₀ and decreases
//     as the booster climbs. Before airspeed develops the law holds γ₀ so the
//     turn is SEEDED by the operator's launch angle (Rule #41 handoff).
//
//   Programmed — an open-loop pitch schedule θ(t): the commanded pitch ramps
//     linearly from the launch angle γ₀ at boost start to `burnout_pitch_deg`
//     over `burn_time_s` (derived from the rocket's motor burn time — Rule #37).
//     Matches the "actively shape the climb / loft a short-range shot" intent.
//
//   Tabulated — an open-loop multi-point pitch schedule θ(t): a piecewise-linear
//     lookup over the operator-authored table (schedule_time_s[i],
//     schedule_pitch_deg[i]) with clamp-hold outside the endpoints. Fills the
//     one substantive gap versus the reference gravity-turn trajectory shaper
//     (which loads a t_tet/teta_c CSV) but keeps m13 discipline: the table is
//     inline in the signed payload, never a file on the server (Rule #20/#21).
//     θ is ABSOLUTE above the horizon (same datum as Programmed's
//     burnout_pitch_deg), time is relative to boost start (t − t_boost_start_).
//
// γ₀ (`launch_flight_path_angle_deg`) is seeded from RunRequest.launch_pitch_deg
// so the boost attitude CONTINUES from the launch angle instead of jumping to a
// hardcoded constant (Rule #41, F36; QUANTITY_HANDOFF::launch-attitude-to-boost-
// guidance). @req SR-GUI-PITCHPROG-001
//
// IEEE 754 audit (Rule #12):
// - All scalar comparisons handle NaN: a non-finite nav state degrades to the
//   seeded launch angle γ₀ (rejection by fall-through, not silent acceptance).
// - No matrix solves / divisions on the hot path except v/‖v‖, gated by
//   `‖v‖ ≥ min_airspeed_mps` with an isfinite check.
// - All config angles floored to the [-90, 90]° physical envelope (Rule #32);
//   non-finite config degrades to a safe default (γ₀=90, burnout=45).
// - Inline assertion density ≥ 1 per function (Holzmann Rule 5).
// CLOSED-ENUM (Rule #24): adding PitchProgramMode requires:
//   - guidance.cpp::PitchProgramGuidance::compute branches
//   - gnc_factories.py::_make_pitch_program_config + pybind binding
//   - schemas.py (PitchProgramConfig.mode Literal) + Page33Guidance.vue
//   - DAL B reviewer pass (drives boost-phase attitude commander, Rule #41)
// Rationale: the first 2 modes cover the standard ascent profiles —
// GravityTurn (Zarchan Ch.12 velocity-aligned) and Programmed (open-loop
// single-ramp θ(t)). Tabulated (J-GNC-PITCHTAB) is the multi-point
// generalisation of Programmed: a piecewise-linear θ(t) lookup table
// (schedule_time_s / schedule_pitch_deg, clamp-held at the endpoints),
// selected manually (Rule #104). A further mode = a new ascent law
// (e.g. LQR-based, pitch-rate), an architectural change with its own SR.
enum class PitchProgramMode { GravityTurn = 0, Programmed = 1, Tabulated = 2 };

struct PitchProgramConfig {
    // Bounded capacity for the Tabulated schedule (Rule #26 — no heap on the
    // hot path). 256 covers the dense Raj v4 BL5T1 reference table (132 knots)
    // without downsampling and leaves deterministic headroom for similar
    // legacy tilt-program references. Mirrors the Python/TS schedule caps
    // (Rule #14/#20/#26).
    static constexpr int kMaxSchedulePoints = 256;

    PitchProgramMode mode = PitchProgramMode::GravityTurn;
    // γ₀ — initial flight-path angle above horizon (deg). Seeded from the
    // operator launch angle (RunRequest.launch_pitch_deg, Rule #41). 90=vertical.
    Scalar launch_flight_path_angle_deg = 90.0;
    // Programmed mode: commanded pitch (deg above horizon) reached at burnout.
    Scalar burnout_pitch_deg = 45.0;
    // Programmed mode: ramp duration (s), derived from the rocket motor burn
    // time (Rule #37). ≤ 0 ⇒ the schedule is unknown ⇒ hold γ₀ (honest
    // fallback, Rule #13 — never a fabricated rate).
    Scalar burn_time_s = 0.0;
    // Optional fixed launch bearing (deg, CW from north). NaN ⇒ derive from the
    // target's horizontal position; absent target ⇒ due north (0).
    Scalar target_bearing_deg = std::numeric_limits<Scalar>::quiet_NaN();
    // Gravity-turn velocity gate (m/s): below this the law holds γ₀ (the
    // velocity vector is not yet meaningful to track).
    Scalar min_airspeed_mps = 5.0;
    // Tabulated mode: the operator-authored θ(t) table. `schedule_count` points
    // are valid (0..kMaxSchedulePoints); the constructor sanitises them
    // (finite, strictly increasing time, ±90° angles) and DISABLES the mode
    // (falls back to holding γ₀) when fewer than 2 valid points remain
    // (Rule #12/#13). Time is seconds since boost start; pitch is deg above the
    // horizon (absolute — same datum as burnout_pitch_deg).
    std::array<Scalar, kMaxSchedulePoints> schedule_time_s{};
    std::array<Scalar, kMaxSchedulePoints> schedule_pitch_deg{};
    int schedule_count = 0;
    // Optional yaw/bearing table (deg clockwise from north) sharing the same
    // schedule_time_s knots. schedule_bearing_count == schedule_count enables
    // the table; otherwise the law uses target_bearing_deg / target geometry.
    std::array<Scalar, kMaxSchedulePoints> schedule_bearing_deg{};
    int schedule_bearing_count = 0;
};

class PitchProgramGuidance : public GuidanceLaw {
   public:
    explicit PitchProgramGuidance(PitchProgramConfig cfg = {});

    GuidanceCmd compute(const NavState& nav,
                        const std::optional<TargetState>& target,
                        int flight_phase) override;
    void reset() override {
        last_quat_.reset();
        t_boost_start_.reset();
    }
    const char* name() const noexcept override { return "pitch_program"; }
    GuidanceExecutionContract execution_contract() const noexcept override {
        return {GuidanceReferenceEpoch::SegmentEntry,
                GuidancePreactivationPolicy::None,
                GuidanceResetPolicy::MissionStart,
                GuidanceOutputDomain::AttitudeQuaternion,
                GuidanceInputNavigation,
                GuidanceOutputComposition::Single,
                GuidanceOutputDomain::AttitudeQuaternion};
    }

    PitchProgramMode mode() const noexcept { return cfg_.mode; }
    const PitchProgramConfig& config() const noexcept { return cfg_; }

   private:
    Scalar resolve_bearing_rad_(const std::optional<TargetState>& target) const;

    // Tabulated mode: piecewise-linear interpolation of the sanitised θ(t)
    // schedule with clamp-hold outside the endpoints. `t_boost` is seconds
    // since boost start. Returns pitch in RAD (deg → rad applied). NaN-safe:
    // a non-finite `t_boost` degrades to the first schedule point (Rule #12).
    // Precondition: schedule_count_ ≥ 2 (the constructor disables the mode
    // otherwise, so compute() never calls this with a degenerate table).
    Scalar interp_schedule_rad_(Scalar t_boost) const;
    Scalar interp_bearing_schedule_rad_(Scalar t_boost,
                                        Scalar fallback_bearing_rad) const;

    PitchProgramConfig cfg_;
    Scalar gamma0_rad_;         // γ₀ in rad, envelope-clamped
    Scalar burnout_pitch_rad_;  // burnout pitch in rad, envelope-clamped
    // Sanitised Tabulated schedule (rad), strictly increasing time. Populated
    // by the constructor; `schedule_count_` ∈ {0} ∪ [2, kMaxSchedulePoints].
    // 0 ⇒ Tabulated disabled (hold γ₀ — honest fallback, Rule #13).
    std::array<Scalar, PitchProgramConfig::kMaxSchedulePoints> schedule_time_s_{};
    std::array<Scalar, PitchProgramConfig::kMaxSchedulePoints> schedule_pitch_rad_{};
    std::array<Scalar, PitchProgramConfig::kMaxSchedulePoints> schedule_bearing_rad_{};
    bool schedule_has_bearing_ = false;
    int schedule_count_ = 0;
    std::optional<Scalar> bearing_rad_;     // set when cfg bearing is finite
    std::optional<Vector4> last_quat_;      // double-cover continuity
    std::optional<Scalar> t_boost_start_;   // caller-owned, deterministic (Rule #20)
};

// ---------------------------------------------------------------------------
// Waypoint3DGuidance — track a fixed target via proportional pursuit
// ---------------------------------------------------------------------------
struct Waypoint3DConfig {
    Scalar launch_lat_rad = 0.0;
    Scalar launch_lon_rad = 0.0;
    Scalar launch_alt_m = 0.0;
    Scalar K_p = 1.5;
    Scalar accel_cmd_max = 50.0;
    Scalar accept_radius_m = 5.0;
    int terminal_phase_threshold = 11;
};

class Waypoint3DGuidance : public GuidanceLaw {
   public:
    explicit Waypoint3DGuidance(Waypoint3DConfig cfg = {}) : cfg_(cfg) {}

    GuidanceCmd compute(const NavState& nav,
                        const std::optional<TargetState>& target,
                        int flight_phase) override;
    const char* name() const noexcept override { return "waypoint3d"; }
    GuidanceExecutionContract execution_contract() const noexcept override {
        return {GuidanceReferenceEpoch::SegmentEntry,
                GuidancePreactivationPolicy::None,
                GuidanceResetPolicy::MissionStart,
                GuidanceOutputDomain::AccelerationNed,
                GuidanceInputNavigation | GuidanceInputTarget,
                GuidanceOutputComposition::Single,
                GuidanceOutputDomain::AccelerationNed};
    }

   private:
    Waypoint3DConfig cfg_;
};

// ---------------------------------------------------------------------------
// GlideGuidance — unpowered equilibrium-glide range management (J-AIR.2.1, G3)
// ---------------------------------------------------------------------------
// An air-dropped / boost-separated glide weapon (glide bomb, HGV dart) flies
// UNPOWERED: its only way to extend range is to hold the flight-path angle that
// maximises lift-to-drag. Sänger's equilibrium glide gives the closed-form
// reach  R_glide ≈ (L/D)·h  achieved when the velocity vector descends at
//   γ_glide = atan(1 / (L/D))   below the horizon
// (the glide slope whose tangent is D/L). This law commands the perpendicular
// (lift) acceleration that drives the current flight-path angle toward γ_glide
// and a horizontal cross-track acceleration toward the target bearing, reusing
// the proven accel-command → autopilot → fin path (the same one Waypoint3D /
// PN drive). It is NOT a homing law: the terminal endgame hands off to PN in a
// PhaseDrivenGuidance schedule (glide in midcourse, pn in terminal).
//
// Baseline anchor (Rule #19): Sänger equilibrium-glide range = (L/D)·h — the
// SAME relation `jihad::mission::estimate_glide_range` uses (glide_solver.hpp).
// The commanded equilibrium flight-path angle equals atan(1/(L/D)) exactly.
//
// IEEE 754 audit (Rule #12):
// - All scalar comparisons handle NaN: a non-finite nav state / target yields a
//   zero (Standby/Coast) command, never a poisoned acceleration.
// - The only divisions are v/‖v‖ + r/‖r‖, each gated by an isfinite + nonzero
//   norm check before use.
// - L/D is floored to the physical envelope (Rule #32): [kGlideLDMin, kGlideLDMax].
// - Inline assertion density ≥ 1 per function (Holzmann Rule 5).
//
// @req SR-GUI-GLIDE-001 SR-GUI-GLIDE-002
struct GlideConfig {
    // Target lift-to-drag ratio for max-range glide. Derived from the vehicle's
    // aero polar by the factory; default 3.0 matches glide_solver.hpp's MVP L/D
    // (tactical hypersonic glide vehicles: 2.5–4). Floored to the physical
    // envelope at construction (Rule #32).
    Scalar lift_drag_ratio = 3.0;
    // Trim angle of attack (deg) the law holds the nose ABOVE the velocity
    // vector to generate lift — the airframe glides at this α. ~4° approximates
    // the max-L/D angle for slender tactical / glide bodies; the γ loop trims it
    // around this baseline. The law commands ATTITUDE (the autopilot tracks a
    // quaternion robustly, unlike a perpendicular-accel demand which a stable
    // airframe under-tracks — verified empirically J-AIR.2).
    Scalar alpha_trim_deg = 4.0;
    // Flight-path-angle tracking gain (dimensionless): extra α commanded per
    // radian of γ error. Higher = stiffer glide-slope hold (more α when too
    // steep). Bounded so a transient never commands a stalling α.
    Scalar k_gamma = 0.5;
    // Cross-track steering gain (dimensionless): commanded heading change per
    // radian of bearing error.
    Scalar k_lateral = 1.0;
    Scalar accel_cmd_max_mps2 = 100.0;     // reserved (lateral accel cap)
    Scalar accept_radius_m = 5.0;          // terminal handoff radius
    Scalar min_airspeed_mps = 5.0;         // below this the attitude is held
    Scalar max_alpha_deg = 15.0;           // α saturation (stall guard, Rule #32)
    Scalar gravity_magnitude = 9.80665;    // m/s²
    // Accel-path γ-tracking gain (dimensionless, multiplied by g): drives the
    // perpendicular-lift correction in the acceleration command consumed by the
    // three-loop / pid (default) autopilot. The attitude path uses k_gamma; this
    // is its accel-path twin (Rule #99 — every operator/config knob must reach
    // the path consumed by the active consumer). Default 2.0 preserves the
    // historical hard-coded gain ⇒ bit-exact backward-compat (Rule #20).
    Scalar k_gamma_accel = 2.0;
    int terminal_phase_threshold = 11;     // FlightPhase::Terminal
    // Launch reference for LLA→NED target resolution (matches Waypoint3DConfig).
    Scalar launch_lat_rad = 0.0;
    Scalar launch_lon_rad = 0.0;
    Scalar launch_alt_m = 0.0;
};

class GlideGuidance : public GuidanceLaw {
   public:
    explicit GlideGuidance(GlideConfig cfg = {});

    GuidanceCmd compute(const NavState& nav,
                        const std::optional<TargetState>& target,
                        int flight_phase) override;
    void reset() override {}
    const char* name() const noexcept override { return "glide"; }
    GuidanceExecutionContract execution_contract() const noexcept override {
        return {GuidanceReferenceEpoch::SegmentEntry,
                GuidancePreactivationPolicy::None,
                GuidanceResetPolicy::MissionStart,
                GuidanceOutputDomain::AccelerationNed |
                    GuidanceOutputDomain::AttitudeQuaternion,
                GuidanceInputNavigation,
                GuidanceOutputComposition::Alternatives,
                // The reference/oracle path follows the attitude profile: it
                // directly represents the authored gamma/bearing setpoints;
                // acceleration is a controller-family realization twin.
                GuidanceOutputDomain::AttitudeQuaternion};
    }

    // The equilibrium-glide flight-path angle below the horizon (rad) this law
    // holds: atan(1/(L/D)). Exposed for the Rule #19 baseline-anchor test.
    Scalar equilibrium_glide_angle_rad() const noexcept { return gamma_glide_rad_; }
    const GlideConfig& config() const noexcept { return cfg_; }

   private:
    GlideConfig cfg_;
    Scalar gamma_glide_rad_;  // atan(1/(L/D)), envelope-clamped (deg→rad)
};

// ---------------------------------------------------------------------------
// CruiseGuidance — level / altitude-hold cruise to a waypoint (J-AIR.3.1, G4)
// ---------------------------------------------------------------------------
// A powered cruise / loitering weapon (anti-ship cruise missile, loiterer)
// flies sustained, near-level flight at a held altitude toward a target/
// waypoint, then dives in the terminal phase. This law commands the vertical
// acceleration that holds a target altitude in straight-and-level flight
// (lift balances weight ⇒ load factor n ≈ 1 g — the centrepiece of level
// cruise) and a horizontal cross-track acceleration toward the target bearing.
// A `sea_skim_altitude_m` > 0 overrides the held altitude with a fixed low
// altitude (anti-ship terminal run-in). Like glide, it is NOT a homing law:
// the terminal endgame hands off to PN.
//
// Baseline anchor (Rule #19): straight-and-level cruise ⇒ n ≈ 1 g — the SAME
// model fact `jihad::mission::plan_cruise` records (max_g = 1.0). The vertical
// command magnitude in steady level flight equals g (one gravity), so the
// achieved load factor is ≈ 1.
//
// IEEE 754 audit (Rule #12):
// - All scalar comparisons handle NaN: a non-finite nav state yields a zero
//   command, never a poisoned acceleration.
// - Divisions gated by isfinite + nonzero norm checks (v/‖v‖, r/‖r‖).
// - Target altitude floored to the physical envelope (Rule #32).
// - Caller-owned cruise-altitude capture (deterministic, Rule #20).
// - Inline assertion density ≥ 1 per function (Holzmann Rule 5).
//
// @req SR-GUI-CRUISE-001 SR-GUI-CRUISE-002
struct CruiseConfig {
    // Held cruise altitude (m). 0 ⇒ capture the altitude at the first guided
    // call (hold the handoff altitude — caller-owned state, Rule #20).
    Scalar cruise_altitude_m = 0.0;
    // Sea-skim override (m). > 0 ⇒ hold this fixed low altitude instead of
    // `cruise_altitude_m` (anti-ship terminal run-in). 0 ⇒ disabled.
    Scalar sea_skim_altitude_m = 0.0;
    // Baseline trim α (deg) the nose holds above velocity for level cruise lift;
    // the altitude loop trims around it. The law commands ATTITUDE (robust
    // autopilot tracking) — see GlideConfig::alpha_trim_deg.
    Scalar alpha_trim_deg = 3.0;
    Scalar k_alt = 0.002;                  // α (rad) commanded per metre of alt error
    Scalar k_vz = 0.02;                    // α (rad) commanded per m/s of climb rate
    // Accel-path altitude-hold gains (m/s² per m and per m/s respectively):
    // drive the vertical acceleration command consumed by the three-loop / pid
    // (default) autopilot. The attitude path uses k_alt/k_vz (α-per-error); the
    // accel path is its acceleration twin (Rule #99 — every config knob must
    // reach the path consumed by the active consumer). Defaults 0.5 / 1.5
    // preserve the historical hard-coded gains ⇒ bit-exact backward-compat
    // (Rule #20).
    Scalar k_alt_accel_mps2_per_m  = 0.5;
    Scalar k_vz_accel_mps2_per_mps = 1.5;
    // Accel-path γ-tracking gain (dimensionless, multiplied by g) used during
    // the terminal dive (LOS-following). Default 2.0 preserves legacy.
    Scalar k_gamma_accel = 2.0;
    // Integral-as-trim gain (rad α per metre·s). 0 ⇒ pure PD (bit-exact legacy,
    // Rule #20). > 0 ⇒ the AltitudeHold integral winds the steady-state trim α up
    // so a vehicle whose autopilot CAN track holds the altitude with no offset
    // (the vertical twin of the autothrottle's integral-as-trim). For an airframe
    // whose fins saturate before the trim α (e.g. lrasm — see
    // cruise_altitude_hold_probe), the integral cannot exceed the fin authority;
    // that is an aero/airframe limit, not a loop-gain one.
    Scalar k_i = 0.0;
    Scalar k_lateral = 1.0;                // cross-track steering gain (dimensionless)
    Scalar accel_cmd_max_mps2 = 100.0;     // reserved (lateral accel cap)
    Scalar accept_radius_m = 5.0;          // terminal handoff radius
    Scalar min_airspeed_mps = 5.0;
    Scalar max_alpha_deg = 15.0;           // α saturation (stall guard, Rule #32)
    Scalar gravity_magnitude = 9.80665;    // m/s²
    int terminal_phase_threshold = 11;     // FlightPhase::Terminal
    Scalar launch_lat_rad = 0.0;
    Scalar launch_lon_rad = 0.0;
    Scalar launch_alt_m = 0.0;
};

class CruiseGuidance : public GuidanceLaw {
   public:
    explicit CruiseGuidance(CruiseConfig cfg = {});

    GuidanceCmd compute(const NavState& nav,
                        const std::optional<TargetState>& target,
                        int flight_phase) override;
    void reset() override {
        // Restore the CONFIGURED altitude captured at construction (sea-skim /
        // cruise altitude) instead of clearing it: clearing made a re-run
        // capture whatever altitude the vehicle happened to be at on the first
        // guided tick, silently discarding the operator's configured hold
        // altitude (init/reset asymmetry bug). Only a capture-at-first-call
        // configuration (both config altitudes 0 ⇒ config_altitude_m_ empty)
        // re-captures after reset — the documented contract.
        held_altitude_m_ = config_altitude_m_;
        alt_hold_law_.reset();
        last_t_s_.reset();
    }
    const char* name() const noexcept override { return "cruise"; }
    GuidanceExecutionContract execution_contract() const noexcept override {
        return {GuidanceReferenceEpoch::SegmentEntry,
                GuidancePreactivationPolicy::None,
                GuidanceResetPolicy::MissionStart,
                GuidanceOutputDomain::AccelerationNed |
                    GuidanceOutputDomain::AttitudeQuaternion,
                GuidanceInputNavigation,
                GuidanceOutputComposition::Alternatives,
                GuidanceOutputDomain::AttitudeQuaternion};
    }
    const CruiseConfig& config() const noexcept { return cfg_; }

   private:
    CruiseConfig cfg_;
    // The altitude this law holds: cfg_.cruise_altitude_m, or the sea-skim
    // override, or (when both are 0) the altitude captured at the first guided
    // call. Caller-owned state ⇒ deterministic (Rule #20).
    std::optional<Scalar> held_altitude_m_;
    // The eagerly-captured CONFIG altitude (sea-skim > cruise precedence),
    // empty when the config requests capture-at-first-call. Immutable after
    // construction; reset() restores held_altitude_m_ from it.
    std::optional<Scalar> config_altitude_m_;
    // Reusable altitude-hold law (the vertical twin of Autothrottle, Rule #23).
    // Constructed lazily once the hold altitude is captured so its target is the
    // resolved altitude; carries the integral-as-trim state when cfg_.k_i > 0.
    std::optional<AltitudeHold> alt_hold_law_;
    // Previous nav time (s) for the integral dt; nullopt ⇒ first tick.
    std::optional<Scalar> last_t_s_;
    // Resolve the held altitude for this tick (capture-on-first-call).
    Scalar resolve_hold_altitude_(Scalar current_altitude_m);
};

// ---------------------------------------------------------------------------
// BoostAltHoldGuidance — boost-phase climb / altitude-hold law (J-M130-FIX2)
// ---------------------------------------------------------------------------
// M130 gap fix #2 (docs/M130_CRUISE_GAP_REPORT.md §3).  The default JIHAD
// guidance contract authors the boost altitude setpoint (plus attitude/accel
// realizations for controller-family compatibility); the selected control
// layer owns the authoritative closed-loop PID and fin actuation.  An explicit
// `direct_fin_output=true` legacy variant retains the monolithic M130 behaviour
// for catalogued airframes that were tuned for that exact implementation.
// The shared altitude-loop form is:
//
//   h_err = (1 − alt/set_alt) · err_norm_scale          (M130: ·1.8)
//   P     = q̄_kgf · kp_per_qbar_kgf · h_err             (gain ∝ q̄ — the M130
//                                                        signature: authority
//                                                        GROWS with dynamic
//                                                        pressure)
//   I     = 3 · ki · ∫h_err dt                          (accumulator clamped)
//   D     = kd · 1.7 · dh_err/dt through the M130 q̄-weighted IIR filter
//           ed_filt = (ed + q̄_kgf·ed_filt)/(q̄_kgf + 1)
//   u     = clamp(P) + I + clamp(D_filt), clamped to ±cmd_limit_rad (M130 ±10°)
//
// ARCHITECTURE NOTE (Rule #102 meaning-contract): M130 writes `u` to the fins
// directly (its autopilot layer is monolithic).  In the default JIHAD route,
// altitude is an authored guidance setpoint and controller selection decides
// whether its realization uses the setpoint, attitude, or acceleration domain.
// Airframe-specific gains and fin authority remain in control.  The opt-in
// direct-fin variant is a declared configuration-specific output domain, never
// an unlabelled bypass.
//
// It is NOT CruiseGuidance: cruise is an altitude-MAINTENANCE law for a body
// already at its cruise state (k_alt=0.002 rad/m, air-breathing); this is a
// boost-phase CLIMB autopilot whose gains scale with q̄. Program it as segment
// 1 with exit guard `burnout`; PN (or biased PN, fix #3) takes over after.
//
// IEEE 754 audit (Rule #12): non-finite nav ⇒ zero command; divisions gated;
// altitude target floored; integrator/derivative state caller-owned (Rule #20).
//
// @req SR-GUI-BOOSTALT-001
struct BoostAltHoldConfig {
    // Loft / hold target altitude (m MSL). Default 120 m — low-altitude dash
    // profile matched to the tactical envelope (Qabthah1 catalog + typical
    // short-range engagements). 0 ⇒ capture the altitude at the first guided
    // call (level hold). Floored to ≥ 1 m when normalizing (div-by-zero guard).
    Scalar hold_altitude_m = 120.0;
    // M130 K_h coefficients (kept numerically identical so the reference
    // behaviour is reproducible — Rule #19 anchoring):
    Scalar kp_per_qbar_kgf = 0.15075;  // rad per unit norm-err per kgf/cm² of q̄
    Scalar ki = 0.034;                 // integral coeff (M130: 0.5·4.0·0.017)
    Scalar kd = 0.25;                  // derivative coeff (M130 K_h[3])
    Scalar err_norm_scale = 1.8;       // M130 h_error multiplier
    Scalar integral_clamp = 1.5;       // M130 accumulator clamp
    Scalar p_term_clamp_rad = 0.15;    // M130 0.5·lim_p_d
    Scalar d_term_clamp_rad = 0.3;     // M130 lim_p_d
    Scalar cmd_limit_rad = 0.174533;   // M130 alti_lim = 10°
    // J-QABTHAH1-BOOST-RATE-LOOP (2026-07-10, Rule #105) — inner body-pitch-
    // rate damping. M130's stage-1 altitude autopilot has NO rate feedback (it
    // leans on Iyy≈4.3 + wing aero); the low-Iyy wingless Qabthah1 needs
    // artificial damping to kill the boost desaturation ring. Added to u_cmd
    // BEFORE the saturation clamp so it acts in the off-rail regime where the
    // ring lives (railed loft: q_pitch calm ⇒ negligible): u_cmd -= k*LPF(q).
    // NOTE (Rule #36): M130's exact q̄-SCALED APC form (K_w_pitch=0.0086*q̄)
    // was ported and measured on THIS airframe and found INFERIOR — its q̄-
    // weight lands the damping in late high-q boost (post-desaturation) and
    // lofts the round, while the constant form damps the actual ring better
    // (pw 42.7 vs 59.6 deg/s) without lofting. Constant form retained. Default
    // 0 keeps the M130 reference + every existing catalog bit-identical (#20).
    Scalar k_rate_damp_rad_per_radps = 0.0;  // fin-cmd rad per rad/s pitch rate
    Scalar rate_filter_beta = 0.7;           // IIR pole for LPF(q_pitch)
    // Baseline climb trim α (deg) the nose holds above the flight path.
    Scalar alpha_trim_deg = 2.0;
    Scalar k_lateral = 1.0;            // cross-track steering gain (bearing)
    // Accel-path twins (metre-domain PD, cruise parity — Rule #99): drive the
    // vertical acceleration command consumed by accel-tracking autopilots.
    Scalar k_alt_accel_mps2_per_m  = 0.5;
    Scalar k_vz_accel_mps2_per_mps = 1.5;
    Scalar accel_cmd_max_mps2 = 100.0;
    Scalar min_airspeed_mps = 5.0;     // rail-launch safety gate
    // Attitude-command envelope (Rule #32). Must exceed the launch elevation
    // (typically 70-85° from horizontal) by enough for u_cmd to create a
    // nonzero attitude error for the cascade to track. 80° was the founding
    // defect: fpa≈80° + u_cmd(≤10°) + α_trim(2°) = 92° ⟹ clamp(80°) ⟹ PID
    // sees zero error ⟹ zero fin authority (J-QABTHAH1-CASCADE-FIX).
    Scalar max_elevation_deg = 89.0;
    Scalar gravity_magnitude = 9.80665;
    Scalar launch_lat_rad = 0.0;
    Scalar launch_lon_rad = 0.0;
    Scalar launch_alt_m = 0.0;
    // J-BOOST-ALT-HOLD-DATUM (2026-07-13, Rule #2/#41/#101) — is the nav.alt fed
    // to this law an MSL datum or launch-tangent pad-relative? On the long-range
    // / ECEF nav path nav.alt = altitude_msl_m (MSL); on the short-range flat-NED
    // path nav.alt = -pos_ned.z (pad-relative, zero at the pad). A CONFIGURED
    // positive hold_altitude_m is authored as height ABOVE THE LAUNCH SITE (AGL);
    // when nav.alt is MSL the law adds launch_alt_m so the setpoint lands at the
    // SAME datum as the feedback, otherwise the offset is 0 and the AGL value
    // passes through unchanged (bit-identical flat-NED, Rule #20). This mirrors a
    // real flight computer referencing the baro-at-launch (QFE) / surveyed
    // launch-site altitude, so the sim config and the flight config agree.
    bool nav_alt_is_msl = false;
    // J-BOOST-ALT-HOLD-CASCADE-ROUTE (2026-07-04, Rule #18): route the guidance
    // output. false (default) ⇒ cascade path — the accel_cmd_ned twin drives the
    // autopilot+allocator like every other law, so airframe-dependent gains
    // (kp_per_qbar_kgf, cmd_limit_rad) STAY IN THE CONTROL LAYER. true ⇒ direct
    // fin write, preserving the exact M130 _altitude_autopilot behaviour on
    // airframes explicitly tuned for it (opt-in, catalog-authored).
    bool direct_fin_output = false;
};

class BoostAltHoldGuidance : public GuidanceLaw {
   public:
    explicit BoostAltHoldGuidance(BoostAltHoldConfig cfg = {});

    GuidanceCmd compute(const NavState& nav,
                        const std::optional<TargetState>& target,
                        int flight_phase) override;
    void reset() override {
        held_altitude_m_ = config_altitude_m_;
        alt_pid_state_.reset();
    }
    const char* name() const noexcept override { return "boost-alt-hold"; }
    GuidanceExecutionContract execution_contract() const noexcept override {
        return {GuidanceReferenceEpoch::SegmentEntry,
                GuidancePreactivationPolicy::None,
                GuidanceResetPolicy::MissionStart,
                cfg_.direct_fin_output
                    ? GuidanceOutputDomain::DirectFin
                    : GuidanceOutputDomain::AltitudeSetpoint |
                          GuidanceOutputDomain::AttitudeQuaternion |
                          GuidanceOutputDomain::AccelerationNed,
                GuidanceInputNavigation,
                cfg_.direct_fin_output ? GuidanceOutputComposition::Single
                                       : GuidanceOutputComposition::Alternatives,
                cfg_.direct_fin_output ? GuidanceOutputDomain::DirectFin
                                       : GuidanceOutputDomain::AltitudeSetpoint};
    }
    const BoostAltHoldConfig& config() const noexcept { return cfg_; }

   private:
    BoostAltHoldConfig cfg_;
    // Capture-at-first-call hold altitude (same contract as CruiseGuidance).
    std::optional<Scalar> held_altitude_m_;
    std::optional<Scalar> config_altitude_m_;
    // M130 controller state — the SHARED altitude-hold PID core (Rule #23),
    // caller-owned + deterministic (Rule #20). The identical helper drives the
    // control-layer path (PIDCascadeAutopilot, J-CTRL-ALT-HOLD) so the two
    // paths are guaranteed bit-identical (Rule #15 no-drift).
    AltitudeHoldPidState alt_pid_state_;
    Scalar resolve_hold_altitude_(Scalar current_altitude_m);
};

// ---------------------------------------------------------------------------
// PnBiasedGuidance — biased proportional navigation with impact-angle
// constraint, active from its command-authority entry (J-M130-FIX3).
//
// Functional mirror of M130 pn2 (biased PN with impact-angle control). Unlike
// ImpactAngleGuidance (Ryoo T_go form), this law carries a *bias integrator*
// Bref that lofts the round and then decays into pure PN with the desired
// terminal flight-path angle. The reference and integrator are owned by the
// interval in which this segment has command authority: when the law is the
// first segment that interval starts at launch; after a handoff it starts at
// segment entry. Advancing b_int while another law owns the plant would spend
// a physical command that was never applied and invalidate the terminal-angle
// integral. It is a guidance *program segment*, not a controller.
//
// Math (NED, up-positive elevation frame):
//   γ  = atan2(-v_D, |v_horiz|)              flight-path angle (+ = climb)
//   λ  = atan2(-R_D, |R_horiz|)              LOS elevation     (+ = target above)
//   Bref = (1-N)·γ_impact - γ₀ + N·λ₀        captured on first call [rad]
//   b1  = clamp((Bref - b_int)/τ, ±a_max·g/V);  b_int += b1·dt
//   λ̇  = -V·sin(γ-λ)/r ;  a_com = (N·λ̇ + b1)·V   perpendicular accel [m/s²]
// a_com is clamped to ±(accel_cmd_max_g·g), gravity-compensated for sustained
// loft lift, projected onto the vertical-plane "up" normal, and emitted as
// accel_cmd_ned. An attitude twin (Rule #99) folds a_com into the commanded
// nose elevation so the operator input reaches BOTH the accel- and
// attitude-tracking autopilots.
//
// @req SR-GUI-PNBIAS-001 SR-GUI-PNBIAS-002 SR-GUI-PNBIAS-003
// ---------------------------------------------------------------------------
struct PnBiasedConfig {
    // Proportional-navigation gain N (M130 Npn). Zarchan Ch.5/6: N ≥ 3.
    Scalar N = 3.0;
    // Bias time constant τ (M130 tau_pn1, s): larger = slower loft decay.
    Scalar tau_bias_s = 15.0;
    // Desired terminal flight-path angle (deg, + = climb, - = dive). This
    // value enters Bref directly; both the archived M130 source and the fused
    // reserve implementation use the authored terminal angle without scaling.
    Scalar impact_angle_deg = -60.0;
    // Perpendicular-accel limit in g's (M130 apc_limit_g): caps both the bias
    // rate b1_max = a_max·g/V and the final command.
    Scalar accel_cmd_max_g = 8.0;
    // Hard NED command clamp (m/s²) — belt-and-suspenders over the g clamp.
    Scalar accel_cmd_max_mps2 = 300.0;
    // Terminal hand-off radius (m).
    Scalar accept_radius_m = 5.0;
    // Attitude-twin influence: rad of nose-elevation bias per m/s² of a_com
    // (Rule #99 — input reaches the attitude autopilot too).
    Scalar k_att_rad_per_mps2 = 0.02;
    // Attitude-twin bias envelope (rad) so a saturated a_com cannot fold the
    // nose past a sane angle-of-attack proxy (Rule #32).
    Scalar att_bias_limit_rad = 0.349;   // ≈ 20°
    // Nose trim added to the commanded elevation (deg).
    Scalar alpha_trim_deg = 0.0;
    // Attitude-command elevation envelope (deg, Rule #32).
    Scalar max_elevation_deg = 85.0;
    // Range floor for the LOS-rate denominator (m, M130 rxy floor).
    Scalar min_range_floor_m = 10.0;
    // Airspeed floor (m/s, M130 Vm_t floor) — rail-departure safety.
    Scalar min_airspeed_mps = 1.0;
    // Lateral bearing gain [0,1] for the horizontal steering term.
    Scalar k_lateral = 1.0;
    // Add g·cos(γ) sustained-lift compensation (loft laws need it; terminal
    // PN does not). Default on — this is a from-t=0 loft law.
    bool gravity_compensation = true;
    Scalar gravity_magnitude = 9.80665;
    Scalar launch_lat_rad = 0.0;
    Scalar launch_lon_rad = 0.0;
    Scalar launch_alt_m = 0.0;
};

class PnBiasedGuidance : public GuidanceLaw {
   public:
    explicit PnBiasedGuidance(PnBiasedConfig cfg = {});

    GuidanceCmd compute(const NavState& nav,
                        const std::optional<TargetState>& target,
                        int flight_phase) override;
    void reset() override {
        initialized_ = false;
        bref_ = 0.0;
        b_int_ = 0.0;
        b1_ = 0.0;
        last_t_s_.reset();
        closure_.reset();
    }
    const char* name() const noexcept override { return "pn-biased"; }
    GuidanceExecutionContract execution_contract() const noexcept override {
        return {GuidanceReferenceEpoch::SegmentEntry,
                GuidancePreactivationPolicy::None,
                GuidanceResetPolicy::SegmentEntry,
                GuidanceOutputDomain::AccelerationNed |
                    GuidanceOutputDomain::AttitudeQuaternion,
                GuidanceInputNavigation | GuidanceInputTarget,
                GuidanceOutputComposition::Alternatives,
                GuidanceOutputDomain::AccelerationNed};
    }
    bool initialize_reference(const NavState& nav,
                              const std::optional<TargetState>& target,
                              int flight_phase) override;
    const PnBiasedConfig& config() const noexcept { return cfg_; }

    // Diagnostics — the captured bias reference and its running integral.
    Scalar bref() const noexcept { return bref_; }
    Scalar bias_integral() const noexcept { return b_int_; }

   private:
    PnBiasedConfig cfg_;
    // M130 pn2 bias state (caller-owned, deterministic — Rule #20).
    bool initialized_ = false;
    Scalar bref_ = 0.0;
    Scalar b_int_ = 0.0;
    Scalar b1_ = 0.0;
    std::optional<Scalar> last_t_s_;
    // CPA phase tracker (Zarchan Ch.2): coast past closest approach.
    ClosurePhase closure_;
};

// ---------------------------------------------------------------------------
// ProportionalNavigationGuidance — PN/APN/OGL for moving targets
// ---------------------------------------------------------------------------
struct PNConfig {
    Scalar N = 4.0;
    Scalar accel_cmd_max = 100.0;
    Scalar accept_radius_m = 5.0;
    bool use_apn = false;
    bool gravity_compensation = false;
    bool gimbal_angle_compensation = false;
    Scalar cos_phi_min = 0.1;
    Scalar gravity_magnitude = 9.80665;
    Scalar launch_lat_rad = 0.0;
    Scalar launch_lon_rad = 0.0;
    Scalar launch_alt_m = 0.0;
    int terminal_phase_threshold = 11;

    // J-R7.36.x — Zarchan §8 fading-memory smoother on the LOS angular rate
    // ω_LOS = (R × V_rel) / |R|² before forming the PN command
    // a_cmd = N · V_c · (ω_LOS_filtered × R̂). The raw geometric LOS rate
    // is exact in noise-free simulation but jitters violently under sensor
    // noise, target acceleration discontinuities, and finite-difference
    // tracker estimates — Zarchan Ch.8 makes this filter mandatory for any
    // PN flight implementation.
    //
    // Semantics:
    //   0.0  (struct default)  = filter DISABLED — raw geometric ω_LOS is used.
    //                     This preserves bit-exact parity with all
    //                     pre-J-R7.36.x tests + the 91 MCAP replay fixtures +
    //                     the legacy 6DOF_v4_pure reference, which construct
    //                     PNConfig{} directly (Rule #20 determinism). The
    //                     STRUCT default being 0.0 is NOT the production run
    //                     default: the server run pipeline
    //                     (gnc_factories.resolve_los_rate_filter_cutoff_hz)
    //                     applies a realistic default (5 Hz, Zarchan Ch.6 — a
    //                     zero-lag guidance loop gives OPTIMISTIC miss) unless
    //                     the operator explicitly sets 0.0. Flying a literal 0.0
    //                     in production is a Rule #16 / F12 risk (zero-lag).
    //   > 0.0           = first-order IIR with cutoff f_c [Hz] applied to
    //                     each component of ω_LOS via FirstOrderIir<Vector3>
    //                     in Mode::kCutoffHz. Recommended range 5-20 Hz
    //                     for tactical missiles (Zarchan §8 typical;
    //                     bandwidth must be > guidance loop bandwidth +
    //                     margin to avoid limit-cycling).
    //
    // The filter rejects NaN/Inf measurements (Rule #12) and is bounded
    // by docs/system/PHYSICAL_ENVELOPE.yaml::los-rate-filter-cutoff-hz.
    //
    // @req SR-GUI-LOS-FILTER-001 SR-GUI-LOS-FILTER-002
    Scalar los_rate_filter_cutoff_hz = 0.0;
};

class ProportionalNavigationGuidance : public GuidanceLaw {
   public:
    explicit ProportionalNavigationGuidance(PNConfig cfg = {});

    GuidanceCmd compute(const NavState& nav,
                        const std::optional<TargetState>& target,
                        int flight_phase) override;
    void reset() override {
        los_rate_filter_.reset();
        last_nav_t_.reset();
        last_los_rate_raw_ = Vector3::Zero();
        last_los_rate_filtered_ = Vector3::Zero();
        has_los_rate_diagnostics_ = false;
        last_los_rate_filter_applied_ = false;
        closure_.reset();
    }
    const char* name() const noexcept override { return "pn"; }
    GuidanceExecutionContract execution_contract() const noexcept override {
        return {GuidanceReferenceEpoch::SegmentEntry,
                GuidancePreactivationPolicy::None,
                GuidanceResetPolicy::MissionStart,
                GuidanceOutputDomain::AccelerationNed,
                GuidanceInputNavigation | GuidanceInputTarget,
                GuidanceOutputComposition::Single,
                GuidanceOutputDomain::AccelerationNed};
    }

    // Diagnostic — number of LOS-rate measurements rejected by the
    // fading-memory filter for non-finite input since construction.
    // Surfaces NaN-poisoning attempts to FDIR / structured logger.
    std::uint64_t los_rate_filter_rejected_count() const noexcept {
        return los_rate_filter_.rejected_count();
    }

    // Diagnostic — closest approach (running miss distance, m) achieved on
    // the current engagement. Infinity until the first finite range is seen.
    // Zarchan Ch.2: the range at the closing-velocity sign change is the miss.
    Scalar min_range_m() const noexcept { return closure_.min_range_m; }
    GuidanceDiagnostics diagnostics_snapshot() const noexcept override {
        GuidanceDiagnostics d;
        d.kind = GuidanceDiagnosticKind::ProportionalNavigation;
        d.is_augmented_pn = cfg_.use_apn;
        d.los_rate_filter_rejections =
            static_cast<int>(los_rate_filter_.rejected_count());
        d.has_min_range = std::isfinite(closure_.min_range_m);
        d.min_range_m = d.has_min_range ? closure_.min_range_m : Scalar{0};
        d.has_los_rate_diagnostics = has_los_rate_diagnostics_;
        d.los_rate_filter_enabled = last_los_rate_filter_applied_;
        d.los_rate_filter_cutoff_hz = cfg_.los_rate_filter_cutoff_hz;
        d.los_rate_raw_ned = last_los_rate_raw_;
        d.los_rate_filtered_ned = last_los_rate_filtered_;
        return d;
    }

   private:
    PNConfig cfg_;
    // Closest-point-of-approach phase tracker (Zarchan Ch.2). Distinguishes
    // pre-closure acquisition (beam-rider OK) from post-CPA receding (coast).
    ClosurePhase closure_;
    // Zarchan §8 fading-memory smoother on ω_LOS. Constructed in
    // Mode::kDisabled when cfg_.los_rate_filter_cutoff_hz == 0.0 so callers
    // who do not opt in see exactly the legacy raw-geometry behaviour.
    FirstOrderIir<Vector3> los_rate_filter_ = FirstOrderIir<Vector3>::disabled();
    // Previous nav.t for computing dt the filter consumes in cutoff-Hz
    // mode (Rule #20: sim time, never wall clock).
    std::optional<Scalar> last_nav_t_;
    Vector3 last_los_rate_raw_ = Vector3::Zero();
    Vector3 last_los_rate_filtered_ = Vector3::Zero();
    bool has_los_rate_diagnostics_ = false;
    bool last_los_rate_filter_applied_ = false;
};

// ---------------------------------------------------------------------------
// AugmentedPnGuidance — classical PN augmented with the target-acceleration
// feedforward term:
//
//   a_cmd = N · V_c · λ̇  +  ½ · N · a_T,perp
//
// Where ``a_T,perp`` is the LOS-perpendicular component of the target
// acceleration carried in ``TargetState.accel_ned`` (resolved to the command
// instant by ``target_state_at()`` — Rule #23).
//
// Reference: Zarchan, "Tactical and Strategic Missile Guidance" 6th ed.,
// §2.7. The augmented term reduces miss-distance for maneuvering targets at
// the cost of requiring a target-acceleration input.
//
// Source of ``a_T`` (do NOT mis-document — Rule #14/#15): the law is
// STATELESS with respect to target acceleration. ``compute()`` prefers the
// ESTIMATED target acceleration in ``NavState::target_accel_est_ned`` when
// ``has_target_accel_est`` is set, and otherwise reads ``accel_ned`` from the
// supplied ``TargetState`` directly; it does NOT instantiate or run an
// estimator itself. The estimate is produced UPSTREAM by the opt-in Zarchan
// Ch.7 three-state target-maneuver estimator
// (jihad/gnc/target_maneuver_estimator.hpp) wired in ``ClosedLoopRunner``
// (J-R7.CH7.5). When the estimator is NOT wired, ``accel_ned`` is the truth
// target acceleration in the simulator (the deterministic default) and must be
// populated by an upstream target-state estimator in flight.
//
// Implementation note: thin subclass that forces ``cfg.use_apn = true`` and
// reports ``name() == "apn"`` so the algorithm registry can dispatch on a
// distinct identifier without duplicating logic.
//
// @req SR-GUI-APN-001 APN shall augment PN with the target acceleration
//   supplied in TargetState.accel_ned (LOS-perpendicular, ½·N·a_T,perp)
// @req SR-GUI-APN-002 AugmentedPnGuidance::name() shall return "apn"
// ---------------------------------------------------------------------------
class AugmentedPnGuidance : public ProportionalNavigationGuidance {
   public:
    explicit AugmentedPnGuidance(PNConfig cfg = {})
        : ProportionalNavigationGuidance(force_apn(std::move(cfg))) {}

    const char* name() const noexcept override { return "apn"; }

   private:
    static PNConfig force_apn(PNConfig cfg) {
        cfg.use_apn = true;
        return cfg;
    }
};

// ---------------------------------------------------------------------------
// PhaseDrivenGuidance — composite that delegates to sub-laws by FlightPhase.
// Each entry is (low_phase, high_phase, law); lookup picks the first match.
// ---------------------------------------------------------------------------
struct PhaseRange {
    int low;
    int high;
    std::shared_ptr<GuidanceLaw> law;
};

class PhaseDrivenGuidance : public GuidanceLaw {
   public:
    PhaseDrivenGuidance(std::vector<PhaseRange> schedule,
                        std::shared_ptr<GuidanceLaw> fallback = nullptr,
                        std::optional<Scalar> transition_rate_limit = std::nullopt);

    GuidanceCmd compute(const NavState& nav,
                        const std::optional<TargetState>& target,
                        int flight_phase) override;
    void reset() override;
    const char* name() const noexcept override { return "phase_driven"; }
    GuidanceExecutionContract execution_contract() const noexcept override {
        return {GuidanceReferenceEpoch::SegmentEntry,
                GuidancePreactivationPolicy::None,
                GuidanceResetPolicy::MissionStart,
                GuidanceOutputDomain::Dynamic,
                GuidanceInputNavigation,
                GuidanceOutputComposition::None,
                GuidanceOutputDomain::Dynamic};
    }
    GuidanceOutputDomain active_output_domain() const noexcept override {
        return last_active_law_ != nullptr
                   ? last_active_law_->active_output_domain()
                   : fallback_->active_output_domain();
    }
    GuidanceOutputComposition active_output_composition() const noexcept override {
        return last_active_law_ != nullptr
                   ? last_active_law_->active_output_composition()
                   : fallback_->active_output_composition();
    }
    GuidanceOutputDomain active_preferred_output_domain() const noexcept override {
        return last_active_law_ != nullptr
                   ? last_active_law_->active_preferred_output_domain()
                   : fallback_->active_preferred_output_domain();
    }
    GuidanceDiagnostics diagnostics_snapshot() const noexcept override;

   private:
    std::vector<PhaseRange> schedule_;
    std::shared_ptr<GuidanceLaw> fallback_;
    std::optional<Scalar> transition_rate_limit_;
    std::optional<Vector3> last_accel_;
    std::string last_law_name_;
    // True while a law-handoff slew is in progress: set on the tick the active
    // law changes, cleared once the emitted command converges to within the
    // per-tick limit. Without it the limiter acted only on the single switch
    // tick and the full command step landed one tick later (pre-fix bug).
    bool transition_blending_ = false;
    GuidanceLaw* last_active_law_ = nullptr;

    GuidanceLaw& select_law(int flight_phase);
};

// ---------------------------------------------------------------------------
// GuidanceProgramGuidance — user-authored guidance state machine ("flight
// program"). An ordered list of segments; each segment runs a guidance law
// until its EXIT GUARD fires on the live telemetry, then the sequencer
// advances to the next segment. The LAST segment has no exit (Immediate /
// Manual) and runs to the end of flight.
//
// This generalizes PhaseDrivenGuidance (which keys purely off the physical
// FlightPhase enum range) into operator-defined transition conditions —
// mirroring the proven SeparationTrigger {Burnout,Time,Altitude,Velocity,
// Manual} + threshold pattern in dynamics/flight_phase. The physical
// FlightPhaseManager is unchanged: it remains the SENSOR that supplies
// `flight_phase` + the telemetry the guards read.
//
// SSOT (Rule #23) + portability (Rule #21): one class compiled twice (host
// pybind sim + ARM flight binary). Fixed-capacity storage
// (kMaxGuidanceSegments — no std::vector / heap for the schedule) so the
// flight build allocates nothing for the program; the per-segment laws are
// constructed by the binding layer (gnc_factories.py for sim, flight_bindings
// for flight) and owned here.
//
// CLOSED-ENUM (Rule #24): adding a GuidanceGuard requires:
//   - guidance.cpp::GuidanceProgramGuidance::guard_fires branch
//   - the Python mirror (enum codegen → gnc_generated.py) + the RunRequest
//     `guidance_program[].guard` Literal (schemas.py)
//   - the TS mirror + the Stage 3.3 guard picker (GncGuidanceCard.vue)
//   - the embedded wire-POD reviewer note (runtime/mission.hpp)
//   - DAL B reviewer pass (drives runtime guidance-law selection)
// IEEE 754 (Rule #12): every guard comparison is NaN-safe — a non-finite
// telemetry value or guard threshold yields `false` (no spurious advance), so
// a corrupted nav state holds the current segment rather than jumping.
// ---------------------------------------------------------------------------
enum class GuidanceGuard : std::uint8_t {
    Immediate = 0,          // never auto-exits (terminal / last segment)
    TimeSinceStart = 1,     // nav.t              >= value   [s, mission clock]
    TimeSinceIgnition = 2,  // nav.t - t_ignition >= value   [s, since Launch]
    AltitudeAbove = 3,      // nav.alt            >= value   [m]
    AltitudeBelow = 4,      // nav.alt            <= value   [m]
    VelocityAbove = 5,      // |nav.vel_ned|      >= value   [m/s]
    VelocityBelow = 6,      // |nav.vel_ned|      <= value   [m/s]
    Burnout = 7,            // flight_phase       >= Burnout(5)
    FlightPhaseReached = 8,  // flight_phase      >= int(value)
    Manual = 9,             // never auto-exits; scenario control advances it
    RangeToGoBelow = 10,   // slant range(nav,target-at-nav.t) <= value [m]
};

// SSOT cap on the segment count of a guidance program. ONE knob — bump here
// and the embedded `runtime::kMaxGuidanceSegments` (pinned equal by a
// static_assert in flight_bindings.cpp) + the Python/TS validators read it.
// The runtime count is variable (0..kMaxGuidanceSegments).
inline constexpr std::size_t kMaxGuidanceSegments = 16;

// ---------------------------------------------------------------------------
// Shared guard evaluator (J-SEEKER-ACTIVATION, Rule #23 SSOT)
//
// One semantics for the GuidanceGuard primitive, two consumers:
//   * GuidanceProgramGuidance — segment EXIT guards. Its compute site carries
//     the mission target, so range_to_go_below uses target_state_at(nav.t) and
//     the estimated nav position (never plant truth).
//   * the seeker ACTIVATION ("uncage") policy in ClosedLoopRunner — same guard
//     enum; the seeker tick DOES have slant range to target, so it passes it in
//     ctx and `range_to_go_below` becomes active there.
//
// Immediate / Manual are non-conditional sentinels (always return false here);
// each consumer interprets them: guidance treats Immediate as "terminal segment,
// never exit"; the seeker treats Immediate as "armed from launch (LOBL)" and
// Manual as "never auto-uncage" — that interpretation lives in the consumer,
// NOT here, so this evaluator stays pure (Rule #12 NaN-safe: every comparison
// against a non-finite value is false).
// ---------------------------------------------------------------------------
struct GuardContext {
    std::optional<Scalar> t_ignition;        // mission time the vehicle reached Launch
    std::optional<Scalar> range_to_target_m;  // slant range to target
};

bool evaluate_guard(GuidanceGuard guard, Scalar guard_value, const NavState& nav,
                    int flight_phase, const GuardContext& ctx) noexcept;

struct GuidanceProgramSegment {
    GuidanceGuard guard = GuidanceGuard::Immediate;
    Scalar guard_value = std::numeric_limits<Scalar>::quiet_NaN();
    std::shared_ptr<GuidanceLaw> law;
    GuidanceReferenceEpoch reference_epoch = GuidanceReferenceEpoch::SegmentEntry;
    GuidancePreactivationPolicy preactivation =
        GuidancePreactivationPolicy::None;
    GuidanceResetPolicy reset_policy = GuidanceResetPolicy::MissionStart;
    GuidanceOutputDomain output_domain = GuidanceOutputDomain::Dynamic;
    GuidanceOutputComposition output_composition =
        GuidanceOutputComposition::None;
    GuidanceOutputDomain preferred_output_domain =
        GuidanceOutputDomain::Dynamic;
    std::uint32_t required_inputs = GuidanceInputNavigation;
    Scalar guard_dwell_s = 0.0;
    GuidanceHandoffKind handoff_kind = GuidanceHandoffKind::Immediate;
    Scalar handoff_duration_s = 0.0;
    Scalar handoff_slew_rate_mps3 = 0.0;
};

class GuidanceProgramGuidance : public GuidanceLaw {
   public:
    explicit GuidanceProgramGuidance(
        std::optional<Scalar> transition_rate_limit = std::nullopt);

    // Append a segment. Returns false (and ignores it) when the program is
    // already at kMaxGuidanceSegments — a fail-safe; the server schema rejects
    // over-long programs with 422 before they reach here.
    bool add_segment(GuidanceGuard guard, Scalar guard_value,
                     std::shared_ptr<GuidanceLaw> law);
    bool add_segment_with_contract(
        GuidanceGuard guard, Scalar guard_value,
        GuidanceReferenceEpoch reference_epoch,
        GuidancePreactivationPolicy preactivation,
        GuidanceResetPolicy reset_policy, Scalar guard_dwell_s,
        GuidanceHandoffKind handoff_kind, Scalar handoff_duration_s,
        Scalar handoff_slew_rate_mps3, std::shared_ptr<GuidanceLaw> law);

    std::size_t size() const noexcept { return count_; }
    std::size_t active_index() const noexcept { return active_; }

    // J-GNC-FP (plan §4.2) — active_guidance_law_id: the law id of the segment
    // currently driving the flight. Empty program ⇒ the idle passthrough name.
    const char* active_law_name() const noexcept {
        if (count_ == 0) return idle_.name();
        const GuidanceProgramSegment& seg = segments_[active_];
        return seg.law ? seg.law->name() : "";
    }
    // last_guidance_transition_guard / last_guidance_transition_value: the guard
    // (GuidanceGuard ordinal) that last fired to advance a step + the threshold
    // it crossed. -1 / NaN until the first transition.
    int last_transition_guard() const noexcept { return last_transition_guard_; }
    Scalar last_transition_value() const noexcept {
        return last_transition_value_;
    }

    GuidanceCmd compute(const NavState& nav,
                        const std::optional<TargetState>& target,
                        int flight_phase) override;
    void reset() override;
    const char* name() const noexcept override { return "guidance_program"; }
    GuidanceExecutionContract execution_contract() const noexcept override {
        return {GuidanceReferenceEpoch::SegmentEntry,
                GuidancePreactivationPolicy::None,
                GuidanceResetPolicy::MissionStart,
                GuidanceOutputDomain::Dynamic,
                GuidanceInputNavigation,
                GuidanceOutputComposition::None,
                GuidanceOutputDomain::Dynamic};
    }
    GuidanceOutputDomain active_output_domain() const noexcept override {
        return count_ == 0 ? idle_.active_output_domain()
                           : segments_[active_].output_domain;
    }
    GuidanceOutputComposition active_output_composition() const noexcept override {
        return count_ == 0 ? idle_.active_output_composition()
                           : segments_[active_].output_composition;
    }
    GuidanceOutputDomain active_preferred_output_domain() const noexcept override {
        return count_ == 0 ? idle_.active_preferred_output_domain()
                           : segments_[active_].preferred_output_domain;
    }
    GuidanceDiagnostics diagnostics_snapshot() const noexcept override;

   private:
    bool guard_fires(const GuidanceProgramSegment& seg, const NavState& nav,
                     const std::optional<TargetState>& target,
                     int flight_phase) const;

    std::array<GuidanceProgramSegment, kMaxGuidanceSegments> segments_{};
    std::array<bool, kMaxGuidanceSegments> initialized_{};
    std::array<std::optional<Scalar>, kMaxGuidanceSegments> guard_true_since_s_{};
    std::array<GuidanceCmd, kMaxGuidanceSegments> shadow_cmd_{};
    std::array<bool, kMaxGuidanceSegments> has_shadow_cmd_{};
    std::size_t count_ = 0;
    std::size_t active_ = 0;
    std::optional<Scalar> t_ignition_;
    std::optional<NavState> mission_start_nav_;
    std::optional<NavState> launch_nav_;
    int mission_start_phase_ = 0;
    int launch_phase_ = 0;
    std::optional<Scalar> transition_rate_limit_;
    bool transition_blending_ = false;
    std::size_t blend_from_index_ = 0;
    std::size_t blend_to_index_ = 0;
    Scalar blend_start_t_s_ = 0.0;
    Scalar blend_duration_s_ = 0.0;
    Scalar blend_slew_rate_mps3_ = 0.0;
    Scalar blend_alpha_ = 0.0;
    std::optional<GuidanceCmd> last_output_cmd_;
    std::optional<Scalar> last_output_t_s_;
    std::uint32_t calculating_mask_ = 0u;
    bool transition_blocked_ = false;
    // J-GNC-FP (plan §4.2) — last transition guard + threshold (the guard that
    // fired to advance the active segment). -1 / NaN until the first transition.
    int last_transition_guard_ = -1;
    Scalar last_transition_value_ = std::numeric_limits<Scalar>::quiet_NaN();
    PassthroughGuidance idle_;  // STANDBY command emitted when count_ == 0

    bool initialize_segment(std::size_t index, const NavState& nav,
                            const std::optional<TargetState>& target,
                            int flight_phase);
    void evolve_shadow_segments(const NavState& nav,
                                const std::optional<TargetState>& target,
                                int flight_phase);
    bool qualified_guard_fires(std::size_t index, const NavState& nav,
                               const std::optional<TargetState>& target,
                               int flight_phase);
    GuidanceCmd blend_commands(const GuidanceCmd& from, const GuidanceCmd& to,
                               GuidanceOutputDomain domains,
                               GuidanceOutputComposition composition,
                               Scalar alpha) const;
    GuidanceCmd apply_slew_limit(GuidanceCmd cmd, Scalar now_s,
                                 Scalar slew_rate_mps3);
};

// ---------------------------------------------------------------------------
// Quaternion construction helpers (used by ballistic + pitch_program)
// ---------------------------------------------------------------------------
Vector4 quat_from_body_x(const Vector3& x_hat_ned,
                          std::optional<Vector4> prev_quat = std::nullopt);
Vector4 quat_from_body_x_horizon(const Vector3& x_hat_ned,
                                  std::optional<Vector4> prev_quat = std::nullopt);

}  // namespace jihad::gnc
