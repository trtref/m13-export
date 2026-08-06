/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// jihad/sim/simulator.cpp — Implementation of the 6-DOF orchestrator.
//
// CATEGORY: design_only

#include "jihad/sim/simulator.hpp"

// J-ATM-UNIFY.2 — pulled here (not in the header) so translation units
// that include simulator.hpp but never call air_data_flight_estimate()
// don't drag the full gnc types in.
#include "jihad/gnc/types.hpp"

// J-SIM-INTEGRATOR-RK45 — adaptive RKM4(5) integrator (offline/design preview).
#include "jihad/dynamics/adaptive_integrator.hpp"

// R3.8.8 — stagnation heat flux + wall temperature for the ablation tick.
#include "jihad/common/no_exceptions.hpp"
#include "jihad/common/physical_envelope.hpp"
#include "jihad/common/temporal.hpp"
#include "jihad/dynamics/high_mach_aero.hpp"
#include "jihad/dynamics/thermal_model.hpp"
#include "jihad/math/geodesy.hpp"
#include "jihad/math/quaternion.hpp"
#include "jihad/sim/cpa_bracket.hpp"
#include "jihad/sim/firing_inertial_translation.hpp"

#include <cmath>
#include <cstring>
#include <limits>
#include <string_view>
#include <utility>

namespace jihad::sim {

namespace {

// Treat only a micrometre-scale inverse-transform residual as "on surface".
// Any physically positive clearance (including 5 mm) arms collision at init;
// an exact pad launch still has to depart before a descending crossing counts.
constexpr Scalar kRoundEarthGroundSurfaceEqualityToleranceM = Scalar{1e-6};

// Fixed bisection count: one impact-only solve, bounded per Rule #26. Even for a
// 10 km integration segment, 32 halvings resolve the crossing below 3 microns.
constexpr int kRoundEarthGroundRootIterations = 32;

// Numerical endpoint equality for the WGS-84 inverse altitude. This is many
// orders below terrain accuracy and is used only to recognize an already-exact
// bracket endpoint (never to coerce a nonzero clearance to ground).
constexpr Scalar kRoundEarthGroundRootAltitudeToleranceM = Scalar{1e-9};

// Ellipsoidal launch height envelope. It is intentionally wider than the MSL
// atmosphere offset because geoid undulation separates HAE from MSL by tens of
// metres. Equality between the two datums is physically invalid to require.
constexpr Scalar kSurfaceAltitudeHaeMinM = Scalar{-1000.0};
constexpr Scalar kSurfaceAltitudeHaeMaxM = Scalar{11000.0};

// A launch site cannot sit below the ground it lifts off from. Tolerate only
// sub-metre pad-structure height plus the WGS-84 inverse-transform residual; a
// deeper mismatch is an authored site/terrain inconsistency that must fail loud
// (Rule #13) rather than be silently integrated out of the terrain. Mirrors the
// Python _warnings.LAUNCH_BELOW_TERRAIN_TOLERANCE_M (Rule #14 parity).
constexpr Scalar kLaunchBelowGroundToleranceM = Scalar{1.0};

// ecef_to_lla returns the canonical geodetic ranges. Validate them before they
// cross the callback boundary, then convert explicitly because the public
// provider contract uses degrees (matching DEM/elevation service APIs).
constexpr Scalar kPiRad =
    Scalar{3.141592653589793238462643383279502884};
constexpr Scalar kLatitudeMinRad = -Scalar{0.5} * kPiRad;
constexpr Scalar kLatitudeMaxRad = Scalar{0.5} * kPiRad;
constexpr Scalar kLongitudeMinRad = -kPiRad;
constexpr Scalar kLongitudeMaxRad = kPiRad;
constexpr Scalar kRadiansToDegrees = Scalar{180.0} / kPiRad;

}  // namespace

// ===========================================================================
// Construction
// ===========================================================================
Simulator::Simulator(SimConfig config,
                     std::shared_ptr<dynamics::RocketDynamics> dynamics,
                     std::shared_ptr<dynamics::AtmosphereModel> atmosphere,
                     std::shared_ptr<dynamics::IPropulsionSource> propulsion,
                     std::shared_ptr<dynamics::AerodynamicsModel> aero,
                     std::shared_ptr<dynamics::ActuatorModel> actuator,
                     std::shared_ptr<dynamics::FlightPhaseManager> phase_mgr,
                     std::shared_ptr<dynamics::MassPropertiesModel> mass_model,
                     std::shared_ptr<dynamics::AblationModel> ablation,
                     StabilizationMode mode,
                     std::shared_ptr<dynamics::SpinStabilizationModel> spin_model)
    : cfg_(std::move(config)),
      dynamics_(std::move(dynamics)),
      atmosphere_(std::move(atmosphere)),
      propulsion_(std::move(propulsion)),
      aero_(std::move(aero)),
      actuator_(std::move(actuator)),
      phase_mgr_(std::move(phase_mgr)),
      mass_model_(std::move(mass_model)),
      ablation_(std::move(ablation)),
      mode_(mode),
      spin_model_(std::move(spin_model)) {
    // mass_model_ + ablation_ are intentionally optional — R4.4 disturbance
    // surface and R3.8.8 TPS toggle respectively.
    if (!dynamics_ || !atmosphere_ || !propulsion_ || !aero_ || !actuator_ ||
        !phase_mgr_) {
        throw std::invalid_argument(
            "Simulator: all model pointers must be non-null.");
    }
    if (cfg_.dt <= 0.0) {
        throw std::invalid_argument("Simulator: dt must be > 0.");
    }
    constexpr std::size_t kMaxSeparationDevices = 8;
    constexpr std::size_t kMaxSeparationThrusters = 32;
    constexpr Scalar kMaxSeparationDurationS = Scalar{1};
    constexpr Scalar kMaxSeparationForcePerThrusterN = Scalar{1.0e6};
    if (cfg_.separation_devices.size() > kMaxSeparationDevices) {
        throw std::invalid_argument(
            "Simulator: separation device count exceeds the stage envelope.");
    }
    if (!cfg_.separation_devices.empty() &&
        (!mass_model_ || !mass_model_->is_multi_stage())) {
        throw std::invalid_argument(
            "Simulator: separation devices require a multi-stage mass model.");
    }
    for (const auto& device : cfg_.separation_devices) {
        if ((mass_model_ &&
             device.stage_index >= static_cast<std::size_t>(
                 mass_model_->num_stages() - 1)) ||
            device.thruster_count == 0 ||
            device.thruster_count > kMaxSeparationThrusters ||
            !std::isfinite(device.force_per_thruster_N) ||
            device.force_per_thruster_N <= Scalar{0} ||
            device.force_per_thruster_N > kMaxSeparationForcePerThrusterN ||
            !std::isfinite(device.duration_s) ||
            device.duration_s <= Scalar{0} ||
            device.duration_s > kMaxSeparationDurationS ||
            !std::isfinite(device.axial_cant_deg) ||
            device.axial_cant_deg < Scalar{0} ||
            device.axial_cant_deg > Scalar{45} ||
            !std::isfinite(device.ring_station_from_nose_m) ||
            device.ring_station_from_nose_m < Scalar{0} ||
            !std::isfinite(device.ring_radius_m) ||
            device.ring_radius_m <= Scalar{0} ||
            !std::isfinite(device.clocking_offset_deg)) {
            throw std::invalid_argument(
                "Simulator: invalid stage-separation thruster-ring "
                "configuration.");
        }
    }
    separation_device_activation_times_s_.assign(
        cfg_.separation_devices.size(), Scalar{-1});
    if (cfg_.reference_separation_pulse_enabled) {
        if (!cfg_.reference_compatibility_authorized) {
            throw std::invalid_argument(
                "Simulator: reference separation pulse requires internal "
                "reference-compatibility authorization.");
        }
        if (!std::isfinite(cfg_.reference_separation_pulse_start_s) ||
            cfg_.reference_separation_pulse_start_s < Scalar{0} ||
            !std::isfinite(cfg_.reference_separation_pulse_duration_s) ||
            cfg_.reference_separation_pulse_duration_s <= Scalar{0} ||
            !cfg_.reference_separation_pulse_force_body_N.allFinite() ||
            cfg_.reference_separation_pulse_force_body_N.isZero(Scalar{0})) {
            throw std::invalid_argument(
                "Simulator: enabled reference separation pulse requires a "
                "finite non-negative start, positive duration, and finite "
                "non-zero body force.");
        }
        constexpr Scalar kReferencePulseMaxDurationS = Scalar{1};
        constexpr Scalar kReferencePulseMaxForceN = Scalar{1.0e6};
        if (cfg_.reference_separation_pulse_duration_s >
                kReferencePulseMaxDurationS ||
            cfg_.reference_separation_pulse_force_body_N.cwiseAbs().maxCoeff() >
                kReferencePulseMaxForceN) {
            throw std::invalid_argument(
                "Simulator: reference separation pulse exceeds its bounded "
                "compatibility envelope.");
        }
    } else if (
        cfg_.reference_separation_pulse_start_s != Scalar{0} ||
        cfg_.reference_separation_pulse_duration_s != Scalar{0} ||
        !cfg_.reference_separation_pulse_force_body_N.isZero(Scalar{0})) {
        throw std::invalid_argument(
            "Simulator: disabled reference separation pulse must retain "
            "zero-valued timing and force fields.");
    }
    // J-R7.36.8 (Zarchan Ch.1 Gap #6 closure) — Rule #32 full envelope
    // check (replaces what would have been a half-check at the integrator
    // boundary). The helper raises std::runtime_error via JIHAD_ASSERT
    // on out-of-envelope input, mirroring the Pydantic ge=1e-6 / le=0.1
    // boundary on every wire-side `dt` field so the server path + the
    // native-caller path (test fixtures, pybind, ROS bridge) reject the
    // same set of values. The `<= 0.0` legacy check above is kept as a
    // friendlier error message for the common "forgot to set dt" case
    // (zero-valued struct default); the envelope helper catches the
    // adversarial case (dt=0.5, dt=1e-9) with a Rule #32 trap.
    physical_envelope::assert_sim_integration_dt_s(cfg_.dt);
    constexpr std::uint32_t kMaxRk4ContinuousSubsteps = 64U;
    if (cfg_.rk4_continuous_substeps == 0U ||
        cfg_.rk4_continuous_substeps > kMaxRk4ContinuousSubsteps) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "Simulator: rk4_continuous_substeps must be inside [1, 64]"));
    }
    if (cfg_.rk4_continuous_substeps != 1U &&
        cfg_.integrator_kind != IntegratorKind::Rk4) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "Simulator: rk4_continuous_substeps > 1 requires RK4"));
    }
    // J-R7.72 (Zarchan Ch.5 §Numerical Considerations) — DYNAMIC step-adequacy
    // diagnostic on top of the static envelope above. Bind dt to the FASTEST
    // actuator servo lag (the fast mode the plant exposes natively; the
    // guidance/seeker LOS-filter mode is folded in server-side at the warning
    // site). NON-FATAL + queryable so the native-caller / pybind path — which
    // bypasses the server's collect_integration_step_warnings — is no longer
    // blind to a τ/2-violating dt that the static [1e-6, 0.1] envelope admits.
    // The static envelope stays the hard gate (Rule #13 loud on the egregious
    // out-of-bounds case); this advisory matches the R7.34 sandbox (warn, not
    // block) and shares the τ/2 factor with the server rule (Rule #23).
    {
        Scalar tau_servo_s = 0.0;
        if (!actuator_->ideal_dynamics() && actuator_->has_per_fin_tau()) {
            for (Scalar t : actuator_->tau_servo_per_fin()) {
                if (t > 0.0 && (tau_servo_s <= 0.0 || t < tau_servo_s)) {
                    tau_servo_s = t;
                }
            }
        }
        if (!actuator_->ideal_dynamics() && tau_servo_s <= 0.0) {
            tau_servo_s = actuator_->tau_servo_scalar();
        }
        integration_step_tau_servo_s_ = tau_servo_s;
        // The airframe short-period peak (the other fast mode) is tracked each
        // step() once dynamic pressure develops — see step()'s max-Q hook.
    }
    // J-R7.11.14 — Rule #32 full bounded check (replaces the
    // pre-J-R7.11.14 `<= 0.0` half-check that would have accepted a
    // 1e-9 m nose radius and produced a ~31 600× higher Sutton-Graves
    // stagnation flux than the documented sharp-tip case). Helper
    // raises std::runtime_error via JIHAD_ASSERT on out-of-envelope
    // input, mirroring the Pydantic ge=0.001 / le=1.0 boundary so the
    // server path + the native-caller path (test fixtures, pybind,
    // ROS bridge) reject the same set of values.
    physical_envelope::assert_vehicle_thermal_nose_radius_m(
        cfg_.nose_radius_m);
    // J-R7.59 — Rule #32 full bounded check for the launch-site MSL altitude
    // (Finding #2 of the Page 2.2 deep inspection). Mirrors the wire-side
    // LaunchSiteSpec.alt_m Pydantic ge=-500 / le=10000 so the server path +
    // the native-caller path (test fixtures, pybind, ROS bridge) reject the
    // same set of values. Default 0.0 is in-envelope ⇒ legacy callers unaffected.
    physical_envelope::assert_sim_launch_altitude_m(cfg_.launch_altitude_m);
    if (cfg_.stop_on_descending_altitude_shell) {
        // The Raj-v4 authoring terminal is meaningful only in the datum-honest
        // ECEF path.  Keep its physical envelope separate from terrain: the
        // target shell may legitimately be tens of kilometres above Earth.
        constexpr Scalar kDesignShellHaeMinM = Scalar{-1000.0};
        constexpr Scalar kDesignShellHaeMaxM = Scalar{100000.0};
        if (!dynamics_->config().frame_honest_gravity) {
            JIHAD_THROW_OR_TRAP(std::invalid_argument(
                "Simulator: descending altitude-shell termination requires "
                "the ECEF integration frame"));
        }
        if (!std::isfinite(cfg_.descending_altitude_shell_hae_m) ||
            cfg_.descending_altitude_shell_hae_m < kDesignShellHaeMinM ||
            cfg_.descending_altitude_shell_hae_m > kDesignShellHaeMaxM) {
            JIHAD_THROW_OR_TRAP(std::invalid_argument(
                "Simulator: descending altitude-shell HAE must be finite and "
                "inside [-1000, 100000] m"));
        }
        if (!std::isfinite(cfg_.descending_altitude_shell_min_time_s) ||
            cfg_.descending_altitude_shell_min_time_s < Scalar{0} ||
            cfg_.descending_altitude_shell_min_time_s >= cfg_.duration) {
            JIHAD_THROW_OR_TRAP(std::invalid_argument(
                "Simulator: descending altitude-shell minimum time must be "
                "finite, non-negative, and below duration"));
        }
    }
    if (dynamics_->config().frame_honest_gravity) {
        // ECEF-only ground HAE uses the same terrestrial surface envelope as
        // launch sites (Dead-Sea floor through high-mountain terrain). It is a
        // distinct datum, but intentionally shares the audited Rule #32 bounds.
        // Flat-NED never reads this field and therefore retains its exact legacy
        // validation surface.
        if (!std::isfinite(cfg_.ground_altitude_hae_m) ||
            cfg_.ground_altitude_hae_m < kSurfaceAltitudeHaeMinM ||
            cfg_.ground_altitude_hae_m > kSurfaceAltitudeHaeMaxM) {
            JIHAD_THROW_OR_TRAP(std::invalid_argument(
                "Simulator: ECEF ground HAE altitude is outside the physical "
                "terrestrial-surface envelope"));
        }
        const Scalar origin_altitude_hae_m = dynamics_->earth().origin_lla()(2);
        if (!std::isfinite(origin_altitude_hae_m) ||
            origin_altitude_hae_m < kSurfaceAltitudeHaeMinM ||
            origin_altitude_hae_m > kSurfaceAltitudeHaeMaxM) {
            JIHAD_THROW_OR_TRAP(std::invalid_argument(
                "Simulator: ECEF origin_lla HAE altitude is outside the "
                "physical launch-site envelope"));
        }
        origin_geoid_offset_m_ =
            origin_altitude_hae_m - cfg_.launch_altitude_m;
        if (!std::isfinite(origin_geoid_offset_m_)) {
            JIHAD_THROW_OR_TRAP(std::invalid_argument(
                "Simulator: origin HAE-MSL geoid offset must be finite"));
        }
    }
    // R3.8.9 — Spin mode requires a model. Fail fast at construction so a
    // misconfigured factory cannot silently degenerate to fin-stabilised
    // (which would be a Rule #1 violation: the wizard claims spin, the
    // engine ignores it).
    if (mode_ == StabilizationMode::Spin && !spin_model_) {
        throw std::invalid_argument(
            "Simulator: stabilization_mode == Spin requires a non-null "
            "spin_model.");
    }
    if (cfg_.initial_spin_rate_rad_s < 0.0) {
        throw std::invalid_argument(
            "Simulator: initial_spin_rate_rad_s must be >= 0 "
            "(spin axis convention is body +X positive forward).");
    }
    // J-R7.34.PAGE17-ENVELOPE-FOLLOWUP — Rule #32 closure (replaces
    // the half-check above with a full-envelope upper bound). The
    // `< 0.0` throw is kept as a friendlier message for the common
    // "forgot to set sign" case; the envelope helper catches the
    // adversarial upper-bound case (e.g. 1e15 rad/s from a fuzzer)
    // with a Rule #32 trap. Bound 3000 rad/s ≈ 28 600 RPM covers
    // high-spin artillery (McCoy §9.3 typical 15-30 Hz = 94-188 rad/s
    // for tactical rockets, with ~30× headroom for spin-stabilized
    // sub-calibre projectiles).
    physical_envelope::assert_vehicle_aero_spin_rate_initial_rad_s(
        cfg_.initial_spin_rate_rad_s);
}

// R3.8.9 — diagnostic / logging helper.
const char* to_string(StabilizationMode m) noexcept {
    switch (m) {
        case StabilizationMode::Fin:  return "fin";
        case StabilizationMode::Spin: return "spin";
        case StabilizationMode::Tvc:  return "tvc";
        case StabilizationMode::Rcs:  return "rcs";
    }
    return "unknown";
}

// J-SIM-INTEGRATOR-FIXED-EULER (2026-06-03) — diagnostic name for the
// IntegratorKind enum. Mirrors the existing StabilizationMode + ControlMode
// to_string helpers. CLOSED-ENUM (Rule #24) — adding dop853 requires
// updating this switch too.
const char* to_string(IntegratorKind k) noexcept {
    switch (k) {
        case IntegratorKind::Rk4:        return "rk4";
        case IntegratorKind::FixedEuler: return "fixed-euler";
        case IntegratorKind::Rk45:       return "rk45";
    }
    return "unknown";
}

// ===========================================================================
// Initialization
// ===========================================================================
void Simulator::initialize(const Vector3& pos_ned, const Vector3& vel_ned,
                            const Vector4& quat, const Vector3& omega_body,
                            Scalar mass) {
    // A Simulator may be reused across design and ordinary runs.  The
    // design-only ideal-tracking oracle must never leak into a later run.
    clear_design_ideal_guidance_tracking();
    t_ = 0.0;
    std::fill(separation_device_activation_times_s_.begin(),
              separation_device_activation_times_s_.end(), Scalar{-1});
    // R3.8.9 — seed the live spin integrator from the config. Re-init via
    // ``initialize()`` resets the spin rate so a re-run starts from the
    // same physical starting point as the first one.
    spin_omega_rad_s_ = cfg_.initial_spin_rate_rad_s;
    spin_stability_factor_sg_ = 0.0;
    state_.setZero();
    state_.segment<3>(0) = pos_ned;
    state_.segment<3>(3) = vel_ned;
    state_.segment<4>(6) = quat;
    state_.segment<3>(10) = omega_body;
    state_(13) = (mass > 0.0) ? mass : dynamics_->get_mass(0.0);
    state_(14) = 0.0;  // propellant consumed since initialization
    initialize_prescribed_mass_accounting();
    last_history_t_ = -1e9;
    history_.clear();
    has_last_step_start_ = false;
    terminal_finalized_ = false;

    // R3.x — Reset the variable-wind + g-load accumulators so a re-run
    // doesn't inherit peak values from the previous flight.
    // @req SR-AER-WIND-001 SR-CONS-GLOAD-001
    last_wind_n_ = last_wind_e_ = last_wind_d_ = 0.0;
    wind_profile_seen_ = false;
    peak_g_load_ = 0.0;
    peak_g_load_time_ = 0.0;
    g_load_envelope_violated_ = false;
    // Structural-envelope + geofence accumulators reset so a
    // re-run does not inherit peaks / violation flags. @req SR-CONS-ENVELOPE-001
    peak_q_pa_ = 0.0;
    peak_range_m_ = 0.0;
    peak_altitude_m_ = 0.0;
    peak_lateral_m_ = 0.0;
    envelope_violated_ = false;
    envelope_violation_reason_ = 0;
    // J-DIVERGE — output-plausibility / divergence accumulators reset so a
    // re-run does not inherit a previous run's peak / divergence flag.
    peak_lateral_g_ = 0.0;
    divergence_detected_ = false;
    divergence_reason_ = 0;
    // J-R7.72 — re-runs start the airframe short-period diagnostic fresh.
    airframe_short_period_peak_omega_rad_s_ = 0.0;
    airframe_peak_q_dyn_ = 0.0;

    // Seed `last_snap_` so callers querying snapshot() before step() see the
    // initial state instead of zeros (mass, altitude, atmosphere, …).
    last_snap_ = SimSnapshot{};
    last_snap_.t = 0.0;
    last_snap_.pos_ned = pos_ned;
    last_snap_.vel_ned = vel_ned;
    last_snap_.quat = quat;
    last_snap_.omega_body = omega_body;
    last_snap_.mass = state_(13);
    last_snap_.altitude = -pos_ned(2);
    // J-GEO-ECEF slice 1b-B — seed the ECEF view at t=0 (gated ⇒ flat_ned
    // byte-exact). Consistent with the post-step recompute in step().
    if (dynamics_->config().frame_honest_gravity) {
        const auto& earth = dynamics_->earth();
        last_snap_.pos_ecef = earth.ned_to_ecef(pos_ned);
        last_snap_.vel_ecef = earth.C_ecef_to_ned().transpose() * vel_ned;
        update_round_earth_verticals(last_snap_);
    }
    ecef_ground_departed_ =
        last_snap_.has_geodetic_altitude &&
        last_snap_.ground_clearance_m >
            kRoundEarthGroundSurfaceEqualityToleranceM;
    // RC1b (underground-launch fail-loud) — a geodetic ground-stop run whose
    // initial ground clearance is below the surface starts the vehicle buried.
    // The departure latch above inits false for a buried start, so the vehicle
    // would silently climb out of the terrain until the latch first arms; refuse
    // the physically impossible initial condition here instead (Rule #13). This
    // is the native last-line defense: the REST layer surfaces the same burial
    // as an operator-facing warning + HTTP 422 before the sim is ever built.
    if (cfg_.stop_on_ground_impact && last_snap_.has_geodetic_altitude &&
        last_snap_.ground_clearance_m < -kLaunchBelowGroundToleranceM) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "Simulator: launch site is below the terrain at its lat/lon "
            "(initial ground clearance < -1 m); the vehicle would start "
            "underground. Raise the launch altitude to the terrain height "
            "or move the launch site."));
    }
    flat_ground_departed_ =
        !dynamics_->config().frame_honest_gravity &&
        last_snap_.altitude >
            cfg_.ground_altitude_m +
                kRoundEarthGroundSurfaceEqualityToleranceM;
    // J-R7.59 — query the atmosphere at MSL (height above pad + launch site
    // altitude), not at the bare NED height. snap.altitude stays pad-relative
    // (ground-impact + apogee semantics unchanged); only density/temp/sos shift.
    auto atm0 = atmosphere_->get_properties(
        atmosphere_altitude_msl(last_snap_.pos_ned));
    last_snap_.density = atm0.density;
    last_snap_.temperature = atm0.temperature;
    last_snap_.speed_of_sound = atm0.speed_of_sound;
    last_snap_.flight_phase = static_cast<int>(phase_mgr_->phase());
    last_snap_.tuning_version = tuning_version_;

    // J-R7.21.21 — Launch-platform constraint init (Rule #16). When a
    // launcher is attached, hand it the launch-site pose (initial pos + quat)
    // so it can build its rail/tube/canister axis, and reset the release
    // latch + metrics so a re-run starts the constraint phase fresh. No
    // launcher ⇒ ``launcher_released_`` stays true (legacy free-flight path).
    launcher_metrics_ = launchers::LauncherReleaseMetrics{};
    release_integrator_continuation_ =
        launchers::ReleaseIntegratorContinuation{};
    firing_inertial_translation_release_memory_observed_ = false;
    firing_inertial_translation_release_memory_exact_ = false;
    if (launcher_) {
        launcher_->initialize(pos_ned, quat);
        launcher_released_ = false;
    } else {
        launcher_released_ = true;
    }

}

int Simulator::flight_phase() const noexcept {
    return static_cast<int>(phase_mgr_->phase());
}

dynamics::FlightPhaseStatus Simulator::flight_phase_status() const noexcept {
    return phase_mgr_->status();
}

// ===========================================================================
// J-R7.21.21 — Launch-platform constraint attach (Rule #16)
// ===========================================================================
void Simulator::attach_launcher_model(
    std::unique_ptr<launchers::ILauncherModel> launcher) {
    if (!launcher) {
        // Explicit detach.
        launcher_.reset();
        launcher_released_ = true;
        release_integrator_continuation_ =
            launchers::ReleaseIntegratorContinuation{};
        return;
    }
    // ``free_body`` is the degenerate identity archetype — it goes straight
    // to Free with zero perturbation. Attaching it as an active constraint
    // would cost a degenerate tick-0 identity step that breaks the
    // SR-LAUNCH-FREEBODY-001 bit-exact contract with the legacy no-launcher
    // path. Treat it as "no launcher" so free_body runs stay byte-identical
    // to the pre-R7.21 fleet golden trajectories. (String compare, not FP —
    // Rule #27.)
    if (std::string_view(launcher->archetype_id()) == "free_body") {
        launcher_.reset();
        launcher_released_ = true;
        release_integrator_continuation_ =
            launchers::ReleaseIntegratorContinuation{};
        return;
    }
    launcher_ = std::move(launcher);
    // Released latch stays at its default true until ``initialize()`` arms
    // the constraint phase; this keeps a pre-initialize ``step()`` (which
    // should not happen) on the safe free-flight path.
    launcher_released_ = true;
    release_integrator_continuation_ =
        launchers::ReleaseIntegratorContinuation{};
}

// ===========================================================================
// J-PROP.B — Live-engine propulsion ABI
// ===========================================================================
void Simulator::set_propulsion_source(
    std::shared_ptr<dynamics::IPropulsionSource> source) {
    if (!source) {
        // Rule #13 fail-loud: a null source would null-deref in step().
        throw std::invalid_argument(
            "Simulator::set_propulsion_source: source must be non-null.");
    }
    propulsion_ = std::move(source);
    // A source swap changes who owns fuel accounting. Rebase at the current
    // state so a prescribed replacement cannot retroactively consume fuel and
    // a live replacement continues from the mass already on the vehicle.
    rebase_prescribed_mass_accounting(t_);
}

std::optional<Scalar> Simulator::prescribed_propellant_remaining_at(
    Scalar sim_time_s) const {
    JIHAD_ASSERT(std::isfinite(sim_time_s));
    const Scalar motor_time_s =
        std::max(Scalar{0}, sim_time_s - cfg_.drop_delay_s);
    return propulsion_->prescribed_propellant_remaining_kg(motor_time_s);
}

std::optional<Scalar> Simulator::nominal_burnout_sim_time_in_interval(
    Scalar start_sim_time_s, Scalar end_sim_time_s) const {
    JIHAD_ASSERT(std::isfinite(start_sim_time_s));
    JIHAD_ASSERT(std::isfinite(end_sim_time_s));
    JIHAD_ASSERT(!dynamics::event_time_strictly_before(
        end_sim_time_s, start_sim_time_s));

    // The recovered source does not split an outer Gill recurrence at the
    // analytical depletion timestamp.  `m273na_thrust()` changes motor state
    // only on an output boundary, after `M_char()` selected that boundary's
    // mass and inertia.
    if (cfg_.legacy_output_boundary_propulsion) return std::nullopt;

    const Scalar previous_motor_time_s = std::max(
        Scalar{0}, start_sim_time_s - cfg_.drop_delay_s);
    const Scalar current_motor_time_s = std::max(
        Scalar{0}, end_sim_time_s - cfg_.drop_delay_s);
    const auto motor_boundary_s = propulsion_->nominal_depletion_boundary_s(
        previous_motor_time_s, current_motor_time_s);
    if (!motor_boundary_s.has_value()) return std::nullopt;

    const Scalar sim_boundary_s = *motor_boundary_s + cfg_.drop_delay_s;
    JIHAD_ASSERT(std::isfinite(sim_boundary_s));
    JIHAD_ASSERT(
        !dynamics::event_time_strictly_before(
            sim_boundary_s, start_sim_time_s));
    JIHAD_ASSERT(
        dynamics::event_time_at_or_after(end_sim_time_s, sim_boundary_s));
    return sim_boundary_s;
}

void Simulator::initialize_prescribed_mass_accounting() {
    prescribed_mass_accounting_active_ = false;
    prescribed_vehicle_mass_reference_kg_ = state_(13);
    prescribed_propellant_reference_kg_ = Scalar{0};
    prescribed_consumed_reference_kg_ = state_(14);
    legacy_depletion_boundary_observed_ = false;
    legacy_burnout_clamp_pending_ = false;

    const auto remaining = prescribed_propellant_remaining_at(t_);
    if (!remaining.has_value()) return;
    JIHAD_ASSERT(std::isfinite(*remaining));
    JIHAD_ASSERT(*remaining >= Scalar{0});
    JIHAD_ASSERT(std::isfinite(state_(13)));
    JIHAD_ASSERT(state_(13) > Scalar{0});
    prescribed_propellant_reference_kg_ = *remaining;
    if (cfg_.legacy_output_boundary_propulsion) return;
    prescribed_mass_accounting_active_ = true;
}

void Simulator::reconcile_prescribed_mass_accounting(Scalar sim_time_s) {
    if (!prescribed_mass_accounting_active_) return;
    const auto remaining = prescribed_propellant_remaining_at(sim_time_s);
    if (!remaining.has_value()) {
        // A runtime fault or mass-flow modifier has invalidated the authored
        // table. The current step's derivative already integrated its actual
        // mdot; never switch this run back to wall-time accounting later.
        prescribed_mass_accounting_active_ = false;
        return;
    }
    JIHAD_ASSERT(std::isfinite(*remaining));
    JIHAD_ASSERT(*remaining >= Scalar{0});
    Scalar consumed_since_reference_kg =
        prescribed_propellant_reference_kg_ - *remaining;
    const Scalar monotonic_tolerance_kg =
        Scalar{1e-12} *
        std::max(Scalar{1}, prescribed_propellant_reference_kg_);
    JIHAD_ASSERT(consumed_since_reference_kg >= -monotonic_tolerance_kg);
    if (consumed_since_reference_kg < Scalar{0}) {
        consumed_since_reference_kg = Scalar{0};
    }

    const Scalar exact_vehicle_mass_kg =
        prescribed_vehicle_mass_reference_kg_ -
        consumed_since_reference_kg;
    const Scalar exact_consumed_kg =
        prescribed_consumed_reference_kg_ +
        consumed_since_reference_kg;
    JIHAD_ASSERT(std::isfinite(exact_vehicle_mass_kg));
    JIHAD_ASSERT(exact_vehicle_mass_kg > Scalar{0});
    JIHAD_ASSERT(std::isfinite(exact_consumed_kg));
    JIHAD_ASSERT(exact_consumed_kg >= Scalar{0});
    state_(13) = exact_vehicle_mass_kg;
    state_(14) = exact_consumed_kg;
}

