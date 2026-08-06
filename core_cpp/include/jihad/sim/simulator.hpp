/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// @req SR-PER-005, SR-PER-002
// CATEGORY: design_only

// jihad/sim/simulator.hpp — End-to-end 6-DOF rocket simulator core.
//
// Orchestrates atmosphere + propulsion + actuator + mass + aerodynamics +
// rocket dynamics + flight-phase + RK4 integration.  Mirrors the runtime
// path of 6DOF_v4_pure/rocket_6dof_sim.py::Rocket6DOFSimulation but
// intentionally keeps the C++ class lean: configuration parsing, YAML I/O,
// logging, and post-flight analysis stay in Python.
//
// State vector layout (15 elements):
//   [0..2]   pos_ned           NED relative to launch (m)
//   [3..5]   vel_ned           NED frame (m/s)
//   [6..9]   quat (wxyz)       body→NED, scalar-first
//   [10..12] omega_body        body relative to launch-fixed NED, expressed
//                              in body axes (rad/s)
//   [13]     mass              kg
//   [14]     prop_consumed     kg (informational; tracked for diagnostics)

#pragma once

#include "jihad/common/types.hpp"
#include "jihad/common/physical_envelope.hpp"        // J-R7.72 — dt-step adequacy helpers
#include "jihad/common/simulation_policy.hpp"
#include "jihad/dynamics/ablation_model.hpp"        // R3.8.8 — optional TPS ablation
#include "jihad/dynamics/actuator.hpp"
#include "jihad/dynamics/aerodynamics.hpp"
#include "jihad/dynamics/atmosphere.hpp"
#include "jihad/dynamics/cold_gas_rcs.hpp"           // R3.6.7 — optional cold-gas RCS
#include "jihad/dynamics/equations_of_motion.hpp"
#include "jihad/dynamics/fin_loss.hpp"               // J-FAULT.2.3 — optional permanent fin-loss physics
#include "jihad/dynamics/pogo_oscillation.hpp"      // J-FAULT.3.4 — optional permanent Pogo oscillation physics
#include "jihad/dynamics/tumble_dynamics.hpp"       // J-FAULT.4.3 — optional permanent post-separation tumble physics
#include "jihad/dynamics/separated_body_dynamics.hpp" // J-FAULT.4.1 — optional permanent recontact tracking (Phase 4 D.1)
#include "jihad/dynamics/plume_impingement_model.hpp" // J-FAULT.4.2 — optional permanent plume impingement physics (Phase 4 D.2)
#include "jihad/dynamics/flight_phase.hpp"
#include "jihad/dynamics/mass_properties.hpp"
#include "jihad/dynamics/propulsion.hpp"
#include "jihad/dynamics/spin_stabilization.hpp"   // R3.8.9 — optional spin physics
#include "jihad/sim/payload_trajectory.hpp"          // J-R7.11.9 Phase F.9
#include "jihad/sim/launchers/i_launcher_model.hpp"  // J-R7.21.21 — optional launch-platform constraint
#include "jihad/sim/fault_injection/actuator_faults/actuator_fault_manager.hpp"  // J-FAULT.2.1 — optional actuator fault injection
#include "jihad/sim/fault_injection/engine_faults/engine_fault_manager.hpp"  // J-FAULT.3.0 + J-FAULT.3.1 + J-FAULT.3.5 — optional engine fault injection (flameout + combustion_instability + future C.* faults)
#include "jihad/sim/fault_injection/separation_faults/separation_fault_manager.hpp"  // J-FAULT.5 — optional separation fault injection (D.4 asymmetric + D.5 bolt + D.6 fairing + D.7 drop_tank)
#include "jihad/sim/fault_injection/fcs_faults/fcs_fault_manager.hpp"  // J-FAULT.9 — optional FCS fault injection (H.1 watchdog + H.2 math_nan + H.3 stack_overflow + H.4 wcet_violation; ECC removed 2026-06-19)
#include "jihad/sim/fault_injection/comms_faults/comms_fault_manager.hpp"  // J-FAULT.7 — optional communications fault injection (F.1 can_bus_drop + F.2 uart_corruption + F.3 telemetry_loss + F.4 gps_spoofing + F.5 gps_jamming)
#include "jihad/sim/fault_injection/power_faults/power_fault_manager.hpp"  // J-FAULT.8 — optional power fault injection (G.1 battery_sag + G.2 bus_undervoltage + G.3 power_surge)
#include "jihad/sim/fault_injection/environment_faults/environment_fault_manager.hpp"  // J-FAULT.10 — optional environment fault injection (I.1 wind_gust + I.2 thermal_layer + I.3 emi_interference + I.4 solar_flare)
#include "jihad/dynamics/structural_model.hpp"     // J-R7.7.5.24 — optional bending/envelope check

#include <array>
#include <atomic>
#include <cstdint>
#include <functional>
#include <map>
#include <memory>
#include <optional>
#include <string>
#include <vector>

// J-ATM-UNIFY.2 — forward declaration of the gnc air-data value type so
// `Simulator::air_data_flight_estimate()` can return it by value without
// dragging the full `jihad/gnc/types.hpp` (or its Eigen `StoredVec*`
// baggage) into every translation unit that includes `simulator.hpp`.
// The full definition is included by `simulator.cpp` where the accessor
// bodies live.
namespace jihad::gnc {
struct AirDataState;
}  // namespace jihad::gnc

namespace jihad::sim {

// Cooperative cancellation for host/design simulation runs. The token is
// sampled only between complete integration ticks, never inside an RK4 step.
class RunCancellationToken final {
   public:
    void request_cancel() noexcept {
        requested_.store(true, std::memory_order_release);
    }

    bool cancellation_requested() const noexcept {
        return requested_.load(std::memory_order_acquire);
    }

   private:
    std::atomic<bool> requested_{false};
};

// FRG-COMP-007 — physical stage-separation thruster ring. One assembly belongs
// to one stage boundary. Its activation is event-relative and comes only from
// the signed GNC Push command (or the physical burnout fallback for unsigned
// native fixtures); Vehicle/catalog data carries no absolute firing time.
// Thrusters are distributed uniformly around the body-X axis; each produces
// the same force and cant. The simulator resolves the individual force vectors
// and moment arms rather than flattening the device into motor thrust.
struct SeparationDeviceConfig {
    std::size_t stage_index = 0;  // zero-based stage that is being separated
    std::size_t thruster_count = 0;
    Scalar force_per_thruster_N = 0.0;
    Scalar duration_s = 0.0;
    Scalar axial_cant_deg = 0.0;
    Scalar ring_station_from_nose_m = 0.0;
    Scalar ring_radius_m = 0.0;
    Scalar clocking_offset_deg = 0.0;
};

// ---------------------------------------------------------------------------
// ReloadResult — outcome of a tuning overlay reload (R3.14, J-R3.14.3).
// ---------------------------------------------------------------------------
struct ReloadResult {
    std::size_t applied = 0;       // params that landed in the overlay
    std::size_t skipped = 0;       // params rejected (e.g. NaN)
    std::uint64_t tuning_version = 0;
};

using StateVector = Eigen::Matrix<Scalar, 15, 1>;

// Optional design-time terrain surface for round-Earth collision. Inputs are
// geodetic degrees and the result is WGS-84 height-above-ellipsoid (HAE), in
// metres. Implementations must be deterministic and side-effect free: the
// fixed-iteration terminal solve can query the same point more than once.
using GroundAltitudeHaeProvider =
    std::function<Scalar(Scalar latitude_deg, Scalar longitude_deg)>;

// ---------------------------------------------------------------------------
// SimSnapshot — diagnostics emitted per tick (and stored in history)
// ---------------------------------------------------------------------------
struct SimSnapshot {
    Scalar t = 0.0;
    // Provenance for a sub-step terminal event. Continuous telemetry is
    // interpolated to this timestamp and discrete fields use start-of-step ZOH;
    // consumers can distinguish that bounded reconstruction from a full RK
    // endpoint. Normal samples keep false/1.0.
    bool terminal_interpolated = false;
    Scalar terminal_interpolation_fraction = 1.0;
    Vector3 pos_ned = Vector3::Zero();
    Vector3 vel_ned = Vector3::Zero();
    Vector4 quat = Vector4(1.0, 0.0, 0.0, 0.0);
    Vector3 omega_body = Vector3::Zero();
    Scalar mass = 0.0;

    // ----- ECEF state view (J-GEO-ECEF.TRUE-INTEGRATOR slice 1b-B) ----------
    // Round-earth view of the translational state, derived from the launch-NED
    // pos/vel via the constant launch transform (pos_ecef = origin_ecef +
    // C_ECEF→NED^T · pos_ned ; vel_ecef = C_ECEF→NED^T · vel_ned). This is the
    // clean substrate for ECEF/ECI targeting + a future orbital path; the
    // simulator keeps integrating in launch-NED (the trajectory is identical —
    // the two frames are a constant rigid transform apart). Populated ONLY on
    // the ecef frame (when RocketDynamicsConfig::frame_honest_gravity is set);
    // on the flat_ned / tactical path both stay Zero() ⇒ byte-exact (Rule #20).
    Vector3 pos_ecef = Vector3::Zero();   // m, ECEF
    Vector3 vel_ecef = Vector3::Zero();   // m/s, ECEF
    // Gravity acceleration actually selected by the active plant model at
    // this snapshot (m/s², launch NED). Diagnostic/provenance only: consumers
    // must not feed it back into the dynamics. Unlike a separately recomputed
    // "expected gravity", this remains truthful for every supported gravity
    // profile, including isolated reference-parity profiles.
    Vector3 gravity_ned_m_s2 = Vector3::Zero();

    // Derived runtime values
    Scalar mach = 0.0;
    // Static atmospheric pressure actually consumed by propulsion at this
    // sample (Pa). Keep it explicit: reconstructing P from rho*R*T is not
    // exact for atmosphere profiles whose historical gas constant differs
    // from the canonical modern constant.
    Scalar pressure = 0.0;
    Scalar dynamic_pressure = 0.0;     // q_dyn (Pa)
    Scalar altitude = 0.0;             // m above launch
    // Round-Earth vertical truth (populated only when frame_honest_gravity is
    // enabled). `geodetic_altitude_m` is HAE above WGS-84;
    // `altitude_msl_m` is the navigation/atmosphere datum (HAE minus the
    // constant origin geoid offset); `ground_clearance_m` is the integrated
    // reference-point/CG HAE minus the configured local ground surface (terrain
    // provider when present, otherwise the constant fallback shell). It is not
    // a finite-body nose/tail/fin clearance. Keeping these separate from
    // `altitude` preserves flat-NED/pad-relative semantics while giving the
    // ECEF path explicit collision, display, and GNC vertical datums.
    Scalar geodetic_altitude_m = 0.0;
    Scalar altitude_msl_m = 0.0;
    Scalar ground_clearance_m = 0.0;
    bool has_geodetic_altitude = false;
    bool has_altitude_msl = false;
    Scalar density = 1.225;            // kg/m³
    Scalar temperature = 288.15;       // K
    Scalar speed_of_sound = 340.29;    // m/s

    // Propulsion
    Scalar thrust = 0.0;               // N
    Scalar mass_flow = 0.0;            // kg/s
    bool motor_on = false;

    // Aero coefficients (logging / diagnostics)
    Scalar alpha = 0.0;                // rad
    Scalar beta = 0.0;
    Scalar CA = 0.0;
    Scalar CN = 0.0;
    Scalar CM = 0.0;
    Scalar CM_static = 0.0;
    Scalar CM_damping = 0.0;
    Scalar CM_control = 0.0;
    Scalar CM_reference_transfer = 0.0;
    // J-MOC Phase 2 — wind-axis drag force (N), diagnostic only. Forwarded
    // verbatim from AeroState::drag_force_n; never read back into dynamics
    // (Rule #20 bit-exact). Surfaced to the HUD/WASM as the operator-visible
    // drag tile.
    Scalar drag_force_n = 0.0;
    // J-GNC-HINGE (2026-07-15) — per-fin hinge moment (N·m) this tick,
    // forwarded verbatim from AeroState::hinge_moment_Nm (aero-truth actuator
    // load, Rule #108 single-source). Diagnostic only — never read back into
    // dynamics (Rule #20 bit-exact). All-zero when the aero model has no
    // ch_delta table. The closed-loop trace streams it as the in-flight
    // per-fin hinge-moment time-history.
    std::array<Scalar, 4> hinge_moment_per_fin_Nm{0.0, 0.0, 0.0, 0.0};
    // J-GNC-HINGE — true when the aero model has a ch_delta table (the values
    // above are real hinge data, so a zero is a genuine zero-deflection load).
    bool has_hinge_moment = false;

    // Forces & moments in body frame
    Vector3 forces_body = Vector3::Zero();
    Vector3 moments_body = Vector3::Zero();
    // Physical separation-device force already included in `forces_body`.
    // Diagnostic only; exactly zero unless an authored separation device is
    // active (or a sealed historical compatibility pulse is being replayed).
    Vector3 separation_device_force_body_N = Vector3::Zero();
    Vector3 separation_device_moment_body_Nm = Vector3::Zero();
    // Accelerometer truth for the kinematics actually executed during this
    // tick (m/s², body frame). A launcher-owned tick includes support,
    // ejector, or rail reaction forces that are absent from the unconstrained
    // free-body `forces_body` above.
    Vector3 executed_specific_force_body_m_s2 = Vector3::Zero();
    bool has_executed_specific_force_body = false;
    // Executed plant diagnostics. These are emitted from the same inertia
    // lookup and angular RHS used for this snapshot's k1 evaluation; they are
    // never fed back into dynamics. The scalar pitch fields remain as stable
    // compatibility aliases for existing consumers.
    Vector3 angular_accel_body_rad_s2 = Vector3::Zero();
    Scalar pitch_inertia_kg_m2 = 0.0;
    Scalar pitch_angular_accel_rad_s2 = 0.0;

    // Actuator state
    Vector4 fin_deflections = Vector4::Zero();   // post-actuator dynamics

    // Phase 10 — saturation telemetry (one bit per fin).
    // ``fin_pos_saturated[i]``  → ``|delta[i]|`` is at the position bound.
    // ``fin_rate_saturated[i]`` → ``|d delta/dt|`` is at the rate bound.
    // ``any_saturated`` is a convenience aggregate (bitwise OR over all fins).
    // ``motor_anomaly`` flags an execution loss: the source requested positive
    // base thrust but final thrust is zero/non-finite while motor_on=true.
    // A physical ignition ramp may legally start at base thrust == 0.
    // @req SR-CTRL-007 SR-LOG-001
    std::array<bool, 4> fin_pos_saturated{false, false, false, false};
    std::array<bool, 4> fin_rate_saturated{false, false, false, false};
    bool any_saturated = false;
    bool motor_anomaly = false;

    int flight_phase = 0;              // FlightPhase enum int

    // R3.14 — Tuning overlay version stamped at every step. Lets a
    // downstream consumer (UI, audit) tell a snapshot apart from one
    // taken before the most recent live reload.
    std::uint64_t tuning_version = 0;

    // Structural reduced-order diagnostics. A model with geometry emits raw
    // circular-annulus section estimates. ``structural_margin_available`` is
    // the authority bit: false means the rigid-body loads and/or material are
    // not qualified, so no safety/failure conclusion may be drawn.
    // @req SR-STR-001 SR-STR-WIRE-001
    bool   structural_enabled = false;
    bool   structural_envelope_violated = false;
    bool   structural_estimate_advisory = false;
    bool   structural_margin_available = false;
    Scalar bending_stress_margin = 0.0;    // valid only when flag above=true
    Scalar axial_stress_pa = 0.0;
    Scalar bending_stress_pa = 0.0;
    Scalar torsional_shear_pa = 0.0;
    Scalar combined_von_mises_stress_pa = 0.0;
    Scalar structural_wall_thickness_m = 0.0;
    Scalar structural_outer_radius_m = 0.0;
    int structural_stage_index = -1;

    // J-R7.11.2 Phase C — Per-stage telemetry.
    //
    // Multi-stage runs leak no per-stage info pre-J-R7.11.2: operators
    // cannot tell which stage is firing, when separation events
    // happened, or how much propellant remains in the active stage.
    // The fields below mirror what ``MassPropertiesSnapshot`` exposes
    // (already populated by the runtime via ``mass_model_->snapshot
    // (t)``) and forward it on every tick so the run history shows
    // a per-stage timeline.
    //
    // Single-stage runs: current_stage = 0, num_stages = 1 (bit-exact
    // with the legacy SimSnapshot before this addition).
    //
    // @req SR-DSN-MULTISTAGE-TELEMETRY-001
    int   current_stage = 0;
    int   num_stages = 1;
    Scalar stage_propellant_remaining_kg = 0.0;
    Scalar stage_burn_time_remaining_s = 0.0;
    bool   stage_separation_event = false;  // true on the tick of separation
    Scalar total_separated_mass_kg = 0.0;