void Simulator::rebase_prescribed_mass_accounting(Scalar sim_time_s) {
    prescribed_mass_accounting_active_ = false;
    prescribed_vehicle_mass_reference_kg_ = state_(13);
    prescribed_propellant_reference_kg_ = Scalar{0};
    prescribed_consumed_reference_kg_ = state_(14);
    legacy_depletion_boundary_observed_ = false;
    legacy_burnout_clamp_pending_ = false;
    // set_propulsion_source() is also valid before initialize(), when the
    // zero-filled state has no physical mass to anchor yet. initialize() will
    // establish the prescribed reference after assigning the wet mass.
    if (!std::isfinite(state_(13)) || state_(13) <= Scalar{0}) return;
    const auto remaining = prescribed_propellant_remaining_at(sim_time_s);
    if (!remaining.has_value()) return;
    JIHAD_ASSERT(std::isfinite(*remaining));
    JIHAD_ASSERT(*remaining >= Scalar{0});
    JIHAD_ASSERT(std::isfinite(state_(13)));
    JIHAD_ASSERT(state_(13) > Scalar{0});
    prescribed_propellant_reference_kg_ = *remaining;
    if (cfg_.legacy_output_boundary_propulsion) return;
    prescribed_mass_accounting_active_ = true;
}

void Simulator::reconcile_legacy_output_boundary_mass() {
    if (!cfg_.legacy_output_boundary_propulsion ||
        !legacy_burnout_clamp_pending_) {
        return;
    }

    const Scalar dry_vehicle_mass_kg =
        prescribed_vehicle_mass_reference_kg_ -
        prescribed_propellant_reference_kg_;
    const Scalar fully_consumed_kg =
        prescribed_consumed_reference_kg_ +
        prescribed_propellant_reference_kg_;
    JIHAD_ASSERT(std::isfinite(dry_vehicle_mass_kg));
    JIHAD_ASSERT(dry_vehicle_mass_kg > Scalar{0});
    JIHAD_ASSERT(std::isfinite(fully_consumed_kg));
    JIHAD_ASSERT(fully_consumed_kg >= Scalar{0});
    state_(13) = dry_vehicle_mass_kg;
    state_(14) = fully_consumed_kg;
    legacy_burnout_clamp_pending_ = false;
    legacy_depletion_boundary_observed_ = false;
}

void Simulator::set_throttle(Scalar throttle_0_1) noexcept {
    // Rule #12: filter NaN/Inf — hold the previous command rather than poison
    // the engine. Clamping to [0,1] is left to the engine (idle floor lives in
    // its spec); 0 ⇒ off, >0 ⇒ run.
    if (std::isfinite(throttle_0_1)) {
        throttle_ = throttle_0_1;
    }
}

// ===========================================================================
// Live tuning overlay (R3.14 / SR-PARAM-009)
// ===========================================================================
ReloadResult Simulator::reload_parameters(
    const std::map<std::string, double>& tuning,
    std::uint64_t version) {
    ReloadResult result{};
    for (auto const& [id, value] : tuning) {
        // NaN/Inf get filtered — the Python wrapper already validates,
        // but C++ stays defensive against direct callers.
        if (!std::isfinite(value)) {
            ++result.skipped;
            continue;
        }
        tuning_overlay_[id] = value;
        ++result.applied;
    }
    if (version != 0) {
        tuning_version_ = version;
    } else {
        // Bump monotonically so consumers can still tell snapshots apart
        // when no caller-supplied version is available.
        tuning_version_ += 1;
    }
    last_snap_.tuning_version = tuning_version_;
    result.tuning_version = tuning_version_;
    return result;
}

double Simulator::get_tuning(const std::string& id, double fallback) const {
    auto it = tuning_overlay_.find(id);
    return it == tuning_overlay_.end() ? fallback : it->second;
}

// ===========================================================================
// Quaternion normalization
// ===========================================================================
void Simulator::normalize_quaternion() {
    Vector4 q = state_.segment<4>(6);
    const Scalar n = q.norm();
    if (n > 1e-9) {
        state_.segment<4>(6) = q / n;
    }
}

Scalar Simulator::atmosphere_altitude_msl(const Vector3& pos_ned) const {
    if (!pos_ned.allFinite()) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "Simulator: atmosphere altitude requires finite position"));
    }
    if (!dynamics_->config().frame_honest_gravity) {
        return -pos_ned(2) + cfg_.launch_altitude_m;
    }
    // The Earth-profile selection is the SSOT for the atmosphere altitude
    // bridge as well as gravity. FiringFrameJ2 therefore always flies the
    // recovered source-deck NED_function conversion; WGS-84 J2 always flies
    // the canonical NED→ECEF→LLA conversion. The heading is only a coordinate-
    // basis override and defaults deterministically to north for native callers.
    if (dynamics_->config().gravity_model ==
        dynamics::GravityModel::FiringFrameJ2) {
        const Scalar firing_heading_rad =
            has_recovered_firing_frame_atmosphere_heading_override_
                ? recovered_firing_frame_atmosphere_heading_rad_
                : Scalar{0};
        const Scalar recovered_altitude_hae_m =
            dynamics_->earth().recovered_firing_frame_geodetic_altitude_m(
                pos_ned, firing_heading_rad);
        const Scalar altitude_msl_m =
            recovered_altitude_hae_m - origin_geoid_offset_m_;
        if (!std::isfinite(altitude_msl_m)) {
            JIHAD_THROW_OR_TRAP(std::runtime_error(
                "Simulator: recovered firing-frame atmosphere HAE-to-MSL "
                "conversion became non-finite"));
        }
        return altitude_msl_m;
    }
    const auto lla = math::ecef_to_lla(
        dynamics_->earth().ned_to_ecef(pos_ned));
    const Scalar altitude_msl_m = lla.alt_m - origin_geoid_offset_m_;
    if (!std::isfinite(altitude_msl_m)) {
        JIHAD_THROW_OR_TRAP(std::runtime_error(
            "Simulator: ECEF atmosphere HAE-to-MSL conversion became non-finite"));
    }
    return altitude_msl_m;
}

// ===========================================================================
// Derivative computation (used by RK4)
// ===========================================================================
StateVector Simulator::compute_derivative(
    const StateVector& s, Scalar t, const std::array<Scalar, 4>& fin_cmd,
    SimSnapshot* out_snap, bool allow_side_effects,
    std::optional<Scalar> propulsion_eval_sim_time_s) {
    const bool side_effects_enabled =
        allow_side_effects && out_snap != nullptr;
    const Vector3 pos = s.segment<3>(0);
    const Vector3 vel = s.segment<3>(3);
    const Vector4 quat = s.segment<4>(6);
    const Vector3 omega = s.segment<3>(10);
    Scalar mass = s(13);

    // ----- Atmosphere @ current altitude --------------------------------
    const Scalar altitude = -pos(2);  // NED: down positive ⇒ alt = −z (pad-rel)
    // Flat mode retains MSL=pad height+launch MSL. ECEF mode derives current
    // HAE from WGS-84 and converts with the declared constant origin geoid
    // separation; launch-tangent curvature can no longer shift density by km.
    auto atm = atmosphere_->get_properties(atmosphere_altitude_msl(pos));

    // Effective wind-relative velocity for aero. Two baseline sources:
    //
    //   1. ``atm.wind_ned``  — altitude-interpolated wind from the
    //      atmosphere table (R3.x — Variable wind profile). Zero when
    //      the atmosphere was constructed without ``wind_table_enabled``
    //      or ``wind_override_enabled``, so the legacy path is bit-exact.
    //   2. ``cfg_.wind_ned`` — constant operator override added on top of
    //      the profile for scenarios that need a steady wind without
    //      authoring a full table.
    //
    // @req SR-AER-WIND-001
    // J-FAULT.10.WIRE-WIND-GUST (2026-06-08) — I.1 wind_gust fault wire.
    // Query the EnvironmentFaultManager for the NED wind perturbation
    // active at this tick + add to the relative-wind delta. Zero when
    // no manager attached OR no wind_gust armed OR (t < t_start_s) /
    // (t > t_start_s + duration_s) → bit-exact pre-J-FAULT-WIRE
    // baseline (Rule #20). The manager's accessor returns true if a
    // window is active AND writes the NED delta into the out param;
    // false ⇒ the local fault_wind_perturbation stays zero ⇒ v_air
    // sees the same baseline terms (atm + cfg) as before.
    Vector3 fault_wind_perturbation = Vector3::Zero();
    if (environment_fault_manager_) {
        (void)environment_fault_manager_->wind_perturbation_ned(
            t, fault_wind_perturbation);
    }

    const Vector3 v_air =
        vel - atm.wind_ned - cfg_.wind_ned - fault_wind_perturbation;
    // Stamp variable-wind accumulators on the canonical (k1) tick.
    // Snapshot emission and side effects are deliberately separate:
    // Simulator::step() also asks for a pure endpoint snapshot after
    // integration so GNC never consumes beginning-of-step forces with
    // end-of-step kinematics.
    if (side_effects_enabled) {
        const Vector3 wt =
            atm.wind_ned + cfg_.wind_ned + fault_wind_perturbation;
        last_wind_n_ = wt(0);
        last_wind_e_ = wt(1);
        last_wind_d_ = wt(2);
        if (atm.wind_ned.norm() > 1e-9 ||
            fault_wind_perturbation.norm() > 1e-9) {
            wind_profile_seen_ = true;
        }
    }
    const Scalar v_air_mag = v_air.norm();
    const Scalar mach = (atm.speed_of_sound > 0.0)
                            ? v_air_mag / atm.speed_of_sound
                            : 0.0;
    // J-FAULT.10.WIRE-THERMAL-LAYER (2026-06-08) — I.2 thermal_layer
    // fault wire. Query the EnvironmentFaultManager for the density
    // multiplier active at this altitude + tick + scale the
    // atmosphere density that feeds q_dyn (the only downstream
    // consumer of atm.density inside compute_derivative). Default
    // multiplier when no fault armed: 1.0 ⇒ bit-exact (Rule #20).
    // The manager defensively clamps the multiplier to [0.1, 10.0]
    // so we never see a zero or negative density at q_dyn. We do NOT
    // also scale atm.temperature or atm.speed_of_sound here: thermal
    // gradient effects on Mach are second-order vs the q_dyn scaling
    // (the ρ multiplier captures the dominant aero force change),
    // and a follow-up MOCK_DEBT entry tracks the temperature wire.
    Scalar fault_density_mult = Scalar{1.0};
    if (environment_fault_manager_) {
        fault_density_mult =
            environment_fault_manager_->density_multiplier(t, altitude);
    }
    const Scalar effective_density = atm.density * fault_density_mult;
    const Scalar q_dyn = 0.5 * effective_density * v_air_mag * v_air_mag;

    // J-FAULT.3.4 — refresh the PogoModel's cached time BEFORE the
    // propulsion query so the multiplier applied to thrust_res.thrust
    // below is evaluated at the current tick (not the previous tick's
    // cached time — that was the J-FAULT.3.4 founding bug fixed here).
    // We use the canonical `t_` member (NOT the per-stage RK4 `t`
    // parameter) so the multiplier is identical across all four RK4
    // sub-stages — zero-order hold, mirror of how actuator + spin
    // state are treated. Update only on k1 (out_snap != nullptr) so
    // the cached time matches the actuator/fin_loss/engine-fault
    // update cadence; the multiplier read at lines below then returns
    // the same value across k2/k3/k4 reads. Cheap conditional when
    // no Pogo event armed (Rule #20 byte-exact baseline).
    if (side_effects_enabled && pogo_) {
        pogo_->update(t_);
    }
    // J-FAULT.3.0 + J-FAULT.3.1 + J-FAULT.3.5 — step the engine fault
    // manager BEFORE `propulsion_->evaluate(prop_in)` below. CRITICAL
    // ORDERING:
    //
    //   * Pattern A (flameout C.1): the injector calls
    //     `engine.set_burn_terminator_s(t)` from `apply()`; the
    //     subsequent `evaluate()` will return zero thrust once the
    //     motor clock crosses the terminator. If step() ran AFTER
    //     evaluate(), the override would only take effect on the
    //     NEXT tick — a 1-tick latency that's observable in tests.
    //
    //   * Pattern B (combustion_instability C.7): the injector
    //     accumulates a multiplier into `thrust_multiplier_` via
    //     `apply_modulation()`. The thrust path reads
    //     `thrust_modulation_multiplier()` immediately after
    //     `evaluate()` and applies it. step() MUST run before that
    //     read so the multiplier reflects the current tick.
    //
    // Updated on canonical k1 only (out_snap != nullptr) so the
    // engine state mutation + accumulator reset is identical across
    // k2/k3/k4 — zero-order hold, mirror of the actuator + spin + pogo
    // pattern. Cheap conditional when no engine fault is armed (Rule
    // #20 byte-exact baseline preserved).
    if (side_effects_enabled && engine_fault_manager_) {
        engine_fault_manager_->step(t_);
    }

    // ── J-FAULT.9 (Phase 9, 2026-06-07) — FCS fault pre-tick dispatch
    //
    // Mirror of the engine_fault_manager pre-tick step. Updated on
    // canonical k1 only (out_snap != nullptr) so the discrete events
    // (H.1 watchdog reset + H.3 stack kill) fire ONCE per tick, not
    // 4× across RK4 stages.
    //
    // The manager returns a PreTickActions POD telling us:
    //   * should_reset_state — H.1 watchdog_timeout fired ⇒ arm the
    //     recovery window. The recovery itself is implemented below
    //     (autopilot output held at zero for `watchdog_recovery_s`).
    //   * killed_subsystem — H.3 stack_overflow fired ⇒ start the
    //     freeze window for the named subsystem (consumed in the
    //     Simulator's downstream callsites that read the
    //     `fcs_stack_killed_subsystem_` member).
    //
    // Cheap conditional when no FCS fault is armed (Rule #20 byte-
    // exact baseline preserved — fcs_fault_manager_ is null).
    // ── J-FAULT.7 (Phase 7, 2026-06-07) — Communications fault per-tick
    //
    // Step the comms manager once per canonical tick (k1 only, mirror
    // of the engine + FCS pattern) so the UART RNG draw + window
    // updates fire exactly ONCE per dt, not 4× across RK4 stages.
    // The manager's `step(t)` updates internal counters + caches the
    // window-membership flags that the wider-sweep callsite wiring
    // will consume via the manager's accessors (is_can_bus_down /
    // is_telemetry_down / is_gps_jammed / gps_position_offset_ned).
    // Bit-exact baseline (Rule #20): manager null ⇒ no overhead.
    if (side_effects_enabled && comms_fault_manager_) {
        comms_fault_manager_->step(t_);
    }

    // ── J-FAULT.8 (Phase 8, 2026-06-07) — Power fault per-tick
    //
    // Step the power manager once per canonical tick. The manager
    // chains G.1 sag → G.2 brownout force → G.3 surge spike onto the
    // nominal bus voltage; the cumulative bus_voltage_V() is the
    // observable surface for the wider-sweep SimInaSource HAL wire
    // (MOCK_DEBT::power-fault-fcs-brownout-wire-pending). Bit-exact
    // baseline (Rule #20): manager null ⇒ no overhead.
    if (side_effects_enabled && power_fault_manager_) {
        power_fault_manager_->step(t_);
    }

    // ── J-FAULT.10 (Phase 10, 2026-06-07) — Environment fault per-tick
    //
    // Step the environment manager once per canonical tick. The manager
    // updates internal state for the 4 environment injectors (I.1
    // wind_gust + I.2 thermal_layer + I.3 emi_interference + I.4
    // solar_flare); the observable surface is the manager's 4 query
    // accessors (wind_perturbation_ned + density_multiplier +
    // is_sensor_jammed + solar_severity) that the wider-sweep aero +
    // atmo + sensor noise consumers will read (MOCK_DEBT::env-fault-*
    // entries — 6 entries). Bit-exact baseline (Rule #20): manager
    // null ⇒ no overhead.
    if (side_effects_enabled && environment_fault_manager_) {
        environment_fault_manager_->step(t_);
    }

    if (side_effects_enabled && fcs_fault_manager_) {
        const auto actions = fcs_fault_manager_->step_pre_tick(t_);
        if (actions.should_reset_state) {
            // Arm the recovery window — autopilot output will be
            // forced to zero for `recovery_s` (see below in the
            // control-application path).
            fcs_watchdog_recovery_remaining_s_ = actions.watchdog_recovery_s;
        }
        if (actions.killed_subsystem != '_') {
            fcs_stack_killed_subsystem_ = actions.killed_subsystem;
            fcs_stack_recovery_remaining_ticks_ = actions.stack_recovery_ticks;
        }
        // Decrement watchdog recovery countdown each tick. Once it
        // reaches 0 the autopilot resumes normal operation. dt is
        // approximated as cfg_.dt here — the wcet_violation injector
        // can perturb the EKF dt downstream but the recovery clock
        // uses the nominal scheduler dt (a real watchdog recovery
        // measures wall-clock, not the wcet-stretched simulation dt).
        if (fcs_watchdog_recovery_remaining_s_ > 0.0) {
            fcs_watchdog_recovery_remaining_s_ -= cfg_.dt;
            if (fcs_watchdog_recovery_remaining_s_ < 0.0) {
                fcs_watchdog_recovery_remaining_s_ = 0.0;
            }
        }
        if (fcs_stack_recovery_remaining_ticks_ > 0) {
            fcs_stack_recovery_remaining_ticks_--;
            if (fcs_stack_recovery_remaining_ticks_ == 0) {
                fcs_stack_killed_subsystem_ = '_';
            }
        }
    }

    // ----- Propulsion ----------------------------------------------------
    // J-AIR.4.1 (G5) — air-drop free-fall before ignition: the motor stays off
    // for the first ``drop_delay_s`` (the weapon falls clear of the carrier),
    // then ignites with the thrust curve shifted by that delay. 0.0 ⇒ immediate
    // ignition (bit-exact legacy). The motor reads OFF during the free-fall so
    // the aero motor_on gate + telemetry are honest.
    const Scalar propulsion_sim_time_s =
        propulsion_eval_sim_time_s.value_or(t);
    JIHAD_ASSERT(std::isfinite(propulsion_sim_time_s));
    Scalar t_motor = propulsion_sim_time_s - cfg_.drop_delay_s;
    bool legacy_raw_clock_motor_off = false;
    if (cfg_.legacy_output_boundary_propulsion && t_motor >= Scalar{0}) {
        const Scalar raw_motor_time_s = t_motor;
        const Scalar previous_motor_time_s =
            std::max(Scalar{0}, t_motor - cfg_.dt);
        const auto depletion_boundary_s =
            propulsion_->nominal_depletion_boundary_s(
                previous_motor_time_s, t_motor);
        if (depletion_boundary_s.has_value()) {
            const Scalar boundary_s = *depletion_boundary_s;
            // The recovered source compares its repeatedly accumulated
            // binary64 clock directly with the authored decimal endpoint:
            //
            //   if (t <= t_burn) powered; else motor_off
            //
            // Preserve that raw comparison.  In the Raj run the nominal
            // 23.55 s boundary is observed as 23.550000000000882, so it is
            // already motor-off.  Collapsing that value with an ULP-near
            // predicate fabricates one extra powered Gill output phase.
            // Exact equality still belongs to the powered side; move only
            // that representational case left of PropulsionModel's generic
            // tolerance-aware dry boundary.
            legacy_raw_clock_motor_off = raw_motor_time_s > boundary_s;
            if (raw_motor_time_s <= boundary_s &&
                !dynamics::event_time_strictly_before(
                    raw_motor_time_s, boundary_s)) {
                t_motor = dynamics::event_time_left_limit_s(boundary_s);
            }
            if (side_effects_enabled && raw_motor_time_s >= boundary_s) {
                legacy_depletion_boundary_observed_ = true;
            }
        }
    }
    const bool in_drop_freefall =
        (cfg_.drop_delay_s > Scalar{0} && t_motor < Scalar{0});
    // J-PROP.B — unified propulsion source. evaluate() is pure (called every
    // RK4 stage); for a static PropulsionModel curve it forwards to
    // get_thrust(in.t_s, in.ambient_pressure_Pa) ⇒ bit-exact legacy (Rule #20,
    // verified by tools/propulsion_abi_probe.py --check). A live engine
    // (AirBreathingDeckEngine turbofan/turbojet) reads throttle_ + air state.
    // During the air-drop free-fall the commanded throttle is forced to 0 so a
    // live engine produces no thrust + burns no fuel (the curve ignores it, so
    // the explicit zeroing below still keeps the curve path byte-identical).
    dynamics::PropulsionInputs prop_in;
    prop_in.t_s = std::max(Scalar{0}, t_motor);
    prop_in.dt_s = cfg_.dt;
    prop_in.throttle_0_1 = in_drop_freefall ? Scalar{0} : throttle_;
    prop_in.ambient_pressure_Pa = atm.pressure;
    prop_in.ambient_temperature_K = atm.temperature;
    prop_in.density_kg_m3 = atm.density;
    prop_in.mach = mach;
    prop_in.altitude_m = altitude;
    auto thrust_res = propulsion_->evaluate(prop_in);
    if (legacy_raw_clock_motor_off) {
        // The generic curve evaluator deliberately collapses ULP-near event
        // clocks.  The recovered output-boundary mode instead owns a direct
        // raw-clock comparison, so a representational overshoot must not
        // inherit the endpoint thrust through that generic tolerance.
        thrust_res.thrust = Scalar{0};
        thrust_res.thrust_base = Scalar{0};
        thrust_res.thrust_pressure_gain = Scalar{0};
        thrust_res.mass_flow = Scalar{0};
        thrust_res.specific_impulse = Scalar{0};
        thrust_res.motor_on = false;
    }
    // Multi-stage propulsion is currently represented by one wall-clock
    // source assembled from the authored stage curves.  That source can
    // still contain the previous motor's tail-off immediately after a cold
    // separation.  The mass model, however, is the authoritative owner of
    // which flight configuration survived the event.  An unpowered active
    // configuration (coast / passive warhead) must therefore hard-gate both
    // thrust and propellant flow.  Without this gate the detached booster's
    // tail was applied to the warhead for one or more ticks and the warhead
    // mass fell below its authored post-separation mass.
    //
    // Powered upper stages are deliberately not gated: their contribution is
    // already scheduled in the merged source, including authored hot-stage
    // overlap.  Single-stage callers are unchanged because their only stage
    // has a motor.
    // @req SR-DSN-MULTISTAGE-PROPULSION-001 Rule #15 Rule #108
    const bool active_configuration_is_unpowered =
        mass_model_ &&
        !mass_model_->stage(mass_model_->current_stage_idx()).config().has_motor;
    if (in_drop_freefall || active_configuration_is_unpowered) {
        thrust_res.thrust = 0.0;
        thrust_res.mass_flow = 0.0;
        thrust_res.motor_on = false;
        if (active_configuration_is_unpowered && side_effects_enabled) {
            // The merged wall-clock curve no longer describes the surviving
            // passive configuration. Freeze its post-separation mass instead
            // of letting the detached booster's analytical tail keep burning.
            prescribed_mass_accounting_active_ = false;
        }
    }
    if (side_effects_enabled &&
        cfg_.legacy_output_boundary_propulsion &&
        legacy_depletion_boundary_observed_ &&
        !thrust_res.motor_on) {
        legacy_burnout_clamp_pending_ = true;
    }
    // J-FAULT.3.4 — Pogo longitudinal oscillation modulates the
    // thrust scalar by `(1 + A · damping · sin(2π·f·t'))`. The
    // model's `thrust_multiplier()` returns that ABSOLUTE factor:
    // 1.0 when no event is armed / before onset, and the damped
    // oscillatory factor after onset.  Consume it directly; treating
    // it as a delta and adding another 1.0 doubles thrust merely by
    // attaching an inert Pogo schedule (Rule #20 identity contract).
    // We DO NOT modulate the mass_flow here because the Pogo
    // feedback loop modulates the chamber pressure (and therefore
    // the thrust), but the propellant mass consumption averages
    // out over the cycle to the curve's nominal rate. Modulating
    // mass_flow on the per-tick scalar would double-count the
    // perturbation in the propellant integration path.
    //
    // The model's cached time was already refreshed by the
    // `pogo_->update(t_)` call earlier in compute_derivative's
    // canonical (out_snap != null) branch, so this read returns
    // the multiplier evaluated at the current sim time across
    // every RK4 sub-stage (zero-order hold — mirror of how the
    // actuator + spin state are treated across k2/k3/k4).
    if (pogo_) {
        const Scalar pogo_mult = pogo_->thrust_multiplier();
        thrust_res.thrust *= pogo_mult;
    }
    // J-FAULT.3.5 — Engine fault manager (combustion instability today;
    // future Phase 3 sub-sessions extend it with flameout, thrust
    // anomaly, nozzle burn-through). The manager's per-tick `step()`
    // was called at the top of `step()` BELOW (mirroring the actuator
    // fault manager pattern); here we read the cumulative multiplier
    // and apply it multiplicatively. Same rationale as Pogo: do NOT
    // modulate mass_flow (propellant integration averages out the
    // perturbation; modulating it here would double-count). When no
    // manager attached ⇒ multiplier is 0.0 in the no-fault baseline
    // ⇒ multiplicand is 1.0 ⇒ bit-exact pre-J-FAULT.3.5 thrust path.
    if (engine_fault_manager_) {
        const Scalar engine_fault_mult =
            engine_fault_manager_->thrust_modulation_multiplier();
        thrust_res.thrust *= (Scalar{1} + engine_fault_mult);
    }
    // Advance live-engine state (fuel burn) ONCE per tick, on the canonical k1
    // stage (out_snap != null), held across k2/k3/k4 — same zero-order-hold the
    // actuator + spin state use. Stateless curve sources make this a no-op.
    if (side_effects_enabled) {
        propulsion_->advance(prop_in);
    }

    // A static time-indexed curve owns an analytical cumulative fuel history.
    // Use that exact mass at every RK/Euler sub-stage, not the independently
    // integrated state slot. If a live modifier invalidates the schedule, the
    // canonical k1 call permanently returns this run to dynamic integration.
    bool uses_prescribed_mass = false;
    if (prescribed_mass_accounting_active_) {
        const auto remaining = prescribed_propellant_remaining_at(
            propulsion_sim_time_s);
        if (!remaining.has_value()) {
            if (side_effects_enabled) {
                prescribed_mass_accounting_active_ = false;
            }
        } else {
            JIHAD_ASSERT(std::isfinite(*remaining));
            JIHAD_ASSERT(*remaining >= Scalar{0});
            Scalar consumed_since_reference_kg =
                prescribed_propellant_reference_kg_ - *remaining;
            const Scalar monotonic_tolerance_kg =
                Scalar{1e-12} *
                std::max(Scalar{1}, prescribed_propellant_reference_kg_);
            JIHAD_ASSERT(
                consumed_since_reference_kg >= -monotonic_tolerance_kg);
            if (consumed_since_reference_kg < Scalar{0}) {
                consumed_since_reference_kg = Scalar{0};
            }
            mass = prescribed_vehicle_mass_reference_kg_ -
                   consumed_since_reference_kg;
            JIHAD_ASSERT(std::isfinite(mass));
            JIHAD_ASSERT(mass > Scalar{0});
            uses_prescribed_mass = true;
        }
    }

    // ----- Actuator (commanded → actual fin angles) ---------------------
    // Note: only the side-effecting k1 boundary may advance actuator state.
    // Pure endpoint snapshots pass out_snap!=nullptr but
    // allow_side_effects=false, so they read the already-realized actuator
    // state without moving it a second time.
    Vector4 fin_actual_v;
    // Fin state consumed by the aerodynamic boundary evaluation.  Generic
    // actuator modes publish their newly advanced state immediately.  Raj's
    // recovered Gill/output ordering is different:
    //
    //   om273na(): M_aero(y[30..33]) -> Outputs()/FIFO shift
    //   drkg4():   advance y[30..33] through the four Gill stages
    //
    // Therefore the boundary force uses the pre-integration fin state while
    // the endpoint telemetry exposes the post-integration state.  Keeping the
    // two values separate prevents the modern external actuator object from
    // moving control authority one outer step earlier than the source deck.
    // Only the explicit typed legacy integration mode enters this branch;
    // every generic/primary controller retains the existing immediate-output
    // semantics.
    Vector4 fin_aero_boundary_v;
    if (side_effects_enabled) {
        // J-FAULT.2.1 — apply actuator faults (servo_stuck today; future
        // servo_runaway / servo_rate_limited / tvc_stuck) BEFORE the
        // update() call so the fault's effect (e.g. jam_fin) takes hold
        // before the rate-limit + saturation pipeline runs. The manager's
        // step() is a cheap no-op when no fault is configured or every
        // configured fault is still pre-`t_start_s` (Rule #20 — no-fault
        // path stays byte-identical).
        if (actuator_fault_manager_) {
            actuator_fault_manager_->step(t_);
        }
        // J-FAULT.2.3 — promote scheduled fin-loss events into the
        // lost_mask BEFORE aero / mass compute so the permanent
        // physics effect (CN_α multiplier + CG offset) takes hold on
        // the same tick that crosses `t_loss_s`. Null model (no
        // operator-armed event) ⇒ this branch is a cheap conditional
        // check ⇒ bit-exact pre-J-FAULT.2.3 baseline (Rule #20).
        if (fin_loss_) {
            fin_loss_->update(t_);
        }
        // J-FAULT.3.4 — note: Pogo's `pogo_->update(t_)` AND the engine
        // fault manager's `step(t_)` (J-FAULT.3.0/3.1/3.5) were both
        // called BEFORE the propulsion eval near the top of
        // compute_derivative (so the multiplier read on every RK4
        // sub-stage uses the current tick's cached time, not the
        // previous tick's stale value, AND so flameout's direct engine
        // mutation takes effect on the same tick that crosses
        // t_start_s). Those early-update paths intentionally fire only
        // on k1 (out_snap != nullptr) so every sub-stage thrust read
        // returns the same multiplier — zero-order hold, mirror of
        // the actuator + spin state.
        // J-R8.VARIABLE-FIN — build cmd_vec with the actuator's actual
        // n_actuators count. For n_actuators=3 (Y-tail), only 3 elements
        // are sent; the 4th fin_cmd element is ignored. For n_actuators=4
        // (default / 6-fin / 8-fin), this is bit-exact with the legacy path.
        const int n_act = actuator_->n_actuators();
        std::vector<Scalar> cmd_vec(n_act);
        for (int i = 0; i < n_act; ++i) cmd_vec[i] = fin_cmd[i];
        // A second-order actuator may author a distinct terminal FIFO tap
        // (Raj BL5T1 uses 3 normally and 5 in terminal). A direct-fin law can
        // own an independent phase machine, so its typed command mode wins
        // while that authority is active. Separated controllers and direct
        // Simulator callers retain the generic FlightPhaseManager source.
        last_actuator_terminal_mode_ =
            direct_fin_actuator_terminal_mode_.value_or(
                phase_mgr_->phase() == dynamics::FlightPhase::Terminal);
        bool legacy_gill_output_phase = false;
        if (auto* second_order =
                dynamic_cast<dynamics::SecondOrderActuatorModel*>(
                    actuator_.get())) {
            second_order->set_terminal_mode(last_actuator_terminal_mode_);
            legacy_gill_output_phase =
                second_order->integration_mode() ==
                dynamics::SecondOrderIntegrationMode::
                    LegacyGillOutputPhaseFifo;
        }
        if (legacy_gill_output_phase) {
            const auto& current = actuator_->delta_current();
            fin_aero_boundary_v << current[0], current[1], current[2],
                (static_cast<int>(current.size()) >= 4 ? current[3]
                                                       : Scalar{0});
        }
        auto fins_out = actuator_->update(cmd_vec, cfg_.dt);
        fin_actual_v << fins_out[0], fins_out[1], fins_out[2],
            (n_act >= 4 ? fins_out[3] : Scalar{0});
        if (!legacy_gill_output_phase) {
            fin_aero_boundary_v = fin_actual_v;
        }
    } else {
        const auto& cur = actuator_->delta_current();
        fin_actual_v << cur[0], cur[1], cur[2],
            (static_cast<int>(cur.size()) >= 4 ? cur[3] : Scalar{0});
        fin_aero_boundary_v = fin_actual_v;
    }
    std::array<Scalar, 4> fin_aero_boundary{
        fin_aero_boundary_v(0), fin_aero_boundary_v(1),
        fin_aero_boundary_v(2), fin_aero_boundary_v(3)};

    // ----- Aerodynamics --------------------------------------------------
    // J-FAULT.10.WIRE-THERMAL-LAYER (2026-06-08) — pass the EFFECTIVE
    // density (after the optional I.2 thermal_layer multiplier) to the
    // aero model so skin friction + density-dependent secondary terms
    // also reflect the perturbation, not just q_dyn. Bit-exact when
    // no manager attached: effective_density == atm.density (Rule
    // #20).
    //
    // J-MASS-REACH (2026-06-22) + J-MASS-MIGRATION (2026-06-27) — pass the
    // live CG longitudinal position so the static-margin moment transfer
    // (``ΔCM = −CN·Δx_cg/D_body``) fires in the aero compute_state hot path.
    //
    // History:
    //   * J-MASS-REACH (B1, 2026-06-22) closed the Rule #99 silent-backdoor
    //     gap by wiring ``cg_position`` + ``moment_reference_point`` so an
    //     operator-authored CG override actually shifts the trajectory.
    //     However B1 used the STATIC design CG (``xcg_full``) to preserve
    //     bit-exact nominal runs, deferring the time-varying migration
    //     moment to B2 (``cg-migration-moment-fidelity-deferred``).
    //   * J-MASS-MIGRATION (B2, 2026-06-27) closes that deferral: the live
    //     CG now migrates during propellant burn (``xcg_full → xcg_empty``)
    //     via the mass-driven CG lookup. This is a physics-
    //     fidelity uplift. Empirically the migration moment's effect on
    //     apogee is small for the benign reference scenarios (Qabthah1
    //     three-loop 80° ballistic: Δapogee ≈ 5 μm — well inside the
    //     Rule #20 1e-3 tolerance), so all 11 fleet goldens + 4 closed-
    //     loop goldens + LAUNCHER_PARITY_ENVELOPES + CONTROLLER_CONVERGENCE
    //     _TOLERANCES stayed green WITHOUT re-baselining. Longer-burn
    //     high-propellant-fraction designs see larger deltas at higher
    //     launch pitches, but the existing envelope bands absorb them.
    //     The closed-loop goldens remain bit-exact because they call
    //     ``compute_derivative`` with no ``mass_model_`` attached (the
    //     ``if (mass_model_)`` gate below passes ``std::nullopt``).
    //
    // Why this is the textbook-correct behaviour:
    //   * The aero ``CM_total += -CN_total * delta_x_over_diameter`` transfer at
    //     aerodynamics.cpp:781 IS the static-margin moment about the
    //     reference point. The reference point is ``xcg_full`` (the
    //     authoring CG, frozen at design time). The live CG
    //     the mass-driven CG lookup migrates as propellant burns, so
    //     ``delta_x = live_cg - xcg_full`` is the physical
    //     CG-travel distance — exactly the quantity the static-margin
    //     correction is meant to capture.
    //   * Pre-B2: ``delta_x = 0`` for the whole burn (because cg_position
    //     was hard-coded to xcg_full). This was equivalent to assuming
    //     propellant burns uniformly from a station that doesn't shift
    //     the CG — physically wrong for any real grain geometry.
    //   * Post-B2: ``delta_x`` tracks the actual burn-induced CG travel.
    //     The sign convention (documented in test_aero_cg_moment_transfer.cpp)
    //     is preserved: an aft-CG shift (positive Δx_cg) produces a
    //     destabilising nose-up pitching-moment contribution.
    //
    // Multi-stage contract: after each cold-stage separation,
    // ``mass_model_->current_stage_idx()`` advances and the simulator swaps
    // to the same index in ``per_stage_aero_``.  The Python construction
    // choke point builds that model from the active stage/configuration's
    // authored S_ref/L_ref/D_body/nominal-CG tuple.  The live CG may then
    // depart from that fixed authoring CG through burn, overrides, or faults;
    // only that physical delta is transferred into CM/Cn.  A full-vehicle
    // reference in an upper-stage slot is rejected at construction time.
    //
    // Runge-Kutta sub-stages carry ``mass`` as an integrated state.  The
    // propulsion mdot profile need not be linear in time, so deriving CG from
    // ``t / burn_time`` can disagree with the mass/inertia used by this same
    // derivative.  Use the live sub-stage mass as the single burn-fraction
    // source for both inertia and CG (Rule #108).  The lookup is deterministic
    // and bounded (Rule #20/#26 — no allocation, no I/O).
    //
    // When ``mass_model_`` is null (host-side bare-EKF unit tests,
    // closed-loop runners without a mass model attached), pass
    // ``std::nullopt`` to preserve the legacy no-transfer behaviour
    // (bit-exact for every caller that never had a mass model — Rule #20).
    std::optional<Scalar> cg_position_for_aero;
    if (mass_model_) {
        cg_position_for_aero =
            mass_model_->get_cg_location_from_mass(mass);
    }
    Vector3 coordinate_frame_angular_velocity_ned = Vector3::Zero();
    if (dynamics_->config().enable_coriolis_force ||
        dynamics_->config().enable_centrifugal_force) {
        coordinate_frame_angular_velocity_ned =
            dynamics_->earth().C_ecef_to_ned() *
            Vector3(0.0, 0.0,
                    dynamics_->earth().rotation_rate_rad_s());
    }
    auto aero_state = aero_->compute_state(
        v_air,                           // velocity_ned (wind-relative)
        omega,                           // angular_velocity_body
        quat,                            // body→NED quaternion
        q_dyn, effective_density, fin_aero_boundary,
        thrust_res.motor_on,             // motor_on flag
        atm.speed_of_sound,
        atm.dynamic_viscosity,
        /*cg_position=*/cg_position_for_aero,
        coordinate_frame_angular_velocity_ned,
        /*preserve_quaternion_norm=*/false);

    // ----- Forces & moments in body frame -------------------------------
    Vector3 forces_body = aero_state.forces;
    Vector3 moments_body = aero_state.moments;
    Vector3 separation_device_force_body_N = Vector3::Zero();
    Vector3 separation_device_moment_body_Nm = Vector3::Zero();

    // J-MC.15-PHASE17-LN (2026-06-07) — Thrust along body +X, with
    // optional misalignment rotation. Fast-path: both angles == 0.0 ⇒
    // straight axial application (bit-exact pre-J-MC.15-PHASE17-LN
    // baseline preserved — Rule #20). When either angle is non-zero
    // (operator authored a nominal misalignment OR MC dispersion drew
    // a non-zero perturbation), rotate the scalar thrust into the
    // body-frame triplet `[cos(pitch)·cos(yaw), sin(yaw),
    // -sin(pitch)·cos(yaw)]`. The yaw rotation goes BEFORE pitch
    // (yaw is the outer rotation about body-Z, then pitch about the
    // intermediate body-Y') — matches the standard aerospace
    // small-angle convention. The resulting non-axial components
    // generate body-Y / body-Z thrust components that produce off-
    // axis acceleration + (when applied at a point ≠ CG) a thrust-
    // induced moment. For now the moment arm from nozzle to CG is
    // not modelled (the misalignment force is applied AT the CG),
    // which is consistent with the C++ propulsion contract — the
    // moment from a real nozzle-CG offset is the canonical
    // follow-up `MOCK_DEBT::thrust-misalignment-moment-arm-pending`.
    const Scalar misalign_p = thrust_misalignment_pitch_rad_;
    const Scalar misalign_y = thrust_misalignment_yaw_rad_;
    if (misalign_p == Scalar{0} && misalign_y == Scalar{0}) {
        forces_body(0) += thrust_res.thrust;
    } else {
        const Scalar cp = std::cos(misalign_p);
        const Scalar sp = std::sin(misalign_p);
        const Scalar cy = std::cos(misalign_y);
        const Scalar sy = std::sin(misalign_y);
        forces_body(0) += thrust_res.thrust * (cp * cy);
        forces_body(1) += thrust_res.thrust * sy;
        forces_body(2) += -thrust_res.thrust * (sp * cy);

        // J-MC.15.THRUST-MOMENT-ARM — moment from nozzle-to-CG arm.
        // r_cg_to_nozzle = (arm, 0, 0) in body frame (nozzle aft of CG
        // on body +X axis). Cross product r × F_perp:
        //   M_y = -arm · F_z = arm · T · sin(p) · cos(y)
        //   M_z =  arm · F_y = arm · T · sin(y)
        // 0.0 nozzle_station ⇒ no moment (bit-exact legacy, Rule #20).
        if (nozzle_station_m_ > Scalar{0}) {
            const Scalar cg_x = mass_model_
                ? mass_model_->get_cg_location_from_mass(mass)
                : Scalar{0};
            const Scalar arm_m = nozzle_station_m_ - cg_x;
            moments_body(1) += arm_m * thrust_res.thrust * (sp * cy);
            moments_body(2) += arm_m * thrust_res.thrust * sy;
        }
    }

    // FRG-COMP-007 — catalog/operator-authored separation-thruster rings.
    // Resolve every physical thruster separately, including its moment arm,
    // then expose the aggregate independently from motor thrust.
    constexpr Scalar kPi = Scalar{3.1415926535897932384626433832795};
    const Scalar separation_cg_x_m =
        mass_model_ ? mass_model_->get_cg_location_from_mass(mass)
                    : Scalar{0};
    for (std::size_t device_index = 0;
         device_index < cfg_.separation_devices.size(); ++device_index) {
        const auto& device = cfg_.separation_devices[device_index];
        const Scalar activation_time_s =
            separation_device_activation_times_s_[device_index];
        if (activation_time_s < Scalar{0}) continue;
        // A separation ring belongs to the boundary, not exclusively to the
        // pre-separation cursor value.  The stage cursor advances atomically
        // at the outer-step boundary, while a physical pulse can continue for
        // several subsequent ticks.  Accept the separating stage and its
        // immediate successor so the authored half-open time window survives
        // that handoff; reject every unrelated stage.
        const auto active_stage =
            static_cast<std::size_t>(current_stage_idx());
        const bool boundary_owns_active_stage =
            active_stage == device.stage_index ||
            (device.stage_index <
                 std::numeric_limits<std::size_t>::max() &&
             active_stage == device.stage_index + std::size_t{1});
        if (!boundary_owns_active_stage) {
            continue;
        }
        const Scalar device_end_s = activation_time_s + device.duration_s;
        if (!temporal::boundary_reached(t, activation_time_s) ||
            temporal::boundary_reached(t, device_end_s)) {
            continue;
        }
        const Scalar cant_rad = device.axial_cant_deg * kPi / Scalar{180};
        const Scalar axial_force =
            device.force_per_thruster_N * std::cos(cant_rad);
        const Scalar radial_force =
            device.force_per_thruster_N * std::sin(cant_rad);
        for (std::size_t i = 0; i < device.thruster_count; ++i) {
            const Scalar azimuth_rad =
                (device.clocking_offset_deg * kPi / Scalar{180}) +
                (Scalar{2} * kPi * static_cast<Scalar>(i) /
                 static_cast<Scalar>(device.thruster_count));
            const Scalar c = std::cos(azimuth_rad);
            const Scalar s = std::sin(azimuth_rad);
            const Vector3 force_body(
                axial_force, radial_force * c, radial_force * s);
            const Vector3 arm_body(
                device.ring_station_from_nose_m - separation_cg_x_m,
                device.ring_radius_m * c,
                device.ring_radius_m * s);
            separation_device_force_body_N += force_body;
            separation_device_moment_body_Nm += arm_body.cross(force_body);
        }
    }
    forces_body += separation_device_force_body_N;
    moments_body += separation_device_moment_body_Nm;

    // Historical sealed FRG reference replay. Compose it separately from
    // propulsion and from the authorable device vector so signed evidence
    // remains readable without making the hidden pulse a new-run authority.
    // The half-open interval reproduces the source
    // `t < t_PushCmd + duration` condition.
    if (cfg_.reference_separation_pulse_enabled) {
        const Scalar pulse_end_s =
            cfg_.reference_separation_pulse_start_s +
            cfg_.reference_separation_pulse_duration_s;
        if (temporal::boundary_reached(
                t, cfg_.reference_separation_pulse_start_s) &&
            !temporal::boundary_reached(t, pulse_end_s)) {
            separation_device_force_body_N +=
                cfg_.reference_separation_pulse_force_body_N;
            forces_body += cfg_.reference_separation_pulse_force_body_N;
        }
    }

    // J-FAULT.3.2-WIRE-SIMULATOR (2026-06-08) — read the
    // EngineFaultManager's side-force body-frame accumulator (C.4
    // thrust asymmetry from a partially-failed nozzle in a multi-
    // nozzle motor) and add to forces_body. The manager's step(t_)
    // earlier in compute_derivative has already evaluated every
    // armed C.4 injector and refreshed this accumulator. When no
    // manager attached OR no asymmetry armed ⇒ side vector is
    // (0, 0, 0) ⇒ bit-exact pre-J-FAULT.3.2-WIRE baseline (Rule
    // #20). When armed, the operator sees the asymmetric force
    // perturb the trajectory + the FCS reaction in the next tick.
    //
    // No moment is generated here: J-FAULT.3.2 deliberately ignored
    // the nozzle-to-CG arm (out of scope until per-rocket nozzle
    // geometry lands in the catalog — see
    // `MOCK_DEBT::thrust-asymmetry-moment-arm-pending` follow-up).
    // The pure body-force consumption is the minimum-viable wire
    // that closes the "operator-armed asymmetry produces SAME
    // trajectory as no-fault baseline" gap noted in the original
    // `MOCK_DEBT::thrust-asymmetry-simulator-wire-pending`.
    // A nozzle cannot create an asymmetric thrust force after flameout or
    // natural burnout.  Gate the auxiliary force with the same live motor
    // truth used by the axial thrust path; otherwise C.4 survives C.1 and
    // creates a physically impossible post-engine lateral acceleration.
    if (engine_fault_manager_ && thrust_res.motor_on) {
        forces_body += engine_fault_manager_->side_force_body_N();
    }

    // ---- R3.6.7 — Cold-gas RCS force + moment injection.
    //
    // When a ColdGasRcsModel is attached, ``Simulator::step()`` has
    // already stepped the RCS state ONCE before the RK4 stages (see
    // the top of ``step()``). The resulting body-frame force + moment
    // live in ``rcs_last_force_body_`` / ``rcs_last_moment_body_`` and
    // we inject them here in every RK4 stage (zero-order hold). Without
    // an attach the vectors are zero and this branch is a no-op.
    //
    // @req SR-RCS-WIRE-001
    if (rcs_model_) {
        forces_body  += rcs_last_force_body_;
        moments_body += rcs_last_moment_body_;
    }

    // ---- R3.8.9 — Magnus force from spin (body Y/Z side-force).
    // Active only when stabilization_mode == Spin AND a model is attached.
    // The spin rate ``spin_omega_rad_s_`` is held constant across the four
    // RK4 stages within a tick (zero-order hold) and integrated *between*
    // ticks via ``step()``. This matches how the actuator state is treated
    // and avoids re-entering the SpinStabilizationModel in k2/k3/k4 (which
    // would make the integrator non-conservative).
    //
    // The model is stateless, so calling ``magnus_force_body`` at each
    // stage is cheap and deterministic. The Magnus force degenerates to
    // zero at zero spin rate or zero airspeed by construction.
    //
    // @req SR-AER-SPIN-005
    if (mode_ == StabilizationMode::Spin && spin_model_) {
        const auto& spec = spin_model_->spec();
        // Lazily resolve the cross-sectional area when the spec was
        // constructed with reference_area_m2 = 0 (auto-derive sentinel).
        const Scalar S_ref =
            (spec.reference_area_m2 > 0.0)
                ? spec.reference_area_m2
                : (M_PI * spec.body_diameter_m * spec.body_diameter_m / 4.0);
        const Vector3 magnus_body =
            dynamics::SpinStabilizationModel::magnus_force_body(
                spec.magnus_coeff_y_per_rad,
                spec.magnus_coeff_z_per_rad,
                q_dyn, S_ref, spec.body_diameter_m,
                spin_omega_rad_s_,
                v_air_mag,
                aero_state.beta);
        forces_body += magnus_body;
    }

    // ----- Mass derivative (from propulsion mass flow) ------------------
    const Scalar mass_dot = -thrust_res.mass_flow;

    // ----- 6-DOF derivatives via RocketDynamics -------------------------
    // We pass mass directly so RocketDynamics uses the integrated value.
    auto d13 = dynamics_->calculate_derivatives(
        pos, vel, quat, omega, forces_body, moments_body, mass, t,
        /*use_mass_based_inertia=*/true, thrust_res.mass_flow,
        dynamics_->config().mass_dry, /*xbc=*/0.0,
        /*preserve_quaternion_norm=*/false);

    // Guidance-reference oracle (design-only): exact attitude tracking plus
    // exact normal-acceleration tracking.  Preserve the physical non-force
    // terms (gravity / rotating-frame terms) and the physical axial specific
    // force (thrust - drag); replace only the force component normal to the
    // velocity with the guidance command.  Controller gains, allocation and
    // actuator dynamics therefore cannot shape this trajectory.
    if (design_ideal_guidance_tracking_active_) {
        d13.segment<4>(6).setZero();
        d13.segment<3>(10).setZero();
        if (design_ideal_guidance_has_accel_cmd_) {
            const Matrix3 body_to_ned = math::quaternion_to_rotation_matrix(quat);
            const Vector3 specific_force_ned =
                body_to_ned * forces_body / std::max(mass, Scalar{1e-9});
            const Vector3 non_force_accel_ned =
                d13.segment<3>(3) - specific_force_ned;
            const Scalar speed_m_s = vel.norm();
            Vector3 tangent_ned = body_to_ned.col(0);
            if (std::isfinite(speed_m_s) && speed_m_s > Scalar{1e-6}) {
                tangent_ned = vel / speed_m_s;
            }
            const Vector3 physical_axial_accel_ned =
                tangent_ned * specific_force_ned.dot(tangent_ned);
            const Vector3 commanded_normal_accel_ned =
                design_ideal_guidance_accel_cmd_ned_ -
                tangent_ned * design_ideal_guidance_accel_cmd_ned_.dot(tangent_ned);
            d13.segment<3>(3) = non_force_accel_ned +
                                physical_axial_accel_ned +
                                commanded_normal_accel_ned;
        }
    }

    StateVector d = StateVector::Zero();
    d.segment<13>(0) = d13;
    // The analytical curve is already the integral of mdot, so integrating
    // these slots again would recreate the second, dt-sensitive fuel account.
    // Live engines and mass-flow faults retain the dynamic derivatives.
    d(13) = uses_prescribed_mass ? Scalar{0} : mass_dot;
    d(14) = uses_prescribed_mass ? Scalar{0} : -mass_dot;

    // ----- Snapshot (only on the "real" tick) ---------------------------
    if (out_snap) {
        const Vector3 gravity_ned_m_s2 =
            dynamics_->gravity_force_ned(pos, mass) / mass;
        if (!gravity_ned_m_s2.allFinite()) {
            JIHAD_THROW_OR_TRAP(std::runtime_error(
                "Simulator: active plant gravity became non-finite"));
        }
        out_snap->t = t;
        out_snap->pos_ned = pos;
        out_snap->vel_ned = vel;
        out_snap->gravity_ned_m_s2 = gravity_ned_m_s2;
        // J-GEO-ECEF slice 1b-B — ECEF state view. Pure derived quantity from
        // the launch-NED pos/vel via the constant launch transform; emitted
        // only on the ecef frame so flat_ned snapshots stay byte-exact (the
        // fields default to Zero()). dynamics_->earth() caches origin_ecef +
        // C_ECEF→NED, so this is two small matrix ops, no geodesy solve.
        if (dynamics_->config().frame_honest_gravity) {
            const auto& earth = dynamics_->earth();
            out_snap->pos_ecef = earth.ned_to_ecef(pos);
            out_snap->vel_ecef = earth.C_ecef_to_ned().transpose() * vel;
        }
        out_snap->quat = quat;
        out_snap->omega_body = omega;
        out_snap->mass = mass;
        out_snap->mach = mach;
        out_snap->pressure = atm.pressure;
        out_snap->dynamic_pressure = q_dyn;
        out_snap->altitude = altitude;
        // J-FAULT.10.WIRE-THERMAL-LAYER (2026-06-08) — emit the
        // EFFECTIVE density that actually drove q_dyn + aero this
        // tick (atm.density × thermal-layer multiplier when armed).
        // Rule #36 output provenance: the operator sees the value
        // that perturbed the trajectory, not the unperturbed base.
        out_snap->density = effective_density;
        out_snap->temperature = atm.temperature;
        out_snap->speed_of_sound = atm.speed_of_sound;
        out_snap->thrust = thrust_res.thrust;
        out_snap->mass_flow = thrust_res.mass_flow;
        out_snap->motor_on = thrust_res.motor_on;
        out_snap->alpha = aero_state.alpha;
        out_snap->beta = aero_state.beta;
        out_snap->CA = aero_state.CA;
        out_snap->CN = aero_state.CN;
        out_snap->CM = aero_state.CM;
        out_snap->CM_static = aero_state.CM_static;
        out_snap->CM_damping = aero_state.CM_damping;
        out_snap->CM_control = aero_state.CM_control;
        out_snap->CM_reference_transfer = aero_state.CM_reference_transfer;
        // J-MOC Phase 2 — wind-axis drag force (N), diagnostic only.
        out_snap->drag_force_n = aero_state.drag_force_n;
        // J-GNC-HINGE — per-fin hinge moment (N·m), aero-truth actuator load
        // (Rule #108 single-source), diagnostic only.
        out_snap->hinge_moment_per_fin_Nm = aero_state.hinge_moment_Nm;
        out_snap->has_hinge_moment = aero_state.has_hinge_moment;
        out_snap->forces_body = forces_body;
        out_snap->moments_body = moments_body;
        out_snap->separation_device_force_body_N =
            separation_device_force_body_N;
        out_snap->separation_device_moment_body_Nm =
            separation_device_moment_body_Nm;
        out_snap->angular_accel_body_rad_s2 = d13.segment<3>(10);
        out_snap->pitch_inertia_kg_m2 =
            dynamics_->get_inertia_matrix_from_mass(mass)(1, 1);
        out_snap->pitch_angular_accel_rad_s2 =
            out_snap->angular_accel_body_rad_s2(1);
        out_snap->fin_deflections = fin_actual_v;

        // Phase 10 — saturation telemetry (one bit per fin).
        // Position bound: |delta| ≥ delta_max - eps  (eps = 0.01° tolerance).
        // Rate bound:     |Δdelta|/dt ≥ rate_max - eps  using last_snap_ cmd.
        // @req SR-CTRL-007 SR-LOG-001
        const Scalar pos_eps  = 0.01 * 0.017453292519943295;  // ~0.01°
        const Scalar rate_eps = 1.0  * 0.017453292519943295;  // ~1°/s
        const Scalar dmax = actuator_->delta_max();
        const Scalar dmin = actuator_->delta_min();
        const Scalar rmax = actuator_->rate_max();

        bool any_pos = false, any_rate = false;
        for (int i = 0; i < 4; ++i) {
            const Scalar d_i = fin_actual_v(i);
            const bool at_upper = d_i >= (dmax - pos_eps);
            const bool at_lower = d_i <= (dmin + pos_eps);
            out_snap->fin_pos_saturated[i] = (at_upper || at_lower);
            any_pos = any_pos || out_snap->fin_pos_saturated[i];

            // Rate saturation = commanded vs. actual difference saturating
            // the per-step rate budget. Using cfg_.dt rather than t-last
            // makes the test robust at history downsampling boundaries.
            const Scalar prev_d = last_snap_.fin_deflections(i);
            const Scalar rate = std::abs(d_i - prev_d) / std::max(cfg_.dt, 1e-12);
            out_snap->fin_rate_saturated[i] = actuator_->ideal_dynamics()
                ? (i < static_cast<int>(actuator_->rate_limited().size())
                       ? actuator_->rate_limited()[i]
                       : false)
                : rate >= (rmax - rate_eps);
            any_rate = any_rate || out_snap->fin_rate_saturated[i];
        }
        out_snap->any_saturated = (any_pos || any_rate);

        // Logging/plant fault diagnostic: an anomaly means the propulsion
        // source requested positive base thrust but the executed/post-fault
        // output vanished. Time-mode motors can legally be ``motor_on`` at
        // the exact ignition boundary while an authored ramp begins at 0 N;
        // that physical zero is not a failed actuator. Raj's deck does exactly
        // this at t=0, and the previous predicate created a one-tick false
        // FAILED verdict at 0.01 s. Non-finite executed thrust is also a loud
        // anomaly whenever positive base authority existed (Rule #12).
        constexpr Scalar kMotorDiagnosticThrustEpsN = 1e-9;
        const bool positive_base_authority =
            std::isfinite(thrust_res.thrust_base) &&
            thrust_res.thrust_base > kMotorDiagnosticThrustEpsN;
        const bool executed_thrust_missing =
            !std::isfinite(thrust_res.thrust) ||
            std::abs(thrust_res.thrust) < kMotorDiagnosticThrustEpsN;
        out_snap->motor_anomaly =
            thrust_res.motor_on && positive_base_authority &&
            executed_thrust_missing;

        // ─────────────────────────────────────────────────────────────
        // J-FAULT.7-WIRE + J-FAULT.8.4-WIRE + J-FAULT.10-WIRE
        // (2026-06-08) — forward the per-tick fault accumulators from
        // the comms / power / environment managers into the snapshot
        // so the downstream consumers (navigation backends in
        // truth_navigation.cpp + navigation.cpp + FCS fault manager
        // pre-tick hook) see them without taking a manager pointer.
        //
        // Rule #20: when no manager is attached, every field collapses
        // to its default-initialised value (zero vector / false /
        // 0.0 / 0) and the consumers' "no fault" branches stay
        // bit-exact. Each query is a cheap conditional + const
        // accessor — no RNG draws, no allocations.
        // ─────────────────────────────────────────────────────────────
        if (comms_fault_manager_) {
            jihad::Vector3 gps_offset = jihad::Vector3::Zero();
            if (comms_fault_manager_->gps_position_offset_ned(t_, gps_offset)) {
                out_snap->fault_gps_position_offset_ned = gps_offset;
            }
            out_snap->fault_gps_jammed =
                comms_fault_manager_->is_gps_jammed(t_);
            out_snap->fault_can_bus_down =
                comms_fault_manager_->is_can_bus_down(t_);
        }
        if (environment_fault_manager_) {
            // EMI bitmask layout (matches SensorChannel enum):
            //   bit 0 = Imu, 1 = Gps, 2 = Mag, 3 = Baro, 4 = Pitot.
            // We query per-channel rather than "All" because the
            // operator may have configured a per-channel EMI fault
            // (e.g. only GPS jammed). The manager's
            // is_sensor_jammed() returns true if the configured
            // channel matches OR if it's All.
            using SC = jihad::sim::fault_injection::environment_faults::
                SensorChannel;
            std::uint8_t bits = 0;
            if (environment_fault_manager_->is_sensor_jammed(t_, SC::Imu))
                bits |= 1u << 0;
            if (environment_fault_manager_->is_sensor_jammed(t_, SC::Gps))
                bits |= 1u << 1;
            if (environment_fault_manager_->is_sensor_jammed(t_, SC::Mag))
                bits |= 1u << 2;
            if (environment_fault_manager_->is_sensor_jammed(t_, SC::Baro))
                bits |= 1u << 3;
            if (environment_fault_manager_->is_sensor_jammed(t_, SC::Pitot))
                bits |= 1u << 4;
            out_snap->fault_emi_jammed_channels = bits;
            out_snap->fault_solar_severity =
                environment_fault_manager_->solar_severity(t_);
        }
        if (power_fault_manager_) {
            out_snap->fault_bus_voltage_V =
                power_fault_manager_->bus_voltage_V();
            out_snap->fault_bus_brownout =
                power_fault_manager_->is_brownout();
        }
        // J-FAULT.9-RUNNER-DT-WIRE (2026-06-08) — emit the perturbed
        // dt the FcsFaultManager computed for this tick (= cfg_.dt
        // when no H.4 wcet_violation armed). Operator + audit see the
        // perturbation in telemetry even though the runner-side EKF
        // predict consumption is still wider-sweep (the consumer
        // change requires touching every nav backend's predict
        // interface). Default cfg_.dt ⇒ wider sweep can detect the
        // perturbed cases by comparing against `cfg_.dt` directly.
        if (fcs_fault_manager_) {
            out_snap->fault_wcet_perturbed_dt_s =
                fcs_fault_manager_->compute_perturbed_dt(t_, cfg_.dt);
            const auto* wcet = fcs_fault_manager_->wcet_violation();
            if (wcet != nullptr) {
                out_snap->fault_wcet_perturbed_ticks =
                    wcet->ticks_perturbed();
                out_snap->fault_wcet_active =
                    out_snap->fault_wcet_perturbed_dt_s > cfg_.dt;
                out_snap->fault_wcet_skip_tick =
                    out_snap->fault_wcet_active &&
                    wcet->cfg().mode ==
                        fault_injection::fcs_faults::WcetMode::Skip;
            }
        } else {
            out_snap->fault_wcet_perturbed_dt_s = cfg_.dt;
        }
    }
    return d;
}

void Simulator::set_design_ideal_guidance_tracking(
    const Vector4& quat_cmd_body_to_ned,
    const Vector3& accel_cmd_ned,
    bool has_accel_cmd) {
    if (!quat_cmd_body_to_ned.allFinite() ||
        (has_accel_cmd && !accel_cmd_ned.allFinite())) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "Simulator: ideal-guidance reference command must be finite"));
    }
    const Scalar quat_norm = quat_cmd_body_to_ned.norm();
    if (!std::isfinite(quat_norm) || quat_norm <= Scalar{1e-12}) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "Simulator: ideal-guidance reference quaternion is degenerate"));
    }
    const Vector4 quat_unit = quat_cmd_body_to_ned / quat_norm;
    state_.segment<4>(6) = quat_unit;
    state_.segment<3>(10).setZero();
    last_snap_.quat = quat_unit;
    last_snap_.omega_body.setZero();
    design_ideal_guidance_tracking_active_ = true;
    design_ideal_guidance_has_accel_cmd_ = has_accel_cmd;
    design_ideal_guidance_accel_cmd_ned_ =
        has_accel_cmd ? accel_cmd_ned : Vector3::Zero();
}

void Simulator::clear_design_ideal_guidance_tracking() noexcept {
    design_ideal_guidance_tracking_active_ = false;
    design_ideal_guidance_has_accel_cmd_ = false;
    design_ideal_guidance_accel_cmd_ned_.setZero();
}

// ===========================================================================
// History logging (rate-limited)
// ===========================================================================
void Simulator::maybe_log_history() {
    if (!cfg_.log_history) return;
    // A staging event is a state discontinuity, not an ordinary sample.  It
    // must survive simulator-side rate limiting even when it occurs between
    // two history buckets; otherwise the response can show stage 0 followed
    // by stage 1 with no separation row at all.  Downstream UI downsamplers
    // cannot preserve an event the backend never emitted.
    if (t_ - last_history_t_ + 1e-12 < cfg_.history_min_dt && t_ > 0.0 &&
        !last_snap_.stage_separation_event) {
        return;
    }
    history_.push_back(last_snap_);
    last_history_t_ = t_;
}