    // ─────────────────────────────────────────────────────────────────
    // J-FAULT.7-WIRE + J-FAULT.10-WIRE + J-FAULT.8.4-WIRE (2026-06-08)
    // Mission-level environment / comms / power fault accumulators
    // forwarded from the Simulator's fault managers each tick. The
    // downstream consumers (navigation backends, FCS fault manager
    // pre-tick hook) read these fields instead of querying the
    // managers directly — this keeps the consumers manager-agnostic
    // (Rule #23 single channel) and avoids passing 3 manager pointers
    // through every backend. Default values preserve Rule #20
    // bit-exact when no manager is attached OR no fault is armed.
    //
    //   - fault_gps_position_offset_ned: F.4 spoofing (NED metres)
    //   - fault_gps_jammed: F.5 jamming (force-skip GPS this tick)
    //   - fault_emi_jammed_channels: I.3 EMI bitmask
    //                                (bit 0 = GPS, 1 = Mag,
    //                                 2 = Baro, 3 = Pitot)
    //   - fault_solar_severity: I.4 [0, 1] severity scalar
    //                          (0 = no event, 1 = X-class flare)
    //   - fault_bus_voltage_V: G.1-G.3 current accumulator value
    //                          (forwarded from PowerFaultManager
    //                           after its tick)
    //   - fault_bus_brownout: G.1-G.3 convenience flag — true when
    //                          fault_bus_voltage_V < default brownout
    //                          threshold (kDefaultBrownoutThresholdV)
    //   - fault_can_bus_down: F.1 CAN bus drop — true when the CAN bus
    //                         is marked down this tick; downstream
    //                         sensor reads + actuator commands are
    //                         dropped (mirrors real bus arbitration loss)
    //
    // @req SR-FAULT-WIRE-001
    Vector3 fault_gps_position_offset_ned = Vector3::Zero();
    bool fault_gps_jammed = false;
    std::uint8_t fault_emi_jammed_channels = 0;
    Scalar fault_solar_severity = 0.0;
    Scalar fault_bus_voltage_V = 0.0;
    bool fault_bus_brownout = false;
    bool fault_can_bus_down = false;

    // J-FAULT.9-RUNNER-DT-WIRE (2026-06-08) — H.4 wcet_violation
    // perturbed dt visibility. Holds the dt the FcsFaultManager
    // computed for this tick (= cfg_.dt × delay_factor when armed,
    // else cfg_.dt). The runner can read this and feed it to the
    // EKF predict step instead of the nominal cfg_.dt; for now the
    // field is populated for operator-visible telemetry + audit evidence.
    // `fault_wcet_active` distinguishes a real perturbed tick from the nominal
    // dt value; `fault_wcet_skip_tick` carries the configured recovery mode;
    // and the cumulative count is native consumer evidence for reporting.
    Scalar fault_wcet_perturbed_dt_s = 0.0;
    bool fault_wcet_active = false;
    bool fault_wcet_skip_tick = false;
    int fault_wcet_perturbed_ticks = 0;
};

// ---------------------------------------------------------------------------
// IntegratorKind — fixed-step ODE integrator selector for `Simulator::step`.
//
// J-UI-REACH-PH1.1 (schema/UI staged the Page 4.1 dropdown) +
// J-SIM-INTEGRATOR-FIXED-EULER (2026-06-03 — wires the first of the
// 3 non-rk4 options). The rk45 + dop853 entries remain STAGED —
// adding either is a separate session per MOCK_DEBT::simulator-
// integrator-{rk45,dop853}-pending. The endpoint's 422 gate rejects
// them with `reason: integrator_not_supported` until those sessions
// land.
//
//   Rk4         — 4-stage Runge-Kutta (Simulator's legacy hand-rolled
//                 step), available as an explicit operator choice.
//   FixedEuler  — 1-stage explicit Forward Euler. Debug-aid only —
//                 first-order accurate, unconditionally unstable for
//                 stiff aero. Use for integrator convergence baselines,
//                 NOT production runs. @req SR-MISSION-INTEGRATOR-001
// CLOSED-ENUM (Rule #24): adding a new integrator requires
//   - Simulator::step() dispatch branch + corresponding sub-tick stages.
//   - presets.py build_simulator_with_aero_report `integrator_kind` arg
//     translation from string.
//   - py_glue/bindings/jihad_py_module.cpp pybind enum value.
//   - py_glue/m13_py/server/app.py gate relaxation + per-integrator
//     parity / convergence tests.
// ---------------------------------------------------------------------------
enum class IntegratorKind {
    Rk4 = 0,
    FixedEuler = 1,
    Rk45 = 2,
};

const char* to_string(IntegratorKind k) noexcept;

// ---------------------------------------------------------------------------
// SimConfig — orchestration parameters (no physics tuning here)
// ---------------------------------------------------------------------------
struct SimConfig {
    Scalar dt = simulation_policy::kDefaultDtS;  // integration step (s)
    Scalar duration = 30.0;            // max sim time (s)
    Scalar history_min_dt = 0.01;      // minimum spacing between history entries
    bool log_history = true;
    bool stop_on_ground_impact = true;
    Scalar ground_altitude_m = 0.0;    // when altitude drops below → terminate

    // Optional design-run terminal surface.  This is distinct from physical
    // ground impact and from a miss-distance acceptance threshold: after the
    // minimum flight time, terminate on the first propagated state below the
    // configured WGS-84 HAE shell.  It ports the Raj v4 ``t > 100 && Ht > hm``
    // trajectory-authoring loop without forcing every candidate to integrate
    // to the 1000 s safety horizon.  Disabled by default so ordinary mission
    // simulation remains bit-exact.
    bool stop_on_descending_altitude_shell = false;
    Scalar descending_altitude_shell_hae_m = 0.0;
    Scalar descending_altitude_shell_min_time_s = 100.0;

    // Round-Earth constant ground fallback (m HAE above WGS-84). Consumed ONLY
    // when RocketDynamicsConfig::frame_honest_gravity is true and no provider
    // is configured. The ECEF path never uses the launch-tangent plane z=0.
    // `ground_altitude_m` retains its legacy pad-relative meaning on flat_ned,
    // so that path remains bit-exact.
    Scalar ground_altitude_hae_m = 0.0;

    // Optional route-aware ECEF terrain surface. When present, every ECEF
    // clearance query (including the bounded Hermite/bisection terminal solve)
    // evaluates HAE_ground(latitude_deg, longitude_deg). A non-finite or
    // physically impossible result fails loudly; it never falls back to the
    // constant shell. Empty keeps the legacy constant-shell path bit-exact.
    GroundAltitudeHaeProvider ground_altitude_hae_provider{};

    // J-AIR.4.1 (G5) — free-fall delay before motor ignition (s). An
    // air-dropped powered weapon falls clear of the carrier for ``drop_delay_s``
    // before its motor lights; the thrust curve is shifted by this delay and the
    // motor reads OFF (zero thrust) during the free-fall. 0.0 ⇒ immediate
    // ignition at t=0 (bit-exact legacy ground/air launch). Set from
    // ``RunRequest.launch_mode.drop_delay_s`` for an air launch.
    Scalar drop_delay_s = 0.0;

    // FRG-COMP-007 — complete catalog/operator-authored separation devices.
    // Empty is the identity for single-stage vehicles. A device may only
    // belong to a non-final stage; the Python boundary enforces that relation
    // and the native constructor enforces the physical envelope.
    std::vector<SeparationDeviceConfig> separation_devices{};

    // Historical sealed-source replay input. New catalog/operator runs use
    // `separation_devices`; these fields remain solely so already-signed
    // reference artifacts can still be replayed bit-for-bit.
    //
    // This is neither motor thrust nor launcher support. The ordinary
    // simulator default is the all-zero identity below. A non-zero pulse is
    // accepted only when the internal reference generator also supplies
    // reference-compatibility authorization.
    bool reference_separation_pulse_enabled = false;
    bool reference_compatibility_authorized = false;
    Scalar reference_separation_pulse_start_s = 0.0;
    Scalar reference_separation_pulse_duration_s = 0.0;
    Vector3 reference_separation_pulse_force_body_N = Vector3::Zero();

    // J-R7.59 — Launch-site MSL altitude (m). The atmosphere model is queried
    // at MSL = (height above launch pad, i.e. −pos_ned.z) + launch_altitude_m,
    // so a ground launch from a high-altitude site sees the correct (thinner)
    // air density. ONLY shifts the atmosphere reference — the NED frame origin
    // stays at the pad, so the reported `snap.altitude`, ground-impact
    // termination, apogee KPI and target-pose anchoring are all unchanged.
    // Default 0.0 ⇒ bit-exact sea-level legacy path. Bounds enforced in the
    // ctor via physical_envelope::assert_sim_launch_altitude_m (Rule #32).
    Scalar launch_altitude_m = 0.0;

    // Wind in NED — passed to aerodynamics each tick (steady wind only).
    Vector3 wind_ned = Vector3::Zero();

    // R3.8.8 — Nose-tip radius (m) consumed by Sutton-Graves to derive the
    // stagnation heat flux fed into the optional ``AblationModel``. Only
    // consulted when the simulator was built with an ablation handle.
    // Default 0.05 m matches a typical tactical-missile nose; larger
    // re-entry shapes use 0.1–0.5 m. Smaller R_n → higher flux → more
    // ablation per second.
    Scalar nose_radius_m = 0.05;

    // R3.8.9 — Initial spin rate (rad/s). Only consulted when the
    // simulator was built with ``stabilization_mode == Spin`` AND a
    // ``SpinStabilizationModel`` handle. The value seeds
    // ``spin_omega_rad_s_`` at ``initialize()`` time; subsequent
    // simulation ticks integrate spin decay via
    // ``SpinStabilizationModel::spin_decay_rate_rad_s2``. Typical
    // artillery shells: 100–1500 rad/s (≈ 16–240 Hz spin).
    Scalar initial_spin_rate_rad_s = 0.0;

    // R3.x — G-load envelope (multiples of g_earth = 9.80665 m/s²).
    //
    // The constraint is checked each tick after integration using the
    // body-frame specific force divided by ``kG``. A strict breach is
    // recorded for evaluation and reporting; it never commands or changes
    // the vehicle's in-flight phase.
    //
    // ``g_load_max <= 0`` disables the check (default ⇒ legacy
    // behaviour bit-exact).
    //
    // @req SR-CONS-GLOAD-001
    Scalar g_load_max = 0.0;

    // Structural-envelope + geofence evaluation limits.
    //
    // Each limit is checked every tick after integration. A strict breach is
    // accumulated as a qualification result and does not stop the trajectory
    // or enter the flight-phase state machine. Each ``<= 0`` disables that
    // evaluation limit.
    //
    //   max_q_pa                  — dynamic-pressure ceiling q̄ (Pa).
    //   geofence_max_range_m      — radial horizontal distance from launch.
    //   geofence_max_altitude_m   — altitude above launch.
    //   geofence_lateral_bound_m  — |cross-track| from the launch azimuth.
    //   geofence_reference_heading_rad — launch azimuth (rad, 0 = North,
    //                              +East) used to resolve cross-track. Only
    //                              consulted when geofence_lateral_bound_m > 0.
    //
    // @req SR-CONS-ENVELOPE-001
    Scalar max_q_pa = 0.0;
    Scalar geofence_max_range_m = 0.0;
    Scalar geofence_max_altitude_m = 0.0;
    Scalar geofence_lateral_bound_m = 0.0;
    Scalar geofence_reference_heading_rad = 0.0;

    // System/operator numerical policy. RK4 is the production default at the
    // native boundary as well as Python/TypeScript. ``FixedEuler`` remains a
    // debug aid only.
    IntegratorKind integrator_kind = IntegratorKind::Rk4;

    // Design/reference qualification only: split the pure free-flight RK4
    // propagation inside one outer simulator tick while keeping launcher,
    // actuator, phase, staging, history, and other discrete side effects at
    // the unchanged outer ``dt`` cadence.  The production/default value 1 is
    // exactly the historical single RK4 step.  Values above 1 are admitted
    // only for RK4 and are bounded in the Simulator constructor.
    std::uint32_t rk4_continuous_substeps = 1U;

    // Recovered SUBSYS.CPP/ SUBMATH.CPP source ordering.  The propulsion
    // sample and mass properties selected at the output boundary remain
    // fixed for the complete 0.01 s Gill recurrence; fuel accumulated by
    // that recurrence becomes visible only at the next output boundary.
    // False keeps the ordinary analytical prescribed-curve authority.
    bool legacy_output_boundary_propulsion = false;

    // Output-divergence failure policy. This is a simulation integrity gate,
    // not a vehicle command or flight phase.
    //
    // The J-DIVERGE guard detects a run whose OUTPUT went
    // physically implausible: (1) the state vector went non-finite
    // (NaN/Inf), (2) dynamic pressure > 10 MPa, or (3) lateral specific
    // force > 100 g. Cases (2)+(3) are FINITE but extreme — they are the
    // symptom the operator WANTS to watch unfold (an autopilot limit-cycle
    // that explodes body rates until departure). Halting on them hides the
    // very failure the GNC Live-Lab exists to expose (R7.34 sandbox
    // philosophy: "let me change any detail and watch how the rocket
    // behaves").
    //
    // Policy (Rule #13 fail-loud is preserved in BOTH modes — the
    // `divergence_detected_` flag + `divergence_reason_` are ALWAYS recorded,
    // so the red output-divergence warning still ships):
    //   * true  (cert / strict_physics_check): any divergence makes the
    //            simulation fail and stops integration.
    //   * false (sandbox default via strict_physics_check=false): the
    //            FINITE divergences (max_q / lateral_g) do NOT stop the
    //            loop; it runs to `duration` so the operator sees the full
    //            limit-cycle / departure in the charts. A non-finite state
    //            (NaN/Inf) ALWAYS fails regardless of this flag — you
    //            cannot integrate past NaN (every later sample is NaN and
    //            the charts would blank out), so continuing shows nothing.
    //
    // @req SR-CONS-ENVELOPE-001 Rule #13 Rule #15 Rule #20
    bool fail_on_output_divergence = true;
};

// ---------------------------------------------------------------------------
// StabilizationMode — R3.8.9 modal control architecture.
//
// Selects which physics + which control authority dominate the rocket's
// attitude dynamics. The mode is *immutable for the lifetime of a
// simulation* (i.e., changing mode requires a fresh ``Simulator``)
// because each mode wires up a different set of force-and-moment
// generators in ``compute_derivative``:
//
//   Fin  — Aerodynamic stability via tail/canard fins. The default;
//          legacy behaviour pre-R3.8.9.
//   Spin — Gyroscopic stability via roll-rate. Adds Magnus body-frame
//          force from `SpinStabilizationModel::magnus_force_body` and
//          integrates roll-axis spin decay each tick. Used for
//          artillery shells, sounding rockets, kick-stages.
//   Tvc  — Thrust-vector control via gimbaled engine nozzle (FORWARD-
//          DECLARED). The enum + wire shape are stable, but NO TVC physics
//          are wired yet: ``compute_derivative`` does not branch on ``Tvc``,
//          so a Tvc run flies with the SAME fin-only aerodynamic control
//          authority as ``Fin`` — there is no nozzle-deflection → moment
//          path. A real gimbal-actuator model (deflection → body moment in
//          the allocator + dynamics tick) is the scheduled work.
//   Rcs  — Cold-gas reaction-control thrusters (exo-atmospheric / fine-
//          pointing), forward-declared like ``Tvc``: the ``ColdGasRcs``
//          model is NOT yet attached from this picker, so an Rcs run also
//          flies with fin-only authority.
//
// Only the ``Spin`` branch attaches an extra physics model (Magnus side-
// force + roll-axis decay) in ``compute_derivative``. ``Fin`` is the real
// default; ``Tvc`` / ``Rcs`` are forward-declared hints that currently
// produce trajectories IDENTICAL to ``Fin`` (no gimbal / thruster physics
// yet). Tracked in ``MOCK_DEBT::tvc-rcs-stabilization-physics-gap``; every
// Tvc/Rcs run emits a ``rule-16-stabilization-physics-gap`` advisory so the
// operator sees the gap in-flow (Rule #13 / Rule #16 honest disclosure).
//
// @req SR-AER-SPIN-005
// CLOSED-ENUM (Rule #24): adding StabilizationMode requires:
//   - simulator.cpp::to_string() + step() dispatch branch
//   - presets.py stabilization decoding + wizard Stage 3.4 picker
//   - shared/schemas/enums/vehicle.yaml + TS codegen
//   - MOCK_DEBT::tvc-rcs-stabilization-physics-gap follow-up (TVC/RCS gap)
//   - DAL B reviewer pass (drives entire stabilization physics path)
// Rationale: 4 modes (Fin / Spin / Tvc / Rcs) cover the canonical
// stabilization-method taxonomy. A new mode = new physics regime
// (e.g. cold-gas RCS, MEMS-based) requiring its own model + SR.
// ---------------------------------------------------------------------------
enum class StabilizationMode {
    Fin = 0,
    Spin = 1,
    Tvc = 2,
    Rcs = 3,
};

// Closed material identity carried beside each per-stage AblationModel.
// AblationModel intentionally owns only numerical material properties; this
// enum preserves the authored identity needed for truthful run-result
// provenance without comparing floating-point property bundles after flight.
enum class AblationMaterialKind : std::uint8_t {
    Unspecified = 0,
    CarbonCarbon = 1,
    Pica = 2,
    SilicaPhenolic = 3,
    Cork = 4,
};

// (IntegratorKind enum defined earlier — above SimConfig — so SimConfig's
// `integrator_kind` member sees the full type. J-SIM-INTEGRATOR-FIXED-EULER.)

const char* to_string(StabilizationMode m) noexcept;

// ---------------------------------------------------------------------------
// ControlMode — orchestration knob for the operator-in-the-loop
// playground (R4). Decides what fin command actually reaches the
// physics integrator on the next ``step()``.
//
//   Auto    — caller-supplied fin_cmd_rad is used as-is (legacy behaviour
//             before R4; this remains the default).
//   Manual  — operator override (set via set_fin_command) wins; the
//             caller-supplied fin_cmd_rad is ignored. If no override is
//             set, falls back to caller-supplied (so the loop never
//             stalls).
//   Hybrid  — override is added on top of the caller-supplied command,
//             then per-fin clipped to ±π/2 rad. Lets the operator
//             nudge an autopilot in flight.
//
// @req SR-UX-061 mode switch persists, audit row written
// CLOSED-ENUM (Rule #24): adding ControlMode requires:
//   - simulator.cpp::to_string() + step() command-resolution branch
//   - set_fin_command override path + audit row mapping
//   - Stage 4.5 Simulate runtime UI + operator-override controls
//   - DAL C reviewer pass (R4 playground; audit chain not flight-critical)
// Rationale: 3 modes (Auto caller / Manual operator-override / Hybrid
// nudge) cover the canonical operator-in-loop control modes. A new
// mode = new override-vs-autopilot policy.
// ---------------------------------------------------------------------------
enum class ControlMode {
    Auto = 0,
    Manual = 1,
    Hybrid = 2,
};

const char* to_string(ControlMode m) noexcept;

// ---------------------------------------------------------------------------
// Simulator — owns state + history; takes pre-built physics models.
// ---------------------------------------------------------------------------
class Simulator {
   public:
    Simulator(
        SimConfig config,
        std::shared_ptr<dynamics::RocketDynamics> dynamics,
        std::shared_ptr<dynamics::AtmosphereModel> atmosphere,
        // J-PROP.B — accepts the unified interface; a PropulsionModel (static
        // curve) upcasts implicitly so every legacy caller is unchanged, while
        // a live AirBreathingDeckEngine (turbofan/turbojet) can be passed
        // directly without a throwaway curve (Rule #24 extensibility).
        std::shared_ptr<dynamics::IPropulsionSource> propulsion,
        std::shared_ptr<dynamics::AerodynamicsModel> aero,
        std::shared_ptr<dynamics::ActuatorModel> actuator,
        std::shared_ptr<dynamics::FlightPhaseManager> phase_mgr,
        // Optional reference to the shared mass model used by ablation,
        // separation/fault effects, and mass-property telemetry. Callers
        // that do not need those integrations may omit it.
        std::shared_ptr<dynamics::MassPropertiesModel> mass_model = nullptr,
        // R3.8.8 — optional TPS ablation model. When non-null the
        // simulator computes the stagnation heat flux each tick via
        // ``ThermalModel::sutton_graves_flux`` and the wall temperature
        // via ``HighMachAero::stagnation_temperature_K``, feeds them to
        // ``AblationModel::step(dt)``, and propagates the resulting
        // body-X CG shift into the mass model through ``shift_cg``. A
        // mass model is required for the CG shift to take effect; if
        // ``mass_model == nullptr`` the ablation state is still tracked
        // but the integrator sees no kinetic response.
        //
        // @req SR-AER-ABL-003
        std::shared_ptr<dynamics::AblationModel> ablation = nullptr,
        // R3.8.9 — stabilization-mode selector + optional Spin model.
        // ``mode == Spin`` requires a non-null ``spin_model``; the other
        // three modes (Fin/Tvc/Rcs) ignore ``spin_model`` and use the
        // existing aerodynamics + allocator pipeline. Default ``Fin`` +
        // nullptr keeps every legacy run bit-exact.
        //
        // @req SR-AER-SPIN-005
        StabilizationMode mode = StabilizationMode::Fin,
        std::shared_ptr<dynamics::SpinStabilizationModel> spin_model =
            nullptr);

    // Set initial conditions.  Mass defaults to dynamics->get_mass(0).
    void initialize(const Vector3& pos_ned, const Vector3& vel_ned,
                    const Vector4& quat, const Vector3& omega_body,
                    Scalar mass = -1.0);

    // Single integration step using RK4.
    // fin_cmd_rad: commanded fin angles (rad).  Actuator dynamics are applied
    // before the forces are computed. The effective command may be
    // overridden by ``set_fin_command`` depending on the active
    // ``ControlMode`` (see enum docs above).
    // Returns true if the simulation should continue.
    bool step(const std::array<Scalar, 4>& fin_cmd_rad);

    // ClosedLoopRunner terminal handoff. A success-radius crossing is detected
    // from the relative segment spanning the just-completed integration step;
    // this method rewinds the terminal kinematic state/snapshot/history/clock to
    // the crossing fraction. It never clamps: a non-finite or out-of-[0,1]
    // fraction is a caller-contract violation and fails loudly (Rule #13/#32).
    // Model-internal accumulators have already advanced through the full fixed
    // step, but no further tick is permitted after this terminal handoff.
    void finalize_last_step_at_fraction(Scalar fraction);

    // Record the current state as a terminal history sample without advancing
    // physics (used when a run starts inside an enabled intercept sphere).
    void finalize_current_state();

    bool terminal_finalized() const noexcept { return terminal_finalized_; }

    // Run until duration, ground impact, or other termination.
    // The control_fn receives the current snapshot and returns commanded
    // fin angles for the next step. Override / mode rules apply identically
    // to the ``step()`` direct path.
    using ControlFn =
        std::function<std::array<Scalar, 4>(const SimSnapshot& snap)>;
    void run(ControlFn control_fn);

    // Returns false only when cooperative cancellation was observed before
    // the next complete tick; true means ordinary physical termination.
    bool run_interruptible(ControlFn control_fn,
                           const RunCancellationToken& cancellation);

    // J-R7.7.5.24 — Attach a structural model so each tick runs the
    // bending-stress / envelope check. Ownership transfers; pass
    // ``nullptr`` (or simply never call this) to keep the legacy path
    // where structural fields in the snapshot stay at defaults.
    // Idempotent — calling again replaces the model.
    //
    // @req SR-STR-WIRE-001
    void set_structural_model(
        std::unique_ptr<dynamics::StructuralModel> model) noexcept;

    // Strict, index-aligned per-stage structural geometry. Null slots are
    // meaningful and disable the estimate for that stage. On separation the
    // active pointer is always replaced, including with nullptr, so a
    // booster's wall/material can never leak into the surviving vehicle.
    void set_per_stage_structural_models(
        std::vector<std::shared_ptr<dynamics::StructuralModel>> models);

    bool has_per_stage_structural_config() const noexcept {
        return !per_stage_structural_.empty();
    }

    // Read-only accessor — true iff a structural model is attached.
    bool has_structural_model() const noexcept {
        return static_cast<bool>(structural_model_);
    }

    // ----- J-FAULT.2.1 — Actuator fault injection ABI --------------------
    //
    // Build + attach an ActuatorFaultManager from a declarative config.
    // The Simulator owns the manager + drives `manager->step(sim_t_)`
    // each tick BEFORE `actuator_->update(cmd, dt)` so the fault's
    // effect (e.g. servo_stuck → jam_fin) takes hold before the
    // rate-limit + saturation pipeline runs.
    //
    // Pass a default-constructed (no-fault) config or call
    // `clear_actuator_fault_config()` to detach. Idempotent — calling
    // again replaces the manager.
    //
    // Rule #6: the manager + the IActuatorFaultInjector subclasses are
    // design_only. This method is the ONLY place flight-essential
    // Simulator code touches the design_only fault types — even here
    // they enter through a design_only header that's only pulled in
    // by the Simulator's own design_only TU. The flight binary never
    // sees the fault path because the cfg field defaults to no-fault.
    //
    // Lifecycle: attach BEFORE `initialize()` so the fault state is
    // synchronised with the initial actuator state.
    void set_actuator_fault_config(
        const fault_injection::actuator_faults::ActuatorFaultConfig& cfg);

    /// Detach the actuator fault manager (returns to pre-J-FAULT.2.1
    /// byte-identical behaviour). Idempotent.
    void clear_actuator_fault_config() noexcept;

    [[nodiscard]] bool has_actuator_fault_manager() const noexcept {
        return static_cast<bool>(actuator_fault_manager_);
    }

    // Const accessor for tests + telemetry.
    [[nodiscard]] const fault_injection::actuator_faults::ActuatorFaultManager*
    actuator_fault_manager() const noexcept {
        return actuator_fault_manager_.get();
    }

    // ----- J-FAULT.3.5 — Engine fault injection ABI ----------------------
    //
    // Build + attach an EngineFaultManager from a declarative config. The
    // Simulator owns the manager + drives `manager->step(t_)` each tick
    // BEFORE `propulsion_->evaluate(...)` so the cumulative thrust
    // modulation multiplier is current when the per-tick thrust is read.
    // The Simulator then applies `thrust *= (1.0 + multiplier)` to the
    // propulsion output BEFORE handing it to the dynamics.
    //
    // Pass a default-constructed (no-fault) config or call
    // `clear_engine_fault_config()` to detach. Idempotent — calling again
    // replaces the manager.
    //
    // Rule #6: the manager + the IEngineFaultInjector subclasses are
    // design_only. This method is the ONLY place flight-essential
    // Simulator code touches the design_only fault types — even here
    // they enter through a design_only header that's only pulled in by
    // the Simulator's own design_only TU. The flight binary never sees
    // the fault path because the cfg field defaults to no-fault.
    //
    // Sibling of `set_actuator_fault_config` (J-FAULT.2.1) + the future
    // Phase 3 engine-fault subsessions (Agent 1's flameout, future
    // thrust_anomaly, nozzle_burn_through). Pogo (C.6) is NOT here — it
    // is permanent flight_essential physics owned by `set_pogo_event`.
    //
    // Lifecycle: attach BEFORE `initialize()` so the manager sees t_=0
    // on the first tick (matches the actuator + Pogo conventions).
    void set_engine_fault_config(
        const fault_injection::engine_faults::EngineFaultConfig& cfg);

    /// Detach the engine fault manager (returns to pre-J-FAULT.3.5
    /// byte-identical thrust path). Idempotent.
    void clear_engine_fault_config() noexcept;

    [[nodiscard]] bool has_engine_fault_manager() const noexcept {
        return static_cast<bool>(engine_fault_manager_);
    }

    /// Const accessor for tests + telemetry. nullptr until first
    /// `set_engine_fault_config` call with a non-empty config.
    [[nodiscard]] const fault_injection::engine_faults::EngineFaultManager*
    engine_fault_manager() const noexcept {
        return engine_fault_manager_.get();
    }

    // ── J-FAULT.5 — separation fault injection ───────────────────
    //
    // Attaches a SeparationFaultManager that consults the operator's
    // 4 separation pathologies (D.4 asymmetric_separation + D.5
    // bolt_failure + D.6 fairing_failure + D.7 drop_tank_failure) at
    // two points each tick:
    //   * BEFORE `mass_model_->execute_separation` — to suppress the
    //     event when the operator armed a D.5/D.6/D.7 injector that
    //     scope-matches the pending separation_mode.
    //   * AFTER  `mass_model_->execute_separation` succeeded — to
    //     apply D.4 asymmetric angular kick to the state vector.
    //
    // Bit-exact baseline (Rule #20): pre-attach + an empty config
    // both leave the separation hot path unchanged. Sibling pattern
    // of `set_actuator_fault_config` + `set_engine_fault_config`.
    void set_separation_fault_config(
        const fault_injection::separation_faults::SeparationFaultConfig& cfg);

    /// Detach the separation fault manager. Idempotent.
    void clear_separation_fault_config() noexcept;

    [[nodiscard]] bool has_separation_fault_manager() const noexcept {
        return static_cast<bool>(separation_fault_manager_);
    }

    /// Const accessor for tests + telemetry. nullptr until first
    /// `set_separation_fault_config` call with a non-empty config.
    [[nodiscard]] const fault_injection::separation_faults::SeparationFaultManager*
    separation_fault_manager() const noexcept {
        return separation_fault_manager_.get();
    }

    // ── J-FAULT.9 — FCS fault injection ABI ──────────────────────
    //
    // Build + attach an FcsFaultManager from a declarative config. The
    // Simulator owns the manager + queries it at 3 hook points each
    // tick:
    //
    //   * pre-tick step (BEFORE the EKF + control update) — checks
    //     H.1 watchdog_timeout (one-shot state reset) + H.3
    //     stack_overflow (subsystem kill).
    //
    //   * snapshot-corruption (AFTER truth snapshot built, BEFORE it
    //     reaches the EKF) — H.2 math_nan poisons one field.
    //
    //   * dt perturbation (BEFORE the EKF predict) — H.4 wcet_violation
    //     stretches the dt.
    //
    // Pass a default-constructed (no-fault) config or call
    // `clear_fcs_fault_config()` to detach. Idempotent — calling again
    // replaces the manager.
    //
    // Rule #6: the manager + injectors are design_only. The Simulator
    // header only forward-declares the manager type; the implementation
    // unit pulls the design_only headers.
    //
    // Lifecycle: attach BEFORE `initialize()` so the manager sees
    // t_=0 on the first tick (mirrors the actuator + engine + pogo
    // conventions). Bit-exact baseline (Rule #20): when no FCS fault
    // is configured the manager is null and every hook point falls
    // through to its no-fault behaviour byte-identically.
    void set_fcs_fault_config(
        const fault_injection::fcs_faults::FcsFaultConfig& cfg);

    /// Detach the FCS fault manager. Idempotent.
    void clear_fcs_fault_config() noexcept;

    [[nodiscard]] bool has_fcs_fault_manager() const noexcept {
        return static_cast<bool>(fcs_fault_manager_);
    }

    /// Const accessor for tests + telemetry. nullptr until first
    /// `set_fcs_fault_config` call with a non-empty config.
    [[nodiscard]] const fault_injection::fcs_faults::FcsFaultManager*
    fcs_fault_manager() const noexcept {
        return fcs_fault_manager_.get();
    }

    /// Whether the FCS is currently in post-watchdog-reset recovery
    /// window (autopilot output is held at zero). Exposed for tests +
    /// audit-log + Vue UI surface. Default false ⇒ no fault armed.
    [[nodiscard]] bool fcs_in_watchdog_recovery() const noexcept {
        return fcs_watchdog_recovery_remaining_s_ > 0.0;
    }