// ===========================================================================
// Round-Earth vertical datum + terminal-state finalization
// ===========================================================================
Scalar Simulator::ground_altitude_hae_at(Scalar latitude_rad,
                                         Scalar longitude_rad) const {
    if (!std::isfinite(latitude_rad) || !std::isfinite(longitude_rad) ||
        latitude_rad < kLatitudeMinRad || latitude_rad > kLatitudeMaxRad ||
        longitude_rad < kLongitudeMinRad ||
        longitude_rad > kLongitudeMaxRad) {
        JIHAD_THROW_OR_TRAP(std::runtime_error(
            "Simulator: WGS-84 inverse returned invalid terrain query "
            "coordinates"));
    }

    // Empty provider is the legacy path. Return the already constructor-
    // validated scalar directly so its numerical behavior remains unchanged.
    if (!cfg_.ground_altitude_hae_provider) {
        return cfg_.ground_altitude_hae_m;
    }

    const Scalar ground_altitude_hae_m =
        cfg_.ground_altitude_hae_provider(
            latitude_rad * kRadiansToDegrees,
            longitude_rad * kRadiansToDegrees);
    if (!std::isfinite(ground_altitude_hae_m)) {
        JIHAD_THROW_OR_TRAP(std::runtime_error(
            "Simulator: ECEF terrain provider returned non-finite HAE"));
    }
    if (ground_altitude_hae_m < kSurfaceAltitudeHaeMinM ||
        ground_altitude_hae_m > kSurfaceAltitudeHaeMaxM) {
        JIHAD_THROW_OR_TRAP(std::runtime_error(
            "Simulator: ECEF terrain provider returned HAE outside the "
            "physical terrestrial-surface envelope"));
    }
    return ground_altitude_hae_m;
}

void Simulator::update_round_earth_verticals(SimSnapshot& snap) const {
    if (!dynamics_->config().frame_honest_gravity) {
        return;  // flat-NED legacy: fields retain their zero/false defaults.
    }
    if (!snap.pos_ned.allFinite()) {
        // A genuinely divergent state is handled by the existing output-
        // divergence failure. Do not manufacture an HAE value from poisoned data.
        snap.has_geodetic_altitude = false;
        snap.has_altitude_msl = false;
        return;
    }

    const auto lla = math::ecef_to_lla(dynamics_->earth().ned_to_ecef(snap.pos_ned));
    if (!std::isfinite(lla.alt_m)) {
        JIHAD_THROW_OR_TRAP(std::runtime_error(
            "Simulator: WGS-84 inverse returned non-finite geodetic altitude"));
    }
    snap.geodetic_altitude_m = lla.alt_m;
    snap.altitude_msl_m = lla.alt_m - origin_geoid_offset_m_;
    snap.ground_clearance_m =
        lla.alt_m - ground_altitude_hae_at(lla.lat_rad, lla.lon_rad);
    if (!std::isfinite(snap.altitude_msl_m)) {
        JIHAD_THROW_OR_TRAP(std::runtime_error(
            "Simulator: derived MSL altitude became non-finite"));
    }
    snap.has_geodetic_altitude = true;
    snap.has_altitude_msl = true;
}

Scalar Simulator::round_earth_ground_clearance(const Vector3& pos_ned) const {
    if (!dynamics_->config().frame_honest_gravity || !pos_ned.allFinite()) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "Simulator: round-Earth ground clearance requires finite ECEF-mode "
            "position"));
    }
    const auto lla = math::ecef_to_lla(dynamics_->earth().ned_to_ecef(pos_ned));
    const Scalar clearance_m =
        lla.alt_m - ground_altitude_hae_at(lla.lat_rad, lla.lon_rad);
    if (!std::isfinite(clearance_m)) {
        JIHAD_THROW_OR_TRAP(std::runtime_error(
            "Simulator: round-Earth ground clearance became non-finite"));
    }
    return clearance_m;
}

Scalar Simulator::find_round_earth_ground_crossing_fraction(
    const SimSnapshot& before,
    const SimSnapshot& after) const {
    const Scalar clearance_before_m =
        round_earth_ground_clearance(before.pos_ned);
    const Scalar clearance_after_m =
        round_earth_ground_clearance(after.pos_ned);
    if (clearance_before_m < Scalar{0} || clearance_after_m > Scalar{0}) {
        JIHAD_THROW_OR_TRAP(std::logic_error(
            "Simulator: ECEF ground crossing is not bracketed; refusing silent "
            "terminal clamp"));
    }
    if (std::abs(clearance_before_m) <=
        kRoundEarthGroundRootAltitudeToleranceM) {
        return Scalar{0};  // exact bracket endpoint, not a clamp.
    }

    Scalar lo = Scalar{0};
    Scalar hi = Scalar{1};
    const Scalar step_duration_s = after.t - before.t;
    if (!std::isfinite(step_duration_s) || step_duration_s <= Scalar{0}) {
        JIHAD_THROW_OR_TRAP(std::logic_error(
            "Simulator: ECEF ground crossing has invalid step duration"));
    }
    for (int iteration = 0; iteration < kRoundEarthGroundRootIterations;
         ++iteration) {
        const Scalar mid = Scalar{0.5} * (lo + hi);
        const RelativeKinematicSample mid_state =
            cubic_hermite_relative_state(
                before.pos_ned, before.vel_ned, after.pos_ned,
                after.vel_ned, step_duration_s, mid);
        if (!mid_state.valid) {
            JIHAD_THROW_OR_TRAP(std::runtime_error(
                "Simulator: ECEF ground Hermite interpolation failed"));
        }
        const Scalar clearance_mid_m =
            round_earth_ground_clearance(mid_state.position);
        if (clearance_mid_m > Scalar{0}) {
            lo = mid;
        } else {
            hi = mid;
        }
    }
    return hi;
}

void Simulator::store_terminal_snapshot() {
    if (!cfg_.log_history) {
        return;
    }
    constexpr Scalar kHistoryTimeToleranceS = Scalar{1e-12};
    if (history_.empty()) {
        history_.push_back(last_snap_);
    } else {
        const Scalar delta_t_s = last_snap_.t - history_.back().t;
        if (std::abs(delta_t_s) <= kHistoryTimeToleranceS) {
            history_.back() = last_snap_;
        } else if (delta_t_s > Scalar{0}) {
            history_.push_back(last_snap_);
        } else {
            JIHAD_THROW_OR_TRAP(std::logic_error(
                "Simulator: terminal snapshot time predates history tail"));
        }
    }
    last_history_t_ = last_snap_.t;
}

void Simulator::interpolate_terminal_telemetry(
    const SimSnapshot& start, const SimSnapshot& end, Scalar fraction,
    SimSnapshot& terminal) const {
    if (!std::isfinite(fraction) || fraction < Scalar{0} ||
        fraction > Scalar{1}) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "Simulator: terminal telemetry fraction must be finite in [0,1]"));
    }
    const Scalar step_duration_s = end.t - start.t;
    if (!std::isfinite(step_duration_s) || step_duration_s <= Scalar{0}) {
        JIHAD_THROW_OR_TRAP(std::logic_error(
            "Simulator: terminal telemetry requires a positive step duration"));
    }

    // Discrete values are start-of-step ZOH for a true sub-step event: copying
    // the end sample would leak a phase/fault/separation transition that may
    // occur after the reconstructed terminal instant. An exact endpoint keeps
    // the endpoint's discrete values. Continuous values are explicitly lerped.
    terminal = (fraction < Scalar{1}) ? start : end;
    const auto lerp_scalar = [fraction](Scalar a, Scalar b) noexcept {
        return a + fraction * (b - a);
    };
    const RelativeKinematicSample kinematics =
        cubic_hermite_relative_state(
            start.pos_ned, start.vel_ned, end.pos_ned, end.vel_ned,
            step_duration_s, fraction);
    if (!kinematics.valid) {
        JIHAD_THROW_OR_TRAP(std::runtime_error(
            "Simulator: terminal Hermite kinematics became non-finite"));
    }

    terminal.t = start.t + fraction * step_duration_s;
    terminal.terminal_interpolated = fraction < Scalar{1};
    terminal.terminal_interpolation_fraction = fraction;
    terminal.pos_ned = kinematics.position;
    terminal.vel_ned = kinematics.velocity;
    terminal.gravity_ned_m_s2 =
        start.gravity_ned_m_s2 +
        fraction * (end.gravity_ned_m_s2 - start.gravity_ned_m_s2);
    terminal.quat = math::quaternion_slerp(start.quat, end.quat, fraction);
    terminal.omega_body =
        start.omega_body + fraction * (end.omega_body - start.omega_body);
    terminal.mass = lerp_scalar(start.mass, end.mass);
    terminal.altitude = -terminal.pos_ned(2);

    terminal.has_altitude_msl =
        start.has_altitude_msl && end.has_altitude_msl;
    if (terminal.has_altitude_msl) {
        terminal.altitude_msl_m =
            lerp_scalar(start.altitude_msl_m, end.altitude_msl_m);
    }

    terminal.mach = lerp_scalar(start.mach, end.mach);
    terminal.pressure = lerp_scalar(start.pressure, end.pressure);
    terminal.dynamic_pressure =
        lerp_scalar(start.dynamic_pressure, end.dynamic_pressure);
    terminal.density = lerp_scalar(start.density, end.density);
    terminal.temperature = lerp_scalar(start.temperature, end.temperature);
    terminal.speed_of_sound =
        lerp_scalar(start.speed_of_sound, end.speed_of_sound);
    terminal.thrust = lerp_scalar(start.thrust, end.thrust);
    terminal.mass_flow = lerp_scalar(start.mass_flow, end.mass_flow);
    terminal.alpha = lerp_scalar(start.alpha, end.alpha);
    terminal.beta = lerp_scalar(start.beta, end.beta);
    terminal.CA = lerp_scalar(start.CA, end.CA);
    terminal.CN = lerp_scalar(start.CN, end.CN);
    terminal.CM = lerp_scalar(start.CM, end.CM);
    terminal.drag_force_n =
        lerp_scalar(start.drag_force_n, end.drag_force_n);
    terminal.forces_body =
        start.forces_body + fraction * (end.forces_body - start.forces_body);
    terminal.moments_body =
        start.moments_body + fraction * (end.moments_body - start.moments_body);
    terminal.fin_deflections =
        start.fin_deflections +
        fraction * (end.fin_deflections - start.fin_deflections);
    // Structural geometry/provenance is discrete configuration state. Never
    // invent an intermediate wall/radius across a stage transition. Stress is
    // interpolated only while the same stage and provenance remain active;
    // otherwise the start-of-step ZOH selected above is the honest value.
    const bool same_structural_source =
        start.structural_enabled == end.structural_enabled
        && start.structural_stage_index == end.structural_stage_index
        && start.structural_estimate_advisory
               == end.structural_estimate_advisory
        && start.structural_margin_available
               == end.structural_margin_available;
    if (fraction < Scalar{1} && start.structural_enabled
        && same_structural_source) {
        terminal.bending_stress_margin = lerp_scalar(
            start.bending_stress_margin, end.bending_stress_margin);
        terminal.axial_stress_pa =
            lerp_scalar(start.axial_stress_pa, end.axial_stress_pa);
        terminal.bending_stress_pa =
            lerp_scalar(start.bending_stress_pa, end.bending_stress_pa);
        terminal.torsional_shear_pa =
            lerp_scalar(start.torsional_shear_pa, end.torsional_shear_pa);
        terminal.combined_von_mises_stress_pa = lerp_scalar(
            start.combined_von_mises_stress_pa,
            end.combined_von_mises_stress_pa);
    }
    terminal.stage_propellant_remaining_kg = lerp_scalar(
        start.stage_propellant_remaining_kg,
        end.stage_propellant_remaining_kg);
    terminal.stage_burn_time_remaining_s = lerp_scalar(
        start.stage_burn_time_remaining_s,
        end.stage_burn_time_remaining_s);
    terminal.fault_gps_position_offset_ned =
        start.fault_gps_position_offset_ned +
        fraction * (end.fault_gps_position_offset_ned -
                    start.fault_gps_position_offset_ned);
    terminal.fault_solar_severity =
        lerp_scalar(start.fault_solar_severity, end.fault_solar_severity);
    terminal.fault_bus_voltage_V =
        lerp_scalar(start.fault_bus_voltage_V, end.fault_bus_voltage_V);
    terminal.fault_wcet_perturbed_dt_s = lerp_scalar(
        start.fault_wcet_perturbed_dt_s,
        end.fault_wcet_perturbed_dt_s);
    terminal.fault_wcet_active = start.fault_wcet_active;
    terminal.fault_wcet_skip_tick = start.fault_wcet_skip_tick;
    terminal.fault_wcet_perturbed_ticks =
        start.fault_wcet_perturbed_ticks;
}

void Simulator::finalize_current_state() {
    last_snap_.t = t_;
    last_snap_.pos_ned = state_.segment<3>(0);
    last_snap_.vel_ned = state_.segment<3>(3);
    last_snap_.quat = state_.segment<4>(6);
    last_snap_.omega_body = state_.segment<3>(10);
    last_snap_.mass = state_(13);
    last_snap_.gravity_ned_m_s2 =
        dynamics_->gravity_force_ned(last_snap_.pos_ned, last_snap_.mass) /
        last_snap_.mass;
    if (!last_snap_.gravity_ned_m_s2.allFinite()) {
        JIHAD_THROW_OR_TRAP(std::runtime_error(
            "Simulator: finalized plant gravity became non-finite"));
    }
    last_snap_.altitude = -state_(2);
    if (dynamics_->config().frame_honest_gravity) {
        const auto& earth = dynamics_->earth();
        last_snap_.pos_ecef = earth.ned_to_ecef(last_snap_.pos_ned);
        last_snap_.vel_ecef =
            earth.C_ecef_to_ned().transpose() * last_snap_.vel_ned;
        update_round_earth_verticals(last_snap_);
    }
    last_snap_.terminal_interpolated = false;
    last_snap_.terminal_interpolation_fraction = Scalar{0};
    terminal_finalized_ = true;
    store_terminal_snapshot();
}

void Simulator::finalize_last_step_at_fraction(Scalar fraction) {
    if (!has_last_step_start_) {
        JIHAD_THROW_OR_TRAP(std::logic_error(
            "Simulator: no completed step is available for terminal interpolation"));
    }
    if (!std::isfinite(fraction) || fraction < Scalar{0} ||
        fraction > Scalar{1}) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "Simulator: terminal interpolation fraction must be finite in [0,1]"));
    }

    const SimSnapshot end_snap = last_snap_;
    SimSnapshot terminal;
    interpolate_terminal_telemetry(last_step_start_snap_, end_snap, fraction,
                                   terminal);
    t_ = terminal.t;
    state_.segment<3>(0) = terminal.pos_ned;
    state_.segment<3>(3) = terminal.vel_ned;
    state_.segment<4>(6) = terminal.quat;
    state_.segment<3>(10) = terminal.omega_body;
    state_(13) = terminal.mass;
    reconcile_prescribed_mass_accounting(t_);
    terminal.mass = state_(13);
    if (dynamics_->config().frame_honest_gravity) {
        const auto& earth = dynamics_->earth();
        terminal.pos_ecef = earth.ned_to_ecef(terminal.pos_ned);
        terminal.vel_ecef =
            earth.C_ecef_to_ned().transpose() * terminal.vel_ned;
        update_round_earth_verticals(terminal);
    }
    last_snap_ = terminal;
    terminal_finalized_ = true;

    // maybe_log_history() runs before termination checks and may already have
    // appended the full-step endpoint. Replace that exact row with the
    // sub-step terminal sample; if the endpoint was rate-limited out, append the
    // terminal after the older tail. Never overwrite an unrelated history row.
    constexpr Scalar kHistoryTimeToleranceS = Scalar{1e-12};
    if (cfg_.log_history && !history_.empty() &&
        std::abs(history_.back().t - end_snap.t) <= kHistoryTimeToleranceS) {
        history_.back() = last_snap_;
        last_history_t_ = last_snap_.t;
    } else {
        store_terminal_snapshot();
    }
}