    // ── J-FAULT.7 — Communications fault injection ABI ───────────
    //
    // Build + attach a CommsFaultManager from a declarative config.
    // The Simulator owns the manager + queries it per-tick. Empty cfg
    // ⇒ skip → no per-tick cost (Rule #20 byte-exact baseline).
    //
    // The manager exposes 5 query accessors the wider-sweep callsite
    // wiring will consume:
    //   * is_can_bus_down(t)    — F.1 (currently a flag; CAN driver
    //                              + bridge consumers wire later)
    //   * is_telemetry_down(t)  — F.3 (currently a flag; WS relay +
    //                              REST endpoint consumers wire later)
    //   * is_gps_jammed(t)      — F.5 (currently a flag; nav backend
    //                              GPS update path wires later)
    //   * gps_position_offset_ned(t, out) — F.4 (currently writes the
    //                              NED-frame offset; nav backend adds
    //                              it to the true GPS measurement)
    //   * the F.2 uart_corruption counter is observable via the
    //     injector accessor — frame mangling wires later.
    //
    // Rule #6: manager + injectors are design_only; Simulator header
    // pulls the design_only fwd-decl via the #include above.
    //
    // Lifecycle: attach BEFORE `initialize()` so the manager sees t=0
    // on the first tick. The CommsFaultManager owns its own RNG
    // (UART corruption is the only RNG consumer); reset() between MC
    // trials re-seeds for trial independence (Rule #20).
    void set_comms_fault_config(
        const fault_injection::comms_faults::CommsFaultConfig& cfg);

    void clear_comms_fault_config() noexcept;

    [[nodiscard]] bool has_comms_fault_manager() const noexcept {
        return static_cast<bool>(comms_fault_manager_);
    }

    [[nodiscard]] const fault_injection::comms_faults::CommsFaultManager*
    comms_fault_manager() const noexcept {
        return comms_fault_manager_.get();
    }

    // ── J-FAULT.8 — Power fault injection ABI ────────────────────
    //
    // Build + attach a PowerFaultManager from a declarative config.
    // The Simulator owns the manager + queries it per-tick. Empty cfg
    // ⇒ skip → no per-tick cost (Rule #20 byte-exact baseline).
    //
    // The manager chains G.1 → G.2 → G.3 perturbations onto a
    // configurable nominal bus voltage (default 12.0 V). Exposed
    // accessors:
    //   * bus_voltage_V()  — current tick's effective bus voltage
    //   * is_brownout(threshold_V) — convenience predicate mirroring
    //                                the embedded Ina226BrownoutDriver
    //                                API for the wider-sweep FCS hook
    //
    // Callsite wiring (synthetic SimInaSource HAL implementation that
    // wraps `bus_voltage_V()` and feeds the FCS brownout monitor) is
    // wider sweep — see MOCK_DEBT::power-fault-fcs-brownout-wire-pending.
    void set_power_fault_config(
        const fault_injection::power_faults::PowerFaultConfig& cfg);

    void clear_power_fault_config() noexcept;

    [[nodiscard]] bool has_power_fault_manager() const noexcept {
        return static_cast<bool>(power_fault_manager_);
    }

    [[nodiscard]] const fault_injection::power_faults::PowerFaultManager*
    power_fault_manager() const noexcept {
        return power_fault_manager_.get();
    }

    // ── J-FAULT.10 — Environment fault injection ABI ─────────────
    //
    // Build + attach an EnvironmentFaultManager from a declarative
    // config. The Simulator owns the manager + queries it per-tick.
    // Empty cfg ⇒ skip → no per-tick cost (Rule #20 byte-exact baseline).
    //
    // The manager exposes 4 accessors the wider-sweep callsite wiring
    // will consume:
    //   * wind_perturbation_ned(t, out)   — I.1 (currently a vector
    //                                        accessor; aero wind input
    //                                        consumer wires later)
    //   * density_multiplier(t, alt_m)    — I.2 (currently 1.0 if not
    //                                        in layer; atmosphere model
    //                                        density lookup wires later)
    //   * is_sensor_jammed(t, channel)    — I.3 (currently a flag per
    //                                        sensor channel; sensor
    //                                        noise pipelines wire later)
    //   * solar_severity(t)               — I.4 (currently the configured
    //                                        scalar; GPS skip + mag noise
    //                                        + ECC rate consumers wire
    //                                        later)
    //
    // Rule #6: manager + injectors are design_only.
    // Zero RNG by design (Rule #20) — deterministic dispatch.
    void set_environment_fault_config(
        const fault_injection::environment_faults::EnvironmentFaultConfig& cfg);

    void clear_environment_fault_config() noexcept;

    [[nodiscard]] bool has_environment_fault_manager() const noexcept {
        return static_cast<bool>(environment_fault_manager_);
    }

    [[nodiscard]] const fault_injection::environment_faults::EnvironmentFaultManager*
    environment_fault_manager() const noexcept {
        return environment_fault_manager_.get();
    }

    // ── J-MC.15-PHASE17-LN — Thrust vector misalignment ABI ──────
    //
    // Set the nominal pitch + yaw misalignment of the thrust vector
    // from the body +X axis (in radians). The Simulator rotates the
    // propulsion scalar `thrust_res.thrust` into a body-frame Vector3
    // before adding to `forces_body` each tick:
    //
    //   F_body = thrust · [cos(pitch)·cos(yaw), sin(yaw), -sin(pitch)·cos(yaw)]
    //
    // Both angles default to 0.0 ⇒ pure axial thrust (body +X only) ⇒
    // formula collapses to `forces_body(0) += thrust` (bit-exact
    // pre-J-MC.15-PHASE17-LN baseline preserved — Rule #20). The
    // misalignment models nominal nozzle build tolerance + TVC alignment
    // bias (the #2 source of control-loss in tactical missiles per
    // AIAA-S-120A § 5.2.4). Combined with Monte-Carlo dispersions
    // (`thrust_misalignment_pitch_sigma_deg` + `..._yaw_sigma_deg`) it
    // explores the realistic envelope ±0.1-2° per axis.
    //
    // Both inputs are CLAMPED to the ±5° envelope (Rule #32) before
    // application; non-finite values are silently coerced to 0.0
    // (Rule #12 NaN-safe — a poisoned MC tail draw cannot corrupt
    // the trajectory).
    //
    // Idempotent: subsequent calls replace the angles. Pass 0.0 for
    // both to restore the pre-call baseline.
    void set_thrust_misalignment(Scalar pitch_rad, Scalar yaw_rad) noexcept;

    // Optional firing-heading override for the recovered firing-frame
    // atmosphere-altitude conversion. Selecting GravityModel::FiringFrameJ2
    // enables that conversion automatically; callers that know the authored
    // firing-plane heading may provide it here for source-deck parity.
    void set_recovered_firing_frame_atmosphere_heading(
        Scalar firing_heading_rad);

    // Process-local reference-authoring A/B. This cannot be selected through
    // SimConfig, requests, or catalogs; Python exposes it only inside the
    // private diagnostic context used to qualify the recovered state chart.
    void enable_firing_inertial_translation_diagnostic(
        Scalar firing_heading_rad);
    [[nodiscard]] bool firing_inertial_translation_release_memory_observed()
        const noexcept {
        return firing_inertial_translation_release_memory_observed_;
    }
    [[nodiscard]] bool firing_inertial_translation_release_memory_exact()
        const noexcept {
        return firing_inertial_translation_release_memory_exact_;
    }


    [[nodiscard]] Scalar thrust_misalignment_pitch_rad() const noexcept {
        return thrust_misalignment_pitch_rad_;
    }
    [[nodiscard]] Scalar thrust_misalignment_yaw_rad() const noexcept {
        return thrust_misalignment_yaw_rad_;
    }

    // J-MC.15.THRUST-MOMENT-ARM — nozzle exit-plane station from nose (m).
    // Enables the moment arm for thrust misalignment. Clamped to [0, 50].
    void set_nozzle_station_m(Scalar station_m) noexcept;
    [[nodiscard]] Scalar nozzle_station_m() const noexcept {
        return nozzle_station_m_;
    }

    // ----- J-FAULT.2.3 — Fin loss permanent physics ABI -----------------
    //
    // Schedule an in-flight fin-loss event. The Simulator owns a
    // FinLossModel that is lazily instantiated on the first call to
    // `set_fin_loss_event`; subsequent calls replace the scheduled
    // event. Each `step()` calls `fin_loss_->update(t_)` BEFORE the
    // aero / mass compute so the lost-fin physics takes hold on the
    // same tick that crosses `t_loss_s`.
    //
    // The model is `flight_essential` (CATEGORY: flight_essential —
    // see fin_loss.hpp). Unlike `ActuatorFaultManager` (design_only,
    // bridge between flight_essential ActuatorModel and design_only
    // injectors), the FinLossModel is permanent physics that the
    // flight FCS / FDIR must be aware of, so it lives directly next
    // to the dynamics models in the simulator.
    //
    // Lifecycle: attach BEFORE `initialize()` so the AerodynamicsModel
    // + MassPropertiesModel hooks pick up the model reference on the
    // first tick. Calling `clear_fin_loss_event()` or `reset()`
    // resets the lost_mask + drops the scheduled event (the model
    // itself stays attached so a follow-up `set_fin_loss_event`
    // re-arms without a re-attach dance).
    //
    // Rule #20 — no-event path is byte-identical to pre-J-FAULT.2.3:
    // the model is lazily constructed only on `set_fin_loss_event`
    // and the wiring into AerodynamicsModel + MassPropertiesModel
    // (null pointer → multipliers default to 1.0, cg_offset path
    // short-circuits) preserves the bit-exact baseline.
    //
    // @req SR-DYN-FIN-LOSS-001
    void set_fin_loss_event(const dynamics::FinLossEvent& event);

    /// Drop the scheduled event WITHOUT clearing the `lost_mask_`.
    /// Use `clear_fin_loss_state()` (or `reset()`) to clear both.
    void clear_fin_loss_event() noexcept;

    /// Clear both scheduled + lost_mask. Idempotent.
    void clear_fin_loss_state() noexcept;

    [[nodiscard]] bool has_fin_loss_model() const noexcept {
        return static_cast<bool>(fin_loss_);
    }

    // Const accessor for tests + telemetry. nullptr until first
    // `set_fin_loss_event` call.
    [[nodiscard]] const dynamics::FinLossModel* fin_loss_model()
        const noexcept {
        return fin_loss_.get();
    }

    // ----- J-FAULT.3.4 — Pogo oscillation permanent physics ABI ---------
    //
    // Schedule a Pogo longitudinal oscillation event. STRUCTURALLY
    // IDENTICAL pattern to `set_fin_loss_event` (J-FAULT.2.3): the
    // Simulator owns a `PogoModel` lazily instantiated on the first
    // call to `set_pogo_event`; subsequent calls replace the
    // scheduled event. Each `step()` calls `pogo_->update(t_)`
    // BEFORE the propulsion evaluate so the thrust multiplier is
    // current when the thrust is integrated into the body force
    // along +X.
    //
    // The model is `flight_essential` (CATEGORY: flight_essential —
    // see `core_cpp/include/jihad/dynamics/pogo_oscillation.hpp`).
    // Unlike `ActuatorFaultManager` (design_only, bridge between
    // flight_essential ActuatorModel and design_only injectors),
    // the PogoModel is permanent physics that the flight FCS / FDIR
    // must be aware of (the autopilot may need to modulate the
    // throttle to detune the propellant supply dynamics).
    //
    // Lifecycle: attach BEFORE `initialize()` so the per-tick
    // propulsion path sees the multiplier on the first tick.
    // Calling `clear_pogo_event()` drops the schedule + zeroes the
    // active timer (the model itself stays attached so a follow-up
    // `set_pogo_event` re-arms without a re-attach dance).
    // `clear_pogo_state()` is the Monte Carlo trial boundary helper
    // — clears both schedule and active timer.
    //
    // Rule #20 — no-event path is byte-identical to pre-J-FAULT.3.4:
    // the model is lazily constructed only on `set_pogo_event` and
    // the thrust path's conditional check (`if (pogo_ && pogo_->
    // is_active()) thrust *= pogo_->thrust_multiplier();`) collapses
    // to no-op when the model is absent, preserving the bit-exact
    // baseline.
    //
    // @req SR-DYN-POGO-001
    void set_pogo_event(const dynamics::PogoFault& event);

    /// Drop the scheduled event AND zero the active timer (sibling
    /// of `clear_fin_loss_state` but identical behaviour because
    /// Pogo has no "permanent state" to preserve like fin_loss's
    /// lost_mask — once the schedule is cleared the multiplier
    /// immediately drops to 1.0).
    void clear_pogo_event() noexcept;

    /// Clear both scheduled event + active timer. Idempotent.
    /// Equivalent to `clear_pogo_event` because there is no
    /// separate "state" beyond the schedule + the active timer
    /// (which is reset together with the schedule).
    void clear_pogo_state() noexcept;

    [[nodiscard]] bool has_pogo_model() const noexcept {
        return static_cast<bool>(pogo_);
    }

    // Const accessor for tests + telemetry. nullptr until first
    // `set_pogo_event` call.
    [[nodiscard]] const dynamics::PogoModel* pogo_model() const noexcept {
        return pogo_.get();
    }

    // ----- J-FAULT.4.1 — Recontact tracking permanent physics ABI -------
    //
    // Schedule a post-separation recontact tracking event. STRUCTURALLY
    // IDENTICAL pattern to `set_fin_loss_event` (J-FAULT.2.3) +
    // `set_pogo_event` (J-FAULT.3.4): the Simulator owns a
    // `SeparatedBodyDynamics` lazily instantiated on the first call to
    // `set_recontact_tracking_event`; subsequent calls replace the
    // scheduled event. Each `step()` calls
    // `recontact_tracker_->update(t_, dt_, world_pos, world_vel, density)`
    // AFTER the propulsion + aero advance so the upper-stage state fed
    // in is the current canonical world position + velocity of the
    // still-flying stage.
    //
    // The model is `flight_essential` (CATEGORY: flight_essential —
    // see `core_cpp/include/jihad/dynamics/separated_body_dynamics.hpp`).
    // Unlike the transient `EngineFaultManager` injectors, the
    // SeparatedBodyDynamics model is permanent physics that the
    // flight FCS / FDIR must be aware of (the autopilot may need to
    // command an evasive Δv on the upper stage if recontact is
    // imminent — Falcon 9 grasshopper recontact mitigation pattern).
    //
    // Auto-capture: this method captures the Simulator's CURRENT
    // world position + velocity as the upper stage's separation-time
    // state. The operator's authored Δv (in `event.initial_delta_v_body_m_s`)
    // is added to the captured world velocity to seed the separated
    // body's initial velocity. The schedule fires immediately even
    // if t_now < t_separation_s — the model then waits in pre-onset
    // until update() crosses the threshold (mirror of fin_loss /
    // pogo lazy onset).
    //
    // Lifecycle: typically called AFTER `initialize()` and during a
    // run (e.g. just before / at the mass_model_->execute_separation
    // event). May also be called BEFORE initialize() — in that case
    // the captured world state is zero (the rocket is at the launch
    // origin) which is meaningful when t_separation_s > 0 and the
    // operator wants to track from t=0. Calling
    // `clear_recontact_tracking_event()` drops the schedule + zeroes
    // the tracking state. `clear_recontact_tracking_state()` is the
    // Monte Carlo trial boundary helper — clears both.
    //
    // Rule #20 — no-event path is byte-identical to pre-J-FAULT.4.1:
    // the model is lazily constructed only on
    // `set_recontact_tracking_event` and the per-tick update path's
    // conditional check (`if (recontact_tracker_) recontact_tracker_->
    // update(...)`) collapses to a single null-pointer check when the
    // model is absent, preserving the bit-exact baseline.
    //
    // @req SR-DYN-RECONTACT-001
    void set_recontact_tracking_event(
        const dynamics::RecontactTrackingEvent& event);

    /// Drop the scheduled event AND zero the tracking state (sibling
    /// of `clear_pogo_event` because SeparatedBodyDynamics has no
    /// "permanent state" to preserve beyond the schedule + integration
    /// state — once cleared the model returns to inert).
    void clear_recontact_tracking_event() noexcept;

    /// Clear both scheduled event + tracking state. Idempotent.
    /// Equivalent to `clear_recontact_tracking_event` because there
    /// is no separate "state" beyond the schedule + the integration
    /// state (which is reset together with the schedule).
    void clear_recontact_tracking_state() noexcept;

    [[nodiscard]] bool has_recontact_tracker() const noexcept {
        return static_cast<bool>(recontact_tracker_);
    }

    // Const accessor for tests + telemetry. nullptr until first
    // `set_recontact_tracking_event` call.
    [[nodiscard]] const dynamics::SeparatedBodyDynamics* recontact_tracker()
        const noexcept {
        return recontact_tracker_.get();
    }