// ===========================================================================
// One RK4 step
// ===========================================================================
bool Simulator::step(const std::array<Scalar, 4>& fin_cmd_rad) {
    if (terminal_finalized_) {
        return false;
    }
    const Scalar dt = cfg_.dt;

    // Capture the exact beginning of this step before actuator/propulsion/fault
    // models advance. Ground and target terminal events may later rewind the
    // kinematic state to a sub-step crossing without inventing a sample.
    last_step_start_state_ = state_;
    last_step_start_snap_ = last_snap_;
    last_step_start_time_ = t_;
    has_last_step_start_ = true;

    // J-FAULT.8.4-WIRE (2026-06-08) — refresh the FCS-brownout flag
    // BEFORE resolve_fin_command so a power-rail brownout (G.1 sag +
    // G.2 forced + G.3 surge cumulative effect bringing bus_voltage
    // below kDefaultBrownoutThresholdV = 9.6 V) zeros the autopilot
    // output via the same recovery-window gate the H.1 watchdog +
    // H.3 stack_overflow already use. Modelling: a real STM32H7 FCS
    // browns out below ~3.0 V on its own bus, but the OPS-board /
    // power tree feeds the H7 from 9-12 V via a buck so 9.6 V is
    // the realistic operational floor (J-FAULT.8 founding heuristic
    // confirmed in MOCK_DEBT::power-fault-brownout-threshold-pending).
    //
    // Step the power manager first (the per-tick accumulator chain
    // G.1 → G.2 → G.3 hasn't run yet in this step path; compute_
    // derivative's k1 stage would step it later, but we need the
    // current voltage NOW for the gate). Bit-exact when no manager
    // attached: power_fault_manager_ == null ⇒ branch skipped ⇒
    // fcs_brownout_active_ stays at its last value (false at boot,
    // reset() restores false; Rule #20).
    if (power_fault_manager_) {
        power_fault_manager_->step(t_);
        fcs_brownout_active_ = power_fault_manager_->is_brownout();
    }

    // J-FAULT.7.1-WIRE — refresh the CAN bus down flag from the
    // CommsFaultManager. When true, resolve_fin_command returns zeros
    // (actuator commands can't reach fins over a downed CAN bus).
    // Bit-exact when no comms manager attached (Rule #20).
    can_bus_down_active_ = false;
    if (comms_fault_manager_) {
        can_bus_down_active_ = comms_fault_manager_->is_can_bus_down(t_);
    }

    // R4.0 — apply operator-in-the-loop override / mode resolution
    // *before* the integrator sees the command. The same effective
    // command is used for all four RK4 stages (zero-order hold).
    std::array<Scalar, 4> effective_cmd = resolve_fin_command(fin_cmd_rad);
    if (mass_model_ && mass_model_->is_multi_stage()) {
        const Scalar vertical_velocity_now = -state_(5);
        const Scalar qbar_now = std::isfinite(last_snap_.dynamic_pressure)
                                    ? last_snap_.dynamic_pressure
                                    : Scalar{0};
        // Evaluation latches the first signed GNC predicate.  During the
        // subsequent belt/push delay the physical control command is forced
        // neutral, matching the legacy StopCtrl → BeltCmd → PushCmd sequence.
        const int due_separation_stage =
            mass_model_->pending_separation_stage_index(
                t_, qbar_now, vertical_velocity_now);
        for (std::size_t device_index = 0;
             device_index < cfg_.separation_devices.size(); ++device_index) {
            if (separation_device_activation_times_s_[device_index] >=
                Scalar{0}) {
                continue;
            }
            const int device_stage = static_cast<int>(
                cfg_.separation_devices[device_index].stage_index);
            const bool gnc_push_reached =
                mass_model_->separation_push_command_reached(
                    device_stage, t_);
            const bool physical_fallback_reached =
                device_stage == due_separation_stage;
            if (gnc_push_reached || physical_fallback_reached) {
                separation_device_activation_times_s_[device_index] = t_;
            }
        }
        if (mass_model_->separation_sequence_active(t_)) {
            effective_cmd.fill(Scalar{0});
        }
    }

    // ---- R3.6.7 — Cold-gas RCS tick (once per simulator step).
    //
    // We step the RCS model BEFORE the four RK4 stages so the
    // propellant accounting matches the simulator dt, then cache the
    // resulting body-frame force + moment for the RK4 stages to read.
    // Stepping inside ``compute_derivative`` would fire four times per
    // dt and over-deplete the tank by 4×. Zero-order hold matches the
    // existing patterns for fin actuator state and Magnus.
    //
    // @req SR-RCS-WIRE-001 SR-RCS-WIRE-002
    if (rcs_model_) {
        const auto& rcs_state = rcs_model_->step(rcs_command_, dt);
        rcs_last_force_body_  = rcs_state.last_force_body_N;
        rcs_last_moment_body_ = rcs_state.last_moment_body_Nm;
    }

    // k1 — also produces the canonical snapshot for this tick. The snapshot
    // carries the thrust the launcher needs as a read-only hint (exit-velocity
    // / T/W trigger evaluation) and the mass derivative we Euler-integrate
    // while the rocket is constrained.
    SimSnapshot snap{};
    StateVector k1 = compute_derivative(state_, t_, effective_cmd, &snap);
    Scalar outer_step_end_t = t_ + dt;
    const std::optional<Scalar> nominal_burnout_time_s =
        nominal_burnout_sim_time_in_interval(t_, outer_step_end_t);
    if (nominal_burnout_time_s.has_value() &&
        *nominal_burnout_time_s > outer_step_end_t) {
        // Accumulated additions of dt may leave the nominal endpoint a few
        // ULPs below an authored event. Equality belongs to burnout, so snap
        // the public boundary to the authored timestamp instead of delaying
        // the event by a whole outer step.
        JIHAD_ASSERT(dynamics::event_times_near(
            *nominal_burnout_time_s, outer_step_end_t));
        outer_step_end_t = *nominal_burnout_time_s;
    }
    // Free-flight accelerometer truth. Launcher-owned ticks replace this
    // below with the acceleration actually executed by the constraint.
    constexpr Scalar kSpecificForceMassFloorKg = Scalar{1e-9};
    if (state_(13) > kSpecificForceMassFloorKg &&
        snap.forces_body.allFinite()) {
        snap.executed_specific_force_body_m_s2 =
            snap.forces_body / state_(13);
        snap.has_executed_specific_force_body = true;
    }

    // ---- J-R7.21.21 — Launch-platform constraint phase (Rule #16) -------
    //
    // While a launcher is attached and has not released, the launcher OWNS
    // the kinematic state (pos/vel/quat/omega) for this tick — the rail
    // (1-DOF), tube (chamber-pressure pulse), tower (hold-down), etc.
    // The dynamics layer still burns propellant + supplies thrust as a
    // read-only hint so the release trigger can fire. On the
    // Releasing→Free transition we apply the additive release event
    // (tip-off omega + exit-velocity error) and hand control back to the
    // RK4 free-flight integrator on the NEXT tick.
    //
    // ``free_body`` never reaches here — ``attach_launcher_model`` detaches
    // it so the legacy free-flight path runs bit-exact (SR-LAUNCH-FREEBODY-001).
    bool launcher_owns_tick = false;
    if (launcher_ && !launcher_released_) {
        launchers::ConstrainedState cstate;
        cstate.pos_ned = state_.segment<3>(0);
        cstate.vel_ned = state_.segment<3>(3);
        cstate.quat = state_.segment<4>(6);
        cstate.omega_body = state_.segment<3>(10);
        cstate.mass_kg = state_(13);
        cstate.thrust_N = snap.thrust;          // hint from k1 diagnostics
        Vector3 nominal_thrust_body_N(snap.thrust, 0.0, 0.0);
        if (thrust_misalignment_pitch_rad_ != Scalar{0} ||
            thrust_misalignment_yaw_rad_ != Scalar{0}) {
            const Scalar cp = std::cos(thrust_misalignment_pitch_rad_);
            const Scalar sp = std::sin(thrust_misalignment_pitch_rad_);
            const Scalar cy = std::cos(thrust_misalignment_yaw_rad_);
            const Scalar sy = std::sin(thrust_misalignment_yaw_rad_);
            nominal_thrust_body_N =
                Vector3(snap.thrust * cp * cy,
                        snap.thrust * sy,
                        -snap.thrust * sp * cy);
        }
        cstate.non_thrust_force_body_N =
            snap.forces_body - nominal_thrust_body_N;
        cstate.support_dynamic_pressure_pa = snap.dynamic_pressure;
        cstate.support_mach = snap.mach;
        cstate.support_aero_reference_area_m2 = aero_->config().S_ref;
        const Scalar support_air_speed_m_s =
            snap.density > Scalar{0} &&
                    snap.dynamic_pressure >= Scalar{0}
                ? std::sqrt(
                      Scalar{2} * snap.dynamic_pressure / snap.density)
                : Scalar{0};
        const Scalar support_dynamic_viscosity_pa_s =
            dynamics::AtmosphereModel::compute_dynamic_viscosity(
                snap.temperature);
        cstate.support_reynolds =
            support_dynamic_viscosity_pa_s > Scalar{0}
                ? snap.density * support_air_speed_m_s *
                      Scalar{1} / support_dynamic_viscosity_pa_s
                : Scalar{0};
        if (aero_->has_launcher_support_axial_table()) {
            cstate.support_axial_coefficient =
                aero_->launcher_support_axial_coefficient(
                    cstate.support_mach, cstate.support_reynolds);
            cstate.has_support_axial_coefficient = true;
        }
        cstate.chamber_pressure_Pa = 0.0;       // not modeled at this tier
        cstate.inertia_body_kg_m2 =
            dynamics_->get_inertia_matrix_from_mass(state_(13));
        cstate.pitch_inertia_kg_m2 = cstate.inertia_body_kg_m2(1, 1);
        cstate.has_full_angular_rhs_hint = true;
        cstate.cg_x_body_m =
            mass_model_
                ? mass_model_->get_cg_location_from_mass(state_(13))
                : dynamics_->get_cg_location(t_);
        // Raj Choice-3 authoring adds xbc_er to the same xbc coordinate used
        // by both the aerodynamic moment transfer and AERO.CPP::x_laun. The
        // existing CP_shift_m wire already carries that per-run authoring
        // input; preserve it as a launcher hint only in the sealed internal
        // reference lane. Public/Monte-Carlo CP scatter is aerodynamic and
        // must not silently change launcher geometry. Generic launchers ignore
        // the hint.
        cstate.recovered_support_arm_offset_m =
            cfg_.reference_compatibility_authorized
                ? aero_->config().CP_shift_m
                : Scalar{0};
        if (cfg_.reference_compatibility_authorized &&
            has_recovered_firing_frame_atmosphere_heading_override_) {
            // The source firing frame is authored by the mission azimuth.
            // Vehicle heading may differ by the aiming offset, so rail×down
            // is not the historical Gi[2] axis.
            const Scalar sine = std::sin(
                recovered_firing_frame_atmosphere_heading_rad_);
            const Scalar cosine = std::cos(
                recovered_firing_frame_atmosphere_heading_rad_);
            cstate.recovered_support_plane_normal_ned =
                Vector3(sine, -cosine, Scalar{0});
            cstate.has_recovered_support_plane_normal = true;
        }
        if (firing_inertial_translation_diagnostic_enabled_) {
            const Vector3& launch_lla = dynamics_->earth().origin_lla();
            JIHAD_ASSERT(launch_lla.allFinite());
            cstate.recovered_firing_inertial_translation_enabled = true;
            cstate.recovered_launch_latitude_rad = launch_lla(0);
            cstate.recovered_launch_altitude_m = launch_lla(2);
            cstate.recovered_firing_azimuth_rad =
                firing_inertial_translation_heading_rad_;
        }
        // Reuse the gravity already evaluated by the active plant for this
        // canonical tick. This prevents launcher support physics and emitted
        // diagnostics from silently consulting different gravity laws.
        cstate.gravity_ned_m_s2 = snap.gravity_ned_m_s2;
        const Matrix3 body_to_ned =
            math::quaternion_to_rotation_matrix(cstate.quat);
        const Vector3 plant_specific_force_ned_m_s2 =
            body_to_ned * snap.forces_body / state_(13);
        cstate.apparent_acceleration_ned_m_s2 =
            k1.segment<3>(3) - cstate.gravity_ned_m_s2 -
            plant_specific_force_ned_m_s2;
        cstate.coriolis_acceleration_enabled =
            dynamics_->config().enable_coriolis_force;
        cstate.centrifugal_acceleration_enabled =
            dynamics_->config().enable_centrifugal_force;
        if (cstate.coriolis_acceleration_enabled ||
            cstate.centrifugal_acceleration_enabled) {
            cstate.frame_angular_velocity_ned_rad_s =
                dynamics_->earth().C_ecef_to_ned() *
                Vector3(0.0, 0.0,
                        dynamics_->earth().rotation_rate_rad_s());
        }
        cstate.propellant_consumed_kg = state_(14);
        cstate.mass_rate_kg_s = -snap.mass_flow;
        cstate.propellant_rate_kg_s = snap.mass_flow;
        bool still_attached = true;
        if (nominal_burnout_time_s.has_value()) {
            // Launcher kinematics are a separate constrained integrator. They
            // must own the same burnout boundary as free flight: advance the
            // powered interval first, install the exact dry mass, then finish
            // the outer tick with zero motor thrust. This avoids correcting
            // only the mass after a full launcher step has already consumed
            // an impossible full-step thrust impulse.
            const Scalar burnout_time_s = *nominal_burnout_time_s;
            const Scalar powered_interval_s = burnout_time_s - t_;
            JIHAD_ASSERT(std::isfinite(powered_interval_s));
            JIHAD_ASSERT(powered_interval_s > Scalar{0});
            still_attached = launcher_->step(
                t_, powered_interval_s, cstate);

            reconcile_prescribed_mass_accounting(burnout_time_s);
            cstate.mass_kg = state_(13);
            cstate.propellant_consumed_kg = state_(14);
            cstate.thrust_N = Scalar{0};
            cstate.mass_rate_kg_s = Scalar{0};
            cstate.propellant_rate_kg_s = Scalar{0};

            if (dynamics::event_time_strictly_before(
                    burnout_time_s, outer_step_end_t)) {
                still_attached = launcher_->step(
                    burnout_time_s,
                    outer_step_end_t - burnout_time_s, cstate);
            }
        } else {
            still_attached = launcher_->step(t_, dt, cstate);
        }

        // The launcher owns this tick: write its constrained kinematics back
        // into the state vector. The release tick (still_attached == false)
        // is also owned — the launcher has already produced the exit state.
        state_.segment<3>(0) = cstate.pos_ned;
        state_.segment<3>(3) = cstate.vel_ned;
        state_.segment<4>(6) = cstate.quat;
        state_.segment<3>(10) = cstate.omega_body;
        if (!cstate.use_free_body_specific_force_for_accelerometer) {
            // Physical default: the launcher owns the realized trajectory on
            // this tick, so report the constraint-realized accelerometer
            // sample rather than k1's unexecuted free-body acceleration:
            //
            //   f_specific = dv/dt - gravity - frame-apparent acceleration.
            const Vector3 executed_acceleration_ned_m_s2 =
                (cstate.vel_ned - last_step_start_state_.segment<3>(3)) / dt;
            const Vector3 executed_specific_force_ned_m_s2 =
                executed_acceleration_ned_m_s2 -
                cstate.gravity_ned_m_s2 -
                cstate.apparent_acceleration_ned_m_s2;
            const Matrix3 executed_body_to_ned =
                math::quaternion_to_rotation_matrix(cstate.quat);
            snap.executed_specific_force_body_m_s2 =
                executed_body_to_ned.transpose() *
                executed_specific_force_ned_m_s2;
            JIHAD_ASSERT(snap.executed_specific_force_body_m_s2.allFinite());
            snap.has_executed_specific_force_body = true;
        } else {
            // Source-compatible rail profile: preserve the canonical k1
            // free-body sample already formed above as forces_body/mass.
            // The launcher reaction still owns trajectory propagation; it is
            // excluded only from this explicitly authored controller input.
            JIHAD_ASSERT(snap.has_executed_specific_force_body);
            JIHAD_ASSERT(snap.executed_specific_force_body_m_s2.allFinite());
        }
        state_(13) += dt * k1(13);
        state_(14) += dt * k1(14);
        t_ = outer_step_end_t;
        reconcile_prescribed_mass_accounting(t_);
        if (nominal_burnout_time_s.has_value()) {
            const Vector3 constrained_specific_force_body_m_s2 =
                snap.executed_specific_force_body_m_s2;
            const bool has_constrained_specific_force =
                snap.has_executed_specific_force_body;
            SimSnapshot endpoint_snap{};
            (void)compute_derivative(
                state_, t_, effective_cmd, &endpoint_snap,
                /*allow_side_effects=*/false);
            endpoint_snap.executed_specific_force_body_m_s2 =
                constrained_specific_force_body_m_s2;
            endpoint_snap.has_executed_specific_force_body =
                has_constrained_specific_force;
            snap = endpoint_snap;
        }
        if (cstate.use_free_body_specific_force_for_accelerometer) {
            snap.executed_specific_force_body_m_s2 =
                snap.forces_body / state_(13);
            JIHAD_ASSERT(
                snap.executed_specific_force_body_m_s2.allFinite());
        }
        launcher_owns_tick = true;

        if (!still_attached) {
            // Releasing → Free: apply the additive release corrections to the
            // exit state, latch the metrics, and hand off to free flight next
            // tick.
            const launchers::ReleaseEvent ev = launcher_->compute_release_event();
            state_.segment<3>(3) +=
                ev.exit_velocity_error;  // NED velocity
            state_.segment<3>(10) +=
                ev.tip_off_omega_body;  // body omega
            launcher_metrics_ = launcher_->release_metrics();
            const Scalar realized_exit_speed_m_s =
                state_.segment<3>(3).norm();
            const Scalar realized_release_omega_rad_s =
                state_.segment<3>(10).norm();
            JIHAD_ASSERT(std::isfinite(realized_exit_speed_m_s));
            JIHAD_ASSERT(realized_exit_speed_m_s >= 0.0);
            JIHAD_ASSERT(
                realized_exit_speed_m_s <=
                launchers::kLauncherExitVelocityMaxMps);
            JIHAD_ASSERT(std::isfinite(realized_release_omega_rad_s));
            JIHAD_ASSERT(realized_release_omega_rad_s >= 0.0);
            JIHAD_ASSERT(
                realized_release_omega_rad_s <=
                launchers::kLauncherTipOffOmegaMaxRadS);
            launcher_metrics_.exit_velocity_mps =
                realized_exit_speed_m_s;
            launcher_metrics_.tip_off_omega_rad_s =
                realized_release_omega_rad_s;
            if (ev.integrator_continuation.mode !=
                launchers::ReleaseIntegratorContinuationMode::None) {
                if (ev.integrator_continuation.mode !=
                    launchers::ReleaseIntegratorContinuationMode::
                        LegacyGillOutputPhase) {
                    JIHAD_THROW_OR_TRAP(std::logic_error(
                        "Simulator: unknown release integrator continuation"));
                }
                const auto& memory = ev.integrator_continuation.memory;
                if (!memory.old_derivative_valid) {
                    JIHAD_THROW_OR_TRAP(std::logic_error(
                        "Simulator: legacy Gill continuation has no boundary "
                        "derivative"));
                }
                for (std::size_t index = 0;
                     index < kRungeKuttaGill4PlantStateSize; ++index) {
                    JIHAD_ASSERT(std::isfinite(memory.auxiliary[index]));
                    JIHAD_ASSERT(
                        std::isfinite(memory.old_derivative[index]));
                }
                release_integrator_continuation_ =
                    ev.integrator_continuation;
                if (firing_inertial_translation_diagnostic_enabled_) {
                    firing_inertial_translation_release_memory_observed_ =
                        ev.integrator_continuation
                            .firing_inertial_translation &&
                        ev.integrator_continuation
                            .firing_inertial_attitude;
                    firing_inertial_translation_release_memory_exact_ =
                        ev.integrator_continuation
                            .firing_inertial_translation &&
                        ev.integrator_continuation
                            .firing_inertial_attitude &&
                        ev.integrator_continuation
                            .position_relative_inertial_m.allFinite() &&
                        ev.integrator_continuation
                            .velocity_inertial_m_s.allFinite() &&
                        ev.integrator_continuation
                            .attitude_body_old_to_inertial_quat.allFinite() &&
                        ev.integrator_continuation
                            .angular_velocity_inertial_old_body_rad_s
                            .allFinite() &&
                        memory.old_derivative_valid;
                }
            }
            launcher_released_ = true;
        }
    }

    if (!launcher_owns_tick) {
        // J-SIM-INTEGRATOR-FIXED-EULER (2026-06-03) — integrator dispatch.
        // The default `Rk4` branch is the legacy hand-rolled 4-stage RK4 —
        // bit-exact pre-J-SIM-INTEGRATOR-FIXED-EULER for every caller
        // that doesn't set `cfg_.integrator_kind = FixedEuler` (Rule #20).
        // `FixedEuler` is a debug aid only (first-order accurate; the
        // operator's Page 4.1 dropdown carries the WIP indicator). Adding
        // rk45 / dop853 requires their own sessions
        // (MOCK_DEBT::simulator-integrator-{rk45,dop853}-pending) — those
        // need adaptive sub-step machinery this branch doesn't have.
        if (release_integrator_continuation_.mode !=
            launchers::ReleaseIntegratorContinuationMode::None) {
            if (release_integrator_continuation_.mode !=
                    launchers::ReleaseIntegratorContinuationMode::
                        LegacyGillOutputPhase ||
                cfg_.integrator_kind != IntegratorKind::Rk4 ||
                cfg_.rk4_continuous_substeps != 1U) {
                JIHAD_THROW_OR_TRAP(std::logic_error(
                    "Simulator: legacy Gill output-phase continuation "
                    "requires one unsplit RK4-configured outer step"));
            }

            // Recovered SUBMATH.CPP::drkg4 / SUBSYS.CPP::om273na ordering:
            //
            //   out(): select force, moment, mass and inertia at the boundary
            //   stage 0: consume the final derivative from the previous step
            //   stages 1..3: reevaluate only the state-dependent RHS
            //
            // `snap` and `k1` are the canonical output-boundary evaluation.
            // Raj freezes the already-transformed inertial force across all
            // four substages, while its body moment remains body-fixed. Mass,
            // inertia and mdot are also boundary values. Gravity, rotating-
            // frame terms, kinematics and Euler cross-products are reevaluated
            // from each substage state by RocketDynamics.
            std::array<Scalar, kRungeKuttaGill4PlantStateSize>
                gill_state{};
            std::array<Scalar, kRungeKuttaGill4PlantStateSize>
                boundary_derivative{};
            const bool use_firing_inertial_translation =
                release_integrator_continuation_
                    .firing_inertial_translation;
            const bool use_firing_inertial_attitude =
                release_integrator_continuation_
                    .firing_inertial_attitude;
            std::optional<FiringInertialTranslationFrame>
                firing_inertial_frame;
            if (use_firing_inertial_translation) {
                firing_inertial_frame.emplace(
                    release_integrator_continuation_.launch_latitude_rad,
                    release_integrator_continuation_.launch_altitude_m,
                    release_integrator_continuation_.firing_azimuth_rad);
            }
            for (std::size_t index = 0;
                 index < kRungeKuttaGill4PlantStateSize; ++index) {
                gill_state[index] =
                    state_(static_cast<Eigen::Index>(index));
                boundary_derivative[index] =
                    k1(static_cast<Eigen::Index>(index));
            }
            if (use_firing_inertial_translation) {
                for (Eigen::Index index = 0; index < 3; ++index) {
                    gill_state[static_cast<std::size_t>(index)] =
                        release_integrator_continuation_
                            .position_relative_inertial_m(index);
                    gill_state[static_cast<std::size_t>(index + 3)] =
                        release_integrator_continuation_
                            .velocity_inertial_m_s(index);
                }
            }
            if (use_firing_inertial_attitude) {
                for (Eigen::Index index = 0; index < 4; ++index) {
                    gill_state[static_cast<std::size_t>(index + 6)] =
                        release_integrator_continuation_
                            .attitude_body_old_to_inertial_quat(index);
                }
                for (Eigen::Index index = 0; index < 3; ++index) {
                    gill_state[static_cast<std::size_t>(index + 10)] =
                        release_integrator_continuation_
                            .angular_velocity_inertial_old_body_rad_s(index);
                }
            }

            const Scalar boundary_time_s = t_;
            const Scalar boundary_mass_kg = state_(13);
            const Scalar boundary_mass_flow_kg_s = snap.mass_flow;
            const Matrix3 boundary_body_to_ned =
                math::quaternion_to_rotation_matrix(
                    state_.segment<4>(6));
            const Vector3 frozen_force_ned_N =
                boundary_body_to_ned * snap.forces_body;
            const Vector3 frozen_physical_accel_ned_m_s2 =
                snap.gravity_ned_m_s2 +
                frozen_force_ned_N / boundary_mass_kg;
            const Vector3 frozen_physical_accel_inertial_m_s2 =
                use_firing_inertial_translation
                    ? firing_inertial_frame
                          ->physical_acceleration_ned_to_inertial(
                              frozen_physical_accel_ned_m_s2,
                              boundary_time_s)
                    : Vector3::Zero();
            if (use_firing_inertial_translation) {
                for (Eigen::Index index = 0; index < 3; ++index) {
                    boundary_derivative[
                        static_cast<std::size_t>(index)] =
                        gill_state[static_cast<std::size_t>(index + 3)];
                    boundary_derivative[
                        static_cast<std::size_t>(index + 3)] =
                        frozen_physical_accel_inertial_m_s2(index);
                }
            }
            const Vector3 frozen_moment_body_Nm = snap.moments_body;
            const Matrix3 recovered_old_to_modern =
                FiringInertialTranslationFrame::
                    recovered_to_modern_axis_mapping();
            const Vector3 frozen_moment_old_body_Nm =
                recovered_old_to_modern.transpose() *
                frozen_moment_body_Nm;
            const Matrix3 boundary_inertia_modern_body_kg_m2 =
                dynamics_->get_inertia_matrix_from_mass(
                    boundary_mass_kg);
            const Matrix3 boundary_inertia_old_body_kg_m2 =
                recovered_old_to_modern.transpose() *
                boundary_inertia_modern_body_kg_m2 *
                recovered_old_to_modern;
            const Matrix3 boundary_inertia_derivative_modern_body_kg_m2_s =
                dynamics_->get_inertia_derivative_from_mass(
                    boundary_mass_kg, boundary_mass_flow_kg_s,
                    dynamics_->config().mass_dry);
            const Matrix3 boundary_inertia_derivative_old_body_kg_m2_s =
                recovered_old_to_modern.transpose() *
                boundary_inertia_derivative_modern_body_kg_m2_s *
                recovered_old_to_modern;
            JIHAD_ASSERT(std::isfinite(boundary_mass_kg));
            JIHAD_ASSERT(boundary_mass_kg > Scalar{0});
            JIHAD_ASSERT(std::isfinite(boundary_mass_flow_kg_s));
            JIHAD_ASSERT(frozen_force_ned_N.allFinite());
            JIHAD_ASSERT(frozen_moment_body_Nm.allFinite());

            const auto recovered_inertial_angular_derivative =
                [&](const std::array<
                        Scalar, kRungeKuttaGill4PlantStateSize>& values) {
                    const Vector4 quaternion(
                        values[6], values[7], values[8], values[9]);
                    const Vector3 omega(
                        values[10], values[11], values[12]);
                    return std::pair<Vector4, Vector3>(
                        dynamics::RocketDynamics::quaternion_derivative(
                            quaternion, omega),
                        dynamics::RocketDynamics::
                            relative_angular_acceleration_body(
                                boundary_inertia_old_body_kg_m2,
                                boundary_inertia_derivative_old_body_kg_m2_s,
                                omega, Vector3::Zero(),
                                frozen_moment_old_body_Nm,
                                dynamics_->config().use_inertia_derivative));
                };
            if (use_firing_inertial_attitude) {
                const auto angular =
                    recovered_inertial_angular_derivative(gill_state);
                for (Eigen::Index index = 0; index < 4; ++index) {
                    boundary_derivative[
                        static_cast<std::size_t>(index + 6)] =
                        angular.first(index);
                }
                for (Eigen::Index index = 0; index < 3; ++index) {
                    boundary_derivative[
                        static_cast<std::size_t>(index + 10)] =
                        angular.second(index);
                }
            }

            auto& gill_memory =
                release_integrator_continuation_.memory;
            refresh_runge_kutta_gill_4_boundary_derivative(
                gill_memory, boundary_derivative,
                kRungeKuttaGill4MassStateIndex);
            refresh_runge_kutta_gill_4_boundary_derivative(
                gill_memory, boundary_derivative,
                kRungeKuttaGill4PropellantConsumedStateIndex);

            const auto frozen_load_derivative =
                [&](const std::array<
                        Scalar, kRungeKuttaGill4PlantStateSize>& values) {
                    const Vector3 pos =
                        use_firing_inertial_translation
                            ? Vector3(state_(0), state_(1), state_(2))
                            : Vector3(values[0], values[1], values[2]);
                    const Vector3 vel =
                        use_firing_inertial_translation
                            ? Vector3(state_(3), state_(4), state_(5))
                            : Vector3(values[3], values[4], values[5]);
                    const Vector4 quat(
                        values[6], values[7], values[8], values[9]);
                    const Vector3 omega(
                        values[10], values[11], values[12]);
                    const Matrix3 substage_body_to_ned =
                        math::quaternion_to_rotation_matrix(quat);
                    const Vector3 frozen_force_body_N =
                        substage_body_to_ned.transpose() *
                        frozen_force_ned_N;
                    const auto d13 = dynamics_->calculate_derivatives(
                        pos, vel, quat, omega, frozen_force_body_N,
                        frozen_moment_body_Nm, boundary_mass_kg,
                        boundary_time_s,
                        /*use_mass_based_inertia=*/true,
                        boundary_mass_flow_kg_s,
                        dynamics_->config().mass_dry,
                        /*xbc=*/0.0,
                        /*preserve_quaternion_norm=*/false);
                    std::array<
                        Scalar, kRungeKuttaGill4PlantStateSize>
                        derivative{};
                    if (use_firing_inertial_attitude) {
                        const auto angular =
                            recovered_inertial_angular_derivative(values);
                        for (Eigen::Index index = 0; index < 4; ++index) {
                            derivative[static_cast<std::size_t>(index + 6)] =
                                angular.first(index);
                        }
                        for (Eigen::Index index = 0; index < 3; ++index) {
                            derivative[static_cast<std::size_t>(index + 10)] =
                                angular.second(index);
                        }
                    } else {
                        for (std::size_t index = 0; index < 13U; ++index) {
                            derivative[index] =
                                d13(static_cast<Eigen::Index>(index));
                        }
                    }
                    if (use_firing_inertial_translation) {
                        for (Eigen::Index index = 0; index < 3; ++index) {
                            derivative[
                                static_cast<std::size_t>(index)] =
                                values[static_cast<std::size_t>(index + 3)];
                            derivative[
                                static_cast<std::size_t>(index + 3)] =
                                frozen_physical_accel_inertial_m_s2(index);
                        }
                    }
                    derivative[13] = boundary_derivative[13];
                    derivative[14] = boundary_derivative[14];
                    return derivative;
                };

            const Scalar gill_interval_s =
                nominal_burnout_time_s.has_value()
                    ? *nominal_burnout_time_s - boundary_time_s
                    : dt;
            JIHAD_ASSERT(std::isfinite(gill_interval_s));
            JIHAD_ASSERT(gill_interval_s > Scalar{0});
            advance_runge_kutta_gill_4(
                gill_state, boundary_derivative, gill_interval_s,
                gill_memory,
                [&](std::size_t,
                    const std::array<
                        Scalar, kRungeKuttaGill4PlantStateSize>& values) {
                    return frozen_load_derivative(values);
                });
            std::size_t state_copy_start = 0U;
            if (use_firing_inertial_translation) {
                FiringInertialTranslationState inertial_state;
                inertial_state.position_relative_inertial_m = Vector3(
                    gill_state[0], gill_state[1], gill_state[2]);
                inertial_state.velocity_inertial_m_s = Vector3(
                    gill_state[3], gill_state[4], gill_state[5]);
                Vector3 position_ned;
                Vector3 velocity_ned;
                firing_inertial_frame->to_ned(
                    inertial_state, boundary_time_s + gill_interval_s,
                    position_ned, velocity_ned);
                state_.segment<3>(0) = position_ned;
                state_.segment<3>(3) = velocity_ned;
                release_integrator_continuation_
                    .position_relative_inertial_m =
                    inertial_state.position_relative_inertial_m;
                release_integrator_continuation_.velocity_inertial_m_s =
                    inertial_state.velocity_inertial_m_s;
                state_copy_start = 6U;
            }
            if (use_firing_inertial_attitude) {
                FiringInertialAngularState inertial_angular_state;
                inertial_angular_state.attitude_body_old_to_inertial_quat =
                    Vector4(gill_state[6], gill_state[7], gill_state[8],
                            gill_state[9]);
                inertial_angular_state
                    .angular_velocity_inertial_old_body_rad_s =
                    Vector3(gill_state[10], gill_state[11], gill_state[12]);
                const Vector4 previous_attitude = state_.segment<4>(6);
                Vector4 attitude_body_to_ned;
                Vector3 angular_velocity_body_relative_ned_rad_s;
                firing_inertial_frame->angular_to_ned(
                    inertial_angular_state,
                    boundary_time_s + gill_interval_s,
                    attitude_body_to_ned,
                    angular_velocity_body_relative_ned_rad_s,
                    &previous_attitude);
                state_.segment<4>(6) = attitude_body_to_ned;
                state_.segment<3>(10) =
                    angular_velocity_body_relative_ned_rad_s;
                release_integrator_continuation_
                    .attitude_body_old_to_inertial_quat =
                    inertial_angular_state
                        .attitude_body_old_to_inertial_quat;
                release_integrator_continuation_
                    .angular_velocity_inertial_old_body_rad_s =
                    inertial_angular_state
                        .angular_velocity_inertial_old_body_rad_s;
                state_copy_start = 13U;
            }
            for (std::size_t index = state_copy_start;
                 index < kRungeKuttaGill4PlantStateSize; ++index) {
                state_(static_cast<Eigen::Index>(index)) =
                    gill_state[index];
            }
            t_ += gill_interval_s;
            if (nominal_burnout_time_s.has_value()) {
                reconcile_prescribed_mass_accounting(t_);
                // The recovered output-phase continuation has now been
                // consumed up to the discontinuity. Its frozen powered loads
                // cannot legally cross into the dry interval, so finish that
                // remainder with an ordinary dry RK4 interval.
                release_integrator_continuation_ =
                    launchers::ReleaseIntegratorContinuation{};
                if (dynamics::event_time_strictly_before(
                        t_, outer_step_end_t)) {
                    const Scalar dry_interval_s = outer_step_end_t - t_;
                    const StateVector dry_k1 = compute_derivative(
                        state_, t_, effective_cmd, nullptr);
                    const StateVector dry_s2 =
                        state_ + Scalar{0.5} * dry_interval_s * dry_k1;
                    const StateVector dry_k2 = compute_derivative(
                        dry_s2, t_ + Scalar{0.5} * dry_interval_s,
                        effective_cmd, nullptr);
                    const StateVector dry_s3 =
                        state_ + Scalar{0.5} * dry_interval_s * dry_k2;
                    const StateVector dry_k3 = compute_derivative(
                        dry_s3, t_ + Scalar{0.5} * dry_interval_s,
                        effective_cmd, nullptr);
                    const StateVector dry_s4 =
                        state_ + dry_interval_s * dry_k3;
                    const StateVector dry_k4 = compute_derivative(
                        dry_s4, outer_step_end_t, effective_cmd, nullptr);
                    state_ += (dry_interval_s / Scalar{6}) *
                              (dry_k1 + Scalar{2} * dry_k2 +
                               Scalar{2} * dry_k3 + dry_k4);
                }
                t_ = outer_step_end_t;
            }
        } else if (cfg_.integrator_kind == IntegratorKind::FixedEuler) {
            // Forward Euler: state_{n+1} = state_n + dt · f(state_n, t_n).
            // k1 is f(state_n, t_n) computed above (with the actuator-update
            // side-effect that the RK4 path uses for k1 too). NaN-safe by
            // construction — if k1 contains NaN, state_ inherits it and the
            // downstream isfinite check on `state_` flags and fails the run.
            if (nominal_burnout_time_s.has_value()) {
                const Scalar burnout_time_s = *nominal_burnout_time_s;
                if (dynamics::event_time_strictly_before(t_, burnout_time_s)) {
                    state_ += (burnout_time_s - t_) * k1;
                }
                t_ = burnout_time_s;
                reconcile_prescribed_mass_accounting(t_);

                if (dynamics::event_time_strictly_before(
                        t_, outer_step_end_t)) {
                    const StateVector post_burnout_k1 = compute_derivative(
                        state_, t_, effective_cmd, nullptr);
                    state_ += (outer_step_end_t - t_) * post_burnout_k1;
                }
                t_ = outer_step_end_t;
            } else {
                state_ += dt * k1;
                t_ += dt;
            }
        } else if (cfg_.integrator_kind == IntegratorKind::Rk45) {
            // J-SIM-INTEGRATOR-RK45 — adaptive RKM4(5) for offline / design
            // preview only (NOT hot-RT). Uses the header-only RkmIntegrator
            // (Stevens, Lewis & Johnson §3.4 eq. 3.4-9). The k1 computed
            // above (with snapshot side-effects) is NOT reused — the
            // integrator re-evaluates the derivative internally with a
            // pure lambda (out_snap=nullptr) so side-effects fire exactly
            // once per Simulator::step() call (on the k1 line above).
            // The integrator sub-steps from t_ to t_+dt, adjusting its
            // internal step size to keep truncation error ≤ tol.
            static const jihad::dynamics::RkmIntegrator rkm{};
            auto deriv = [&](const StateVector& x, Scalar t) -> StateVector {
                return compute_derivative(x, t, effective_cmd, nullptr);
            };
            if (nominal_burnout_time_s.has_value()) {
                const Scalar burnout_time_s = *nominal_burnout_time_s;
                const Scalar left_limit_s =
                    dynamics::event_time_left_limit_s(burnout_time_s);
                auto pre_burnout_deriv =
                    [&](const StateVector& x, Scalar t) -> StateVector {
                    const std::optional<Scalar> propulsion_time_override_s =
                        dynamics::event_time_at_or_after(t, burnout_time_s)
                            ? std::optional<Scalar>{left_limit_s}
                            : std::nullopt;
                    return compute_derivative(
                        x, t, effective_cmd, nullptr,
                        /*allow_side_effects=*/true,
                        propulsion_time_override_s);
                };
                if (dynamics::event_time_strictly_before(
                        t_, burnout_time_s)) {
                    rkm.integrate_to(
                        pre_burnout_deriv, state_, t_, burnout_time_s,
                        burnout_time_s - t_);
                }
                t_ = burnout_time_s;
                reconcile_prescribed_mass_accounting(t_);
                if (dynamics::event_time_strictly_before(
                        t_, outer_step_end_t)) {
                    rkm.integrate_to(
                        deriv, state_, t_, outer_step_end_t,
                        outer_step_end_t - t_);
                } else {
                    t_ = outer_step_end_t;
                }
            } else {
                rkm.integrate_to(deriv, state_, t_, outer_step_end_t, dt);
            }
        } else {
            // RK4 refinement keeps every discrete owner at the outer ``dt``:
            // actuator/RCS/launcher/phase/staging/history are evaluated once.
            // Only the pure free-flight RHS is sub-stepped.  The first k1 is
            // the canonical side-effecting evaluation above; every later
            // derivative call is pure (out_snap=nullptr).
            const std::uint32_t substeps = cfg_.rk4_continuous_substeps;
            const Scalar substep_dt = dt / static_cast<Scalar>(substeps);
            JIHAD_ASSERT(std::isfinite(substep_dt));
            JIHAD_ASSERT(substep_dt > Scalar{0});
            if (!nominal_burnout_time_s.has_value()) {
                StateVector substep_k1 = k1;
                for (std::uint32_t substep = 0U; substep < substeps;
                     ++substep) {
                    if (substep != 0U) {
                        substep_k1 = compute_derivative(
                            state_, t_, effective_cmd, nullptr);
                    }

                    const StateVector s2 =
                        state_ + Scalar{0.5} * substep_dt * substep_k1;
                    const StateVector k2 = compute_derivative(
                        s2, t_ + Scalar{0.5} * substep_dt,
                        effective_cmd, nullptr);

                    const StateVector s3 =
                        state_ + Scalar{0.5} * substep_dt * k2;
                    const StateVector k3 = compute_derivative(
                        s3, t_ + Scalar{0.5} * substep_dt,
                        effective_cmd, nullptr);

                    const StateVector s4 = state_ + substep_dt * k3;
                    const StateVector k4 = compute_derivative(
                        s4, t_ + substep_dt, effective_cmd, nullptr);

                    state_ += (substep_dt / Scalar{6}) *
                              (substep_k1 + Scalar{2} * k2 +
                               Scalar{2} * k3 + k4);
                    t_ += substep_dt;
                }
            } else {
                // Keep the configured RK4 refinement grid, inserting exactly
                // one additional boundary inside the cell that contains
                // burnout. The pre-event cell evaluates propulsion at the
                // left limit; the post-event cell starts at dry mass and zero
                // thrust. Discrete owners still advance once per outer tick.
                const Scalar rk4_start_time_s = t_;
                const Scalar event_aware_substep_s =
                    (outer_step_end_t - rk4_start_time_s) /
                    static_cast<Scalar>(substeps);
                bool outer_k1_available = true;
                bool burnout_pending = true;
                const Scalar burnout_time_s = *nominal_burnout_time_s;

                auto advance_rk4_interval =
                    [&](Scalar interval_end_s,
                        bool right_endpoint_is_pre_burnout) {
                    if (!dynamics::event_time_strictly_before(
                            t_, interval_end_s)) {
                        t_ = interval_end_s;
                        return;
                    }
                    const Scalar interval_s = interval_end_s - t_;
                    const StateVector interval_k1 = outer_k1_available
                        ? k1
                        : compute_derivative(
                              state_, t_, effective_cmd, nullptr);
                    outer_k1_available = false;
                    const StateVector s2 =
                        state_ + Scalar{0.5} * interval_s * interval_k1;
                    const StateVector k2 = compute_derivative(
                        s2, t_ + Scalar{0.5} * interval_s,
                        effective_cmd, nullptr);
                    const StateVector s3 =
                        state_ + Scalar{0.5} * interval_s * k2;
                    const StateVector k3 = compute_derivative(
                        s3, t_ + Scalar{0.5} * interval_s,
                        effective_cmd, nullptr);
                    const StateVector s4 = state_ + interval_s * k3;
                    const std::optional<Scalar> propulsion_time_override_s =
                        right_endpoint_is_pre_burnout
                            ? std::optional<Scalar>{
                                  dynamics::event_time_left_limit_s(
                                      interval_end_s)}
                            : std::nullopt;
                    const StateVector k4 = compute_derivative(
                        s4, interval_end_s, effective_cmd, nullptr,
                        /*allow_side_effects=*/true,
                        propulsion_time_override_s);
                    state_ += (interval_s / Scalar{6}) *
                              (interval_k1 + Scalar{2} * k2 +
                               Scalar{2} * k3 + k4);
                    t_ = interval_end_s;
                };

                for (std::uint32_t substep = 0U; substep < substeps;
                     ++substep) {
                    const Scalar cell_end_s =
                        substep + 1U == substeps
                            ? outer_step_end_t
                            : rk4_start_time_s +
                                  static_cast<Scalar>(substep + 1U) *
                                      event_aware_substep_s;
                    if (burnout_pending && burnout_time_s <= cell_end_s) {
                        advance_rk4_interval(
                            burnout_time_s,
                            /*right_endpoint_is_pre_burnout=*/true);
                        reconcile_prescribed_mass_accounting(
                            burnout_time_s);
                        burnout_pending = false;
                        advance_rk4_interval(
                            cell_end_s,
                            /*right_endpoint_is_pre_burnout=*/false);
                    } else {
                        advance_rk4_interval(
                            cell_end_s,
                            /*right_endpoint_is_pre_burnout=*/false);
                    }
                }
                JIHAD_ASSERT(!burnout_pending);
            }
            // Re-anchor the public/discrete clock to the exact outer boundary.
            // Summing dt/N repeatedly may round differently from one dt add;
            // allowing that rounding into phase/history would defeat the
            // frozen-cadence qualification contract this seam exists for.
            t_ = outer_step_end_t;
        }

    }

    // One fuel authority per propulsion regime. Prescribed tables overwrite
    // the public mass/consumed slots from their analytical cumulative curve on
    // every boundary. Live engines and flow-altering faults have already
    // integrated those slots dynamically and this call is a no-op for them.
    reconcile_prescribed_mass_accounting(t_);
    reconcile_legacy_output_boundary_mass();

    normalize_quaternion();

    // Update flight phase using the new state.
    Vector6 state6;
    state6.segment<3>(0) = state_.segment<3>(0);
    state6.segment<3>(3) = state_.segment<3>(3);
    const Vector3 accel_body = snap.forces_body / std::max(state_(13), 1e-9);

    // ---- R3.x — G-load envelope check.
    //
    // Specific force in body frame, normalised by Earth's surface
    // gravity. Strict-greater-than: a steady 50 g pull does not
    // violate a 50 g envelope, but 50.0001 g does. ``g_load_max <= 0``
    // disables the check (legacy bit-exact path).
    //
    // @req SR-CONS-GLOAD-001
    constexpr Scalar kG = 9.80665;
    const Scalar g_load_now = accel_body.norm() / kG;
    if (g_load_now > peak_g_load_) {
        peak_g_load_ = g_load_now;
        peak_g_load_time_ = t_;
    }
    const bool g_envelope_violation =
        cfg_.g_load_max > 0.0 && g_load_now > cfg_.g_load_max;
    if (g_envelope_violation) {
        g_load_envelope_violated_ = true;
    }

    // ---- Structural-envelope (max-Q) + geofence checks.
    //
    // These are evaluation measurements only. A breach is retained in the
    // report and never enters the flight-phase state machine. Each limit is
    // disabled when its config field is <= 0 (legacy bit-exact — an unset
    // Stage 2.8 changes nothing). Strict-greater-than matches the g-load
    // convention. NaN-safe by construction: a NaN metric makes
    // ``metric > limit`` false, so a poisoned tick never creates a false breach.
    // @req SR-CONS-ENVELOPE-001
    const Scalar q_dyn_pa = snap.dynamic_pressure;
    const Scalar altitude_m = snap.altitude;
    const Scalar pos_north_m = state6(0);
    const Scalar pos_east_m = state6(1);
    const Scalar horizontal_range_m =
        std::sqrt(pos_north_m * pos_north_m + pos_east_m * pos_east_m);
    // Cross-track = horizontal position projected onto the axis perpendicular
    // to the launch azimuth ψ (0 = North, +East); |value| is the lateral
    // deviation the geofence corridor bounds.
    const Scalar heading_rad = cfg_.geofence_reference_heading_rad;
    const Scalar lateral_offset_m =
        std::abs(-pos_north_m * std::sin(heading_rad) +
                 pos_east_m * std::cos(heading_rad));

    if (q_dyn_pa > peak_q_pa_) peak_q_pa_ = q_dyn_pa;
    if (horizontal_range_m > peak_range_m_) peak_range_m_ = horizontal_range_m;
    if (altitude_m > peak_altitude_m_) peak_altitude_m_ = altitude_m;
    if (lateral_offset_m > peak_lateral_m_) peak_lateral_m_ = lateral_offset_m;

    const bool max_q_violation =
        cfg_.max_q_pa > 0.0 && q_dyn_pa > cfg_.max_q_pa;
    const bool geofence_range_violation =
        cfg_.geofence_max_range_m > 0.0 &&
        horizontal_range_m > cfg_.geofence_max_range_m;
    const bool geofence_altitude_violation =
        cfg_.geofence_max_altitude_m > 0.0 &&
        altitude_m > cfg_.geofence_max_altitude_m;
    const bool geofence_lateral_violation =
        cfg_.geofence_lateral_bound_m > 0.0 &&
        lateral_offset_m > cfg_.geofence_lateral_bound_m;
    const bool envelope_violation =
        max_q_violation || geofence_range_violation ||
        geofence_altitude_violation || geofence_lateral_violation;
    if (envelope_violation && !envelope_violated_) {
        envelope_violated_ = true;
        // First-breach wins; priority max_q → range → altitude → lateral.
        if (max_q_violation) {
            envelope_violation_reason_ = 1;
        } else if (geofence_range_violation) {
            envelope_violation_reason_ = 2;
        } else if (geofence_altitude_violation) {
            envelope_violation_reason_ = 3;
        } else {
            envelope_violation_reason_ = 4;
        }
    }

    // ---- J-DIVERGE (root-cause fix) — output-plausibility / divergence guard.
    //
    // The envelope checks above are OPERATOR-configured input bounds (disabled
    // by default). This guard is UNCONDITIONAL and protects against the run
    // producing a physically-impossible OUTPUT — the symptom of the high-Mach
    // aero edge-clamp blowup (forces ∝ V² past a frozen table). It detects:
    //   * the state vector is non-finite (NaN/Inf — numerical instability), or
    //   * dynamic pressure exceeds 10 MPa (≈ Mach 12 in dense air — no
    //     atmospheric flight reaches this; mirrors the input ceiling
    //     schemas.py max_q_pa le=1e7), or
    //   * lateral specific force exceeds 100 g (beyond any real airframe).
    // The thresholds sit far outside any valid trajectory, so a healthy run
    // never trips them (Rule #20 — no golden perturbed by a non-diverging run).
    // NaN-safe: ``x > limit`` is false for NaN, so a poisoned metric is caught
    // by the explicit ``!allFinite()`` arm, never by a spurious comparison.
    // First-breach wins; priority non_finite → q → lateral_g.
    // @req SR-CONS-ENVELOPE-001
    constexpr Scalar kDivergenceMaxDynamicPressurePa = 1.0e7;  // 10 MPa
    constexpr Scalar kDivergenceMaxLateralG = 100.0;
    const Scalar lateral_g_now =
        std::sqrt(accel_body(1) * accel_body(1) +
                  accel_body(2) * accel_body(2)) / kG;
    if (lateral_g_now > peak_lateral_g_) peak_lateral_g_ = lateral_g_now;
    const bool divergence_nonfinite = !state_.allFinite();
    const bool divergence_q = q_dyn_pa > kDivergenceMaxDynamicPressurePa;
    const bool divergence_lateral_g = lateral_g_now > kDivergenceMaxLateralG;
    const bool divergence_violation =
        divergence_nonfinite || divergence_q || divergence_lateral_g;
    // Rule #13 fail-loud: record the divergence (flag + reason) UNCONDITIONALLY
    // so the red output-divergence warning ships even in sandbox mode where the
    // run is allowed to continue past a finite divergence. The failure DECISION
    // below is what the sandbox policy relaxes — not the DETECTION.
    if (divergence_violation && !divergence_detected_) {
        divergence_detected_ = true;
        divergence_reason_ = divergence_nonfinite ? 1 : (divergence_q ? 2 : 3);
    }

    // A non-finite state always fails the simulation (integration cannot
    // continue past NaN/Inf). In strict qualification mode finite extreme
    // divergence also fails; sandbox mode records it and continues.
    const bool divergence_fails_run =
        divergence_violation &&
        (divergence_nonfinite || cfg_.fail_on_output_divergence);
    // J-AIR.GNC.REALIZE.2 — slant range to the engagement target (if the runner
    // set one) drives the range-aware terminal homing handoff. +∞ when unset ⇒
    // the phase manager keeps the altitude-only handoff (legacy/glider path).
    const Scalar range_to_target_m =
        has_terminal_target_
            ? (terminal_target_ned_ -
               Vector3(state6(0), state6(1), state6(2)))
                  .norm()
            : std::numeric_limits<Scalar>::infinity();
    // The flat-NED scalar is height above the launch tangent plane.  It is a
    // valid phase altitude only on the legacy flat path.  In round-Earth mode
    // the trajectory can descend below a high-altitude launch tangent plane
    // while still being kilometres above the local surface; feeding that
    // scalar to the terminal/impact gates would declare Impact and then
    // MissionComplete prematurely.  Consume the same route-aware ground
    // clearance that owns ECEF collision detection so every phase transition
    // has one authoritative vertical datum (Rule #108).  The observable is
    // evaluated from the post-integration state at this phase-update boundary.
    const Scalar flight_phase_altitude_m =
        dynamics_->config().frame_honest_gravity
            ? round_earth_ground_clearance(state_.segment<3>(0))
            : snap.altitude;
    phase_mgr_->update(t_, state6, snap.thrust, accel_body, snap.density,
                        flight_phase_altitude_m,
                        /*vertical_velocity=*/std::nullopt,
                        range_to_target_m);

    if (divergence_fails_run) {
        return false;
    }

    // ---- J-R7.72 — Zarchan Ch.5 airframe short-period fold-in (dt guard) ----
    //
    // Track the peak airframe short-period ω_af = √|M_α| over the flight (worst
    // case ≈ max-Q). M_α = C_mα · q̄ · S_ref · D_body / I_yy is the linearized
    // pitch stiffness (D_body matches compute_state's torqc = q̄·S_ref·D_body).
    // Recomputed only when q̄ sets a new peak — self-limiting: it fires during
    // the ascent to max-Q, then stops once q̄ falls. I_yy comes from `dynamics_`
    // (always present) — the SAME inertia the 6-DOF integration uses (calculate_
    // derivatives, use_mass_based_inertia), so ω_af is consistent with the actual
    // pitch response. The fold-in tightens `integration_step_adequate()` at high
    // dynamic pressure, closing the last deferred fast mode (was
    // MOCK_DEBT::integration-step-airframe-mode).
    if (snap.mach > 0.0 && snap.dynamic_pressure > airframe_peak_q_dyn_) {
        airframe_peak_q_dyn_ = snap.dynamic_pressure;
        const Scalar I_yy =
            dynamics_->get_inertia_matrix_from_mass(snap.mass)(1, 1);
        if (I_yy > 0.0) {
            const Scalar cm_alpha = aero_->cm_alpha_per_rad(snap.mach);
            const Scalar M_alpha = snap.dynamic_pressure * aero_->config().S_ref *
                                   aero_->config().D_body * cm_alpha / I_yy;
            const Scalar omega_af = std::sqrt(std::abs(M_alpha));
            if (std::isfinite(omega_af) &&
                omega_af > airframe_short_period_peak_omega_rad_s_) {
                airframe_short_period_peak_omega_rad_s_ = omega_af;
            }
        }
    }

    // ---- J-R7.7.5.18 — Multi-stage separation hook ----------------------
    //
    // When the mass model carries more than one stage, check whether the
    // active stage's separation trigger has fired at t_; if so, execute
    // the separation and snap state_(13) to the post-jettison total mass
    // so the integrator sees the instantaneous mass discontinuity.
    //
    // Gated on `is_multi_stage()` so single-stage runs are bit-exact with
    // the pre-J-R7.7.5.18 path (their `current_stage_idx_` never advances
    // and `check_separation` always returns false anyway, but the
    // explicit guard keeps the hot path branch-free for legacy callers).
    //
    // Trigger inputs come from the post-RK4 state (altitude / velocity
    // magnitude) because separation should fire on the state the
    // operator's GNC just produced, not the pre-step state.
    //
    // `MassPropertiesModel` is the only live multi-stage state owner.
    // Logical separation conditions come from its signed GNC policy;
    // Vehicle/catalog data carries physical topology only.
    //
    // @req SR-DSN-MULTISTAGE-WIRE-001
    // J-R7.11.2 Phase C — Track separation events so the snapshot can
    // flag them on the tick they fire (UI builds a per-stage timeline).
    bool separation_this_tick = false;
    if (mass_model_ && mass_model_->is_multi_stage()) {
        const Scalar vertical_velocity_now = -state_(5);
        const Scalar qbar_now = snap.dynamic_pressure;
        const int stage_idx_before = mass_model_->current_stage_idx();
        if (mass_model_->check_separation(t_, qbar_now,
                                          vertical_velocity_now)) {
            // J-FAULT.5 hook (a) — consult the separation fault
            // manager BEFORE invoking execute_separation. If any
            // armed injector (D.5 bolt_failure / D.6 fairing_failure /
            // D.7 drop_tank_failure) scope-matches the pending
            // separation_mode, the manager returns true and we skip
            // the event entirely (the lower stage stays attached;
            // the next tick will re-evaluate check_separation +
            // re-suppress as long as the injector remains armed).
            //
            // Bit-exact baseline (Rule #20): when the manager is
            // nullptr the suppression branch is short-circuited and
            // the separation path is byte-identical to pre-J-FAULT.5.
            const int event_stage_idx =
                mass_model_->pending_separation_stage_index(
                    t_, qbar_now, vertical_velocity_now);
            JIHAD_ASSERT(event_stage_idx >= 0);
            const auto pending_mode =
                mass_model_->stage(event_stage_idx)
                    .config()
                    .separation_mode;
            const bool suppressed_by_fault =
                separation_fault_manager_ &&
                separation_fault_manager_->should_suppress_next_separation(
                    t_, pending_mode);
            // J-FAULT.5.WIDER-SWEEP (2026-06-08) — hook (c) dispatch
            // for D.7 drop_tank_failure operator-armed lateral CG
            // offset. Fires AFTER suppression is decided + BEFORE the
            // execute_separation branch (so the mass model carries the
            // permanent shift even if the suppression continues firing
            // on subsequent ticks; the injector's one-shot guard
            // ensures shift_cg is called exactly once per trial).
            //
            // Bit-exact baseline (Rule #20): when suppressed_by_fault
            // is false this branch is skipped entirely; when D.7 is
            // armed but its cg_offset_*_m are zero, the injector's
            // internal guard short-circuits before mutating the mass.
            if (suppressed_by_fault && separation_fault_manager_) {
                separation_fault_manager_->apply_post_suppression_mass_offset(
                    t_, *mass_model_);
            }
            const Scalar separated_mass_before_kg =
                mass_model_->total_separation_mass();
            if (!suppressed_by_fault &&
                mass_model_->execute_separation(
                    t_, qbar_now, vertical_velocity_now)) {
                const Scalar separated_mass_after_kg =
                    mass_model_->total_separation_mass();
                const Scalar jettisoned_mass_kg =
                    separated_mass_after_kg - separated_mass_before_kg;
                JIHAD_ASSERT(std::isfinite(jettisoned_mass_kg));
                JIHAD_ASSERT(jettisoned_mass_kg >= Scalar{0});
                const bool stage_cursor_advanced =
                    mass_model_->current_stage_idx() != stage_idx_before;
                if (stage_cursor_advanced) {
                    // A sequential separation replaces the attached vehicle
                    // with the next full configuration. This also discards any
                    // genuinely unburned propellant still attached to the
                    // departing stage (early separation / mismatched tail).
                    state_(13) = mass_model_->get_mass(t_);
                    if (phase_mgr_ &&
                        mass_model_->current_stage_idx() <
                            mass_model_->num_stages()) {
                        const Scalar next_burnout_s =
                            mass_model_->stage(
                                mass_model_->current_stage_idx()).burn_time();
                        if (next_burnout_s > Scalar{0}) {
                            (void)phase_mgr_->notify_stage_separation(
                                t_, next_burnout_s);
                        }
                    }
                } else {
                    // Fairing/drop-tank/parallel events retain the active
                    // configuration, so subtract only the event-owned body.
                    state_(13) -= jettisoned_mass_kg;
                }
                JIHAD_ASSERT(std::isfinite(state_(13)));
                JIHAD_ASSERT(state_(13) > Scalar{0});
                // The analytical fuel curve remains continuous across a
                // discrete hardware jettison. Move its total-vehicle anchor
                // to the post-event mass so later fuel burn cannot restore the
                // discarded body or overwrite the event with a time model.
                rebase_prescribed_mass_accounting(t_);
                separation_this_tick = true;
                // J-FAULT.5 hook (b) — apply the post-separation
                // angular kick (D.4 asymmetric_separation). The
                // injector is idempotent (armed_ flag) so this
                // only mutates the state vector on the first
                // separation event after t_start_s. The other 3
                // injectors are no-ops here (they only implement
                // hook (a)).
                if (separation_fault_manager_) {
                    separation_fault_manager_->apply_post_separation_kick(
                        t_, state_, state_(13));
                }
                // J-R7.11.13a Phase F.13a — Per-stage aero swap.
                //
                // Re-point `aero_` to the new active stage's model so
                // the next compute_state() call uses the correct
                // CN/CA/CM grids. Bit-exact for single-stage runs
                // (per_stage_aero_ is empty so the branch is skipped)
                // and for Fairing/DropTank events (current_stage_idx_
                // didn't advance so the new index == old index).
                const int new_idx = mass_model_->current_stage_idx();
                if (stage_cursor_advanced && !per_stage_aero_.empty()) {
                    if (new_idx < 0
                        || new_idx >= static_cast<int>(per_stage_aero_.size())
                        || !per_stage_aero_[new_idx]) {
                        JIHAD_THROW_OR_TRAP(std::logic_error(
                            "Simulator::step: per-stage aero vector lost "
                            "index alignment with MassPropertiesModel."));
                    }
                    aero_ = per_stage_aero_[new_idx];
                }
                // J-R7.11.13b Phase F.13b — Per-stage TPS / ablation swap.
                //
                // Same pattern as the aero swap above. When non-empty,
                // re-point ablation_ to the new stage's model. Two
                // book-keeping steps must happen atomically here:
                //
                //   1. **Unwind** the previous stage's ablation-owned
                //      contribution from ``mass_model_->cg_shift_``.
                //      ``shift_cg`` is an ADDITIVE accumulator shared
                //      with fin-loss and other fault-injection effects,
                //      so we cannot
                //      ``reset_cg_shift()`` — that would nuke their
                //      contributions too. Instead we reverse EXACTLY
                //      the delta this tracker records. Result: the
                //      jettisoned TPS-recession offset does not leak
                //      into the surviving stack's CG.
                //   2. **Reset** the tracker to 0 and swap ``ablation_``
                //      to the new stage's model (whose ``state()``
                //      starts fresh) so the tick loop below re-derives
                //      the new stage's delta from its own zero.
                //
                // Pre-J-AUDIT-C8: only step (2) fired. The audit F-ABL-1
                // caught a booster ablation-CG residue leaking through
                // every downstream stage's inertia moment calculation.
                //
                // Guarded regression: test_simulator.cpp
                //   ``SimulatorAblation.PerStageSwapUnwindsPreviousStageCgShift``
                if (stage_cursor_advanced && !per_stage_ablation_.empty()) {
                    if (new_idx < 0
                        || new_idx >= static_cast<int>(per_stage_ablation_.size())) {
                        JIHAD_THROW_OR_TRAP(std::logic_error(
                            "Simulator::step: per-stage ablation vector lost "
                            "index alignment with MassPropertiesModel."));
                    }
                    if (ablation_applied_cg_shift_x_ != 0.0 && mass_model_) {
                        mass_model_->shift_cg(
                            -ablation_applied_cg_shift_x_, 0.0, 0.0);
                    }
                    // A null slot is meaningful: TPS is disabled on the new
                    // active stage. Always swap, including to nullptr, so a
                    // previous stage's model cannot leak past separation.
                    ablation_ = per_stage_ablation_[new_idx];
                    ablation_applied_cg_shift_x_ = 0.0;
                }
                // Per-stage structural geometry follows the same strict
                // index contract. A null slot disables the estimate on the
                // new stage and must replace (not retain) the old model.
                if (stage_cursor_advanced && !per_stage_structural_.empty()) {
                    if (new_idx < 0
                        || new_idx >= static_cast<int>(
                            per_stage_structural_.size())) {
                        JIHAD_THROW_OR_TRAP(std::logic_error(
                            "Simulator::step: per-stage structural vector "
                            "lost index alignment with MassPropertiesModel."));
                    }
                    structural_model_ = per_stage_structural_[new_idx];
                }
                // J-R31-Page12 Layer 6 — Per-stage L_ref recompute after cold
                // staging. When every remaining stage authored axial_length_m,
                // update the active AerodynamicsModel reference length to the
                // sum of the surviving stack (Rule #16 + Rule #32).
                //
                // @req SR-DSN-MULTISTAGE-LENGTH-001
                if (new_idx > stage_idx_before && aero_) {
                    if (const auto rem_len =
                            mass_model_->remaining_authored_axial_length_m()) {
                        aero_->set_reference_length(*rem_len);
                    }
                }
                // J-R7.11.9 Phase F.9 Session 1 — MIRV/PBV deployment.
                //
                // When the stage that just separated had `separation_mode
                // == MIRV`, spawn N payload trajectories from the bus's
                // current state. Each payload gets an offset Δv in a
                // horizontal fan pattern (compute_mirv_fan_dv). After
                // spawn, the payloads propagate independently each tick
                // via the loop further down in step().
                //
                // Pre-Phase-F.9 the MIRV separation_mode silently fell
                // back to Cold (Phase F.8 honest scope). Phase F.9
                // Session 1 lifts that fallback for the MASS event: the
                // bus's mass_dry + mass_propellant still drops via the
                // Cold-mass path in MassPropertiesModel, AND we
                // additionally spawn the payloads here. The two
                // semantics compose cleanly.
                //
                // Session 2 (deferred) wires per-payload telemetry into
                // SimSnapshot; Session 3 (deferred) wires per-payload
                // guidance backends. This Session 1 ships the runtime
                // foundation: spawn + ballistic propagation + impact
                // detection.
                //
                // @req SR-DSN-MULTISTAGE-MIRV-001
                {
                    const auto& sep_stages =
                        mass_model_->stage(event_stage_idx).config();
                    if (sep_stages.separation_mode
                        == dynamics::SeparationMode::MIRV) {
                        const Vector3 bus_pos = state_.segment<3>(0);
                        const Vector3 bus_vel = state_.segment<3>(3);
                        const Scalar half_angle_rad =
                            mirv_half_angle_deg_ * M_PI / 180.0;
                        const auto dvs = jihad::sim::compute_mirv_fan_dv(
                            mirv_payload_count_, bus_vel, mirv_dv_mps_,
                            half_angle_rad);
                        payloads_.reserve(payloads_.size() + dvs.size());
                        for (std::size_t i = 0; i < dvs.size(); ++i) {
                            payloads_.push_back(jihad::sim::PayloadTrajectory::spawn(
                                "Payload " + std::to_string(i + 1),
                                bus_pos, bus_vel, dvs[i], mirv_payload_mass_));
                        }
                    }
                }
            }
        }
    }

    // J-FAULT.4.1 — Recontact tracking tick (Phase 4 sub-session D.1).
    //
    // SIBLING of FinLossModel + PogoModel update calls (see
    // `fin_loss_->update(t_)` at line ~535 + `pogo_->update(t_)` at
    // line ~407 in compute_derivative's canonical k1 branch). DIFFERENT
    // from those two: recontact tracking needs the CURRENT upper-stage
    // world position + velocity + ambient density, so we wire the
    // update here in step() AFTER the post-RK4 state update — the
    // separated body is integrated against the upper stage's freshly-
    // advanced canonical state.
    //
    // The model's `update()` is a no-op when no event is scheduled
    // (the conditional check + the model's own pre-onset guard
    // collapse to a single null-pointer check + a single comparison
    // when the model is absent / inert — Rule #20 bit-exact baseline
    // preserved for the no-event path).
    //
    // The density passed in is the canonical `snap.density` value
    // sampled at the upper-stage altitude — a small approximation
    // because the separated body may be at a slightly different
    // altitude after the first few seconds, but within the declared
    // 20 % error budget of the Rule #34 contract (separated body
    // altitude drift over 60 s typical is << atmospheric scale
    // height of ~8 km).
    //
    // @req SR-DYN-RECONTACT-001
    if (recontact_tracker_) {
        const Vector3 upper_pos = state_.segment<3>(0);
        const Vector3 upper_vel = state_.segment<3>(3);
        recontact_tracker_->update(t_, dt, upper_pos, upper_vel, snap.density);
    }

    // J-FAULT.4.2 — Plume impingement tick (Phase 4 sub-session D.2).
    //
    // SIBLING of the recontact tracker update above (D.1) — runs
    // AFTER it so the separated-body position read below reflects
    // this tick's freshly-integrated state. Order matters: D.1 must
    // run BEFORE D.2 so the plume cone test sees the current body
    // position rather than the previous tick's stale position.
    //
    // Integration with D.1: when the recontact tracker is wired AND
    // active, we pass its `separated_body_position_m()` as the
    // separated-body position to the plume update. When D.1 is NOT
    // wired (no operator-armed recontact event), we pass a sentinel
    // non-finite vector — the plume model's update() short-circuits
    // on the !vec3_is_finite(separated_body_pos) guard (Rule #12
    // NaN-safe) so the model stays effectively inert. The operator
    // can still arm the plume schedule (the captured intent + the
    // reset/audit semantics survive) but no flux is accumulated
    // until a D.1 tracker is also armed.
    //
    // The upper-stage position is the canonical post-step world
    // position; the upper-stage orientation is the canonical post-
    // step quaternion. Both come from the freshly-updated state_
    // vector (mirror of the recontact tracker's data sourcing).
    //
    // The model's `update()` is a no-op when no event is scheduled
    // (the conditional check + the model's own scheduled_.has_value
    // short-circuit collapse to a single null-pointer check when
    // the model is absent — Rule #20 bit-exact baseline preserved
    // for the no-event path).
    //
    // @req SR-DYN-PLUME-001
    if (plume_impingement_model_) {
        const Vector3 upper_pos = state_.segment<3>(0);
        const Vector4 upper_quat = state_.segment<4>(6);
        Vector3 separated_pos;
        if (recontact_tracker_ && recontact_tracker_->is_active()) {
            separated_pos = recontact_tracker_->separated_body_position_m();
        } else {
            // Sentinel — Rule #12 NaN-safe short-circuit in the
            // plume model's update(). The plume model captures the
            // operator's intent but produces no flux until D.1 is
            // also armed (Rule #41 quantity handoff: upper stage
            // ignition event → plume state requires a separated
            // body to impinge on).
            const Scalar nan_v =
                std::numeric_limits<Scalar>::quiet_NaN();
            separated_pos = Vector3{nan_v, nan_v, nan_v};
        }
        plume_impingement_model_->update(
            t_, separated_pos, upper_pos, upper_quat);
    }

    // J-FAULT.4.3 — Post-separation tumble tick (Phase 4 sub-session
    // D.3). SIBLING of the recontact tracker (D.1) + plume impingement
    // (D.2) updates above. Runs AFTER the propulsion advance so the
    // tumble integration sees the canonical sim time + dt for the
    // tick. The tumble model integrates the body-frame angular
    // dynamics independently — no coupling with the upper stage's
    // state (the operator authors the initial angular rate, the
    // damping carries it from there).
    //
    // Rule #20 — null model ⇒ no Simulator state change, bit-exact
    // pre-J-FAULT.4.3 baseline preserved.
    if (tumble_) {
        tumble_->update(t_, dt);
    }

    if (!launcher_owns_tick) {
        // Rule #116 / Rule #108: the public snapshot is the authority that
        // feeds history, TruthNavigation, and downstream GNC on the next
        // scheduler boundary. The side-effecting k1 `snap` above is valid for
        // integrating this step, but after integration it no longer shares the
        // same boundary as t_/pos/vel/quat/mass. Re-evaluate the plant at the
        // finalized endpoint with side effects disabled so all physical fields
        // (forces, moments, aero, thrust, dynamic pressure, specific force)
        // describe the same state the snapshot timestamp advertises.
        SimSnapshot endpoint_snap{};
        (void)compute_derivative(state_, t_, effective_cmd, &endpoint_snap,
                                 /*allow_side_effects=*/false);
        constexpr Scalar kEndpointSpecificForceMassFloorKg = Scalar{1e-9};
        if (state_(13) > kEndpointSpecificForceMassFloorKg &&
            endpoint_snap.forces_body.allFinite()) {
            endpoint_snap.executed_specific_force_body_m_s2 =
                endpoint_snap.forces_body / state_(13);
            endpoint_snap.has_executed_specific_force_body = true;
        }
        snap = endpoint_snap;
    }

    last_snap_ = snap;
    last_snap_.t = t_;                                  // store post-step time
    last_snap_.pos_ned = state_.segment<3>(0);
    last_snap_.vel_ned = state_.segment<3>(3);
    last_snap_.quat = state_.segment<4>(6);
    last_snap_.omega_body = state_.segment<3>(10);
    last_snap_.mass = state_(13);
    // `snap` carried the k1 gravity used at the beginning of this step (and
    // the launcher consumed that exact value). The public/history snapshot is
    // stamped with the post-step state below, so refresh gravity at that same
    // post-step position and mass to avoid a mixed-time physics record.
    last_snap_.gravity_ned_m_s2 =
        dynamics_->gravity_force_ned(last_snap_.pos_ned, last_snap_.mass) /
        last_snap_.mass;
    if (!last_snap_.gravity_ned_m_s2.allFinite()) {
        JIHAD_THROW_OR_TRAP(std::runtime_error(
            "Simulator: post-step plant gravity became non-finite"));
    }
    last_snap_.altitude = -state_(2);  // post-step altitude (NED z-down)
    // J-GEO-ECEF slice 1b-B — recompute the ECEF view from the POST-step
    // launch-NED state so it is consistent with pos_ned/vel_ned above (the
    // copy from `snap` carried the pre-step k1 values). Gated ⇒ flat_ned
    // last_snap stays byte-exact (the fields remain Zero()).
    if (dynamics_->config().frame_honest_gravity) {
        const auto& earth = dynamics_->earth();
        last_snap_.pos_ecef = earth.ned_to_ecef(last_snap_.pos_ned);
        last_snap_.vel_ecef =
            earth.C_ecef_to_ned().transpose() * last_snap_.vel_ned;
        update_round_earth_verticals(last_snap_);
    }
    last_snap_.flight_phase = static_cast<int>(phase_mgr_->phase());
    last_snap_.tuning_version = tuning_version_;

    // ── J-FAULT.9.2 (H.2 math_nan, Phase 9, 2026-06-07) ──
    //
    // Corrupt one SimSnapshot field with NaN at `t_start_s`. The
    // corrupted snapshot is what (a) goes into the history log + (b)
    // is read by downstream EKF/control callers via `last_snap()`,
    // so the NaN reaches every consumer that doesn't isfinite-guard
    // its inputs. Tests Rule #12 sanitisation barriers end-to-end.
    //
    // Bit-exact baseline (Rule #20): the manager is null + the
    // injector is is_active==false until t crosses t_start_s. The
    // injector is one-shot (fires once then no-ops forever) so
    // re-running the same trial gives the same NaN at the same tick.
    if (fcs_fault_manager_) {
        fcs_fault_manager_->apply_state_corruption(t_, last_snap_);
    }

    // J-R7.11.9 Phase F.9 Session 1 — Propagate active payloads.
    //
    // Each spawned MIRV/PBV payload runs ballistic + drag forward by
    // `dt` (the same dt the primary trajectory just used). We sample
    // the atmospheric density at each payload's altitude — the
    // payloads can be at different altitudes than the bus if the
    // deployment Δv had vertical component.
    //
    // Skipping inactive (impacted or pre-spawn) payloads is cheap —
    // PayloadTrajectory::step() early-returns. The whole loop is a
    // no-op when payloads_ is empty (the common single-trajectory case).
    //
    // Impact times are stamped here (PayloadTrajectory itself only
    // knows local state, not the Simulator's wall clock t_).
    //
    // @req SR-DSN-MULTISTAGE-MIRV-001
    if (!payloads_.empty()) {
        for (auto& payload : payloads_) {
            if (!payload.active || payload.impacted) continue;
            const Scalar rho_payload = atmosphere_
                ? atmosphere_->get_properties(
                      atmosphere_altitude_msl(payload.pos_ned)).density
                : 1.225;
            const bool was_active = payload.active;
            payload.step(cfg_.dt, rho_payload, mirv_payload_cd_a_);
            // If the step latched the impact, stamp the global time.
            if (was_active && !payload.active && payload.impacted) {
                payload.impact_time = t_;
            }
        }
    }

    // J-R7.11.2 Phase C — Per-stage telemetry from MassPropertiesModel.
    // Single-stage rockets keep current_stage=0, num_stages=1 (legacy
    // bit-exact); multi-stage rockets expose live per-stage state so
    // the UI can render a timeline + per-stage badges.
    //
    // @req SR-DSN-MULTISTAGE-TELEMETRY-001
    if (mass_model_) {
        const auto mps = mass_model_->get_properties(t_);
        // `current_stage` in MassPropertiesSnapshot is 1-indexed;
        // SimSnapshot exposes 0-indexed for parity with array
        // semantics (operator interprets as "currently firing stage
        // index in [0, num_stages)").
        last_snap_.current_stage = static_cast<int>(mps.current_stage) - 1;
        last_snap_.num_stages = static_cast<int>(mps.num_stages);
        last_snap_.stage_propellant_remaining_kg =
            static_cast<Scalar>(mps.stage_propellant_remaining_kg);
        if (prescribed_mass_accounting_active_ &&
            mass_model_->num_stages() == 1) {
            const auto exact_remaining =
                prescribed_propellant_remaining_at(t_);
            JIHAD_ASSERT(exact_remaining.has_value());
            JIHAD_ASSERT(std::isfinite(*exact_remaining));
            JIHAD_ASSERT(*exact_remaining >= Scalar{0});
            last_snap_.stage_propellant_remaining_kg = *exact_remaining;
        }
        last_snap_.stage_burn_time_remaining_s =
            static_cast<Scalar>(mps.stage_burn_time_remaining_s);
        last_snap_.total_separated_mass_kg =
            static_cast<Scalar>(mps.separated_mass);
        last_snap_.stage_separation_event = separation_this_tick;
    }

    // ---- J-R7.7.5.24 — StructuralModel envelope check (Rule #16 wire).
    //
    // Runs only when the rocket carries a non-zero ``geometry.wall_thickness_m``
    // (see ``rocket_simulator_factory``). Pure function of spec + loads —
    // no state, no allocation, no exception in the hot path. The result
    // Rigid-body resultants are useful reduced-order telemetry but are NOT
    // internal loads at a structural cut. They are therefore passed with
    // section_resultants_qualified=false; the model emits raw stresses but
    // refuses to create a material margin or failure verdict from them.
    //
    // @req SR-STR-WIRE-001
    // The force/moment snapshot was evaluated before a cold-stage handoff.
    // On the separation row it therefore belongs to neither a clean booster
    // nor a clean upper-stage structural cut. Leave that single row disabled
    // instead of combining old-step resultants with the newly selected wall.
    if (structural_model_ && !separation_this_tick) {
        const Vector3 M = snap.moments_body;
        const Scalar bending_M_lat = std::sqrt(M(1) * M(1) + M(2) * M(2));
        jihad::dynamics::StructuralLoads loads;
        loads.dynamic_pressure_pa = snap.dynamic_pressure;
        loads.angle_of_attack_rad = snap.alpha;
        loads.axial_g = static_cast<Scalar>(accel_body(0) / kG);
        loads.lateral_g = static_cast<Scalar>(
            std::sqrt(accel_body(1) * accel_body(1) +
                      accel_body(2) * accel_body(2)) / kG);
        const Vector3 F = snap.forces_body;
        loads.axial_force_N = F(0);
        loads.bending_moment_Nm = bending_M_lat;
        loads.torsional_moment_Nm = M(0);
        loads.section_resultants_qualified = false;
        const auto check = structural_model_->check_envelope(loads);
        last_snap_.structural_enabled = true;
        last_snap_.structural_estimate_advisory =
            !check.stress_margin_available;
        last_snap_.structural_margin_available =
            check.stress_margin_available;
        last_snap_.bending_stress_margin =
            check.stress_margin_available ? check.stress_margin : Scalar{0.0};
        last_snap_.structural_envelope_violated = check.envelope_violated;
        last_snap_.axial_stress_pa = check.axial_stress_pa;
        last_snap_.bending_stress_pa = check.bending_stress_pa;
        last_snap_.torsional_shear_pa = check.torsional_shear_pa;
        last_snap_.combined_von_mises_stress_pa =
            check.von_mises_stress_pa;
        last_snap_.structural_wall_thickness_m =
            structural_model_->spec().wall_thickness_m;
        last_snap_.structural_outer_radius_m =
            structural_model_->spec().tube_outer_radius_m;
        last_snap_.structural_stage_index = current_stage_idx();
    }
    // else: structural_enabled stays false (default) — legacy bit-exact path.

    // ---- R3.8.9 — Spin decay + Sg telemetry tick.
    // Active only in Spin mode. Forward-Euler integration of
    //   dω_spin / dt = (C_lp · q · S_ref · D / I_x) · ω_spin
    // gives a stable trajectory because C_lp is conventionally negative
    // (damping) and the time constant (typically 10–100 s) is well
    // separated from the simulator dt (1–10 ms). We also evaluate the
    // Murphy stability factor each tick so the wizard can render Sg-vs-time
    // for spin-stabilised flights.
    //
    // @req SR-AER-SPIN-005
    if (mode_ == StabilizationMode::Spin && spin_model_) {
        dynamics::SpinStabilizationInputs sin{};
        sin.omega_spin_rad_s    = spin_omega_rad_s_;
        sin.airspeed_m_s        = (last_snap_.vel_ned - cfg_.wind_ned).norm();
        sin.dynamic_pressure_pa = last_snap_.dynamic_pressure;
        sin.sideslip_rad        = last_snap_.beta;
        // Applied transverse torques (precession driver) are not
        // currently surfaced from the EOM — we leave them at 0 so the
        // model's precession output stays consistent with its zero-input
        // path. This is fine for the headline acceptance (Magnus-bend +
        // spin-decay + Sg). A future R3.8.9 follow-up can route the
        // body-Y/Z aero moments here for full precession coupling.
        sin.applied_torque_y_Nm = 0.0;
        sin.applied_torque_z_Nm = 0.0;

        const auto sout = spin_model_->evaluate(sin);
        spin_stability_factor_sg_ = sout.stability_factor_sg;
        // Forward-Euler spin decay. Negative ``spin_decay_rate_rad_s2``
        // (typical for C_lp < 0) shrinks the spin rate every tick.
        spin_omega_rad_s_ += dt * sout.spin_decay_rate_rad_s2;
        if (spin_omega_rad_s_ < 0.0) {
            // Non-physical; clamp at 0. Avoids the model's
            // ``magnus_force_body`` flipping sign once the rate crosses
            // through zero (which would imply reverse spin).
            spin_omega_rad_s_ = 0.0;
        }
    }

    // ---- R3.8.8 — TPS ablation tick (Rule #1: only honest if it moves
    // the trajectory). We compute the stagnation heat flux from the
    // current density + airspeed via Sutton-Graves and the wall
    // temperature from Anderson's stagnation-temperature relation, hand
    // them to ``AblationModel::step``, and propagate the resulting
    // body-X CG shift into the mass model so the very next step()'s
    // moment calculation sees the new CG.
    //
    // The cumulative shift lives in ``ablation_->state().cg_shift_x_m``;
    // we apply only the per-tick *delta* because ``shift_cg`` is
    // additive. Otherwise the CG would migrate by the entire history at
    // every step and the rocket would fail every parity test in 200 ms.
    //
    // @req SR-AER-ABL-003
    if (ablation_) {
        const Scalar v_air_mag =
            (last_snap_.vel_ned - cfg_.wind_ned).norm();
        const Scalar q_stag =
            dynamics::ThermalModel::sutton_graves_flux(
                last_snap_.density, v_air_mag,
                active_ablation_nose_radius_m());
        // Wall temperature = freestream stagnation T. The model's
        // charring threshold is checked internally; we just hand over
        // the physically-correct T_stag derived from the current Mach.
        const Scalar t_wall =
            (last_snap_.mach > 0.0)
                ? dynamics::HighMachAero::stagnation_temperature_K(
                      last_snap_.temperature, last_snap_.mach)
                : last_snap_.temperature;

        dynamics::AblationStepInputs abl_in;
        abl_in.stagnation_heat_flux_W_m2 = q_stag;
        abl_in.surface_temperature_K = t_wall;
        ablation_->step(abl_in, dt);

        // Apply the *delta* CG shift since the previous tick.
        const Scalar new_shift = ablation_->state().cg_shift_x_m;
        const Scalar delta_shift = new_shift - ablation_applied_cg_shift_x_;
        if (delta_shift != 0.0 && mass_model_) {
            mass_model_->shift_cg(delta_shift, 0.0, 0.0);
        }
        ablation_applied_cg_shift_x_ = new_shift;
    }

    maybe_log_history();

    // Termination checks.
    const bool round_earth_ground =
        dynamics_->config().frame_honest_gravity;
    // Raj v4 SUBSYS.CPP authoring semantics: after 100 s, the first state
    // below the target-altitude shell is the terminal state used by the
    // launcher correction loop.  The old solver stopped on that tick; it did
    // not spend the rest of its 1000 s safety horizon accumulating history.
    // finalize(..., 1.0) preserves that exact full-tick state while forcing a
    // terminal history row even when history_min_dt rate-limited the endpoint.
    if (cfg_.stop_on_descending_altitude_shell) {
        if (!round_earth_ground || !last_snap_.has_geodetic_altitude ||
            !std::isfinite(last_snap_.geodetic_altitude_m)) {
            JIHAD_THROW_OR_TRAP(std::runtime_error(
                "Simulator: descending altitude-shell termination requires "
                "finite ECEF geodetic altitude telemetry"));
        }
        // The shell observable must come from the selected Earth profile.
        // FiringFrameJ2 reproduces SUBSYS.CPP::NED_function altitude; using
        // canonical WGS-84 HAE here while atmosphere/gravity use the recovered
        // profile moves the BL5T1 terminal event by one or more 0.01 s ticks.
        // WGS-84 J2 retains canonical HAE.  This is event physics, not a
        // reporting substitution (Rules #108/#116).
        const Scalar shell_altitude_m =
            dynamics_->config().gravity_model ==
                    dynamics::GravityModel::FiringFrameJ2
                ? atmosphere_altitude_msl(last_snap_.pos_ned)
                : last_snap_.geodetic_altitude_m;
        if (!std::isfinite(shell_altitude_m)) {
            JIHAD_THROW_OR_TRAP(std::runtime_error(
                "Simulator: descending altitude-shell observable became "
                "non-finite"));
        }
        if (last_snap_.t > cfg_.descending_altitude_shell_min_time_s &&
            shell_altitude_m < cfg_.descending_altitude_shell_hae_m) {
            finalize_last_step_at_fraction(Scalar{1});
            return false;
        }
    }
    if (cfg_.stop_on_ground_impact && round_earth_ground &&
        last_snap_.has_geodetic_altitude) {
        const Scalar clearance_after_m = last_snap_.ground_clearance_m;
        if (clearance_after_m >
            kRoundEarthGroundSurfaceEqualityToleranceM) {
            ecef_ground_departed_ = true;
        } else if (ecef_ground_departed_ && clearance_after_m <= Scalar{0}) {
            // WGS-84/HAE ground crossing. Unlike the flat legacy branch below,
            // this is the configured geodetic surface (route-aware terrain
            // when supplied, otherwise the legacy constant HAE shell), not the
            // launch tangent plane. A fixed-iteration bisection finds the first
            // bracketed crossing and finalize_last_step_at_fraction keeps
            // state, snapshot, ECEF view, history, and clock consistent.
            const Scalar clearance_before_m = round_earth_ground_clearance(
                last_step_start_snap_.pos_ned);
            if (clearance_before_m < Scalar{0}) {
                JIHAD_THROW_OR_TRAP(std::logic_error(
                    "Simulator: ECEF ground detector observed an unbracketed "
                    "below-ground step after departure"));
            }
            const Scalar impact_fraction =
                find_round_earth_ground_crossing_fraction(
                    last_step_start_snap_, last_snap_);
            finalize_last_step_at_fraction(impact_fraction);
            return false;
        }
    } else if (cfg_.stop_on_ground_impact && !round_earth_ground) {
        const Scalar clearance_after_m =
            last_snap_.altitude - cfg_.ground_altitude_m;
        if (clearance_after_m >
            kRoundEarthGroundSurfaceEqualityToleranceM) {
            flat_ground_departed_ = true;
        } else if (flat_ground_departed_ &&
                   clearance_after_m <= Scalar{0}) {
            const Scalar clearance_before_m =
                last_step_start_snap_.altitude - cfg_.ground_altitude_m;
            if (clearance_before_m < Scalar{0}) {
                JIHAD_THROW_OR_TRAP(std::logic_error(
                    "Simulator: flat ground detector observed an unbracketed "
                    "below-ground step after departure"));
            }
            const Scalar step_duration_s =
                last_snap_.t - last_step_start_snap_.t;
            if (!std::isfinite(step_duration_s) ||
                step_duration_s <= Scalar{0}) {
                JIHAD_THROW_OR_TRAP(std::logic_error(
                    "Simulator: flat ground crossing has invalid step duration"));
            }
            Scalar lo = Scalar{0};
            Scalar hi = Scalar{1};
            for (int iteration = 0;
                 iteration < kRoundEarthGroundRootIterations; ++iteration) {
                const Scalar mid = Scalar{0.5} * (lo + hi);
                const RelativeKinematicSample mid_state =
                    cubic_hermite_relative_state(
                        last_step_start_snap_.pos_ned,
                        last_step_start_snap_.vel_ned,
                        last_snap_.pos_ned, last_snap_.vel_ned,
                        step_duration_s, mid);
                if (!mid_state.valid) {
                    JIHAD_THROW_OR_TRAP(std::runtime_error(
                        "Simulator: flat ground Hermite interpolation failed"));
                }
                const Scalar clearance_mid_m =
                    -mid_state.position(2) - cfg_.ground_altitude_m;
                if (clearance_mid_m > Scalar{0}) {
                    lo = mid;
                } else {
                    hi = mid;
                }
            }
            finalize_last_step_at_fraction(hi);
            return false;
        }
    }
    if (phase_mgr_->phase() == dynamics::FlightPhase::SafeMode) {
        return false;
    }
    // FP-tolerant duration check: stop when within 0.5*dt of the limit so the
    // loop ends at t_ ≈ duration instead of overshooting by one step.
    if (t_ + 0.5 * cfg_.dt >= cfg_.duration) return false;
    return true;
}