    // ----- J-FAULT.4.2 — Plume impingement permanent physics ABI --------
    //
    // Schedule an upper-stage plume impingement event on the separated
    // booster. STRUCTURALLY IDENTICAL pattern to `set_fin_loss_event`
    // (J-FAULT.2.3) + `set_pogo_event` (J-FAULT.3.4) +
    // `set_recontact_tracking_event` (J-FAULT.4.1): the Simulator owns
    // a `PlumeImpingementModel` lazily instantiated on the first call
    // to `set_plume_impingement_event`; subsequent calls replace the
    // scheduled event. Each `step()` calls
    // `plume_impingement_model_->update(t_, separated_pos, upper_pos,
    // upper_quat)` AFTER the recontact tracker update so the separated
    // body position fed in is the most current world-frame state.
    //
    // The model is `flight_essential` (CATEGORY: flight_essential —
    // see `core_cpp/include/jihad/dynamics/plume_impingement_model.hpp`).
    // Unlike the transient `EngineFaultManager` injectors, the
    // PlumeImpingementModel is permanent physics that the FDIR + the
    // separated-body telemetry both consume (the FDIR detects the
    // upper-stage plume kick from accel asymmetry; the post-flight
    // reviewer reads the cumulative heat load + thermal_limit_exceeded
    // signal to decide booster structural integrity).
    //
    // D.1 dependency: the plume model needs a separated-body position
    // to evaluate the cone test. When D.1 (J-FAULT.4.1) is wired,
    // `step()` reads `recontact_tracker_->separated_body_position_m()`
    // as the second argument to `update()`. When D.1 is NOT wired,
    // `step()` passes a sentinel non-finite vector which short-
    // circuits the model's update (Rule #12 NaN-safe) — the model
    // stays effectively inert but the operator's intent is captured
    // + reset-safe (mirror of how a Pogo schedule before flight time
    // sits dormant until the trigger).
    //
    // Lifecycle: typically called BEFORE the upper-stage ignition event
    // (any time before the operator wants the plume to fire). Calling
    // `clear_plume_impingement_event()` drops the schedule + zeroes
    // the cumulative heat. `clear_plume_impingement_state()` is the
    // Monte Carlo trial boundary helper — clears both schedule and
    // state.
    //
    // Rule #20 — no-event path is byte-identical to pre-J-FAULT.4.2:
    // the model is lazily constructed only on
    // `set_plume_impingement_event` and the per-tick update path's
    // conditional check (`if (plume_impingement_model_) plume_
    // impingement_model_->update(...)`) collapses to a single null-
    // pointer check when the model is absent, preserving the bit-
    // exact baseline.
    //
    // @req SR-DYN-PLUME-001
    void set_plume_impingement_event(
        const dynamics::PlumeImpingementEvent& event);

    /// Drop the scheduled event AND zero the cached state (mirror of
    /// `clear_pogo_event` because PlumeImpingementModel has no
    /// "permanent state" to preserve beyond the schedule +
    /// cumulative heat).
    void clear_plume_impingement_event() noexcept;

    /// Clear both scheduled event + cached state. Idempotent.
    /// Equivalent to `clear_plume_impingement_event` because there
    /// is no separate "state" beyond the schedule + integration
    /// (cumulative heat) which gets reset together with the schedule.
    void clear_plume_impingement_state() noexcept;

    [[nodiscard]] bool has_plume_impingement_model() const noexcept {
        return static_cast<bool>(plume_impingement_model_);
    }

    // Const accessor for tests + telemetry. nullptr until first
    // `set_plume_impingement_event` call.
    [[nodiscard]] const dynamics::PlumeImpingementModel*
    plume_impingement_model() const noexcept {
        return plume_impingement_model_.get();
    }

    // ----- J-FAULT.4.3 — Post-separation tumble permanent physics ABI ---
    //
    // Schedule a post-separation tumble dynamics event. STRUCTURALLY
    // IDENTICAL pattern to `set_fin_loss_event` (J-FAULT.2.3) +
    // `set_pogo_event` (J-FAULT.3.4) + `set_recontact_tracking_event`
    // (J-FAULT.4.1) + `set_plume_impingement_event` (J-FAULT.4.2):
    // the Simulator owns a `TumbleModel` lazily instantiated on the
    // first call to `set_tumble_event`; subsequent calls replace
    // the scheduled event. Each `step()` calls
    // `tumble_->update(t_, dt_)` AFTER the propulsion advance so
    // the separated-stage angular dynamics are integrated each tick
    // once onset has crossed.
    //
    // The model is `flight_essential` (CATEGORY: flight_essential —
    // see `core_cpp/include/jihad/dynamics/tumble_dynamics.hpp`).
    // The on-board navigator + FDIR must interpret the separated
    // stage's telemetry: gyros on the separated body (downlinked back
    // wirelessly OR via hard-wired umbilical) read coherent angular
    // rates at the tumble decay envelope. Phase 4 D.1 (recontact)
    // + D.2 (plume impingement) BOTH consume the tumble physics as
    // an input — the orientation history drives aero drag direction
    // (D.1) + plume impingement angle (D.2 model).
    //
    // Rule #41 cross-stage handoff: separation event → tumble
    // initial conditions (the operator authors the angular rate at
    // the moment of separation; the C++ model takes it from there).
    // The handoff is recorded as the `t_start_s` of the schedule
    // (matching the separation tick) + the `initial_angular_rate_rad_s`
    // vector. A future J-FAULT.4.3.RULE41 entry will register the
    // cross-stage handoff in `QUANTITY_HANDOFF.yaml`.
    //
    // Lifecycle: attach BEFORE `initialize()` so the per-tick tumble
    // update sees the first separation tick. Calling
    // `clear_tumble_event()` drops the schedule + zeroes the
    // omega/orientation state (the model itself stays attached so
    // a follow-up `set_tumble_event` re-arms without a re-attach
    // dance). `clear_tumble_state()` is the Monte Carlo trial
    // boundary helper — clears both schedule and integrator state
    // (equivalent to `clear_tumble_event` because there is no
    // separate "permanent state" beyond the schedule + the
    // integrator state, both reset together).
    //
    // Rule #20 — no-event path is byte-identical to pre-J-FAULT.4.3:
    // the model is lazily constructed only on `set_tumble_event` and
    // the per-tick update path (`if (tumble_) tumble_->update(...)`)
    // collapses to no-op when the model is absent, preserving the
    // bit-exact baseline.
    //
    // @req SR-DYN-TUMBLE-001
    void set_tumble_event(const dynamics::TumbleEvent& event);

    /// Drop the scheduled event AND zero the integrator state.
    /// Sibling of `clear_pogo_event` (both have no "permanent state"
    /// beyond the schedule + integrator timer/quaternion).
    void clear_tumble_event() noexcept;

    /// Clear both scheduled event + integrator state. Idempotent.
    /// Equivalent to `clear_tumble_event` because there is no
    /// separate "permanent accumulated state" beyond the schedule +
    /// the integrator state (both reset together).
    void clear_tumble_state() noexcept;

    [[nodiscard]] bool has_tumble_model() const noexcept {
        return static_cast<bool>(tumble_);
    }

    // Const accessor for tests + telemetry. nullptr until first
    // `set_tumble_event` call.
    [[nodiscard]] const dynamics::TumbleModel* tumble_model() const noexcept {
        return tumble_.get();
    }

    // ----- J-PROP.B — Live-engine propulsion ABI -------------------------
    // Swap the propulsion source for a live engine (e.g. AirBreathingDeckEngine
    // for a turbofan/turbojet cruise sustainer). The default source built by
    // the ctor is a static PropulsionModel curve; replacing it is how the
    // air-breathing cruise path (+ future autothrottle) gets a throttleable
    // engine. Throws on nullptr (Rule #13 fail-loud).
    void set_propulsion_source(
        std::shared_ptr<dynamics::IPropulsionSource> source);

    // Commanded throttle (0..1) consumed by live engines each tick. Static
    // curve sources ignore it (bit-exact legacy). NaN is filtered (held at the
    // previous value) so an adversarial command cannot poison the engine.
    void set_throttle(Scalar throttle_0_1) noexcept;
    Scalar throttle() const noexcept { return throttle_; }

    // True iff the active propulsion source consumes atmospheric O₂
    // (turbofan/turbojet/ramjet/scramjet) — drives the Rule #18 autothrottle
    // applicability gate.
    bool propulsion_is_air_breathing() const noexcept {
        return propulsion_ && propulsion_->is_air_breathing();
    }

    // ----- J-R7.21.21 — Launch-platform constraint (Rule #16) ------------
    //
    // Attach an ``ILauncherModel`` so the early flight phase is owned by the
    // launcher (rail / tube / soft-tube / canister / silo / TEL / tower /
    // aircraft pylon|rail) instead of going straight to free 6-DOF. This
    // closes the F12 runtime-reach gap (MOCK_DEBT ``launcher-model-missing-
    // port``): Page 2.3's archetype picker now reaches the simulator.
    //
    // Lifecycle: attach BEFORE ``initialize()`` (which calls the launcher's
    // own ``initialize(site_pos, site_quat)`` with the launch IC). While the
    // launcher is attached and has not released, each ``step()`` lets the
    // launcher own the kinematic state (pos/vel/quat/omega); the dynamics
    // layer still burns propellant + supplies thrust as a read-only hint so
    // the release trigger can evaluate exit-velocity / T/W. On the
    // Releasing→Free transition the additive release event (tip-off omega +
    // exit-velocity error) is applied and the simulator hands control back
    // to the RK4 free-flight integrator.
    //
    // ``free_body`` is the explicit "no constraint" archetype — attaching it
    // is treated as "no launcher" so legacy fleet golden trajectories stay
    // byte-identical (SR-LAUNCH-FREEBODY-001). Passing ``nullptr`` detaches.
    //
    // Idempotent — calling again replaces the model. Ownership transfers.
    //
    // @req SR-LAUNCH-IFACE-001 SR-LAUNCH-LIFECYCLE-001 Rule #16
    void attach_launcher_model(
        std::unique_ptr<launchers::ILauncherModel> launcher);

    // True iff a (non-free_body) launcher is attached + constraining.
    bool has_launcher() const noexcept { return static_cast<bool>(launcher_); }

    // True once the launcher has released the rocket to free flight (or when
    // no launcher is attached). Drives the ``step()`` fast-path branch.
    bool launcher_released() const noexcept { return launcher_released_; }

    // Read-only access to the attached launcher (nullptr when none / free_body).
    const launchers::ILauncherModel* launcher_model() const noexcept {
        return launcher_.get();
    }

    // The 4 Rule #17 launcher metrics captured at the Releasing→Free
    // transition. All-zero before release (and for the no-launcher path).
    // @req SR-LAUNCH-METRICS-001
    launchers::LauncherReleaseMetrics launcher_release_metrics()
        const noexcept {
        return launcher_metrics_;
    }

    // ----- Live operator command channel (R4.0) ----------------------------
    // J-R4.0.1 — Inject a fin command from outside the autopilot loop.
    // The override is consumed by the next ``step()`` based on
    // ``control_mode``. Each axis is per-fin clipped to ±π/2 rad to keep
    // the actuator model in its analytic envelope.
    // @req SR-UX-060 live commands
    void set_fin_command(const std::array<Scalar, 4>& fin_cmd_rad) noexcept;

    // J-AIR.4.1 (G5) — free-fall delay before motor ignition (s). The motor
    // stays off for the first ``drop_delay_s`` of the run (air-drop free-fall),
    // then ignites with the thrust curve shifted by that delay. 0.0 ⇒ legacy
    // immediate ignition. @req SR-AER-AIR-LAUNCH-001
    void set_drop_delay_s(Scalar drop_delay_s) noexcept {
        cfg_.drop_delay_s = (std::isfinite(drop_delay_s) && drop_delay_s > 0.0)
                                ? drop_delay_s : Scalar{0};
    }

    // J-AIR.GNC.REALIZE.2 — engagement target NED (launch frame) for the
    // RANGE-aware terminal homing handoff. The closed-loop runner sets it each
    // tick (target_state_at); step() then passes the slant range to the flight
    // phase manager so the free-flight glide/cruise hands off CoastAscent→Terminal
    // near the target (not on altitude alone). No target set ⇒ the range is +∞
    // ⇒ the altitude-only handoff applies (legacy/glider behaviour).
    void set_terminal_target_ned(const Vector3& target_ned) noexcept {
        terminal_target_ned_ = target_ned;
        has_terminal_target_ = target_ned.allFinite();
    }
    void clear_terminal_target() noexcept { has_terminal_target_ = false; }

    // A direct-fin law may own a phase machine that is deliberately
    // independent of FlightPhaseManager. While direct-fin authority is
    // active, ClosedLoopRunner publishes that law's terminal/non-terminal
    // mode here so a phase-dependent actuator delay follows the command
    // producer's causal boundary. Clearing restores the generic phase source
    // for every separated controller and direct Simulator caller.
    void set_direct_fin_actuator_terminal_mode(bool terminal) noexcept {
        direct_fin_actuator_terminal_mode_ = terminal;
    }
    void clear_direct_fin_actuator_terminal_mode() noexcept {
        direct_fin_actuator_terminal_mode_.reset();
    }
    [[nodiscard]] bool actuator_terminal_mode() const noexcept {
        return last_actuator_terminal_mode_;
    }

    // Drop the active operator override; subsequent steps fall back to
    // either the caller-supplied or autopilot-supplied command, per
    // ``control_mode``. Idempotent.
    void clear_fin_command() noexcept;

    // True iff an override has been latched and not yet cleared.
    bool has_fin_override() const noexcept { return manual_fin_override_.has_value(); }

    // The latched override (zero when no override is active). Useful for
    // telemetry mirroring + parity tests.
    std::array<Scalar, 4> last_fin_override() const noexcept;

    // J-R4.0.2 — switch between Auto / Manual / Hybrid live without
    // restarting the simulation.
    // @req SR-UX-061 mode switch persists
    void set_control_mode(ControlMode mode) noexcept { control_mode_ = mode; }
    ControlMode control_mode() const noexcept { return control_mode_; }

    // Introspection — exposes the shared mass model if one was provided
    // so telemetry and active fault integrations can report the current
    // mass-property state. May return nullptr when it was not configured.
    std::shared_ptr<const dynamics::MassPropertiesModel> mass_model()
        const noexcept {
        return mass_model_;
    }
    int configured_num_stages() const noexcept {
        return mass_model_
            ? static_cast<int>(mass_model_->num_stages())
            : 1;
    }
    // Active powered stage index (0-based; 0..num_stages-1). Advances at each
    // separation event via the mass model. 0 when no mass model is configured
    // (single-stage / bit-exact). Consumed by ClosedLoopRunner to stamp
    // NavState::stage_index so a stage-aware guidance law can split the powered
    // phases the flat FlightPhase enum collapses into one PoweredAscent.
    int current_stage_idx() const noexcept {
        return mass_model_ ? mass_model_->current_stage_idx() : 0;
    }

    // R3.8.8 — Introspection of the optional ablation model so the
    // server can report mass-loss / recession / CG-shift telemetry to
    // the wizard. Returns nullptr when ablation is disabled (default).
    // @req SR-AER-ABL-003
    std::shared_ptr<const dynamics::AblationModel> ablation_model()
        const noexcept {
        return ablation_;
    }
    bool has_per_stage_ablation_config() const noexcept {
        return !per_stage_ablation_.empty();
    }
    int active_ablation_stage_idx() const noexcept {
        return current_stage_idx();
    }
    Scalar active_ablation_nose_radius_m() const noexcept {
        const int idx = current_stage_idx();
        return idx >= 0
                   && idx < static_cast<int>(per_stage_ablation_nose_radius_m_.size())
               ? per_stage_ablation_nose_radius_m_[static_cast<std::size_t>(idx)]
               : cfg_.nose_radius_m;
    }
    Scalar active_ablation_tps_thickness_m() const noexcept {
        const int idx = current_stage_idx();
        return idx >= 0
                   && idx < static_cast<int>(per_stage_ablation_tps_thickness_m_.size())
               ? per_stage_ablation_tps_thickness_m_[static_cast<std::size_t>(idx)]
               : 0.0;
    }
    AblationMaterialKind active_ablation_material_kind() const noexcept {
        const int idx = current_stage_idx();
        return idx >= 0
                   && idx < static_cast<int>(per_stage_ablation_material_kind_.size())
               ? per_stage_ablation_material_kind_[static_cast<std::size_t>(idx)]
               : AblationMaterialKind::Unspecified;
    }

    // R3.8.9 — Read-only accessors for the spin-stabilization state.
    // ``stabilization_mode()`` is set at construction and never mutates;
    // ``spin_model()`` returns nullptr unless the simulator was built
    // with mode == Spin AND a non-null SpinStabilizationModel.
    // ``spin_omega_rad_s()`` is the live integrator value, updated each
    // ``step()`` via forward-Euler against the model's spin-decay rate.
    // ``spin_stability_factor_sg()`` is the most recent Murphy Sg, also
    // useful as a visualisation knob (Sg ≥ 2 = stable).
    //
    // @req SR-AER-SPIN-005
    StabilizationMode stabilization_mode() const noexcept { return mode_; }
    std::shared_ptr<const dynamics::SpinStabilizationModel> spin_model()
        const noexcept {
        return spin_model_;
    }
    Scalar spin_omega_rad_s() const noexcept { return spin_omega_rad_s_; }
    Scalar spin_stability_factor_sg() const noexcept {
        return spin_stability_factor_sg_;
    }

    // ----- R3.6.7 — Cold-gas RCS attach / command channel -------------
    //
    // The Simulator owns an optional ``ColdGasRcsModel`` handle. When
    // attached, every ``step()`` calls the model with the currently-
    // latched pulse-command vector (a ``std::vector<bool>`` matching
    // the thruster count) and aggregates the resulting body-frame
    // force + moment into the rigid-body accumulators alongside aero,
    // thrust, and Magnus contributions. The pulse command is set
    // externally via ``set_rcs_command`` — typically by the
    // ``ClosedLoopRunner`` forwarding ``ActuatorCmd.rcs_pulses`` from
    // a real allocator (e.g. ``RCSAllocator``), or by a direct caller
    // for open-loop unit tests.
    //
    // Lifetime: the RCS model handle is shared_ptr-owned by the
    // Simulator so callers can let their reference go out of scope
    // after attaching. The model is **stateful** — its tank pressure
    // depletes over the run.
    //
    // Backwards compatibility: when ``rcs_model_`` is nullptr the
    // ``step()`` body skips the RCS branch entirely and produces
    // bit-exact pre-R3.6.7 trajectories.
    //
    // @req SR-RCS-WIRE-001 SR-RCS-WIRE-002

    /// Attach a cold-gas RCS model + load its tank to
    /// ``initial_propellant_mass_kg``. Must be called BEFORE
    /// ``initialize()`` or ``step()`` for the propellant accounting to
    /// match the first tick. Throws ``std::invalid_argument`` if
    /// ``rcs_model`` is null or the initial mass is non-positive.
    void attach_rcs_model(
        std::shared_ptr<dynamics::ColdGasRcsModel> rcs_model,
        Scalar initial_propellant_mass_kg);

    /// Latch a per-thruster boolean firing command. ``pulses.size()``
    /// must match the attached model's ``n_thrusters()``; otherwise the
    /// command is silently ignored (so misconfigured allocators can't
    /// crash the sim mid-run).
    void set_rcs_command(const std::vector<bool>& pulses) noexcept;

    /// Drop the latched command. Subsequent ticks fire zero thrusters
    /// (still calls the model so blowdown stops cleanly).
    void clear_rcs_command() noexcept;

    /// True iff a RCS model was attached and is ready to consume
    /// commands. Used by ``ClosedLoopRunner`` to decide whether to
    /// forward ``ActuatorCmd.rcs_pulses``.
    bool has_rcs_model() const noexcept { return rcs_model_ != nullptr; }

    /// Read-only access to the attached model so the server can mine
    /// final-state telemetry (firing counts, propellant remaining,
    /// cumulative impulse) into ``RcsReport``.
    std::shared_ptr<const dynamics::ColdGasRcsModel> rcs_model()
        const noexcept {
        return rcs_model_;
    }

    // ----- Live tuning overlay (R3.14, J-R3.14.3) ------------------------
    // @req SR-PARAM-009
    //
    // Apply a fresh map of (parameter id → scalar value) drawn from the
    // ParameterStore. Must be called BETWEEN steps; the simulator does
    // not synchronise mid-step. Hot/warm/cold classification lives in
    // Python (RELOAD_CLASS) — the C++ simulator stamps every subsequent
    // SimSnapshot with the new ``tuning_version`` so downstream
    // consumers can tell pre-reload and post-reload telemetry apart.
    //
    // ``version`` is the store_version reported by ParameterStore. Pass
    // 0 to skip versioning (useful in unit tests).
    //
    // Bounded execution: the overlay is a std::map<string,double> with
    // ~10 entries today; reload runs in O(N log N) without allocations
    // beyond the map node insert.
    [[nodiscard]] ReloadResult reload_parameters(
        const std::map<std::string, double>& tuning,
        std::uint64_t version = 0);

    // Read-only access to the active tuning overlay.
    double get_tuning(const std::string& id, double fallback = 0.0) const;
    std::uint64_t tuning_version() const noexcept { return tuning_version_; }
    const std::map<std::string, double>& tuning_overlay() const noexcept {
        return tuning_overlay_;
    }

    // ----- Read-only ---------------------------------------------------------
    Scalar time() const noexcept { return t_; }
    const StateVector& state() const noexcept { return state_; }
    SimSnapshot snapshot() const noexcept { return last_snap_; }

    // Design-only guidance-reference oracle.  It removes the tested
    // autopilot/allocator from the causal path while retaining the real
    // propulsion, mass, atmosphere, gravity and axial aero dynamics.  The
    // supplied quaternion is tracked exactly; when ``has_accel_cmd`` is true,
    // the normal component of specific force is replaced by the guidance
    // command while physical axial acceleration is retained.  This is a
    // commanded-trajectory producer, NOT evidence that real actuators can
    // realize the path.
    void set_design_ideal_guidance_tracking(
        const Vector4& quat_cmd_body_to_ned,
        const Vector3& accel_cmd_ned,
        bool has_accel_cmd);
    void clear_design_ideal_guidance_tracking() noexcept;
    [[nodiscard]] bool design_ideal_guidance_tracking_active() const noexcept {
        return design_ideal_guidance_tracking_active_;
    }
    const std::vector<SimSnapshot>& history() const noexcept { return history_; }
    int flight_phase() const noexcept;
    dynamics::FlightPhaseStatus flight_phase_status() const noexcept;

    const SimConfig& config() const noexcept { return cfg_; }
    Scalar origin_geoid_offset_m() const noexcept {
        return origin_geoid_offset_m_;
    }

    // ----- J-ATM-UNIFY.2 — air-data accessors for the runner ---------------
    // Produce the {mach, altitude_msl, q̄, ρ, a, source, valid} block that
    // `ClosedLoopRunner` stamps into `nav_buf_.air_data` after every nav
    // update. Phase 2 introduces the accessors WITHOUT wiring any consumer
    // — Phase 3 flips `derive_scheduler_air_data` to read `NavState.air_data`
    // when `valid=true`. Until then these are pure diagnostic accessors and
    // every existing golden is bit-exact (Rule #20).
    //
    // `air_data_flight_estimate()` — the PRIMARY flight-honest path (D1/D3):
    //   ρ_effective = ρ_profile(MSL) × thermal-fault-multiplier(t, alt)
    //   a_profile   = speed_of_sound_profile(MSL)     (no wind — table)
    //   |v|_speed   = |last_snap_.vel_ned|             (GROUND speed, D3)
    //   q̄           = ½ · ρ_effective · |v|_speed²
    //   Mach        = |v|_speed / a_profile           (a_profile > 0)
    //   source      = AirDataSource::ProfileDensityGroundSpeed
    //   valid       = every scalar finite AND `last_snap_` populated
    //
    //   Wind-BLIND by construction: the flight controller on a no-pitot
    //   vehicle sees only GPS ground speed (Gap C from the plan §0.5 —
    //   declared permanent limit in D6, tracked in
    //   MOCK_DEBT::wind-blind-qbar-no-pitot). Feeding v_rel here would
    //   violate Rule #101 (giving the sim controller a magic quantity
    //   the flight hardware can never see).
    //
    // `air_data_truth_reference()` — DIAGNOSTIC ONLY (never fed to any
    //   consumer). Same ρ + a as above but computed against v_rel (i.e.
    //   the plant's own wind-relative velocity from the last derivative
    //   evaluation, mirrored into `last_snap_.dynamic_pressure`). Lets
    //   telemetry publish the flight-vs-truth gap for Gap C observability.
    //   source = AirDataSource::TruthReferenceVRel.
    //
    // Rule #12 adversarial: if `last_snap_` has non-finite pos/vel/density/
    // speed_of_sound, the accessor returns a zero-valued state with
    // `valid=false` and `source=Unset` so downstream consumers safely fall
    // back to the legacy exp path.
    //
    // These accessors do NOT touch simulator state — safe to call any time
    // after `initialize()`. They read `last_snap_` (populated on the last
    // canonical derivative evaluation) — before the first `step()` completes,
    // `last_snap_` carries the initial-condition values stamped by
    // `initialize()`, so calling on tick 0 is well-defined.
    [[nodiscard]] gnc::AirDataState air_data_flight_estimate() const noexcept;
    [[nodiscard]] gnc::AirDataState air_data_truth_reference() const noexcept;

    // `air_data_sensed_estimate(sensed_alt_msl_m, sensed_ground_speed_mps)`
    //   — J-ATM-UNIFY.5.2b — the ON-HARDWARE-honest path. Instead of reading
    //   truth kinematics from the integrator, it takes the quantities a real
    //   no-pitot airframe actually measures and reads the SEALED PROFILE TABLE
    //   at the sensed altitude:
    //     • `sensed_alt_msl_m`        — baro-derived MSL altitude (BaroModel)
    //     • `sensed_ground_speed_mps` — GPS ground-speed magnitude (GpsModel)
    //     ρ = ρ_profile(sensed_alt)   — NOMINAL table density, NO thermal-
    //                                   fault multiplier. The on-board GNC
    //                                   reading the sealed table is blind to a
    //                                   simulated thermal anomaly exactly as
    //                                   it is blind to wind (Rule #101, Gap C /
    //                                   D6). Only air_data_flight_estimate()
    //                                   folds the fault in, as the truth-ish
    //                                   reference.
    //     a    = a_profile(sensed_alt)
    //     Mach = sensed_ground_speed / a
    //     q̄    = ½ · ρ · sensed_ground_speed²
    //     source = AirDataSource::ProfileDensityGroundSpeed  (density from the
    //              profile, speed from GPS ground speed — same taxonomy as the
    //              flight estimate; the SENSED-ness is in the two arguments)
    //   Rule #12 adversarial: non-finite inputs → valid=false, source=Unset.
    //   Does NOT touch simulator state. Shares the final {Mach, q̄, guards,
    //   out} block-builder with air_data_flight_estimate() (Rule #23).
    [[nodiscard]] gnc::AirDataState air_data_sensed_estimate(
        Scalar sensed_alt_msl_m,
        Scalar sensed_ground_speed_mps) const noexcept;

    // ----- J-R7.72 (Zarchan Ch.5) — dynamic integration-step adequacy ------
    // The static [1e-6, 0.1] dt envelope (asserted at construction) is the hard
    // gate; Ch.5 §Numerical Considerations also requires dt ≤ τ_fastest/2 (RK4).
    // NON-FATAL — a queryable diagnostic so the native-caller / pybind path
    // (which bypasses the server warning) can detect a too-coarse step instead
    // of silently integrating it.
    //
    // `τ_fastest` folds two modes: the actuator's fastest servo lag (known at
    // construction) AND, once the run has progressed, the airframe short-period
    // ω_af = √|C_mα·q̄·S_ref·D_body / I_yy| at its peak (≈ max-Q, tracked each
    // step — J-R7.72 closes the airframe deferral). Before any step, ω_af is
    // unknown ⇒ the diagnostic is servo-only; it tightens as the flight reveals
    // the airframe stiffness at high dynamic pressure.
    Scalar integration_step_tau_fastest_s() const noexcept {
        Scalar tau = integration_step_tau_servo_s_;
        if (airframe_short_period_peak_omega_rad_s_ > Scalar{0}) {
            const Scalar tau_af =
                Scalar{1} / airframe_short_period_peak_omega_rad_s_;
            // An ideal actuator deliberately contributes no servo time
            // constant (tau == 0).  Once the flight exposes an airframe mode,
            // that mode still becomes the integration-step authority.
            if (!(tau > Scalar{0}) || tau_af < tau) tau = tau_af;
        }
        return tau;
    }
    Scalar integration_step_recommended_max_dt_s() const noexcept {
        return physical_envelope::integration_step_recommended_max_dt_s(
            integration_step_tau_fastest_s());
    }
    [[nodiscard]] bool integration_step_adequate() const noexcept {
        return physical_envelope::integration_step_adequate(
            cfg_.dt, integration_step_tau_fastest_s());
    }
    // Peak airframe short-period frequency observed so far (rad/s); 0 until a
    // run develops dynamic pressure.
    Scalar airframe_short_period_peak_omega_rad_s() const noexcept {
        return airframe_short_period_peak_omega_rad_s_;
    }

    // ----- R3.x — Variable-wind + g-load envelope accessors -----------------
    //
    // We accumulate these at the Simulator level rather than in
    // ``SimSnapshot`` to avoid changing the per-tick struct layout
    // (the wizard's history-walking + flight-log writer rely on a
    // stable SimSnapshot ABI). The accumulators reset on every
    // ``initialize()`` so a fresh run starts clean.
    //
    // ``last_wind_ned_total_*``  — wind-NED felt at the most recent
    //                              step (atm.wind_ned + cfg_.wind_ned;
    //                              gusts excluded).
    // ``wind_profile_seen_``     — true once any tick observed a non-
    //                              zero atmosphere-table wind.
    // ``peak_g_load_*``          — running peak |a_body|/g_earth +
    //                              the sim time at which it occurred.
    //
    // @req SR-AER-WIND-001 SR-CONS-GLOAD-001
    Scalar last_wind_ned_total_n() const noexcept { return last_wind_n_; }
    Scalar last_wind_ned_total_e() const noexcept { return last_wind_e_; }
    Scalar last_wind_ned_total_d() const noexcept { return last_wind_d_; }
    bool wind_profile_seen() const noexcept { return wind_profile_seen_; }
    Scalar peak_g_load() const noexcept { return peak_g_load_; }
    Scalar peak_g_load_time() const noexcept { return peak_g_load_time_; }
    bool g_load_envelope_violated() const noexcept {
        return g_load_envelope_violated_;
    }

    // Structural-envelope + geofence run-level accumulators.
    // Peaks are populated every run (informative even when the limit is
    // disabled); ``envelope_violated`` fires when a configured limit was
    // strictly breached, and ``envelope_violation_reason`` names which one
    // (priority: g-load is reported via its own getter; this covers the
    // 4 added limits — 0 none, 1 max_q, 2 geofence_range, 3 geofence_altitude,
    // 4 geofence_lateral). @req SR-CONS-ENVELOPE-001
    Scalar peak_q_pa() const noexcept { return peak_q_pa_; }
    Scalar peak_geofence_range_m() const noexcept { return peak_range_m_; }
    Scalar peak_geofence_altitude_m() const noexcept { return peak_altitude_m_; }
    Scalar peak_geofence_lateral_m() const noexcept { return peak_lateral_m_; }
    bool envelope_violated() const noexcept { return envelope_violated_; }
    int envelope_violation_reason() const noexcept {
        return envelope_violation_reason_;
    }

    // J-DIVERGE — peak lateral specific force (g) + numerical-divergence flag.
    // ``divergence_detected`` ⇒ the run hit a non-physical OUTPUT (NaN/Inf
    // state, q̄ > 10 MPa, or lateral load > 100 g);
    // ``divergence_reason`` names which (0 none, 1 non_finite, 2 max_q,
    // 3 lateral_g). A diverged run's KPI snapshot is NOT trustworthy and must
    // be surfaced to the operator as unreliable rather than as a fabricated
    // number. @req SR-CONS-ENVELOPE-001
    Scalar peak_lateral_g() const noexcept { return peak_lateral_g_; }
    bool divergence_detected() const noexcept { return divergence_detected_; }
    int divergence_reason() const noexcept { return divergence_reason_; }