// ===========================================================================
// Run loop
// ===========================================================================
void Simulator::run(ControlFn control_fn) {
    const std::array<Scalar, 4> zero_cmd{0.0, 0.0, 0.0, 0.0};
    while (true) {
        const auto cmd = control_fn ? control_fn(last_snap_) : zero_cmd;
        if (!step(cmd)) break;
    }
}

bool Simulator::run_interruptible(
    ControlFn control_fn, const RunCancellationToken& cancellation) {
    const std::array<Scalar, 4> zero_cmd{0.0, 0.0, 0.0, 0.0};
    while (true) {
        if (cancellation.cancellation_requested()) {
            return false;
        }
        const auto cmd = control_fn ? control_fn(last_snap_) : zero_cmd;
        if (!step(cmd)) {
            return true;
        }
    }
}

// ===========================================================================
// R4.0 — Operator-in-the-loop command channel
// ===========================================================================

// Per-fin clip in radians (±π/2). Keeps the actuator model in its
// analytic linear-aero envelope; tighter command-side limits are
// enforced upstream in the WS / endpoint layer.
namespace {
constexpr Scalar kFinClipRad = 1.5707963267948966;  // π/2

inline Scalar clip(Scalar x, Scalar lo, Scalar hi) noexcept {
    return x < lo ? lo : (x > hi ? hi : x);
}

inline std::array<Scalar, 4> clip_fins(
    const std::array<Scalar, 4>& cmd) noexcept {
    return {
        clip(cmd[0], -kFinClipRad, kFinClipRad),
        clip(cmd[1], -kFinClipRad, kFinClipRad),
        clip(cmd[2], -kFinClipRad, kFinClipRad),
        clip(cmd[3], -kFinClipRad, kFinClipRad),
    };
}
}  // namespace