    // J-R7.11.13a Phase F.13a — Per-stage aero swap.
    //
    // Multi-stage rockets can carry a distinct aerodynamic model per
    // stage (different CN/CA grids for booster vs warhead vs upper).
    // Pre-Phase-F.13a the Simulator held a single ``aero_`` shared_ptr
    // and ZO_n's booster aero was used for the whole flight — the
    // warhead's separate CSV in ``stages/warhead/aero_coeffs.csv``
    // existed in the catalog but was unreachable from the runtime.
    //
    // Phase F.13a adds an OPTIONAL per-stage list. When the operator
    // ships ``per_stage_aero_models`` to ``Simulator`` (single-stage
    // rockets pass an empty list = legacy bit-exact behaviour), the
    // simulator re-points ``aero_`` to the correct stage's model
    // immediately after each successful ``mass_model_->execute_separation``.
    //
    // The active stage's model is the one in slot
    // ``mass_model_->current_stage_idx()`` (which has been advanced
    // by execute_separation just before this swap fires). For
    // Fairing/DropTank events (Phase F.8/F.11) the cursor does NOT
    // advance so the swap is a no-op — that matches the physics
    // (the upper stage's aero applies before AND after the fairing
    // drops, because the fairing is a non-lifting body).
    //
    // Setter is on the public API so Python can plumb the per-stage list
    // AFTER ctor.  A non-empty list is a strict index-aligned contract:
    // its size must equal MassPropertiesModel::num_stages(), no slot may be
    // null, and the current slot becomes active immediately.  This prevents
    // an incomplete vector from silently retaining another stage's model.
    //
    // @req SR-DSN-MULTISTAGE-AERO-001
    void set_per_stage_aero_models(
        std::vector<std::shared_ptr<dynamics::AerodynamicsModel>> models);

    // ----- J-R-AERO-1-WIRE (F-AERO-1 follow-up) ---------------------------
    //
    // Aerodynamic envelope-exceeded counter — read-through accessor that
    // surfaces `aero_->envelope_exceeded_count()` to the run pipeline so
    // `/api/runs` can put it on `RunResponse.aero.envelope_exceeded_count`.
    //
    // J-R-AERO-1 (2026-06-02) added the counter inside `AerodynamicsModel`:
    // every tick where `mach_raw > mach_max_` AND `apply_high_mach_correction
    // == false` increments it (the silent-clamp audit trail per Rule #13 +
    // Rule #36 in the aero force path). J-R-AERO-1 exposed the counter via
    // pybind on the model itself, but the run loop never harvested it and
    // the wizard had no surface — operators saw the clamp tick by tick in
    // `AeroState.mach == mach_max_` but no aggregate signal.
    //
    // This accessor is INTENTIONALLY a thin wrapper (not a re-exposed
    // shared_ptr) so:
    //   * `aero_` stays private (Rule #45 encapsulation)
    //   * multi-stage swap (`set_per_stage_aero_models`) reports the
    //     CURRENTLY-ACTIVE stage's counter, not a stale handle
    //   * pybind callers do not accidentally retain the model past the
    //     Simulator lifetime
    //
    // Returns 0 when `aero_` is null (defensive — every real Simulator
    // ctor takes a non-null aero, but the `IDeal` constexpr-default tests
    // may not).
    //
    // Rule #20 (determinism): same inputs → same counter value across runs.
    // Rule #36 (output provenance): the counter is the auditable trail
    //   the UI uses to render the "envelope exceeded N times" banner.
    [[nodiscard]] std::uint64_t aero_envelope_exceeded_count() const noexcept;

    // Reset hook — exposed for per-tick or per-phase rebaselining without
    // rebuilding the Simulator. Mirror of
    // `AerodynamicsModel::reset_envelope_exceeded_count`. Forwards to the
    // currently-active stage's aero (multi-stage aware).
    void reset_aero_envelope_exceeded_count() const noexcept;

    // J-R7.11.13b Phase F.13b — Per-stage TPS / ablation swap.
    //
    // Mirror of `set_per_stage_aero_models` for the thermal protection
    // chain. Multi-stage rockets carry different TPS per stage (the
    // warhead's nose cone uses carbon-carbon; the booster runs bare
    // aluminium). Pre-Phase-F.13b the simulator's `ablation_` was a
    // single shared_ptr — the booster's TPS (or none) was used through
    // the warhead's entry phase too.
    //
    // Phase F.13b adds an OPTIONAL per-stage list. When non-empty, the
    // simulator re-points `ablation_` to `per_stage_ablation_[idx]`
    // immediately after each successful separation event. Empty list
    // = single-stage / no per-stage TPS data = bit-exact pre-Phase-F.13b.
    //
    // Each stage's AblationModel keeps its own state (TPS thickness,
    // cumulative CG shift) so the warhead's heat budget tracking is
    // physically isolated from the booster's. At swap time the
    // simulator performs TWO book-keeping steps atomically:
    //
    //   * **Unwind** the previous stage's ablation-owned contribution
    //     from `mass_model_->cg_shift_` via
    //     `shift_cg(-ablation_applied_cg_shift_x_, 0, 0)`. `cg_shift_`
    //     is an additive accumulator shared with fin-loss and other
    //     fault-injection effects, so
    //     the reversal is scoped to exactly the delta this tracker
    //     records (not `reset_cg_shift()`).
    //   * **Reset** `ablation_applied_cg_shift_x_` to zero so the new
    //     stage's first step() derives its delta from a fresh baseline
    //     (its own `state().cg_shift_x_m` also starts at zero).
    //
    // Pre-J-AUDIT-C8 the swap only performed step 2 and the booster's
    // TPS-recession offset leaked into the payload's inertia
    // moment calculation for the rest of the flight (F-ABL-1).
    //
    // @req SR-DSN-MULTISTAGE-THERMAL-001
    void set_per_stage_ablation_models(
        std::vector<std::shared_ptr<dynamics::AblationModel>> models,
        std::vector<Scalar> nose_radii_m = {},
        std::vector<Scalar> tps_thicknesses_m = {},
        std::vector<AblationMaterialKind> material_kinds = {});

    // J-R7.11.9 Phase F.9 Session 1 — MIRV/PBV multi-trajectory.
    //
    // When the active stage's `separation_mode == SeparationMode::MIRV`
    // and execute_separation succeeds, the simulator spawns N payload
    // sub-trajectories that propagate ballistically (gravity + drag,
    // no propulsion, no guidance) until each impacts. The fan
    // deployment uses operator-tunable count + Δv magnitude.
    //
    // Read-only access for tests + telemetry consumers. The vector
    // is empty until a MIRV separation fires; payloads accumulate
    // and persist (active=false + impacted=true) so post-flight
    // analysis can read every impact point.
    //
    // Operator setters: `set_mirv_payload_count` + `set_mirv_dv_mps`
    // (called from the Python build path before `run()`). Default
    // count=3, dv=2.0 m/s, half-angle=10°.
    //
    // @req SR-DSN-MULTISTAGE-MIRV-001
    const std::vector<PayloadTrajectory>& payloads() const noexcept {
        return payloads_;
    }
    void set_mirv_payload_count(std::size_t count) noexcept;
    void set_mirv_dv_mps(Scalar dv_mps) noexcept;
    void set_mirv_half_angle_deg(Scalar deg) noexcept;
    /// Per-payload effective drag area (m² × CD). Default 0.5 m² × 1.0.
    void set_mirv_payload_cd_a(Scalar cd_a) noexcept;
    /// Per-payload mass (kg). Default 100 kg.
    void set_mirv_payload_mass(Scalar mass) noexcept;

   private:
    SimConfig cfg_;
    // Runtime activation timestamps paired by index with
    // cfg_.separation_devices. -1 means the signed GNC Push command has not
    // reached that physical boundary. Kept out of SimConfig so no catalog or
    // Vehicle field can regain absolute-time authority.
    std::vector<Scalar> separation_device_activation_times_s_;
    // J-R7.72 — Zarchan Ch.5 dynamic integration-step diagnostic.
    // `_tau_servo_s_` is the actuator fastest servo lag (set in ctor); the
    // airframe short-period peak is tracked each step() (≈ max-Q) and folded
    // into the adequacy getters. `_airframe_peak_q_dyn_` gates the recompute so
    // ω_af is only re-evaluated when dynamic pressure sets a new peak.
    Scalar integration_step_tau_servo_s_ = 0.0;
    Scalar airframe_short_period_peak_omega_rad_s_ = 0.0;
    Scalar airframe_peak_q_dyn_ = 0.0;
    std::shared_ptr<dynamics::RocketDynamics> dynamics_;
    std::shared_ptr<dynamics::AtmosphereModel> atmosphere_;
    // J-PROP.B — the propulsion source is now the unified IPropulsionSource
    // interface. A PropulsionModel (static curve) upcasts on construction, so
    // every legacy caller is unchanged + bit-exact (Rule #20); a live engine
    // (AirBreathingDeckEngine) can be swapped in via set_propulsion_source().
    std::shared_ptr<dynamics::IPropulsionSource> propulsion_;
    // J-PROP.B — commanded throttle (0..1) handed to live engines each tick.
    // Default 1.0 ⇒ curve engines ignore it and legacy runs stay bit-exact.
    Scalar throttle_ = 1.0;
    std::shared_ptr<dynamics::AerodynamicsModel> aero_;
    std::vector<std::shared_ptr<dynamics::AerodynamicsModel>> per_stage_aero_;
    std::shared_ptr<dynamics::ActuatorModel> actuator_;
    // J-FAULT.2.1 — optional actuator fault manager (design_only).
    // Default nullptr → byte-identical pre-J-FAULT.2.1 behaviour
    // (Rule #20 no-fault path preserved).
    std::unique_ptr<fault_injection::actuator_faults::ActuatorFaultManager>
        actuator_fault_manager_;
    // J-FAULT.3.5 — optional engine fault manager (design_only). Default
    // nullptr → byte-identical pre-J-FAULT.3.5 thrust path (Rule #20).
    // The manager is stepped at the TOP of each tick (before propulsion
    // evaluate) so the thrust modulation multiplier is current; the
    // thrust path then reads `engine_fault_manager_->
    // thrust_modulation_multiplier()` and multiplies
    // `thrust_res.thrust *= (1.0 + multiplier)`.
    std::unique_ptr<fault_injection::engine_faults::EngineFaultManager>
        engine_fault_manager_;
    // J-FAULT.5 — optional separation fault manager (design_only).
    // Default nullptr → byte-identical pre-J-FAULT.5 separation path
    // (Rule #20). The manager is consulted at TWO points each tick:
    //   * before `mass_model_->execute_separation` — `should_suppress
    //     _next_separation` short-circuits the event when D.5/D.6/D.7
    //     scope-matches.
    //   * after `execute_separation` returns true — `apply_post_
    //     separation_kick` mutates the state vector's omega slot (D.4).
    std::unique_ptr<fault_injection::separation_faults::SeparationFaultManager>
        separation_fault_manager_;
    // J-FAULT.9 — optional FcsFaultManager (design_only). When non-null
    // the Simulator queries it at 3 hook points each tick (pre-tick
    // actions, snapshot corruption, perturbed dt). Default nullptr ⇒
    // bit-exact pre-J-FAULT.9 baseline (Rule #20). Constructed by
    // `set_fcs_fault_config`; cleared by `clear_fcs_fault_config` /
    // `reset()`.
    std::unique_ptr<fault_injection::fcs_faults::FcsFaultManager>
        fcs_fault_manager_;
    // J-FAULT.7 — optional CommsFaultManager (design_only). When non-
    // null the Simulator calls step(t) per-tick + exposes manager
    // accessors to callsite-wiring consumers (CAN drivers + WS relay
    // + nav backend GPS). Default nullptr ⇒ bit-exact pre-J-FAULT.7
    // baseline (Rule #20). Constructed by `set_comms_fault_config`;
    // cleared by `clear_comms_fault_config` / `reset()`.
    std::unique_ptr<fault_injection::comms_faults::CommsFaultManager>
        comms_fault_manager_;
    // J-FAULT.8 — optional PowerFaultManager (design_only). When non-
    // null the Simulator calls step(t) per-tick to update the bus
    // voltage state. Accessor `bus_voltage_V()` consumed by the
    // wider-sweep SimInaSource HAL implementation (deferred —
    // MOCK_DEBT::power-fault-fcs-brownout-wire-pending). Default
    // nullptr ⇒ bit-exact pre-J-FAULT.8 baseline (Rule #20).
    std::unique_ptr<fault_injection::power_faults::PowerFaultManager>
        power_fault_manager_;
    // J-FAULT.10 — optional EnvironmentFaultManager (design_only). When
    // non-null the Simulator calls step(t) per-tick + exposes manager
    // accessors to callsite-wiring consumers (aero wind input + atmo
    // density lookup + sensor noise pipelines + GPS skip / mag noise
    // / ECC rate). Default nullptr ⇒ bit-exact pre-J-FAULT.10 baseline
    // (Rule #20). Constructed by `set_environment_fault_config`;
    // cleared by `clear_environment_fault_config` / `reset()`.
    std::unique_ptr<fault_injection::environment_faults::EnvironmentFaultManager>
        environment_fault_manager_;
    // J-FAULT.9.1 — remaining watchdog-recovery time (s). Set by H.1
    // watchdog_timeout to `cfg.recovery_delay_s` on the trigger tick;
    // decremented by dt each subsequent tick; while > 0 the autopilot
    // output is forced to zero (modelling the IWDG-reset + RTOS-boot
    // + EKF-warm-up window during which the FCS produces no command).
    // Default 0.0 ⇒ Rule #20 bit-exact (no recovery active).
    Scalar fcs_watchdog_recovery_remaining_s_ = 0.0;
    // J-FAULT.9.3 — remaining stack-overflow-recovery ticks per target.
    // Set by H.3 stack_overflow to `cfg.recovery_ticks` on the trigger
    // tick; decremented each subsequent tick; while > 0 the affected
    // subsystem is "frozen" (output held at last value). Target char
    // is one of {'N','G','C','A','_'} matching StackOverflowTarget;
    // '_' = inactive (Rule #20 bit-exact baseline).
    int fcs_stack_recovery_remaining_ticks_ = 0;
    char fcs_stack_killed_subsystem_ = '_';