const char* to_string(ControlMode m) noexcept {
    switch (m) {
        case ControlMode::Auto:   return "Auto";
        case ControlMode::Manual: return "Manual";
        case ControlMode::Hybrid: return "Hybrid";
    }
    return "Unknown";
}

void Simulator::set_fin_command(
    const std::array<Scalar, 4>& fin_cmd_rad) noexcept {
    manual_fin_override_ = clip_fins(fin_cmd_rad);
}

// J-R7.11.13a Phase F.13a — Per-stage aerodynamic models setter.
//
// Python builds one AerodynamicsModel for every active configuration and
// passes a complete list whose indexes match MassPropertiesModel stages.
// Slot N is consulted when separation advances the mass-model cursor to N.
// An empty list retains the legacy single-model path. A non-empty list is a
// strict contract, and its current slot is activated immediately.
//
// @req SR-DSN-MULTISTAGE-AERO-001
void Simulator::set_per_stage_aero_models(
    std::vector<std::shared_ptr<dynamics::AerodynamicsModel>> models) {
    if (models.empty()) {
        per_stage_aero_.clear();
        return;
    }
    if (!mass_model_) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "Simulator::set_per_stage_aero_models: non-empty model vector "
            "requires a MassPropertiesModel."));
    }
    if (models.size() != static_cast<std::size_t>(mass_model_->num_stages())) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "Simulator::set_per_stage_aero_models: model count must equal "
            "MassPropertiesModel::num_stages()."));
    }
    for (const auto& model : models) {
        if (!model) {
            JIHAD_THROW_OR_TRAP(std::invalid_argument(
                "Simulator::set_per_stage_aero_models: null stage model."));
        }
    }
    per_stage_aero_ = std::move(models);
    const int current_idx = mass_model_->current_stage_idx();
    if (current_idx < 0
        || current_idx >= static_cast<int>(per_stage_aero_.size())) {
        JIHAD_THROW_OR_TRAP(std::logic_error(
            "Simulator::set_per_stage_aero_models: invalid current stage "
            "index from MassPropertiesModel."));
    }
    // Activate slot 0 immediately.  This makes stage-0 wizard table/fin/CA
    // selections real instead of leaving them dormant until a separation.
    aero_ = per_stage_aero_[static_cast<std::size_t>(current_idx)];
}

// ----- J-R-AERO-1-WIRE (F-AERO-1 follow-up) -----------------------------
//
// Forwards to the currently-active aero model (multi-stage aware: after a
// separation event `aero_` is re-pointed to the new stage's model, so the
// counter we surface is always the live one). Returns 0 when `aero_` is
// null (defensive — every real ctor takes a non-null aero, but the
// IdealAero constexpr-default test fixture may not).
//
// Rule #45 (encapsulated globals): the counter lives on `AerodynamicsModel`
// (instance-owned), not in a static global; this accessor just forwards.
std::uint64_t Simulator::aero_envelope_exceeded_count() const noexcept {
    if (!aero_) {
        return 0;
    }
    return aero_->envelope_exceeded_count();
}

void Simulator::reset_aero_envelope_exceeded_count() const noexcept {
    if (aero_) {
        aero_->reset_envelope_exceeded_count();
    }
}

// J-R7.11.13b Phase F.13b — Per-stage TPS / ablation models setter.
//
// Mirror of `set_per_stage_aero_models`. The Python side builds one
// AblationModel per stage (when the catalog ships per-stage TPS
// metadata — typically the warhead carries a distinct nose-cone
// thickness + material from the booster) and passes them here. The
// simulator re-points `ablation_` to `per_stage_ablation_[idx]` on
// each successful separation event.
//
// Empty list = single-stage / no per-stage TPS = bit-exact pre-
// Phase-F.13b (the swap branch is skipped).
//
// @req SR-DSN-MULTISTAGE-THERMAL-001
void Simulator::set_per_stage_ablation_models(
    std::vector<std::shared_ptr<dynamics::AblationModel>> models,
    std::vector<Scalar> nose_radii_m,
    std::vector<Scalar> tps_thicknesses_m,
    std::vector<AblationMaterialKind> material_kinds) {
    if (models.empty()) {
        per_stage_ablation_.clear();
        per_stage_ablation_nose_radius_m_.clear();
        per_stage_ablation_tps_thickness_m_.clear();
        per_stage_ablation_material_kind_.clear();
        return;
    }

    const std::size_t count = models.size();
    if (mass_model_
        && count != static_cast<std::size_t>(mass_model_->num_stages())) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "Simulator::set_per_stage_ablation_models: model count must "
            "match MassPropertiesModel stage count."));
    }

    if (nose_radii_m.empty()) {
        nose_radii_m.assign(count, cfg_.nose_radius_m);
    }
    if (tps_thicknesses_m.empty()) {
        // Legacy one-argument callers did not carry report metadata. Zero is
        // an explicit "unspecified" sentinel and is never consumed by the
        // physics; production callers always provide the bounded values.
        tps_thicknesses_m.assign(count, 0.0);
    }
    if (material_kinds.empty()) {
        material_kinds.assign(count, AblationMaterialKind::Unspecified);
    }
    if (nose_radii_m.size() != count
        || tps_thicknesses_m.size() != count
        || material_kinds.size() != count) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "Simulator::set_per_stage_ablation_models: metadata vectors "
            "must be empty or index-aligned with models."));
    }

    for (std::size_t idx = 0; idx < count; ++idx) {
        physical_envelope::assert_vehicle_thermal_nose_radius_m(
            nose_radii_m[idx]);
        const Scalar thickness_mm = tps_thicknesses_m[idx] * Scalar{1000.0};
        if (tps_thicknesses_m[idx] != 0.0
            && (!std::isfinite(tps_thicknesses_m[idx])
                || thickness_mm
                       < physical_envelope::kVehicleThermalTpsThicknessMinMm
                || thickness_mm
                       > physical_envelope::kVehicleThermalTpsThicknessMaxMm)) {
            JIHAD_THROW_OR_TRAP(std::invalid_argument(
                "Simulator::set_per_stage_ablation_models: TPS thickness "
                "must be in [0.001, 0.05] m."));
        }
    }

    per_stage_ablation_ = std::move(models);
    per_stage_ablation_nose_radius_m_ = std::move(nose_radii_m);
    per_stage_ablation_tps_thickness_m_ = std::move(tps_thicknesses_m);
    per_stage_ablation_material_kind_ = std::move(material_kinds);

    const int active_idx = current_stage_idx();
    if (active_idx < 0
        || active_idx >= static_cast<int>(per_stage_ablation_.size())) {
        JIHAD_THROW_OR_TRAP(std::logic_error(
            "Simulator::set_per_stage_ablation_models: active stage index "
            "is outside the configured vector."));
    }
    if (ablation_applied_cg_shift_x_ != 0.0 && mass_model_) {
        mass_model_->shift_cg(-ablation_applied_cg_shift_x_, 0.0, 0.0);
    }
    // Activate stage zero (or the current stage if configured mid-run)
    // immediately. Pre-fix, a per-stage-only request with the rocket-level
    // toggle off remained inert until the first separation event.
    ablation_ = per_stage_ablation_[static_cast<std::size_t>(active_idx)];
    ablation_applied_cg_shift_x_ = 0.0;
}

// J-R7.11.9 Phase F.9 Session 1 — MIRV/PBV setters.
//
// Operator tunes the deployment fan: how many payloads, how much Δv,
// the fan half-angle, per-payload mass + drag area. Defaults match a
// tactical MIRV bus; the wizard's Phase F.14 Advanced staging block
// will surface these knobs in Session 3 (the wire follow-up).
//
// @req SR-DSN-MULTISTAGE-MIRV-001
void Simulator::set_mirv_payload_count(std::size_t count) noexcept {
    // Clamp to documented limits (see payload_trajectory.hpp).
    if (count < jihad::sim::kMirvPayloadMin) count = jihad::sim::kMirvPayloadMin;
    if (count > jihad::sim::kMirvPayloadMax) count = jihad::sim::kMirvPayloadMax;
    mirv_payload_count_ = count;
}

void Simulator::set_mirv_dv_mps(Scalar dv_mps) noexcept {
    if (dv_mps < 0.0) dv_mps = 0.0;
    if (dv_mps > 50.0) dv_mps = 50.0;  // operational cold-gas ceiling
    mirv_dv_mps_ = dv_mps;
}

void Simulator::set_mirv_half_angle_deg(Scalar deg) noexcept {
    if (deg < 0.0) deg = 0.0;
    if (deg > 60.0) deg = 60.0;  // beyond 60° the fan wraps backward
    mirv_half_angle_deg_ = deg;
}

void Simulator::set_mirv_payload_cd_a(Scalar cd_a) noexcept {
    if (cd_a < 0.0) cd_a = 0.0;
    mirv_payload_cd_a_ = cd_a;
}

void Simulator::set_mirv_payload_mass(Scalar mass) noexcept {
    if (mass < 1.0) mass = 1.0;  // physically meaningful lower bound
    mirv_payload_mass_ = mass;
}

// J-R7.7.5.24 — attach optional StructuralModel for the bending-stress
// envelope check. Pass nullptr to disable (legacy bit-exact path).
//
// @req SR-STR-WIRE-001
void Simulator::set_structural_model(
    std::unique_ptr<dynamics::StructuralModel> model) noexcept {
    structural_model_ = std::shared_ptr<dynamics::StructuralModel>(
        std::move(model));
    per_stage_structural_.clear();
}

void Simulator::set_per_stage_structural_models(
    std::vector<std::shared_ptr<dynamics::StructuralModel>> models) {
    if (models.empty()) {
        per_stage_structural_.clear();
        structural_model_.reset();
        return;
    }
    if (!mass_model_) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "Simulator::set_per_stage_structural_models: non-empty vector "
            "requires a MassPropertiesModel."));
    }
    if (models.size()
        != static_cast<std::size_t>(mass_model_->num_stages())) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "Simulator::set_per_stage_structural_models: model count must "
            "equal MassPropertiesModel::num_stages()."));
    }
    per_stage_structural_ = std::move(models);
    const int active_idx = mass_model_->current_stage_idx();
    if (active_idx < 0
        || active_idx >= static_cast<int>(per_stage_structural_.size())) {
        JIHAD_THROW_OR_TRAP(std::logic_error(
            "Simulator::set_per_stage_structural_models: invalid active "
            "stage index."));
    }
    structural_model_ = per_stage_structural_[active_idx];
}

// J-FAULT.2.1 — attach / detach the actuator fault manager. Idempotent.
// Calling with nullptr detaches (returns to byte-identical pre-J-FAULT
// behaviour). Rule #6 + Rule #20: no fault state leak between trials
// because the Simulator owns the unique_ptr — when the simulator is
// destroyed the manager's dtor releases any jammed fins via reset().
// J-FAULT.2.1 — build + attach an ActuatorFaultManager from a declarative
// config using the simulator's own ActuatorModel. The Python run-assembly
// path (`app.py::_build_full_simulator_from_request`) calls this — the
// actuator shared_ptr is internal to `presets.build_simulator_with_aero_
// report`, so Python cannot build the manager itself. A no-fault config
// detaches (Rule #20 byte-exact: cfg.any()==false ⇒ zero per-tick cost).
void Simulator::set_actuator_fault_config(
    const fault_injection::actuator_faults::ActuatorFaultConfig& cfg) {
    if (!cfg.any() || !actuator_) {
        clear_actuator_fault_config();
        return;
    }
    // J-FAULT.2.4 — pass `rcs_model_.get()` (which may be nullptr for
    // fin-only archetypes — the catalog majority today) so the manager
    // can dispatch RCS faults when the host vehicle attached an RCS
    // model via `attach_rcs_model`. CONTRACT: callers MUST call
    // `attach_rcs_model` BEFORE `set_actuator_fault_config` for RCS
    // faults to take effect — the manager captures the pointer at
    // construction. If the order is reversed (rcs attached after fault
    // config), the rcs dispatch silently no-ops + the audit log surfaces
    // the configured-but-not-wired case (same contract as the TVC
    // model from J-FAULT.2.2). The TVC parameter stays nullptr for now
    // because no catalog archetype attaches TvcModel yet (J-FAULT.2.2.
    // WIDER-SWEEP).
    actuator_fault_manager_ =
        std::make_unique<fault_injection::actuator_faults::ActuatorFaultManager>(
            *actuator_, cfg, /*tvc_model=*/nullptr,
            /*rcs_model=*/rcs_model_.get());
}

void Simulator::clear_actuator_fault_config() noexcept {
    // Release any jammed fins BEFORE destroying the manager so detach
    // restores byte-identical fault-free actuator behaviour (the manager
    // dtor is `= default` and does NOT release — only reset() does).
    if (actuator_fault_manager_) {
        actuator_fault_manager_->reset();
    }
    actuator_fault_manager_.reset();
}

// ----- J-FAULT.3.0 + J-FAULT.3.1 + J-FAULT.3.5 — Engine fault injection ABI -
//
// Builds an EngineFaultManager from the declarative config. The manager
// supports BOTH:
//
//   * Pattern A — Direct engine mutation (e.g. flameout C.1 via
//     `IPropulsionSource::set_burn_terminator_s`). Requires the live
//     engine reference (passed below as `*propulsion_`).
//   * Pattern B — Scalar multiplier accumulator (e.g.
//     combustion_instability C.7). The Simulator's thrust path reads
//     `thrust_modulation_multiplier()` after `evaluate()` and applies
//     `thrust *= (1.0 + multiplier)`.
//
// A no-fault config (cfg.any() == false) detaches the manager so the
// thrust path stays byte-identical to the pre-J-FAULT.3.0 baseline
// (Rule #20).
//
// Lifecycle: the manager captures the IPropulsionSource reference at
// construction. Callers MUST therefore attach the propulsion source
// (via the ctor or a future `set_propulsion_source` call) BEFORE
// invoking this method — the manager dispatches `flameout->apply(
// engine, t)` each tick which calls `engine.set_burn_terminator_s(t)`
// (default no-op on engines that don't override).
void Simulator::set_engine_fault_config(
    const fault_injection::engine_faults::EngineFaultConfig& cfg) {
    if (!cfg.any() || !propulsion_) {
        clear_engine_fault_config();
        return;
    }
    engine_fault_manager_ =
        std::make_unique<fault_injection::engine_faults::EngineFaultManager>(
            *propulsion_, cfg);
}

void Simulator::clear_engine_fault_config() noexcept {
    // Reset BEFORE destroying so the multiplier accumulator is cleared
    // (defensive — the manager dtor is `= default` so the per-tick
    // accumulator state would otherwise just go away with the manager).
    if (engine_fault_manager_) {
        engine_fault_manager_->reset();
    }
    engine_fault_manager_.reset();
}

// ----- J-FAULT.5 — Separation fault config ABI -------------------------
//
// Attaches the SeparationFaultManager exactly when the config carries at
// least one armed injector. The manager is consulted at two points each
// tick (around `mass_model_->execute_separation`) by the step() loop —
// see the existing Phase F.9 separation block for the wire-up.
//
// Bit-exact baseline (Rule #20): pre-attach OR an empty config OR no
// `mass_model_` (the manager only makes sense for multi-stage rockets)
// all leave the separation hot path identical to pre-J-FAULT.5.
void Simulator::set_separation_fault_config(
    const fault_injection::separation_faults::SeparationFaultConfig& cfg) {
    if (!cfg.any() || !mass_model_) {
        clear_separation_fault_config();
        return;
    }
    separation_fault_manager_ =
        std::make_unique<fault_injection::separation_faults::SeparationFaultManager>(
            cfg);
}

void Simulator::clear_separation_fault_config() noexcept {
    if (separation_fault_manager_) {
        separation_fault_manager_->reset();
    }
    separation_fault_manager_.reset();
}

// ── J-FAULT.9 (Phase 9, 2026-06-07) — FCS fault config setter ─────
//
// Mirrors `set_engine_fault_config` structurally: build a manager
// from the cfg + own it via unique_ptr. Empty cfg ⇒ clear → no
// per-tick dispatch cost. The manager is consulted at 3 hook points
// during the tick (see compute_derivative + step() patches below).
void Simulator::set_fcs_fault_config(
    const fault_injection::fcs_faults::FcsFaultConfig& cfg) {
    if (!cfg.any()) {
        clear_fcs_fault_config();
        return;
    }
    fcs_fault_manager_ =
        std::make_unique<fault_injection::fcs_faults::FcsFaultManager>(cfg);
    // Clear any leftover recovery state from a previous config so
    // arming a new fault on a hot Simulator doesn't inherit stale
    // recovery counters (Rule #20 deterministic ⇒ same cfg yields
    // bit-identical behaviour regardless of attach order).
    fcs_watchdog_recovery_remaining_s_ = 0.0;
    fcs_stack_recovery_remaining_ticks_ = 0;
    fcs_stack_killed_subsystem_ = '_';
    // J-FAULT.8.4-WIRE — also clear the brownout latch on a fresh
    // FCS attach so a power-rail recovery on the prior config doesn't
    // bleed into the new one.
    fcs_brownout_active_ = false;
    can_bus_down_active_ = false;
}

void Simulator::clear_fcs_fault_config() noexcept {
    if (fcs_fault_manager_) {
        fcs_fault_manager_->reset();
    }
    fcs_fault_manager_.reset();
    fcs_watchdog_recovery_remaining_s_ = 0.0;
    fcs_stack_recovery_remaining_ticks_ = 0;
    fcs_stack_killed_subsystem_ = '_';
    fcs_brownout_active_ = false;
}

// ── J-FAULT.7 (Phase 7, 2026-06-07) — Communications fault config ───
//
// Mirror of `set_engine_fault_config` / `set_fcs_fault_config`. Empty
// cfg ⇒ skip the attach so the no-fault hot path is byte-exact (Rule
// #20). The manager owns its own RNG (UART corruption is the only
// consumer); reset() between MC trials re-seeds for trial independence.
void Simulator::set_comms_fault_config(
    const fault_injection::comms_faults::CommsFaultConfig& cfg) {
    if (!cfg.any()) {
        clear_comms_fault_config();
        return;
    }
    comms_fault_manager_ =
        std::make_unique<fault_injection::comms_faults::CommsFaultManager>(cfg);
}

void Simulator::clear_comms_fault_config() noexcept {
    if (comms_fault_manager_) {
        comms_fault_manager_->reset();
    }
    comms_fault_manager_.reset();
}

// ── J-FAULT.8 (Phase 8, 2026-06-07) — Power fault config ─────────────
//
// Mirror of `set_comms_fault_config`. Empty cfg ⇒ skip. The PowerFault
// Manager dispatches G.1 → G.2 → G.3 chained onto a nominal bus voltage
// (default 12.0 V); the cumulative effect is observable via
// `power_fault_manager()->bus_voltage_V()`. Wider sweep wires the
// SimInaSource HAL implementation to feed this into the FCS brownout
// monitor (MOCK_DEBT::power-fault-fcs-brownout-wire-pending).
void Simulator::set_power_fault_config(
    const fault_injection::power_faults::PowerFaultConfig& cfg) {
    if (!cfg.any()) {
        clear_power_fault_config();
        return;
    }
    power_fault_manager_ =
        std::make_unique<fault_injection::power_faults::PowerFaultManager>(cfg);
}

void Simulator::clear_power_fault_config() noexcept {
    if (power_fault_manager_) {
        power_fault_manager_->reset();
    }
    power_fault_manager_.reset();
    // J-FAULT.8.4-WIRE — clear the brownout latch when the manager
    // is detached so a prior config's brownout window doesn't
    // persist after disarm (Rule #20 determinism: post-clear behavior
    // is identical to fresh-construct).
    fcs_brownout_active_ = false;
    can_bus_down_active_ = false;
}

// ── J-FAULT.10 (Phase 10, 2026-06-07) — Environment fault config ────
//
// Mirror of `set_comms_fault_config` / `set_power_fault_config`. Empty
// cfg ⇒ skip the attach so the no-fault hot path is byte-exact (Rule
// #20). No RNG by design — deterministic atmospheric perturbations.
void Simulator::set_environment_fault_config(
    const fault_injection::environment_faults::EnvironmentFaultConfig& cfg) {
    if (!cfg.any()) {
        clear_environment_fault_config();
        return;
    }
    environment_fault_manager_ =
        std::make_unique<fault_injection::environment_faults::EnvironmentFaultManager>(cfg);
}

void Simulator::clear_environment_fault_config() noexcept {
    if (environment_fault_manager_) {
        environment_fault_manager_->reset();
    }
    environment_fault_manager_.reset();
}

// ── J-MC.15-PHASE17-LN (2026-06-07) — Thrust misalignment setter ─────
//
// Clamp inputs to ±5° envelope (Rule #32) + coerce non-finite to 0.0
// (Rule #12 NaN-safe — a poisoned MC tail draw cannot poison the
// trajectory). Both zero ⇒ pure axial thrust ⇒ Rule #20 bit-exact
// pre-J-MC.15-PHASE17-LN baseline (the compute_derivative fast-path
// short-circuits to `forces_body(0) += thrust_res.thrust` when both
// stored angles are exactly 0.0). The 5° clamp is intentionally wider
// than the ±2° Pydantic envelope on PropulsionOverride.thrust_
// misalignment_*_deg because the MC dispersion can add σ on top of
// the nominal — a 3σ tail draw on a ±2° nominal can reach ±5°.
void Simulator::set_thrust_misalignment(Scalar pitch_rad,
                                        Scalar yaw_rad) noexcept {
    constexpr Scalar kMaxMisalignRad = Scalar{0.0872665};  // 5° in radians
    auto sanitize = [](Scalar v) noexcept -> Scalar {
        if (!std::isfinite(v)) return Scalar{0};
        if (v > kMaxMisalignRad) return kMaxMisalignRad;
        if (v < -kMaxMisalignRad) return -kMaxMisalignRad;
        return v;
    };
    thrust_misalignment_pitch_rad_ = sanitize(pitch_rad);
    thrust_misalignment_yaw_rad_ = sanitize(yaw_rad);
}

void Simulator::set_recovered_firing_frame_atmosphere_heading(
    Scalar firing_heading_rad) {
    constexpr Scalar kMaximumHeadingMagnitudeRad =
        6.283185307179586476925286766559005768;
    if (!std::isfinite(firing_heading_rad) ||
        std::abs(firing_heading_rad) > kMaximumHeadingMagnitudeRad) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "Simulator: recovered firing-frame atmosphere heading must be "
            "finite and inside [-2pi, 2pi]"));
    }
    if (!dynamics_->config().frame_honest_gravity ||
        dynamics_->config().gravity_model !=
            dynamics::GravityModel::FiringFrameJ2) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "Simulator: recovered firing-frame atmosphere altitude requires "
            "the FiringFrameJ2 ECEF profile"));
    }
    recovered_firing_frame_atmosphere_heading_rad_ = firing_heading_rad;
    has_recovered_firing_frame_atmosphere_heading_override_ = true;
}

void Simulator::enable_firing_inertial_translation_diagnostic(
    Scalar firing_heading_rad) {
    if (!cfg_.reference_compatibility_authorized) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "Simulator: firing-inertial translation diagnostic requires "
            "the internal reference compatibility lane"));
    }
    set_recovered_firing_frame_atmosphere_heading(firing_heading_rad);
    firing_inertial_translation_heading_rad_ = firing_heading_rad;
    firing_inertial_translation_diagnostic_enabled_ = true;
    firing_inertial_translation_release_memory_observed_ = false;
    firing_inertial_translation_release_memory_exact_ = false;
}

// J-MC.15.THRUST-MOMENT-ARM — nozzle station setter.
// Clamp to [0, 50 m] (Rule #32: covers all tactical + space-launch
// vehicles). NaN/Inf → 0.0 (Rule #12). 0.0 ⇒ moment arm disabled
// (bit-exact legacy, Rule #20).
void Simulator::set_nozzle_station_m(Scalar station_m) noexcept {
    if (!std::isfinite(station_m) || station_m < Scalar{0}) {
        nozzle_station_m_ = Scalar{0};
        return;
    }
    constexpr Scalar kMaxNozzleStationM = Scalar{50.0};
    nozzle_station_m_ = std::min(station_m, kMaxNozzleStationM);
}

// ----- J-FAULT.2.3 — Fin loss permanent physics ABI ---------------------
//
// Lazily instantiates the FinLossModel on the first call + wires it
// into the AerodynamicsModel + MassPropertiesModel via their non-
// owning const-pointer setters. Subsequent calls replace the scheduled
// event; the lost_mask is preserved (operator can re-arm a different
// fin without clearing the first loss — though today's wire only
// accepts a single event per run, this lets future extensions add
// multi-event composition without needing a setter dance).
//
// The model + the AerodynamicsModel + MassPropertiesModel hooks all
// gracefully handle the absent-model case (the setters take a nullptr
// to detach) so `clear_fin_loss_event` / `clear_fin_loss_state` /
// `reset` are byte-identical restore paths (Rule #20).
//
// @req SR-DYN-FIN-LOSS-001
void Simulator::set_fin_loss_event(const dynamics::FinLossEvent& event) {
    if (!fin_loss_) {
        // Lazy construct on first attach. The heuristic geometry uses
        // the per_fin defaults (see fin_loss.hpp) until per-rocket
        // geometry lands in J-FAULT.2.3.WIDER-SWEEP.
        fin_loss_ = std::make_unique<dynamics::FinLossModel>();
        // Wire into the active models so the per-tick compute paths
        // can read the lost_mask. Non-owning const pointer — the
        // Simulator destroys the model in its dtor.
        if (aero_) aero_->set_fin_loss_model(fin_loss_.get());
        if (mass_model_) mass_model_->set_fin_loss_model(fin_loss_.get());
        // J-R7.11.13a per-stage swap: any pre-staged aero models also
        // observe the model so the warhead stage sees the same fin
        // loss (the physical event obviously persists across staging).
        for (auto& stage_aero : per_stage_aero_) {
            if (stage_aero) stage_aero->set_fin_loss_model(fin_loss_.get());
        }
    }
    fin_loss_->schedule(event);
}

void Simulator::clear_fin_loss_event() noexcept {
    if (fin_loss_) fin_loss_->clear_schedule();
}

void Simulator::clear_fin_loss_state() noexcept {
    if (fin_loss_) fin_loss_->reset();
}

// ---------------------------------------------------------------------------
// J-FAULT.3.4 — Pogo oscillation event scheduling.
//
// Lazily instantiates the PogoModel on the first call (mirror of
// fin_loss). Subsequent calls replace the scheduled event. Unlike
// fin_loss, Pogo has no auxiliary wiring (no Aero/Mass-model hooks)
// — the per-tick thrust path queries the model directly via the
// `pogo_->thrust_multiplier()` if-let guard around the thrust
// scalar (see `step_internal_` above).
//
// Rule #20 — null model ⇒ no Simulator state change, bit-exact
// baseline preserved. The `clear_pogo_event` / `clear_pogo_state`
// helpers are identical behaviour (Pogo has no "permanent
// accumulated state" beyond the schedule + active timer that both
// get cleared together) so we keep two methods for API symmetry
// with fin_loss but they do the same thing.
//
// @req SR-DYN-POGO-001
void Simulator::set_pogo_event(const dynamics::PogoFault& event) {
    if (!pogo_) {
        // Lazy construct on first attach. PogoModel takes no ctor
        // args (the operator-authored event carries everything).
        pogo_ = std::make_unique<dynamics::PogoModel>();
    }
    pogo_->schedule(event);
}

void Simulator::clear_pogo_event() noexcept {
    // Drops the scheduled event but preserves the cached time —
    // mirror of FinLossModel::clear_schedule (no permanent state to
    // preserve beyond the schedule + the cache; the multiplier
    // immediately drops to 0.0 because thrust_multiplier()
    // short-circuits on `!scheduled_.has_value()`).
    if (pogo_) pogo_->clear_schedule();
}

void Simulator::clear_pogo_state() noexcept {
    // Monte Carlo trial boundary — clears both schedule + cache.
    if (pogo_) pogo_->reset();
}

// ---------------------------------------------------------------------------
// J-FAULT.4.1 — Recontact tracking event scheduling (Phase 4 D.1).
//
// Lazily instantiates the SeparatedBodyDynamics model on the first
// call (mirror of fin_loss + pogo lazy-construct patterns). The
// model auto-captures the Simulator's CURRENT world position +
// velocity at the schedule time + uses them to seed the separated
// body's initial state. The operator-authored Δv is added to the
// captured velocity to produce the separated body's initial velocity.
//
// Unlike fin_loss + pogo (which can be scheduled before initialize()
// because the per-tick read of `state_` produces a valid pre-launch
// state), recontact tracking typically runs DURING a flight (after
// initialize() + several integration steps) because the upper-stage
// state captured at schedule time should reflect the actual
// separation event — calling before initialize() captures zero state,
// which is correct only for the special case where t_separation_s is
// also 0 (the operator wants to start tracking from t=0 with the
// rocket at the launch origin).
//
// Rule #20 — null model ⇒ no Simulator state change, bit-exact
// baseline preserved. The `clear_recontact_tracking_event` /
// `clear_recontact_tracking_state` helpers are identical behaviour
// (SeparatedBodyDynamics has no "permanent accumulated state" beyond
// the schedule + integration state that both get cleared together)
// so we keep two methods for API symmetry with fin_loss + pogo but
// they do the same thing.
//
// @req SR-DYN-RECONTACT-001 Rule #41
void Simulator::set_recontact_tracking_event(
    const dynamics::RecontactTrackingEvent& event) {
    if (!recontact_tracker_) {
        // Lazy construct on first attach. SeparatedBodyDynamics
        // takes no ctor args (the operator-authored event carries
        // everything).
        recontact_tracker_ = std::make_unique<dynamics::SeparatedBodyDynamics>();
    }
    // Auto-capture the upper stage's current world state at
    // schedule time. The model's schedule() seeds the separated
    // body's initial state from this + the operator's Δv. NED
    // convention (Z is Down).
    const Vector3 upper_pos = state_.segment<3>(0);
    const Vector3 upper_vel = state_.segment<3>(3);
    recontact_tracker_->schedule(event, upper_pos, upper_vel);
}

void Simulator::clear_recontact_tracking_event() noexcept {
    // Drops the schedule + zeroes the integration state — mirror
    // of clear_pogo_event behaviour (the model has no permanent
    // state beyond the schedule + the integration cursor; the
    // recontact_warning() short-circuits on `!scheduled_.has_value()`
    // so a downstream read returns false immediately).
    if (recontact_tracker_) recontact_tracker_->clear_schedule();
}

void Simulator::clear_recontact_tracking_state() noexcept {
    // Monte Carlo trial boundary — clears schedule + integration
    // state + CPA running minimum.
    if (recontact_tracker_) recontact_tracker_->reset();
}

// ---------------------------------------------------------------------------
// J-FAULT.4.2 — Plume impingement event scheduling (Phase 4 D.2).
//
// Lazily instantiates the PlumeImpingementModel on the first call
// (mirror of fin_loss + pogo + recontact lazy-construct patterns).
// The model auto-captures the Simulator's CURRENT world position at
// schedule time as the nozzle position (the live per-tick `update()`
// re-reads the upper-stage state, so this captured position is a
// design-time convenience for telemetry, not the source of truth
// during the tick body).
//
// Unlike fin_loss + pogo + recontact (which can be scheduled before
// initialize() because the per-tick read of `state_` produces a
// valid pre-launch state), plume impingement can be scheduled at
// any time — the model's per-tick `update()` reads the live
// upper-stage position + orientation + the separated-body position
// (from the D.1 recontact tracker when wired, or a sentinel non-
// finite vector when D.1 is NOT wired). The captured intent
// survives across operator edits + Monte Carlo resets.
//
// Rule #20 — null model ⇒ no Simulator state change, bit-exact
// baseline preserved. The `clear_plume_impingement_event` /
// `clear_plume_impingement_state` helpers are identical behaviour
// (PlumeImpingementModel has no "permanent accumulated state"
// beyond the schedule + cumulative heat that both get cleared
// together) so we keep two methods for API symmetry with the
// sibling permanent-physics models (fin_loss / pogo / recontact)
// but they do the same thing.
//
// @req SR-DYN-PLUME-001 Rule #41
void Simulator::set_plume_impingement_event(
    const dynamics::PlumeImpingementEvent& event) {
    if (!plume_impingement_model_) {
        // Lazy construct on first attach. PlumeImpingementModel
        // takes no ctor args (the operator-authored event carries
        // everything).
        plume_impingement_model_ =
            std::make_unique<dynamics::PlumeImpingementModel>();
    }
    // Capture the upper stage's current world position as the design-
    // time nozzle position. The live per-tick `update()` reads the
    // live upper-stage position + orientation so the captured value
    // is mostly for telemetry — the cone apex tracks the live
    // nozzle position, not the frozen ignition-time position.
    const Vector3 upper_pos = state_.segment<3>(0);
    plume_impingement_model_->schedule(event, upper_pos);
}

void Simulator::clear_plume_impingement_event() noexcept {
    // Drops the schedule + zeroes the cached state — mirror of
    // clear_pogo_event behaviour. PlumeImpingementModel's `clear()`
    // resets every cached scalar so a downstream
    // `current_thermal_flux_W_m2()` read returns 0.0 immediately.
    if (plume_impingement_model_) plume_impingement_model_->clear();
}

void Simulator::clear_plume_impingement_state() noexcept {
    // Monte Carlo trial boundary — equivalent to
    // `clear_plume_impingement_event` because the model has no
    // separate "state" beyond the schedule + cumulative heat that
    // both get reset together by `reset()` (which is itself an
    // alias of `clear()` per the header contract).
    if (plume_impingement_model_) plume_impingement_model_->reset();
}

// ---------------------------------------------------------------------------
// J-FAULT.4.3 — Post-separation tumble event scheduling (Phase 4 D.3).
//
// Lazily instantiates the TumbleModel on the first call (mirror of
// fin_loss + pogo + recontact + plume lazy-construct patterns).
// Subsequent calls replace the scheduled event. Unlike recontact
// tracking (which captures the live world state at schedule time),
// tumble dynamics integrate in body-frame — the operator authors the
// initial angular rate directly, so there's no auto-capture from the
// Simulator's state. The per-tick `tumble_->update(t_, dt_)` call in
// step() integrates the rigid-body angular dynamics forward from the
// scheduled onset time.
//
// Rule #20 — null model ⇒ no Simulator state change, bit-exact
// pre-J-FAULT.4.3 baseline preserved. The `clear_tumble_event` /
// `clear_tumble_state` helpers are identical behaviour (TumbleModel
// has no "permanent accumulated state" beyond the schedule + the
// integrator state — omega + quaternion — that both get reset
// together) so we keep two methods for API symmetry with the sibling
// physics models but they do the same thing.
//
// Rule #41 — separation event → tumble initial conditions. The
// `t_start_s` of the scheduled event MUST match the separation tick
// of the operator's mission timeline (so the integrator initialises
// at the moment of separation, not later/earlier). The
// `initial_angular_rate_rad_s` is the body-frame ω at that instant.
//
// @req SR-DYN-TUMBLE-001
void Simulator::set_tumble_event(const dynamics::TumbleEvent& event) {
    if (!tumble_) {
        // Lazy construct on first attach. TumbleModel takes no ctor
        // args (the operator-authored event carries everything).
        tumble_ = std::make_unique<dynamics::TumbleModel>();
    }
    tumble_->schedule(event);
}

void Simulator::clear_tumble_event() noexcept {
    // Drops the schedule + zeroes the integrator state — mirror of
    // clear_pogo_event + clear_plume_impingement_event behaviour.
    // TumbleModel's `clear_schedule()` resets the omega + quaternion
    // to zero / identity + drops the `started_` latch so a downstream
    // read of `angular_rate_rad_s()` / `orientation()` returns the
    // canonical zero / identity values.
    if (tumble_) tumble_->clear_schedule();
}

void Simulator::clear_tumble_state() noexcept {
    // Monte Carlo trial boundary — equivalent to `clear_tumble_event`
    // because the model has no separate "state" beyond the schedule +
    // the integrator state (both reset together by `reset()` which
    // mirrors `clear_schedule` per the header contract).
    if (tumble_) tumble_->reset();
}

void Simulator::clear_fin_command() noexcept {
    manual_fin_override_.reset();
}

// ---------------------------------------------------------------------------
// R3.6.7 — Cold-gas RCS attach / command channel.
//
// ``attach_rcs_model`` is the post-ctor setter — kept off the
// constructor signature to preserve the existing 7/8-arg ABI that
// callers (server presets, WASM factory, every C++ test) already use.
// The model is loaded with its initial propellant mass + a zero
// command vector sized to match the thruster count.
//
// @req SR-RCS-WIRE-001 SR-RCS-WIRE-002
// ---------------------------------------------------------------------------
void Simulator::attach_rcs_model(
    std::shared_ptr<dynamics::ColdGasRcsModel> rcs_model,
    Scalar initial_propellant_mass_kg) {
    if (!rcs_model) {
        throw std::invalid_argument(
            "Simulator::attach_rcs_model: rcs_model must not be null");
    }
    if (!(initial_propellant_mass_kg > 0.0)) {
        throw std::invalid_argument(
            "Simulator::attach_rcs_model: initial_propellant_mass_kg "
            "must be > 0");
    }
    rcs_model_ = std::move(rcs_model);
    rcs_model_->initialize(initial_propellant_mass_kg);
    rcs_command_.assign(rcs_model_->n_thrusters(), false);
    rcs_last_force_body_.setZero();
    rcs_last_moment_body_.setZero();
}

void Simulator::set_rcs_command(const std::vector<bool>& pulses) noexcept {
    if (!rcs_model_) return;
    if (pulses.size() != rcs_model_->n_thrusters()) {
        // Silently ignore the bad-sized command rather than throw —
        // the simulator's hot path must not crash mid-run on a
        // misconfigured allocator.
        return;
    }
    rcs_command_ = pulses;
}

void Simulator::clear_rcs_command() noexcept {
    if (!rcs_model_) return;
    rcs_command_.assign(rcs_model_->n_thrusters(), false);
}

std::array<Scalar, 4> Simulator::last_fin_override() const noexcept {
    if (manual_fin_override_) return *manual_fin_override_;
    return {0.0, 0.0, 0.0, 0.0};
}

std::array<Scalar, 4> Simulator::resolve_fin_command(
    const std::array<Scalar, 4>& caller_cmd) const noexcept {
    // J-FAULT.9 — FCS fault recovery hooks. When either watchdog or
    // stack_overflow (Control target) is in its recovery window the
    // autopilot output is forced to zero (open-loop free flight),
    // which models the reality that during a real STM32H7 IWDG reset
    // + RTOS boot + EKF warm-up window there IS no controller output.
    // Manual override is intentionally bypassed during recovery —
    // the FCS hardware is unavailable; no input path is trusted.
    // When both recovery windows are inactive (default ⇒ no fault
    // armed OR fault not yet triggered) the legacy path runs byte-
    // identically (Rule #20).
    // J-FAULT.8.4-WIRE (2026-06-08) — also gate on bus brownout. When
    // the power-rail voltage drops below the FCS brownout threshold,
    // the autopilot is electrically dead and produces zero output —
    // same observable effect as a watchdog reset window. Mirroring
    // the existing 2-clause gate keeps the consumer (resolve_fin_command)
    // ignorant of the specific upstream fault path.
    if (fcs_watchdog_recovery_remaining_s_ > 0.0 ||
        (fcs_stack_killed_subsystem_ == 'C' &&
         fcs_stack_recovery_remaining_ticks_ > 0) ||
        fcs_brownout_active_ ||
        can_bus_down_active_) {
        return {0.0, 0.0, 0.0, 0.0};
    }

    switch (control_mode_) {
        case ControlMode::Auto:
            // Caller wins; override is ignored even if latched.
            return caller_cmd;

        case ControlMode::Manual:
            // Override wins. Fall back to caller if no override active so
            // the loop never stalls (e.g. UI hasn't sent a command yet).
            if (manual_fin_override_) return *manual_fin_override_;
            return caller_cmd;

        case ControlMode::Hybrid:
            // Add override to caller, then per-fin clip.
            if (manual_fin_override_) {
                const auto& ov = *manual_fin_override_;
                return clip_fins({
                    caller_cmd[0] + ov[0],
                    caller_cmd[1] + ov[1],
                    caller_cmd[2] + ov[2],
                    caller_cmd[3] + ov[3],
                });
            }
            return caller_cmd;
    }
    return caller_cmd;  // unreachable; satisfies non-exhaustive warnings
}

// ===========================================================================
// J-ATM-UNIFY.2 — air-data accessors
// ===========================================================================
//
// Both accessors read the same authoritative sources the plant uses on
// every canonical (k1) derivative evaluation — `atmosphere_->get_properties`
// for {ρ, a}, `atmosphere_altitude_msl` for the datum-honest altitude, and
// (if attached) `environment_fault_manager_->density_multiplier` for the
// I.2 thermal_layer fault. This closes Rule #108's SSOT invariant: the
// controller sees the SAME ρ profile the physics integrates against.
//
// The only difference between the two accessors is the SPEED that goes
// into Mach + q̄:
//
//   - flight_estimate() uses |state_.segment<3>(3)| — the ground-frame
//     speed a no-pitot vehicle can actually reconstruct from its GPS
//     (Rule #101 — no magic quantities). This is what Phase 3+ will
//     hand to the controller.
//
//   - truth_reference() uses |v_rel| = |vel - atm.wind_ned - cfg_.wind_ned
//     - gust - fault_wind_perturbation|, mirroring `compute_derivative`'s
//     own aerodynamic velocity. Diagnostic-only — publishing this to
//     telemetry lets an operator observe the wind gap (Gap C in the
//     plan §0.5) without ever routing it back into the control loop.
//
// Rule #12 adversarial hardening: if the raw state or any downstream
// scalar is non-finite, we return a zero-valued state with valid=false
// and source=Unset. The runner + `derive_scheduler_air_data` (Phase 3)
// treat that as "fall back to the legacy exp() path" — no throw, no
// silent NaN propagation.

namespace {

[[nodiscard]] jihad::gnc::AirDataState make_invalid_air_data() noexcept {
    jihad::gnc::AirDataState out{};
    out.valid = false;
    out.source = jihad::gnc::AirDataSource::Unset;
    return out;
}

// Shared final block-builder for the air-data accessors (Rule #23). Given an
// MSL altitude (telemetry only), an EFFECTIVE density, a speed of sound and a
// speed magnitude, compute {Mach, q̄} behind the finite/positive guards and
// stamp source=ProfileDensityGroundSpeed. Both `air_data_flight_estimate()`
// (truth kinematics, thermal fault folded into ρ) and
// `air_data_sensed_estimate()` (baro/GPS inputs, nominal table ρ) funnel their
// tail through here so Mach/q̄/source/valid live in ONE place and cannot drift.
[[nodiscard]] jihad::gnc::AirDataState build_air_data_block(
    Scalar alt_msl_m, Scalar density_kg_m3, Scalar speed_of_sound_mps,
    Scalar speed_m_s) noexcept {
    if (!std::isfinite(alt_msl_m) || !std::isfinite(density_kg_m3) ||
        density_kg_m3 <= Scalar{0} || !std::isfinite(speed_of_sound_mps) ||
        speed_of_sound_mps <= Scalar{0} || !std::isfinite(speed_m_s)) {
        return make_invalid_air_data();
    }
    const Scalar mach = speed_m_s / speed_of_sound_mps;
    const Scalar q_dyn_pa =
        Scalar{0.5} * density_kg_m3 * speed_m_s * speed_m_s;
    if (!std::isfinite(mach) || !std::isfinite(q_dyn_pa)) {
        return make_invalid_air_data();
    }
    jihad::gnc::AirDataState out{};
    out.altitude_msl_m = alt_msl_m;
    out.density_kg_m3 = density_kg_m3;
    out.speed_of_sound_mps = speed_of_sound_mps;
    out.mach = mach;
    out.q_dynamic_pa = q_dyn_pa;
    out.source = jihad::gnc::AirDataSource::ProfileDensityGroundSpeed;
    out.valid = true;
    return out;
}

}  // namespace

jihad::gnc::AirDataState Simulator::air_data_flight_estimate() const noexcept {
    // Guard 1: the integrator state must be finite. Adversarial callers can
    // reach here before initialize() completes or after a bad reload —
    // return valid=false rather than throwing from a per-tick accessor.
    if (!state_.allFinite()) {
        return make_invalid_air_data();
    }
    const Vector3 pos_ned = state_.segment<3>(0);
    const Vector3 vel_ned = state_.segment<3>(3);
    if (!pos_ned.allFinite() || !vel_ned.allFinite()) {
        return make_invalid_air_data();
    }

    // Guard 2: altitude conversion. `atmosphere_altitude_msl` throws (via
    // JIHAD_THROW_OR_TRAP) if pos is non-finite — the state check above
    // already excludes that, so we're safe to call it. The ECEF path can
    // still produce a non-finite result for pathological positions; the
    // isfinite check below catches that.
    const Scalar alt_msl_m = atmosphere_altitude_msl(pos_ned);
    if (!std::isfinite(alt_msl_m)) {
        return make_invalid_air_data();
    }

    const auto atm = atmosphere_->get_properties(alt_msl_m);
    if (!std::isfinite(atm.density) || atm.density <= Scalar{0} ||
        !std::isfinite(atm.speed_of_sound) ||
        atm.speed_of_sound <= Scalar{0}) {
        return make_invalid_air_data();
    }

    // Thermal-layer fault multiplier — mirrors compute_derivative's use.
    // Altitude for the manager is the pad-relative altitude (matches the
    // plant), not the MSL altitude — the fault window is authored in the
    // same frame as the integrator sees.
    const Scalar altitude_pad_rel_m = -pos_ned(2);
    Scalar fault_density_mult = Scalar{1};
    if (environment_fault_manager_) {
        fault_density_mult = environment_fault_manager_->density_multiplier(
            t_, altitude_pad_rel_m);
    }
    if (!std::isfinite(fault_density_mult) ||
        fault_density_mult <= Scalar{0}) {
        return make_invalid_air_data();
    }
    const Scalar rho_effective_kg_m3 = atm.density * fault_density_mult;

    // D3 — GROUND speed. Wind-blind by design (Rule #101 + MOCK_DEBT
    // wind-blind-qbar-no-pitot). Feeding v_rel here would give the
    // sim controller a quantity a real no-pitot vehicle cannot see.
    const Scalar speed_m_s = vel_ned.norm();

    // Shared tail (Rule #23): Mach/q̄/finite-guards/source all live in
    // build_air_data_block so the flight + sensed accessors cannot drift.
    return build_air_data_block(alt_msl_m, rho_effective_kg_m3,
                                atm.speed_of_sound, speed_m_s);
}

jihad::gnc::AirDataState Simulator::air_data_sensed_estimate(
    Scalar sensed_alt_msl_m, Scalar sensed_ground_speed_mps) const noexcept {
    // ON-HARDWARE-honest path (J-ATM-UNIFY.5.2b). Unlike
    // air_data_flight_estimate(), this reads NOTHING from the truth
    // integrator — it consumes the two quantities a real no-pitot airframe
    // measures (baro MSL altitude + GPS ground-speed magnitude) and looks the
    // SEALED PROFILE TABLE up at the sensed altitude.
    //
    // Rule #12 adversarial: reject non-finite inputs up-front so a single bad
    // baro/GPS sample cannot poison the block.
    if (!std::isfinite(sensed_alt_msl_m) ||
        !std::isfinite(sensed_ground_speed_mps)) {
        return make_invalid_air_data();
    }

    const auto atm = atmosphere_->get_properties(sensed_alt_msl_m);
    // NOMINAL table density — NO thermal-fault multiplier. The flight
    // controller reading the sealed table is blind to a simulated thermal
    // anomaly exactly as it is blind to wind (Rule #101 + Gap C / D6); the
    // fault is folded into air_data_flight_estimate() alone as the truth-ish
    // reference. The SENSED-ness lives entirely in the two input arguments.
    return build_air_data_block(sensed_alt_msl_m, atm.density,
                                atm.speed_of_sound, sensed_ground_speed_mps);
}

jihad::gnc::AirDataState
Simulator::air_data_truth_reference() const noexcept {
    if (!state_.allFinite()) {
        return make_invalid_air_data();
    }
    const Vector3 pos_ned = state_.segment<3>(0);
    const Vector3 vel_ned = state_.segment<3>(3);
    if (!pos_ned.allFinite() || !vel_ned.allFinite()) {
        return make_invalid_air_data();
    }

    const Scalar alt_msl_m = atmosphere_altitude_msl(pos_ned);
    if (!std::isfinite(alt_msl_m)) {
        return make_invalid_air_data();
    }

    const auto atm = atmosphere_->get_properties(alt_msl_m);
    if (!std::isfinite(atm.density) || atm.density <= Scalar{0} ||
        !std::isfinite(atm.speed_of_sound) ||
        atm.speed_of_sound <= Scalar{0}) {
        return make_invalid_air_data();
    }

    const Scalar altitude_pad_rel_m = -pos_ned(2);
    Scalar fault_density_mult = Scalar{1};
    if (environment_fault_manager_) {
        fault_density_mult = environment_fault_manager_->density_multiplier(
            t_, altitude_pad_rel_m);
    }
    if (!std::isfinite(fault_density_mult) ||
        fault_density_mult <= Scalar{0}) {
        return make_invalid_air_data();
    }
    const Scalar rho_effective_kg_m3 = atm.density * fault_density_mult;

    // Diagnostic-only: mirror compute_derivative's relative-wind inputs.
    Vector3 fault_wind_perturbation = Vector3::Zero();
    if (environment_fault_manager_) {
        (void)environment_fault_manager_->wind_perturbation_ned(
            t_, fault_wind_perturbation);
    }
    const Vector3 v_rel = vel_ned - atm.wind_ned - cfg_.wind_ned -
                          fault_wind_perturbation;
    if (!v_rel.allFinite()) {
        return make_invalid_air_data();
    }
    const Scalar v_rel_mag = v_rel.norm();
    if (!std::isfinite(v_rel_mag)) {
        return make_invalid_air_data();
    }
    const Scalar mach = v_rel_mag / atm.speed_of_sound;
    const Scalar q_dyn_pa =
        Scalar{0.5} * rho_effective_kg_m3 * v_rel_mag * v_rel_mag;
    if (!std::isfinite(mach) || !std::isfinite(q_dyn_pa)) {
        return make_invalid_air_data();
    }

    jihad::gnc::AirDataState out{};
    out.altitude_msl_m = alt_msl_m;
    out.density_kg_m3 = rho_effective_kg_m3;
    out.speed_of_sound_mps = atm.speed_of_sound;
    out.mach = mach;
    out.q_dynamic_pa = q_dyn_pa;
    out.source = jihad::gnc::AirDataSource::TruthReferenceVRel;
    out.valid = true;
    return out;
}

}  // namespace jihad::sim