    // J-FAULT.8.4-WIRE (2026-06-08) — power-rail brownout flag.
    // Refreshed at the start of each Simulator::step() from the
    // PowerFaultManager's is_brownout() accumulator (cumulative
    // G.1 sag + G.2 forced + G.3 surge). True ⇒ the autopilot is
    // electrically dead this tick ⇒ resolve_fin_command() returns
    // {0, 0, 0, 0} (same effect as H.1 watchdog recovery). False
    // when no power manager attached OR all G.* injectors inert
    // OR the cumulative bus voltage stayed ≥ kDefaultBrownoutThreshold
    // (Rule #20 bit-exact: default ⇒ false ⇒ legacy gate behavior).
    bool fcs_brownout_active_ = false;
    // J-FAULT.7.1-WIRE — CAN bus drop flag. Refreshed at the start of
    // each Simulator::step() from the CommsFaultManager. When true,
    // resolve_fin_command returns zeros (actuator commands can't reach
    // the fins over a downed CAN bus — same observable effect as
    // brownout). Default false ⇒ Rule #20 bit-exact.
    bool can_bus_down_active_ = false;
    // J-FAULT.2.3 — optional FinLossModel (flight_essential permanent
    // physics). Lazily instantiated on the first `set_fin_loss_event`
    // call; null otherwise ⇒ bit-exact pre-J-FAULT.2.3 baseline
    // (Rule #20). Wired into AerodynamicsModel + MassPropertiesModel
    // via their `set_fin_loss_model` setters on first attach.
    std::unique_ptr<dynamics::FinLossModel> fin_loss_;
    // J-FAULT.3.4 — optional PogoModel (flight_essential permanent
    // physics). Lazily instantiated on the first `set_pogo_event`
    // call; null otherwise ⇒ bit-exact pre-J-FAULT.3.4 baseline
    // (Rule #20). NOT wired into any auxiliary model — the per-tick
    // thrust path queries this directly via the if-let guard around
    // `thrust_res.thrust *= pogo_->thrust_multiplier()`.
    std::unique_ptr<dynamics::PogoModel> pogo_;
    // J-MC.15-PHASE17-LN (2026-06-07) — nominal thrust vector
    // misalignment angles (radians, body frame). Both default to 0.0
    // ⇒ pure axial thrust ⇒ Rule #20 bit-exact baseline. Setters
    // clamp to ±5° envelope (Rule #32) + coerce non-finite to 0.0
    // (Rule #12 NaN-safe). Applied each tick in compute_derivative
    // via `forces_body += thrust · [cos(pitch)·cos(yaw), sin(yaw),
    // -sin(pitch)·cos(yaw)]` when either angle is non-zero (the
    // 0.0 fast-path collapses to the legacy `forces_body(0) +=
    // thrust_res.thrust` straight-line code).
    Scalar thrust_misalignment_pitch_rad_ = 0.0;
    Scalar thrust_misalignment_yaw_rad_ = 0.0;
    // J-MC.15.THRUST-MOMENT-ARM — nozzle exit-plane axial station from
    // nose (m). When > 0 AND misalignment angles are non-zero, the
    // moment arm (nozzle_station - cg(t)) generates a body-frame moment
    // from the misaligned thrust lateral components. 0.0 ⇒ force-at-CG
    // only (bit-exact legacy, Rule #20).
    Scalar nozzle_station_m_ = 0.0;
    // J-FAULT.4.1 — optional SeparatedBodyDynamics (flight_essential
    // permanent physics, Phase 4 D.1). Lazily instantiated on the
    // first `set_recontact_tracking_event` call; null otherwise ⇒
    // bit-exact pre-J-FAULT.4.1 baseline (Rule #20). NOT wired into
    // any auxiliary model — the per-tick step body queries this
    // directly via the if-let guard around
    // `recontact_tracker_->update(t_, dt_, world_pos, world_vel,
    // density)`. Sibling of FinLossModel + PogoModel in pattern
    // (Rule #23 — same permanent-physics shape, distinct data
    // contract: tracks the separated lower stage's ballistic state +
    // CPA running minimum vs the upper stage).
    std::unique_ptr<dynamics::SeparatedBodyDynamics> recontact_tracker_;
    // J-FAULT.4.2 — optional PlumeImpingementModel (flight_essential
    // permanent physics, Phase 4 D.2). Lazily instantiated on the
    // first `set_plume_impingement_event` call; null otherwise ⇒
    // bit-exact pre-J-FAULT.4.2 baseline (Rule #20). The per-tick
    // step body queries this via the if-let guard around
    // `plume_impingement_model_->update(t_, separated_pos, upper_pos,
    // upper_quat)`. Sibling of FinLossModel + PogoModel +
    // SeparatedBodyDynamics in pattern (Rule #23). D.1 dependency:
    // when `recontact_tracker_` is non-null AND active, the step()
    // passes `recontact_tracker_->separated_body_position_m()` as
    // the separated-body position; otherwise a non-finite sentinel
    // vector is passed and the model's update short-circuits (Rule
    // #12 NaN-safe) so the model stays effectively inert.
    std::unique_ptr<dynamics::PlumeImpingementModel> plume_impingement_model_;
    // J-FAULT.4.3 — optional permanent post-separation tumble physics.
    // Lazily instantiated by `set_tumble_event`; nullptr means the
    // model is inert, preserving the bit-exact pre-J-FAULT.4.3
    // baseline (Rule #20). The per-tick step body queries this via
    // the if-let guard around `tumble_->update(t_, dt_)` AFTER the
    // propulsion advance. Sibling of FinLossModel + PogoModel +
    // SeparatedBodyDynamics + PlumeImpingementModel in pattern
    // (Rule #23). The model integrates the separated-stage angular
    // dynamics: D.1 (recontact) + D.2 (plume impingement) BOTH
    // consume the resulting orientation history when they're wired
    // (the orientation drives aero drag direction for D.1 + plume
    // impingement angle for D.2).
    std::unique_ptr<dynamics::TumbleModel> tumble_;
    std::shared_ptr<dynamics::FlightPhaseManager> phase_mgr_;
    // J-AIR.GNC.REALIZE.2 — engagement target for the range-aware terminal
    // handoff (set by the runner each tick; +∞ range when unset).
    Vector3 terminal_target_ned_ = Vector3::Zero();
    bool has_terminal_target_ = false;
    // Optional command-producer authority for phase-dependent actuator
    // dynamics. nullopt preserves the generic phase-manager path.
    std::optional<bool> direct_fin_actuator_terminal_mode_;
    bool last_actuator_terminal_mode_ = false;
    // Optional mass-model handle shared by ablation, separation/fault
    // effects, and telemetry. May be nullptr when those are disabled.
    std::shared_ptr<dynamics::MassPropertiesModel> mass_model_;

    // R3.8.8 — optional TPS ablation. May be nullptr (default ctor path).
    std::shared_ptr<dynamics::AblationModel> ablation_;
    // J-R7.11.13b Phase F.13b — Per-stage ablation models list.
    // Empty = single-stage / no per-stage TPS = bit-exact pre-F.13b.
    std::vector<std::shared_ptr<dynamics::AblationModel>> per_stage_ablation_;
    // Index-aligned physical inputs and provenance for the model vector.
    // Empty metadata vectors are accepted only by the legacy one-argument
    // setter path and resolve to the rocket-level radius / unspecified source.
    std::vector<Scalar> per_stage_ablation_nose_radius_m_;
    std::vector<Scalar> per_stage_ablation_tps_thickness_m_;
    std::vector<AblationMaterialKind> per_stage_ablation_material_kind_;

    // J-R7.11.9 Phase F.9 Session 1 — MIRV/PBV multi-trajectory state.
    //
    // payloads_ accumulates spawned payloads on MIRV separation events.
    // Empty until the first spawn; persists post-impact for telemetry.
    //
    // Operator-tunable config (defaults match a tactical MIRV bus):
    //   * count  = 3  payloads per deployment event
    //   * dv     = 2.0 m/s deployment Δv
    //   * angle  = 10° fan half-angle
    //   * cd_a   = 0.5 m² × 1.0 (typical RV)
    //   * mass   = 100 kg per payload
    //
    // @req SR-DSN-MULTISTAGE-MIRV-001
    std::vector<PayloadTrajectory> payloads_;
    std::size_t mirv_payload_count_ = 3;
    Scalar mirv_dv_mps_ = 2.0;
    Scalar mirv_half_angle_deg_ = 10.0;
    Scalar mirv_payload_cd_a_ = 0.5;
    Scalar mirv_payload_mass_ = 100.0;
    // Tracks the body-X CG shift already pushed into ``mass_model_`` so
    // each ``step()`` only applies the *delta* to ``shift_cg`` (which is
    // additive). Without this we'd accumulate the entire history every
    // tick — a runaway CG migration that fails every test.
    Scalar ablation_applied_cg_shift_x_ = 0.0;

    // R3.8.9 — stabilization mode + optional spin physics.
    StabilizationMode mode_ = StabilizationMode::Fin;
    std::shared_ptr<dynamics::SpinStabilizationModel> spin_model_;
    // Live spin rate (rad/s) integrated each ``step()`` via forward-Euler.
    // Seeded from ``cfg_.initial_spin_rate_rad_s`` at ``initialize()`` time.
    // Constant zero in non-Spin modes — Magnus force then degenerates to 0
    // by construction in ``SpinStabilizationModel::magnus_force_body``.
    Scalar spin_omega_rad_s_ = 0.0;
    // Most recent Murphy Sg from the model's evaluate() call. Surfaced via
    // ``spin_stability_factor_sg()`` for telemetry.
    Scalar spin_stability_factor_sg_ = 0.0;

    // R3.x — Variable-wind + g-load envelope state. Plain doubles so
    // adding them does not perturb the SimSnapshot ABI. Reset by
    // ``initialize()``.
    Scalar last_wind_n_ = 0.0;
    Scalar last_wind_e_ = 0.0;
    Scalar last_wind_d_ = 0.0;
    bool   wind_profile_seen_ = false;
    Scalar peak_g_load_ = 0.0;
    Scalar peak_g_load_time_ = 0.0;
    bool   g_load_envelope_violated_ = false;

    // Structural-envelope + geofence accumulators. Plain
    // doubles so they do not perturb the SimSnapshot ABI. Reset by
    // ``initialize()``. @req SR-CONS-ENVELOPE-001
    Scalar peak_q_pa_ = 0.0;
    Scalar peak_range_m_ = 0.0;
    Scalar peak_altitude_m_ = 0.0;
    Scalar peak_lateral_m_ = 0.0;
    bool   envelope_violated_ = false;
    int    envelope_violation_reason_ = 0;

    // J-DIVERGE (root-cause fix) — output-plausibility / numerical-divergence
    // accumulators. Unlike the configured envelope limits above, these guard
    // against the run producing a physically-impossible OUTPUT (NaN/Inf state,
    // dynamic pressure beyond any atmospheric flight, or lateral load beyond
    // any airframe) — the symptom of the high-Mach edge-clamp blowup. Always
    // active (no cfg gate); thresholds sit far outside any valid trajectory so
    // a healthy run never trips them (Rule #20). Reset by ``initialize()``.
    Scalar peak_lateral_g_ = 0.0;
    bool   divergence_detected_ = false;
    int    divergence_reason_ = 0;  // 0 none, 1 non_finite, 2 max_q, 3 lateral_g

    Scalar t_ = 0.0;
    StateVector state_ = StateVector::Zero();
    // Prescribed curve engines expose an exact cumulative fuel history through
    // IPropulsionSource. While active, these anchors replace numerical RK/Euler
    // accumulation for state[13:14]. A live engine or any runtime mass-flow
    // modifier returns nullopt and permanently hands this run back to dynamic
    // integration. Rebased after a discrete stage-mass jettison.
    bool prescribed_mass_accounting_active_ = false;
    Scalar prescribed_vehicle_mass_reference_kg_ = 0.0;
    Scalar prescribed_propellant_reference_kg_ = 0.0;
    Scalar prescribed_consumed_reference_kg_ = 0.0;
    bool legacy_depletion_boundary_observed_ = false;
    bool legacy_burnout_clamp_pending_ = false;
    Scalar last_history_t_ = -1e9;
    SimSnapshot last_snap_;
    bool design_ideal_guidance_tracking_active_ = false;
    bool design_ideal_guidance_has_accel_cmd_ = false;
    Vector3 design_ideal_guidance_accel_cmd_ned_ = Vector3::Zero();
    std::vector<SimSnapshot> history_;

    // Start-of-step capture for exact terminal interpolation. Populated at the
    // top of every step before any model advances. Default-invalid until the
    // first step; finalize_last_step_at_fraction rejects misuse loudly.
    StateVector last_step_start_state_ = StateVector::Zero();
    SimSnapshot last_step_start_snap_;
    Scalar last_step_start_time_ = 0.0;
    bool has_last_step_start_ = false;

    // ECEF ground-contact arming. A launch at/on/below the configured HAE shell
    // must first obtain positive clearance before a descending crossing can be
    // classified as impact. This replaces the flat path's historical `t > 1 s`
    // guard only for ECEF and handles targets above or below the launch site.
    bool ecef_ground_departed_ = false;
    bool flat_ground_departed_ = false;
    // Sticky after a sub-step terminal reconstruction. Model internals have
    // advanced through the original fixed step, so allowing another step would
    // combine a rewound public state with future internal accumulators.
    bool terminal_finalized_ = false;
    // Constant geoid separation used by the ECEF atmosphere bridge:
    // N_origin = HAE_origin - MSL_origin. Flat-NED leaves zero and retains the
    // historical pad-relative atmosphere query.
    Scalar origin_geoid_offset_m_ = 0.0;
    bool has_recovered_firing_frame_atmosphere_heading_override_ = false;
    Scalar recovered_firing_frame_atmosphere_heading_rad_ = 0.0;
    bool firing_inertial_translation_diagnostic_enabled_ = false;
    Scalar firing_inertial_translation_heading_rad_ = 0.0;
    bool firing_inertial_translation_release_memory_observed_ = false;
    bool firing_inertial_translation_release_memory_exact_ = false;

    // Operator-in-the-loop override (R4.0). ``std::optional`` so an
    // explicit zero command (all fins to neutral) is distinguishable
    // from "no override active".
    std::optional<std::array<Scalar, 4>> manual_fin_override_;
    ControlMode control_mode_ = ControlMode::Auto;

    // Optional reduced-order structural model for the active configuration.
    // shared ownership permits an index-aligned stage vector; nullptr means
    // no authored wall on the active stage.
    std::shared_ptr<dynamics::StructuralModel> structural_model_;
    std::vector<std::shared_ptr<dynamics::StructuralModel>>
        per_stage_structural_;

    // J-R7.21.21 — Optional launch-platform constraint. ``nullptr`` ⇒ legacy
    // free-6-DOF-from-t0 path (bit-exact). ``launcher_released_`` is true
    // whenever the launcher has handed off (or none is attached) so the
    // hot-path branch in ``step()`` skips the constraint cheaply. The 4
    // release metrics are captured once on the Releasing→Free transition.
    std::unique_ptr<launchers::ILauncherModel> launcher_;
    bool launcher_released_ = true;
    launchers::LauncherReleaseMetrics launcher_metrics_{};
    // Persistent integration ownership handoff for a source whose one Gill
    // recurrence spans constrained launch and free flight. Default None leaves
    // every ordinary launcher/free-flight run bit-exact. When armed at release,
    // both Gill memory vectors remain active for every later outer step.
    launchers::ReleaseIntegratorContinuation
        release_integrator_continuation_{};

    // R3.6.7 — Cold-gas RCS attach point. ``rcs_model_`` is nullptr
    // by default (legacy path). ``rcs_command_`` is sized to match
    // ``rcs_model_->n_thrusters()`` at attach time and stays at
    // all-zero until a caller sets pulses via ``set_rcs_command``.
    //
    // The model is stepped ONCE per ``Simulator::step()`` (at the very
    // top, before RK4) to deplete propellant correctly, and the
    // resulting body-frame force + moment are cached here so the four
    // RK4 stages (``compute_derivative`` calls) all see the SAME RCS
    // force / moment — the zero-order-hold pattern that matches Magnus
    // and fin actuator state. Without the cache, a naive tick body
    // would step the RCS state four times per simulator dt and
    // over-deplete propellant by 4×.
    std::shared_ptr<dynamics::ColdGasRcsModel> rcs_model_;
    std::vector<bool> rcs_command_;
    Vector3 rcs_last_force_body_ = Vector3::Zero();
    Vector3 rcs_last_moment_body_ = Vector3::Zero();

    // R3.14 — Live tuning overlay (parameter id → scalar value).
    std::map<std::string, double> tuning_overlay_;
    std::uint64_t tuning_version_ = 0;

    // Resolve which command actually reaches the integrator given the
    // caller's request and the current mode + override state.
    std::array<Scalar, 4> resolve_fin_command(
        const std::array<Scalar, 4>& caller_cmd) const noexcept;

    // ----- Internals ---------------------------------------------------------
    // Compute the 13-element state derivative + diagnostics for a given state,
    // time and command.
    StateVector compute_derivative(const StateVector& s, Scalar t,
                                    const std::array<Scalar, 4>& fin_cmd,
                                    SimSnapshot* out_snap = nullptr,
                                    bool allow_side_effects = true,
                                    std::optional<Scalar>
                                        propulsion_eval_sim_time_s =
                                            std::nullopt);

    [[nodiscard]] std::optional<Scalar>
    prescribed_propellant_remaining_at(Scalar sim_time_s) const;
    [[nodiscard]] std::optional<Scalar>
    nominal_burnout_sim_time_in_interval(Scalar start_sim_time_s,
                                          Scalar end_sim_time_s) const;
    void initialize_prescribed_mass_accounting();
    void reconcile_prescribed_mass_accounting(Scalar sim_time_s);
    void rebase_prescribed_mass_accounting(Scalar sim_time_s);
    void reconcile_legacy_output_boundary_mass();

    void normalize_quaternion();
    void maybe_log_history();
    Scalar atmosphere_altitude_msl(const Vector3& pos_ned) const;
    Scalar ground_altitude_hae_at(Scalar latitude_rad,
                                  Scalar longitude_rad) const;
    void update_round_earth_verticals(SimSnapshot& snap) const;
    Scalar round_earth_ground_clearance(const Vector3& pos_ned) const;
    Scalar find_round_earth_ground_crossing_fraction(
        const SimSnapshot& before,
        const SimSnapshot& after) const;
    void interpolate_terminal_telemetry(const SimSnapshot& start,
                                        const SimSnapshot& end,
                                        Scalar fraction,
                                        SimSnapshot& terminal) const;
    void store_terminal_snapshot();
};

}  // namespace jihad::sim
