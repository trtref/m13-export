/*
 *   Copyright (c) 2026
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// jihad_py_module.cpp — Python bindings for the JIHAD GNC engine.
//
// Bridges the C++ `jihad::` API to Python via pybind11. NumPy arrays bind
// transparently to Eigen vectors/matrices. The module preserves bit-exact
// behavior because Python and C++ share the same compiled implementation.
//
// Build: configured via py_glue/CMakeLists.txt (uses pybind11 + jihad_core).
// Usage in Python:
//     import jihad_py
//     q = jihad_py.math.euler_to_quaternion(0.0, 0.1, 0.2)

#include <pybind11/eigen.h>
#include <pybind11/functional.h>
#include <pybind11/operators.h>
#include <pybind11/pybind11.h>
#include <pybind11/stl.h>

#include <array>
#include <cmath>
#include <limits>
#include <optional>
#include <tuple>
#include <vector>

#include "native_build_fingerprint.hpp"

#include "jihad/common/physical_envelope.hpp"
#include "jihad/dynamics/ablation_model.hpp"
#include "jihad/dynamics/actuator.hpp"
#include "jihad/dynamics/aero_interp.hpp"
#include "jihad/dynamics/aerodynamics.hpp"
#include "jihad/dynamics/air_breathing_deck.hpp" // J-PROP.A.3 turbofan/turbojet
#include "jihad/dynamics/air_breathing_reference.hpp" // J-PROP.A.4 ramjet/scramjet sources
#include "jihad/dynamics/atmosphere.hpp"
#include "jihad/dynamics/cold_gas_rcs.hpp"
#include "jihad/dynamics/earth_model.hpp"
#include "jihad/dynamics/equations_of_motion.hpp"
#include "jihad/dynamics/fin_loss.hpp" // J-FAULT.2.3 — permanent fin-loss physics
#include "jihad/dynamics/flight_phase.hpp"
#include "jihad/dynamics/high_mach_aero.hpp"
#include "jihad/dynamics/hybrid_engine.hpp"
#include "jihad/dynamics/liquid_engine.hpp"
#include "jihad/dynamics/mass_properties.hpp"
#include "jihad/dynamics/plume_impingement_model.hpp" // J-FAULT.4.2 — permanent plume impingement physics (Phase 4 D.2)
#include "jihad/dynamics/pogo_oscillation.hpp" // J-FAULT.3.4 — permanent Pogo longitudinal oscillation physics
#include "jihad/dynamics/propulsion.hpp"
#include "jihad/dynamics/rk4_integrator.hpp"
#include "jihad/dynamics/separated_body_dynamics.hpp" // J-FAULT.4.1 — permanent recontact tracking + CPA (Phase 4 D.1)
#include "jihad/dynamics/spin_stabilization.hpp"
#include "jihad/dynamics/structural_model.hpp"
#include "jihad/dynamics/thermal_model.hpp"
#include "jihad/gnc/seeker_model.hpp"
#include "jihad/sim/default_sim_factory.hpp"
#include "jihad/sim/fault_injection/actuator_faults/actuator_fault_manager.hpp" // J-FAULT.2.1
#include "jihad/sim/fault_injection/comms_faults/comms_fault_manager.hpp" // J-FAULT.7 — Communications fault injection (F.1-F.5)
#include "jihad/sim/fault_injection/engine_faults/engine_fault_manager.hpp" // J-FAULT.3.1 — engine fault injection (C.1 flameout)
#include "jihad/sim/fault_injection/engine_faults/flameout_fault_injector.hpp" // J-FAULT.3.1 — FlameoutFault POD
#include "jihad/sim/fault_injection/engine_faults/nozzle_burn_through_fault_injector.hpp" // J-FAULT.3.3 — NozzleBurnThroughFault POD
#include "jihad/sim/fault_injection/environment_faults/environment_fault_manager.hpp" // J-FAULT.10 — Environment fault injection (I.1-I.4)
#include "jihad/sim/fault_injection/fcs_faults/fcs_fault_manager.hpp" // J-FAULT.9 — FCS fault injection (H.1-H.4)
#include "jihad/sim/fault_injection/power_faults/power_fault_manager.hpp" // J-FAULT.8 — Power fault injection (G.1-G.3)

// J-R10.1.2 + J-R10.2.2 (Advanced Propulsion Physics — air-breathers)
// + J-R11.0.4 (Advanced Seeker Physics — pinhole camera).  The R10
// engines compose five `design_only` primitives; bring them in here
// so the spec/state/result structs round-trip cleanly through Python.
// @req SR-DSN-RAMJET-001 SR-DSN-SCRAMJET-001 SR-DSN-CAMERA-001
#include "jihad/dynamics/air_capture.hpp"
#include "jihad/dynamics/combustor.hpp"
#include "jihad/dynamics/inlet_diffuser.hpp"
#include "jihad/dynamics/propulsion_envelope.hpp"
#include "jihad/dynamics/ramjet_engine.hpp"
#include "jihad/dynamics/scramjet_engine.hpp"
#include "jihad/dynamics/variable_nozzle.hpp"
#include "jihad/gnc/camera_intrinsics.hpp"
#include "jihad/gnc/ir_signature.hpp"
#include "jihad/gnc/pixel_noise.hpp"
#include "jihad/gnc/psf_model.hpp"
#include "jihad/gnc/rcs_model.hpp"
#include "jihad/gnc/visual_signature.hpp"

// J-R11-PYBIND (2026-05-19) — gimbal dynamics primitive (R11.3.1) +
// PI control loop (R11.3.2) + visible-band smoke obscuration
// (R11.5.1-NEW) + DSMAC scene-matching (R11.6.3).  These four
// `design_only` headers were the missing links that forced the
// previous batch's `seeker_report_extensions.py` to fall back on
// heuristic shims — exposing them here lets the next session swap
// the heuristics for ULP ≤ 4 parity with the C++ implementations.
// @req SR-DSN-GIMBAL-001..003 SR-DSN-GIMBAL-CTRL-001
// @req SR-DSN-SMOKE-001..003 SR-DSN-DSMAC-001..003
#include "jihad/gnc/gimbal_control.hpp"
#include "jihad/gnc/gimbal_dynamics.hpp"
#include "jihad/gnc/scene_matcher.hpp"
#include "jihad/gnc/smoke_obscuration.hpp"

#include "jihad/control/gain_table.hpp"
#include "jihad/gnc/accel_to_attitude_autopilot.hpp"
#include "jihad/gnc/allocation.hpp"
#include "jihad/gnc/control.hpp"
#include "jihad/gnc/guidance.hpp"
#include "jihad/gnc/lqr_controller.hpp"
#include "jihad/gnc/lqr_error.hpp"
#include "jihad/gnc/lqr_scheduler.hpp"
#include "jihad/gnc/navigation.hpp"
#include "jihad/gnc/registry.hpp"
#include "jihad/gnc/types.hpp"
// J-GS.1.7 — pybind exposure for the 2-D Mach × altitude schedulers
// (LqrScheduler2D + ThreeLoopScheduler + HinfScheduler) built in
// J-GS.1.1 / 1.2 / 1.3 (`GAIN_SCHEDULING_PLAN.md` Phase 1). The
// Python wrappers mirror the 1-D `LqrScheduler` pattern (lines ~4187-
// 4268) so the same offline batch-design tool can drive the runtime
// scheduler from Python without round-tripping through FastAPI.
// @req SR-CTL-LQR-SCHED2D-001 SR-CTL-TLSCHED-001 SR-CTL-HSCHED-001
#include "jihad/gnc/lqr_scheduler_2d.hpp"
// J-R-CTRL-1-WIRE-pid-cascade-pybind (2026-06-03) — operator Python API for the
// PID-cascade 2-D gain scheduler. Mirrors the LqrScheduler2D pattern at line
// ~4580 + the LqrController::set_schedule overload at line ~4290.
#include "jihad/gnc/pid_cascade_scheduler_2d.hpp"
// J-R-CTRL-1-WIRE-smc-pybind (2026-06-03) — operator Python API for the
// Sliding-Mode 2-D gain scheduler. Same pattern as PidCascadeScheduler2D
// above but 7 scalars per anchor (K + Φ Vector3 + η scalar; Λ stays static).
#include "jihad/gnc/smc_scheduler_2d.hpp"
// J-R-CTRL-1-WIRE-linear-mpc-pybind (2026-06-03) — operator Python API for
// the Linear-MPC integral-trio 2-D scheduler (5 scalars per anchor; A/B/Q/R
// stay static per the J-R-CTRL-1-WIRE-linear-mpc scope).
#include "jihad/gnc/linear_mpc_scheduler_2d.hpp"
// J-R-CTRL-1-WIRE-adaptive-l1-pybind (2026-06-03) — operator Python API for
// the L1-Adaptive operator-tunable subset 2-D scheduler (6 scalars per anchor;
// A_m/b/c/a_s stay static per the J-R-CTRL-1-WIRE-adaptive-l1 scope).
#include "jihad/gnc/l1_adaptive_scheduler_2d.hpp"
// J-R-CTRL-1-WIRE-indi-pybind (2026-06-03) — operator Python API for the
// INDI 2-D scheduler (11 scalars per anchor: G matrix row-major + damping
// + cutoff; moment_max + default_dt + throw_on_singular_g stay static).
#include "jihad/gnc/h_infinity_controller.hpp"
#include "jihad/gnc/hinf_scheduler.hpp"
#include "jihad/gnc/indi_autopilot.hpp"
#include "jihad/gnc/indi_scheduler_2d.hpp"
#include "jihad/gnc/linear_mpc_controller.hpp"
#include "jihad/gnc/nonlinear_mpc_controller.hpp"
#include "jihad/gnc/q_normalised_three_loop_scheduler.hpp"
#include "jihad/gnc/sdre_controller.hpp"
#include "jihad/gnc/sliding_mode_controller.hpp"
#include "jihad/gnc/three_loop_autopilot.hpp"
#include "jihad/gnc/three_loop_scheduler.hpp"
#include "jihad/math/box_qp.hpp"
// R3.5.3 — Factor Graph Smoother (post-flight batch).
// R3.5.4 — Multiple Hypothesis Tracker (Blackman 2004).
#include "jihad/gnc/factor_graph_smoother.hpp"
#include "jihad/gnc/l1_adaptive_controller.hpp"
#include "jihad/gnc/mht_tracker.hpp"
#include "jihad/gnc/optimal_pn_guidance.hpp"
// R3.0 follow-up (Type-2 Vaporware cleanup, 2026-05-10): expose existing
// guidance laws that were declared `available` in MDB but lacked pybind
// bindings.
#include "jihad/gnc/bang_bang_guidance.hpp"
#include "jihad/gnc/clos_guidance.hpp"
#include "jihad/gnc/igc_guidance.hpp"
#include "jihad/gnc/impact_angle_guidance.hpp"
#include "jihad/gnc/pure_pursuit_guidance.hpp"
#include "jihad/gnc/sliding_mode_guidance.hpp"
#include "jihad/gnc_fused/fused_gnc.hpp"
#include "jihad/math/dare.hpp"
#include "jihad/math/geodesy.hpp"
#include "jihad/math/gravity.hpp"
#include "jihad/math/quaternion.hpp"
#include "jihad/sim/launch_initial_conditions.hpp"
#include "jihad/sim/launchers/aircraft_pylon_launcher.hpp"
#include "jihad/sim/launchers/aircraft_rail_launcher.hpp"
#include "jihad/sim/launchers/canister_vls_launcher.hpp"
#include "jihad/sim/launchers/free_body_launcher.hpp"
#include "jihad/sim/launchers/i_launcher_model.hpp"
#include "jihad/sim/launchers/rail_launcher.hpp"
#include "jihad/sim/launchers/registry.hpp"
#include "jihad/sim/launchers/silo_launcher.hpp"
#include "jihad/sim/launchers/soft_launch_tube_launcher.hpp"
#include "jihad/sim/launchers/tel_launcher.hpp"
#include "jihad/sim/launchers/tower_launcher.hpp"
#include "jihad/sim/launchers/tube_launcher.hpp"
#include "jihad/sim/legacy_raj_mflag1_replay.hpp"
#include "jihad/sim/simulator.hpp"

// J-R4.8.5 — bridge daemon + WS relay bindings for the
// /api/bridge/status FastAPI endpoint. The classes live in jihad_core
// and are linked into jihad_py via py_glue/CMakeLists.txt.
// @req SR-BRIDGE-STATUS-001 SR-BRIDGE-STATUS-002 SR-BRIDGE-STATUS-003
#include "jihad/bridge/bridge_daemon.hpp"
#include "jihad/bridge/mock_servo_hal.hpp"
#include "jihad/bridge/watchdog.hpp"
#include "jihad/bridge/ws_relay.hpp"

#include "jihad/design/actuator_sizing.hpp"
#include "jihad/design/ballistic_estimator.hpp"
#include "jihad/design/cross_stage_coupling.hpp"
#include "jihad/design/design_spec.hpp"
#include "jihad/design/q_envelope.hpp"
#include "jihad/design/static_margin.hpp"
#include "jihad/design/trim_ld.hpp"
#include "jihad/design/tw_ratio.hpp"
#include "jihad/design/valid_range.hpp"
#include "jihad/design/wing_lift.hpp"

// J-R7.5.1 — Stevens.G2/G3/G4 design tools (orphan → wired).
// @req SR-DSN-STEV-G234-001
#include "jihad/design/eigenstructure_assignment.hpp"
#include "jihad/design/hinf_weights.hpp"
#include "jihad/design/ltr_recovery.hpp"
#include <pybind11/complex.h>

// J-R7.5.2 — Stevens.G6/G9/G10 design tools (orphan → wired).
// @req SR-DSN-STEV-G6910-001
#include "jihad/design/arx_identifier.hpp"
#include "jihad/design/balanced_truncation.hpp"
#include "jihad/design/word_length_analyzer.hpp"

// J-R7.10.4 — Stability margin analyzer (Rule #17 backing — GM/PM/Bode/Nyquist
// surfaced through the Design Reviewer Studio Stability Margins tab).
// @req SR-DSN-STAB-001 SR-DSN-STAB-002 SR-DSN-STAB-003 SR-DSN-STAB-UI-001
#include "jihad/design/acceptance_metrics.hpp"
#include "jihad/design/binomial_homing_adjoint.hpp"
#include "jihad/design/binomial_homing_engagement.hpp"
#include "jihad/design/covariance_homing.hpp"
#include "jihad/design/pn_saturation.hpp"
#include "jihad/design/stability_analyzer.hpp"

// R5.14.12 — Impact predictor (C++ port of mission_awareness.predict_impact)
#include "jihad/estimator/impact_predictor.hpp"

// R5.14.12 — Impact predictor (ballistic + MC dispersion)
// @req SR-IMP-CPP-001, SR-IMP-CPP-002, SR-IMP-CPP-003, SR-IMP-CPP-004
#include "jihad/estimator/impact_predictor.hpp"

// Phase 8 — sensor calibration + EKF nav
#include "jihad/nav/air_data.hpp"
#include "jihad/nav/alignment.hpp"
#include "jihad/nav/ckf15.hpp"
#include "jihad/nav/ekf15.hpp"
#include "jihad/nav/ekf22.hpp"
#include "jihad/nav/lever_arm.hpp"
#include "jihad/nav/ukf15.hpp"
#include "jihad/nav/wmm.hpp"
// Phase 12 — MHE + IMM + EstimatorChain (kept together for minimal merge
// surface)
#include "jihad/nav/imm.hpp"
#include "jihad/nav/mhe.hpp"
// Phase 10 — Template Validator (C1..C14 clauses)
#include "jihad/template/template_validator.hpp"
// Phase 11 — Unified Flight Log (101-col + saturation telemetry)
#include "jihad/calibration/accel_sixpos.hpp"
#include "jihad/calibration/gyro_bias.hpp"
#include "jihad/calibration/mag_ellipsoid.hpp"
#include "jihad/calibration/pitot_zero.hpp"
#include "jihad/io/flight_log_writer.hpp"
// R5.12 — Command Verification (5-stage state machine)
#include "jihad/command/command_verifier.hpp"

// R3.15.3 — Mission Database (MDB) C++ runtime registry
#include "jihad/mdb/registry.hpp"

// R3.14.1 — Live ParameterStore (signed + versioned binary blob)
#include "jihad/parameters/store.hpp"

// Track B (J-TB.1 / J-TB.4) — Closed-loop GNC runner + multi-rate scheduler
#include "jihad/gnc/altitude_hold.hpp" // altitude-hold PD+trim (vertical twin)
#include "jihad/gnc/autothrottle.hpp"  // J-ATH speed-hold autothrottle
#include "jihad/sim/closed_loop_runner.hpp"
#include "jihad/sim/rate_scheduler.hpp"
#include "jihad/sim/sensor_models/seeker_los_model.hpp"

// R3.13 / R3.13b — Fleet rocket loaders + factory.
#include "jihad/fleet/aero_coeffs.hpp"
#include "jihad/fleet/ca_3d_coeffs.hpp"
#include "jihad/fleet/csv_table.hpp"
#include "jihad/fleet/damping_coeffs.hpp"
#include "jihad/fleet/fin_deflection_coeffs.hpp"
#include "jihad/fleet/fin_deflection_drag.hpp"
#include "jihad/fleet/launcher_support_caa.hpp"
#include "jihad/fleet/rocket_properties.hpp"
#include "jihad/fleet/rocket_simulator_factory.hpp"
#include "jihad/fleet/roll_aero_coeffs.hpp"
#include "jihad/fleet/thrust_curve.hpp"

namespace py = pybind11;

PYBIND11_MODULE(jihad_py, m) {
  m.doc() = "JIHAD Tactical GNC Engine — Python bindings (C++17 + Eigen)";
  m.attr("__version__") = "0.1.0";
  m.attr("__build_fingerprint__") = JIHAD_PY_BUILD_FINGERPRINT;
  m.attr("__build_type__") = JIHAD_PY_BUILD_TYPE;
  m.attr("__reference_runner_profile__") = JIHAD_PY_REFERENCE_RUNNER_PROFILE;

  auto mmath = m.def_submodule("math", "Quaternion and frame math");

  // -- Diagnostic -------------------------------------------------------------
  mmath.def("_passthrough_v4",
            [](const Eigen::Ref<const jihad::Vector4> &q) -> jihad::Vector4 {
              return q;
            });
  mmath.def(
      "_q_first_component",
      [](const Eigen::Ref<const jihad::Vector4> &q) -> double { return q(0); });

  // -- Exception ----------------------------------------------------------
  py::register_exception<jihad::math::DegenerateQuaternionError>(
      mmath, "DegenerateQuaternionError");

  // -- Conversions: Euler <-> quaternion ---------------------------------
  mmath.def(
      "quaternion_to_euler",
      [](const Eigen::Ref<const jihad::Vector4> &q)
          -> std::tuple<double, double, double> {
        auto e = jihad::math::quaternion_to_euler(jihad::Vector4(q));
        return std::make_tuple(e.roll, e.pitch, e.yaw);
      },
      py::arg("q"),
      "Convert quaternion [w,x,y,z] to (roll, pitch, yaw) in radians.");

  mmath.def("euler_to_quaternion", &jihad::math::euler_to_quaternion,
            py::arg("roll"), py::arg("pitch"), py::arg("yaw"),
            "Build quaternion [w,x,y,z] from Euler angles (radians).");

  mmath.def("degrees_to_quaternion", &jihad::math::degrees_to_quaternion,
            py::arg("roll_deg"), py::arg("pitch_deg"), py::arg("yaw_deg"),
            "Build quaternion [w,x,y,z] from Euler angles (degrees).");

  // -- Algebra ------------------------------------------------------------
  mmath.def(
      "quaternion_multiply",
      [](const Eigen::Ref<const jihad::Vector4> &q1,
         const Eigen::Ref<const jihad::Vector4> &q2) -> jihad::Vector4 {
        return jihad::math::quaternion_multiply(jihad::Vector4(q1),
                                                jihad::Vector4(q2));
      },
      py::arg("q1"), py::arg("q2"), "Hamilton product q1 ⊗ q2 (scalar-first).");

  mmath.def(
      "quaternion_conjugate",
      [](const Eigen::Ref<const jihad::Vector4> &q) -> jihad::Vector4 {
        return jihad::math::quaternion_conjugate(jihad::Vector4(q));
      },
      py::arg("q"), "Quaternion conjugate (= inverse for unit quaternions).");

  mmath.def(
      "quaternion_slerp",
      [](const Eigen::Ref<const jihad::Vector4> &q1,
         const Eigen::Ref<const jihad::Vector4> &q2,
         double t) -> jihad::Vector4 {
        return jihad::math::quaternion_slerp(jihad::Vector4(q1),
                                             jihad::Vector4(q2), t);
      },
      py::arg("q1"), py::arg("q2"), py::arg("t"),
      "Spherical linear interpolation. t in [0, 1].");

  // -- Sign continuity ----------------------------------------------------
  mmath.def(
      "ensure_quaternion_sign_continuity",
      [](const Eigen::Ref<const jihad::Vector4> &q_new,
         std::optional<Eigen::Ref<const jihad::Vector4>> q_previous)
          -> jihad::Vector4 {
        jihad::Vector4 q_new_v(q_new);
        if (q_previous.has_value()) {
          jihad::Vector4 prev_v(q_previous.value());
          return jihad::math::ensure_quaternion_sign_continuity(q_new_v,
                                                                &prev_v);
        }
        return jihad::math::ensure_quaternion_sign_continuity(q_new_v, nullptr);
      },
      py::arg("q_new"), py::arg("q_previous") = py::none(),
      "Flip q_new sign if dot(q_new, q_previous) < 0.");

  // -- Normalization ------------------------------------------------------
  mmath.def(
      "normalize_quaternion",
      [](const Eigen::Ref<const jihad::Vector4> &q,
         double thr) -> jihad::Vector4 {
        return jihad::math::normalize_quaternion(jihad::Vector4(q), thr);
      },
      py::arg("q"),
      py::arg("quat_norm_threshold") = jihad::constants::QUAT_NORM_THRESHOLD,
      "Normalize quaternion. Raises DegenerateQuaternionError if too small.");

  // -- Rotation matrix conversions ---------------------------------------
  mmath.def(
      "quaternion_to_rotation_matrix",
      [](const Eigen::Ref<const jihad::Vector4> &q) -> jihad::Matrix3 {
        return jihad::math::quaternion_to_rotation_matrix(jihad::Vector4(q));
      },
      py::arg("q"), "Convert quaternion to 3x3 rotation matrix (body→NED).");

  mmath.def(
      "rotation_matrix_to_quaternion",
      [](const Eigen::Ref<const jihad::Matrix3> &R,
         double thr) -> jihad::Vector4 {
        return jihad::math::rotation_matrix_to_quaternion(jihad::Matrix3(R),
                                                          thr);
      },
      py::arg("R"),
      py::arg("quat_norm_threshold") = jihad::constants::QUAT_NORM_THRESHOLD,
      "Convert 3x3 rotation matrix to quaternion (no sign continuity).");

  mmath.def(
      "rotation_matrix_to_quaternion_raw",
      [](const Eigen::Ref<const jihad::Matrix3> &R,
         double thr) -> jihad::Vector4 {
        return jihad::math::rotation_matrix_to_quaternion_raw(jihad::Matrix3(R),
                                                              thr);
      },
      py::arg("R"),
      py::arg("quat_norm_threshold") = jihad::constants::QUAT_NORM_THRESHOLD,
      "Alias of rotation_matrix_to_quaternion.");

  // -- Velocity-aligned quaternion ---------------------------------------
  mmath.def(
      "compute_velocity_aligned_quaternion",
      [](const Eigen::Ref<const jihad::Vector3> &velocity_ned,
         std::optional<Eigen::Ref<const jihad::Vector4>> previous_quaternion,
         jihad::Scalar min_airspeed_m_s, jihad::Scalar quat_norm_threshold,
         jihad::Scalar vector_norm_threshold,
         bool apply_sign_continuity) -> jihad::Vector4 {
        jihad::Vector3 v(velocity_ned);
        if (previous_quaternion.has_value()) {
          jihad::Vector4 prev(previous_quaternion.value());
          return jihad::math::compute_velocity_aligned_quaternion(
              v, &prev, min_airspeed_m_s, quat_norm_threshold,
              vector_norm_threshold, apply_sign_continuity);
        }
        return jihad::math::compute_velocity_aligned_quaternion(
            v, nullptr, min_airspeed_m_s, quat_norm_threshold,
            vector_norm_threshold, apply_sign_continuity);
      },
      py::arg("velocity_ned"), py::arg("previous_quaternion") = py::none(),
      py::arg("min_airspeed_m_s") = 50.0,
      py::arg("quat_norm_threshold") = jihad::constants::QUAT_NORM_THRESHOLD,
      py::arg("vector_norm_threshold") =
          jihad::constants::VECTOR_NORM_THRESHOLD,
      py::arg("apply_sign_continuity") = true,
      "Compute body-X aligned with velocity_ned (NED frame).");

  // =======================================================================
  // GEODESY submodule (m13_py.geodesy)
  // =======================================================================
  auto mgeo = m.def_submodule("geodesy", "WGS-84 geodesy + frame transforms");

  mgeo.def("lla_to_ecef", &jihad::math::lla_to_ecef, py::arg("lat"),
           py::arg("lon"), py::arg("alt"),
           "LLA (radians, meters) -> ECEF [x,y,z] (meters).");

  mgeo.def(
      "ecef_to_lla",
      [](const Eigen::Ref<const jihad::Vector3> &pos_ecef, double tol,
         int max_iter) -> std::tuple<double, double, double> {
        auto lla =
            jihad::math::ecef_to_lla(jihad::Vector3(pos_ecef), tol, max_iter);
        return std::make_tuple(lla.lat_rad, lla.lon_rad, lla.alt_m);
      },
      py::arg("pos_ecef"), py::arg("tol") = 1e-12, py::arg("max_iter") = 10,
      "ECEF [x,y,z] -> (lat_rad, lon_rad, alt_m).");

  mgeo.def("rot_ecef_to_ned", &jihad::math::rot_ecef_to_ned, py::arg("lat"),
           py::arg("lon"),
           "3x3 rotation matrix ECEF -> NED at given lat/lon (radians).");

  mgeo.def("earth_rotation_rate_ned", &jihad::math::earth_rotation_rate_ned,
           py::arg("lat"),
           "Earth rotation rate (rad/s) projected onto NED at given latitude.");

  mgeo.def(
      "ned_frame_rotation_rate",
      [](double lat, double lon, double alt,
         const Eigen::Ref<const jihad::Vector3> &vel_ned) -> jihad::Vector3 {
        return jihad::math::ned_frame_rotation_rate(lat, lon, alt,
                                                    jihad::Vector3(vel_ned));
      },
      py::arg("lat"), py::arg("lon"), py::arg("alt"), py::arg("vel_ned"),
      "NED frame rotation rate = Earth rotation + transport rate (rad/s).");

  mgeo.def(
      "transport_rate_ned",
      [](double lat, const Eigen::Ref<const jihad::Vector3> &vel_ned,
         double altitude, bool for_launch_fixed_ned) -> jihad::Vector3 {
        return jihad::math::transport_rate_ned(lat, jihad::Vector3(vel_ned),
                                               altitude, for_launch_fixed_ned);
      },
      py::arg("lat"), py::arg("vel_ned"), py::arg("altitude"),
      py::arg("for_launch_fixed_ned"),
      "Transport rate (rad/s). Returns zero vector if "
      "for_launch_fixed_ned=true.");

  mgeo.def(
      "geodesic_distance", &jihad::math::geodesic_distance, py::arg("lat1"),
      py::arg("lon1"), py::arg("lat2"), py::arg("lon2"),
      "Geodesic distance (m) via Vincenty's formula (haversine fallback).");

  mgeo.def("haversine_distance", &jihad::math::haversine_distance,
           py::arg("lat1"), py::arg("lon1"), py::arg("lat2"), py::arg("lon2"),
           "Haversine spherical distance (m).");

  mgeo.def(
      "transform_ned_to_fur",
      [](const Eigen::Ref<const jihad::Vector3> &v_ned) -> jihad::Vector3 {
        return jihad::math::transform_ned_to_fur(jihad::Vector3(v_ned));
      },
      py::arg("v_ned"), "NED [N, E, D] -> FUR [Forward, Up, Right].");

  mgeo.def("C_NED_TO_FUR", &jihad::math::C_NED_TO_FUR,
           "3x3 rotation matrix NED -> FUR.");
  mgeo.def("C_FUR_TO_NED", &jihad::math::C_FUR_TO_NED,
           "3x3 rotation matrix FUR -> NED.");

  mgeo.def(
      "launch_ned_to_current_ned",
      [](const Eigen::Ref<const jihad::Matrix3> &C_launch,
         const Eigen::Ref<const jihad::Matrix3> &C_current) -> jihad::Matrix3 {
        return jihad::math::launch_ned_to_current_ned(
            jihad::Matrix3(C_launch), jihad::Matrix3(C_current));
      },
      py::arg("C_ecef_to_launch_ned"), py::arg("C_ecef_to_current_ned"),
      "Rotation matrix from launch NED to current local NED.");

  mgeo.def(
      "current_ned_to_launch_ned",
      [](const Eigen::Ref<const jihad::Matrix3> &C_launch,
         const Eigen::Ref<const jihad::Matrix3> &C_current) -> jihad::Matrix3 {
        return jihad::math::current_ned_to_launch_ned(
            jihad::Matrix3(C_launch), jihad::Matrix3(C_current));
      },
      py::arg("C_ecef_to_launch_ned"), py::arg("C_ecef_to_current_ned"),
      "Rotation matrix from current local NED to launch NED.");

  mgeo.def(
      "ned_to_ecef",
      [](const Eigen::Ref<const jihad::Vector3> &pos_ned,
         const Eigen::Ref<const jihad::Vector3> &origin_ecef,
         const Eigen::Ref<const jihad::Matrix3> &C_at_origin)
          -> jihad::Vector3 {
        return jihad::math::ned_to_ecef(jihad::Vector3(pos_ned),
                                        jihad::Vector3(origin_ecef),
                                        jihad::Matrix3(C_at_origin));
      },
      py::arg("pos_ned"), py::arg("origin_ecef"),
      py::arg("C_ecef_to_ned_at_origin"),
      "NED relative position -> ECEF given origin's ECEF and rotation.");

  // WGS-84 constants
  auto wgs84 = mgeo.def_submodule("wgs84", "WGS-84 constants.");
  wgs84.attr("A") = jihad::math::wgs84::A;
  wgs84.attr("B") = jihad::math::wgs84::B;
  wgs84.attr("F") = jihad::math::wgs84::F;
  wgs84.attr("E2") = jihad::math::wgs84::E2;
  wgs84.attr("MU") = jihad::math::wgs84::MU;
  wgs84.attr("J2") = jihad::math::wgs84::J2;
  wgs84.attr("J3") = jihad::math::wgs84::J3;
  wgs84.attr("J4") = jihad::math::wgs84::J4;
  wgs84.attr("OMEGA_E") = jihad::math::wgs84::OMEGA_E;
  wgs84.attr("EQUATORIAL_RADIUS") = jihad::math::wgs84::EQUATORIAL_RADIUS;

  // =======================================================================
  // GRAVITY submodule (m13_py.gravity)
  // =======================================================================
  auto mgrav =
      m.def_submodule("gravity", "Gravity models (NED forces / ECEF accel).");

  mgrav.def("gravity_constant", &jihad::math::gravity_constant, py::arg("mass"),
            "Force in NED for constant g = 9.80665 m/s^2.");

  mgrav.def("gravity_somigliana", &jihad::math::gravity_somigliana,
            py::arg("lat"), py::arg("alt"), py::arg("mass"),
            "Somigliana surface gravity force (NED).");

  mgrav.def(
      "gravity_j2",
      [](const Eigen::Ref<const jihad::Vector3> &pos_ecef,
         double mass) -> jihad::Vector3 {
        return jihad::math::gravity_j2(jihad::Vector3(pos_ecef), mass);
      },
      py::arg("pos_ecef"), py::arg("mass"),
      "J2 perturbation gravity force (NED) given ECEF position.");

  mgrav.def(
      "gravity_j2_j3_j4",
      [](const Eigen::Ref<const jihad::Vector3> &pos_ecef,
         double mass) -> jihad::Vector3 {
        return jihad::math::gravity_j2_j3_j4(jihad::Vector3(pos_ecef), mass);
      },
      py::arg("pos_ecef"), py::arg("mass"),
      "J2-J3-J4 zonal harmonics gravity force (NED) given ECEF position.");

  mgrav.def(
      "gravity_ecef",
      [](const Eigen::Ref<const jihad::Vector3> &pos_ecef,
         const std::string &model) -> jihad::Vector3 {
        return jihad::math::gravity_ecef(jihad::Vector3(pos_ecef),
                                         model.c_str());
      },
      py::arg("pos_ecef"), py::arg("model") = "j2",
      "Gravity acceleration in ECEF for chosen model: 'constant', 'j2', "
      "'j2_j3_j4'.");

  mgrav.def(
      "coriolis_acceleration",
      [](const Eigen::Ref<const jihad::Vector3> &vel_ecef) -> jihad::Vector3 {
        return jihad::math::coriolis_acceleration(jihad::Vector3(vel_ecef));
      },
      py::arg("vel_ecef"), "Coriolis acceleration in ECEF: a = -2 omega x v.");

  mgrav.def(
      "centrifugal_acceleration",
      [](const Eigen::Ref<const jihad::Vector3> &pos_ecef) -> jihad::Vector3 {
        return jihad::math::centrifugal_acceleration(jihad::Vector3(pos_ecef));
      },
      py::arg("pos_ecef"),
      "Centrifugal acceleration in ECEF: a = -omega x (omega x r).");

  // ======================================================================
  // DARE solver  (R3.3.1 — underlies LqrController)
  // ----------------------------------------------------------------------
  // @req SR-CTL-LQR-001, SR-CTL-LQR-002, SR-CTL-LQR-003
  // ======================================================================
  py::register_exception<jihad::math::DareInputError>(mmath, "DareInputError",
                                                      PyExc_ValueError);
  py::register_exception<jihad::math::DareConvergenceError>(
      mmath, "DareConvergenceError", PyExc_RuntimeError);

  py::class_<jihad::math::DareOptions>(mmath, "DareOptions")
      .def(py::init<>())
      .def_readwrite("max_iterations",
                     &jihad::math::DareOptions::max_iterations)
      .def_readwrite("tolerance", &jihad::math::DareOptions::tolerance)
      .def_readwrite("regulariser_eps",
                     &jihad::math::DareOptions::regulariser_eps)
      .def_readwrite("max_condition_number",
                     &jihad::math::DareOptions::max_condition_number)
      .def_readwrite("psd_tolerance",
                     &jihad::math::DareOptions::psd_tolerance)
      .def_readwrite("rank_tolerance",
                     &jihad::math::DareOptions::rank_tolerance)
      .def_readwrite("unit_circle_tolerance",
                     &jihad::math::DareOptions::unit_circle_tolerance)
      .def_readwrite("stability_margin",
                     &jihad::math::DareOptions::stability_margin)
      .def_readwrite(
          "equation_residual_tolerance",
          &jihad::math::DareOptions::equation_residual_tolerance);

  py::class_<jihad::math::DareResult>(mmath, "DareResult")
      .def_readonly("P", &jihad::math::DareResult::P)
      .def_readonly("K", &jihad::math::DareResult::K)
      .def_readonly("iterations", &jihad::math::DareResult::iterations)
      .def_readonly("residual_norm", &jihad::math::DareResult::residual_norm)
      .def_readonly("converged", &jihad::math::DareResult::converged);

  mmath.def(
      "solve_dare",
      [](const Eigen::Ref<const Eigen::MatrixXd> &A,
         const Eigen::Ref<const Eigen::MatrixXd> &B,
         const Eigen::Ref<const Eigen::MatrixXd> &Q,
         const Eigen::Ref<const Eigen::MatrixXd> &R,
         const jihad::math::DareOptions &opts) {
        return jihad::math::solve_dare(Eigen::MatrixXd(A), Eigen::MatrixXd(B),
                                       Eigen::MatrixXd(Q), Eigen::MatrixXd(R),
                                       opts);
      },
      py::arg("A"), py::arg("B"), py::arg("Q"), py::arg("R"),
      py::arg("options") = jihad::math::DareOptions{},
      "Solve the discrete-time algebraic Riccati equation by fixed-point\n"
      "iteration. Returns DareResult with the symmetric PSD solution P\n"
      "and the optimal feedback gain K = (R+B^T P B)^{-1} B^T P A.\n"
      "Raises DareInputError on bad shapes / definiteness, and\n"
      "DareConvergenceError on non-stabilisable pairs.");

  // ======================================================================
  // Box-constrained QP solver (R3.3.2 — ADMM splitting)
  // ----------------------------------------------------------------------
  // @req SR-MAT-QP-001, SR-MAT-QP-002, SR-MAT-QP-003
  // ======================================================================
  py::register_exception<jihad::math::BoxQpInputError>(mmath, "BoxQpInputError",
                                                       PyExc_ValueError);

  py::class_<jihad::math::BoxQpOptions>(mmath, "BoxQpOptions")
      .def(py::init<>())
      .def_readwrite("rho", &jihad::math::BoxQpOptions::rho)
      .def_readwrite("eps_pri", &jihad::math::BoxQpOptions::eps_pri)
      .def_readwrite("eps_dual", &jihad::math::BoxQpOptions::eps_dual)
      .def_readwrite("max_iters", &jihad::math::BoxQpOptions::max_iters)
      .def_readwrite("tiny_p_norm", &jihad::math::BoxQpOptions::tiny_p_norm);

  py::class_<jihad::math::BoxQpResult>(mmath, "BoxQpResult")
      .def_readonly("x", &jihad::math::BoxQpResult::x)
      .def_readonly("z", &jihad::math::BoxQpResult::z)
      .def_readonly("y", &jihad::math::BoxQpResult::y)
      .def_readonly("iterations", &jihad::math::BoxQpResult::iterations)
      .def_readonly("converged", &jihad::math::BoxQpResult::converged)
      .def_readonly("primal_residual",
                    &jihad::math::BoxQpResult::primal_residual)
      .def_readonly("dual_residual", &jihad::math::BoxQpResult::dual_residual);

  mmath.def(
      "solve_box_qp",
      [](const Eigen::Ref<const Eigen::MatrixXd> &P,
         const Eigen::Ref<const Eigen::VectorXd> &q,
         const Eigen::Ref<const Eigen::VectorXd> &lb,
         const Eigen::Ref<const Eigen::VectorXd> &ub, py::object x_warm_obj,
         const jihad::math::BoxQpOptions &opts) {
        Eigen::VectorXd x_warm;
        if (!x_warm_obj.is_none()) {
          x_warm = x_warm_obj.cast<Eigen::VectorXd>();
        }
        return jihad::math::solve_box_qp(Eigen::MatrixXd(P), Eigen::VectorXd(q),
                                         Eigen::VectorXd(lb),
                                         Eigen::VectorXd(ub), x_warm, opts);
      },
      py::arg("P"), py::arg("q"), py::arg("lb"), py::arg("ub"),
      py::arg("x_warm") = py::none(),
      py::arg("options") = jihad::math::BoxQpOptions{},
      "Solve  min ½ xᵀ P x + qᵀ x  s.t.  lb ≤ x ≤ ub  via ADMM.\n"
      "Returns BoxQpResult with ``converged`` false on max_iters.");

  // ======================================================================
  // Atmosphere submodule
  // ======================================================================
  auto matm = m.def_submodule("atmosphere", "Table-based atmosphere model.");

  py::class_<jihad::dynamics::AtmosphereProperties>(matm,
                                                    "AtmosphereProperties")
      .def_readonly("temperature",
                    &jihad::dynamics::AtmosphereProperties::temperature)
      .def_readonly("pressure",
                    &jihad::dynamics::AtmosphereProperties::pressure)
      .def_readonly("density", &jihad::dynamics::AtmosphereProperties::density)
      .def_readonly("speed_of_sound",
                    &jihad::dynamics::AtmosphereProperties::speed_of_sound)
      .def_readonly("wind_ned",
                    &jihad::dynamics::AtmosphereProperties::wind_ned)
      .def_readonly("dynamic_viscosity",
                    &jihad::dynamics::AtmosphereProperties::dynamic_viscosity)
      .def_readonly("gravity", &jihad::dynamics::AtmosphereProperties::gravity)
      .def_readonly("molecular_weight",
                    &jihad::dynamics::AtmosphereProperties::molecular_weight)
      .def_readonly(
          "geopotential_altitude",
          &jihad::dynamics::AtmosphereProperties::geopotential_altitude)
      .def("to_dict", [](const jihad::dynamics::AtmosphereProperties &p) {
        py::dict d;
        d["temperature"] = p.temperature;
        d["pressure"] = p.pressure;
        d["density"] = p.density;
        d["speed_of_sound"] = p.speed_of_sound;
        d["wind_ned"] = p.wind_ned;
        d["dynamic_viscosity"] = p.dynamic_viscosity;
        d["gravity"] = p.gravity;
        d["molecular_weight"] = p.molecular_weight;
        d["geopotential_altitude"] = p.geopotential_altitude;
        return d;
      });

  py::class_<jihad::dynamics::AtmosphereModel,
             std::shared_ptr<jihad::dynamics::AtmosphereModel>>(
      matm, "AtmosphereModel")
      .def(py::init([](const std::vector<double> &altitude_m,
                       const std::vector<double> &pressure_Pa,
                       const std::vector<double> &temperature_K,
                       const std::vector<double> &density_kg_m3,
                       const std::vector<double> &speed_of_sound_m_s,
                       std::optional<std::vector<double>> wind_north_m_s,
                       std::optional<std::vector<double>> wind_east_m_s,
                       std::optional<std::vector<double>> wind_down_m_s,
                       double latitude_rad, bool wind_override_enabled,
                       bool wind_table_enabled, double wind_override_speed,
                       double wind_override_direction,
                       double density_offset_frac, bool legacy_layered_enabled,
                       const std::vector<double> &legacy_hb_m,
                       const std::vector<double> &legacy_tb_K,
                       const std::vector<double> &legacy_pb_Pa,
                       const std::vector<double> &legacy_mw_coeffs,
                       double legacy_equatorial_radius_m,
                       double legacy_polar_radius_m,
                       double legacy_max_altitude_m) {
             jihad::dynamics::AtmosphereTable t;
             t.altitude_m = altitude_m;
             t.pressure_Pa = pressure_Pa;
             t.temperature_K = temperature_K;
             t.density_kg_m3 = density_kg_m3;
             t.speed_of_sound_m_s = speed_of_sound_m_s;
             if (wind_north_m_s && wind_east_m_s && wind_down_m_s) {
               t.wind_north_m_s = *wind_north_m_s;
               t.wind_east_m_s = *wind_east_m_s;
               t.wind_down_m_s = *wind_down_m_s;
               t.has_wind = true;
             }
             t.legacy_layered_enabled = legacy_layered_enabled;
             if (legacy_layered_enabled) {
               if (legacy_mw_coeffs.size() != 5U) {
                 throw std::invalid_argument(
                     "AtmosphereModel: legacy molecular-weight "
                     "coefficients must contain exactly 5 values.");
               }
               t.legacy_geopotential_base_altitude_m = legacy_hb_m;
               t.legacy_base_temperature_K = legacy_tb_K;
               t.legacy_base_pressure_Pa = legacy_pb_Pa;
               for (std::size_t i = 0; i < 5U; ++i) {
                 t.legacy_molecular_weight_coeffs[i] = legacy_mw_coeffs[i];
               }
               t.legacy_earth_equatorial_radius_m = legacy_equatorial_radius_m;
               t.legacy_earth_polar_radius_m = legacy_polar_radius_m;
               t.legacy_max_geometric_altitude_m = legacy_max_altitude_m;
             }
             jihad::dynamics::AtmosphereConfig cfg;
             cfg.latitude_rad = latitude_rad;
             cfg.wind_override_enabled = wind_override_enabled;
             cfg.wind_table_enabled = wind_table_enabled;
             cfg.wind_override_speed = wind_override_speed;
             cfg.wind_override_direction = wind_override_direction;
             // J-ENV-MSIS (Tier-2 MC): global density bias. 0.0 default keeps
             // every existing Python caller bit-exact (Rule #20).
             cfg.density_offset_frac = density_offset_frac;
             return jihad::dynamics::AtmosphereModel(std::move(t), cfg);
           }),
           py::arg("altitude_m"), py::arg("pressure_Pa"),
           py::arg("temperature_K"), py::arg("density_kg_m3"),
           py::arg("speed_of_sound_m_s"),
           py::arg("wind_north_m_s") = py::none(),
           py::arg("wind_east_m_s") = py::none(),
           py::arg("wind_down_m_s") = py::none(), py::arg("latitude_rad") = 0.0,
           py::arg("wind_override_enabled") = false,
           py::arg("wind_table_enabled") = false,
           py::arg("wind_override_speed") = 0.0,
           py::arg("wind_override_direction") = 0.0,
           py::arg("density_offset_frac") = 0.0,
           py::arg("legacy_layered_enabled") = false,
           py::arg("legacy_geopotential_base_altitude_m") =
               std::vector<double>{},
           py::arg("legacy_base_temperature_K") = std::vector<double>{},
           py::arg("legacy_base_pressure_Pa") = std::vector<double>{},
           py::arg("legacy_molecular_weight_coeffs") = std::vector<double>{},
           py::arg("legacy_earth_equatorial_radius_m") = 6378178.0,
           py::arg("legacy_earth_polar_radius_m") = 6356798.0,
           py::arg("legacy_max_geometric_altitude_m") = 116000.0)
      .def_property_readonly("min_altitude",
                             &jihad::dynamics::AtmosphereModel::min_altitude)
      .def_property_readonly("max_altitude",
                             &jihad::dynamics::AtmosphereModel::max_altitude)
      .def_property_readonly("has_wind_data",
                             &jihad::dynamics::AtmosphereModel::has_wind_data)
      .def_property_readonly(
          "uses_legacy_layered_evaluator",
          &jihad::dynamics::AtmosphereModel::uses_legacy_layered_evaluator)
      .def_property_readonly("latitude_rad",
                             &jihad::dynamics::AtmosphereModel::latitude_rad)
      .def_property_readonly("g0_lat",
                             &jihad::dynamics::AtmosphereModel::g0_lat)
      .def("get_properties", &jihad::dynamics::AtmosphereModel::get_properties,
           py::arg("altitude"));

  matm.def("compute_dynamic_viscosity",
           &jihad::dynamics::AtmosphereModel::compute_dynamic_viscosity,
           py::arg("temperature_K"));
  matm.def("gravity_at", &jihad::dynamics::AtmosphereModel::gravity_at,
           py::arg("latitude_rad"), py::arg("altitude_m"));
  matm.def("linear_interp", &jihad::dynamics::AtmosphereModel::linear_interp,
           py::arg("xs"), py::arg("ys"), py::arg("x"));

  // ======================================================================
  // Propulsion submodule
  // ======================================================================
  auto mprop =
      m.def_submodule("propulsion", "Solid/liquid motor propulsion model.");

  py::enum_<jihad::dynamics::MotorOnMode>(mprop, "MotorOnMode")
      .value("Time", jihad::dynamics::MotorOnMode::Time)
      .value("Thrust", jihad::dynamics::MotorOnMode::Thrust);

  py::class_<jihad::dynamics::ThrustResult>(mprop, "ThrustResult")
      .def_readonly("thrust", &jihad::dynamics::ThrustResult::thrust)
      .def_readonly("thrust_base", &jihad::dynamics::ThrustResult::thrust_base)
      .def_readonly("thrust_pressure_gain",
                    &jihad::dynamics::ThrustResult::thrust_pressure_gain)
      .def_readonly("mass_flow", &jihad::dynamics::ThrustResult::mass_flow)
      .def_readonly("specific_impulse",
                    &jihad::dynamics::ThrustResult::specific_impulse)
      .def_readonly("motor_on", &jihad::dynamics::ThrustResult::motor_on)
      .def("to_dict", [](const jihad::dynamics::ThrustResult &r) {
        py::dict d;
        d["thrust"] = r.thrust;
        d["thrust_base"] = r.thrust_base;
        d["thrust_pressure_gain"] = r.thrust_pressure_gain;
        d["mass_flow"] = r.mass_flow;
        d["specific_impulse"] = r.specific_impulse;
        d["motor_on"] = r.motor_on;
        return d;
      });

  // J-PROP.A.1 — unified propulsion source interface + per-call inputs.
  py::class_<jihad::dynamics::PropulsionInputs>(mprop, "PropulsionInputs")
      .def(py::init<>())
      .def_readwrite("t_s", &jihad::dynamics::PropulsionInputs::t_s)
      .def_readwrite("dt_s", &jihad::dynamics::PropulsionInputs::dt_s)
      .def_readwrite("throttle_0_1",
                     &jihad::dynamics::PropulsionInputs::throttle_0_1)
      .def_readwrite("ambient_pressure_Pa",
                     &jihad::dynamics::PropulsionInputs::ambient_pressure_Pa)
      .def_readwrite("ambient_temperature_K",
                     &jihad::dynamics::PropulsionInputs::ambient_temperature_K)
      .def_readwrite("density_kg_m3",
                     &jihad::dynamics::PropulsionInputs::density_kg_m3)
      .def_readwrite("mach", &jihad::dynamics::PropulsionInputs::mach)
      .def_readwrite("altitude_m",
                     &jihad::dynamics::PropulsionInputs::altitude_m);

  py::class_<jihad::dynamics::IPropulsionSource,
             std::shared_ptr<jihad::dynamics::IPropulsionSource>>(
      mprop, "IPropulsionSource")
      .def("evaluate", &jihad::dynamics::IPropulsionSource::evaluate,
           py::arg("inputs"))
      .def("advance", &jihad::dynamics::IPropulsionSource::advance,
           py::arg("inputs"))
      .def_property_readonly(
          "is_air_breathing",
          &jihad::dynamics::IPropulsionSource::is_air_breathing)
      .def_property_readonly(
          "propulsion_kind",
          &jihad::dynamics::IPropulsionSource::propulsion_kind);

  py::class_<jihad::dynamics::PropulsionModel,
             jihad::dynamics::IPropulsionSource,
             std::shared_ptr<jihad::dynamics::PropulsionModel>>(
      mprop, "PropulsionModel")
      .def(py::init([](const std::vector<double> &time_data,
                       const std::vector<double> &thrust_data,
                       std::optional<std::vector<double>> mass_flow_data,
                       bool unpowered, double stage_start_time,
                       double burn_time_scale, double thrust_scale,
                       bool scale_mass_flow_with_thrust, double propellant_mass,
                       double nozzle_exit_area, double reference_pressure,
                       std::optional<bool> altitude_correction_enabled,
                       jihad::dynamics::MotorOnMode motor_on_mode,
                       double motor_on_thrust_threshold,
                       double calibration_thrust_threshold,
                       double isp_multiplier, double burn_duration_multiplier) {
             jihad::dynamics::PropulsionConfig cfg;
             cfg.unpowered = unpowered;
             cfg.stage_start_time = stage_start_time;
             cfg.burn_time_scale = burn_time_scale;
             cfg.thrust_scale = thrust_scale;
             cfg.scale_mass_flow_with_thrust = scale_mass_flow_with_thrust;
             cfg.propellant_mass = propellant_mass;
             cfg.nozzle_exit_area = nozzle_exit_area;
             cfg.reference_pressure = reference_pressure;
             cfg.altitude_correction_enabled = altitude_correction_enabled;
             cfg.motor_on_mode = motor_on_mode;
             cfg.motor_on_thrust_threshold = motor_on_thrust_threshold;
             cfg.calibration_thrust_threshold = calibration_thrust_threshold;
             cfg.isp_multiplier = isp_multiplier;
             cfg.burn_duration_multiplier = burn_duration_multiplier;
             return jihad::dynamics::PropulsionModel(
                 time_data, thrust_data, mass_flow_data, std::move(cfg));
           }),
           py::arg("time_data"), py::arg("thrust_data"),
           py::arg("mass_flow_data") = py::none(), py::arg("unpowered") = false,
           py::arg("stage_start_time") = 0.0, py::arg("burn_time_scale") = 1.0,
           py::arg("thrust_scale") = 1.0,
           py::arg("scale_mass_flow_with_thrust") = true,
           py::arg("propellant_mass") = 238.0,
           py::arg("nozzle_exit_area") = 0.0,
           py::arg("reference_pressure") = 101325.0,
           py::arg("altitude_correction_enabled") = py::none(),
           py::arg("motor_on_mode") = jihad::dynamics::MotorOnMode::Time,
           py::arg("motor_on_thrust_threshold") = -1.0,
           py::arg("calibration_thrust_threshold") = 100.0,
           // J-MC.PROPULSION.1 — Phase 17 N full Monte Carlo dispersions.
           py::arg("isp_multiplier") = 1.0,
           py::arg("burn_duration_multiplier") = 1.0)
      .def("get_thrust", &jihad::dynamics::PropulsionModel::get_thrust,
           py::arg("t"), py::arg("ambient_pressure") = py::none())
      .def("propellant_mass_remaining",
           &jihad::dynamics::PropulsionModel::propellant_mass_remaining,
           py::arg("t"))
      .def_property_readonly("total_impulse",
                             &jihad::dynamics::PropulsionModel::total_impulse)
      .def_property_readonly("burn_time",
                             &jihad::dynamics::PropulsionModel::burn_time)
      .def_property_readonly("depletion_time",
                             &jihad::dynamics::PropulsionModel::depletion_time)
      .def_property_readonly("average_thrust",
                             &jihad::dynamics::PropulsionModel::average_thrust)
      .def_property_readonly("mass_flow_rate",
                             &jihad::dynamics::PropulsionModel::mass_flow_rate)
      .def_property_readonly(
          "scaled_total_impulse",
          &jihad::dynamics::PropulsionModel::scaled_total_impulse)
      .def_property_readonly(
          "scaled_average_thrust",
          &jihad::dynamics::PropulsionModel::scaled_average_thrust)
      .def_property_readonly(
          "scaled_mass_flow_rate",
          &jihad::dynamics::PropulsionModel::scaled_mass_flow_rate)
      .def_property_readonly("unpowered",
                             &jihad::dynamics::PropulsionModel::unpowered)
      .def_property_readonly(
          "altitude_correction_enabled",
          &jihad::dynamics::PropulsionModel::altitude_correction_enabled)
      .def_property_readonly(
          "effective_thrust_threshold",
          &jihad::dynamics::PropulsionModel::effective_thrust_threshold)
      .def_property_readonly("has_mass_flow",
                             &jihad::dynamics::PropulsionModel::has_mass_flow)
      .def_property_readonly("time_data",
                             &jihad::dynamics::PropulsionModel::time_data)
      .def_property_readonly("thrust_data",
                             &jihad::dynamics::PropulsionModel::thrust_data)
      .def_property_readonly("mass_flow_data",
                             &jihad::dynamics::PropulsionModel::mass_flow_data)
      .def("set_thrust_scale",
           &jihad::dynamics::PropulsionModel::set_thrust_scale,
           py::arg("scale"))
      .def("set_stage_start_time",
           &jihad::dynamics::PropulsionModel::set_stage_start_time,
           py::arg("t"));

  mprop.def("trapezoidal_integral",
            &jihad::dynamics::PropulsionModel::trapezoidal_integral,
            py::arg("time"), py::arg("values"));
  mprop.def("find_burn_time", &jihad::dynamics::PropulsionModel::find_burn_time,
            py::arg("time"), py::arg("thrust"));
  mprop.def("linear_interp", &jihad::dynamics::PropulsionModel::linear_interp,
            py::arg("xs"), py::arg("ys"), py::arg("x"),
            py::arg("fill_below") = 0.0, py::arg("fill_above") = 0.0);

  // J-PROP.A.3 — Air-breathing deck engine (turbofan / turbojet), live +
  // throttleable via IPropulsionSource. Feeds the air-breathing cruise path.
  py::enum_<jihad::dynamics::AirBreathingKind>(mprop, "AirBreathingKind")
      .value("Turbofan", jihad::dynamics::AirBreathingKind::Turbofan)
      .value("Turbojet", jihad::dynamics::AirBreathingKind::Turbojet);

  py::class_<jihad::dynamics::AirBreathingDeckSpec>(mprop,
                                                    "AirBreathingDeckSpec")
      .def(py::init<>())
      .def_readwrite("kind", &jihad::dynamics::AirBreathingDeckSpec::kind)
      .def_readwrite("max_thrust_n",
                     &jihad::dynamics::AirBreathingDeckSpec::max_thrust_n)
      .def_readwrite("idle_throttle",
                     &jihad::dynamics::AirBreathingDeckSpec::idle_throttle)
      .def_readwrite("tsfc_kg_per_n_s",
                     &jihad::dynamics::AirBreathingDeckSpec::tsfc_kg_per_n_s)
      .def_readwrite("fuel_mass_kg",
                     &jihad::dynamics::AirBreathingDeckSpec::fuel_mass_kg)
      .def_readwrite("ref_density_kg_m3",
                     &jihad::dynamics::AirBreathingDeckSpec::ref_density_kg_m3)
      .def_readwrite("lapse_exponent",
                     &jihad::dynamics::AirBreathingDeckSpec::lapse_exponent)
      .def_readwrite("ram_coeff_per_mach",
                     &jihad::dynamics::AirBreathingDeckSpec::ram_coeff_per_mach)
      .def_readwrite("ram_max",
                     &jihad::dynamics::AirBreathingDeckSpec::ram_max);

  mprop.def("turbofan_deck_spec", &jihad::dynamics::turbofan_deck_spec,
            py::arg("max_thrust_n"), py::arg("fuel_mass_kg"));
  mprop.def("turbojet_deck_spec", &jihad::dynamics::turbojet_deck_spec,
            py::arg("max_thrust_n"), py::arg("fuel_mass_kg"));

  py::class_<jihad::dynamics::AirBreathingDeckEngine,
             jihad::dynamics::IPropulsionSource,
             std::shared_ptr<jihad::dynamics::AirBreathingDeckEngine>>(
      mprop, "AirBreathingDeckEngine")
      .def(py::init<jihad::dynamics::AirBreathingDeckSpec>(), py::arg("spec"))
      .def_property_readonly(
          "fuel_remaining_kg",
          &jihad::dynamics::AirBreathingDeckEngine::fuel_remaining_kg)
      .def("reset", &jihad::dynamics::AirBreathingDeckEngine::reset);

  // J-PROP.A.4 — physics ramjet/scramjet IPropulsionSource adapters (live).
  mprop.def("reference_meteor_ramjet_spec",
            &jihad::dynamics::reference_meteor_ramjet_spec,
            py::arg("fuel_mass_kg"), py::arg("capture_area_m2"));
  mprop.def("reference_x43_scramjet_spec",
            &jihad::dynamics::reference_x43_scramjet_spec,
            py::arg("fuel_mass_kg"), py::arg("capture_area_m2"));

  py::class_<jihad::dynamics::RamjetEngineSource,
             jihad::dynamics::IPropulsionSource,
             std::shared_ptr<jihad::dynamics::RamjetEngineSource>>(
      mprop, "RamjetEngineSource")
      .def(py::init<jihad::dynamics::RamjetEngineSpec>(), py::arg("spec"))
      .def_property_readonly(
          "fuel_remaining_kg",
          &jihad::dynamics::RamjetEngineSource::fuel_remaining_kg)
      .def("reset", &jihad::dynamics::RamjetEngineSource::reset);

  py::class_<jihad::dynamics::ScramjetEngineSource,
             jihad::dynamics::IPropulsionSource,
             std::shared_ptr<jihad::dynamics::ScramjetEngineSource>>(
      mprop, "ScramjetEngineSource")
      .def(py::init<jihad::dynamics::ScramjetEngineSpec>(), py::arg("spec"))
      .def_property_readonly(
          "fuel_remaining_kg",
          &jihad::dynamics::ScramjetEngineSource::fuel_remaining_kg)
      .def("reset", &jihad::dynamics::ScramjetEngineSource::reset);

  // ======================================================================
  // Actuator submodule
  // ======================================================================
  auto mact = m.def_submodule("actuator", "Servo / TVC actuator dynamics.");

  py::class_<jihad::dynamics::ActuatorModel,
             std::shared_ptr<jihad::dynamics::ActuatorModel>>(mact,
                                                              "ActuatorModel")
      .def(py::init([](double tau_servo, std::vector<double> tau_servo_per_fin,
                       int n_actuators, double delta_max, double delta_min,
                       double rate_max, double encoder_resolution_rad,
                       std::vector<double> delta_trim,
                       std::vector<double> delta_scale,
                       bool ideal_dynamics) {
             jihad::dynamics::ActuatorConfig cfg;
             cfg.tau_servo = tau_servo;
             cfg.tau_servo_per_fin = std::move(tau_servo_per_fin);
             cfg.n_actuators = n_actuators;
             cfg.delta_max = delta_max;
             cfg.delta_min = delta_min;
             cfg.rate_max = rate_max;
             cfg.encoder_resolution_rad = encoder_resolution_rad;
             cfg.delta_trim = std::move(delta_trim);
             cfg.delta_scale = std::move(delta_scale);
             cfg.ideal_dynamics = ideal_dynamics;
             return jihad::dynamics::ActuatorModel(std::move(cfg));
           }),
           py::arg("tau_servo") = 0.025,
           py::arg("tau_servo_per_fin") = std::vector<double>{},
           py::arg("n_actuators") = 4,
           py::arg("delta_max") = 15.0 * 0.017453292519943295,
           py::arg("delta_min") = -15.0 * 0.017453292519943295,
           py::arg("rate_max") = 300.0 * 0.017453292519943295,
           py::arg("encoder_resolution_rad") = 0.0,
           py::arg("delta_trim") = std::vector<double>{},
           py::arg("delta_scale") = std::vector<double>{},
           py::arg("ideal_dynamics") = false)
      .def("update", &jihad::dynamics::ActuatorModel::update,
           py::arg("delta_cmd"), py::arg("dt"))
      .def("get_feedback", &jihad::dynamics::ActuatorModel::get_feedback)
      .def_property_readonly("delta_current",
                             &jihad::dynamics::ActuatorModel::delta_current)
      .def_property_readonly("rate_limited",
                             &jihad::dynamics::ActuatorModel::rate_limited)
      .def_property_readonly(
          "deflection_limited",
          &jihad::dynamics::ActuatorModel::deflection_limited)
      .def_property_readonly("n_actuators",
                             &jihad::dynamics::ActuatorModel::n_actuators)
      .def_property_readonly("delta_max",
                             &jihad::dynamics::ActuatorModel::delta_max)
      .def_property_readonly("delta_min",
                             &jihad::dynamics::ActuatorModel::delta_min)
      .def_property_readonly("rate_max",
                             &jihad::dynamics::ActuatorModel::rate_max)
      .def_property_readonly(
          "encoder_resolution_rad",
          &jihad::dynamics::ActuatorModel::encoder_resolution_rad)
      .def_property_readonly("ideal_dynamics",
                             &jihad::dynamics::ActuatorModel::ideal_dynamics)
      .def_property_readonly("has_per_fin_tau",
                             &jihad::dynamics::ActuatorModel::has_per_fin_tau)
      .def_property_readonly("tau_servo_per_fin",
                             &jihad::dynamics::ActuatorModel::tau_servo_per_fin)
      .def_property_readonly("tau_servo_scalar",
                             &jihad::dynamics::ActuatorModel::tau_servo_scalar)
      // R4.4.3 — Disturbance playground: fin jam.
      // @req SR-PHYS-DIST-003
      .def("jam_fin", &jihad::dynamics::ActuatorModel::jam_fin, py::arg("idx"),
           py::arg("angle_rad"),
           "Force fin ``idx`` to ``angle_rad`` (clamped to deflection "
           "limits) regardless of commands until release_fin().")
      .def("release_fin", &jihad::dynamics::ActuatorModel::release_fin,
           py::arg("idx"),
           "Clear the jam on fin ``idx`` so it tracks commands again.")
      .def("is_jammed", &jihad::dynamics::ActuatorModel::is_jammed,
           py::arg("idx"))
      .def("jam_angle", &jihad::dynamics::ActuatorModel::jam_angle,
           py::arg("idx"))
      .def_property_readonly("fin_jammed_mask",
                             &jihad::dynamics::ActuatorModel::fin_jammed_mask)
      .def_property_readonly("fin_jam_angles",
                             &jihad::dynamics::ActuatorModel::fin_jam_angles)
      // J-FAULT.2.1C — per-fin rate cap override (B.3 servo_rate_limited
      // injector calls these). Exposed to Python so tests can verify
      // the wire from Pydantic → C++ ActuatorFaultConfig →
      // Simulator.set_actuator_fault_config → manager.step → here.
      // @req SR-FAULT-INJECTOR-ACTUATOR-001
      .def("set_fin_rate_max",
           &jihad::dynamics::ActuatorModel::set_fin_rate_max, py::arg("idx"),
           py::arg("rate_max_rad_s"),
           "Override the per-fin rate ceiling (rad/s) for fin ``idx``. "
           "When set, update() uses this value instead of the shared "
           "nominal rate_max for that fin. clear_fin_rate_max() reverts.")
      .def("clear_fin_rate_max",
           &jihad::dynamics::ActuatorModel::clear_fin_rate_max, py::arg("idx"),
           "Clear the per-fin rate cap override on fin ``idx``.")
      .def("effective_fin_rate_max",
           &jihad::dynamics::ActuatorModel::effective_fin_rate_max,
           py::arg("idx"),
           "Effective per-tick rate ceiling for fin ``idx`` (rad/s): "
           "the override when set, else the shared nominal rate_max.");

  py::class_<jihad::dynamics::ActuatorWithBacklash>(mact,
                                                    "ActuatorWithBacklash")
      .def(py::init([](double tau_servo, std::vector<double> tau_servo_per_fin,
                       int n_actuators, double delta_max, double delta_min,
                       double rate_max, double encoder_resolution_rad,
                       std::vector<double> delta_trim,
                       std::vector<double> delta_scale,
                       std::vector<double> backlash, bool backlash_in_degrees) {
             jihad::dynamics::BacklashConfig cfg;
             cfg.tau_servo = tau_servo;
             cfg.tau_servo_per_fin = std::move(tau_servo_per_fin);
             cfg.n_actuators = n_actuators;
             cfg.delta_max = delta_max;
             cfg.delta_min = delta_min;
             cfg.rate_max = rate_max;
             cfg.encoder_resolution_rad = encoder_resolution_rad;
             cfg.delta_trim = std::move(delta_trim);
             cfg.delta_scale = std::move(delta_scale);
             cfg.backlash = std::move(backlash);
             cfg.backlash_in_degrees = backlash_in_degrees;
             return jihad::dynamics::ActuatorWithBacklash(std::move(cfg));
           }),
           py::arg("tau_servo") = 0.025,
           py::arg("tau_servo_per_fin") = std::vector<double>{},
           py::arg("n_actuators") = 4,
           py::arg("delta_max") = 15.0 * 0.017453292519943295,
           py::arg("delta_min") = -15.0 * 0.017453292519943295,
           py::arg("rate_max") = 300.0 * 0.017453292519943295,
           py::arg("encoder_resolution_rad") = 0.0,
           py::arg("delta_trim") = std::vector<double>{},
           py::arg("delta_scale") = std::vector<double>{},
           py::arg("backlash") = std::vector<double>{},
           py::arg("backlash_in_degrees") = false)
      .def("update", &jihad::dynamics::ActuatorWithBacklash::update,
           py::arg("delta_cmd"), py::arg("dt"))
      .def("get_feedback", &jihad::dynamics::ActuatorWithBacklash::get_feedback)
      .def_property_readonly(
          "delta_current",
          &jihad::dynamics::ActuatorWithBacklash::delta_current)
      .def_property_readonly(
          "rate_limited", &jihad::dynamics::ActuatorWithBacklash::rate_limited)
      .def_property_readonly(
          "deflection_limited",
          &jihad::dynamics::ActuatorWithBacklash::deflection_limited)
      .def_property_readonly("backlash",
                             &jihad::dynamics::ActuatorWithBacklash::backlash)
      .def_property_readonly("play_state",
                             &jihad::dynamics::ActuatorWithBacklash::play_state)
      .def_property_readonly(
          "motor_position",
          &jihad::dynamics::ActuatorWithBacklash::motor_position);

  py::class_<jihad::dynamics::SecondOrderActuatorModel,
             jihad::dynamics::ActuatorModel,
             std::shared_ptr<jihad::dynamics::SecondOrderActuatorModel>>(
      mact, "SecondOrderActuatorModel")
      .def(
          py::init([](double wn, double zeta_wn, double tau_servo_nominal,
                      std::vector<double> tau_servo_per_fin, int n_actuators,
                      double delta_max, double delta_min, double rate_max,
                      double encoder_resolution_rad, int delay_steps,
                      int delay_buffer_size, std::vector<double> delta_trim,
                      std::vector<double> delta_scale, int terminal_delay_steps,
                      bool limit_position_derivative_only,
                      bool hard_stop_enabled, int integration_mode) {
            jihad::dynamics::SecondOrderActuatorConfig cfg;
            cfg.wn = wn;
            cfg.zeta_wn = zeta_wn;
            cfg.tau_servo_nominal = tau_servo_nominal;
            cfg.tau_servo_per_fin = std::move(tau_servo_per_fin);
            cfg.n_actuators = n_actuators;
            cfg.delta_max = delta_max;
            cfg.delta_min = delta_min;
            cfg.rate_max = rate_max;
            cfg.encoder_resolution_rad = encoder_resolution_rad;
            cfg.delay_steps = delay_steps;
            cfg.terminal_delay_steps = terminal_delay_steps;
            cfg.delay_buffer_size = delay_buffer_size;
            cfg.limit_position_derivative_only = limit_position_derivative_only;
            cfg.hard_stop_enabled = hard_stop_enabled;
            cfg.integration_mode =
                static_cast<jihad::dynamics::SecondOrderIntegrationMode>(
                    integration_mode);
            cfg.delta_trim = std::move(delta_trim);
            cfg.delta_scale = std::move(delta_scale);
            return std::make_shared<jihad::dynamics::SecondOrderActuatorModel>(
                std::move(cfg));
          }),
          py::arg("wn"), py::arg("zeta_wn"), py::arg("tau_servo_nominal") = 0.0,
          py::arg("tau_servo_per_fin") = std::vector<double>{},
          py::arg("n_actuators") = 4, py::arg("delta_max"),
          py::arg("delta_min"), py::arg("rate_max"),
          py::arg("encoder_resolution_rad") = 0.0, py::arg("delay_steps") = 0,
          py::arg("delay_buffer_size") = 1,
          py::arg("delta_trim") = std::vector<double>{},
          py::arg("delta_scale") = std::vector<double>{},
          py::arg("terminal_delay_steps") = -1,
          py::arg("limit_position_derivative_only") = false,
          py::arg("hard_stop_enabled") = true, py::arg("integration_mode") = 0)
      .def("update", &jihad::dynamics::SecondOrderActuatorModel::update,
           py::arg("delta_cmd"), py::arg("dt"))
      .def("get_feedback",
           &jihad::dynamics::SecondOrderActuatorModel::get_feedback)
      .def_property_readonly(
          "delta_current",
          &jihad::dynamics::SecondOrderActuatorModel::delta_current)
      .def_property_readonly(
          "velocity", &jihad::dynamics::SecondOrderActuatorModel::velocity)
      .def_property_readonly(
          "rate_limited",
          &jihad::dynamics::SecondOrderActuatorModel::rate_limited)
      .def_property_readonly(
          "deflection_limited",
          &jihad::dynamics::SecondOrderActuatorModel::deflection_limited)
      .def_property_readonly(
          "wn_per_fin", &jihad::dynamics::SecondOrderActuatorModel::wn_per_fin)
      .def_property_readonly(
          "zeta_wn_per_fin",
          &jihad::dynamics::SecondOrderActuatorModel::zeta_wn_per_fin)
      .def_property_readonly(
          "tau_servo", &jihad::dynamics::SecondOrderActuatorModel::tau_servo)
      .def_property_readonly(
          "n_actuators",
          &jihad::dynamics::SecondOrderActuatorModel::n_actuators)
      .def_property_readonly(
          "delay_steps",
          &jihad::dynamics::SecondOrderActuatorModel::delay_steps)
      .def_property_readonly(
          "terminal_delay_steps",
          &jihad::dynamics::SecondOrderActuatorModel::terminal_delay_steps)
      .def_property_readonly(
          "active_delay_steps",
          &jihad::dynamics::SecondOrderActuatorModel::active_delay_steps)
      .def_property_readonly("limit_position_derivative_only",
                             &jihad::dynamics::SecondOrderActuatorModel::
                                 limit_position_derivative_only)
      .def_property_readonly(
          "hard_stop_enabled",
          &jihad::dynamics::SecondOrderActuatorModel::hard_stop_enabled)
      .def_property_readonly(
          "integration_mode",
          [](const jihad::dynamics::SecondOrderActuatorModel &self) {
            return static_cast<int>(self.integration_mode());
          })
      .def_property_readonly(
          "last_delayed_command",
          &jihad::dynamics::SecondOrderActuatorModel::last_delayed_command)
      .def("set_terminal_mode",
           &jihad::dynamics::SecondOrderActuatorModel::set_terminal_mode,
           py::arg("terminal"));

  mact.def("coerce_vector_param", &jihad::dynamics::coerce_vector_param,
           py::arg("value"), py::arg("n"), py::arg("name"),
           py::arg("default_value"));

  // ----------------------------------------------------------------------
  // J-FAULT.2.1 — Actuator fault injection bindings (Phase 2 founding).
  // ----------------------------------------------------------------------
  // ServoStuckFault is a POD struct in jihad::dynamics namespace (NOT
  // sensor_models like the Phase 1 faults). It lives there because
  // ActuatorConfig + ActuatorModel are flight_essential dynamics types
  // — putting the fault POD next to them keeps the include graph clean.
  // The IActuatorFaultInjector (concrete: ServoStuckFaultInjector) is
  // design_only and lives in `core_cpp/include/jihad/sim/fault_injection/
  // actuator_faults/` — it's wired into the Simulator via the
  // ActuatorFaultManager class, not exposed directly to Python.
  py::class_<jihad::dynamics::ServoStuckFault>(mact, "ServoStuckFault")
      .def(py::init<>())
      .def_readwrite("t_start_s", &jihad::dynamics::ServoStuckFault::t_start_s)
      .def_readwrite("fin_idx", &jihad::dynamics::ServoStuckFault::fin_idx)
      .def_readwrite("jam_angle_rad",
                     &jihad::dynamics::ServoStuckFault::jam_angle_rad);

  // J-FAULT.2.1B (B.2) — servo_runaway: fin drives to ±delta_max
  // (mechanical stop). 3 fields: t_start_s + fin_idx + direction
  // (±1). The magnitude comes from the live ActuatorModel's
  // delta_max() / delta_min() so per-rocket envelopes are honoured.
  py::class_<jihad::dynamics::ServoRunawayFault>(mact, "ServoRunawayFault")
      .def(py::init<>())
      .def_readwrite("t_start_s",
                     &jihad::dynamics::ServoRunawayFault::t_start_s)
      .def_readwrite("fin_idx", &jihad::dynamics::ServoRunawayFault::fin_idx)
      .def_readwrite("direction",
                     &jihad::dynamics::ServoRunawayFault::direction);

  // J-FAULT.2.1C (B.3) — servo_rate_limited: single fin servo's
  // per-tick rate ceiling drops from `t_start_s` onward. 3 fields:
  // t_start_s + fin_idx + rate_max_rad_s (> 0). UNLIKE B.1 + B.2
  // (which reuse jam_fin), this uses a NEW per-fin rate cap
  // mechanism on ActuatorModel (`set_fin_rate_max` /
  // `clear_fin_rate_max`).
  py::class_<jihad::dynamics::ServoRateLimitedFault>(mact,
                                                     "ServoRateLimitedFault")
      .def(py::init<>())
      .def_readwrite("t_start_s",
                     &jihad::dynamics::ServoRateLimitedFault::t_start_s)
      .def_readwrite("fin_idx",
                     &jihad::dynamics::ServoRateLimitedFault::fin_idx)
      .def_readwrite("rate_max_rad_s",
                     &jihad::dynamics::ServoRateLimitedFault::rate_max_rad_s);

  // J-FAULT.2.2 (B.4) — tvc_stuck: Thrust-Vector Control nozzle locks
  // at a 2-axis (pitch + yaw) target. 3 fields: t_start_s +
  // jam_angle_pitch_rad + jam_angle_yaw_rad. DIFFERENT target model
  // from servo_stuck (TvcModel vs ActuatorModel) — the fault enters
  // the system via ITvcFaultInjector + tvc_stuck_ member on
  // ActuatorFaultManager. The current catalog (38/38 fin-only per
  // AGENTS.md §6.3) holds no TVC archetype, so the manager's
  // tvc_model_ pointer defaults to nullptr and the runtime dispatch
  // is a no-op. The operator's intent still round-trips through the
  // wire (Pydantic → C++ struct → ActuatorFaultConfig.tvc_stuck) so
  // the audit chain reflects the authoring decision honestly.
  py::class_<jihad::dynamics::TvcStuckFault>(mact, "TvcStuckFault")
      .def(py::init<>())
      .def_readwrite("t_start_s", &jihad::dynamics::TvcStuckFault::t_start_s)
      .def_readwrite("jam_angle_pitch_rad",
                     &jihad::dynamics::TvcStuckFault::jam_angle_pitch_rad)
      .def_readwrite("jam_angle_yaw_rad",
                     &jihad::dynamics::TvcStuckFault::jam_angle_yaw_rad);

  // J-FAULT.2.4 (B.6) — rcs_stuck_open: a single RCS thruster's valve
  // fails open from t_start_s, bleeding gas continuously at the
  // operator-supplied force_N. 3 fields: t_start_s + thruster_idx +
  // force_N. DIFFERENT target model from servo_stuck (ColdGasRcsModel
  // vs ActuatorModel) — the fault enters the system via
  // IRcsFaultInjector + rcs_stuck_open_ member on
  // ActuatorFaultManager. The manager's rcs_model_ pointer is set
  // from `Simulator::rcs_model_` (nullable — most catalog rockets
  // have no RCS attached), so the runtime dispatch is a no-op on
  // fin-only archetypes. Operator intent still round-trips through
  // the wire (Pydantic → C++ struct → ActuatorFaultConfig.
  // rcs_stuck_open) so the audit chain reflects authoring honestly.
  py::class_<jihad::dynamics::RcsStuckOpenFault>(mact, "RcsStuckOpenFault")
      .def(py::init<>())
      .def_readwrite("t_start_s",
                     &jihad::dynamics::RcsStuckOpenFault::t_start_s)
      .def_readwrite("thruster_idx",
                     &jihad::dynamics::RcsStuckOpenFault::thruster_idx)
      .def_readwrite("force_N", &jihad::dynamics::RcsStuckOpenFault::force_N);

  // J-FAULT.2.4 (B.7) — rcs_failed_off: a single RCS thruster's
  // valve fails closed (or solenoid driver blows) from t_start_s.
  // The thruster stops responding to ON commands entirely. 2
  // fields: t_start_s + thruster_idx (no force_N — the fault IS the
  // absence of thrust). Same model + dispatch path as B.6.
  py::class_<jihad::dynamics::RcsFailedOffFault>(mact, "RcsFailedOffFault")
      .def(py::init<>())
      .def_readwrite("t_start_s",
                     &jihad::dynamics::RcsFailedOffFault::t_start_s)
      .def_readwrite("thruster_idx",
                     &jihad::dynamics::RcsFailedOffFault::thruster_idx);

  py::class_<jihad::sim::fault_injection::actuator_faults::ActuatorFaultConfig>(
      mact, "ActuatorFaultConfig")
      .def(py::init<>())
      .def_readwrite("servo_stuck",
                     &jihad::sim::fault_injection::actuator_faults::
                         ActuatorFaultConfig::servo_stuck)
      .def_readwrite("servo_runaway",
                     &jihad::sim::fault_injection::actuator_faults::
                         ActuatorFaultConfig::servo_runaway) // J-FAULT.2.1B
      .def_readwrite(
          "servo_rate_limited",
          &jihad::sim::fault_injection::actuator_faults::ActuatorFaultConfig::
              servo_rate_limited) // J-FAULT.2.1C
      .def_readwrite("tvc_stuck",
                     &jihad::sim::fault_injection::actuator_faults::
                         ActuatorFaultConfig::tvc_stuck) // J-FAULT.2.2 (B.4)
      .def_readwrite(
          "rcs_stuck_open",
          &jihad::sim::fault_injection::actuator_faults::ActuatorFaultConfig::
              rcs_stuck_open) // J-FAULT.2.4 (B.6)
      .def_readwrite(
          "rcs_failed_off",
          &jihad::sim::fault_injection::actuator_faults::ActuatorFaultConfig::
              rcs_failed_off) // J-FAULT.2.4 (B.7)
      .def("any",
           &jihad::sim::fault_injection::actuator_faults::ActuatorFaultConfig::
               any,
           "True if any actuator fault is configured.");

  // ======================================================================
  // Mass properties submodule
  // ======================================================================
  auto mmp =
      m.def_submodule("mass_properties", "Time-varying mass / CG / inertia.");

  py::enum_<jihad::dynamics::SeparationTrigger>(mmp, "SeparationTrigger")
      .value("Burnout", jihad::dynamics::SeparationTrigger::Burnout)
      .value("Manual", jihad::dynamics::SeparationTrigger::Manual);

  // J-R7.11.8 + J-R7.11.11 Phase F.8/F.11 — SeparationMode enum.
  // Cold = sequential staging (default, bit-exact with pre-Phase-F).
  // Fairing / DropTank = mass-only events. Hot uses the signed GNC event
  // with the design-simulation overlap curve; MIRV uses sequential bus-drop
  // mass semantics; Parallel drops attached boosters without advancing the
  // owning core cursor.
  py::enum_<jihad::dynamics::SeparationMode>(mmp, "SeparationMode")
      .value("Cold", jihad::dynamics::SeparationMode::Cold)
      .value("Hot", jihad::dynamics::SeparationMode::Hot)
      .value("Fairing", jihad::dynamics::SeparationMode::Fairing)
      .value("DropTank", jihad::dynamics::SeparationMode::DropTank)
      .value("MIRV", jihad::dynamics::SeparationMode::MIRV)
      .value("Parallel", jihad::dynamics::SeparationMode::Parallel);

  py::enum_<jihad::dynamics::StageMassSemantics>(mmp, "StageMassSemantics")
      .value("ComponentStack",
             jihad::dynamics::StageMassSemantics::ComponentStack)
      .value("ConfigurationSnapshots",
             jihad::dynamics::StageMassSemantics::ConfigurationSnapshots);

  // J-R7.31.25 (2026-05-25) — StageRole enum. Closes the G2 Rule #16
  // wiring gap: the wizard's Page 1.3 Advanced staging dropdown writes
  // `stage.role` (8 enum values) → travels through the wire as a Pydantic
  // Literal → `StagePreset.role` (Python dataclass string) → and from
  // J-R7.31.25 onward into `StagePropertiesConfig.role` (this enum).
  //
  // Storage-only: the C++ physics regime does not branch on the role
  // value today (existing `has_motor` + `separation_mode` encode the
  // behaviour for coast/spacer-style stages). The field exists so
  // telemetry + audit can surface the operator's declared intent and
  // future RCS-only physics for `PayloadBus` has a switch point ready.
  // See mass_properties.hpp StageRole enum docstring for full rationale.
  //
  // @req SR-DSN-MULTISTAGE-ROLE-001 Rule #16 G2 closure
  py::enum_<jihad::dynamics::StageRole>(mmp, "StageRole")
      .value("Implicit", jihad::dynamics::StageRole::Implicit)
      .value("Boost", jihad::dynamics::StageRole::Boost)
      .value("Sustain", jihad::dynamics::StageRole::Sustain)
      .value("Cruise", jihad::dynamics::StageRole::Cruise)
      .value("Terminal", jihad::dynamics::StageRole::Terminal)
      .value("Coast", jihad::dynamics::StageRole::Coast)
      .value("PayloadBus", jihad::dynamics::StageRole::PayloadBus)
      .value("Spacer", jihad::dynamics::StageRole::Spacer)
      .value("KickMotor", jihad::dynamics::StageRole::KickMotor);

  py::enum_<jihad::dynamics::InertiaInterpolation>(mmp, "InertiaInterpolation")
      .value("CholeskyFactors",
             jihad::dynamics::InertiaInterpolation::CholeskyFactors)
      .value("LinearTensor",
             jihad::dynamics::InertiaInterpolation::LinearTensor);

  py::class_<jihad::dynamics::MassThrustCurve,
             std::shared_ptr<jihad::dynamics::MassThrustCurve>>(
      mmp, "MassThrustCurve")
      .def(py::init([](const std::vector<double> &time_points,
                       const std::vector<double> &thrust_values,
                       std::optional<std::vector<double>> mass_flow_values,
                       std::optional<double> propellant_mass) {
             return std::make_shared<jihad::dynamics::MassThrustCurve>(
                 time_points, thrust_values, mass_flow_values, propellant_mass);
           }),
           py::arg("time_points"), py::arg("thrust_values"),
           py::arg("mass_flow_values") = py::none(),
           py::arg("propellant_mass") = py::none())
      .def("get_thrust", &jihad::dynamics::MassThrustCurve::get_thrust,
           py::arg("t"))
      .def("get_mass_flow", &jihad::dynamics::MassThrustCurve::get_mass_flow,
           py::arg("t"))
      .def("get_propellant_fraction_consumed",
           &jihad::dynamics::MassThrustCurve::get_propellant_fraction_consumed,
           py::arg("t"))
      .def("get_propellant_consumption_rate",
           &jihad::dynamics::MassThrustCurve::get_propellant_consumption_rate,
           py::arg("t"))
      .def("get_depletion_time",
           &jihad::dynamics::MassThrustCurve::get_depletion_time)
      .def("get_burnout_time",
           &jihad::dynamics::MassThrustCurve::get_burnout_time)
      .def("get_burn_time", &jihad::dynamics::MassThrustCurve::get_burn_time)
      .def_property_readonly("total_impulse",
                             &jihad::dynamics::MassThrustCurve::total_impulse)
      .def_property_readonly(
          "has_mass_flow_data",
          &jihad::dynamics::MassThrustCurve::has_mass_flow_data)
      .def_property_readonly("time_points",
                             &jihad::dynamics::MassThrustCurve::time_points)
      .def_property_readonly("thrust_values",
                             &jihad::dynamics::MassThrustCurve::thrust_values)
      .def_property_readonly(
          "mass_flow_values",
          &jihad::dynamics::MassThrustCurve::mass_flow_values);

  py::class_<jihad::dynamics::MassPropertiesSnapshot>(mmp,
                                                      "MassPropertiesSnapshot")
      .def_readonly("mass", &jihad::dynamics::MassPropertiesSnapshot::mass)
      .def_readonly("cg", &jihad::dynamics::MassPropertiesSnapshot::cg)
      .def_readonly("inertia",
                    &jihad::dynamics::MassPropertiesSnapshot::inertia)
      .def_readonly("mass_flow",
                    &jihad::dynamics::MassPropertiesSnapshot::mass_flow)
      .def_readonly("Ixx", &jihad::dynamics::MassPropertiesSnapshot::Ixx)
      .def_readonly("Iyy", &jihad::dynamics::MassPropertiesSnapshot::Iyy)
      .def_readonly("Izz", &jihad::dynamics::MassPropertiesSnapshot::Izz)
      .def_readonly("current_stage",
                    &jihad::dynamics::MassPropertiesSnapshot::current_stage)
      .def_readonly("num_stages",
                    &jihad::dynamics::MassPropertiesSnapshot::num_stages)
      .def_readonly("has_motor",
                    &jihad::dynamics::MassPropertiesSnapshot::has_motor)
      .def_readonly("has_fins",
                    &jihad::dynamics::MassPropertiesSnapshot::has_fins)
      .def_readonly("separated_mass",
                    &jihad::dynamics::MassPropertiesSnapshot::separated_mass)
      // J-R7.11.2 Phase C — per-stage live telemetry.
      .def_readonly("stage_propellant_remaining_kg",
                    &jihad::dynamics::MassPropertiesSnapshot::
                        stage_propellant_remaining_kg)
      .def_readonly("stage_burn_time_remaining_s",
                    &jihad::dynamics::MassPropertiesSnapshot::
                        stage_burn_time_remaining_s);

  py::class_<jihad::dynamics::MassPropertiesModel,
             std::shared_ptr<jihad::dynamics::MassPropertiesModel>>(
      mmp, "MassPropertiesModel")
      .def(
          py::init([](py::list stages_list, double inertia_spd_tol,
                      jihad::dynamics::StageMassSemantics
                          stage_mass_semantics) {
            jihad::dynamics::MassPropertiesConfig cfg;
            cfg.inertia_spd_tol = inertia_spd_tol;
            cfg.stage_mass_semantics = stage_mass_semantics;
            for (auto item : stages_list) {
              py::dict s = item.cast<py::dict>();
              jihad::dynamics::StagePropertiesConfig sc;
              if (s.contains("stage_id"))
                sc.stage_id = s["stage_id"].cast<int>();
              if (s.contains("name"))
                sc.name = s["name"].cast<std::string>();
              if (s.contains("mass_dry"))
                sc.mass_dry = s["mass_dry"].cast<double>();
              if (s.contains("mass_propellant"))
                sc.mass_propellant = s["mass_propellant"].cast<double>();
              if (s.contains("mass_insulation"))
                sc.mass_insulation = s["mass_insulation"].cast<double>();
              if (s.contains("Ixx_full"))
                sc.Ixx_full = s["Ixx_full"].cast<double>();
              if (s.contains("Iyy_full"))
                sc.Iyy_full = s["Iyy_full"].cast<double>();
              if (s.contains("Izz_full"))
                sc.Izz_full = s["Izz_full"].cast<double>();
              if (s.contains("Ixx_empty"))
                sc.Ixx_empty = s["Ixx_empty"].cast<double>();
              if (s.contains("Iyy_empty"))
                sc.Iyy_empty = s["Iyy_empty"].cast<double>();
              if (s.contains("Izz_empty"))
                sc.Izz_empty = s["Izz_empty"].cast<double>();
              if (s.contains("Ixy_full"))
                sc.Ixy_full = s["Ixy_full"].cast<double>();
              if (s.contains("Ixz_full"))
                sc.Ixz_full = s["Ixz_full"].cast<double>();
              if (s.contains("Iyz_full"))
                sc.Iyz_full = s["Iyz_full"].cast<double>();
              if (s.contains("Ixy_empty"))
                sc.Ixy_empty = s["Ixy_empty"].cast<double>();
              if (s.contains("Ixz_empty"))
                sc.Ixz_empty = s["Ixz_empty"].cast<double>();
              if (s.contains("Iyz_empty"))
                sc.Iyz_empty = s["Iyz_empty"].cast<double>();
              if (s.contains("xcg_full"))
                sc.xcg_full = s["xcg_full"].cast<double>();
              if (s.contains("xcg_empty"))
                sc.xcg_empty = s["xcg_empty"].cast<double>();
              if (s.contains("burn_time"))
                sc.burn_time = s["burn_time"].cast<double>();
              if (s.contains("has_motor"))
                sc.has_motor = s["has_motor"].cast<bool>();
              if (s.contains("has_fins"))
                sc.has_fins = s["has_fins"].cast<bool>();
              if (s.contains("separation_trigger"))
                sc.separation_trigger =
                    s["separation_trigger"]
                        .cast<jihad::dynamics::SeparationTrigger>();
              if (s.contains("gnc_separation_logic_enabled"))
                sc.gnc_separation_logic.enabled =
                    s["gnc_separation_logic_enabled"].cast<bool>();
              if (s.contains("gnc_minimum_stage_elapsed_s"))
                sc.gnc_separation_logic.minimum_stage_elapsed_s =
                    s["gnc_minimum_stage_elapsed_s"].cast<double>();
              if (s.contains("gnc_dynamic_pressure_enabled"))
                sc.gnc_separation_logic.dynamic_pressure_enabled =
                    s["gnc_dynamic_pressure_enabled"].cast<bool>();
              if (s.contains("gnc_dynamic_pressure_below_pa"))
                sc.gnc_separation_logic.dynamic_pressure_below_pa =
                    s["gnc_dynamic_pressure_below_pa"].cast<double>();
              if (s.contains("gnc_elapsed_time_enabled"))
                sc.gnc_separation_logic.elapsed_time_enabled =
                    s["gnc_elapsed_time_enabled"].cast<bool>();
              if (s.contains("gnc_elapsed_time_at_least_s"))
                sc.gnc_separation_logic.elapsed_time_at_least_s =
                    s["gnc_elapsed_time_at_least_s"].cast<double>();
              if (s.contains("gnc_vertical_velocity_enabled"))
                sc.gnc_separation_logic.vertical_velocity_enabled =
                    s["gnc_vertical_velocity_enabled"].cast<bool>();
              if (s.contains("gnc_vertical_velocity_below_m_s"))
                sc.gnc_separation_logic.vertical_velocity_below_m_s =
                    s["gnc_vertical_velocity_below_m_s"].cast<double>();
              if (s.contains("gnc_burnout_enabled"))
                sc.gnc_separation_logic.burnout_enabled =
                    s["gnc_burnout_enabled"].cast<bool>();
              if (s.contains("gnc_stop_control_to_belt_s"))
                sc.gnc_separation_logic.stop_control_to_belt_s =
                    s["gnc_stop_control_to_belt_s"].cast<double>();
              if (s.contains("gnc_belt_to_push_s"))
                sc.gnc_separation_logic.belt_to_push_s =
                    s["gnc_belt_to_push_s"].cast<double>();
              if (s.contains("gnc_push_to_separation_s"))
                sc.gnc_separation_logic.push_to_separation_s =
                    s["gnc_push_to_separation_s"].cast<double>();
              // J-R7.11.8 + J-R7.11.11 Phase F.8/F.11 — accept
              // separation_mode enum from the Python side. Default
              // remains Cold (bit-exact with pre-Phase-F.8).
              if (s.contains("separation_mode"))
                sc.separation_mode =
                    s["separation_mode"]
                        .cast<jihad::dynamics::SeparationMode>();
              // J-R7.31.25 (2026-05-25) — accept role enum from the
              // Python side. Default remains Implicit so every
              // pre-J-R7.31.25 stage dict (which never set this key)
              // is bit-exact. When present, the value is stored
              // verbatim — physics regime is NOT branched today
              // (see mass_properties.hpp StageRole docstring for
              // the storage-only rationale).
              if (s.contains("role"))
                sc.role = s["role"].cast<jihad::dynamics::StageRole>();
              if (s.contains("length_m")) {
                sc.axial_length_m = s["length_m"].cast<double>();
                if (sc.axial_length_m > 0.0) {
                  jihad::physical_envelope::assert_vehicle_stage_axial_length_m(
                      sc.axial_length_m);
                }
              }
              if (s.contains("inertia_gamma"))
                sc.inertia_gamma = s["inertia_gamma"].cast<double>();
              if (s.contains("inertia_interpolation"))
                sc.inertia_interpolation =
                    s["inertia_interpolation"]
                        .cast<jihad::dynamics::InertiaInterpolation>();
              if (s.contains("thrust_curve")) {
                sc.thrust_curve = s["thrust_curve"]
                                      .cast<std::shared_ptr<
                                          jihad::dynamics::MassThrustCurve>>();
              }
              cfg.stages.push_back(std::move(sc));
            }
            return jihad::dynamics::MassPropertiesModel(std::move(cfg));
          }),
          py::arg("stages"), py::arg("inertia_spd_tol") = 1e-10,
          py::arg("stage_mass_semantics") =
              jihad::dynamics::StageMassSemantics::ComponentStack)
      .def("get_mass", &jihad::dynamics::MassPropertiesModel::get_mass,
           py::arg("t"))
      .def("get_cg_location",
           &jihad::dynamics::MassPropertiesModel::get_cg_location, py::arg("t"))
      .def("get_inertia_matrix",
           &jihad::dynamics::MassPropertiesModel::get_inertia_matrix,
           py::arg("t"))
      .def("get_mass_flow_rate",
           &jihad::dynamics::MassPropertiesModel::get_mass_flow_rate,
           py::arg("t"))
      .def("get_inertia_diagonal",
           &jihad::dynamics::MassPropertiesModel::get_inertia_diagonal,
           py::arg("t"))
      .def("get_properties",
           &jihad::dynamics::MassPropertiesModel::get_properties, py::arg("t"))
      .def("get_inertia_matrix_from_mass",
           &jihad::dynamics::MassPropertiesModel::get_inertia_matrix_from_mass,
           py::arg("current_mass"))
      .def("get_cg_location_from_mass",
           &jihad::dynamics::MassPropertiesModel::get_cg_location_from_mass,
           py::arg("current_mass"))
      .def("check_separation",
           &jihad::dynamics::MassPropertiesModel::check_separation,
           py::arg("t"),
           py::arg("dynamic_pressure_pa") =
               std::numeric_limits<double>::infinity(),
           py::arg("vertical_velocity_m_s") =
               std::numeric_limits<double>::infinity())
      .def("execute_separation",
           &jihad::dynamics::MassPropertiesModel::execute_separation,
           py::arg("t"),
           py::arg("dynamic_pressure_pa") =
               std::numeric_limits<double>::infinity(),
           py::arg("vertical_velocity_m_s") =
               std::numeric_limits<double>::infinity())
      .def("pending_separation_stage_index",
           &jihad::dynamics::MassPropertiesModel::pending_separation_stage_index,
           py::arg("t"),
           py::arg("dynamic_pressure_pa") =
               std::numeric_limits<double>::infinity(),
           py::arg("vertical_velocity_m_s") =
               std::numeric_limits<double>::infinity())
      .def("set_stage_start_time",
           &jihad::dynamics::MassPropertiesModel::set_stage_start_time,
           py::arg("t"))
      .def("reset", &jihad::dynamics::MassPropertiesModel::reset)
      .def("get_stage_local_time",
           &jihad::dynamics::MassPropertiesModel::get_stage_local_time,
           py::arg("t"))
      .def_property_readonly(
          "current_stage_idx",
          &jihad::dynamics::MassPropertiesModel::current_stage_idx)
      .def_property_readonly("num_stages",
                             &jihad::dynamics::MassPropertiesModel::num_stages)
      .def_property_readonly(
          "stage_mass_semantics",
          &jihad::dynamics::MassPropertiesModel::stage_mass_semantics)
      .def_property_readonly(
          "remaining_stages",
          &jihad::dynamics::MassPropertiesModel::remaining_stages)
      .def("remaining_authored_axial_length_m",
           [](const jihad::dynamics::MassPropertiesModel &self) -> py::object {
             const auto rem = self.remaining_authored_axial_length_m();
             if (!rem.has_value()) {
               return py::none();
             }
             return py::float_(*rem);
           })
      .def_property_readonly(
          "is_multi_stage",
          &jihad::dynamics::MassPropertiesModel::is_multi_stage)
      .def_property_readonly(
          "has_parallel_stages",
          &jihad::dynamics::MassPropertiesModel::has_parallel_stages)
      .def_property_readonly(
          "total_separation_mass",
          &jihad::dynamics::MassPropertiesModel::total_separation_mass)
      .def_property_readonly(
          "total_mass_initial",
          &jihad::dynamics::MassPropertiesModel::total_mass_initial)
      .def_property_readonly(
          "spd_correction_count",
          &jihad::dynamics::MassPropertiesModel::spd_correction_count)
      // Shared physical CG shift (body frame) for active model effects.
      // @req SR-PHYS-DIST-002
      .def("shift_cg", &jihad::dynamics::MassPropertiesModel::shift_cg,
           py::arg("dx"), py::arg("dy"), py::arg("dz"),
           "Accumulate a CG shift (dx, dy, dz) metres in body frame. "
           "Longitudinal component affects get_cg_location(); full "
           "3-D vector affects get_inertia_matrix() via parallel "
           "axis.")
      .def("reset_cg_shift",
           &jihad::dynamics::MassPropertiesModel::reset_cg_shift,
           "Zero the accumulated CG shift (idempotent).")
      .def_property_readonly(
          "cg_shift",
          [](const jihad::dynamics::MassPropertiesModel &self) {
            return jihad::Vector3(self.cg_shift());
          },
          "Current accumulated CG shift (body-frame Vector3, m).");

  // ======================================================================
  // J-FAULT.2.3 (Phase 2, taxonomy B.5) — Fin-loss permanent physics.
  //
  // Standalone submodule because FinLossModel is NOT an injector
  // (unlike B.1-B.4 in `mact.ActuatorFaultConfig` / `mact.ServoStuckFault`).
  // It's permanent dynamics state that the AerodynamicsModel +
  // MassPropertiesModel query per-tick + that the FCS / FDIR must
  // be aware of. CATEGORY: flight_essential (see fin_loss.hpp).
  //
  // The Python wire is intentionally small: only the FinLossEvent
  // POD crosses the boundary (the model itself is owned by the
  // Simulator via `set_fin_loss_event`). No FinLossModel binding
  // — the Python caller does not need to manipulate the model
  // directly; `Simulator.fin_loss_model` exposes the (const)
  // pointer for tests + telemetry, and `is_fin_lost` / `num_active
  // _fins` etc. are accessible through it.
  // ======================================================================
  auto mfin_loss = m.def_submodule(
      "fin_loss", "J-FAULT.2.3 — permanent fin-loss physics (NOT an injector). "
                  "FinLossEvent is the POD struct the operator authors via "
                  "_FaultFinLoss; the Simulator owns the model lifecycle.");

  py::class_<jihad::dynamics::FinLossEvent>(mfin_loss, "FinLossEvent")
      .def(py::init<>())
      .def_readwrite("t_loss_s", &jihad::dynamics::FinLossEvent::t_loss_s)
      .def_readwrite("fin_idx", &jihad::dynamics::FinLossEvent::fin_idx);

  // Read-only accessors on the model itself so tests + telemetry
  // can inspect lost_mask / num_active_fins / multipliers without
  // marshalling through the Simulator. The class itself is not
  // constructible from Python (the Simulator owns the lifecycle);
  // py::class_ with no `init` exposes the methods only.
  py::class_<jihad::dynamics::FinLossModel>(mfin_loss, "FinLossModel")
      .def("is_fin_lost", &jihad::dynamics::FinLossModel::is_fin_lost,
           py::arg("idx"), "True iff fin idx (0..3) is currently lost.")
      .def("any_fin_lost", &jihad::dynamics::FinLossModel::any_fin_lost,
           "True iff any fin has been lost.")
      .def_property_readonly("num_active_fins",
                             &jihad::dynamics::FinLossModel::num_active_fins)
      .def_property_readonly(
          "cn_alpha_multiplier",
          &jihad::dynamics::FinLossModel::cn_alpha_multiplier,
          "Linear approximation: num_active_fins / 4. Range [0, 1].")
      .def_property_readonly("cm_q_multiplier",
                             &jihad::dynamics::FinLossModel::cm_q_multiplier)
      .def_property_readonly("cn_r_multiplier",
                             &jihad::dynamics::FinLossModel::cn_r_multiplier);

  // ======================================================================
  // J-FAULT.3.1 (Phase 3, taxonomy C.1 flameout) — engine fault injection.
  // ======================================================================
  //
  // Sibling of the Phase 2 actuator fault injection bindings in `mact`.
  // The Python wire is intentionally small: only the FlameoutFault POD
  // + the EngineFaultConfig bundle cross the boundary. The
  // `EngineFaultManager` itself is owned by the Simulator via
  // `set_engine_fault_config` — Python does NOT construct it directly
  // (mirror of the `set_actuator_fault_config` contract).
  //
  // Rule #6: the manager + the IEngineFaultInjector subclasses are
  // design_only and live in `core_cpp/include/jihad/sim/fault_injection/
  // engine_faults/` — they're wired into the Simulator via the
  // EngineFaultManager class, not exposed directly to Python.
  //
  // FlameoutFault is a POD struct in `jihad::dynamics` namespace
  // (NOT in the fault_injection namespace) because it lives next to
  // its target interface `IPropulsionSource` — same convention as
  // `ServoStuckFault` (B.1) which lives in `jihad::dynamics` next to
  // its target `ActuatorConfig`.
  auto meng = m.def_submodule(
      "engine", "J-FAULT.3.1 — engine fault injection (Phase 3 founding). "
                "FlameoutFault is the POD struct the operator authors via "
                "_FaultFlameout; the Simulator owns the manager lifecycle "
                "via set_engine_fault_config.");

  py::class_<jihad::dynamics::FlameoutFault>(meng, "FlameoutFault")
      .def(py::init<>())
      .def_readwrite("t_start_s", &jihad::dynamics::FlameoutFault::t_start_s);

  // J-FAULT.3.5 (C.7) — CombustionInstabilityFault POD (Pattern B
  // scalar multiplier accumulator + deterministic RNG; the C++ injector
  // contributes amplitude·sin(2π·f·(t-t_start)) + noise_σ·η(t) to the
  // per-tick thrust multiplier that the Simulator applies as
  // thrust *= (1 + multiplier)). 5 fields: t_start_s + t_end_s (0 ⇒
  // persistent) + frequency_hz + amplitude_pct + noise_sigma_pct. Lives
  // in jihad::propulsion namespace (parallel to the existing
  // jihad::dynamics POD placement for B.1 ServoStuckFault next to its
  // ActuatorConfig target — keeps the design_only injector header out
  // of the flight_essential dynamics include graph).
  py::class_<jihad::propulsion::CombustionInstabilityFault>(
      meng, "CombustionInstabilityFault")
      .def(py::init<>())
      .def_readwrite("t_start_s",
                     &jihad::propulsion::CombustionInstabilityFault::t_start_s)
      .def_readwrite("t_end_s",
                     &jihad::propulsion::CombustionInstabilityFault::t_end_s)
      .def_readwrite(
          "frequency_hz",
          &jihad::propulsion::CombustionInstabilityFault::frequency_hz)
      .def_readwrite(
          "amplitude_pct",
          &jihad::propulsion::CombustionInstabilityFault::amplitude_pct)
      .def_readwrite(
          "noise_sigma_pct",
          &jihad::propulsion::CombustionInstabilityFault::noise_sigma_pct);

  // J-FAULT.3.2 (C.2/C.3) — ThrustScaleFault POD (Pattern A — direct
  // engine mutation via IPropulsionSource::set_thrust_scale_override).
  // Combined under/over-performance: scale<1 = C.2, scale>1 = C.3.
  // 3 fields: window [t_start_s, t_end_s] (0 ⇒ persistent) + scale.
  // Lives in jihad::dynamics namespace (parallel to FlameoutFault).
  py::class_<jihad::dynamics::ThrustScaleFault>(meng, "ThrustScaleFault")
      .def(py::init<>())
      .def_readwrite("t_start_s", &jihad::dynamics::ThrustScaleFault::t_start_s)
      .def_readwrite("t_end_s", &jihad::dynamics::ThrustScaleFault::t_end_s)
      .def_readwrite("scale", &jihad::dynamics::ThrustScaleFault::scale);

  // J-FAULT.3.2 (C.4) — ThrustAsymmetryFault POD (Pattern C — body-
  // frame side-force accumulator). 4 fields: window [t_start_s,
  // t_end_s] + lateral side-force components on body Y and Z (N).
  // The Simulator-side consumption (adding the accumulated vector to
  // the body force before RK4 integration) is the open scope for
  // J-FAULT.3.2; tracked in
  // MOCK_DEBT.yaml::thrust-asymmetry-simulator-wire-pending.
  py::class_<jihad::dynamics::ThrustAsymmetryFault>(meng,
                                                    "ThrustAsymmetryFault")
      .def(py::init<>())
      .def_readwrite("t_start_s",
                     &jihad::dynamics::ThrustAsymmetryFault::t_start_s)
      .def_readwrite("t_end_s", &jihad::dynamics::ThrustAsymmetryFault::t_end_s)
      .def_readwrite(
          "side_force_body_y_N",
          &jihad::dynamics::ThrustAsymmetryFault::side_force_body_y_N)
      .def_readwrite(
          "side_force_body_z_N",
          &jihad::dynamics::ThrustAsymmetryFault::side_force_body_z_N);

  // J-FAULT.3.3 (C.5) — NozzleBurnThroughFault POD (Pattern A —
  // direct engine mutation via IPropulsionSource::set_isp_degradation
  // _rate). 2 fields: t_start_s (motor clock) + rate_per_s (linear
  // fractional thrust loss per second after t_start). PropulsionModel
  // applies cumulative drop = clamp(rate · (t - t_start), 0, 0.99) to
  // both thrust + mass_flow on every evaluate(). Distinct from
  // FlameoutFault (instantaneous cutoff) + ThrustScaleFault (constant
  // factor): C.5 is the "engine still firing but degrading" case.
  // Lives in jihad::dynamics namespace (parallel to FlameoutFault +
  // ThrustScaleFault POD placement).
  py::class_<jihad::dynamics::NozzleBurnThroughFault>(meng,
                                                      "NozzleBurnThroughFault")
      .def(py::init<>())
      .def_readwrite("t_start_s",
                     &jihad::dynamics::NozzleBurnThroughFault::t_start_s)
      .def_readwrite("rate_per_s",
                     &jihad::dynamics::NozzleBurnThroughFault::rate_per_s);

  py::class_<jihad::sim::fault_injection::engine_faults::EngineFaultConfig>(
      meng, "EngineFaultConfig")
      .def(py::init<>())
      .def_readwrite("flameout", &jihad::sim::fault_injection::engine_faults::
                                     EngineFaultConfig::flameout)
      .def_readwrite("combustion_instability",
                     &jihad::sim::fault_injection::engine_faults::
                         EngineFaultConfig::combustion_instability)
      .def_readwrite("thrust_scale",
                     &jihad::sim::fault_injection::engine_faults::
                         EngineFaultConfig::thrust_scale)
      .def_readwrite("thrust_asymmetry",
                     &jihad::sim::fault_injection::engine_faults::
                         EngineFaultConfig::thrust_asymmetry)
      .def_readwrite("nozzle_burn_through",
                     &jihad::sim::fault_injection::engine_faults::
                         EngineFaultConfig::nozzle_burn_through)
      .def("any",
           &jihad::sim::fault_injection::engine_faults::EngineFaultConfig::any,
           "True if any engine fault is configured.");

  // ======================================================================
  // J-FAULT.3.4 (Phase 3, taxonomy C.6) — Pogo longitudinal oscillation
  // permanent physics. SIBLING of mfin_loss (NOT an injector).
  //
  // The model is permanent dynamics state that the per-tick thrust
  // path queries + that the FCS / FDIR must be aware of (the
  // autopilot may need to modulate the throttle to detune the
  // propellant supply line dynamics). CATEGORY: flight_essential
  // (see pogo_oscillation.hpp).
  //
  // Approximation contract (Rule #34): closed-form damped sine
  // `1 + A · sin(2π·f·t') · e^(-ζω·t')` is `decision_class:
  // advisory_only` until parity test against Apollo TM-X-1419
  // telemetry lands (J-FAULT.3.4.WIDER-SWEEP).
  //
  // The Python wire is intentionally small: only the PogoFault
  // POD crosses the boundary (the model itself is owned by the
  // Simulator via `set_pogo_event`). Read-only accessors on the
  // model expose multiplier + state for tests + telemetry without
  // marshalling through the Simulator.
  // ======================================================================
  auto mpogo = m.def_submodule(
      "pogo", "J-FAULT.3.4 — permanent Pogo longitudinal oscillation physics "
              "(NOT an injector). PogoFault is the POD struct the operator "
              "authors via _FaultPogo; the Simulator owns the model "
              "lifecycle. Rule #34 advisory_only — Apollo Pogo Investigation "
              "(NASA TM-X-1419, 1968) reference.");

  py::class_<jihad::dynamics::PogoFault>(mpogo, "PogoFault")
      .def(py::init<>())
      .def_readwrite("t_onset_s", &jihad::dynamics::PogoFault::t_onset_s,
                     "Activation time (s, >= 0).")
      .def_readwrite("frequency_hz", &jihad::dynamics::PogoFault::frequency_hz,
                     "Oscillation frequency (Hz, > 0; typical 5-50 Hz).")
      .def_readwrite("amplitude_fraction",
                     &jihad::dynamics::PogoFault::amplitude_fraction,
                     "Peak thrust modulation (fraction of nominal, "
                     "0..0.5).")
      .def_readwrite("damping_ratio",
                     &jihad::dynamics::PogoFault::damping_ratio,
                     "Damping ratio (dimensionless, 0..1; 0 = "
                     "undamped, 1 = critically damped).");

  // Read-only accessors on the model itself so tests + telemetry
  // can inspect is_active / thrust_multiplier / t_active_s without
  // marshalling through the Simulator. The class itself is not
  // constructible from Python (the Simulator owns the lifecycle);
  // py::class_ with no `init` exposes the methods only.
  py::class_<jihad::dynamics::PogoModel>(mpogo, "PogoModel")
      .def("is_active", &jihad::dynamics::PogoModel::is_active,
           "True iff a Pogo event has been scheduled AND the "
           "current time has crossed t_onset_s.")
      .def_property_readonly(
          "thrust_multiplier", &jihad::dynamics::PogoModel::thrust_multiplier,
          "Closed-form damped sine multiplier. Returns 1.0 when "
          "no Pogo event is armed (Rule #20 bit-exact baseline).")
      .def_property_readonly(
          "t_active_s", &jihad::dynamics::PogoModel::t_active_s,
          "Seconds since the most recent crossing of t_onset_s.");

  // ======================================================================
  // J-FAULT.4.1 (Phase 4, taxonomy D.1) — Recontact tracking permanent
  // physics. SIBLING of mfin_loss + mpogo (NOT an injector).
  //
  // The model is permanent dynamics state that the per-tick step
  // body queries + that the FCS / FDIR must be aware of (the
  // autopilot may need to command an evasive Δv on the upper
  // stage if recontact is imminent). CATEGORY: flight_essential
  // (see separated_body_dynamics.hpp).
  //
  // Approximation contract (Rule #34): explicit Euler ballistic
  // propagation with constant CD·A is `decision_class: advisory_only`
  // until parity test against a 6-DOF separated-stage propagation
  // (Falcon 9 grasshopper / Atlas-V SRB analysis) lands
  // (J-FAULT.4.1.WIDER-SWEEP).
  //
  // The Python wire is intentionally small: only the
  // RecontactTrackingEvent POD crosses the boundary (the model
  // itself is owned by the Simulator via
  // set_recontact_tracking_event). Read-only accessors on the
  // model expose CPA + state for tests + telemetry without
  // marshalling through the Simulator.
  // ======================================================================
  auto mrecontact = m.def_submodule(
      "recontact",
      "J-FAULT.4.1 — permanent recontact tracking physics (Phase 4 "
      "D.1, NOT an injector). RecontactTrackingEvent is the POD "
      "struct the operator authors via _FaultRecontactTracking; "
      "the Simulator owns the model lifecycle. Rule #34 "
      "advisory_only — Larson + Wertz 'Space Mission Analysis' "
      "Ch.11 + NASA TM-2008-215444 'Multi-Stage Staging Recontact "
      "Analysis' reference. Computes CPA (Closest Point of "
      "Approach) of the separated lower stage against the upper "
      "stage + flags recontact warnings when CPA drops below the "
      "operator-authored safety threshold.");

  py::class_<jihad::dynamics::RecontactTrackingEvent>(mrecontact,
                                                      "RecontactTrackingEvent")
      .def(py::init<>())
      .def_readwrite("t_separation_s",
                     &jihad::dynamics::RecontactTrackingEvent::t_separation_s,
                     "Separation event time (s, >= 0). Typically "
                     "matches the Simulator's separation event.")
      .def_property(
          "initial_delta_v_body_m_s",
          [](const jihad::dynamics::RecontactTrackingEvent &e) {
            return e.initial_delta_v_body_m_s;
          },
          [](jihad::dynamics::RecontactTrackingEvent &e,
             const Eigen::Ref<const jihad::Vector3> &v) {
            e.initial_delta_v_body_m_s = v;
          },
          "Initial separation Δv applied to the LOWER stage in the "
          "upper stage's body frame at separation (typically "
          "negative on X axis — booster pushed backward relative "
          "to upper stage). Magnitude is the spring + pyro "
          "separation velocity (typical 0.5-2 m/s).")
      .def_readwrite("mass_kg",
                     &jihad::dynamics::RecontactTrackingEvent::mass_kg,
                     "Mass of the SEPARATED body (kg, > 0). Drives "
                     "the ballistic integration acceleration.")
      .def_readwrite("cd_a_m2",
                     &jihad::dynamics::RecontactTrackingEvent::cd_a_m2,
                     "CD * reference area (m^2, >= 0). Drives the "
                     "aero drag force. Typical booster CD*A: "
                     "0.3-0.8 m^2.")
      .def_readwrite(
          "recontact_threshold_m",
          &jihad::dynamics::RecontactTrackingEvent::recontact_threshold_m,
          "Safety threshold (m, > 0). When the running-minimum "
          "distance falls below this, recontact_warning() returns "
          "true. Typical: 5 m for tactical, 50 m for space "
          "launchers.")
      .def_readwrite(
          "max_track_duration_s",
          &jihad::dynamics::RecontactTrackingEvent::max_track_duration_s,
          "Maximum time to track after t_separation_s (s, > 0). "
          "Typical: 30-60 s.");

  // Read-only accessors on the model itself so tests + telemetry
  // can inspect CPA + state without marshalling through the
  // Simulator. The class itself is not constructible from Python
  // (the Simulator owns the lifecycle); py::class_ with no `init`
  // exposes the methods only.
  py::class_<jihad::dynamics::SeparatedBodyDynamics>(mrecontact,
                                                     "SeparatedBodyDynamics")
      .def("is_active", &jihad::dynamics::SeparatedBodyDynamics::is_active,
           "True iff an event has been scheduled AND the current "
           "time has crossed t_separation_s AND we are still "
           "within the max_track_duration_s horizon.")
      .def_property_readonly(
          "cpa_distance_m",
          &jihad::dynamics::SeparatedBodyDynamics::cpa_distance_m,
          "Closest Point of Approach distance (m). Returns +inf "
          "when no schedule has fired yet (pre-onset OR inert).")
      .def_property_readonly(
          "cpa_time_s", &jihad::dynamics::SeparatedBodyDynamics::cpa_time_s,
          "Sim time at which the CPA running minimum occurred "
          "(s). Returns 0.0 when no CPA has been recorded.")
      .def_property_readonly(
          "recontact_warning",
          &jihad::dynamics::SeparatedBodyDynamics::recontact_warning,
          "True iff the CPA running minimum has fallen below the "
          "operator-authored recontact_threshold_m.")
      // Eigen::Vector3 read-only accessors — wrap in lambdas
      // (NOT bare method pointers) so pybind11 marshalls them
      // through a fresh numpy array per call instead of returning
      // a reference into the model's internal storage. Avoids
      // the Phase-8 alignment-related segfault between Eigen's
      // 16-byte alignment + Python's 8-byte PyObject layout.
      .def_property_readonly(
          "separated_body_position_m",
          [](const jihad::dynamics::SeparatedBodyDynamics &self)
              -> jihad::Vector3 { return self.separated_body_position_m(); },
          "Current world-frame position of the separated body "
          "(m, NED). Returns Zero when the model is inert.")
      .def_property_readonly(
          "separated_body_velocity_m_s",
          [](const jihad::dynamics::SeparatedBodyDynamics &self)
              -> jihad::Vector3 { return self.separated_body_velocity_m_s(); },
          "Current world-frame velocity of the separated body "
          "(m/s, NED). Returns Zero when the model is inert.")
      .def_property_readonly(
          "initialized", &jihad::dynamics::SeparatedBodyDynamics::initialized,
          "True iff the model has fired at least one schedule + "
          "holds a valid separated-body state.");

  // ======================================================================
  // J-FAULT.4.2 (Phase 4, taxonomy D.2) — Plume impingement permanent
  // physics. SIBLING of mfin_loss + mpogo + mrecontact (NOT an
  // injector).
  //
  // The model is permanent dynamics state that the per-tick step
  // body queries + that the FDIR + post-flight reviewer must be
  // aware of (the FDIR detects the upper-stage plume kick from
  // accel asymmetry; the post-flight thermal soak analysis reads
  // the cumulative heat load + thermal_limit_exceeded signal to
  // decide booster structural integrity). CATEGORY:
  // flight_essential (see plume_impingement_model.hpp).
  //
  // Approximation contract (Rule #34): the inverse-square law +
  // cone geometry is `decision_class: advisory_only` until parity
  // test against Saturn V S-IC retro-rocket plume CFD lands
  // (J-FAULT.4.2.WIDER-SWEEP).
  //
  // D.1 dependency: the plume model needs a separated-body
  // position to evaluate the cone test. When D.1 (J-FAULT.4.1)
  // recontact tracker is wired, the Simulator passes the
  // tracker's `separated_body_position_m()` as the separated-
  // body position. When D.1 is NOT wired, the Simulator passes a
  // sentinel non-finite vector and the plume model's update
  // short-circuits (Rule #12 NaN-safe) — the model captures
  // intent but produces no flux until D.1 is also armed.
  //
  // The Python wire is intentionally small: only the
  // PlumeImpingementEvent POD crosses the boundary (the model
  // itself is owned by the Simulator via
  // set_plume_impingement_event). Read-only accessors on the
  // model expose flux + pressure + cumulative heat + thermal
  // limit breach + force vector for tests + telemetry without
  // marshalling through the Simulator.
  // ======================================================================
  auto mplume = m.def_submodule(
      "plume", "J-FAULT.4.2 — permanent plume impingement physics (Phase 4 "
               "D.2, NOT an injector). PlumeImpingementEvent is the POD "
               "struct the operator authors via _FaultPlumeImpingement; "
               "the Simulator owns the model lifecycle. Rule #34 "
               "advisory_only — NASA SP-194 'Liquid Rocket Plumes' + "
               "Saturn V S-IC retro-rocket CFD (Lockheed) + Ariane 5 "
               "plume impingement testing (deferred — full Navier-Stokes "
               "CFD parity per J-FAULT.4.2.WIDER-SWEEP). Computes thermal "
               "flux + dynamic pressure on a separated body inside the "
               "upper-stage plume cone, using a closed-form inverse-square "
               "law within the cone half-angle.");

  py::class_<jihad::dynamics::PlumeImpingementEvent>(mplume,
                                                     "PlumeImpingementEvent")
      .def(py::init<>())
      .def_readwrite("t_ignition_s",
                     &jihad::dynamics::PlumeImpingementEvent::t_ignition_s,
                     "Upper-stage ignition time (s, >= 0) — when the plume "
                     "begins. Rule #41 quantity handoff establisher.")
      .def_readwrite("t_end_s",
                     &jihad::dynamics::PlumeImpingementEvent::t_end_s,
                     "Plume end time (s, >= 0). 0 = persist until separated "
                     "body exits the cone naturally; >0 = bounded ignition "
                     "window.")
      .def_readwrite(
          "plume_half_angle_deg",
          &jihad::dynamics::PlumeImpingementEvent::plume_half_angle_deg,
          "Plume cone half-angle (degrees, ∈ (0, 90)). Typical "
          "liquid rocket: 10-20°.")
      .def_readwrite(
          "plume_origin_offset_m",
          &jihad::dynamics::PlumeImpingementEvent::plume_origin_offset_m,
          "Distance from upper-stage CG to nozzle exit plane along "
          "body -X (m, >= 0).")
      .def_readwrite(
          "thermal_flux_at_1m_W_m2",
          &jihad::dynamics::PlumeImpingementEvent::thermal_flux_at_1m_W_m2,
          "Reference thermal flux at 1 m on-axis (W/m², > 0). The "
          "inverse-square law gives q(d) = q₀/d². Typical: 100 "
          "kW/m² (Saturn V S-II).")
      .def_readwrite(
          "dynamic_pressure_at_1m_Pa",
          &jihad::dynamics::PlumeImpingementEvent::dynamic_pressure_at_1m_Pa,
          "Reference dynamic pressure at 1 m on-axis (Pa, > 0). "
          "Inverse-square decay. Typical: 100 Pa to 10 kPa.")
      .def_readwrite(
          "booster_exposed_area_m2",
          &jihad::dynamics::PlumeImpingementEvent::booster_exposed_area_m2,
          "Exposed area of separated booster's face that "
          "intercepts the plume (m², > 0). Tactical: ~0.1 m².")
      .def_readwrite(
          "booster_thermal_limit_W_m2",
          &jihad::dynamics::PlumeImpingementEvent::booster_thermal_limit_W_m2,
          "Thermal limit of booster's exposed surface (W/m², > 0). "
          "Typical: 200 kW/m² (steel) to 5 MW/m² (carbon-carbon).");

  // Read-only accessors on the model itself so tests + telemetry
  // can inspect flux + pressure + cumulative heat + thermal limit
  // breach + force vector without marshalling through the
  // Simulator. The class itself is not constructible from Python
  // (the Simulator owns the lifecycle); py::class_ with no `init`
  // exposes the methods only.
  py::class_<jihad::dynamics::PlumeImpingementModel>(mplume,
                                                     "PlumeImpingementModel")
      .def("is_active", &jihad::dynamics::PlumeImpingementModel::is_active,
           "True iff a plume event has been scheduled AND the "
           "current time is within the active window [t_ignition_s, "
           "t_end_s] (or persistent when t_end_s == 0).")
      .def_property_readonly(
          "separated_body_in_plume",
          &jihad::dynamics::PlumeImpingementModel::separated_body_in_plume,
          "True iff the separated body is currently inside the "
          "plume cone AND behind the upper stage (geometric "
          "predicate).")
      .def_property_readonly(
          "current_thermal_flux_W_m2",
          &jihad::dynamics::PlumeImpingementModel::current_thermal_flux_W_m2,
          "Instantaneous thermal flux on the separated body "
          "(W/m²). Returns 0.0 when inert / outside cone / non-"
          "finite cached state (Rule #12 defensive).")
      .def_property_readonly(
          "current_dynamic_pressure_Pa",
          &jihad::dynamics::PlumeImpingementModel::current_dynamic_pressure_Pa,
          "Instantaneous dynamic pressure on the separated body "
          "(Pa). Same compute pattern as flux.")
      .def_property_readonly(
          "cumulative_heat_load_J_m2",
          &jihad::dynamics::PlumeImpingementModel::cumulative_heat_load_J_m2,
          "Cumulative heat load delivered to the separated body "
          "(J/m²). Integrated via `cumulative_heat += current_flux "
          "* dt` on every update tick.")
      .def_property_readonly(
          "thermal_limit_exceeded",
          &jihad::dynamics::PlumeImpingementModel::thermal_limit_exceeded,
          "True iff the current thermal flux exceeds the booster's "
          "declared thermal limit. The flight-relevant alarm "
          "signal the FDIR + operator-facing telemetry consume.")
      .def_property_readonly(
          "plume_force_on_body_N",
          &jihad::dynamics::PlumeImpingementModel::plume_force_on_body_N,
          "Plume reaction force on the separated body in world "
          "frame (N). Magnitude = current_dynamic_pressure * "
          "exposed_area; direction = plume axis (body pushed "
          "further rearward).");

  // ======================================================================
  // J-FAULT.4.3 — Tumble submodule (Phase 4 D.3)
  // ======================================================================
  auto mtumble = m.def_submodule(
      "tumble", "J-FAULT.4.3 — permanent post-separation tumble dynamics "
                "physics (Phase 4 D.3, NOT an injector). TumbleEvent is the "
                "POD struct the operator authors via _FaultTumble; the "
                "Simulator owns the model lifecycle. Rule #34 advisory_only — "
                "Wiesel Ch.6 + Tewari §7.3 + full 6-DOF separated-stage "
                "propagation (deferred — J-FAULT.4.3.WIDER-SWEEP). Models "
                "the residual angular dynamics of a separated body after "
                "gimbal cutoff: linear damping ODE + Hamilton quaternion "
                "kinematics integrated with explicit Euler.");

  py::class_<jihad::dynamics::TumbleEvent>(mtumble, "TumbleEvent")
      .def(py::init<>())
      .def_readwrite("t_start_s", &jihad::dynamics::TumbleEvent::t_start_s,
                     "Tumble onset time (s, >= 0). Typically matches the "
                     "Simulator's separation event tick. Rule #41 quantity "
                     "handoff establisher.")
      .def_property(
          "initial_angular_rate_rad_s",
          [](const jihad::dynamics::TumbleEvent &e) {
            return e.initial_angular_rate_rad_s;
          },
          [](jihad::dynamics::TumbleEvent &e,
             const Eigen::Ref<const jihad::Vector3> &v) {
            e.initial_angular_rate_rad_s = v;
          },
          "Initial body-frame angular rate at onset (rad/s, "
          "3-vector). Each component clamped to ±50 rad/s by the "
          "Pydantic boundary. Operator authors based on residual "
          "torque before staging cutoff.")
      .def_readwrite(
          "aero_damping_coeff_per_s",
          &jihad::dynamics::TumbleEvent::aero_damping_coeff_per_s,
          "Linear aerodynamic damping coefficient (1/s, > 0). "
          "Drives the exponential decay: ω(t) = ω₀ · exp(-damping·t). "
          "Typical: 0.1-1.0/s. Real damping is nonlinear — captured "
          "in the 25% Rule #34 error budget.")
      .def_readwrite("mass_kg", &jihad::dynamics::TumbleEvent::mass_kg,
                     "Separated body mass (kg, > 0). Kept for wire-shape "
                     "consistency with D.1 SeparatedBodyDynamics; not "
                     "currently used by the tumble integration (the diagonal "
                     "inertia drives the angular dynamics directly).")
      .def_property(
          "inertia_diag_kgm2",
          [](const jihad::dynamics::TumbleEvent &e) {
            return e.inertia_diag_kgm2;
          },
          [](jihad::dynamics::TumbleEvent &e,
             const Eigen::Ref<const jihad::Vector3> &v) {
            e.inertia_diag_kgm2 = v;
          },
          "Diagonal inertia tensor components (Ixx, Iyy, Izz) in "
          "kg·m². Each > 0. Cross-product inertia (Ixy/Ixz/Iyz) "
          "OUT OF SCOPE per Rule #34 contract — the model assumes "
          "diagonal inertia.");

  // Read-only accessors on the model itself for tests + telemetry.
  // The class is not constructible from Python (the Simulator owns
  // the lifecycle); py::class_ with no `init` exposes methods only.
  py::class_<jihad::dynamics::TumbleModel>(mtumble, "TumbleModel")
      .def("is_active", &jihad::dynamics::TumbleModel::is_active,
           "True iff a tumble event has been scheduled AND the "
           "current time has crossed t_start_s (i.e. the body is "
           "tumbling now).")
      .def_property_readonly(
          "angular_rate_rad_s",
          &jihad::dynamics::TumbleModel::angular_rate_rad_s,
          "Current body-frame angular rate (rad/s, 3-vector). "
          "Returns Zero when inert / pre-onset.")
      .def_property_readonly(
          "orientation", &jihad::dynamics::TumbleModel::orientation,
          "Current body-to-world quaternion (Hamilton [w, x, y, z] "
          "as Vector4). Returns IdentityQuat when inert / pre-onset.")
      .def_property_readonly(
          "started", &jihad::dynamics::TumbleModel::started,
          "True iff update() has crossed t_start_s + seeded the "
          "integration state at least once.");

  // ======================================================================
  // J-FAULT.5 — Separation faults submodule (Phase 5: D.4-D.7)
  // ======================================================================
  auto msep = m.def_submodule(
      "separation_faults",
      "J-FAULT.5 — separation-event pathology injection (Phase 5: "
      "D.4 asymmetric_separation + D.5 bolt_failure + D.6 fairing_"
      "failure + D.7 drop_tank_failure). Sub-interface family on "
      "IFaultInjector per Rule #24 open-closed. Hook (a) suppresses "
      "the next separation event when D.5/D.6/D.7 scope-matches the "
      "pending mode; hook (b) applies the D.4 post-separation "
      "angular kick to the state vector's omega slot. The Simulator "
      "owns the manager; the operator authors the 4 PODs via "
      "Pydantic.");

  py::class_<jihad::dynamics::AsymmetricSeparationFault>(
      msep, "AsymmetricSeparationFault")
      .def(py::init<>())
      .def_readwrite("t_start_s",
                     &jihad::dynamics::AsymmetricSeparationFault::t_start_s)
      .def_readwrite(
          "delta_omega_body_x_rad_s",
          &jihad::dynamics::AsymmetricSeparationFault::delta_omega_body_x_rad_s)
      .def_readwrite(
          "delta_omega_body_y_rad_s",
          &jihad::dynamics::AsymmetricSeparationFault::delta_omega_body_y_rad_s)
      .def_readwrite("delta_omega_body_z_rad_s",
                     &jihad::dynamics::AsymmetricSeparationFault::
                         delta_omega_body_z_rad_s);

  py::class_<jihad::dynamics::BoltFailureFault>(msep, "BoltFailureFault")
      .def(py::init<>())
      .def_readwrite("t_start_s",
                     &jihad::dynamics::BoltFailureFault::t_start_s);

  py::class_<jihad::dynamics::FairingFailureFault>(msep, "FairingFailureFault")
      .def(py::init<>())
      .def_readwrite("t_start_s",
                     &jihad::dynamics::FairingFailureFault::t_start_s);

  py::class_<jihad::dynamics::DropTankFailureFault>(msep,
                                                    "DropTankFailureFault")
      .def(py::init<>())
      .def_readwrite("t_start_s",
                     &jihad::dynamics::DropTankFailureFault::t_start_s)
      // J-FAULT.5.WIDER-SWEEP (2026-06-08) — operator-armed
      // lateral CG offset; zero defaults keep Rule #20 bit-exact
      // for every existing test that only sets t_start_s.
      .def_readwrite("cg_offset_y_m",
                     &jihad::dynamics::DropTankFailureFault::cg_offset_y_m)
      .def_readwrite("cg_offset_z_m",
                     &jihad::dynamics::DropTankFailureFault::cg_offset_z_m);

  py::class_<
      jihad::sim::fault_injection::separation_faults::SeparationFaultConfig>(
      msep, "SeparationFaultConfig")
      .def(py::init<>())
      .def_readwrite("asymmetric",
                     &jihad::sim::fault_injection::separation_faults::
                         SeparationFaultConfig::asymmetric)
      .def_readwrite("bolt_failure",
                     &jihad::sim::fault_injection::separation_faults::
                         SeparationFaultConfig::bolt_failure)
      .def_readwrite("fairing_failure",
                     &jihad::sim::fault_injection::separation_faults::
                         SeparationFaultConfig::fairing_failure)
      .def_readwrite("drop_tank_failure",
                     &jihad::sim::fault_injection::separation_faults::
                         SeparationFaultConfig::drop_tank_failure)
      .def("any", &jihad::sim::fault_injection::separation_faults::
                      SeparationFaultConfig::any);

  py::class_<
      jihad::sim::fault_injection::separation_faults::SeparationFaultManager>(
      msep, "SeparationFaultManager")
      .def_property_readonly("asymmetric",
                             &jihad::sim::fault_injection::separation_faults::
                                 SeparationFaultManager::asymmetric,
                             py::return_value_policy::reference_internal)
      .def_property_readonly("bolt_failure",
                             &jihad::sim::fault_injection::separation_faults::
                                 SeparationFaultManager::bolt_failure,
                             py::return_value_policy::reference_internal)
      .def_property_readonly("fairing_failure",
                             &jihad::sim::fault_injection::separation_faults::
                                 SeparationFaultManager::fairing_failure,
                             py::return_value_policy::reference_internal)
      .def_property_readonly("drop_tank_failure",
                             &jihad::sim::fault_injection::separation_faults::
                                 SeparationFaultManager::drop_tank_failure,
                             py::return_value_policy::reference_internal);

  py::class_<jihad::sim::fault_injection::separation_faults::
                 AsymmetricSeparationFaultInjector>(
      msep, "AsymmetricSeparationFaultInjector")
      .def("is_active",
           &jihad::sim::fault_injection::separation_faults::
               AsymmetricSeparationFaultInjector::is_active,
           py::arg("t_now_s"))
      .def_property_readonly("armed",
                             &jihad::sim::fault_injection::separation_faults::
                                 AsymmetricSeparationFaultInjector::armed)
      .def_property_readonly("config",
                             &jihad::sim::fault_injection::separation_faults::
                                 AsymmetricSeparationFaultInjector::config,
                             py::return_value_policy::reference_internal);

  py::class_<
      jihad::sim::fault_injection::separation_faults::BoltFailureFaultInjector>(
      msep, "BoltFailureFaultInjector")
      .def("is_active",
           &jihad::sim::fault_injection::separation_faults::
               BoltFailureFaultInjector::is_active,
           py::arg("t_now_s"))
      .def_property_readonly("suppress_count",
                             &jihad::sim::fault_injection::separation_faults::
                                 BoltFailureFaultInjector::suppress_count)
      .def_property_readonly("config",
                             &jihad::sim::fault_injection::separation_faults::
                                 BoltFailureFaultInjector::config,
                             py::return_value_policy::reference_internal);

  py::class_<jihad::sim::fault_injection::separation_faults::
                 FairingFailureFaultInjector>(msep,
                                              "FairingFailureFaultInjector")
      .def("is_active",
           &jihad::sim::fault_injection::separation_faults::
               FairingFailureFaultInjector::is_active,
           py::arg("t_now_s"))
      .def_property_readonly("suppress_count",
                             &jihad::sim::fault_injection::separation_faults::
                                 FairingFailureFaultInjector::suppress_count)
      .def_property_readonly("config",
                             &jihad::sim::fault_injection::separation_faults::
                                 FairingFailureFaultInjector::config,
                             py::return_value_policy::reference_internal);

  py::class_<jihad::sim::fault_injection::separation_faults::
                 DropTankFailureFaultInjector>(msep,
                                               "DropTankFailureFaultInjector")
      .def("is_active",
           &jihad::sim::fault_injection::separation_faults::
               DropTankFailureFaultInjector::is_active,
           py::arg("t_now_s"))
      .def_property_readonly("suppress_count",
                             &jihad::sim::fault_injection::separation_faults::
                                 DropTankFailureFaultInjector::suppress_count)
      // J-FAULT.5.WIDER-SWEEP (2026-06-08) — expose the one-shot
      // CG offset guard so tests can verify the shift fired exactly
      // once per Monte Carlo trial.
      .def_property_readonly(
          "cg_offset_applied",
          &jihad::sim::fault_injection::separation_faults::
              DropTankFailureFaultInjector::cg_offset_applied)
      .def_property_readonly("config",
                             &jihad::sim::fault_injection::separation_faults::
                                 DropTankFailureFaultInjector::config,
                             py::return_value_policy::reference_internal);

  // ======================================================================
  // J-FAULT.9 (Phase 9 founding, taxonomy H.1-H.4) — FCS fault injection
  // ======================================================================
  //
  // Sibling of `engine` + `separation` submodules. The Python wire is
  // intentionally small: 4 POD fault configs + the FcsFaultConfig bundle
  // + the FcsFaultManager + 4 IFcsFaultInjector subclasses (read-only
  // accessors for diagnostics). The Simulator owns the manager
  // lifecycle via `set_fcs_fault_config` — Python does NOT construct
  // it directly (mirror of every other fault submodule).
  //
  // Rule #6: all 4 fault types + the manager are design_only and
  // never reach the flight binary. Pydantic validators (_FaultWatchdog
  // / _FaultMathNan / _FaultStack / _FaultWcet) enforce envelopes at
  // the boundary; the C++ injector POD takes the validated input.
  //
  // Memory ECC error is intentionally absent — that fault was REMOVED
  // permanently per operator decision 2026-06-19 (host simulator cannot
  // meaningfully simulate a hardware STM32H7 ECC fault).
  auto mfcs = m.def_submodule(
      "fcs_faults",
      "J-FAULT.9 (Phase 9, 2026-06-07) — FCS computer fault injection. "
      "Pydantic _FaultFcs holder authors the 4 operator-visible PODs; "
      "Simulator owns the manager via set_fcs_fault_config.");

  // H.2 enum — which SimSnapshot field gets poisoned
  py::enum_<jihad::sim::fault_injection::fcs_faults::NanTarget>(mfcs,
                                                                "NanTarget")
      .value("Position",
             jihad::sim::fault_injection::fcs_faults::NanTarget::Position)
      .value("Velocity",
             jihad::sim::fault_injection::fcs_faults::NanTarget::Velocity)
      .value("Attitude",
             jihad::sim::fault_injection::fcs_faults::NanTarget::Attitude)
      .value("AngularRate",
             jihad::sim::fault_injection::fcs_faults::NanTarget::AngularRate);

  // H.3 enum — which RTOS task gets killed
  py::enum_<jihad::sim::fault_injection::fcs_faults::StackOverflowTarget>(
      mfcs, "StackOverflowTarget")
      .value("Navigation", jihad::sim::fault_injection::fcs_faults::
                               StackOverflowTarget::Navigation)
      .value("Guidance", jihad::sim::fault_injection::fcs_faults::
                             StackOverflowTarget::Guidance)
      .value(
          "Control",
          jihad::sim::fault_injection::fcs_faults::StackOverflowTarget::Control)
      .value("Allocator", jihad::sim::fault_injection::fcs_faults::
                              StackOverflowTarget::Allocator);

  // H.4 enum — recovery strategy after the WCET violation
  py::enum_<jihad::sim::fault_injection::fcs_faults::WcetMode>(mfcs, "WcetMode")
      .value("Stretch",
             jihad::sim::fault_injection::fcs_faults::WcetMode::Stretch)
      .value("Skip", jihad::sim::fault_injection::fcs_faults::WcetMode::Skip);

  // H.1 — WatchdogTimeoutFault POD (Pattern A — Simulator state reset)
  py::class_<jihad::sim::fault_injection::fcs_faults::WatchdogTimeoutFault>(
      mfcs, "WatchdogTimeoutFault")
      .def(py::init<>())
      .def_readwrite("t_start_s", &jihad::sim::fault_injection::fcs_faults::
                                      WatchdogTimeoutFault::t_start_s)
      .def_readwrite("recovery_delay_s",
                     &jihad::sim::fault_injection::fcs_faults::
                         WatchdogTimeoutFault::recovery_delay_s);

  // H.2 — MathNanFault POD (Pattern B — snapshot state corruption)
  py::class_<jihad::sim::fault_injection::fcs_faults::MathNanFault>(
      mfcs, "MathNanFault")
      .def(py::init<>())
      .def_readwrite(
          "t_start_s",
          &jihad::sim::fault_injection::fcs_faults::MathNanFault::t_start_s)
      .def_readwrite(
          "target",
          &jihad::sim::fault_injection::fcs_faults::MathNanFault::target);

  // H.3 — StackOverflowFault POD (Pattern C — subsystem disable)
  py::class_<jihad::sim::fault_injection::fcs_faults::StackOverflowFault>(
      mfcs, "StackOverflowFault")
      .def(py::init<>())
      .def_readwrite("t_start_s", &jihad::sim::fault_injection::fcs_faults::
                                      StackOverflowFault::t_start_s)
      .def_readwrite(
          "target",
          &jihad::sim::fault_injection::fcs_faults::StackOverflowFault::target)
      .def_readwrite("recovery_ticks",
                     &jihad::sim::fault_injection::fcs_faults::
                         StackOverflowFault::recovery_ticks);

  // H.4 — WcetViolationFault POD (Pattern D — dt perturbation)
  py::class_<jihad::sim::fault_injection::fcs_faults::WcetViolationFault>(
      mfcs, "WcetViolationFault")
      .def(py::init<>())
      .def_readwrite("t_start_s", &jihad::sim::fault_injection::fcs_faults::
                                      WcetViolationFault::t_start_s)
      .def_readwrite("delay_factor", &jihad::sim::fault_injection::fcs_faults::
                                         WcetViolationFault::delay_factor)
      .def_readwrite("affected_ticks",
                     &jihad::sim::fault_injection::fcs_faults::
                         WcetViolationFault::affected_ticks)
      .def_readwrite(
          "mode",
          &jihad::sim::fault_injection::fcs_faults::WcetViolationFault::mode);

  py::class_<jihad::sim::fault_injection::fcs_faults::FcsFaultConfig>(
      mfcs, "FcsFaultConfig")
      .def(py::init<>())
      .def_readwrite("watchdog_timeout",
                     &jihad::sim::fault_injection::fcs_faults::FcsFaultConfig::
                         watchdog_timeout)
      .def_readwrite(
          "math_nan",
          &jihad::sim::fault_injection::fcs_faults::FcsFaultConfig::math_nan)
      .def_readwrite("stack_overflow",
                     &jihad::sim::fault_injection::fcs_faults::FcsFaultConfig::
                         stack_overflow)
      .def_readwrite("wcet_violation",
                     &jihad::sim::fault_injection::fcs_faults::FcsFaultConfig::
                         wcet_violation)
      .def("any", &jihad::sim::fault_injection::fcs_faults::FcsFaultConfig::any,
           "True if any FCS fault is configured.");

  py::class_<jihad::sim::fault_injection::fcs_faults::FcsFaultManager>(
      mfcs, "FcsFaultManager")
      .def_property_readonly("watchdog_timeout",
                             &jihad::sim::fault_injection::fcs_faults::
                                 FcsFaultManager::watchdog_timeout,
                             py::return_value_policy::reference_internal)
      .def_property_readonly(
          "math_nan",
          &jihad::sim::fault_injection::fcs_faults::FcsFaultManager::math_nan,
          py::return_value_policy::reference_internal)
      .def_property_readonly("stack_overflow",
                             &jihad::sim::fault_injection::fcs_faults::
                                 FcsFaultManager::stack_overflow,
                             py::return_value_policy::reference_internal)
      .def_property_readonly("wcet_violation",
                             &jihad::sim::fault_injection::fcs_faults::
                                 FcsFaultManager::wcet_violation,
                             py::return_value_policy::reference_internal);

  // Read-only accessors per injector for diagnostics + tests
  py::class_<
      jihad::sim::fault_injection::fcs_faults::WatchdogTimeoutFaultInjector>(
      mfcs, "WatchdogTimeoutFaultInjector")
      .def("is_active",
           &jihad::sim::fault_injection::fcs_faults::
               WatchdogTimeoutFaultInjector::is_active,
           py::arg("t_now_s"))
      .def_property_readonly("has_fired",
                             &jihad::sim::fault_injection::fcs_faults::
                                 WatchdogTimeoutFaultInjector::has_fired)
      .def_property_readonly("cfg",
                             &jihad::sim::fault_injection::fcs_faults::
                                 WatchdogTimeoutFaultInjector::cfg,
                             py::return_value_policy::reference_internal);

  py::class_<jihad::sim::fault_injection::fcs_faults::MathNanFaultInjector>(
      mfcs, "MathNanFaultInjector")
      .def("is_active",
           &jihad::sim::fault_injection::fcs_faults::MathNanFaultInjector::
               is_active,
           py::arg("t_now_s"))
      .def_property_readonly("has_fired",
                             &jihad::sim::fault_injection::fcs_faults::
                                 MathNanFaultInjector::has_fired)
      .def_property_readonly(
          "cfg",
          &jihad::sim::fault_injection::fcs_faults::MathNanFaultInjector::cfg,
          py::return_value_policy::reference_internal);

  py::class_<
      jihad::sim::fault_injection::fcs_faults::StackOverflowFaultInjector>(
      mfcs, "StackOverflowFaultInjector")
      .def("is_active",
           &jihad::sim::fault_injection::fcs_faults::
               StackOverflowFaultInjector::is_active,
           py::arg("t_now_s"))
      .def_property_readonly("has_fired",
                             &jihad::sim::fault_injection::fcs_faults::
                                 StackOverflowFaultInjector::has_fired)
      .def_property_readonly("cfg",
                             &jihad::sim::fault_injection::fcs_faults::
                                 StackOverflowFaultInjector::cfg,
                             py::return_value_policy::reference_internal);

  py::class_<
      jihad::sim::fault_injection::fcs_faults::WcetViolationFaultInjector>(
      mfcs, "WcetViolationFaultInjector")
      .def("is_active",
           &jihad::sim::fault_injection::fcs_faults::
               WcetViolationFaultInjector::is_active,
           py::arg("t_now_s"))
      .def_property_readonly("ticks_perturbed",
                             &jihad::sim::fault_injection::fcs_faults::
                                 WcetViolationFaultInjector::ticks_perturbed)
      .def_property_readonly("cfg",
                             &jihad::sim::fault_injection::fcs_faults::
                                 WcetViolationFaultInjector::cfg,
                             py::return_value_policy::reference_internal);

  // ======================================================================
  // J-FAULT.7 — Communications fault submodule
  // ======================================================================
  // Exposes the 5 communications fault PODs (F.1 can_bus_drop + F.2
  // uart_corruption + F.3 telemetry_loss + F.4 gps_spoofing + F.5
  // gps_jamming) + the CommsFaultManager + 5 ICommsFaultInjector
  // subclasses (read-only diagnostic accessors). Mirror of the FCS
  // submodule pattern. Rule #14 schema parity: the Python Pydantic
  // side mirrors these field names + bounds exactly via
  // `comms_resolver.build_comms_fault_config`.
  auto mcomms = m.def_submodule(
      "comms_faults", "Communications fault injection (F.1-F.5). J-FAULT.7.");

  // F.3 — TelemetryChannel enum (Rest / Ws / Both)
  py::enum_<jihad::sim::fault_injection::comms_faults::TelemetryChannel>(
      mcomms, "TelemetryChannel")
      .value("Rest",
             jihad::sim::fault_injection::comms_faults::TelemetryChannel::Rest)
      .value("Ws",
             jihad::sim::fault_injection::comms_faults::TelemetryChannel::Ws)
      .value("Both",
             jihad::sim::fault_injection::comms_faults::TelemetryChannel::Both);

  // F.1 — CanBusDropFault POD
  py::class_<jihad::sim::fault_injection::comms_faults::CanBusDropFault>(
      mcomms, "CanBusDropFault")
      .def(py::init<>())
      .def_readwrite("t_start_s", &jihad::sim::fault_injection::comms_faults::
                                      CanBusDropFault::t_start_s)
      .def_readwrite(
          "t_end_s",
          &jihad::sim::fault_injection::comms_faults::CanBusDropFault::t_end_s)
      .def_readwrite(
          "bus_id",
          &jihad::sim::fault_injection::comms_faults::CanBusDropFault::bus_id);

  // F.2 — UartCorruptionFault POD
  py::class_<jihad::sim::fault_injection::comms_faults::UartCorruptionFault>(
      mcomms, "UartCorruptionFault")
      .def(py::init<>())
      .def_readwrite("t_start_s", &jihad::sim::fault_injection::comms_faults::
                                      UartCorruptionFault::t_start_s)
      .def_readwrite("t_end_s", &jihad::sim::fault_injection::comms_faults::
                                    UartCorruptionFault::t_end_s)
      .def_readwrite("uart_id", &jihad::sim::fault_injection::comms_faults::
                                    UartCorruptionFault::uart_id)
      .def_readwrite("corruption_prob",
                     &jihad::sim::fault_injection::comms_faults::
                         UartCorruptionFault::corruption_prob);

  // F.3 — TelemetryLossFault POD
  py::class_<jihad::sim::fault_injection::comms_faults::TelemetryLossFault>(
      mcomms, "TelemetryLossFault")
      .def(py::init<>())
      .def_readwrite("t_start_s", &jihad::sim::fault_injection::comms_faults::
                                      TelemetryLossFault::t_start_s)
      .def_readwrite("t_end_s", &jihad::sim::fault_injection::comms_faults::
                                    TelemetryLossFault::t_end_s)
      .def_readwrite("channel", &jihad::sim::fault_injection::comms_faults::
                                    TelemetryLossFault::channel);

  // F.4 — GpsSpoofingFault POD
  py::class_<jihad::sim::fault_injection::comms_faults::GpsSpoofingFault>(
      mcomms, "GpsSpoofingFault")
      .def(py::init<>())
      .def_readwrite("t_start_s", &jihad::sim::fault_injection::comms_faults::
                                      GpsSpoofingFault::t_start_s)
      .def_readwrite(
          "t_end_s",
          &jihad::sim::fault_injection::comms_faults::GpsSpoofingFault::t_end_s)
      .def_readwrite("delta_lat_deg",
                     &jihad::sim::fault_injection::comms_faults::
                         GpsSpoofingFault::delta_lat_deg)
      .def_readwrite("delta_lon_deg",
                     &jihad::sim::fault_injection::comms_faults::
                         GpsSpoofingFault::delta_lon_deg)
      .def_readwrite("delta_alt_m", &jihad::sim::fault_injection::comms_faults::
                                        GpsSpoofingFault::delta_alt_m);

  // F.5 — GpsJammingFault POD
  py::class_<jihad::sim::fault_injection::comms_faults::GpsJammingFault>(
      mcomms, "GpsJammingFault")
      .def(py::init<>())
      .def_readwrite("t_start_s", &jihad::sim::fault_injection::comms_faults::
                                      GpsJammingFault::t_start_s)
      .def_readwrite(
          "t_end_s",
          &jihad::sim::fault_injection::comms_faults::GpsJammingFault::t_end_s)
      .def_readwrite("jamming_strength",
                     &jihad::sim::fault_injection::comms_faults::
                         GpsJammingFault::jamming_strength);

  // CommsFaultConfig holder + CommsFaultManager
  py::class_<jihad::sim::fault_injection::comms_faults::CommsFaultConfig>(
      mcomms, "CommsFaultConfig")
      .def(py::init<>())
      .def_readwrite("can_bus_drop",
                     &jihad::sim::fault_injection::comms_faults::
                         CommsFaultConfig::can_bus_drop)
      .def_readwrite("uart_corruption",
                     &jihad::sim::fault_injection::comms_faults::
                         CommsFaultConfig::uart_corruption)
      .def_readwrite("telemetry_loss",
                     &jihad::sim::fault_injection::comms_faults::
                         CommsFaultConfig::telemetry_loss)
      .def_readwrite("gps_spoofing",
                     &jihad::sim::fault_injection::comms_faults::
                         CommsFaultConfig::gps_spoofing)
      .def_readwrite("gps_jamming", &jihad::sim::fault_injection::comms_faults::
                                        CommsFaultConfig::gps_jamming)
      .def("any",
           &jihad::sim::fault_injection::comms_faults::CommsFaultConfig::any);

  py::class_<jihad::sim::fault_injection::comms_faults::CommsFaultManager>(
      mcomms, "CommsFaultManager")
      .def("is_can_bus_down",
           &jihad::sim::fault_injection::comms_faults::CommsFaultManager::
               is_can_bus_down,
           py::arg("t_now_s"))
      .def("is_telemetry_down",
           &jihad::sim::fault_injection::comms_faults::CommsFaultManager::
               is_telemetry_down,
           py::arg("t_now_s"))
      .def("telemetry_channel", &jihad::sim::fault_injection::comms_faults::
                                    CommsFaultManager::telemetry_channel)
      .def("is_gps_jammed",
           &jihad::sim::fault_injection::comms_faults::CommsFaultManager::
               is_gps_jammed,
           py::arg("t_now_s"))
      .def_property_readonly(
          "seed",
          &jihad::sim::fault_injection::comms_faults::CommsFaultManager::seed);

  // ======================================================================
  // J-FAULT.8 — Power fault submodule
  // ======================================================================
  // Exposes the 3 power fault PODs (G.1 battery_sag + G.2
  // bus_undervoltage + G.3 power_surge) + the PowerFaultManager.
  // No RNG by design (deterministic dispatch — Rule #20).
  auto mpower = m.def_submodule("power_faults",
                                "Power fault injection (G.1-G.3). J-FAULT.8.");

  // G.1 — BatterySagFault POD
  py::class_<jihad::sim::fault_injection::power_faults::BatterySagFault>(
      mpower, "BatterySagFault")
      .def(py::init<>())
      .def_readwrite("t_start_s", &jihad::sim::fault_injection::power_faults::
                                      BatterySagFault::t_start_s)
      .def_readwrite(
          "t_end_s",
          &jihad::sim::fault_injection::power_faults::BatterySagFault::t_end_s)
      .def_readwrite("v_start_V", &jihad::sim::fault_injection::power_faults::
                                      BatterySagFault::v_start_V)
      .def_readwrite(
          "v_end_V",
          &jihad::sim::fault_injection::power_faults::BatterySagFault::v_end_V)
      .def_readwrite("cells_failed",
                     &jihad::sim::fault_injection::power_faults::
                         BatterySagFault::cells_failed);

  // G.2 — BusUndervoltageFault POD
  py::class_<jihad::sim::fault_injection::power_faults::BusUndervoltageFault>(
      mpower, "BusUndervoltageFault")
      .def(py::init<>())
      .def_readwrite("t_start_s", &jihad::sim::fault_injection::power_faults::
                                      BusUndervoltageFault::t_start_s)
      .def_readwrite("t_end_s", &jihad::sim::fault_injection::power_faults::
                                    BusUndervoltageFault::t_end_s)
      .def_readwrite("v_brownout_V",
                     &jihad::sim::fault_injection::power_faults::
                         BusUndervoltageFault::v_brownout_V);

  // G.3 — PowerSurgeFault POD
  py::class_<jihad::sim::fault_injection::power_faults::PowerSurgeFault>(
      mpower, "PowerSurgeFault")
      .def(py::init<>())
      .def_readwrite("t_start_s", &jihad::sim::fault_injection::power_faults::
                                      PowerSurgeFault::t_start_s)
      .def_readwrite("duration_s", &jihad::sim::fault_injection::power_faults::
                                       PowerSurgeFault::duration_s)
      .def_readwrite("surge_magnitude_V",
                     &jihad::sim::fault_injection::power_faults::
                         PowerSurgeFault::surge_magnitude_V);

  // PowerFaultConfig holder + PowerFaultManager
  py::class_<jihad::sim::fault_injection::power_faults::PowerFaultConfig>(
      mpower, "PowerFaultConfig")
      .def(py::init<>())
      .def_readwrite("battery_sag", &jihad::sim::fault_injection::power_faults::
                                        PowerFaultConfig::battery_sag)
      .def_readwrite("bus_undervoltage",
                     &jihad::sim::fault_injection::power_faults::
                         PowerFaultConfig::bus_undervoltage)
      .def_readwrite("power_surge", &jihad::sim::fault_injection::power_faults::
                                        PowerFaultConfig::power_surge)
      .def("any",
           &jihad::sim::fault_injection::power_faults::PowerFaultConfig::any);

  py::class_<jihad::sim::fault_injection::power_faults::PowerFaultManager>(
      mpower, "PowerFaultManager")
      .def_property_readonly("bus_voltage_V",
                             &jihad::sim::fault_injection::power_faults::
                                 PowerFaultManager::bus_voltage_V)
      .def("is_brownout",
           &jihad::sim::fault_injection::power_faults::PowerFaultManager::
               is_brownout,
           py::arg("threshold_V") = 9.6)
      .def_property_readonly("nominal_bus_voltage_V",
                             &jihad::sim::fault_injection::power_faults::
                                 PowerFaultManager::nominal_bus_voltage_V)
      .def("set_nominal_bus_voltage_V",
           &jihad::sim::fault_injection::power_faults::PowerFaultManager::
               set_nominal_bus_voltage_V,
           py::arg("v"));

  // ======================================================================
  // J-FAULT.10 — Environment fault submodule
  // ======================================================================
  // Exposes the 4 environment fault PODs (I.1 wind_gust + I.2
  // thermal_layer + I.3 emi_interference + I.4 solar_flare) + the
  // EnvironmentFaultManager. Zero RNG by design (deterministic
  // atmospheric perturbations — Rule #20).
  auto menv =
      m.def_submodule("environment_faults",
                      "Environment fault injection (I.1-I.4). J-FAULT.10.");

  // I.3 — SensorChannel enum (Imu/Gps/Mag/Baro/Pitot/All)
  py::enum_<jihad::sim::fault_injection::environment_faults::SensorChannel>(
      menv, "SensorChannel")
      .value(
          "Imu",
          jihad::sim::fault_injection::environment_faults::SensorChannel::Imu)
      .value(
          "Gps",
          jihad::sim::fault_injection::environment_faults::SensorChannel::Gps)
      .value(
          "Mag",
          jihad::sim::fault_injection::environment_faults::SensorChannel::Mag)
      .value(
          "Baro",
          jihad::sim::fault_injection::environment_faults::SensorChannel::Baro)
      .value(
          "Pitot",
          jihad::sim::fault_injection::environment_faults::SensorChannel::Pitot)
      .value(
          "All",
          jihad::sim::fault_injection::environment_faults::SensorChannel::All);

  // I.1 — WindGustFault POD
  py::class_<jihad::sim::fault_injection::environment_faults::WindGustFault>(
      menv, "WindGustFault")
      .def(py::init<>())
      .def_readwrite("t_start_s",
                     &jihad::sim::fault_injection::environment_faults::
                         WindGustFault::t_start_s)
      .def_readwrite("duration_s",
                     &jihad::sim::fault_injection::environment_faults::
                         WindGustFault::duration_s)
      .def_readwrite("gust_north_mps",
                     &jihad::sim::fault_injection::environment_faults::
                         WindGustFault::gust_north_mps)
      .def_readwrite("gust_east_mps",
                     &jihad::sim::fault_injection::environment_faults::
                         WindGustFault::gust_east_mps)
      .def_readwrite("gust_down_mps",
                     &jihad::sim::fault_injection::environment_faults::
                         WindGustFault::gust_down_mps);

  // I.2 — ThermalLayerFault POD
  py::class_<
      jihad::sim::fault_injection::environment_faults::ThermalLayerFault>(
      menv, "ThermalLayerFault")
      .def(py::init<>())
      .def_readwrite("t_start_s",
                     &jihad::sim::fault_injection::environment_faults::
                         ThermalLayerFault::t_start_s)
      .def_readwrite("duration_s",
                     &jihad::sim::fault_injection::environment_faults::
                         ThermalLayerFault::duration_s)
      .def_readwrite("transition_altitude_m",
                     &jihad::sim::fault_injection::environment_faults::
                         ThermalLayerFault::transition_altitude_m)
      .def_readwrite("density_multiplier",
                     &jihad::sim::fault_injection::environment_faults::
                         ThermalLayerFault::density_multiplier);

  // I.3 — EmiInterferenceFault POD
  py::class_<
      jihad::sim::fault_injection::environment_faults::EmiInterferenceFault>(
      menv, "EmiInterferenceFault")
      .def(py::init<>())
      .def_readwrite("t_start_s",
                     &jihad::sim::fault_injection::environment_faults::
                         EmiInterferenceFault::t_start_s)
      .def_readwrite("t_end_s",
                     &jihad::sim::fault_injection::environment_faults::
                         EmiInterferenceFault::t_end_s)
      .def_readwrite("channel",
                     &jihad::sim::fault_injection::environment_faults::
                         EmiInterferenceFault::channel)
      .def_readwrite("noise_floor_dB",
                     &jihad::sim::fault_injection::environment_faults::
                         EmiInterferenceFault::noise_floor_dB);

  // I.4 — SolarFlareFault POD
  py::class_<jihad::sim::fault_injection::environment_faults::SolarFlareFault>(
      menv, "SolarFlareFault")
      .def(py::init<>())
      .def_readwrite("t_start_s",
                     &jihad::sim::fault_injection::environment_faults::
                         SolarFlareFault::t_start_s)
      .def_readwrite("duration_s",
                     &jihad::sim::fault_injection::environment_faults::
                         SolarFlareFault::duration_s)
      .def_readwrite("severity",
                     &jihad::sim::fault_injection::environment_faults::
                         SolarFlareFault::severity);

  // EnvironmentFaultConfig holder
  py::class_<
      jihad::sim::fault_injection::environment_faults::EnvironmentFaultConfig>(
      menv, "EnvironmentFaultConfig")
      .def(py::init<>())
      .def_readwrite("wind_gust",
                     &jihad::sim::fault_injection::environment_faults::
                         EnvironmentFaultConfig::wind_gust)
      .def_readwrite("thermal_layer",
                     &jihad::sim::fault_injection::environment_faults::
                         EnvironmentFaultConfig::thermal_layer)
      .def_readwrite("emi_interference",
                     &jihad::sim::fault_injection::environment_faults::
                         EnvironmentFaultConfig::emi_interference)
      .def_readwrite("solar_flare",
                     &jihad::sim::fault_injection::environment_faults::
                         EnvironmentFaultConfig::solar_flare)
      .def("any", &jihad::sim::fault_injection::environment_faults::
                      EnvironmentFaultConfig::any);

  // EnvironmentFaultManager (Simulator-owned, const accessors only)
  py::class_<
      jihad::sim::fault_injection::environment_faults::EnvironmentFaultManager>(
      menv, "EnvironmentFaultManager")
      .def("density_multiplier",
           &jihad::sim::fault_injection::environment_faults::
               EnvironmentFaultManager::density_multiplier,
           py::arg("t_now_s"), py::arg("altitude_m"))
      .def("is_sensor_jammed",
           &jihad::sim::fault_injection::environment_faults::
               EnvironmentFaultManager::is_sensor_jammed,
           py::arg("t_now_s"), py::arg("channel"))
      .def("is_solar_event_active",
           &jihad::sim::fault_injection::environment_faults::
               EnvironmentFaultManager::is_solar_event_active,
           py::arg("t_now_s"))
      .def("solar_severity",
           &jihad::sim::fault_injection::environment_faults::
               EnvironmentFaultManager::solar_severity,
           py::arg("t_now_s"))
      .def_property_readonly(
          "wind_gust_application_count",
          &jihad::sim::fault_injection::environment_faults::
              EnvironmentFaultManager::wind_gust_application_count);

  // ======================================================================
  // Aerodynamics submodule
  // ======================================================================
  auto maero =
      m.def_submodule("aerodynamics", "6-DOF aerodynamic forces & moments.");

  py::enum_<jihad::dynamics::FinConfig>(maero, "FinConfig")
      .value("X", jihad::dynamics::FinConfig::X)
      .value("Plus", jihad::dynamics::FinConfig::Plus);

  py::enum_<jihad::dynamics::FinLocation>(maero, "FinLocation")
      .value("Tail", jihad::dynamics::FinLocation::Tail)
      .value("Canard", jihad::dynamics::FinLocation::Canard)
      .value("Both", jihad::dynamics::FinLocation::Both);

  py::enum_<jihad::dynamics::DampingUnits>(maero, "DampingUnits")
      .value("PerRad", jihad::dynamics::DampingUnits::PerRad)
      .value("PerDeg", jihad::dynamics::DampingUnits::PerDeg);

  py::enum_<jihad::dynamics::DampingRateReference>(maero,
                                                   "DampingRateReference")
      .value("CoordinateRelative",
             jihad::dynamics::DampingRateReference::CoordinateRelative)
      .value("Inertial", jihad::dynamics::DampingRateReference::Inertial);

  py::enum_<jihad::dynamics::LowMachTablePolicy>(maero, "LowMachTablePolicy")
      .value("HoldLowestSlice",
             jihad::dynamics::LowMachTablePolicy::HoldLowestSlice)
      .value(
          "LinearExtrapolateFirstInterval",
          jihad::dynamics::LowMachTablePolicy::LinearExtrapolateFirstInterval);

  py::enum_<jihad::dynamics::StaticAlphaTablePolicy>(
      maero, "StaticAlphaTablePolicy")
      .value("HoldAuthoredEnvelope",
             jihad::dynamics::StaticAlphaTablePolicy::HoldAuthoredEnvelope)
      .value(
          "LinearExtrapolateBoundaryIntervals",
          jihad::dynamics::StaticAlphaTablePolicy::
              LinearExtrapolateBoundaryIntervals);

  py::enum_<jihad::dynamics::SideslipAnglePolicy>(
      maero, "SideslipAnglePolicy")
      .value("ThreeDimensionalVelocity",
             jihad::dynamics::SideslipAnglePolicy::
                 ThreeDimensionalVelocity)
      .value("AxialYawPlane",
             jihad::dynamics::SideslipAnglePolicy::AxialYawPlane);

  py::enum_<jihad::dynamics::ForceApplicationPolicy>(
      maero, "ForceApplicationPolicy")
      .value("CrossflowEnergyGuard",
             jihad::dynamics::ForceApplicationPolicy::CrossflowEnergyGuard)
      .value("DirectBodyCoefficients",
             jihad::dynamics::ForceApplicationPolicy::DirectBodyCoefficients);

  py::enum_<jihad::dynamics::CAAnglePolicy>(maero, "CAAnglePolicy")
      .value("TotalAngle", jihad::dynamics::CAAnglePolicy::TotalAngle)
      .value("PitchPlaneAlpha",
             jihad::dynamics::CAAnglePolicy::PitchPlaneAlpha);

  py::enum_<jihad::dynamics::CAReynoldsCoordinate>(maero,
                                                   "CAReynoldsCoordinate")
      .value("Dimensionless",
             jihad::dynamics::CAReynoldsCoordinate::Dimensionless)
      .value("RhoVelocityOverMuPerMeter",
             jihad::dynamics::CAReynoldsCoordinate::RhoVelocityOverMuPerMeter);

  // F-AERO-1 (J-R-AERO-1) — Out-of-range policy enum (Rule #13/#36).
  py::enum_<jihad::dynamics::BoundedGridInterpolator::OutOfRangePolicy>(
      maero, "OutOfRangePolicy")
      .value("Clamp",
             jihad::dynamics::BoundedGridInterpolator::OutOfRangePolicy::Clamp)
      .value("ClampAndCount", jihad::dynamics::BoundedGridInterpolator::
                                  OutOfRangePolicy::ClampAndCount)
      .value(
          "Reject",
          jihad::dynamics::BoundedGridInterpolator::OutOfRangePolicy::Reject);

  py::class_<jihad::dynamics::BoundedGridInterpolator>(
      maero, "BoundedGridInterpolator")
      .def(py::init<std::vector<std::vector<double>>, std::vector<double>>(),
           py::arg("axes"), py::arg("values"))
      .def("__call__", [](const jihad::dynamics::BoundedGridInterpolator &self,
                          const std::vector<double> &xi) { return self(xi); })
      .def_property_readonly("ndim",
                             &jihad::dynamics::BoundedGridInterpolator::ndim)
      .def_property_readonly("axes",
                             &jihad::dynamics::BoundedGridInterpolator::axes)
      .def_property_readonly("values",
                             &jihad::dynamics::BoundedGridInterpolator::values)
      .def("axis_min", &jihad::dynamics::BoundedGridInterpolator::axis_min,
           py::arg("i"))
      .def("axis_max", &jihad::dynamics::BoundedGridInterpolator::axis_max,
           py::arg("i"))
      // F-AERO-1 (J-R-AERO-1) — out-of-range diagnostics.
      .def("set_out_of_range_policy",
           &jihad::dynamics::BoundedGridInterpolator::set_out_of_range_policy,
           py::arg("policy"))
      .def_property_readonly(
          "out_of_range_policy",
          &jihad::dynamics::BoundedGridInterpolator::out_of_range_policy)
      .def_property_readonly(
          "out_of_range_count",
          &jihad::dynamics::BoundedGridInterpolator::out_of_range_count)
      .def("reset_out_of_range_count",
           &jihad::dynamics::BoundedGridInterpolator::reset_out_of_range_count);

  py::class_<jihad::dynamics::AeroState>(maero, "AeroState")
      .def_readonly("forces", &jihad::dynamics::AeroState::forces)
      .def_readonly("moments", &jihad::dynamics::AeroState::moments)
      .def_readonly("alpha", &jihad::dynamics::AeroState::alpha)
      .def_readonly("beta", &jihad::dynamics::AeroState::beta)
      .def_readonly("alpha_total", &jihad::dynamics::AeroState::alpha_total)
      .def_readonly("mach", &jihad::dynamics::AeroState::mach)
      .def_readonly("mach_raw", &jihad::dynamics::AeroState::mach_raw)
      .def_readonly("reynolds", &jihad::dynamics::AeroState::reynolds)
      .def_readonly("CA", &jihad::dynamics::AeroState::CA)
      .def_readonly("CN", &jihad::dynamics::AeroState::CN)
      .def_readonly("CM", &jihad::dynamics::AeroState::CM)
      .def_readonly("CM_static", &jihad::dynamics::AeroState::CM_static)
      .def_readonly("CM_damping", &jihad::dynamics::AeroState::CM_damping)
      .def_readonly("CY", &jihad::dynamics::AeroState::CY)
      .def_readonly("Cn", &jihad::dynamics::AeroState::Cn)
      .def_readonly("Cl", &jihad::dynamics::AeroState::Cl)
      .def_readonly("fin_drag", &jihad::dynamics::AeroState::fin_drag)
      // J-CATALOG-WIRE.2.B-CPP — per-fin hinge-moment coefficient (servo
      // torque envelope). NOT a body moment.
      .def_readonly("hinge_moment_coeff",
                    &jihad::dynamics::AeroState::hinge_moment_coeff)
      .def_readonly("CN_control", &jihad::dynamics::AeroState::CN_control)
      .def_readonly("CM_control", &jihad::dynamics::AeroState::CM_control)
      .def_readonly("CM_reference_transfer",
                    &jihad::dynamics::AeroState::CM_reference_transfer)
      .def_readonly("CY_control", &jihad::dynamics::AeroState::CY_control)
      .def_readonly("Cn_control", &jihad::dynamics::AeroState::Cn_control)
      .def_readonly("M_roll", &jihad::dynamics::AeroState::M_roll)
      .def_readonly("M_pitch", &jihad::dynamics::AeroState::M_pitch)
      .def_readonly("M_yaw", &jihad::dynamics::AeroState::M_yaw);

  py::class_<jihad::dynamics::AerodynamicsModel,
             std::shared_ptr<jihad::dynamics::AerodynamicsModel>>(
      maero, "AerodynamicsModel")
      .def(
          py::init(
              [](double S_ref, double L_ref, double D_body,
                 jihad::dynamics::BoundedGridInterpolator ca,
                 bool ca_has_reynolds,
                 jihad::dynamics::CAReynoldsCoordinate ca_reynolds_coordinate,
                 jihad::dynamics::BoundedGridInterpolator cn,
                 jihad::dynamics::BoundedGridInterpolator cm,
                 std::optional<jihad::dynamics::BoundedGridInterpolator> cmq,
                 std::optional<jihad::dynamics::BoundedGridInterpolator> cnq,
                 std::optional<jihad::dynamics::BoundedGridInterpolator> clp,
                 std::optional<jihad::dynamics::BoundedGridInterpolator> clnr,
                 std::optional<jihad::dynamics::BoundedGridInterpolator> cyr,
                 std::optional<jihad::dynamics::BoundedGridInterpolator>
                     cn_delta,
                 std::optional<jihad::dynamics::BoundedGridInterpolator>
                     cm_delta,
                 std::optional<jihad::dynamics::BoundedGridInterpolator>
                     cd_delta,
                 std::optional<jihad::dynamics::BoundedGridInterpolator>
                     cll_roll,
                 // J-CATALOG-WIRE.2.B-CPP — fin Cl_d / CH_d 2-D tables.
                 std::optional<jihad::dynamics::BoundedGridInterpolator>
                     cll_delta_2d,
                 std::optional<jihad::dynamics::BoundedGridInterpolator>
                     ch_delta_2d,
                 std::optional<jihad::dynamics::BoundedGridInterpolator>
                     ca_motor_off,
                 std::optional<jihad::dynamics::BoundedGridInterpolator>
                     launcher_support_caa,
                 double CMq_default, double Cnq_default, double Clp_default,
                 double CA_motor_multiplier, double CA_multiplier,
                 double CN_multiplier, double CM_multiplier,
                 // Phase 16 K Tier-2 — 10 new aero MC dispersion multipliers.
                 // Magnus_multiplier is captured-but-inert (Magnus moment lives
                 // in SpinStabilizationModel, not in this compute path — wiring
                 // deferred to J-FAULT.16.K-MAGNUS-WIRE). The other 9 are wired
                 // in AerodynamicsModel::compute_state. Defaults (1.0/0.0) keep
                 // every existing run bit-exact (Rule #20).
                 double CY_multiplier, double Clp_multiplier,
                 double Cnr_multiplier, double CN_delta_multiplier,
                 double CM_delta_multiplier, double CP_shift_m,
                 double Magnus_multiplier, double base_drag_multiplier,
                 double compressibility_multiplier,
                 double fin_effectiveness_multiplier, double wing_cn0_incidence,
                 double wing_cm0_incidence, bool compute_fin_drag,
                 bool negate_Cnq, jihad::dynamics::DampingUnits damping_units,
                 jihad::dynamics::DampingRateReference damping_rate_reference,
                 std::array<int, 4> fin_channel_mapping,
                 jihad::dynamics::FinConfig fin_config,
                 jihad::dynamics::FinLocation fin_location, int n_fins,
                 std::optional<double> moment_reference_point,
                 jihad::dynamics::LowMachTablePolicy low_mach_table_policy,
                 jihad::dynamics::StaticAlphaTablePolicy
                     static_alpha_table_policy,
                 jihad::dynamics::ForceApplicationPolicy
                     force_application_policy,
                 jihad::dynamics::CAAnglePolicy ca_angle_policy,
                 bool apply_high_mach_correction,
                 double high_mach_cone_half_angle_deg,
                 std::optional<double> mach_high_correction_crossover,
                 jihad::dynamics::SideslipAnglePolicy
                     sideslip_angle_policy) {
                jihad::dynamics::AerodynamicsConfig cfg;
                cfg.S_ref = S_ref;
                cfg.L_ref = L_ref;
                cfg.D_body = D_body;
                cfg.ca_reynolds_coordinate = ca_reynolds_coordinate;
                cfg.CMq_default = CMq_default;
                cfg.Cnq_default = Cnq_default;
                cfg.Clp_default = Clp_default;
                cfg.CA_motor_multiplier = CA_motor_multiplier;
                cfg.CA_multiplier = CA_multiplier;
                cfg.CN_multiplier = CN_multiplier;
                cfg.CM_multiplier = CM_multiplier;
                // Phase 16 K Tier-2 — 10 new aero dispersion multipliers.
                cfg.CY_multiplier = CY_multiplier;
                cfg.Clp_multiplier = Clp_multiplier;
                cfg.Cnr_multiplier = Cnr_multiplier;
                cfg.CN_delta_multiplier = CN_delta_multiplier;
                cfg.CM_delta_multiplier = CM_delta_multiplier;
                cfg.CP_shift_m = CP_shift_m;
                cfg.Magnus_multiplier = Magnus_multiplier;
                cfg.base_drag_multiplier = base_drag_multiplier;
                cfg.compressibility_multiplier = compressibility_multiplier;
                cfg.fin_effectiveness_multiplier = fin_effectiveness_multiplier;
                cfg.wing_cn0_incidence = wing_cn0_incidence;
                cfg.wing_cm0_incidence = wing_cm0_incidence;
                cfg.compute_fin_drag = compute_fin_drag;
                cfg.negate_Cnq = negate_Cnq;
                cfg.damping_units = damping_units;
                cfg.damping_rate_reference = damping_rate_reference;
                // R3.8.7 — hypersonic / real-gas correction toggle.
                cfg.apply_high_mach_correction = apply_high_mach_correction;
                cfg.high_mach_cone_half_angle_deg =
                    high_mach_cone_half_angle_deg;
                cfg.mach_high_correction_crossover =
                    mach_high_correction_crossover;
                cfg.fin_channel_mapping = fin_channel_mapping;
                cfg.fin_config = fin_config;
                cfg.fin_location = fin_location;
                cfg.n_fins = n_fins;
                cfg.moment_reference_point = moment_reference_point;
                cfg.low_mach_table_policy = low_mach_table_policy;
                cfg.static_alpha_table_policy = static_alpha_table_policy;
                cfg.force_application_policy = force_application_policy;
                cfg.ca_angle_policy = ca_angle_policy;
                cfg.sideslip_angle_policy = sideslip_angle_policy;
                jihad::dynamics::AeroTables t;
                t.ca = std::move(ca);
                t.ca_motor_off = std::move(ca_motor_off);
                t.ca_has_reynolds = ca_has_reynolds;
                t.launcher_support_caa =
                    std::move(launcher_support_caa);
                t.cn = std::move(cn);
                t.cm = std::move(cm);
                t.cmq = std::move(cmq);
                t.cnq = std::move(cnq);
                t.clp = std::move(clp);
                t.clnr = std::move(clnr);
                t.cyr = std::move(cyr);
                t.cn_delta = std::move(cn_delta);
                t.cm_delta = std::move(cm_delta);
                t.cd_delta = std::move(cd_delta);
                t.cll_roll = std::move(cll_roll);
                t.cll_delta_2d = std::move(cll_delta_2d);
                t.ch_delta_2d = std::move(ch_delta_2d);
                if (t.cn_delta.has_value()) {
                  t.fin_effectiveness_3d = (t.cn_delta->ndim() == 3);
                }
                return jihad::dynamics::AerodynamicsModel(std::move(cfg),
                                                          std::move(t));
              }),
          py::arg("S_ref"), py::arg("L_ref"), py::arg("D_body"), py::arg("ca"),
          py::arg("ca_has_reynolds") = false,
          py::arg("ca_reynolds_coordinate") =
              jihad::dynamics::CAReynoldsCoordinate::Dimensionless,
          py::arg("cn"), py::arg("cm"), py::arg("cmq") = py::none(),
          py::arg("cnq") = py::none(), py::arg("clp") = py::none(),
          py::arg("clnr") = py::none(), py::arg("cyr") = py::none(),
          py::arg("cn_delta") = py::none(), py::arg("cm_delta") = py::none(),
          py::arg("cd_delta") = py::none(), py::arg("cll_roll") = py::none(),
          py::arg("cll_delta_2d") = py::none(),
          py::arg("ch_delta_2d") = py::none(),
          py::arg("ca_motor_off") = py::none(),
          py::arg("launcher_support_caa") = py::none(),
          py::arg("CMq_default") = -5.0,
          py::arg("Cnq_default") = -5.0, py::arg("Clp_default") = -0.5,
          py::arg("CA_motor_multiplier") = 1.05, py::arg("CA_multiplier") = 1.0,
          py::arg("CN_multiplier") = 1.0, py::arg("CM_multiplier") = 1.0,
          // Phase 16 K Tier-2 — 10 new aero dispersion multipliers.
          // Defaults (1.0/0.0) keep every existing call bit-exact (Rule #20).
          py::arg("CY_multiplier") = 1.0, py::arg("Clp_multiplier") = 1.0,
          py::arg("Cnr_multiplier") = 1.0, py::arg("CN_delta_multiplier") = 1.0,
          py::arg("CM_delta_multiplier") = 1.0, py::arg("CP_shift_m") = 0.0,
          py::arg("Magnus_multiplier") = 1.0,
          py::arg("base_drag_multiplier") = 1.0,
          py::arg("compressibility_multiplier") = 1.0,
          py::arg("fin_effectiveness_multiplier") = 1.0,
          py::arg("wing_cn0_incidence") = 0.0,
          py::arg("wing_cm0_incidence") = 0.0,
          py::arg("compute_fin_drag") = true, py::arg("negate_Cnq") = true,
          py::arg("damping_units") = jihad::dynamics::DampingUnits::PerRad,
          py::arg("damping_rate_reference") =
              jihad::dynamics::DampingRateReference::CoordinateRelative,
          py::arg("fin_channel_mapping") = std::array<int, 4>{1, 2, 3, 4},
          py::arg("fin_config") = jihad::dynamics::FinConfig::X,
          py::arg("fin_location") = jihad::dynamics::FinLocation::Tail,
          py::arg("n_fins") = 4, py::arg("moment_reference_point") = py::none(),
          py::arg("low_mach_table_policy") =
              jihad::dynamics::LowMachTablePolicy::HoldLowestSlice,
          py::arg("static_alpha_table_policy") =
              jihad::dynamics::StaticAlphaTablePolicy::HoldAuthoredEnvelope,
          py::arg("force_application_policy") =
              jihad::dynamics::ForceApplicationPolicy::CrossflowEnergyGuard,
          py::arg("ca_angle_policy") =
              jihad::dynamics::CAAnglePolicy::TotalAngle,
          py::arg("apply_high_mach_correction") = false,
          py::arg("high_mach_cone_half_angle_deg") = 12.0,
          py::arg("mach_high_correction_crossover") = py::none(),
          py::arg("sideslip_angle_policy") =
              jihad::dynamics::SideslipAnglePolicy::
                  ThreeDimensionalVelocity)
      .def(
          "compute_state",
          [](const jihad::dynamics::AerodynamicsModel &self,
             const Eigen::Ref<const jihad::Vector3> &velocity_ned,
             const Eigen::Ref<const jihad::Vector3> &angular_velocity_body,
             const Eigen::Ref<const jihad::Vector4> &quaternion, double q_dyn,
             double rho, const std::array<double, 4> &control_input,
             bool motor_on, double sound_speed,
             std::optional<double> dynamic_viscosity,
             std::optional<double> cg_position,
             const Eigen::Ref<const jihad::Vector3>
                 &coordinate_frame_angular_velocity_ned) {
            return self.compute_state(
                jihad::Vector3(velocity_ned),
                jihad::Vector3(angular_velocity_body),
                jihad::Vector4(quaternion), q_dyn, rho, control_input, motor_on,
                sound_speed, dynamic_viscosity, cg_position,
                jihad::Vector3(coordinate_frame_angular_velocity_ned));
          },
          py::arg("velocity_ned"), py::arg("angular_velocity_body"),
          py::arg("quaternion"), py::arg("q_dyn"), py::arg("rho"),
          py::arg("control_input"), py::arg("motor_on") = false,
          py::arg("sound_speed") = 340.0,
          py::arg("dynamic_viscosity") = py::none(),
          py::arg("cg_position") = py::none(),
          py::arg("coordinate_frame_angular_velocity_ned") =
              jihad::Vector3::Zero())
      .def(
          "has_launcher_support_axial_table",
          &jihad::dynamics::AerodynamicsModel::
              has_launcher_support_axial_table)
      .def(
          "launcher_support_axial_coefficient",
          &jihad::dynamics::AerodynamicsModel::
              launcher_support_axial_coefficient,
          py::arg("mach"), py::arg("reynolds_per_m"))
      .def_property_readonly("mach_min",
                             &jihad::dynamics::AerodynamicsModel::mach_min)
      .def_property_readonly("mach_max",
                             &jihad::dynamics::AerodynamicsModel::mach_max)
      .def_property_readonly("alpha_min_deg",
                             &jihad::dynamics::AerodynamicsModel::alpha_min_deg)
      .def_property_readonly("alpha_max_deg",
                             &jihad::dynamics::AerodynamicsModel::alpha_max_deg)
      .def_property_readonly("delta_min_deg",
                             &jihad::dynamics::AerodynamicsModel::delta_min_deg)
      .def_property_readonly("delta_max_deg",
                             &jihad::dynamics::AerodynamicsModel::delta_max_deg)
      .def_property_readonly("reynolds_min",
                             &jihad::dynamics::AerodynamicsModel::reynolds_min)
      .def_property_readonly("reynolds_max",
                             &jihad::dynamics::AerodynamicsModel::reynolds_max)
      // R3.13b.5 — true when motor on/off CA pair is wired.
      .def_property_readonly(
          "has_motor_pair", &jihad::dynamics::AerodynamicsModel::has_motor_pair)
      .def("set_reference_length",
           &jihad::dynamics::AerodynamicsModel::set_reference_length,
           py::arg("L_ref_m"))
      .def_property_readonly(
          "reference_length_m",
          [](const jihad::dynamics::AerodynamicsModel &self) {
            return self.config().L_ref;
          })
      .def_property_readonly(
          "reference_area_m2",
          [](const jihad::dynamics::AerodynamicsModel &self) {
            return self.config().S_ref;
          })
      .def_property_readonly(
          "body_diameter_m",
          [](const jihad::dynamics::AerodynamicsModel &self) {
            return self.config().D_body;
          })
      .def_property_readonly(
          "moment_reference_point_m",
          [](const jihad::dynamics::AerodynamicsModel &self) {
            return self.config().moment_reference_point;
          })
      .def_property_readonly(
          "low_mach_table_policy",
          [](const jihad::dynamics::AerodynamicsModel &self) {
            return self.config().low_mach_table_policy;
          })
      .def_property_readonly(
          "damping_rate_reference",
          [](const jihad::dynamics::AerodynamicsModel &self) {
            return self.config().damping_rate_reference;
          })
      // F-AERO-1 (J-R-AERO-1) — silent clamp counter. Auditable from
      // tools/check_* and post-flight Python harnesses without touching
      // C++ telemetry path. Increments when mach_raw > mach_max AND
      // apply_high_mach_correction == false; never decreases except via
      // `reset_envelope_exceeded_count()`.
      .def_property_readonly(
          "envelope_exceeded_count",
          &jihad::dynamics::AerodynamicsModel::envelope_exceeded_count)
      .def("reset_envelope_exceeded_count",
           &jihad::dynamics::AerodynamicsModel::reset_envelope_exceeded_count);

  maero.def(
      "quaternion_to_rotation_matrix",
      [](const Eigen::Ref<const jihad::Vector4> &q) -> jihad::Matrix3 {
        return jihad::dynamics::AerodynamicsModel::
            quaternion_to_rotation_matrix(jihad::Vector4(q));
      },
      py::arg("q"));

  // ======================================================================
  // Flight phase submodule
  // ======================================================================
  auto mfp = m.def_submodule("flight_phase", "17-phase flight state machine.");

  py::enum_<jihad::dynamics::FlightPhase>(mfp, "FlightPhase")
      .value("SafeOnPad", jihad::dynamics::FlightPhase::SafeOnPad)
      .value("Preflight", jihad::dynamics::FlightPhase::Preflight)
      .value("Armed", jihad::dynamics::FlightPhase::Armed)
      .value("Launch", jihad::dynamics::FlightPhase::Launch)
      .value("PoweredAscent", jihad::dynamics::FlightPhase::PoweredAscent)
      .value("Burnout", jihad::dynamics::FlightPhase::Burnout)
      .value("CoastAscent", jihad::dynamics::FlightPhase::CoastAscent)
      .value("NearSpaceAscent", jihad::dynamics::FlightPhase::NearSpaceAscent)
      .value("ExoatmCoast", jihad::dynamics::FlightPhase::ExoatmCoast)
      .value("Apogee", jihad::dynamics::FlightPhase::Apogee)
      .value("Midcourse", jihad::dynamics::FlightPhase::Midcourse)
      .value("Terminal", jihad::dynamics::FlightPhase::Terminal)
      .value("ImpactPrep", jihad::dynamics::FlightPhase::ImpactPrep)
      .value("Impact", jihad::dynamics::FlightPhase::Impact)
      .value("MissionComplete", jihad::dynamics::FlightPhase::MissionComplete)
      .value("SafeMode", jihad::dynamics::FlightPhase::SafeMode);

  py::class_<jihad::dynamics::FlightPhaseManager,
             std::shared_ptr<jihad::dynamics::FlightPhaseManager>>(
      mfp, "FlightPhaseManager")
      .def(py::init(
               [](double burnout_time, double burnout_accel_g,
                  double burnout_hold_s, double burnout_detection_ratio,
                  double burnout_thrust_threshold_n, double apogee_vz_threshold,
                  double apogee_zero_threshold, double apogee_hold_s,
                  double near_space_altitude_m, double exoatm_altitude_m,
                  double near_space_density_kg_m3, double exoatm_density_kg_m3,
                  double terminal_altitude_m, double impact_prep_altitude_m,
                  double impact_altitude_m, double terminal_range_m,
                  double launch_hold_s, double burnout_phase_hold_s,
                  double apogee_phase_hold_s, double impact_hold_s,
                  bool long_range_mode, bool auto_arm,
                  bool start_in_free_flight) {
                 jihad::dynamics::FlightPhaseConfig c;
                 c.burnout_time = burnout_time;
                 c.burnout_accel_g = burnout_accel_g;
                 c.burnout_hold_s = burnout_hold_s;
                 c.burnout_detection_ratio = burnout_detection_ratio;
                 c.burnout_thrust_threshold_n = burnout_thrust_threshold_n;
                 c.apogee_vz_threshold = apogee_vz_threshold;
                 c.apogee_zero_threshold = apogee_zero_threshold;
                 c.apogee_hold_s = apogee_hold_s;
                 c.near_space_altitude_m = near_space_altitude_m;
                 c.exoatm_altitude_m = exoatm_altitude_m;
                 c.near_space_density_kg_m3 = near_space_density_kg_m3;
                 c.exoatm_density_kg_m3 = exoatm_density_kg_m3;
                 c.terminal_altitude_m = terminal_altitude_m;
                 c.impact_prep_altitude_m = impact_prep_altitude_m;
                 c.impact_altitude_m = impact_altitude_m;
                 c.terminal_range_m = terminal_range_m;
                 c.launch_hold_s = launch_hold_s;
                 c.burnout_phase_hold_s = burnout_phase_hold_s;
                 c.apogee_phase_hold_s = apogee_phase_hold_s;
                 c.impact_hold_s = impact_hold_s;
                 c.long_range_mode = long_range_mode;
                 c.auto_arm = auto_arm;
                 c.start_in_free_flight = start_in_free_flight;
                 return jihad::dynamics::FlightPhaseManager(std::move(c));
               }),
           py::arg("burnout_time") = 5.0, py::arg("burnout_accel_g") = 1.0,
           py::arg("burnout_hold_s") = 0.2,
           py::arg("burnout_detection_ratio") = 0.8,
           py::arg("burnout_thrust_threshold_n") = 100.0,
           py::arg("apogee_vz_threshold") = 5.0,
           py::arg("apogee_zero_threshold") = 0.5,
           py::arg("apogee_hold_s") = 0.5,
           py::arg("near_space_altitude_m") = 40000.0,
           py::arg("exoatm_altitude_m") = 100000.0,
           py::arg("near_space_density_kg_m3") = 0.01,
           py::arg("exoatm_density_kg_m3") = 1e-5,
           py::arg("terminal_altitude_m") = 5000.0,
           py::arg("impact_prep_altitude_m") = 100.0,
           py::arg("impact_altitude_m") = 10.0,
           py::arg("terminal_range_m") = 0.0, py::arg("launch_hold_s") = 0.5,
           py::arg("burnout_phase_hold_s") = 0.5,
           py::arg("apogee_phase_hold_s") = 1.0, py::arg("impact_hold_s") = 0.5,
           py::arg("long_range_mode") = false, py::arg("auto_arm") = false,
           py::arg("start_in_free_flight") = false)
      .def(
          "update",
          [](jihad::dynamics::FlightPhaseManager &self, double t,
             const Eigen::Ref<const jihad::Vector6> &state6, double thrust,
             const Eigen::Ref<const jihad::Vector3> &accel_body, double density,
             double altitude, std::optional<double> vertical_velocity) {
            return self.update(t, jihad::Vector6(state6), thrust,
                               jihad::Vector3(accel_body), density, altitude,
                               vertical_velocity);
          },
          py::arg("t"), py::arg("state6"), py::arg("thrust"),
          py::arg("accel_body"), py::arg("density"), py::arg("altitude"),
          py::arg("vertical_velocity") = py::none())
      .def("set_preflight_complete",
           &jihad::dynamics::FlightPhaseManager::set_preflight_complete,
           py::arg("v"))
      .def("set_armed", &jihad::dynamics::FlightPhaseManager::set_armed,
           py::arg("v"))
      .def("notify_stage_separation",
           &jihad::dynamics::FlightPhaseManager::notify_stage_separation,
           py::arg("t"), py::arg("next_stage_burnout_s"))
      .def_property_readonly("phase",
                             &jihad::dynamics::FlightPhaseManager::phase)
      .def_property_readonly(
          "phase_start_time",
          &jihad::dynamics::FlightPhaseManager::phase_start_time)
      .def_property_readonly(
          "burnout_detected",
          &jihad::dynamics::FlightPhaseManager::burnout_detected)
      .def_property_readonly("armed",
                             &jihad::dynamics::FlightPhaseManager::armed)
      .def_property_readonly(
          "preflight_checks_complete",
          &jihad::dynamics::FlightPhaseManager::preflight_checks_complete);

  mfp.def("phase_name", &jihad::dynamics::FlightPhaseManager::phase_name,
          py::arg("phase"));

  // ======================================================================
  // Earth model + Rocket dynamics submodule (equations of motion)
  // ======================================================================
  auto meom =
      m.def_submodule("eom", "6-DOF Newton-Euler dynamics + Earth model.");

  py::enum_<jihad::dynamics::GravityModel>(meom, "GravityModel")
      .value("Constant", jihad::dynamics::GravityModel::Constant)
      .value("Somigliana", jihad::dynamics::GravityModel::Somigliana)
      .value("J2", jihad::dynamics::GravityModel::J2)
      .value("FiringFrameJ2", jihad::dynamics::GravityModel::FiringFrameJ2)
      .value("J2J3J4", jihad::dynamics::GravityModel::J2J3J4);

  py::class_<jihad::dynamics::EarthModel>(meom, "EarthModel")
      .def(py::init([](const Eigen::Ref<const jihad::Vector3> &origin_lla,
                       jihad::dynamics::GravityModel frame_profile) {
             return jihad::dynamics::EarthModel(jihad::Vector3(origin_lla),
                                                frame_profile);
           }),
           py::arg("origin_lla") = jihad::Vector3::Zero(),
           py::arg("frame_profile") = jihad::dynamics::GravityModel::Constant)
      .def(
          "ned_to_ecef",
          [](const jihad::dynamics::EarthModel &self,
             const Eigen::Ref<const jihad::Vector3> &pos_ned) {
            return self.ned_to_ecef(jihad::Vector3(pos_ned));
          },
          py::arg("pos_ned"))
      .def(
          "compute_gravity",
          [](const jihad::dynamics::EarthModel &self,
             const Eigen::Ref<const jihad::Vector3> &pos_ned, double mass,
             jihad::dynamics::GravityModel model) {
            return self.compute_gravity(jihad::Vector3(pos_ned), mass, model);
          },
          py::arg("pos_ned"), py::arg("mass"),
          py::arg("model") = jihad::dynamics::GravityModel::Constant)
      .def(
          "recovered_firing_frame_geodetic_altitude_m",
          [](const jihad::dynamics::EarthModel &self,
             const Eigen::Ref<const jihad::Vector3> &pos_ned,
             double firing_heading_rad) {
            return self.recovered_firing_frame_geodetic_altitude_m(
                jihad::Vector3(pos_ned), firing_heading_rad);
          },
          py::arg("pos_ned"), py::arg("firing_heading_rad"),
          "Evaluate the recovered source-deck NED_function altitude.")
      .def_property_readonly("origin_lla",
                             &jihad::dynamics::EarthModel::origin_lla)
      .def_property_readonly("origin_ecef",
                             &jihad::dynamics::EarthModel::origin_ecef)
      .def_property_readonly("C_ecef_to_ned",
                             &jihad::dynamics::EarthModel::C_ecef_to_ned)
      .def_static("parse_model", &jihad::dynamics::EarthModel::parse_model,
                  py::arg("name"));

  py::class_<jihad::dynamics::RocketDynamics,
             std::shared_ptr<jihad::dynamics::RocketDynamics>>(meom,
                                                               "RocketDynamics")
      .def(
          py::init([](double mass_dry, double mass_propellant, double Ixx,
                      double Iyy, double Izz, double burn_time,
                      jihad::dynamics::GravityModel gravity_model,
                      const Eigen::Ref<const jihad::Vector3> &origin_lla,
                      double inertia_derivative_max_norm,
                      double inertia_derivative_dt, bool use_inertia_derivative,
                      // F-ENV-1 (J-R-ENV-3): Earth-rotation apparent
                      // accelerations — both default false to preserve
                      // tactical golden tests (see config header comment
                      // for the gravity-model double-counting warning).
                      bool enable_coriolis_force, bool enable_centrifugal_force,
                      // J-GEO-ECEF slice 1b-A — frame-honest (ECEF-evaluated)
                      // gravity; default false ⇒ flat_ned byte-exact. Set on
                      // the integration_frame='ecef' round-earth path.
                      bool frame_honest_gravity,
                      std::shared_ptr<jihad::dynamics::MassPropertiesModel>
                          mass_model) {
            jihad::dynamics::RocketDynamicsConfig cfg;
            cfg.mass_dry = mass_dry;
            cfg.mass_propellant = mass_propellant;
            cfg.Ixx = Ixx;
            cfg.Iyy = Iyy;
            cfg.Izz = Izz;
            cfg.burn_time = burn_time;
            cfg.gravity_model = gravity_model;
            cfg.origin_lla = jihad::Vector3(origin_lla);
            cfg.inertia_derivative_max_norm = inertia_derivative_max_norm;
            cfg.inertia_derivative_dt = inertia_derivative_dt;
            cfg.use_inertia_derivative = use_inertia_derivative;
            cfg.enable_coriolis_force = enable_coriolis_force;
            cfg.enable_centrifugal_force = enable_centrifugal_force;
            cfg.frame_honest_gravity = frame_honest_gravity;
            // Take ownership via shared_ptr so Python GC can't reap the
            // mass model while this RocketDynamics (and any Simulator
            // holding it) is still alive.
            return std::make_shared<jihad::dynamics::RocketDynamics>(
                std::move(cfg),
                std::shared_ptr<const jihad::dynamics::MassPropertiesModel>(
                    std::move(mass_model)));
          }),
          py::arg("mass_dry") = 0.0, py::arg("mass_propellant") = 0.0,
          py::arg("Ixx") = 1.0, py::arg("Iyy") = 1.0, py::arg("Izz") = 1.0,
          py::arg("burn_time") = 5.0,
          py::arg("gravity_model") = jihad::dynamics::GravityModel::Constant,
          py::arg("origin_lla") = jihad::Vector3::Zero(),
          py::arg("inertia_derivative_max_norm") = 0.0,
          py::arg("inertia_derivative_dt") = 1e-3,
          py::arg("use_inertia_derivative") = true,
          // F-ENV-1 (J-R-ENV-3) — both default false (legacy bit-exact).
          py::arg("enable_coriolis_force") = false,
          py::arg("enable_centrifugal_force") = false,
          py::arg("frame_honest_gravity") = false,
          py::arg("mass_properties_model") = nullptr)
      .def("get_mass", &jihad::dynamics::RocketDynamics::get_mass, py::arg("t"))
      .def("get_inertia_matrix",
           &jihad::dynamics::RocketDynamics::get_inertia_matrix, py::arg("t"))
      .def("get_inertia_matrix_from_mass",
           &jihad::dynamics::RocketDynamics::get_inertia_matrix_from_mass,
           py::arg("current_mass"))
      .def("get_cg_location", &jihad::dynamics::RocketDynamics::get_cg_location,
           py::arg("t"))
      .def("get_mass_flow_rate",
           &jihad::dynamics::RocketDynamics::get_mass_flow_rate, py::arg("t"))
      .def("get_inertia_derivative",
           &jihad::dynamics::RocketDynamics::get_inertia_derivative,
           py::arg("t"), py::arg("dt") = py::none())
      .def_static(
          "quaternion_to_rotation_matrix",
          [](const Eigen::Ref<const jihad::Vector4> &q) {
            return jihad::dynamics::RocketDynamics::
                quaternion_to_rotation_matrix(jihad::Vector4(q));
          },
          py::arg("q"))
      .def_static(
          "quaternion_derivative",
          [](const Eigen::Ref<const jihad::Vector4> &q,
             const Eigen::Ref<const jihad::Vector3> &omega) {
            return jihad::dynamics::RocketDynamics::quaternion_derivative(
                jihad::Vector4(q), jihad::Vector3(omega));
          },
          py::arg("q"), py::arg("omega"))
      .def(
          "calculate_derivatives",
          [](const jihad::dynamics::RocketDynamics &self,
             const Eigen::Ref<const jihad::Vector3> &position,
             const Eigen::Ref<const jihad::Vector3> &velocity,
             const Eigen::Ref<const jihad::Vector4> &quaternion,
             const Eigen::Ref<const jihad::Vector3> &angular_velocity,
             const Eigen::Ref<const jihad::Vector3> &forces_body,
             const Eigen::Ref<const jihad::Vector3> &moments_body, double mass,
             double t, bool use_mass_based_inertia, double mass_flow,
             double dry_mass, double xbc) {
            return Eigen::Matrix<double, 13, 1>(self.calculate_derivatives(
                jihad::Vector3(position), jihad::Vector3(velocity),
                jihad::Vector4(quaternion), jihad::Vector3(angular_velocity),
                jihad::Vector3(forces_body), jihad::Vector3(moments_body), mass,
                t, use_mass_based_inertia, mass_flow, dry_mass, xbc));
          },
          py::arg("position"), py::arg("velocity"), py::arg("quaternion"),
          py::arg("angular_velocity"), py::arg("forces_body"),
          py::arg("moments_body"), py::arg("mass"), py::arg("t") = 0.0,
          py::arg("use_mass_based_inertia") = false, py::arg("mass_flow") = 0.0,
          py::arg("dry_mass") = 0.0, py::arg("xbc") = 0.0)
      .def_property_readonly("earth", &jihad::dynamics::RocketDynamics::earth)
      .def_property_readonly("uses_mass_model",
                             &jihad::dynamics::RocketDynamics::uses_mass_model);

  // ----- Free RK4 helpers -----------------------------------------------
  // Generic RK4 implemented inline in the binding to keep the Python<->C++
  // hand-off explicit and avoid template-instantiation surprises.
  meom.def(
      "rk4_step",
      [](py::array_t<double> state_arr, double t, double dt,
         py::function derivative_fn) -> py::array_t<double> {
        auto eval = [&](py::array_t<double> s,
                        double tt) -> py::array_t<double> {
          return derivative_fn(s, tt).cast<py::array_t<double>>();
        };
        // Convert state to a numpy ndarray view we can do arithmetic on.
        py::module np = py::module::import("numpy");
        py::object asarray = np.attr("asarray");
        py::object dtype_d = np.attr("float64");

        py::array_t<double> k1 = eval(state_arr, t);
        py::array_t<double> half_dt_k1 =
            asarray((py::object(state_arr.attr("__add__"))(py::cast(0.5 * dt) *
                                                           py::object(k1))),
                    dtype_d);
        py::array_t<double> k2 = eval(half_dt_k1, t + 0.5 * dt);
        py::array_t<double> half_dt_k2 =
            asarray((py::object(state_arr.attr("__add__"))(py::cast(0.5 * dt) *
                                                           py::object(k2))),
                    dtype_d);
        py::array_t<double> k3 = eval(half_dt_k2, t + 0.5 * dt);
        py::array_t<double> dt_k3 =
            asarray((py::object(state_arr.attr("__add__"))(py::cast(dt) *
                                                           py::object(k3))),
                    dtype_d);
        py::array_t<double> k4 = eval(dt_k3, t + dt);

        // result = state + (dt/6) * (k1 + 2*k2 + 2*k3 + k4)
        py::object weighted = py::object(k1) + py::cast(2.0) * py::object(k2) +
                              py::cast(2.0) * py::object(k3) + py::object(k4);
        py::object result =
            py::object(state_arr) + py::cast(dt / 6.0) * weighted;
        return asarray(result, dtype_d).cast<py::array_t<double>>();
      },
      py::arg("state"), py::arg("t"), py::arg("dt"), py::arg("derivative_fn"),
      "Classical 4th-order Runge-Kutta step. derivative_fn(state, t) -> "
      "deriv.");

  meom.def(
      "rk4_step_with_control",
      [](py::array_t<double> state_arr, double t, double dt,
         py::function derivative_fn, py::function control_fn,
         py::object k1_opt) -> py::array_t<double> {
        py::module np = py::module::import("numpy");
        py::object asarray = np.attr("asarray");
        py::object dtype_d = np.attr("float64");

        auto deriv_eval = [&](py::array_t<double> s, double tt,
                              py::object u) -> py::array_t<double> {
          return derivative_fn(s, tt, u).cast<py::array_t<double>>();
        };

        py::array_t<double> k1;
        if (k1_opt.is_none()) {
          py::object u1 = control_fn(state_arr, t);
          k1 = deriv_eval(state_arr, t, u1);
        } else {
          k1 = k1_opt.cast<py::array_t<double>>();
        }

        const double t_mid = t + 0.5 * dt;
        const double t_end = t + dt;

        auto add_scaled = [&](py::object base, double scale,
                              py::object other) -> py::array_t<double> {
          py::object combined = base + py::cast(scale) * other;
          return asarray(combined, dtype_d).cast<py::array_t<double>>();
        };

        py::array_t<double> state2 = add_scaled(state_arr, 0.5 * dt, k1);
        py::object u2 = control_fn(state2, t_mid);
        py::array_t<double> k2 = deriv_eval(state2, t_mid, u2);

        py::array_t<double> state3 = add_scaled(state_arr, 0.5 * dt, k2);
        py::object u3 = control_fn(state3, t_mid);
        py::array_t<double> k3 = deriv_eval(state3, t_mid, u3);

        py::array_t<double> state4 = add_scaled(state_arr, dt, k3);
        py::object u4 = control_fn(state4, t_end);
        py::array_t<double> k4 = deriv_eval(state4, t_end, u4);

        py::object weighted = py::object(k1) + py::cast(2.0) * py::object(k2) +
                              py::cast(2.0) * py::object(k3) + py::object(k4);
        py::object result =
            py::object(state_arr) + py::cast(dt / 6.0) * weighted;
        return asarray(result, dtype_d).cast<py::array_t<double>>();
      },
      py::arg("state"), py::arg("t"), py::arg("dt"), py::arg("derivative_fn"),
      py::arg("control_fn"), py::arg("k1") = py::none(),
      "RK4 step with per-stage control sampling. derivative_fn(state, t, u) -> "
      "deriv.");

  mmp.def(
      "parallel_axis_theorem",
      [](const Eigen::Ref<const jihad::Matrix3> &I_cm, double mass,
         const Eigen::Ref<const jihad::Vector3> &offset) -> jihad::Matrix3 {
        return jihad::dynamics::MassPropertiesModel::parallel_axis_theorem(
            jihad::Matrix3(I_cm), mass, jihad::Vector3(offset));
      },
      py::arg("I_cm"), py::arg("mass"), py::arg("offset"));

  // ======================================================================
  // R3.6.1 — Thermal model submodule
  // @req SR-ENV-001, SR-ENV-002, SR-ENV-003
  // ======================================================================
  auto mthermal = m.def_submodule(
      "thermal",
      "Lumped-mass thermal network with Sutton-Graves stagnation heating.");

  py::class_<jihad::dynamics::ThermalComponentSpec>(mthermal,
                                                    "ThermalComponentSpec")
      .def(py::init<>())
      .def_readwrite("name", &jihad::dynamics::ThermalComponentSpec::name)
      .def_readwrite("mass_kg", &jihad::dynamics::ThermalComponentSpec::mass_kg)
      .def_readwrite(
          "specific_heat_J_kgK",
          &jihad::dynamics::ThermalComponentSpec::specific_heat_J_kgK)
      .def_readwrite("emissivity",
                     &jihad::dynamics::ThermalComponentSpec::emissivity)
      .def_readwrite("absorptivity_solar",
                     &jihad::dynamics::ThermalComponentSpec::absorptivity_solar)
      .def_readwrite("exposed_area_m2",
                     &jihad::dynamics::ThermalComponentSpec::exposed_area_m2)
      .def_readwrite("t_min_K", &jihad::dynamics::ThermalComponentSpec::t_min_K)
      .def_readwrite("t_max_K", &jihad::dynamics::ThermalComponentSpec::t_max_K)
      .def_readwrite(
          "aero_heat_fraction",
          &jihad::dynamics::ThermalComponentSpec::aero_heat_fraction);

  py::class_<jihad::dynamics::ThermalConfig>(mthermal, "ThermalConfig")
      .def(py::init<>())
      .def_readwrite("nose_radius_m",
                     &jihad::dynamics::ThermalConfig::nose_radius_m)
      .def_readwrite("solar_flux_W_m2",
                     &jihad::dynamics::ThermalConfig::solar_flux_W_m2)
      .def_readwrite("sink_temperature_K",
                     &jihad::dynamics::ThermalConfig::sink_temperature_K)
      .def_readonly_static("STEFAN_BOLTZMANN",
                           &jihad::dynamics::ThermalConfig::STEFAN_BOLTZMANN)
      .def_readonly_static("SUTTON_GRAVES_K",
                           &jihad::dynamics::ThermalConfig::SUTTON_GRAVES_K);

  py::enum_<jihad::dynamics::ThermalVerdict>(mthermal, "ThermalVerdict")
      .value("Nominal", jihad::dynamics::ThermalVerdict::Nominal)
      .value("Warning", jihad::dynamics::ThermalVerdict::Warning)
      .value("Exceeded", jihad::dynamics::ThermalVerdict::Exceeded)
      .value("Catastrophic", jihad::dynamics::ThermalVerdict::Catastrophic);

  py::class_<jihad::dynamics::ThermalState>(mthermal, "ThermalState")
      .def_property(
          "component_temps_K",
          [](const jihad::dynamics::ThermalState &s) -> Eigen::VectorXd {
            return s.component_temps_K;
          },
          [](jihad::dynamics::ThermalState &s,
             const Eigen::Ref<const Eigen::VectorXd> &v) {
            s.component_temps_K = v;
          })
      .def_property(
          "aero_flux_W_m2",
          [](const jihad::dynamics::ThermalState &s) -> Eigen::VectorXd {
            return s.aero_flux_W_m2;
          },
          [](jihad::dynamics::ThermalState &s,
             const Eigen::Ref<const Eigen::VectorXd> &v) {
            s.aero_flux_W_m2 = v;
          })
      .def_readonly("stagnation_flux_W_m2",
                    &jihad::dynamics::ThermalState::stagnation_flux_W_m2)
      .def_readonly("simulation_time_s",
                    &jihad::dynamics::ThermalState::simulation_time_s);

  py::class_<jihad::dynamics::ThermalCheck>(mthermal, "ThermalCheck")
      .def_readonly("envelope_violated",
                    &jihad::dynamics::ThermalCheck::envelope_violated)
      .def_readonly("violated_components",
                    &jihad::dynamics::ThermalCheck::violated_components)
      .def_readonly("per_component",
                    &jihad::dynamics::ThermalCheck::per_component)
      .def_readonly("worst_margin",
                    &jihad::dynamics::ThermalCheck::worst_margin);

  py::class_<jihad::dynamics::ThermalModel::StepInputs>(mthermal,
                                                        "ThermalStepInputs")
      .def(py::init<>())
      .def_readwrite("airspeed_m_s",
                     &jihad::dynamics::ThermalModel::StepInputs::airspeed_m_s)
      .def_readwrite("density_kg_m3",
                     &jihad::dynamics::ThermalModel::StepInputs::density_kg_m3)
      .def_readwrite(
          "solar_zenith_rad",
          &jihad::dynamics::ThermalModel::StepInputs::solar_zenith_rad);

  py::class_<jihad::dynamics::ThermalModel,
             std::shared_ptr<jihad::dynamics::ThermalModel>>(mthermal,
                                                             "ThermalModel")
      .def(py::init<std::vector<jihad::dynamics::ThermalComponentSpec>,
                    jihad::dynamics::ThermalConfig>(),
           py::arg("components"),
           py::arg("config") = jihad::dynamics::ThermalConfig{})
      .def("add_conductance", &jihad::dynamics::ThermalModel::add_conductance,
           py::arg("i"), py::arg("j"), py::arg("k_W_K"))
      .def(
          "initialize",
          [](jihad::dynamics::ThermalModel &m,
             const Eigen::Ref<const Eigen::VectorXd> &T) { m.initialize(T); },
          py::arg("initial_temps_K"))
      .def("step", &jihad::dynamics::ThermalModel::step, py::arg("inputs"),
           py::arg("dt"), py::return_value_policy::reference_internal)
      .def("check_envelope", &jihad::dynamics::ThermalModel::check_envelope)
      .def("stiffness_ratio", &jihad::dynamics::ThermalModel::stiffness_ratio,
           py::arg("dt"))
      .def_property_readonly("state", &jihad::dynamics::ThermalModel::state,
                             py::return_value_policy::reference_internal)
      .def_property_readonly("n_components",
                             &jihad::dynamics::ThermalModel::n_components)
      .def_property_readonly("components",
                             &jihad::dynamics::ThermalModel::components)
      .def_property_readonly("config", &jihad::dynamics::ThermalModel::config);

  mthermal.def("sutton_graves_flux",
               &jihad::dynamics::ThermalModel::sutton_graves_flux,
               py::arg("density_kg_m3"), py::arg("airspeed_m_s"),
               py::arg("nose_radius_m"),
               "Sutton-Graves stagnation-point heat flux (W/m^2).");

  // ======================================================================
  // R3.6.2 — Structural envelope submodule
  // @req SR-PER-002, SR-STR-001..003
  // ======================================================================
  auto mstruct = m.def_submodule(
      "structural",
      "Q-alpha + g-load + bending-moment envelope check (stateless).");

  py::class_<jihad::dynamics::StructuralSpec>(mstruct, "StructuralSpec")
      .def(py::init<>())
      .def_readwrite("airframe_material",
                     &jihad::dynamics::StructuralSpec::airframe_material)
      .def_readwrite("material_strength_source",
                     &jihad::dynamics::StructuralSpec::material_strength_source)
      .def_readwrite("material_strengths_qualified",
                     &jihad::dynamics::StructuralSpec::material_strengths_qualified)
      .def_readwrite("q_alpha_limit_pa_rad",
                     &jihad::dynamics::StructuralSpec::q_alpha_limit_pa_rad)
      .def_readwrite("axial_g_limit",
                     &jihad::dynamics::StructuralSpec::axial_g_limit)
      .def_readwrite("lateral_g_limit",
                     &jihad::dynamics::StructuralSpec::lateral_g_limit)
      .def_readwrite("bending_moment_limit_Nm",
                     &jihad::dynamics::StructuralSpec::bending_moment_limit_Nm)
      .def_readwrite("ultimate_stress_pa",
                     &jihad::dynamics::StructuralSpec::ultimate_stress_pa)
      .def_readwrite("yield_stress_pa",
                     &jihad::dynamics::StructuralSpec::yield_stress_pa)
      .def_readwrite("wall_thickness_m",
                     &jihad::dynamics::StructuralSpec::wall_thickness_m)
      .def_readwrite("tube_outer_radius_m",
                     &jihad::dynamics::StructuralSpec::tube_outer_radius_m)
      .def_readwrite("safety_factor_ultimate",
                     &jihad::dynamics::StructuralSpec::safety_factor_ultimate)
      .def_readwrite("safety_factor_yield",
                     &jihad::dynamics::StructuralSpec::safety_factor_yield);

  py::class_<jihad::dynamics::StructuralLoads>(mstruct, "StructuralLoads")
      .def(py::init<>())
      .def_readwrite("dynamic_pressure_pa",
                     &jihad::dynamics::StructuralLoads::dynamic_pressure_pa)
      .def_readwrite("angle_of_attack_rad",
                     &jihad::dynamics::StructuralLoads::angle_of_attack_rad)
      .def_readwrite("axial_g", &jihad::dynamics::StructuralLoads::axial_g)
      .def_readwrite("lateral_g", &jihad::dynamics::StructuralLoads::lateral_g)
      .def_readwrite("bending_moment_Nm",
                     &jihad::dynamics::StructuralLoads::bending_moment_Nm)
      .def_readwrite("axial_force_N",
                     &jihad::dynamics::StructuralLoads::axial_force_N)
      .def_readwrite("torsional_moment_Nm",
                     &jihad::dynamics::StructuralLoads::torsional_moment_Nm)
      .def_readwrite("section_resultants_qualified",
                     &jihad::dynamics::StructuralLoads::section_resultants_qualified);

  py::enum_<jihad::dynamics::StructuralAxis>(mstruct, "StructuralAxis")
      .value("QAlpha", jihad::dynamics::StructuralAxis::QAlpha)
      .value("AxialG", jihad::dynamics::StructuralAxis::AxialG)
      .value("LateralG", jihad::dynamics::StructuralAxis::LateralG)
      .value("BendingMoment", jihad::dynamics::StructuralAxis::BendingMoment)
      .value("Stress", jihad::dynamics::StructuralAxis::Stress);

  py::enum_<jihad::dynamics::StructuralVerdict>(mstruct, "StructuralVerdict")
      .value("Nominal", jihad::dynamics::StructuralVerdict::Nominal)
      .value("Warning", jihad::dynamics::StructuralVerdict::Warning)
      .value("Exceeded", jihad::dynamics::StructuralVerdict::Exceeded)
      .value("Catastrophic", jihad::dynamics::StructuralVerdict::Catastrophic)
      .value("Disabled", jihad::dynamics::StructuralVerdict::Disabled);

  py::class_<jihad::dynamics::StructuralCheck>(mstruct, "StructuralCheck")
      .def_readonly("envelope_violated",
                    &jihad::dynamics::StructuralCheck::envelope_violated)
      .def_readonly("violated_axes",
                    &jihad::dynamics::StructuralCheck::violated_axes)
      .def_readonly("q_alpha_verdict",
                    &jihad::dynamics::StructuralCheck::q_alpha_verdict)
      .def_readonly("axial_g_verdict",
                    &jihad::dynamics::StructuralCheck::axial_g_verdict)
      .def_readonly("lateral_g_verdict",
                    &jihad::dynamics::StructuralCheck::lateral_g_verdict)
      .def_readonly("bending_moment_verdict",
                    &jihad::dynamics::StructuralCheck::bending_moment_verdict)
      .def_readonly("stress_verdict",
                    &jihad::dynamics::StructuralCheck::stress_verdict)
      .def_readonly("q_alpha_margin",
                    &jihad::dynamics::StructuralCheck::q_alpha_margin)
      .def_readonly("axial_g_margin",
                    &jihad::dynamics::StructuralCheck::axial_g_margin)
      .def_readonly("lateral_g_margin",
                    &jihad::dynamics::StructuralCheck::lateral_g_margin)
      .def_readonly("bending_moment_margin",
                    &jihad::dynamics::StructuralCheck::bending_moment_margin)
      .def_readonly("stress_margin",
                    &jihad::dynamics::StructuralCheck::stress_margin)
      .def_readonly("stress_margin_available",
                    &jihad::dynamics::StructuralCheck::stress_margin_available)
      .def_readonly("section_resultants_qualified",
                    &jihad::dynamics::StructuralCheck::section_resultants_qualified)
      .def_readonly("axial_stress_pa",
                    &jihad::dynamics::StructuralCheck::axial_stress_pa)
      .def_readonly("bending_stress_pa",
                    &jihad::dynamics::StructuralCheck::bending_stress_pa)
      .def_readonly("torsional_shear_pa",
                    &jihad::dynamics::StructuralCheck::torsional_shear_pa)
      .def_readonly("von_mises_stress_pa",
                    &jihad::dynamics::StructuralCheck::von_mises_stress_pa)
      .def_readonly("worst_margin",
                    &jihad::dynamics::StructuralCheck::worst_margin);

  py::class_<jihad::dynamics::StructuralModel,
             std::shared_ptr<jihad::dynamics::StructuralModel>>(
      mstruct, "StructuralModel")
      .def(py::init<jihad::dynamics::StructuralSpec>(), py::arg("spec"))
      .def("check_envelope", &jihad::dynamics::StructuralModel::check_envelope,
           py::arg("loads"))
      .def_property_readonly("spec", &jihad::dynamics::StructuralModel::spec);

  mstruct.def("tube_section_area_m2",
              &jihad::dynamics::StructuralModel::tube_section_area_m2,
              py::arg("outer_r"), py::arg("wall_t"));
  mstruct.def("tube_section_inertia_m4",
              &jihad::dynamics::StructuralModel::tube_section_inertia_m4,
              py::arg("outer_r"), py::arg("wall_t"));
  mstruct.def("tube_polar_inertia_m4",
              &jihad::dynamics::StructuralModel::tube_polar_inertia_m4,
              py::arg("outer_r"), py::arg("wall_t"));
  mstruct.def("axial_stress_pa",
              &jihad::dynamics::StructuralModel::axial_stress_pa,
              py::arg("mass_kg"), py::arg("axial_g_metric"),
              py::arg("section_area_m2"));
  mstruct.def(
      "bending_stress_pa", &jihad::dynamics::StructuralModel::bending_stress_pa,
      py::arg("bending_moment_Nm"), py::arg("outer_r"), py::arg("inertia_m4"));
  mstruct.def("axial_stress_from_force_pa",
              &jihad::dynamics::StructuralModel::axial_stress_from_force_pa,
              py::arg("axial_force_N"), py::arg("section_area_m2"));
  mstruct.def("torsional_shear_pa",
              &jihad::dynamics::StructuralModel::torsional_shear_pa,
              py::arg("torsional_moment_Nm"), py::arg("outer_r"),
              py::arg("polar_inertia_m4"));
  mstruct.def("von_mises_stress_pa",
              &jihad::dynamics::StructuralModel::von_mises_stress_pa,
              py::arg("normal_stress_pa"), py::arg("shear_stress_pa"));
  mstruct.def("verdict_label", &jihad::dynamics::verdict_label, py::arg("v"));
  mstruct.def("axis_label", &jihad::dynamics::axis_label, py::arg("a"));

  // ======================================================================
  // R3.6.5 — Cold-Gas RCS submodule
  // @req SR-RCS-001..004
  // ======================================================================
  auto mrcs = m.def_submodule(
      "rcs", "Cold-gas reaction-control system: per-thruster blowdown model, "
             "minimum-pulse-width gating, body-frame force/moment, and tank "
             "depletion (isothermal or adiabatic).");

  py::class_<jihad::dynamics::RcsThrusterSpec>(mrcs, "RcsThrusterSpec")
      .def(py::init<>())
      .def_readwrite("name", &jihad::dynamics::RcsThrusterSpec::name)
      .def_property(
          "direction_body",
          [](const jihad::dynamics::RcsThrusterSpec &s) -> jihad::Vector3 {
            return s.direction_body;
          },
          [](jihad::dynamics::RcsThrusterSpec &s,
             const Eigen::Ref<const jihad::Vector3> &v) {
            s.direction_body = v;
          })
      .def_property(
          "position_body",
          [](const jihad::dynamics::RcsThrusterSpec &s) -> jihad::Vector3 {
            return s.position_body;
          },
          [](jihad::dynamics::RcsThrusterSpec &s,
             const Eigen::Ref<const jihad::Vector3> &v) {
            s.position_body = v;
          })
      .def_readwrite("nominal_thrust_N",
                     &jihad::dynamics::RcsThrusterSpec::nominal_thrust_N)
      .def_readwrite("specific_impulse_s",
                     &jihad::dynamics::RcsThrusterSpec::specific_impulse_s)
      .def_readwrite("min_pulse_width_s",
                     &jihad::dynamics::RcsThrusterSpec::min_pulse_width_s)
      .def_readwrite("impulse_bit_Ns",
                     &jihad::dynamics::RcsThrusterSpec::impulse_bit_Ns);

  py::class_<jihad::dynamics::RcsConfig>(mrcs, "RcsConfig")
      .def(py::init<>())
      .def_readwrite("tank_volume_m3",
                     &jihad::dynamics::RcsConfig::tank_volume_m3)
      .def_readwrite("tank_temperature_K",
                     &jihad::dynamics::RcsConfig::tank_temperature_K)
      .def_readwrite("regulator_pressure_Pa",
                     &jihad::dynamics::RcsConfig::regulator_pressure_Pa)
      .def_readwrite("shutoff_pressure_Pa",
                     &jihad::dynamics::RcsConfig::shutoff_pressure_Pa)
      .def_readwrite("gamma_adiabatic",
                     &jihad::dynamics::RcsConfig::gamma_adiabatic)
      .def_readonly_static("G0", &jihad::dynamics::RcsConfig::G0);

  py::enum_<jihad::dynamics::RcsVerdict>(mrcs, "RcsVerdict")
      .value("Nominal", jihad::dynamics::RcsVerdict::Nominal)
      .value("Warning", jihad::dynamics::RcsVerdict::Warning)
      .value("Depleted", jihad::dynamics::RcsVerdict::Depleted);
  mrcs.def("rcs_verdict_label", &jihad::dynamics::rcs_verdict_label,
           py::arg("verdict"));

  py::class_<jihad::dynamics::RcsState>(mrcs, "RcsState")
      .def_readonly("tank_pressure_Pa",
                    &jihad::dynamics::RcsState::tank_pressure_Pa)
      .def_readonly("tank_temperature_K",
                    &jihad::dynamics::RcsState::tank_temperature_K)
      .def_readonly("propellant_mass_kg",
                    &jihad::dynamics::RcsState::propellant_mass_kg)
      .def_readonly("cumulative_impulse_Ns",
                    &jihad::dynamics::RcsState::cumulative_impulse_Ns)
      .def_readonly("last_thrust_total_N",
                    &jihad::dynamics::RcsState::last_thrust_total_N)
      .def_readonly("last_mass_flow_kg_s",
                    &jihad::dynamics::RcsState::last_mass_flow_kg_s)
      .def_property_readonly(
          "last_force_body_N",
          [](const jihad::dynamics::RcsState &s) -> jihad::Vector3 {
            return s.last_force_body_N;
          })
      .def_property_readonly(
          "last_moment_body_Nm",
          [](const jihad::dynamics::RcsState &s) -> jihad::Vector3 {
            return s.last_moment_body_Nm;
          })
      .def_readonly("last_active", &jihad::dynamics::RcsState::last_active)
      .def_readonly("firing_counts", &jihad::dynamics::RcsState::firing_counts);

  py::class_<jihad::dynamics::ColdGasRcsModel,
             std::shared_ptr<jihad::dynamics::ColdGasRcsModel>>(
      mrcs, "ColdGasRcsModel")
      .def(py::init<std::vector<jihad::dynamics::RcsThrusterSpec>,
                    jihad::dynamics::RcsConfig>(),
           py::arg("thrusters"),
           py::arg("config") = jihad::dynamics::RcsConfig{})
      .def("initialize", &jihad::dynamics::ColdGasRcsModel::initialize,
           py::arg("initial_propellant_mass_kg"))
      .def("step", &jihad::dynamics::ColdGasRcsModel::step, py::arg("command"),
           py::arg("dt"), py::return_value_policy::reference_internal)
      .def("pressure_verdict",
           &jihad::dynamics::ColdGasRcsModel::pressure_verdict)
      .def_property_readonly("state", &jihad::dynamics::ColdGasRcsModel::state,
                             py::return_value_policy::reference_internal)
      .def_property_readonly("config",
                             &jihad::dynamics::ColdGasRcsModel::config)
      .def_property_readonly("thrusters",
                             &jihad::dynamics::ColdGasRcsModel::thrusters)
      .def_property_readonly("n_thrusters",
                             &jihad::dynamics::ColdGasRcsModel::n_thrusters);

  mrcs.def("thrust_at_pressure",
           &jihad::dynamics::ColdGasRcsModel::thrust_at_pressure,
           py::arg("nominal_thrust_N"), py::arg("pressure_Pa"),
           py::arg("reference_pressure_Pa"));
  mrcs.def("mass_flow_from_thrust",
           &jihad::dynamics::ColdGasRcsModel::mass_flow_from_thrust,
           py::arg("thrust_N"), py::arg("isp_s"));
  mrcs.def("pressure_after_blowdown",
           &jihad::dynamics::ColdGasRcsModel::pressure_after_blowdown,
           py::arg("p_old_Pa"), py::arg("m_old_kg"), py::arg("m_new_kg"),
           py::arg("gamma"));

  // ======================================================================
  // R3.7.1 — Liquid bipropellant engine submodule
  // @req SR-LE-001..006
  // ======================================================================
  auto mle = m.def_submodule(
      "liquid_engine",
      "Throttleable bipropellant rocket engine: pressure-fed and "
      "pump-fed feed systems with first-order spool dynamics, slew-"
      "limited throttle, and altitude-corrected Isp.");

  py::enum_<jihad::dynamics::LiquidEngineMode>(mle, "LiquidEngineMode")
      .value("PressureFed", jihad::dynamics::LiquidEngineMode::PressureFed)
      .value("PumpFed", jihad::dynamics::LiquidEngineMode::PumpFed);
  mle.def("liquid_engine_mode_name", &jihad::dynamics::liquid_engine_mode_name,
          py::arg("mode"));

  py::class_<jihad::dynamics::LiquidEngineSpec>(mle, "LiquidEngineSpec")
      .def(py::init<>())
      .def_readwrite("name", &jihad::dynamics::LiquidEngineSpec::name)
      .def_readwrite("mode", &jihad::dynamics::LiquidEngineSpec::mode)
      .def_readwrite("nominal_thrust_sl_N",
                     &jihad::dynamics::LiquidEngineSpec::nominal_thrust_sl_N)
      .def_readwrite("nominal_thrust_vac_N",
                     &jihad::dynamics::LiquidEngineSpec::nominal_thrust_vac_N)
      .def_readwrite("isp_sl_s", &jihad::dynamics::LiquidEngineSpec::isp_sl_s)
      .def_readwrite("isp_vac_s", &jihad::dynamics::LiquidEngineSpec::isp_vac_s)
      .def_readwrite(
          "nominal_chamber_pressure_Pa",
          &jihad::dynamics::LiquidEngineSpec::nominal_chamber_pressure_Pa)
      .def_readwrite("mixture_ratio",
                     &jihad::dynamics::LiquidEngineSpec::mixture_ratio)
      .def_readwrite("min_throttle",
                     &jihad::dynamics::LiquidEngineSpec::min_throttle)
      .def_readwrite("max_throttle",
                     &jihad::dynamics::LiquidEngineSpec::max_throttle)
      .def_readwrite("throttle_rate_per_s",
                     &jihad::dynamics::LiquidEngineSpec::throttle_rate_per_s)
      .def_readwrite("pump_spool_tau_s",
                     &jihad::dynamics::LiquidEngineSpec::pump_spool_tau_s)
      .def_readwrite("throat_area_m2",
                     &jihad::dynamics::LiquidEngineSpec::throat_area_m2)
      .def_readwrite("thrust_coefficient_cf",
                     &jihad::dynamics::LiquidEngineSpec::thrust_coefficient_cf)
      .def_readwrite("thermal_efficiency",
                     &jihad::dynamics::LiquidEngineSpec::thermal_efficiency);

  py::class_<jihad::dynamics::LiquidEngineInputs>(mle, "LiquidEngineInputs")
      .def(py::init<>())
      .def_readwrite("throttle_command",
                     &jihad::dynamics::LiquidEngineInputs::throttle_command)
      .def_readwrite("ambient_pressure_Pa",
                     &jihad::dynamics::LiquidEngineInputs::ambient_pressure_Pa);

  py::class_<jihad::dynamics::LiquidEngineState>(mle, "LiquidEngineState")
      .def_readonly("armed", &jihad::dynamics::LiquidEngineState::armed)
      .def_readonly("is_running",
                    &jihad::dynamics::LiquidEngineState::is_running)
      .def_readonly("throttle_command",
                    &jihad::dynamics::LiquidEngineState::throttle_command)
      .def_readonly("throttle_actual",
                    &jihad::dynamics::LiquidEngineState::throttle_actual)
      .def_readonly("pump_speed_norm",
                    &jihad::dynamics::LiquidEngineState::pump_speed_norm)
      .def_readonly("thrust_N", &jihad::dynamics::LiquidEngineState::thrust_N)
      .def_readonly("chamber_pressure_Pa",
                    &jihad::dynamics::LiquidEngineState::chamber_pressure_Pa)
      .def_readonly("mass_flow_kg_s",
                    &jihad::dynamics::LiquidEngineState::mass_flow_kg_s)
      .def_readonly("propellant_mass_kg",
                    &jihad::dynamics::LiquidEngineState::propellant_mass_kg)
      .def_readonly("cumulative_impulse_Ns",
                    &jihad::dynamics::LiquidEngineState::cumulative_impulse_Ns)
      .def_readonly("elapsed_burn_s",
                    &jihad::dynamics::LiquidEngineState::elapsed_burn_s)
      .def_readonly("restart_count",
                    &jihad::dynamics::LiquidEngineState::restart_count);

  py::enum_<jihad::dynamics::LiquidEngineVerdict>(mle, "LiquidEngineVerdict")
      .value("Idle", jihad::dynamics::LiquidEngineVerdict::Idle)
      .value("Nominal", jihad::dynamics::LiquidEngineVerdict::Nominal)
      .value("LowThrottle", jihad::dynamics::LiquidEngineVerdict::LowThrottle)
      .value("Depleted", jihad::dynamics::LiquidEngineVerdict::Depleted);
  mle.def("liquid_engine_verdict_label",
          &jihad::dynamics::liquid_engine_verdict_label, py::arg("verdict"));

  py::class_<jihad::dynamics::LiquidEngine,
             std::shared_ptr<jihad::dynamics::LiquidEngine>>(mle,
                                                             "LiquidEngine")
      .def(py::init<jihad::dynamics::LiquidEngineSpec>(), py::arg("spec"))
      .def("load_propellant", &jihad::dynamics::LiquidEngine::load_propellant,
           py::arg("propellant_mass_kg"))
      .def("arm", &jihad::dynamics::LiquidEngine::arm)
      .def("disarm", &jihad::dynamics::LiquidEngine::disarm)
      .def("step", &jihad::dynamics::LiquidEngine::step, py::arg("inputs"),
           py::arg("dt"), py::return_value_policy::reference_internal)
      .def("verdict", &jihad::dynamics::LiquidEngine::verdict)
      .def_property_readonly("spec", &jihad::dynamics::LiquidEngine::spec)
      .def_property_readonly("state", &jihad::dynamics::LiquidEngine::state,
                             py::return_value_policy::reference_internal);

  mle.def("isp_at_ambient_pressure",
          &jihad::dynamics::LiquidEngine::isp_at_ambient_pressure,
          py::arg("isp_sl_s"), py::arg("isp_vac_s"), py::arg("ambient_pa"));
  mle.def("thrust_at_ambient",
          &jihad::dynamics::LiquidEngine::thrust_at_ambient,
          py::arg("throttle"), py::arg("nominal_thrust_sl_N"),
          py::arg("nominal_thrust_vac_N"), py::arg("ambient_pa"));
  mle.def("slew_throttle", &jihad::dynamics::LiquidEngine::slew_throttle,
          py::arg("actual"), py::arg("command"), py::arg("rate_per_s"),
          py::arg("dt"));

  // ======================================================================
  // R3.7.2 — Hybrid rocket engine submodule
  // @req SR-HE-001..005
  // ======================================================================
  auto mhe = m.def_submodule(
      "hybrid_engine",
      "Hybrid rocket engine: solid fuel grain + liquid oxidizer with "
      "Marxman regression-rate model and 2D Isp(O/F, ambient) table.");

  py::class_<jihad::dynamics::HybridEngineSpec>(mhe, "HybridEngineSpec")
      .def(py::init<>())
      .def_readwrite("name", &jihad::dynamics::HybridEngineSpec::name)
      .def_readwrite("fuel_density_kg_m3",
                     &jihad::dynamics::HybridEngineSpec::fuel_density_kg_m3)
      .def_readwrite("grain_outer_radius_m",
                     &jihad::dynamics::HybridEngineSpec::grain_outer_radius_m)
      .def_readwrite("grain_length_m",
                     &jihad::dynamics::HybridEngineSpec::grain_length_m)
      .def_readwrite("initial_port_radius_m",
                     &jihad::dynamics::HybridEngineSpec::initial_port_radius_m)
      .def_readwrite("regression_a_m_s",
                     &jihad::dynamics::HybridEngineSpec::regression_a_m_s)
      .def_readwrite("regression_n",
                     &jihad::dynamics::HybridEngineSpec::regression_n)
      .def_readwrite("regression_m",
                     &jihad::dynamics::HybridEngineSpec::regression_m)
      .def_readwrite("isp_sl_lean_s",
                     &jihad::dynamics::HybridEngineSpec::isp_sl_lean_s)
      .def_readwrite("isp_sl_design_s",
                     &jihad::dynamics::HybridEngineSpec::isp_sl_design_s)
      .def_readwrite("isp_sl_rich_s",
                     &jihad::dynamics::HybridEngineSpec::isp_sl_rich_s)
      .def_readwrite("isp_vac_lean_s",
                     &jihad::dynamics::HybridEngineSpec::isp_vac_lean_s)
      .def_readwrite("isp_vac_design_s",
                     &jihad::dynamics::HybridEngineSpec::isp_vac_design_s)
      .def_readwrite("isp_vac_rich_s",
                     &jihad::dynamics::HybridEngineSpec::isp_vac_rich_s)
      .def_readwrite("of_lean", &jihad::dynamics::HybridEngineSpec::of_lean)
      .def_readwrite("of_design", &jihad::dynamics::HybridEngineSpec::of_design)
      .def_readwrite("of_rich", &jihad::dynamics::HybridEngineSpec::of_rich)
      .def_readwrite("max_ox_flow_kg_s",
                     &jihad::dynamics::HybridEngineSpec::max_ox_flow_kg_s)
      .def_readwrite("of_low_factor",
                     &jihad::dynamics::HybridEngineSpec::of_low_factor)
      .def_readwrite("of_high_factor",
                     &jihad::dynamics::HybridEngineSpec::of_high_factor);

  py::class_<jihad::dynamics::HybridEngineInputs>(mhe, "HybridEngineInputs")
      .def(py::init<>())
      .def_readwrite(
          "oxidizer_flow_command_kg_s",
          &jihad::dynamics::HybridEngineInputs::oxidizer_flow_command_kg_s)
      .def_readwrite("ambient_pressure_Pa",
                     &jihad::dynamics::HybridEngineInputs::ambient_pressure_Pa);

  py::class_<jihad::dynamics::HybridEngineState>(mhe, "HybridEngineState")
      .def_readonly("armed", &jihad::dynamics::HybridEngineState::armed)
      .def_readonly("is_running",
                    &jihad::dynamics::HybridEngineState::is_running)
      .def_readonly("port_radius_m",
                    &jihad::dynamics::HybridEngineState::port_radius_m)
      .def_readonly("regression_rate_m_s",
                    &jihad::dynamics::HybridEngineState::regression_rate_m_s)
      .def_readonly("oxidizer_flow_kg_s",
                    &jihad::dynamics::HybridEngineState::oxidizer_flow_kg_s)
      .def_readonly("fuel_flow_kg_s",
                    &jihad::dynamics::HybridEngineState::fuel_flow_kg_s)
      .def_readonly("of_ratio", &jihad::dynamics::HybridEngineState::of_ratio)
      .def_readonly("isp_s", &jihad::dynamics::HybridEngineState::isp_s)
      .def_readonly("thrust_N", &jihad::dynamics::HybridEngineState::thrust_N)
      .def_readonly("fuel_mass_remaining_kg",
                    &jihad::dynamics::HybridEngineState::fuel_mass_remaining_kg)
      .def_readonly(
          "oxidizer_mass_remaining_kg",
          &jihad::dynamics::HybridEngineState::oxidizer_mass_remaining_kg)
      .def_readonly("cumulative_impulse_Ns",
                    &jihad::dynamics::HybridEngineState::cumulative_impulse_Ns)
      .def_readonly("elapsed_burn_s",
                    &jihad::dynamics::HybridEngineState::elapsed_burn_s);

  py::enum_<jihad::dynamics::HybridEngineVerdict>(mhe, "HybridEngineVerdict")
      .value("Idle", jihad::dynamics::HybridEngineVerdict::Idle)
      .value("Nominal", jihad::dynamics::HybridEngineVerdict::Nominal)
      .value("OffMixture", jihad::dynamics::HybridEngineVerdict::OffMixture)
      .value("Depleted", jihad::dynamics::HybridEngineVerdict::Depleted);
  mhe.def("hybrid_engine_verdict_label",
          &jihad::dynamics::hybrid_engine_verdict_label, py::arg("verdict"));

  py::class_<jihad::dynamics::HybridEngine,
             std::shared_ptr<jihad::dynamics::HybridEngine>>(mhe,
                                                             "HybridEngine")
      .def(py::init<jihad::dynamics::HybridEngineSpec>(), py::arg("spec"))
      .def("load_propellant", &jihad::dynamics::HybridEngine::load_propellant,
           py::arg("oxidizer_mass_kg"))
      .def("arm", &jihad::dynamics::HybridEngine::arm)
      .def("disarm", &jihad::dynamics::HybridEngine::disarm)
      .def("step", &jihad::dynamics::HybridEngine::step, py::arg("inputs"),
           py::arg("dt"), py::return_value_policy::reference_internal)
      .def("verdict", &jihad::dynamics::HybridEngine::verdict)
      .def_property_readonly("spec", &jihad::dynamics::HybridEngine::spec)
      .def_property_readonly("state", &jihad::dynamics::HybridEngine::state,
                             py::return_value_policy::reference_internal);

  mhe.def("regression_rate_m_s",
          &jihad::dynamics::HybridEngine::regression_rate_m_s, py::arg("a"),
          py::arg("n"), py::arg("m"), py::arg("G_ox_kg_m2_s"),
          py::arg("grain_length_m"));
  mhe.def("fuel_mass_flow_kg_s",
          &jihad::dynamics::HybridEngine::fuel_mass_flow_kg_s,
          py::arg("fuel_density_kg_m3"), py::arg("port_radius_m"),
          py::arg("grain_length_m"), py::arg("regression_rate_m_s"));
  mhe.def("isp_at_of_and_ambient",
          &jihad::dynamics::HybridEngine::isp_at_of_and_ambient,
          py::arg("spec"), py::arg("of_ratio"), py::arg("ambient_pa"));
  mhe.def("initial_fuel_mass_kg",
          &jihad::dynamics::HybridEngine::initial_fuel_mass_kg,
          py::arg("spec"));

  // ======================================================================
  // R3.8.3 — Spin stabilization submodule
  // @req SR-SPN-001..005
  // ======================================================================
  auto mspin = m.def_submodule(
      "spin", "Spin-stabilized rocket dynamics: Magnus body-frame force, "
              "gyroscopic precession, spin decay, and Murphy gyroscopic "
              "stability factor (Sg).  Stateless / pure given inputs.");

  py::class_<jihad::dynamics::SpinStabilizationSpec>(mspin,
                                                     "SpinStabilizationSpec")
      .def(py::init<>())
      .def_readwrite("name", &jihad::dynamics::SpinStabilizationSpec::name)
      .def_readwrite("body_diameter_m",
                     &jihad::dynamics::SpinStabilizationSpec::body_diameter_m)
      .def_readwrite("reference_area_m2",
                     &jihad::dynamics::SpinStabilizationSpec::reference_area_m2)
      .def_readwrite("I_x_kg_m2",
                     &jihad::dynamics::SpinStabilizationSpec::I_x_kg_m2)
      .def_readwrite("I_y_kg_m2",
                     &jihad::dynamics::SpinStabilizationSpec::I_y_kg_m2)
      .def_readwrite(
          "magnus_coeff_y_per_rad",
          &jihad::dynamics::SpinStabilizationSpec::magnus_coeff_y_per_rad)
      .def_readwrite(
          "magnus_coeff_z_per_rad",
          &jihad::dynamics::SpinStabilizationSpec::magnus_coeff_z_per_rad)
      .def_readwrite(
          "pitching_moment_coeff_alpha",
          &jihad::dynamics::SpinStabilizationSpec::pitching_moment_coeff_alpha)
      .def_readwrite(
          "rolling_damping_coeff",
          &jihad::dynamics::SpinStabilizationSpec::rolling_damping_coeff)
      // J-MC.AERO.TIER2.MAGNUS-WIRE (2026-06-07) — Magnus dispersion
      // multiplier (uniform scale on C_Y_p + C_Z_p). Default 1.0 ⇒
      // bit-exact (Rule #20). Envelope [0.1, 10.0] enforced in C++
      // ctor (Rule #13). Propagated from RunRequest.magnus_multiplier
      // via _build_spin_model(magnus_multiplier=...).
      .def_readwrite("magnus_multiplier",
                     &jihad::dynamics::SpinStabilizationSpec::magnus_multiplier)
      .def_readwrite("min_airspeed_m_s",
                     &jihad::dynamics::SpinStabilizationSpec::min_airspeed_m_s)
      .def_readwrite(
          "min_spin_rate_rad_s",
          &jihad::dynamics::SpinStabilizationSpec::min_spin_rate_rad_s);

  py::class_<jihad::dynamics::SpinStabilizationInputs>(
      mspin, "SpinStabilizationInputs")
      .def(py::init<>())
      .def_readwrite(
          "omega_spin_rad_s",
          &jihad::dynamics::SpinStabilizationInputs::omega_spin_rad_s)
      .def_readwrite("sideslip_rad",
                     &jihad::dynamics::SpinStabilizationInputs::sideslip_rad)
      .def_readwrite("airspeed_m_s",
                     &jihad::dynamics::SpinStabilizationInputs::airspeed_m_s)
      .def_readwrite(
          "dynamic_pressure_pa",
          &jihad::dynamics::SpinStabilizationInputs::dynamic_pressure_pa)
      .def_readwrite(
          "applied_torque_y_Nm",
          &jihad::dynamics::SpinStabilizationInputs::applied_torque_y_Nm)
      .def_readwrite(
          "applied_torque_z_Nm",
          &jihad::dynamics::SpinStabilizationInputs::applied_torque_z_Nm);

  py::class_<jihad::dynamics::SpinStabilizationState>(mspin,
                                                      "SpinStabilizationState")
      .def(py::init<>())
      .def_property(
          "magnus_force_body_N",
          [](const jihad::dynamics::SpinStabilizationState &s)
              -> jihad::Vector3 { return s.magnus_force_body_N; },
          [](jihad::dynamics::SpinStabilizationState &s,
             const Eigen::Ref<const jihad::Vector3> &v) {
            s.magnus_force_body_N = v;
          })
      .def_property(
          "precession_omega_body_rad_s",
          [](const jihad::dynamics::SpinStabilizationState &s)
              -> jihad::Vector3 { return s.precession_omega_body_rad_s; },
          [](jihad::dynamics::SpinStabilizationState &s,
             const Eigen::Ref<const jihad::Vector3> &v) {
            s.precession_omega_body_rad_s = v;
          })
      .def_readwrite(
          "spin_decay_rate_rad_s2",
          &jihad::dynamics::SpinStabilizationState::spin_decay_rate_rad_s2)
      .def_readwrite(
          "stability_factor_sg",
          &jihad::dynamics::SpinStabilizationState::stability_factor_sg);

  py::enum_<jihad::dynamics::SpinVerdict>(mspin, "SpinVerdict")
      .value("Unstable", jihad::dynamics::SpinVerdict::Unstable)
      .value("Marginal", jihad::dynamics::SpinVerdict::Marginal)
      .value("Stable", jihad::dynamics::SpinVerdict::Stable)
      .value("Insufficient", jihad::dynamics::SpinVerdict::Insufficient);

  mspin.def("spin_verdict_label", &jihad::dynamics::spin_verdict_label,
            py::arg("verdict"));

  py::class_<jihad::dynamics::SpinStabilizationModel,
             std::shared_ptr<jihad::dynamics::SpinStabilizationModel>>(
      mspin, "SpinStabilizationModel")
      .def(py::init<jihad::dynamics::SpinStabilizationSpec>(), py::arg("spec"))
      .def("evaluate", &jihad::dynamics::SpinStabilizationModel::evaluate,
           py::arg("inputs"))
      .def("verdict", &jihad::dynamics::SpinStabilizationModel::verdict,
           py::arg("inputs"), py::arg("state"))
      .def_property_readonly("spec",
                             &jihad::dynamics::SpinStabilizationModel::spec);

  mspin.def(
      "magnus_force_body",
      [](double Cyp, double Czp, double q_pa, double S_ref_m2, double D_m,
         double omega_spin_rad_s, double V_inf_m_s,
         double sideslip_rad) -> jihad::Vector3 {
        return jihad::dynamics::SpinStabilizationModel::magnus_force_body(
            Cyp, Czp, q_pa, S_ref_m2, D_m, omega_spin_rad_s, V_inf_m_s,
            sideslip_rad);
      },
      py::arg("Cyp"), py::arg("Czp"), py::arg("q_pa"), py::arg("S_ref_m2"),
      py::arg("D_m"), py::arg("omega_spin_rad_s"), py::arg("V_inf_m_s"),
      py::arg("sideslip_rad"));

  mspin.def(
      "precession_omega_body",
      [](double I_x_kg_m2, double omega_spin_rad_s, double tau_y_Nm,
         double tau_z_Nm) -> jihad::Vector3 {
        return jihad::dynamics::SpinStabilizationModel::precession_omega_body(
            I_x_kg_m2, omega_spin_rad_s, tau_y_Nm, tau_z_Nm);
      },
      py::arg("I_x_kg_m2"), py::arg("omega_spin_rad_s"), py::arg("tau_y_Nm"),
      py::arg("tau_z_Nm"));

  mspin.def("spin_decay_rate_rad_s2",
            &jihad::dynamics::SpinStabilizationModel::spin_decay_rate_rad_s2,
            py::arg("Clp"), py::arg("q_pa"), py::arg("S_ref_m2"),
            py::arg("D_m"), py::arg("I_x_kg_m2"), py::arg("omega_spin_rad_s"));

  mspin.def("stability_factor_sg",
            &jihad::dynamics::SpinStabilizationModel::stability_factor_sg,
            py::arg("I_x_kg_m2"), py::arg("I_y_kg_m2"),
            py::arg("omega_spin_rad_s"), py::arg("q_pa"), py::arg("S_ref_m2"),
            py::arg("D_m"), py::arg("Cma"));

  // ======================================================================
  // R3.8.1 — Hypersonic aero corrections submodule
  // @req SR-AER-HMA-001..004
  // ======================================================================
  auto mhma = m.def_submodule(
      "high_mach_aero",
      "Hypersonic aerodynamic corrections (Mach > 5): modified-"
      "Newtonian Cp, real-gas effective gamma, Eckert reference "
      "temperature, and Van Driest II skin-friction factor. "
      "Pure / stateless — every entry point is a free function on "
      "the HighMachAero class.");

  py::register_exception<jihad::dynamics::HighMachAeroError>(
      mhma, "HighMachAeroError");

  mhma.attr("GAMMA_AIR_COLD") = jihad::dynamics::HighMachAero::GAMMA_AIR_COLD;
  mhma.attr("CP_MAX_NEWTONIAN_LIMIT") =
      jihad::dynamics::HighMachAero::CP_MAX_NEWTONIAN_LIMIT;

  mhma.def("cp_max_modified_newtonian",
           &jihad::dynamics::HighMachAero::cp_max_modified_newtonian,
           py::arg("mach"),
           py::arg("gamma") = jihad::dynamics::HighMachAero::GAMMA_AIR_COLD,
           "Stagnation Cp from the Rayleigh pitot tube formula "
           "(Anderson §3.4 eq. 3.50).  As M -> infinity at gamma=1.4, "
           "Cp_max -> 1.839; the classical Newtonian limit Cp_max = 2 "
           "is the gamma -> 1 asymptote.");

  mhma.def("cp_modified_newtonian",
           &jihad::dynamics::HighMachAero::cp_modified_newtonian,
           py::arg("theta_local_rad"), py::arg("mach"),
           py::arg("gamma") = jihad::dynamics::HighMachAero::GAMMA_AIR_COLD,
           "Local Cp on a body surface inclined by theta_local "
           "radians to the freestream (Cp = Cp_max sin^2 theta).  "
           "Returns 0 for theta <= 0 (shadow side).");

  mhma.def("gamma_effective", &jihad::dynamics::HighMachAero::gamma_effective,
           py::arg("t_stagnation_K"),
           "Effective gamma vs stagnation temperature — Hermite "
           "smoothstep fit between cold-air gamma=1.40 (T <= 1000 K) "
           "and full-dissociation gamma=1.20 (T >= 8000 K).");

  mhma.def("stagnation_temperature_K",
           &jihad::dynamics::HighMachAero::stagnation_temperature_K,
           py::arg("t_freestream_K"), py::arg("mach"),
           py::arg("gamma") = jihad::dynamics::HighMachAero::GAMMA_AIR_COLD,
           "Total / stagnation temperature for an ideal gas at Mach "
           "M (Anderson §6.2 eq. 6.46).");

  mhma.def("eckert_reference_temperature_K",
           &jihad::dynamics::HighMachAero::eckert_reference_temperature_K,
           py::arg("t_freestream_K"), py::arg("mach"), py::arg("t_wall_K"),
           "Eckert reference temperature for skin-friction and "
           "convective-heating reduction (Anderson §6.5 eq. 6.79).");

  mhma.def("van_driest_II_factor",
           &jihad::dynamics::HighMachAero::van_driest_II_factor,
           py::arg("mach"), py::arg("t_wall_K"), py::arg("t_freestream_K"),
           py::arg("gamma") = jihad::dynamics::HighMachAero::GAMMA_AIR_COLD,
           "Van Driest II compressibility factor Fc = Cf_inc / Cf_comp "
           "(Anderson §6.6).  At M=0 it returns 1 (incompressible "
           "limit).");

  mhma.def("cf_schultz_grunow_incompressible",
           &jihad::dynamics::HighMachAero::cf_schultz_grunow_incompressible,
           py::arg("reynolds_x"),
           "Incompressible turbulent skin-friction coefficient via "
           "the Schultz-Grunow law 0.37 (log10 Re_x)^(-2.584).");

  mhma.def("cf_van_driest_2", &jihad::dynamics::HighMachAero::cf_van_driest_2,
           py::arg("reynolds_x"), py::arg("mach"), py::arg("t_wall_K"),
           py::arg("t_freestream_K"),
           py::arg("gamma") = jihad::dynamics::HighMachAero::GAMMA_AIR_COLD,
           "Compressible turbulent Cf via Schultz-Grunow + Van Driest "
           "II — Cf_inc(Re_x) / Fc(M, T_w/T_inf, gamma).");

  mhma.def("adiabatic_wall_temperature_K",
           &jihad::dynamics::HighMachAero::adiabatic_wall_temperature_K,
           py::arg("t_freestream_K"), py::arg("mach"),
           py::arg("gamma") = jihad::dynamics::HighMachAero::GAMMA_AIR_COLD,
           py::arg("recovery_factor") = 0.89,
           "Adiabatic / recovery wall temperature for a turbulent BL "
           "(Anderson §6.5).");

  // ======================================================================
  // R3.8.2 — TPS ablation model submodule
  // @req SR-AER-ABL-001..004
  // ======================================================================
  auto mabl = m.def_submodule(
      "ablation", "Thermal Protection System ablation: stagnation heat flux -> "
                  "mass loss -> nose recession -> CG shift.  Forward-Euler "
                  "integrator over a stateless mass-flux helper.");

  py::register_exception<jihad::dynamics::AblationError>(mabl, "AblationError");

  py::enum_<jihad::dynamics::AblationMode>(mabl, "AblationMode")
      .value("Sublimation", jihad::dynamics::AblationMode::Sublimation)
      .value("Charring", jihad::dynamics::AblationMode::Charring);

  py::class_<jihad::dynamics::AblationMaterial>(mabl, "AblationMaterial")
      .def(py::init<>())
      .def_readwrite("heat_of_ablation_J_kg",
                     &jihad::dynamics::AblationMaterial::heat_of_ablation_J_kg)
      .def_readwrite("density_kg_m3",
                     &jihad::dynamics::AblationMaterial::density_kg_m3)
      .def_readwrite("efficiency",
                     &jihad::dynamics::AblationMaterial::efficiency)
      .def_readwrite("mode", &jihad::dynamics::AblationMaterial::mode)
      .def_readwrite("t_pyrolysis_K",
                     &jihad::dynamics::AblationMaterial::t_pyrolysis_K);

  py::class_<jihad::dynamics::AblationGeometry>(mabl, "AblationGeometry")
      .def(py::init<>())
      .def_readwrite("x_nose_m", &jihad::dynamics::AblationGeometry::x_nose_m)
      .def_readwrite("exposed_area_m2",
                     &jihad::dynamics::AblationGeometry::exposed_area_m2)
      .def_readwrite("total_mass_initial_kg",
                     &jihad::dynamics::AblationGeometry::total_mass_initial_kg);

  py::class_<jihad::dynamics::AblationStepInputs>(mabl, "AblationStepInputs")
      .def(py::init<>())
      .def_readwrite(
          "stagnation_heat_flux_W_m2",
          &jihad::dynamics::AblationStepInputs::stagnation_heat_flux_W_m2)
      .def_readwrite(
          "surface_temperature_K",
          &jihad::dynamics::AblationStepInputs::surface_temperature_K);

  py::class_<jihad::dynamics::AblationState>(mabl, "AblationState")
      .def(py::init<>())
      .def_readwrite("mass_loss_kg",
                     &jihad::dynamics::AblationState::mass_loss_kg)
      .def_readwrite("recession_m",
                     &jihad::dynamics::AblationState::recession_m)
      .def_readwrite("cg_shift_x_m",
                     &jihad::dynamics::AblationState::cg_shift_x_m)
      .def_readwrite("last_mdot_kg_s",
                     &jihad::dynamics::AblationState::last_mdot_kg_s)
      .def_readwrite("simulation_time_s",
                     &jihad::dynamics::AblationState::simulation_time_s);

  py::class_<jihad::dynamics::AblationModel,
             std::shared_ptr<jihad::dynamics::AblationModel>>(mabl,
                                                              "AblationModel")
      .def(py::init<jihad::dynamics::AblationMaterial,
                    jihad::dynamics::AblationGeometry>(),
           py::arg("material"), py::arg("geometry"))
      .def("step", &jihad::dynamics::AblationModel::step, py::arg("inputs"),
           py::arg("dt"), py::return_value_policy::reference_internal,
           "Advance the ablation state by dt seconds (forward Euler).")
      .def("reset", &jihad::dynamics::AblationModel::reset,
           "Zero the integrators (mass loss, recession, CG shift, "
           "simulation time).")
      .def("fraction_remaining",
           &jihad::dynamics::AblationModel::fraction_remaining,
           py::arg("recession_limit_m"),
           "Fraction of the supplied recession limit still remaining "
           "(1.0 = pristine, 0.0 = burned through).")
      .def_property_readonly("state", &jihad::dynamics::AblationModel::state,
                             py::return_value_policy::reference_internal)
      .def_property_readonly("material",
                             &jihad::dynamics::AblationModel::material,
                             py::return_value_policy::reference_internal)
      .def_property_readonly("geometry",
                             &jihad::dynamics::AblationModel::geometry,
                             py::return_value_policy::reference_internal);

  mabl.def("mass_flux_kg_s_m2",
           &jihad::dynamics::AblationModel::mass_flux_kg_s_m2,
           py::arg("material"), py::arg("stagnation_flux_W_m2"),
           py::arg("surface_temperature_K"),
           "Per-area mass-loss flux at the wall (kg / (s m^2)). "
           "Multiply by exposed area to get total kg/s.");

  // ======================================================================
  // GNC submodule
  // ======================================================================
  auto mgnc = m.def_submodule("gnc", "Guidance, Navigation & Control.");

  // J-ATH.2.1 — speed-hold autothrottle config (cruise Mach-hold PI law).
  py::class_<jihad::gnc::AutothrottleConfig>(mgnc, "AutothrottleConfig")
      // J-SIM-AUTOTHROTTLE-DEADBAND (2026-06-03) — added below.
      .def(py::init<>())
      .def_readwrite("target_mach",
                     &jihad::gnc::AutothrottleConfig::target_mach)
      .def_readwrite("kp", &jihad::gnc::AutothrottleConfig::kp)
      .def_readwrite("ki", &jihad::gnc::AutothrottleConfig::ki)
      .def_readwrite("throttle_min",
                     &jihad::gnc::AutothrottleConfig::throttle_min)
      .def_readwrite("throttle_max",
                     &jihad::gnc::AutothrottleConfig::throttle_max)
      .def_readwrite("deadband_mach",
                     &jihad::gnc::AutothrottleConfig::deadband_mach);

  py::class_<jihad::gnc::Autothrottle>(mgnc, "Autothrottle")
      .def(py::init<jihad::gnc::AutothrottleConfig>(), py::arg("config"))
      .def("compute", &jihad::gnc::Autothrottle::compute, py::arg("mach_now"),
           py::arg("dt_s"))
      .def("reset", &jihad::gnc::Autothrottle::reset)
      .def_property_readonly("integral", &jihad::gnc::Autothrottle::integral)
      .def_property_readonly("last_throttle",
                             &jihad::gnc::Autothrottle::last_throttle);

  // Altitude-hold PD+trim config (vertical-plane twin of the autothrottle).
  py::class_<jihad::gnc::AltitudeHoldConfig>(mgnc, "AltitudeHoldConfig")
      .def(py::init<>())
      .def_readwrite("target_altitude_m",
                     &jihad::gnc::AltitudeHoldConfig::target_altitude_m)
      .def_readwrite("k_alt", &jihad::gnc::AltitudeHoldConfig::k_alt)
      .def_readwrite("k_vz", &jihad::gnc::AltitudeHoldConfig::k_vz)
      .def_readwrite("k_i", &jihad::gnc::AltitudeHoldConfig::k_i)
      .def_readwrite("alpha_trim_rad",
                     &jihad::gnc::AltitudeHoldConfig::alpha_trim_rad)
      .def_readwrite("max_alpha_rad",
                     &jihad::gnc::AltitudeHoldConfig::max_alpha_rad)
      .def_readwrite("integral_clamp_rad",
                     &jihad::gnc::AltitudeHoldConfig::integral_clamp_rad);

  py::class_<jihad::gnc::AltitudeHold>(mgnc, "AltitudeHold")
      .def(py::init<jihad::gnc::AltitudeHoldConfig>(), py::arg("config"))
      .def("compute", &jihad::gnc::AltitudeHold::compute, py::arg("altitude_m"),
           py::arg("vz_down_mps"), py::arg("dt_s"))
      .def("reset", &jihad::gnc::AltitudeHold::reset)
      .def_property_readonly("integral", &jihad::gnc::AltitudeHold::integral)
      .def_property_readonly("last_alpha",
                             &jihad::gnc::AltitudeHold::last_alpha);

  // ----- Types -----
  py::enum_<jihad::gnc::MissionMode>(mgnc, "MissionMode")
      .value("Standby", jihad::gnc::MissionMode::Standby)
      .value("Boost", jihad::gnc::MissionMode::Boost)
      .value("Midcourse", jihad::gnc::MissionMode::Midcourse)
      .value("Terminal", jihad::gnc::MissionMode::Terminal)
      .value("Intercept", jihad::gnc::MissionMode::Intercept)
      .value("Coast", jihad::gnc::MissionMode::Coast)
      .value("Recovery", jihad::gnc::MissionMode::Recovery);
  mgnc.def("mission_mode_name", &jihad::gnc::mission_mode_name,
           py::arg("mode"));
  mgnc.def("parse_mission_mode", &jihad::gnc::parse_mission_mode,
           py::arg("name"));

  // J-ATM-UNIFY.1 — AirDataSource + AirDataState mirror. See types.hpp
  // for the contract; this is a pass-through binding (no logic in Python).
  py::enum_<jihad::gnc::AirDataSource>(mgnc, "AirDataSource")
      .value("Unset", jihad::gnc::AirDataSource::Unset)
      .value("IsaFallback", jihad::gnc::AirDataSource::IsaFallback)
      .value("ProfileDensityGroundSpeed",
             jihad::gnc::AirDataSource::ProfileDensityGroundSpeed)
      .value("TruthReferenceVRel",
             jihad::gnc::AirDataSource::TruthReferenceVRel)
      .value("SensedAirData", jihad::gnc::AirDataSource::SensedAirData);

  py::enum_<jihad::gnc::DynamicPressureSampleBoundary>(
      mgnc, "DynamicPressureSampleBoundary")
      .value("CurrentSchedulerTick",
             jihad::gnc::DynamicPressureSampleBoundary::
                 CurrentSchedulerTick)
      .value("PreviousSchedulerTick",
             jihad::gnc::DynamicPressureSampleBoundary::
                 PreviousSchedulerTick);

  py::class_<jihad::gnc::AirDataState>(mgnc, "AirDataState")
      .def(py::init<>())
      .def_readwrite("mach", &jihad::gnc::AirDataState::mach)
      .def_readwrite("altitude_msl_m",
                     &jihad::gnc::AirDataState::altitude_msl_m)
      .def_readwrite("q_dynamic_pa", &jihad::gnc::AirDataState::q_dynamic_pa)
      .def_readwrite("density_kg_m3", &jihad::gnc::AirDataState::density_kg_m3)
      .def_readwrite("speed_of_sound_mps",
                     &jihad::gnc::AirDataState::speed_of_sound_mps)
      .def_readwrite("source", &jihad::gnc::AirDataState::source)
      .def_readwrite("valid", &jihad::gnc::AirDataState::valid);

#define DEF_VEC3(cls, field)                                                   \
  .def_property(                                                               \
      #field,                                                                  \
      [](const cls &s) -> Eigen::Vector3d {                                    \
        return Eigen::Vector3d(s.field);                                       \
      },                                                                       \
      [](cls &s, const Eigen::Ref<const Eigen::Vector3d> &v) { s.field = v; })
#define DEF_VEC4(cls, field)                                                   \
  .def_property(                                                               \
      #field,                                                                  \
      [](const cls &s) -> Eigen::Vector4d {                                    \
        return Eigen::Vector4d(s.field);                                       \
      },                                                                       \
      [](cls &s, const Eigen::Ref<const Eigen::Vector4d> &v) { s.field = v; })
#define DEF_VEC2(cls, field)                                                   \
  .def_property(                                                               \
      #field,                                                                  \
      [](const cls &s) -> Eigen::Vector2d {                                    \
        return Eigen::Vector2d(s.field);                                       \
      },                                                                       \
      [](cls &s, const Eigen::Ref<const Eigen::Vector2d> &v) { s.field = v; })

  py::class_<jihad::gnc::NavState, std::shared_ptr<jihad::gnc::NavState>>(
      mgnc, "NavState")
      .def(py::init<>())
      .def_readwrite("t", &jihad::gnc::NavState::t)
          DEF_VEC3(jihad::gnc::NavState, pos_ned)
              DEF_VEC3(jihad::gnc::NavState, vel_ned)
                  DEF_VEC4(jihad::gnc::NavState, quat)
                      DEF_VEC3(jihad::gnc::NavState, omega_body)
                          DEF_VEC3(jihad::gnc::NavState, accel_body)
      .def_readwrite("has_accel_body", &jihad::gnc::NavState::has_accel_body)
      .def_readwrite("mass", &jihad::gnc::NavState::mass)
      .def_readwrite("thrust", &jihad::gnc::NavState::thrust)
      .def_readwrite("lat", &jihad::gnc::NavState::lat)
      .def_readwrite("lon", &jihad::gnc::NavState::lon)
      .def_readwrite("alt", &jihad::gnc::NavState::alt)
          DEF_VEC4(jihad::gnc::NavState, actuator_positions)
      .def_readwrite("has_actuator_positions",
                     &jihad::gnc::NavState::has_actuator_positions)
          DEF_VEC3(jihad::gnc::NavState, los_rate_meas_ned)
      .def_readwrite("has_los_rate_meas",
                     &jihad::gnc::NavState::has_los_rate_meas)
      .def_readwrite("seeker_gated", &jihad::gnc::NavState::seeker_gated)
          DEF_VEC3(jihad::gnc::NavState, target_accel_est_ned)
      .def_readwrite("has_target_accel_est",
                     &jihad::gnc::NavState::has_target_accel_est)
      .def_readwrite("air_data", &jihad::gnc::NavState::air_data)
      .def_readwrite("previous_q_dynamic_pa",
                     &jihad::gnc::NavState::previous_q_dynamic_pa)
      .def_readwrite("has_previous_q_dynamic_pa",
                     &jihad::gnc::NavState::has_previous_q_dynamic_pa)
      .def_readwrite("covariance", &jihad::gnc::NavState::covariance)
      .def_readwrite("has_covariance", &jihad::gnc::NavState::has_covariance)
      .def_readwrite("flight_phase", &jihad::gnc::NavState::flight_phase)
      .def_readwrite("stage_index", &jihad::gnc::NavState::stage_index);

  // Ch.6 Practical Evasive Maneuvers — shapes TargetState.accel_ned over time.
  py::enum_<jihad::gnc::TargetManeuverKind>(mgnc, "TargetManeuverKind")
      .value("Constant", jihad::gnc::TargetManeuverKind::Constant)
      .value("Weave", jihad::gnc::TargetManeuverKind::Weave)
      .value("VerticalS", jihad::gnc::TargetManeuverKind::VerticalS);

  py::class_<jihad::gnc::TargetState, std::shared_ptr<jihad::gnc::TargetState>>(
      mgnc, "TargetState")
      .def(py::init<>())
      .def_readwrite("lat", &jihad::gnc::TargetState::lat)
      .def_readwrite("lon", &jihad::gnc::TargetState::lon)
      .def_readwrite("alt", &jihad::gnc::TargetState::alt)
          DEF_VEC3(jihad::gnc::TargetState, pos_ned_launch)
      .def_readwrite("has_pos_ned_launch",
                     &jihad::gnc::TargetState::has_pos_ned_launch)
          DEF_VEC3(jihad::gnc::TargetState, vel_ned)
              DEF_VEC3(jihad::gnc::TargetState, accel_ned)
      .def_readwrite("maneuver_kind", &jihad::gnc::TargetState::maneuver_kind)
      .def_readwrite("maneuver_freq_rad_s",
                     &jihad::gnc::TargetState::maneuver_freq_rad_s)
      .def_readwrite("moving", &jihad::gnc::TargetState::moving)
      .def_readwrite("surface_type", &jihad::gnc::TargetState::surface_type);

  py::class_<jihad::gnc::GuidanceCmd, std::shared_ptr<jihad::gnc::GuidanceCmd>>(
      mgnc, "GuidanceCmd")
      .def(py::init<>())
      .def_readwrite("mode", &jihad::gnc::GuidanceCmd::mode)
          DEF_VEC3(jihad::gnc::GuidanceCmd, accel_cmd_ned)
      .def_readwrite("has_accel_cmd", &jihad::gnc::GuidanceCmd::has_accel_cmd)
          DEF_VEC3(jihad::gnc::GuidanceCmd, accel_cmd_raw_ned)
      .def_readwrite("has_accel_cmd_raw",
                     &jihad::gnc::GuidanceCmd::has_accel_cmd_raw)
      .def_readwrite("accel_cmd_limited",
                     &jihad::gnc::GuidanceCmd::accel_cmd_limited)
          DEF_VEC4(jihad::gnc::GuidanceCmd, quat_cmd)
      .def_readwrite("has_quat_cmd", &jihad::gnc::GuidanceCmd::has_quat_cmd)
          DEF_VEC3(jihad::gnc::GuidanceCmd, omega_cmd)
      .def_readwrite("has_omega_cmd", &jihad::gnc::GuidanceCmd::has_omega_cmd)
      .def_readwrite("thrust_cmd", &jihad::gnc::GuidanceCmd::thrust_cmd)
      .def_readwrite("has_thrust_cmd", &jihad::gnc::GuidanceCmd::has_thrust_cmd)
          DEF_VEC3(jihad::gnc::GuidanceCmd, los_los_rate)
      .def_readwrite("has_los_los_rate",
                     &jihad::gnc::GuidanceCmd::has_los_los_rate)
      .def_readwrite("time_to_go", &jihad::gnc::GuidanceCmd::time_to_go)
      .def_readwrite("has_time_to_go", &jihad::gnc::GuidanceCmd::has_time_to_go)
          DEF_VEC3(jihad::gnc::GuidanceCmd, angular_accel_cmd_raw_body)
      .def_readwrite("has_angular_accel_cmd_raw",
                     &jihad::gnc::GuidanceCmd::has_angular_accel_cmd_raw)
      .def_readwrite("angular_accel_cmd_limited",
                     &jihad::gnc::GuidanceCmd::angular_accel_cmd_limited)
          DEF_VEC3(jihad::gnc::GuidanceCmd, angular_accel_cmd_body)
      .def_readwrite("has_angular_accel_cmd",
                     &jihad::gnc::GuidanceCmd::has_angular_accel_cmd)
          DEF_VEC4(jihad::gnc::GuidanceCmd, fin_cmd_direct)
      .def_readwrite("has_fin_cmd_direct",
                     &jihad::gnc::GuidanceCmd::has_fin_cmd_direct)
      .def_readwrite("alt_setpoint_m", &jihad::gnc::GuidanceCmd::alt_setpoint_m)
      .def_readwrite("has_alt_setpoint",
                     &jihad::gnc::GuidanceCmd::has_alt_setpoint)
      .def_readwrite("alt_datum_m", &jihad::gnc::GuidanceCmd::alt_datum_m)
      .def_readwrite("air_alt_msl_offset_m",
                     &jihad::gnc::GuidanceCmd::air_alt_msl_offset_m);

  py::class_<jihad::gnc::ControlCmd, std::shared_ptr<jihad::gnc::ControlCmd>>(
      mgnc, "ControlCmd")
      .def(py::init<>()) DEF_VEC3(jihad::gnc::ControlCmd, moment_body)
          DEF_VEC3(jihad::gnc::ControlCmd, force_body)
      .def_readwrite("rcs_request", &jihad::gnc::ControlCmd::rcs_request)
      .def_readwrite("has_rcs_request",
                     &jihad::gnc::ControlCmd::has_rcs_request)
      .def_readwrite("saturated", &jihad::gnc::ControlCmd::saturated);

  py::class_<jihad::gnc::ActuatorCmd, std::shared_ptr<jihad::gnc::ActuatorCmd>>(
      mgnc, "ActuatorCmd")
      .def(py::init<>()) DEF_VEC4(jihad::gnc::ActuatorCmd, fin_deflections)
          DEF_VEC2(jihad::gnc::ActuatorCmd, tvc_gimbal)
      .def_readwrite("rcs_pulses", &jihad::gnc::ActuatorCmd::rcs_pulses)
      .def_readwrite("meta", &jihad::gnc::ActuatorCmd::meta);

  py::class_<jihad::gnc::SimSnapshot, std::shared_ptr<jihad::gnc::SimSnapshot>>(
      mgnc, "SimSnapshot")
      .def(py::init<>()) DEF_VEC3(jihad::gnc::SimSnapshot, position)
          DEF_VEC3(jihad::gnc::SimSnapshot, velocity)
              DEF_VEC4(jihad::gnc::SimSnapshot, quaternion)
                  DEF_VEC3(jihad::gnc::SimSnapshot, angular_velocity)
      .def_readwrite("mass", &jihad::gnc::SimSnapshot::mass)
      .def_readwrite("thrust", &jihad::gnc::SimSnapshot::thrust)
          DEF_VEC4(jihad::gnc::SimSnapshot, actuator_positions)
      .def_readwrite("has_actuator_positions",
                     &jihad::gnc::SimSnapshot::has_actuator_positions)
          DEF_VEC3(jihad::gnc::SimSnapshot, accel_body)
      .def_readwrite("has_accel_body", &jihad::gnc::SimSnapshot::has_accel_body)
      .def_readwrite("long_range_mode",
                     &jihad::gnc::SimSnapshot::long_range_mode)
          DEF_VEC3(jihad::gnc::SimSnapshot, vel_ned_launch)
      .def_readwrite("has_vel_ned_launch",
                     &jihad::gnc::SimSnapshot::has_vel_ned_launch)
      .def_readwrite("altitude_km", &jihad::gnc::SimSnapshot::altitude_km)
      .def_readwrite("has_altitude_km",
                     &jihad::gnc::SimSnapshot::has_altitude_km)
      // Stage 3.1 per-phase aiding gate (Rule #16). Default true ⇒ every
      // aiding update runs (bit-exact legacy). The ClosedLoopRunner writes
      // these from the SensorPhaseMask each tick; exposed for direct
      // estimator-level tests of the gate.
      .def_readwrite("gps_available", &jihad::gnc::SimSnapshot::gps_available)
      .def_readwrite("baro_available", &jihad::gnc::SimSnapshot::baro_available)
      .def_readwrite("mag_available", &jihad::gnc::SimSnapshot::mag_available);

#undef DEF_VEC3
#undef DEF_VEC4
#undef DEF_VEC2

  // ----- Navigation -----
  py::class_<jihad::gnc::NavigationBackend,
             std::shared_ptr<jihad::gnc::NavigationBackend>>(
      mgnc, "NavigationBackend")
      .def("update", &jihad::gnc::NavigationBackend::update, py::arg("t"),
           py::arg("sim_state"))
      .def("reset", &jihad::gnc::NavigationBackend::reset)
      .def_property_readonly("name", &jihad::gnc::NavigationBackend::name);

  py::class_<jihad::gnc::TruthNavigation, jihad::gnc::NavigationBackend,
             std::shared_ptr<jihad::gnc::TruthNavigation>>(mgnc,
                                                           "TruthNavigation")
      .def(py::init<bool>(), py::arg("long_range_mode") = false);

  // ─────────────────────────────────────────────────────────────
  // J-SENSOR-FAULT-INJECTION — adversarial fault structs (Rule #12).
  //
  // Mirrored 1:1 from `jihad::sim::sensor_models::*Fault` so that
  // Python tests + the resolver can construct them via
  // ``m13_py.gnc.ImuGyroStuckFault(...)`` etc and attach them to
  // ``NoisyTruthConfig`` (see the four ``def_readwrite`` calls in
  // the NoisyTruthConfig binding below). ``std::optional<T>`` round-
  // trip is handled by pybind11/stl.h, which is already included
  // higher up in this TU.
  // ─────────────────────────────────────────────────────────────
  py::class_<jihad::sim::sensor_models::ImuGyroStuckFault>(mgnc,
                                                           "ImuGyroStuckFault")
      .def(py::init<>())
      .def_readwrite("t_start_s",
                     &jihad::sim::sensor_models::ImuGyroStuckFault::t_start_s)
      .def_readwrite("axis",
                     &jihad::sim::sensor_models::ImuGyroStuckFault::axis);

  py::class_<jihad::sim::sensor_models::ImuSaturateFault>(mgnc,
                                                          "ImuSaturateFault")
      .def(py::init<>())
      .def_readwrite("t_start_s",
                     &jihad::sim::sensor_models::ImuSaturateFault::t_start_s)
      .def_readwrite("t_end_s",
                     &jihad::sim::sensor_models::ImuSaturateFault::t_end_s)
      .def_readwrite(
          "accel_max_m_s2",
          &jihad::sim::sensor_models::ImuSaturateFault::accel_max_m_s2)
      .def_readwrite(
          "gyro_max_rad_s",
          &jihad::sim::sensor_models::ImuSaturateFault::gyro_max_rad_s);

  py::class_<jihad::sim::sensor_models::GpsDropoutFault>(mgnc,
                                                         "GpsDropoutFault")
      .def(py::init<>())
      .def_readwrite("t_start_s",
                     &jihad::sim::sensor_models::GpsDropoutFault::t_start_s)
      .def_readwrite("t_end_s",
                     &jihad::sim::sensor_models::GpsDropoutFault::t_end_s);

  // J-FAULT.1.6 (Phase 1, taxonomy A.6, 2026-06-06) — GPS position
  // jump fault (multipath / urban-canyon simulation). Mirror of
  // jihad::sim::sensor_models::GpsPositionJumpFault so the
  // sensor_resolver can build the struct + attach to NoisyTruthConfig
  // (matched by the new def_readwrite("gps_position_jump_fault", ...)
  // line further down in the NoisyTruthConfig binding block).
  py::class_<jihad::sim::sensor_models::GpsPositionJumpFault>(
      mgnc, "GpsPositionJumpFault")
      .def(py::init<>())
      .def_readwrite(
          "t_start_s",
          &jihad::sim::sensor_models::GpsPositionJumpFault::t_start_s)
      .def_readwrite(
          "delta_n_m",
          &jihad::sim::sensor_models::GpsPositionJumpFault::delta_n_m)
      .def_readwrite(
          "delta_e_m",
          &jihad::sim::sensor_models::GpsPositionJumpFault::delta_e_m)
      .def_readwrite(
          "delta_d_m",
          &jihad::sim::sensor_models::GpsPositionJumpFault::delta_d_m);

  // J-FAULT.1.7 (Phase 1, taxonomy A.7, 2026-06-06) — Barometer
  // linear drift fault. Mirror of jihad::sim::sensor_models::
  // BaroDriftFault. SCOPE NOTE: the field is attached to
  // NoisyTruthConfig (def_readwrite below) and round-trips through
  // the wire, but NoisyTruthNavigation does NOT yet instantiate
  // BaroModel (J-R7.9.6 scope). The fault is verified end-to-end at
  // the BaroModel layer via the C++ test suite.
  py::class_<jihad::sim::sensor_models::BaroDriftFault>(mgnc, "BaroDriftFault")
      .def(py::init<>())
      .def_readwrite("t_start_s",
                     &jihad::sim::sensor_models::BaroDriftFault::t_start_s)
      .def_readwrite(
          "pressure_drift_pa_per_s",
          &jihad::sim::sensor_models::BaroDriftFault::pressure_drift_pa_per_s)
      .def_readwrite(
          "altitude_drift_m_per_s",
          &jihad::sim::sensor_models::BaroDriftFault::altitude_drift_m_per_s);

  // J-FAULT.1.8 (Phase 1, taxonomy A.8, 2026-06-06) — Pitot static-
  // line blockage fault. Mirror of jihad::sim::sensor_models::
  // PitotBlockedFault. Same scope note as BaroDriftFault above:
  // wire-tested but not yet consumed by NoisyTruthNavigation
  // (PitotModel instantiation is J-R7.9.6 scope).
  py::class_<jihad::sim::sensor_models::PitotBlockedFault>(mgnc,
                                                           "PitotBlockedFault")
      .def(py::init<>())
      .def_readwrite("t_start_s",
                     &jihad::sim::sensor_models::PitotBlockedFault::t_start_s)
      .def_readwrite(
          "blocked_pressure_pa",
          &jihad::sim::sensor_models::PitotBlockedFault::blocked_pressure_pa);

  py::class_<jihad::sim::sensor_models::MagAnomalyFault>(mgnc,
                                                         "MagAnomalyFault")
      .def(py::init<>())
      .def_readwrite("t_start_s",
                     &jihad::sim::sensor_models::MagAnomalyFault::t_start_s)
      .def_readwrite(
          "magnitude_deg",
          &jihad::sim::sensor_models::MagAnomalyFault::magnitude_deg);

  // J-FAULT.1.5 (Phase 1 sensor fault expansion, taxonomy A.5, 2026-06-06).
  // Mirror jihad::sim::sensor_models::ImuBiasWalkFault → Python so the
  // sensor_resolver can build the struct + attach to NoisyTruthConfig
  // (matched by the new def_readwrite("imu_bias_walk_fault", ...)
  // entry on NoisyTruthConfig below). 7 fields: t_start_s + 6 per-axis
  // linear drift rates (accel m/s²/s + gyro rad/s/s).
  py::class_<jihad::sim::sensor_models::ImuBiasWalkFault>(mgnc,
                                                          "ImuBiasWalkFault")
      .def(py::init<>())
      .def_readwrite("t_start_s",
                     &jihad::sim::sensor_models::ImuBiasWalkFault::t_start_s)
      .def_readwrite("accel_drift_x_m_s2_per_s",
                     &jihad::sim::sensor_models::ImuBiasWalkFault::
                         accel_drift_x_m_s2_per_s)
      .def_readwrite("accel_drift_y_m_s2_per_s",
                     &jihad::sim::sensor_models::ImuBiasWalkFault::
                         accel_drift_y_m_s2_per_s)
      .def_readwrite("accel_drift_z_m_s2_per_s",
                     &jihad::sim::sensor_models::ImuBiasWalkFault::
                         accel_drift_z_m_s2_per_s)
      .def_readwrite("gyro_drift_x_rad_s_per_s",
                     &jihad::sim::sensor_models::ImuBiasWalkFault::
                         gyro_drift_x_rad_s_per_s)
      .def_readwrite("gyro_drift_y_rad_s_per_s",
                     &jihad::sim::sensor_models::ImuBiasWalkFault::
                         gyro_drift_y_rad_s_per_s)
      .def_readwrite("gyro_drift_z_rad_s_per_s",
                     &jihad::sim::sensor_models::ImuBiasWalkFault::
                         gyro_drift_z_rad_s_per_s);

  py::class_<jihad::gnc::NoisyTruthConfig>(mgnc, "NoisyTruthConfig")
      .def(py::init<>())
      .def_readwrite("sig_accel_bias_x",
                     &jihad::gnc::NoisyTruthConfig::sig_accel_bias_x)
      .def_readwrite("sig_accel_bias_y",
                     &jihad::gnc::NoisyTruthConfig::sig_accel_bias_y)
      .def_readwrite("sig_accel_bias_z",
                     &jihad::gnc::NoisyTruthConfig::sig_accel_bias_z)
      .def_readwrite("sig_gyro_bias_x",
                     &jihad::gnc::NoisyTruthConfig::sig_gyro_bias_x)
      .def_readwrite("sig_gyro_bias_y",
                     &jihad::gnc::NoisyTruthConfig::sig_gyro_bias_y)
      .def_readwrite("sig_gyro_bias_z",
                     &jihad::gnc::NoisyTruthConfig::sig_gyro_bias_z)
      .def_readwrite("sig_accel_noise",
                     &jihad::gnc::NoisyTruthConfig::sig_accel_noise)
      .def_readwrite("sig_gyro_noise",
                     &jihad::gnc::NoisyTruthConfig::sig_gyro_noise)
      .def_readwrite("sig_pos_noise",
                     &jihad::gnc::NoisyTruthConfig::sig_pos_noise)
      .def_readwrite("sig_vel_noise",
                     &jihad::gnc::NoisyTruthConfig::sig_vel_noise)
      .def_readwrite("sig_quat_noise",
                     &jihad::gnc::NoisyTruthConfig::sig_quat_noise)
      .def_readwrite("gps_update_hz",
                     &jihad::gnc::NoisyTruthConfig::gps_update_hz)
      .def_readwrite("accel_scale_factor_x",
                     &jihad::gnc::NoisyTruthConfig::accel_scale_factor_x)
      .def_readwrite("accel_scale_factor_y",
                     &jihad::gnc::NoisyTruthConfig::accel_scale_factor_y)
      .def_readwrite("accel_scale_factor_z",
                     &jihad::gnc::NoisyTruthConfig::accel_scale_factor_z)
      .def_readwrite("gyro_scale_factor_x",
                     &jihad::gnc::NoisyTruthConfig::gyro_scale_factor_x)
      .def_readwrite("gyro_scale_factor_y",
                     &jihad::gnc::NoisyTruthConfig::gyro_scale_factor_y)
      .def_readwrite("gyro_scale_factor_z",
                     &jihad::gnc::NoisyTruthConfig::gyro_scale_factor_z)
      .def_readwrite("accel_nonortho_xy",
                     &jihad::gnc::NoisyTruthConfig::accel_nonortho_xy)
      .def_readwrite("accel_nonortho_xz",
                     &jihad::gnc::NoisyTruthConfig::accel_nonortho_xz)
      .def_readwrite("accel_nonortho_yz",
                     &jihad::gnc::NoisyTruthConfig::accel_nonortho_yz)
      .def_readwrite("gyro_nonortho_xy",
                     &jihad::gnc::NoisyTruthConfig::gyro_nonortho_xy)
      .def_readwrite("gyro_nonortho_xz",
                     &jihad::gnc::NoisyTruthConfig::gyro_nonortho_xz)
      .def_readwrite("gyro_nonortho_yz",
                     &jihad::gnc::NoisyTruthConfig::gyro_nonortho_yz)
      .def_readwrite("gyro_g_sens_x",
                     &jihad::gnc::NoisyTruthConfig::gyro_g_sens_x)
      .def_readwrite("gyro_g_sens_y",
                     &jihad::gnc::NoisyTruthConfig::gyro_g_sens_y)
      .def_readwrite("gyro_g_sens_z",
                     &jihad::gnc::NoisyTruthConfig::gyro_g_sens_z)
      .def_readwrite("accel_bias_drift_per_c",
                     &jihad::gnc::NoisyTruthConfig::accel_bias_drift_per_c)
      .def_readwrite("gyro_bias_drift_per_c",
                     &jihad::gnc::NoisyTruthConfig::gyro_bias_drift_per_c)
      .def_readwrite("gyro_bias_rw_density",
                     &jihad::gnc::NoisyTruthConfig::gyro_bias_rw_density)
      .def_readwrite("accel_bias_rw_density",
                     &jihad::gnc::NoisyTruthConfig::accel_bias_rw_density)
      // J-R-SENSOR-2 — IMU per-sample bandwidth IIR (Bachmann §3.4).
      // Default 0 ⇒ disabled (bit-exact). Bounded by `imu-bandwidth-hz`
      // PHYSICAL_ENVELOPE entry (10-1000 Hz).
      .def_readwrite("imu_bandwidth_hz",
                     &jihad::gnc::NoisyTruthConfig::imu_bandwidth_hz)
      .def_readwrite("imu_update_hz",
                     &jihad::gnc::NoisyTruthConfig::imu_update_hz)
      .def_readwrite("imu_accel_limit_m_s2",
                     &jihad::gnc::NoisyTruthConfig::imu_accel_limit_m_s2)
      .def_readwrite("imu_gyro_limit_rad_s",
                     &jihad::gnc::NoisyTruthConfig::imu_gyro_limit_rad_s)
      // J-R-SENSOR-2 — GPS antenna lever-arm offset (Stengel §11).
      // Body-frame Vector3 in metres. Default zero ⇒ antenna at CG
      // (bit-exact). Bounded by `gps-lever-arm-magnitude` envelope.
      // J-SENSOR-CALIB-WIRE — Eigen ``DontAlign`` Vector3 members must be
      // bound via ``def_property`` (element-wise array bridge); a bare
      // ``def_readwrite`` on an Eigen member segfaults pybind's caster on
      // write. Getter returns a plain 3-array, setter copies element-wise.
      .def_property(
          "gps_lever_arm_body_m",
          [](const jihad::gnc::NoisyTruthConfig &c) {
            return std::array<double, 3>{c.gps_lever_arm_body_m[0],
                                         c.gps_lever_arm_body_m[1],
                                         c.gps_lever_arm_body_m[2]};
          },
          [](jihad::gnc::NoisyTruthConfig &c, std::array<double, 3> a) {
            c.gps_lever_arm_body_m[0] = a[0];
            c.gps_lever_arm_body_m[1] = a[1];
            c.gps_lever_arm_body_m[2] = a[2];
          })
      // J-SENSOR-CALIB-WIRE — GPS measurement latency (s). Default 0
      // ⇒ no lag (bit-exact). The reported fix lags truth by v·τ.
      .def_readwrite("gps_latency_s",
                     &jihad::gnc::NoisyTruthConfig::gps_latency_s)
      // J-R-SENSOR-2 — Magnetometer soft-iron 3x3 matrix (Renaudin
      // et al. 2010). Stored as 9 separate scalars so pybind can
      // `def_readwrite` without tripping Eigen's 16-byte alignment
      // on Matrix3. Defaults form the identity matrix (no
      // distortion). Row-major order.
      .def_readwrite("mag_soft_iron_xx",
                     &jihad::gnc::NoisyTruthConfig::mag_soft_iron_xx)
      .def_readwrite("mag_soft_iron_xy",
                     &jihad::gnc::NoisyTruthConfig::mag_soft_iron_xy)
      .def_readwrite("mag_soft_iron_xz",
                     &jihad::gnc::NoisyTruthConfig::mag_soft_iron_xz)
      .def_readwrite("mag_soft_iron_yx",
                     &jihad::gnc::NoisyTruthConfig::mag_soft_iron_yx)
      .def_readwrite("mag_soft_iron_yy",
                     &jihad::gnc::NoisyTruthConfig::mag_soft_iron_yy)
      .def_readwrite("mag_soft_iron_yz",
                     &jihad::gnc::NoisyTruthConfig::mag_soft_iron_yz)
      .def_readwrite("mag_soft_iron_zx",
                     &jihad::gnc::NoisyTruthConfig::mag_soft_iron_zx)
      .def_readwrite("mag_soft_iron_zy",
                     &jihad::gnc::NoisyTruthConfig::mag_soft_iron_zy)
      .def_readwrite("mag_soft_iron_zz",
                     &jihad::gnc::NoisyTruthConfig::mag_soft_iron_zz)
      // J-R-SENSOR-2 — Magnetometer hard-iron body-frame DC bias
      // in nT (Renaudin et al. 2010). Bounded by
      // `mag-hard-iron-magnitude` envelope (±500,000 nT = ±5 Gauss).
      .def_property(
          "mag_hard_iron_body_nt",
          [](const jihad::gnc::NoisyTruthConfig &c) {
            return std::array<double, 3>{c.mag_hard_iron_body_nt[0],
                                         c.mag_hard_iron_body_nt[1],
                                         c.mag_hard_iron_body_nt[2]};
          },
          [](jihad::gnc::NoisyTruthConfig &c, std::array<double, 3> a) {
            c.mag_hard_iron_body_nt[0] = a[0];
            c.mag_hard_iron_body_nt[1] = a[1];
            c.mag_hard_iron_body_nt[2] = a[2];
          })
      // J-R-SENSOR-2 — Magnetic field white noise σ (nT). Default 0.
      .def_readwrite("mag_field_noise_nt",
                     &jihad::gnc::NoisyTruthConfig::mag_field_noise_nt)
      // J-SENSOR-CALIB-WIRE — reference Earth field NED (nT) for the
      // soft/hard-iron heading-distortion model. Default canonical
      // mid-latitude value; only consulted when soft-iron is non-
      // identity OR hard-iron is non-zero (else bit-exact).
      .def_property(
          "mag_earth_field_ned_nt",
          [](const jihad::gnc::NoisyTruthConfig &c) {
            return std::array<double, 3>{c.mag_earth_field_ned_nt[0],
                                         c.mag_earth_field_ned_nt[1],
                                         c.mag_earth_field_ned_nt[2]};
          },
          [](jihad::gnc::NoisyTruthConfig &c, std::array<double, 3> a) {
            c.mag_earth_field_ned_nt[0] = a[0];
            c.mag_earth_field_ned_nt[1] = a[1];
            c.mag_earth_field_ned_nt[2] = a[2];
          })
      // ─────────────────────────────────────────────────────────────
      // J-SENSOR-FAULT-INJECTION — fault injection hooks (Rule #12).
      // All four are ``std::optional<...>``; None ⇒ identity pipeline
      // + bit-exact RNG (Rule #20). Constructed via the
      // ``ImuGyroStuckFault``/``ImuSaturateFault``/``GpsDropoutFault``
      // /``MagAnomalyFault`` classes bound above.
      // ─────────────────────────────────────────────────────────────
      .def_readwrite("gyro_stuck_fault",
                     &jihad::gnc::NoisyTruthConfig::gyro_stuck_fault)
      .def_readwrite("imu_saturate_fault",
                     &jihad::gnc::NoisyTruthConfig::imu_saturate_fault)
      .def_readwrite("gps_dropout_fault",
                     &jihad::gnc::NoisyTruthConfig::gps_dropout_fault)
      .def_readwrite("mag_anomaly_fault",
                     &jihad::gnc::NoisyTruthConfig::mag_anomaly_fault)
      // J-FAULT.1.5 (Phase 1, 2026-06-06) — A.5 imu_bias_walk fault.
      .def_readwrite("imu_bias_walk_fault",
                     &jihad::gnc::NoisyTruthConfig::imu_bias_walk_fault)
      // J-FAULT.1.6 (Phase 1, 2026-06-06) — A.6 gps_position_jump fault.
      .def_readwrite("gps_position_jump_fault",
                     &jihad::gnc::NoisyTruthConfig::gps_position_jump_fault)
      // J-FAULT.1.7 (Phase 1, 2026-06-06) — A.7 baro_drift fault.
      // Wire-attached but not yet consumed by NoisyTruthNavigation
      // (J-R7.9.6 wires BaroModel into the EKF altitude channel).
      .def_readwrite("baro_drift_fault",
                     &jihad::gnc::NoisyTruthConfig::baro_drift_fault)
      // J-FAULT.1.8 (Phase 1, 2026-06-06) — A.8 pitot_blocked fault.
      // Same scope as baro_drift above.
      .def_readwrite("pitot_blocked_fault",
                     &jihad::gnc::NoisyTruthConfig::pitot_blocked_fault)
      .def_readwrite("seed", &jihad::gnc::NoisyTruthConfig::seed);

  py::class_<jihad::gnc::NoisyTruthNavigation, jihad::gnc::NavigationBackend,
             std::shared_ptr<jihad::gnc::NoisyTruthNavigation>>(
      mgnc, "NoisyTruthNavigation")
      .def(py::init<bool, jihad::gnc::NoisyTruthConfig>(),
           py::arg("long_range_mode") = false,
           py::arg("cfg") = jihad::gnc::NoisyTruthConfig{})
      .def_property_readonly("accel_bias",
                             &jihad::gnc::NoisyTruthNavigation::accel_bias)
      .def_property_readonly("gyro_bias",
                             &jihad::gnc::NoisyTruthNavigation::gyro_bias)
      .def_property_readonly("config",
                             &jihad::gnc::NoisyTruthNavigation::config);

  py::class_<jihad::gnc::KalmanSensorModelConfig>(mgnc,
                                                  "KalmanSensorModelConfig")
      .def(py::init<>())
      .def_property(
          "gps_lever_arm_body_m",
          [](const jihad::gnc::KalmanSensorModelConfig &c) {
            return std::array<double, 3>{c.gps_lever_arm_body_m[0],
                                         c.gps_lever_arm_body_m[1],
                                         c.gps_lever_arm_body_m[2]};
          },
          [](jihad::gnc::KalmanSensorModelConfig &c,
             const std::array<double, 3> &v) {
            c.gps_lever_arm_body_m[0] = v[0];
            c.gps_lever_arm_body_m[1] = v[1];
            c.gps_lever_arm_body_m[2] = v[2];
          })
      .def_readwrite("gps_latency_s",
                     &jihad::gnc::KalmanSensorModelConfig::gps_latency_s)
      .def_readwrite("mag_soft_iron_xx",
                     &jihad::gnc::KalmanSensorModelConfig::mag_soft_iron_xx)
      .def_readwrite("mag_soft_iron_xy",
                     &jihad::gnc::KalmanSensorModelConfig::mag_soft_iron_xy)
      .def_readwrite("mag_soft_iron_xz",
                     &jihad::gnc::KalmanSensorModelConfig::mag_soft_iron_xz)
      .def_readwrite("mag_soft_iron_yx",
                     &jihad::gnc::KalmanSensorModelConfig::mag_soft_iron_yx)
      .def_readwrite("mag_soft_iron_yy",
                     &jihad::gnc::KalmanSensorModelConfig::mag_soft_iron_yy)
      .def_readwrite("mag_soft_iron_yz",
                     &jihad::gnc::KalmanSensorModelConfig::mag_soft_iron_yz)
      .def_readwrite("mag_soft_iron_zx",
                     &jihad::gnc::KalmanSensorModelConfig::mag_soft_iron_zx)
      .def_readwrite("mag_soft_iron_zy",
                     &jihad::gnc::KalmanSensorModelConfig::mag_soft_iron_zy)
      .def_readwrite("mag_soft_iron_zz",
                     &jihad::gnc::KalmanSensorModelConfig::mag_soft_iron_zz)
      .def_property(
          "mag_hard_iron_body_nt",
          [](const jihad::gnc::KalmanSensorModelConfig &c) {
            return std::array<double, 3>{c.mag_hard_iron_body_nt[0],
                                         c.mag_hard_iron_body_nt[1],
                                         c.mag_hard_iron_body_nt[2]};
          },
          [](jihad::gnc::KalmanSensorModelConfig &c,
             const std::array<double, 3> &v) {
            c.mag_hard_iron_body_nt[0] = v[0];
            c.mag_hard_iron_body_nt[1] = v[1];
            c.mag_hard_iron_body_nt[2] = v[2];
          });

  // J-R7.62 — EKF15NavConfig exposed so the wizard can tune the filter
  // process-noise densities (ekf_q_diag) + per-measurement R sigmas
  // (ekf_r_diag). `process_noise` is the inner-filter Q (dt-safe σ²·dt).
  py::class_<jihad::gnc::EKF15NavConfig>(mgnc, "EKF15NavConfig")
      .def(py::init<>())
      .def_readwrite("sensor_model", &jihad::gnc::EKF15NavConfig::sensor_model)
      .def_readwrite("gps_update_hz",
                     &jihad::gnc::EKF15NavConfig::gps_update_hz)
      .def_readwrite("baro_update_hz",
                     &jihad::gnc::EKF15NavConfig::baro_update_hz)
      .def_readwrite("gps_pos_sigma_m",
                     &jihad::gnc::EKF15NavConfig::gps_pos_sigma_m)
      .def_readwrite("gps_vel_sigma_m_s",
                     &jihad::gnc::EKF15NavConfig::gps_vel_sigma_m_s)
      .def_readwrite("baro_sigma_m", &jihad::gnc::EKF15NavConfig::baro_sigma_m)
      .def_readwrite("baro_sigma_pa",
                     &jihad::gnc::EKF15NavConfig::baro_sigma_pa)
      .def_readwrite("gps_pos_noise_sigma_m",
                     &jihad::gnc::EKF15NavConfig::gps_pos_noise_sigma_m)
      .def_readwrite("gps_vel_noise_sigma_m_s",
                     &jihad::gnc::EKF15NavConfig::gps_vel_noise_sigma_m_s)
      .def_readwrite("baro_noise_sigma_m",
                     &jihad::gnc::EKF15NavConfig::baro_noise_sigma_m)
      .def_readwrite("baro_noise_sigma_pa",
                     &jihad::gnc::EKF15NavConfig::baro_noise_sigma_pa)
      .def_readwrite("imu_accel_noise",
                     &jihad::gnc::EKF15NavConfig::imu_accel_noise)
      .def_readwrite("imu_gyro_noise",
                     &jihad::gnc::EKF15NavConfig::imu_gyro_noise)
      .def_readwrite("add_measurement_noise",
                     &jihad::gnc::EKF15NavConfig::add_measurement_noise)
      .def_readwrite("gate_innovations",
                     &jihad::gnc::EKF15NavConfig::gate_innovations)
      .def_readwrite("process_noise",
                     &jihad::gnc::EKF15NavConfig::process_noise)
      .def_readwrite("max_position_norm_m",
                     &jihad::gnc::EKF15NavConfig::max_position_norm_m)
      .def_readwrite("max_velocity_norm_m_s",
                     &jihad::gnc::EKF15NavConfig::max_velocity_norm_m_s)
      .def_readwrite("max_covariance_trace",
                     &jihad::gnc::EKF15NavConfig::max_covariance_trace)
      .def_readwrite(
          "max_consecutive_rejection_steps",
          &jihad::gnc::EKF15NavConfig::max_consecutive_rejection_steps)
      .def_readwrite("cov_floor_pos_m",
                     &jihad::gnc::EKF15NavConfig::cov_floor_pos_m)
      .def_readwrite("cov_floor_vel_m_s",
                     &jihad::gnc::EKF15NavConfig::cov_floor_vel_m_s)
      .def_readwrite("cov_floor_att_rad",
                     &jihad::gnc::EKF15NavConfig::cov_floor_att_rad)
      .def_readwrite("cov_floor_gyro_bias_rad_s",
                     &jihad::gnc::EKF15NavConfig::cov_floor_gyro_bias_rad_s)
      .def_readwrite("cov_floor_accel_bias_m_s2",
                     &jihad::gnc::EKF15NavConfig::cov_floor_accel_bias_m_s2)
      .def_readwrite("velocity_attitude_aoa_tol_rad",
                     &jihad::gnc::EKF15NavConfig::velocity_attitude_aoa_tol_rad)
      .def_readwrite(
          "velocity_attitude_min_speed_m_s",
          &jihad::gnc::EKF15NavConfig::velocity_attitude_min_speed_m_s)
      // J-NAV-MAG-15 — magnetometer attitude aiding knobs (mirrors EKF22).
      .def_readwrite("mag_update_hz",
                     &jihad::gnc::EKF15NavConfig::mag_update_hz)
      .def_readwrite("mag_sigma_nt", &jihad::gnc::EKF15NavConfig::mag_sigma_nt)
      .def_readwrite("mag_noise_sigma_nt",
                     &jihad::gnc::EKF15NavConfig::mag_noise_sigma_nt)
      .def_readwrite("synthesize_mag",
                     &jihad::gnc::EKF15NavConfig::synthesize_mag)
      // earth_field_ned_nt: explicit getter/setter (StoredVec3 — see the
      // EKF22NavConfig binding rationale on Eigen alignment).
      .def_property(
          "earth_field_ned_nt",
          [](const jihad::gnc::EKF15NavConfig &c) -> std::array<double, 3> {
            return {c.earth_field_ned_nt(0), c.earth_field_ned_nt(1),
                    c.earth_field_ned_nt(2)};
          },
          [](jihad::gnc::EKF15NavConfig &c, const std::array<double, 3> &v) {
            c.earth_field_ned_nt(0) = v[0];
            c.earth_field_ned_nt(1) = v[1];
            c.earth_field_ned_nt(2) = v[2];
          })
      // Rule #108 — plant launch-site gravity (StoredVec3; same alignment
      // rationale as earth_field_ned_nt). Default (0,0,9.80665).
      .def_property(
          "gravity_ned",
          [](const jihad::gnc::EKF15NavConfig &c) -> std::array<double, 3> {
            return {c.gravity_ned(0), c.gravity_ned(1), c.gravity_ned(2)};
          },
          [](jihad::gnc::EKF15NavConfig &c, const std::array<double, 3> &v) {
            c.gravity_ned(0) = v[0];
            c.gravity_ned(1) = v[1];
            c.gravity_ned(2) = v[2];
          })
      // J-NAV-GRAV-15 — gravity / accelerometer-leveling attitude aiding.
      .def_readwrite(
          "gravity_leveling_accel_tol_m_s2",
          &jihad::gnc::EKF15NavConfig::gravity_leveling_accel_tol_m_s2)
      .def_readwrite("gravity_leveling_sigma_m_s2",
                     &jihad::gnc::EKF15NavConfig::gravity_leveling_sigma_m_s2)
      // J-NAV-FDIR-REACQ-15 — innovation-gate re-acquisition.
      .def_readwrite("reacquire_att_sigma_rad",
                     &jihad::gnc::EKF15NavConfig::reacquire_att_sigma_rad)
      .def_readwrite(
          "reacquire_gyro_bias_sigma_rad_s",
          &jihad::gnc::EKF15NavConfig::reacquire_gyro_bias_sigma_rad_s)
      .def_readwrite(
          "reacquire_rejection_accum_threshold",
          &jihad::gnc::EKF15NavConfig::reacquire_rejection_accum_threshold)
      .def_readwrite("reacquire_rejection_decay",
                     &jihad::gnc::EKF15NavConfig::reacquire_rejection_decay)
      .def_readwrite("seed", &jihad::gnc::EKF15NavConfig::seed);

  py::class_<jihad::gnc::EKF15Navigation, jihad::gnc::NavigationBackend,
             std::shared_ptr<jihad::gnc::EKF15Navigation>>(mgnc,
                                                           "EKF15Navigation")
      .def(py::init<bool, jihad::gnc::EKF15NavConfig>(),
           py::arg("long_range_mode") = false,
           py::arg("cfg") = jihad::gnc::EKF15NavConfig{})
      .def_property_readonly("config", &jihad::gnc::EKF15Navigation::config);

  // R3.5 — UKF15Navigation: error-state UKF backend (sigma-point predict).
  // @req SR-NAV-UKF-001 SR-NAV-UKF-002
  py::class_<jihad::gnc::UKF15NavConfig>(mgnc, "UKF15NavConfig")
      .def(py::init<>())
      .def_readwrite("sensor_model", &jihad::gnc::UKF15NavConfig::sensor_model)
      .def_readwrite("gps_update_hz",
                     &jihad::gnc::UKF15NavConfig::gps_update_hz)
      .def_readwrite("baro_update_hz",
                     &jihad::gnc::UKF15NavConfig::baro_update_hz)
      .def_readwrite("gps_pos_sigma_m",
                     &jihad::gnc::UKF15NavConfig::gps_pos_sigma_m)
      .def_readwrite("gps_vel_sigma_m_s",
                     &jihad::gnc::UKF15NavConfig::gps_vel_sigma_m_s)
      .def_readwrite("baro_sigma_m", &jihad::gnc::UKF15NavConfig::baro_sigma_m)
      .def_readwrite("baro_sigma_pa",
                     &jihad::gnc::UKF15NavConfig::baro_sigma_pa)
      .def_readwrite("gps_pos_noise_sigma_m",
                     &jihad::gnc::UKF15NavConfig::gps_pos_noise_sigma_m)
      .def_readwrite("gps_vel_noise_sigma_m_s",
                     &jihad::gnc::UKF15NavConfig::gps_vel_noise_sigma_m_s)
      .def_readwrite("baro_noise_sigma_m",
                     &jihad::gnc::UKF15NavConfig::baro_noise_sigma_m)
      .def_readwrite("baro_noise_sigma_pa",
                     &jihad::gnc::UKF15NavConfig::baro_noise_sigma_pa)
      .def_readwrite("imu_accel_noise",
                     &jihad::gnc::UKF15NavConfig::imu_accel_noise)
      .def_readwrite("imu_gyro_noise",
                     &jihad::gnc::UKF15NavConfig::imu_gyro_noise)
      .def_readwrite("add_measurement_noise",
                     &jihad::gnc::UKF15NavConfig::add_measurement_noise)
      .def_readwrite("gate_innovations",
                     &jihad::gnc::UKF15NavConfig::gate_innovations)
      .def_readwrite("alpha", &jihad::gnc::UKF15NavConfig::alpha)
      .def_readwrite("beta", &jihad::gnc::UKF15NavConfig::beta)
      .def_readwrite("kappa", &jihad::gnc::UKF15NavConfig::kappa)
      .def_readwrite("process_noise",
                     &jihad::gnc::UKF15NavConfig::process_noise)
      // Rule #108 — plant launch-site gravity (StoredVec3).
      .def_property(
          "gravity_ned",
          [](const jihad::gnc::UKF15NavConfig &c) -> std::array<double, 3> {
            return {c.gravity_ned(0), c.gravity_ned(1), c.gravity_ned(2)};
          },
          [](jihad::gnc::UKF15NavConfig &c, const std::array<double, 3> &v) {
            c.gravity_ned(0) = v[0];
            c.gravity_ned(1) = v[1];
            c.gravity_ned(2) = v[2];
          })
      .def_readwrite("seed", &jihad::gnc::UKF15NavConfig::seed);

  py::class_<jihad::gnc::UKF15Navigation, jihad::gnc::NavigationBackend,
             std::shared_ptr<jihad::gnc::UKF15Navigation>>(mgnc,
                                                           "UKF15Navigation")
      .def(py::init<bool, jihad::gnc::UKF15NavConfig>(),
           py::arg("long_range_mode") = false,
           py::arg("cfg") = jihad::gnc::UKF15NavConfig{})
      .def_property_readonly("config", &jihad::gnc::UKF15Navigation::config);

  // R3.5.2 — CKF15Navigation: error-state CKF backend (cubature-point predict).
  // @req SR-NAV-CKF-001 SR-NAV-CKF-002
  py::class_<jihad::gnc::CKF15NavConfig>(mgnc, "CKF15NavConfig")
      .def(py::init<>())
      .def_readwrite("sensor_model", &jihad::gnc::CKF15NavConfig::sensor_model)
      .def_readwrite("gps_update_hz",
                     &jihad::gnc::CKF15NavConfig::gps_update_hz)
      .def_readwrite("baro_update_hz",
                     &jihad::gnc::CKF15NavConfig::baro_update_hz)
      .def_readwrite("gps_pos_sigma_m",
                     &jihad::gnc::CKF15NavConfig::gps_pos_sigma_m)
      .def_readwrite("gps_vel_sigma_m_s",
                     &jihad::gnc::CKF15NavConfig::gps_vel_sigma_m_s)
      .def_readwrite("baro_sigma_m", &jihad::gnc::CKF15NavConfig::baro_sigma_m)
      .def_readwrite("baro_sigma_pa",
                     &jihad::gnc::CKF15NavConfig::baro_sigma_pa)
      .def_readwrite("gps_pos_noise_sigma_m",
                     &jihad::gnc::CKF15NavConfig::gps_pos_noise_sigma_m)
      .def_readwrite("gps_vel_noise_sigma_m_s",
                     &jihad::gnc::CKF15NavConfig::gps_vel_noise_sigma_m_s)
      .def_readwrite("baro_noise_sigma_m",
                     &jihad::gnc::CKF15NavConfig::baro_noise_sigma_m)
      .def_readwrite("baro_noise_sigma_pa",
                     &jihad::gnc::CKF15NavConfig::baro_noise_sigma_pa)
      .def_readwrite("imu_accel_noise",
                     &jihad::gnc::CKF15NavConfig::imu_accel_noise)
      .def_readwrite("imu_gyro_noise",
                     &jihad::gnc::CKF15NavConfig::imu_gyro_noise)
      .def_readwrite("add_measurement_noise",
                     &jihad::gnc::CKF15NavConfig::add_measurement_noise)
      .def_readwrite("gate_innovations",
                     &jihad::gnc::CKF15NavConfig::gate_innovations)
      .def_readwrite("process_noise",
                     &jihad::gnc::CKF15NavConfig::process_noise)
      // Rule #108 — plant launch-site gravity (StoredVec3).
      .def_property(
          "gravity_ned",
          [](const jihad::gnc::CKF15NavConfig &c) -> std::array<double, 3> {
            return {c.gravity_ned(0), c.gravity_ned(1), c.gravity_ned(2)};
          },
          [](jihad::gnc::CKF15NavConfig &c, const std::array<double, 3> &v) {
            c.gravity_ned(0) = v[0];
            c.gravity_ned(1) = v[1];
            c.gravity_ned(2) = v[2];
          })
      .def_readwrite("seed", &jihad::gnc::CKF15NavConfig::seed);

  py::class_<jihad::gnc::CKF15Navigation, jihad::gnc::NavigationBackend,
             std::shared_ptr<jihad::gnc::CKF15Navigation>>(mgnc,
                                                           "CKF15Navigation")
      .def(py::init<bool, jihad::gnc::CKF15NavConfig>(),
           py::arg("long_range_mode") = false,
           py::arg("cfg") = jihad::gnc::CKF15NavConfig{})
      .def_property_readonly("config", &jihad::gnc::CKF15Navigation::config);

  // ---------------------------------------------------------------------
  // R3.5.3 — FactorGraphSmoother: post-flight batch smoother.
  // @req SR-NAV-FG-001 SR-NAV-FG-002 SR-NAV-FG-003
  // ---------------------------------------------------------------------
  // Unlike the online filters above, this runs offline on a full flight
  // log and produces a globally consistent trajectory. Exposed here as a
  // standalone class (NOT a NavigationBackend subclass) because it
  // consumes a whole graph, not a per-tick SimSnapshot stream.
  py::enum_<jihad::gnc::FactorType>(mgnc, "FactorType")
      .value("Prior", jihad::gnc::FactorType::Prior)
      .value("ImuPreintegration", jihad::gnc::FactorType::ImuPreintegration)
      .value("GpsMeasurement", jihad::gnc::FactorType::GpsMeasurement)
      .value("BaroMeasurement", jihad::gnc::FactorType::BaroMeasurement)
      .value("MagMeasurement", jihad::gnc::FactorType::MagMeasurement)
      .value("ConstantVelocity", jihad::gnc::FactorType::ConstantVelocity);

  py::class_<jihad::gnc::FactorGraphSmootherConfig>(mgnc,
                                                    "FactorGraphSmootherConfig")
      .def(py::init<>())
      .def_readwrite("max_iterations",
                     &jihad::gnc::FactorGraphSmootherConfig::max_iterations)
      .def_readwrite("convergence_tol",
                     &jihad::gnc::FactorGraphSmootherConfig::convergence_tol)
      .def_readwrite("lambda_init",
                     &jihad::gnc::FactorGraphSmootherConfig::lambda_init)
      .def_readwrite("lambda_factor",
                     &jihad::gnc::FactorGraphSmootherConfig::lambda_factor)
      .def_readwrite(
          "use_levenberg_marquardt",
          &jihad::gnc::FactorGraphSmootherConfig::use_levenberg_marquardt);

  py::class_<jihad::gnc::KeyframeState>(mgnc, "KeyframeState")
      .def(py::init<>())
      .def_readwrite("timestamp", &jihad::gnc::KeyframeState::timestamp)
      .def_property_readonly(
          "state",
          [](const jihad::gnc::KeyframeState &k)
              -> Eigen::Matrix<double, 15, 1> { return k.state; })
      .def_property_readonly(
          "marginal_cov",
          [](const jihad::gnc::KeyframeState &k)
              -> Eigen::Matrix<double, 15, 15> { return k.marginal_cov; });

  py::class_<jihad::gnc::FactorGraphSmoother>(mgnc, "FactorGraphSmoother")
      .def(py::init<jihad::gnc::FactorGraphSmootherConfig>(),
           py::arg("cfg") = jihad::gnc::FactorGraphSmootherConfig{})
      .def("set_num_keyframes",
           &jihad::gnc::FactorGraphSmoother::set_num_keyframes, py::arg("n"))
      .def(
          "add_prior",
          [](jihad::gnc::FactorGraphSmoother &self, int idx,
             const Eigen::Ref<const Eigen::VectorXd> &state_prior,
             const Eigen::Ref<const Eigen::MatrixXd> &info) {
            self.add_prior(idx, Eigen::VectorXd(state_prior),
                           Eigen::MatrixXd(info));
          },
          py::arg("keyframe_idx"), py::arg("state_prior"),
          py::arg("information"))
      .def(
          "add_imu_factor",
          [](jihad::gnc::FactorGraphSmoother &self, int from_idx, int to_idx,
             const Eigen::Ref<const Eigen::VectorXd> &preintegrated,
             const Eigen::Ref<const Eigen::MatrixXd> &info) {
            self.add_imu_factor(from_idx, to_idx,
                                Eigen::VectorXd(preintegrated),
                                Eigen::MatrixXd(info));
          },
          py::arg("from_idx"), py::arg("to_idx"), py::arg("preintegrated"),
          py::arg("information"))
      .def(
          "add_gps_factor",
          [](jihad::gnc::FactorGraphSmoother &self, int idx,
             const Eigen::Ref<const jihad::Vector3> &pos,
             const Eigen::Ref<const jihad::Matrix3> &info) {
            self.add_gps_factor(idx, pos, info);
          },
          py::arg("keyframe_idx"), py::arg("pos_meas"), py::arg("information"))
      .def("add_baro_factor", &jihad::gnc::FactorGraphSmoother::add_baro_factor,
           py::arg("keyframe_idx"), py::arg("alt_meas"), py::arg("information"))
      .def(
          "add_constant_velocity_factor",
          [](jihad::gnc::FactorGraphSmoother &self, int from_idx, int to_idx,
             const Eigen::Ref<const Eigen::MatrixXd> &info) {
            self.add_constant_velocity_factor(from_idx, to_idx,
                                              Eigen::MatrixXd(info));
          },
          py::arg("from_idx"), py::arg("to_idx"), py::arg("information"))
      .def("optimize", &jihad::gnc::FactorGraphSmoother::optimize)
      .def_property_readonly("keyframes",
                             &jihad::gnc::FactorGraphSmoother::keyframes)
      .def("iterations_used", &jihad::gnc::FactorGraphSmoother::iterations_used)
      .def("final_cost", &jihad::gnc::FactorGraphSmoother::final_cost)
      .def("clear", &jihad::gnc::FactorGraphSmoother::clear);

  // ---------------------------------------------------------------------
  // R3.5.4 — MultipleHypothesisTracker (Blackman 2004).
  // @req SR-NAV-MHT-001 SR-NAV-MHT-002 SR-NAV-MHT-003 SR-NAV-MHT-004
  // ---------------------------------------------------------------------
  // Multi-target tracker for ambiguous sensor measurements. Exposed as a
  // standalone class — downstream code feeds it per-scan measurements
  // and reads back confirmed tracks.
  py::enum_<jihad::gnc::TrackStatus>(mgnc, "TrackStatus")
      .value("Tentative", jihad::gnc::TrackStatus::Tentative)
      .value("Confirmed", jihad::gnc::TrackStatus::Confirmed)
      .value("Deleted", jihad::gnc::TrackStatus::Deleted);

  py::class_<jihad::gnc::MhtMeasurement>(mgnc, "MhtMeasurement")
      .def(py::init<>())
      .def_readwrite("t", &jihad::gnc::MhtMeasurement::t)
      .def_property(
          "pos",
          [](const jihad::gnc::MhtMeasurement &m) -> jihad::Vector3 {
            return m.pos;
          },
          [](jihad::gnc::MhtMeasurement &m,
             const Eigen::Ref<const jihad::Vector3> &v) { m.pos = v; })
      .def_property(
          "covariance",
          [](const jihad::gnc::MhtMeasurement &m) -> jihad::Matrix3 {
            return m.covariance;
          },
          [](jihad::gnc::MhtMeasurement &m,
             const Eigen::Ref<const jihad::Matrix3> &v) { m.covariance = v; })
      .def_readwrite("sensor_id", &jihad::gnc::MhtMeasurement::sensor_id);

  py::class_<jihad::gnc::MhtTrack>(mgnc, "MhtTrack")
      .def(py::init<>())
      .def_readwrite("id", &jihad::gnc::MhtTrack::id)
      .def_readwrite("status", &jihad::gnc::MhtTrack::status)
      .def_readwrite("last_update_t", &jihad::gnc::MhtTrack::last_update_t)
      .def_readwrite("hits", &jihad::gnc::MhtTrack::hits)
      .def_readwrite("misses", &jihad::gnc::MhtTrack::misses)
      .def_readwrite("age_scans", &jihad::gnc::MhtTrack::age_scans)
      .def_property_readonly(
          "state",
          [](const jihad::gnc::MhtTrack &t) -> Eigen::Matrix<double, 6, 1> {
            return t.state;
          })
      .def_property_readonly(
          "covariance",
          [](const jihad::gnc::MhtTrack &t) -> Eigen::Matrix<double, 6, 6> {
            return t.covariance;
          })
      .def_property_readonly(
          "pos",
          [](const jihad::gnc::MhtTrack &t) -> jihad::Vector3 {
            return t.state.head<3>();
          })
      .def_property_readonly(
          "vel", [](const jihad::gnc::MhtTrack &t) -> jihad::Vector3 {
            return t.state.tail<3>();
          });

  py::class_<jihad::gnc::MhtHypothesis>(mgnc, "MhtHypothesis")
      .def_readonly("score", &jihad::gnc::MhtHypothesis::score)
      .def_readonly("probability", &jihad::gnc::MhtHypothesis::probability)
      .def_readonly("tracks", &jihad::gnc::MhtHypothesis::tracks);

  py::class_<jihad::gnc::MhtConfig>(mgnc, "MhtConfig")
      .def(py::init<>())
      .def_readwrite("max_hypotheses", &jihad::gnc::MhtConfig::max_hypotheses)
      .def_readwrite("prob_prune_threshold",
                     &jihad::gnc::MhtConfig::prob_prune_threshold)
      .def_readwrite("gate_chi2", &jihad::gnc::MhtConfig::gate_chi2)
      .def_readwrite("pd", &jihad::gnc::MhtConfig::pd)
      .def_readwrite("clutter_density", &jihad::gnc::MhtConfig::clutter_density)
      .def_readwrite("confirm_hits", &jihad::gnc::MhtConfig::confirm_hits)
      .def_readwrite("confirm_within_scans",
                     &jihad::gnc::MhtConfig::confirm_within_scans)
      .def_readwrite("delete_after_misses",
                     &jihad::gnc::MhtConfig::delete_after_misses)
      .def_readwrite("process_accel_sigma",
                     &jihad::gnc::MhtConfig::process_accel_sigma)
      .def_readwrite("init_pos_sigma", &jihad::gnc::MhtConfig::init_pos_sigma)
      .def_readwrite("init_vel_sigma", &jihad::gnc::MhtConfig::init_vel_sigma);

  py::class_<jihad::gnc::MultipleHypothesisTracker>(mgnc,
                                                    "MultipleHypothesisTracker")
      .def(py::init<jihad::gnc::MhtConfig>(),
           py::arg("cfg") = jihad::gnc::MhtConfig{})
      .def("step", &jihad::gnc::MultipleHypothesisTracker::step, py::arg("t"),
           py::arg("measurements"))
      .def_property_readonly(
          "best_hypothesis",
          &jihad::gnc::MultipleHypothesisTracker::best_hypothesis,
          py::return_value_policy::reference_internal)
      .def("confirmed_tracks",
           &jihad::gnc::MultipleHypothesisTracker::confirmed_tracks)
      .def_property_readonly("hypotheses",
                             &jihad::gnc::MultipleHypothesisTracker::hypotheses)
      .def("next_track_id",
           &jihad::gnc::MultipleHypothesisTracker::next_track_id)
      .def("scans_processed",
           &jihad::gnc::MultipleHypothesisTracker::scans_processed)
      .def("pruned_last_scan",
           &jihad::gnc::MultipleHypothesisTracker::pruned_last_scan)
      .def("config", &jihad::gnc::MultipleHypothesisTracker::config,
           py::return_value_policy::reference_internal)
      .def("reset", &jihad::gnc::MultipleHypothesisTracker::reset);

  // std::vector<Mht…> traversal uses pybind11/stl.h automatic conversion
  // (already included near the top of this file). The per-call copy cost
  // is acceptable — MHT scans carry at most tens of measurements and
  // the alternative (py::bind_vector + PYBIND11_MAKE_OPAQUE) would need
  // global type declarations that ripple through every TU.

  // R3.15 Type-2 follow-up — EKF22Navigation: 22-state EKF backend
  // (ekf15 + earth-field perturbation + mag bias + baro bias).
  // @req SR-FDI-002 SR-NAV-EKF22-001
  py::class_<jihad::gnc::EKF22NavConfig>(mgnc, "EKF22NavConfig")
      .def(py::init<>())
      .def_readwrite("sensor_model", &jihad::gnc::EKF22NavConfig::sensor_model)
      .def_readwrite("gps_update_hz",
                     &jihad::gnc::EKF22NavConfig::gps_update_hz)
      .def_readwrite("baro_update_hz",
                     &jihad::gnc::EKF22NavConfig::baro_update_hz)
      .def_readwrite("mag_update_hz",
                     &jihad::gnc::EKF22NavConfig::mag_update_hz)
      .def_readwrite("gps_pos_sigma_m",
                     &jihad::gnc::EKF22NavConfig::gps_pos_sigma_m)
      .def_readwrite("gps_vel_sigma_m_s",
                     &jihad::gnc::EKF22NavConfig::gps_vel_sigma_m_s)
      .def_readwrite("baro_sigma_m", &jihad::gnc::EKF22NavConfig::baro_sigma_m)
      .def_readwrite("baro_sigma_pa",
                     &jihad::gnc::EKF22NavConfig::baro_sigma_pa)
      .def_readwrite("mag_sigma_nt", &jihad::gnc::EKF22NavConfig::mag_sigma_nt)
      .def_readwrite("gps_pos_noise_sigma_m",
                     &jihad::gnc::EKF22NavConfig::gps_pos_noise_sigma_m)
      .def_readwrite("gps_vel_noise_sigma_m_s",
                     &jihad::gnc::EKF22NavConfig::gps_vel_noise_sigma_m_s)
      .def_readwrite("baro_noise_sigma_m",
                     &jihad::gnc::EKF22NavConfig::baro_noise_sigma_m)
      .def_readwrite("baro_noise_sigma_pa",
                     &jihad::gnc::EKF22NavConfig::baro_noise_sigma_pa)
      .def_readwrite("mag_noise_sigma_nt",
                     &jihad::gnc::EKF22NavConfig::mag_noise_sigma_nt)
      .def_readwrite("imu_accel_noise",
                     &jihad::gnc::EKF22NavConfig::imu_accel_noise)
      .def_readwrite("imu_gyro_noise",
                     &jihad::gnc::EKF22NavConfig::imu_gyro_noise)
      .def_readwrite("add_measurement_noise",
                     &jihad::gnc::EKF22NavConfig::add_measurement_noise)
      .def_readwrite("gate_innovations",
                     &jihad::gnc::EKF22NavConfig::gate_innovations)
      .def_readwrite("synthesize_mag",
                     &jihad::gnc::EKF22NavConfig::synthesize_mag)
      // earth_field_ned_nt: explicit getter/setter that accepts a numpy
      // array or 3-tuple. def_readwrite would force pybind to handle a
      // raw StoredVec3 reference, which crashes on Eigen alignment when
      // the field offset within the host struct is non-16-aligned.
      .def_property(
          "earth_field_ned_nt",
          [](const jihad::gnc::EKF22NavConfig &c) -> std::array<double, 3> {
            return {c.earth_field_ned_nt(0), c.earth_field_ned_nt(1),
                    c.earth_field_ned_nt(2)};
          },
          [](jihad::gnc::EKF22NavConfig &c, const std::array<double, 3> &v) {
            c.earth_field_ned_nt(0) = v[0];
            c.earth_field_ned_nt(1) = v[1];
            c.earth_field_ned_nt(2) = v[2];
          })
      .def_readwrite("process_noise",
                     &jihad::gnc::EKF22NavConfig::process_noise) // J-R7.62
      // Rule #108 — plant launch-site gravity (StoredVec3).
      .def_property(
          "gravity_ned",
          [](const jihad::gnc::EKF22NavConfig &c) -> std::array<double, 3> {
            return {c.gravity_ned(0), c.gravity_ned(1), c.gravity_ned(2)};
          },
          [](jihad::gnc::EKF22NavConfig &c, const std::array<double, 3> &v) {
            c.gravity_ned(0) = v[0];
            c.gravity_ned(1) = v[1];
            c.gravity_ned(2) = v[2];
          })
      .def_readwrite("seed", &jihad::gnc::EKF22NavConfig::seed);

  py::class_<jihad::gnc::EKF22Navigation, jihad::gnc::NavigationBackend,
             std::shared_ptr<jihad::gnc::EKF22Navigation>>(mgnc,
                                                           "EKF22Navigation")
      .def(py::init<bool, jihad::gnc::EKF22NavConfig>(),
           py::arg("long_range_mode") = false,
           py::arg("cfg") = jihad::gnc::EKF22NavConfig{})
      .def_property_readonly("config", &jihad::gnc::EKF22Navigation::config);

  // J-R3.5.x-chain-runner — EstimatorChainNavigation composite backend.
  py::class_<jihad::gnc::ChainStageConfig>(mgnc, "ChainStageConfig")
      .def(py::init<>())
      .def_readwrite("backend_id", &jihad::gnc::ChainStageConfig::backend_id)
      .def_readwrite("flight_phase",
                     &jihad::gnc::ChainStageConfig::flight_phase)
      .def_readwrite("enabled", &jihad::gnc::ChainStageConfig::enabled);

  py::class_<jihad::gnc::EstimatorChainNavigation,
             jihad::gnc::NavigationBackend,
             std::shared_ptr<jihad::gnc::EstimatorChainNavigation>>(
      mgnc, "EstimatorChainNavigation")
      .def(py::init<bool, std::vector<jihad::gnc::ChainStageConfig>,
                    std::optional<uint64_t>>(),
           py::arg("long_range_mode") = false,
           py::arg("stages") = std::vector<jihad::gnc::ChainStageConfig>{},
           py::arg("seed") = std::nullopt)
      .def_property_readonly(
          "active_stage_index",
          &jihad::gnc::EstimatorChainNavigation::active_stage_index)
      .def_property_readonly(
          "switches_total",
          &jihad::gnc::EstimatorChainNavigation::switches_total);

  // ----- Guidance helpers -----
  auto mgnc_geo = mgnc.def_submodule("geodesy", "NED-launch geodesy helpers.");
  mgnc_geo.def("lla_to_ned_launch", &jihad::gnc::geodesy::lla_to_ned_launch,
               py::arg("lat"), py::arg("lon"), py::arg("alt"), py::arg("lat0"),
               py::arg("lon0"), py::arg("alt0"));
  mgnc_geo.def("range_bearing_to_ned_launch",
               &jihad::gnc::geodesy::range_bearing_to_ned_launch,
               py::arg("range_m"), py::arg("bearing_rad"),
               py::arg("alt_diff_m") = 0.0);
  mgnc_geo.def(
      "ned_launch_to_lla",
      [](const Eigen::Ref<const jihad::Vector3> &ned, double lat0, double lon0,
         double alt0) {
        auto out = jihad::gnc::geodesy::ned_launch_to_lla(jihad::Vector3(ned),
                                                          lat0, lon0, alt0);
        return py::make_tuple(out.lat, out.lon, out.alt);
      },
      py::arg("ned"), py::arg("lat0"), py::arg("lon0"), py::arg("alt0"));
  mgnc_geo.def(
      "ground_range_m",
      [](const Eigen::Ref<const jihad::Vector3> &ned) {
        return jihad::gnc::geodesy::ground_range_m(jihad::Vector3(ned));
      },
      py::arg("ned"));

  py::enum_<jihad::gnc::TargetTracker::Model>(mgnc, "TargetTrackerModel")
      .value("CV", jihad::gnc::TargetTracker::Model::CV)
      .value("CA", jihad::gnc::TargetTracker::Model::CA);

  py::class_<jihad::gnc::TargetTracker>(mgnc, "TargetTracker")
      .def(py::init<jihad::gnc::TargetTracker::Model>(),
           py::arg("model") = jihad::gnc::TargetTracker::Model::CV)
      .def("update", &jihad::gnc::TargetTracker::update, py::arg("t"),
           py::arg("target"))
      .def("extrapolate", &jihad::gnc::TargetTracker::extrapolate,
           py::arg("t"));

  // ----- Guidance laws -----
  py::class_<jihad::gnc::GuidanceExecutionContract>(mgnc,
                                                    "GuidanceExecutionContract")
      .def_readonly("reference_epoch",
                    &jihad::gnc::GuidanceExecutionContract::reference_epoch)
      .def_readonly("preactivation",
                    &jihad::gnc::GuidanceExecutionContract::preactivation)
      .def_readonly("reset_policy",
                    &jihad::gnc::GuidanceExecutionContract::reset_policy)
      .def_readonly("output_domain",
                    &jihad::gnc::GuidanceExecutionContract::output_domain)
      .def_readonly("required_inputs",
                    &jihad::gnc::GuidanceExecutionContract::required_inputs)
      .def_readonly("output_composition",
                    &jihad::gnc::GuidanceExecutionContract::output_composition)
      .def_readonly(
          "preferred_output_domain",
          &jihad::gnc::GuidanceExecutionContract::preferred_output_domain);

  py::class_<jihad::gnc::GuidanceLaw, std::shared_ptr<jihad::gnc::GuidanceLaw>>(
      mgnc, "GuidanceLaw")
      .def("compute", &jihad::gnc::GuidanceLaw::compute, py::arg("nav"),
           py::arg("target"), py::arg("flight_phase"))
      .def("reset", &jihad::gnc::GuidanceLaw::reset)
      .def("execution_contract", &jihad::gnc::GuidanceLaw::execution_contract)
      .def_property_readonly("name", &jihad::gnc::GuidanceLaw::name);

  py::class_<jihad::gnc::PassthroughGuidance, jihad::gnc::GuidanceLaw,
             std::shared_ptr<jihad::gnc::PassthroughGuidance>>(
      mgnc, "PassthroughGuidance")
      .def(py::init<>());

  py::class_<jihad::sim::LegacyRajMFlag1Guidance, jihad::gnc::GuidanceLaw,
             std::shared_ptr<jihad::sim::LegacyRajMFlag1Guidance>>(
      mgnc, "LegacyRajMFlag1Guidance")
      .def_property_readonly(
          "firing_azimuth_rad",
          &jihad::sim::LegacyRajMFlag1Guidance::firing_azimuth_rad);

  mgnc.def(
      "make_legacy_raj_mflag1_guidance",
      [](double launch_pitch_deg, const std::vector<double> &times_s,
         const std::vector<double> &offsets_deg, double firing_azimuth_rad,
         double burnout_event_time_s)
          -> std::shared_ptr<jihad::gnc::GuidanceLaw> {
        if (times_s.size() != offsets_deg.size()) {
          throw std::invalid_argument(
              "make_legacy_raj_mflag1_guidance: times_s and offsets_deg "
              "must have identical lengths.");
        }
        jihad::sim::LegacyRajMFlag1GuidanceConfig config;
        config.replay.launch_pitch_deg = launch_pitch_deg;
        config.replay.burnout_event_time_s = burnout_event_time_s;
        config.replay.pitch_schedule.reserve(times_s.size());
        for (std::size_t index = 0; index < times_s.size(); ++index) {
          config.replay.pitch_schedule.push_back(
              {times_s[index], offsets_deg[index]});
        }
        config.firing_azimuth_rad = firing_azimuth_rad;
        return std::make_shared<jihad::sim::LegacyRajMFlag1Guidance>(
            std::move(config));
      },
      py::arg("launch_pitch_deg"), py::arg("times_s"), py::arg("offsets_deg"),
      py::arg("firing_azimuth_rad"), py::arg("burnout_event_time_s") = 23.6,
      "Create the design-only Raj m_flag=1 DirectFin guidance adapter. "
      "Schedule ordinates are offsets from launch_pitch_deg.");

  // FrgIntegratorReset — per-phase outer-integrator reset mode (v4 coast
  // hold). Free = integrate normally; HoldZero = zero out_integ every tick
  // (v4 s_s 3/5 coast). The one-shot separation reset is driven by the
  // FusedGnc on the boost->post-boost transition.
  py::enum_<jihad::gnc_fused::FrgIntegratorReset>(mgnc, "FrgIntegratorReset")
      .value("Free", jihad::gnc_fused::FrgIntegratorReset::Free)
      .value("HoldZero", jihad::gnc_fused::FrgIntegratorReset::HoldZero);

  py::enum_<jihad::gnc_fused::FrgRateFilterKind>(mgnc, "FrgRateFilterKind")
      .value("Ema", jihad::gnc_fused::FrgRateFilterKind::Ema)
      .value("Passthrough", jihad::gnc_fused::FrgRateFilterKind::Passthrough)
      .value("LeadSecondOrder",
             jihad::gnc_fused::FrgRateFilterKind::LeadSecondOrder);
  py::enum_<jihad::gnc_fused::FrgRateFilterInitialState>(
      mgnc, "FrgRateFilterInitialState")
      .value("FirstSample",
             jihad::gnc_fused::FrgRateFilterInitialState::FirstSample)
      .value("ZeroState",
             jihad::gnc_fused::FrgRateFilterInitialState::ZeroState);
  py::enum_<jihad::gnc_fused::FrgPressureRegime>(mgnc, "FrgPressureRegime")
      .value("Nominal", jihad::gnc_fused::FrgPressureRegime::Nominal)
      .value("LaunchHold", jihad::gnc_fused::FrgPressureRegime::LaunchHold)
      .value("PrePeakLowQ", jihad::gnc_fused::FrgPressureRegime::PrePeakLowQ)
      .value("PrePeakHighQ", jihad::gnc_fused::FrgPressureRegime::PrePeakHighQ)
      .value("PostPeak", jihad::gnc_fused::FrgPressureRegime::PostPeak)
      .value("TerminalRisingQ",
             jihad::gnc_fused::FrgPressureRegime::TerminalRisingQ)
      .value("TerminalFallingQ",
             jihad::gnc_fused::FrgPressureRegime::TerminalFallingQ);

  // FrgSaturationConfig — ONE phase's command/roll saturation + integrator
  // anti-windup + reset mode (v4 per-s_s clamps, PILOT.CPP:985-1010). Passed
  // to FusedReserveConfig.set_phase_saturation(phase, page). A limit <= 0
  // disables that clamp; slopes are in Pa (real q̄, Rule #108).
  py::class_<jihad::gnc_fused::FrgSaturationConfig>(mgnc, "FrgSaturationConfig")
      .def(py::init<>())
      .def_readwrite("cmd_pitch_bias_rad",
                     &jihad::gnc_fused::FrgSaturationConfig::cmd_pitch_bias_rad)
      .def_readwrite(
          "cmd_pitch_slope_rad_per_pa",
          &jihad::gnc_fused::FrgSaturationConfig::cmd_pitch_slope_rad_per_pa)
      .def_readwrite("cmd_yaw_bias_rad",
                     &jihad::gnc_fused::FrgSaturationConfig::cmd_yaw_bias_rad)
      .def_readwrite(
          "cmd_yaw_slope_rad_per_pa",
          &jihad::gnc_fused::FrgSaturationConfig::cmd_yaw_slope_rad_per_pa)
      .def_readwrite("cmd_lowq_qbar_pa",
                     &jihad::gnc_fused::FrgSaturationConfig::cmd_lowq_qbar_pa)
      .def_readwrite(
          "cmd_lowq_pitch_mult",
          &jihad::gnc_fused::FrgSaturationConfig::cmd_lowq_pitch_mult)
      .def_readwrite(
          "integ_pitch_lowq_limit",
          &jihad::gnc_fused::FrgSaturationConfig::integ_pitch_lowq_limit)
      .def_readwrite("roll_sat_bias_rad",
                     &jihad::gnc_fused::FrgSaturationConfig::roll_sat_bias_rad)
      .def_readwrite(
          "roll_sat_slope_rad_per_pa",
          &jihad::gnc_fused::FrgSaturationConfig::roll_sat_slope_rad_per_pa)
      .def_readwrite("roll_sat_cap_rad",
                     &jihad::gnc_fused::FrgSaturationConfig::roll_sat_cap_rad)
      .def_readwrite("integ_pitch_limit",
                     &jihad::gnc_fused::FrgSaturationConfig::integ_pitch_limit)
      .def_readwrite("integ_yaw_limit",
                     &jihad::gnc_fused::FrgSaturationConfig::integ_yaw_limit)
      .def_readwrite(
          "integ_yaw_gain_reciprocal_numerator",
          &jihad::gnc_fused::FrgSaturationConfig::
              integ_yaw_gain_reciprocal_numerator)
      .def_readwrite(
          "integ_yaw_gain_reciprocal_bias",
          &jihad::gnc_fused::FrgSaturationConfig::
              integ_yaw_gain_reciprocal_bias)
      .def_readwrite("integ_reset",
                     &jihad::gnc_fused::FrgSaturationConfig::integ_reset);

  // Fused Reserve GNC (FRG) — independent, opt-in merged guidance+control
  // core cloning the legacy v4 Guidance()+PILOT idea. Emits
  // GuidanceCmd::fin_cmd_direct. See PLANS/FUSED_RESERVE_GNC/.
  //
  // FusedReserveConfig carries the per-phase three-loop gain schedule; the
  // factory fills it from the rocket catalog's `frg_gain_schedule` via
  // set_phase_gains(phase, k_att, k_rate, k_int, k_roll, q_floor_pa) where the
  // gains are Q-INVARIANT (k = K·q_design). EMPTY ⇒ neutral fins.
  py::class_<jihad::gnc_fused::FusedReserveConfig>(mgnc, "FusedReserveConfig")
      .def(py::init<>())
      .def("set_launch_frame_latitude",
           &jihad::gnc_fused::FusedReserveConfig::set_launch_frame_latitude,
           py::arg("latitude_rad"),
           "Bind the mission launch latitude used to reconstruct inertial "
           "body-rate feedback from launch-fixed-local navigation rates.")
      .def("set_phase_gains",
           &jihad::gnc_fused::FusedReserveConfig::set_phase_gains,
           py::arg("phase"), py::arg("k_att"), py::arg("k_rate"),
           py::arg("k_int"), py::arg("k_roll"), py::arg("q_floor_pa") = 1.0,
           "Set phase page (1..6) to a QNormScalar schedule with q-invariant "
           "base gains (k = K*q_design).")
      .def("set_phase_rational_gains",
           &jihad::gnc_fused::FusedReserveConfig::set_phase_rational_gains,
           py::arg("phase"), py::arg("k_att_num"), py::arg("k_att_den"),
           py::arg("k_rate_num"), py::arg("k_rate_den"), py::arg("k_int_num"),
           py::arg("k_int_den"), py::arg("k_roll_num"), py::arg("k_roll_den"),
           py::arg("q_floor_pa") = 1.0,
           "Set phase page (1..6) to a QRational schedule: each channel is a "
           "rational num(qbar)/den(qbar), coeffs ascending power (v4-exact "
           "form; some /q, some /(q+c), some constant).")
      .def("set_phase_transition_blend",
           &jihad::gnc_fused::FusedReserveConfig::set_phase_transition_blend,
           py::arg("phase"), py::arg("blend_s"),
           "Set the gain blend duration (seconds) when transitioning INTO this "
           "phase (v4 k_ramp). Gains lerp from prev->new over blend_s. 0=off.")
      .def("set_phase_gain_limit",
           &jihad::gnc_fused::FusedReserveConfig::set_phase_gain_limit,
           py::arg("phase"), py::arg("channel"), py::arg("max_abs"),
           "Clamp one resolved phase gain channel to +/-max_abs.")
      .def("configure_causal_profile",
           &jihad::gnc_fused::FusedReserveConfig::configure_causal_profile,
           py::arg("launch_hold_time_s"), py::arg("launch_hold_downrange_m"),
           py::arg("launch_distance_metric"),
           py::arg("blend_gains_from_neutral_on_release"),
           py::arg("q_floor_pa"), py::arg("boost1_q_floor_pa"),
           py::arg("boost_low_q_threshold_pa"),
           py::arg("boost_falling_confirm_samples"),
           py::arg("terminal_falling_confirm_samples"),
           "Activate the generic launch/q-history control profile (SI units).")
      .def("set_control_pressure_coordinate",
           &jihad::gnc_fused::FusedReserveConfig::
               set_control_pressure_coordinate,
           py::arg("semantics"),
           "Select reserve control pressure: 0=physical qbar, "
           "1=recovered v4 coordinate (Pa-equivalent scale).")
      .def("set_surface_mach_coordinate",
           &jihad::gnc_fused::FusedReserveConfig::set_surface_mach_coordinate,
           py::arg("semantics"), py::arg("reference_speed_mps") = 330.0,
           "Select the coordinate the gain_surfaces Mach axes are authored "
           "in: 0=physical Mach, 1=recovered v4 fixed-reference-speed "
           "(Vm/reference_speed_mps; Raj PILOT.CPP:194 uses 330 m/s and does "
           "not model Mach).")
      .def("configure_output_allocation",
           &jihad::gnc_fused::FusedReserveConfig::configure_output_allocation,
           py::arg("channel_budget_rad"), py::arg("minimum_yaw_rad"),
           py::arg("minimum_pitch_rad"), py::arg("minimum_roll_rad"),
           py::arg("fin_limit_rad"), py::arg("terminal_fin_limit_rad"),
           py::arg("terminal_fin_limit_qbar_pa"),
           py::arg("zero_pitch_yaw_in_ballistic"),
           py::arg("boost_alpha_roll_guard_enabled"),
           py::arg("boost_alpha_guard_start_s"),
           py::arg("boost_alpha_guard_qbar_pa"),
           py::arg("boost_alpha_trip_rad"),
           py::arg("boost_alpha_roll_limit_rad"),
           "Install the FRG-only Raj channel-priority allocator and fin caps.")
      .def("set_regime_rational_gains",
           &jihad::gnc_fused::FusedReserveConfig::set_regime_rational_gains,
           py::arg("phase"), py::arg("regime"), py::arg("band"),
           py::arg("k_att_num"), py::arg("k_att_den"), py::arg("k_rate_num"),
           py::arg("k_rate_den"), py::arg("k_int_num"), py::arg("k_int_den"),
           py::arg("k_roll_num"), py::arg("k_roll_den"),
           py::arg("k_att_yaw_num"), py::arg("k_att_yaw_den"),
           py::arg("k_rate_yaw_num"), py::arg("k_rate_yaw_den"),
           py::arg("k_int_yaw_num"), py::arg("k_int_yaw_den"),
           py::arg("k_inner_pitch_num"), py::arg("k_inner_pitch_den"),
           py::arg("k_inner_yaw_num"), py::arg("k_inner_yaw_den"),
           py::arg("k_roll_att_num"), py::arg("k_roll_att_den"),
           py::arg("k_roll_int_num"), py::arg("k_roll_int_den"),
           py::arg("q_floor_pa"), py::arg("q_min_pa") = 0.0,
           py::arg("q_max_pa") = 0.0, py::arg("transition_blend_s") = 0.0,
           "Install one phase x pressure-regime rational gain page.")
      .def("set_regime_gain_surface",
           &jihad::gnc_fused::FusedReserveConfig::set_regime_gain_surface,
           py::arg("phase"), py::arg("regime"), py::arg("band"),
           py::arg("channel"), py::arg("mach_axis"), py::arg("altitude_axis_m"),
           py::arg("values"), py::arg("output_scale") = 1.0,
           "Overlay one bounded Mach x altitude gain surface, then apply a "
           "finite non-zero signed output scale.")
      .def("set_regime_gain_limit",
           &jihad::gnc_fused::FusedReserveConfig::set_regime_gain_limit,
           py::arg("phase"), py::arg("regime"), py::arg("band"),
           py::arg("channel"), py::arg("max_abs"),
           "Clamp one resolved phase x pressure-regime gain channel.")
      .def("set_regime_transition_from_gain",
           &jihad::gnc_fused::FusedReserveConfig::
               set_regime_transition_from_gain,
           py::arg("phase"), py::arg("regime"), py::arg("band"),
           py::arg("channel"), py::arg("value"),
           "Ramp one selected destination channel from an explicit "
           "phase-entry gain; omitted channels apply immediately.")
      .def("set_regime_transition_blend_max_fraction",
           &jihad::gnc_fused::FusedReserveConfig::
               set_regime_transition_blend_max_fraction,
           py::arg("phase"), py::arg("regime"), py::arg("band"),
           py::arg("channel"), py::arg("max_fraction"),
           "Limit one selected channel to a partial transition fraction; "
           "the capped blend remains active after the duration expires.")
      .def("set_regime_transition_from_previous_edge_source",
           &jihad::gnc_fused::FusedReserveConfig::
               set_regime_transition_from_previous_edge_source,
           py::arg("phase"), py::arg("regime"), py::arg("band"),
           py::arg("destination_channel"), py::arg("source_channel"),
           py::arg("scale"),
           "Seed one destination transition from a scaled gain channel that "
           "fed the immediately preceding causal edge.")
      .def("set_regime_transition_time_origin",
           &jihad::gnc_fused::FusedReserveConfig::
               set_regime_transition_time_origin,
           py::arg("phase"), py::arg("regime"), py::arg("band"),
           py::arg("origin"),
           "Select transition clock: 0=regime-entry sample, "
           "1=previous executed sample boundary.")
      .def("set_regime_entry_latched_gain_scale",
           &jihad::gnc_fused::FusedReserveConfig::
               set_regime_entry_latched_gain_scale,
           py::arg("phase"), py::arg("regime"), py::arg("band"),
           py::arg("channel"), py::arg("scale"),
           "Capture one previously resolved gain at pressure-regime entry, "
           "multiply it by a finite scale, and hold it for that regime.")
      .def("set_regime_entry_latched_gain_source",
           &jihad::gnc_fused::FusedReserveConfig::
               set_regime_entry_latched_gain_source,
           py::arg("phase"), py::arg("regime"), py::arg("band"),
           py::arg("destination_channel"), py::arg("source_channel"),
           py::arg("scale"), py::arg("retain_previous_snapshot") = false,
           "Latch a destination gain from a source channel at the regime "
           "edge. retain_previous_snapshot keeps a snapshot taken at an "
           "EARLIER edge instead of re-capturing, for laws that freeze a "
           "value once and re-scale it across several later pages "
           "(Raj K_p_integ_acc11: PILOT.CPP:317 capture, :345 and :470-472 "
           "consumers).")
      .def("set_profile_phase_rate_filter",
           &jihad::gnc_fused::FusedReserveConfig::set_profile_phase_rate_filter,
           py::arg("phase"), py::arg("kind"), py::arg("alpha_roll"),
           py::arg("alpha_pitch"), py::arg("alpha_yaw"),
           py::arg("lead_state_feedback"), py::arg("lead_output_prev"),
           py::arg("lead_output_raw"), py::arg("initial_state"),
           "Install the body-rate filter for one FRG phase.")
      .def("set_profile_phase_frame",
           &jihad::gnc_fused::FusedReserveConfig::set_profile_phase_frame,
           py::arg("phase"), py::arg("rate_axis_convention"),
           py::arg("rotate_rates_by_bank"), py::arg("rotate_output_by_bank"),
           "Install axis mapping and bank rotations for one phase.")
      .def("set_profile_phase_pitch_rate_feedback",
           &jihad::gnc_fused::FusedReserveConfig::
               set_profile_phase_pitch_rate_feedback,
           py::arg("phase"), py::arg("mode"),
           "Select raw pitch-rate or gravity-compensated alpha-dot feedback.")
      .def("set_profile_phase_inner_rate_integrator",
           &jihad::gnc_fused::FusedReserveConfig::
               set_profile_phase_inner_rate_integrator,
           py::arg("phase"), py::arg("enabled"),
           py::arg("pitch_limit_bias_rad"),
           py::arg("pitch_limit_slope_rad_per_pa"),
           py::arg("yaw_limit_bias_rad"), py::arg("yaw_limit_slope_rad_per_pa"),
           py::arg("pitch_enabled") = true, py::arg("yaw_enabled") = true,
           "Install v4 out_integ_wz/wy limits for one phase. pitch_enabled / "
           "yaw_enabled gate the two axes independently. The causal profile "
           "additionally gates Boost-1 pitch on the recovered pressure-peak "
           "latch (PILOT.CPP:965-973).")
      .def("set_profile_phase_roll_loop",
           &jihad::gnc_fused::FusedReserveConfig::set_profile_phase_roll_loop,
           py::arg("phase"), py::arg("k_p_qinv"), py::arg("k_i_qinv"),
           py::arg("q_floor_pa"), py::arg("angle_sat_bias_rad"),
           py::arg("angle_sat_slope_rad_per_pa"),
           py::arg("angle_sat_knee_qbar_pa"), py::arg("angle_sat_cap_rad"),
           py::arg("integ_limit_rad"), py::arg("integ_limit_lowq_rad"),
           py::arg("integ_lowq_qbar_pa"),
           "Install the bank-angle PI page for one FRG phase.")
      .def("set_profile_phase_yaw_command_axis_convention",
           &jihad::gnc_fused::FusedReserveConfig::
               set_profile_phase_yaw_command_axis_convention,
           py::arg("phase"), py::arg("yaw_command_axis_convention"),
           "Install the typed pre-canonical yaw-command frame for one FRG "
           "phase.")
      .def("set_profile_phase_angular_rate_reference",
           &jihad::gnc_fused::FusedReserveConfig::
               set_profile_phase_angular_rate_reference,
           py::arg("phase"), py::arg("reference"),
           "Select launch-fixed-local (0) or body-relative-inertial (1) "
           "rate feedback before filtering for one FRG phase.")
      .def("set_profile_phase_roll_attitude_reference",
           &jihad::gnc_fused::FusedReserveConfig::
               set_profile_phase_roll_attitude_reference,
           py::arg("phase"), py::arg("reference"),
           "Select launch-fixed-local (0) or launch-inertial (1) bank-angle "
           "feedback for one FRG phase.")
      .def("set_profile_phase_accel_feedback",
           &jihad::gnc_fused::FusedReserveConfig::
               set_profile_phase_accel_feedback,
           py::arg("phase"), py::arg("alpha"), py::arg("gain"),
           py::arg("rotate_by_bank"), py::arg("pitch_command_sign"),
           py::arg("yaw_command_sign"), py::arg("output_semantics") = 0,
           py::arg("normalization_gravity_mps2") = 9.80665,
           "Install acceleration feedback frame/signs for one FRG phase.")
      .def("set_boost_reference",
           &jihad::gnc_fused::FusedReserveConfig::set_boost_reference,
           py::arg("time_s"), py::arg("pitch_cmd_deg"),
           py::arg("bearing_cmd_deg"),
           "Install the GENERATED boost reference (tetac/psic tables) the "
           "boost phases track, exactly as v4 reads tetac.dat/psic.dat. From "
           "the trajectory generator via the catalog pitch_program_schedule_*.")
      .def("set_boost_pre_table_hold",
           &jihad::gnc_fused::FusedReserveConfig::set_boost_pre_table_hold,
           py::arg("pitch_deg"), py::arg("bearing_deg"),
           "Hold mission pitch/bearing datums until the first authored "
           "boost-table epoch.")
      .def(
          "set_boost_velocity_trim",
          &jihad::gnc_fused::FusedReserveConfig::set_boost_velocity_trim,
          py::arg("burnout_speed_mps"), py::arg("kv"),
          py::arg("lateral_ref_speed_mps"), py::arg("k_lateral"),
          py::arg("reference_pitch_deg"), py::arg("pitch_ramp_s"),
          py::arg("guided_mode"), py::arg("trajectory_raise_enabled"),
          "Install the v4 velocity-loss boost trim (theta_p/psi_p, "
          "GUIDANCE.cpp:139-215/340-395): a guidance-level loft/bearing trim "
          "latched at Boost2 entry from the speed deficit vs burnout_speed_mps "
          "(VburnOut). burnout_speed_mps<=0 ⇒ pitch trim off; "
          "lateral_ref_speed_mps==0 ⇒ yaw trim off (neutral ⇒ pure table "
          "tracking, Rule #20).")
      .def("set_boost_trim_limits",
           &jihad::gnc_fused::FusedReserveConfig::set_boost_trim_limits,
           py::arg("has_theta_limit"), py::arg("theta_trim_min_deg"),
           py::arg("theta_trim_max_deg"), py::arg("has_psi_limit"),
           py::arg("psi_trim_limit_deg"), py::arg("psi_ramp_s"),
           py::arg("lateral_deadband"),
           py::arg("command_fade_in_start_s"),
           py::arg("command_fade_in_end_s"),
           "Install catalog-owned boost trim limits and command ramps.")
      .def("add_boost_speed_bias_rule",
           &jihad::gnc_fused::FusedReserveConfig::add_boost_speed_bias_rule,
           py::arg("has_reference_pitch_min"),
           py::arg("reference_pitch_min_deg"),
           py::arg("has_reference_pitch_max"),
           py::arg("reference_pitch_max_deg"), py::arg("require_guided"),
           py::arg("bias_mps"),
           "Append one catalog-owned burnout-speed bias rule.")
      .def("set_boost_trim_shape_coefficient",
           &jihad::gnc_fused::FusedReserveConfig::
               set_boost_trim_shape_coefficient,
           py::arg("coefficient_num"), py::arg("coefficient_den"),
           py::arg("coefficient_scale"),
           "Install the catalog-owned boost shaping coefficient.")
      .def("add_boost_trim_rule",
           &jihad::gnc_fused::FusedReserveConfig::add_boost_trim_rule,
           py::arg("stage_index"), py::arg("has_value_min"),
           py::arg("value_min_deg"), py::arg("has_value_max"),
           py::arg("value_max_deg"), py::arg("has_reference_pitch_min"),
           py::arg("reference_pitch_min_deg"),
           py::arg("has_reference_pitch_max"),
           py::arg("reference_pitch_max_deg"), py::arg("require_guided"),
           py::arg("require_trajectory_raise"), py::arg("scale"),
           py::arg("use_coefficient"), py::arg("assign"),
           "Append one guarded catalog-owned boost shaping rule.")
      .def(
          "set_stage_machine",
          &jihad::gnc_fused::FusedReserveConfig::set_stage_machine,
          py::arg("t_boost1_end_s"), py::arg("t_sustain_end_s"),
          py::arg("terminal_qbar_pa"), py::arg("atmos_floor_qbar_pa"),
          py::arg("guid_start_s"),
          "Install the v4 M_stage() phase-machine thresholds "
          "(GUIDANCE.cpp:97). When active (t_boost1_end_s>0 and "
          "t_sustain_end_s>t_boost1_end_s) the reserve core computes SixPhase "
          "from its OWN M_stage clone (mission time + plant q̄ + vertical "
          "velocity), matching v4 INDEPENDENTLY of the primary FlightPhase "
          "estimator — so the v4 s_s==2 sustain window (which gates "
          "theta_p/psi_p and the Boost2 gain/saturation pages) is reachable on "
          "any airframe. q̄ thresholds are the plant's REAL q̄ in Pa (v4 q>1 ⇒ "
          "1e4 Pa, q>0.001 ⇒ 10 Pa; Rule #108/#109 declared conversion). "
          "INACTIVE ⇒ falls back to the primary FlightPhase mapping "
          "(bit-identical, Rule #20).")
      .def("set_midcourse_entry_command_ramp",
           &jihad::gnc_fused::FusedReserveConfig::
               set_midcourse_entry_command_ramp,
           py::arg("midcourse_entry_command_ramp_s"),
           "Install the v4 s_s==3 gravity-turn command-entry ramp "
           "(GUIDANCE.cpp:899-911). A positive value scales du_pitch/du_yaw "
           "from 0->1 after MidcourseAsc entry; 0 disables the contract.")
      .def("set_stage_machine_causal_ordering",
           &jihad::gnc_fused::FusedReserveConfig::
               set_stage_machine_causal_ordering,
           py::arg("pressure_sample_boundary"),
           py::arg("actuator_phase_boundary"),
           "Select current(0)/previous(1) q sampling for M_stage/guidance "
           "and current(0)/previous(1) controller phase for actuator mode.")
      .def("set_terminal_config",
           &jihad::gnc_fused::FusedReserveConfig::set_terminal_config,
           py::arg("N"), py::arg("impact_angle_deg"), py::arg("tau_pn_s"),
           py::arg("accel_limit_g"),
           "Install the biased-PN terminal law parameters (v4 "
           "LOS_estimate2): Npn, impact angle (deg), bias time constant "
           "(s), accel cap (g). N<=0 ⇒ terminal disabled (neutral).")
      .def("set_terminal_pitch_law",
           &jihad::gnc_fused::FusedReserveConfig::set_terminal_pitch_law,
           py::arg("pitch_law"), py::arg("pitch_los_rate_scale"),
           py::arg("pitch_los_rate_gain"),
           py::arg("range_squared_floor_m2"),
           "Select biased-PN(0) or the recovered M_acc LOS-rate acceleration "
           "law(1), with its scale, Pg gain, and squared-range floor.")
      .def("set_terminal_engagement_ramp",
           &jihad::gnc_fused::FusedReserveConfig::set_terminal_engagement_ramp,
           py::arg("engagement_ramp_s"),
           "Set the terminal engagement ramp (v4 k_5, GUIDANCE.cpp:930). "
           "PN command ramps 0->1 over this duration at terminal entry. 0=off.")
      .def("set_terminal_yaw_law",
           &jihad::gnc_fused::FusedReserveConfig::set_terminal_yaw_law,
           py::arg("yaw_law"), py::arg("yaw_los_rate_gain"),
           py::arg("yaw_command_sign"), py::arg("yaw_accel_limit_g"),
           py::arg("vertical_range_floor_m"),
           py::arg("horizontal_range_floor_m"))
      .def("set_terminal_geometry_policy",
           &jihad::gnc_fused::FusedReserveConfig::set_terminal_geometry_policy,
           py::arg("pitch_axis"), py::arg("pitch_gate"), py::arg("yaw_gate"),
           py::arg("gravity_compensation"))
      .def("add_terminal_command_envelope_band",
           &jihad::gnc_fused::FusedReserveConfig::
               add_terminal_command_envelope_band,
           py::arg("falling_q"), py::arg("q_min_pa"), py::arg("q_max_pa"),
           py::arg("bias_num"), py::arg("bias_den"), py::arg("pitch_num"),
           py::arg("pitch_den"), py::arg("yaw_num"), py::arg("yaw_den"),
           py::arg("q_floor_pa"))
      .def("clear_terminal_command_envelope",
           &jihad::gnc_fused::FusedReserveConfig::
               clear_terminal_command_envelope)
      .def(
          "set_gama_correction",
          &jihad::gnc_fused::FusedReserveConfig::set_gama_correction,
          py::arg("L_x"), py::arg("L_y"), py::arg("L_v"), py::arg("L_gama"),
          py::arg("clamp_rad") = 0.07, py::arg("ramp_s") = 3.0,
          "Install the v4 midcourse trajectory-shaping correction gains "
          "(Gama_correction, GUIDANCE.cpp:265): an LQR-style flight-path-angle "
          "correction Delta-gamma = -(L_v*dv + L_x*dx + L_y*dy)/L_gama added "
          "to "
          "the coast pitch command, clamped to +/-clamp_rad, ramped over "
          "ramp_s. L_gama<=0 => INACTIVE (neutral). NOTE: v4 defined but never "
          "called this; it is a NEW opt-in capability that must be measured, "
          "not restored v4 behaviour. The reference trajectory is installed "
          "separately via set_gama_reference.")
      .def("set_gama_reference",
           &jihad::gnc_fused::FusedReserveConfig::set_gama_reference,
           py::arg("time_s"), py::arg("downrange_m"), py::arg("altitude_m"),
           py::arg("speed_mps"),
           "Install the gama-correction reference trajectory (v4 "
           "t_pos/x_pos/y_pos/v_pos): parallel ascending-time arrays of "
           "reference downrange (m), altitude (m, up +), and horizontal speed "
           "(m/s). Empty => INACTIVE (neutral).")
      .def("set_rate_filter",
           &jihad::gnc_fused::FusedReserveConfig::set_rate_filter,
           py::arg("alpha_roll"), py::arg("alpha_pitch"), py::arg("alpha_yaw"),
           "Install the v4 Wx/Wy/Wz_filter body-rate EMA (PILOT.CPP:805): a "
           "first-order low-pass on the measured body rates BEFORE the three-"
           "loop rate feedback (CONTROL, not guidance). filtered = a*raw + "
           "(1-a)*prev per axis. a=1 (default) => PASSTHROUGH (bit-identical "
           "raw feedback); a in (0,1) => smoothing (smaller = heavier); "
           "invalid (<=0, >=1, NaN) => passthrough. NOTE: v4 uses this every "
           "tick but with PHASE-scheduled coefficients + a 2nd-order terminal "
           "lead; this single per-axis EMA is a declared simplification that "
           "must be measured.")
      .def(
          "set_roll_loop", &jihad::gnc_fused::FusedReserveConfig::set_roll_loop,
          py::arg("k_p_qinv"), py::arg("k_i_qinv"), py::arg("q_floor_pa"),
          py::arg("angle_sat_bias_rad"), py::arg("angle_sat_slope_rad_per_pa"),
          py::arg("angle_sat_knee_qbar_pa"), py::arg("angle_sat_cap_rad"),
          py::arg("integ_limit_rad"), py::arg("integ_limit_lowq_rad"),
          py::arg("integ_lowq_qbar_pa"),
          "Install the v4 roll-ANGLE PI loop (PILOT.CPP:898-906): the wings-"
          "level attitude regulator that drives the bank angle phi -> 0, "
          "ADDED to FRG's rate-only roll channel (CONTROL). k_p_qinv/k_i_qinv "
          "are authored Q-INVARIANT (k = K*q_design); the loop divides by "
          "max(qbar, q_floor_pa) to recover physical authority proportional "
          "to qbar (v4 K=base/q). BOTH PI gains 0 (default) => INACTIVE "
          "(rate-only roll, bit-identical off). angle_sat_* is the v4 Roll_sat "
          "clamp on the ANGLE error (bias + slope*qbar below the knee, cap "
          "above; the SEMANTIC CORRECTION -- v4 clamps the angle, not the "
          "fin). integ_limit_* is the v4 out_integ_roll anti-windup (0.02 "
          "normal, 0.01 low-qbar). NOTE: v4 q-schedules K_p/K_i by phase; this "
          "single q-normalised pair is a declared simplification that must be "
          "measured.")
      .def("set_accel_feedback",
           &jihad::gnc_fused::FusedReserveConfig::set_accel_feedback,
           py::arg("alpha"), py::arg("gain"),
           "Install the v4 Azb/Ayb_filter accelerometer feedback "
           "(PILOT.CPP:851 filter + GUIDANCE.cpp:971 closure): the "
           "acceleration (outer) loop of the three-loop autopilot, closed in "
           "the TERMINAL phase by subtracting the measured filtered load "
           "factor from the PN accel command (CONTROL). gain=0 (default) => "
           "OPEN loop (bit-identical off); gain>0 closes the loop (v4=1.0). "
           "alpha in (0,1] is the EMA weight on the load factor (v4=0.25). "
           "NOTE: this port declares roll-stabilised / terminal-only / "
           "yaw-sign simplifications that must be measured.")
      .def("set_lateral_deviation",
           &jihad::gnc_fused::FusedReserveConfig::set_lateral_deviation,
           py::arg("time_s"), py::arg("pos_cmd_m"), py::arg("vel_cmd_mps"),
           py::arg("k_vz") = 20.0, py::arg("firing_azimuth_rad") = 0.0,
           py::arg("cross_track_sign") = 1.0,
           "Install the v4 DEFAULT (psic_flg==0) boost cross-track lateral law "
           "(M_acc_yaw_command_0, GUIDANCE.cpp:592): the powered-flight yaw "
           "loop tracks a commanded cross-track position/velocity profile "
           "(z_c/vz_c from v4 zm.dat) and closes on the resulting acceleration "
           "command (du_yaw = -ayc + Azb_filter) INSTEAD of the bearing-angle "
           "error (psic-psim, v4's non-default psic_flg==1 path). time_s / "
           "pos_cmd_m / vel_cmd_mps are the parallel profile arrays; k_vz is "
           "the velocity-error weight (v4=20); firing_azimuth_rad orients the "
           "cross-track projection (perp to the firing azimuth); "
           "cross_track_sign (+/-1) aligns the NED-derived measurement to the "
           "authored profile's sign (verify-by-run). EMPTY time_s => INACTIVE "
           "(the boost yaw keeps its bearing-angle closure, bit-identical, "
           "Rule #20).")
      .def(
          "set_glide_cruise",
          &jihad::gnc_fused::FusedReserveConfig::set_glide_cruise,
          py::arg("cruise_altitude_m"), py::arg("homing_range_m"),
          py::arg("k_alt"), py::arg("k_alt_rate"), py::arg("accel_limit_g"),
          py::arg("blend_s"),
          "Install the v4 control_altitude + homing_phase terminal glide-"
          "cruise (GUIDANCE.cpp:646 + 940): makes the Terminal phase GLIDING "
          "(altitude-hold at cruise_altitude_m until the slant range to the "
          "target < homing_range_m, then blend to biased-PN over blend_s). "
          "INACTIVE when cruise_altitude_m<=0 OR homing_range_m<=0 => Terminal "
          "is biased-PN immediately (bit-identical off). k_alt/k_alt_rate are "
          "the v4 gainalt/gainaltrate (0.05/0.075); accel_limit_g caps the "
          "load factor (v4 17.5). NOTE: range-only gate + cos(gamma) feed-"
          "forward are declared simplifications that must be measured.")
      .def("set_glide_homing_gates",
           &jihad::gnc_fused::FusedReserveConfig::set_glide_homing_gates,
           py::arg("homing_range_scale"),
           py::arg("homing_range_max_tgo_s"),
           py::arg("traveled_range_gate_m"),
           py::arg("traveled_range_max_tgo_s"),
           py::arg("speed_gate_mps"),
           "Install optional recovered HGV range/time-to-go/travel/speed "
           "handoff gates.")
      .def(
          "set_glide_cruise_shape",
          &jihad::gnc_fused::FusedReserveConfig::set_glide_cruise_shape,
          py::arg("outer_scale") = 1.0,
          py::arg("low_q_outer_scale") = 0.0,
          py::arg("low_q_qbar_pa") = 0.0,
          py::arg("gravity_reference") = 0,
          py::arg("gravity_normalized_by_g") = false,
          py::arg("post_clamp_scale") = 1.0,
          "Install the recovered SHAPE of v4 control_altitude "
          "(GUIDANCE.cpp:663-700): ancomx = outer_scale*(grav + k_alt_rate*"
          "(eh-h_dot)/g), then the q-scheduled inner clamp, then the fixed cap "
          "times post_clamp_scale. outer_scale swaps to low_q_outer_scale once "
          "the terminal pressure peak has latched AND qbar < low_q_qbar_pa "
          "(v4 `q<10 && flg_q`); either bound <=0 => that page is disabled. "
          "gravity_reference selects the feed-forward attitude: 0 = cos(flight-"
          "path) (generic default), 1 = cos(body pitch) (v4 grav=cos(tetam)). "
          "gravity_normalized_by_g divides that feed-forward by g, as v4 does "
          "when it normalises the whole bracket by AGRAV. ALL DEFAULTS "
          "reproduce the previous generic law bit-for-bit (Rule #20).")
      .def(
          "add_glide_cruise_inner_limit_band",
          &jihad::gnc_fused::FusedReserveConfig::
              add_glide_cruise_inner_limit_band,
          py::arg("falling_q"), py::arg("q_min_pa"), py::arg("q_max_pa"),
          py::arg("limit_num"), py::arg("limit_den"),
          py::arg("q_floor_pa") = 1.0,
          "Append ONE q-scheduled band of the glide inner acceleration clamp "
          "v4 applies BEFORE its fixed cap (acc_limit = 1.309*apc_limit with "
          "the rising-q multipliers, GUIDANCE.cpp:682-693). Bands are selected "
          "by the falling-q latch then by [q_min_pa, q_max_pa) (q_max_pa<=0 => "
          "unbounded); limit_num/limit_den are the rational's ASCENDING-power "
          "coefficients in real qbar (Pa). No band => no inner clamp "
          "(bit-identical off, Rule #20).")
      .def("clear_glide_cruise_inner_limit",
           &jihad::gnc_fused::FusedReserveConfig::
               clear_glide_cruise_inner_limit,
           "Remove every authored glide inner-limit band (=> no inner clamp).")
      .def(
          "set_phase_saturation",
          &jihad::gnc_fused::FusedReserveConfig::set_phase_saturation,
          py::arg("phase"), py::arg("page"),
          "Install ONE phase's (1..6, SixPhase) v4 PILOT saturation page: "
          "per-s_s command/roll clamps + integrator anti-windup + reset mode "
          "(PILOT.CPP:985-1010). page.cmd_pitch/yaw clamp |du| <= bias + "
          "slope*qbar; low-q boost shrinks pitch by cmd_lowq_pitch_mult below "
          "cmd_lowq_qbar_pa; roll clamp capped at roll_sat_cap_rad; "
          "integ_reset = HoldZero holds the integrators at zero every tick "
          "(v4 coast s_s 3/5). A limit <= 0 disables that clamp. Slope is in "
          "Pa (real qbar, Rule #108); NOT bit-exact v4 at altitude "
          "(APPROXIMATION_REGISTRY::frg-saturation-qbar-v4-vs-isa, Rule #109). "
          "An empty page => un-clamped (bit-identical off, Rule #20).")
      .def("set_departure_protection",
           &jihad::gnc_fused::FusedReserveConfig::set_departure_protection,
           py::arg("roll_rate_rad_s"), py::arg("roll_fin_rad"),
           "Install the v4 departure-protection guard (PILOT.CPP:1035): if the "
           "(filtered) roll rate > roll_rate_rad_s AND the roll fin command > "
           "roll_fin_rad, the loop zeros its integrators + commands neutral "
           "fins. Either <= 0 => OFF (bit-identical, Rule #20). v4: 90 deg/s "
           "(1.5708 rad/s) & 14 deg (0.2443 rad). Ballistic auto-excluded (no "
           "roll fin command => below the trip), matching v4's s_s != 4.")
      .def("set_transverse_control_signs",
           &jihad::gnc_fused::FusedReserveConfig::set_transverse_control_signs,
           py::arg("pitch_boost"), py::arg("pitch_post_sep"),
           py::arg("yaw_boost"), py::arg("yaw_post_sep"),
           "Authoritative per-stage pitch and canonical-yaw moment signs. "
           "Pitch is sign(Cmd), yaw is sign(-Cmd).")
      .def("set_roll_control_sign",
           &jihad::gnc_fused::FusedReserveConfig::set_roll_control_sign,
           py::arg("boost"), py::arg("post_sep"),
           "Authoritative per-stage roll sign (sign(Cll_δ)). Throws on "
           "non-finite or zero (J-FRG-PRE-P0A-FALLBACK-PURGE, no silent "
           "fallback).")
      .def("set_v4_bit_identical_control_signs",
           &jihad::gnc_fused::FusedReserveConfig::
               set_v4_bit_identical_control_signs,
           "Set pitch/yaw and roll signs to +1 for explicit legacy/test "
           "configurations. Catalog runs overwrite these values.")
      .def(
          "set_v4_bit_identical_roll_sign",
          &jihad::gnc_fused::FusedReserveConfig::set_v4_bit_identical_roll_sign,
          "Compatibility alias for set_v4_bit_identical_control_signs.");

  py::class_<jihad::gnc::GuidanceDiagnostics>(mgnc, "GuidanceDiagnostics")
      .def_readonly(
          "has_bang_bang_diagnostics",
          &jihad::gnc::GuidanceDiagnostics::has_bang_bang_diagnostics)
      .def_readonly(
          "bang_bang_switching_surface",
          &jihad::gnc::GuidanceDiagnostics::bang_bang_switching_surface)
      .def_readonly(
          "bang_bang_axis_state",
          &jihad::gnc::GuidanceDiagnostics::bang_bang_axis_state)
      .def_readonly("has_los_rate_diagnostics",
                    &jihad::gnc::GuidanceDiagnostics::has_los_rate_diagnostics)
      .def_readonly("los_rate_filter_enabled",
                    &jihad::gnc::GuidanceDiagnostics::los_rate_filter_enabled)
      .def_readonly("los_rate_filter_cutoff_hz",
                    &jihad::gnc::GuidanceDiagnostics::los_rate_filter_cutoff_hz)
      .def_readonly("los_rate_raw_ned",
                    &jihad::gnc::GuidanceDiagnostics::los_rate_raw_ned)
      .def_readonly("los_rate_filtered_ned",
                    &jihad::gnc::GuidanceDiagnostics::los_rate_filtered_ned)
      .def_readonly("has_impact_angle_diagnostics",
                    &jihad::gnc::GuidanceDiagnostics::has_impact_angle_diagnostics)
      .def_readonly("impact_gamma_rad",
                    &jihad::gnc::GuidanceDiagnostics::impact_gamma_rad)
      .def_readonly("impact_gamma_desired_rad",
                    &jihad::gnc::GuidanceDiagnostics::impact_gamma_desired_rad)
      .def_readonly("impact_gamma_error_rad",
                    &jihad::gnc::GuidanceDiagnostics::impact_gamma_error_rad)
      .def_readonly("impact_pn_accel_ned",
                    &jihad::gnc::GuidanceDiagnostics::impact_pn_accel_ned)
      .def_readonly("impact_correction_accel_ned",
                    &jihad::gnc::GuidanceDiagnostics::impact_correction_accel_ned)
      .def_readonly("has_smc_guidance_diagnostics",
                    &jihad::gnc::GuidanceDiagnostics::has_smc_guidance_diagnostics)
      .def_readonly("smc_sliding_surface",
                    &jihad::gnc::GuidanceDiagnostics::smc_sliding_surface)
      .def_readonly("smc_boundary_output",
                    &jihad::gnc::GuidanceDiagnostics::smc_boundary_output)
      .def_readonly("smc_outside_boundary_layer",
                    &jihad::gnc::GuidanceDiagnostics::smc_outside_boundary_layer)
      .def_readonly("has_igc_diagnostics",
                    &jihad::gnc::GuidanceDiagnostics::has_igc_diagnostics)
      .def_readonly("igc_predicted_miss_ned",
                    &jihad::gnc::GuidanceDiagnostics::igc_predicted_miss_ned)
      .def_readonly("igc_augmented_state",
                    &jihad::gnc::GuidanceDiagnostics::igc_augmented_state)
      .def_readonly(
          "has_frg_reference_tracking",
          &jihad::gnc::GuidanceDiagnostics::has_frg_reference_tracking)
      .def_readonly("frg_phase", &jihad::gnc::GuidanceDiagnostics::frg_phase)
      .def_readonly(
          "frg_has_attitude_reference",
          &jihad::gnc::GuidanceDiagnostics::frg_has_attitude_reference)
      .def_readonly("frg_attitude_lower_index",
                    &jihad::gnc::GuidanceDiagnostics::frg_attitude_lower_index)
      .def_readonly("frg_attitude_upper_index",
                    &jihad::gnc::GuidanceDiagnostics::frg_attitude_upper_index)
      .def_readonly("frg_attitude_alpha",
                    &jihad::gnc::GuidanceDiagnostics::frg_attitude_alpha)
      .def_readonly("frg_pitch_table_rad",
                    &jihad::gnc::GuidanceDiagnostics::frg_pitch_table_rad)
      .def_readonly("frg_bearing_table_rad",
                    &jihad::gnc::GuidanceDiagnostics::frg_bearing_table_rad)
      .def_readonly("frg_pitch_trim_rad",
                    &jihad::gnc::GuidanceDiagnostics::frg_pitch_trim_rad)
      .def_readonly("frg_bearing_trim_rad",
                    &jihad::gnc::GuidanceDiagnostics::frg_bearing_trim_rad)
      .def_readonly(
          "frg_pitch_effective_cmd_rad",
          &jihad::gnc::GuidanceDiagnostics::frg_pitch_effective_cmd_rad)
      .def_readonly(
          "frg_bearing_effective_cmd_rad",
          &jihad::gnc::GuidanceDiagnostics::frg_bearing_effective_cmd_rad)
      .def_readonly("frg_pitch_measured_rad",
                    &jihad::gnc::GuidanceDiagnostics::frg_pitch_measured_rad)
      .def_readonly("frg_bearing_measured_rad",
                    &jihad::gnc::GuidanceDiagnostics::frg_bearing_measured_rad)
      .def_readonly("frg_pitch_error_raw_rad",
                    &jihad::gnc::GuidanceDiagnostics::frg_pitch_error_raw_rad)
      .def_readonly(
          "frg_pitch_error_applied_rad",
          &jihad::gnc::GuidanceDiagnostics::frg_pitch_error_applied_rad)
      .def_readonly("frg_bearing_error_rad",
                    &jihad::gnc::GuidanceDiagnostics::frg_bearing_error_rad)
      .def_readonly("frg_has_lateral_reference",
                    &jihad::gnc::GuidanceDiagnostics::frg_has_lateral_reference)
      .def_readonly("frg_lateral_lower_index",
                    &jihad::gnc::GuidanceDiagnostics::frg_lateral_lower_index)
      .def_readonly("frg_lateral_upper_index",
                    &jihad::gnc::GuidanceDiagnostics::frg_lateral_upper_index)
      .def_readonly("frg_lateral_alpha",
                    &jihad::gnc::GuidanceDiagnostics::frg_lateral_alpha)
      .def_readonly("frg_lateral_pos_cmd_m",
                    &jihad::gnc::GuidanceDiagnostics::frg_lateral_pos_cmd_m)
      .def_readonly("frg_lateral_vel_cmd_mps",
                    &jihad::gnc::GuidanceDiagnostics::frg_lateral_vel_cmd_mps)
      .def_readonly(
          "frg_lateral_pos_measured_m",
          &jihad::gnc::GuidanceDiagnostics::frg_lateral_pos_measured_m)
      .def_readonly(
          "frg_lateral_vel_measured_mps",
          &jihad::gnc::GuidanceDiagnostics::frg_lateral_vel_measured_mps)
      .def_readonly("frg_lateral_pos_error_m",
                    &jihad::gnc::GuidanceDiagnostics::frg_lateral_pos_error_m)
      .def_readonly("frg_lateral_vel_error_mps",
                    &jihad::gnc::GuidanceDiagnostics::frg_lateral_vel_error_mps)
      .def_readonly(
          "frg_lateral_vel_error_weighted_m",
          &jihad::gnc::GuidanceDiagnostics::frg_lateral_vel_error_weighted_m)
      .def_readonly("frg_lateral_gain",
                    &jihad::gnc::GuidanceDiagnostics::frg_lateral_gain)
      .def_readonly("frg_lateral_limit_g",
                    &jihad::gnc::GuidanceDiagnostics::frg_lateral_limit_g)
      .def_readonly("frg_lateral_accel_cmd_g",
                    &jihad::gnc::GuidanceDiagnostics::frg_lateral_accel_cmd_g)
      .def_readonly(
          "frg_accel_feedback_pitch_g",
          &jihad::gnc::GuidanceDiagnostics::frg_accel_feedback_pitch_g)
      .def_readonly("frg_accel_feedback_yaw_g",
                    &jihad::gnc::GuidanceDiagnostics::frg_accel_feedback_yaw_g)
      .def_readonly("frg_terminal_yaw_law",
                    &jihad::gnc::GuidanceDiagnostics::frg_terminal_yaw_law)
      .def_readonly("frg_terminal_bias_limit_g",
                    &jihad::gnc::GuidanceDiagnostics::frg_terminal_bias_limit_g)
      .def_readonly(
          "frg_terminal_pitch_limit_g",
          &jihad::gnc::GuidanceDiagnostics::frg_terminal_pitch_limit_g)
      .def_readonly("frg_terminal_yaw_limit_g",
                    &jihad::gnc::GuidanceDiagnostics::frg_terminal_yaw_limit_g)
      .def_readonly(
          "frg_terminal_pitch_gate_blocked",
          &jihad::gnc::GuidanceDiagnostics::frg_terminal_pitch_gate_blocked)
      .def_readonly(
          "frg_terminal_yaw_gate_blocked",
          &jihad::gnc::GuidanceDiagnostics::frg_terminal_yaw_gate_blocked)
      .def_readonly(
          "frg_terminal_signed_downrange_m",
          &jihad::gnc::GuidanceDiagnostics::frg_terminal_signed_downrange_m)
      .def_readonly(
          "frg_terminal_forward_velocity_mps",
          &jihad::gnc::GuidanceDiagnostics::frg_terminal_forward_velocity_mps)
      .def_readonly("frg_launch_gate_held",
                    &jihad::gnc::GuidanceDiagnostics::frg_launch_gate_held)
      .def_readonly("frg_pressure_regime",
                    &jihad::gnc::GuidanceDiagnostics::frg_pressure_regime)
      .def_readonly(
          "frg_pressure_coordinate_semantics",
          &jihad::gnc::GuidanceDiagnostics::frg_pressure_coordinate_semantics)
      .def_readonly(
          "frg_surface_mach_coordinate",
          &jihad::gnc::GuidanceDiagnostics::frg_surface_mach_coordinate)
      .def_readonly(
          "frg_inner_rate_pitch_enabled",
          &jihad::gnc::GuidanceDiagnostics::frg_inner_rate_pitch_enabled)
      .def_readonly(
          "frg_inner_rate_yaw_enabled",
          &jihad::gnc::GuidanceDiagnostics::frg_inner_rate_yaw_enabled)
      .def_readonly("frg_rate_axis_convention",
                    &jihad::gnc::GuidanceDiagnostics::frg_rate_axis_convention)
      .def_readonly(
          "frg_yaw_command_axis_convention",
          &jihad::gnc::GuidanceDiagnostics::frg_yaw_command_axis_convention)
      .def_readonly(
          "frg_angular_rate_reference",
          &jihad::gnc::GuidanceDiagnostics::frg_angular_rate_reference)
      .def_readonly(
          "frg_roll_attitude_reference",
          &jihad::gnc::GuidanceDiagnostics::frg_roll_attitude_reference)
      .def_readonly(
          "frg_control_bank_angle_rad",
          &jihad::gnc::GuidanceDiagnostics::frg_control_bank_angle_rad)
      .def_readonly(
          "frg_pitch_rate_feedback_mode",
          &jihad::gnc::GuidanceDiagnostics::frg_pitch_rate_feedback_mode)
      .def_readonly(
          "frg_accel_feedback_output_semantics",
          &jihad::gnc::GuidanceDiagnostics::
              frg_accel_feedback_output_semantics)
      .def_readonly("frg_pitch_control_sign",
                    &jihad::gnc::GuidanceDiagnostics::frg_pitch_control_sign)
      .def_readonly("frg_yaw_control_sign",
                    &jihad::gnc::GuidanceDiagnostics::frg_yaw_control_sign)
      .def_readonly("frg_effective_qbar_pa",
                    &jihad::gnc::GuidanceDiagnostics::frg_effective_qbar_pa)
      .def_readonly("frg_guidance_qbar_pa",
                    &jihad::gnc::GuidanceDiagnostics::frg_guidance_qbar_pa)
      .def_readonly(
          "frg_has_guidance_qbar_sample",
          &jihad::gnc::GuidanceDiagnostics::frg_has_guidance_qbar_sample)
      .def_readonly(
          "frg_guidance_qbar_sample_boundary",
          &jihad::gnc::GuidanceDiagnostics::
              frg_guidance_qbar_sample_boundary)
      .def_readonly("frg_boost_peak_latched",
                    &jihad::gnc::GuidanceDiagnostics::frg_boost_peak_latched)
      .def_readonly(
          "frg_terminal_falling_latched",
          &jihad::gnc::GuidanceDiagnostics::frg_terminal_falling_latched)
      .def_readonly("frg_control_input_cmd",
                    &jihad::gnc::GuidanceDiagnostics::frg_control_input_cmd)
      .def_readonly("frg_active_gains",
                    &jihad::gnc::GuidanceDiagnostics::frg_active_gains)
      .def_readonly("frg_active_gains_all",
                    &jihad::gnc::GuidanceDiagnostics::frg_active_gains_all)
      .def_readonly("frg_virtual_fin_cmd",
                    &jihad::gnc::GuidanceDiagnostics::frg_virtual_fin_cmd)
      .def_readonly(
          "frg_pitch_command_applied_rad",
          &jihad::gnc::GuidanceDiagnostics::frg_pitch_command_applied_rad)
      .def_readonly(
          "frg_pitch_integrand_applied_rad",
          &jihad::gnc::GuidanceDiagnostics::frg_pitch_integrand_applied_rad)
      .def_readonly(
          "frg_pitch_rate_filter_body_z_rad_s",
          &jihad::gnc::GuidanceDiagnostics::
              frg_pitch_rate_filter_body_z_rad_s)
      .def_readonly(
          "frg_pitch_rate_feedback_rad_s",
          &jihad::gnc::GuidanceDiagnostics::frg_pitch_rate_feedback_rad_s)
      .def_readonly(
          "frg_pitch_outer_integrator_rad",
          &jihad::gnc::GuidanceDiagnostics::frg_pitch_outer_integrator_rad)
      .def_readonly(
          "frg_pitch_attitude_term_rad",
          &jihad::gnc::GuidanceDiagnostics::frg_pitch_attitude_term_rad)
      .def_readonly(
          "frg_pitch_rate_term_rad",
          &jihad::gnc::GuidanceDiagnostics::frg_pitch_rate_term_rad)
      .def_readonly(
          "frg_pitch_inner_integrator_term_rad",
          &jihad::gnc::GuidanceDiagnostics::
              frg_pitch_inner_integrator_term_rad)
      .def_readonly(
          "frg_pitch_output_pre_rotation_rad",
          &jihad::gnc::GuidanceDiagnostics::frg_pitch_output_pre_rotation_rad)
      .def_readonly(
          "frg_pitch_equation_sum_rad",
          &jihad::gnc::GuidanceDiagnostics::frg_pitch_equation_sum_rad)
      .def_readonly(
          "frg_pitch_equation_residual_rad",
          &jihad::gnc::GuidanceDiagnostics::frg_pitch_equation_residual_rad)
      .def_readonly(
          "frg_pitch_command_limit_rad",
          &jihad::gnc::GuidanceDiagnostics::frg_pitch_command_limit_rad)
      .def_readonly(
          "frg_yaw_command_applied_rad",
          &jihad::gnc::GuidanceDiagnostics::frg_yaw_command_applied_rad)
      .def_readonly(
          "frg_yaw_integrand_applied_rad",
          &jihad::gnc::GuidanceDiagnostics::frg_yaw_integrand_applied_rad)
      .def_readonly(
          "frg_yaw_rate_filter_body_y_rad_s",
          &jihad::gnc::GuidanceDiagnostics::frg_yaw_rate_filter_body_y_rad_s)
      .def_readonly(
          "frg_yaw_rate_feedback_rad_s",
          &jihad::gnc::GuidanceDiagnostics::frg_yaw_rate_feedback_rad_s)
      .def_readonly("frg_yaw_gain_att",
                    &jihad::gnc::GuidanceDiagnostics::frg_yaw_gain_att)
      .def_readonly("frg_yaw_gain_rate",
                    &jihad::gnc::GuidanceDiagnostics::frg_yaw_gain_rate)
      .def_readonly("frg_yaw_gain_int",
                    &jihad::gnc::GuidanceDiagnostics::frg_yaw_gain_int)
      .def_readonly(
          "frg_yaw_outer_integrator_rad",
          &jihad::gnc::GuidanceDiagnostics::frg_yaw_outer_integrator_rad)
      .def_readonly(
          "frg_yaw_attitude_term_rad",
          &jihad::gnc::GuidanceDiagnostics::frg_yaw_attitude_term_rad)
      .def_readonly("frg_yaw_rate_term_rad",
                    &jihad::gnc::GuidanceDiagnostics::frg_yaw_rate_term_rad)
      .def_readonly(
          "frg_yaw_inner_integrator_term_rad",
          &jihad::gnc::GuidanceDiagnostics::frg_yaw_inner_integrator_term_rad)
      .def_readonly(
          "frg_yaw_output_pre_rotation_rad",
          &jihad::gnc::GuidanceDiagnostics::frg_yaw_output_pre_rotation_rad)
      .def_readonly(
          "frg_yaw_equation_sum_rad",
          &jihad::gnc::GuidanceDiagnostics::frg_yaw_equation_sum_rad)
      .def_readonly(
          "frg_yaw_equation_residual_rad",
          &jihad::gnc::GuidanceDiagnostics::frg_yaw_equation_residual_rad)
      .def_readonly(
          "frg_yaw_command_limit_rad",
          &jihad::gnc::GuidanceDiagnostics::frg_yaw_command_limit_rad);

  py::class_<jihad::gnc_fused::FusedGnc, jihad::gnc::GuidanceLaw,
             std::shared_ptr<jihad::gnc_fused::FusedGnc>>(mgnc, "FusedGnc")
      .def(py::init<>())
      .def(py::init<jihad::gnc_fused::FusedReserveConfig>(), py::arg("config"))
      .def("diagnostics_snapshot",
           &jihad::gnc_fused::FusedGnc::diagnostics_snapshot,
           "Return diagnostics copied from the exact fused-law call path.");

  py::class_<jihad::gnc::BallisticGuidance, jihad::gnc::GuidanceLaw,
             std::shared_ptr<jihad::gnc::BallisticGuidance>>(
      mgnc, "BallisticGuidance")
      .def(py::init<double>(), py::arg("min_airspeed") = 5.0);

  py::enum_<jihad::gnc::PitchProgramMode>(mgnc, "PitchProgramMode")
      .value("GravityTurn", jihad::gnc::PitchProgramMode::GravityTurn)
      .value("Programmed", jihad::gnc::PitchProgramMode::Programmed)
      .value("Tabulated", jihad::gnc::PitchProgramMode::Tabulated);

  py::class_<jihad::gnc::PitchProgramConfig>(mgnc, "PitchProgramConfig")
      .def(py::init<>())
      .def_readwrite("mode", &jihad::gnc::PitchProgramConfig::mode)
      .def_readwrite(
          "launch_flight_path_angle_deg",
          &jihad::gnc::PitchProgramConfig::launch_flight_path_angle_deg)
      .def_readwrite("burnout_pitch_deg",
                     &jihad::gnc::PitchProgramConfig::burnout_pitch_deg)
      .def_readwrite("burn_time_s",
                     &jihad::gnc::PitchProgramConfig::burn_time_s)
      .def_readwrite("target_bearing_deg",
                     &jihad::gnc::PitchProgramConfig::target_bearing_deg)
      .def_readwrite("min_airspeed_mps",
                     &jihad::gnc::PitchProgramConfig::min_airspeed_mps)
      // Tabulated schedule (J-GNC-PITCHTAB): the fixed-capacity std::array
      // pair is exposed to Python as List[float]. The setter copies up to
      // kMaxSchedulePoints entries into the array (extra entries are dropped
      // here; the C++ constructor is the SSOT that finally sanitises them).
      // schedule_count is set explicitly so the factory controls how many
      // points the core reads.
      .def_property(
          "schedule_time_s",
          [](const jihad::gnc::PitchProgramConfig &c) {
            return std::vector<double>(c.schedule_time_s.begin(),
                                       c.schedule_time_s.begin() +
                                           c.schedule_count);
          },
          [](jihad::gnc::PitchProgramConfig &c, const std::vector<double> &v) {
            const std::size_t n = std::min<std::size_t>(
                v.size(), jihad::gnc::PitchProgramConfig::kMaxSchedulePoints);
            c.schedule_time_s.fill(0.0);
            for (std::size_t i = 0; i < n; ++i)
              c.schedule_time_s[i] = v[i];
          })
      .def_property(
          "schedule_pitch_deg",
          [](const jihad::gnc::PitchProgramConfig &c) {
            return std::vector<double>(c.schedule_pitch_deg.begin(),
                                       c.schedule_pitch_deg.begin() +
                                           c.schedule_count);
          },
          [](jihad::gnc::PitchProgramConfig &c, const std::vector<double> &v) {
            const std::size_t n = std::min<std::size_t>(
                v.size(), jihad::gnc::PitchProgramConfig::kMaxSchedulePoints);
            c.schedule_pitch_deg.fill(0.0);
            for (std::size_t i = 0; i < n; ++i)
              c.schedule_pitch_deg[i] = v[i];
          })
      .def_property(
          "schedule_bearing_deg",
          [](const jihad::gnc::PitchProgramConfig &c) {
            return std::vector<double>(c.schedule_bearing_deg.begin(),
                                       c.schedule_bearing_deg.begin() +
                                           c.schedule_bearing_count);
          },
          [](jihad::gnc::PitchProgramConfig &c, const std::vector<double> &v) {
            const std::size_t n = std::min<std::size_t>(
                v.size(), jihad::gnc::PitchProgramConfig::kMaxSchedulePoints);
            c.schedule_bearing_deg.fill(0.0);
            for (std::size_t i = 0; i < n; ++i)
              c.schedule_bearing_deg[i] = v[i];
          })
      .def_readwrite("schedule_count",
                     &jihad::gnc::PitchProgramConfig::schedule_count)
      .def_readwrite("schedule_bearing_count",
                     &jihad::gnc::PitchProgramConfig::schedule_bearing_count)
      .def_property_readonly_static(
          "kMaxSchedulePoints", [](py::object /*cls*/) {
            return jihad::gnc::PitchProgramConfig::kMaxSchedulePoints;
          });

  py::class_<jihad::gnc::PitchProgramGuidance, jihad::gnc::GuidanceLaw,
             std::shared_ptr<jihad::gnc::PitchProgramGuidance>>(
      mgnc, "PitchProgramGuidance")
      .def(py::init<jihad::gnc::PitchProgramConfig>(),
           py::arg("config") = jihad::gnc::PitchProgramConfig{})
      .def_property_readonly("mode", &jihad::gnc::PitchProgramGuidance::mode);

  py::class_<jihad::gnc::Waypoint3DConfig>(mgnc, "Waypoint3DConfig")
      .def(py::init<>())
      .def_readwrite("launch_lat_rad",
                     &jihad::gnc::Waypoint3DConfig::launch_lat_rad)
      .def_readwrite("launch_lon_rad",
                     &jihad::gnc::Waypoint3DConfig::launch_lon_rad)
      .def_readwrite("launch_alt_m",
                     &jihad::gnc::Waypoint3DConfig::launch_alt_m)
      .def_readwrite("K_p", &jihad::gnc::Waypoint3DConfig::K_p)
      .def_readwrite("accel_cmd_max",
                     &jihad::gnc::Waypoint3DConfig::accel_cmd_max)
      .def_readwrite("accept_radius_m",
                     &jihad::gnc::Waypoint3DConfig::accept_radius_m)
      .def_readwrite("terminal_phase_threshold",
                     &jihad::gnc::Waypoint3DConfig::terminal_phase_threshold);

  py::class_<jihad::gnc::Waypoint3DGuidance, jihad::gnc::GuidanceLaw,
             std::shared_ptr<jihad::gnc::Waypoint3DGuidance>>(
      mgnc, "Waypoint3DGuidance")
      .def(py::init<jihad::gnc::Waypoint3DConfig>(),
           py::arg("cfg") = jihad::gnc::Waypoint3DConfig{});

  // J-AIR.2.1 (G3) — GlideGuidance (equilibrium-glide range management).
  py::class_<jihad::gnc::GlideConfig>(mgnc, "GlideConfig")
      .def(py::init<>())
      .def_readwrite("lift_drag_ratio",
                     &jihad::gnc::GlideConfig::lift_drag_ratio)
      .def_readwrite("alpha_trim_deg", &jihad::gnc::GlideConfig::alpha_trim_deg)
      .def_readwrite("k_gamma", &jihad::gnc::GlideConfig::k_gamma)
      .def_readwrite("k_gamma_accel", &jihad::gnc::GlideConfig::k_gamma_accel)
      .def_readwrite("k_lateral", &jihad::gnc::GlideConfig::k_lateral)
      .def_readwrite("accel_cmd_max_mps2",
                     &jihad::gnc::GlideConfig::accel_cmd_max_mps2)
      .def_readwrite("accept_radius_m",
                     &jihad::gnc::GlideConfig::accept_radius_m)
      .def_readwrite("min_airspeed_mps",
                     &jihad::gnc::GlideConfig::min_airspeed_mps)
      .def_readwrite("max_alpha_deg", &jihad::gnc::GlideConfig::max_alpha_deg)
      .def_readwrite("gravity_magnitude",
                     &jihad::gnc::GlideConfig::gravity_magnitude)
      .def_readwrite("terminal_phase_threshold",
                     &jihad::gnc::GlideConfig::terminal_phase_threshold)
      .def_readwrite("launch_lat_rad", &jihad::gnc::GlideConfig::launch_lat_rad)
      .def_readwrite("launch_lon_rad", &jihad::gnc::GlideConfig::launch_lon_rad)
      .def_readwrite("launch_alt_m", &jihad::gnc::GlideConfig::launch_alt_m);

  py::class_<jihad::gnc::GlideGuidance, jihad::gnc::GuidanceLaw,
             std::shared_ptr<jihad::gnc::GlideGuidance>>(mgnc, "GlideGuidance")
      .def(py::init<jihad::gnc::GlideConfig>(),
           py::arg("cfg") = jihad::gnc::GlideConfig{})
      .def("equilibrium_glide_angle_rad",
           &jihad::gnc::GlideGuidance::equilibrium_glide_angle_rad);

  // J-AIR.3.1 (G4) — CruiseGuidance (level / altitude-hold cruise).
  py::class_<jihad::gnc::CruiseConfig>(mgnc, "CruiseConfig")
      .def(py::init<>())
      .def_readwrite("cruise_altitude_m",
                     &jihad::gnc::CruiseConfig::cruise_altitude_m)
      .def_readwrite("sea_skim_altitude_m",
                     &jihad::gnc::CruiseConfig::sea_skim_altitude_m)
      .def_readwrite("alpha_trim_deg",
                     &jihad::gnc::CruiseConfig::alpha_trim_deg)
      .def_readwrite("k_alt", &jihad::gnc::CruiseConfig::k_alt)
      .def_readwrite("k_vz", &jihad::gnc::CruiseConfig::k_vz)
      .def_readwrite("k_alt_accel_mps2_per_m",
                     &jihad::gnc::CruiseConfig::k_alt_accel_mps2_per_m)
      .def_readwrite("k_vz_accel_mps2_per_mps",
                     &jihad::gnc::CruiseConfig::k_vz_accel_mps2_per_mps)
      .def_readwrite("k_gamma_accel", &jihad::gnc::CruiseConfig::k_gamma_accel)
      .def_readwrite("k_i", &jihad::gnc::CruiseConfig::k_i)
      .def_readwrite("k_lateral", &jihad::gnc::CruiseConfig::k_lateral)
      .def_readwrite("accel_cmd_max_mps2",
                     &jihad::gnc::CruiseConfig::accel_cmd_max_mps2)
      .def_readwrite("accept_radius_m",
                     &jihad::gnc::CruiseConfig::accept_radius_m)
      .def_readwrite("min_airspeed_mps",
                     &jihad::gnc::CruiseConfig::min_airspeed_mps)
      .def_readwrite("max_alpha_deg", &jihad::gnc::CruiseConfig::max_alpha_deg)
      .def_readwrite("gravity_magnitude",
                     &jihad::gnc::CruiseConfig::gravity_magnitude)
      .def_readwrite("terminal_phase_threshold",
                     &jihad::gnc::CruiseConfig::terminal_phase_threshold)
      .def_readwrite("launch_lat_rad",
                     &jihad::gnc::CruiseConfig::launch_lat_rad)
      .def_readwrite("launch_lon_rad",
                     &jihad::gnc::CruiseConfig::launch_lon_rad)
      .def_readwrite("launch_alt_m", &jihad::gnc::CruiseConfig::launch_alt_m);

  py::class_<jihad::gnc::CruiseGuidance, jihad::gnc::GuidanceLaw,
             std::shared_ptr<jihad::gnc::CruiseGuidance>>(mgnc,
                                                          "CruiseGuidance")
      .def(py::init<jihad::gnc::CruiseConfig>(),
           py::arg("cfg") = jihad::gnc::CruiseConfig{});

  // J-M130-FIX2 — BoostAltHoldGuidance (boost-phase climb / altitude-hold,
  // M130 _altitude_autopilot mirror).
  py::class_<jihad::gnc::BoostAltHoldConfig>(mgnc, "BoostAltHoldConfig")
      .def(py::init<>())
      .def_readwrite("hold_altitude_m",
                     &jihad::gnc::BoostAltHoldConfig::hold_altitude_m)
      .def_readwrite("kp_per_qbar_kgf",
                     &jihad::gnc::BoostAltHoldConfig::kp_per_qbar_kgf)
      .def_readwrite("ki", &jihad::gnc::BoostAltHoldConfig::ki)
      .def_readwrite("kd", &jihad::gnc::BoostAltHoldConfig::kd)
      .def_readwrite("err_norm_scale",
                     &jihad::gnc::BoostAltHoldConfig::err_norm_scale)
      .def_readwrite("integral_clamp",
                     &jihad::gnc::BoostAltHoldConfig::integral_clamp)
      .def_readwrite("p_term_clamp_rad",
                     &jihad::gnc::BoostAltHoldConfig::p_term_clamp_rad)
      .def_readwrite("d_term_clamp_rad",
                     &jihad::gnc::BoostAltHoldConfig::d_term_clamp_rad)
      .def_readwrite("cmd_limit_rad",
                     &jihad::gnc::BoostAltHoldConfig::cmd_limit_rad)
      .def_readwrite("k_rate_damp_rad_per_radps",
                     &jihad::gnc::BoostAltHoldConfig::k_rate_damp_rad_per_radps)
      .def_readwrite("rate_filter_beta",
                     &jihad::gnc::BoostAltHoldConfig::rate_filter_beta)
      .def_readwrite("alpha_trim_deg",
                     &jihad::gnc::BoostAltHoldConfig::alpha_trim_deg)
      .def_readwrite("k_lateral", &jihad::gnc::BoostAltHoldConfig::k_lateral)
      .def_readwrite("k_alt_accel_mps2_per_m",
                     &jihad::gnc::BoostAltHoldConfig::k_alt_accel_mps2_per_m)
      .def_readwrite("k_vz_accel_mps2_per_mps",
                     &jihad::gnc::BoostAltHoldConfig::k_vz_accel_mps2_per_mps)
      .def_readwrite("accel_cmd_max_mps2",
                     &jihad::gnc::BoostAltHoldConfig::accel_cmd_max_mps2)
      .def_readwrite("min_airspeed_mps",
                     &jihad::gnc::BoostAltHoldConfig::min_airspeed_mps)
      .def_readwrite("max_elevation_deg",
                     &jihad::gnc::BoostAltHoldConfig::max_elevation_deg)
      .def_readwrite("gravity_magnitude",
                     &jihad::gnc::BoostAltHoldConfig::gravity_magnitude)
      .def_readwrite("launch_lat_rad",
                     &jihad::gnc::BoostAltHoldConfig::launch_lat_rad)
      .def_readwrite("launch_lon_rad",
                     &jihad::gnc::BoostAltHoldConfig::launch_lon_rad)
      .def_readwrite("launch_alt_m",
                     &jihad::gnc::BoostAltHoldConfig::launch_alt_m)
      .def_readwrite("nav_alt_is_msl",
                     &jihad::gnc::BoostAltHoldConfig::nav_alt_is_msl)
      .def_readwrite("direct_fin_output",
                     &jihad::gnc::BoostAltHoldConfig::direct_fin_output);

  py::class_<jihad::gnc::BoostAltHoldGuidance, jihad::gnc::GuidanceLaw,
             std::shared_ptr<jihad::gnc::BoostAltHoldGuidance>>(
      mgnc, "BoostAltHoldGuidance")
      .def(py::init<jihad::gnc::BoostAltHoldConfig>(),
           py::arg("cfg") = jihad::gnc::BoostAltHoldConfig{});

  // J-M130-FIX3 — PnBiasedGuidance (biased PN + impact-angle, active from
  // t=0; the Bref loft mirror of m130_guidance.py::pn2).
  py::class_<jihad::gnc::PnBiasedConfig>(mgnc, "PnBiasedConfig")
      .def(py::init<>())
      .def_readwrite("N", &jihad::gnc::PnBiasedConfig::N)
      .def_readwrite("tau_bias_s", &jihad::gnc::PnBiasedConfig::tau_bias_s)
      .def_readwrite("impact_angle_deg",
                     &jihad::gnc::PnBiasedConfig::impact_angle_deg)
      .def_readwrite("accel_cmd_max_g",
                     &jihad::gnc::PnBiasedConfig::accel_cmd_max_g)
      .def_readwrite("accel_cmd_max_mps2",
                     &jihad::gnc::PnBiasedConfig::accel_cmd_max_mps2)
      .def_readwrite("accept_radius_m",
                     &jihad::gnc::PnBiasedConfig::accept_radius_m)
      .def_readwrite("k_att_rad_per_mps2",
                     &jihad::gnc::PnBiasedConfig::k_att_rad_per_mps2)
      .def_readwrite("att_bias_limit_rad",
                     &jihad::gnc::PnBiasedConfig::att_bias_limit_rad)
      .def_readwrite("alpha_trim_deg",
                     &jihad::gnc::PnBiasedConfig::alpha_trim_deg)
      .def_readwrite("max_elevation_deg",
                     &jihad::gnc::PnBiasedConfig::max_elevation_deg)
      .def_readwrite("min_range_floor_m",
                     &jihad::gnc::PnBiasedConfig::min_range_floor_m)
      .def_readwrite("min_airspeed_mps",
                     &jihad::gnc::PnBiasedConfig::min_airspeed_mps)
      .def_readwrite("k_lateral", &jihad::gnc::PnBiasedConfig::k_lateral)
      .def_readwrite("gravity_compensation",
                     &jihad::gnc::PnBiasedConfig::gravity_compensation)
      .def_readwrite("gravity_magnitude",
                     &jihad::gnc::PnBiasedConfig::gravity_magnitude)
      .def_readwrite("launch_lat_rad",
                     &jihad::gnc::PnBiasedConfig::launch_lat_rad)
      .def_readwrite("launch_lon_rad",
                     &jihad::gnc::PnBiasedConfig::launch_lon_rad)
      .def_readwrite("launch_alt_m", &jihad::gnc::PnBiasedConfig::launch_alt_m);

  py::class_<jihad::gnc::PnBiasedGuidance, jihad::gnc::GuidanceLaw,
             std::shared_ptr<jihad::gnc::PnBiasedGuidance>>(mgnc,
                                                            "PnBiasedGuidance")
      .def(py::init<jihad::gnc::PnBiasedConfig>(),
           py::arg("cfg") = jihad::gnc::PnBiasedConfig{})
      .def_property_readonly("bref", &jihad::gnc::PnBiasedGuidance::bref)
      .def_property_readonly("bias_integral",
                             &jihad::gnc::PnBiasedGuidance::bias_integral);

  py::class_<jihad::gnc::PNConfig>(mgnc, "PNConfig")
      .def(py::init<>())
      .def_readwrite("N", &jihad::gnc::PNConfig::N)
      .def_readwrite("accel_cmd_max", &jihad::gnc::PNConfig::accel_cmd_max)
      .def_readwrite("accept_radius_m", &jihad::gnc::PNConfig::accept_radius_m)
      .def_readwrite("use_apn", &jihad::gnc::PNConfig::use_apn)
      .def_readwrite("gravity_compensation",
                     &jihad::gnc::PNConfig::gravity_compensation)
      .def_readwrite("gimbal_angle_compensation",
                     &jihad::gnc::PNConfig::gimbal_angle_compensation)
      .def_readwrite("cos_phi_min", &jihad::gnc::PNConfig::cos_phi_min)
      .def_readwrite("gravity_magnitude",
                     &jihad::gnc::PNConfig::gravity_magnitude)
      .def_readwrite("launch_lat_rad", &jihad::gnc::PNConfig::launch_lat_rad)
      .def_readwrite("launch_lon_rad", &jihad::gnc::PNConfig::launch_lon_rad)
      .def_readwrite("launch_alt_m", &jihad::gnc::PNConfig::launch_alt_m)
      .def_readwrite("terminal_phase_threshold",
                     &jihad::gnc::PNConfig::terminal_phase_threshold)
      // J-R7.36.x — Zarchan §8 LOS-rate fading-memory cutoff (Hz).
      // 0.0 = filter disabled (legacy raw geometric ω_LOS); > 0.0
      // enables FirstOrderIir<Vector3> in cutoff-Hz mode. Bounded by
      // docs/system/PHYSICAL_ENVELOPE.yaml::los-rate-filter-cutoff-hz.
      .def_readwrite("los_rate_filter_cutoff_hz",
                     &jihad::gnc::PNConfig::los_rate_filter_cutoff_hz);

  py::class_<jihad::gnc::ProportionalNavigationGuidance,
             jihad::gnc::GuidanceLaw,
             std::shared_ptr<jihad::gnc::ProportionalNavigationGuidance>>(
      mgnc, "ProportionalNavigationGuidance")
      .def(py::init<jihad::gnc::PNConfig>(),
           py::arg("cfg") = jihad::gnc::PNConfig{})
      // Diagnostic — surfaces NaN-poisoning attempts to FDIR / structured
      // logger (Rule #12 + Rule #33).
      .def("los_rate_filter_rejected_count",
           &jihad::gnc::ProportionalNavigationGuidance::
               los_rate_filter_rejected_count);

  // R3.15 Type-2 follow-up — AugmentedPnGuidance: PN + target-accel
  // feedforward (forces ``cfg.use_apn = true``).
  // @req SR-GUI-APN-001 SR-GUI-APN-002
  py::class_<jihad::gnc::AugmentedPnGuidance,
             jihad::gnc::ProportionalNavigationGuidance,
             std::shared_ptr<jihad::gnc::AugmentedPnGuidance>>(
      mgnc, "AugmentedPnGuidance")
      .def(py::init<jihad::gnc::PNConfig>(),
           py::arg("cfg") = jihad::gnc::PNConfig{});

  // -------------------------------------------------------------------
  // OptimalPN guidance (R3.4.1 — Bryson 1969 / Ben-Asher 1998)
  // -------------------------------------------------------------------
  // @req SR-GUI-OPN-001..003
  py::class_<jihad::gnc::OptimalPnConfig>(mgnc, "OptimalPnConfig")
      .def(py::init<>())
      .def_readwrite("N_prime", &jihad::gnc::OptimalPnConfig::N_prime)
      .def_readwrite("accel_cmd_max",
                     &jihad::gnc::OptimalPnConfig::accel_cmd_max)
      .def_readwrite("accept_radius_m",
                     &jihad::gnc::OptimalPnConfig::accept_radius_m)
      .def_readwrite("use_apn", &jihad::gnc::OptimalPnConfig::use_apn)
      .def_readwrite("t_go_min", &jihad::gnc::OptimalPnConfig::t_go_min)
      .def_readwrite("v_c_min", &jihad::gnc::OptimalPnConfig::v_c_min)
      .def_readwrite("gravity_compensation",
                     &jihad::gnc::OptimalPnConfig::gravity_compensation)
      .def_readwrite("gravity_magnitude",
                     &jihad::gnc::OptimalPnConfig::gravity_magnitude)
      .def_readwrite("terminal_phase_threshold",
                     &jihad::gnc::OptimalPnConfig::terminal_phase_threshold);

  py::class_<jihad::gnc::OptimalPnGuidance, jihad::gnc::GuidanceLaw,
             std::shared_ptr<jihad::gnc::OptimalPnGuidance>>(
      mgnc, "OptimalPnGuidance")
      .def(py::init<jihad::gnc::OptimalPnConfig>(),
           py::arg("cfg") = jihad::gnc::OptimalPnConfig{},
           "Bryson-Ho optimal proportional navigation.")
      .def_property_readonly("config", &jihad::gnc::OptimalPnGuidance::config,
                             py::return_value_policy::reference_internal)
      .def_property_readonly("last_t_go",
                             &jihad::gnc::OptimalPnGuidance::last_t_go)
      .def_property_readonly("last_v_c",
                             &jihad::gnc::OptimalPnGuidance::last_v_c)
      .def_property_readonly(
          "last_zem",
          [](const jihad::gnc::OptimalPnGuidance &g) -> jihad::Vector3 {
            return g.last_zem();
          });

  py::class_<jihad::gnc::PhaseRange>(mgnc, "GuidancePhaseRange")
      .def(py::init([](int low, int high,
                       std::shared_ptr<jihad::gnc::GuidanceLaw> law) {
             return jihad::gnc::PhaseRange{low, high, std::move(law)};
           }),
           py::arg("low"), py::arg("high"), py::arg("law"));

  // -------------------------------------------------------------------
  // Rule #7 cleanup (2026-05-10) — bind GuidanceLaw subclasses whose
  // C++ implementations existed but were not exposed to Python.
  // Each binding is minimal: default-constructible config + GuidanceLaw
  // interface inheritance. Tuning fields can be added on demand.
  // -------------------------------------------------------------------

  py::class_<jihad::gnc::BangBangConfig>(mgnc, "BangBangConfig")
      .def(py::init<>())
      .def_readwrite("lambda_", &jihad::gnc::BangBangConfig::lambda)
      .def_readwrite("U_max", &jihad::gnc::BangBangConfig::U_max)
      .def_readwrite("epsilon", &jihad::gnc::BangBangConfig::epsilon)
      .def_readwrite("accept_radius_m",
                     &jihad::gnc::BangBangConfig::accept_radius_m)
      .def_readwrite("v_m_min", &jihad::gnc::BangBangConfig::v_m_min)
      .def_readwrite("terminal_phase_threshold",
                     &jihad::gnc::BangBangConfig::terminal_phase_threshold);

  py::class_<jihad::gnc::BangBangGuidance, jihad::gnc::GuidanceLaw,
             std::shared_ptr<jihad::gnc::BangBangGuidance>>(mgnc,
                                                            "BangBangGuidance")
      .def(py::init<jihad::gnc::BangBangConfig>(),
           py::arg("cfg") = jihad::gnc::BangBangConfig{});

  py::class_<jihad::gnc::ClosConfig>(mgnc, "ClosConfig")
      .def(py::init<>())
      .def_readwrite("Kp", &jihad::gnc::ClosConfig::Kp)
      .def_readwrite("Kd", &jihad::gnc::ClosConfig::Kd)
      // J-ACCELCAP-MIXMATRIX — universal lateral-accel cap (m/s²). Bound so
      // the operator's GuidanceParams.accel_cmd_max slider reaches the CLOS
      // saturation (clos_guidance.cpp:108). @req Rule #99
      .def_readwrite("accel_cmd_max", &jihad::gnc::ClosConfig::accel_cmd_max);

  py::class_<jihad::gnc::ClosGuidance, jihad::gnc::GuidanceLaw,
             std::shared_ptr<jihad::gnc::ClosGuidance>>(mgnc, "ClosGuidance")
      .def(py::init<jihad::gnc::ClosConfig>(),
           py::arg("cfg") = jihad::gnc::ClosConfig{});

  py::class_<jihad::gnc::IgcConfig>(mgnc, "IgcConfig")
      .def(py::init<>())
      .def_readwrite("N", &jihad::gnc::IgcConfig::N)
      .def_readwrite("angular_accel_max",
                     &jihad::gnc::IgcConfig::angular_accel_max)
      .def_readwrite("rate_loop_tau_s", &jihad::gnc::IgcConfig::rate_loop_tau_s)
      // J-ACCELCAP-MIXMATRIX — universal lateral-accel cap (m/s²). Bound so
      // the operator's GuidanceParams.accel_cmd_max slider reaches the IGC
      // saturation (igc_guidance.cpp:214). @req Rule #99
      .def_readwrite("accel_cmd_max", &jihad::gnc::IgcConfig::accel_cmd_max);

  py::class_<jihad::gnc::IgcGuidance, jihad::gnc::GuidanceLaw,
             std::shared_ptr<jihad::gnc::IgcGuidance>>(mgnc, "IgcGuidance")
      .def(py::init<jihad::gnc::IgcConfig>(),
           py::arg("cfg") = jihad::gnc::IgcConfig{});

  py::class_<jihad::gnc::ImpactAngleConfig>(mgnc, "ImpactAngleConfig")
      .def(py::init<>())
      .def_readwrite("N1", &jihad::gnc::ImpactAngleConfig::N1)
      .def_readwrite("N2", &jihad::gnc::ImpactAngleConfig::N2)
      .def_readwrite("gamma_desired_rad",
                     &jihad::gnc::ImpactAngleConfig::gamma_desired_rad)
      // J-ACCELCAP-MIXMATRIX — universal lateral-accel cap (m/s²). Bound so
      // the operator's GuidanceParams.accel_cmd_max slider reaches the
      // impact-angle saturation (impact_angle_guidance.cpp:162). @req Rule #99
      .def_readwrite("accel_cmd_max",
                     &jihad::gnc::ImpactAngleConfig::accel_cmd_max);

  py::class_<jihad::gnc::ImpactAngleGuidance, jihad::gnc::GuidanceLaw,
             std::shared_ptr<jihad::gnc::ImpactAngleGuidance>>(
      mgnc, "ImpactAngleGuidance")
      .def(py::init<jihad::gnc::ImpactAngleConfig>(),
           py::arg("cfg") = jihad::gnc::ImpactAngleConfig{});

  py::class_<jihad::gnc::PurePursuitConfig>(mgnc, "PurePursuitConfig")
      .def(py::init<>())
      .def_readwrite("K", &jihad::gnc::PurePursuitConfig::K)
      .def_readwrite("accel_cmd_max",
                     &jihad::gnc::PurePursuitConfig::accel_cmd_max)
      .def_readwrite("accept_radius_m",
                     &jihad::gnc::PurePursuitConfig::accept_radius_m)
      // Differentiates lead-collision (predict intercept point) from plain
      // pure-pursuit (chase current position) — without this binding the
      // factory could not build the lead-collision mode (it built an identical
      // pure-pursuit). @req Rule #16
      .def_readwrite("lead_collision",
                     &jihad::gnc::PurePursuitConfig::lead_collision)
      .def_readwrite("lead_iterations",
                     &jihad::gnc::PurePursuitConfig::lead_iterations);

  py::class_<jihad::gnc::PurePursuitGuidance, jihad::gnc::GuidanceLaw,
             std::shared_ptr<jihad::gnc::PurePursuitGuidance>>(
      mgnc, "PurePursuitGuidance")
      .def(py::init<jihad::gnc::PurePursuitConfig>(),
           py::arg("cfg") = jihad::gnc::PurePursuitConfig{});

  py::class_<jihad::gnc::SlidingModeGuidanceConfig>(mgnc,
                                                    "SlidingModeGuidanceConfig")
      .def(py::init<>())
      .def_readwrite("K", &jihad::gnc::SlidingModeGuidanceConfig::K)
      .def_readwrite("Phi", &jihad::gnc::SlidingModeGuidanceConfig::Phi)
      // J-ACCELCAP-MIXMATRIX — universal lateral-accel cap (m/s²). Bound so
      // the operator's GuidanceParams.accel_cmd_max slider reaches the SMC
      // saturation (sliding_mode_guidance.cpp:125). @req Rule #99
      .def_readwrite("accel_cmd_max",
                     &jihad::gnc::SlidingModeGuidanceConfig::accel_cmd_max);

  py::class_<jihad::gnc::SlidingModeGuidance, jihad::gnc::GuidanceLaw,
             std::shared_ptr<jihad::gnc::SlidingModeGuidance>>(
      mgnc, "SlidingModeGuidance")
      .def(py::init<jihad::gnc::SlidingModeGuidanceConfig>(),
           py::arg("cfg") = jihad::gnc::SlidingModeGuidanceConfig{});

  py::class_<jihad::gnc::PhaseDrivenGuidance, jihad::gnc::GuidanceLaw,
             std::shared_ptr<jihad::gnc::PhaseDrivenGuidance>>(
      mgnc, "PhaseDrivenGuidance")
      .def(py::init<std::vector<jihad::gnc::PhaseRange>,
                    std::shared_ptr<jihad::gnc::GuidanceLaw>,
                    std::optional<double>>(),
           py::arg("schedule"), py::arg("fallback") = nullptr,
           py::arg("transition_rate_limit") = py::none());

  // GuidanceProgramGuidance — user-authored guard-driven sequencer (the
  // "flight program"). The guard enum is the SSOT C++ source mirrored to
  // Python by the enum codegen (Rule #52); these bindings let the run
  // pipeline build the runtime object from the RunRequest `guidance_program`.
  py::enum_<jihad::gnc::GuidanceGuard>(mgnc, "GuidanceGuard")
      .value("Immediate", jihad::gnc::GuidanceGuard::Immediate)
      .value("TimeSinceStart", jihad::gnc::GuidanceGuard::TimeSinceStart)
      .value("TimeSinceIgnition", jihad::gnc::GuidanceGuard::TimeSinceIgnition)
      .value("AltitudeAbove", jihad::gnc::GuidanceGuard::AltitudeAbove)
      .value("AltitudeBelow", jihad::gnc::GuidanceGuard::AltitudeBelow)
      .value("VelocityAbove", jihad::gnc::GuidanceGuard::VelocityAbove)
      .value("VelocityBelow", jihad::gnc::GuidanceGuard::VelocityBelow)
      .value("Burnout", jihad::gnc::GuidanceGuard::Burnout)
      .value("FlightPhaseReached",
             jihad::gnc::GuidanceGuard::FlightPhaseReached)
      .value("Manual", jihad::gnc::GuidanceGuard::Manual)
      .value("RangeToGoBelow", jihad::gnc::GuidanceGuard::RangeToGoBelow);

  py::enum_<jihad::gnc::GuidanceReferenceEpoch>(mgnc, "GuidanceReferenceEpoch")
      .value("LawDefault", jihad::gnc::GuidanceReferenceEpoch::LawDefault)
      .value("MissionStart", jihad::gnc::GuidanceReferenceEpoch::MissionStart)
      .value("Launch", jihad::gnc::GuidanceReferenceEpoch::Launch)
      .value("SegmentEntry", jihad::gnc::GuidanceReferenceEpoch::SegmentEntry);
  py::enum_<jihad::gnc::GuidancePreactivationPolicy>(
      mgnc, "GuidancePreactivationPolicy")
      .value("LawDefault", jihad::gnc::GuidancePreactivationPolicy::LawDefault)
      .value("None_", jihad::gnc::GuidancePreactivationPolicy::None)
      .value("InitializeOnly",
             jihad::gnc::GuidancePreactivationPolicy::InitializeOnly)
      .value("FullStateEvolution",
             jihad::gnc::GuidancePreactivationPolicy::FullStateEvolution);
  py::enum_<jihad::gnc::GuidanceResetPolicy>(mgnc, "GuidanceResetPolicy")
      .value("LawDefault", jihad::gnc::GuidanceResetPolicy::LawDefault)
      .value("MissionStart", jihad::gnc::GuidanceResetPolicy::MissionStart)
      .value("SegmentEntry", jihad::gnc::GuidanceResetPolicy::SegmentEntry);
  py::enum_<jihad::gnc::GuidanceHandoffKind>(mgnc, "GuidanceHandoffKind")
      .value("Immediate", jihad::gnc::GuidanceHandoffKind::Immediate)
      .value("Crossfade", jihad::gnc::GuidanceHandoffKind::Crossfade);
  py::enum_<jihad::gnc::GuidanceOutputDomain>(mgnc, "GuidanceOutputDomain")
      .value("Dynamic", jihad::gnc::GuidanceOutputDomain::Dynamic)
      .value("AccelerationNed",
             jihad::gnc::GuidanceOutputDomain::AccelerationNed)
      .value("AttitudeQuaternion",
             jihad::gnc::GuidanceOutputDomain::AttitudeQuaternion)
      .value("BodyRate", jihad::gnc::GuidanceOutputDomain::BodyRate)
      .value("AngularAccelerationBody",
             jihad::gnc::GuidanceOutputDomain::AngularAccelerationBody)
      .value("DirectFin", jihad::gnc::GuidanceOutputDomain::DirectFin)
      .value("AltitudeSetpoint",
             jihad::gnc::GuidanceOutputDomain::AltitudeSetpoint)
      .value("Thrust", jihad::gnc::GuidanceOutputDomain::Thrust);
  py::enum_<jihad::gnc::GuidanceOutputComposition>(mgnc,
                                                   "GuidanceOutputComposition")
      .value("None_", jihad::gnc::GuidanceOutputComposition::None)
      .value("Single", jihad::gnc::GuidanceOutputComposition::Single)
      .value("Alternatives",
             jihad::gnc::GuidanceOutputComposition::Alternatives)
      .value("Compound", jihad::gnc::GuidanceOutputComposition::Compound);
  py::enum_<jihad::gnc::GuidanceReferenceRole>(mgnc, "GuidanceReferenceRole")
      .value("None_", jihad::gnc::GuidanceReferenceRole::None)
      .value("SetpointProfile",
             jihad::gnc::GuidanceReferenceRole::SetpointProfile)
      .value("PrescribedGeometricPath",
             jihad::gnc::GuidanceReferenceRole::PrescribedGeometricPath)
      .value("PrescribedStateTrajectory",
             jihad::gnc::GuidanceReferenceRole::PrescribedStateTrajectory)
      .value("TerminalConstraintSet",
             jihad::gnc::GuidanceReferenceRole::TerminalConstraintSet)
      .value("StabilizationObjective",
             jihad::gnc::GuidanceReferenceRole::StabilizationObjective);

  py::class_<jihad::gnc::GuidanceProgramGuidance, jihad::gnc::GuidanceLaw,
             std::shared_ptr<jihad::gnc::GuidanceProgramGuidance>>(
      mgnc, "GuidanceProgramGuidance")
      .def(py::init<std::optional<double>>(),
           py::arg("transition_rate_limit") = py::none())
      .def("add_segment", &jihad::gnc::GuidanceProgramGuidance::add_segment,
           py::arg("guard"), py::arg("guard_value"), py::arg("law"),
           "Append a segment {exit-guard, threshold, law}. Returns False if "
           "the program is already at kMaxGuidanceSegments.")
      .def("add_segment_with_contract",
           &jihad::gnc::GuidanceProgramGuidance::add_segment_with_contract,
           py::arg("guard"), py::arg("guard_value"), py::arg("reference_epoch"),
           py::arg("preactivation_policy"), py::arg("reset_policy"),
           py::arg("guard_dwell_s"), py::arg("handoff_kind"),
           py::arg("handoff_duration_s"), py::arg("handoff_slew_rate_mps3"),
           py::arg("law"),
           "Append a segment with its complete execution, guard and handoff "
           "contract. Returns False on contract mismatch or invalid bounds.")
      .def_property_readonly("size", &jihad::gnc::GuidanceProgramGuidance::size)
      .def_property_readonly(
          "active_index", &jihad::gnc::GuidanceProgramGuidance::active_index);

  // ----- Control / Autopilot -----
  py::class_<jihad::gnc::AutopilotBackend,
             std::shared_ptr<jihad::gnc::AutopilotBackend>>(mgnc,
                                                            "AutopilotBackend")
      .def("compute", &jihad::gnc::AutopilotBackend::compute, py::arg("nav"),
           py::arg("cmd"), py::arg("flight_phase"))
      .def("reset", &jihad::gnc::AutopilotBackend::reset)
      .def_property_readonly("name", &jihad::gnc::AutopilotBackend::name);

  py::class_<jihad::gnc::PassthroughAutopilot, jihad::gnc::AutopilotBackend,
             std::shared_ptr<jihad::gnc::PassthroughAutopilot>>(
      mgnc, "PassthroughAutopilot")
      .def(py::init<>());

  py::class_<jihad::gnc::PIDCascadeParams>(mgnc, "PIDCascadeParams")
      .def(py::init<>())
      .def_readwrite("use_accel_outer",
                     &jihad::gnc::PIDCascadeParams::use_accel_outer)
      .def_readwrite("K_att_pitch", &jihad::gnc::PIDCascadeParams::K_att_pitch)
      .def_readwrite("K_att_yaw", &jihad::gnc::PIDCascadeParams::K_att_yaw)
      .def_readwrite("K_att_roll", &jihad::gnc::PIDCascadeParams::K_att_roll)
      .def_readwrite("omega_cmd_max",
                     &jihad::gnc::PIDCascadeParams::omega_cmd_max)
      .def_readwrite("Kp_rate_pitch",
                     &jihad::gnc::PIDCascadeParams::Kp_rate_pitch)
      .def_readwrite("Ki_rate_pitch",
                     &jihad::gnc::PIDCascadeParams::Ki_rate_pitch)
      .def_readwrite("Kd_rate_pitch",
                     &jihad::gnc::PIDCascadeParams::Kd_rate_pitch)
      .def_readwrite("Kp_rate_yaw", &jihad::gnc::PIDCascadeParams::Kp_rate_yaw)
      .def_readwrite("Ki_rate_yaw", &jihad::gnc::PIDCascadeParams::Ki_rate_yaw)
      .def_readwrite("Kd_rate_yaw", &jihad::gnc::PIDCascadeParams::Kd_rate_yaw)
      .def_readwrite("Kp_rate_roll",
                     &jihad::gnc::PIDCascadeParams::Kp_rate_roll)
      .def_readwrite("Ki_rate_roll",
                     &jihad::gnc::PIDCascadeParams::Ki_rate_roll)
      .def_readwrite("Kd_rate_roll",
                     &jihad::gnc::PIDCascadeParams::Kd_rate_roll)
      // J-UI-REACH-PH2.2 (2026-06-03) — switched moment_max +
      // integrator_clamp + the new Kaw_back_calc binding from
      // ``def_readwrite`` to ``def_property`` with ``Eigen::Ref<const>``
      // + explicit ``Vector3(v)`` copy. Same root-cause as the PH2.1
      // fix on ``att_integrator_clamp`` / ``Kaw_att_back_calc``:
      // pybind11 handed the unaligned numpy buffer directly to Eigen's
      // aligned Vector3& ⇒ segfault on the first write. Latent crash —
      // ``moment_max`` was set scalar-style via ``= [r, p, y]`` lists
      // in ``controls_design.py`` and ``controls_preview.py`` and
      // apparently never tripped (the Python lists carried small
      // type-promotion overhead that avoided the SIMD path), but the
      // operator wire on Page 3.4 (PH2.2) routes a numpy array and
      // crashed every PID run with a moment override.
      .def_property(
          "moment_max",
          [](const jihad::gnc::PIDCascadeParams &p) -> jihad::Vector3 {
            return p.moment_max;
          },
          [](jihad::gnc::PIDCascadeParams &p,
             const Eigen::Ref<const jihad::Vector3> &v) {
            p.moment_max = jihad::Vector3(v);
          })
      .def_readwrite("omega_lpf_alpha",
                     &jihad::gnc::PIDCascadeParams::omega_lpf_alpha)
      .def_readwrite("omega_lpf_cutoff_hz",
                     &jihad::gnc::PIDCascadeParams::omega_lpf_cutoff_hz)
      .def_property(
          "integrator_clamp",
          [](const jihad::gnc::PIDCascadeParams &p) -> jihad::Vector3 {
            return p.integrator_clamp;
          },
          [](jihad::gnc::PIDCascadeParams &p,
             const Eigen::Ref<const jihad::Vector3> &v) {
            p.integrator_clamp = jihad::Vector3(v);
          })
      // J-UI-REACH-PH2.2 (2026-06-03) — NEW binding. The rate-loop
      // back-calculation anti-windup gain was a complete pybind orphan
      // (Rule #46-style F46 — C++ field existed at line 146 of
      // control.hpp but no Python access). Adding it now as an expert
      // field (mirrors ``Kaw_att_back_calc`` from PH2.1).
      .def_property(
          "Kaw_back_calc",
          [](const jihad::gnc::PIDCascadeParams &p) -> jihad::Vector3 {
            return p.Kaw_back_calc;
          },
          [](jihad::gnc::PIDCascadeParams &p,
             const Eigen::Ref<const jihad::Vector3> &v) {
            p.Kaw_back_calc = jihad::Vector3(v);
          })
      // J-R7.10.2-INTEGRAL-ARCH-UNIFIED — outer-loop attitude integral.
      // Defaults are 0 / unit clamp so wizard payloads that don't supply
      // these fields keep the bit-exact legacy P-only outer behaviour.
      .def_readwrite("K_att_i_pitch",
                     &jihad::gnc::PIDCascadeParams::K_att_i_pitch)
      .def_readwrite("K_att_i_yaw", &jihad::gnc::PIDCascadeParams::K_att_i_yaw)
      .def_readwrite("K_att_i_roll",
                     &jihad::gnc::PIDCascadeParams::K_att_i_roll)
      .def_readwrite("att_integrator_leak_hz",
                     &jihad::gnc::PIDCascadeParams::att_integrator_leak_hz)
      // J-UI-REACH-PH2.1 (2026-06-03) — switched the setter from
      // ``const Vector3&`` to ``Eigen::Ref<const Vector3>`` and added
      // the explicit ``jihad::Vector3(v)`` copy, matching the working
      // pattern on ``LqrControllerParams::moment_max`` above. Without
      // this, pybind11 hands the unaligned numpy buffer directly to
      // Eigen's aligned ``Vector3&`` ⇒ segfault on the first write
      // (latent bug — the previous Pydantic path never assigned these
      // fields, but PH2.1 surfaces 3 anti-windup clamps + back-calc
      // gains via the operator API).
      .def_property(
          "att_integrator_clamp",
          [](const jihad::gnc::PIDCascadeParams &p) -> jihad::Vector3 {
            return p.att_integrator_clamp;
          },
          [](jihad::gnc::PIDCascadeParams &p,
             const Eigen::Ref<const jihad::Vector3> &v) {
            p.att_integrator_clamp = jihad::Vector3(v);
          })
      .def_property(
          "Kaw_att_back_calc",
          [](const jihad::gnc::PIDCascadeParams &p) -> jihad::Vector3 {
            return p.Kaw_att_back_calc;
          },
          [](jihad::gnc::PIDCascadeParams &p,
             const Eigen::Ref<const jihad::Vector3> &v) {
            p.Kaw_att_back_calc = jihad::Vector3(v);
          })
      // J-ALPHA-AUTH (2026-07-03) — alpha-hold authority knobs (trim
      // feedforward + q̄-scaled integral/moment clamps). Scalars →
      // def_readwrite is safe (no Eigen alignment hazard).
      .def_readwrite("alpha_trim_ff_gain",
                     &jihad::gnc::PIDCascadeParams::alpha_trim_ff_gain)
      .def_readwrite("cm_alpha_per_rad",
                     &jihad::gnc::PIDCascadeParams::cm_alpha_per_rad)
      .def_readwrite("cn_beta_per_rad",
                     &jihad::gnc::PIDCascadeParams::cn_beta_per_rad)
      .def_readwrite("ref_area_m2", &jihad::gnc::PIDCascadeParams::ref_area_m2)
      .def_readwrite("ref_length_m",
                     &jihad::gnc::PIDCascadeParams::ref_length_m)
      .def_readwrite("alpha_ff_limit_rad",
                     &jihad::gnc::PIDCascadeParams::alpha_ff_limit_rad)
      .def_readwrite(
          "integral_authority_qbar_coeff",
          &jihad::gnc::PIDCascadeParams::integral_authority_qbar_coeff)
      .def_readwrite("moment_max_qbar_coeff",
                     &jihad::gnc::PIDCascadeParams::moment_max_qbar_coeff)
      // J-CTRL-ALT-HOLD (2026-07-10) — control-layer altitude-hold PID
      // (moved out of BoostAltHoldGuidance, Rule #102/#104). All gain
      // defaults are 0/off so a catalog that does not set them keeps the
      // bit-identical legacy autopilot (Rule #20). Scalars/bool →
      // def_readwrite is safe (no Eigen alignment hazard).
      .def_readwrite("alt_hold_kp_per_qbar",
                     &jihad::gnc::PIDCascadeParams::alt_hold_kp_per_qbar)
      .def_readwrite("alt_hold_ki", &jihad::gnc::PIDCascadeParams::alt_hold_ki)
      .def_readwrite("alt_hold_kd", &jihad::gnc::PIDCascadeParams::alt_hold_kd)
      .def_readwrite("alt_hold_err_norm_scale",
                     &jihad::gnc::PIDCascadeParams::alt_hold_err_norm_scale)
      .def_readwrite("alt_hold_integral_clamp",
                     &jihad::gnc::PIDCascadeParams::alt_hold_integral_clamp)
      .def_readwrite("alt_hold_p_term_clamp_rad",
                     &jihad::gnc::PIDCascadeParams::alt_hold_p_term_clamp_rad)
      .def_readwrite("alt_hold_d_term_clamp_rad",
                     &jihad::gnc::PIDCascadeParams::alt_hold_d_term_clamp_rad)
      .def_readwrite("alt_hold_k_rate_damp",
                     &jihad::gnc::PIDCascadeParams::alt_hold_k_rate_damp)
      .def_readwrite("alt_hold_rate_filter_beta",
                     &jihad::gnc::PIDCascadeParams::alt_hold_rate_filter_beta)
      .def_readwrite("alt_hold_cmd_limit_rad",
                     &jihad::gnc::PIDCascadeParams::alt_hold_cmd_limit_rad)
      .def_readwrite("alt_hold_direct_fin_output",
                     &jihad::gnc::PIDCascadeParams::alt_hold_direct_fin_output);

  py::class_<jihad::gnc::PIDCascadeAutopilot, jihad::gnc::AutopilotBackend,
             std::shared_ptr<jihad::gnc::PIDCascadeAutopilot>>(
      mgnc, "PIDCascadeAutopilot")
      .def(py::init<jihad::gnc::PIDCascadeParams>(),
           py::arg("params") = jihad::gnc::PIDCascadeParams{})
      // J-R-CTRL-1-WIRE-pid-cascade-pybind (2026-06-03) — install/replace a
      // 2-D (Mach × altitude) PID-cascade gain schedule for runtime bilinear
      // interpolation (12 scalars per anchor — 9 PID rate gains + 3 outer
      // attitude P gains). Pass a default-constructed
      // `PidCascadeScheduler2D()` to DISABLE scheduling and revert to the
      // static `p_` path (Rule #24 disable idiom). The schedule is held by
      // value (the controller takes ownership), so a subsequent edit to the
      // Python `scheduler` object cannot mutate the controller's copy.
      // Pair with `scheduling_active` to verify the install landed.
      // @req SR-CTL-PID-SCHED2D-001 Rule #46 (gain scheduling discipline)
      .def(
          "set_schedule",
          [](jihad::gnc::PIDCascadeAutopilot &c,
             jihad::gnc::PidCascadeScheduler2D schedule) {
            c.set_schedule(std::move(schedule));
          },
          py::arg("schedule"),
          "J-R-CTRL-1-WIRE-pid-cascade-pybind — install a Mach × altitude\n"
          "PID-cascade gain schedule (12 scalars per anchor). Pass an empty\n"
          "`PidCascadeScheduler2D()` to revert to the static `p_` path\n"
          "bit-exact (Rule #20 + Rule #24 disable idiom). The schedule is\n"
          "consumed by every subsequent `compute()` call.")
      .def_property_readonly(
          "scheduling_active",
          &jihad::gnc::PIDCascadeAutopilot::scheduling_active,
          "True iff a non-empty PidCascadeScheduler2D is installed (anchor\n"
          "count > 0). False after construction or after\n"
          "`set_schedule(PidCascadeScheduler2D{})`.");

  // Acceleration→attitude adapter: wraps an attitude-regulator controller
  // (LQR/SMC/H∞/MPC) so it consumes PN/APN's accel command via the same
  // quat_from_body_x conversion PIDCascade uses (Rule #16/#18/#23).
  py::class_<jihad::gnc::AccelToAttitudeAutopilot, jihad::gnc::AutopilotBackend,
             std::shared_ptr<jihad::gnc::AccelToAttitudeAutopilot>>(
      mgnc, "AccelToAttitudeAutopilot")
      .def(py::init<std::shared_ptr<jihad::gnc::AutopilotBackend>>(),
           py::arg("inner"))
      // J-GS.1.6 — expose the wrapped controller so test fixtures (and
      // factory-side helpers that need to install a gain schedule AFTER
      // construction) can reach through the accel→attitude adapter.
      // The shared_ptr alias keeps Python's reference count consistent
      // with the C++ owner (the wrap holds the same shared_ptr).
      .def_property_readonly(
          "inner_backend", &jihad::gnc::AccelToAttitudeAutopilot::inner_backend,
          "The wrapped AutopilotBackend (LQR / H∞ / SMC / linear-MPC).\n"
          "Exposed so the runtime gain-schedule installer can reach\n"
          "through the accel→attitude adapter.");

  py::class_<jihad::gnc::AutopilotPhaseRange>(mgnc, "AutopilotPhaseRange")
      .def(py::init([](int low, int high,
                       std::shared_ptr<jihad::gnc::AutopilotBackend> ap) {
             return jihad::gnc::AutopilotPhaseRange{low, high, std::move(ap)};
           }),
           py::arg("low"), py::arg("high"), py::arg("backend"));

  py::class_<jihad::gnc::PhaseDrivenAutopilot, jihad::gnc::AutopilotBackend,
             std::shared_ptr<jihad::gnc::PhaseDrivenAutopilot>>(
      mgnc, "PhaseDrivenAutopilot")
      .def(py::init<std::vector<jihad::gnc::AutopilotPhaseRange>,
                    std::shared_ptr<jihad::gnc::AutopilotBackend>,
                    std::optional<double>>(),
           py::arg("schedule"), py::arg("fallback"),
           py::arg("transition_rate_limit") = py::none());

  // -------------------------------------------------------------------
  // LQR autopilot (R3.3.1)
  // -------------------------------------------------------------------
  // @req SR-CTL-LQR-004, SR-CTL-LQR-005
  py::register_exception<jihad::gnc::LqrConfigError>(mgnc, "LqrConfigError",
                                                     PyExc_ValueError);

  py::class_<jihad::gnc::LqrControllerParams>(mgnc, "LqrControllerParams")
      .def(py::init<>())
      // Eigen matrices use def_property to dodge the alignment foot-gun
      // we hit in Phase 8 (see memory: pybind11 + Eigen alignment).
      .def_property(
          "A",
          [](const jihad::gnc::LqrControllerParams &p) -> Eigen::MatrixXd {
            return p.A;
          },
          [](jihad::gnc::LqrControllerParams &p,
             const Eigen::Ref<const Eigen::MatrixXd> &v) { p.A = v; })
      .def_property(
          "B",
          [](const jihad::gnc::LqrControllerParams &p) -> Eigen::MatrixXd {
            return p.B;
          },
          [](jihad::gnc::LqrControllerParams &p,
             const Eigen::Ref<const Eigen::MatrixXd> &v) { p.B = v; })
      .def_property(
          "Q",
          [](const jihad::gnc::LqrControllerParams &p) -> Eigen::MatrixXd {
            return p.Q;
          },
          [](jihad::gnc::LqrControllerParams &p,
             const Eigen::Ref<const Eigen::MatrixXd> &v) { p.Q = v; })
      .def_property(
          "R",
          [](const jihad::gnc::LqrControllerParams &p) -> Eigen::MatrixXd {
            return p.R;
          },
          [](jihad::gnc::LqrControllerParams &p,
             const Eigen::Ref<const Eigen::MatrixXd> &v) { p.R = v; })
      .def_property(
          "moment_max",
          [](const jihad::gnc::LqrControllerParams &p) -> jihad::Vector3 {
            return p.moment_max;
          },
          [](jihad::gnc::LqrControllerParams &p,
             const Eigen::Ref<const jihad::Vector3> &v) {
            p.moment_max = jihad::Vector3(v);
          })
      .def_readwrite("dare_opts", &jihad::gnc::LqrControllerParams::dare_opts)
      .def_static("make_default",
                  &jihad::gnc::LqrControllerParams::make_default,
                  py::arg("dt") = 0.01,
                  "Build a default 6-state attitude+rate model for "
                  "the given control period (seconds).");

  // R7.3.3a — noexcept status enum returned by `load_from_table` and
  // (eventually, R7.3.3b/c) every other LQR validator. Exposed to
  // Python so the offline-runner parity tests can verify each
  // rejection branch without monkey-patching the exception path.
  // @req SR-CTL-LQR-LOADER-001
  py::enum_<jihad::gnc::LqrError>(mgnc, "LqrError")
      .value("Ok", jihad::gnc::LqrError::Ok)
      .value("NullOutput", jihad::gnc::LqrError::NullOutput)
      .value("NullTableHeader", jihad::gnc::LqrError::NullTableHeader)
      .value("NullTableAnchors", jihad::gnc::LqrError::NullTableAnchors)
      .value("TableEmpty", jihad::gnc::LqrError::TableEmpty)
      .value("AnchorIndexOutOfRange",
             jihad::gnc::LqrError::AnchorIndexOutOfRange)
      .value("BadStateDim", jihad::gnc::LqrError::BadStateDim)
      .value("BadInputDim", jihad::gnc::LqrError::BadInputDim)
      .value("BadKShape", jihad::gnc::LqrError::BadKShape)
      .value("BadPShape", jihad::gnc::LqrError::BadPShape)
      .value("NonFiniteAnchor", jihad::gnc::LqrError::NonFiniteAnchor)
      .value("SolverDidNotConverge", jihad::gnc::LqrError::SolverDidNotConverge)
      .value("NonStabilisable", jihad::gnc::LqrError::NonStabilisable)
      .value("DegenerateQuaternion", jihad::gnc::LqrError::DegenerateQuaternion)
      // R7.3.3b — values added for try_from_params / try_from_points.
      .value("BadParamShape", jihad::gnc::LqrError::BadParamShape)
      .value("NonFiniteQueryMach", jihad::gnc::LqrError::NonFiniteQueryMach)
      .value("DuplicateMach", jihad::gnc::LqrError::DuplicateMach)
      .value("ScheduleEmpty", jihad::gnc::LqrError::ScheduleEmpty)
      .value("PNotSymmetric", jihad::gnc::LqrError::PNotSymmetric)
      .value("PNotPositiveSemidefinite",
             jihad::gnc::LqrError::PNotPositiveSemidefinite)
      .value("GainTableGridMismatch",
             jihad::gnc::LqrError::GainTableGridMismatch)
      .value("ArtifactIdentityMismatch",
             jihad::gnc::LqrError::ArtifactIdentityMismatch)
      .value("BadMomentLimit", jihad::gnc::LqrError::BadMomentLimit)
      .value("BadArtifactModel", jihad::gnc::LqrError::BadArtifactModel);

  mgnc.def("lqr_error_name", &jihad::gnc::lqr_error_name, py::arg("e"),
           "Diagnostic string for an LqrError value.");

  py::class_<jihad::gnc::LqrController, jihad::gnc::AutopilotBackend,
             std::shared_ptr<jihad::gnc::LqrController>>(mgnc, "LqrController")
      .def(py::init<jihad::gnc::LqrControllerParams>(), py::arg("params"),
           "Construct an LqrController. Calls solve_dare() once at\n"
           "construction; raises LqrConfigError on bad shapes and\n"
           "DareConvergenceError if the (A,B) pair is not stabilisable.")
      .def(py::init<>(),
           "Default-construct an LqrController (R7.3.3a). Returns an\n"
           "empty controller ready for `load_from_table`; calling\n"
           "compute() before a successful load yields zeros.")
      .def_property_readonly(
          "gain",
          [](const jihad::gnc::LqrController &c) -> Eigen::MatrixXd {
            return c.gain();
          })
      .def_property_readonly(
          "cost_to_go",
          [](const jihad::gnc::LqrController &c) -> Eigen::MatrixXd {
            return c.cost_to_go();
          })
      .def_property_readonly("dare_iterations",
                             &jihad::gnc::LqrController::dare_iterations)
      .def_property_readonly("params", &jihad::gnc::LqrController::params,
                             py::return_value_policy::reference_internal)
      .def("recompute_gain", &jihad::gnc::LqrController::recompute_gain)
      // J-GS.1.6 — install / replace a 2-D (Mach × altitude) gain schedule
      // for runtime bilinear interpolation. Pass a default-constructed
      // `LqrScheduler2D()` to DISABLE scheduling and revert to the static
      // `K_` path (see lqr_controller.hpp:186-205). The schedule is held
      // by value (the controller takes ownership), so a subsequent edit to
      // the Python `scheduler` object cannot mutate the controller's copy.
      // Pair with `scheduling_active` to verify the install landed.
      // @req SR-CTL-LQR-GAIN-TABLE-001 Rule #46 (gain scheduling discipline)
      .def(
          "set_schedule",
          [](jihad::gnc::LqrController &c,
             jihad::gnc::LqrScheduler2D schedule) {
            c.set_schedule(std::move(schedule));
          },
          py::arg("schedule"),
          "Install a 2-D (Mach × altitude) gain schedule. Pass a default-\n"
          "constructed `LqrScheduler2D()` to revert to the static K_ path.")
      .def_property_readonly(
          "scheduling_active", &jihad::gnc::LqrController::scheduling_active,
          "True iff a non-empty schedule is currently installed.")
      // J-GS.1.6 — wire `set_schedule(LqrScheduler2D)` so the Python
      // factory can install a Mach × altitude gain schedule built from
      // the per-rocket `gain_table.json` sidecar (J-GS.1.5 designer
      // output). Before this exposure, `gnc_factories.build_autopilot_
      // backend("lqr")` constructed a fixed-K LqrController and ignored
      // the rocket's catalog schedule entirely — the editor on Page 34b
      // produced a `gain_table.json` no run pipeline consumed (Rule #46
      // F46 fault class: hardcoded scalar gain in hot path). The C++
      // header API has been in place since J-R3.3.1 (see
      // `lqr_controller.hpp:226 set_schedule(LqrScheduler2D) noexcept`);
      // this binding just lifts it into Python.
      //
      // Returns None (matches the C++ void return). Pass a default-
      // constructed `LqrScheduler2D()` to *disable* an installed
      // schedule and revert to the static `K_` path (Rule #24 backward-
      // compatible disable — the only way to clear a previously-
      // installed schedule, per the header's contract).
      //
      // @req SR-CTL-LQR-SCHEDULE-WIRE-001 Rule #16 Rule #46
      .def("set_schedule", &jihad::gnc::LqrController::set_schedule,
           py::arg("schedule"),
           "J-GS.1.6 — install a Mach × altitude LQR schedule built\n"
           "from the rocket's `gain_table.json` (J-GS.1.5). Pass an\n"
           "empty `LqrScheduler2D()` to disable scheduling (Rule #24\n"
           "backward-compatible disable). The schedule is consumed by\n"
           "every subsequent `compute()` call — the controller picks\n"
           "the K matrix bracketed by the live (Mach, altitude) point\n"
           "and bilinearly interpolates so the gain tracks the flight\n"
           "condition instead of holding the design-point K_.")
      .def_property_readonly(
          "scheduling_active", &jihad::gnc::LqrController::scheduling_active,
          "True iff a non-empty schedule is currently installed (both\n"
          "axes non-empty + matching K count). False after construction,\n"
          "after `set_schedule(LqrScheduler2D{})`, or after `set_schedule`\n"
          "with an empty axis (Rule #38 honest unavailable).")
      // R7.3.3a — noexcept factory: load (K, P) from a packed gain
      // table. The C++ signature takes a raw `LqrController*` to
      // populate in place; we adapt that to a Python-friendly
      // (bytes, anchor_index) → (LqrError, LqrController) pair by
      // running the bytes through `load_gain_table` first and
      // constructing the LqrController internally.
      // @req SR-CTL-LQR-LOADER-001
      // R7.3.3b — try_from_params: noexcept factory for design tools
      // that still need to call DARE on (A,B,Q,R) tuples generated at
      // runtime, but want the LqrError enum surface instead of throws.
      // Returns (LqrError, controller|None).
      // @req SR-CTL-LQR-LOADER-002
      .def_static(
          "try_from_params",
          [](jihad::gnc::LqrControllerParams params) -> py::tuple {
            // Allocate the controller on the heap via shared_ptr so
            // the existing `std::shared_ptr<LqrController>` holder
            // declared for the LqrController py::class_ above is
            // respected. Returning a tuple keeps the (err, obj|None)
            // shape consistent with load_from_bytes.
            auto ctrl = std::make_shared<jihad::gnc::LqrController>();
            auto err = jihad::gnc::LqrController::try_from_params(
                std::move(params), ctrl.get());
            if (err != jihad::gnc::LqrError::Ok) {
              return py::make_tuple(err, py::none());
            }
            return py::make_tuple(err, ctrl);
          },
          py::arg("params"),
          "Noexcept factory: validate (A,B,Q,R) shapes + solve DARE, "
          "return (LqrError, controller). controller is None on any "
          "failure path.")
      .def_static(
          "load_from_bytes",
          [](py::bytes raw, std::uint32_t anchor_index)
              -> std::pair<jihad::gnc::LqrError,
                           std::shared_ptr<jihad::gnc::LqrController>> {
            std::string buf(raw);
            jihad::control::GainTableView view;
            auto load_rc = jihad::control::load_gain_table(
                reinterpret_cast<const std::uint8_t *>(buf.data()), buf.size(),
                &view);
            if (load_rc != jihad::control::GainTableLoadResult::Ok) {
              // Map gain-table loader failures to the same
              // LqrError surface so callers only need one
              // failure enum to reason about.
              jihad::gnc::LqrError mapped =
                  jihad::gnc::LqrError::NullTableHeader;
              switch (load_rc) {
              case jihad::control::GainTableLoadResult::TooSmall:
              case jihad::control::GainTableLoadResult::BadMagic:
              case jihad::control::GainTableLoadResult::BadVersion:
              case jihad::control::GainTableLoadResult::LengthMismatch:
              case jihad::control::GainTableLoadResult::BadCrc:
                mapped = jihad::gnc::LqrError::NullTableHeader;
                break;
              case jihad::control::GainTableLoadResult::BadDimensions:
                mapped = jihad::gnc::LqrError::BadStateDim;
                break;
              case jihad::control::GainTableLoadResult::BadAnchorCount:
                mapped = jihad::gnc::LqrError::TableEmpty;
                break;
              case jihad::control::GainTableLoadResult::BadAnchorSize:
                mapped = jihad::gnc::LqrError::BadStateDim;
                break;
              case jihad::control::GainTableLoadResult::BadMetadata:
              case jihad::control::GainTableLoadResult::BadAnchor:
                mapped = jihad::gnc::LqrError::BadArtifactModel;
                break;
              case jihad::control::GainTableLoadResult::Ok:
                mapped = jihad::gnc::LqrError::Ok;
                break;
              default:
                mapped = jihad::gnc::LqrError::NullTableHeader;
                break;
              }
              return {mapped, nullptr};
            }
            auto ctrl = std::make_shared<jihad::gnc::LqrController>();
            auto err = jihad::gnc::LqrController::load_from_table(
                view, anchor_index, ctrl.get());
            if (err != jihad::gnc::LqrError::Ok) {
              return {err, nullptr};
            }
            return {err, ctrl};
          },
          py::arg("table_bytes"), py::arg("anchor_index"),
          "Load an LqrController from a packed gain-table blob "
          "(R7.3.2 binary format). Returns (LqrError, controller). "
          "controller is None on any failure path.");

  // -------------------------------------------------------------------
  // LQR gain scheduler (R3.3.1 — Mach-only v1)
  // -------------------------------------------------------------------
  // @req SR-CTL-LQR-006, SR-CTL-LQR-007
  py::register_exception<jihad::gnc::LqrScheduleError>(mgnc, "LqrScheduleError",
                                                       PyExc_ValueError);

  py::class_<jihad::gnc::LqrSchedulePoint>(mgnc, "LqrSchedulePoint")
      .def(py::init<>())
      .def_readwrite("mach", &jihad::gnc::LqrSchedulePoint::mach)
      .def_property(
          "K",
          [](const jihad::gnc::LqrSchedulePoint &p) -> Eigen::MatrixXd {
            return p.K;
          },
          [](jihad::gnc::LqrSchedulePoint &p,
             const Eigen::Ref<const Eigen::MatrixXd> &v) { p.K = v; })
      .def_property(
          "P",
          [](const jihad::gnc::LqrSchedulePoint &p) -> Eigen::MatrixXd {
            return p.P;
          },
          [](jihad::gnc::LqrSchedulePoint &p,
             const Eigen::Ref<const Eigen::MatrixXd> &v) { p.P = v; })
      .def_readwrite("dynamic_pressure_pa",
                     &jihad::gnc::LqrSchedulePoint::dynamic_pressure_pa)
      .def_readwrite("altitude_m", &jihad::gnc::LqrSchedulePoint::altitude_m)
      .def_readwrite("label", &jihad::gnc::LqrSchedulePoint::label);

  py::class_<jihad::gnc::LqrScheduler::GainQuery>(mgnc, "LqrGainQuery")
      .def_property_readonly(
          "K",
          [](const jihad::gnc::LqrScheduler::GainQuery &q) -> Eigen::MatrixXd {
            return q.K;
          })
      .def_readonly("lo_index", &jihad::gnc::LqrScheduler::GainQuery::lo_index)
      .def_readonly("hi_index", &jihad::gnc::LqrScheduler::GainQuery::hi_index)
      .def_readonly("alpha", &jihad::gnc::LqrScheduler::GainQuery::alpha)
      .def_readonly("clamped_low",
                    &jihad::gnc::LqrScheduler::GainQuery::clamped_low)
      .def_readonly("clamped_high",
                    &jihad::gnc::LqrScheduler::GainQuery::clamped_high);

  py::class_<jihad::gnc::LqrScheduler>(mgnc, "LqrScheduler")
      .def(py::init<>(),
           "R7.3.3b — Default-construct an empty scheduler. Used\n"
           "with `try_from_points` to populate without throws.")
      .def_static(
          "try_from_points",
          [](std::vector<jihad::gnc::LqrSchedulePoint> points) -> py::tuple {
            jihad::gnc::LqrScheduler tmp;
            auto err = jihad::gnc::LqrScheduler::try_from_points(
                std::move(points), &tmp);
            if (err != jihad::gnc::LqrError::Ok) {
              return py::make_tuple(err, py::none());
            }
            return py::make_tuple(err, std::move(tmp));
          },
          py::arg("points"),
          "R7.3.3b noexcept factory: validate + sort the points list, "
          "return (LqrError, scheduler). scheduler is None on any "
          "failure path (LqrError::ScheduleEmpty, NonFiniteAnchor, "
          "BadKShape, DuplicateMach, NullOutput).")
      .def(py::init<std::vector<jihad::gnc::LqrSchedulePoint>>(),
           py::arg("points"),
           "Build a Mach-scheduled LQR gain selector from anchor points.")
      .def(
          "gain_at_mach",
          [](const jihad::gnc::LqrScheduler &s,
             jihad::Scalar m) -> Eigen::MatrixXd { return s.gain_at_mach(m); },
          py::arg("mach"))
      .def("query", &jihad::gnc::LqrScheduler::query, py::arg("mach"))
      .def("size", &jihad::gnc::LqrScheduler::size)
      .def_property_readonly("mach_min", &jihad::gnc::LqrScheduler::mach_min)
      .def_property_readonly("mach_max", &jihad::gnc::LqrScheduler::mach_max)
      .def_property_readonly("gain_rows", &jihad::gnc::LqrScheduler::gain_rows)
      .def_property_readonly("gain_cols", &jihad::gnc::LqrScheduler::gain_cols)
      .def_property_readonly("points", &jihad::gnc::LqrScheduler::points,
                             py::return_value_policy::reference_internal);

  // -------------------------------------------------------------------
  // J-GS.1.7 — LQR 2-D gain scheduler (Mach × altitude bilinear)
  //
  // Mirrors the 1-D `LqrScheduler` block immediately above. Reuses the
  // `LqrError` enum (already exposed at line ~4043) for the noexcept
  // factory — Rule #23, do not invent a parallel enum when the failure
  // semantics are identical to the 1-D scheduler. The throwing
  // constructor surfaces a distinct host-only exception so callers
  // who catch can pin which scheduler rejected.
  //
  // Storage layout (row-major: mach outer, altitude inner) matches
  // the packed `GainTableHeader` binary format byte-for-byte — same
  // anchors[i_mach * altitude_count + i_alt] indexing as the R7.3.2
  // on-disk loader (`GAIN_SCHEDULING_PLAN.md` Phase 1 invariant).
  // -------------------------------------------------------------------
  // @req SR-CTL-LQR-SCHED2D-001 SR-CTL-LQR-SCHED2D-002
  py::register_exception<jihad::gnc::LqrSchedule2DError>(
      mgnc, "LqrSchedule2DError", PyExc_ValueError);

  py::class_<jihad::gnc::LqrSchedule2DPoint>(mgnc, "LqrSchedule2DPoint")
      .def(py::init<>())
      .def_readwrite("mach", &jihad::gnc::LqrSchedule2DPoint::mach)
      .def_readwrite("altitude_m", &jihad::gnc::LqrSchedule2DPoint::altitude_m)
      .def_property(
          "K",
          [](const jihad::gnc::LqrSchedule2DPoint &p) -> Eigen::MatrixXd {
            return p.K;
          },
          [](jihad::gnc::LqrSchedule2DPoint &p,
             const Eigen::Ref<const Eigen::MatrixXd> &v) { p.K = v; })
      .def_property(
          "P",
          [](const jihad::gnc::LqrSchedule2DPoint &p) -> Eigen::MatrixXd {
            return p.P;
          },
          [](jihad::gnc::LqrSchedule2DPoint &p,
             const Eigen::Ref<const Eigen::MatrixXd> &v) { p.P = v; })
      .def_readwrite("dynamic_pressure_pa",
                     &jihad::gnc::LqrSchedule2DPoint::dynamic_pressure_pa)
      .def_property(
          "moment_max",
          [](const jihad::gnc::LqrSchedule2DPoint &p) {
            return p.moment_max;
          },
          [](jihad::gnc::LqrSchedule2DPoint &p,
             const Eigen::Ref<const Eigen::VectorXd> &v) {
            if (v.size() != 3) throw py::value_error("moment_max must have length 3");
            p.moment_max = jihad::Vector3(v);
          })
      .def_readwrite("label", &jihad::gnc::LqrSchedule2DPoint::label);

  py::class_<jihad::gnc::LqrScheduler2D::GainQuery2D>(mgnc, "LqrGainQuery2D")
      .def_property_readonly(
          "K",
          [](const jihad::gnc::LqrScheduler2D::GainQuery2D &q)
              -> Eigen::MatrixXd { return q.K; })
      .def_property_readonly(
          "moment_max",
          [](const jihad::gnc::LqrScheduler2D::GainQuery2D &q) {
            return q.moment_max;
          })
      .def_readonly("mach_lo_index",
                    &jihad::gnc::LqrScheduler2D::GainQuery2D::mach_lo_index)
      .def_readonly("mach_hi_index",
                    &jihad::gnc::LqrScheduler2D::GainQuery2D::mach_hi_index)
      .def_readonly("alt_lo_index",
                    &jihad::gnc::LqrScheduler2D::GainQuery2D::alt_lo_index)
      .def_readonly("alt_hi_index",
                    &jihad::gnc::LqrScheduler2D::GainQuery2D::alt_hi_index)
      .def_readonly("alpha_mach",
                    &jihad::gnc::LqrScheduler2D::GainQuery2D::alpha_mach)
      .def_readonly("alpha_alt",
                    &jihad::gnc::LqrScheduler2D::GainQuery2D::alpha_alt)
      .def_readonly("clamped_mach_low",
                    &jihad::gnc::LqrScheduler2D::GainQuery2D::clamped_mach_low)
      .def_readonly("clamped_mach_high",
                    &jihad::gnc::LqrScheduler2D::GainQuery2D::clamped_mach_high)
      .def_readonly("clamped_alt_low",
                    &jihad::gnc::LqrScheduler2D::GainQuery2D::clamped_alt_low)
      .def_readonly("clamped_alt_high",
                    &jihad::gnc::LqrScheduler2D::GainQuery2D::clamped_alt_high);

  // -----------------------------------------------------------------------
  // J-R-CTRL-1-WIRE-pid-cascade-pybind (2026-06-03) — Python operator API
  // for the PID-cascade 2-D gain scheduler. Mirrors the LqrScheduler2D
  // surface immediately below (same axes + anchors construction shape) but
  // packs 12 scalars per anchor (9 PID rate gains + 3 outer attitude P).
  // -----------------------------------------------------------------------
  py::class_<jihad::gnc::PidCascadeGainSet>(mgnc, "PidCascadeGainSet")
      .def(py::init<>(),
           "Default-construct the 12-gain payload (matches the legacy\n"
           "PIDCascadeParams scalar defaults — see the header).")
      .def_readwrite("Kp_rate_pitch",
                     &jihad::gnc::PidCascadeGainSet::Kp_rate_pitch)
      .def_readwrite("Ki_rate_pitch",
                     &jihad::gnc::PidCascadeGainSet::Ki_rate_pitch)
      .def_readwrite("Kd_rate_pitch",
                     &jihad::gnc::PidCascadeGainSet::Kd_rate_pitch)
      .def_readwrite("Kp_rate_yaw", &jihad::gnc::PidCascadeGainSet::Kp_rate_yaw)
      .def_readwrite("Ki_rate_yaw", &jihad::gnc::PidCascadeGainSet::Ki_rate_yaw)
      .def_readwrite("Kd_rate_yaw", &jihad::gnc::PidCascadeGainSet::Kd_rate_yaw)
      .def_readwrite("Kp_rate_roll",
                     &jihad::gnc::PidCascadeGainSet::Kp_rate_roll)
      .def_readwrite("Ki_rate_roll",
                     &jihad::gnc::PidCascadeGainSet::Ki_rate_roll)
      .def_readwrite("Kd_rate_roll",
                     &jihad::gnc::PidCascadeGainSet::Kd_rate_roll)
      .def_readwrite("K_att_pitch", &jihad::gnc::PidCascadeGainSet::K_att_pitch)
      .def_readwrite("K_att_yaw", &jihad::gnc::PidCascadeGainSet::K_att_yaw)
      .def_readwrite("K_att_roll", &jihad::gnc::PidCascadeGainSet::K_att_roll);

  py::class_<jihad::gnc::PidCascadeSchedule2DPoint>(mgnc,
                                                    "PidCascadeSchedule2DPoint")
      .def(py::init<>())
      .def_readwrite("mach", &jihad::gnc::PidCascadeSchedule2DPoint::mach)
      .def_readwrite("altitude_m",
                     &jihad::gnc::PidCascadeSchedule2DPoint::altitude_m)
      .def_readwrite("gains", &jihad::gnc::PidCascadeSchedule2DPoint::gains);

  py::class_<jihad::gnc::PidCascadeScheduler2D>(mgnc, "PidCascadeScheduler2D")
      .def(py::init<>(),
           "Default-construct an EMPTY 2-D scheduler (anchor_count == 0).\n"
           "Used as the `disable` idiom for\n"
           "`PIDCascadeAutopilot::set_schedule(PidCascadeScheduler2D{})`\n"
           "(Rule #20 + Rule #24 — reverts to static `p_` bit-exact).")
      .def(py::init<std::vector<jihad::Scalar>, std::vector<jihad::Scalar>,
                    std::vector<jihad::gnc::PidCascadeSchedule2DPoint>>(),
           py::arg("mach_axis"), py::arg("altitude_axis"), py::arg("anchors"),
           "Throwing constructor — validates axes + anchors via the\n"
           "inner LqrScheduler2D (Rule #23). Throws LqrSchedule2DError\n"
           "on any rejection (empty axis, non-finite anchor, axis\n"
           "unsorted, shape mismatch). Bilinear interp + edge clamp\n"
           "match LqrScheduler2D byte-for-byte.")
      .def("gain_at", &jihad::gnc::PidCascadeScheduler2D::gain_at,
           py::arg("mach"), py::arg("altitude_m"),
           "Look up the 12 PID gains at (mach, altitude_m). Throws on\n"
           "NaN; ±Inf clamps to the edge anchor.")
      .def_property_readonly("kind", &jihad::gnc::PidCascadeScheduler2D::kind,
                             "'pid-cascade-2d-grid' — IGainScheduler kind tag.")
      .def_property_readonly("anchor_count",
                             &jihad::gnc::PidCascadeScheduler2D::anchor_count,
                             "Total anchors in the grid (mach × altitude).")
      .def_property_readonly("mach_count",
                             &jihad::gnc::PidCascadeScheduler2D::mach_count)
      .def_property_readonly(
          "altitude_count", &jihad::gnc::PidCascadeScheduler2D::altitude_count);

  py::class_<jihad::gnc::LqrScheduler2D>(mgnc, "LqrScheduler2D")
      .def(py::init<>(),
           "J-GS.1.1 — Default-construct an empty 2-D scheduler. Used\n"
           "with `try_from_points` to populate without throws.")
      .def_static(
          "load_from_bytes",
          [](py::bytes raw) -> py::tuple {
            std::string buf(raw);
            jihad::control::GainTableView view;
            const auto load_rc = jihad::control::load_gain_table(
                reinterpret_cast<const std::uint8_t*>(buf.data()), buf.size(),
                &view);
            if (load_rc != jihad::control::GainTableLoadResult::Ok) {
              return py::make_tuple(jihad::gnc::LqrError::BadArtifactModel,
                                    py::none());
            }
            // Match firmware mount semantics, not only the container parser:
            // validate P and the exact stamped A-BK closed loop at every
            // anchor before publishing any scheduler to the simulator.
            jihad::gnc::LqrController scratch;
            for (std::uint32_t index = 0;
                 index < view.header->anchor_count; ++index) {
              const auto anchor_err =
                  jihad::gnc::LqrController::load_from_table(
                      view, index, &scratch);
              if (anchor_err != jihad::gnc::LqrError::Ok) {
                return py::make_tuple(anchor_err, py::none());
              }
            }
            std::vector<jihad::Scalar> mach_axis;
            std::vector<jihad::Scalar> altitude_axis;
            std::vector<jihad::gnc::LqrSchedule2DPoint> points;
            mach_axis.reserve(view.header->mach_count);
            altitude_axis.reserve(view.header->altitude_count);
            points.reserve(view.header->anchor_count);
            for (std::uint32_t im = 0; im < view.header->mach_count; ++im) {
              mach_axis.push_back(view.at(im, 0).mach);
            }
            for (std::uint32_t ia = 0; ia < view.header->altitude_count; ++ia) {
              altitude_axis.push_back(view.at(0, ia).altitude_m);
            }
            for (std::uint32_t im = 0; im < view.header->mach_count; ++im) {
              for (std::uint32_t ia = 0; ia < view.header->altitude_count; ++ia) {
                const auto &a = view.at(im, ia);
                jihad::gnc::LqrSchedule2DPoint p;
                p.mach = a.mach;
                p.altitude_m = a.altitude_m;
                p.K.resize(jihad::control::GAIN_TABLE_INPUT_DIM,
                           jihad::control::GAIN_TABLE_STATE_DIM);
                for (int r = 0; r < jihad::control::GAIN_TABLE_INPUT_DIM; ++r) {
                  for (int c = 0; c < jihad::control::GAIN_TABLE_STATE_DIM; ++c) {
                    p.K(r, c) = a.K[r][c];
                  }
                  p.moment_max(r) = a.moment_max_nm[r];
                }
                points.push_back(std::move(p));
              }
            }
            jihad::gnc::LqrScheduler2D schedule;
            const auto err = jihad::gnc::LqrScheduler2D::try_from_points(
                std::move(mach_axis), std::move(altitude_axis),
                std::move(points), &schedule);
            if (err != jihad::gnc::LqrError::Ok) {
              return py::make_tuple(err, py::none());
            }
            return py::make_tuple(err, std::move(schedule));
          },
          py::arg("table_bytes"),
          "Validate a JGTB v2 artifact and build the runtime scheduler from its exact bytes.")
      .def_static(
          "try_from_points",
          [](std::vector<jihad::Scalar> mach_axis,
             std::vector<jihad::Scalar> altitude_axis,
             std::vector<jihad::gnc::LqrSchedule2DPoint> anchors) -> py::tuple {
            jihad::gnc::LqrScheduler2D tmp;
            auto err = jihad::gnc::LqrScheduler2D::try_from_points(
                std::move(mach_axis), std::move(altitude_axis),
                std::move(anchors), &tmp);
            if (err != jihad::gnc::LqrError::Ok) {
              return py::make_tuple(err, py::none());
            }
            return py::make_tuple(err, std::move(tmp));
          },
          py::arg("mach_axis"), py::arg("altitude_axis"), py::arg("anchors"),
          "noexcept factory: validate the (Mach × altitude) grid + the\n"
          "row-major anchor list and return (LqrError, scheduler).\n"
          "scheduler is None on any failure path (LqrError::"
          "ScheduleEmpty, NonFiniteAnchor, BadKShape, DuplicateMach,\n"
          "NullOutput).")
      // J-GS.6.1 — 4-arg in-place overload mirroring the C++
      // `LqrError try_from_points(mach, alt, anchors, &out)` signature
      // exactly. Lets Hypothesis fixtures pre-allocate the scheduler
      // (Rule #26) and avoid the tuple-unpack pattern when the call
      // site already owns the target. pybind11 dispatches by arg count.
      .def_static(
          "try_from_points",
          [](std::vector<jihad::Scalar> mach_axis,
             std::vector<jihad::Scalar> altitude_axis,
             std::vector<jihad::gnc::LqrSchedule2DPoint> anchors,
             jihad::gnc::LqrScheduler2D *out) -> jihad::gnc::LqrError {
            if (out == nullptr) {
              return jihad::gnc::LqrError::NullOutput;
            }
            return jihad::gnc::LqrScheduler2D::try_from_points(
                std::move(mach_axis), std::move(altitude_axis),
                std::move(anchors), out);
          },
          py::arg("mach_axis"), py::arg("altitude_axis"), py::arg("anchors"),
          py::arg("out_scheduler").none(false),
          "noexcept in-place factory (4-arg): validate the grid and\n"
          "write the result into the provided `out_scheduler`. Returns\n"
          "LqrError. `out_scheduler` must be a default-constructed\n"
          "LqrScheduler2D (Rule #26 — caller owns the allocation).")
      .def(py::init<std::vector<jihad::Scalar>, std::vector<jihad::Scalar>,
                    std::vector<jihad::gnc::LqrSchedule2DPoint>>(),
           py::arg("mach_axis"), py::arg("altitude_axis"), py::arg("anchors"),
           "Throwing constructor: build a (Mach × altitude) scheduled\n"
           "LQR gain selector from a strictly-ascending axes pair +\n"
           "row-major anchors. Throws LqrSchedule2DError on rejection.")
      .def(
          "gain_at",
          [](const jihad::gnc::LqrScheduler2D &s, jihad::Scalar mach,
             jihad::Scalar altitude_m) -> Eigen::MatrixXd {
            return s.gain_at(mach, altitude_m);
          },
          py::arg("mach"), py::arg("altitude_m"),
          "Bilinearly interpolated K(mach, altitude_m). Outside the\n"
          "grid the result is clamped to the nearest edge column.")
      .def("query", &jihad::gnc::LqrScheduler2D::query, py::arg("mach"),
           py::arg("altitude_m"),
           "Same K as gain_at plus bracket indices, alphas, and edge\n"
           "clamp flags for telemetry (Rule #33).")
      .def_property_readonly("mach_count",
                             &jihad::gnc::LqrScheduler2D::mach_count)
      .def_property_readonly("altitude_count",
                             &jihad::gnc::LqrScheduler2D::altitude_count)
      .def_property_readonly("mach_min", &jihad::gnc::LqrScheduler2D::mach_min)
      .def_property_readonly("mach_max", &jihad::gnc::LqrScheduler2D::mach_max)
      .def_property_readonly("altitude_min_m",
                             &jihad::gnc::LqrScheduler2D::altitude_min_m)
      .def_property_readonly("altitude_max_m",
                             &jihad::gnc::LqrScheduler2D::altitude_max_m)
      .def_property_readonly("gain_rows",
                             &jihad::gnc::LqrScheduler2D::gain_rows)
      .def_property_readonly("gain_cols",
                             &jihad::gnc::LqrScheduler2D::gain_cols)
      .def_property_readonly(
          "mach_axis",
          [](const jihad::gnc::LqrScheduler2D &s)
              -> std::vector<jihad::Scalar> { return s.mach_axis(); })
      .def_property_readonly(
          "altitude_axis",
          [](const jihad::gnc::LqrScheduler2D &s)
              -> std::vector<jihad::Scalar> { return s.altitude_axis(); })
      .def_property_readonly("anchors", &jihad::gnc::LqrScheduler2D::anchors,
                             py::return_value_policy::reference_internal);

  // -------------------------------------------------------------------
  // J-GS.1.7 — Three-loop autopilot 2-D scheduler (Mach × altitude
  // bilinear) sized to ThreeLoopAutopilotParams. Mirrors the LQR 2-D
  // pattern above; reuses `LqrError` (Rule #23) on the noexcept path.
  // -------------------------------------------------------------------
  // @req SR-CTL-TLSCHED-001
  py::register_exception<jihad::gnc::ThreeLoopScheduleError>(
      mgnc, "ThreeLoopScheduleError", PyExc_ValueError);

  py::class_<jihad::gnc::ThreeLoopSchedulePoint>(mgnc, "ThreeLoopSchedulePoint")
      .def(py::init<>())
      .def_readwrite("mach", &jihad::gnc::ThreeLoopSchedulePoint::mach)
      .def_readwrite("altitude_m",
                     &jihad::gnc::ThreeLoopSchedulePoint::altitude_m)
      .def_readwrite("k_a", &jihad::gnc::ThreeLoopSchedulePoint::k_a)
      .def_readwrite("k_q", &jihad::gnc::ThreeLoopSchedulePoint::k_q)
      .def_readwrite("k_d", &jihad::gnc::ThreeLoopSchedulePoint::k_d)
      .def_readwrite("k_roll", &jihad::gnc::ThreeLoopSchedulePoint::k_roll)
      .def_property(
          "moment_max",
          [](const jihad::gnc::ThreeLoopSchedulePoint &p) -> jihad::Vector3 {
            return p.moment_max;
          },
          [](jihad::gnc::ThreeLoopSchedulePoint &p,
             const Eigen::Ref<const jihad::Vector3> &v) {
            p.moment_max = jihad::Vector3(v);
          })
      .def_readwrite("label", &jihad::gnc::ThreeLoopSchedulePoint::label);

  py::class_<jihad::gnc::ThreeLoopScheduler::Query>(mgnc,
                                                    "ThreeLoopGainQuery2D")
      .def_readonly("params", &jihad::gnc::ThreeLoopScheduler::Query::params)
      .def_readonly("mach_lo_index",
                    &jihad::gnc::ThreeLoopScheduler::Query::mach_lo_index)
      .def_readonly("mach_hi_index",
                    &jihad::gnc::ThreeLoopScheduler::Query::mach_hi_index)
      .def_readonly("alt_lo_index",
                    &jihad::gnc::ThreeLoopScheduler::Query::alt_lo_index)
      .def_readonly("alt_hi_index",
                    &jihad::gnc::ThreeLoopScheduler::Query::alt_hi_index)
      .def_readonly("alpha_mach",
                    &jihad::gnc::ThreeLoopScheduler::Query::alpha_mach)
      .def_readonly("alpha_alt",
                    &jihad::gnc::ThreeLoopScheduler::Query::alpha_alt)
      .def_readonly("clamped_mach_low",
                    &jihad::gnc::ThreeLoopScheduler::Query::clamped_mach_low)
      .def_readonly("clamped_mach_high",
                    &jihad::gnc::ThreeLoopScheduler::Query::clamped_mach_high)
      .def_readonly("clamped_alt_low",
                    &jihad::gnc::ThreeLoopScheduler::Query::clamped_alt_low)
      .def_readonly("clamped_alt_high",
                    &jihad::gnc::ThreeLoopScheduler::Query::clamped_alt_high);

  py::class_<jihad::gnc::ThreeLoopScheduler>(mgnc, "ThreeLoopScheduler")
      .def(py::init<>(),
           "J-GS.1.2 — Default-construct an empty three-loop scheduler.\n"
           "Used with `try_from_points` to populate without throws.")
      .def_static(
          "try_from_points",
          [](std::vector<jihad::Scalar> mach_axis,
             std::vector<jihad::Scalar> altitude_axis,
             std::vector<jihad::gnc::ThreeLoopSchedulePoint> anchors)
              -> py::tuple {
            jihad::gnc::ThreeLoopScheduler tmp;
            auto err = jihad::gnc::ThreeLoopScheduler::try_from_points(
                std::move(mach_axis), std::move(altitude_axis),
                std::move(anchors), &tmp);
            if (err != jihad::gnc::LqrError::Ok) {
              return py::make_tuple(err, py::none());
            }
            return py::make_tuple(err, std::move(tmp));
          },
          py::arg("mach_axis"), py::arg("altitude_axis"), py::arg("anchors"),
          "noexcept factory: validate axes + anchors and return\n"
          "(LqrError, scheduler). scheduler is None on any failure path.")
      // J-GS.6.1 — 4-arg in-place overload (mirrors C++ signature).
      .def_static(
          "try_from_points",
          [](std::vector<jihad::Scalar> mach_axis,
             std::vector<jihad::Scalar> altitude_axis,
             std::vector<jihad::gnc::ThreeLoopSchedulePoint> anchors,
             jihad::gnc::ThreeLoopScheduler *out) -> jihad::gnc::LqrError {
            if (out == nullptr) {
              return jihad::gnc::LqrError::NullOutput;
            }
            return jihad::gnc::ThreeLoopScheduler::try_from_points(
                std::move(mach_axis), std::move(altitude_axis),
                std::move(anchors), out);
          },
          py::arg("mach_axis"), py::arg("altitude_axis"), py::arg("anchors"),
          py::arg("out_scheduler").none(false),
          "noexcept in-place factory (4-arg): validate the grid and\n"
          "write the result into the provided `out_scheduler`. Returns\n"
          "LqrError. `out_scheduler` must be a default-constructed\n"
          "ThreeLoopScheduler.")
      .def(py::init<std::vector<jihad::Scalar>, std::vector<jihad::Scalar>,
                    std::vector<jihad::gnc::ThreeLoopSchedulePoint>>(),
           py::arg("mach_axis"), py::arg("altitude_axis"), py::arg("anchors"),
           "Throwing constructor: build a three-loop (mach × alt)\n"
           "scheduler. Throws ThreeLoopScheduleError on rejection.")
      .def("params_at", &jihad::gnc::ThreeLoopScheduler::params_at,
           py::arg("mach"), py::arg("altitude_m"),
           "Bilinearly interpolated ThreeLoopAutopilotParams at\n"
           "(mach, altitude_m). Outside the grid the result clamps to\n"
           "the nearest edge anchor.")
      .def("query", &jihad::gnc::ThreeLoopScheduler::query, py::arg("mach"),
           py::arg("altitude_m"),
           "Same params as params_at plus bracket indices, alphas,\n"
           "and edge clamp flags for telemetry (Rule #33).")
      .def_property_readonly("mach_count",
                             &jihad::gnc::ThreeLoopScheduler::mach_count)
      .def_property_readonly("altitude_count",
                             &jihad::gnc::ThreeLoopScheduler::altitude_count)
      .def_property_readonly("empty", &jihad::gnc::ThreeLoopScheduler::empty)
      .def_property_readonly(
          "mach_axis",
          [](const jihad::gnc::ThreeLoopScheduler &s)
              -> std::vector<jihad::Scalar> { return s.mach_axis(); })
      .def_property_readonly(
          "altitude_axis",
          [](const jihad::gnc::ThreeLoopScheduler &s)
              -> std::vector<jihad::Scalar> { return s.altitude_axis(); })
      .def_property_readonly("anchors",
                             &jihad::gnc::ThreeLoopScheduler::anchors,
                             py::return_value_policy::reference_internal);

  // -------------------------------------------------------------------
  // Q-normalised three-loop scheduler (Mach × altitude bilinear over
  // q-invariant factors k_*_star = K_* · q_design). The KEY difference
  // vs the classical ThreeLoopScheduler is that `params_at` takes a
  // third argument `q_dynamic_pa` and recovers the runtime gains by
  // dividing every factor by max(q_dynamic_pa, q_floor = 1 Pa). This
  // is the bridge that lets the Python run pipeline install the
  // q̄-adaptive schedule via ThreeLoopAutopilot.set_schedule_q_normalised
  // instead of falling back to the classical bilinear gains.
  // Mirrors the classical binding above (Rule #23); the class has no
  // throwing constructor and no query() overload, so only the noexcept
  // tuple factory + params_at + read-only accessors are exposed.
  // -------------------------------------------------------------------
  py::class_<jihad::gnc::QNormalisedThreeLoopAnchor>(
      mgnc, "QNormalisedThreeLoopAnchor")
      .def(py::init<>())
      .def_readwrite("mach", &jihad::gnc::QNormalisedThreeLoopAnchor::mach)
      .def_readwrite("altitude_m",
                     &jihad::gnc::QNormalisedThreeLoopAnchor::altitude_m)
      .def_readwrite("k_a_star",
                     &jihad::gnc::QNormalisedThreeLoopAnchor::k_a_star)
      .def_readwrite("k_q_star",
                     &jihad::gnc::QNormalisedThreeLoopAnchor::k_q_star)
      .def_readwrite("k_d_star",
                     &jihad::gnc::QNormalisedThreeLoopAnchor::k_d_star)
      .def_readwrite("k_roll_star",
                     &jihad::gnc::QNormalisedThreeLoopAnchor::k_roll_star)
      .def_property(
          "moment_max_star",
          [](const jihad::gnc::QNormalisedThreeLoopAnchor &a)
              -> jihad::Vector3 { return a.moment_max_star; },
          [](jihad::gnc::QNormalisedThreeLoopAnchor &a,
             const Eigen::Ref<const jihad::Vector3> &v) {
            a.moment_max_star = jihad::Vector3(v);
          })
      .def_readwrite("label", &jihad::gnc::QNormalisedThreeLoopAnchor::label);

  py::class_<jihad::gnc::QNormalisedThreeLoopScheduler>(
      mgnc, "QNormalisedThreeLoopScheduler")
      .def(py::init<>(),
           "Default-construct an empty q-normalised three-loop\n"
           "scheduler. Use `try_from_points` to populate without throws.")
      .def_static(
          "try_from_points",
          [](std::vector<jihad::Scalar> mach_axis,
             std::vector<jihad::Scalar> altitude_axis,
             std::vector<jihad::gnc::QNormalisedThreeLoopAnchor> anchors)
              -> py::tuple {
            jihad::gnc::QNormalisedThreeLoopScheduler tmp;
            auto err =
                jihad::gnc::QNormalisedThreeLoopScheduler::try_from_points(
                    std::move(mach_axis), std::move(altitude_axis),
                    std::move(anchors), &tmp);
            if (err != jihad::gnc::LqrError::Ok) {
              return py::make_tuple(err, py::none());
            }
            return py::make_tuple(err, std::move(tmp));
          },
          py::arg("mach_axis"), py::arg("altitude_axis"), py::arg("anchors"),
          "noexcept factory: validate axes + anchors and return\n"
          "(LqrError, scheduler). scheduler is None on any failure path.")
      .def("params_at", &jihad::gnc::QNormalisedThreeLoopScheduler::params_at,
           py::arg("mach"), py::arg("altitude_m"), py::arg("q_dynamic_pa"),
           "Bilinearly interpolate the q-invariant factors at\n"
           "(mach, altitude_m), then recover ThreeLoopAutopilotParams by\n"
           "dividing every gain + moment_max by max(q_dynamic_pa, 1 Pa).")
      .def_property_readonly(
          "mach_count", &jihad::gnc::QNormalisedThreeLoopScheduler::mach_count)
      .def_property_readonly(
          "altitude_count",
          &jihad::gnc::QNormalisedThreeLoopScheduler::altitude_count)
      .def_property_readonly("empty",
                             &jihad::gnc::QNormalisedThreeLoopScheduler::empty)
      .def_property_readonly(
          "mach_axis",
          [](const jihad::gnc::QNormalisedThreeLoopScheduler &s)
              -> std::vector<jihad::Scalar> { return s.mach_axis(); })
      .def_property_readonly(
          "altitude_axis",
          [](const jihad::gnc::QNormalisedThreeLoopScheduler &s)
              -> std::vector<jihad::Scalar> { return s.altitude_axis(); })
      .def_property_readonly(
          "anchors", &jihad::gnc::QNormalisedThreeLoopScheduler::anchors,
          py::return_value_policy::reference_internal);

  // -------------------------------------------------------------------
  // J-GS.1.7 — H∞ 2-D scheduler (Mach × altitude bilinear) over the
  // full LTI realisation (A_K, B_K, C_K, D_K, moment_max). Bilinear
  // interp on LTI realisations is an APPROXIMATION (Rule #34 — the
  // pointwise convex blend of two stable controllers is not
  // guaranteed to preserve closed-loop stability; small-cell grids
  // expected). Reuses `LqrError` (Rule #23) on the noexcept path.
  // -------------------------------------------------------------------
  // @req SR-CTL-HSCHED-001
  py::register_exception<jihad::gnc::HinfScheduleError>(
      mgnc, "HinfScheduleError", PyExc_ValueError);

  py::class_<jihad::gnc::HinfSchedulePoint>(mgnc, "HinfSchedulePoint")
      .def(py::init<>())
      .def_readwrite("mach", &jihad::gnc::HinfSchedulePoint::mach)
      .def_readwrite("altitude_m", &jihad::gnc::HinfSchedulePoint::altitude_m)
      .def_property(
          "A_K",
          [](const jihad::gnc::HinfSchedulePoint &p) -> Eigen::MatrixXd {
            return p.A_K;
          },
          [](jihad::gnc::HinfSchedulePoint &p,
             const Eigen::Ref<const Eigen::MatrixXd> &v) { p.A_K = v; })
      .def_property(
          "B_K",
          [](const jihad::gnc::HinfSchedulePoint &p) -> Eigen::MatrixXd {
            return p.B_K;
          },
          [](jihad::gnc::HinfSchedulePoint &p,
             const Eigen::Ref<const Eigen::MatrixXd> &v) { p.B_K = v; })
      .def_property(
          "C_K",
          [](const jihad::gnc::HinfSchedulePoint &p) -> Eigen::MatrixXd {
            return p.C_K;
          },
          [](jihad::gnc::HinfSchedulePoint &p,
             const Eigen::Ref<const Eigen::MatrixXd> &v) { p.C_K = v; })
      .def_property(
          "D_K",
          [](const jihad::gnc::HinfSchedulePoint &p) -> Eigen::MatrixXd {
            return p.D_K;
          },
          [](jihad::gnc::HinfSchedulePoint &p,
             const Eigen::Ref<const Eigen::MatrixXd> &v) { p.D_K = v; })
      .def_property(
          "moment_max",
          [](const jihad::gnc::HinfSchedulePoint &p) -> jihad::Vector3 {
            return p.moment_max;
          },
          [](jihad::gnc::HinfSchedulePoint &p,
             const Eigen::Ref<const jihad::Vector3> &v) {
            p.moment_max = jihad::Vector3(v);
          })
      .def_readwrite("label", &jihad::gnc::HinfSchedulePoint::label);

  py::class_<jihad::gnc::HinfScheduler::Query>(mgnc, "HinfGainQuery2D")
      .def_readonly("params", &jihad::gnc::HinfScheduler::Query::params)
      .def_readonly("mach_lo_index",
                    &jihad::gnc::HinfScheduler::Query::mach_lo_index)
      .def_readonly("mach_hi_index",
                    &jihad::gnc::HinfScheduler::Query::mach_hi_index)
      .def_readonly("alt_lo_index",
                    &jihad::gnc::HinfScheduler::Query::alt_lo_index)
      .def_readonly("alt_hi_index",
                    &jihad::gnc::HinfScheduler::Query::alt_hi_index)
      .def_readonly("alpha_mach", &jihad::gnc::HinfScheduler::Query::alpha_mach)
      .def_readonly("alpha_alt", &jihad::gnc::HinfScheduler::Query::alpha_alt)
      .def_readonly("clamped_mach_low",
                    &jihad::gnc::HinfScheduler::Query::clamped_mach_low)
      .def_readonly("clamped_mach_high",
                    &jihad::gnc::HinfScheduler::Query::clamped_mach_high)
      .def_readonly("clamped_alt_low",
                    &jihad::gnc::HinfScheduler::Query::clamped_alt_low)
      .def_readonly("clamped_alt_high",
                    &jihad::gnc::HinfScheduler::Query::clamped_alt_high);

  py::class_<jihad::gnc::HinfScheduler>(mgnc, "HinfScheduler")
      .def(py::init<>(),
           "J-GS.1.3 — Default-construct an empty H∞ scheduler. Used\n"
           "with `try_from_points` to populate without throws.")
      .def_static(
          "try_from_points",
          [](std::vector<jihad::Scalar> mach_axis,
             std::vector<jihad::Scalar> altitude_axis,
             std::vector<jihad::gnc::HinfSchedulePoint> anchors) -> py::tuple {
            jihad::gnc::HinfScheduler tmp;
            auto err = jihad::gnc::HinfScheduler::try_from_points(
                std::move(mach_axis), std::move(altitude_axis),
                std::move(anchors), &tmp);
            if (err != jihad::gnc::LqrError::Ok) {
              return py::make_tuple(err, py::none());
            }
            return py::make_tuple(err, std::move(tmp));
          },
          py::arg("mach_axis"), py::arg("altitude_axis"), py::arg("anchors"),
          "noexcept factory: validate axes + anchors and return\n"
          "(LqrError, scheduler). scheduler is None on any failure path.")
      // J-GS.6.1 — 4-arg in-place overload (mirrors C++ signature).
      .def_static(
          "try_from_points",
          [](std::vector<jihad::Scalar> mach_axis,
             std::vector<jihad::Scalar> altitude_axis,
             std::vector<jihad::gnc::HinfSchedulePoint> anchors,
             jihad::gnc::HinfScheduler *out) -> jihad::gnc::LqrError {
            if (out == nullptr) {
              return jihad::gnc::LqrError::NullOutput;
            }
            return jihad::gnc::HinfScheduler::try_from_points(
                std::move(mach_axis), std::move(altitude_axis),
                std::move(anchors), out);
          },
          py::arg("mach_axis"), py::arg("altitude_axis"), py::arg("anchors"),
          py::arg("out_scheduler").none(false),
          "noexcept in-place factory (4-arg): validate the grid and\n"
          "write the result into the provided `out_scheduler`. Returns\n"
          "LqrError. `out_scheduler` must be a default-constructed\n"
          "HinfScheduler.")
      .def(py::init<std::vector<jihad::Scalar>, std::vector<jihad::Scalar>,
                    std::vector<jihad::gnc::HinfSchedulePoint>>(),
           py::arg("mach_axis"), py::arg("altitude_axis"), py::arg("anchors"),
           "Throwing constructor: build an H∞ (mach × alt) scheduler.\n"
           "Throws HinfScheduleError on rejection.")
      .def("params_at", &jihad::gnc::HinfScheduler::params_at, py::arg("mach"),
           py::arg("altitude_m"),
           "Bilinearly interpolated HInfControllerParams at\n"
           "(mach, altitude_m). Outside the grid the result clamps to\n"
           "the nearest edge anchor.")
      .def("query", &jihad::gnc::HinfScheduler::query, py::arg("mach"),
           py::arg("altitude_m"),
           "Same params as params_at plus bracket indices, alphas,\n"
           "and edge clamp flags for telemetry (Rule #33).")
      .def_property_readonly("mach_count",
                             &jihad::gnc::HinfScheduler::mach_count)
      .def_property_readonly("altitude_count",
                             &jihad::gnc::HinfScheduler::altitude_count)
      .def_property_readonly("controller_order",
                             &jihad::gnc::HinfScheduler::controller_order)
      .def_property_readonly(
          "mach_axis",
          [](const jihad::gnc::HinfScheduler &s) -> std::vector<jihad::Scalar> {
            return s.mach_axis();
          })
      .def_property_readonly(
          "altitude_axis",
          [](const jihad::gnc::HinfScheduler &s) -> std::vector<jihad::Scalar> {
            return s.altitude_axis();
          })
      .def_property_readonly("anchors", &jihad::gnc::HinfScheduler::anchors,
                             py::return_value_policy::reference_internal);

  // -------------------------------------------------------------------
  // Linear MPC autopilot (R3.3.2 — condensed QP via box-QP ADMM)
  // -------------------------------------------------------------------
  // @req SR-CTL-MPC-001, SR-CTL-MPC-002, SR-CTL-MPC-003
  // @req SR-CTL-MPC-004, SR-CTL-MPC-005
  py::register_exception<jihad::gnc::LinearMpcConfigError>(
      mgnc, "LinearMpcConfigError", PyExc_ValueError);

  py::class_<jihad::gnc::LinearMpcParams>(mgnc, "LinearMpcParams")
      .def(py::init<>())
      .def_property(
          "A",
          [](const jihad::gnc::LinearMpcParams &p) -> Eigen::MatrixXd {
            return p.A;
          },
          [](jihad::gnc::LinearMpcParams &p,
             const Eigen::Ref<const Eigen::MatrixXd> &v) { p.A = v; })
      .def_property(
          "B",
          [](const jihad::gnc::LinearMpcParams &p) -> Eigen::MatrixXd {
            return p.B;
          },
          [](jihad::gnc::LinearMpcParams &p,
             const Eigen::Ref<const Eigen::MatrixXd> &v) { p.B = v; })
      .def_property(
          "Q",
          [](const jihad::gnc::LinearMpcParams &p) -> Eigen::MatrixXd {
            return p.Q;
          },
          [](jihad::gnc::LinearMpcParams &p,
             const Eigen::Ref<const Eigen::MatrixXd> &v) { p.Q = v; })
      .def_property(
          "R",
          [](const jihad::gnc::LinearMpcParams &p) -> Eigen::MatrixXd {
            return p.R;
          },
          [](jihad::gnc::LinearMpcParams &p,
             const Eigen::Ref<const Eigen::MatrixXd> &v) { p.R = v; })
      .def_property(
          "Q_terminal",
          [](const jihad::gnc::LinearMpcParams &p) -> Eigen::MatrixXd {
            return p.Q_terminal;
          },
          [](jihad::gnc::LinearMpcParams &p,
             const Eigen::Ref<const Eigen::MatrixXd> &v) { p.Q_terminal = v; })
      .def_readwrite("horizon", &jihad::gnc::LinearMpcParams::horizon)
      .def_property(
          "moment_max",
          [](const jihad::gnc::LinearMpcParams &p) -> jihad::Vector3 {
            return p.moment_max;
          },
          [](jihad::gnc::LinearMpcParams &p,
             const Eigen::Ref<const jihad::Vector3> &v) {
            p.moment_max = jihad::Vector3(v);
          })
      .def_readwrite("qp_opts", &jihad::gnc::LinearMpcParams::qp_opts)
      // J-R7.10.2-INTEGRAL-ARCH-UNIFIED — integral output correction.
      // attitude_integral_gain == 0 (default) bypasses the correction;
      // > 0 magnifies the apparent dtheta by the accumulated integral.
      .def_readwrite("attitude_integral_gain",
                     &jihad::gnc::LinearMpcParams::attitude_integral_gain)
      .def_readwrite("attitude_integral_leak_hz",
                     &jihad::gnc::LinearMpcParams::attitude_integral_leak_hz)
      .def_property(
          "attitude_integral_clamp",
          [](const jihad::gnc::LinearMpcParams &p) -> jihad::Vector3 {
            return p.attitude_integral_clamp;
          },
          [](jihad::gnc::LinearMpcParams &p,
             const Eigen::Ref<const jihad::Vector3> &v) {
            p.attitude_integral_clamp = jihad::Vector3(v);
          })
      .def_static("make_default", &jihad::gnc::LinearMpcParams::make_default,
                  py::arg("dt") = 0.01,
                  "Build a default 6-state attitude+rate MPC model\n"
                  "matching LqrControllerParams::make_default so parity\n"
                  "tests can share a canonical problem.");

  py::class_<jihad::gnc::LinearMpcController, jihad::gnc::AutopilotBackend,
             std::shared_ptr<jihad::gnc::LinearMpcController>>(
      mgnc, "LinearMpcController")
      .def(py::init<jihad::gnc::LinearMpcParams>(), py::arg("params"),
           "Construct a LinearMpcController. Builds the condensed\n"
           "prediction matrices once; raises LinearMpcConfigError on\n"
           "bad shapes or non-positive horizon / moment_max.")
      .def_property_readonly(
          "hessian",
          [](const jihad::gnc::LinearMpcController &c) -> Eigen::MatrixXd {
            return c.hessian();
          })
      .def_property_readonly(
          "gradient_map",
          [](const jihad::gnc::LinearMpcController &c) -> Eigen::MatrixXd {
            return c.gradient_map();
          })
      .def_property_readonly(
          "last_solution",
          [](const jihad::gnc::LinearMpcController &c) -> Eigen::VectorXd {
            return c.last_solution();
          })
      .def_property_readonly("last_iterations",
                             &jihad::gnc::LinearMpcController::last_iterations)
      .def_property_readonly("last_converged",
                             &jihad::gnc::LinearMpcController::last_converged)
      .def_property_readonly(
          "last_primal_residual",
          &jihad::gnc::LinearMpcController::last_primal_residual)
      .def_property_readonly(
          "last_dual_residual",
          &jihad::gnc::LinearMpcController::last_dual_residual)
      .def_property_readonly("params", &jihad::gnc::LinearMpcController::params,
                             py::return_value_policy::reference_internal)
      .def("rebuild_prediction",
           &jihad::gnc::LinearMpcController::rebuild_prediction)
      // J-R-CTRL-1-WIRE-linear-mpc-pybind (2026-06-03) — install/replace
      // a 2-D (Mach × altitude) integral-trio schedule (5 scalars per
      // anchor: attitude_integral_gain + attitude_integral_clamp Vector3
      // + attitude_integral_leak_hz). A/B/Q/R/Q_terminal stay on the
      // static LinearMpcParams per the J-R-CTRL-1-WIRE-linear-mpc scope
      // (touching them would require rebuild_prediction each cell
      // boundary — deferred). Empty `LinearMpcScheduler2D()` ⇒ disable
      // (Rule #24). @req SR-CTL-LMPC-SCHED2D-001 Rule #46
      .def(
          "set_schedule",
          [](jihad::gnc::LinearMpcController &c,
             jihad::gnc::LinearMpcScheduler2D schedule) {
            c.set_schedule(std::move(schedule));
          },
          py::arg("schedule"),
          "J-R-CTRL-1-WIRE-linear-mpc-pybind — install a Mach × altitude\n"
          "integral-trio schedule (5 scalars per anchor). Pass an empty\n"
          "`LinearMpcScheduler2D()` to revert to the static `p_` integral\n"
          "trio bit-exact (Rule #20 + Rule #24 disable idiom).")
      .def_property_readonly(
          "scheduling_active",
          &jihad::gnc::LinearMpcController::scheduling_active,
          "True iff a non-empty LinearMpcScheduler2D is installed.");

  // -------------------------------------------------------------------
  // J-R-CTRL-1-WIRE-linear-mpc-pybind (2026-06-03) — LinearMpcScheduler2D.
  // -------------------------------------------------------------------
  py::class_<jihad::gnc::LinearMpcGainSet>(mgnc, "LinearMpcGainSet")
      .def(py::init<>(),
           "Default-construct the 5-gain integral-trio payload (matches\n"
           "LinearMpcParams scalar defaults — see header).")
      .def_readwrite("attitude_integral_gain",
                     &jihad::gnc::LinearMpcGainSet::attitude_integral_gain)
      .def_readwrite(
          "attitude_integral_clamp_roll",
          &jihad::gnc::LinearMpcGainSet::attitude_integral_clamp_roll)
      .def_readwrite(
          "attitude_integral_clamp_pitch",
          &jihad::gnc::LinearMpcGainSet::attitude_integral_clamp_pitch)
      .def_readwrite("attitude_integral_clamp_yaw",
                     &jihad::gnc::LinearMpcGainSet::attitude_integral_clamp_yaw)
      .def_readwrite("attitude_integral_leak_hz",
                     &jihad::gnc::LinearMpcGainSet::attitude_integral_leak_hz);

  py::class_<jihad::gnc::LinearMpcSchedule2DPoint>(mgnc,
                                                   "LinearMpcSchedule2DPoint")
      .def(py::init<>())
      .def_readwrite("mach", &jihad::gnc::LinearMpcSchedule2DPoint::mach)
      .def_readwrite("altitude_m",
                     &jihad::gnc::LinearMpcSchedule2DPoint::altitude_m)
      .def_readwrite("gains", &jihad::gnc::LinearMpcSchedule2DPoint::gains);

  py::class_<jihad::gnc::LinearMpcScheduler2D>(mgnc, "LinearMpcScheduler2D")
      .def(py::init<>(),
           "Default-construct an EMPTY 2-D scheduler (anchor_count == 0).\n"
           "The disable idiom for LinearMpcController::set_schedule.")
      .def(py::init<std::vector<jihad::Scalar>, std::vector<jihad::Scalar>,
                    std::vector<jihad::gnc::LinearMpcSchedule2DPoint>>(),
           py::arg("mach_axis"), py::arg("altitude_axis"), py::arg("anchors"),
           "Throwing constructor — same rejection contract as the\n"
           "inner LqrScheduler2D (Rule #23).")
      .def("gain_at", &jihad::gnc::LinearMpcScheduler2D::gain_at,
           py::arg("mach"), py::arg("altitude_m"))
      .def_property_readonly("kind", &jihad::gnc::LinearMpcScheduler2D::kind,
                             "'linear-mpc-2d-grid'")
      .def_property_readonly("anchor_count",
                             &jihad::gnc::LinearMpcScheduler2D::anchor_count)
      .def_property_readonly("mach_count",
                             &jihad::gnc::LinearMpcScheduler2D::mach_count)
      .def_property_readonly("altitude_count",
                             &jihad::gnc::LinearMpcScheduler2D::altitude_count);

  // -------------------------------------------------------------------
  // Nonlinear MPC Controller (R3.3.3 — Sequential Convex Programming)
  // -------------------------------------------------------------------
  // @req SR-CTL-NMPC-001, SR-CTL-NMPC-002, SR-CTL-NMPC-003
  py::register_exception<jihad::gnc::NonlinearMpcConfigError>(
      mgnc, "NonlinearMpcConfigError", PyExc_ValueError);

  py::class_<jihad::gnc::LinearizedDynamics>(mgnc, "LinearizedDynamics")
      .def(py::init<>())
      .def_property(
          "A",
          [](const jihad::gnc::LinearizedDynamics &d) -> Eigen::MatrixXd {
            return d.A;
          },
          [](jihad::gnc::LinearizedDynamics &d,
             const Eigen::Ref<const Eigen::MatrixXd> &v) { d.A = v; })
      .def_property(
          "B",
          [](const jihad::gnc::LinearizedDynamics &d) -> Eigen::MatrixXd {
            return d.B;
          },
          [](jihad::gnc::LinearizedDynamics &d,
             const Eigen::Ref<const Eigen::MatrixXd> &v) { d.B = v; })
      .def_property(
          "c",
          [](const jihad::gnc::LinearizedDynamics &d) -> Eigen::VectorXd {
            return d.c;
          },
          [](jihad::gnc::LinearizedDynamics &d,
             const Eigen::Ref<const Eigen::VectorXd> &v) { d.c = v; });

  py::class_<jihad::gnc::NonlinearMpcParams>(mgnc, "NonlinearMpcParams")
      .def(py::init<>())
      .def_readwrite("horizon", &jihad::gnc::NonlinearMpcParams::horizon)
      .def_readwrite("dt", &jihad::gnc::NonlinearMpcParams::dt)
      .def_readwrite("nx", &jihad::gnc::NonlinearMpcParams::nx)
      .def_readwrite("nu", &jihad::gnc::NonlinearMpcParams::nu)
      .def_property(
          "Q",
          [](const jihad::gnc::NonlinearMpcParams &p) -> Eigen::MatrixXd {
            return p.Q;
          },
          [](jihad::gnc::NonlinearMpcParams &p,
             const Eigen::Ref<const Eigen::MatrixXd> &v) { p.Q = v; })
      .def_property(
          "R",
          [](const jihad::gnc::NonlinearMpcParams &p) -> Eigen::MatrixXd {
            return p.R;
          },
          [](jihad::gnc::NonlinearMpcParams &p,
             const Eigen::Ref<const Eigen::MatrixXd> &v) { p.R = v; })
      .def_property(
          "Qf",
          [](const jihad::gnc::NonlinearMpcParams &p) -> Eigen::MatrixXd {
            return p.Qf;
          },
          [](jihad::gnc::NonlinearMpcParams &p,
             const Eigen::Ref<const Eigen::MatrixXd> &v) { p.Qf = v; })
      .def_property(
          "moment_max",
          [](const jihad::gnc::NonlinearMpcParams &p) -> jihad::Vector3 {
            return p.moment_max;
          },
          [](jihad::gnc::NonlinearMpcParams &p,
             const Eigen::Ref<const jihad::Vector3> &v) {
            p.moment_max = jihad::Vector3(v);
          })
      .def_readwrite("max_scp_iters",
                     &jihad::gnc::NonlinearMpcParams::max_scp_iters)
      .def_readwrite("scp_tol", &jihad::gnc::NonlinearMpcParams::scp_tol)
      .def_readwrite("trust_region",
                     &jihad::gnc::NonlinearMpcParams::trust_region)
      .def_readwrite("warm_start", &jihad::gnc::NonlinearMpcParams::warm_start);

  py::class_<jihad::gnc::NonlinearMpcController, jihad::gnc::AutopilotBackend,
             std::shared_ptr<jihad::gnc::NonlinearMpcController>>(
      mgnc, "NonlinearMpcController")
      .def(py::init<jihad::gnc::NonlinearMpcParams>(), py::arg("params"),
           "Construct a NonlinearMpcController. Initializes warm-start\n"
           "trajectories and installs a default unit-inertia attitude\n"
           "linearizer; raises NonlinearMpcConfigError on bad params.")
      .def(
          "set_dynamics_linearizer",
          [](jihad::gnc::NonlinearMpcController &ctl,
             std::function<jihad::gnc::LinearizedDynamics(
                 const Eigen::VectorXd &, const Eigen::VectorXd &,
                 jihad::Scalar)>
                 fn) { ctl.set_dynamics_linearizer(std::move(fn)); },
          py::arg("linearizer"),
          "Override the default linearizer with a Python callback\n"
          "(x, u, dt) -> LinearizedDynamics{A, B, c}.")
      .def_property_readonly(
          "last_scp_iters", &jihad::gnc::NonlinearMpcController::last_scp_iters)
      .def_property_readonly("last_cost",
                             &jihad::gnc::NonlinearMpcController::last_cost)
      .def_property_readonly("last_u_trajectory",
                             [](const jihad::gnc::NonlinearMpcController &ctl)
                                 -> std::vector<Eigen::VectorXd> {
                               return ctl.last_u_trajectory();
                             });

  // -------------------------------------------------------------------
  // Sliding-Mode Controller (R3.3.4 — inner-loop SMC autopilot)
  // -------------------------------------------------------------------
  // @req SR-CTL-SMC-001..005
  py::register_exception<jihad::gnc::SlidingModeControllerConfigError>(
      mgnc, "SlidingModeControllerConfigError", PyExc_ValueError);

  py::class_<jihad::gnc::SlidingModeControllerParams>(
      mgnc, "SlidingModeControllerParams")
      .def(py::init<>())
      .def_property(
          "Lambda",
          [](const jihad::gnc::SlidingModeControllerParams &p)
              -> Eigen::Matrix3d { return p.Lambda; },
          [](jihad::gnc::SlidingModeControllerParams &p,
             const Eigen::Ref<const Eigen::Matrix3d> &v) {
            p.Lambda = Eigen::Matrix3d(v);
          })
      .def_property(
          "K",
          [](const jihad::gnc::SlidingModeControllerParams &p)
              -> jihad::Vector3 { return p.K; },
          [](jihad::gnc::SlidingModeControllerParams &p,
             const Eigen::Ref<const jihad::Vector3> &v) {
            p.K = jihad::Vector3(v);
          })
      .def_property(
          "Phi",
          [](const jihad::gnc::SlidingModeControllerParams &p)
              -> jihad::Vector3 { return p.Phi; },
          [](jihad::gnc::SlidingModeControllerParams &p,
             const Eigen::Ref<const jihad::Vector3> &v) {
            p.Phi = jihad::Vector3(v);
          })
      .def_readwrite("eta", &jihad::gnc::SlidingModeControllerParams::eta)
      // J-R7.CH7.SMC-REW (2026-07) — body inertia tensor J (kg·m²).
      // Identity default ⇒ bit-exact unit-inertia path. design_smc sets
      // the airframe's real diagonal (Ixx, Iyy, Izz) so the equivalent
      // control is airframe-aware (Slotine-Li §7.5).
      .def_property(
          "J",
          [](const jihad::gnc::SlidingModeControllerParams &p)
              -> Eigen::Matrix3d { return p.J; },
          [](jihad::gnc::SlidingModeControllerParams &p,
             const Eigen::Ref<const Eigen::Matrix3d> &v) {
            p.J = Eigen::Matrix3d(v);
          })
      .def_property(
          "moment_max",
          [](const jihad::gnc::SlidingModeControllerParams &p)
              -> jihad::Vector3 { return p.moment_max; },
          [](jihad::gnc::SlidingModeControllerParams &p,
             const Eigen::Ref<const jihad::Vector3> &v) {
            p.moment_max = jihad::Vector3(v);
          })
      .def_static("make_default",
                  &jihad::gnc::SlidingModeControllerParams::make_default,
                  py::arg("dt") = 0.01,
                  "Build default SMC params for the canonical 6-state\n"
                  "unit-inertia attitude+rate plant.");

  py::class_<jihad::gnc::SlidingModeController, jihad::gnc::AutopilotBackend,
             std::shared_ptr<jihad::gnc::SlidingModeController>>(
      mgnc, "SlidingModeController")
      .def(py::init<jihad::gnc::SlidingModeControllerParams>(),
           py::arg("params"),
           "Construct a SlidingModeController. Validates Λ ≻ 0, K > 0,\n"
           "Φ > 0, η ≥ 0, moment_max > 0 and raises\n"
           "SlidingModeControllerConfigError on violation.")
      .def_property_readonly(
          "last_sliding_surface",
          [](const jihad::gnc::SlidingModeController &c) -> jihad::Vector3 {
            return c.last_sliding_surface();
          })
      .def_property_readonly(
          "last_unsaturated_command",
          [](const jihad::gnc::SlidingModeController &c) -> jihad::Vector3 {
            return c.last_unsaturated_command();
          })
      .def_property_readonly("params",
                             &jihad::gnc::SlidingModeController::params,
                             py::return_value_policy::reference_internal)
      // J-R-CTRL-1-WIRE-smc-pybind (2026-06-03) — install/replace a 2-D
      // (Mach × altitude) SMC gain schedule for runtime bilinear
      // interpolation (7 scalars per anchor — K Vector3 + Φ Vector3 + η
      // scalar). Pass a default-constructed `SmcScheduler2D()` to DISABLE
      // scheduling and revert to the static `p_` path (Rule #24 disable
      // idiom). The schedule is held by value (controller takes ownership).
      // Λ (3×3 sliding-manifold matrix) stays on the static
      // SlidingModeControllerParams per the J-R-CTRL-1-WIRE-smc scope
      // (design-time per plan — built from aero, not envelope-dependent).
      // @req SR-CTL-SMC-SCHED2D-001 Rule #46
      .def(
          "set_schedule",
          [](jihad::gnc::SlidingModeController &c,
             jihad::gnc::SmcScheduler2D schedule) {
            c.set_schedule(std::move(schedule));
          },
          py::arg("schedule"),
          "J-R-CTRL-1-WIRE-smc-pybind — install a Mach × altitude SMC\n"
          "gain schedule (K + Φ + η, 7 scalars per anchor). Pass an\n"
          "empty `SmcScheduler2D()` to revert to the static `p_` path\n"
          "bit-exact (Rule #20 + Rule #24 disable idiom).")
      .def_property_readonly(
          "scheduling_active",
          &jihad::gnc::SlidingModeController::scheduling_active,
          "True iff a non-empty SmcScheduler2D is installed (anchor\n"
          "count > 0). False after construction or after\n"
          "`set_schedule(SmcScheduler2D{})`.");

  // -------------------------------------------------------------------
  // J-R-CTRL-1-WIRE-smc-pybind (2026-06-03) — SmcScheduler2D Python API.
  // -------------------------------------------------------------------
  py::class_<jihad::gnc::SmcGainSet>(mgnc, "SmcGainSet")
      .def(py::init<>(),
           "Default-construct the 7-gain payload (matches the legacy\n"
           "SlidingModeControllerParams scalar defaults).")
      .def_readwrite("K_roll", &jihad::gnc::SmcGainSet::K_roll)
      .def_readwrite("K_pitch", &jihad::gnc::SmcGainSet::K_pitch)
      .def_readwrite("K_yaw", &jihad::gnc::SmcGainSet::K_yaw)
      .def_readwrite("Phi_roll", &jihad::gnc::SmcGainSet::Phi_roll)
      .def_readwrite("Phi_pitch", &jihad::gnc::SmcGainSet::Phi_pitch)
      .def_readwrite("Phi_yaw", &jihad::gnc::SmcGainSet::Phi_yaw)
      .def_readwrite("eta", &jihad::gnc::SmcGainSet::eta);

  py::class_<jihad::gnc::SmcSchedule2DPoint>(mgnc, "SmcSchedule2DPoint")
      .def(py::init<>())
      .def_readwrite("mach", &jihad::gnc::SmcSchedule2DPoint::mach)
      .def_readwrite("altitude_m", &jihad::gnc::SmcSchedule2DPoint::altitude_m)
      .def_readwrite("gains", &jihad::gnc::SmcSchedule2DPoint::gains);

  py::class_<jihad::gnc::SmcScheduler2D>(mgnc, "SmcScheduler2D")
      .def(py::init<>(),
           "Default-construct an EMPTY 2-D scheduler (anchor_count == 0).\n"
           "The disable idiom for SlidingModeController::set_schedule.")
      .def(py::init<std::vector<jihad::Scalar>, std::vector<jihad::Scalar>,
                    std::vector<jihad::gnc::SmcSchedule2DPoint>>(),
           py::arg("mach_axis"), py::arg("altitude_axis"), py::arg("anchors"),
           "Throwing constructor — validates axes + anchors via the\n"
           "inner LqrScheduler2D (Rule #23). Throws LqrSchedule2DError\n"
           "on rejection (empty axis, non-finite anchor, axis unsorted,\n"
           "shape mismatch).")
      .def("gain_at", &jihad::gnc::SmcScheduler2D::gain_at, py::arg("mach"),
           py::arg("altitude_m"),
           "Look up the 7 SMC gains at (mach, altitude_m). Throws on\n"
           "NaN; ±Inf clamps to the edge anchor.")
      .def_property_readonly("kind", &jihad::gnc::SmcScheduler2D::kind,
                             "'smc-2d-grid' — IGainScheduler kind tag.")
      .def_property_readonly("anchor_count",
                             &jihad::gnc::SmcScheduler2D::anchor_count)
      .def_property_readonly("mach_count",
                             &jihad::gnc::SmcScheduler2D::mach_count)
      .def_property_readonly("altitude_count",
                             &jihad::gnc::SmcScheduler2D::altitude_count);

  // -------------------------------------------------------------------
  // H∞ Controller (R3.3.5 — generic LTI shell + LQG/LTR baseline)
  // -------------------------------------------------------------------
  // @req SR-CTL-HINF-001..005
  py::register_exception<jihad::gnc::HInfControllerConfigError>(
      mgnc, "HInfControllerConfigError", PyExc_ValueError);

  py::class_<jihad::gnc::HInfControllerParams>(mgnc, "HInfControllerParams")
      .def(py::init<>())
      .def_property(
          "A_K",
          [](const jihad::gnc::HInfControllerParams &p) -> Eigen::MatrixXd {
            return p.A_K;
          },
          [](jihad::gnc::HInfControllerParams &p,
             const Eigen::Ref<const Eigen::MatrixXd> &v) { p.A_K = v; })
      .def_property(
          "B_K",
          [](const jihad::gnc::HInfControllerParams &p) -> Eigen::MatrixXd {
            return p.B_K;
          },
          [](jihad::gnc::HInfControllerParams &p,
             const Eigen::Ref<const Eigen::MatrixXd> &v) { p.B_K = v; })
      .def_property(
          "C_K",
          [](const jihad::gnc::HInfControllerParams &p) -> Eigen::MatrixXd {
            return p.C_K;
          },
          [](jihad::gnc::HInfControllerParams &p,
             const Eigen::Ref<const Eigen::MatrixXd> &v) { p.C_K = v; })
      .def_property(
          "D_K",
          [](const jihad::gnc::HInfControllerParams &p) -> Eigen::MatrixXd {
            return p.D_K;
          },
          [](jihad::gnc::HInfControllerParams &p,
             const Eigen::Ref<const Eigen::MatrixXd> &v) { p.D_K = v; })
      .def_property(
          "moment_max",
          [](const jihad::gnc::HInfControllerParams &p) -> jihad::Vector3 {
            return p.moment_max;
          },
          [](jihad::gnc::HInfControllerParams &p,
             const Eigen::Ref<const jihad::Vector3> &v) {
            p.moment_max = jihad::Vector3(v);
          })
      .def_static("make_lqg_default",
                  &jihad::gnc::HInfControllerParams::make_lqg_default,
                  py::arg("dt") = 0.01, py::arg("rho") = 100.0,
                  "Build LQG/LTR baseline controller for the canonical\n"
                  "6-state unit-inertia plant. rho is the Doyle-Stein\n"
                  "loop transfer recovery parameter.");

  py::class_<jihad::gnc::HInfController, jihad::gnc::AutopilotBackend,
             std::shared_ptr<jihad::gnc::HInfController>>(mgnc,
                                                          "HInfController")
      .def(py::init<jihad::gnc::HInfControllerParams>(), py::arg("params"),
           "Construct an HInfController from an LTI realisation.\n"
           "Validates A_K square, B_K is n_K x 6, C_K is 3 x n_K,\n"
           "D_K is 3 x 6, finite entries, positive moment_max.")
      .def_property_readonly("controller_order",
                             &jihad::gnc::HInfController::controller_order)
      .def_property_readonly(
          "controller_state",
          [](const jihad::gnc::HInfController &c) -> Eigen::VectorXd {
            return c.controller_state();
          })
      .def_property_readonly(
          "last_unsaturated_command",
          [](const jihad::gnc::HInfController &c) -> jihad::Vector3 {
            return c.last_unsaturated_command();
          })
      .def_property_readonly("params", &jihad::gnc::HInfController::params,
                             py::return_value_policy::reference_internal)
      // J-GS.1.6 — install / replace a 2-D (Mach × altitude) H∞ gain
      // schedule. The H∞ scheduler returns the LTI realisation
      // (A_K, B_K, C_K, D_K) at each grid anchor; the controller's
      // `set_schedule` returns false (NOT throw — Rule #13) when the
      // installed schedule's controller order mismatches the static
      // params (see h_infinity_controller.hpp:148 + 164-165).
      // @req SR-CTL-HINF-GAIN-TABLE-001 Rule #46
      .def(
          "set_schedule",
          [](jihad::gnc::HInfController &c, jihad::gnc::HinfScheduler s)
              -> bool { return c.set_schedule(std::move(s)); },
          py::arg("schedule"),
          "Install a 2-D (Mach × altitude) H∞ gain schedule. Returns\n"
          "False (NOT throw) when the schedule's controller_order does\n"
          "not match the static params (Rule #13 visible mismatch).");

  // -------------------------------------------------------------------
  // Three-loop autopilot (R3.3.8 — Garnell ch. 7)
  // -------------------------------------------------------------------
  // @req SR-CTL-TLP-001, SR-CTL-TLP-002, SR-CTL-TLP-003
  py::class_<jihad::gnc::ThreeLoopAutopilotParams>(mgnc,
                                                   "ThreeLoopAutopilotParams")
      .def(py::init<>())
      .def_readwrite("K_a", &jihad::gnc::ThreeLoopAutopilotParams::K_a)
      .def_readwrite("T_a", &jihad::gnc::ThreeLoopAutopilotParams::T_a)
      .def_readwrite("K_i_a", &jihad::gnc::ThreeLoopAutopilotParams::K_i_a)
      .def_readwrite("accel_int_clamp",
                     &jihad::gnc::ThreeLoopAutopilotParams::accel_int_clamp)
      .def_readwrite("q_cmd_max",
                     &jihad::gnc::ThreeLoopAutopilotParams::q_cmd_max)
      .def_readwrite(
          "accel_authority_qbar_coeff",
          &jihad::gnc::ThreeLoopAutopilotParams::accel_authority_qbar_coeff)
      .def_readwrite(
          "accel_authority_floor_mps2",
          &jihad::gnc::ThreeLoopAutopilotParams::accel_authority_floor_mps2)
      .def_readwrite("K_q", &jihad::gnc::ThreeLoopAutopilotParams::K_q)
      .def_readwrite("K_d", &jihad::gnc::ThreeLoopAutopilotParams::K_d)
      .def_readwrite("K_roll", &jihad::gnc::ThreeLoopAutopilotParams::K_roll)
      .def_property(
          "moment_max",
          [](const jihad::gnc::ThreeLoopAutopilotParams &p) -> jihad::Vector3 {
            return p.moment_max;
          },
          [](jihad::gnc::ThreeLoopAutopilotParams &p,
             const Eigen::Ref<const jihad::Vector3> &v) {
            p.moment_max = jihad::Vector3(v);
          })
      .def_readwrite("default_dt",
                     &jihad::gnc::ThreeLoopAutopilotParams::default_dt);

  py::class_<jihad::gnc::ThreeLoopAutopilot, jihad::gnc::AutopilotBackend,
             std::shared_ptr<jihad::gnc::ThreeLoopAutopilot>>(
      mgnc, "ThreeLoopAutopilot")
      .def(py::init<jihad::gnc::ThreeLoopAutopilotParams>(),
           py::arg("params") = jihad::gnc::ThreeLoopAutopilotParams{},
           "Construct a Garnell three-loop missile autopilot.")
      .def_property_readonly("params", &jihad::gnc::ThreeLoopAutopilot::params,
                             py::return_value_policy::reference_internal)
      .def_property_readonly(
          "accel_integrator",
          [](const jihad::gnc::ThreeLoopAutopilot &a) -> jihad::Vector3 {
            return a.accel_integrator();
          })
      .def_property_readonly(
          "last_accel_error",
          [](const jihad::gnc::ThreeLoopAutopilot &a) -> jihad::Vector3 {
            return a.last_accel_error();
          })
      // J-GS.1.6 — install / replace a 2-D (Mach × altitude) Garnell three-
      // loop gain schedule for runtime bilinear interpolation of
      // (K_a, T_a, K_i_a, K_q, K_d, K_roll, moment_max). Pass a default-
      // constructed `ThreeLoopScheduler()` to disable. Mutually exclusive
      // with `set_schedule_q_normalised` — calling either replaces the
      // other (see three_loop_autopilot.hpp:138-158 mutual-exclusion note).
      // @req SR-CTL-TLP-GAIN-TABLE-001 Rule #46
      .def(
          "set_schedule",
          [](jihad::gnc::ThreeLoopAutopilot &a,
             jihad::gnc::ThreeLoopScheduler s) {
            a.set_schedule(std::move(s));
          },
          py::arg("schedule"),
          "Install a 2-D (Mach × altitude) three-loop gain schedule\n"
          "(classical Garnell representation).")
      // J-GS.QNORM.B — q-normalised variant (Rule #14 sibling) for the
      // wide-envelope cruise / SAM / SRBM / HGV archetypes documented in
      // DEPRECATIONS.yaml::three-loop-scheduler-classical-for-wide-envelope.
      .def(
          "set_schedule_q_normalised",
          [](jihad::gnc::ThreeLoopAutopilot &a,
             jihad::gnc::QNormalisedThreeLoopScheduler s) {
            a.set_schedule_q_normalised(std::move(s));
          },
          py::arg("schedule"),
          "Install a q-normalised 2-D three-loop gain schedule (wide-\n"
          "envelope archetypes — DEPRECATIONS.yaml entry).");

  // -------------------------------------------------------------------
  // INDI autopilot (R3.3.7 — Sieberling 2010)
  // -------------------------------------------------------------------
  // @req SR-CTL-INDI-001, SR-CTL-INDI-002, SR-CTL-INDI-003
  py::class_<jihad::gnc::IndiAutopilotParams>(mgnc, "IndiAutopilotParams")
      .def(py::init<>())
      .def_property(
          "control_effectiveness",
          [](const jihad::gnc::IndiAutopilotParams &p) -> jihad::Matrix3 {
            return p.control_effectiveness;
          },
          [](jihad::gnc::IndiAutopilotParams &p,
             const Eigen::Ref<const jihad::Matrix3> &G) {
            p.control_effectiveness = jihad::Matrix3(G);
          })
      .def_readwrite("g_pinv_damping",
                     &jihad::gnc::IndiAutopilotParams::g_pinv_damping)
      .def_readwrite("omega_dot_cutoff_hz",
                     &jihad::gnc::IndiAutopilotParams::omega_dot_cutoff_hz)
      .def_property(
          "moment_max",
          [](const jihad::gnc::IndiAutopilotParams &p) -> jihad::Vector3 {
            return p.moment_max;
          },
          [](jihad::gnc::IndiAutopilotParams &p,
             const Eigen::Ref<const jihad::Vector3> &v) {
            p.moment_max = jihad::Vector3(v);
          })
      .def_readwrite("default_dt", &jihad::gnc::IndiAutopilotParams::default_dt)
      .def_readwrite("throw_on_singular_g",
                     &jihad::gnc::IndiAutopilotParams::throw_on_singular_g);

  py::class_<jihad::gnc::IndiAutopilot, jihad::gnc::AutopilotBackend,
             std::shared_ptr<jihad::gnc::IndiAutopilot>>(mgnc, "IndiAutopilot")
      .def(py::init<jihad::gnc::IndiAutopilotParams>(),
           py::arg("params") = jihad::gnc::IndiAutopilotParams{},
           "Sieberling-Chu-Mulder INDI inner loop.")
      .def_property_readonly("params", &jihad::gnc::IndiAutopilot::params,
                             py::return_value_policy::reference_internal)
      .def(
          "set_control_effectiveness",
          [](jihad::gnc::IndiAutopilot &a,
             const Eigen::Ref<const jihad::Matrix3> &G) {
            a.set_control_effectiveness(jihad::Matrix3(G));
          },
          py::arg("G"))
      .def_property_readonly(
          "filtered_omega",
          [](const jihad::gnc::IndiAutopilot &a) -> jihad::Vector3 {
            return a.filtered_omega();
          })
      .def_property_readonly(
          "last_moment",
          [](const jihad::gnc::IndiAutopilot &a) -> jihad::Vector3 {
            return a.last_moment();
          })
      .def_property_readonly(
          "last_omega_dot_meas",
          [](const jihad::gnc::IndiAutopilot &a) -> jihad::Vector3 {
            return a.last_omega_dot_meas();
          })
      // J-R-CTRL-1-WIRE-indi-pybind (2026-06-03) — install/replace a 2-D
      // (Mach × altitude) INDI control-effectiveness schedule (11 scalars
      // per anchor: G matrix row-major + g_pinv_damping + omega_dot_cutoff_hz).
      // Pass an empty `IndiScheduler2D()` to DISABLE scheduling and revert
      // to the static `p_` path (Rule #24). Schedule held by value; pair
      // with `scheduling_active` to verify the install.
      // **Mutually exclusive** with `set_control_effectiveness(G)`: when a
      // scheduler is installed, compute() OVERWRITES p_.control_effectiveness
      // from the scheduler each tick + a ScopedRestore sentinel restores the
      // construction-time values on exit (the scheduler wins).
      // @req SR-CTL-INDI-SCHED2D-001 Rule #46
      .def(
          "set_schedule",
          [](jihad::gnc::IndiAutopilot &a,
             jihad::gnc::IndiScheduler2D schedule) {
            a.set_schedule(std::move(schedule));
          },
          py::arg("schedule"),
          "J-R-CTRL-1-WIRE-indi-pybind — install a Mach × altitude INDI\n"
          "schedule (G 3×3 row-major + damping + cutoff, 11 scalars per\n"
          "anchor). Pass an empty `IndiScheduler2D()` to revert to the\n"
          "static `p_` path bit-exact (Rule #20 + Rule #24 disable idiom).\n"
          "Mutually exclusive with `set_control_effectiveness(G)` —\n"
          "scheduler wins when both are used.")
      .def_property_readonly(
          "scheduling_active", &jihad::gnc::IndiAutopilot::scheduling_active,
          "True iff a non-empty IndiScheduler2D is installed.");

  // -------------------------------------------------------------------
  // J-R-CTRL-1-WIRE-indi-pybind (2026-06-03) — IndiScheduler2D Python API.
  // -------------------------------------------------------------------
  py::class_<jihad::gnc::IndiGainSet>(mgnc, "IndiGainSet")
      .def(py::init<>(),
           "Default-construct the 11-gain payload (control_effectiveness =\n"
           "Identity, g_pinv_damping = 1e-6, omega_dot_cutoff_hz = 50.0).")
      .def_property(
          "control_effectiveness",
          [](const jihad::gnc::IndiGainSet &g) -> jihad::Matrix3 {
            return g.control_effectiveness;
          },
          [](jihad::gnc::IndiGainSet &g,
             const Eigen::Ref<const jihad::Matrix3> &G) {
            g.control_effectiveness = jihad::Matrix3(G);
          })
      .def_readwrite("g_pinv_damping", &jihad::gnc::IndiGainSet::g_pinv_damping)
      .def_readwrite("omega_dot_cutoff_hz",
                     &jihad::gnc::IndiGainSet::omega_dot_cutoff_hz);

  py::class_<jihad::gnc::IndiSchedule2DPoint>(mgnc, "IndiSchedule2DPoint")
      .def(py::init<>())
      .def_readwrite("mach", &jihad::gnc::IndiSchedule2DPoint::mach)
      .def_readwrite("altitude_m", &jihad::gnc::IndiSchedule2DPoint::altitude_m)
      .def_readwrite("gains", &jihad::gnc::IndiSchedule2DPoint::gains);

  py::class_<jihad::gnc::IndiScheduler2D>(mgnc, "IndiScheduler2D")
      .def(py::init<>(),
           "Default-construct an EMPTY 2-D scheduler (anchor_count == 0).")
      .def(py::init<std::vector<jihad::Scalar>, std::vector<jihad::Scalar>,
                    std::vector<jihad::gnc::IndiSchedule2DPoint>>(),
           py::arg("mach_axis"), py::arg("altitude_axis"), py::arg("anchors"),
           "Throwing constructor — validates axes + anchors via the\n"
           "inner LqrScheduler2D.")
      .def("gain_at", &jihad::gnc::IndiScheduler2D::gain_at, py::arg("mach"),
           py::arg("altitude_m"),
           "Look up the 11 INDI gains at (mach, altitude_m). Throws on NaN.")
      .def_property_readonly("kind", &jihad::gnc::IndiScheduler2D::kind)
      .def_property_readonly("anchor_count",
                             &jihad::gnc::IndiScheduler2D::anchor_count)
      .def_property_readonly("mach_count",
                             &jihad::gnc::IndiScheduler2D::mach_count)
      .def_property_readonly("altitude_count",
                             &jihad::gnc::IndiScheduler2D::altitude_count);

  // -------------------------------------------------------------------
  // L1 Adaptive Controller (R3.3.6 — Hovakimyan & Cao 2010)
  // -------------------------------------------------------------------
  // @req SR-CTL-L1A-001..004
  py::register_exception<jihad::gnc::L1AdaptiveError>(mgnc, "L1AdaptiveError");

  py::class_<jihad::gnc::L1AdaptiveParams>(mgnc, "L1AdaptiveParams")
      .def(py::init<>())
      .def_property(
          "A_m",
          [](const jihad::gnc::L1AdaptiveParams &p) -> Eigen::MatrixXd {
            return p.A_m;
          },
          [](jihad::gnc::L1AdaptiveParams &p,
             const Eigen::Ref<const Eigen::MatrixXd> &A) {
            p.A_m = Eigen::MatrixXd(A);
          })
      .def_property(
          "b",
          [](const jihad::gnc::L1AdaptiveParams &p) -> Eigen::VectorXd {
            return p.b;
          },
          [](jihad::gnc::L1AdaptiveParams &p,
             const Eigen::Ref<const Eigen::VectorXd> &v) {
            p.b = Eigen::VectorXd(v);
          })
      .def_property(
          "c",
          [](const jihad::gnc::L1AdaptiveParams &p) -> Eigen::VectorXd {
            return p.c;
          },
          [](jihad::gnc::L1AdaptiveParams &p,
             const Eigen::Ref<const Eigen::VectorXd> &v) {
            p.c = Eigen::VectorXd(v);
          })
      .def_readwrite("omega_lo", &jihad::gnc::L1AdaptiveParams::omega_lo)
      .def_readwrite("omega_hi", &jihad::gnc::L1AdaptiveParams::omega_hi)
      .def_readwrite("sigma_max", &jihad::gnc::L1AdaptiveParams::sigma_max)
      .def_readwrite("gamma_omega", &jihad::gnc::L1AdaptiveParams::gamma_omega)
      .def_readwrite("gamma_sigma", &jihad::gnc::L1AdaptiveParams::gamma_sigma)
      .def_readwrite("a_s", &jihad::gnc::L1AdaptiveParams::a_s)
      .def_readwrite("omega_c_filter",
                     &jihad::gnc::L1AdaptiveParams::omega_c_filter)
      .def_readwrite("u_max", &jihad::gnc::L1AdaptiveParams::u_max)
      .def_readwrite("default_dt", &jihad::gnc::L1AdaptiveParams::default_dt);

  py::class_<jihad::gnc::L1AdaptiveController>(mgnc, "L1AdaptiveController")
      .def(py::init<jihad::gnc::L1AdaptiveParams>(), py::arg("params"),
           "Hovakimyan & Cao L1 adaptive single-input controller.")
      .def(
          "update",
          [](jihad::gnc::L1AdaptiveController &a,
             const Eigen::Ref<const Eigen::VectorXd> &x, jihad::Scalar r,
             jihad::Scalar t) { return a.update(Eigen::VectorXd(x), r, t); },
          py::arg("x"), py::arg("r"), py::arg("t"))
      // J-R-CTRL-1-WIRE-adaptive-l1-pybind (2026-06-03) — 5-arg update
      // overload that queries the scheduler when active (mirrors the C++
      // surface from J-R-CTRL-1-WIRE-adaptive-l1). The 3-arg legacy
      // overload above stays bit-exact (Rule #20 — callers without
      // (mach, alt) get the static `p_` even when a scheduler is installed).
      .def(
          "update",
          [](jihad::gnc::L1AdaptiveController &a,
             const Eigen::Ref<const Eigen::VectorXd> &x, jihad::Scalar r,
             jihad::Scalar t, jihad::Scalar mach, jihad::Scalar altitude_m) {
            return a.update(Eigen::VectorXd(x), r, t, mach, altitude_m);
          },
          py::arg("x"), py::arg("r"), py::arg("t"), py::arg("mach"),
          py::arg("altitude_m"),
          "J-R-CTRL-1-WIRE-adaptive-l1-pybind — 5-arg update that queries\n"
          "the live L1AdaptiveScheduler2D each tick when active. Empty\n"
          "scheduler ⇒ 5-arg path bit-exact with 3-arg path.")
      .def("reset", &jihad::gnc::L1AdaptiveController::reset)
      .def_property_readonly("omega_hat",
                             &jihad::gnc::L1AdaptiveController::omega_hat)
      .def_property_readonly("sigma_hat",
                             &jihad::gnc::L1AdaptiveController::sigma_hat)
      .def_property_readonly("u_filtered",
                             &jihad::gnc::L1AdaptiveController::u_filtered)
      .def_property_readonly(
          "x_hat",
          [](const jihad::gnc::L1AdaptiveController &a) -> Eigen::VectorXd {
            return a.x_hat();
          })
      .def_property_readonly("params",
                             &jihad::gnc::L1AdaptiveController::params,
                             py::return_value_policy::reference_internal)
      // J-R-CTRL-1-WIRE-adaptive-l1-pybind (2026-06-03) — install/replace a
      // 2-D (Mach × altitude) L1-Adaptive operator-tunable subset scheduler
      // (6 scalars per anchor: omega_lo/hi + sigma_max + gamma_{omega,sigma}
      // + omega_c_filter). Pass an empty `L1AdaptiveScheduler2D()` to
      // DISABLE scheduling and revert to the static `p_` path (Rule #24).
      // A_m + b + c + a_s + u_max + default_dt stay on the static
      // L1AdaptiveParams (cached Lyapunov P_ + DC-gain k_g_ depend on them,
      // so they're design-time per the J-R-CTRL-1-WIRE-adaptive-l1 scope).
      // @req SR-CTL-L1A-SCHED2D-001 Rule #46
      .def(
          "set_schedule",
          [](jihad::gnc::L1AdaptiveController &c,
             jihad::gnc::L1AdaptiveScheduler2D schedule) {
            c.set_schedule(std::move(schedule));
          },
          py::arg("schedule"),
          "J-R-CTRL-1-WIRE-adaptive-l1-pybind — install a Mach × altitude\n"
          "L1 operator-tunable subset schedule (6 scalars per anchor).\n"
          "Pass an empty `L1AdaptiveScheduler2D()` to revert to the static\n"
          "`p_` path bit-exact (Rule #20 + Rule #24 disable idiom).")
      .def_property_readonly(
          "scheduling_active",
          &jihad::gnc::L1AdaptiveController::scheduling_active,
          "True iff a non-empty L1AdaptiveScheduler2D is installed.");

  // -------------------------------------------------------------------
  // J-R-CTRL-1-WIRE-adaptive-l1-pybind (2026-06-03) — L1AdaptiveScheduler2D.
  // -------------------------------------------------------------------
  py::class_<jihad::gnc::L1AdaptiveGainSet>(mgnc, "L1AdaptiveGainSet")
      .def(py::init<>(),
           "Default-construct the 6-gain payload (matches the legacy\n"
           "L1AdaptiveParams scalar defaults).")
      .def_readwrite("omega_lo", &jihad::gnc::L1AdaptiveGainSet::omega_lo)
      .def_readwrite("omega_hi", &jihad::gnc::L1AdaptiveGainSet::omega_hi)
      .def_readwrite("sigma_max", &jihad::gnc::L1AdaptiveGainSet::sigma_max)
      .def_readwrite("gamma_omega", &jihad::gnc::L1AdaptiveGainSet::gamma_omega)
      .def_readwrite("gamma_sigma", &jihad::gnc::L1AdaptiveGainSet::gamma_sigma)
      .def_readwrite("omega_c_filter",
                     &jihad::gnc::L1AdaptiveGainSet::omega_c_filter);

  py::class_<jihad::gnc::L1AdaptiveSchedule2DPoint>(mgnc,
                                                    "L1AdaptiveSchedule2DPoint")
      .def(py::init<>())
      .def_readwrite("mach", &jihad::gnc::L1AdaptiveSchedule2DPoint::mach)
      .def_readwrite("altitude_m",
                     &jihad::gnc::L1AdaptiveSchedule2DPoint::altitude_m)
      .def_readwrite("gains", &jihad::gnc::L1AdaptiveSchedule2DPoint::gains);

  py::class_<jihad::gnc::L1AdaptiveScheduler2D>(mgnc, "L1AdaptiveScheduler2D")
      .def(py::init<>(),
           "Default-construct an EMPTY 2-D scheduler (anchor_count == 0).")
      .def(py::init<std::vector<jihad::Scalar>, std::vector<jihad::Scalar>,
                    std::vector<jihad::gnc::L1AdaptiveSchedule2DPoint>>(),
           py::arg("mach_axis"), py::arg("altitude_axis"), py::arg("anchors"),
           "Throwing constructor — validates axes + anchors via the\n"
           "inner LqrScheduler2D.")
      .def("gain_at", &jihad::gnc::L1AdaptiveScheduler2D::gain_at,
           py::arg("mach"), py::arg("altitude_m"),
           "Look up the 6 L1 gains at (mach, altitude_m). Throws on NaN.")
      .def_property_readonly("kind", &jihad::gnc::L1AdaptiveScheduler2D::kind)
      .def_property_readonly("anchor_count",
                             &jihad::gnc::L1AdaptiveScheduler2D::anchor_count)
      .def_property_readonly("mach_count",
                             &jihad::gnc::L1AdaptiveScheduler2D::mach_count)
      .def_property_readonly(
          "altitude_count", &jihad::gnc::L1AdaptiveScheduler2D::altitude_count);

  mgnc.def(
      "quat_error_axis",
      [](const Eigen::Ref<const jihad::Vector4> &q_cmd,
         const Eigen::Ref<const jihad::Vector4> &q_meas) {
        return jihad::gnc::quat_error_axis(jihad::Vector4(q_cmd),
                                           jihad::Vector4(q_meas));
      },
      py::arg("q_cmd"), py::arg("q_meas"));

  // ----- Allocation -----
  py::enum_<jihad::gnc::FinLayout>(mgnc, "FinLayout")
      .value("X", jihad::gnc::FinLayout::X)
      .value("Plus", jihad::gnc::FinLayout::Plus);
  py::enum_<jihad::gnc::FinLocation>(mgnc, "FinLocation")
      .value("Tail", jihad::gnc::FinLocation::Tail)
      .value("Canard", jihad::gnc::FinLocation::Canard)
      .value("Both", jihad::gnc::FinLocation::Both);

  py::class_<jihad::gnc::VirtualFins>(mgnc, "VirtualFins")
      .def(py::init<>())
      .def_readwrite("delta_pitch", &jihad::gnc::VirtualFins::delta_pitch)
      .def_readwrite("delta_yaw", &jihad::gnc::VirtualFins::delta_yaw)
      .def_readwrite("delta_roll", &jihad::gnc::VirtualFins::delta_roll);

  mgnc.def(
      "forward_mix",
      [](const Eigen::Ref<const jihad::Vector4> &fins,
         jihad::gnc::FinLayout l) {
        return jihad::gnc::forward_mix(jihad::Vector4(fins), l);
      },
      py::arg("fins"), py::arg("layout") = jihad::gnc::FinLayout::X);
  mgnc.def("inverse_mix", &jihad::gnc::inverse_mix, py::arg("delta_pitch"),
           py::arg("delta_yaw"), py::arg("delta_roll"),
           py::arg("layout") = jihad::gnc::FinLayout::X);
  mgnc.def(
      "moments_to_virtual_deflections",
      [](const Eigen::Ref<const jihad::Vector3> &M, double q_dyn, double s_ref,
         double d_ref, double cm_d, double cn_d, double cl_d) {
        return jihad::gnc::moments_to_virtual_deflections(
            jihad::Vector3(M), q_dyn, s_ref, d_ref, cm_d, cn_d, cl_d);
      },
      py::arg("moment_body"), py::arg("q_dyn"), py::arg("s_ref"),
      py::arg("d_ref"), py::arg("cm_delta"), py::arg("cn_delta"),
      py::arg("cl_delta"));

  py::class_<jihad::gnc::ActuatorAllocator,
             std::shared_ptr<jihad::gnc::ActuatorAllocator>>(
      mgnc, "ActuatorAllocator")
      .def("allocate", &jihad::gnc::ActuatorAllocator::allocate,
           py::arg("ctrl"), py::arg("nav"))
      .def_property_readonly("name", &jihad::gnc::ActuatorAllocator::name);

  py::class_<jihad::gnc::BallisticPassthroughAllocator,
             jihad::gnc::ActuatorAllocator,
             std::shared_ptr<jihad::gnc::BallisticPassthroughAllocator>>(
      mgnc, "BallisticPassthroughAllocator")
      .def(py::init([](const Eigen::Ref<const jihad::Vector4> &fins) {
             return std::make_shared<jihad::gnc::BallisticPassthroughAllocator>(
                 jihad::Vector4(fins));
           }),
           py::arg("fixed_deflections"));

  // FinAllocatorParams — scalar/enum fields via def_readwrite; the four
  // Vector4 fields (delta_min/max/trim/scale) via def_property to dodge the
  // Eigen fixed-size alignment foot-gun (Rule #23 — same pattern as
  // SdreControllerParams / LqrControllerParams). A raw def_readwrite on an
  // aligned Eigen member segfaults on assignment from Python (J-FINALLOC-UI
  // 2026-07-10 — the latent bug never fired because the factory never wrote
  // these fields until the operator fin-trim/scale knobs were wired).
  py::class_<jihad::gnc::FinAllocatorParams>(mgnc, "FinAllocatorParams")
      .def(py::init<>())
      .def_readwrite("layout", &jihad::gnc::FinAllocatorParams::layout)
      .def_readwrite("location", &jihad::gnc::FinAllocatorParams::location)
      .def_readwrite("s_ref", &jihad::gnc::FinAllocatorParams::s_ref)
      .def_readwrite("d_ref", &jihad::gnc::FinAllocatorParams::d_ref)
      .def_readwrite("cm_delta", &jihad::gnc::FinAllocatorParams::cm_delta)
      .def_readwrite("cn_delta", &jihad::gnc::FinAllocatorParams::cn_delta)
      .def_readwrite("cl_delta", &jihad::gnc::FinAllocatorParams::cl_delta)
      .def_property(
          "delta_min",
          [](const jihad::gnc::FinAllocatorParams &p) { return p.delta_min; },
          [](jihad::gnc::FinAllocatorParams &p,
             const Eigen::Ref<const jihad::Vector4> &v) {
            p.delta_min = jihad::Vector4(v);
          })
      .def_property(
          "delta_max",
          [](const jihad::gnc::FinAllocatorParams &p) { return p.delta_max; },
          [](jihad::gnc::FinAllocatorParams &p,
             const Eigen::Ref<const jihad::Vector4> &v) {
            p.delta_max = jihad::Vector4(v);
          })
      .def_property(
          "delta_trim",
          [](const jihad::gnc::FinAllocatorParams &p) { return p.delta_trim; },
          [](jihad::gnc::FinAllocatorParams &p,
             const Eigen::Ref<const jihad::Vector4> &v) {
            p.delta_trim = jihad::Vector4(v);
          })
      .def_property(
          "delta_scale",
          [](const jihad::gnc::FinAllocatorParams &p) { return p.delta_scale; },
          [](jihad::gnc::FinAllocatorParams &p,
             const Eigen::Ref<const jihad::Vector4> &v) {
            p.delta_scale = jihad::Vector4(v);
          })
      .def_readwrite("q_dyn_floor",
                     &jihad::gnc::FinAllocatorParams::q_dyn_floor);

  py::class_<jihad::gnc::FinAllocator, jihad::gnc::ActuatorAllocator,
             std::shared_ptr<jihad::gnc::FinAllocator>>(mgnc, "FinAllocator")
      .def(py::init<jihad::gnc::FinAllocatorParams>(), py::arg("params"));

  py::class_<jihad::gnc::TVCAllocatorParams>(mgnc, "TVCAllocatorParams")
      .def(py::init<>())
      .def_readwrite("L_tvc", &jihad::gnc::TVCAllocatorParams::L_tvc)
      .def_readwrite("gimbal_max_rad",
                     &jihad::gnc::TVCAllocatorParams::gimbal_max_rad)
      .def_readwrite("thrust_floor",
                     &jihad::gnc::TVCAllocatorParams::thrust_floor);

  py::class_<jihad::gnc::TVCAllocator, jihad::gnc::ActuatorAllocator,
             std::shared_ptr<jihad::gnc::TVCAllocator>>(mgnc, "TVCAllocator")
      .def(py::init<jihad::gnc::TVCAllocatorParams>(), py::arg("params"));

  py::class_<jihad::gnc::RCSAllocatorParams>(mgnc, "RCSAllocatorParams")
      .def(py::init<>())
      .def_readwrite("n_thrusters",
                     &jihad::gnc::RCSAllocatorParams::n_thrusters)
      .def_readwrite("moment_per_thruster_Nm",
                     &jihad::gnc::RCSAllocatorParams::moment_per_thruster_Nm)
      .def_readwrite("deadband_Nm",
                     &jihad::gnc::RCSAllocatorParams::deadband_Nm);

  py::class_<jihad::gnc::RCSAllocator, jihad::gnc::ActuatorAllocator,
             std::shared_ptr<jihad::gnc::RCSAllocator>>(mgnc, "RCSAllocator")
      .def(py::init<jihad::gnc::RCSAllocatorParams>(), py::arg("params"));

  py::class_<jihad::gnc::BlenderParams>(mgnc, "BlenderParams")
      .def(py::init<>())
      .def_readwrite("q_low_pa", &jihad::gnc::BlenderParams::q_low_pa)
      .def_readwrite("q_high_pa", &jihad::gnc::BlenderParams::q_high_pa);

  py::class_<jihad::gnc::BlendedAllocator, jihad::gnc::ActuatorAllocator,
             std::shared_ptr<jihad::gnc::BlendedAllocator>>(mgnc,
                                                            "BlendedAllocator")
      .def(py::init<std::shared_ptr<jihad::gnc::FinAllocator>,
                    std::shared_ptr<jihad::gnc::TVCAllocator>,
                    std::shared_ptr<jihad::gnc::RCSAllocator>,
                    jihad::gnc::BlenderParams>(),
           py::arg("fin"), py::arg("tvc"), py::arg("rcs"),
           py::arg("params") = jihad::gnc::BlenderParams{});

  py::class_<jihad::gnc::AllocatorPhaseRange>(mgnc, "AllocatorPhaseRange")
      .def(py::init([](int low, int high,
                       std::shared_ptr<jihad::gnc::ActuatorAllocator> a) {
             return jihad::gnc::AllocatorPhaseRange{low, high, std::move(a)};
           }),
           py::arg("low"), py::arg("high"), py::arg("allocator"));

  py::class_<jihad::gnc::PhaseDrivenAllocator, jihad::gnc::ActuatorAllocator,
             std::shared_ptr<jihad::gnc::PhaseDrivenAllocator>>(
      mgnc, "PhaseDrivenAllocator")
      .def(py::init<std::vector<jihad::gnc::AllocatorPhaseRange>,
                    std::shared_ptr<jihad::gnc::ActuatorAllocator>>(),
           py::arg("schedule"), py::arg("fallback"));

  // ======================================================================
  // R3.6.3 — Seeker dynamics submodule
  // @req SR-SEE-001..004
  // ======================================================================
  auto mseeker = m.def_submodule(
      "seeker",
      "Tactical seeker dynamics: IR / RF-active / RF-semi-active / "
      "Optical / Multispectral with FOV, range, SNR, and LOS-rate models.");

  py::enum_<jihad::gnc::SeekerKind>(mseeker, "SeekerKind")
      .value("IR", jihad::gnc::SeekerKind::IR)
      .value("RFActive", jihad::gnc::SeekerKind::RFActive)
      .value("RFSemiActive", jihad::gnc::SeekerKind::RFSemiActive)
      .value("Optical", jihad::gnc::SeekerKind::Optical)
      .value("Multispectral", jihad::gnc::SeekerKind::Multispectral);

  mseeker.def("seeker_kind_name", &jihad::gnc::seeker_kind_name,
              py::arg("kind"));

  py::class_<jihad::gnc::SeekerSpec>(mseeker, "SeekerSpec")
      .def(py::init<>())
      .def_readwrite("kind", &jihad::gnc::SeekerSpec::kind)
      .def_readwrite("fov_half_angle_rad",
                     &jihad::gnc::SeekerSpec::fov_half_angle_rad)
      .def_readwrite("boresight_az_rad",
                     &jihad::gnc::SeekerSpec::boresight_az_rad)
      .def_readwrite("boresight_el_rad",
                     &jihad::gnc::SeekerSpec::boresight_el_rad)
      .def_readwrite("min_range_m", &jihad::gnc::SeekerSpec::min_range_m)
      .def_readwrite("max_range_m", &jihad::gnc::SeekerSpec::max_range_m)
      .def_readwrite("snr_threshold_db",
                     &jihad::gnc::SeekerSpec::snr_threshold_db)
      .def_readwrite("snr_saturation_db",
                     &jihad::gnc::SeekerSpec::snr_saturation_db)
      .def_readwrite("reference_range_m",
                     &jihad::gnc::SeekerSpec::reference_range_m)
      .def_readwrite("nominal_snr_db", &jihad::gnc::SeekerSpec::nominal_snr_db)
      .def_readwrite("range_snr_exponent",
                     &jihad::gnc::SeekerSpec::range_snr_exponent)
      .def_readwrite("arw_sigma_rad", &jihad::gnc::SeekerSpec::arw_sigma_rad)
      .def_readwrite("bias_sigma_rad", &jihad::gnc::SeekerSpec::bias_sigma_rad)
      .def_readwrite("daylight_zenith_max_rad",
                     &jihad::gnc::SeekerSpec::daylight_zenith_max_rad)
      // J-R7.CH8.4 — gimbal stabilisation for the post-run report gate (the
      // SAME envelope the live SeekerLosModel gates on). build_seeker_spec
      // sets is_gimballed + gimbal.dynamics.angle_limit_rad when authored.
      .def_readwrite("is_gimballed", &jihad::gnc::SeekerSpec::is_gimballed)
      .def_readwrite("gimbal", &jihad::gnc::SeekerSpec::gimbal);

  py::class_<jihad::gnc::SeekerInputs>(mseeker, "SeekerInputs")
      .def(py::init<>())
      .def_readwrite("vehicle", &jihad::gnc::SeekerInputs::vehicle)
      .def_readwrite("target", &jihad::gnc::SeekerInputs::target)
      .def_property(
          "arw_body",
          [](const jihad::gnc::SeekerInputs &s) -> jihad::Vector3 {
            return s.arw_body;
          },
          [](jihad::gnc::SeekerInputs &s,
             const Eigen::Ref<const jihad::Vector3> &v) { s.arw_body = v; })
      .def_property(
          "bias_body",
          [](const jihad::gnc::SeekerInputs &s) -> jihad::Vector3 {
            return s.bias_body;
          },
          [](jihad::gnc::SeekerInputs &s,
             const Eigen::Ref<const jihad::Vector3> &v) { s.bias_body = v; })
      .def_readwrite("sun_zenith_rad",
                     &jihad::gnc::SeekerInputs::sun_zenith_rad)
      .def_readwrite("illuminator_on",
                     &jihad::gnc::SeekerInputs::illuminator_on)
      .def_readwrite("countermeasure",
                     &jihad::gnc::SeekerInputs::countermeasure)
      // J-R7.CH8.5 — smoke obscuration for the post-run report gate (the SAME
      // Beer-Lambert LOS integral the live SeekerLosModel::transmits uses).
      .def_readwrite("smoke_screens", &jihad::gnc::SeekerInputs::smoke_screens)
      .def_readwrite("t_now_s", &jihad::gnc::SeekerInputs::t_now_s)
      .def_readwrite("smoke_integration_step_m",
                     &jihad::gnc::SeekerInputs::smoke_integration_step_m);

  py::enum_<jihad::gnc::SeekerMeasurement::FailReason>(mseeker,
                                                       "SeekerFailReason")
      .value("None", jihad::gnc::SeekerMeasurement::FailReason::None)
      .value("OutOfFov", jihad::gnc::SeekerMeasurement::FailReason::OutOfFov)
      .value("OutOfRange",
             jihad::gnc::SeekerMeasurement::FailReason::OutOfRange)
      .value("SnrTooLow", jihad::gnc::SeekerMeasurement::FailReason::SnrTooLow)
      .value("IlluminatorOff",
             jihad::gnc::SeekerMeasurement::FailReason::IlluminatorOff)
      .value("Jammed", jihad::gnc::SeekerMeasurement::FailReason::Jammed)
      .value("DaylightFailure",
             jihad::gnc::SeekerMeasurement::FailReason::DaylightFailure);

  mseeker.def("fail_reason_label", &jihad::gnc::fail_reason_label,
              py::arg("reason"));

  py::class_<jihad::gnc::SeekerMeasurement>(mseeker, "SeekerMeasurement")
      .def_readonly("locked", &jihad::gnc::SeekerMeasurement::locked)
      .def_property_readonly(
          "los_unit_body",
          [](const jihad::gnc::SeekerMeasurement &m) -> jihad::Vector3 {
            return m.los_unit_body;
          })
      .def_property_readonly(
          "los_rate_body_dps",
          [](const jihad::gnc::SeekerMeasurement &m) -> jihad::Vector3 {
            return m.los_rate_body_dps;
          })
      .def_readonly("range_m", &jihad::gnc::SeekerMeasurement::range_m)
      .def_readonly("snr_db", &jihad::gnc::SeekerMeasurement::snr_db)
      .def_readonly("p_lock", &jihad::gnc::SeekerMeasurement::p_lock)
      .def_readonly("fail_reason", &jihad::gnc::SeekerMeasurement::fail_reason);

  py::class_<jihad::gnc::SeekerModel>(mseeker, "SeekerModel")
      .def(py::init<>())
      .def("measure", &jihad::gnc::SeekerModel::measure, py::arg("spec"),
           py::arg("inputs"));

  mseeker.def("p_lock_from_snr", &jihad::gnc::SeekerModel::p_lock_from_snr,
              py::arg("snr_db"), py::arg("threshold_db"),
              py::arg("saturation_db"));
  mseeker.def("snr_db_at_range", &jihad::gnc::SeekerModel::snr_db_at_range,
              py::arg("nominal_snr_db"), py::arg("reference_range_m"),
              py::arg("range_m"), py::arg("exponent"));
  mseeker.def(
      "in_fov",
      [](const Eigen::Ref<const jihad::Vector3> &los_body, double az, double el,
         double fov) {
        return jihad::gnc::SeekerModel::in_fov(jihad::Vector3(los_body), az, el,
                                               fov);
      },
      py::arg("los_body"), py::arg("boresight_az_rad"),
      py::arg("boresight_el_rad"), py::arg("fov_half_angle_rad"));
  mseeker.def(
      "los_rate_body",
      [](const Eigen::Ref<const jihad::Vector3> &rel_pos_body,
         const Eigen::Ref<const jihad::Vector3> &rel_vel_body)
          -> jihad::Vector3 {
        return jihad::gnc::SeekerModel::los_rate_body(
            jihad::Vector3(rel_pos_body), jihad::Vector3(rel_vel_body));
      },
      py::arg("rel_pos_body"), py::arg("rel_vel_body"));

  // ======================================================================
  // Simulator submodule (Phase 4)
  // ======================================================================
  auto msim = m.def_submodule("sim", "End-to-end 6-DOF rocket simulator.");

  // R3.14 — Outcome of a live tuning overlay reload.
  py::class_<jihad::sim::ReloadResult>(msim, "ReloadResult")
      .def(py::init<>())
      .def_readonly("applied", &jihad::sim::ReloadResult::applied)
      .def_readonly("skipped", &jihad::sim::ReloadResult::skipped)
      .def_readonly("tuning_version", &jihad::sim::ReloadResult::tuning_version)
      .def("__repr__", [](const jihad::sim::ReloadResult &r) {
        return "<ReloadResult applied=" + std::to_string(r.applied) +
               " skipped=" + std::to_string(r.skipped) +
               " version=" + std::to_string(r.tuning_version) + ">";
      });

  py::class_<jihad::sim::SeparationDeviceConfig>(msim, "SeparationDeviceConfig")
      .def(py::init<>())
      .def_readwrite("stage_index",
                     &jihad::sim::SeparationDeviceConfig::stage_index)
      .def_readwrite("thruster_count",
                     &jihad::sim::SeparationDeviceConfig::thruster_count)
      .def_readwrite("force_per_thruster_n",
                     &jihad::sim::SeparationDeviceConfig::force_per_thruster_N)
      .def_readwrite("duration_s",
                     &jihad::sim::SeparationDeviceConfig::duration_s)
      .def_readwrite("axial_cant_deg",
                     &jihad::sim::SeparationDeviceConfig::axial_cant_deg)
      .def_readwrite(
          "ring_station_from_nose_m",
          &jihad::sim::SeparationDeviceConfig::ring_station_from_nose_m)
      .def_readwrite("ring_radius_m",
                     &jihad::sim::SeparationDeviceConfig::ring_radius_m)
      .def_readwrite("clocking_offset_deg",
                     &jihad::sim::SeparationDeviceConfig::clocking_offset_deg);

  py::class_<jihad::sim::SimConfig>(msim, "SimConfig")
      .def(py::init<>())
      .def_readwrite("dt", &jihad::sim::SimConfig::dt)
      .def_readwrite("duration", &jihad::sim::SimConfig::duration)
      .def_readwrite("history_min_dt", &jihad::sim::SimConfig::history_min_dt)
      .def_readwrite("log_history", &jihad::sim::SimConfig::log_history)
      .def_readwrite("stop_on_ground_impact",
                     &jihad::sim::SimConfig::stop_on_ground_impact)
      .def_readwrite("stop_on_descending_altitude_shell",
                     &jihad::sim::SimConfig::stop_on_descending_altitude_shell)
      .def_readwrite("descending_altitude_shell_hae_m",
                     &jihad::sim::SimConfig::descending_altitude_shell_hae_m)
      .def_readwrite(
          "descending_altitude_shell_min_time_s",
          &jihad::sim::SimConfig::descending_altitude_shell_min_time_s)
      .def_readwrite("ground_altitude_m",
                     &jihad::sim::SimConfig::ground_altitude_m)
      .def_readwrite("ground_altitude_hae_m",
                     &jihad::sim::SimConfig::ground_altitude_hae_m)
      .def_readwrite("ground_altitude_hae_provider",
                     &jihad::sim::SimConfig::ground_altitude_hae_provider)
      .def_readwrite("launch_altitude_m",
                     &jihad::sim::SimConfig::launch_altitude_m)
      .def_readwrite("separation_devices",
                     &jihad::sim::SimConfig::separation_devices)
      .def_readwrite("reference_separation_pulse_enabled",
                     &jihad::sim::SimConfig::reference_separation_pulse_enabled)
      .def_readwrite("reference_compatibility_authorized",
                     &jihad::sim::SimConfig::reference_compatibility_authorized)
      .def_readwrite("reference_separation_pulse_start_s",
                     &jihad::sim::SimConfig::reference_separation_pulse_start_s)
      .def_readwrite(
          "reference_separation_pulse_duration_s",
          &jihad::sim::SimConfig::reference_separation_pulse_duration_s)
      .def_property(
          "reference_separation_pulse_force_body_n",
          [](const jihad::sim::SimConfig &c) -> jihad::Vector3 {
            return c.reference_separation_pulse_force_body_N;
          },
          [](jihad::sim::SimConfig &c,
             const Eigen::Ref<const jihad::Vector3> &v) {
            c.reference_separation_pulse_force_body_N = v;
          })
      // R3.8.8 — nose-tip radius (m) for Sutton-Graves in the
      // optional ablation tick. Defaults to 0.05 m.
      .def_readwrite("nose_radius_m", &jihad::sim::SimConfig::nose_radius_m)
      // R3.8.9 — initial spin rate (rad/s) seeded into the live
      // ``spin_omega`` integrator at ``initialize()`` time. Only
      // consulted when ``stabilization_mode == Spin``.
      .def_readwrite("initial_spin_rate_rad_s",
                     &jihad::sim::SimConfig::initial_spin_rate_rad_s)
      // R3.x — G-load envelope ceiling (multiples of g_earth).
      // ``<= 0`` disables the check (legacy behaviour).
      // @req SR-CONS-GLOAD-001
      .def_readwrite("g_load_max", &jihad::sim::SimConfig::g_load_max)
      // Structural-envelope (max-Q) + geofence evaluation limits.
      // A breach is reported and never commands an in-flight phase change.
      // @req SR-CONS-ENVELOPE-001
      .def_readwrite("max_q_pa", &jihad::sim::SimConfig::max_q_pa)
      .def_readwrite("geofence_max_range_m",
                     &jihad::sim::SimConfig::geofence_max_range_m)
      .def_readwrite("geofence_max_altitude_m",
                     &jihad::sim::SimConfig::geofence_max_altitude_m)
      .def_readwrite("geofence_lateral_bound_m",
                     &jihad::sim::SimConfig::geofence_lateral_bound_m)
      .def_readwrite("geofence_reference_heading_rad",
                     &jihad::sim::SimConfig::geofence_reference_heading_rad)
      // Output-divergence simulation-failure policy. True: any divergence
      // fails the simulation. False: finite divergences (max_q /
      // lateral_g) continue to `duration` so the operator watches the
      // limit-cycle unfold; a non-finite state (NaN/Inf) still fails
      // regardless. The warning fires in BOTH modes (Rule #13).
      .def_readwrite("fail_on_output_divergence",
                     &jihad::sim::SimConfig::fail_on_output_divergence)
      // Integrator selector. RK4 is the production default; FixedEuler is
      // debug-only.
      .def_readwrite("integrator_kind", &jihad::sim::SimConfig::integrator_kind)
      .def_readwrite("rk4_continuous_substeps",
                     &jihad::sim::SimConfig::rk4_continuous_substeps)
      .def_readwrite(
          "legacy_output_boundary_propulsion",
          // Internal recovered-source execution contract; not an operator UI
          // or vehicle-catalog field.
          &jihad::sim::SimConfig::legacy_output_boundary_propulsion)
      .def_property(
          "wind_ned",
          [](const jihad::sim::SimConfig &c) -> jihad::Vector3 {
            return c.wind_ned;
          },
          [](jihad::sim::SimConfig &c,
             const Eigen::Ref<const jihad::Vector3> &v) { c.wind_ned = v; });

  // J-R7.11.9 Phase F.9 Session 1 — PayloadTrajectory binding.
  //
  // Exposes the per-payload state to Python so tests + telemetry
  // consumers can read the spawned MIRV/PBV payloads. Read-only
  // (operator tunes deployment via Simulator.set_mirv_*).
  //
  // @req SR-DSN-MULTISTAGE-MIRV-001
  py::class_<jihad::sim::PayloadTrajectory>(msim, "PayloadTrajectory")
      .def(py::init<>())
      .def_readwrite("name", &jihad::sim::PayloadTrajectory::name)
      .def_property(
          "pos_ned",
          [](const jihad::sim::PayloadTrajectory &p) -> jihad::Vector3 {
            return p.pos_ned;
          },
          [](jihad::sim::PayloadTrajectory &p,
             const Eigen::Ref<const jihad::Vector3> &v) { p.pos_ned = v; })
      .def_property(
          "vel_ned",
          [](const jihad::sim::PayloadTrajectory &p) -> jihad::Vector3 {
            return p.vel_ned;
          },
          [](jihad::sim::PayloadTrajectory &p,
             const Eigen::Ref<const jihad::Vector3> &v) { p.vel_ned = v; })
      .def_readwrite("mass", &jihad::sim::PayloadTrajectory::mass)
      .def_readwrite("active", &jihad::sim::PayloadTrajectory::active)
      .def_readwrite("impacted", &jihad::sim::PayloadTrajectory::impacted)
      .def_readwrite("impact_time", &jihad::sim::PayloadTrajectory::impact_time)
      .def_property(
          "impact_pos_ned",
          [](const jihad::sim::PayloadTrajectory &p) -> jihad::Vector3 {
            return p.impact_pos_ned;
          },
          [](jihad::sim::PayloadTrajectory &p,
             const Eigen::Ref<const jihad::Vector3> &v) {
            p.impact_pos_ned = v;
          });

  py::class_<jihad::sim::SimSnapshot>(msim, "SimSnapshot")
      .def(py::init<>())
      .def_readwrite("t", &jihad::sim::SimSnapshot::t)
      .def_readwrite("terminal_interpolated",
                     &jihad::sim::SimSnapshot::terminal_interpolated)
      .def_readwrite("terminal_interpolation_fraction",
                     &jihad::sim::SimSnapshot::terminal_interpolation_fraction)
      .def_property(
          "pos_ned",
          [](const jihad::sim::SimSnapshot &s) -> jihad::Vector3 {
            return s.pos_ned;
          },
          [](jihad::sim::SimSnapshot &s,
             const Eigen::Ref<const jihad::Vector3> &v) { s.pos_ned = v; })
      // J-GEO-ECEF slice 1b-B — ECEF state view (Zero on the flat_ned path).
      .def_property(
          "pos_ecef",
          [](const jihad::sim::SimSnapshot &s) -> jihad::Vector3 {
            return s.pos_ecef;
          },
          [](jihad::sim::SimSnapshot &s,
             const Eigen::Ref<const jihad::Vector3> &v) { s.pos_ecef = v; })
      .def_property(
          "vel_ecef",
          [](const jihad::sim::SimSnapshot &s) -> jihad::Vector3 {
            return s.vel_ecef;
          },
          [](jihad::sim::SimSnapshot &s,
             const Eigen::Ref<const jihad::Vector3> &v) { s.vel_ecef = v; })
      .def_property(
          "vel_ned",
          [](const jihad::sim::SimSnapshot &s) -> jihad::Vector3 {
            return s.vel_ned;
          },
          [](jihad::sim::SimSnapshot &s,
             const Eigen::Ref<const jihad::Vector3> &v) { s.vel_ned = v; })
      .def_property(
          "gravity_ned_m_s2",
          [](const jihad::sim::SimSnapshot &s) -> jihad::Vector3 {
            return s.gravity_ned_m_s2;
          },
          [](jihad::sim::SimSnapshot &s,
             const Eigen::Ref<const jihad::Vector3> &v) {
            s.gravity_ned_m_s2 = v;
          })
      .def_property(
          "quat",
          [](const jihad::sim::SimSnapshot &s) -> jihad::Vector4 {
            return s.quat;
          },
          [](jihad::sim::SimSnapshot &s,
             const Eigen::Ref<const jihad::Vector4> &v) { s.quat = v; })
      .def_property(
          "omega_body",
          [](const jihad::sim::SimSnapshot &s) -> jihad::Vector3 {
            return s.omega_body;
          },
          [](jihad::sim::SimSnapshot &s,
             const Eigen::Ref<const jihad::Vector3> &v) { s.omega_body = v; })
      .def_readwrite("mass", &jihad::sim::SimSnapshot::mass)
      .def_readwrite("mach", &jihad::sim::SimSnapshot::mach)
      .def_readwrite("pressure", &jihad::sim::SimSnapshot::pressure)
      .def_readwrite("dynamic_pressure",
                     &jihad::sim::SimSnapshot::dynamic_pressure)
      .def_readwrite("altitude", &jihad::sim::SimSnapshot::altitude)
      .def_readwrite("geodetic_altitude_m",
                     &jihad::sim::SimSnapshot::geodetic_altitude_m)
      .def_readwrite("altitude_msl_m", &jihad::sim::SimSnapshot::altitude_msl_m)
      .def_readwrite("ground_clearance_m",
                     &jihad::sim::SimSnapshot::ground_clearance_m)
      .def_readwrite("has_geodetic_altitude",
                     &jihad::sim::SimSnapshot::has_geodetic_altitude)
      .def_readwrite("has_altitude_msl",
                     &jihad::sim::SimSnapshot::has_altitude_msl)
      .def_readwrite("density", &jihad::sim::SimSnapshot::density)
      .def_readwrite("temperature", &jihad::sim::SimSnapshot::temperature)
      .def_readwrite("speed_of_sound", &jihad::sim::SimSnapshot::speed_of_sound)
      .def_readwrite("thrust", &jihad::sim::SimSnapshot::thrust)
      .def_readwrite("mass_flow", &jihad::sim::SimSnapshot::mass_flow)
      .def_readwrite("motor_on", &jihad::sim::SimSnapshot::motor_on)
      .def_readwrite("alpha", &jihad::sim::SimSnapshot::alpha)
      .def_readwrite("beta", &jihad::sim::SimSnapshot::beta)
      .def_readwrite("CA", &jihad::sim::SimSnapshot::CA)
      .def_readwrite("CN", &jihad::sim::SimSnapshot::CN)
      .def_readwrite("CM", &jihad::sim::SimSnapshot::CM)
      .def_readwrite("CM_static", &jihad::sim::SimSnapshot::CM_static)
      .def_readwrite("CM_damping", &jihad::sim::SimSnapshot::CM_damping)
      .def_readwrite("CM_control", &jihad::sim::SimSnapshot::CM_control)
      .def_readwrite("CM_reference_transfer",
                     &jihad::sim::SimSnapshot::CM_reference_transfer)
      .def_readwrite("drag_force_n", &jihad::sim::SimSnapshot::drag_force_n)
      .def_property(
          "forces_body",
          [](const jihad::sim::SimSnapshot &s) -> jihad::Vector3 {
            return s.forces_body;
          },
          [](jihad::sim::SimSnapshot &s,
             const Eigen::Ref<const jihad::Vector3> &v) { s.forces_body = v; })
      .def_property(
          "moments_body",
          [](const jihad::sim::SimSnapshot &s) -> jihad::Vector3 {
            return s.moments_body;
          },
          [](jihad::sim::SimSnapshot &s,
             const Eigen::Ref<const jihad::Vector3> &v) { s.moments_body = v; })
      .def_property(
          "separation_device_force_body_n",
          [](const jihad::sim::SimSnapshot &s) -> jihad::Vector3 {
            return s.separation_device_force_body_N;
          },
          [](jihad::sim::SimSnapshot &s,
             const Eigen::Ref<const jihad::Vector3> &v) {
            s.separation_device_force_body_N = v;
          })
      .def_property(
          "separation_device_moment_body_nm",
          [](const jihad::sim::SimSnapshot &s) -> jihad::Vector3 {
            return s.separation_device_moment_body_Nm;
          },
          [](jihad::sim::SimSnapshot &s,
             const Eigen::Ref<const jihad::Vector3> &v) {
            s.separation_device_moment_body_Nm = v;
          })
      .def_readwrite("pitch_inertia_kg_m2",
                     &jihad::sim::SimSnapshot::pitch_inertia_kg_m2)
      .def_property(
          "angular_accel_body_rad_s2",
          [](const jihad::sim::SimSnapshot &s) -> jihad::Vector3 {
            return s.angular_accel_body_rad_s2;
          },
          [](jihad::sim::SimSnapshot &s,
             const Eigen::Ref<const jihad::Vector3> &v) {
            s.angular_accel_body_rad_s2 = v;
          })
      .def_readwrite("pitch_angular_accel_rad_s2",
                     &jihad::sim::SimSnapshot::pitch_angular_accel_rad_s2)
      .def_property(
          "fin_deflections",
          [](const jihad::sim::SimSnapshot &s) -> jihad::Vector4 {
            return s.fin_deflections;
          },
          [](jihad::sim::SimSnapshot &s,
             const Eigen::Ref<const jihad::Vector4> &v) {
            s.fin_deflections = v;
          })
      .def_readwrite("flight_phase", &jihad::sim::SimSnapshot::flight_phase)
      // Phase 10 — saturation telemetry (read-only — set by simulator).
      .def_property_readonly("fin_pos_saturated",
                             [](const jihad::sim::SimSnapshot &s) {
                               return std::vector<bool>(
                                   s.fin_pos_saturated.begin(),
                                   s.fin_pos_saturated.end());
                             })
      .def_property_readonly("fin_rate_saturated",
                             [](const jihad::sim::SimSnapshot &s) {
                               return std::vector<bool>(
                                   s.fin_rate_saturated.begin(),
                                   s.fin_rate_saturated.end());
                             })
      .def_readwrite("any_saturated", &jihad::sim::SimSnapshot::any_saturated)
      .def_readwrite("motor_anomaly", &jihad::sim::SimSnapshot::motor_anomaly)
      // R3.14 — Tuning overlay version stamped at every step.
      .def_readwrite("tuning_version", &jihad::sim::SimSnapshot::tuning_version)
      // J-R7.7.5.24 — StructuralModel diagnostics (Rule #16 wire).
      // @req SR-STR-WIRE-001
      .def_readwrite("structural_enabled",
                     &jihad::sim::SimSnapshot::structural_enabled)
      .def_readwrite("structural_envelope_violated",
                     &jihad::sim::SimSnapshot::structural_envelope_violated)
      .def_readwrite("structural_estimate_advisory",
                     &jihad::sim::SimSnapshot::structural_estimate_advisory)
      .def_readwrite("structural_margin_available",
                     &jihad::sim::SimSnapshot::structural_margin_available)
      .def_readwrite("bending_stress_margin",
                     &jihad::sim::SimSnapshot::bending_stress_margin)
      .def_readwrite("bending_stress_pa",
                     &jihad::sim::SimSnapshot::bending_stress_pa)
      .def_readwrite("axial_stress_pa",
                     &jihad::sim::SimSnapshot::axial_stress_pa)
      .def_readwrite("torsional_shear_pa",
                     &jihad::sim::SimSnapshot::torsional_shear_pa)
      .def_readwrite("combined_von_mises_stress_pa",
                     &jihad::sim::SimSnapshot::combined_von_mises_stress_pa)
      .def_readwrite("structural_wall_thickness_m",
                     &jihad::sim::SimSnapshot::structural_wall_thickness_m)
      .def_readwrite("structural_outer_radius_m",
                     &jihad::sim::SimSnapshot::structural_outer_radius_m)
      .def_readwrite("structural_stage_index",
                     &jihad::sim::SimSnapshot::structural_stage_index)
      // J-R7.11.2 Phase C — Per-stage telemetry (multi-stage runs).
      // @req SR-DSN-MULTISTAGE-TELEMETRY-001
      .def_readwrite("current_stage", &jihad::sim::SimSnapshot::current_stage)
      .def_readwrite("num_stages", &jihad::sim::SimSnapshot::num_stages)
      .def_readwrite("stage_propellant_remaining_kg",
                     &jihad::sim::SimSnapshot::stage_propellant_remaining_kg)
      .def_readwrite("stage_burn_time_remaining_s",
                     &jihad::sim::SimSnapshot::stage_burn_time_remaining_s)
      .def_readwrite("stage_separation_event",
                     &jihad::sim::SimSnapshot::stage_separation_event)
      .def_readwrite("total_separated_mass_kg",
                     &jihad::sim::SimSnapshot::total_separated_mass_kg)
      .def_readwrite("fault_wcet_perturbed_dt_s",
                     &jihad::sim::SimSnapshot::fault_wcet_perturbed_dt_s)
      .def_readwrite("fault_wcet_active",
                     &jihad::sim::SimSnapshot::fault_wcet_active)
      .def_readwrite("fault_wcet_skip_tick",
                     &jihad::sim::SimSnapshot::fault_wcet_skip_tick)
      .def_readwrite("fault_wcet_perturbed_ticks",
                     &jihad::sim::SimSnapshot::fault_wcet_perturbed_ticks)
      .def("to_dict", [](const jihad::sim::SimSnapshot &s) {
        py::dict d;
        d["t"] = s.t;
        d["pos_ned"] = jihad::Vector3(s.pos_ned);
        d["vel_ned"] = jihad::Vector3(s.vel_ned);
        // J-GEO-ECEF slice 1b-B — ECEF state view (Zero on flat_ned).
        d["pos_ecef"] = jihad::Vector3(s.pos_ecef);
        d["vel_ecef"] = jihad::Vector3(s.vel_ecef);
        d["gravity_ned_m_s2"] = jihad::Vector3(s.gravity_ned_m_s2);
        d["quat"] = jihad::Vector4(s.quat);
        d["omega_body"] = jihad::Vector3(s.omega_body);
        d["mass"] = s.mass;
        d["mach"] = s.mach;
        d["pressure"] = s.pressure;
        d["dynamic_pressure"] = s.dynamic_pressure;
        d["altitude"] = s.altitude;
        d["terminal_interpolated"] = s.terminal_interpolated;
        d["terminal_interpolation_fraction"] =
            s.terminal_interpolation_fraction;
        d["geodetic_altitude_m"] = s.geodetic_altitude_m;
        d["altitude_msl_m"] = s.altitude_msl_m;
        d["ground_clearance_m"] = s.ground_clearance_m;
        d["has_geodetic_altitude"] = s.has_geodetic_altitude;
        d["has_altitude_msl"] = s.has_altitude_msl;
        d["density"] = s.density;
        d["temperature"] = s.temperature;
        d["speed_of_sound"] = s.speed_of_sound;
        d["thrust"] = s.thrust;
        d["mass_flow"] = s.mass_flow;
        d["motor_on"] = s.motor_on;
        d["alpha"] = s.alpha;
        d["beta"] = s.beta;
        d["CA"] = s.CA;
        d["CN"] = s.CN;
        d["CM"] = s.CM;
        d["forces_body"] = jihad::Vector3(s.forces_body);
        d["moments_body"] = jihad::Vector3(s.moments_body);
        d["separation_device_force_body_n"] =
            jihad::Vector3(s.separation_device_force_body_N);
        d["separation_device_moment_body_nm"] =
            jihad::Vector3(s.separation_device_moment_body_Nm);
        d["pitch_inertia_kg_m2"] = s.pitch_inertia_kg_m2;
        d["angular_accel_body_rad_s2"] =
            jihad::Vector3(s.angular_accel_body_rad_s2);
        d["pitch_angular_accel_rad_s2"] = s.pitch_angular_accel_rad_s2;
        d["fin_deflections"] = jihad::Vector4(s.fin_deflections);
        d["flight_phase"] = s.flight_phase;
        d["fin_pos_saturated"] = std::vector<bool>(s.fin_pos_saturated.begin(),
                                                   s.fin_pos_saturated.end());
        d["fin_rate_saturated"] = std::vector<bool>(
            s.fin_rate_saturated.begin(), s.fin_rate_saturated.end());
        d["any_saturated"] = s.any_saturated;
        d["motor_anomaly"] = s.motor_anomaly;
        d["fault_wcet_perturbed_dt_s"] = s.fault_wcet_perturbed_dt_s;
        d["fault_wcet_active"] = s.fault_wcet_active;
        d["fault_wcet_skip_tick"] = s.fault_wcet_skip_tick;
        d["fault_wcet_perturbed_ticks"] = s.fault_wcet_perturbed_ticks;
        // J-R7.7.5.24 — structural diagnostics.
        d["structural_enabled"] = s.structural_enabled;
        d["structural_envelope_violated"] = s.structural_envelope_violated;
        d["structural_estimate_advisory"] = s.structural_estimate_advisory;
        d["structural_margin_available"] = s.structural_margin_available;
        d["bending_stress_margin"] = s.bending_stress_margin;
        d["axial_stress_pa"] = s.axial_stress_pa;
        d["bending_stress_pa"] = s.bending_stress_pa;
        d["torsional_shear_pa"] = s.torsional_shear_pa;
        d["combined_von_mises_stress_pa"] =
            s.combined_von_mises_stress_pa;
        d["structural_wall_thickness_m"] = s.structural_wall_thickness_m;
        d["structural_outer_radius_m"] = s.structural_outer_radius_m;
        d["structural_stage_index"] = s.structural_stage_index;
        return d;
      });

  // Verify executable-runtime parity axis. This intentionally uses the
  // shared default factory and emits the exact JSON-compatible projection
  // used by the native/WASM parity runners. It validates the Python↔C++
  // binding boundary; it is not an independent Python physics model.
  msim.def(
      "run_default_parity_trace",
      [](int steps, double dt, const std::vector<double> &command) {
        if (steps <= 0 || steps > 10000) {
          throw py::value_error("steps must be in [1, 10000]");
        }
        if (!std::isfinite(dt) || dt <= 0.0 || dt > 1.0) {
          throw py::value_error("dt must be finite and in (0, 1]");
        }
        if (command.size() != 4) {
          throw py::value_error("command must contain exactly 4 fins");
        }
        for (const double value : command) {
          if (!std::isfinite(value)) {
            throw py::value_error("command values must be finite");
          }
        }

        jihad::sim::SimConfig cfg;
        cfg.dt = dt;
        cfg.duration = 9999.0;
        cfg.history_min_dt = dt;
        cfg.log_history = false;
        cfg.stop_on_ground_impact = false;
        cfg.ground_altitude_m = 0.0;
        auto bundle = jihad::sim::build_default_simulator(cfg);
        const double quarter_turn = std::acos(-1.0) / 4.0;
        bundle.simulator->initialize(
            jihad::Vector3::Zero(), jihad::Vector3(0.0, 0.0, -50.0),
            jihad::Vector4(std::cos(quarter_turn), 0.0, std::sin(quarter_turn),
                           0.0),
            jihad::Vector3::Zero());
        const std::array<jihad::Scalar, 4> fins{command[0], command[1],
                                                command[2], command[3]};

        py::list trace;
        for (int i = 0; i < steps; ++i) {
          bundle.simulator->step(fins);
          const auto s = bundle.simulator->snapshot();
          py::dict row;
          row["t"] = s.t;
          row["posNed"] =
              std::vector<double>{s.pos_ned(0), s.pos_ned(1), s.pos_ned(2)};
          row["velNed"] =
              std::vector<double>{s.vel_ned(0), s.vel_ned(1), s.vel_ned(2)};
          row["quat"] =
              std::vector<double>{s.quat(0), s.quat(1), s.quat(2), s.quat(3)};
          row["omegaBody"] = std::vector<double>{
              s.omega_body(0), s.omega_body(1), s.omega_body(2)};
          row["finDeflections"] =
              std::vector<double>{s.fin_deflections(0), s.fin_deflections(1),
                                  s.fin_deflections(2), s.fin_deflections(3)};
          row["altitude"] = s.altitude;
          row["mass"] = s.mass;
          row["machNumber"] = s.mach;
          row["dynamicPressurePa"] = s.dynamic_pressure;
          row["thrust"] = s.thrust;
          row["anySaturated"] = s.any_saturated;
          row["flightPhase"] = s.flight_phase;
          trace.append(std::move(row));
        }
        return trace;
      },
      py::arg("steps"), py::arg("dt"), py::arg("command"));

  // R4.0 — operator-in-the-loop control mode enum.
  // @req SR-UX-061
  py::enum_<jihad::sim::ControlMode>(msim, "ControlMode")
      .value("Auto", jihad::sim::ControlMode::Auto)
      .value("Manual", jihad::sim::ControlMode::Manual)
      .value("Hybrid", jihad::sim::ControlMode::Hybrid)
      .export_values();

  // R3.8.9 — stabilization-mode enum. Bound BEFORE Simulator so the
  // ctor's default-arg value below can name it.
  py::enum_<jihad::sim::StabilizationMode>(msim, "StabilizationMode")
      .value("Fin", jihad::sim::StabilizationMode::Fin)
      .value("Spin", jihad::sim::StabilizationMode::Spin)
      .value("Tvc", jihad::sim::StabilizationMode::Tvc)
      .value("Rcs", jihad::sim::StabilizationMode::Rcs)
      .export_values();

  py::enum_<jihad::sim::AblationMaterialKind>(msim, "AblationMaterialKind")
      .value("Unspecified", jihad::sim::AblationMaterialKind::Unspecified)
      .value("CarbonCarbon", jihad::sim::AblationMaterialKind::CarbonCarbon)
      .value("Pica", jihad::sim::AblationMaterialKind::Pica)
      .value("SilicaPhenolic", jihad::sim::AblationMaterialKind::SilicaPhenolic)
      .value("Cork", jihad::sim::AblationMaterialKind::Cork)
      .export_values();

  // J-SIM-INTEGRATOR-FIXED-EULER (2026-06-03) — integrator selector
  // enum. Bound BEFORE SimConfig so its `integrator_kind` def_readwrite
  // can hand back / accept this type. Default `Rk4` ⇒ Rule #20
  // bit-exact for pre-J-SIM-INTEGRATOR-FIXED-EULER callers.
  py::enum_<jihad::sim::IntegratorKind>(msim, "IntegratorKind")
      .value("Rk4", jihad::sim::IntegratorKind::Rk4)
      .value("FixedEuler", jihad::sim::IntegratorKind::FixedEuler)
      .value("Rk45", jihad::sim::IntegratorKind::Rk45)
      .export_values();

  // ----------------------------------------------------------------------
  // R3.8.4 / R3.8.5 — Launch initial conditions
  // @req SR-AER-AIR-LAUNCH-001 SR-AER-SHIP-LAUNCH-001
  // ----------------------------------------------------------------------
  py::enum_<jihad::sim::LaunchMode>(msim, "LaunchMode")
      .value("Ground", jihad::sim::LaunchMode::Ground)
      .value("Air", jihad::sim::LaunchMode::Air)
      .value("Ship", jihad::sim::LaunchMode::Ship)
      .export_values();

  py::class_<jihad::sim::GroundLaunchParams>(msim, "GroundLaunchParams")
      .def(py::init<>())
      .def_readwrite("launch_pitch_deg",
                     &jihad::sim::GroundLaunchParams::launch_pitch_deg)
      .def_readwrite("launch_heading_deg",
                     &jihad::sim::GroundLaunchParams::launch_heading_deg)
      .def_readwrite("initial_speed_m_s",
                     &jihad::sim::GroundLaunchParams::initial_speed_m_s);

  py::class_<jihad::sim::AirLaunchParams>(msim, "AirLaunchParams")
      .def(py::init<>())
      .def_readwrite("carrier_altitude_m",
                     &jihad::sim::AirLaunchParams::carrier_altitude_m)
      .def_readwrite("carrier_speed_mps",
                     &jihad::sim::AirLaunchParams::carrier_speed_mps)
      .def_readwrite("carrier_heading_deg",
                     &jihad::sim::AirLaunchParams::carrier_heading_deg)
      .def_readwrite("carrier_pitch_deg",
                     &jihad::sim::AirLaunchParams::carrier_pitch_deg)
      .def_readwrite("carrier_bank_deg",
                     &jihad::sim::AirLaunchParams::carrier_bank_deg)
      .def_readwrite("release_pitch_offset_deg",
                     &jihad::sim::AirLaunchParams::release_pitch_offset_deg)
      .def_readwrite("release_heading_offset_deg",
                     &jihad::sim::AirLaunchParams::release_heading_offset_deg)
      .def_readwrite("release_separation_mps",
                     &jihad::sim::AirLaunchParams::release_separation_mps)
      .def_readwrite("drop_delay_s",
                     &jihad::sim::AirLaunchParams::drop_delay_s);

  py::class_<jihad::sim::ShipLaunchParams>(msim, "ShipLaunchParams")
      .def(py::init<>())
      .def_readwrite("deck_altitude_m",
                     &jihad::sim::ShipLaunchParams::deck_altitude_m)
      .def_readwrite("vessel_heading_deg",
                     &jihad::sim::ShipLaunchParams::vessel_heading_deg)
      .def_readwrite("vessel_speed_mps",
                     &jihad::sim::ShipLaunchParams::vessel_speed_mps)
      .def_readwrite("vessel_pitch_deg",
                     &jihad::sim::ShipLaunchParams::vessel_pitch_deg)
      .def_readwrite("vessel_roll_deg",
                     &jihad::sim::ShipLaunchParams::vessel_roll_deg)
      .def_readwrite("canister_eject_velocity_mps",
                     &jihad::sim::ShipLaunchParams::canister_eject_velocity_mps)
      .def_readwrite("launcher_elevation_deg",
                     &jihad::sim::ShipLaunchParams::launcher_elevation_deg)
      .def_readwrite("launcher_azimuth_deg",
                     &jihad::sim::ShipLaunchParams::launcher_azimuth_deg);

  py::class_<jihad::sim::LaunchInitialState>(msim, "LaunchInitialState")
      .def(py::init<>())
      .def_readwrite("pos_ned", &jihad::sim::LaunchInitialState::pos_ned)
      .def_readwrite("vel_ned", &jihad::sim::LaunchInitialState::vel_ned)
      .def_readwrite("quat", &jihad::sim::LaunchInitialState::quat)
      .def_readwrite("omega_body", &jihad::sim::LaunchInitialState::omega_body);

  msim.def("compute_ground_launch_initial_state",
           &jihad::sim::compute_ground_launch_initial_state, py::arg("params"),
           "R3.8 — Ground launch IC: pos at origin, quat from pitch/heading.");
  msim.def("compute_air_launch_initial_state",
           &jihad::sim::compute_air_launch_initial_state, py::arg("params"),
           "R3.8.4 — Air launch IC: drop from carrier aircraft. "
           "@req SR-AER-AIR-LAUNCH-001");
  msim.def("compute_ship_launch_initial_state",
           &jihad::sim::compute_ship_launch_initial_state, py::arg("params"),
           "R3.8.5 — Ship launch IC: vessel motion + canister eject. "
           "@req SR-AER-SHIP-LAUNCH-001");

  py::class_<jihad::sim::RunCancellationToken>(msim,
                                                "RunCancellationToken")
      .def(py::init<>())
      .def("request_cancel",
           &jihad::sim::RunCancellationToken::request_cancel)
      .def_property_readonly(
          "cancellation_requested",
          &jihad::sim::RunCancellationToken::cancellation_requested);

  py::
      class_<jihad::sim::Simulator>(msim, "Simulator")
          .def(py::init<
                   jihad::sim::SimConfig,
                   std::shared_ptr<jihad::dynamics::RocketDynamics>,
                   std::shared_ptr<jihad::dynamics::AtmosphereModel>,
                   std::shared_ptr<jihad::dynamics::IPropulsionSource>,
                   std::shared_ptr<jihad::dynamics::AerodynamicsModel>,
                   std::shared_ptr<jihad::dynamics::ActuatorModel>,
                   std::shared_ptr<jihad::dynamics::FlightPhaseManager>,
                   std::shared_ptr<jihad::dynamics::MassPropertiesModel>,
                   std::shared_ptr<jihad::dynamics::AblationModel>,
                   jihad::sim::StabilizationMode,
                   std::shared_ptr<jihad::dynamics::SpinStabilizationModel>>(),
               py::arg("config"), py::arg("dynamics"), py::arg("atmosphere"),
               py::arg("propulsion"), py::arg("aerodynamics"),
               py::arg("actuator"), py::arg("flight_phase"),
               py::arg("mass_model") =
                   std::shared_ptr<jihad::dynamics::MassPropertiesModel>(
                       nullptr),
               // R3.8.8 — optional TPS ablation. None = legacy bit-exact.
               py::arg("ablation") =
                   std::shared_ptr<jihad::dynamics::AblationModel>(nullptr),
               // R3.8.9 — stabilization mode + optional spin model.
               py::arg("stabilization_mode") =
                   jihad::sim::StabilizationMode::Fin,
               py::arg("spin_model") =
                   std::shared_ptr<jihad::dynamics::SpinStabilizationModel>(
                       nullptr))
          .def_property_readonly("configured_num_stages",
                                 &jihad::sim::Simulator::configured_num_stages)
          .def_property_readonly("current_stage_idx",
                                 &jihad::sim::Simulator::current_stage_idx)
          .def_property_readonly(
              "ablation_model",
              [](const jihad::sim::Simulator &s)
                  -> std::shared_ptr<const jihad::dynamics::AblationModel> {
                return s.ablation_model();
              },
              "R3.8.8 — Optional TPS ablation model. Returns None when "
              "the simulator was built without one.")
          .def_property_readonly(
              "has_per_stage_ablation_config",
              &jihad::sim::Simulator::has_per_stage_ablation_config)
          .def_property_readonly(
              "active_ablation_stage_idx",
              &jihad::sim::Simulator::active_ablation_stage_idx)
          .def_property_readonly(
              "active_ablation_nose_radius_m",
              &jihad::sim::Simulator::active_ablation_nose_radius_m)
          .def_property_readonly(
              "active_ablation_tps_thickness_m",
              &jihad::sim::Simulator::active_ablation_tps_thickness_m)
          .def_property_readonly(
              "active_ablation_material_kind",
              &jihad::sim::Simulator::active_ablation_material_kind)
          .def_property_readonly(
              "stabilization_mode",
              [](const jihad::sim::Simulator &s) {
                return s.stabilization_mode();
              },
              "R3.8.9 — Stabilization mode the simulator was built with.")
          .def_property_readonly(
              "spin_model",
              [](const jihad::sim::Simulator &s)
                  -> std::shared_ptr<
                      const jihad::dynamics::SpinStabilizationModel> {
                return s.spin_model();
              },
              "R3.8.9 — Optional spin model. None unless mode == Spin.")
          .def_property_readonly(
              "spin_omega_rad_s",
              [](const jihad::sim::Simulator &s) {
                return s.spin_omega_rad_s();
              },
              "R3.8.9 — Live spin rate (rad/s), integrated each step().")
          .def_property_readonly(
              "spin_stability_factor_sg",
              [](const jihad::sim::Simulator &s) {
                return s.spin_stability_factor_sg();
              },
              "R3.8.9 — Most recent Murphy Sg from spin model evaluate().")
          // R3.x — Variable-wind + g-load envelope accumulators.
          // @req SR-AER-WIND-001 SR-CONS-GLOAD-001
          .def_property_readonly(
              "last_wind_ned_total",
              [](const jihad::sim::Simulator &s) -> jihad::Vector3 {
                return jihad::Vector3(s.last_wind_ned_total_n(),
                                      s.last_wind_ned_total_e(),
                                      s.last_wind_ned_total_d());
              },
              "Total NED wind felt during the most recent step "
              "(atm.wind_ned + cfg_.wind_ned; gusts excluded).")
          .def_property_readonly(
              "wind_profile_seen",
              [](const jihad::sim::Simulator &s) {
                return s.wind_profile_seen();
              },
              "True once any tick observed a non-zero atmosphere-table wind.")
          .def_property_readonly(
              "peak_g_load",
              [](const jihad::sim::Simulator &s) { return s.peak_g_load(); },
              "Peak |a_body|/g_earth observed during the run so far.")
          .def_property_readonly(
              "peak_g_load_time",
              [](const jihad::sim::Simulator &s) {
                return s.peak_g_load_time();
              },
              "Sim time at which the peak g-load was observed.")
          .def_property_readonly(
              "g_load_envelope_violated",
              [](const jihad::sim::Simulator &s) {
                return s.g_load_envelope_violated();
              },
              "True iff peak g-load exceeded "
              "g_load_max.")
          // Structural-envelope + geofence run accumulators.
          // @req SR-CONS-ENVELOPE-001
          .def_property_readonly(
              "peak_q_pa",
              [](const jihad::sim::Simulator &s) { return s.peak_q_pa(); },
              "Peak dynamic pressure q-bar (Pa) observed during the run.")
          .def_property_readonly(
              "peak_geofence_range_m",
              [](const jihad::sim::Simulator &s) {
                return s.peak_geofence_range_m();
              },
              "Peak radial horizontal distance from launch (m).")
          .def_property_readonly(
              "peak_geofence_altitude_m",
              [](const jihad::sim::Simulator &s) {
                return s.peak_geofence_altitude_m();
              },
              "Peak altitude above launch (m).")
          .def_property_readonly(
              "peak_geofence_lateral_m",
              [](const jihad::sim::Simulator &s) {
                return s.peak_geofence_lateral_m();
              },
              "Peak |cross-track| deviation from the launch azimuth (m).")
          .def_property_readonly(
              "envelope_violated",
              [](const jihad::sim::Simulator &s) {
                return s.envelope_violated();
              },
              "True iff max-Q or a geofence limit was exceeded.")
          .def_property_readonly(
              "envelope_violation_reason",
              [](const jihad::sim::Simulator &s) {
                return s.envelope_violation_reason();
              },
              "0 none, 1 max_q, 2 geofence_range, 3 geofence_altitude, "
              "4 geofence_lateral.")
          // J-DIVERGE (root-cause fix) — output-plausibility / numerical-
          // divergence guard. Unconditional detection; strict mode fails when
          // it produces a physically-impossible OUTPUT (NaN/Inf state,
          // q̄ > 10 MPa, or lateral load > 100 g). A diverged run's KPIs are
          // fabricated and the server marks the result unreliable.
          .def_property_readonly(
              "divergence_detected",
              [](const jihad::sim::Simulator &s) {
                return s.divergence_detected();
              },
              "True iff the run detected a non-physical output (NaN/Inf "
              "state, dynamic pressure > 10 MPa, or lateral load > 100 g).")
          .def_property_readonly(
              "divergence_reason",
              [](const jihad::sim::Simulator &s) {
                return s.divergence_reason();
              },
              "0 none, 1 non_finite, 2 max_q, 3 lateral_g.")
          .def_property_readonly(
              "peak_lateral_g",
              [](const jihad::sim::Simulator &s) { return s.peak_lateral_g(); },
              "Peak lateral specific force |a_yz|/g observed during the run.")
          // J-R7.72 (Zarchan Ch.5) — dynamic integration-step adequacy
          // diagnostic. The native-caller / pybind path bypasses the server's
          // collect_integration_step_warnings; these queryable getters expose
          // the dt ≤ τ_fastest/2 (RK4) check against the actuator's fastest
          // servo lag, so a tools/test run can detect a too-coarse step the
          // static [1e-6, 0.1] envelope admits. NON-FATAL (advisory; the static
          // envelope is the gate).
          .def_property_readonly(
              "integration_step_adequate",
              [](const jihad::sim::Simulator &s) {
                return s.integration_step_adequate();
              },
              "Zarchan Ch.5: True iff dt <= tau_servo_fastest/2 (RK4 step "
              "rule).")
          .def_property_readonly(
              "integration_step_recommended_max_dt_s",
              [](const jihad::sim::Simulator &s) {
                return s.integration_step_recommended_max_dt_s();
              },
              "Recommended max dt = tau_servo_fastest / 2 (Zarchan Ch.5 RK4 "
              "rule).")
          .def_property_readonly(
              "integration_step_tau_fastest_s",
              [](const jihad::sim::Simulator &s) {
                return s.integration_step_tau_fastest_s();
              },
              "Fastest loop time constant the dt-adequacy check binds against "
              "(s) "
              "= min(servo lag, 1/ω_af_peak). Folds the airframe short-period "
              "once "
              "a run develops dynamic pressure.")
          .def_property_readonly(
              "airframe_short_period_peak_omega_rad_s",
              [](const jihad::sim::Simulator &s) {
                return s.airframe_short_period_peak_omega_rad_s();
              },
              "Zarchan Ch.5: peak airframe short-period ω_af = "
              "√|C_mα·q̄·S·D/I_yy| "
              "observed so far (rad/s); 0 until a run develops q̄ (or no mass "
              "model).")
          .def(
              "initialize",
              [](jihad::sim::Simulator &self,
                 const Eigen::Ref<const jihad::Vector3> &pos_ned,
                 const Eigen::Ref<const jihad::Vector3> &vel_ned,
                 const Eigen::Ref<const jihad::Vector4> &quat,
                 const Eigen::Ref<const jihad::Vector3> &omega_body,
                 double mass) {
                self.initialize(jihad::Vector3(pos_ned),
                                jihad::Vector3(vel_ned), jihad::Vector4(quat),
                                jihad::Vector3(omega_body), mass);
              },
              py::arg("pos_ned"), py::arg("vel_ned"), py::arg("quat"),
              py::arg("omega_body"), py::arg("mass") = -1.0)
          .def(
              "step",
              [](jihad::sim::Simulator &self,
                 const std::array<jihad::Scalar, 4> &fin_cmd) {
                return self.step(fin_cmd);
              },
              py::arg("fin_cmd"))
          .def(
              "run",
              [](jihad::sim::Simulator &self,
                 std::optional<py::function> control_fn) {
                if (!control_fn) {
                  self.run(nullptr);
                  return;
                }
                auto fn = control_fn.value();
                self.run([fn](const jihad::sim::SimSnapshot &snap) {
                  py::gil_scoped_acquire gil;
                  py::object out = fn(snap);
                  auto v = out.cast<std::array<jihad::Scalar, 4>>();
                  return v;
                });
              },
              py::arg("control_fn") = py::none(),
              "Run until termination.  control_fn(snapshot) -> [fin0..fin3].")
          .def(
              "run_interruptible",
              [](jihad::sim::Simulator &self,
                 const jihad::sim::RunCancellationToken &cancellation) {
                return self.run_interruptible(nullptr, cancellation);
              },
              py::arg("cancellation"),
              "Run open-loop until physical termination or cooperative "
              "cancellation. Returns false only when cancelled.",
              py::call_guard<py::gil_scoped_release>())
          .def_property_readonly("time", &jihad::sim::Simulator::time)
          .def_property_readonly("origin_geoid_offset_m",
                                 &jihad::sim::Simulator::origin_geoid_offset_m)
          .def_property_readonly("terminal_finalized",
                                 &jihad::sim::Simulator::terminal_finalized)
          .def("finalize_last_step_at_fraction",
               &jihad::sim::Simulator::finalize_last_step_at_fraction,
               py::arg("fraction"))
          .def("finalize_current_state",
               &jihad::sim::Simulator::finalize_current_state)
          .def_property_readonly("flight_phase",
                                 &jihad::sim::Simulator::flight_phase)
          // R4.0 — operator-in-the-loop command channel.
          // @req SR-UX-060 @req SR-UX-061
          .def(
              "set_fin_command",
              [](jihad::sim::Simulator &self,
                 const std::array<jihad::Scalar, 4> &fin_cmd) {
                self.set_fin_command(fin_cmd);
              },
              py::arg("fin_cmd"),
              "Latch an operator override fin command for the next step(). "
              "Each axis is clipped to ±π/2 rad.")
          // J-AIR.4.1 (G5) — air-drop free-fall before motor ignition.
          .def("set_drop_delay_s", &jihad::sim::Simulator::set_drop_delay_s,
               py::arg("drop_delay_s"),
               "Free-fall delay (s) before motor ignition for an air-dropped "
               "weapon. The motor stays off (zero thrust) for the first "
               "drop_delay_s, then ignites with the thrust curve shifted by "
               "that "
               "delay. 0.0 = immediate ignition (legacy).")
          // J-R7.11.13a Phase F.13a — Per-stage aerodynamic models.
          // Pass a list[AerodynamicsModel] (one per stage) and the
          // simulator re-points its active aero on every successful
          // separation event. Empty list = single-stage = legacy
          // bit-exact behaviour.
          // @req SR-DSN-MULTISTAGE-AERO-001
          .def("set_per_stage_aero_models",
               &jihad::sim::Simulator::set_per_stage_aero_models,
               py::arg("models"),
               "Plumb the per-stage aero list. On each separation event "
               "the simulator re-points its active aero to models[idx] "
               "where idx is the new current_stage_idx.")
          // J-R7.11.13b Phase F.13b — Per-stage TPS / ablation models.
          // @req SR-DSN-MULTISTAGE-THERMAL-001
          .def("set_per_stage_ablation_models",
               &jihad::sim::Simulator::set_per_stage_ablation_models,
               py::arg("models"),
               py::arg("nose_radii_m") = std::vector<jihad::Scalar>{},
               py::arg("tps_thicknesses_m") = std::vector<jihad::Scalar>{},
               py::arg("material_kinds") =
                   std::vector<jihad::sim::AblationMaterialKind>{},
               "Plumb the per-stage ablation list. On each separation "
               "event the simulator re-points its active ablation model "
               "and Sutton-Graves geometry to the index-aligned stage "
               "configuration. A None model explicitly disables TPS on "
               "that stage.")
          .def("set_per_stage_structural_models",
               &jihad::sim::Simulator::set_per_stage_structural_models,
               py::arg("models"),
               "Install an index-aligned structural model list. None slots "
               "disable the advisory estimate for that stage.")
          // J-R-AERO-1-WIRE (F-AERO-1 follow-up) — surface the aero envelope-
          // exceeded counter to Python so /api/runs can publish it on
          // RunResponse.aero.envelope_exceeded_count. Multi-stage aware:
          // forwards to the currently-active stage's aero (re-pointed on
          // every separation event). Rule #36 audit trail for the silent
          // table-clamp hazard.
          .def_property_readonly(
              "aero_envelope_exceeded_count",
              &jihad::sim::Simulator::aero_envelope_exceeded_count,
              "Number of ticks where mach_raw > mach_max AND "
              "apply_high_mach_correction == false (silent table-edge clamp). "
              "Forwards to the currently-active aero model (multi-stage "
              "aware). "
              "Returns 0 when aero is null.")
          .def("reset_aero_envelope_exceeded_count",
               &jihad::sim::Simulator::reset_aero_envelope_exceeded_count,
               "Reset the active aero model's envelope counter to 0. Mirror "
               "of AerodynamicsModel.reset_envelope_exceeded_count, exposed "
               "for per-phase rebaselining without rebuilding the Simulator.")
          // J-R7.11.9 Phase F.9 Session 1 — MIRV/PBV payload accessors.
          // @req SR-DSN-MULTISTAGE-MIRV-001
          .def_property_readonly(
              "payloads", &jihad::sim::Simulator::payloads,
              "List[PayloadTrajectory]: spawned MIRV/PBV payloads. "
              "Empty until a MIRV separation event fires.")
          .def("set_mirv_payload_count",
               &jihad::sim::Simulator::set_mirv_payload_count, py::arg("count"),
               "Set the number of payloads spawned per MIRV separation event "
               "(clamped to [kMirvPayloadMin, kMirvPayloadMax]).")
          .def("set_mirv_dv_mps", &jihad::sim::Simulator::set_mirv_dv_mps,
               py::arg("dv_mps"),
               "Set the per-payload deployment delta-v magnitude (m/s).")
          .def("set_mirv_half_angle_deg",
               &jihad::sim::Simulator::set_mirv_half_angle_deg, py::arg("deg"),
               "Set the fan half-angle (degrees) for the deployment pattern.")
          .def("set_mirv_payload_cd_a",
               &jihad::sim::Simulator::set_mirv_payload_cd_a, py::arg("cd_a"),
               "Set per-payload drag area (m^2 × CD).")
          .def("set_mirv_payload_mass",
               &jihad::sim::Simulator::set_mirv_payload_mass,
               py::arg("mass_kg"), "Set per-payload mass (kg).")
          .def("clear_fin_command", &jihad::sim::Simulator::clear_fin_command,
               "Drop the latched override; subsequent steps fall back to the "
               "caller-supplied or autopilot-supplied command.")
          .def_property_readonly("has_fin_override",
                                 &jihad::sim::Simulator::has_fin_override)
          .def_property_readonly("last_fin_override",
                                 [](const jihad::sim::Simulator &s) {
                                   return s.last_fin_override();
                                 })
          .def("set_control_mode", &jihad::sim::Simulator::set_control_mode,
               py::arg("mode"),
               "Switch between Auto / Manual / Hybrid live without restarting.")
          .def_property_readonly(
              "control_mode", &jihad::sim::Simulator::control_mode)
          // ----- J-R7.7.5.24 — StructuralModel attach (Rule #16 wire) -------
          // Accepts the canonical SI wall_thickness_m + diameter_m and
          // constructs a geometry-only StructuralSpec internally. No hidden
          // material, strength, safety limit, or qualification is injected.
          // Python caller does not see the C++ struct; this keeps the
          // pybind surface stable while the SR-STR-WIRE-001 contract
          // evolves. Pass wall_thickness_m == 0 (or never call) to leave
          // the simulator in its legacy bit-exact path.
          //
          // @req SR-STR-WIRE-001
          .def(
              "attach_structural_model_default",
              [](jihad::sim::Simulator &self, double wall_thickness_m,
                 double diameter_m) {
                if (!(wall_thickness_m > 0.0) || !(diameter_m > 0.0)) {
                  return; // disabled — explicit no-op
                }
                jihad::dynamics::StructuralSpec ss{};
                ss.wall_thickness_m =
                    static_cast<jihad::Scalar>(wall_thickness_m);
                ss.tube_outer_radius_m =
                    static_cast<jihad::Scalar>(diameter_m * 0.5);
                self.set_structural_model(
                    std::make_unique<jihad::dynamics::StructuralModel>(
                        std::move(ss)));
              },
              py::arg("wall_thickness_m"), py::arg("diameter_m"),
              "Build a geometry-only reduced-order StructuralModel. The "
              "runtime exposes advisory raw stresses and no safety margin; "
              "pass wall_thickness_m=0 to leave the path disabled.")
          .def_property_readonly(
              "has_structural_model", &jihad::sim::Simulator::has_structural_model)
          // ----- J-R7.21.21 — Launch-platform constraint (Rule #16) ---------
          // Page 2.3's archetype picker reaches the simulator here: build the
          // ILauncherModel from its registered id + config and hand it to the
          // Simulator, which owns the early flight phase until release.
          .def(
              "attach_launcher",
              [](jihad::sim::Simulator &self, const std::string &launcher_id,
                 py::object cfg) {
                nlohmann::json json_cfg;
                if (!cfg.is_none()) {
                  auto json_str = py::module_::import("json")
                                      .attr("dumps")(cfg)
                                      .cast<std::string>();
                  json_cfg = nlohmann::json::parse(json_str);
                } else {
                  json_cfg = nlohmann::json::object();
                }
                self.attach_launcher_model(
                    jihad::sim::launchers::launcher_registry().create(
                        launcher_id, json_cfg));
              },
              py::arg("launcher_id"), py::arg("cfg") = py::none(),
              "J-R7.21.21 — Attach a launch-platform constraint by archetype "
              "id (rail/tube/soft_tube/canister_vls/silo/tel/tower/"
              "aircraft_pylon/aircraft_rail). 'free_body' is treated as no "
              "launcher (bit-exact legacy). Call BEFORE initialize().")
          .def("has_launcher", &jihad::sim::Simulator::has_launcher,
               "True iff a (non-free_body) launcher is attached.")
          .def("launcher_released", &jihad::sim::Simulator::launcher_released,
               "True once the launcher handed off to free flight (or none).")
          .def(
              "launcher_release_metrics",
              [](const jihad::sim::Simulator &self) {
                const auto m = self.launcher_release_metrics();
                py::dict d;
                d["exit_velocity_mps"] = m.exit_velocity_mps;
                d["tip_off_omega_rad_s"] = m.tip_off_omega_rad_s;
                d["initial_dispersion_cep_m"] = m.initial_dispersion_cep_m;
                d["release_time_s"] = m.release_time_s;
                return d;
              },
              "J-R7.21.21 — The 4 Rule #17 launcher metrics captured at "
              "release (all-zero before release / no-launcher path).")
          // ----- R3.6.7 — Cold-gas RCS attach / command channel -------------
          // @req SR-RCS-WIRE-001 SR-RCS-WIRE-002
          .def("attach_rcs_model", &jihad::sim::Simulator::attach_rcs_model,
               py::arg("rcs_model"), py::arg("initial_propellant_mass_kg"),
               py::keep_alive<1, 2>(), // sim outlives the model handle
               "Attach a ColdGasRcsModel + load the tank to "
               "initial_propellant_mass_kg. Subsequent step() calls fire "
               "the thrusters per the latched RCS command and inject the "
               "resulting body-frame force + moment into the rigid-body "
               "accumulators.")
          .def("set_rcs_command", &jihad::sim::Simulator::set_rcs_command,
               py::arg("pulses"),
               "Latch a per-thruster boolean firing command. Size must "
               "match the attached model's n_thrusters(); mismatched "
               "commands are silently ignored to keep the hot path safe.")
          .def("clear_rcs_command", &jihad::sim::Simulator::clear_rcs_command,
               "Drop the latched command (idempotent). Subsequent ticks "
               "fire zero thrusters but still call the model so blowdown "
               "stops cleanly.")
          .def_property_readonly("has_rcs_model",
                                 &jihad::sim::Simulator::has_rcs_model)
          .def_property_readonly(
              "rcs_model",
              [](const jihad::sim::Simulator &s)
                  -> std::shared_ptr<const jihad::dynamics::ColdGasRcsModel> {
                return s.rcs_model();
              },
              "Read-only access to the attached RCS model (or None) so "
              "callers can mine final-state telemetry into RcsReport.")
          // ----- R3.14 — Live tuning overlay (SR-PARAM-009) -----------------
          // J-PROP.B — live-engine propulsion ABI.
          .def(
              "set_propulsion_source",
              &jihad::sim::Simulator::set_propulsion_source, py::arg("source"),
              "Swap the propulsion source for a live IPropulsionSource (e.g. a "
              "turbofan/turbojet AirBreathingDeckEngine). Raises on None.")
          // J-FAULT.2.1 — attach (or detach via None) an actuator fault
          // manager built from a declarative ActuatorFaultConfig. Rule #6:
          // the design_only manager + IActuatorFaultInjector subclasses
          // never escape the python side — only the POD config struct
          // crosses the boundary. Idempotent: calling again replaces the
          // manager. None detaches via clear_actuator_fault_config().
          .def(
              "set_actuator_fault_config",
              [](jihad::sim::Simulator &self, py::object cfg) {
                if (cfg.is_none()) {
                  self.clear_actuator_fault_config();
                  return;
                }
                const auto &c =
                    cfg.cast<jihad::sim::fault_injection::actuator_faults::
                                 ActuatorFaultConfig &>();
                self.set_actuator_fault_config(c);
              },
              py::arg("config"),
              "Attach (or detach via None) an actuator fault manager built "
              "from an ActuatorFaultConfig. Must be called AFTER the actuator "
              "is attached (raises on no-actuator).")
          .def_property_readonly(
              "has_actuator_fault_manager",
              &jihad::sim::Simulator::has_actuator_fault_manager)
          // J-FAULT.3.0 + J-FAULT.3.1 + J-FAULT.3.5 — attach (or detach via
          // None) an engine fault manager built from a declarative
          // EngineFaultConfig (Pattern A flameout + Pattern B
          // combustion_instability).
          // Rule #6: the design_only manager + IEngineFaultInjector
          // subclasses never escape the python side — only the POD config
          // struct crosses the boundary. Idempotent: calling again
          // replaces the manager. None detaches via clear_engine_fault_
          // config(). The manager captures the IPropulsionSource reference
          // at construction; callers MUST therefore attach the propulsion
          // source (default ctor path) BEFORE invoking this method.
          .def(
              "set_engine_fault_config",
              [](jihad::sim::Simulator &self, py::object cfg) {
                if (cfg.is_none()) {
                  self.clear_engine_fault_config();
                  return;
                }
                const auto &c =
                    cfg.cast<jihad::sim::fault_injection::engine_faults::
                                 EngineFaultConfig &>();
                self.set_engine_fault_config(c);
              },
              py::arg("config"),
              "Attach (or detach via None) an engine fault manager built "
              "from an EngineFaultConfig. Must be called AFTER the propulsion "
              "source is attached (raises on no-propulsion).")
          .def("clear_engine_fault_config",
               &jihad::sim::Simulator::clear_engine_fault_config,
               "Detach the engine fault manager (idempotent).")
          .def_property_readonly(
              "has_engine_fault_manager",
              &jihad::sim::Simulator::has_engine_fault_manager)
          // J-FAULT.5 — attach / detach the separation fault manager.
          // Mirrors the engine variant: pass None to detach.
          .def(
              "set_separation_fault_config",
              [](jihad::sim::Simulator &self, py::object cfg) {
                if (cfg.is_none()) {
                  self.clear_separation_fault_config();
                  return;
                }
                const auto &c =
                    cfg.cast<jihad::sim::fault_injection::separation_faults::
                                 SeparationFaultConfig &>();
                self.set_separation_fault_config(c);
              },
              py::arg("config"),
              "Attach (or detach via None) a separation fault manager built "
              "from a SeparationFaultConfig. Only meaningful for multi-stage "
              "vehicles; an empty config is a silent no-op (bit-exact).")
          .def("clear_separation_fault_config",
               &jihad::sim::Simulator::clear_separation_fault_config,
               "Detach the separation fault manager (idempotent).")
          .def_property_readonly(
              "has_separation_fault_manager",
              &jihad::sim::Simulator::has_separation_fault_manager)
          // J-FAULT.9 — attach / detach the FCS fault manager.
          // Mirrors the engine + separation variants: pass None to detach.
          .def(
              "set_fcs_fault_config",
              [](jihad::sim::Simulator &self, py::object cfg) {
                if (cfg.is_none()) {
                  self.clear_fcs_fault_config();
                  return;
                }
                const auto &c = cfg.cast<jihad::sim::fault_injection::
                                             fcs_faults::FcsFaultConfig &>();
                self.set_fcs_fault_config(c);
              },
              py::arg("config"),
              "Attach (or detach via None) an FCS fault manager built "
              "from an FcsFaultConfig. Empty config is a silent no-op "
              "(bit-exact). Phase 9: H.1 watchdog_timeout + H.2 math_nan "
              "+ H.3 stack_overflow + H.4 wcet_violation. (Memory ECC "
              "error was removed permanently 2026-06-19.)")
          .def("clear_fcs_fault_config",
               &jihad::sim::Simulator::clear_fcs_fault_config,
               "Detach the FCS fault manager (idempotent).")
          .def_property_readonly("has_fcs_fault_manager",
                                 &jihad::sim::Simulator::has_fcs_fault_manager)
          .def_property_readonly("fcs_fault_manager",
                                 &jihad::sim::Simulator::fcs_fault_manager,
                                 py::return_value_policy::reference_internal)
          .def_property_readonly(
              "fcs_in_watchdog_recovery",
              &jihad::sim::Simulator::fcs_in_watchdog_recovery,
              "True when the H.1 watchdog recovery window "
              "is active (autopilot output forced to zero).")
          // J-FAULT.7 — attach / detach the communications fault manager.
          .def(
              "set_comms_fault_config",
              [](jihad::sim::Simulator &self, py::object cfg) {
                if (cfg.is_none()) {
                  self.clear_comms_fault_config();
                  return;
                }
                const auto &c =
                    cfg.cast<jihad::sim::fault_injection::comms_faults::
                                 CommsFaultConfig &>();
                self.set_comms_fault_config(c);
              },
              py::arg("config"),
              "Attach (or detach via None) a communications fault manager "
              "built from a CommsFaultConfig. Empty config is a silent no-op "
              "(bit-exact). Phase 7: F.1 can_bus_drop + F.2 uart_corruption "
              "+ F.3 telemetry_loss + F.4 gps_spoofing + F.5 gps_jamming. "
              "Callsite wiring (CAN drivers + WS relay + nav GPS) is wider "
              "sweep — see MOCK_DEBT::comms-* entries.")
          .def("clear_comms_fault_config",
               &jihad::sim::Simulator::clear_comms_fault_config,
               "Detach the communications fault manager (idempotent).")
          .def_property_readonly(
              "has_comms_fault_manager",
              &jihad::sim::Simulator::has_comms_fault_manager)
          .def_property_readonly("comms_fault_manager",
                                 &jihad::sim::Simulator::comms_fault_manager,
                                 py::return_value_policy::reference_internal)
          // J-FAULT.8 — attach / detach the power fault manager.
          .def(
              "set_power_fault_config",
              [](jihad::sim::Simulator &self, py::object cfg) {
                if (cfg.is_none()) {
                  self.clear_power_fault_config();
                  return;
                }
                const auto &c =
                    cfg.cast<jihad::sim::fault_injection::power_faults::
                                 PowerFaultConfig &>();
                self.set_power_fault_config(c);
              },
              py::arg("config"),
              "Attach (or detach via None) a power fault manager built "
              "from a PowerFaultConfig. Empty config is a silent no-op "
              "(bit-exact). Phase 8: G.1 battery_sag + G.2 bus_undervoltage "
              "+ G.3 power_surge chained onto a nominal bus voltage "
              "(default 12.0 V). FCS brownout monitor wire is wider "
              "sweep (MOCK_DEBT::power-fault-fcs-brownout-wire-pending).")
          .def("clear_power_fault_config",
               &jihad::sim::Simulator::clear_power_fault_config,
               "Detach the power fault manager (idempotent).")
          .def_property_readonly(
              "has_power_fault_manager",
              &jihad::sim::Simulator::has_power_fault_manager)
          .def_property_readonly("power_fault_manager",
                                 &jihad::sim::Simulator::power_fault_manager,
                                 py::return_value_policy::reference_internal)
          // J-FAULT.10 — attach / detach the environment fault manager.
          .def(
              "set_environment_fault_config",
              [](jihad::sim::Simulator &self, py::object cfg) {
                if (cfg.is_none()) {
                  self.clear_environment_fault_config();
                  return;
                }
                const auto &c =
                    cfg.cast<jihad::sim::fault_injection::environment_faults::
                                 EnvironmentFaultConfig &>();
                self.set_environment_fault_config(c);
              },
              py::arg("config"),
              "Attach (or detach via None) an environment fault manager "
              "built from an EnvironmentFaultConfig. Empty config is a "
              "silent no-op (bit-exact). Phase 10: I.1 wind_gust + I.2 "
              "thermal_layer + I.3 emi_interference + I.4 solar_flare. "
              "Aero + atmo + sensor noise wire is wider sweep — see "
              "MOCK_DEBT::env-fault-* entries (6 entries).")
          .def("clear_environment_fault_config",
               &jihad::sim::Simulator::clear_environment_fault_config,
               "Detach the environment fault manager (idempotent).")
          .def_property_readonly(
              "has_environment_fault_manager",
              &jihad::sim::Simulator::has_environment_fault_manager)
          .def_property_readonly(
              "environment_fault_manager",
              &jihad::sim::Simulator::environment_fault_manager,
              py::return_value_policy::reference_internal)
          // J-MC.15-PHASE17-LN (2026-06-07) — Nominal thrust vector
          // misalignment from body +X axis (radians). Both default to
          // 0.0 ⇒ pure axial ⇒ bit-exact pre-J-MC.15-PHASE17-LN baseline
          // (Rule #20). The Simulator clamps to ±5° envelope + coerces
          // non-finite to 0.0 (Rule #12 NaN-safe). Together with the
          // MC sigmas `thrust_misalignment_pitch_sigma_deg` + `..._yaw_
          // sigma_deg` this models the #2 source of control-loss in
          // tactical missiles (AIAA-S-120A § 5.2.4).
          .def("set_thrust_misalignment",
               &jihad::sim::Simulator::set_thrust_misalignment,
               py::arg("pitch_rad"), py::arg("yaw_rad"),
               "Set nominal thrust vector misalignment (pitch + yaw "
               "in radians, body frame). Both 0.0 ⇒ pure axial thrust.")
          .def(
              "set_recovered_firing_frame_atmosphere_heading",
              &jihad::sim::Simulator::
                  set_recovered_firing_frame_atmosphere_heading,
              py::arg("firing_heading_rad"),
              "Set the firing-plane heading used by the automatically selected "
              "FiringFrameJ2 atmosphere-altitude conversion.")
          .def(
              "_enable_firing_inertial_translation_diagnostic",
              &jihad::sim::Simulator::
                  enable_firing_inertial_translation_diagnostic,
              py::arg("firing_heading_rad"),
              "Internal reference-authoring A/B; unavailable through public "
              "run requests or vehicle catalogs.")
          .def_property_readonly(
              "_firing_inertial_translation_release_memory_observed",
              &jihad::sim::Simulator::
                  firing_inertial_translation_release_memory_observed)
          .def_property_readonly(
              "_firing_inertial_translation_release_memory_exact",
              &jihad::sim::Simulator::
                  firing_inertial_translation_release_memory_exact)
          .def_property_readonly(
              "thrust_misalignment_pitch_rad",
              &jihad::sim::Simulator::thrust_misalignment_pitch_rad)
          .def_property_readonly(
              "thrust_misalignment_yaw_rad",
              &jihad::sim::Simulator::thrust_misalignment_yaw_rad)
          // J-MC.15.THRUST-MOMENT-ARM — nozzle station for thrust-misalignment
          // moment arm. set_nozzle_station_m(x) enables the moment = arm ×
          // F_perp computation when misalignment is non-zero. 0.0 ⇒ force-at-CG
          // only (bit-exact legacy, Rule #20).
          .def("set_nozzle_station_m",
               &jihad::sim::Simulator::set_nozzle_station_m,
               py::arg("station_m"),
               "Set nozzle exit-plane axial station from nose (m). "
               "Enables thrust-misalignment moment arm (force x distance to "
               "CG).")
          .def_property_readonly("nozzle_station_m",
                                 &jihad::sim::Simulator::nozzle_station_m)
          // J-FAULT.2.3 — schedule (or clear via None) an in-flight
          // fin-loss event. The Simulator owns the FinLossModel (lazily
          // constructed on first call) + wires it into AerodynamicsModel
          // + MassPropertiesModel automatically. Null event detaches
          // via clear_fin_loss_event. Idempotent — calling again
          // replaces the schedule (the lost_mask is preserved until
          // clear_fin_loss_state or reset). Lifecycle: call BEFORE
          // initialize() so the per-tick aero / mass compute paths see
          // the model on the first tick.
          .def(
              "set_fin_loss_event",
              [](jihad::sim::Simulator &self, py::object event) {
                if (event.is_none()) {
                  self.clear_fin_loss_event();
                  return;
                }
                const auto &e =
                    event.cast<const jihad::dynamics::FinLossEvent &>();
                self.set_fin_loss_event(e);
              },
              py::arg("event"),
              "Schedule (or clear via None) an in-flight fin-loss event.")
          .def("clear_fin_loss_event",
               &jihad::sim::Simulator::clear_fin_loss_event,
               "Drop the scheduled event WITHOUT clearing the lost_mask. "
               "Use clear_fin_loss_state to reset both.")
          .def("clear_fin_loss_state",
               &jihad::sim::Simulator::clear_fin_loss_state,
               "Clear both the scheduled event AND the lost_mask "
               "(Monte Carlo trial boundary). Idempotent.")
          .def_property_readonly("has_fin_loss_model",
                                 &jihad::sim::Simulator::has_fin_loss_model)
          // Const accessor for tests + telemetry. Returns None when the
          // model has never been attached (no operator-armed event).
          .def_property_readonly(
              "fin_loss_model",
              [](const jihad::sim::Simulator &self)
                  -> const jihad::dynamics::FinLossModel * {
                return self.fin_loss_model();
              },
              py::return_value_policy::reference_internal,
              "Read-only access to the attached FinLossModel (or None) "
              "for tests + telemetry. Use `is_fin_lost(idx)` + "
              "`num_active_fins` on the returned object.")
          // J-FAULT.3.4 — schedule (or clear via None) a Pogo
          // longitudinal oscillation event. STRUCTURALLY IDENTICAL to
          // set_fin_loss_event: Simulator owns the PogoModel (lazily
          // constructed on first call) + the per-tick thrust path
          // multiplies the thrust by `pogo_->thrust_multiplier()`.
          // Null event detaches via clear_pogo_event. Idempotent —
          // calling again replaces the schedule. Lifecycle: call
          // BEFORE initialize() so the per-tick thrust path sees the
          // model on the first tick.
          .def(
              "set_pogo_event",
              [](jihad::sim::Simulator &self, py::object event) {
                if (event.is_none()) {
                  self.clear_pogo_event();
                  return;
                }
                const auto &e =
                    event.cast<const jihad::dynamics::PogoFault &>();
                self.set_pogo_event(e);
              },
              py::arg("event"),
              "Schedule (or clear via None) a Pogo longitudinal "
              "oscillation event.")
          .def("clear_pogo_event", &jihad::sim::Simulator::clear_pogo_event,
               "Drop the scheduled event AND zero the active timer. "
               "Equivalent to clear_pogo_state (Pogo has no separate "
               "permanent accumulated state — kept as a method for "
               "API symmetry with fin_loss).")
          .def("clear_pogo_state", &jihad::sim::Simulator::clear_pogo_state,
               "Clear both the scheduled event AND the active timer "
               "(Monte Carlo trial boundary). Idempotent.")
          .def_property_readonly("has_pogo_model",
                                 &jihad::sim::Simulator::has_pogo_model)
          // Const accessor for tests + telemetry. Returns None when
          // the model has never been attached (no operator-armed
          // event).
          .def_property_readonly(
              "pogo_model",
              [](const jihad::sim::Simulator &self)
                  -> const jihad::dynamics::PogoModel * {
                return self.pogo_model();
              },
              py::return_value_policy::reference_internal,
              "Read-only access to the attached PogoModel (or None) "
              "for tests + telemetry. Use `is_active()` + "
              "`thrust_multiplier` on the returned object.")
          // J-FAULT.4.1 — schedule (or clear via None) a recontact
          // tracking event (Phase 4 D.1). STRUCTURALLY IDENTICAL to
          // set_fin_loss_event + set_pogo_event: Simulator owns the
          // SeparatedBodyDynamics (lazily constructed on first call)
          // + the per-tick step body calls
          // `recontact_tracker_->update(t_, dt_, world_pos, world_vel,
          // density)` after the propulsion + aero advance. The model
          // auto-captures the Simulator's CURRENT world position +
          // velocity at the schedule time as the upper stage's
          // separation-time state. Null event detaches via
          // clear_recontact_tracking_event. Idempotent — calling again
          // replaces the schedule. Lifecycle: typically called DURING
          // a flight (after initialize() + several integration steps)
          // because the captured world state should reflect the actual
          // separation event.
          .def(
              "set_recontact_tracking_event",
              [](jihad::sim::Simulator &self, py::object event) {
                if (event.is_none()) {
                  self.clear_recontact_tracking_event();
                  return;
                }
                const auto &e = event.cast<
                    const jihad::dynamics::RecontactTrackingEvent &>();
                self.set_recontact_tracking_event(e);
              },
              py::arg("event"),
              "Schedule (or clear via None) a post-separation "
              "recontact tracking event. Auto-captures the "
              "Simulator's current world position + velocity as the "
              "upper stage's separation-time state (Rule #41 "
              "quantity handoff).")
          .def("clear_recontact_tracking_event",
               &jihad::sim::Simulator::clear_recontact_tracking_event,
               "Drop the scheduled event AND zero the tracking state. "
               "Equivalent to clear_recontact_tracking_state (the "
               "model has no separate 'permanent accumulated state' "
               "beyond the schedule + integration state — kept as a "
               "method for API symmetry with fin_loss + pogo).")
          .def("clear_recontact_tracking_state",
               &jihad::sim::Simulator::clear_recontact_tracking_state,
               "Clear both the scheduled event AND the integration "
               "state (Monte Carlo trial boundary). Idempotent.")
          .def_property_readonly("has_recontact_tracker",
                                 &jihad::sim::Simulator::has_recontact_tracker)
          // Const accessor for tests + telemetry. Returns None when
          // the model has never been attached (no operator-armed
          // event).
          .def_property_readonly(
              "recontact_tracker",
              [](const jihad::sim::Simulator &self)
                  -> const jihad::dynamics::SeparatedBodyDynamics * {
                return self.recontact_tracker();
              },
              py::return_value_policy::reference_internal,
              "Read-only access to the attached SeparatedBodyDynamics "
              "(or None) for tests + telemetry. Use `cpa_distance_m`, "
              "`cpa_time_s`, `recontact_warning`, "
              "`separated_body_position_m`, "
              "`separated_body_velocity_m_s` on the returned object.")
          // J-FAULT.4.2 — schedule (or clear via None) a plume
          // impingement event (Phase 4 D.2). STRUCTURALLY IDENTICAL
          // to set_fin_loss_event + set_pogo_event +
          // set_recontact_tracking_event: Simulator owns the
          // PlumeImpingementModel (lazily constructed on first call)
          // + the per-tick step body calls
          // `plume_impingement_model_->update(t_, separated_pos,
          // upper_pos, upper_quat)` AFTER the recontact tracker
          // update so the separated-body position is current. When
          // D.1 (recontact tracker) is NOT wired, the step passes a
          // sentinel non-finite vector and the model short-circuits
          // (Rule #12 NaN-safe) — the model captures intent but
          // produces no flux until D.1 is also armed. Null event
          // detaches via clear_plume_impingement_event. Idempotent —
          // calling again replaces the schedule. Lifecycle: any time
          // before the upper-stage ignition fires.
          .def(
              "set_plume_impingement_event",
              [](jihad::sim::Simulator &self, py::object event) {
                if (event.is_none()) {
                  self.clear_plume_impingement_event();
                  return;
                }
                const auto &e =
                    event
                        .cast<const jihad::dynamics::PlumeImpingementEvent &>();
                self.set_plume_impingement_event(e);
              },
              py::arg("event"),
              "Schedule (or clear via None) a plume impingement event "
              "on the separated booster. Captures the current upper-"
              "stage world position as the design-time nozzle position "
              "(the live per-tick `update()` reads the live state). "
              "Rule #41 quantity handoff: upper-stage ignition event "
              "(t_ignition_s) is the establisher; per-tick flux + "
              "pressure are the commanded quantities consumed by the "
              "separated body's thermal accumulator.")
          .def("clear_plume_impingement_event",
               &jihad::sim::Simulator::clear_plume_impingement_event,
               "Drop the scheduled event AND zero the cached state. "
               "Equivalent to clear_plume_impingement_state (the model "
               "has no separate 'permanent accumulated state' beyond "
               "the schedule + cumulative heat — kept as a method for "
               "API symmetry with fin_loss + pogo + recontact).")
          .def("clear_plume_impingement_state",
               &jihad::sim::Simulator::clear_plume_impingement_state,
               "Clear both the scheduled event AND the cumulative heat "
               "(Monte Carlo trial boundary). Idempotent.")
          .def_property_readonly(
              "has_plume_impingement_model",
              &jihad::sim::Simulator::has_plume_impingement_model)
          // Const accessor for tests + telemetry. Returns None when
          // the model has never been attached (no operator-armed
          // event).
          .def_property_readonly(
              "plume_impingement_model",
              [](const jihad::sim::Simulator &self)
                  -> const jihad::dynamics::PlumeImpingementModel * {
                return self.plume_impingement_model();
              },
              py::return_value_policy::reference_internal,
              "Read-only access to the attached PlumeImpingementModel "
              "(or None) for tests + telemetry. Use `is_active`, "
              "`separated_body_in_plume`, `current_thermal_flux_W_m2`, "
              "`current_dynamic_pressure_Pa`, "
              "`cumulative_heat_load_J_m2`, `thermal_limit_exceeded`, "
              "`plume_force_on_body_N` on the returned object.")
          // ----- J-FAULT.4.3 — Tumble dynamics (Phase 4 D.3) -----------
          //
          // Schedule (or replace) the post-separation tumble event.
          // STRUCTURALLY IDENTICAL to set_fin_loss_event + set_pogo_event
          // + set_recontact_tracking_event + set_plume_impingement_event:
          // Simulator owns the TumbleModel (lazily constructed on first
          // call) + integrates the rigid-body angular dynamics each tick
          // after t_start_s. Unlike recontact + plume (which capture live
          // upper-stage state at schedule time), tumble takes the
          // operator-authored initial angular rate directly — the
          // separated body's body frame is independent of the upper
          // stage from the moment of separation.
          //
          // Rule #41 quantity handoff: separation event → tumble onset +
          // initial angular rate (operator authors based on residual
          // gimbal torque before stage cutoff).
          .def(
              "set_tumble_event",
              [](jihad::sim::Simulator &self, py::object event) {
                if (event.is_none()) {
                  self.clear_tumble_event();
                  return;
                }
                auto e = event.cast<const jihad::dynamics::TumbleEvent &>();
                self.set_tumble_event(e);
              },
              py::arg("event"),
              "Schedule (or clear via None) a post-separation tumble "
              "event. The operator authors the residual body-frame "
              "angular rate + linear damping coefficient + diagonal "
              "inertia tensor. Rule #41 quantity handoff: separation "
              "event (t_start_s) → tumble onset + initial_angular_"
              "rate_rad_s vector. The TumbleModel is lazily constructed "
              "on first call (Rule #20 — no model = bit-exact baseline).")
          .def("clear_tumble_event", &jihad::sim::Simulator::clear_tumble_event,
               "Drop the scheduled event AND zero the integrator state "
               "(omega + quaternion). Equivalent to clear_tumble_state — "
               "kept as a method for API symmetry with fin_loss + pogo + "
               "recontact + plume (the model has no separate 'permanent "
               "accumulated state' beyond the schedule + the integrator "
               "state).")
          .def("clear_tumble_state", &jihad::sim::Simulator::clear_tumble_state,
               "Clear both the scheduled event AND the integrator state "
               "(Monte Carlo trial boundary). Idempotent.")
          .def_property_readonly("has_tumble_model",
                                 &jihad::sim::Simulator::has_tumble_model)
          .def_property_readonly(
              "tumble_model",
              [](const jihad::sim::Simulator &self)
                  -> const jihad::dynamics::TumbleModel * {
                return self.tumble_model();
              },
              py::return_value_policy::reference_internal,
              "Read-only access to the attached TumbleModel (or None) "
              "for tests + telemetry. Use `is_active`, "
              "`angular_rate_rad_s`, `orientation`, `started` on the "
              "returned object.")
          .def("set_throttle", &jihad::sim::Simulator::set_throttle,
               py::arg("throttle_0_1"),
               "Commanded throttle (0..1) for live engines; curve sources "
               "ignore "
               "it. NaN is filtered (held).")
          .def_property_readonly("throttle", &jihad::sim::Simulator::throttle)
          .def_property_readonly(
              "propulsion_is_air_breathing",
              &jihad::sim::Simulator::propulsion_is_air_breathing)
          .def("reload_parameters", &jihad::sim::Simulator::reload_parameters,
               py::arg("tuning"), py::arg("version") = 0ULL,
               "Apply a tuning map (param id → scalar) between steps. Stamps "
               "every subsequent snapshot with ``tuning_version``.")
          .def("get_tuning", &jihad::sim::Simulator::get_tuning, py::arg("id"),
               py::arg("fallback") = 0.0,
               "Read one value from the active tuning overlay.")
          .def_property_readonly("tuning_version",
                                 &jihad::sim::Simulator::tuning_version)
          .def_property_readonly("tuning_overlay",
                                 &jihad::sim::Simulator::tuning_overlay)
          .def_property_readonly(
              "snapshot",
              [](const jihad::sim::Simulator &s) { return s.snapshot(); })
          .def_property_readonly(
              "history",
              [](const jihad::sim::Simulator &s) { return s.history(); })
          .def_property_readonly("config", [](const jihad::sim::Simulator &s) {
            return s.config();
          });

  // ======================================================================
  // Track B (J-TB.3) — ClosedLoopRunner + RateScheduler bindings.
  //
  // The runner consumes the four GNC backends (nav, guidance, autopilot,
  // allocator) and drives the simulator tick-by-tick in C++. Python is the
  // factory layer only — there is no per-tick callback. ``py::keep_alive``
  // pins the simulator + each backend to the runner's lifetime so a Python
  // GC pass between ``ClosedLoopRunner(...)`` and ``runner.run()`` cannot
  // tear down a referenced object.
  //
  // @req SR-CTL-TB-001 SR-CTL-TB-002 SR-CTL-TB-003
  // ======================================================================

  py::class_<jihad::sim::RateConfig>(msim, "RateConfig")
      .def(py::init<>())
      .def_readwrite("nav_rate_hz", &jihad::sim::RateConfig::nav_rate_hz)
      .def_readwrite("guidance_rate_hz",
                     &jihad::sim::RateConfig::guidance_rate_hz)
      .def_readwrite("control_rate_hz",
                     &jihad::sim::RateConfig::control_rate_hz)
      .def_readwrite("allocation_rate_hz",
                     &jihad::sim::RateConfig::allocation_rate_hz);

  py::class_<jihad::sim::RateScheduler>(msim, "RateScheduler")
      .def(py::init<jihad::sim::RateConfig, jihad::Scalar>(), py::arg("cfg"),
           py::arg("dt"))
      .def("should_tick_nav", &jihad::sim::RateScheduler::should_tick_nav,
           py::arg("tick"))
      .def("should_tick_guidance",
           &jihad::sim::RateScheduler::should_tick_guidance, py::arg("tick"))
      .def("should_tick_control",
           &jihad::sim::RateScheduler::should_tick_control, py::arg("tick"))
      .def("should_tick_allocation",
           &jihad::sim::RateScheduler::should_tick_allocation, py::arg("tick"))
      .def_property_readonly("nav_stride",
                             &jihad::sim::RateScheduler::nav_stride)
      .def_property_readonly("guidance_stride",
                             &jihad::sim::RateScheduler::guidance_stride)
      .def_property_readonly("control_stride",
                             &jihad::sim::RateScheduler::control_stride)
      .def_property_readonly("allocation_stride",
                             &jihad::sim::RateScheduler::allocation_stride);

  // MAJOR-2 (Zarchan Ch.2/Ch.3) — closest-point-of-approach miss result.
  py::class_<jihad::sim::EngagementMiss>(msim, "EngagementMiss")
      .def_readonly("has_target", &jihad::sim::EngagementMiss::has_target)
      .def_readonly("intercepted", &jihad::sim::EngagementMiss::intercepted)
      .def_readonly("miss_distance_m",
                    &jihad::sim::EngagementMiss::miss_distance_m)
      .def_readonly("miss_vertical_m",
                    &jihad::sim::EngagementMiss::miss_vertical_m)
      .def_readonly("time_of_cpa_s", &jihad::sim::EngagementMiss::time_of_cpa_s)
      .def_readonly("min_range_m", &jihad::sim::EngagementMiss::min_range_m)
      .def_readonly("target_reached",
                    &jihad::sim::EngagementMiss::target_reached)
      .def_readonly("time_of_target_reach_s",
                    &jihad::sim::EngagementMiss::time_of_target_reach_s)
      .def_readonly("range_at_target_reach_m",
                    &jihad::sim::EngagementMiss::range_at_target_reach_m);

  py::enum_<jihad::sim::ClosedLoopTerminationReason>(
      msim, "ClosedLoopTerminationReason")
      .value("None_", jihad::sim::ClosedLoopTerminationReason::None)
      .value("Simulator", jihad::sim::ClosedLoopTerminationReason::Simulator)
      .value("TargetIntercept",
             jihad::sim::ClosedLoopTerminationReason::TargetIntercept);

  msim.def("closed_loop_termination_reason_name",
           &jihad::sim::closed_loop_termination_reason_name, py::arg("reason"));

  // MAJOR-A (Zarchan Ch.3 Fig 3.1) — seeker LOS-rate noise + filter config.
  // Drives the realistic homing loop: a noisy, two-state fading-memory
  // filtered LOS rate (Zarchan Ch.7, NOT a finite difference — J-R7.CH7.1)
  // replaces the ideal geometric rate inside proportional navigation.
  // None ⇒ ideal geometric LOS (bit-exact legacy path).
  py::class_<jihad::sim::sensor_models::SeekerLosConfig>(msim,
                                                         "SeekerLosConfig")
      .def(py::init<>())
      .def_readwrite(
          "angle_noise_sigma_rad",
          &jihad::sim::sensor_models::SeekerLosConfig::angle_noise_sigma_rad)
      .def_readwrite(
          "angle_bias_sigma_rad",
          &jihad::sim::sensor_models::SeekerLosConfig::angle_bias_sigma_rad)
      // J-R7.CH7.1 — Zarchan Ch.7 two-state fading-memory factor β ∈ [0,1)
      // (Table 7.1: G=1−β², H=(1−β)²). Replaces the legacy cutoff-Hz IIR.
      .def_readwrite(
          "los_rate_filter_beta",
          &jihad::sim::sensor_models::SeekerLosConfig::los_rate_filter_beta)
      // J-R7.CH7.4 — Zarchan Ch.7 seeker sample interval Ts (s), decoupled
      // from the integration step H. 0 ⇒ legacy sample-every-tick sentinel;
      // > 0 ⇒ fixed Ts (the runner enforces Ts/H ∈ ℤ⁺).
      .def_readwrite(
          "sample_interval_s",
          &jihad::sim::sensor_models::SeekerLosConfig::sample_interval_s)
      // J-SEEKER-ACTIVATION — seeker uncage policy. `activation_guard` is the
      // gnc::GuidanceGuard ordinal (0 = Immediate / LOBL, the default);
      // `activation_guard_value` is the threshold for conditional guards.
      .def_readwrite(
          "activation_guard",
          &jihad::sim::sensor_models::SeekerLosConfig::activation_guard)
      .def_readwrite(
          "activation_guard_value",
          &jihad::sim::sensor_models::SeekerLosConfig::activation_guard_value)
      // J-R7.CH7.5 — opt-in Zarchan Ch.7 three-state target-maneuver estimator
      // (Listing 7.4). When true, APN/OPN consume the estimated target accel.
      .def_readwrite(
          "estimate_target_maneuver",
          &jihad::sim::sensor_models::SeekerLosConfig::estimate_target_maneuver)
      // J-R7.CH8.1 — acquisition gates (FOV cone + range lock bracket). When
      // any is set the seeker can FAIL to see the target → no measured LOS →
      // PN coasts (NavState::seeker_gated) → a real miss. 0 = that gate off.
      .def_readwrite(
          "fov_half_angle_rad",
          &jihad::sim::sensor_models::SeekerLosConfig::fov_half_angle_rad)
      .def_readwrite("min_range_m",
                     &jihad::sim::sensor_models::SeekerLosConfig::min_range_m)
      .def_readwrite("max_range_m",
                     &jihad::sim::sensor_models::SeekerLosConfig::max_range_m)
      // J-R7.CH8.2 — SNR detection gate (= the lock gate; lock is SNR-driven).
      // reference_range_m > 0 enables the range→SNR→lock primitive (Skolnik
      // radar range equation, shared jihad/gnc/seeker_snr.hpp); the seeker
      // locks only while SNR(R) ≥ snr_threshold_db. 0 = SNR gate off.
      .def_readwrite(
          "nominal_snr_db",
          &jihad::sim::sensor_models::SeekerLosConfig::nominal_snr_db)
      .def_readwrite(
          "reference_range_m",
          &jihad::sim::sensor_models::SeekerLosConfig::reference_range_m)
      .def_readwrite(
          "range_snr_exponent",
          &jihad::sim::sensor_models::SeekerLosConfig::range_snr_exponent)
      .def_readwrite(
          "snr_threshold_db",
          &jihad::sim::sensor_models::SeekerLosConfig::snr_threshold_db)
      // J-R7.CH8.3 — spectral / environment gate (per-engagement constant).
      // seeker_kind = jihad::gnc::SeekerKind index (-1 = spectral gate off).
      // A spectrally-blind seeker (no illuminator / jammed / night) never
      // locks → seeker_gated → PN coasts → miss.
      .def_readwrite("seeker_kind",
                     &jihad::sim::sensor_models::SeekerLosConfig::seeker_kind)
      .def_readwrite(
          "illuminator_on",
          &jihad::sim::sensor_models::SeekerLosConfig::illuminator_on)
      .def_readwrite(
          "countermeasure",
          &jihad::sim::sensor_models::SeekerLosConfig::countermeasure)
      .def_readwrite(
          "sun_zenith_rad",
          &jihad::sim::sensor_models::SeekerLosConfig::sun_zenith_rad)
      .def_readwrite(
          "daylight_zenith_max_rad",
          &jihad::sim::sensor_models::SeekerLosConfig::daylight_zenith_max_rad)
      // J-R7.CH8.4 — gimbal stabilisation. When is_gimballed the strap-down
      // FOV cone is replaced by the gimbal az/el travel envelope.
      .def_readwrite("is_gimballed",
                     &jihad::sim::sensor_models::SeekerLosConfig::is_gimballed)
      .def_readwrite(
          "gimbal_az_limit_rad",
          &jihad::sim::sensor_models::SeekerLosConfig::gimbal_az_limit_rad)
      .def_readwrite(
          "gimbal_el_limit_rad",
          &jihad::sim::sensor_models::SeekerLosConfig::gimbal_el_limit_rad)
      // J-R7.CH8.5 — smoke / countermeasure obscuration. Deployed smoke
      // screens attenuate the LOS (Beer-Lambert); below the transmittance
      // threshold the seeker loses lock. Empty ⇒ gate off.
      .def_readwrite("smoke_screens",
                     &jihad::sim::sensor_models::SeekerLosConfig::smoke_screens)
      .def_readwrite("low_transmittance_threshold",
                     &jihad::sim::sensor_models::SeekerLosConfig::
                         low_transmittance_threshold)
      .def_readwrite(
          "smoke_integration_step_m",
          &jihad::sim::sensor_models::SeekerLosConfig::smoke_integration_step_m)
      .def_readwrite("seed", &jihad::sim::sensor_models::SeekerLosConfig::seed);

  // Stage 3.1 per-phase aiding-sensor mask (Rule #16). One {gps,baro,mag}
  // availability row per wizard flight-phase bucket (boost/coast/terminal).
  py::class_<jihad::sim::SensorPhaseMask::Row>(msim, "SensorPhaseRow")
      .def(py::init<>())
      .def(py::init([](bool gps, bool baro, bool mag) {
             jihad::sim::SensorPhaseMask::Row r;
             r.gps = gps;
             r.baro = baro;
             r.mag = mag;
             return r;
           }),
           py::arg("gps") = true, py::arg("baro") = true, py::arg("mag") = true)
      .def_readwrite("gps", &jihad::sim::SensorPhaseMask::Row::gps)
      .def_readwrite("baro", &jihad::sim::SensorPhaseMask::Row::baro)
      .def_readwrite("mag", &jihad::sim::SensorPhaseMask::Row::mag);

  py::class_<jihad::sim::SensorPhaseMask>(msim, "SensorPhaseMask")
      .def(py::init<>())
      .def_readwrite("boost", &jihad::sim::SensorPhaseMask::boost)
      .def_readwrite("coast", &jihad::sim::SensorPhaseMask::coast)
      .def_readwrite("terminal", &jihad::sim::SensorPhaseMask::terminal);

  // J-R7.9.4 — opt-in adversarial sensor faults (Stage 3.1 wizard). All four
  // structs default to disabled ⇒ a default-constructed SensorFaultInjection
  // is the bit-exact no-fault path (Rule #20). The Python builder
  // (gnc_factories.build_sensor_faults) maps SensorsConfig.faults → these.
  using FaultCfg = jihad::sim::SensorFaultInjection;
  py::class_<FaultCfg::GyroStuck>(msim, "SensorFaultGyroStuck")
      .def(py::init<>())
      .def_readwrite("enabled", &FaultCfg::GyroStuck::enabled)
      .def_readwrite("t_start_s", &FaultCfg::GyroStuck::t_start_s)
      .def_readwrite("axis", &FaultCfg::GyroStuck::axis);
  py::class_<FaultCfg::GpsDropout>(msim, "SensorFaultGpsDropout")
      .def(py::init<>())
      .def_readwrite("enabled", &FaultCfg::GpsDropout::enabled)
      .def_readwrite("t_start_s", &FaultCfg::GpsDropout::t_start_s)
      .def_readwrite("t_end_s", &FaultCfg::GpsDropout::t_end_s);
  py::class_<FaultCfg::MagAnomaly>(msim, "SensorFaultMagAnomaly")
      .def(py::init<>())
      .def_readwrite("enabled", &FaultCfg::MagAnomaly::enabled)
      .def_readwrite("t_start_s", &FaultCfg::MagAnomaly::t_start_s)
      .def_readwrite("magnitude_deg", &FaultCfg::MagAnomaly::magnitude_deg);
  py::class_<FaultCfg::ImuSaturate>(msim, "SensorFaultImuSaturate")
      .def(py::init<>())
      .def_readwrite("enabled", &FaultCfg::ImuSaturate::enabled)
      .def_readwrite("t_start_s", &FaultCfg::ImuSaturate::t_start_s)
      .def_readwrite("t_end_s", &FaultCfg::ImuSaturate::t_end_s)
      .def_readwrite("accel_limit_mps2",
                     &FaultCfg::ImuSaturate::accel_limit_mps2)
      .def_readwrite("gyro_limit_rps", &FaultCfg::ImuSaturate::gyro_limit_rps);
  // J-FAULT.1.5–1.8 — 4 new sensor fault sub-structs for the expanded
  // SensorFaultInjection. All default to disabled ⇒ bit-exact (Rule #20).
  py::class_<FaultCfg::ImuBiasWalk>(msim, "SensorFaultImuBiasWalk")
      .def(py::init<>())
      .def_readwrite("enabled", &FaultCfg::ImuBiasWalk::enabled)
      .def_readwrite("t_start_s", &FaultCfg::ImuBiasWalk::t_start_s)
      .def_readwrite("accel_drift_x_m_s2_per_s",
                     &FaultCfg::ImuBiasWalk::accel_drift_x_m_s2_per_s)
      .def_readwrite("accel_drift_y_m_s2_per_s",
                     &FaultCfg::ImuBiasWalk::accel_drift_y_m_s2_per_s)
      .def_readwrite("accel_drift_z_m_s2_per_s",
                     &FaultCfg::ImuBiasWalk::accel_drift_z_m_s2_per_s)
      .def_readwrite("gyro_drift_x_rad_s_per_s",
                     &FaultCfg::ImuBiasWalk::gyro_drift_x_rad_s_per_s)
      .def_readwrite("gyro_drift_y_rad_s_per_s",
                     &FaultCfg::ImuBiasWalk::gyro_drift_y_rad_s_per_s)
      .def_readwrite("gyro_drift_z_rad_s_per_s",
                     &FaultCfg::ImuBiasWalk::gyro_drift_z_rad_s_per_s);
  py::class_<FaultCfg::GpsPositionJump>(msim, "SensorFaultGpsPositionJump")
      .def(py::init<>())
      .def_readwrite("enabled", &FaultCfg::GpsPositionJump::enabled)
      .def_readwrite("t_start_s", &FaultCfg::GpsPositionJump::t_start_s)
      .def_readwrite("delta_n_m", &FaultCfg::GpsPositionJump::delta_n_m)
      .def_readwrite("delta_e_m", &FaultCfg::GpsPositionJump::delta_e_m)
      .def_readwrite("delta_d_m", &FaultCfg::GpsPositionJump::delta_d_m);
  py::class_<FaultCfg::BaroDrift>(msim, "SensorFaultBaroDrift")
      .def(py::init<>())
      .def_readwrite("enabled", &FaultCfg::BaroDrift::enabled)
      .def_readwrite("t_start_s", &FaultCfg::BaroDrift::t_start_s)
      .def_readwrite("pressure_drift_pa_per_s",
                     &FaultCfg::BaroDrift::pressure_drift_pa_per_s)
      .def_readwrite("altitude_drift_m_per_s",
                     &FaultCfg::BaroDrift::altitude_drift_m_per_s);
  py::class_<FaultCfg::PitotBlocked>(msim, "SensorFaultPitotBlocked")
      .def(py::init<>())
      .def_readwrite("enabled", &FaultCfg::PitotBlocked::enabled)
      .def_readwrite("t_start_s", &FaultCfg::PitotBlocked::t_start_s)
      .def_readwrite("blocked_pressure_pa",
                     &FaultCfg::PitotBlocked::blocked_pressure_pa);
  py::class_<FaultCfg>(msim, "SensorFaultInjection")
      .def(py::init<>())
      .def_readwrite("gyro_stuck", &FaultCfg::gyro_stuck)
      .def_readwrite("gps_dropout", &FaultCfg::gps_dropout)
      .def_readwrite("mag_anomaly", &FaultCfg::mag_anomaly)
      .def_readwrite("imu_saturate", &FaultCfg::imu_saturate)
      .def_readwrite("imu_bias_walk", &FaultCfg::imu_bias_walk)
      .def_readwrite("gps_position_jump", &FaultCfg::gps_position_jump)
      .def_readwrite("baro_drift", &FaultCfg::baro_drift)
      .def_readwrite("pitot_blocked", &FaultCfg::pitot_blocked)
      .def("any_enabled", &FaultCfg::any_enabled);

  // J-R7.CAL-WIRE-1 — CalibrationConfig (operator-supplied IMU calibration
  // coefficients delivered to CalibratedImu in the runner). The fields
  // mirror the AccelCalibration / GyroBiasModel struct shape so the
  // Python side can plug values straight from m13_py.calibration.fit_*.
  //
  // Uses def_property (not def_readwrite) for Eigen fields — the same
  // alignment-safe idiom Phase 8 EKF15 + ImpactState use to avoid the
  // 16-byte vs 8-byte segfault on Eigen::Vector3d / Matrix3d members.
  py::class_<jihad::sim::CalibrationConfig>(msim, "CalibrationConfig")
      .def(py::init<>())
      .def_property(
          "accel_bias",
          [](const jihad::sim::CalibrationConfig &c) -> jihad::Vector3 {
            return c.accel_bias;
          },
          [](jihad::sim::CalibrationConfig &c,
             const Eigen::Ref<const jihad::Vector3> &v) { c.accel_bias = v; },
          "Accelerometer bias (m/s²), Vector3 — a_true = M·(a_meas-bias).")
      .def_property(
          "accel_M",
          [](const jihad::sim::CalibrationConfig &c) -> jihad::Matrix3 {
            return c.accel_M;
          },
          [](jihad::sim::CalibrationConfig &c,
             const Eigen::Ref<const jihad::Matrix3> &m) { c.accel_M = m; },
          "Scale + cross-axis misalignment matrix (3×3), identity = no "
          "correction.")
      .def_property(
          "gyro_bias",
          [](const jihad::sim::CalibrationConfig &c) -> jihad::Vector3 {
            return c.gyro_bias;
          },
          [](jihad::sim::CalibrationConfig &c,
             const Eigen::Ref<const jihad::Vector3> &v) { c.gyro_bias = v; },
          "Gyro static bias (rad/s), Vector3. T-comp deferred.")
      .def("has_nonidentity", &jihad::sim::CalibrationConfig::has_nonidentity,
           "True when at least one coefficient deviates from identity.");

#define DEF_TRACE_VEC3(field)                                                  \
  .def_property(                                                               \
      #field,                                                                  \
      [](const jihad::sim::GncTraceSample &s) -> Eigen::Vector3d {             \
        return Eigen::Vector3d(s.field);                                       \
      },                                                                       \
      [](jihad::sim::GncTraceSample &s,                                        \
         const Eigen::Ref<const Eigen::Vector3d> &v) { s.field = v; })
#define DEF_TRACE_VEC4(field)                                                  \
  .def_property(                                                               \
      #field,                                                                  \
      [](const jihad::sim::GncTraceSample &s) -> Eigen::Vector4d {             \
        return Eigen::Vector4d(s.field);                                       \
      },                                                                       \
      [](jihad::sim::GncTraceSample &s,                                        \
         const Eigen::Ref<const Eigen::Vector4d> &v) { s.field = v; })

  py::class_<jihad::sim::GncTraceSample>(msim, "GncTraceSample")
      .def(py::init<>())
      .def_readwrite("tick", &jihad::sim::GncTraceSample::tick)
      .def_readwrite("t", &jihad::sim::GncTraceSample::t)
      .def_readwrite("gnc_input_time_s",
                     &jihad::sim::GncTraceSample::gnc_input_time_s)
      .def_readwrite("flight_phase", &jihad::sim::GncTraceSample::flight_phase)
      .def_readwrite("nav_fired", &jihad::sim::GncTraceSample::nav_fired)
      .def_readwrite("guidance_fired",
                     &jihad::sim::GncTraceSample::guidance_fired)
      .def_readwrite("control_fired",
                     &jihad::sim::GncTraceSample::control_fired)
      .def_readwrite("allocation_fired",
                     &jihad::sim::GncTraceSample::allocation_fired)
      .def_readwrite("tick_us", &jihad::sim::GncTraceSample::tick_us)
      .def_readwrite("keep_running", &jihad::sim::GncTraceSample::keep_running)
      .def_readwrite("sat_flag", &jihad::sim::GncTraceSample::sat_flag)
      .def_readwrite(
          "allocator_saturation_available",
          &jihad::sim::GncTraceSample::allocator_saturation_available)
      .def_readwrite("allocator_saturated",
                     &jihad::sim::GncTraceSample::allocator_saturated)
          DEF_TRACE_VEC3(nav_pos_ned) DEF_TRACE_VEC3(nav_vel_ned)
              DEF_TRACE_VEC4(nav_quat) DEF_TRACE_VEC3(nav_omega_body)
                  DEF_TRACE_VEC3(nav_accel_body)
      .def_readwrite("nav_has_accel_body",
                     &jihad::sim::GncTraceSample::nav_has_accel_body)
      .def_readwrite("nav_mass", &jihad::sim::GncTraceSample::nav_mass)
      .def_readwrite("nav_thrust", &jihad::sim::GncTraceSample::nav_thrust)
      .def_readwrite("nav_alt", &jihad::sim::GncTraceSample::nav_alt)
          DEF_TRACE_VEC4(nav_actuator_positions)
      .def_readwrite("nav_has_actuator_positions",
                     &jihad::sim::GncTraceSample::nav_has_actuator_positions)
          DEF_TRACE_VEC3(nav_los_rate_meas_ned)
      .def_readwrite("nav_has_los_rate_meas",
                     &jihad::sim::GncTraceSample::nav_has_los_rate_meas)
      .def_readwrite("nav_seeker_gated",
                     &jihad::sim::GncTraceSample::nav_seeker_gated)
          DEF_TRACE_VEC3(nav_target_accel_est_ned)
      .def_readwrite("nav_has_target_accel_est",
                     &jihad::sim::GncTraceSample::nav_has_target_accel_est)
      .def_readwrite("nav_has_covariance",
                     &jihad::sim::GncTraceSample::nav_has_covariance)
      .def_readwrite("nav_covariance_rows",
                     &jihad::sim::GncTraceSample::nav_covariance_rows)
      .def_readwrite("nav_covariance_cols",
                     &jihad::sim::GncTraceSample::nav_covariance_cols)
      .def_readwrite("nav_covariance_trace",
                     &jihad::sim::GncTraceSample::nav_covariance_trace)
      .def_readwrite("nav_has_filter_diagnostics",
                     &jihad::sim::GncTraceSample::nav_has_filter_diagnostics)
      .def_readwrite("nav_health", &jihad::sim::GncTraceSample::nav_health)
      .def_readwrite("nav_failure_reason",
                     &jihad::sim::GncTraceSample::nav_failure_reason)
      .def_readwrite("nav_state_valid",
                     &jihad::sim::GncTraceSample::nav_state_valid)
      .def_readwrite("nav_reset_count",
                     &jihad::sim::GncTraceSample::nav_reset_count)
      .def_readwrite("nav_innovation_norm",
                     &jihad::sim::GncTraceSample::nav_innovation_norm)
      .def_readwrite("nav_innovation_chi2",
                     &jihad::sim::GncTraceSample::nav_innovation_chi2)
      .def_readwrite("nav_rejections_total",
                     &jihad::sim::GncTraceSample::nav_rejections_total)
      .def_readwrite("nav_has_position_covariance",
                     &jihad::sim::GncTraceSample::nav_has_position_covariance)
      .def_readwrite(
          "nav_position_covariance_ned_m2",
          &jihad::sim::GncTraceSample::nav_position_covariance_ned_m2)
      .def_readwrite("nav_gps_supported",
                     &jihad::sim::GncTraceSample::nav_gps_supported)
      .def_readwrite("nav_gps_attempts",
                     &jihad::sim::GncTraceSample::nav_gps_attempts)
      .def_readwrite("nav_gps_accepted",
                     &jihad::sim::GncTraceSample::nav_gps_accepted)
      .def_readwrite("nav_gps_rejected",
                     &jihad::sim::GncTraceSample::nav_gps_rejected)
      .def_readwrite("nav_gps_last_attempt_time_s",
                     &jihad::sim::GncTraceSample::nav_gps_last_attempt_time_s)
      .def_readwrite("nav_gps_last_accepted_time_s",
                     &jihad::sim::GncTraceSample::nav_gps_last_accepted_time_s)
      .def_readwrite("nav_gps_last_status",
                     &jihad::sim::GncTraceSample::nav_gps_last_status)
      .def_readwrite("nav_imu_supported",
                     &jihad::sim::GncTraceSample::nav_imu_supported)
      .def_readwrite("nav_imu_samples",
                     &jihad::sim::GncTraceSample::nav_imu_samples)
      .def_readwrite("nav_imu_propagated",
                     &jihad::sim::GncTraceSample::nav_imu_propagated)
      .def_readwrite("nav_imu_invalid",
                     &jihad::sim::GncTraceSample::nav_imu_invalid)
      .def_readwrite("nav_imu_last_sample_time_s",
                     &jihad::sim::GncTraceSample::nav_imu_last_sample_time_s)
      .def_readwrite(
          "nav_imu_last_propagated_time_s",
          &jihad::sim::GncTraceSample::nav_imu_last_propagated_time_s)
      .def_readwrite("nav_imu_last_status",
                     &jihad::sim::GncTraceSample::nav_imu_last_status)
      .def_readwrite("nav_baro_supported",
                     &jihad::sim::GncTraceSample::nav_baro_supported)
      .def_readwrite("nav_baro_attempts",
                     &jihad::sim::GncTraceSample::nav_baro_attempts)
      .def_readwrite("nav_baro_accepted",
                     &jihad::sim::GncTraceSample::nav_baro_accepted)
      .def_readwrite("nav_baro_rejected",
                     &jihad::sim::GncTraceSample::nav_baro_rejected)
      .def_readwrite("nav_baro_last_attempt_time_s",
                     &jihad::sim::GncTraceSample::nav_baro_last_attempt_time_s)
      .def_readwrite("nav_baro_last_accepted_time_s",
                     &jihad::sim::GncTraceSample::nav_baro_last_accepted_time_s)
      .def_readwrite("nav_baro_last_status",
                     &jihad::sim::GncTraceSample::nav_baro_last_status)
      .def_readwrite("nav_mag_supported",
                     &jihad::sim::GncTraceSample::nav_mag_supported)
      .def_readwrite("nav_mag_attempts",
                     &jihad::sim::GncTraceSample::nav_mag_attempts)
      .def_readwrite("nav_mag_accepted",
                     &jihad::sim::GncTraceSample::nav_mag_accepted)
      .def_readwrite("nav_mag_rejected",
                     &jihad::sim::GncTraceSample::nav_mag_rejected)
      .def_readwrite("nav_mag_last_attempt_time_s",
                     &jihad::sim::GncTraceSample::nav_mag_last_attempt_time_s)
      .def_readwrite("nav_mag_last_accepted_time_s",
                     &jihad::sim::GncTraceSample::nav_mag_last_accepted_time_s)
      .def_readwrite("nav_mag_last_status",
                     &jihad::sim::GncTraceSample::nav_mag_last_status)
      .def_readwrite("nav_q_dynamic_pa_used",
                     &jihad::sim::GncTraceSample::nav_q_dynamic_pa_used)
      .def_readwrite(
          "nav_previous_q_dynamic_pa",
          &jihad::sim::GncTraceSample::nav_previous_q_dynamic_pa)
      .def_readwrite(
          "nav_has_previous_q_dynamic_pa",
          &jihad::sim::GncTraceSample::nav_has_previous_q_dynamic_pa)
      .def_readwrite("nav_air_data_source",
                     &jihad::sim::GncTraceSample::nav_air_data_source)
      .def_readwrite("guidance_mode",
                     &jihad::sim::GncTraceSample::guidance_mode)
          DEF_TRACE_VEC3(guidance_accel_cmd_raw_ned)
      .def_readwrite("guidance_has_accel_cmd_raw",
                     &jihad::sim::GncTraceSample::guidance_has_accel_cmd_raw)
      .def_readwrite("guidance_accel_cmd_limited",
                     &jihad::sim::GncTraceSample::guidance_accel_cmd_limited)
          DEF_TRACE_VEC3(guidance_accel_cmd_ned)
      .def_readwrite("guidance_has_accel_cmd",
                     &jihad::sim::GncTraceSample::guidance_has_accel_cmd)
          DEF_TRACE_VEC4(guidance_quat_cmd)
      .def_readwrite("guidance_has_quat_cmd",
                     &jihad::sim::GncTraceSample::guidance_has_quat_cmd)
          DEF_TRACE_VEC3(guidance_omega_cmd)
      .def_readwrite("guidance_has_omega_cmd",
                     &jihad::sim::GncTraceSample::guidance_has_omega_cmd)
      .def_readwrite("guidance_thrust_cmd",
                     &jihad::sim::GncTraceSample::guidance_thrust_cmd)
      .def_readwrite("guidance_has_thrust_cmd",
                     &jihad::sim::GncTraceSample::guidance_has_thrust_cmd)
          DEF_TRACE_VEC3(guidance_los_los_rate)
      .def_readwrite("guidance_has_los_los_rate",
                     &jihad::sim::GncTraceSample::guidance_has_los_los_rate)
      .def_readwrite("guidance_time_to_go",
                     &jihad::sim::GncTraceSample::guidance_time_to_go)
      .def_readwrite("guidance_has_time_to_go",
                     &jihad::sim::GncTraceSample::guidance_has_time_to_go)
          DEF_TRACE_VEC3(guidance_angular_accel_cmd_raw_body)
      .def_readwrite(
          "guidance_has_angular_accel_cmd_raw",
          &jihad::sim::GncTraceSample::guidance_has_angular_accel_cmd_raw)
      .def_readwrite(
          "guidance_angular_accel_cmd_limited",
          &jihad::sim::GncTraceSample::guidance_angular_accel_cmd_limited)
          DEF_TRACE_VEC3(guidance_angular_accel_cmd_body)
      .def_readwrite(
          "guidance_has_angular_accel_cmd",
          &jihad::sim::GncTraceSample::guidance_has_angular_accel_cmd)
          DEF_TRACE_VEC4(guidance_fin_cmd_direct)
      .def_readwrite("guidance_has_fin_cmd_direct",
                     &jihad::sim::GncTraceSample::guidance_has_fin_cmd_direct)
      .def_readwrite("guidance_alt_setpoint_m",
                     &jihad::sim::GncTraceSample::guidance_alt_setpoint_m)
      .def_readwrite("guidance_has_alt_setpoint",
                     &jihad::sim::GncTraceSample::guidance_has_alt_setpoint)
      .def_readwrite("guidance_alt_datum_m",
                     &jihad::sim::GncTraceSample::guidance_alt_datum_m)
      .def_readwrite("guidance_air_alt_msl_offset_m",
                     &jihad::sim::GncTraceSample::guidance_air_alt_msl_offset_m)
      .def_readwrite("guidance_controller_selected_output_domain_mask",
                     &jihad::sim::GncTraceSample::
                         guidance_controller_selected_output_domain_mask)
      .def_readwrite("guidance_oracle_realization_output_domain_mask",
                     &jihad::sim::GncTraceSample::
                         guidance_oracle_realization_output_domain_mask)
      .def_readwrite("guidance_diag_kind",
                     &jihad::sim::GncTraceSample::guidance_diag_kind)
      .def_readwrite("guidance_is_augmented_pn",
                     &jihad::sim::GncTraceSample::guidance_is_augmented_pn)
      .def_readwrite(
          "guidance_los_filter_rejections",
          &jihad::sim::GncTraceSample::guidance_los_filter_rejections)
      .def_readwrite("guidance_has_min_range",
                     &jihad::sim::GncTraceSample::guidance_has_min_range)
      .def_readwrite("guidance_min_range_m",
                     &jihad::sim::GncTraceSample::guidance_min_range_m)
      .def_readwrite("guidance_has_opn_diagnostics",
                     &jihad::sim::GncTraceSample::guidance_has_opn_diagnostics)
      .def_readwrite("guidance_opn_t_go",
                     &jihad::sim::GncTraceSample::guidance_opn_t_go)
      .def_readwrite("guidance_opn_closing_speed",
                     &jihad::sim::GncTraceSample::guidance_opn_closing_speed)
          DEF_TRACE_VEC3(guidance_opn_zem)
      .def_readwrite(
          "guidance_has_bang_bang_diagnostics",
          &jihad::sim::GncTraceSample::guidance_has_bang_bang_diagnostics)
          DEF_TRACE_VEC3(guidance_bang_bang_switching_surface)
      .def_readwrite(
          "guidance_bang_bang_axis_state",
          &jihad::sim::GncTraceSample::guidance_bang_bang_axis_state)
      .def_readwrite(
          "guidance_has_los_rate_diagnostics",
          &jihad::sim::GncTraceSample::guidance_has_los_rate_diagnostics)
      .def_readwrite(
          "guidance_los_rate_filter_enabled",
          &jihad::sim::GncTraceSample::guidance_los_rate_filter_enabled)
      .def_readwrite(
          "guidance_los_rate_filter_cutoff_hz",
          &jihad::sim::GncTraceSample::guidance_los_rate_filter_cutoff_hz)
          DEF_TRACE_VEC3(guidance_los_rate_raw_ned)
          DEF_TRACE_VEC3(guidance_los_rate_filtered_ned)
      .def_readwrite(
          "guidance_has_impact_angle_diagnostics",
          &jihad::sim::GncTraceSample::guidance_has_impact_angle_diagnostics)
      .def_readwrite("guidance_impact_gamma_rad",
                     &jihad::sim::GncTraceSample::guidance_impact_gamma_rad)
      .def_readwrite(
          "guidance_impact_gamma_desired_rad",
          &jihad::sim::GncTraceSample::guidance_impact_gamma_desired_rad)
      .def_readwrite(
          "guidance_impact_gamma_error_rad",
          &jihad::sim::GncTraceSample::guidance_impact_gamma_error_rad)
          DEF_TRACE_VEC3(guidance_impact_pn_accel_ned)
          DEF_TRACE_VEC3(guidance_impact_correction_accel_ned)
      .def_readwrite(
          "guidance_has_smc_guidance_diagnostics",
          &jihad::sim::GncTraceSample::guidance_has_smc_guidance_diagnostics)
          DEF_TRACE_VEC3(guidance_smc_sliding_surface)
          DEF_TRACE_VEC3(guidance_smc_boundary_output)
      .def_readwrite(
          "guidance_smc_outside_boundary_layer",
          &jihad::sim::GncTraceSample::guidance_smc_outside_boundary_layer)
      .def_readwrite("guidance_has_igc_diagnostics",
                     &jihad::sim::GncTraceSample::guidance_has_igc_diagnostics)
          DEF_TRACE_VEC3(guidance_igc_predicted_miss_ned)
      .def_readwrite("guidance_igc_augmented_state",
                     &jihad::sim::GncTraceSample::guidance_igc_augmented_state)
      .def_readwrite("guidance_has_program",
                     &jihad::sim::GncTraceSample::guidance_has_program)
      .def_readwrite("guidance_program_active_index",
                     &jihad::sim::GncTraceSample::guidance_program_active_index)
      .def_readwrite(
          "guidance_program_segment_count",
          &jihad::sim::GncTraceSample::guidance_program_segment_count)
      .def_readwrite("guidance_program_active_guard",
                     &jihad::sim::GncTraceSample::guidance_program_active_guard)
      .def_readwrite(
          "guidance_program_active_guard_value",
          &jihad::sim::GncTraceSample::guidance_program_active_guard_value)
      .def_readwrite(
          "guidance_program_last_transition_guard",
          &jihad::sim::GncTraceSample::guidance_program_last_transition_guard)
      .def_readwrite(
          "guidance_program_last_transition_value",
          &jihad::sim::GncTraceSample::guidance_program_last_transition_value)
      .def_readwrite(
          "guidance_program_calculating_mask",
          &jihad::sim::GncTraceSample::guidance_program_calculating_mask)
      .def_readwrite(
          "guidance_program_authority_index",
          &jihad::sim::GncTraceSample::guidance_program_authority_index)
      .def_readwrite(
          "guidance_program_reference_epoch",
          &jihad::sim::GncTraceSample::guidance_program_reference_epoch)
      .def_readwrite(
          "guidance_program_preactivation_policy",
          &jihad::sim::GncTraceSample::guidance_program_preactivation_policy)
      .def_readwrite(
          "guidance_program_output_domains_mask",
          &jihad::sim::GncTraceSample::guidance_program_output_domains_mask)
      .def_readwrite(
          "guidance_program_output_composition",
          &jihad::sim::GncTraceSample::guidance_program_output_composition)
      .def_readwrite("guidance_program_reference_output_domain_mask",
                     &jihad::sim::GncTraceSample::
                         guidance_program_reference_output_domain_mask)
      .def_readwrite("guidance_program_blending",
                     &jihad::sim::GncTraceSample::guidance_program_blending)
      .def_readwrite(
          "guidance_program_blend_from_index",
          &jihad::sim::GncTraceSample::guidance_program_blend_from_index)
      .def_readwrite(
          "guidance_program_blend_to_index",
          &jihad::sim::GncTraceSample::guidance_program_blend_to_index)
      .def_readwrite("guidance_program_blend_alpha",
                     &jihad::sim::GncTraceSample::guidance_program_blend_alpha)
      .def_readwrite(
          "guidance_program_transition_blocked",
          &jihad::sim::GncTraceSample::guidance_program_transition_blocked)
      .def_readwrite(
          "guidance_has_frg_reference_tracking",
          &jihad::sim::GncTraceSample::guidance_has_frg_reference_tracking)
      .def_readwrite("guidance_frg_phase",
                     &jihad::sim::GncTraceSample::guidance_frg_phase)
      .def_readwrite(
          "guidance_frg_has_attitude_reference",
          &jihad::sim::GncTraceSample::guidance_frg_has_attitude_reference)
      .def_readwrite(
          "guidance_frg_attitude_lower_index",
          &jihad::sim::GncTraceSample::guidance_frg_attitude_lower_index)
      .def_readwrite(
          "guidance_frg_attitude_upper_index",
          &jihad::sim::GncTraceSample::guidance_frg_attitude_upper_index)
      .def_readwrite("guidance_frg_attitude_alpha",
                     &jihad::sim::GncTraceSample::guidance_frg_attitude_alpha)
      .def_readwrite("guidance_frg_pitch_table_rad",
                     &jihad::sim::GncTraceSample::guidance_frg_pitch_table_rad)
      .def_readwrite(
          "guidance_frg_bearing_table_rad",
          &jihad::sim::GncTraceSample::guidance_frg_bearing_table_rad)
      .def_readwrite("guidance_frg_pitch_trim_rad",
                     &jihad::sim::GncTraceSample::guidance_frg_pitch_trim_rad)
      .def_readwrite("guidance_frg_bearing_trim_rad",
                     &jihad::sim::GncTraceSample::guidance_frg_bearing_trim_rad)
      .def_readwrite(
          "guidance_frg_pitch_effective_cmd_rad",
          &jihad::sim::GncTraceSample::guidance_frg_pitch_effective_cmd_rad)
      .def_readwrite(
          "guidance_frg_bearing_effective_cmd_rad",
          &jihad::sim::GncTraceSample::guidance_frg_bearing_effective_cmd_rad)
      .def_readwrite(
          "guidance_frg_pitch_measured_rad",
          &jihad::sim::GncTraceSample::guidance_frg_pitch_measured_rad)
      .def_readwrite(
          "guidance_frg_bearing_measured_rad",
          &jihad::sim::GncTraceSample::guidance_frg_bearing_measured_rad)
      .def_readwrite(
          "guidance_frg_pitch_error_raw_rad",
          &jihad::sim::GncTraceSample::guidance_frg_pitch_error_raw_rad)
      .def_readwrite(
          "guidance_frg_pitch_error_applied_rad",
          &jihad::sim::GncTraceSample::guidance_frg_pitch_error_applied_rad)
      .def_readwrite(
          "guidance_frg_bearing_error_rad",
          &jihad::sim::GncTraceSample::guidance_frg_bearing_error_rad)
      .def_readwrite(
          "guidance_frg_has_lateral_reference",
          &jihad::sim::GncTraceSample::guidance_frg_has_lateral_reference)
      .def_readwrite(
          "guidance_frg_lateral_lower_index",
          &jihad::sim::GncTraceSample::guidance_frg_lateral_lower_index)
      .def_readwrite(
          "guidance_frg_lateral_upper_index",
          &jihad::sim::GncTraceSample::guidance_frg_lateral_upper_index)
      .def_readwrite("guidance_frg_lateral_alpha",
                     &jihad::sim::GncTraceSample::guidance_frg_lateral_alpha)
      .def_readwrite(
          "guidance_frg_lateral_pos_cmd_m",
          &jihad::sim::GncTraceSample::guidance_frg_lateral_pos_cmd_m)
      .def_readwrite(
          "guidance_frg_lateral_vel_cmd_mps",
          &jihad::sim::GncTraceSample::guidance_frg_lateral_vel_cmd_mps)
      .def_readwrite(
          "guidance_frg_lateral_pos_measured_m",
          &jihad::sim::GncTraceSample::guidance_frg_lateral_pos_measured_m)
      .def_readwrite(
          "guidance_frg_lateral_vel_measured_mps",
          &jihad::sim::GncTraceSample::guidance_frg_lateral_vel_measured_mps)
      .def_readwrite(
          "guidance_frg_lateral_pos_error_m",
          &jihad::sim::GncTraceSample::guidance_frg_lateral_pos_error_m)
      .def_readwrite(
          "guidance_frg_lateral_vel_error_mps",
          &jihad::sim::GncTraceSample::guidance_frg_lateral_vel_error_mps)
      .def_readwrite("guidance_frg_lateral_vel_error_weighted_m",
                     &jihad::sim::GncTraceSample::
                         guidance_frg_lateral_vel_error_weighted_m)
      .def_readwrite("guidance_frg_lateral_gain",
                     &jihad::sim::GncTraceSample::guidance_frg_lateral_gain)
      .def_readwrite("guidance_frg_lateral_limit_g",
                     &jihad::sim::GncTraceSample::guidance_frg_lateral_limit_g)
      .def_readwrite(
          "guidance_frg_lateral_accel_cmd_g",
          &jihad::sim::GncTraceSample::guidance_frg_lateral_accel_cmd_g)
      .def_readwrite(
          "guidance_frg_accel_feedback_pitch_g",
          &jihad::sim::GncTraceSample::guidance_frg_accel_feedback_pitch_g)
      .def_readwrite(
          "guidance_frg_accel_feedback_yaw_g",
          &jihad::sim::GncTraceSample::guidance_frg_accel_feedback_yaw_g)
      .def_readwrite("guidance_frg_terminal_yaw_law",
                     &jihad::sim::GncTraceSample::guidance_frg_terminal_yaw_law)
      .def_readwrite(
          "guidance_frg_terminal_bias_limit_g",
          &jihad::sim::GncTraceSample::guidance_frg_terminal_bias_limit_g)
      .def_readwrite(
          "guidance_frg_terminal_pitch_limit_g",
          &jihad::sim::GncTraceSample::guidance_frg_terminal_pitch_limit_g)
      .def_readwrite(
          "guidance_frg_terminal_yaw_limit_g",
          &jihad::sim::GncTraceSample::guidance_frg_terminal_yaw_limit_g)
      .def_readwrite(
          "guidance_frg_terminal_pitch_gate_blocked",
          &jihad::sim::GncTraceSample::guidance_frg_terminal_pitch_gate_blocked)
      .def_readwrite(
          "guidance_frg_terminal_yaw_gate_blocked",
          &jihad::sim::GncTraceSample::guidance_frg_terminal_yaw_gate_blocked)
      .def_readwrite(
          "guidance_frg_terminal_signed_downrange_m",
          &jihad::sim::GncTraceSample::guidance_frg_terminal_signed_downrange_m)
      .def_readwrite("guidance_frg_terminal_forward_velocity_mps",
                     &jihad::sim::GncTraceSample::
                         guidance_frg_terminal_forward_velocity_mps)
      .def_readwrite("guidance_frg_launch_gate_held",
                     &jihad::sim::GncTraceSample::guidance_frg_launch_gate_held)
      .def_readwrite("guidance_frg_pressure_regime",
                     &jihad::sim::GncTraceSample::guidance_frg_pressure_regime)
      .def_readwrite(
          "guidance_frg_pressure_coordinate_semantics",
          &jihad::sim::GncTraceSample::
              guidance_frg_pressure_coordinate_semantics)
      .def_readwrite(
          "guidance_frg_surface_mach_coordinate",
          &jihad::sim::GncTraceSample::guidance_frg_surface_mach_coordinate)
      .def_readwrite(
          "guidance_frg_inner_rate_pitch_enabled",
          &jihad::sim::GncTraceSample::guidance_frg_inner_rate_pitch_enabled)
      .def_readwrite(
          "guidance_frg_inner_rate_yaw_enabled",
          &jihad::sim::GncTraceSample::guidance_frg_inner_rate_yaw_enabled)
      .def_readwrite(
          "guidance_frg_rate_axis_convention",
          &jihad::sim::GncTraceSample::guidance_frg_rate_axis_convention)
      .def_readwrite(
          "guidance_frg_yaw_command_axis_convention",
          &jihad::sim::GncTraceSample::guidance_frg_yaw_command_axis_convention)
      .def_readwrite(
          "guidance_frg_angular_rate_reference",
          &jihad::sim::GncTraceSample::guidance_frg_angular_rate_reference)
      .def_readwrite(
          "guidance_frg_roll_attitude_reference",
          &jihad::sim::GncTraceSample::guidance_frg_roll_attitude_reference)
      .def_readwrite(
          "guidance_frg_control_bank_angle_rad",
          &jihad::sim::GncTraceSample::guidance_frg_control_bank_angle_rad)
      .def_readwrite(
          "guidance_frg_pitch_rate_feedback_mode",
          &jihad::sim::GncTraceSample::guidance_frg_pitch_rate_feedback_mode)
      .def_readwrite(
          "guidance_frg_accel_feedback_output_semantics",
          &jihad::sim::GncTraceSample::
              guidance_frg_accel_feedback_output_semantics)
      .def_readwrite(
          "guidance_frg_pitch_control_sign",
          &jihad::sim::GncTraceSample::guidance_frg_pitch_control_sign)
      .def_readwrite(
          "guidance_frg_yaw_control_sign",
          &jihad::sim::GncTraceSample::guidance_frg_yaw_control_sign)
      .def_readwrite(
          "guidance_frg_effective_qbar_pa",
          &jihad::sim::GncTraceSample::guidance_frg_effective_qbar_pa)
      .def_readwrite(
          "guidance_frg_guidance_qbar_pa",
          &jihad::sim::GncTraceSample::guidance_frg_guidance_qbar_pa)
      .def_readwrite(
          "guidance_frg_has_guidance_qbar_sample",
          &jihad::sim::GncTraceSample::
              guidance_frg_has_guidance_qbar_sample)
      .def_readwrite(
          "guidance_frg_guidance_qbar_sample_boundary",
          &jihad::sim::GncTraceSample::
              guidance_frg_guidance_qbar_sample_boundary)
      .def_readwrite(
          "guidance_frg_boost_peak_latched",
          &jihad::sim::GncTraceSample::guidance_frg_boost_peak_latched)
      .def_readwrite(
          "guidance_frg_terminal_falling_latched",
          &jihad::sim::GncTraceSample::guidance_frg_terminal_falling_latched)
          DEF_TRACE_VEC3(guidance_frg_control_input_cmd)
              DEF_TRACE_VEC4(guidance_frg_active_gains)
                  DEF_TRACE_VEC3(guidance_frg_virtual_fin_cmd)
      .def_readwrite(
          "guidance_frg_pitch_command_applied_rad",
          &jihad::sim::GncTraceSample::guidance_frg_pitch_command_applied_rad)
      .def_readwrite(
          "guidance_frg_pitch_integrand_applied_rad",
          &jihad::sim::GncTraceSample::guidance_frg_pitch_integrand_applied_rad)
      .def_readwrite(
          "guidance_frg_pitch_rate_filter_body_z_rad_s",
          &jihad::sim::GncTraceSample::
              guidance_frg_pitch_rate_filter_body_z_rad_s)
      .def_readwrite(
          "guidance_frg_pitch_rate_feedback_rad_s",
          &jihad::sim::GncTraceSample::guidance_frg_pitch_rate_feedback_rad_s)
      .def_readwrite(
          "guidance_frg_pitch_outer_integrator_rad",
          &jihad::sim::GncTraceSample::guidance_frg_pitch_outer_integrator_rad)
      .def_readwrite(
          "guidance_frg_pitch_attitude_term_rad",
          &jihad::sim::GncTraceSample::guidance_frg_pitch_attitude_term_rad)
      .def_readwrite(
          "guidance_frg_pitch_rate_term_rad",
          &jihad::sim::GncTraceSample::guidance_frg_pitch_rate_term_rad)
      .def_readwrite(
          "guidance_frg_pitch_inner_integrator_term_rad",
          &jihad::sim::GncTraceSample::
              guidance_frg_pitch_inner_integrator_term_rad)
      .def_readwrite(
          "guidance_frg_pitch_output_pre_rotation_rad",
          &jihad::sim::GncTraceSample::guidance_frg_pitch_output_pre_rotation_rad)
      .def_readwrite(
          "guidance_frg_pitch_equation_sum_rad",
          &jihad::sim::GncTraceSample::guidance_frg_pitch_equation_sum_rad)
      .def_readwrite(
          "guidance_frg_pitch_equation_residual_rad",
          &jihad::sim::GncTraceSample::guidance_frg_pitch_equation_residual_rad)
      .def_readwrite(
          "guidance_frg_pitch_command_limit_rad",
          &jihad::sim::GncTraceSample::guidance_frg_pitch_command_limit_rad)
      .def_readwrite(
          "guidance_frg_yaw_command_applied_rad",
          &jihad::sim::GncTraceSample::guidance_frg_yaw_command_applied_rad)
      .def_readwrite(
          "guidance_frg_yaw_integrand_applied_rad",
          &jihad::sim::GncTraceSample::guidance_frg_yaw_integrand_applied_rad)
      .def_readwrite(
          "guidance_frg_yaw_rate_filter_body_y_rad_s",
          &jihad::sim::GncTraceSample::guidance_frg_yaw_rate_filter_body_y_rad_s)
      .def_readwrite(
          "guidance_frg_yaw_rate_feedback_rad_s",
          &jihad::sim::GncTraceSample::guidance_frg_yaw_rate_feedback_rad_s)
      .def_readwrite("guidance_frg_yaw_gain_att",
                     &jihad::sim::GncTraceSample::guidance_frg_yaw_gain_att)
      .def_readwrite("guidance_frg_yaw_gain_rate",
                     &jihad::sim::GncTraceSample::guidance_frg_yaw_gain_rate)
      .def_readwrite("guidance_frg_yaw_gain_int",
                     &jihad::sim::GncTraceSample::guidance_frg_yaw_gain_int)
      .def_readwrite(
          "guidance_frg_yaw_outer_integrator_rad",
          &jihad::sim::GncTraceSample::guidance_frg_yaw_outer_integrator_rad)
      .def_readwrite(
          "guidance_frg_yaw_attitude_term_rad",
          &jihad::sim::GncTraceSample::guidance_frg_yaw_attitude_term_rad)
      .def_readwrite("guidance_frg_yaw_rate_term_rad",
                     &jihad::sim::GncTraceSample::guidance_frg_yaw_rate_term_rad)
      .def_readwrite(
          "guidance_frg_yaw_inner_integrator_term_rad",
          &jihad::sim::GncTraceSample::guidance_frg_yaw_inner_integrator_term_rad)
      .def_readwrite(
          "guidance_frg_yaw_output_pre_rotation_rad",
          &jihad::sim::GncTraceSample::guidance_frg_yaw_output_pre_rotation_rad)
      .def_readwrite(
          "guidance_frg_yaw_equation_sum_rad",
          &jihad::sim::GncTraceSample::guidance_frg_yaw_equation_sum_rad)
      .def_readwrite(
          "guidance_frg_yaw_equation_residual_rad",
          &jihad::sim::GncTraceSample::guidance_frg_yaw_equation_residual_rad)
      .def_readwrite(
          "guidance_frg_yaw_command_limit_rad",
          &jihad::sim::GncTraceSample::guidance_frg_yaw_command_limit_rad)
                      DEF_TRACE_VEC3(control_moment_body)
                          DEF_TRACE_VEC3(control_force_body)
      .def_readwrite("control_saturated",
                     &jihad::sim::GncTraceSample::control_saturated)
      .def_readwrite("control_has_rcs_request",
                     &jihad::sim::GncTraceSample::control_has_rcs_request)
      .def_readwrite("control_rcs_request_count",
                     &jihad::sim::GncTraceSample::control_rcs_request_count)
      .def_readwrite("control_rcs_request_l1",
                     &jihad::sim::GncTraceSample::control_rcs_request_l1)
      .def_readwrite("control_diag_kind",
                     &jihad::sim::GncTraceSample::control_diag_kind)
      .def_readwrite("control_has_pid_integrators",
                     &jihad::sim::GncTraceSample::control_has_pid_integrators)
          DEF_TRACE_VEC3(control_omega_integrator)
              DEF_TRACE_VEC3(control_attitude_integrator)
      .def_readwrite("control_has_lqr_diagnostics",
                     &jihad::sim::GncTraceSample::control_has_lqr_diagnostics)
      .def_readwrite("control_lqr_gain_rows",
                     &jihad::sim::GncTraceSample::control_lqr_gain_rows)
      .def_readwrite("control_lqr_gain_cols",
                     &jihad::sim::GncTraceSample::control_lqr_gain_cols)
      .def_readwrite("control_lqr_gain_fro_norm",
                     &jihad::sim::GncTraceSample::control_lqr_gain_fro_norm)
      .def_readwrite("control_lqr_cost_trace",
                     &jihad::sim::GncTraceSample::control_lqr_cost_trace)
      .def_readwrite("control_lqr_dare_iterations",
                     &jihad::sim::GncTraceSample::control_lqr_dare_iterations)
      .def_readwrite(
          "control_has_sliding_diagnostics",
          &jihad::sim::GncTraceSample::control_has_sliding_diagnostics)
          DEF_TRACE_VEC3(control_sliding_surface)
              DEF_TRACE_VEC3(control_unsat_moment_body)
      .def_readwrite("control_has_mpc_diagnostics",
                     &jihad::sim::GncTraceSample::control_has_mpc_diagnostics)
      .def_readwrite("control_mpc_iterations",
                     &jihad::sim::GncTraceSample::control_mpc_iterations)
      .def_readwrite("control_mpc_converged",
                     &jihad::sim::GncTraceSample::control_mpc_converged)
      .def_readwrite("control_mpc_primal_residual",
                     &jihad::sim::GncTraceSample::control_mpc_primal_residual)
      .def_readwrite("control_mpc_dual_residual",
                     &jihad::sim::GncTraceSample::control_mpc_dual_residual)
      .def_readwrite("control_mpc_solution_l1",
                     &jihad::sim::GncTraceSample::control_mpc_solution_l1)
      .def_readwrite("control_has_hinf_diagnostics",
                     &jihad::sim::GncTraceSample::control_has_hinf_diagnostics)
      .def_readwrite("control_hinf_controller_order",
                     &jihad::sim::GncTraceSample::control_hinf_controller_order)
      .def_readwrite("control_hinf_state_l1",
                     &jihad::sim::GncTraceSample::control_hinf_state_l1)
      // J-GNC-GAINTRACE — live individual-gain time-history.
      .def_readwrite("control_has_active_gains",
                     &jihad::sim::GncTraceSample::control_has_active_gains)
      .def_readwrite("control_active_gain_count",
                     &jihad::sim::GncTraceSample::control_active_gain_count)
      .def_property_readonly("control_active_gains",
                             [](const jihad::sim::GncTraceSample &s) {
                               return std::vector<double>(
                                   s.control_active_gains.begin(),
                                   s.control_active_gains.end());
                             })
      // J-GNC-HINGE — per-fin hinge-moment time-history.
      .def_readwrite("has_hinge_moment",
                     &jihad::sim::GncTraceSample::has_hinge_moment)
          DEF_TRACE_VEC4(hinge_moment_per_fin_Nm)
              DEF_TRACE_VEC4(actuator_fin_cmd)
      .def_readwrite("actuator_tvc_gimbal_pitch",
                     &jihad::sim::GncTraceSample::actuator_tvc_gimbal_pitch)
      .def_readwrite("actuator_tvc_gimbal_yaw",
                     &jihad::sim::GncTraceSample::actuator_tvc_gimbal_yaw)
      .def_readwrite("actuator_rcs_pulse_count",
                     &jihad::sim::GncTraceSample::actuator_rcs_pulse_count)
      .def_readwrite("actuator_rcs_pulse_l1",
                     &jihad::sim::GncTraceSample::actuator_rcs_pulse_l1)
          DEF_TRACE_VEC4(actual_fin_deflections)
      .def_property_readonly("fin_pos_saturated",
                             [](const jihad::sim::GncTraceSample &s) {
                               return std::vector<bool>(
                                   s.fin_pos_saturated.begin(),
                                   s.fin_pos_saturated.end());
                             })
      .def_property_readonly("fin_rate_saturated",
                             [](const jihad::sim::GncTraceSample &s) {
                               return std::vector<bool>(
                                   s.fin_rate_saturated.begin(),
                                   s.fin_rate_saturated.end());
                             })
      .def_readwrite("any_saturated",
                     &jihad::sim::GncTraceSample::any_saturated)
      .def_readwrite("motor_anomaly",
                     &jihad::sim::GncTraceSample::motor_anomaly)
      .def_readwrite("mach", &jihad::sim::GncTraceSample::mach)
      .def_readwrite("dynamic_pressure",
                     &jihad::sim::GncTraceSample::dynamic_pressure)
      .def_readwrite("alpha", &jihad::sim::GncTraceSample::alpha)
      .def_readwrite("beta", &jihad::sim::GncTraceSample::beta)
      .def_readwrite("CA", &jihad::sim::GncTraceSample::CA)
      .def_readwrite("CN", &jihad::sim::GncTraceSample::CN)
      .def_readwrite("CM", &jihad::sim::GncTraceSample::CM)
      .def_readwrite("CM_static", &jihad::sim::GncTraceSample::CM_static)
      .def_readwrite("CM_damping", &jihad::sim::GncTraceSample::CM_damping)
      .def_readwrite("CM_control", &jihad::sim::GncTraceSample::CM_control)
      .def_readwrite("CM_reference_transfer",
                     &jihad::sim::GncTraceSample::CM_reference_transfer)
          DEF_TRACE_VEC3(forces_body) DEF_TRACE_VEC3(moments_body);

#undef DEF_TRACE_VEC3
#undef DEF_TRACE_VEC4

  py::class_<jihad::sim::ClosedLoopRunner>(msim, "ClosedLoopRunner")
      .def(py::init<jihad::sim::Simulator &,
                    std::shared_ptr<jihad::gnc::NavigationBackend>,
                    std::shared_ptr<jihad::gnc::GuidanceLaw>,
                    std::shared_ptr<jihad::gnc::AutopilotBackend>,
                    std::shared_ptr<jihad::gnc::ActuatorAllocator>,
                    std::optional<jihad::gnc::TargetState>,
                    std::optional<jihad::gnc::NoisyTruthConfig>,
                    std::optional<jihad::sim::RateConfig>,
                    std::optional<jihad::sim::sensor_models::SeekerLosConfig>,
                    std::optional<jihad::sim::SensorPhaseMask>,
                    std::optional<jihad::sim::SensorFaultInjection>,
                    std::optional<jihad::gnc::AutothrottleConfig>,
                    std::optional<jihad::sim::CalibrationConfig>,
                    std::optional<jihad::Scalar>, std::optional<jihad::Scalar>,
                    bool>(),
           py::arg("sim"), py::arg("nav"), py::arg("guidance"),
           py::arg("autopilot"), py::arg("allocator"),
           py::arg("target") = std::nullopt,
           py::arg("imu_config") = std::nullopt,
           py::arg("rates") = std::nullopt,
           py::arg("seeker_los") = std::nullopt,
           py::arg("sensor_phase_mask") = std::nullopt,
           py::arg("faults") = std::nullopt,
           py::arg("autothrottle") = std::nullopt,
           py::arg("imu_calibration") = std::nullopt,
           py::arg("control_start_delay_s") = std::nullopt,
           py::arg("intercept_radius_m") = std::nullopt,
           py::arg("ideal_guidance_tracking") = false,
           py::keep_alive<1, 2>(), // sim
           py::keep_alive<1, 3>(), // nav
           py::keep_alive<1, 4>(), // guidance
           py::keep_alive<1, 5>(), // autopilot
           py::keep_alive<1, 6>()) // allocator
      .def("step", &jihad::sim::ClosedLoopRunner::step,
           "Single tick. Returns ``True`` if simulation should continue.")
      .def("run", &jihad::sim::ClosedLoopRunner::run,
           "Loop ``step()`` until termination. Pure C++ tick body — no "
           "Python callback per tick (SR-CTL-TB-002).",
           py::call_guard<py::gil_scoped_release>())
      .def("run_interruptible",
           &jihad::sim::ClosedLoopRunner::run_interruptible,
           py::arg("cancellation"),
           "Loop until physical termination or cooperative cancellation. "
           "Returns false only when cancelled.",
           py::call_guard<py::gil_scoped_release>())
      .def("set_trace_enabled",
           &jihad::sim::ClosedLoopRunner::set_trace_enabled,
           py::arg("enabled"))
      .def_property_readonly("trace_enabled",
                             &jihad::sim::ClosedLoopRunner::trace_enabled)
      .def("reset_counters", &jihad::sim::ClosedLoopRunner::reset_counters)
      .def("set_intercept_radius_m",
           &jihad::sim::ClosedLoopRunner::set_intercept_radius_m,
           py::arg("intercept_radius_m"))
      .def("clear_intercept_radius",
           &jihad::sim::ClosedLoopRunner::clear_intercept_radius)
      .def_property_readonly("tick_count",
                             &jihad::sim::ClosedLoopRunner::tick_count)
      .def_property_readonly("last_tick_us",
                             &jihad::sim::ClosedLoopRunner::last_tick_us)
      .def_property_readonly("sat_flag",
                             &jihad::sim::ClosedLoopRunner::sat_flag)
      .def_property_readonly("uses_simulated_imu",
                             &jihad::sim::ClosedLoopRunner::uses_simulated_imu)
      .def_property_readonly("uses_seeker_los",
                             &jihad::sim::ClosedLoopRunner::uses_seeker_los)
      .def_property_readonly("uses_sensor_faults",
                             &jihad::sim::ClosedLoopRunner::uses_sensor_faults)
      // J-R7.CH7.4 — seeker sample-rate decoupling diagnostics (Zarchan Ch.7).
      .def_property_readonly("seeker_stride",
                             &jihad::sim::ClosedLoopRunner::seeker_stride)
      .def_property_readonly(
          "seeker_sample_interval_s",
          &jihad::sim::ClosedLoopRunner::seeker_sample_interval_s)
      .def_property_readonly("seeker_fires",
                             &jihad::sim::ClosedLoopRunner::seeker_fires)
      // J-R7.CH7.5 — true when the target-maneuver estimator drives APN/OPN.
      .def_property_readonly(
          "uses_target_maneuver_estimator",
          &jihad::sim::ClosedLoopRunner::uses_target_maneuver_estimator)
      // J-R7.36.7 — multi-rate diagnostics.
      .def_property_readonly("multi_rate_enabled",
                             &jihad::sim::ClosedLoopRunner::multi_rate_enabled)
      .def_property_readonly("nav_fires",
                             &jihad::sim::ClosedLoopRunner::nav_fires)
      .def_property_readonly("guidance_fires",
                             &jihad::sim::ClosedLoopRunner::guidance_fires)
      .def_property_readonly("control_fires",
                             &jihad::sim::ClosedLoopRunner::control_fires)
      .def_property_readonly("allocation_fires",
                             &jihad::sim::ClosedLoopRunner::allocation_fires)
      .def_property_readonly("wcet_affected_ticks",
                             &jihad::sim::ClosedLoopRunner::wcet_affected_ticks)
      .def_property_readonly("wcet_skip_ticks",
                             &jihad::sim::ClosedLoopRunner::wcet_skip_ticks)
      .def_property_readonly(
          "wcet_nav_time_offset_s",
          &jihad::sim::ClosedLoopRunner::wcet_nav_time_offset_s)
      .def_property_readonly(
          "imu_saturate_window_samples",
          &jihad::sim::ClosedLoopRunner::imu_saturate_window_samples)
      .def_property_readonly(
          "imu_saturate_clipped_samples",
          &jihad::sim::ClosedLoopRunner::imu_saturate_clipped_samples)
      .def_property_readonly(
          "imu_saturate_clipped_components",
          &jihad::sim::ClosedLoopRunner::imu_saturate_clipped_components)
      .def_property_readonly(
          "imu_saturate_max_clip_delta",
          &jihad::sim::ClosedLoopRunner::imu_saturate_max_clip_delta)
      .def_property_readonly(
          "imu_bias_walk_window_samples",
          &jihad::sim::ClosedLoopRunner::imu_bias_walk_window_samples)
      .def_property_readonly(
          "imu_bias_walk_changed_samples",
          &jihad::sim::ClosedLoopRunner::imu_bias_walk_changed_samples)
      .def_property_readonly(
          "imu_bias_walk_max_abs_offset",
          &jihad::sim::ClosedLoopRunner::imu_bias_walk_max_abs_offset)
      .def_property_readonly(
          "gps_dropout_window_ticks",
          &jihad::sim::ClosedLoopRunner::gps_dropout_window_ticks)
      .def_property_readonly(
          "gps_dropout_changed_ticks",
          &jihad::sim::ClosedLoopRunner::gps_dropout_changed_ticks)
      .def_property_readonly(
          "gps_dropout_consumed_nav_updates",
          &jihad::sim::ClosedLoopRunner::gps_dropout_consumed_nav_updates)
      .def_property_readonly("navigation_failed",
                             &jihad::sim::ClosedLoopRunner::navigation_failed)
      .def_property_readonly("navigation_failure_reason",
                             [](const jihad::sim::ClosedLoopRunner &runner) {
                               return static_cast<int>(
                                   runner.navigation_failure_reason());
                             })
      .def_property_readonly("intercept_radius_m",
                             &jihad::sim::ClosedLoopRunner::intercept_radius_m)
      .def_property_readonly("termination_reason",
                             &jihad::sim::ClosedLoopRunner::termination_reason)
      .def_property_readonly(
          "terminated_on_target_intercept",
          &jihad::sim::ClosedLoopRunner::terminated_on_target_intercept)
      .def_property_readonly(
          "last_nav",
          [](const jihad::sim::ClosedLoopRunner &r) { return r.last_nav(); })
      .def_property_readonly("last_guidance_cmd",
                             [](const jihad::sim::ClosedLoopRunner &r) {
                               return r.last_guidance_cmd();
                             })
      .def_property_readonly("last_control_cmd",
                             [](const jihad::sim::ClosedLoopRunner &r) {
                               return r.last_control_cmd();
                             })
      .def_property_readonly("last_actuator_cmd",
                             [](const jihad::sim::ClosedLoopRunner &r) {
                               return r.last_actuator_cmd();
                             })
      .def_property_readonly(
          "trace",
          [](const jihad::sim::ClosedLoopRunner &r) { return r.trace(); })
      // MAJOR-2 — analytic CPA miss for the engagement (Zarchan Ch.2/Ch.3).
      // ``has_target == False`` ⇒ open-loop / no target ⇒ miss unavailable
      // (Rule #36 provenance). @req SR-CTL-TB-MISS-001
      .def_property_readonly("engagement_miss",
                             [](const jihad::sim::ClosedLoopRunner &r) {
                               return r.engagement_miss();
                             });

  // -- Design-time analytical estimators (Phase 5.9, Wave 0) -----------
  // Reduced-order Barrowman static margin + T/W. Used by composer UI for
  // live constraint badges. Same C++ implementation also compiled to WASM
  // for browser-side execution; pybind exposure here serves as the parity
  // baseline (test_wasm_parity.py).
  auto mdesign = m.def_submodule(
      "design", "Design-time analytical estimators (Barrowman, T/W).");

  py::enum_<jihad::design::NoseShape>(mdesign, "NoseShape")
      .value("Conical", jihad::design::NoseShape::Conical)
      .value("Ogive", jihad::design::NoseShape::Ogive)
      .value("Parabolic", jihad::design::NoseShape::Parabolic)
      .value("VonKarman", jihad::design::NoseShape::VonKarman)
      .export_values();

  py::class_<jihad::design::NoseConeGeom>(mdesign, "NoseConeGeom")
      .def(py::init<>())
      .def_readwrite("shape", &jihad::design::NoseConeGeom::shape)
      .def_readwrite("length_m", &jihad::design::NoseConeGeom::length_m)
      .def_readwrite("base_diameter_m",
                     &jihad::design::NoseConeGeom::base_diameter_m);

  py::class_<jihad::design::BodyTubeGeom>(mdesign, "BodyTubeGeom")
      .def(py::init<>())
      .def_readwrite("length_m", &jihad::design::BodyTubeGeom::length_m)
      .def_readwrite("diameter_m", &jihad::design::BodyTubeGeom::diameter_m);

  py::class_<jihad::design::FinSetGeom>(mdesign, "FinSetGeom")
      .def(py::init<>())
      .def_readwrite("count", &jihad::design::FinSetGeom::count)
      .def_readwrite("root_chord_m", &jihad::design::FinSetGeom::root_chord_m)
      .def_readwrite("tip_chord_m", &jihad::design::FinSetGeom::tip_chord_m)
      .def_readwrite("semi_span_m", &jihad::design::FinSetGeom::semi_span_m)
      .def_readwrite("sweep_length_m",
                     &jihad::design::FinSetGeom::sweep_length_m)
      .def_readwrite("position_from_nose_m",
                     &jihad::design::FinSetGeom::position_from_nose_m);

  py::class_<jihad::design::WingSetGeom>(mdesign, "WingSetGeom")
      .def(py::init<>())
      .def_readwrite("count", &jihad::design::WingSetGeom::count)
      .def_readwrite("root_chord_m", &jihad::design::WingSetGeom::root_chord_m)
      .def_readwrite("tip_chord_m", &jihad::design::WingSetGeom::tip_chord_m)
      .def_readwrite("span_m", &jihad::design::WingSetGeom::span_m)
      .def_readwrite("sweep_deg", &jihad::design::WingSetGeom::sweep_deg)
      .def_readwrite("position_from_nose_m",
                     &jihad::design::WingSetGeom::position_from_nose_m)
      .def_readwrite("incidence_deg",
                     &jihad::design::WingSetGeom::incidence_deg);

  py::class_<jihad::design::DesignSpec>(mdesign, "DesignSpec")
      .def(py::init<>())
      .def_readwrite("nose", &jihad::design::DesignSpec::nose)
      .def_readwrite("body", &jihad::design::DesignSpec::body)
      .def_readwrite("fins_tail", &jihad::design::DesignSpec::fins_tail)
      .def_readwrite("has_canard", &jihad::design::DesignSpec::has_canard)
      .def_readwrite("fins_canard", &jihad::design::DesignSpec::fins_canard)
      .def_readwrite("has_wing", &jihad::design::DesignSpec::has_wing)
      .def_readwrite("wing", &jihad::design::DesignSpec::wing)
      .def_readwrite("mass_dry_kg", &jihad::design::DesignSpec::mass_dry_kg)
      .def_readwrite("mass_propellant_kg",
                     &jihad::design::DesignSpec::mass_propellant_kg)
      // J-R7.10.6 — Payload as first-class field (mirrors Embind binding
      // in core_cpp/src/wasm/wasm_bindings.cpp). Default 0 in DesignSpec
      // keeps every pre-J-R7.10.6 caller bit-exact (Rule #20).
      .def_readwrite("payload_mass_kg",
                     &jihad::design::DesignSpec::payload_mass_kg)
      .def_readwrite("xcg_dry_m", &jihad::design::DesignSpec::xcg_dry_m)
      .def_readwrite("xcg_full_m", &jihad::design::DesignSpec::xcg_full_m)
      .def_readwrite("thrust_max_N", &jihad::design::DesignSpec::thrust_max_N)
      .def_readwrite("burn_time_s", &jihad::design::DesignSpec::burn_time_s);

  py::class_<jihad::design::AeroContribution>(mdesign, "AeroContribution")
      .def(py::init<>())
      .def_readonly("CN_alpha_per_rad",
                    &jihad::design::AeroContribution::CN_alpha_per_rad)
      .def_readonly("x_cp_m_from_nose",
                    &jihad::design::AeroContribution::x_cp_m_from_nose);

  py::class_<jihad::design::StaticMarginResult>(mdesign, "StaticMarginResult")
      .def(py::init<>())
      .def_readonly("CN_alpha_total_per_rad",
                    &jihad::design::StaticMarginResult::CN_alpha_total_per_rad)
      .def_readonly("x_cp_m_from_nose",
                    &jihad::design::StaticMarginResult::x_cp_m_from_nose)
      .def_readonly("x_cg_m_from_nose",
                    &jihad::design::StaticMarginResult::x_cg_m_from_nose)
      .def_readonly("static_margin_calibers",
                    &jihad::design::StaticMarginResult::static_margin_calibers)
      .def_readonly("d_ref_m", &jihad::design::StaticMarginResult::d_ref_m)
      // Rule #72 (Approximation Regime Coverage) — SG-8 closure: every
      // result exposes the Mach the wing branch was evaluated at, so
      // downstream consumers (Page 1.9 badge, Rule #18 classifier) can
      // render or guard on the regime context.
      .def_readonly("mach", &jihad::design::StaticMarginResult::mach);

  // Rule #72 envelope result.
  py::class_<jihad::design::StaticMarginEnvelopeResult>(
      mdesign, "StaticMarginEnvelopeResult")
      .def(py::init<>())
      .def_readonly("worst_case",
                    &jihad::design::StaticMarginEnvelopeResult::worst_case)
      .def_readonly("mach_min",
                    &jihad::design::StaticMarginEnvelopeResult::mach_min)
      .def_readonly("mach_max",
                    &jihad::design::StaticMarginEnvelopeResult::mach_max)
      .def_readonly("samples",
                    &jihad::design::StaticMarginEnvelopeResult::samples);

  mdesign.def("nose_contribution", &jihad::design::nose_contribution,
              py::arg("nose"));
  mdesign.def("fins_contribution", &jihad::design::fins_contribution,
              py::arg("fins"), py::arg("body_diameter_at_fins_m"),
              py::arg("d_ref_m"));

  // Wing lift (lifting-surface estimator) —
  // WING_LIFTING_SURFACE_MODELING_PLAN.md.
  mdesign.def("wing_pair_area_m2", &jihad::design::wing_pair_area_m2,
              py::arg("wing"));
  mdesign.def("wing_total_area_m2", &jihad::design::wing_total_area_m2,
              py::arg("wing"));
  mdesign.def("wing_aspect_ratio", &jihad::design::wing_aspect_ratio,
              py::arg("wing"));
  mdesign.def("wing_mac_m", &jihad::design::wing_mac_m, py::arg("wing"));
  mdesign.def("wing_lift_curve_slope_per_rad",
              &jihad::design::wing_lift_curve_slope_per_rad, py::arg("wing"),
              py::arg("mach"));
  mdesign.def("wing_contribution", &jihad::design::wing_contribution,
              py::arg("wing"), py::arg("mach"), py::arg("d_ref_m"));
  mdesign.def("wing_cn_increment", &jihad::design::wing_cn_increment,
              py::arg("wing"), py::arg("mach"), py::arg("alpha_rad"),
              py::arg("d_ref_m"));
  mdesign.def("wing_ca_increment", &jihad::design::wing_ca_increment,
              py::arg("wing"), py::arg("mach"), py::arg("alpha_rad"),
              py::arg("d_ref_m"));
  mdesign.def("wing_incidence_cn0", &jihad::design::wing_incidence_cn0,
              py::arg("wing"), py::arg("mach"), py::arg("d_ref_m"));

  mdesign.def(
      "compute_static_margin", &jihad::design::compute_static_margin,
      py::arg("spec"), py::arg("propellant_fraction_remaining"),
      py::arg("mach") = jihad::design::kDefaultDesignTimeMach,
      "Full Barrowman static margin computation. Returns CN_α, x_cp, x_cg, "
      "static margin in body-diameters (calibers), and the Mach the wing "
      "branch was evaluated at. The optional `mach` arg defaults to 0.3 "
      "for bit-exact backward compat with every pre-J-R7.RULE72.1 caller "
      "(Rule #20); pass the operational Mach (or call the envelope variant) "
      "for off-baseline vehicles (LRASM cruise, ATGM, transonic).");

  // Rule #72 envelope variant — SG-8 closure (J-R7.RULE72.1).
  mdesign.def(
      "compute_static_margin_envelope",
      &jihad::design::compute_static_margin_envelope, py::arg("spec"),
      py::arg("propellant_fraction_remaining"), py::arg("mach_min"),
      py::arg("mach_max"), py::arg("n_samples") = 11,
      "Worst-case (least-stable) static margin sampled uniformly across "
      "[mach_min, mach_max] in n_samples points. Use this for any vehicle "
      "whose operational envelope spans a Mach range where the wing's "
      "CL_α changes appreciably (essentially anything outside Mach "
      "0.25-0.4 — see wing_lift Prandtl-Glauert + transonic behaviour). "
      "The reported worst_case.mach names the Mach the worst SM was "
      "found at, for operator-facing UI provenance (Rule #36).");

  mdesign.def(
      "compute_static_margin_calibers_full_tank",
      &jihad::design::compute_static_margin_calibers_full_tank, py::arg("spec"),
      "Worst-case (most-aft CG) static margin in calibers at the default "
      "design-baseline Mach (0.3). Bit-exact backward compat (Rule #20).");
  mdesign.def(
      "compute_static_margin_calibers_dry",
      &jihad::design::compute_static_margin_calibers_dry, py::arg("spec"),
      "Best-case (most-forward CG) static margin in calibers at the default "
      "design-baseline Mach (0.3). Bit-exact backward compat (Rule #20).");

  // Rule #72 Mach-aware convenience wrappers.
  mdesign.def(
      "compute_static_margin_calibers_full_tank_at_mach",
      &jihad::design::compute_static_margin_calibers_full_tank_at_mach,
      py::arg("spec"), py::arg("mach"),
      "Full-tank SM at the caller-provided Mach (Rule #72 SG-8 closure).");
  mdesign.def("compute_static_margin_calibers_dry_at_mach",
              &jihad::design::compute_static_margin_calibers_dry_at_mach,
              py::arg("spec"), py::arg("mach"),
              "Dry SM at the caller-provided Mach (Rule #72 SG-8 closure).");

  mdesign.def("compute_tw_ratio", &jihad::design::compute_tw_ratio,
              py::arg("spec"), py::arg("propellant_fraction_remaining") = 1.0);
  mdesign.def("compute_tw_ratio_liftoff",
              &jihad::design::compute_tw_ratio_liftoff, py::arg("spec"));
  mdesign.def("compute_tw_ratio_burnout",
              &jihad::design::compute_tw_ratio_burnout, py::arg("spec"));

  // -- Sprint 3 — Actuator sizing chain (GAPS §4) -----------------------
  py::enum_<jihad::design::ActuatorMatchVerdict>(mdesign,
                                                 "ActuatorMatchVerdict")
      .value("Pass", jihad::design::ActuatorMatchVerdict::Pass)
      .value("Warn", jihad::design::ActuatorMatchVerdict::Warn)
      .value("Fail", jihad::design::ActuatorMatchVerdict::Fail)
      .value("NotEvaluated", jihad::design::ActuatorMatchVerdict::NotEvaluated)
      .export_values();

  py::class_<jihad::design::ActuatorCapability>(mdesign, "ActuatorCapability")
      .def(py::init<>())
      .def_readwrite("torque_max_Nm",
                     &jihad::design::ActuatorCapability::torque_max_Nm)
      .def_readwrite("rate_max_dps",
                     &jihad::design::ActuatorCapability::rate_max_dps)
      .def_readwrite("delta_max_deg",
                     &jihad::design::ActuatorCapability::delta_max_deg)
      .def_readwrite("model_order",
                     &jihad::design::ActuatorCapability::model_order)
      .def_readwrite("tau_servo_s",
                     &jihad::design::ActuatorCapability::tau_servo_s)
      .def_readwrite("wn_rad_s", &jihad::design::ActuatorCapability::wn_rad_s)
      .def_readwrite("id", &jihad::design::ActuatorCapability::id);

  py::class_<jihad::design::ActuatorSizingOptions>(mdesign,
                                                   "ActuatorSizingOptions")
      .def(py::init<>())
      .def_readwrite("hinge_moment_Nm",
                     &jihad::design::ActuatorSizingOptions::hinge_moment_Nm)
      .def_readwrite(
          "control_bandwidth_hz",
          &jihad::design::ActuatorSizingOptions::control_bandwidth_hz)
      .def_readwrite(
          "torque_safety_factor",
          &jihad::design::ActuatorSizingOptions::torque_safety_factor)
      .def_readwrite("bandwidth_ratio",
                     &jihad::design::ActuatorSizingOptions::bandwidth_ratio);

  py::class_<jihad::design::ActuatorSizingResult>(mdesign,
                                                  "ActuatorSizingResult")
      .def(py::init<>())
      .def_readonly("required_torque_Nm",
                    &jihad::design::ActuatorSizingResult::required_torque_Nm)
      .def_readonly("required_rate_dps",
                    &jihad::design::ActuatorSizingResult::required_rate_dps)
      .def_readonly("required_bandwidth_hz",
                    &jihad::design::ActuatorSizingResult::required_bandwidth_hz)
      .def_readonly("actuator_bandwidth_hz",
                    &jihad::design::ActuatorSizingResult::actuator_bandwidth_hz)
      .def_readonly("torque_margin",
                    &jihad::design::ActuatorSizingResult::torque_margin)
      .def_readonly("rate_margin",
                    &jihad::design::ActuatorSizingResult::rate_margin)
      .def_readonly("bandwidth_margin",
                    &jihad::design::ActuatorSizingResult::bandwidth_margin)
      .def_readonly("torque_verdict",
                    &jihad::design::ActuatorSizingResult::torque_verdict)
      .def_readonly("rate_verdict",
                    &jihad::design::ActuatorSizingResult::rate_verdict)
      .def_readonly("bandwidth_verdict",
                    &jihad::design::ActuatorSizingResult::bandwidth_verdict)
      .def_readonly("overall_verdict",
                    &jihad::design::ActuatorSizingResult::overall_verdict)
      .def_readonly("torque_undersized",
                    &jihad::design::ActuatorSizingResult::torque_undersized)
      .def_readonly("rate_undersized",
                    &jihad::design::ActuatorSizingResult::rate_undersized)
      .def_readonly("bandwidth_undersized",
                    &jihad::design::ActuatorSizingResult::bandwidth_undersized);

  mdesign.def(
      "required_actuator_torque_Nm",
      &jihad::design::required_actuator_torque_Nm, py::arg("hinge_moment_Nm"),
      py::arg("safety_factor") = jihad::design::DEFAULT_TORQUE_SAFETY_FACTOR);
  mdesign.def("required_actuator_bandwidth_rad_s",
              &jihad::design::required_actuator_bandwidth_rad_s,
              py::arg("control_bandwidth_hz"),
              py::arg("bandwidth_ratio") =
                  jihad::design::DEFAULT_BANDWIDTH_RATIO);
  mdesign.def("required_actuator_rate_dps",
              &jihad::design::required_actuator_rate_dps,
              py::arg("delta_max_deg"), py::arg("actuator_bandwidth_rad_s"));
  mdesign.def("actuator_bandwidth_hz", &jihad::design::actuator_bandwidth_hz,
              py::arg("model_order"), py::arg("tau_servo_s"),
              py::arg("wn_rad_s"));
  mdesign.def("evaluate_actuator_match",
              &jihad::design::evaluate_actuator_match, py::arg("cap"),
              py::arg("opts"),
              "Sprint 3 §4 actuator sizing check — returns "
              "ActuatorSizingResult with per-axis verdicts.");
  mdesign.attr("DEFAULT_TORQUE_SAFETY_FACTOR") =
      jihad::design::DEFAULT_TORQUE_SAFETY_FACTOR;
  mdesign.attr("DEFAULT_BANDWIDTH_RATIO") =
      jihad::design::DEFAULT_BANDWIDTH_RATIO;
  mdesign.attr("DEFAULT_CONTROL_BANDWIDTH_HZ") =
      jihad::design::DEFAULT_CONTROL_BANDWIDTH_HZ;

  // -- Sprint 4 §6.2 — Max-Q envelope check (GAPS §6.2) -------------------
  py::enum_<jihad::design::StructuralClass>(mdesign, "StructuralClass")
      .value("Hobby", jihad::design::StructuralClass::Hobby)
      .value("Amateur", jihad::design::StructuralClass::Amateur)
      .value("Sounding", jihad::design::StructuralClass::Sounding)
      .value("Tactical", jihad::design::StructuralClass::Tactical)
      .value("Exotic", jihad::design::StructuralClass::Exotic);

  py::enum_<jihad::design::QEnvelopeVerdict>(mdesign, "QEnvelopeVerdict")
      .value("Safe", jihad::design::QEnvelopeVerdict::Safe)
      .value("Marginal", jihad::design::QEnvelopeVerdict::Marginal)
      .value("Danger", jihad::design::QEnvelopeVerdict::Danger)
      .value("NotEvaluated", jihad::design::QEnvelopeVerdict::NotEvaluated);

  py::class_<jihad::design::QEnvelopeResult>(mdesign, "QEnvelopeResult")
      .def(py::init<>())
      .def_readonly("max_q_pa", &jihad::design::QEnvelopeResult::max_q_pa)
      .def_readonly("q_threshold_pa",
                    &jihad::design::QEnvelopeResult::q_threshold_pa)
      .def_readonly("margin_ratio",
                    &jihad::design::QEnvelopeResult::margin_ratio)
      .def_readonly("verdict", &jihad::design::QEnvelopeResult::verdict)
      .def_readonly("applied_class",
                    &jihad::design::QEnvelopeResult::applied_class);

  mdesign.def("q_threshold_for_class", &jihad::design::q_threshold_for_class,
              py::arg("sclass"));
  // Explicit signature casts disambiguate from same-named overloads
  // in other design submodules (actuator_sizing already exposes
  // `verdict_label` for ActuatorMatchVerdict).
  mdesign.def("q_envelope_verdict_label",
              static_cast<std::string (*)(jihad::design::QEnvelopeVerdict)>(
                  &jihad::design::verdict_label),
              py::arg("v"));
  mdesign.def("q_envelope_class_label",
              static_cast<std::string (*)(jihad::design::StructuralClass)>(
                  &jihad::design::class_label),
              py::arg("c"));
  mdesign.def("evaluate_q_envelope", &jihad::design::evaluate_q_envelope,
              py::arg("max_q_pa"),
              py::arg("sclass") = jihad::design::StructuralClass::Sounding,
              "Sprint 4 §6.2 max-Q envelope check — returns "
              "QEnvelopeResult{verdict, threshold, margin}.");
  mdesign.attr("Q_THRESHOLD_HOBBY_PA") = jihad::design::Q_THRESHOLD_HOBBY_PA;
  mdesign.attr("Q_THRESHOLD_AMATEUR_PA") =
      jihad::design::Q_THRESHOLD_AMATEUR_PA;
  mdesign.attr("Q_THRESHOLD_SOUNDING_PA") =
      jihad::design::Q_THRESHOLD_SOUNDING_PA;
  mdesign.attr("Q_THRESHOLD_TACTICAL_PA") =
      jihad::design::Q_THRESHOLD_TACTICAL_PA;
  mdesign.attr("Q_THRESHOLD_EXOTIC_PA") = jihad::design::Q_THRESHOLD_EXOTIC_PA;
  mdesign.attr("Q_MARGIN_WARNING_RATIO") =
      jihad::design::Q_MARGIN_WARNING_RATIO;

  // -- Ballistic estimator (Wave 1, N6) -----------------------------------
  py::class_<jihad::design::BallisticOptions>(mdesign, "BallisticOptions")
      .def(py::init<>())
      .def_readwrite("dt_s", &jihad::design::BallisticOptions::dt_s)
      .def_readwrite("max_t_s", &jihad::design::BallisticOptions::max_t_s)
      .def_readwrite("launch_angle_deg",
                     &jihad::design::BallisticOptions::launch_angle_deg)
      .def_readwrite("cd_override",
                     &jihad::design::BallisticOptions::cd_override);

  py::class_<jihad::design::BallisticResult>(mdesign, "BallisticResult")
      .def(py::init<>())
      .def_readonly("apogee_m", &jihad::design::BallisticResult::apogee_m)
      .def_readonly("max_q_pa", &jihad::design::BallisticResult::max_q_pa)
      .def_readonly("max_g", &jihad::design::BallisticResult::max_g)
      .def_readonly("max_mach", &jihad::design::BallisticResult::max_mach)
      .def_readonly("flight_time_s",
                    &jihad::design::BallisticResult::flight_time_s)
      .def_readonly("burnout_alt_m",
                    &jihad::design::BallisticResult::burnout_alt_m)
      .def_readonly("burnout_speed_mps",
                    &jihad::design::BallisticResult::burnout_speed_mps)
      .def_readonly("impact_speed_mps",
                    &jihad::design::BallisticResult::impact_speed_mps);

  mdesign.def("estimate_ballistic_3dof",
              &jihad::design::estimate_ballistic_3dof, py::arg("spec"),
              py::arg("opt") = jihad::design::BallisticOptions{},
              "3-DoF point-mass ballistic estimator (classical RK4). "
              "Returns apogee, max-Q, max-g, max-Mach, flight time.");
  mdesign.def("atmo_density", &jihad::design::atmo_density,
              py::arg("altitude_m"));
  mdesign.def("speed_of_sound", &jihad::design::speed_of_sound,
              py::arg("altitude_m"));
  mdesign.def("estimate_cd_from_fineness",
              &jihad::design::estimate_cd_from_fineness,
              py::arg("fineness_ratio"));

  // J-F-G.1 (2026-06-05) — Trim L/D derivation from DesignSpec, the
  // wizard's Range badge consumer that replaces the pre-J-F-G
  // family-constant `LIFT_TO_DRAG_BY_FAMILY[family]` lookup. Closes
  // a partial Rule #37 violation (the L/D was hardcoded per-family
  // in `web/src/composers/familyDesignProfile.ts`, outside the
  // `tools/check_input_derived_physics.py` gate's scope).
  mdesign.def("derive_trim_ld", &jihad::design::derive_trim_ld, py::arg("spec"),
              py::arg("mach"), py::arg("altitude_m") = 0.0,
              "1-g trim L/D estimate (DesignSpec → lift-to-drag ratio "
              "at the requested Mach + altitude). Composes the canonical "
              "Barrowman / Polhamus / Allen-Perkins aero building blocks "
              "(nose + wing + fin + body Cd-from-fineness + Oswald drag "
              "polar). ±20% declared budget vs full 6-DoF (see "
              "APPROXIMATION_REGISTRY::trim_ld). Returns 0.0 on a "
              "degenerate spec (the TS consumer treats 0 as 'fall back "
              "to family-constant'). See trim_ld.hpp for the full "
              "algorithm + Tier-A references.");

  // -- Valid range (Wave 3, N4) -------------------------------------------
  py::class_<jihad::design::FieldRange>(mdesign, "FieldRange")
      .def(py::init<>())
      .def_readwrite("min", &jihad::design::FieldRange::min)
      .def_readwrite("max", &jihad::design::FieldRange::max)
      .def_readwrite("step", &jihad::design::FieldRange::step)
      .def_readwrite("binding_constraints",
                     &jihad::design::FieldRange::binding_constraints);

  mdesign.def("valid_range_for_field", &jihad::design::valid_range_for_field,
              py::arg("field_path"), py::arg("spec"),
              "Physics-derived slider bounds for the given field.");

  // -- Cross-stage coupling (Wave 4, N7) ----------------------------------
  py::enum_<jihad::design::Severity>(mdesign, "Severity")
      .value("Info", jihad::design::Severity::Info)
      .value("Warn", jihad::design::Severity::Warn)
      .value("Error", jihad::design::Severity::Error)
      .export_values();

  py::class_<jihad::design::CouplingViolation>(mdesign, "CouplingViolation")
      .def(py::init<>())
      .def_readonly("rule_id", &jihad::design::CouplingViolation::rule_id)
      .def_readonly("source_stage",
                    &jihad::design::CouplingViolation::source_stage)
      .def_readonly("affected_stage",
                    &jihad::design::CouplingViolation::affected_stage)
      .def_readonly("description",
                    &jihad::design::CouplingViolation::description)
      .def_readonly("severity", &jihad::design::CouplingViolation::severity)
      .def_readonly("actual", &jihad::design::CouplingViolation::actual)
      .def_readonly("required", &jihad::design::CouplingViolation::required);

  py::class_<jihad::design::MissionSummary>(mdesign, "MissionSummary")
      .def(py::init<>())
      .def_readwrite("launch_angle_deg",
                     &jihad::design::MissionSummary::launch_angle_deg)
      .def_readwrite("has_target", &jihad::design::MissionSummary::has_target)
      .def_readwrite("target_moving",
                     &jihad::design::MissionSummary::target_moving)
      .def_readwrite("target_range_m",
                     &jihad::design::MissionSummary::target_range_m);

  py::class_<jihad::design::GncSummary>(mdesign, "GncSummary")
      .def(py::init<>())
      .def_readwrite("has_guidance_terminal",
                     &jihad::design::GncSummary::has_guidance_terminal)
      .def_readwrite("uses_canards", &jihad::design::GncSummary::uses_canards)
      .def_readwrite("control_bandwidth_hz",
                     &jihad::design::GncSummary::control_bandwidth_hz)
      .def_readwrite("pn_gain", &jihad::design::GncSummary::pn_gain)
      // Sprint 2 — R13/R14/R15
      .def_readwrite("allocation_backend",
                     &jihad::design::GncSummary::allocation_backend)
      .def_readwrite("passive_guidance_backend",
                     &jihad::design::GncSummary::passive_guidance_backend)
      .def_readwrite("n_demanded_g", &jihad::design::GncSummary::n_demanded_g)
      .def_readwrite("n_achievable_g",
                     &jihad::design::GncSummary::n_achievable_g)
      // Sprint 3 — R16/R17 (actuator_vs_hinge_moment)
      .def_readwrite("hinge_moment_per_fin_Nm",
                     &jihad::design::GncSummary::hinge_moment_per_fin_Nm)
      .def_readwrite("actuator_torque_max_Nm",
                     &jihad::design::GncSummary::actuator_torque_max_Nm)
      .def_readwrite("actuator_rate_max_dps",
                     &jihad::design::GncSummary::actuator_rate_max_dps)
      .def_readwrite("actuator_delta_max_deg",
                     &jihad::design::GncSummary::actuator_delta_max_deg)
      .def_readwrite("actuator_torque_safety_factor",
                     &jihad::design::GncSummary::actuator_torque_safety_factor);

  mdesign.def("check_couplings", &jihad::design::check_couplings,
              py::arg("vehicle"), py::arg("mission"), py::arg("gnc"),
              "Check cross-stage coupling violations.");

  // -- J-R7.5.1 — Stevens.G3: H∞ mixed-sensitivity weights ----------------
  py::enum_<jihad::design::WeightShape>(mdesign, "WeightShape")
      .value("LowPass", jihad::design::WeightShape::LowPass)
      .value("HighPass", jihad::design::WeightShape::HighPass)
      .export_values();

  py::class_<jihad::design::StateSpaceLti>(mdesign, "StateSpaceLti")
      .def(py::init<>())
      .def_property(
          "A",
          [](const jihad::design::StateSpaceLti &s) -> Eigen::MatrixXd {
            return s.A;
          },
          [](jihad::design::StateSpaceLti &s,
             const Eigen::Ref<const Eigen::MatrixXd> &v) { s.A = v; })
      .def_property(
          "B",
          [](const jihad::design::StateSpaceLti &s) -> Eigen::MatrixXd {
            return s.B;
          },
          [](jihad::design::StateSpaceLti &s,
             const Eigen::Ref<const Eigen::MatrixXd> &v) { s.B = v; })
      .def_property(
          "C",
          [](const jihad::design::StateSpaceLti &s) -> Eigen::MatrixXd {
            return s.C;
          },
          [](jihad::design::StateSpaceLti &s,
             const Eigen::Ref<const Eigen::MatrixXd> &v) { s.C = v; })
      .def_property(
          "D",
          [](const jihad::design::StateSpaceLti &s) -> Eigen::MatrixXd {
            return s.D;
          },
          [](jihad::design::StateSpaceLti &s,
             const Eigen::Ref<const Eigen::MatrixXd> &v) { s.D = v; });

  py::class_<jihad::design::HinfNormResult>(mdesign, "HinfNormResult")
      .def(py::init<>())
      .def_readonly("peak", &jihad::design::HinfNormResult::peak)
      .def_readonly("peak_omega", &jihad::design::HinfNormResult::peak_omega);

  mdesign.def("make_first_order_weight",
              &jihad::design::make_first_order_weight, py::arg("K_dc"),
              py::arg("K_inf"), py::arg("omega_c"), py::arg("type"),
              "Build a 1x1 first-order weight in state-space form "
              "(Skogestad-Postlethwaite ch. 9).");

  mdesign.def(
      "h_inf_norm_ss",
      [](const jihad::design::StateSpaceLti &sys, double omega_min,
         double omega_max, int n_points) -> py::tuple {
        auto grid = jihad::design::logspace(omega_min, omega_max, n_points);
        auto r = jihad::design::h_inf_norm(sys, grid);
        return py::make_tuple(r.peak, r.peak_omega);
      },
      py::arg("sys"), py::arg("omega_min"), py::arg("omega_max"),
      py::arg("n_points"), "Peak σ̄(H(jω)) — returns (peak, peak_omega).");

  mdesign.def("logspace", &jihad::design::logspace, py::arg("omega_min"),
              py::arg("omega_max"), py::arg("n"),
              "Logarithmic frequency grid (rad/s).");

  // -- J-R7.5.1 — Stevens.G2: Doyle-Stein LTR ----------------------------
  py::class_<jihad::design::LtrSpec>(mdesign, "LtrSpec")
      .def(py::init<>())
      .def_property(
          "A",
          [](const jihad::design::LtrSpec &s) -> Eigen::MatrixXd {
            return s.A;
          },
          [](jihad::design::LtrSpec &s,
             const Eigen::Ref<const Eigen::MatrixXd> &v) { s.A = v; })
      .def_property(
          "B",
          [](const jihad::design::LtrSpec &s) -> Eigen::MatrixXd {
            return s.B;
          },
          [](jihad::design::LtrSpec &s,
             const Eigen::Ref<const Eigen::MatrixXd> &v) { s.B = v; })
      .def_property(
          "C",
          [](const jihad::design::LtrSpec &s) -> Eigen::MatrixXd {
            return s.C;
          },
          [](jihad::design::LtrSpec &s,
             const Eigen::Ref<const Eigen::MatrixXd> &v) { s.C = v; })
      .def_property(
          "Q_lqr",
          [](const jihad::design::LtrSpec &s) -> Eigen::MatrixXd {
            return s.Q_lqr;
          },
          [](jihad::design::LtrSpec &s,
             const Eigen::Ref<const Eigen::MatrixXd> &v) { s.Q_lqr = v; })
      .def_property(
          "R_lqr",
          [](const jihad::design::LtrSpec &s) -> Eigen::MatrixXd {
            return s.R_lqr;
          },
          [](jihad::design::LtrSpec &s,
             const Eigen::Ref<const Eigen::MatrixXd> &v) { s.R_lqr = v; })
      .def_property(
          "Q_w",
          [](const jihad::design::LtrSpec &s) -> Eigen::MatrixXd {
            return s.Q_w;
          },
          [](jihad::design::LtrSpec &s,
             const Eigen::Ref<const Eigen::MatrixXd> &v) { s.Q_w = v; })
      .def_property(
          "R_v",
          [](const jihad::design::LtrSpec &s) -> Eigen::MatrixXd {
            return s.R_v;
          },
          [](jihad::design::LtrSpec &s,
             const Eigen::Ref<const Eigen::MatrixXd> &v) { s.R_v = v; })
      .def_readwrite("rho", &jihad::design::LtrSpec::rho);

  py::class_<jihad::design::LtrResult>(mdesign, "LtrResult")
      .def(py::init<>())
      .def_property_readonly(
          "K",
          [](const jihad::design::LtrResult &r) -> Eigen::MatrixXd {
            return r.K;
          })
      .def_property_readonly(
          "L",
          [](const jihad::design::LtrResult &r) -> Eigen::MatrixXd {
            return r.L;
          })
      .def_property_readonly(
          "P",
          [](const jihad::design::LtrResult &r) -> Eigen::MatrixXd {
            return r.P;
          })
      .def_property_readonly(
          "M",
          [](const jihad::design::LtrResult &r) -> Eigen::MatrixXd {
            return r.M;
          })
      .def_property_readonly(
          "Q_w_aug",
          [](const jihad::design::LtrResult &r) -> Eigen::MatrixXd {
            return r.Q_w_aug;
          })
      .def_readonly("control_dare_iters",
                    &jihad::design::LtrResult::control_dare_iters)
      .def_readonly("filter_dare_iters",
                    &jihad::design::LtrResult::filter_dare_iters)
      .def_readonly("control_residual",
                    &jihad::design::LtrResult::control_residual)
      .def_readonly("filter_residual",
                    &jihad::design::LtrResult::filter_residual);

  mdesign.def("design_lqg_ltr", &jihad::design::design_lqg_ltr, py::arg("spec"),
              "Doyle-Stein Loop Transfer Recovery (Stevens §6.5). "
              "Returns LQR gain K, Kalman gain L, and Riccati solutions.");

  // -- J-R7.5.1 — Stevens.G4: Eigenstructure assignment --------------------
  // EigenstructureSpec/Result use complex Eigen types internally;
  // the binding wraps the full call in a lambda returning a dict.

  mdesign.def(
      "assign_eigenstructure_output_feedback",
      [](const Eigen::Ref<const Eigen::MatrixXd> &A_in,
         const Eigen::Ref<const Eigen::MatrixXd> &B_in,
         const Eigen::Ref<const Eigen::MatrixXd> &C_in,
         const Eigen::Ref<const Eigen::VectorXd> &eig_real,
         const Eigen::Ref<const Eigen::VectorXd> &eig_imag,
         const Eigen::Ref<const Eigen::MatrixXd> &vecs_real_in,
         const Eigen::Ref<const Eigen::MatrixXd> &vecs_imag_in, double imag_tol,
         double proj_thresh) -> py::dict {
        Eigen::MatrixXd A = A_in;
        Eigen::MatrixXd B = B_in;
        Eigen::MatrixXd C = C_in;
        Eigen::MatrixXd vecs_real = vecs_real_in;
        Eigen::MatrixXd vecs_imag = vecs_imag_in;
        const int n = static_cast<int>(A.rows());
        if (eig_real.size() != n || eig_imag.size() != n) {
          throw std::runtime_error(
              "assign_eigenstructure: desired_eigenvalues_real "
              "and _imag must each have exactly n entries");
        }
        jihad::design::EigenstructureSpec spec;
        spec.imag_tolerance = imag_tol;
        spec.projection_warning_threshold = proj_thresh;
        spec.desired_eigenvalues.reserve(n);
        for (int i = 0; i < n; ++i) {
          spec.desired_eigenvalues.emplace_back(eig_real(i), eig_imag(i));
        }
        spec.desired_eigenvectors.reserve(n);
        for (int i = 0; i < n; ++i) {
          Eigen::VectorXcd v(n);
          for (int j = 0; j < n; ++j) {
            v(j) = std::complex<double>(vecs_real(i, j), vecs_imag(i, j));
          }
          spec.desired_eigenvectors.push_back(v);
        }
        auto r =
            jihad::design::assign_eigenstructure_output_feedback(A, B, C, spec);
        Eigen::MatrixXd K_out = r.K;
        std::vector<double> eig_real_out;
        std::vector<double> eig_imag_out;
        eig_real_out.reserve(r.achieved_eigenvalues.size());
        eig_imag_out.reserve(r.achieved_eigenvalues.size());
        for (const auto &e : r.achieved_eigenvalues) {
          eig_real_out.push_back(e.real());
          eig_imag_out.push_back(e.imag());
        }
        std::vector<double> proj_quality = r.projection_quality;
        bool feasible = r.feasible;

        py::dict out;
        out["K"] = K_out;
        out["achieved_eigenvalues_real"] = eig_real_out;
        out["achieved_eigenvalues_imag"] = eig_imag_out;
        out["projection_quality"] = proj_quality;
        out["feasible"] = feasible;
        return out;
      },
      py::arg("A"), py::arg("B"), py::arg("C"),
      py::arg("desired_eigenvalues_real"), py::arg("desired_eigenvalues_imag"),
      py::arg("vecs_real"), py::arg("vecs_imag"),
      py::arg("imag_tolerance") = 1e-6,
      py::arg("projection_warning_threshold") = 0.95,
      "Stevens §5.2 output-feedback eigenstructure assignment.");

  // -- J-R7.5.2 — Stevens.G6: Word-length analyser ------------------------
  py::class_<jihad::design::WordLengthVerdict>(mdesign, "WordLengthVerdict")
      .def(py::init<>())
      .def_readonly("n_bits", &jihad::design::WordLengthVerdict::n_bits)
      .def_readonly("range", &jihad::design::WordLengthVerdict::range)
      .def_readonly("lsb", &jihad::design::WordLengthVerdict::lsb)
      .def_readonly("peak_error_abs",
                    &jihad::design::WordLengthVerdict::peak_error_abs)
      .def_readonly("rms_error", &jihad::design::WordLengthVerdict::rms_error)
      .def_readonly("saturation_count",
                    &jihad::design::WordLengthVerdict::saturation_count)
      .def_readonly("sample_count",
                    &jihad::design::WordLengthVerdict::sample_count);

  mdesign.def("quantize_to_bits", &jihad::design::quantize_to_bits,
              py::arg("x"), py::arg("n_bits"), py::arg("range"),
              "Banker's-rounding quantisation of a single scalar to "
              "n_bits signed fixed-point in [-range, +range].");
  mdesign.def(
      "quantize_vector",
      [](const Eigen::Ref<const Eigen::VectorXd> &v, int n_bits,
         double range) -> Eigen::VectorXd {
        return jihad::design::quantize_vector(Eigen::VectorXd(v), n_bits,
                                              range);
      },
      py::arg("v"), py::arg("n_bits"), py::arg("range"),
      "Vector quantisation — banker's rounding, saturating.");
  mdesign.def(
      "analyze_quantization",
      [](const Eigen::Ref<const Eigen::VectorXd> &reference,
         const Eigen::Ref<const Eigen::VectorXd> &quantized, int n_bits,
         double range) -> jihad::design::WordLengthVerdict {
        return jihad::design::analyze_quantization(Eigen::VectorXd(reference),
                                                   Eigen::VectorXd(quantized),
                                                   n_bits, range);
      },
      py::arg("reference"), py::arg("quantized"), py::arg("n_bits"),
      py::arg("range"),
      "Compare a reference signal to a quantised one and "
      "report peak/RMS error + saturation count.");
  mdesign.def(
      "analyze_self_quantization",
      [](const Eigen::Ref<const Eigen::VectorXd> &reference, int n_bits,
         double range) -> jihad::design::WordLengthVerdict {
        return jihad::design::analyze_self_quantization(
            Eigen::VectorXd(reference), n_bits, range);
      },
      py::arg("reference"), py::arg("n_bits"), py::arg("range"),
      "Quantise `reference` to n_bits and compare to itself "
      "(convenience for testing the quantiser in isolation).");
  mdesign.def(
      "recommend_word_length",
      [](const Eigen::Ref<const Eigen::VectorXd> &reference, double range,
         double tolerance, int max_bits) -> int {
        return jihad::design::recommend_word_length(Eigen::VectorXd(reference),
                                                    range, tolerance, max_bits);
      },
      py::arg("reference"), py::arg("range"), py::arg("tolerance"),
      py::arg("max_bits") = 32,
      "Smallest n_bits in [2, max_bits] whose self-quantisation "
      "peak error ≤ tolerance, or -1 if none.");

  // -- J-R7.5.2 — Stevens.G10: Balanced truncation -------------------------
  py::class_<jihad::design::BalancedTruncationOptions>(
      mdesign, "BalancedTruncationOptions")
      .def(py::init<>())
      .def_readwrite("stability_tol",
                     &jihad::design::BalancedTruncationOptions::stability_tol)
      .def_readwrite("min_hankel_sv",
                     &jihad::design::BalancedTruncationOptions::min_hankel_sv);

  py::class_<jihad::design::ModelReductionResult>(mdesign,
                                                  "ModelReductionResult")
      .def(py::init<>())
      .def_property_readonly(
          "A_r",
          [](const jihad::design::ModelReductionResult &r) -> Eigen::MatrixXd {
            return r.A_r;
          })
      .def_property_readonly(
          "B_r",
          [](const jihad::design::ModelReductionResult &r) -> Eigen::MatrixXd {
            return r.B_r;
          })
      .def_property_readonly(
          "C_r",
          [](const jihad::design::ModelReductionResult &r) -> Eigen::MatrixXd {
            return r.C_r;
          })
      .def_readonly(
          "hankel_singular_values",
          &jihad::design::ModelReductionResult::hankel_singular_values)
      .def_readonly(
          "approximation_error_h_inf",
          &jihad::design::ModelReductionResult::approximation_error_h_inf)
      .def_readonly("reduced_order",
                    &jihad::design::ModelReductionResult::reduced_order);

  mdesign.def(
      "balanced_truncate",
      [](const Eigen::Ref<const Eigen::MatrixXd> &A,
         const Eigen::Ref<const Eigen::MatrixXd> &B,
         const Eigen::Ref<const Eigen::MatrixXd> &C, int target_order,
         const jihad::design::BalancedTruncationOptions &opts)
          -> jihad::design::ModelReductionResult {
        return jihad::design::balanced_truncate(
            Eigen::MatrixXd(A), Eigen::MatrixXd(B), Eigen::MatrixXd(C),
            target_order, opts);
      },
      py::arg("A"), py::arg("B"), py::arg("C"), py::arg("target_order"),
      py::arg("options") = jihad::design::BalancedTruncationOptions{},
      "Moore (1981) balanced truncation. Returns reduced "
      "state-space (A_r, B_r, C_r) + Hankel singular values + "
      "Glover (1984) a-priori H∞ error bound.");

  // -- J-R7.5.2 — Stevens.G9: ARX identifier -------------------------------
  py::class_<jihad::design::ArxSpec>(mdesign, "ArxSpec")
      .def(py::init<>())
      .def_readwrite("n_a", &jihad::design::ArxSpec::n_a)
      .def_readwrite("n_b", &jihad::design::ArxSpec::n_b)
      .def_readwrite("delay", &jihad::design::ArxSpec::delay);

  py::class_<jihad::design::ArxResult>(mdesign, "ArxResult")
      .def(py::init<>())
      .def_property_readonly(
          "a",
          [](const jihad::design::ArxResult &r) -> Eigen::VectorXd {
            return r.a;
          })
      .def_property_readonly(
          "b",
          [](const jihad::design::ArxResult &r) -> Eigen::VectorXd {
            return r.b;
          })
      .def_readonly("residual_variance",
                    &jihad::design::ArxResult::residual_variance)
      .def_readonly("r_squared", &jihad::design::ArxResult::r_squared)
      .def_readonly("condition", &jihad::design::ArxResult::condition)
      .def_readonly("samples_used", &jihad::design::ArxResult::samples_used)
      .def_property_readonly(
          "covariance",
          [](const jihad::design::ArxResult &r) -> Eigen::MatrixXd {
            return r.covariance;
          });

  mdesign.def(
      "fit_arx",
      [](const Eigen::Ref<const Eigen::VectorXd> &u,
         const Eigen::Ref<const Eigen::VectorXd> &y,
         const jihad::design::ArxSpec &spec) -> jihad::design::ArxResult {
        return jihad::design::fit_arx(Eigen::VectorXd(u), Eigen::VectorXd(y),
                                      spec);
      },
      py::arg("u"), py::arg("y"), py::arg("spec"),
      "ARX(n_a, n_b, d) least-squares fit (Ljung §4.2). "
      "Returns (a, b, σ²_ε, R², cond, covariance).");
  mdesign.def(
      "predict_arx",
      [](const Eigen::Ref<const Eigen::VectorXd> &u,
         const Eigen::Ref<const Eigen::VectorXd> &y,
         const jihad::design::ArxResult &model,
         const jihad::design::ArxSpec &spec) -> Eigen::VectorXd {
        return jihad::design::predict_arx(Eigen::VectorXd(u),
                                          Eigen::VectorXd(y), model, spec);
      },
      py::arg("u"), py::arg("y"), py::arg("model"), py::arg("spec"),
      "One-step-ahead ARX prediction (testing convenience).");

  // -- J-R7.10.4 — Stability margin analyzer (GM / PM / Bode / Nyquist) ---
  //
  // Backs Rule #17 (Acceptance-Metric Completeness). Surfaces the
  // R3.10 SISO stability analyzer through the Design Reviewer Studio
  // Stability Margins tab via /api/design/stability/assess.
  //
  // @req SR-DSN-STAB-001 SR-DSN-STAB-002 SR-DSN-STAB-003 SR-DSN-STAB-UI-001
  py::class_<jihad::design::BodeResponse>(mdesign, "BodeResponse")
      .def(py::init<>())
      .def_property_readonly(
          "omega",
          [](const jihad::design::BodeResponse &r) -> Eigen::VectorXd {
            return r.omega;
          })
      .def_property_readonly(
          "magnitude_db",
          [](const jihad::design::BodeResponse &r) -> Eigen::VectorXd {
            return r.magnitude_db;
          })
      .def_property_readonly(
          "phase_rad",
          [](const jihad::design::BodeResponse &r) -> Eigen::VectorXd {
            return r.phase_rad;
          });

  py::class_<jihad::design::PhaseMarginResult>(mdesign, "PhaseMarginResult")
      .def(py::init<>())
      .def_readonly("phase_margin_deg",
                    &jihad::design::PhaseMarginResult::phase_margin_deg)
      .def_readonly("omega_crossover_rad_s",
                    &jihad::design::PhaseMarginResult::omega_crossover_rad_s)
      .def_readonly("found", &jihad::design::PhaseMarginResult::found);

  py::class_<jihad::design::GainMarginResult>(mdesign, "GainMarginResult")
      .def(py::init<>())
      .def_readonly("gain_margin_db",
                    &jihad::design::GainMarginResult::gain_margin_db)
      .def_readonly("omega_crossover_rad_s",
                    &jihad::design::GainMarginResult::omega_crossover_rad_s)
      .def_readonly("found", &jihad::design::GainMarginResult::found);

  py::class_<jihad::design::StabilityVerdict>(mdesign, "StabilityVerdict")
      .def(py::init<>())
      .def_readonly("pm", &jihad::design::StabilityVerdict::pm)
      .def_readonly("gm", &jihad::design::StabilityVerdict::gm)
      .def_readonly("meets_spec", &jihad::design::StabilityVerdict::meets_spec)
      .def_readonly("required_pm_deg",
                    &jihad::design::StabilityVerdict::required_pm_deg)
      .def_readonly("required_gm_db",
                    &jihad::design::StabilityVerdict::required_gm_db);

  mdesign.def(
      "bode_response",
      [](const Eigen::Ref<const Eigen::MatrixXd> &A,
         const Eigen::Ref<const Eigen::MatrixXd> &B,
         const Eigen::Ref<const Eigen::MatrixXd> &C,
         const Eigen::Ref<const Eigen::MatrixXd> &D,
         const Eigen::Ref<const Eigen::VectorXd> &omega_grid)
          -> jihad::design::BodeResponse {
        return jihad::design::bode_response(
            Eigen::MatrixXd(A), Eigen::MatrixXd(B), Eigen::MatrixXd(C),
            Eigen::MatrixXd(D), Eigen::VectorXd(omega_grid));
      },
      py::arg("A"), py::arg("B"), py::arg("C"), py::arg("D"),
      py::arg("omega_grid"),
      "SISO Bode response: magnitude (dB) + unwrapped phase (rad) "
      "evaluated on the supplied logarithmic frequency grid.");

  mdesign.def(
      "phase_margin",
      [](const Eigen::Ref<const Eigen::MatrixXd> &A,
         const Eigen::Ref<const Eigen::MatrixXd> &B,
         const Eigen::Ref<const Eigen::MatrixXd> &C,
         const Eigen::Ref<const Eigen::MatrixXd> &D,
         const Eigen::Ref<const Eigen::VectorXd> &omega_grid)
          -> jihad::design::PhaseMarginResult {
        return jihad::design::phase_margin(
            Eigen::MatrixXd(A), Eigen::MatrixXd(B), Eigen::MatrixXd(C),
            Eigen::MatrixXd(D), Eigen::VectorXd(omega_grid));
      },
      py::arg("A"), py::arg("B"), py::arg("C"), py::arg("D"),
      py::arg("omega_grid"),
      "SISO phase margin: PM = 180° + arg(L(jω_c)) where ω_c is the "
      "gain crossover. `found=false` when no 0-dB crossing exists.");

  mdesign.def(
      "gain_margin",
      [](const Eigen::Ref<const Eigen::MatrixXd> &A,
         const Eigen::Ref<const Eigen::MatrixXd> &B,
         const Eigen::Ref<const Eigen::MatrixXd> &C,
         const Eigen::Ref<const Eigen::MatrixXd> &D,
         const Eigen::Ref<const Eigen::VectorXd> &omega_grid)
          -> jihad::design::GainMarginResult {
        return jihad::design::gain_margin(
            Eigen::MatrixXd(A), Eigen::MatrixXd(B), Eigen::MatrixXd(C),
            Eigen::MatrixXd(D), Eigen::VectorXd(omega_grid));
      },
      py::arg("A"), py::arg("B"), py::arg("C"), py::arg("D"),
      py::arg("omega_grid"),
      "SISO gain margin: GM_dB = -20·log10|L(jω_p)| where ω_p is the "
      "phase crossover (arg=-180°). `found=false` ⇒ GM = +∞.");

  mdesign.def(
      "nyquist_response",
      [](const Eigen::Ref<const Eigen::MatrixXd> &A,
         const Eigen::Ref<const Eigen::MatrixXd> &B,
         const Eigen::Ref<const Eigen::MatrixXd> &C,
         const Eigen::Ref<const Eigen::MatrixXd> &D,
         const Eigen::Ref<const Eigen::VectorXd> &omega_grid) -> py::dict {
        auto r = jihad::design::nyquist_response(
            Eigen::MatrixXd(A), Eigen::MatrixXd(B), Eigen::MatrixXd(C),
            Eigen::MatrixXd(D), Eigen::VectorXd(omega_grid));
        Eigen::VectorXd re(static_cast<Eigen::Index>(r.values.size()));
        Eigen::VectorXd im(static_cast<Eigen::Index>(r.values.size()));
        for (std::size_t i = 0; i < r.values.size(); ++i) {
          re(static_cast<Eigen::Index>(i)) = r.values[i].real();
          im(static_cast<Eigen::Index>(i)) = r.values[i].imag();
        }
        py::dict out;
        out["omega"] = Eigen::VectorXd(r.omega);
        out["real"] = re;
        out["imag"] = im;
        return out;
      },
      py::arg("A"), py::arg("B"), py::arg("C"), py::arg("D"),
      py::arg("omega_grid"),
      "SISO Nyquist trace — returns dict {omega, real, imag} for "
      "the complex L(jω) values along the grid.");

  mdesign.def(
      "assess_stability",
      [](const Eigen::Ref<const Eigen::MatrixXd> &A,
         const Eigen::Ref<const Eigen::MatrixXd> &B,
         const Eigen::Ref<const Eigen::MatrixXd> &C,
         const Eigen::Ref<const Eigen::MatrixXd> &D,
         const Eigen::Ref<const Eigen::VectorXd> &omega_grid,
         double required_pm_deg,
         double required_gm_db) -> jihad::design::StabilityVerdict {
        return jihad::design::assess_stability(
            Eigen::MatrixXd(A), Eigen::MatrixXd(B), Eigen::MatrixXd(C),
            Eigen::MatrixXd(D), Eigen::VectorXd(omega_grid), required_pm_deg,
            required_gm_db);
      },
      py::arg("A"), py::arg("B"), py::arg("C"), py::arg("D"),
      py::arg("omega_grid"), py::arg("required_pm_deg") = 30.0,
      py::arg("required_gm_db") = 6.0,
      "Project robustness verdict using the common Jackson §VII minima: "
      "meets_spec iff PM ≥ "
      "required_pm_deg (default 30°) AND (no phase crossover OR "
      "GM ≥ required_gm_db (default 6 dB)).");

  // ---- Rule #17 project acceptance metrics (8 required fields) ----------
  py::class_<jihad::design::AcceptanceAirframe>(mdesign, "AcceptanceAirframe")
      .def(py::init<>())
      .def_readwrite("z_alpha", &jihad::design::AcceptanceAirframe::z_alpha)
      .def_readwrite("m_alpha", &jihad::design::AcceptanceAirframe::m_alpha)
      .def_readwrite("m_q", &jihad::design::AcceptanceAirframe::m_q)
      .def_readwrite("z_delta", &jihad::design::AcceptanceAirframe::z_delta)
      .def_readwrite("m_delta", &jihad::design::AcceptanceAirframe::m_delta)
      .def_readwrite("velocity_mps",
                     &jihad::design::AcceptanceAirframe::velocity_mps);

  py::class_<jihad::design::ThreeLoopGains>(mdesign, "ThreeLoopGains")
      .def(py::init<>())
      .def_readwrite("ka", &jihad::design::ThreeLoopGains::ka)
      .def_readwrite("ki", &jihad::design::ThreeLoopGains::ki)
      .def_readwrite("kr", &jihad::design::ThreeLoopGains::kr)
      .def_readwrite("actuator_tau_s",
                     &jihad::design::ThreeLoopGains::actuator_tau_s);

  py::class_<jihad::design::AcceptanceMetrics>(mdesign, "AcceptanceMetrics")
      .def_readonly("rise_time_s",
                    &jihad::design::AcceptanceMetrics::rise_time_s)
      .def_readonly("settling_time_s",
                    &jihad::design::AcceptanceMetrics::settling_time_s)
      .def_readonly("overshoot_pct",
                    &jihad::design::AcceptanceMetrics::overshoot_pct)
      .def_readonly("steady_state_error_pct",
                    &jihad::design::AcceptanceMetrics::steady_state_error_pct)
      .def_readonly("cross_coupling_pct",
                    &jihad::design::AcceptanceMetrics::cross_coupling_pct)
      .def_readonly("gain_margin_db",
                    &jihad::design::AcceptanceMetrics::gain_margin_db)
      .def_readonly("phase_margin_deg",
                    &jihad::design::AcceptanceMetrics::phase_margin_deg)
      .def_readonly(
          "command_to_motion_lag_ms",
          &jihad::design::AcceptanceMetrics::command_to_motion_lag_ms);

  mdesign.def(
      "compute_three_loop_acceptance",
      [](const jihad::design::AcceptanceAirframe &af,
         const jihad::design::ThreeLoopGains &g, double command_g, double dt_s,
         double duration_s) -> jihad::design::AcceptanceMetrics {
        return jihad::design::compute_three_loop_acceptance(af, g, command_g,
                                                            dt_s, duration_s);
      },
      py::arg("airframe"), py::arg("gains"), py::arg("command_g") = 10.0,
      py::arg("dt_s") = 0.0005, py::arg("duration_s") = 4.0,
      "Rule #17 — 8 project acceptance metrics for a three-loop autopilot "
      "on the repository's synthetic linear short-period airframe (step "
      "response + Bode GM/PM). This is not Jackson's published Mach-3 Eq. 19 "
      "benchmark. Throws on non-finite/zero params.");

  // ---- Rule #17 generic black-box harness (inner-loop controllers) ------
  py::enum_<jihad::design::AcceptanceCommandKind>(mdesign,
                                                  "AcceptanceCommandKind")
      .value("NormalAccel", jihad::design::AcceptanceCommandKind::NormalAccel)
      .value("Attitude", jihad::design::AcceptanceCommandKind::Attitude)
      .value("AngularAccel",
             jihad::design::AcceptanceCommandKind::AngularAccel);

  py::class_<jihad::design::AcceptancePitchPlant>(mdesign,
                                                  "AcceptancePitchPlant")
      .def(py::init<>())
      .def_readwrite("inertia_kgm2",
                     &jihad::design::AcceptancePitchPlant::inertia_kgm2)
      .def_readwrite("pitch_damping",
                     &jihad::design::AcceptancePitchPlant::pitch_damping);

  py::class_<jihad::design::StepResponseMetrics>(mdesign,
                                                 "StepResponseMetrics")
      .def_readonly("rise_time_s",
                    &jihad::design::StepResponseMetrics::rise_time_s)
      .def_readonly("settling_time_s",
                    &jihad::design::StepResponseMetrics::settling_time_s)
      .def_readonly("overshoot_pct",
                    &jihad::design::StepResponseMetrics::overshoot_pct)
      .def_readonly("steady_state_error_pct",
                    &jihad::design::StepResponseMetrics::steady_state_error_pct)
      .def_readonly("cross_coupling_pct",
                    &jihad::design::StepResponseMetrics::cross_coupling_pct)
      .def_readonly(
          "command_to_motion_lag_ms",
          &jihad::design::StepResponseMetrics::command_to_motion_lag_ms);

  mdesign.def(
      "compute_generic_step_response",
      [](std::shared_ptr<jihad::gnc::AutopilotBackend> controller,
         jihad::design::AcceptanceCommandKind kind,
         const jihad::design::AcceptancePitchPlant &plant, double command_value,
         double dt_s,
         double duration_s) -> jihad::design::StepResponseMetrics {
        if (!controller) {
          throw std::invalid_argument(
              "compute_generic_step_response: controller is null");
        }
        py::gil_scoped_release release;
        return jihad::design::compute_generic_step_response(
            *controller, kind, plant, command_value, dt_s, duration_s);
      },
      py::arg("controller"), py::arg("kind"),
      py::arg("plant") = jihad::design::AcceptancePitchPlant{},
      py::arg("command_value") = 0.1, py::arg("dt_s") = 0.0005,
      py::arg("duration_s") = 4.0,
      "Rule #17 — six canonical time-domain metrics for an inner-loop "
      "controller. Use when GM/PM come from the run vehicle trajectory.");

  mdesign.def(
      "compute_generic_acceptance",
      [](std::shared_ptr<jihad::gnc::AutopilotBackend> controller,
         jihad::design::AcceptanceCommandKind kind,
         const jihad::design::AcceptancePitchPlant &plant, double command_value,
         double dt_s, double duration_s) -> jihad::design::AcceptanceMetrics {
        if (!controller) {
          throw std::invalid_argument(
              "compute_generic_acceptance: controller is null");
        }
        py::gil_scoped_release release;
        return jihad::design::compute_generic_acceptance(
            *controller, kind, plant, command_value, dt_s, duration_s);
      },
      py::arg("controller"), py::arg("kind"),
      py::arg("plant") = jihad::design::AcceptancePitchPlant{},
      py::arg("command_value") = 0.1, py::arg("dt_s") = 0.0005,
      py::arg("duration_s") = 4.0,
      "Rule #17 — 8 canonical metrics for an inner-loop controller "
      "(attitude/rate or angular-accel) by running the REAL controller in a "
      "closed loop on the canonical pitch plant (step response + "
      "consistent-injection GM/PM). NormalAccel kind is rejected — use "
      "compute_three_loop_acceptance for the accel autopilot.");

  // ---- Zarchan Ch.5 covariance analysis of the homing loop -------------
  py::class_<jihad::design::HomingLoopParams>(mdesign, "HomingLoopParams")
      .def(py::init<>())
      .def_readwrite("nav_ratio", &jihad::design::HomingLoopParams::nav_ratio)
      .def_readwrite("tau_s", &jihad::design::HomingLoopParams::tau_s)
      .def_readwrite("closing_velocity",
                     &jihad::design::HomingLoopParams::closing_velocity)
      .def_readwrite("flight_time_s",
                     &jihad::design::HomingLoopParams::flight_time_s)
      .def_readwrite("target_accel",
                     &jihad::design::HomingLoopParams::target_accel)
      .def_readwrite("g0", &jihad::design::HomingLoopParams::g0)
      .def_readwrite("dt_s", &jihad::design::HomingLoopParams::dt_s)
      .def_readwrite("tgo_floor_s",
                     &jihad::design::HomingLoopParams::tgo_floor_s)
      .def_readwrite("peak_eval_tgo_floor_s",
                     &jihad::design::HomingLoopParams::peak_eval_tgo_floor_s);

  py::class_<jihad::design::CovarianceHomingResult>(mdesign,
                                                    "CovarianceHomingResult")
      .def_readonly("sigma_miss",
                    &jihad::design::CovarianceHomingResult::sigma_miss)
      .def_readonly("time_s", &jihad::design::CovarianceHomingResult::time_s)
      .def_readonly("sigma_y", &jihad::design::CovarianceHomingResult::sigma_y)
      .def_readonly("sigma_nl",
                    &jihad::design::CovarianceHomingResult::sigma_nl)
      .def_readonly("peak_sigma_nl",
                    &jihad::design::CovarianceHomingResult::peak_sigma_nl)
      .def_readonly("peak_sigma_nl_g",
                    &jihad::design::CovarianceHomingResult::peak_sigma_nl_g);

  mdesign.def(
      "analyze_covariance_homing",
      [](const jihad::design::HomingLoopParams &p)
          -> jihad::design::CovarianceHomingResult {
        return jihad::design::analyze_covariance_homing(p);
      },
      py::arg("params"),
      "Zarchan Ch.5 — propagate the single-lag homing-loop covariance "
      "(Ẋ=FX+(FX)ᵀ+Q, RK4) and return σ_miss + σ_nL(t). Throws on "
      "non-finite/non-positive params.");

  mdesign.def(
      "prob_acceleration_saturation",
      &jihad::design::prob_acceleration_saturation, py::arg("sigma_nl"),
      py::arg("n_available"),
      "Zarchan Ch.5 — P(|n_L| > n_available) = erfc((n/σ)/√2) under the "
      "Gaussian assumption (≈0.317 at the 1-σ capability). Same units for "
      "both args.");

  // ---- Fifth-order binomial homing-loop design analysis ----------------
  // The multi-lag miss theory the single-lag adjoint cannot model: step/ramp/
  // parabolic design curves + optimal evasive miss; and the forward
  // engagement with acceleration saturation, radome + turning-rate parasitics,
  // and practical evasive maneuvers. design_only.
  py::class_<jihad::design::BinomialAdjointConfig>(mdesign,
                                                   "BinomialAdjointConfig")
      .def(py::init<>())
      .def_readwrite("nav_ratio",
                     &jihad::design::BinomialAdjointConfig::nav_ratio)
      .def_readwrite("tau_s", &jihad::design::BinomialAdjointConfig::tau_s)
      .def_readwrite(
          "closing_velocity_m_s",
          &jihad::design::BinomialAdjointConfig::closing_velocity_m_s)
      .def_readwrite("maneuver_g",
                     &jihad::design::BinomialAdjointConfig::maneuver_g)
      .def_readwrite("maneuver_jerk_g_s",
                     &jihad::design::BinomialAdjointConfig::maneuver_jerk_g_s)
      .def_readwrite("maneuver_yank_g_s2",
                     &jihad::design::BinomialAdjointConfig::maneuver_yank_g_s2)
      .def_readwrite("g0_m_s2", &jihad::design::BinomialAdjointConfig::g0_m_s2)
      .def_readwrite("final_time_s",
                     &jihad::design::BinomialAdjointConfig::final_time_s)
      .def_readwrite("step_s", &jihad::design::BinomialAdjointConfig::step_s)
      .def_readwrite("sample_interval_s",
                     &jihad::design::BinomialAdjointConfig::sample_interval_s);

  py::class_<jihad::design::BinomialAdjointSample>(mdesign,
                                                   "BinomialAdjointSample")
      .def_readonly(
          "normalized_flight_time",
          &jihad::design::BinomialAdjointSample::normalized_flight_time)
      .def_readonly("step_miss",
                    &jihad::design::BinomialAdjointSample::step_miss)
      .def_readonly("ramp_miss",
                    &jihad::design::BinomialAdjointSample::ramp_miss)
      .def_readonly("parabolic_miss",
                    &jihad::design::BinomialAdjointSample::parabolic_miss);

  mdesign.def("run_binomial_adjoint", &jihad::design::run_binomial_adjoint,
              py::arg("config"),
              "Fifth-order binomial PN homing adjoint — normalized step/ramp/"
              "parabolic miss design curves over the flight-time sweep.");
  mdesign.def("optimal_evasive_miss", &jihad::design::optimal_evasive_miss,
              py::arg("nav_ratio"), py::arg("closing_velocity_m_s") = 4000.0,
              py::arg("final_time_s") = 10.0, py::arg("step_s") = 0.01,
              "Optimal target evasive-maneuver induced miss coefficient C "
              "(Miss = C·T²·n_T, ft/g/s² convention).");

  py::enum_<jihad::design::ManeuverKind>(mdesign, "ManeuverKind")
      .value("Step", jihad::design::ManeuverKind::Step)
      .value("BarrelRoll", jihad::design::ManeuverKind::BarrelRoll)
      .value("VerticalS", jihad::design::ManeuverKind::VerticalS)
      .export_values();

  py::class_<jihad::design::ManeuverPolicy>(mdesign, "ManeuverPolicy")
      .def(py::init<>())
      .def_readwrite("kind", &jihad::design::ManeuverPolicy::kind)
      .def_readwrite("amplitude_g", &jihad::design::ManeuverPolicy::amplitude_g)
      .def_readwrite("frequency_rad_s",
                     &jihad::design::ManeuverPolicy::frequency_rad_s);

  py::class_<jihad::design::EngagementConfig>(mdesign, "EngagementConfig")
      .def(py::init<>())
      .def_readwrite("nav_ratio", &jihad::design::EngagementConfig::nav_ratio)
      .def_readwrite("tau_s", &jihad::design::EngagementConfig::tau_s)
      .def_readwrite("closing_velocity_m_s",
                     &jihad::design::EngagementConfig::closing_velocity_m_s)
      .def_readwrite("missile_speed_m_s",
                     &jihad::design::EngagementConfig::missile_speed_m_s)
      .def_readwrite("heading_error_deg",
                     &jihad::design::EngagementConfig::heading_error_deg)
      .def_readwrite("g0_m_s2", &jihad::design::EngagementConfig::g0_m_s2)
      .def_readwrite("accel_limit_g",
                     &jihad::design::EngagementConfig::accel_limit_g)
      .def_readwrite("radome_slope",
                     &jihad::design::EngagementConfig::radome_slope)
      .def_readwrite("turning_rate_tau_s",
                     &jihad::design::EngagementConfig::turning_rate_tau_s)
      .def_readwrite("maneuver", &jihad::design::EngagementConfig::maneuver)
      .def_readwrite("step_s", &jihad::design::EngagementConfig::step_s);

  py::class_<jihad::design::EngagementMissSample>(mdesign,
                                                  "EngagementMissSample")
      .def_readonly("flight_time_s",
                    &jihad::design::EngagementMissSample::flight_time_s)
      .def_readonly("miss", &jihad::design::EngagementMissSample::miss);

  mdesign.def("engagement_miss", &jihad::design::engagement_miss,
              py::arg("flight_time_s"), py::arg("config"),
              "Forward binomial homing engagement miss (acceleration "
              "saturation + radome + turning-rate parasitics + maneuver).");
  mdesign.def("engagement_miss_sweep", &jihad::design::engagement_miss_sweep,
              py::arg("config"), py::arg("t_start_s"), py::arg("t_end_s"),
              py::arg("dt_s"), "Miss vs flight-time sweep.");
  mdesign.def("turning_rate_time_constant_aero",
              &jihad::design::turning_rate_time_constant_aero,
              py::arg("alpha_rad"), py::arg("gamma_dot_rad_s"),
              "Aerodynamic turning-rate time constant T_a = α/γ̇.");
  mdesign.def("turning_rate_time_constant_tvc",
              &jihad::design::turning_rate_time_constant_tvc,
              py::arg("weight_n"), py::arg("speed_m_s"), py::arg("thrust_n"),
              py::arg("g0_m_s2"),
              "Thrust-vector-control turning-rate time constant "
              "T_a = W·V_M/(T·g).");

  // -- J-R7.CH2.SATURATION-PREVIEW — PN acceleration headroom advisory -----
  // Operator-facing pre-run advisory (Rule #34 advisory_only) consumed by
  // Page 3.3 Guidance + Page 4.5 Review through POST /api/design/
  // pn-saturation-preview. The C++ helper is header-only, pure / NaN-safe
  // (Rule #12), and reuses pn_heading_error_accel + pn_maneuver_accel from
  // engagement_2d.hpp (Rule #23) — see core_cpp/include/jihad/design/
  // pn_saturation.hpp + core_cpp/tests/test_pn_saturation.cpp.
  py::class_<jihad::design::PnSaturationInput>(mdesign, "PnSaturationInput")
      .def(py::init<>())
      .def_readwrite("nav_ratio", &jihad::design::PnSaturationInput::nav_ratio)
      .def_readwrite("accel_cap_g",
                     &jihad::design::PnSaturationInput::accel_cap_g)
      .def_readwrite("missile_speed_m_s",
                     &jihad::design::PnSaturationInput::missile_speed_m_s)
      .def_readwrite("flight_time_s",
                     &jihad::design::PnSaturationInput::flight_time_s)
      .def_readwrite("heading_error_deg",
                     &jihad::design::PnSaturationInput::heading_error_deg)
      .def_readwrite("target_maneuver_g",
                     &jihad::design::PnSaturationInput::target_maneuver_g)
      .def_readwrite("g0_m_s2", &jihad::design::PnSaturationInput::g0_m_s2);

  py::class_<jihad::design::PnSaturationResult>(mdesign, "PnSaturationResult")
      .def_readonly(
          "predicted_initial_peak_g",
          &jihad::design::PnSaturationResult::predicted_initial_peak_g)
      .def_readonly(
          "predicted_terminal_peak_g",
          &jihad::design::PnSaturationResult::predicted_terminal_peak_g)
      .def_readonly(
          "predicted_overall_peak_g",
          &jihad::design::PnSaturationResult::predicted_overall_peak_g)
      .def_readonly("accel_cap_g",
                    &jihad::design::PnSaturationResult::accel_cap_g)
      .def_readonly("saturation_margin_g",
                    &jihad::design::PnSaturationResult::saturation_margin_g)
      .def_readonly("saturates", &jihad::design::PnSaturationResult::saturates)
      .def_property_readonly("miss_class",
                             [](const jihad::design::PnSaturationResult &r) {
                               return std::string(r.miss_class);
                             })
      .def_readonly("finite", &jihad::design::PnSaturationResult::finite);

  mdesign.def("compute_pn_saturation", &jihad::design::compute_pn_saturation,
              py::arg("input"),
              "Zarchan Ch.2 PN acceleration-saturation pre-run preview. "
              "Returns predicted initial + terminal + overall peak (g) + "
              "comparison against the airframe cap + a coarse miss-class "
              "verdict. Pure / NaN-safe (Rule #12). ADVISORY ONLY (Rule #34) "
              "— the 6-DOF run is authoritative.");

  // =======================================================================
  // Phase 8 — Sensor Calibration + EKF Nav
  // =======================================================================
  auto mnav = m.def_submodule("nav", "Phase 8 navigation: WMM, lever-arm, "
                                     "air data, alignment, EKF15, EKF22.");

  // ---- WMM ------------------------------------------------------------
  py::class_<jihad::nav::MagneticField>(mnav, "MagneticField")
      .def_readonly("north_nt", &jihad::nav::MagneticField::north_nt)
      .def_readonly("east_nt", &jihad::nav::MagneticField::east_nt)
      .def_readonly("down_nt", &jihad::nav::MagneticField::down_nt)
      .def_readonly("total_nt", &jihad::nav::MagneticField::total_nt)
      .def_readonly("horizontal_nt", &jihad::nav::MagneticField::horizontal_nt)
      .def_readonly("declination_rad",
                    &jihad::nav::MagneticField::declination_rad)
      .def_readonly("inclination_rad",
                    &jihad::nav::MagneticField::inclination_rad);

  mnav.def("wmm_field", &jihad::nav::wmm_field, py::arg("lat_rad"),
           py::arg("lon_rad"), py::arg("alt_m"),
           py::arg("year_decimal") = jihad::nav::WMM_DEFAULT_EPOCH);
  mnav.def("wmm_declination", &jihad::nav::wmm_declination, py::arg("lat_rad"),
           py::arg("lon_rad"), py::arg("alt_m"),
           py::arg("year_decimal") = jihad::nav::WMM_DEFAULT_EPOCH);
  mnav.def("wmm_field_ned", &jihad::nav::wmm_field_ned, py::arg("lat_rad"),
           py::arg("lon_rad"), py::arg("alt_m"),
           py::arg("year_decimal") = jihad::nav::WMM_DEFAULT_EPOCH);
  mnav.attr("WMM_DEFAULT_EPOCH") = jihad::nav::WMM_DEFAULT_EPOCH;

  // ---- Lever-arm -------------------------------------------------------
  mnav.def(
      "compensate_position",
      [](const Eigen::Ref<const jihad::Vector3> &pos_sensor_ned,
         const Eigen::Ref<const jihad::Matrix3> &R,
         const Eigen::Ref<const jihad::Vector3> &lever) -> jihad::Vector3 {
        return jihad::nav::compensate_position(jihad::Vector3(pos_sensor_ned),
                                               jihad::Matrix3(R),
                                               jihad::Vector3(lever));
      },
      py::arg("pos_sensor_ned"), py::arg("R_body_to_ned"),
      py::arg("lever_body"));
  mnav.def(
      "project_position",
      [](const Eigen::Ref<const jihad::Vector3> &pos_imu_ned,
         const Eigen::Ref<const jihad::Matrix3> &R,
         const Eigen::Ref<const jihad::Vector3> &lever) -> jihad::Vector3 {
        return jihad::nav::project_position(jihad::Vector3(pos_imu_ned),
                                            jihad::Matrix3(R),
                                            jihad::Vector3(lever));
      },
      py::arg("pos_imu_ned"), py::arg("R_body_to_ned"), py::arg("lever_body"));
  mnav.def(
      "compensate_velocity",
      [](const Eigen::Ref<const jihad::Vector3> &vel_sensor_ned,
         const Eigen::Ref<const jihad::Matrix3> &R,
         const Eigen::Ref<const jihad::Vector3> &omega,
         const Eigen::Ref<const jihad::Vector3> &lever) -> jihad::Vector3 {
        return jihad::nav::compensate_velocity(
            jihad::Vector3(vel_sensor_ned), jihad::Matrix3(R),
            jihad::Vector3(omega), jihad::Vector3(lever));
      },
      py::arg("vel_sensor_ned"), py::arg("R_body_to_ned"),
      py::arg("omega_body"), py::arg("lever_body"));
  mnav.def(
      "project_velocity",
      [](const Eigen::Ref<const jihad::Vector3> &vel_imu_ned,
         const Eigen::Ref<const jihad::Matrix3> &R,
         const Eigen::Ref<const jihad::Vector3> &omega,
         const Eigen::Ref<const jihad::Vector3> &lever) -> jihad::Vector3 {
        return jihad::nav::project_velocity(
            jihad::Vector3(vel_imu_ned), jihad::Matrix3(R),
            jihad::Vector3(omega), jihad::Vector3(lever));
      },
      py::arg("vel_imu_ned"), py::arg("R_body_to_ned"), py::arg("omega_body"),
      py::arg("lever_body"));
  mnav.def(
      "compensate_specific_force",
      [](const Eigen::Ref<const jihad::Vector3> &a_sensor_b,
         const Eigen::Ref<const jihad::Vector3> &omega,
         const Eigen::Ref<const jihad::Vector3> &alpha,
         const Eigen::Ref<const jihad::Vector3> &lever) -> jihad::Vector3 {
        return jihad::nav::compensate_specific_force(
            jihad::Vector3(a_sensor_b), jihad::Vector3(omega),
            jihad::Vector3(alpha), jihad::Vector3(lever));
      },
      py::arg("accel_sensor_body"), py::arg("omega_body"),
      py::arg("alpha_body"), py::arg("lever_body"));
  mnav.def(
      "project_specific_force",
      [](const Eigen::Ref<const jihad::Vector3> &a_imu_b,
         const Eigen::Ref<const jihad::Vector3> &omega,
         const Eigen::Ref<const jihad::Vector3> &alpha,
         const Eigen::Ref<const jihad::Vector3> &lever) -> jihad::Vector3 {
        return jihad::nav::project_specific_force(
            jihad::Vector3(a_imu_b), jihad::Vector3(omega),
            jihad::Vector3(alpha), jihad::Vector3(lever));
      },
      py::arg("accel_imu_body"), py::arg("omega_body"), py::arg("alpha_body"),
      py::arg("lever_body"));

  // ---- Air Data --------------------------------------------------------
  py::class_<jihad::nav::AirDataConfig>(mnav, "AirDataConfig")
      .def(py::init<>())
      .def_readwrite("gamma", &jihad::nav::AirDataConfig::gamma)
      .def_readwrite("R_specific", &jihad::nav::AirDataConfig::R_specific)
      .def_readwrite("p0", &jihad::nav::AirDataConfig::p0)
      .def_readwrite("rho0", &jihad::nav::AirDataConfig::rho0)
      .def_readwrite("T0", &jihad::nav::AirDataConfig::T0)
      .def_readwrite("L", &jihad::nav::AirDataConfig::L)
      .def_readwrite("g", &jihad::nav::AirDataConfig::g);

  py::class_<jihad::nav::AirData>(mnav, "AirData")
      .def_readonly("mach", &jihad::nav::AirData::mach)
      .def_readonly("tas_m_s", &jihad::nav::AirData::tas_m_s)
      .def_readonly("cas_m_s", &jihad::nav::AirData::cas_m_s)
      .def_readonly("ias_m_s", &jihad::nav::AirData::ias_m_s)
      .def_readonly("pressure_altitude_m",
                    &jihad::nav::AirData::pressure_altitude_m)
      .def_readonly("dynamic_pressure_pa",
                    &jihad::nav::AirData::dynamic_pressure_pa)
      .def_readonly("valid", &jihad::nav::AirData::valid);

  mnav.def("compute_air_data", &jihad::nav::compute_air_data, py::arg("q_pa"),
           py::arg("p_static_pa"), py::arg("T_static_K"),
           py::arg("cfg") = jihad::nav::AirDataConfig{});
  mnav.def("pressure_altitude", &jihad::nav::pressure_altitude,
           py::arg("p_static_pa"),
           py::arg("cfg") = jihad::nav::AirDataConfig{});
  mnav.def("speed_of_sound", &jihad::nav::speed_of_sound, py::arg("T_K"),
           py::arg("cfg") = jihad::nav::AirDataConfig{});
  mnav.def("mach_from_pitot", &jihad::nav::mach_from_pitot, py::arg("q_pa"),
           py::arg("p_static_pa"),
           py::arg("cfg") = jihad::nav::AirDataConfig{});

  // ---- Alignment -------------------------------------------------------
  py::class_<jihad::nav::InitialAlignment>(mnav, "InitialAlignment")
      .def_readonly("quaternion_body_to_ned",
                    &jihad::nav::InitialAlignment::quaternion_body_to_ned)
      .def_readonly("roll_rad", &jihad::nav::InitialAlignment::roll_rad)
      .def_readonly("pitch_rad", &jihad::nav::InitialAlignment::pitch_rad)
      .def_readonly("yaw_rad", &jihad::nav::InitialAlignment::yaw_rad)
      .def_readonly("attitude_uncertainty_rad",
                    &jihad::nav::InitialAlignment::attitude_uncertainty_rad)
      .def_readonly("ok", &jihad::nav::InitialAlignment::ok)
      .def_readonly("heading_observable",
                    &jihad::nav::InitialAlignment::heading_observable);

  mnav.def(
      "coarse_level",
      [](const Eigen::Ref<const jihad::Vector3> &a, double yaw) {
        return jihad::nav::coarse_level(jihad::Vector3(a), yaw);
      },
      py::arg("accel_body_m_s2"), py::arg("yaw_rad") = 0.0);
  mnav.def(
      "gyrocompass",
      [](const Eigen::Ref<const jihad::Vector3> &a,
         const Eigen::Ref<const jihad::Vector3> &g, double phi) {
        return jihad::nav::gyrocompass(jihad::Vector3(a), jihad::Vector3(g),
                                       phi);
      },
      py::arg("accel_body_m_s2"), py::arg("gyro_body_rad_s"),
      py::arg("latitude_rad"));
  mnav.def(
      "magnetic_heading",
      [](const Eigen::Ref<const jihad::Vector3> &a,
         const Eigen::Ref<const jihad::Vector3> &m, double dec) {
        return jihad::nav::magnetic_heading(jihad::Vector3(a),
                                            jihad::Vector3(m), dec);
      },
      py::arg("accel_body_m_s2"), py::arg("mag_body_nt"),
      py::arg("declination_rad"));
  mnav.def(
      "transfer_alignment",
      [](const Eigen::Ref<const jihad::Vector4> &q,
         const Eigen::Ref<const jihad::Vector3> &mis) {
        return jihad::nav::transfer_alignment(jihad::Vector4(q),
                                              jihad::Vector3(mis));
      },
      py::arg("master_quat_body_to_ned"), py::arg("misalignment_rad"));

  // ---- EKF state types -------------------------------------------------
  // Use def_property with copy-by-value semantics for Eigen-aligned fields
  // (Vector4 has 16-byte alignment requirement that breaks def_readwrite
  // when the struct is heap-allocated by pybind11).
  py::class_<jihad::nav::NavStateInternal>(mnav, "NavStateInternal")
      .def(py::init<>())
      .def_property(
          "pos_ned",
          [](const jihad::nav::NavStateInternal &s) -> jihad::Vector3 {
            return s.pos_ned;
          },
          [](jihad::nav::NavStateInternal &s,
             const Eigen::Ref<const jihad::Vector3> &v) { s.pos_ned = v; })
      .def_property(
          "vel_ned",
          [](const jihad::nav::NavStateInternal &s) -> jihad::Vector3 {
            return s.vel_ned;
          },
          [](jihad::nav::NavStateInternal &s,
             const Eigen::Ref<const jihad::Vector3> &v) { s.vel_ned = v; })
      .def_property(
          "quat_body_to_ned",
          [](const jihad::nav::NavStateInternal &s) -> jihad::Vector4 {
            return s.quat_body_to_ned;
          },
          [](jihad::nav::NavStateInternal &s,
             const Eigen::Ref<const jihad::Vector4> &v) {
            s.quat_body_to_ned = v;
          })
      .def_property(
          "gyro_bias",
          [](const jihad::nav::NavStateInternal &s) -> jihad::Vector3 {
            return s.gyro_bias;
          },
          [](jihad::nav::NavStateInternal &s,
             const Eigen::Ref<const jihad::Vector3> &v) { s.gyro_bias = v; })
      .def_property(
          "accel_bias",
          [](const jihad::nav::NavStateInternal &s) -> jihad::Vector3 {
            return s.accel_bias;
          },
          [](jihad::nav::NavStateInternal &s,
             const Eigen::Ref<const jihad::Vector3> &v) { s.accel_bias = v; })
      .def_property(
          "mag_earth_nt",
          [](const jihad::nav::NavStateInternal &s) -> jihad::Vector3 {
            return s.mag_earth_nt;
          },
          [](jihad::nav::NavStateInternal &s,
             const Eigen::Ref<const jihad::Vector3> &v) { s.mag_earth_nt = v; })
      .def_property(
          "mag_bias",
          [](const jihad::nav::NavStateInternal &s) -> jihad::Vector3 {
            return s.mag_bias;
          },
          [](jihad::nav::NavStateInternal &s,
             const Eigen::Ref<const jihad::Vector3> &v) { s.mag_bias = v; })
      .def_readwrite("baro_bias_pa",
                     &jihad::nav::NavStateInternal::baro_bias_pa)
      .def_readwrite("t", &jihad::nav::NavStateInternal::t);

  py::class_<jihad::nav::ImuSample>(mnav, "ImuSample")
      .def(py::init<>())
      .def_readwrite("dt", &jihad::nav::ImuSample::dt)
      .def_property(
          "gyro_rad_s",
          [](const jihad::nav::ImuSample &s) -> jihad::Vector3 {
            return s.gyro_rad_s;
          },
          [](jihad::nav::ImuSample &s,
             const Eigen::Ref<const jihad::Vector3> &v) { s.gyro_rad_s = v; })
      .def_property(
          "accel_m_s2",
          [](const jihad::nav::ImuSample &s) -> jihad::Vector3 {
            return s.accel_m_s2;
          },
          [](jihad::nav::ImuSample &s,
             const Eigen::Ref<const jihad::Vector3> &v) { s.accel_m_s2 = v; });

  py::class_<jihad::nav::GpsMeas>(mnav, "GpsMeas")
      .def(py::init<>())
      .def_property(
          "pos_ned",
          [](const jihad::nav::GpsMeas &s) -> jihad::Vector3 {
            return s.pos_ned;
          },
          [](jihad::nav::GpsMeas &s,
             const Eigen::Ref<const jihad::Vector3> &v) { s.pos_ned = v; })
      .def_property(
          "vel_ned",
          [](const jihad::nav::GpsMeas &s) -> jihad::Vector3 {
            return s.vel_ned;
          },
          [](jihad::nav::GpsMeas &s,
             const Eigen::Ref<const jihad::Vector3> &v) { s.vel_ned = v; })
      .def_readwrite("pos_sigma_m", &jihad::nav::GpsMeas::pos_sigma_m)
      .def_readwrite("vel_sigma_m_s", &jihad::nav::GpsMeas::vel_sigma_m_s)
      .def_readwrite("has_velocity", &jihad::nav::GpsMeas::has_velocity);

  py::class_<jihad::nav::BaroMeas>(mnav, "BaroMeas")
      .def(py::init<>())
      .def_readwrite("altitude_m", &jihad::nav::BaroMeas::altitude_m)
      .def_readwrite("sigma_m", &jihad::nav::BaroMeas::sigma_m);

  py::class_<jihad::nav::MagMeas>(mnav, "MagMeas")
      .def(py::init<>())
      .def_property(
          "field_body_nt",
          [](const jihad::nav::MagMeas &s) -> jihad::Vector3 {
            return s.field_body_nt;
          },
          [](jihad::nav::MagMeas &s,
             const Eigen::Ref<const jihad::Vector3> &v) {
            s.field_body_nt = v;
          })
      .def_readwrite("sigma_nt", &jihad::nav::MagMeas::sigma_nt);

  py::class_<jihad::nav::ProcessNoise>(mnav, "ProcessNoise")
      .def(py::init<>())
      .def_readwrite("accel_noise_density",
                     &jihad::nav::ProcessNoise::accel_noise_density)
      .def_readwrite("gyro_noise_density",
                     &jihad::nav::ProcessNoise::gyro_noise_density)
      .def_readwrite("accel_bias_random_walk",
                     &jihad::nav::ProcessNoise::accel_bias_random_walk)
      .def_readwrite("gyro_bias_random_walk",
                     &jihad::nav::ProcessNoise::gyro_bias_random_walk)
      .def_readwrite("mag_earth_random_walk",
                     &jihad::nav::ProcessNoise::mag_earth_random_walk)
      .def_readwrite("mag_bias_random_walk",
                     &jihad::nav::ProcessNoise::mag_bias_random_walk)
      .def_readwrite("baro_bias_random_walk",
                     &jihad::nav::ProcessNoise::baro_bias_random_walk);

  py::enum_<jihad::nav::MeasurementUpdateOutcome>(mnav,
                                                   "MeasurementUpdateOutcome")
      .value("Rejected", jihad::nav::MeasurementUpdateOutcome::Rejected)
      .value("Accepted", jihad::nav::MeasurementUpdateOutcome::Accepted);

  py::class_<jihad::nav::EkfDiagnostics>(mnav, "EkfDiagnostics")
      .def_readonly("last_innovation_norm",
                    &jihad::nav::EkfDiagnostics::last_innovation_norm)
      .def_readonly("last_innovation_chi2",
                    &jihad::nav::EkfDiagnostics::last_innovation_chi2)
      .def_readonly("rejections_total",
                    &jihad::nav::EkfDiagnostics::rejections_total)
      .def_readonly("gps_used", &jihad::nav::EkfDiagnostics::gps_used)
      .def_readonly("baro_used", &jihad::nav::EkfDiagnostics::baro_used)
      .def_readonly("mag_used", &jihad::nav::EkfDiagnostics::mag_used)
      .def_readonly("cov_repairs_total",
                    &jihad::nav::EkfDiagnostics::cov_repairs_total)
      .def_readonly("cov_resets_total",
                    &jihad::nav::EkfDiagnostics::cov_resets_total);

  // ---- EKF15 -----------------------------------------------------------
  py::class_<jihad::nav::Ekf15Config>(mnav, "Ekf15Config")
      .def(py::init<>())
      .def_readwrite("process_noise", &jihad::nav::Ekf15Config::process_noise)
      .def_property(
          "gravity_ned",
          [](const jihad::nav::Ekf15Config &s) -> jihad::Vector3 {
            return s.gravity_ned;
          },
          [](jihad::nav::Ekf15Config &s,
             const Eigen::Ref<const jihad::Vector3> &v) { s.gravity_ned = v; })
      .def_readwrite("compensate_earth_rate",
                     &jihad::nav::Ekf15Config::compensate_earth_rate)
      .def_readwrite("latitude_for_earth_rate",
                     &jihad::nav::Ekf15Config::latitude_for_earth_rate)
      .def_readwrite("innovation_gate_chi2",
                     &jihad::nav::Ekf15Config::innovation_gate_chi2)
      .def_readwrite("gate_innovations",
                     &jihad::nav::Ekf15Config::gate_innovations);

  py::class_<jihad::nav::Ekf15>(mnav, "Ekf15")
      .def(py::init<jihad::nav::Ekf15Config>(),
           py::arg("cfg") = jihad::nav::Ekf15Config{})
      .def(
          "initialize",
          [](jihad::nav::Ekf15 &e, const jihad::nav::NavStateInternal &nominal,
             const Eigen::Ref<const jihad::nav::Covariance15> &P0) {
            e.initialize(nominal, jihad::nav::Covariance15(P0));
          },
          py::arg("nominal"), py::arg("P0"))
      .def_static("default_initial_covariance",
                  &jihad::nav::Ekf15::default_initial_covariance)
      .def("predict", &jihad::nav::Ekf15::predict, py::arg("imu"))
      .def("update_gps", &jihad::nav::Ekf15::update_gps, py::arg("meas"))
      .def("update_baro", &jihad::nav::Ekf15::update_baro, py::arg("meas"))
      .def("state",
           [](const jihad::nav::Ekf15 &e) -> jihad::nav::NavStateInternal {
             return e.state();
           })
      .def("covariance",
           [](const jihad::nav::Ekf15 &e) -> jihad::nav::Covariance15 {
             return e.covariance();
           })
      .def("time", &jihad::nav::Ekf15::time)
      .def("diagnostics",
           [](const jihad::nav::Ekf15 &e) -> jihad::nav::EkfDiagnostics {
             return e.diagnostics();
           })
      .def("reset", &jihad::nav::Ekf15::reset);

  // ---- EKF22 -----------------------------------------------------------
  py::class_<jihad::nav::Ekf22Config>(mnav, "Ekf22Config")
      .def(py::init<>())
      .def_readwrite("process_noise", &jihad::nav::Ekf22Config::process_noise)
      .def_readwrite("gravity_ned", &jihad::nav::Ekf22Config::gravity_ned)
      .def_readwrite("compensate_earth_rate",
                     &jihad::nav::Ekf22Config::compensate_earth_rate)
      .def_readwrite("latitude_for_earth_rate",
                     &jihad::nav::Ekf22Config::latitude_for_earth_rate)
      .def_readwrite("innovation_gate_chi2",
                     &jihad::nav::Ekf22Config::innovation_gate_chi2)
      .def_readwrite("gate_innovations",
                     &jihad::nav::Ekf22Config::gate_innovations)
      .def_readwrite("R_body_to_mag", &jihad::nav::Ekf22Config::R_body_to_mag);

  py::class_<jihad::nav::Ekf22>(mnav, "Ekf22")
      .def(py::init<jihad::nav::Ekf22Config>(),
           py::arg("cfg") = jihad::nav::Ekf22Config{})
      .def(
          "initialize",
          [](jihad::nav::Ekf22 &e, const jihad::nav::NavStateInternal &nominal,
             const Eigen::Ref<const jihad::nav::Covariance22> &P0) {
            e.initialize(nominal, jihad::nav::Covariance22(P0));
          },
          py::arg("nominal"), py::arg("P0"))
      .def_static("default_initial_covariance",
                  &jihad::nav::Ekf22::default_initial_covariance)
      .def("predict", &jihad::nav::Ekf22::predict, py::arg("imu"))
      .def("update_gps", &jihad::nav::Ekf22::update_gps, py::arg("meas"))
      .def("update_baro", &jihad::nav::Ekf22::update_baro, py::arg("meas"))
      .def("update_mag", &jihad::nav::Ekf22::update_mag, py::arg("meas"))
      .def("state",
           [](const jihad::nav::Ekf22 &e) -> jihad::nav::NavStateInternal {
             return e.state();
           })
      .def("covariance",
           [](const jihad::nav::Ekf22 &e) -> jihad::nav::Covariance22 {
             return e.covariance();
           })
      .def("time", &jihad::nav::Ekf22::time)
      .def("diagnostics",
           [](const jihad::nav::Ekf22 &e) -> jihad::nav::EkfDiagnostics {
             return e.diagnostics();
           })
      .def("reset", &jihad::nav::Ekf22::reset);

  // ---- UKF15 (R3.5) ----------------------------------------------------
  // Error-state Unscented Kalman Filter (USQUE-style). Same 15-state error
  // representation as EKF15: δp, δv, δθ, δb_g, δb_a. Sigma-point predict
  // captures higher-order moments that EKF's Jacobian linearization
  // misses; closed-form linear-measurement update on GPS/baro keeps
  // numerical behaviour identical to EKF on small-error operating regime.
  py::class_<jihad::nav::Ukf15Config>(mnav, "Ukf15Config")
      .def(py::init<>())
      .def_readwrite("process_noise", &jihad::nav::Ukf15Config::process_noise)
      .def_property(
          "gravity_ned",
          [](const jihad::nav::Ukf15Config &s) -> jihad::Vector3 {
            return s.gravity_ned;
          },
          [](jihad::nav::Ukf15Config &s,
             const Eigen::Ref<const jihad::Vector3> &v) { s.gravity_ned = v; })
      .def_readwrite("compensate_earth_rate",
                     &jihad::nav::Ukf15Config::compensate_earth_rate)
      .def_readwrite("latitude_for_earth_rate",
                     &jihad::nav::Ukf15Config::latitude_for_earth_rate)
      .def_readwrite("innovation_gate_chi2",
                     &jihad::nav::Ukf15Config::innovation_gate_chi2)
      .def_readwrite("gate_innovations",
                     &jihad::nav::Ukf15Config::gate_innovations)
      .def_readwrite("alpha", &jihad::nav::Ukf15Config::alpha)
      .def_readwrite("beta", &jihad::nav::Ukf15Config::beta)
      .def_readwrite("kappa", &jihad::nav::Ukf15Config::kappa);

  py::class_<jihad::nav::Ukf15>(mnav, "Ukf15")
      .def(py::init<jihad::nav::Ukf15Config>(),
           py::arg("cfg") = jihad::nav::Ukf15Config{})
      .def(
          "initialize",
          [](jihad::nav::Ukf15 &u, const jihad::nav::NavStateInternal &nominal,
             const Eigen::Ref<const jihad::nav::Covariance15Ukf> &P0) {
            u.initialize(nominal, jihad::nav::Covariance15Ukf(P0));
          },
          py::arg("nominal"), py::arg("P0"))
      .def_static("default_initial_covariance",
                  &jihad::nav::Ukf15::default_initial_covariance)
      .def("predict", &jihad::nav::Ukf15::predict, py::arg("imu"))
      .def("update_gps", &jihad::nav::Ukf15::update_gps, py::arg("meas"))
      .def("update_baro", &jihad::nav::Ukf15::update_baro, py::arg("meas"))
      .def("state",
           [](const jihad::nav::Ukf15 &u) -> jihad::nav::NavStateInternal {
             return u.state();
           })
      .def("covariance",
           [](const jihad::nav::Ukf15 &u) -> jihad::nav::Covariance15Ukf {
             return u.covariance();
           })
      .def("time", &jihad::nav::Ukf15::time)
      .def("diagnostics",
           [](const jihad::nav::Ukf15 &u) -> jihad::nav::EkfDiagnostics {
             return u.diagnostics();
           })
      .def("config",
           [](const jihad::nav::Ukf15 &u) -> jihad::nav::Ukf15Config {
             return u.config();
           })
      .def("weight_m0", &jihad::nav::Ukf15::weight_m0)
      .def("weight_c0", &jihad::nav::Ukf15::weight_c0)
      .def("weight_i", &jihad::nav::Ukf15::weight_i)
      .def("reset", &jihad::nav::Ukf15::reset);

  // ---- CKF15 (R3.5.2) --------------------------------------------------
  // Error-state Cubature Kalman Filter (3rd-order spherical-radial rule).
  // Same 15-state error representation as EKF15 / UKF15. Cubature-point
  // predict captures higher-order moments without UKF's α/β/κ tuning;
  // closed-form linear-measurement update on GPS/baro keeps numerical
  // behaviour identical to KF on the small-error operating regime.
  py::class_<jihad::nav::Ckf15Config>(mnav, "Ckf15Config")
      .def(py::init<>())
      .def_readwrite("process_noise", &jihad::nav::Ckf15Config::process_noise)
      .def_property(
          "gravity_ned",
          [](const jihad::nav::Ckf15Config &s) -> jihad::Vector3 {
            return s.gravity_ned;
          },
          [](jihad::nav::Ckf15Config &s,
             const Eigen::Ref<const jihad::Vector3> &v) { s.gravity_ned = v; })
      .def_readwrite("compensate_earth_rate",
                     &jihad::nav::Ckf15Config::compensate_earth_rate)
      .def_readwrite("latitude_for_earth_rate",
                     &jihad::nav::Ckf15Config::latitude_for_earth_rate)
      .def_readwrite("innovation_gate_chi2",
                     &jihad::nav::Ckf15Config::innovation_gate_chi2)
      .def_readwrite("gate_innovations",
                     &jihad::nav::Ckf15Config::gate_innovations);

  py::class_<jihad::nav::Ckf15>(mnav, "Ckf15")
      .def(py::init<jihad::nav::Ckf15Config>(),
           py::arg("cfg") = jihad::nav::Ckf15Config{})
      .def(
          "initialize",
          [](jihad::nav::Ckf15 &c, const jihad::nav::NavStateInternal &nominal,
             const Eigen::Ref<const jihad::nav::Covariance15Ckf> &P0) {
            c.initialize(nominal, jihad::nav::Covariance15Ckf(P0));
          },
          py::arg("nominal"), py::arg("P0"))
      .def_static("default_initial_covariance",
                  &jihad::nav::Ckf15::default_initial_covariance)
      .def_static("weight", &jihad::nav::Ckf15::weight)
      .def("predict", &jihad::nav::Ckf15::predict, py::arg("imu"))
      .def("update_gps", &jihad::nav::Ckf15::update_gps, py::arg("meas"))
      .def("update_baro", &jihad::nav::Ckf15::update_baro, py::arg("meas"))
      .def("state",
           [](const jihad::nav::Ckf15 &c) -> jihad::nav::NavStateInternal {
             return c.state();
           })
      .def("covariance",
           [](const jihad::nav::Ckf15 &c) -> jihad::nav::Covariance15Ckf {
             return c.covariance();
           })
      .def("time", &jihad::nav::Ckf15::time)
      .def("diagnostics",
           [](const jihad::nav::Ckf15 &c) -> jihad::nav::EkfDiagnostics {
             return c.diagnostics();
           })
      .def("config",
           [](const jihad::nav::Ckf15 &c) -> jihad::nav::Ckf15Config {
             return c.config();
           })
      .def("reset", &jihad::nav::Ckf15::reset);

  // =======================================================================
  // Phase 8 — Calibration submodule
  // =======================================================================
  auto mcal = m.def_submodule(
      "calibration", "Phase 8 sensor calibration: "
                     "gyro bias, accel 6-pos, mag ellipsoid, pitot zero.");

  // -- Gyro bias --------------------------------------------------------
  py::class_<jihad::calibration::GyroAxisTComp>(mcal, "GyroAxisTComp")
      .def(py::init<>())
      .def_readwrite("c0", &jihad::calibration::GyroAxisTComp::c0)
      .def_readwrite("c1", &jihad::calibration::GyroAxisTComp::c1)
      .def_readwrite("c2", &jihad::calibration::GyroAxisTComp::c2)
      .def("evaluate", &jihad::calibration::GyroAxisTComp::evaluate,
           py::arg("temperature_c"));

  py::class_<jihad::calibration::GyroBiasModel>(mcal, "GyroBiasModel")
      .def(py::init<>())
      .def_readwrite("x", &jihad::calibration::GyroBiasModel::x)
      .def_readwrite("y", &jihad::calibration::GyroBiasModel::y)
      .def_readwrite("z", &jihad::calibration::GyroBiasModel::z)
      .def_readwrite("residual_rms",
                     &jihad::calibration::GyroBiasModel::residual_rms)
      .def_readwrite("samples_used",
                     &jihad::calibration::GyroBiasModel::samples_used)
      .def("evaluate", &jihad::calibration::GyroBiasModel::evaluate,
           py::arg("temperature_c"));

  mcal.def(
      "fit_static_bias",
      [](py::iterable samples_py) -> jihad::Vector3 {
        std::vector<jihad::Vector3> v;
        for (auto h : samples_py) {
          v.push_back(h.cast<Eigen::Ref<const jihad::Vector3>>());
        }
        return jihad::calibration::fit_static_bias(v);
      },
      py::arg("samples"));
  mcal.def(
      "fit_t_comp_quadratic",
      [](const std::vector<double> &temps, py::iterable gyro_samples_py) {
        std::vector<jihad::Vector3> v;
        for (auto h : gyro_samples_py) {
          v.push_back(h.cast<Eigen::Ref<const jihad::Vector3>>());
        }
        return jihad::calibration::fit_t_comp_quadratic(temps, v);
      },
      py::arg("temperatures_c"), py::arg("gyro_samples"));

  // -- Accel 6-pos -----------------------------------------------------
  py::class_<jihad::calibration::AccelCalibration>(mcal, "AccelCalibration")
      .def(py::init<>())
      .def_property(
          "bias",
          [](const jihad::calibration::AccelCalibration &s) -> jihad::Vector3 {
            return s.bias;
          },
          [](jihad::calibration::AccelCalibration &s,
             const Eigen::Ref<const jihad::Vector3> &v) { s.bias = v; })
      .def_property(
          "M",
          [](const jihad::calibration::AccelCalibration &s) -> jihad::Matrix3 {
            return s.M;
          },
          [](jihad::calibration::AccelCalibration &s,
             const Eigen::Ref<const jihad::Matrix3> &v) { s.M = v; })
      .def_readwrite("residual_rms",
                     &jihad::calibration::AccelCalibration::residual_rms)
      .def_readwrite("poses_used",
                     &jihad::calibration::AccelCalibration::poses_used)
      .def("apply", &jihad::calibration::AccelCalibration::apply,
           py::arg("a_meas"));

  py::class_<jihad::calibration::AccelPose>(mcal, "AccelPose")
      .def(py::init<>())
      .def_property(
          "orientation_body_to_ned",
          [](const jihad::calibration::AccelPose &s) -> jihad::Matrix3 {
            return s.orientation_body_to_ned;
          },
          [](jihad::calibration::AccelPose &s,
             const Eigen::Ref<const jihad::Matrix3> &v) {
            s.orientation_body_to_ned = v;
          })
      .def_property(
          "accel_meas",
          [](const jihad::calibration::AccelPose &s) -> jihad::Vector3 {
            return s.accel_meas;
          },
          [](jihad::calibration::AccelPose &s,
             const Eigen::Ref<const jihad::Vector3> &v) { s.accel_meas = v; });

  mcal.def(
      "fit_six_position",
      [](py::iterable poses_py, double g_mag) {
        std::vector<jihad::calibration::AccelPose> v;
        for (auto h : poses_py) {
          v.push_back(h.cast<jihad::calibration::AccelPose>());
        }
        return jihad::calibration::fit_six_position(v, g_mag);
      },
      py::arg("poses"), py::arg("gravity_magnitude") = 9.80665);

  mcal.def("canonical_six_orientations", []() -> std::vector<jihad::Matrix3> {
    auto arr = jihad::calibration::canonical_six_orientations();
    return std::vector<jihad::Matrix3>(arr.begin(), arr.end());
  });

  // -- Mag ellipsoid ----------------------------------------------------
  py::class_<jihad::calibration::MagCalibration>(mcal, "MagCalibration")
      .def(py::init<>())
      .def_property(
          "hard_iron_bias",
          [](const jihad::calibration::MagCalibration &s) -> jihad::Vector3 {
            return s.hard_iron_bias;
          },
          [](jihad::calibration::MagCalibration &s,
             const Eigen::Ref<const jihad::Vector3> &v) {
            s.hard_iron_bias = v;
          })
      .def_property(
          "soft_iron_inv",
          [](const jihad::calibration::MagCalibration &s) -> jihad::Matrix3 {
            return s.soft_iron_inv;
          },
          [](jihad::calibration::MagCalibration &s,
             const Eigen::Ref<const jihad::Matrix3> &v) {
            s.soft_iron_inv = v;
          })
      .def_readwrite("field_magnitude",
                     &jihad::calibration::MagCalibration::field_magnitude)
      .def_readwrite("residual_rms",
                     &jihad::calibration::MagCalibration::residual_rms)
      .def_readwrite("samples_used",
                     &jihad::calibration::MagCalibration::samples_used)
      .def_readwrite("well_conditioned",
                     &jihad::calibration::MagCalibration::well_conditioned)
      .def("apply", &jihad::calibration::MagCalibration::apply,
           py::arg("m_meas"));

  mcal.def(
      "fit_sphere",
      [](py::iterable samples_py) {
        std::vector<jihad::Vector3> v;
        for (auto h : samples_py) {
          v.push_back(h.cast<Eigen::Ref<const jihad::Vector3>>());
        }
        return jihad::calibration::fit_sphere(v);
      },
      py::arg("samples"));
  mcal.def(
      "fit_ellipsoid",
      [](py::iterable samples_py) {
        std::vector<jihad::Vector3> v;
        for (auto h : samples_py) {
          v.push_back(h.cast<Eigen::Ref<const jihad::Vector3>>());
        }
        return jihad::calibration::fit_ellipsoid(v);
      },
      py::arg("samples"));

  // -- Pitot zero -------------------------------------------------------
  py::class_<jihad::calibration::PitotZeroCalibration>(mcal,
                                                       "PitotZeroCalibration")
      .def(py::init<>())
      .def_readwrite("offset_pa",
                     &jihad::calibration::PitotZeroCalibration::offset_pa)
      .def_readwrite(
          "offset_slope_pa_per_c",
          &jihad::calibration::PitotZeroCalibration::offset_slope_pa_per_c)
      .def_readwrite("noise_sigma_pa",
                     &jihad::calibration::PitotZeroCalibration::noise_sigma_pa)
      .def_readwrite("samples_used",
                     &jihad::calibration::PitotZeroCalibration::samples_used)
      .def_readwrite(
          "has_temperature_fit",
          &jihad::calibration::PitotZeroCalibration::has_temperature_fit)
      .def("apply", &jihad::calibration::PitotZeroCalibration::apply,
           py::arg("q_raw_pa"), py::arg("temperature_c") = 0.0);

  mcal.def("fit_zero_offset", &jihad::calibration::fit_zero_offset,
           py::arg("q_samples_pa"));
  mcal.def("fit_zero_offset_with_temperature",
           &jihad::calibration::fit_zero_offset_with_temperature,
           py::arg("q_samples_pa"), py::arg("temperatures_c"));

  // ======================================================================
  // ======================================================================
  // R5.12 — Command Verifier (5-stage state machine)
  // @req SR-CMD-001..007 (DAL-A)
  // ======================================================================
  {
    namespace jc = jihad::command;
    auto mcmd = m.def_submodule(
        "command",
        "PUS-inspired 5-stage command verifier: Loaded → Uplinked → "
        "AckedByFc → Executing → Completed, with terminal Timeout / "
        "Nack / Rejected / Failed states.");

    py::register_exception<jc::CommandVerifierError>(mcmd,
                                                     "CommandVerifierError");

    py::enum_<jc::CommandStage>(mcmd, "CommandStage")
        .value("Loaded", jc::CommandStage::Loaded)
        .value("Uplinked", jc::CommandStage::Uplinked)
        .value("AckedByFc", jc::CommandStage::AckedByFc)
        .value("Executing", jc::CommandStage::Executing)
        .value("Completed", jc::CommandStage::Completed)
        .value("Timeout", jc::CommandStage::Timeout)
        .value("Nack", jc::CommandStage::Nack)
        .value("Rejected", jc::CommandStage::Rejected)
        .value("Failed", jc::CommandStage::Failed);

    mcmd.def("is_terminal_failure", &jc::is_terminal_failure);
    mcmd.def("is_terminal_success", &jc::is_terminal_success);
    mcmd.def("is_terminal", &jc::is_terminal);

    py::class_<jc::CommandTimeouts>(mcmd, "CommandTimeouts")
        .def(py::init<>())
        .def_readwrite("uplink_to_ack_ms",
                       &jc::CommandTimeouts::uplink_to_ack_ms)
        .def_readwrite("ack_to_executing_ms",
                       &jc::CommandTimeouts::ack_to_executing_ms)
        .def_readwrite("executing_to_done_ms",
                       &jc::CommandTimeouts::executing_to_done_ms);

    py::class_<jc::CommandTransitionEvent>(mcmd, "CommandTransitionEvent")
        .def(py::init<>())
        .def_readonly("seq_id", &jc::CommandTransitionEvent::seq_id)
        .def_readonly("from_stage", &jc::CommandTransitionEvent::from_stage)
        .def_readonly("to_stage", &jc::CommandTransitionEvent::to_stage)
        .def_readonly("timestamp_ns", &jc::CommandTransitionEvent::timestamp_ns)
        .def_readonly("reason", &jc::CommandTransitionEvent::reason);

    py::class_<jc::CommandVerifier>(mcmd, "CommandVerifier")
        .def(py::init<std::uint64_t, jc::CommandTimeouts>(), py::arg("seq_id"),
             py::arg("timeouts") = jc::CommandTimeouts{})
        .def("stage", &jc::CommandVerifier::stage)
        .def("seq_id", &jc::CommandVerifier::seq_id)
        .def("timeouts", &jc::CommandVerifier::timeouts,
             py::return_value_policy::reference_internal)
        .def("last_event", &jc::CommandVerifier::last_event,
             py::return_value_policy::reference_internal)
        .def("last_transition_ns", &jc::CommandVerifier::last_transition_ns)
        .def("mark_uplinked", &jc::CommandVerifier::mark_uplinked,
             py::arg("timestamp_ns"))
        .def("mark_acked", &jc::CommandVerifier::mark_acked,
             py::arg("timestamp_ns"))
        .def("mark_executing", &jc::CommandVerifier::mark_executing,
             py::arg("timestamp_ns"))
        .def("mark_completed", &jc::CommandVerifier::mark_completed,
             py::arg("timestamp_ns"))
        .def("mark_timeout", &jc::CommandVerifier::mark_timeout,
             py::arg("timestamp_ns"))
        .def("mark_nack", &jc::CommandVerifier::mark_nack,
             py::arg("timestamp_ns"), py::arg("reason"))
        .def("mark_rejected", &jc::CommandVerifier::mark_rejected,
             py::arg("timestamp_ns"), py::arg("reason"))
        .def("mark_failed", &jc::CommandVerifier::mark_failed,
             py::arg("timestamp_ns"), py::arg("reason"))
        .def("is_timeout_due", &jc::CommandVerifier::is_timeout_due,
             py::arg("now_ns"))
        .def("reset", &jc::CommandVerifier::reset);
  }

   // -- Constants ----------------------------------------------------------
  auto consts = m.def_submodule("constants",
                                "Numerical thresholds (parity with Python).");
  consts.attr("QUAT_NORM_THRESHOLD") = jihad::constants::QUAT_NORM_THRESHOLD;
  consts.attr("VECTOR_NORM_THRESHOLD") =
      jihad::constants::VECTOR_NORM_THRESHOLD;
  consts.attr("CROSS_PRODUCT_THRESHOLD") =
      jihad::constants::CROSS_PRODUCT_THRESHOLD;
  consts.attr("G0") = jihad::constants::G0;
  consts.attr("PI") = jihad::constants::PI;

  // =======================================================================
  // Phase 10 — Template Validator (C1..C14 clauses)   (kept separate from
  // the Phase 12 block below so merges stay trivial)
  // @req SR-MIS-011 @req SR-DES-001
  // =======================================================================
  {
    namespace jt = jihad::templates;
    py::module_ mtpl = m.def_submodule("templates");

    py::enum_<jt::ClauseSeverity>(mtpl, "ClauseSeverity")
        .value("Info", jt::ClauseSeverity::Info)
        .value("Warning", jt::ClauseSeverity::Warning)
        .value("Error", jt::ClauseSeverity::Error);

    py::class_<jt::ClauseResult>(mtpl, "ClauseResult")
        .def_readonly("clause_id", &jt::ClauseResult::clause_id)
        .def_readonly("severity", &jt::ClauseResult::severity)
        .def_readonly("code", &jt::ClauseResult::code)
        .def_readonly("message", &jt::ClauseResult::message);

    py::class_<jt::TemplateValidationReport>(mtpl, "TemplateValidationReport")
        .def_readonly("results", &jt::TemplateValidationReport::results)
        .def_readonly("valid", &jt::TemplateValidationReport::valid)
        .def_readonly("error_count", &jt::TemplateValidationReport::error_count)
        .def_readonly("warning_count",
                      &jt::TemplateValidationReport::warning_count)
        .def_readonly("info_count", &jt::TemplateValidationReport::info_count);

    py::class_<jt::TemplateInput>(mtpl, "TemplateInput")
        .def(py::init<>())
        .def_readwrite("name", &jt::TemplateInput::name)
        .def_readwrite("family", &jt::TemplateInput::family)
        .def_readwrite("stages", &jt::TemplateInput::stages)
        .def_readwrite("mass_dry", &jt::TemplateInput::mass_dry)
        .def_readwrite("mass_propellant", &jt::TemplateInput::mass_propellant)
        .def_readwrite("Ixx_full", &jt::TemplateInput::Ixx_full)
        .def_readwrite("Iyy_full", &jt::TemplateInput::Iyy_full)
        .def_readwrite("Izz_full", &jt::TemplateInput::Izz_full)
        .def_readwrite("Ixy_full", &jt::TemplateInput::Ixy_full)
        .def_readwrite("Ixz_full", &jt::TemplateInput::Ixz_full)
        .def_readwrite("Iyz_full", &jt::TemplateInput::Iyz_full)
        .def_readwrite("Ixx_empty", &jt::TemplateInput::Ixx_empty)
        .def_readwrite("Iyy_empty", &jt::TemplateInput::Iyy_empty)
        .def_readwrite("Izz_empty", &jt::TemplateInput::Izz_empty)
        .def_readwrite("xcg_full", &jt::TemplateInput::xcg_full)
        .def_readwrite("xcg_empty", &jt::TemplateInput::xcg_empty)
        .def_readwrite("S_ref", &jt::TemplateInput::S_ref)
        .def_readwrite("L_ref", &jt::TemplateInput::L_ref)
        .def_readwrite("D_body", &jt::TemplateInput::D_body)
        .def_readwrite("xcp_full", &jt::TemplateInput::xcp_full)
        .def_readwrite("xcp_empty", &jt::TemplateInput::xcp_empty)
        .def_readwrite("thrust_times_s", &jt::TemplateInput::thrust_times_s)
        .def_readwrite("thrust_newton", &jt::TemplateInput::thrust_newton)
        .def_readwrite("burn_time_s", &jt::TemplateInput::burn_time_s)
        .def_readwrite("fin_count", &jt::TemplateInput::fin_count)
        .def_readwrite("actuator_count", &jt::TemplateInput::actuator_count)
        .def_readwrite("loop_rate_hz", &jt::TemplateInput::loop_rate_hz)
        .def_readwrite("dt_sim_s", &jt::TemplateInput::dt_sim_s)
        .def_readwrite("duration_s", &jt::TemplateInput::duration_s)
        .def_readwrite("frame_ned_declared",
                       &jt::TemplateInput::frame_ned_declared)
        .def_readwrite("frame_body_declared",
                       &jt::TemplateInput::frame_body_declared)
        .def_readwrite("seeker_enabled", &jt::TemplateInput::seeker_enabled)
        .def_readwrite("seeker_kind", &jt::TemplateInput::seeker_kind);

    mtpl.def("validate_template", &jt::validate_template, py::arg("input"));
  }

  // =======================================================================
  // Phase 11 — Unified Flight Log (101-col CSV writer)
  // @req SR-LOG-001 @req SR-CTRL-007 @req SR-VER-010
  // =======================================================================
  {
    namespace jio = jihad::io;
    py::module_ mio = m.def_submodule("io");

    mio.attr("kFlightLogColumnCount") = jio::kFlightLogColumnCount;
    mio.def("flight_log_column_names", []() {
      const auto &names = jio::flight_log_column_names();
      std::vector<std::string> out;
      out.reserve(names.size());
      for (const auto &n : names)
        out.emplace_back(std::string(n));
      return out;
    });

    py::class_<jio::FlightLogRow>(mio, "FlightLogRow")
        .def(py::init<>())
        .def_readwrite("t", &jio::FlightLogRow::t)
        .def_property(
            "pos_ned",
            [](const jio::FlightLogRow &r) -> jihad::Vector3 {
              return r.pos_ned;
            },
            [](jio::FlightLogRow &r,
               const Eigen::Ref<const jihad::Vector3> &v) { r.pos_ned = v; })
        .def_property(
            "vel_ned",
            [](const jio::FlightLogRow &r) -> jihad::Vector3 {
              return r.vel_ned;
            },
            [](jio::FlightLogRow &r,
               const Eigen::Ref<const jihad::Vector3> &v) { r.vel_ned = v; })
        .def_property(
            "quat",
            [](const jio::FlightLogRow &r) -> jihad::Vector4 { return r.quat; },
            [](jio::FlightLogRow &r,
               const Eigen::Ref<const jihad::Vector4> &v) { r.quat = v; })
        .def_property(
            "omega_body",
            [](const jio::FlightLogRow &r) -> jihad::Vector3 {
              return r.omega_body;
            },
            [](jio::FlightLogRow &r,
               const Eigen::Ref<const jihad::Vector3> &v) { r.omega_body = v; })
        .def_readwrite("mass", &jio::FlightLogRow::mass)
        .def_readwrite("propellant_remaining",
                       &jio::FlightLogRow::propellant_remaining)
        .def_readwrite("altitude", &jio::FlightLogRow::altitude)
        .def_readwrite("mach", &jio::FlightLogRow::mach)
        .def_readwrite("dynamic_pressure", &jio::FlightLogRow::dynamic_pressure)
        .def_readwrite("density", &jio::FlightLogRow::density)
        .def_readwrite("temperature", &jio::FlightLogRow::temperature)
        .def_readwrite("speed_of_sound", &jio::FlightLogRow::speed_of_sound)
        .def_readwrite("pressure", &jio::FlightLogRow::pressure)
        .def_readwrite("alpha", &jio::FlightLogRow::alpha)
        .def_readwrite("beta", &jio::FlightLogRow::beta)
        .def_readwrite("CA", &jio::FlightLogRow::CA)
        .def_readwrite("CN", &jio::FlightLogRow::CN)
        .def_readwrite("CM", &jio::FlightLogRow::CM)
        .def_property(
            "force_body",
            [](const jio::FlightLogRow &r) -> jihad::Vector3 {
              return r.force_body;
            },
            [](jio::FlightLogRow &r,
               const Eigen::Ref<const jihad::Vector3> &v) { r.force_body = v; })
        .def_property(
            "moment_body",
            [](const jio::FlightLogRow &r) -> jihad::Vector3 {
              return r.moment_body;
            },
            [](jio::FlightLogRow &r,
               const Eigen::Ref<const jihad::Vector3> &v) {
              r.moment_body = v;
            })
        .def_readwrite("thrust", &jio::FlightLogRow::thrust)
        .def_readwrite("mass_flow", &jio::FlightLogRow::mass_flow)
        .def_readwrite("motor_on", &jio::FlightLogRow::motor_on)
        .def_property(
            "fin_cmd",
            [](const jio::FlightLogRow &r) -> jihad::Vector4 {
              return r.fin_cmd;
            },
            [](jio::FlightLogRow &r,
               const Eigen::Ref<const jihad::Vector4> &v) { r.fin_cmd = v; })
        .def_property(
            "fin_actual",
            [](const jio::FlightLogRow &r) -> jihad::Vector4 {
              return r.fin_actual;
            },
            [](jio::FlightLogRow &r,
               const Eigen::Ref<const jihad::Vector4> &v) { r.fin_actual = v; })
        .def_property(
            "fin_pos_saturated",
            [](const jio::FlightLogRow &r) {
              return std::vector<bool>(r.fin_pos_saturated.begin(),
                                       r.fin_pos_saturated.end());
            },
            [](jio::FlightLogRow &r, const std::vector<bool> &v) {
              if (v.size() != 4)
                throw std::invalid_argument(
                    "fin_pos_saturated requires 4 entries");
              for (int i = 0; i < 4; ++i)
                r.fin_pos_saturated[i] = v[i];
            })
        .def_property(
            "fin_rate_saturated",
            [](const jio::FlightLogRow &r) {
              return std::vector<bool>(r.fin_rate_saturated.begin(),
                                       r.fin_rate_saturated.end());
            },
            [](jio::FlightLogRow &r, const std::vector<bool> &v) {
              if (v.size() != 4)
                throw std::invalid_argument(
                    "fin_rate_saturated requires 4 entries");
              for (int i = 0; i < 4; ++i)
                r.fin_rate_saturated[i] = v[i];
            })
        .def_readwrite("any_saturated", &jio::FlightLogRow::any_saturated)
        .def_readwrite("motor_anomaly", &jio::FlightLogRow::motor_anomaly)
        .def_readwrite("flight_phase", &jio::FlightLogRow::flight_phase)
        .def_readwrite("guidance_mode", &jio::FlightLogRow::guidance_mode)
        .def_readwrite("autopilot_mode", &jio::FlightLogRow::autopilot_mode)
        .def_property(
            "attitude_error",
            [](const jio::FlightLogRow &r) -> jihad::Vector3 {
              return r.attitude_error;
            },
            [](jio::FlightLogRow &r,
               const Eigen::Ref<const jihad::Vector3> &v) {
              r.attitude_error = v;
            })
        .def_property(
            "moment_cmd",
            [](const jio::FlightLogRow &r) -> jihad::Vector3 {
              return r.moment_cmd;
            },
            [](jio::FlightLogRow &r,
               const Eigen::Ref<const jihad::Vector3> &v) { r.moment_cmd = v; })
        .def_property(
            "est_pos",
            [](const jio::FlightLogRow &r) -> jihad::Vector3 {
              return r.est_pos;
            },
            [](jio::FlightLogRow &r,
               const Eigen::Ref<const jihad::Vector3> &v) { r.est_pos = v; })
        .def_property(
            "est_vel",
            [](const jio::FlightLogRow &r) -> jihad::Vector3 {
              return r.est_vel;
            },
            [](jio::FlightLogRow &r,
               const Eigen::Ref<const jihad::Vector3> &v) { r.est_vel = v; })
        .def_property(
            "est_quat",
            [](const jio::FlightLogRow &r) -> jihad::Vector4 {
              return r.est_quat;
            },
            [](jio::FlightLogRow &r,
               const Eigen::Ref<const jihad::Vector4> &v) { r.est_quat = v; })
        .def_readwrite("estimator_type", &jio::FlightLogRow::estimator_type)
        .def_readwrite("imm_p_boost", &jio::FlightLogRow::imm_p_boost)
        .def_readwrite("imm_p_coast", &jio::FlightLogRow::imm_p_coast)
        .def_readwrite("imm_p_terminal", &jio::FlightLogRow::imm_p_terminal)
        .def_readwrite("wcet_us", &jio::FlightLogRow::wcet_us)
        .def_readwrite("loop_dt_actual_us",
                       &jio::FlightLogRow::loop_dt_actual_us)
        .def_readwrite("cpu_load_pct", &jio::FlightLogRow::cpu_load_pct)
        .def_readwrite("energy_total", &jio::FlightLogRow::energy_total)
        .def_readwrite("energy_kinetic", &jio::FlightLogRow::energy_kinetic)
        .def_readwrite("energy_potential", &jio::FlightLogRow::energy_potential)
        .def_readwrite("cg_x", &jio::FlightLogRow::cg_x)
        .def_readwrite("inertia_Ixx", &jio::FlightLogRow::inertia_Ixx)
        .def_readwrite("inertia_Iyy", &jio::FlightLogRow::inertia_Iyy)
        .def_readwrite("inertia_Izz", &jio::FlightLogRow::inertia_Izz);

    mio.def("from_sim_snapshot", &jio::from_sim_snapshot, py::arg("snapshot"));

    py::class_<jio::FlightLogWriter>(mio, "FlightLogWriter")
        .def(py::init<const std::string &>(), py::arg("path"))
        .def("append_row", &jio::FlightLogWriter::append_row, py::arg("row"))
        .def("close", &jio::FlightLogWriter::close)
        .def_property_readonly("row_count", &jio::FlightLogWriter::row_count);
  }

  // =======================================================================
  // Phase 12 — MHE + IMM + EstimatorChain   (appended at the bottom to keep
  // merges trivial when parallel work extends the file with other submodules)
  // @req SR-NAV-004 @req SR-NAV-005 @req SR-NAV-006
  // =======================================================================
  {
    // Re-acquire the existing nav submodule by name (idempotent under
    // pybind11::def_submodule — returns the already-created module object).
    py::module_ mnav12 = m.def_submodule("nav");

    // ---- MHE types --------------------------------------------------
    py::class_<jihad::nav::MhePhysicalBounds>(mnav12, "MhePhysicalBounds")
        .def(py::init<>())
        .def_property(
            "max_position_dev",
            [](const jihad::nav::MhePhysicalBounds &b) -> jihad::Vector3 {
              return b.max_position_dev;
            },
            [](jihad::nav::MhePhysicalBounds &b,
               const Eigen::Ref<const jihad::Vector3> &v) {
              b.max_position_dev = v;
            })
        .def_property(
            "max_velocity",
            [](const jihad::nav::MhePhysicalBounds &b) -> jihad::Vector3 {
              return b.max_velocity;
            },
            [](jihad::nav::MhePhysicalBounds &b,
               const Eigen::Ref<const jihad::Vector3> &v) {
              b.max_velocity = v;
            })
        .def_property(
            "max_angular_rate",
            [](const jihad::nav::MhePhysicalBounds &b) -> jihad::Vector3 {
              return b.max_angular_rate;
            },
            [](jihad::nav::MhePhysicalBounds &b,
               const Eigen::Ref<const jihad::Vector3> &v) {
              b.max_angular_rate = v;
            })
        .def_property(
            "max_accel",
            [](const jihad::nav::MhePhysicalBounds &b) -> jihad::Vector3 {
              return b.max_accel;
            },
            [](jihad::nav::MhePhysicalBounds &b,
               const Eigen::Ref<const jihad::Vector3> &v) { b.max_accel = v; });

    py::class_<jihad::nav::MheConfig>(mnav12, "MheConfig")
        .def(py::init<>())
        .def_readwrite("horizon_length", &jihad::nav::MheConfig::horizon_length)
        .def_readwrite("w_prior", &jihad::nav::MheConfig::w_prior)
        .def_readwrite("w_process", &jihad::nav::MheConfig::w_process)
        .def_readwrite("w_measurement", &jihad::nav::MheConfig::w_measurement)
        .def_readwrite("max_iterations", &jihad::nav::MheConfig::max_iterations)
        .def_readwrite("gradient_tol", &jihad::nav::MheConfig::gradient_tol)
        .def_readwrite("gradient_step", &jihad::nav::MheConfig::gradient_step)
        .def_property(
            "gravity_ned",
            [](const jihad::nav::MheConfig &c) -> jihad::Vector3 {
              return c.gravity_ned;
            },
            [](jihad::nav::MheConfig &c,
               const Eigen::Ref<const jihad::Vector3> &v) {
              c.gravity_ned = v;
            })
        .def_readwrite("bounds", &jihad::nav::MheConfig::bounds);

    py::class_<jihad::nav::MheHorizonNode>(mnav12, "MheHorizonNode")
        .def(py::init<>())
        .def_property(
            "position",
            [](const jihad::nav::MheHorizonNode &n) -> jihad::Vector3 {
              return n.position;
            },
            [](jihad::nav::MheHorizonNode &n,
               const Eigen::Ref<const jihad::Vector3> &v) { n.position = v; })
        .def_property(
            "velocity",
            [](const jihad::nav::MheHorizonNode &n) -> jihad::Vector3 {
              return n.velocity;
            },
            [](jihad::nav::MheHorizonNode &n,
               const Eigen::Ref<const jihad::Vector3> &v) { n.velocity = v; })
        .def_property(
            "attitude",
            [](const jihad::nav::MheHorizonNode &n) -> jihad::Vector4 {
              return n.attitude;
            },
            [](jihad::nav::MheHorizonNode &n,
               const Eigen::Ref<const jihad::Vector4> &v) { n.attitude = v; })
        .def_property(
            "accel_body",
            [](const jihad::nav::MheHorizonNode &n) -> jihad::Vector3 {
              return n.accel_body;
            },
            [](jihad::nav::MheHorizonNode &n,
               const Eigen::Ref<const jihad::Vector3> &v) { n.accel_body = v; })
        .def_property(
            "gyro_body",
            [](const jihad::nav::MheHorizonNode &n) -> jihad::Vector3 {
              return n.gyro_body;
            },
            [](jihad::nav::MheHorizonNode &n,
               const Eigen::Ref<const jihad::Vector3> &v) { n.gyro_body = v; })
        .def_readwrite("dt", &jihad::nav::MheHorizonNode::dt)
        .def_readwrite("has_gps", &jihad::nav::MheHorizonNode::has_gps)
        .def_property(
            "gps_position",
            [](const jihad::nav::MheHorizonNode &n) -> jihad::Vector3 {
              return n.gps_position;
            },
            [](jihad::nav::MheHorizonNode &n,
               const Eigen::Ref<const jihad::Vector3> &v) {
              n.gps_position = v;
            })
        .def_property(
            "gps_velocity",
            [](const jihad::nav::MheHorizonNode &n) -> jihad::Vector3 {
              return n.gps_velocity;
            },
            [](jihad::nav::MheHorizonNode &n,
               const Eigen::Ref<const jihad::Vector3> &v) {
              n.gps_velocity = v;
            });

    py::class_<jihad::nav::MheDiagnostics>(mnav12, "MheDiagnostics")
        .def_readonly("last_iterations",
                      &jihad::nav::MheDiagnostics::last_iterations)
        .def_readonly("last_max_gradient",
                      &jihad::nav::MheDiagnostics::last_max_gradient)
        .def_readonly("horizon_size", &jihad::nav::MheDiagnostics::horizon_size)
        .def_readonly("converged", &jihad::nav::MheDiagnostics::converged);

    py::class_<jihad::nav::Mhe>(mnav12, "Mhe")
        .def(py::init<jihad::nav::MheConfig>(),
             py::arg("cfg") = jihad::nav::MheConfig{})
        .def("initialize", &jihad::nav::Mhe::initialize)
        .def("set_horizon_length", &jihad::nav::Mhe::set_horizon_length,
             py::arg("n"))
        .def("set_physical_bounds", &jihad::nav::Mhe::set_physical_bounds,
             py::arg("bounds"))
        .def("set_prior_source", &jihad::nav::Mhe::set_prior_source,
             py::arg("eskf").none(true), py::keep_alive<1, 2>())
        .def(
            "add_measurement",
            [](jihad::nav::Mhe &mhe, const jihad::nav::ImuSample &imu,
               double dt, const jihad::nav::GpsMeas *gps) {
              mhe.add_measurement(imu, dt, gps);
            },
            py::arg("imu"), py::arg("dt"), py::arg("gps") = nullptr)
        .def("estimate",
             [](jihad::nav::Mhe &mhe) -> jihad::nav::NavStateInternal {
               jihad::nav::NavStateInternal out;
               mhe.estimate(out);
               return out;
             })
        .def("config", [](const jihad::nav::Mhe &m) { return m.config(); })
        .def("diagnostics",
             [](const jihad::nav::Mhe &m) { return m.diagnostics(); })
        .def("horizon_size", &jihad::nav::Mhe::horizon_size);

    // ---- IMM (J-12.4) -----------------------------------------------
    // Interacting Multiple Model filter — N parallel Ekf15 instances
    // each tagged with a phase, with a Markov transition matrix Π
    // defining mode-switch probabilities per cycle.
    py::class_<jihad::nav::ImmConfig>(mnav12, "ImmConfig")
        .def(py::init<>())
        .def_readwrite("gps_pos_sigma_default",
                       &jihad::nav::ImmConfig::gps_pos_sigma_default)
        .def_readwrite("gps_vel_sigma_default",
                       &jihad::nav::ImmConfig::gps_vel_sigma_default)
        .def_readwrite("prob_floor", &jihad::nav::ImmConfig::prob_floor)
        .def_readwrite("log_likelihood_clip",
                       &jihad::nav::ImmConfig::log_likelihood_clip);

    py::class_<jihad::nav::ImmDiagnostics>(mnav12, "ImmDiagnostics")
        .def_readonly("num_modes", &jihad::nav::ImmDiagnostics::num_modes)
        .def_readonly("most_likely_index",
                      &jihad::nav::ImmDiagnostics::most_likely_index)
        .def_readonly("most_likely_prob",
                      &jihad::nav::ImmDiagnostics::most_likely_prob)
        .def_readonly("last_total_likelihood",
                      &jihad::nav::ImmDiagnostics::last_total_likelihood)
        .def_readonly("interacted_this_cycle",
                      &jihad::nav::ImmDiagnostics::interacted_this_cycle);

    // ``ImmMode`` owns a ``unique_ptr<Ekf15>`` so it is non-copyable.
    // We only expose read-only accessors — callers create modes via
    // ``Imm.add_mode`` and inspect them via ``Imm.mode(i)``.
    py::class_<jihad::nav::ImmMode>(mnav12, "ImmMode")
        .def_readonly("name", &jihad::nav::ImmMode::name)
        .def_readonly("phase_tag", &jihad::nav::ImmMode::phase_tag)
        .def_readonly("probability", &jihad::nav::ImmMode::probability)
        .def_property_readonly(
            "filter",
            [](const jihad::nav::ImmMode &m) -> const jihad::nav::Ekf15 * {
              return m.filter.get();
            },
            py::return_value_policy::reference_internal);

    // ``Imm`` is move-only; bind with the default unique_ptr holder so
    // Python owns the instance. Construction path: create, ``add_mode``
    // per flight phase, then ``set_transition_matrix``.
    py::class_<jihad::nav::Imm>(mnav12, "Imm")
        .def(py::init<jihad::nav::ImmConfig>(),
             py::arg("cfg") = jihad::nav::ImmConfig{})
        .def(
            "add_mode",
            [](jihad::nav::Imm &imm, const std::string &name, int phase_tag,
               const jihad::nav::NavStateInternal &init_state,
               const Eigen::Ref<const jihad::nav::Covariance15> &init_cov,
               const jihad::nav::Ekf15Config &ekf_cfg) {
              imm.add_mode(name, phase_tag, init_state,
                           jihad::nav::Covariance15(init_cov), ekf_cfg);
            },
            py::arg("name"), py::arg("phase_tag"), py::arg("init_state"),
            py::arg("init_cov"), py::arg("ekf_cfg") = jihad::nav::Ekf15Config{})
        .def(
            "set_transition_matrix",
            [](jihad::nav::Imm &imm,
               const Eigen::Ref<const Eigen::MatrixXd> &Pi) {
              imm.set_transition_matrix(Eigen::MatrixXd(Pi));
            },
            py::arg("Pi"))
        .def("set_mode_probability", &jihad::nav::Imm::set_mode_probability,
             py::arg("idx"), py::arg("prob"))
        .def("normalize_probabilities",
             &jihad::nav::Imm::normalize_probabilities)
        .def("interact", &jihad::nav::Imm::interact)
        .def("predict", &jihad::nav::Imm::predict, py::arg("imu"))
        .def("update_gps", &jihad::nav::Imm::update_gps, py::arg("meas"))
        .def("update_baro", &jihad::nav::Imm::update_baro, py::arg("meas"))
        .def("combined_state", &jihad::nav::Imm::combined_state)
        .def("most_likely_index", &jihad::nav::Imm::most_likely_index)
        .def("most_likely_phase_tag", &jihad::nav::Imm::most_likely_phase_tag)
        .def("mode_probability", &jihad::nav::Imm::mode_probability,
             py::arg("idx"))
        .def("mode", &jihad::nav::Imm::mode, py::arg("idx"),
             py::return_value_policy::reference_internal)
        .def("num_modes", &jihad::nav::Imm::num_modes)
        .def("config", [](const jihad::nav::Imm &imm) { return imm.config(); })
        .def("diagnostics",
             [](const jihad::nav::Imm &imm) { return imm.diagnostics(); })
        .def("transition_matrix",
             [](const jihad::nav::Imm &imm) -> Eigen::MatrixXd {
               return imm.transition_matrix();
             })
        .def("mode_probabilities",
             [](const jihad::nav::Imm &imm) -> std::vector<double> {
               std::vector<double> out;
               out.reserve(static_cast<size_t>(imm.num_modes()));
               for (int i = 0; i < imm.num_modes(); ++i) {
                 out.push_back(imm.mode_probability(i));
               }
               return out;
             });
  }

  // ======================================================================
  // R3.2 — Algorithm Registry submodule (m13_py.algorithms)
  // @req SR-GNC-007
  // ======================================================================
  {
    // Force-link the registration TUs so static-init registrations run.
    jihad::gnc::force_link_algorithm_registrations();
    // Design-only truth/noisy oracles (truth_navigation.cpp) —
    // J-AUDIT-GREEN: moved out of the flight TU, anchored separately.
    jihad::gnc::force_link_truth_navigation_registrations();

    auto malgo = m.def_submodule(
        "algorithms",
        "Algorithm pluginization registry (R3.2). Discovers all "
        "registered GNC algorithms with metadata, DAL, capabilities, "
        "and param_schema. The UI fetches this via /api/algorithms/list.");

    // Helper: convert AlgorithmMetadata vector → list of Python dicts
    auto meta_to_list = [](const std::vector<jihad::gnc::AlgorithmMetadata>
                               &metas) {
      py::list result;
      for (const auto &meta : metas) {
        py::dict d;
        d["id"] = meta.id;
        d["display_name"] = meta.display_name;
        d["description"] = meta.description;
        d["reference"] = meta.reference;
        d["dal"] = jihad::gnc::dal_level_str(meta.dal);
        d["availability"] = jihad::gnc::availability_str(meta.availability);
        d["required_capabilities"] = meta.required_capabilities;
        d["applicable_phases"] = meta.applicable_phases;
        if (meta.guidance_output_domains.has_value()) {
          d["guidance_output_domains"] =
              jihad::gnc::AlgorithmMetadata::output_domain_names(
                  *meta.guidance_output_domains);
          d["guidance_output_domain"] =
              jihad::gnc::AlgorithmMetadata::legacy_output_domain_name(
                  *meta.guidance_output_domains);
          d["guidance_possible_output_domains"] =
              jihad::gnc::AlgorithmMetadata::output_domain_names(
                  *meta.guidance_output_domains);
          d["guidance_possible_output_domain"] =
              jihad::gnc::AlgorithmMetadata::legacy_output_domain_name(
                  *meta.guidance_output_domains);
        } else {
          d["guidance_output_domains"] = py::list();
          d["guidance_output_domain"] = py::none();
          d["guidance_possible_output_domains"] = py::list();
          d["guidance_possible_output_domain"] = py::none();
        }
        if (meta.guidance_output_composition.has_value()) {
          d["guidance_output_composition"] =
              jihad::gnc::guidance_output_composition_name(
                  *meta.guidance_output_composition);
        } else {
          d["guidance_output_composition"] = py::none();
        }
        if (meta.guidance_default_output_domains.has_value()) {
          d["guidance_default_output_domains"] =
              jihad::gnc::AlgorithmMetadata::output_domain_names(
                  *meta.guidance_default_output_domains);
          d["guidance_default_output_domain"] =
              jihad::gnc::AlgorithmMetadata::legacy_output_domain_name(
                  *meta.guidance_default_output_domains);
        } else {
          d["guidance_default_output_domains"] = py::list();
          d["guidance_default_output_domain"] = py::none();
        }
        if (meta.guidance_default_output_composition.has_value()) {
          d["guidance_default_output_composition"] =
              jihad::gnc::guidance_output_composition_name(
                  *meta.guidance_default_output_composition);
        } else {
          d["guidance_default_output_composition"] = py::none();
        }
        if (meta.guidance_reference_output_domain.has_value()) {
          d["guidance_reference_output_domains"] =
              jihad::gnc::AlgorithmMetadata::output_domain_names(
                  *meta.guidance_reference_output_domain);
          d["guidance_reference_output_domain"] =
              jihad::gnc::AlgorithmMetadata::legacy_output_domain_name(
                  *meta.guidance_reference_output_domain);
        } else {
          d["guidance_reference_output_domains"] = py::list();
          d["guidance_reference_output_domain"] = py::none();
        }
        if (meta.guidance_default_reference_output_domain.has_value()) {
          d["guidance_default_reference_output_domains"] =
              jihad::gnc::AlgorithmMetadata::output_domain_names(
                  *meta.guidance_default_reference_output_domain);
          d["guidance_default_reference_output_domain"] =
              jihad::gnc::AlgorithmMetadata::legacy_output_domain_name(
                  *meta.guidance_default_reference_output_domain);
        } else {
          d["guidance_default_reference_output_domains"] = py::list();
          d["guidance_default_reference_output_domain"] = py::none();
        }
        if (meta.guidance_reference_role.has_value()) {
          d["guidance_reference_role"] =
              jihad::gnc::guidance_reference_role_name(
                  *meta.guidance_reference_role);
        } else {
          d["guidance_reference_role"] = py::none();
        }
        if (meta.guidance_reference_epoch.has_value()) {
          d["guidance_reference_epoch"] =
              jihad::gnc::AlgorithmMetadata::reference_epoch_name(
                  *meta.guidance_reference_epoch);
        } else {
          d["guidance_reference_epoch"] = py::none();
        }
        if (meta.guidance_preactivation_policy.has_value()) {
          d["guidance_preactivation_policy"] =
              jihad::gnc::AlgorithmMetadata::preactivation_policy_name(
                  *meta.guidance_preactivation_policy);
        } else {
          d["guidance_preactivation_policy"] = py::none();
        }
        if (meta.guidance_reset_policy.has_value()) {
          d["guidance_reset_policy"] =
              jihad::gnc::AlgorithmMetadata::reset_policy_name(
                  *meta.guidance_reset_policy);
        } else {
          d["guidance_reset_policy"] = py::none();
        }
        if (meta.guidance_required_inputs.has_value()) {
          d["guidance_required_inputs"] =
              jihad::gnc::AlgorithmMetadata::guidance_required_input_names(
                  *meta.guidance_required_inputs);
        } else {
          d["guidance_required_inputs"] = py::list();
        }
        if (meta.control_guidance_input_domains.has_value()) {
          d["control_guidance_input_domains"] =
              jihad::gnc::AlgorithmMetadata::output_domain_names(
                  *meta.control_guidance_input_domains);
          d["control_guidance_input_domain"] =
              jihad::gnc::AlgorithmMetadata::legacy_output_domain_name(
                  *meta.control_guidance_input_domains);
        } else {
          d["control_guidance_input_domains"] = py::list();
          d["control_guidance_input_domain"] = py::none();
        }
        d["control_guidance_input_priority"] =
            jihad::gnc::AlgorithmMetadata::output_priority_names(
                meta.control_guidance_input_priority);
        if (meta.control_default_guidance_input_domains.has_value()) {
          d["control_default_guidance_input_domains"] =
              jihad::gnc::AlgorithmMetadata::output_domain_names(
                  *meta.control_default_guidance_input_domains);
          d["control_default_guidance_input_domain"] =
              jihad::gnc::AlgorithmMetadata::legacy_output_domain_name(
                  *meta.control_default_guidance_input_domains);
        } else {
          d["control_default_guidance_input_domains"] = py::list();
          d["control_default_guidance_input_domain"] = py::none();
        }
        if (meta.control_guidance_compound_input_domains.has_value()) {
          d["control_guidance_compound_input_domains"] =
              jihad::gnc::AlgorithmMetadata::output_domain_names(
                  *meta.control_guidance_compound_input_domains);
        } else {
          d["control_guidance_compound_input_domains"] = py::list();
        }
        if (meta.control_default_guidance_compound_input_domains.has_value()) {
          d["control_default_guidance_compound_input_domains"] =
              jihad::gnc::AlgorithmMetadata::output_domain_names(
                  *meta.control_default_guidance_compound_input_domains);
        } else {
          d["control_default_guidance_compound_input_domains"] = py::list();
        }
        d["normative_quantities"] = meta.normative_quantities;
        // param_schema → Python dict via JSON string round-trip
        d["param_schema"] =
            py::module_::import("json").attr("loads")(meta.param_schema.dump());
        result.append(d);
      }
      return result;
    };

    malgo.def(
        "list_guidance",
        [meta_to_list]() {
          return meta_to_list(jihad::gnc::guidance_registry().list());
        },
        "List all registered guidance algorithms.");

    malgo.def(
        "list_control",
        [meta_to_list]() {
          return meta_to_list(jihad::gnc::control_registry().list());
        },
        "List all registered control algorithms.");

    malgo.def(
        "list_navigation",
        [meta_to_list]() {
          return meta_to_list(jihad::gnc::navigation_registry().list());
        },
        "List all registered navigation algorithms.");

    malgo.def(
        "list_allocation",
        [meta_to_list]() {
          return meta_to_list(jihad::gnc::allocation_registry().list());
        },
        "List all registered allocation algorithms.");

    malgo.def(
        "list_all",
        [meta_to_list]() {
          py::dict result;
          result["guidance"] =
              meta_to_list(jihad::gnc::guidance_registry().list());
          result["control"] =
              meta_to_list(jihad::gnc::control_registry().list());
          result["navigation"] =
              meta_to_list(jihad::gnc::navigation_registry().list());
          result["allocation"] =
              meta_to_list(jihad::gnc::allocation_registry().list());
          return result;
        },
        "List all algorithms across all four kinds.");

    malgo.def(
        "filter_guidance",
        [meta_to_list](std::vector<std::string> caps) {
          return meta_to_list(
              jihad::gnc::guidance_registry().filter_by_capabilities(caps));
        },
        py::arg("capabilities"),
        "List guidance algorithms compatible with given capabilities.");

    malgo.def(
        "filter_control",
        [meta_to_list](std::vector<std::string> caps) {
          return meta_to_list(
              jihad::gnc::control_registry().filter_by_capabilities(caps));
        },
        py::arg("capabilities"),
        "List control algorithms compatible with given capabilities.");

    malgo.def(
        "filter_allocation",
        [meta_to_list](std::vector<std::string> caps) {
          return meta_to_list(
              jihad::gnc::allocation_registry().filter_by_capabilities(caps));
        },
        py::arg("capabilities"),
        "List allocation algorithms compatible with given capabilities.");

    malgo.def(
        "get_schema",
        [](const std::string &kind, const std::string &id) {
          nlohmann::json schema;
          if (kind == "guidance")
            schema = jihad::gnc::guidance_registry().get_schema(id);
          else if (kind == "control")
            schema = jihad::gnc::control_registry().get_schema(id);
          else if (kind == "navigation")
            schema = jihad::gnc::navigation_registry().get_schema(id);
          else if (kind == "allocation")
            schema = jihad::gnc::allocation_registry().get_schema(id);
          else
            throw std::runtime_error("unknown kind: " + kind);
          return py::module_::import("json").attr("loads")(schema.dump());
        },
        py::arg("kind"), py::arg("id"),
        "Get the JSON Schema for a specific algorithm's config parameters.");

    malgo.def(
        "registry_sizes",
        []() {
          py::dict d;
          d["guidance"] = jihad::gnc::guidance_registry().size();
          d["control"] = jihad::gnc::control_registry().size();
          d["navigation"] = jihad::gnc::navigation_registry().size();
          d["allocation"] = jihad::gnc::allocation_registry().size();
          return d;
        },
        "Return the count of registered algorithms per kind.");
  }

  // ======================================================================
  // R7.21 — Launcher pluginization registry submodule
  //   jihad_py.launchers.* — discovers ILauncherModel implementations
  //
  // Mirrors the gnc/algorithms registry pattern (registry.hpp + factory).
  // The wizard endpoint (/api/launchers/list) fetches the list and the
  // Page 2.3 picker renders the 10 cards. `create()` returns a
  // unique_ptr<ILauncherModel> the simulator owns.
  //
  // @req SR-LAUNCH-REG-001 SR-LAUNCH-FREEBODY-001
  // ======================================================================
  {
    // Force-link the registrations TU so the static-init in
    // `launcher_registrations.cpp` runs and populates the singleton —
    // same trick as the gnc registry above.
    jihad::sim::launchers::force_link_launcher_registrations();

    auto mlauncher = m.def_submodule(
        "launchers",
        "Launcher pluginization registry (R7.21). Discovers all "
        "registered ILauncherModel archetypes (free_body, rail, tube, "
        "soft_tube, canister_vls, silo, tel, tower, aircraft_pylon, "
        "aircraft_rail) with metadata, DAL, and param_schema. The UI "
        "fetches this via /api/launchers/list.");

    // Helper: convert AlgorithmMetadata vector → list of Python dicts
    // (same shape as the algorithms helper above so the wizard can use
    // identical client code for both).
    auto launcher_meta_to_list =
        [](const std::vector<jihad::gnc::AlgorithmMetadata> &metas) {
          py::list result;
          for (const auto &meta : metas) {
            py::dict d;
            d["id"] = meta.id;
            d["display_name"] = meta.display_name;
            d["description"] = meta.description;
            d["reference"] = meta.reference;
            d["dal"] = jihad::gnc::dal_level_str(meta.dal);
            d["availability"] = jihad::gnc::availability_str(meta.availability);
            d["required_capabilities"] = meta.required_capabilities;
            d["applicable_phases"] = meta.applicable_phases;
            // J-LAUNCH-MODE-SSOT — surface the launch-mode compatibility
            // so /api/launchers is the single source for the Stage 2.3
            // mode→archetype picker (web no longer hand-maintains it).
            d["applicable_launch_modes"] = meta.applicable_launch_modes;
            d["param_schema"] = py::module_::import("json").attr("loads")(
                meta.param_schema.dump());
            result.append(d);
          }
          return result;
        };

    mlauncher.def(
        "list",
        [launcher_meta_to_list]() {
          return launcher_meta_to_list(
              jihad::sim::launchers::launcher_registry().list());
        },
        "List all registered launcher archetypes with metadata.");

    mlauncher.def(
        "has",
        [](const std::string &id) {
          return jihad::sim::launchers::launcher_registry().has(id);
        },
        py::arg("id"), "Check if a launcher archetype id is registered.");

    mlauncher.def(
        "get_schema",
        [](const std::string &id) {
          auto schema =
              jihad::sim::launchers::launcher_registry().get_schema(id);
          return py::module_::import("json").attr("loads")(schema.dump());
        },
        py::arg("id"),
        "Get the JSON Schema for a launcher's config parameters.");

    mlauncher.def(
        "registry_size",
        []() { return jihad::sim::launchers::launcher_registry().size(); },
        "Return the count of registered launcher archetypes.");

    // `create(id, cfg)` factory — the wizard payload turns into a JSON
    // dict here. We accept either an empty dict or per-archetype params
    // (rail length, tube diameter, eject velocity, etc., from
    // J-R7.21.4..12). Returns a `LauncherHandle` lightweight wrapper
    // that exposes the read-only diagnostic surface of `ILauncherModel`.
    // (Full step()/initialize() interaction stays C++-only — Track B
    // discipline: the closed-loop runner owns the launcher in C++.)
    py::class_<jihad::sim::launchers::ILauncherModel,
               std::unique_ptr<jihad::sim::launchers::ILauncherModel>>(
        mlauncher, "LauncherHandle")
        .def(
            "archetype_id",
            [](const jihad::sim::launchers::ILauncherModel &self) {
              return std::string(self.archetype_id());
            },
            "Canonical taxonomy id (e.g. 'free_body', 'rail').")
        .def(
            "status",
            [](const jihad::sim::launchers::ILauncherModel &self) {
              auto s = self.status();
              py::dict d;
              d["phase"] = jihad::sim::launchers::lifecycle_phase_str(s.phase);
              d["t_phase_start_s"] = s.t_phase_start_s;
              d["t_in_phase_s"] = s.t_in_phase_s;
              d["is_attached"] = s.is_attached;
              d["is_releasing"] = s.is_releasing;
              return d;
            },
            "Current launcher status (read-only diagnostic).")
        .def(
            "release_trigger",
            [](const jihad::sim::launchers::ILauncherModel &self) {
              const auto &t = self.release_trigger();
              py::dict d;
              d["kind"] = jihad::sim::launchers::trigger_kind_str(t.kind);
              d["threshold"] = t.threshold;
              d["fallback_time_s"] = t.fallback_time_s;
              return d;
            },
            "Configured release trigger (kind + threshold + fallback).")
        .def(
            "release_metrics",
            [](const jihad::sim::launchers::ILauncherModel &self) {
              auto m = self.release_metrics();
              py::dict d;
              d["exit_velocity_mps"] = m.exit_velocity_mps;
              d["tip_off_omega_rad_s"] = m.tip_off_omega_rad_s;
              d["initial_dispersion_cep_m"] = m.initial_dispersion_cep_m;
              d["release_time_s"] = m.release_time_s;
              return d;
            },
            "Launcher release metrics (4 scalars per SR-LAUNCH-METRICS-001).");

    mlauncher.def(
        "create",
        [](const std::string &id, py::object cfg) {
          nlohmann::json json_cfg;
          if (!cfg.is_none()) {
            auto json_str = py::module_::import("json")
                                .attr("dumps")(cfg)
                                .cast<std::string>();
            json_cfg = nlohmann::json::parse(json_str);
          } else {
            json_cfg = nlohmann::json::object();
          }
          return jihad::sim::launchers::launcher_registry().create(id,
                                                                   json_cfg);
        },
        py::arg("id"), py::arg("cfg") = py::none(),
        "Create a launcher instance by id. Throws on unknown id.");
  }

  // ======================================================================
  // R3.15.3 — Mission Database (MDB) C++ runtime registry submodule
  //   jihad_py.mdb.* — distinct from m13_py.mdb (Python-native catalog)
  //
  // Exposed for parity testing and for Python tooling that wants to call
  // the C++ validator. The Python catalog at m13_py.mdb is the canonical
  // entry point; this submodule is the C++ mirror.
  // @req SR-MDB-001 @req SR-MDB-004 @req SR-MDB-006
  // ======================================================================
  {
    auto mmdb = m.def_submodule(
        "mdb", "Mission Database (MDB) C++ runtime — codegen-frozen catalog of "
               "telemetry parameters and commands. Mirrors m13_py.mdb.");

    // ---- Translate C++ exceptions to Python -----------------------------
    py::register_exception<jihad::mdb::MdbLookupError>(mmdb, "MdbLookupError",
                                                       PyExc_KeyError);
    py::register_exception<jihad::mdb::MdbValidationError>(
        mmdb, "MdbValidationError", PyExc_ValueError);

    // ---- ParameterMeta dataclass-like binding ---------------------------
    py::class_<jihad::mdb::ParameterMeta>(mmdb, "ParameterMeta")
        .def_property_readonly("name",
                               [](jihad::mdb::ParameterMeta const &p) {
                                 return std::string(p.name);
                               })
        .def_property_readonly("type",
                               [](jihad::mdb::ParameterMeta const &p) {
                                 return std::string(p.type);
                               })
        .def_property_readonly("unit",
                               [](jihad::mdb::ParameterMeta const &p) {
                                 return std::string(p.unit);
                               })
        .def_property_readonly(
            "range",
            [](jihad::mdb::ParameterMeta const &p) -> py::object {
              if (!p.has_range)
                return py::none();
              return py::make_tuple(p.range_min, p.range_max);
            })
        .def_property_readonly("dal",
                               [](jihad::mdb::ParameterMeta const &p) {
                                 return std::string(1, p.dal);
                               })
        .def_property_readonly("category",
                               [](jihad::mdb::ParameterMeta const &p) {
                                 return std::string(p.category);
                               })
        .def_property_readonly(
            "rate_hz",
            [](jihad::mdb::ParameterMeta const &p) { return p.rate_hz; })
        .def_property_readonly("description_en",
                               [](jihad::mdb::ParameterMeta const &p) {
                                 return std::string(p.description_en);
                               })
        .def_property_readonly("description_ar",
                               [](jihad::mdb::ParameterMeta const &p) {
                                 return std::string(p.description_ar);
                               });

    // ---- CommandMeta binding -------------------------------------------
    py::class_<jihad::mdb::CommandMeta>(mmdb, "CommandMeta")
        .def_property_readonly("name",
                               [](jihad::mdb::CommandMeta const &c) {
                                 return std::string(c.name);
                               })
        .def_property_readonly("verification_required",
                               [](jihad::mdb::CommandMeta const &c) {
                                 return c.verification_required;
                               })
        .def_property_readonly("dal",
                               [](jihad::mdb::CommandMeta const &c) {
                                 return std::string(1, c.dal);
                               })
        .def_property_readonly("description_en",
                               [](jihad::mdb::CommandMeta const &c) {
                                 return std::string(c.description_en);
                               })
        .def_property_readonly("description_ar",
                               [](jihad::mdb::CommandMeta const &c) {
                                 return std::string(c.description_ar);
                               });

    // ---- ComponentMeta binding (R3.15.7-ext-2) -------------------------
    py::class_<jihad::mdb::ComponentMeta>(mmdb, "ComponentMeta")
        .def_property_readonly("id",
                               [](jihad::mdb::ComponentMeta const &c) {
                                 return std::string(c.id);
                               })
        .def_property_readonly("kind",
                               [](jihad::mdb::ComponentMeta const &c) {
                                 return std::string(c.kind);
                               })
        .def_property_readonly("label",
                               [](jihad::mdb::ComponentMeta const &c) {
                                 return std::string(c.label);
                               })
        .def_property_readonly("dal",
                               [](jihad::mdb::ComponentMeta const &c) {
                                 return std::string(1, c.dal);
                               })
        .def_property_readonly("description_en",
                               [](jihad::mdb::ComponentMeta const &c) {
                                 return std::string(c.description_en);
                               })
        .def_property_readonly("description_ar",
                               [](jihad::mdb::ComponentMeta const &c) {
                                 return std::string(c.description_ar);
                               })
        .def_property_readonly(
            "srs_refs",
            // R3.15.7-ext-3 — resolve the flat kSrsRefs slice.
            [](jihad::mdb::ComponentMeta const &c) {
              std::vector<std::string> out;
              out.reserve(c.srs_refs_count);
              for (std::size_t i = 0; i < c.srs_refs_count; ++i) {
                out.emplace_back(
                    jihad::mdb::generated::kSrsRefs[c.srs_refs_offset + i]);
              }
              return out;
            });

    // ---- Module-level functions (singleton-backed) ----------------------
    mmdb.def(
        "schema_sha256",
        []() {
          return std::string(
              jihad::mdb::MdbRegistry::instance().schema_sha256());
        },
        "Return the SHA-256 of the MDB.yaml that produced this catalog.");

    mmdb.def(
        "schema_version",
        []() {
          auto const &r = jihad::mdb::MdbRegistry::instance();
          return py::make_tuple(r.schema_major(), r.schema_minor(),
                                r.schema_patch());
        },
        "Return the (major, minor, patch) MDB schema version.");

    mmdb.def("parameter_count", []() {
      return jihad::mdb::MdbRegistry::instance().parameter_count();
    });
    mmdb.def("command_count", []() {
      return jihad::mdb::MdbRegistry::instance().command_count();
    });

    mmdb.def(
        "has_parameter",
        [](std::string const &name) {
          return jihad::mdb::MdbRegistry::instance().has_parameter(name);
        },
        py::arg("name"));
    mmdb.def(
        "has_command",
        [](std::string const &name) {
          return jihad::mdb::MdbRegistry::instance().has_command(name);
        },
        py::arg("name"));

    mmdb.def(
        "get_parameter",
        [](std::string const &name) {
          // Return by value (copy of the constexpr struct) so Python owns it.
          return jihad::mdb::MdbRegistry::instance().get_parameter(name);
        },
        py::arg("name"), py::return_value_policy::copy,
        "Return ParameterMeta for `name`; raises MdbLookupError if unknown.");

    mmdb.def(
        "get_command",
        [](std::string const &name) {
          return jihad::mdb::MdbRegistry::instance().get_command(name);
        },
        py::arg("name"), py::return_value_policy::copy,
        "Return CommandMeta for `name`; raises MdbLookupError if unknown.");

    mmdb.def("parameter_names", []() {
      auto const &r = jihad::mdb::MdbRegistry::instance();
      std::vector<std::string> out;
      out.reserve(r.parameter_count());
      for (auto sv : r.parameter_names())
        out.emplace_back(sv);
      return out;
    });

    mmdb.def(
        "parameter_names_in_category",
        [](std::string const &cat) {
          auto const &r = jihad::mdb::MdbRegistry::instance();
          std::vector<std::string> out;
          for (auto sv : r.parameter_names_in_category(cat))
            out.emplace_back(sv);
          return out;
        },
        py::arg("category"));

    mmdb.def("categories", []() {
      auto const &r = jihad::mdb::MdbRegistry::instance();
      std::vector<std::string> out;
      for (auto sv : r.categories())
        out.emplace_back(sv);
      return out;
    });

    mmdb.def("command_names", []() {
      auto const &r = jihad::mdb::MdbRegistry::instance();
      std::vector<std::string> out;
      out.reserve(r.command_count());
      for (auto sv : r.command_names())
        out.emplace_back(sv);
      return out;
    });

    mmdb.def(
        "is_in_range",
        [](std::string const &name, double value) {
          return jihad::mdb::MdbRegistry::instance().is_in_range(name, value);
        },
        py::arg("name"), py::arg("value"));

    mmdb.def(
        "validate_double",
        [](std::string const &name, double value) {
          jihad::mdb::MdbRegistry::instance().validate_double(name, value);
        },
        py::arg("name"), py::arg("value"),
        "Validate `value` against MDB range; raises MdbValidationError on "
        "failure.");

    mmdb.def(
        "validate_int",
        [](std::string const &name, std::int64_t value) {
          jihad::mdb::MdbRegistry::instance().validate_int(name, value);
        },
        py::arg("name"), py::arg("value"));

    // ---- Components (R3.15.7-ext-2) ------------------------------------
    mmdb.def("component_count", []() {
      return jihad::mdb::MdbRegistry::instance().component_count();
    });

    mmdb.def(
        "has_component",
        [](std::string const &id) {
          return jihad::mdb::MdbRegistry::instance().has_component(id);
        },
        py::arg("id"));

    mmdb.def(
        "get_component",
        [](std::string const &id) {
          return jihad::mdb::MdbRegistry::instance().get_component(id);
        },
        py::arg("id"), py::return_value_policy::copy,
        "Return ComponentMeta for `id`; raises MdbLookupError if unknown.");

    mmdb.def(
        "component_ids",
        []() {
          auto const &r = jihad::mdb::MdbRegistry::instance();
          std::vector<std::string> out;
          out.reserve(r.component_count());
          for (auto sv : r.component_ids())
            out.emplace_back(sv);
          return out;
        },
        "Sorted list of all MDB component ids.");

    mmdb.def(
        "component_ids_by_kind",
        [](std::string const &kind) {
          auto const &r = jihad::mdb::MdbRegistry::instance();
          std::vector<std::string> out;
          for (auto sv : r.component_ids_by_kind(kind))
            out.emplace_back(sv);
          return out;
        },
        py::arg("kind"),
        "Sorted list of component ids matching `kind` (imu, servo, ...).");

    mmdb.def(
        "component_srs_refs",
        [](std::string const &id) {
          auto const &r = jihad::mdb::MdbRegistry::instance();
          std::vector<std::string> out;
          for (auto sv : r.component_srs_refs(id))
            out.emplace_back(sv);
          return out;
        },
        py::arg("id"),
        "SR identifiers attached to a component. Throws MdbLookupError "
        "when the component id is unknown.");

    // R3.15.7-ext-3 (B) — BSP↔MDB consistency gate.
    mmdb.def(
        "verify_bsp",
        [](std::vector<std::string> const &slot_ids) {
          std::vector<std::string_view> sv_ids;
          sv_ids.reserve(slot_ids.size());
          for (auto const &s : slot_ids)
            sv_ids.emplace_back(s);
          auto orphans = jihad::mdb::MdbRegistry::instance().verify_bsp(sv_ids);
          std::vector<std::string> out;
          out.reserve(orphans.size());
          for (auto sv : orphans)
            out.emplace_back(sv);
          return out;
        },
        py::arg("slot_ids"),
        "Return the subset of slot_ids that have no matching MDB "
        "component. Empty list = BSP and MDB are consistent.");
  }

  // ======================================================================
  // R3.14.1 — Live ParameterStore submodule (m13_py.parameters)
  // @req SR-PARAM-001 SR-PARAM-005 SR-PARAM-006 SR-PARAM-007
  // ======================================================================
  {
    auto mp = m.def_submodule(
        "parameters",
        "Live parameter store — signed + versioned + indexed binary blob "
        "of runtime-tunable gains drawn from MDB.yaml. The Python signing "
        "layer (audit.verify_bytes) handles Ed25519; this submodule "
        "exposes the byte-level store contract.");

    py::register_exception<jihad::parameters::ParameterStoreError>(
        mp, "ParameterStoreError", PyExc_RuntimeError);

    py::enum_<jihad::parameters::ParamKind>(mp, "ParamKind")
        .value("Scalar", jihad::parameters::ParamKind::Scalar)
        .value("Int", jihad::parameters::ParamKind::Int)
        .value("Bool", jihad::parameters::ParamKind::Bool)
        .value("String", jihad::parameters::ParamKind::String)
        .value("Vector3", jihad::parameters::ParamKind::Vector3);

    py::enum_<jihad::parameters::SetResult>(mp, "SetResult")
        .value("Ok", jihad::parameters::SetResult::Ok)
        .value("UnknownParam", jihad::parameters::SetResult::UnknownParam)
        .value("NotTunable", jihad::parameters::SetResult::NotTunable)
        .value("OutOfRange", jihad::parameters::SetResult::OutOfRange)
        .value("TypeMismatch", jihad::parameters::SetResult::TypeMismatch)
        .value("StaleVersion", jihad::parameters::SetResult::StaleVersion)
        .value("BackwardsTimestamp",
               jihad::parameters::SetResult::BackwardsTimestamp);

    py::class_<jihad::parameters::ParamValue>(mp, "ParamValue")
        .def(py::init<>())
        .def_readwrite("kind", &jihad::parameters::ParamValue::kind)
        .def_readwrite("scalar", &jihad::parameters::ParamValue::scalar)
        .def_readwrite("int_value", &jihad::parameters::ParamValue::int_value)
        .def_readwrite("bool_value", &jihad::parameters::ParamValue::bool_value)
        .def_readwrite("str", &jihad::parameters::ParamValue::str)
        .def_property(
            "vec3",
            [](const jihad::parameters::ParamValue &v) {
              return std::array<double, 3>{v.vec3[0], v.vec3[1], v.vec3[2]};
            },
            [](jihad::parameters::ParamValue &v, std::array<double, 3> a) {
              v.vec3 = a;
            })
        .def_static("make_scalar", &jihad::parameters::ParamValue::make_scalar)
        .def_static("make_int", &jihad::parameters::ParamValue::make_int)
        .def_static("make_bool", &jihad::parameters::ParamValue::make_bool)
        .def_static("make_string", &jihad::parameters::ParamValue::make_string)
        .def_static("make_vec3", &jihad::parameters::ParamValue::make_vec3)
        .def(py::self == py::self)
        .def(py::self != py::self);

    py::class_<jihad::parameters::ParamRecord>(mp, "ParamRecord")
        .def(py::init<>())
        .def_readwrite("id", &jihad::parameters::ParamRecord::id)
        .def_readwrite("value", &jihad::parameters::ParamRecord::value)
        .def_readwrite("version", &jihad::parameters::ParamRecord::version)
        .def_readwrite("timestamp_ns",
                       &jihad::parameters::ParamRecord::timestamp_ns)
        .def_readwrite("author", &jihad::parameters::ParamRecord::author)
        .def_property(
            "signature",
            [](const jihad::parameters::ParamRecord &r) {
              return py::bytes(
                  reinterpret_cast<const char *>(r.signature.data()),
                  r.signature.size());
            },
            [](jihad::parameters::ParamRecord &r, py::bytes b) {
              std::string s = b;
              if (s.size() != 64) {
                throw std::runtime_error(
                    "ParamRecord.signature requires 64 bytes, got " +
                    std::to_string(s.size()));
              }
              std::memcpy(r.signature.data(), s.data(), 64);
            });

    py::class_<jihad::parameters::ParameterStore>(mp, "ParameterStore")
        .def(py::init<>())
        .def_static("with_mdb_defaults",
                    &jihad::parameters::ParameterStore::with_mdb_defaults)
        .def_static("load_from_path",
                    &jihad::parameters::ParameterStore::load_from_path,
                    py::arg("path"))
        .def_static(
            "load_from_bytes",
            [](py::bytes b) {
              std::string s = b;
              std::vector<std::uint8_t> blob(s.begin(), s.end());
              return jihad::parameters::ParameterStore::load_from_bytes(blob);
            },
            py::arg("blob"))
        .def("save_to_path", &jihad::parameters::ParameterStore::save_to_path,
             py::arg("path"))
        .def("save_to_bytes",
             [](const jihad::parameters::ParameterStore &s) {
               auto bytes = s.save_to_bytes();
               return py::bytes(reinterpret_cast<const char *>(bytes.data()),
                                bytes.size());
             })
        .def("has", &jihad::parameters::ParameterStore::has, py::arg("id"))
        .def("size", &jihad::parameters::ParameterStore::size)
        .def("store_version", &jihad::parameters::ParameterStore::store_version)
        .def("get", &jihad::parameters::ParameterStore::get, py::arg("id"))
        .def("get_scalar", &jihad::parameters::ParameterStore::get_scalar,
             py::arg("id"))
        .def("list_ids", &jihad::parameters::ParameterStore::list_ids)
        .def(
            "apply",
            [](jihad::parameters::ParameterStore &s, const std::string &id,
               const jihad::parameters::ParamValue &value,
               const std::string &author, py::bytes signature,
               std::uint64_t timestamp_ns, std::uint64_t expected_version) {
              std::string sig_s = signature;
              if (sig_s.size() != 64) {
                throw std::runtime_error("signature must be 64 bytes, got " +
                                         std::to_string(sig_s.size()));
              }
              std::array<std::uint8_t, 64> sig_arr{};
              std::memcpy(sig_arr.data(), sig_s.data(), 64);
              return s.apply(id, value, author, sig_arr, timestamp_ns,
                             expected_version);
            },
            py::arg("id"), py::arg("value"), py::arg("author"),
            py::arg("signature"), py::arg("timestamp_ns"),
            py::arg("expected_version") = 0ULL,
            "Apply a new value. Returns SetResult enum.")
        .def("replace_record",
             &jihad::parameters::ParameterStore::replace_record,
             py::arg("record"))
        .def("reset_to_defaults",
             &jihad::parameters::ParameterStore::reset_to_defaults)
        .def(
            "canonical_bytes_for",
            [](const jihad::parameters::ParameterStore &s,
               const std::string &id) -> py::object {
              auto rec = s.get(id);
              if (!rec.has_value())
                return py::none();
              auto bytes =
                  jihad::parameters::ParameterStore::canonical_bytes(*rec);
              return py::bytes(reinterpret_cast<const char *>(bytes.data()),
                               bytes.size());
            },
            py::arg("id"), "Canonical sign-input bytes for a single record.")
        .def(
            "store_canonical_bytes",
            [](const jihad::parameters::ParameterStore &s) {
              auto bytes = s.store_canonical_bytes();
              return py::bytes(reinterpret_cast<const char *>(bytes.data()),
                               bytes.size());
            },
            "Canonical sign-input bytes for the whole store.")
        .def(
            "set_store_signature",
            [](jihad::parameters::ParameterStore &s, py::bytes b) {
              std::string str = b;
              if (str.size() != 64) {
                throw std::runtime_error("store signature must be 64 bytes");
              }
              std::array<std::uint8_t, 64> sig{};
              std::memcpy(sig.data(), str.data(), 64);
              s.set_store_signature(sig);
            },
            py::arg("signature"))
        .def("store_signature", [](const jihad::parameters::ParameterStore &s) {
          auto const &sig = s.store_signature();
          return py::bytes(reinterpret_cast<const char *>(sig.data()),
                           sig.size());
        });
  }

  // ===================================================================
  // R3.13 / R3.13b — `jihad_py.fleet` submodule.
  //
  // Exposes every fleet rocket loader so the Python parity tests can
  // round-trip CSVs via both the C++ codepath (this binding) and the
  // 6DOF_v4_pure Python loader, comparing axes + coefficient cells at
  // ULP ≤ 4. Each struct's flat coefficient arrays are returned as
  // copies (std::vector<double> → numpy via pybind11/stl) so callers
  // can `np.asarray()` cheaply.
  //
  // @req SR-DSN-FLEET-PYBIND-001
  // ===================================================================
  {
    auto mfleet = m.def_submodule(
        "fleet", "R3.13 / R3.13b fleet rocket loaders + factory.");

    // --- AeroCoeffsTable + load_aero_coeffs ----------------------
    py::class_<jihad::fleet::AeroCoeffsTable>(mfleet, "AeroCoeffsTable")
        .def_readonly("mach_axis", &jihad::fleet::AeroCoeffsTable::mach_axis)
        .def_readonly("alpha_axis_deg",
                      &jihad::fleet::AeroCoeffsTable::alpha_axis_deg)
        .def_readonly("cd", &jihad::fleet::AeroCoeffsTable::cd)
        .def_readonly("cn", &jihad::fleet::AeroCoeffsTable::cn)
        .def_readonly("cm", &jihad::fleet::AeroCoeffsTable::cm)
        .def("mach_count", &jihad::fleet::AeroCoeffsTable::mach_count)
        .def("alpha_count", &jihad::fleet::AeroCoeffsTable::alpha_count)
        .def("cell_count", &jihad::fleet::AeroCoeffsTable::cell_count);
    mfleet.def(
        "load_aero_coeffs",
        [](const std::string &path) {
          return jihad::fleet::load_aero_coeffs(path);
        },
        py::arg("path"), "Load aero_coeffs.csv (Mach × alpha → Cd/Cn/Cm).");

    // --- ThrustCurveTable + load_thrust_curve --------------------
    py::class_<jihad::fleet::ThrustCurveTable>(mfleet, "ThrustCurveTable")
        .def_readonly("time_s", &jihad::fleet::ThrustCurveTable::time_s)
        .def_readonly("thrust_n", &jihad::fleet::ThrustCurveTable::thrust_n)
        .def_readonly("mass_flow_kg_s",
                      &jihad::fleet::ThrustCurveTable::mass_flow_kg_s)
        .def("sample_count", &jihad::fleet::ThrustCurveTable::sample_count)
        .def("has_mass_flow", &jihad::fleet::ThrustCurveTable::has_mass_flow)
        .def("burn_time_s", &jihad::fleet::ThrustCurveTable::burn_time_s);
    mfleet.def(
        "load_thrust_curve",
        [](const std::string &path) {
          return jihad::fleet::load_thrust_curve(path);
        },
        py::arg("path"),
        "Load thrust_curve.csv (time_s, thrust_n, optional mass_flow_kg_s).");

    // --- DampingCoeffsTable + load_damping_coeffs ----------------
    py::class_<jihad::fleet::DampingCoeffsTable>(mfleet, "DampingCoeffsTable")
        .def_readonly("mach_axis", &jihad::fleet::DampingCoeffsTable::mach_axis)
        .def_readonly("alpha_axis_deg",
                      &jihad::fleet::DampingCoeffsTable::alpha_axis_deg)
        .def_readonly("cmq", &jihad::fleet::DampingCoeffsTable::cmq)
        .def_readonly("cnq", &jihad::fleet::DampingCoeffsTable::cnq)
        .def_readonly("clp", &jihad::fleet::DampingCoeffsTable::clp)
        .def_readonly("clnr_opt", &jihad::fleet::DampingCoeffsTable::clnr_opt)
        .def_readonly("cyr_opt", &jihad::fleet::DampingCoeffsTable::cyr_opt)
        .def("mach_count", &jihad::fleet::DampingCoeffsTable::mach_count)
        .def("alpha_count", &jihad::fleet::DampingCoeffsTable::alpha_count)
        .def("cell_count", &jihad::fleet::DampingCoeffsTable::cell_count)
        .def("has_clnr", &jihad::fleet::DampingCoeffsTable::has_clnr)
        .def("has_cyr", &jihad::fleet::DampingCoeffsTable::has_cyr);
    mfleet.def(
        "load_damping_coeffs",
        [](const std::string &path) {
          return jihad::fleet::load_damping_coeffs(path);
        },
        py::arg("path"),
        "Load damping_coeffs.csv (Mach × alpha → Cmq, Cnq, Clp + opt "
        "Clnr/Cyr).");

    // --- FinDeflectionCoeffsTable + load_fin_deflection_coeffs ---
    py::class_<jihad::fleet::FinDeflectionCoeffsTable>(
        mfleet, "FinDeflectionCoeffsTable")
        .def_readonly("is_3d", &jihad::fleet::FinDeflectionCoeffsTable::is_3d)
        .def_readonly("mach_axis",
                      &jihad::fleet::FinDeflectionCoeffsTable::mach_axis)
        .def_readonly("alpha_axis_deg",
                      &jihad::fleet::FinDeflectionCoeffsTable::alpha_axis_deg)
        .def_readonly("delta_axis_deg",
                      &jihad::fleet::FinDeflectionCoeffsTable::delta_axis_deg)
        .def_readonly("cn_delta",
                      &jihad::fleet::FinDeflectionCoeffsTable::cn_delta)
        .def_readonly("cm_delta",
                      &jihad::fleet::FinDeflectionCoeffsTable::cm_delta)
        .def("mach_count", &jihad::fleet::FinDeflectionCoeffsTable::mach_count)
        .def("alpha_count",
             &jihad::fleet::FinDeflectionCoeffsTable::alpha_count)
        .def("delta_count",
             &jihad::fleet::FinDeflectionCoeffsTable::delta_count)
        .def("cell_count", &jihad::fleet::FinDeflectionCoeffsTable::cell_count);
    mfleet.def(
        "load_fin_deflection_coeffs",
        [](const std::string &path) {
          return jihad::fleet::load_fin_deflection_coeffs(path);
        },
        py::arg("path"),
        "Load fin_deflection_coeffs.csv (2D Mach×delta or 3D "
        "Mach×alpha×delta).");

    // --- FinDeflectionDragTable + load_fin_deflection_drag -------
    py::class_<jihad::fleet::FinDeflectionDragTable>(mfleet,
                                                     "FinDeflectionDragTable")
        .def_readonly("mach_axis",
                      &jihad::fleet::FinDeflectionDragTable::mach_axis)
        .def_readonly("delta_axis_deg",
                      &jihad::fleet::FinDeflectionDragTable::delta_axis_deg)
        .def_readonly("cd_delta",
                      &jihad::fleet::FinDeflectionDragTable::cd_delta)
        .def("mach_count", &jihad::fleet::FinDeflectionDragTable::mach_count)
        .def("delta_count", &jihad::fleet::FinDeflectionDragTable::delta_count)
        .def("cell_count", &jihad::fleet::FinDeflectionDragTable::cell_count);
    mfleet.def(
        "load_fin_deflection_drag",
        [](const std::string &path) {
          return jihad::fleet::load_fin_deflection_drag(path);
        },
        py::arg("path"),
        "Load fin_deflection_drag.csv (Mach × delta → Cd_delta).");

    // --- Ca3dCoeffsTable + Ca3dPair + load_ca_3d_* ---------------
    py::class_<jihad::fleet::Ca3dCoeffsTable>(mfleet, "Ca3dCoeffsTable")
        .def_readonly("has_reynolds",
                      &jihad::fleet::Ca3dCoeffsTable::has_reynolds)
        .def_readonly("mach_axis", &jihad::fleet::Ca3dCoeffsTable::mach_axis)
        .def_readonly("alpha_axis_deg",
                      &jihad::fleet::Ca3dCoeffsTable::alpha_axis_deg)
        .def_readonly("reynolds_axis",
                      &jihad::fleet::Ca3dCoeffsTable::reynolds_axis)
        .def_readonly("ca", &jihad::fleet::Ca3dCoeffsTable::ca)
        .def("mach_count", &jihad::fleet::Ca3dCoeffsTable::mach_count)
        .def("alpha_count", &jihad::fleet::Ca3dCoeffsTable::alpha_count)
        .def("reynolds_count", &jihad::fleet::Ca3dCoeffsTable::reynolds_count)
        .def("cell_count", &jihad::fleet::Ca3dCoeffsTable::cell_count);
    py::class_<jihad::fleet::Ca3dPair>(mfleet, "Ca3dPair")
        .def_readonly("motor_on", &jihad::fleet::Ca3dPair::motor_on)
        .def_readonly("motor_off", &jihad::fleet::Ca3dPair::motor_off);
    mfleet.def(
        "load_ca_3d_coeffs",
        [](const std::string &path) {
          return jihad::fleet::load_ca_3d_coeffs(path);
        },
        py::arg("path"),
        "Load ca_3d_coeffs_motor_*.csv (3D Mach × alpha × Reynolds → CA).");
    mfleet.def(
        "load_ca_3d_pair",
        [](const std::string &rocket_dir) {
          return jihad::fleet::load_ca_3d_pair(rocket_dir);
        },
        py::arg("rocket_dir"),
        "Load both motor_on + motor_off CA tables from one rocket directory.");

    // --- RollAeroCoeffsTable + load_roll_aero_coeffs -------------
    py::class_<jihad::fleet::RollAeroCoeffsTable>(mfleet, "RollAeroCoeffsTable")
        .def_readonly("mach_axis",
                      &jihad::fleet::RollAeroCoeffsTable::mach_axis)
        .def_readonly("alpha_axis_deg",
                      &jihad::fleet::RollAeroCoeffsTable::alpha_axis_deg)
        .def_readonly("def_roll_axis_deg",
                      &jihad::fleet::RollAeroCoeffsTable::def_roll_axis_deg)
        .def_readonly("cll", &jihad::fleet::RollAeroCoeffsTable::cll)
        .def("mach_count", &jihad::fleet::RollAeroCoeffsTable::mach_count)
        .def("alpha_count", &jihad::fleet::RollAeroCoeffsTable::alpha_count)
        .def("def_roll_count",
             &jihad::fleet::RollAeroCoeffsTable::def_roll_count)
        .def("cell_count", &jihad::fleet::RollAeroCoeffsTable::cell_count);
    mfleet.def(
        "load_roll_aero_coeffs",
        [](const std::string &path) {
          return jihad::fleet::load_roll_aero_coeffs(path);
        },
        py::arg("path"),
        "Load roll_aero_coeffs.csv (3D Mach × alpha × def_roll → Cll).");

    py::class_<jihad::fleet::LauncherSupportCaaTable>(
        mfleet, "LauncherSupportCaaTable")
        .def_readonly(
            "mach_axis",
            &jihad::fleet::LauncherSupportCaaTable::mach_axis)
        .def_readonly(
            "reynolds_axis_per_m",
            &jihad::fleet::LauncherSupportCaaTable::
                reynolds_axis_per_m)
        .def_readonly(
            "caa", &jihad::fleet::LauncherSupportCaaTable::caa)
        .def(
            "mach_count",
            &jihad::fleet::LauncherSupportCaaTable::mach_count)
        .def(
            "reynolds_count",
            &jihad::fleet::LauncherSupportCaaTable::reynolds_count)
        .def(
            "cell_count",
            &jihad::fleet::LauncherSupportCaaTable::cell_count);
    mfleet.def(
        "load_launcher_support_caa",
        [](const std::string& path) {
            return jihad::fleet::load_launcher_support_caa(path);
        },
        py::arg("path"),
        "Load optional launcher-support CAA(Mach, Reynolds_per_m).");

    // --- RocketProperties + load_rocket_properties ---------------
    // Lightweight surface — the parity tests only need the AeroFiles
    // sub-block to know which CSVs are listed by the JSON sidecar
    // (vs needing default canonical fallback) and the rocket
    // directory path. The full struct includes geometry + mass +
    // stages but those are exposed by reading raw_json directly.
    py::class_<jihad::fleet::AeroFiles>(mfleet, "AeroFiles")
        .def_readonly("aero_coeffs_csv",
                      &jihad::fleet::AeroFiles::aero_coeffs_csv)
        .def_readonly("ca_3d_motor_on_csv",
                      &jihad::fleet::AeroFiles::ca_3d_motor_on_csv)
        .def_readonly("ca_3d_motor_off_csv",
                      &jihad::fleet::AeroFiles::ca_3d_motor_off_csv)
        .def_readonly("damping_coeffs_csv",
                      &jihad::fleet::AeroFiles::damping_coeffs_csv)
        .def_readonly("fin_deflection_csv",
                      &jihad::fleet::AeroFiles::fin_deflection_csv)
        .def_readonly("fin_deflection_drag_csv",
                      &jihad::fleet::AeroFiles::fin_deflection_drag_csv)
        .def_readonly("moment_reference_point_m",
                      &jihad::fleet::AeroFiles::moment_reference_point_m)
        .def_readonly("roll_aero_csv", &jihad::fleet::AeroFiles::roll_aero_csv)
        .def_readonly(
            "launcher_support_caa_csv",
            &jihad::fleet::AeroFiles::launcher_support_caa_csv);
    py::class_<jihad::fleet::RocketProperties>(mfleet, "RocketProperties")
        .def_property_readonly("directory",
                               [](const jihad::fleet::RocketProperties &p) {
                                 return p.directory.string();
                               })
        .def_readonly("aero", &jihad::fleet::RocketProperties::aero);
    mfleet.def(
        "load_rocket_properties",
        [](const std::string &rocket_dir) {
          return jihad::fleet::load_rocket_properties(rocket_dir);
        },
        py::arg("rocket_dir"),
        "Load rocket_properties.json + return RocketProperties POD.");
    mfleet.def(
        "resolve_aero_csv",
        [](const jihad::fleet::RocketProperties &p, const std::string &field) {
          return jihad::fleet::resolve_aero_csv(p, field).string();
        },
        py::arg("properties"), py::arg("field_name"),
        "Resolve an aero CSV path by field name (e.g. 'damping_coeffs_csv').");
  }

  // ======================================================================
  // J-R4.8.5 — Bridge daemon + WS relay submodule
  //
  // Exposes the C++ BridgeDaemon (J-R4.8.2) + Watchdog (J-R4.8.3) +
  // WsRelay (J-R4.8.4) to the FastAPI `bridge_service` module so the
  // `/api/bridge/status` endpoint can read live stats (lock-free)
  // without spawning a separate daemon process. MockServoHal is the
  // software-only IServoHal shipped today; R4.7.x drops in physical
  // backends through the same factory pattern.
  //
  // @req SR-BRIDGE-STATUS-001 SR-BRIDGE-STATUS-002 SR-BRIDGE-STATUS-003
  // ======================================================================
  auto mbridge = m.def_submodule(
      "bridge", "Bridge daemon + WS relay (J-R4.8.2..4) bindings for the "
                "/api/bridge/status endpoint (J-R4.8.5).");

  // ---- BridgeStats (read-only snapshot) --------------------------------
  py::class_<jihad::bridge::BridgeStats>(mbridge, "BridgeStats")
      .def_readonly("cmds_received", &jihad::bridge::BridgeStats::cmds_received)
      .def_readonly("cmds_dropped", &jihad::bridge::BridgeStats::cmds_dropped)
      .def_readonly("fb_published", &jihad::bridge::BridgeStats::fb_published)
      .def_readonly("tick_count", &jihad::bridge::BridgeStats::tick_count)
      .def_readonly("last_tick_us", &jihad::bridge::BridgeStats::last_tick_us)
      .def_readonly("mean_tick_us", &jihad::bridge::BridgeStats::mean_tick_us)
      .def_readonly("max_tick_us", &jihad::bridge::BridgeStats::max_tick_us)
      .def_readonly("watchdog_trips",
                    &jihad::bridge::BridgeStats::watchdog_trips)
      .def_readonly("watchdog_tripped",
                    &jihad::bridge::BridgeStats::watchdog_tripped)
      .def_readonly("p50_tick_us", &jihad::bridge::BridgeStats::p50_tick_us)
      .def_readonly("p99_tick_us", &jihad::bridge::BridgeStats::p99_tick_us);

  // ---- WsRelayStats (read-only snapshot) -------------------------------
  py::class_<jihad::bridge::WsRelayStats>(mbridge, "WsRelayStats")
      .def_readonly("connected_clients",
                    &jihad::bridge::WsRelayStats::connected_clients)
      .def_readonly("frames_in", &jihad::bridge::WsRelayStats::frames_in)
      .def_readonly("frames_in_dropped",
                    &jihad::bridge::WsRelayStats::frames_in_dropped)
      .def_readonly("frames_out", &jihad::bridge::WsRelayStats::frames_out)
      .def_readonly("decode_errors",
                    &jihad::bridge::WsRelayStats::decode_errors)
      .def_readonly("bad_handshakes",
                    &jihad::bridge::WsRelayStats::bad_handshakes)
      .def_readonly("rejected_concurrent",
                    &jihad::bridge::WsRelayStats::rejected_concurrent)
      .def_readonly("last_disconnect_us",
                    &jihad::bridge::WsRelayStats::last_disconnect_us);

  // ---- WatchdogConfig --------------------------------------------------
  py::class_<jihad::bridge::WatchdogConfig>(mbridge, "WatchdogConfig")
      .def(py::init<>())
      .def_property(
          "timeout_ms",
          [](const jihad::bridge::WatchdogConfig &c) {
            return c.timeout.count();
          },
          [](jihad::bridge::WatchdogConfig &c, long ms) {
            c.timeout = std::chrono::milliseconds(ms);
          },
          "Maximum tolerated gap between consecutive fresh commands (ms).")
      .def_property(
          "neutral_fin_rad",
          [](const jihad::bridge::WatchdogConfig &c) {
            return std::vector<double>(c.neutral_fin_rad.begin(),
                                       c.neutral_fin_rad.end());
          },
          [](jihad::bridge::WatchdogConfig &c, const std::vector<double> &v) {
            if (v.size() != jihad::bridge::kFinChannels) {
              throw std::invalid_argument(
                  "neutral_fin_rad must have exactly 4 entries");
            }
            for (std::size_t i = 0; i < jihad::bridge::kFinChannels; ++i) {
              c.neutral_fin_rad[i] = v[i];
            }
          });

  // ---- BridgeDaemonConfig ---------------------------------------------
  py::class_<jihad::bridge::BridgeDaemonConfig>(mbridge, "BridgeDaemonConfig")
      .def(py::init<>())
      .def_property(
          "tick_period_us",
          [](const jihad::bridge::BridgeDaemonConfig &c) {
            return c.tick_period.count();
          },
          [](jihad::bridge::BridgeDaemonConfig &c, long us) {
            c.tick_period = std::chrono::microseconds(us);
          },
          "Tick period in microseconds (default 1000 = 1 kHz).")
      .def_readwrite("max_ticks_for_test",
                     &jihad::bridge::BridgeDaemonConfig::max_ticks_for_test)
      .def_readwrite("watchdog", &jihad::bridge::BridgeDaemonConfig::watchdog);

  // ---- MockServoHalConfig ---------------------------------------------
  py::class_<jihad::bridge::MockServoHalConfig>(mbridge, "MockServoHalConfig")
      .def(py::init<>())
      .def_readwrite("lag_factor",
                     &jihad::bridge::MockServoHalConfig::lag_factor)
      .def_readwrite("current_per_rad",
                     &jihad::bridge::MockServoHalConfig::current_per_rad)
      .def_readwrite("temp_per_rad",
                     &jihad::bridge::MockServoHalConfig::temp_per_rad)
      .def_readwrite("ambient_c", &jihad::bridge::MockServoHalConfig::ambient_c)
      .def_readwrite("reserve_log_entries",
                     &jihad::bridge::MockServoHalConfig::reserve_log_entries);

  // ---- BridgeDaemon ---------------------------------------------------
  // Ownership: the BridgeDaemon ctor takes std::unique_ptr<IServoHal>.
  // pybind11 cannot transfer unique_ptr ownership from Python idiomatically,
  // so we expose a factory function `make_daemon_with_mock_hal` that
  // creates the HAL + daemon together. Real-hardware factories are added
  // alongside in R4.7.x (RPi PWM, STM32 FDCAN, ...).
  py::class_<jihad::bridge::BridgeDaemon>(mbridge, "BridgeDaemon")
      .def("start", &jihad::bridge::BridgeDaemon::start)
      .def("request_stop", &jihad::bridge::BridgeDaemon::request_stop)
      .def("join", &jihad::bridge::BridgeDaemon::join,
           py::call_guard<py::gil_scoped_release>())
      .def("running", &jihad::bridge::BridgeDaemon::running)
      .def("stats", &jihad::bridge::BridgeDaemon::stats)
      .def("step_n_for_test", &jihad::bridge::BridgeDaemon::step_n_for_test,
           py::arg("n"), py::call_guard<py::gil_scoped_release>())
      .def(
          "hal_platform",
          [](jihad::bridge::BridgeDaemon &d) -> std::string {
            auto *h = d.hal();
            return (h == nullptr) ? std::string{} : h->platform_name();
          },
          "HAL backend identifier (e.g. 'mock_servo_hal').");

  mbridge.def(
      "make_daemon_with_mock_hal",
      [](jihad::bridge::BridgeDaemonConfig daemon_cfg,
         jihad::bridge::MockServoHalConfig mock_cfg) {
        auto hal = std::make_unique<jihad::bridge::MockServoHal>(mock_cfg);
        return std::make_unique<jihad::bridge::BridgeDaemon>(daemon_cfg,
                                                             std::move(hal));
      },
      py::arg("daemon_cfg") = jihad::bridge::BridgeDaemonConfig{},
      py::arg("mock_cfg") = jihad::bridge::MockServoHalConfig{},
      "Factory: build a BridgeDaemon wired to a fresh MockServoHal.");

  // ---- WsRelayConfig --------------------------------------------------
  py::class_<jihad::bridge::WsRelayConfig>(mbridge, "WsRelayConfig")
      .def(py::init<>())
      .def_readwrite("listen_address",
                     &jihad::bridge::WsRelayConfig::listen_address)
      .def_readwrite("listen_port", &jihad::bridge::WsRelayConfig::listen_port)
      .def_readwrite("listen_backlog",
                     &jihad::bridge::WsRelayConfig::listen_backlog)
      .def_readwrite("recv_buf_bytes",
                     &jihad::bridge::WsRelayConfig::recv_buf_bytes);

  // ---- WsRelay --------------------------------------------------------
  // Keep_alive<1, 3> binds the lifetime of the daemon (3rd arg of init)
  // to the relay (self, 1st arg) so the daemon is GC-pinned for as long
  // as the relay exists. Same pattern as Simulator vs ClosedLoopRunner.
  py::class_<jihad::bridge::WsRelay>(mbridge, "WsRelay")
      .def(py::init<jihad::bridge::WsRelayConfig,
                    jihad::bridge::BridgeDaemon &>(),
           py::arg("cfg"), py::arg("daemon"), py::keep_alive<1, 3>())
      .def("start", &jihad::bridge::WsRelay::start)
      .def("request_stop", &jihad::bridge::WsRelay::request_stop)
      .def("join", &jihad::bridge::WsRelay::join,
           py::call_guard<py::gil_scoped_release>())
      .def("running", &jihad::bridge::WsRelay::running)
      .def("client_connected", &jihad::bridge::WsRelay::client_connected)
      .def("bound_port", &jihad::bridge::WsRelay::bound_port)
      .def("set_telemetry_suppressed",
           &jihad::bridge::WsRelay::set_telemetry_suppressed, py::arg("v"))
      .def("telemetry_suppressed",
           &jihad::bridge::WsRelay::telemetry_suppressed)
      .def("stats", &jihad::bridge::WsRelay::stats);

  mbridge.attr("FIN_CHANNELS") = jihad::bridge::kFinChannels;
  mbridge.attr("LATENCY_HISTOGRAM_BUCKETS") =
      jihad::bridge::kLatencyHistogramBuckets;

  // -----------------------------------------------------------------
  // R5.14.12 — Impact predictor submodule (`jihad_py.estimator`)
  //
  // Public surface mirrors `jihad::estimator::ImpactPredictor` —
  // single source of truth for ballistic-with-drag prediction
  // across the JIHAD 4-axis parity stack (native / pybind / WASM /
  // embedded). The Python shim `mission_awareness.predict_impact`
  // delegates to `predict()` so the host server runs on identical
  // bytes to the WASM bundle.
  //
  // @req SR-IMP-CPP-001, SR-IMP-CPP-002, SR-IMP-CPP-003, SR-IMP-CPP-004
  // -----------------------------------------------------------------
  auto mest = m.def_submodule(
      "estimator",
      "Impact predictor + Monte-Carlo dispersion (C++ ground truth).");

  // `def_property` rather than `def_readwrite` for Eigen::Vector3d
  // fields — avoids the alignment-related segfault we hit on Phase
  // 8 EKF15 bindings (Eigen's 16-byte alignment vs Python's 8-byte
  // PyObject layout). The lambdas use `Eigen::Ref<const Vector3>&`
  // for the setter (canonical Phase-8 idiom — see GpsMeas /
  // NavStateInternal bindings) so pybind11 produces a strided
  // numpy view rather than a misaligned aliased pointer.
  py::class_<jihad::estimator::ImpactState>(mest, "ImpactState")
      .def(py::init<>())
      .def_property(
          "pos_ned_m",
          [](const jihad::estimator::ImpactState &s) -> jihad::Vector3 {
            return s.pos_ned_m;
          },
          [](jihad::estimator::ImpactState &s,
             const Eigen::Ref<const jihad::Vector3> &v) { s.pos_ned_m = v; })
      .def_property(
          "vel_ned_mps",
          [](const jihad::estimator::ImpactState &s) -> jihad::Vector3 {
            return s.vel_ned_mps;
          },
          [](jihad::estimator::ImpactState &s,
             const Eigen::Ref<const jihad::Vector3> &v) { s.vel_ned_mps = v; })
      .def_readwrite("mass_kg", &jihad::estimator::ImpactState::mass_kg);

  py::class_<jihad::estimator::ImpactConfig>(mest, "ImpactConfig")
      .def(py::init<>())
      .def_readwrite("drag_coeff", &jihad::estimator::ImpactConfig::drag_coeff)
      .def_readwrite("ref_area_m2",
                     &jihad::estimator::ImpactConfig::ref_area_m2)
      .def_readwrite("air_density_kgpm3",
                     &jihad::estimator::ImpactConfig::air_density_kgpm3)
      .def_readwrite("gravity_mps2",
                     &jihad::estimator::ImpactConfig::gravity_mps2)
      .def_readwrite("max_horizon_s",
                     &jihad::estimator::ImpactConfig::max_horizon_s)
      .def_readwrite("dt_s", &jihad::estimator::ImpactConfig::dt_s);

  py::class_<jihad::estimator::DispersionConfig>(mest, "DispersionConfig")
      .def(py::init<>())
      .def_readwrite("enabled", &jihad::estimator::DispersionConfig::enabled)
      .def_readwrite("n_samples",
                     &jihad::estimator::DispersionConfig::n_samples)
      .def_readwrite("seed", &jihad::estimator::DispersionConfig::seed)
      .def_readwrite("wind_sigma_mps",
                     &jihad::estimator::DispersionConfig::wind_sigma_mps)
      .def_readwrite("drag_coeff_sigma_pct",
                     &jihad::estimator::DispersionConfig::drag_coeff_sigma_pct)
      .def_readwrite("mass_sigma_pct",
                     &jihad::estimator::DispersionConfig::mass_sigma_pct);

  py::class_<jihad::estimator::Ellipse2D>(mest, "Ellipse2D")
      .def(py::init<>())
      .def_readonly("center_north_m",
                    &jihad::estimator::Ellipse2D::center_north_m)
      .def_readonly("center_east_m",
                    &jihad::estimator::Ellipse2D::center_east_m)
      .def_readonly("semi_major_m", &jihad::estimator::Ellipse2D::semi_major_m)
      .def_readonly("semi_minor_m", &jihad::estimator::Ellipse2D::semi_minor_m)
      .def_readonly("rotation_rad", &jihad::estimator::Ellipse2D::rotation_rad);

  py::class_<jihad::estimator::ImpactPrediction>(mest, "ImpactPrediction")
      .def(py::init<>())
      .def_property_readonly(
          "predicted_impact_pos_ned_m",
          [](const jihad::estimator::ImpactPrediction &p) -> jihad::Vector3 {
            return p.predicted_impact_pos_ned_m;
          })
      .def_readonly("time_to_impact_s",
                    &jihad::estimator::ImpactPrediction::time_to_impact_s)
      .def_readonly("horizontal_range_m",
                    &jihad::estimator::ImpactPrediction::horizontal_range_m)
      .def_readonly("miss_distance_m",
                    &jihad::estimator::ImpactPrediction::miss_distance_m)
      .def_readonly("integration_steps",
                    &jihad::estimator::ImpactPrediction::integration_steps)
      .def_readonly("converged", &jihad::estimator::ImpactPrediction::converged)
      .def_readonly("sigma1_ellipse",
                    &jihad::estimator::ImpactPrediction::sigma1_ellipse)
      .def_readonly("sigma3_ellipse",
                    &jihad::estimator::ImpactPrediction::sigma3_ellipse)
      .def_readonly(
          "dispersion_samples_converged",
          &jihad::estimator::ImpactPrediction::dispersion_samples_converged);

  py::class_<jihad::estimator::SimResult>(mest, "SimResult")
      .def(py::init<>())
      .def_property_readonly(
          "pos_ned_m",
          [](const jihad::estimator::SimResult &r) -> jihad::Vector3 {
            return r.pos_ned_m;
          })
      .def_readonly("time_s", &jihad::estimator::SimResult::time_s)
      .def_readonly("steps", &jihad::estimator::SimResult::steps)
      .def_readonly("converged", &jihad::estimator::SimResult::converged);

  // Free functions — exposed so Python parity tests can exercise
  // each layer in isolation (the same way the GoogleTest suite does).
  mest.def("simulate_one", &jihad::estimator::simulate_one, py::arg("state"),
           py::arg("config"), py::arg("wind_ned_mps"),
           "Run one forward-Euler trajectory with the supplied wind.");

  mest.def("covariance_ellipse", &jihad::estimator::covariance_ellipse,
           py::arg("north_samples"), py::arg("east_samples"), py::arg("k"),
           "Fit a k-σ landing ellipse from a sample cloud (NE plane).");

  mest.def("us_std_1976_density_kgpm3",
           &jihad::estimator::us_std_1976_density_kgpm3, py::arg("altitude_m"),
           "US Standard Atmosphere 1976 air density (kg/m3) at a geometric "
           "altitude (m) — the altitude-varying density the impact predictor "
           "integrates against (was a sea-level constant). Linear interp over "
           "the canonical 7-point profile; bounded against AtmosphereModel by "
           "the Rule #109 budget-validation test.");

  // Top-level predictor — bound as a free function so callers don't
  // need to instantiate the (stateless) class. The target argument
  // is a plain `py::object` so the lambda can convert None → nullopt
  // and numpy → Eigen::Ref → Vector3d *without* going through
  // pybind11's automatic `std::optional<Eigen::Vector3d>` caster
  // (which corrupts alignment for the boxed Vector3d and segfaults
  // on first read — same root cause as the def_readwrite issue
  // above, but worse because std::optional adds a layer of
  // indirection that breaks the Ref-as-getter idiom).
  mest.def(
      "predict",
      [](const jihad::estimator::ImpactState &state,
         const jihad::estimator::ImpactConfig &cfg,
         const jihad::estimator::DispersionConfig &dispersion,
         py::object target_obj) {
        std::optional<Eigen::Vector3d> target;
        if (!target_obj.is_none()) {
          // Cast numpy array → Vector3d via the Ref idiom that
          // works correctly for getter / setter Eigen members
          // throughout the rest of this module.
          target = target_obj.cast<Eigen::Ref<const jihad::Vector3>>();
        }
        return jihad::estimator::ImpactPredictor::predict(state, cfg,
                                                          dispersion, target);
      },
      py::arg("state"), py::arg("config"),
      py::arg("dispersion") = jihad::estimator::DispersionConfig{},
      py::arg("target_pos_ned_m") = py::none(),
      "Predict impact (pointwise + optional MC dispersion). "
      "`target_pos_ned_m` accepts a 3-element array or None.");

  // =====================================================================
  // J-R10.1.2 + J-R10.2.2 — air-breathing engine bindings
  // (Ramjet / Scramjet) and J-R11.0.4 — pinhole camera intrinsics.
  //
  // All three live behind a shared `airbreath` submodule for the
  // R10 primitive types (InletGeometry, AirCaptureSpec, CombustorSpec,
  // NozzleGeometry, PropulsionEnvelope + matching enums); the engine
  // classes get their own `ramjet` / `scramjet` submodules; the
  // camera intrinsics attach to the existing `gnc` submodule (`mgnc`)
  // because the C++ namespace is `jihad::gnc::CameraIntrinsics` and
  // we want `jihad_py.gnc.CameraIntrinsics` for symmetry with the
  // seeker / autopilot bindings already there.
  //
  // Design: free-function API mirrored verbatim — `compute_*_thrust`,
  // `step_*_state`, `validate_*_spec` — to keep Python parity tests
  // bit-identical to the C++ GoogleTest suite (test_ramjet_engine.cpp,
  // test_scramjet_engine.cpp, test_camera_intrinsics.cpp).  No
  // Pythonic wrapper class — the C++ side is already a clean
  // value-semantic API and a wrapper would add maintenance debt
  // without behaviour gains.
  //
  // @req SR-DSN-RAMJET-001 SR-DSN-RAMJET-002 SR-DSN-RAMJET-003
  // @req SR-DSN-SCRAMJET-001 SR-DSN-SCRAMJET-002 SR-DSN-SCRAMJET-003
  // @req SR-DSN-CAMERA-001 SR-DSN-CAMERA-002 SR-DSN-CAMERA-003
  // =====================================================================

  auto mairbreath = m.def_submodule(
      "airbreath",
      "R10 air-breathing primitive specs/enums (inlet, capture, combustor, "
      "nozzle, envelope) — shared by Ramjet and Scramjet engines.");

  // ---- Shared enums --------------------------------------------------
  py::enum_<jihad::dynamics::InletKind>(mairbreath, "InletKind")
      .value("Pitot", jihad::dynamics::InletKind::Pitot)
      .value("OneShockCone", jihad::dynamics::InletKind::OneShockCone)
      .value("TwoShockCone", jihad::dynamics::InletKind::TwoShockCone)
      .value("TwoDimensionalRamp",
             jihad::dynamics::InletKind::TwoDimensionalRamp)
      .export_values();

  py::enum_<jihad::dynamics::InletDiffuserVerdict>(mairbreath,
                                                   "InletDiffuserVerdict")
      .value("Subsonic", jihad::dynamics::InletDiffuserVerdict::Subsonic)
      .value("Critical", jihad::dynamics::InletDiffuserVerdict::Critical)
      .value("Subcritical", jihad::dynamics::InletDiffuserVerdict::Subcritical)
      .value("Supercritical",
             jihad::dynamics::InletDiffuserVerdict::Supercritical)
      .value("Unstart", jihad::dynamics::InletDiffuserVerdict::Unstart)
      .export_values();

  py::enum_<jihad::dynamics::CombustorMode>(mairbreath, "CombustorMode")
      .value("Subsonic", jihad::dynamics::CombustorMode::Subsonic)
      .value("Supersonic", jihad::dynamics::CombustorMode::Supersonic)
      .export_values();

  py::enum_<jihad::dynamics::CombustorVerdict>(mairbreath, "CombustorVerdict")
      .value("Nominal", jihad::dynamics::CombustorVerdict::Nominal)
      .value("Lean", jihad::dynamics::CombustorVerdict::Lean)
      .value("Rich", jihad::dynamics::CombustorVerdict::Rich)
      .value("Flameout", jihad::dynamics::CombustorVerdict::Flameout)
      .value("ThermallyChoked",
             jihad::dynamics::CombustorVerdict::ThermallyChoked)
      .export_values();

  py::enum_<jihad::dynamics::NozzleKind>(mairbreath, "NozzleKind")
      .value("FixedConvDiv", jihad::dynamics::NozzleKind::FixedConvDiv)
      .value("VariableThroat", jihad::dynamics::NozzleKind::VariableThroat)
      .value("PluggedConvDiv", jihad::dynamics::NozzleKind::PluggedConvDiv)
      .export_values();

  py::enum_<jihad::dynamics::NozzleVerdict>(mairbreath, "NozzleVerdict")
      .value("Choked", jihad::dynamics::NozzleVerdict::Choked)
      .value("Unchoked", jihad::dynamics::NozzleVerdict::Unchoked)
      .value("Overexpanded", jihad::dynamics::NozzleVerdict::Overexpanded)
      .value("Underexpanded", jihad::dynamics::NozzleVerdict::Underexpanded)
      .value("NominalExpansion",
             jihad::dynamics::NozzleVerdict::NominalExpansion)
      .value("Choked_Unphysical",
             jihad::dynamics::NozzleVerdict::Choked_Unphysical)
      .export_values();

  py::enum_<jihad::dynamics::EnvelopeVerdict>(mairbreath, "EnvelopeVerdict")
      .value("Nominal", jihad::dynamics::EnvelopeVerdict::Nominal)
      .value("NearLimit", jihad::dynamics::EnvelopeVerdict::NearLimit)
      .value("Unstart", jihad::dynamics::EnvelopeVerdict::Unstart)
      .value("Flameout", jihad::dynamics::EnvelopeVerdict::Flameout)
      .value("Outside", jihad::dynamics::EnvelopeVerdict::Outside)
      .export_values();

  // ---- Shared spec structs -------------------------------------------
  py::class_<jihad::dynamics::InletGeometry>(mairbreath, "InletGeometry")
      .def(py::init<>())
      .def_readwrite("kind", &jihad::dynamics::InletGeometry::kind)
      .def_readwrite("capture_area_m2",
                     &jihad::dynamics::InletGeometry::capture_area_m2)
      .def_readwrite("cone_half_angle_rad",
                     &jihad::dynamics::InletGeometry::cone_half_angle_rad)
      .def_readwrite(
          "second_cone_half_angle_rad",
          &jihad::dynamics::InletGeometry::second_cone_half_angle_rad)
      .def_readwrite("ramp_angle_rad",
                     &jihad::dynamics::InletGeometry::ramp_angle_rad)
      .def_readwrite("design_mach",
                     &jihad::dynamics::InletGeometry::design_mach);

  py::class_<jihad::dynamics::AirCaptureSpec>(mairbreath, "AirCaptureSpec")
      .def(py::init<>())
      .def_readwrite("capture_area_m2",
                     &jihad::dynamics::AirCaptureSpec::capture_area_m2)
      .def_readwrite("baseline_efficiency",
                     &jihad::dynamics::AirCaptureSpec::baseline_efficiency)
      .def_readwrite("aoa_loss_exponent",
                     &jihad::dynamics::AirCaptureSpec::aoa_loss_exponent)
      .def_readwrite("aoa_critical_rad",
                     &jihad::dynamics::AirCaptureSpec::aoa_critical_rad)
      .def_readwrite("capture_collapse_factor",
                     &jihad::dynamics::AirCaptureSpec::capture_collapse_factor)
      .def_readwrite("mach_design",
                     &jihad::dynamics::AirCaptureSpec::mach_design)
      .def_readwrite("mach_loss_slope",
                     &jihad::dynamics::AirCaptureSpec::mach_loss_slope);

  py::class_<jihad::dynamics::CombustorSpec>(mairbreath, "CombustorSpec")
      .def(py::init<>())
      .def_readwrite("mode", &jihad::dynamics::CombustorSpec::mode)
      .def_readwrite("chamber_volume_m3",
                     &jihad::dynamics::CombustorSpec::chamber_volume_m3)
      .def_readwrite("chamber_area_m2",
                     &jihad::dynamics::CombustorSpec::chamber_area_m2)
      .def_readwrite(
          "fuel_heating_value_J_per_kg",
          &jihad::dynamics::CombustorSpec::fuel_heating_value_J_per_kg)
      .def_readwrite("far_stoichiometric",
                     &jihad::dynamics::CombustorSpec::far_stoichiometric)
      .def_readwrite("lean_blowout_ratio",
                     &jihad::dynamics::CombustorSpec::lean_blowout_ratio)
      .def_readwrite("rich_blowout_ratio",
                     &jihad::dynamics::CombustorSpec::rich_blowout_ratio)
      .def_readwrite("baseline_efficiency",
                     &jihad::dynamics::CombustorSpec::baseline_efficiency)
      .def_readwrite("ignition_delay_ms",
                     &jihad::dynamics::CombustorSpec::ignition_delay_ms)
      .def_readwrite("minimum_residence_time_s",
                     &jihad::dynamics::CombustorSpec::minimum_residence_time_s);

  py::class_<jihad::dynamics::NozzleGeometry>(mairbreath, "NozzleGeometry")
      .def(py::init<>())
      .def_readwrite("kind", &jihad::dynamics::NozzleGeometry::kind)
      .def_readwrite("throat_area_m2",
                     &jihad::dynamics::NozzleGeometry::throat_area_m2)
      .def_readwrite("exit_area_m2",
                     &jihad::dynamics::NozzleGeometry::exit_area_m2)
      .def_readwrite("throat_area_min_m2",
                     &jihad::dynamics::NozzleGeometry::throat_area_min_m2)
      .def_readwrite("throat_area_max_m2",
                     &jihad::dynamics::NozzleGeometry::throat_area_max_m2)
      .def_readwrite("expansion_efficiency",
                     &jihad::dynamics::NozzleGeometry::expansion_efficiency);

  py::class_<jihad::dynamics::PropulsionEnvelope>(mairbreath,
                                                  "PropulsionEnvelope")
      .def(py::init<>())
      .def_readwrite("mach_min", &jihad::dynamics::PropulsionEnvelope::mach_min)
      .def_readwrite("mach_max", &jihad::dynamics::PropulsionEnvelope::mach_max)
      .def_readwrite("mach_design",
                     &jihad::dynamics::PropulsionEnvelope::mach_design)
      .def_readwrite("altitude_min_m",
                     &jihad::dynamics::PropulsionEnvelope::altitude_min_m)
      .def_readwrite("altitude_max_m",
                     &jihad::dynamics::PropulsionEnvelope::altitude_max_m)
      .def_readwrite("alpha_max_rad",
                     &jihad::dynamics::PropulsionEnvelope::alpha_max_rad)
      .def_readwrite("beta_max_rad",
                     &jihad::dynamics::PropulsionEnvelope::beta_max_rad)
      .def_readwrite("near_limit_fraction",
                     &jihad::dynamics::PropulsionEnvelope::near_limit_fraction);

  // Envelope factory helpers — preset Mach/altitude/AoA boxes used by
  // the design-time wizard.  Heiser & Pratt §11.3 numbers.
  mairbreath.def("envelope_for_ramjet", &jihad::dynamics::envelope_for_ramjet);
  mairbreath.def("envelope_for_scramjet",
                 &jihad::dynamics::envelope_for_scramjet);
  mairbreath.def("envelope_for_solid_rocket",
                 &jihad::dynamics::envelope_for_solid_rocket);

  // =====================================================================
  // J-R10.1.2 — RamjetEngine bindings
  //
  // Mirrors `jihad::dynamics::compute_ramjet_thrust` /
  // `step_ramjet_state` from ramjet_engine.hpp verbatim.  Categorised
  // `design_only` per Rule #6 — never linked into a flight binary.
  //
  // Reference rocket: MBDA Meteor BVRAAM (Mach 2-5 ramjet sustainer);
  // C++ test fixture is `make_meteor_like_spec` in
  // test_ramjet_engine.cpp.  Python parity tests in
  // test_ramjet_engine_parity.py replicate the same Meteor-class
  // numbers so a divergence in the binding surfaces as a parity gap
  // rather than a flaky physics test.
  //
  // @req SR-DSN-RAMJET-001 SR-DSN-RAMJET-002 SR-DSN-RAMJET-003
  // =====================================================================
  auto mramjet = m.def_submodule(
      "ramjet",
      "Subsonic-combustion ramjet engine primitive (J-R10.1.2, design_only).");

  py::enum_<jihad::dynamics::RamjetEngineVerdict>(mramjet,
                                                  "RamjetEngineVerdict")
      .value("Idle", jihad::dynamics::RamjetEngineVerdict::Idle)
      .value("Nominal", jihad::dynamics::RamjetEngineVerdict::Nominal)
      .value("Lean", jihad::dynamics::RamjetEngineVerdict::Lean)
      .value("Rich", jihad::dynamics::RamjetEngineVerdict::Rich)
      .value("Unstart", jihad::dynamics::RamjetEngineVerdict::Unstart)
      .value("Flameout", jihad::dynamics::RamjetEngineVerdict::Flameout)
      .value("OutOfFuel", jihad::dynamics::RamjetEngineVerdict::OutOfFuel)
      .value("OutOfEnvelope",
             jihad::dynamics::RamjetEngineVerdict::OutOfEnvelope)
      .export_values();

  py::class_<jihad::dynamics::RamjetEngineSpec>(mramjet, "RamjetEngineSpec")
      .def(py::init<>())
      .def_readwrite("inlet", &jihad::dynamics::RamjetEngineSpec::inlet)
      .def_readwrite("air_capture",
                     &jihad::dynamics::RamjetEngineSpec::air_capture)
      .def_readwrite("combustor", &jihad::dynamics::RamjetEngineSpec::combustor)
      .def_readwrite("nozzle", &jihad::dynamics::RamjetEngineSpec::nozzle)
      .def_readwrite("envelope", &jihad::dynamics::RamjetEngineSpec::envelope)
      .def_readwrite("design_mach",
                     &jihad::dynamics::RamjetEngineSpec::design_mach)
      .def_readwrite("design_altitude_m",
                     &jihad::dynamics::RamjetEngineSpec::design_altitude_m)
      .def_readwrite("fuel_mass_total_kg",
                     &jihad::dynamics::RamjetEngineSpec::fuel_mass_total_kg)
      .def_readwrite("throttle_min",
                     &jihad::dynamics::RamjetEngineSpec::throttle_min)
      .def_readwrite("throttle_max",
                     &jihad::dynamics::RamjetEngineSpec::throttle_max);

  py::class_<jihad::dynamics::RamjetEngineState>(mramjet, "RamjetEngineState")
      .def(py::init<>())
      .def_readwrite("fuel_remaining_kg",
                     &jihad::dynamics::RamjetEngineState::fuel_remaining_kg)
      .def_readwrite(
          "accumulated_burn_time_s",
          &jihad::dynamics::RamjetEngineState::accumulated_burn_time_s);

  py::class_<jihad::dynamics::RamjetEngineInputs>(mramjet, "RamjetEngineInputs")
      .def(py::init<>())
      .def_readwrite("mach", &jihad::dynamics::RamjetEngineInputs::mach)
      .def_readwrite("altitude_m",
                     &jihad::dynamics::RamjetEngineInputs::altitude_m)
      .def_readwrite("alpha_rad",
                     &jihad::dynamics::RamjetEngineInputs::alpha_rad)
      .def_readwrite("beta_rad", &jihad::dynamics::RamjetEngineInputs::beta_rad)
      .def_readwrite("ambient_pressure_Pa",
                     &jihad::dynamics::RamjetEngineInputs::ambient_pressure_Pa)
      .def_readwrite(
          "ambient_temperature_K",
          &jihad::dynamics::RamjetEngineInputs::ambient_temperature_K)
      .def_readwrite(
          "ambient_density_kg_m3",
          &jihad::dynamics::RamjetEngineInputs::ambient_density_kg_m3)
      .def_readwrite("throttle",
                     &jihad::dynamics::RamjetEngineInputs::throttle);

  py::class_<jihad::dynamics::RamjetEngineResult>(mramjet, "RamjetEngineResult")
      .def(py::init<>())
      .def_readonly("thrust_N", &jihad::dynamics::RamjetEngineResult::thrust_N)
      .def_readonly("specific_impulse_s",
                    &jihad::dynamics::RamjetEngineResult::specific_impulse_s)
      .def_readonly("m_dot_air_kg_s",
                    &jihad::dynamics::RamjetEngineResult::m_dot_air_kg_s)
      .def_readonly("m_dot_fuel_kg_s",
                    &jihad::dynamics::RamjetEngineResult::m_dot_fuel_kg_s)
      .def_readonly("pressure_recovery",
                    &jihad::dynamics::RamjetEngineResult::pressure_recovery)
      .def_readonly("T_t4_K", &jihad::dynamics::RamjetEngineResult::T_t4_K)
      .def_readonly("exit_mach",
                    &jihad::dynamics::RamjetEngineResult::exit_mach)
      .def_readonly("exit_velocity_m_s",
                    &jihad::dynamics::RamjetEngineResult::exit_velocity_m_s)
      .def_readonly("verdict", &jihad::dynamics::RamjetEngineResult::verdict)
      .def_readonly("inlet_verdict",
                    &jihad::dynamics::RamjetEngineResult::inlet_verdict)
      .def_readonly("combustor_verdict",
                    &jihad::dynamics::RamjetEngineResult::combustor_verdict)
      .def_readonly("nozzle_verdict",
                    &jihad::dynamics::RamjetEngineResult::nozzle_verdict)
      .def_readonly("envelope_verdict",
                    &jihad::dynamics::RamjetEngineResult::envelope_verdict);

  // Errors derive from std::runtime_error → pybind11 surfaces them as
  // RuntimeError in Python automatically.  Explicit `register_exception`
  // would only be needed for catch-by-type discrimination, which the
  // parity tests do not require.
  mramjet.def("validate_ramjet_engine_spec",
              &jihad::dynamics::validate_ramjet_engine_spec, py::arg("spec"));
  mramjet.def("compute_ramjet_thrust", &jihad::dynamics::compute_ramjet_thrust,
              py::arg("spec"), py::arg("inputs"));
  mramjet.def("step_ramjet_state", &jihad::dynamics::step_ramjet_state,
              py::arg("spec"), py::arg("state"), py::arg("result"),
              py::arg("dt_s"));

  // =====================================================================
  // J-R10.2.2 — ScramjetEngine bindings
  //
  // Mirrors `jihad::dynamics::compute_scramjet_thrust` /
  // `step_scramjet_state` from scramjet_engine.hpp.  Reference rocket:
  // NASA X-43A Hyper-X (M 7 cruise; AIAA-2005-3370).  Categorised
  // `design_only`; never linked into a flight binary on current
  // rocket-boost-glide targets.
  //
  // @req SR-DSN-SCRAMJET-001 SR-DSN-SCRAMJET-002 SR-DSN-SCRAMJET-003
  // =====================================================================
  auto mscramjet =
      m.def_submodule("scramjet", "Supersonic-combustion scramjet engine "
                                  "primitive (J-R10.2.2, design_only).");

  py::enum_<jihad::dynamics::ScramjetEngineVerdict>(mscramjet,
                                                    "ScramjetEngineVerdict")
      .value("Idle", jihad::dynamics::ScramjetEngineVerdict::Idle)
      .value("Nominal", jihad::dynamics::ScramjetEngineVerdict::Nominal)
      .value("BelowLightingMach",
             jihad::dynamics::ScramjetEngineVerdict::BelowLightingMach)
      .value("Flameout", jihad::dynamics::ScramjetEngineVerdict::Flameout)
      .value("Lean", jihad::dynamics::ScramjetEngineVerdict::Lean)
      .value("Rich", jihad::dynamics::ScramjetEngineVerdict::Rich)
      .value("Unstart", jihad::dynamics::ScramjetEngineVerdict::Unstart)
      .value("OutOfFuel", jihad::dynamics::ScramjetEngineVerdict::OutOfFuel)
      .value("OutOfEnvelope",
             jihad::dynamics::ScramjetEngineVerdict::OutOfEnvelope)
      .value("HighEnthalpyDerated",
             jihad::dynamics::ScramjetEngineVerdict::HighEnthalpyDerated)
      .export_values();

  py::class_<jihad::dynamics::ScramjetEngineSpec>(mscramjet,
                                                  "ScramjetEngineSpec")
      .def(py::init<>())
      .def_readwrite("inlet", &jihad::dynamics::ScramjetEngineSpec::inlet)
      .def_readwrite("air_capture",
                     &jihad::dynamics::ScramjetEngineSpec::air_capture)
      .def_readwrite("combustor",
                     &jihad::dynamics::ScramjetEngineSpec::combustor)
      .def_readwrite("nozzle", &jihad::dynamics::ScramjetEngineSpec::nozzle)
      .def_readwrite("envelope", &jihad::dynamics::ScramjetEngineSpec::envelope)
      .def_readwrite("design_mach",
                     &jihad::dynamics::ScramjetEngineSpec::design_mach)
      .def_readwrite("design_altitude_m",
                     &jihad::dynamics::ScramjetEngineSpec::design_altitude_m)
      .def_readwrite("fuel_mass_total_kg",
                     &jihad::dynamics::ScramjetEngineSpec::fuel_mass_total_kg)
      .def_readwrite(
          "minimum_lighting_mach",
          &jihad::dynamics::ScramjetEngineSpec::minimum_lighting_mach)
      .def_readwrite(
          "high_enthalpy_correction",
          &jihad::dynamics::ScramjetEngineSpec::high_enthalpy_correction)
      .def_readwrite("throttle_min",
                     &jihad::dynamics::ScramjetEngineSpec::throttle_min)
      .def_readwrite("throttle_max",
                     &jihad::dynamics::ScramjetEngineSpec::throttle_max);

  py::class_<jihad::dynamics::ScramjetEngineState>(mscramjet,
                                                   "ScramjetEngineState")
      .def(py::init<>())
      .def_readwrite("fuel_remaining_kg",
                     &jihad::dynamics::ScramjetEngineState::fuel_remaining_kg)
      .def_readwrite(
          "accumulated_burn_time_s",
          &jihad::dynamics::ScramjetEngineState::accumulated_burn_time_s);

  py::class_<jihad::dynamics::ScramjetEngineInputs>(mscramjet,
                                                    "ScramjetEngineInputs")
      .def(py::init<>())
      .def_readwrite("mach", &jihad::dynamics::ScramjetEngineInputs::mach)
      .def_readwrite("altitude_m",
                     &jihad::dynamics::ScramjetEngineInputs::altitude_m)
      .def_readwrite("alpha_rad",
                     &jihad::dynamics::ScramjetEngineInputs::alpha_rad)
      .def_readwrite("beta_rad",
                     &jihad::dynamics::ScramjetEngineInputs::beta_rad)
      .def_readwrite(
          "ambient_pressure_Pa",
          &jihad::dynamics::ScramjetEngineInputs::ambient_pressure_Pa)
      .def_readwrite(
          "ambient_temperature_K",
          &jihad::dynamics::ScramjetEngineInputs::ambient_temperature_K)
      .def_readwrite(
          "ambient_density_kg_m3",
          &jihad::dynamics::ScramjetEngineInputs::ambient_density_kg_m3)
      .def_readwrite("throttle",
                     &jihad::dynamics::ScramjetEngineInputs::throttle);

  py::class_<jihad::dynamics::ScramjetEngineResult>(mscramjet,
                                                    "ScramjetEngineResult")
      .def(py::init<>())
      .def_readonly("thrust_N",
                    &jihad::dynamics::ScramjetEngineResult::thrust_N)
      .def_readonly("specific_impulse_s",
                    &jihad::dynamics::ScramjetEngineResult::specific_impulse_s)
      .def_readonly("m_dot_air_kg_s",
                    &jihad::dynamics::ScramjetEngineResult::m_dot_air_kg_s)
      .def_readonly("m_dot_fuel_kg_s",
                    &jihad::dynamics::ScramjetEngineResult::m_dot_fuel_kg_s)
      .def_readonly("pressure_recovery",
                    &jihad::dynamics::ScramjetEngineResult::pressure_recovery)
      .def_readonly("T_t4_K", &jihad::dynamics::ScramjetEngineResult::T_t4_K)
      .def_readonly("exit_mach",
                    &jihad::dynamics::ScramjetEngineResult::exit_mach)
      .def_readonly("exit_velocity_m_s",
                    &jihad::dynamics::ScramjetEngineResult::exit_velocity_m_s)
      .def_readonly(
          "applied_enthalpy_factor",
          &jihad::dynamics::ScramjetEngineResult::applied_enthalpy_factor)
      .def_readonly("verdict", &jihad::dynamics::ScramjetEngineResult::verdict)
      .def_readonly("inlet_verdict",
                    &jihad::dynamics::ScramjetEngineResult::inlet_verdict)
      .def_readonly("combustor_verdict",
                    &jihad::dynamics::ScramjetEngineResult::combustor_verdict)
      .def_readonly("nozzle_verdict",
                    &jihad::dynamics::ScramjetEngineResult::nozzle_verdict)
      .def_readonly("envelope_verdict",
                    &jihad::dynamics::ScramjetEngineResult::envelope_verdict);

  mscramjet.def("validate_scramjet_engine_spec",
                &jihad::dynamics::validate_scramjet_engine_spec,
                py::arg("spec"));
  mscramjet.def("compute_scramjet_thrust",
                &jihad::dynamics::compute_scramjet_thrust, py::arg("spec"),
                py::arg("inputs"));
  mscramjet.def("step_scramjet_state", &jihad::dynamics::step_scramjet_state,
                py::arg("spec"), py::arg("state"), py::arg("result"),
                py::arg("dt_s"));

  // =====================================================================
  // J-R11.0.4 — CameraIntrinsics bindings (pinhole + Brown-Conrady).
  //
  // Lives on the existing `mgnc` submodule so consumers get
  // `jihad_py.gnc.CameraIntrinsics`, matching the C++ namespace
  // `jihad::gnc`.  Single struct + enum + Result + 6 free functions —
  // see camera_intrinsics.hpp for the full algorithm documentation.
  //
  // Vector2 (Eigen::Matrix<Scalar, 2, 1>) is the local pixel-plane
  // alias declared in camera_intrinsics.hpp; pybind11/eigen.h
  // converts it to/from a numpy `(2,)` array automatically — no
  // explicit caster needed.  Vector3 is already wired throughout
  // this module (see mgnc::NavState etc).
  //
  // @req SR-DSN-CAMERA-001 SR-DSN-CAMERA-002 SR-DSN-CAMERA-003
  // =====================================================================
  py::enum_<jihad::gnc::ProjectionVerdict>(mgnc, "ProjectionVerdict")
      .value("InsideImage", jihad::gnc::ProjectionVerdict::InsideImage)
      .value("BehindCamera", jihad::gnc::ProjectionVerdict::BehindCamera)
      .value("OutsideImage", jihad::gnc::ProjectionVerdict::OutsideImage)
      .export_values();

  py::class_<jihad::gnc::CameraIntrinsics>(mgnc, "CameraIntrinsics")
      .def(py::init<>())
      .def_readwrite("fx", &jihad::gnc::CameraIntrinsics::fx)
      .def_readwrite("fy", &jihad::gnc::CameraIntrinsics::fy)
      .def_readwrite("cx", &jihad::gnc::CameraIntrinsics::cx)
      .def_readwrite("cy", &jihad::gnc::CameraIntrinsics::cy)
      .def_readwrite("skew", &jihad::gnc::CameraIntrinsics::skew)
      .def_readwrite("image_width", &jihad::gnc::CameraIntrinsics::image_width)
      .def_readwrite("image_height",
                     &jihad::gnc::CameraIntrinsics::image_height)
      .def_readwrite("pixel_pitch_um",
                     &jihad::gnc::CameraIntrinsics::pixel_pitch_um)
      .def_readwrite("k1", &jihad::gnc::CameraIntrinsics::k1)
      .def_readwrite("k2", &jihad::gnc::CameraIntrinsics::k2)
      .def_readwrite("k3", &jihad::gnc::CameraIntrinsics::k3)
      .def_readwrite("p1", &jihad::gnc::CameraIntrinsics::p1)
      .def_readwrite("p2", &jihad::gnc::CameraIntrinsics::p2)
      // K-matrix accessor mirrors the OpenCV / Hartley-Zisserman 3×3
      // representation.  Computed lazily — the struct stores fx/fy/
      // cx/cy/skew explicitly to avoid Eigen alignment fights through
      // pybind11 (see EKF15 Phase-8 fix preamble at top of this file).
      .def_property_readonly("K", [](const jihad::gnc::CameraIntrinsics &k) {
        Eigen::Matrix<jihad::Scalar, 3, 3> K =
            Eigen::Matrix<jihad::Scalar, 3, 3>::Zero();
        K(0, 0) = k.fx;
        K(0, 1) = k.skew;
        K(0, 2) = k.cx;
        K(1, 1) = k.fy;
        K(1, 2) = k.cy;
        K(2, 2) = 1.0;
        return K;
      });

  py::class_<jihad::gnc::ProjectionResult>(mgnc, "ProjectionResult")
      .def(py::init<>())
      .def_property_readonly(
          "pixel",
          [](const jihad::gnc::ProjectionResult &r) -> jihad::gnc::Vector2 {
            return r.pixel;
          })
      .def_readonly("in_front_of_camera",
                    &jihad::gnc::ProjectionResult::in_front_of_camera)
      .def_readonly("within_image_bounds",
                    &jihad::gnc::ProjectionResult::within_image_bounds)
      .def_readonly("verdict", &jihad::gnc::ProjectionResult::verdict);

  mgnc.def("validate_intrinsics", &jihad::gnc::validate_intrinsics,
           py::arg("K"));

  mgnc.def(
      "project_world_to_pixel",
      [](const jihad::gnc::CameraIntrinsics &K,
         const Eigen::Ref<const jihad::Vector3> &point_camera_frame) {
        return jihad::gnc::project_world_to_pixel(
            K, jihad::Vector3(point_camera_frame));
      },
      py::arg("K"), py::arg("point_camera_frame"));

  mgnc.def(
      "unproject_pixel_to_ray",
      [](const jihad::gnc::CameraIntrinsics &K,
         const Eigen::Ref<const jihad::gnc::Vector2> &pixel, int max_iter,
         jihad::Scalar tolerance) {
        return jihad::gnc::unproject_pixel_to_ray(K, jihad::gnc::Vector2(pixel),
                                                  max_iter, tolerance);
      },
      py::arg("K"), py::arg("pixel"), py::arg("max_iter") = 20,
      py::arg("tolerance") = 1e-9);

  mgnc.def("field_of_view_x_deg", &jihad::gnc::field_of_view_x_deg,
           py::arg("K"));
  mgnc.def("field_of_view_y_deg", &jihad::gnc::field_of_view_y_deg,
           py::arg("K"));

  mgnc.def(
      "apply_brown_conrady",
      [](const jihad::gnc::CameraIntrinsics &K,
         const Eigen::Ref<const jihad::gnc::Vector2> &normalised_xy) {
        return jihad::gnc::apply_brown_conrady(
            K, jihad::gnc::Vector2(normalised_xy));
      },
      py::arg("K"), py::arg("normalised_xy"));

  mgnc.def(
      "undistort_brown_conrady",
      [](const jihad::gnc::CameraIntrinsics &K,
         const Eigen::Ref<const jihad::gnc::Vector2> &distorted_xy,
         int max_iter, jihad::Scalar tolerance) {
        return jihad::gnc::undistort_brown_conrady(
            K, jihad::gnc::Vector2(distorted_xy), max_iter, tolerance);
      },
      py::arg("K"), py::arg("distorted_xy"), py::arg("max_iter") = 20,
      py::arg("tolerance") = 1e-9);

  // =====================================================================
  // J-R11.0.4 — PointSpreadFunction bindings (Airy + Gaussian + composite).
  //
  // @req SR-DSN-PSF-001 SR-DSN-PSF-002 SR-DSN-PSF-003
  // =====================================================================
  py::enum_<jihad::gnc::PsfKind>(mgnc, "PsfKind")
      .value("Airy", jihad::gnc::PsfKind::Airy)
      .value("Gaussian", jihad::gnc::PsfKind::Gaussian)
      .value("Composite", jihad::gnc::PsfKind::Composite)
      .export_values();

  py::class_<jihad::gnc::AiryDiskSpec>(mgnc, "AiryDiskSpec")
      .def(py::init<>())
      .def_readwrite("wavelength_m", &jihad::gnc::AiryDiskSpec::wavelength_m)
      .def_readwrite("aperture_diameter_m",
                     &jihad::gnc::AiryDiskSpec::aperture_diameter_m)
      .def_readwrite("focal_length_m",
                     &jihad::gnc::AiryDiskSpec::focal_length_m)
      .def_readwrite("pixel_pitch_m", &jihad::gnc::AiryDiskSpec::pixel_pitch_m);

  py::class_<jihad::gnc::GaussianPsfSpec>(mgnc, "GaussianPsfSpec")
      .def(py::init<>())
      .def_readwrite("sigma_pixels", &jihad::gnc::GaussianPsfSpec::sigma_pixels)
      .def_readwrite("cn2_m2_per_3", &jihad::gnc::GaussianPsfSpec::cn2_m2_per_3)
      .def_readwrite("wavelength_m", &jihad::gnc::GaussianPsfSpec::wavelength_m)
      .def_readwrite("aperture_diameter_m",
                     &jihad::gnc::GaussianPsfSpec::aperture_diameter_m);

  py::class_<jihad::gnc::CompositePsfSpec>(mgnc, "CompositePsfSpec")
      .def(py::init<>())
      .def_readwrite("airy", &jihad::gnc::CompositePsfSpec::airy)
      .def_readwrite("gauss", &jihad::gnc::CompositePsfSpec::gauss);

  py::class_<jihad::gnc::AiryMetrics>(mgnc, "AiryMetrics")
      .def(py::init<>())
      .def_readonly("airy_radius_m", &jihad::gnc::AiryMetrics::airy_radius_m)
      .def_readonly("airy_radius_pixels",
                    &jihad::gnc::AiryMetrics::airy_radius_pixels)
      .def_readonly("fwhm_pixels", &jihad::gnc::AiryMetrics::fwhm_pixels)
      .def_readonly("peak_intensity_normalised",
                    &jihad::gnc::AiryMetrics::peak_intensity_normalised)
      .def_readonly("encircled_energy_50pct_pixels",
                    &jihad::gnc::AiryMetrics::encircled_energy_50pct_pixels)
      .def_readonly("encircled_energy_80pct_pixels",
                    &jihad::gnc::AiryMetrics::encircled_energy_80pct_pixels);

  py::class_<jihad::gnc::GaussianMetrics>(mgnc, "GaussianMetrics")
      .def(py::init<>())
      .def_readonly("sigma_pixels", &jihad::gnc::GaussianMetrics::sigma_pixels)
      .def_readonly("fwhm_pixels", &jihad::gnc::GaussianMetrics::fwhm_pixels)
      .def_readonly("strehl_ratio", &jihad::gnc::GaussianMetrics::strehl_ratio);

  py::class_<jihad::gnc::CompositeMetrics>(mgnc, "CompositeMetrics")
      .def(py::init<>())
      .def_readonly("airy", &jihad::gnc::CompositeMetrics::airy)
      .def_readonly("gauss", &jihad::gnc::CompositeMetrics::gauss)
      .def_readonly("effective_fwhm_pixels",
                    &jihad::gnc::CompositeMetrics::effective_fwhm_pixels)
      .def_readonly("dominant_kind_label",
                    &jihad::gnc::CompositeMetrics::dominant_kind_label);

  mgnc.def("validate_airy_spec", &jihad::gnc::validate_airy_spec,
           py::arg("spec"));
  mgnc.def("validate_gaussian_spec", &jihad::gnc::validate_gaussian_spec,
           py::arg("spec"));

  mgnc.def("compute_airy_metrics", &jihad::gnc::compute_airy_metrics,
           py::arg("spec"));
  mgnc.def("compute_gaussian_metrics", &jihad::gnc::compute_gaussian_metrics,
           py::arg("spec"));
  mgnc.def("compute_composite_metrics", &jihad::gnc::compute_composite_metrics,
           py::arg("spec"));

  mgnc.def("strehl_ratio_from_cn2", &jihad::gnc::strehl_ratio_from_cn2,
           py::arg("cn2_integral_m2_per_3"), py::arg("wavelength_m"),
           py::arg("aperture_diameter_m"));

  mgnc.def("apply_gaussian_blur", &jihad::gnc::apply_gaussian_blur,
           py::arg("image"), py::arg("sigma_pixels"));

  mgnc.def("airy_intensity_at_pixel_radius",
           &jihad::gnc::airy_intensity_at_pixel_radius, py::arg("r_pixels"),
           py::arg("spec"));

  // =====================================================================
  // J-R11.0.4 — PixelDetectorNoise bindings.
  //
  // @req SR-DSN-DETNOISE-001 SR-DSN-DETNOISE-002 SR-DSN-DETNOISE-003
  // =====================================================================
  py::enum_<jihad::gnc::NoiseRegime>(mgnc, "NoiseRegime")
      .value("ReadNoiseLimited", jihad::gnc::NoiseRegime::ReadNoiseLimited)
      .value("ShotNoiseLimited", jihad::gnc::NoiseRegime::ShotNoiseLimited)
      .value("FpnLimited", jihad::gnc::NoiseRegime::FpnLimited)
      .value("DarkCurrentLimited", jihad::gnc::NoiseRegime::DarkCurrentLimited)
      .value("Saturated", jihad::gnc::NoiseRegime::Saturated)
      .export_values();

  py::class_<jihad::gnc::DetectorNoiseSpec>(mgnc, "DetectorNoiseSpec")
      .def(py::init<>())
      .def_readwrite("read_noise_e_rms",
                     &jihad::gnc::DetectorNoiseSpec::read_noise_e_rms)
      .def_readwrite("dark_current_rate_e_per_s",
                     &jihad::gnc::DetectorNoiseSpec::dark_current_rate_e_per_s)
      .def_readwrite("reference_temperature_C",
                     &jihad::gnc::DetectorNoiseSpec::reference_temperature_C)
      .def_readwrite("dark_current_doubling_K",
                     &jihad::gnc::DetectorNoiseSpec::dark_current_doubling_K)
      .def_readwrite("fpn_fraction_of_signal",
                     &jihad::gnc::DetectorNoiseSpec::fpn_fraction_of_signal)
      .def_readwrite("full_well_e", &jihad::gnc::DetectorNoiseSpec::full_well_e)
      .def_readwrite("adc_gain_e_per_adu",
                     &jihad::gnc::DetectorNoiseSpec::adc_gain_e_per_adu);

  py::class_<jihad::gnc::NoiseComponents>(mgnc, "NoiseComponents")
      .def(py::init<>())
      .def_readonly("read_noise_e", &jihad::gnc::NoiseComponents::read_noise_e)
      .def_readonly("shot_noise_e", &jihad::gnc::NoiseComponents::shot_noise_e)
      .def_readonly("dark_noise_e", &jihad::gnc::NoiseComponents::dark_noise_e)
      .def_readonly("fpn_noise_e", &jihad::gnc::NoiseComponents::fpn_noise_e)
      .def_readonly("total_noise_e",
                    &jihad::gnc::NoiseComponents::total_noise_e)
      .def_readonly("snr_db", &jihad::gnc::NoiseComponents::snr_db)
      .def_readonly("snr_linear", &jihad::gnc::NoiseComponents::snr_linear)
      .def_readonly("dark_signal_e",
                    &jihad::gnc::NoiseComponents::dark_signal_e)
      .def_readonly("dominant_regime",
                    &jihad::gnc::NoiseComponents::dominant_regime);

  mgnc.def("validate_detector_spec", &jihad::gnc::validate_detector_spec,
           py::arg("spec"));

  mgnc.def("compute_noise_components", &jihad::gnc::compute_noise_components,
           py::arg("spec"), py::arg("signal_electrons"),
           py::arg("integration_time_s"), py::arg("temperature_C"));

  mgnc.def("inject_detector_noise", &jihad::gnc::inject_detector_noise,
           py::arg("image_electrons"), py::arg("spec"),
           py::arg("integration_time_s"), py::arg("temperature_C"),
           py::arg("seed"));

  mgnc.def("dark_signal_electrons", &jihad::gnc::dark_signal_electrons,
           py::arg("spec"), py::arg("integration_time_s"),
           py::arg("temperature_C"));

  // =====================================================================
  // J-R11.1.1 — IRSignature bindings (Planck radiance, band integration).
  //
  // @req SR-DSN-IRSIG-001 SR-DSN-IRSIG-002 SR-DSN-IRSIG-003
  // =====================================================================
  py::register_exception<jihad::gnc::IRSignatureError>(mgnc,
                                                       "IRSignatureError");

  py::enum_<jihad::gnc::SpectralBand>(mgnc, "SpectralBand")
      .value("Visible", jihad::gnc::SpectralBand::Visible)
      .value("NIR", jihad::gnc::SpectralBand::NIR)
      .value("SWIR", jihad::gnc::SpectralBand::SWIR)
      .value("MWIR", jihad::gnc::SpectralBand::MWIR)
      .value("LWIR", jihad::gnc::SpectralBand::LWIR);

  py::class_<jihad::gnc::SpectralBandLimits>(mgnc, "SpectralBandLimits")
      .def(py::init<>())
      .def_readwrite("lambda_min_m",
                     &jihad::gnc::SpectralBandLimits::lambda_min_m)
      .def_readwrite("lambda_max_m",
                     &jihad::gnc::SpectralBandLimits::lambda_max_m);

  py::class_<jihad::gnc::IRSignatureSpec>(mgnc, "IRSignatureSpec")
      .def(py::init<>())
      .def_readwrite("surface_temperature_K",
                     &jihad::gnc::IRSignatureSpec::surface_temperature_K)
      .def_readwrite("emissivity", &jihad::gnc::IRSignatureSpec::emissivity)
      .def_readwrite("projected_area_m2",
                     &jihad::gnc::IRSignatureSpec::projected_area_m2)
      .def_readwrite("band", &jihad::gnc::IRSignatureSpec::band)
      .def_readwrite("cosine_exponent",
                     &jihad::gnc::IRSignatureSpec::cosine_exponent)
      .def_readwrite("plume_temperature_K",
                     &jihad::gnc::IRSignatureSpec::plume_temperature_K)
      .def_readwrite("plume_emissivity",
                     &jihad::gnc::IRSignatureSpec::plume_emissivity)
      .def_readwrite("plume_area_m2",
                     &jihad::gnc::IRSignatureSpec::plume_area_m2)
      .def_readwrite("plume_view_factor",
                     &jihad::gnc::IRSignatureSpec::plume_view_factor);

  py::class_<jihad::gnc::IRSignatureResult>(mgnc, "IRSignatureResult")
      .def(py::init<>())
      .def_readonly(
          "band_radiance_body_W_per_m2_sr",
          &jihad::gnc::IRSignatureResult::band_radiance_body_W_per_m2_sr)
      .def_readonly(
          "band_radiance_plume_W_per_m2_sr",
          &jihad::gnc::IRSignatureResult::band_radiance_plume_W_per_m2_sr)
      .def_readonly("intensity_body_W_per_sr",
                    &jihad::gnc::IRSignatureResult::intensity_body_W_per_sr)
      .def_readonly("intensity_plume_W_per_sr",
                    &jihad::gnc::IRSignatureResult::intensity_plume_W_per_sr)
      .def_readonly("intensity_total_W_per_sr",
                    &jihad::gnc::IRSignatureResult::intensity_total_W_per_sr)
      .def_readonly("projected_area_effective_m2",
                    &jihad::gnc::IRSignatureResult::projected_area_effective_m2)
      .def_readonly("view_angle_rad",
                    &jihad::gnc::IRSignatureResult::view_angle_rad);

  mgnc.attr("PLANCK_CONSTANT_JS") = jihad::gnc::PLANCK_CONSTANT_JS;
  mgnc.attr("LIGHT_SPEED_M_S") = jihad::gnc::LIGHT_SPEED_M_S;
  mgnc.attr("BOLTZMANN_CONSTANT_J_PER_K") =
      jihad::gnc::BOLTZMANN_CONSTANT_J_PER_K;

  mgnc.def("band_limits", &jihad::gnc::band_limits, py::arg("band"));

  mgnc.def("validate_ir_signature_spec",
           &jihad::gnc::validate_ir_signature_spec, py::arg("spec"));

  mgnc.def("planck_radiance", &jihad::gnc::planck_radiance,
           py::arg("wavelength_m"), py::arg("temperature_K"));

  mgnc.def("band_integrated_radiance", &jihad::gnc::band_integrated_radiance,
           py::arg("temperature_K"), py::arg("emissivity"), py::arg("band"),
           py::arg("samples") = 1024);

  mgnc.def("compute_ir_signature", &jihad::gnc::compute_ir_signature,
           py::arg("spec"), py::arg("view_angle_rad"));

  // =====================================================================
  // J-R11.1.2 — RadarCrossSection bindings (RCS model, canonical targets).
  //
  // @req SR-DSN-RCS-001 SR-DSN-RCS-002 SR-DSN-RCS-003
  // =====================================================================
  py::register_exception<jihad::gnc::RCSError>(mgnc, "RCSError");

  py::enum_<jihad::gnc::RadarFrequencyBand>(mgnc, "RadarFrequencyBand")
      .value("L", jihad::gnc::RadarFrequencyBand::L)
      .value("S", jihad::gnc::RadarFrequencyBand::S)
      .value("C", jihad::gnc::RadarFrequencyBand::C)
      .value("X", jihad::gnc::RadarFrequencyBand::X)
      .value("Ku", jihad::gnc::RadarFrequencyBand::Ku)
      .value("Ka", jihad::gnc::RadarFrequencyBand::Ka)
      .value("W", jihad::gnc::RadarFrequencyBand::W);

  py::enum_<jihad::gnc::RadarPolarization>(mgnc, "RadarPolarization")
      .value("HH", jihad::gnc::RadarPolarization::HH)
      .value("HV", jihad::gnc::RadarPolarization::HV)
      .value("VV", jihad::gnc::RadarPolarization::VV);

  py::enum_<jihad::gnc::CanonicalTarget>(mgnc, "CanonicalTarget")
      .value("Sphere", jihad::gnc::CanonicalTarget::Sphere)
      .value("FlatPlate", jihad::gnc::CanonicalTarget::FlatPlate)
      .value("DihedralCorner", jihad::gnc::CanonicalTarget::DihedralCorner)
      .value("TrihedralCorner", jihad::gnc::CanonicalTarget::TrihedralCorner)
      .value("CylinderBroadside",
             jihad::gnc::CanonicalTarget::CylinderBroadside);

  py::class_<jihad::gnc::RCSSpec>(mgnc, "RCSSpec")
      .def(py::init<>())
      .def_readwrite("baseline_rcs_m2_by_band",
                     &jihad::gnc::RCSSpec::baseline_rcs_m2_by_band)
      .def_readwrite("azimuth_samples", &jihad::gnc::RCSSpec::azimuth_samples)
      .def_readwrite("elevation_samples",
                     &jihad::gnc::RCSSpec::elevation_samples)
      .def_property(
          "aspect_modulation_db",
          [](const jihad::gnc::RCSSpec &s) -> Eigen::MatrixXd {
            return s.aspect_modulation_db;
          },
          [](jihad::gnc::RCSSpec &s,
             const Eigen::Ref<const Eigen::MatrixXd> &m) {
            s.aspect_modulation_db = m;
          })
      .def_readwrite("polarization_ratio_hh",
                     &jihad::gnc::RCSSpec::polarization_ratio_hh)
      .def_readwrite("polarization_ratio_hv",
                     &jihad::gnc::RCSSpec::polarization_ratio_hv)
      .def_readwrite("polarization_ratio_vv",
                     &jihad::gnc::RCSSpec::polarization_ratio_vv)
      .def_readwrite("stealth_coating_factor",
                     &jihad::gnc::RCSSpec::stealth_coating_factor)
      .def_readwrite("fallback_rcs_m2", &jihad::gnc::RCSSpec::fallback_rcs_m2);

  py::class_<jihad::gnc::RCSQuery>(mgnc, "RCSQuery")
      .def(py::init<>())
      .def_readwrite("azimuth_deg", &jihad::gnc::RCSQuery::azimuth_deg)
      .def_readwrite("elevation_deg", &jihad::gnc::RCSQuery::elevation_deg)
      .def_readwrite("band", &jihad::gnc::RCSQuery::band)
      .def_readwrite("polarization", &jihad::gnc::RCSQuery::polarization);

  py::class_<jihad::gnc::RCSResult>(mgnc, "RCSResult")
      .def(py::init<>())
      .def_readonly("rcs_m2", &jihad::gnc::RCSResult::rcs_m2)
      .def_readonly("rcs_dbsm", &jihad::gnc::RCSResult::rcs_dbsm)
      .def_readonly("baseline_rcs_m2", &jihad::gnc::RCSResult::baseline_rcs_m2)
      .def_readonly("aspect_modulation_db",
                    &jihad::gnc::RCSResult::aspect_modulation_db)
      .def_readonly("polarization_factor",
                    &jihad::gnc::RCSResult::polarization_factor)
      .def_readonly("stealth_factor", &jihad::gnc::RCSResult::stealth_factor)
      .def_readonly("used_fallback", &jihad::gnc::RCSResult::used_fallback);

  mgnc.def("validate_rcs_spec", &jihad::gnc::validate_rcs_spec,
           py::arg("spec"));

  mgnc.def("compute_rcs", &jihad::gnc::compute_rcs, py::arg("spec"),
           py::arg("query"));

  mgnc.def("make_uniform_rcs_spec", &jihad::gnc::make_uniform_rcs_spec,
           py::arg("baseline_m2_all_bands"));

  mgnc.def("canonical_rcs_m2", &jihad::gnc::canonical_rcs_m2, py::arg("kind"),
           py::arg("freq_hz"), py::arg("size_a_m"), py::arg("size_b_m") = 0.0);

  // =====================================================================
  // J-R11.1.3 — VisualSignature bindings (Lambertian + Phong reflectance).
  //
  // @req SR-DSN-VISIG-001 SR-DSN-VISIG-002 SR-DSN-VISIG-003
  // =====================================================================
  py::register_exception<jihad::gnc::VisualSignatureError>(
      mgnc, "VisualSignatureError");

  py::enum_<jihad::gnc::VisualVerdict>(mgnc, "VisualVerdict")
      .value("DirectSunlight", jihad::gnc::VisualVerdict::DirectSunlight)
      .value("LowSun", jihad::gnc::VisualVerdict::LowSun)
      .value("Backlit", jihad::gnc::VisualVerdict::Backlit)
      .value("Night", jihad::gnc::VisualVerdict::Night)
      .value("Shadowed", jihad::gnc::VisualVerdict::Shadowed);

  py::class_<jihad::gnc::VisualSignatureSpec>(mgnc, "VisualSignatureSpec")
      .def(py::init<>())
      .def_readwrite("albedo", &jihad::gnc::VisualSignatureSpec::albedo)
      .def_readwrite("specular_fraction",
                     &jihad::gnc::VisualSignatureSpec::specular_fraction)
      .def_readwrite("silhouette_area_m2",
                     &jihad::gnc::VisualSignatureSpec::silhouette_area_m2)
      .def_readwrite("cosine_exponent",
                     &jihad::gnc::VisualSignatureSpec::cosine_exponent)
      .def_readwrite(
          "solar_irradiance_W_per_m2",
          &jihad::gnc::VisualSignatureSpec::solar_irradiance_W_per_m2)
      .def_readwrite("color_temperature_K",
                     &jihad::gnc::VisualSignatureSpec::color_temperature_K);

  py::class_<jihad::gnc::VisualSignatureResult>(mgnc, "VisualSignatureResult")
      .def(py::init<>())
      .def_readonly(
          "irradiance_on_target_W_per_m2",
          &jihad::gnc::VisualSignatureResult::irradiance_on_target_W_per_m2)
      .def_readonly(
          "diffuse_radiance_W_per_m2_sr",
          &jihad::gnc::VisualSignatureResult::diffuse_radiance_W_per_m2_sr)
      .def_readonly(
          "specular_radiance_W_per_m2_sr",
          &jihad::gnc::VisualSignatureResult::specular_radiance_W_per_m2_sr)
      .def_readonly(
          "total_radiance_W_per_m2_sr",
          &jihad::gnc::VisualSignatureResult::total_radiance_W_per_m2_sr)
      .def_readonly(
          "projected_area_effective_m2",
          &jihad::gnc::VisualSignatureResult::projected_area_effective_m2)
      .def_readonly("intensity_W_per_sr",
                    &jihad::gnc::VisualSignatureResult::intensity_W_per_sr)
      .def_readonly("sun_zenith_rad",
                    &jihad::gnc::VisualSignatureResult::sun_zenith_rad)
      .def_readonly("verdict", &jihad::gnc::VisualSignatureResult::verdict);

  mgnc.attr("SOLAR_CONSTANT_W_PER_M2") = jihad::gnc::SOLAR_CONSTANT_W_PER_M2;
  mgnc.attr("SOLAR_VISIBLE_FRACTION") = jihad::gnc::SOLAR_VISIBLE_FRACTION;
  mgnc.attr("SOLAR_VISIBLE_W_PER_M2") = jihad::gnc::SOLAR_VISIBLE_W_PER_M2;

  mgnc.def("validate_visual_signature_spec",
           &jihad::gnc::validate_visual_signature_spec, py::arg("spec"));

  mgnc.def("compute_visual_signature", &jihad::gnc::compute_visual_signature,
           py::arg("spec"), py::arg("sun_zenith_rad"),
           py::arg("target_view_angle_rad"),
           py::arg("sun_to_observer_angle_rad"));

  // =====================================================================
  // J-R11.3.1 — GimbalDynamics bindings.
  //
  // Two-axis (azimuth, elevation) gimbal with semi-implicit Euler
  // integration, body-isolation subtraction, cross-axis gyroscopic
  // coupling, hard slew/accel/angle saturation, and per-axis
  // verdict cascade (Ekstrand 2001 § III, Hilkert 2008 § II,
  // Garnell § 12.2, Zarchan Ch. 16).
  //
  // Per-axis fields are `std::array<Scalar, 2>` (index 0 = azimuth,
  // index 1 = elevation).  `pybind11/stl.h` (already included at
  // the top of this file) converts std::array to a Python list
  // by COPY — assigning `spec.axis_inertia_kg_m2 = [0.005, 0.005]`
  // works, but mutating individual elements via
  // `spec.axis_inertia_kg_m2[0] = ...` modifies a temporary list,
  // NOT the C++ struct.  All callers (including the parity tests
  // sibling to this file) follow the whole-array assignment
  // convention.
  //
  // @req SR-DSN-GIMBAL-001 SR-DSN-GIMBAL-002 SR-DSN-GIMBAL-003
  // =====================================================================
  py::register_exception<jihad::gnc::GimbalDynamicsError>(
      mgnc, "GimbalDynamicsError");

  py::enum_<jihad::gnc::GimbalVerdict>(mgnc, "GimbalVerdict")
      .value("Nominal", jihad::gnc::GimbalVerdict::Nominal)
      .value("SlewLimited", jihad::gnc::GimbalVerdict::SlewLimited)
      .value("AccelLimited", jihad::gnc::GimbalVerdict::AccelLimited)
      .value("Stalled", jihad::gnc::GimbalVerdict::Stalled)
      .value("InstabilityRisk", jihad::gnc::GimbalVerdict::InstabilityRisk)
      .export_values();

  py::class_<jihad::gnc::GimbalSpec>(mgnc, "GimbalSpec")
      .def(py::init<>())
      .def_readwrite("axis_inertia_kg_m2",
                     &jihad::gnc::GimbalSpec::axis_inertia_kg_m2)
      .def_readwrite("damping_coefficient_Nms",
                     &jihad::gnc::GimbalSpec::damping_coefficient_Nms)
      .def_readwrite("spring_constant_Nm_per_rad",
                     &jihad::gnc::GimbalSpec::spring_constant_Nm_per_rad)
      .def_readwrite("slew_rate_max_rad_s",
                     &jihad::gnc::GimbalSpec::slew_rate_max_rad_s)
      .def_readwrite("accel_max_rad_s2",
                     &jihad::gnc::GimbalSpec::accel_max_rad_s2)
      .def_readwrite("cross_coupling_factor",
                     &jihad::gnc::GimbalSpec::cross_coupling_factor)
      .def_readwrite("body_isolation_factor",
                     &jihad::gnc::GimbalSpec::body_isolation_factor)
      .def_readwrite("angle_limit_rad",
                     &jihad::gnc::GimbalSpec::angle_limit_rad);

  py::class_<jihad::gnc::GimbalState>(mgnc, "GimbalState")
      .def(py::init<>())
      .def_readwrite("theta_rad", &jihad::gnc::GimbalState::theta_rad)
      .def_readwrite("theta_dot_rad_s",
                     &jihad::gnc::GimbalState::theta_dot_rad_s);

  py::class_<jihad::gnc::GimbalInputs>(mgnc, "GimbalInputs")
      .def(py::init<>())
      .def_readwrite("torque_command_Nm",
                     &jihad::gnc::GimbalInputs::torque_command_Nm)
      .def_readwrite("body_angular_accel_rad_s2",
                     &jihad::gnc::GimbalInputs::body_angular_accel_rad_s2);

  py::class_<jihad::gnc::GimbalStepResult>(mgnc, "GimbalStepResult")
      .def(py::init<>())
      .def_readonly("new_state", &jihad::gnc::GimbalStepResult::new_state)
      .def_readonly("verdict_per_axis_az",
                    &jihad::gnc::GimbalStepResult::verdict_per_axis_az)
      .def_readonly("verdict_per_axis_el",
                    &jihad::gnc::GimbalStepResult::verdict_per_axis_el)
      .def_readonly("applied_torque_Nm",
                    &jihad::gnc::GimbalStepResult::applied_torque_Nm)
      .def_readonly("theta_ddot_rad_s2",
                    &jihad::gnc::GimbalStepResult::theta_ddot_rad_s2);

  py::class_<jihad::gnc::AxisResponse>(mgnc, "AxisResponse")
      .def(py::init<>())
      .def_readonly("natural_frequency_rad_s",
                    &jihad::gnc::AxisResponse::natural_frequency_rad_s)
      .def_readonly("damping_ratio", &jihad::gnc::AxisResponse::damping_ratio)
      .def_readonly("settling_time_s",
                    &jihad::gnc::AxisResponse::settling_time_s)
      .def_readonly("overshoot_percent",
                    &jihad::gnc::AxisResponse::overshoot_percent);

  mgnc.def("validate_gimbal_spec", &jihad::gnc::validate_gimbal_spec,
           py::arg("spec"),
           "Range-check the mechanical parameters; throws "
           "GimbalDynamicsError on invalid inputs.");

  // The C++ entry point is named `step_gimbal` (NOT
  // `step_gimbal_dynamics` — the latter name appeared in early
  // R11.3 drafts but the production header settled on the shorter
  // form).  Bind under the production name AND alias the longer
  // name so the consumer in `seeker_report_extensions.py` and the
  // R11.3.1 smoke check both succeed.
  mgnc.def(
      "step_gimbal",
      [](const jihad::gnc::GimbalSpec &spec,
         const jihad::gnc::GimbalState &state,
         const jihad::gnc::GimbalInputs &inputs, jihad::Scalar dt_s) {
        return jihad::gnc::step_gimbal(spec, state, inputs, dt_s);
      },
      py::arg("spec"), py::arg("state"), py::arg("inputs"), py::arg("dt_s"),
      "Advance the two-axis gimbal dynamics by one timestep "
      "via semi-implicit Euler.  Returns a GimbalStepResult "
      "carrying the new state, per-axis verdicts, applied "
      "torque, and computed angular acceleration.");
  mgnc.def(
      "step_gimbal_dynamics",
      [](const jihad::gnc::GimbalSpec &spec,
         const jihad::gnc::GimbalState &state,
         const jihad::gnc::GimbalInputs &inputs, jihad::Scalar dt_s) {
        return jihad::gnc::step_gimbal(spec, state, inputs, dt_s);
      },
      py::arg("spec"), py::arg("state"), py::arg("inputs"), py::arg("dt_s"),
      "Alias for step_gimbal — preserved so the long-form name "
      "used in early R11.3 design docs still resolves.");

  mgnc.def("axis_response_metrics", &jihad::gnc::axis_response_metrics,
           py::arg("inertia_J"), py::arg("damping_c"), py::arg("spring_k"),
           "Return the (ω_n, ζ, settling time, overshoot) tuple "
           "for a single second-order axis.");

  // =====================================================================
  // J-R11.3.2 — GimbalControlLoop bindings.
  //
  // PI controller wrapping the GimbalDynamics primitive with
  // conditional-integration anti-windup (Bohn & Atherton 1995),
  // per-axis Kp/Ki, integrator hard-clamp, and a 5-state verdict
  // cascade (Tracking < Slewing < Saturated < Stalled <
  // Instability).
  //
  // `los_unit_to_az_el` is declared `inline` in the header — we
  // wrap it in a lambda so pybind takes the lambda's address
  // rather than chasing the missing translation-unit-local
  // out-of-line symbol.
  //
  // @req SR-DSN-GIMBAL-CTRL-001
  // =====================================================================
  py::enum_<jihad::gnc::GimbalControlVerdict>(mgnc, "GimbalControlVerdict")
      .value("Tracking", jihad::gnc::GimbalControlVerdict::Tracking)
      .value("Slewing", jihad::gnc::GimbalControlVerdict::Slewing)
      .value("Saturated", jihad::gnc::GimbalControlVerdict::Saturated)
      .value("Stalled", jihad::gnc::GimbalControlVerdict::Stalled)
      .value("Instability", jihad::gnc::GimbalControlVerdict::Instability)
      .export_values();

  py::class_<jihad::gnc::GimbalControlSpec>(mgnc, "GimbalControlSpec")
      .def(py::init<>())
      .def_readwrite("kp_az", &jihad::gnc::GimbalControlSpec::kp_az)
      .def_readwrite("ki_az", &jihad::gnc::GimbalControlSpec::ki_az)
      .def_readwrite("kp_el", &jihad::gnc::GimbalControlSpec::kp_el)
      .def_readwrite("ki_el", &jihad::gnc::GimbalControlSpec::ki_el)
      .def_readwrite("integrator_clamp",
                     &jihad::gnc::GimbalControlSpec::integrator_clamp)
      .def_readwrite("dynamics", &jihad::gnc::GimbalControlSpec::dynamics);

  py::class_<jihad::gnc::GimbalControlState>(mgnc, "GimbalControlState")
      .def(py::init<>())
      .def_readwrite("dynamics", &jihad::gnc::GimbalControlState::dynamics)
      .def_readwrite("integrator_az",
                     &jihad::gnc::GimbalControlState::integrator_az)
      .def_readwrite("integrator_el",
                     &jihad::gnc::GimbalControlState::integrator_el)
      .def_readwrite("last_cmd_az_rad",
                     &jihad::gnc::GimbalControlState::last_cmd_az_rad)
      .def_readwrite("last_cmd_el_rad",
                     &jihad::gnc::GimbalControlState::last_cmd_el_rad)
      .def_readwrite("last_verdict_az",
                     &jihad::gnc::GimbalControlState::last_verdict_az)
      .def_readwrite("last_verdict_el",
                     &jihad::gnc::GimbalControlState::last_verdict_el);

  py::class_<jihad::gnc::GimbalControlInputs>(mgnc, "GimbalControlInputs")
      .def(py::init<>())
      .def_readwrite("target_az_rad",
                     &jihad::gnc::GimbalControlInputs::target_az_rad)
      .def_readwrite("target_el_rad",
                     &jihad::gnc::GimbalControlInputs::target_el_rad)
      .def_readwrite("body_alpha_az_rad_s2",
                     &jihad::gnc::GimbalControlInputs::body_alpha_az_rad_s2)
      .def_readwrite("body_alpha_el_rad_s2",
                     &jihad::gnc::GimbalControlInputs::body_alpha_el_rad_s2)
      .def_readwrite("dt_s", &jihad::gnc::GimbalControlInputs::dt_s);

  py::class_<jihad::gnc::GimbalControlResult>(mgnc, "GimbalControlResult")
      .def(py::init<>())
      .def_readonly("verdict", &jihad::gnc::GimbalControlResult::verdict)
      .def_readonly("dynamics_result",
                    &jihad::gnc::GimbalControlResult::dynamics_result)
      .def_readonly("error_az_rad",
                    &jihad::gnc::GimbalControlResult::error_az_rad)
      .def_readonly("error_el_rad",
                    &jihad::gnc::GimbalControlResult::error_el_rad)
      .def_readonly("tau_cmd_az", &jihad::gnc::GimbalControlResult::tau_cmd_az)
      .def_readonly("tau_cmd_el", &jihad::gnc::GimbalControlResult::tau_cmd_el);

  py::class_<jihad::gnc::AzEl>(mgnc, "AzEl")
      .def(py::init<>())
      .def_readwrite("az_rad", &jihad::gnc::AzEl::az_rad)
      .def_readwrite("el_rad", &jihad::gnc::AzEl::el_rad);

  mgnc.def("make_default_control_state",
           &jihad::gnc::make_default_control_state,
           "Zero-initialised GimbalControlState (integrators = 0, "
           "last verdicts = Nominal).");

  mgnc.def(
      "step_gimbal_control",
      [](const jihad::gnc::GimbalControlSpec &spec,
         jihad::gnc::GimbalControlState &state,
         const jihad::gnc::GimbalControlInputs &inputs) {
        return jihad::gnc::step_gimbal_control(spec, state, inputs);
      },
      py::arg("spec"), py::arg("state"), py::arg("inputs"),
      "Advance the PI controller + wrapped GimbalDynamics by "
      "one tick.  `state` is mutated in place (integrators, "
      "cached verdicts, dynamics state).");

  mgnc.def(
      "los_unit_to_az_el",
      [](jihad::Scalar los_x, jihad::Scalar los_y, jihad::Scalar los_z) {
        return jihad::gnc::los_unit_to_az_el(los_x, los_y, los_z);
      },
      py::arg("los_x"), py::arg("los_y"), py::arg("los_z"),
      "Convert a body-frame LOS unit vector (+X forward, "
      "+Y right, +Z down) into the (azimuth, elevation) pair "
      "needed to point a strapdown gimbal at it.");

  // =====================================================================
  // J-R11.5.1-NEW — SmokeObscuration bindings.
  //
  // Visible-band Beer–Lambert extinction of a line-of-sight by a
  // localised, time-evolving smoke cloud (CS / WP / HC / diesel
  // fog / custom).  Sister to atmospheric_transmittance.hpp — the
  // global slab attenuator — and stacks multiplicatively with it.
  //
  // The Eigen::Vector3d position fields are bound via def_property
  // with copy-on-getter + Eigen::Ref-on-setter, matching the EKF15
  // / camera intrinsics pattern documented in the preamble at the
  // top of this file (avoids the Eigen alignment fault that
  // .def_readwrite triggers on cache-line-sensitive Eigen types).
  //
  // @req SR-DSN-SMOKE-001 SR-DSN-SMOKE-002 SR-DSN-SMOKE-003
  // =====================================================================
  py::register_exception<jihad::gnc::SmokeObscurationError>(
      mgnc, "SmokeObscurationError");

  py::enum_<jihad::gnc::SmokeKind>(mgnc, "SmokeKind")
      .value("CS", jihad::gnc::SmokeKind::CS)
      .value("WhitePhosphorus", jihad::gnc::SmokeKind::WhitePhosphorus)
      .value("HC", jihad::gnc::SmokeKind::HC)
      .value("DieselFog", jihad::gnc::SmokeKind::DieselFog)
      .value("Custom", jihad::gnc::SmokeKind::Custom)
      .export_values();

  py::class_<jihad::gnc::SmokeSpec>(mgnc, "SmokeSpec")
      .def(py::init<>())
      .def_readwrite("kind", &jihad::gnc::SmokeSpec::kind)
      .def_readwrite("initial_density_kg_m3",
                     &jihad::gnc::SmokeSpec::initial_density_kg_m3)
      .def_readwrite("expansion_rate_m_s",
                     &jihad::gnc::SmokeSpec::expansion_rate_m_s)
      .def_readwrite("max_radius_m", &jihad::gnc::SmokeSpec::max_radius_m)
      .def_readwrite("density_decay_tau_s",
                     &jihad::gnc::SmokeSpec::density_decay_tau_s)
      .def_readwrite("drift_velocity_x_m_s",
                     &jihad::gnc::SmokeSpec::drift_velocity_x_m_s)
      .def_readwrite("drift_velocity_y_m_s",
                     &jihad::gnc::SmokeSpec::drift_velocity_y_m_s)
      .def_readwrite("drift_velocity_z_m_s",
                     &jihad::gnc::SmokeSpec::drift_velocity_z_m_s)
      .def_readwrite("visible_extinction_per_density",
                     &jihad::gnc::SmokeSpec::visible_extinction_per_density);

  py::class_<jihad::gnc::SmokeInstance>(mgnc, "SmokeInstance")
      .def(py::init<>())
      .def_readwrite("deploy_time_s", &jihad::gnc::SmokeInstance::deploy_time_s)
      .def_property(
          "deploy_position_m",
          [](const jihad::gnc::SmokeInstance &s) -> Eigen::Vector3d {
            return s.deploy_position_m;
          },
          [](jihad::gnc::SmokeInstance &s,
             const Eigen::Ref<const Eigen::Vector3d> &v) {
            s.deploy_position_m = v;
          })
      .def_readwrite("spec", &jihad::gnc::SmokeInstance::spec);

  py::class_<jihad::gnc::SmokeObscurationQuery>(mgnc, "SmokeObscurationQuery")
      .def(py::init<>())
      .def_readwrite("t_now_s", &jihad::gnc::SmokeObscurationQuery::t_now_s)
      .def_property(
          "observer_position_m",
          [](const jihad::gnc::SmokeObscurationQuery &q) -> Eigen::Vector3d {
            return q.observer_position_m;
          },
          [](jihad::gnc::SmokeObscurationQuery &q,
             const Eigen::Ref<const Eigen::Vector3d> &v) {
            q.observer_position_m = v;
          })
      .def_property(
          "target_position_m",
          [](const jihad::gnc::SmokeObscurationQuery &q) -> Eigen::Vector3d {
            return q.target_position_m;
          },
          [](jihad::gnc::SmokeObscurationQuery &q,
             const Eigen::Ref<const Eigen::Vector3d> &v) {
            q.target_position_m = v;
          })
      .def_readwrite("integration_step_m",
                     &jihad::gnc::SmokeObscurationQuery::integration_step_m);

  py::class_<jihad::gnc::SmokeObscurationResult>(mgnc, "SmokeObscurationResult")
      .def(py::init<>())
      .def_readonly("transmittance",
                    &jihad::gnc::SmokeObscurationResult::transmittance)
      .def_readonly("optical_depth",
                    &jihad::gnc::SmokeObscurationResult::optical_depth)
      .def_readonly(
          "accumulated_path_through_smoke_m",
          &jihad::gnc::SmokeObscurationResult::accumulated_path_through_smoke_m)
      .def_readonly(
          "below_detection_threshold",
          &jihad::gnc::SmokeObscurationResult::below_detection_threshold)
      .def_readonly("instances_intersected",
                    &jihad::gnc::SmokeObscurationResult::instances_intersected);

  py::class_<jihad::gnc::CloudStateAtTime>(mgnc, "CloudStateAtTime")
      .def(py::init<>())
      .def_property(
          "centre_position_m",
          [](const jihad::gnc::CloudStateAtTime &s) -> Eigen::Vector3d {
            return s.centre_position_m;
          },
          [](jihad::gnc::CloudStateAtTime &s,
             const Eigen::Ref<const Eigen::Vector3d> &v) {
            s.centre_position_m = v;
          })
      .def_readonly("current_radius_m",
                    &jihad::gnc::CloudStateAtTime::current_radius_m)
      .def_readonly("current_density_kg_m3",
                    &jihad::gnc::CloudStateAtTime::current_density_kg_m3);

  mgnc.def("validate_smoke_spec", &jihad::gnc::validate_smoke_spec,
           py::arg("spec"));

  mgnc.def("default_visible_extinction",
           &jihad::gnc::default_visible_extinction, py::arg("kind"),
           "Visible-band mass extinction coefficient (m² / kg) for "
           "each canonical battlefield obscurant.");

  mgnc.def("evaluate_cloud_at", &jihad::gnc::evaluate_cloud_at,
           py::arg("instance"), py::arg("t_now_s"),
           "Snapshot the cloud's centre, radius and density at the "
           "given time.");

  mgnc.def("evaluate_single_instance", &jihad::gnc::evaluate_single_instance,
           py::arg("instance"), py::arg("query"),
           "LOS obscuration from a single smoke release.");

  mgnc.def("evaluate_multiple_instances",
           &jihad::gnc::evaluate_multiple_instances, py::arg("instances"),
           py::arg("query"),
           "LOS obscuration from N independent smoke releases "
           "combined multiplicatively (Beer–Lambert).");

  // =====================================================================
  // J-R11.6.3 — SceneMatcher bindings (DSMAC).
  //
  // Mid-flight visual position fix via normalised cross-correlation
  // (Lewis 1995) of the live seeker image against a reference
  // template database.  Multi-scale sweep ({0.9, 1.0, 1.1} by
  // default) absorbs altitude / range error; verdict cascade
  // tracks Fix / NoFix / MultipleStrongMatches / OutOfSearchWindow /
  // EmptyDatabase.
  //
  // Eigen::MatrixXd (live image, template image) and
  // Eigen::Vector2d (world position) follow the same def_property
  // copy-on-get / Eigen::Ref-on-set pattern as SmokeObscuration to
  // avoid the alignment fault.
  //
  // @req SR-DSN-DSMAC-001 SR-DSN-DSMAC-002 SR-DSN-DSMAC-003
  // =====================================================================
  py::register_exception<jihad::gnc::SceneMatcherError>(mgnc,
                                                        "SceneMatcherError");

  py::enum_<jihad::gnc::SceneMatchVerdict>(mgnc, "SceneMatchVerdict")
      .value("Fix", jihad::gnc::SceneMatchVerdict::Fix)
      .value("NoFix", jihad::gnc::SceneMatchVerdict::NoFix)
      .value("MultipleStrongMatches",
             jihad::gnc::SceneMatchVerdict::MultipleStrongMatches)
      .value("OutOfSearchWindow",
             jihad::gnc::SceneMatchVerdict::OutOfSearchWindow)
      .value("EmptyDatabase", jihad::gnc::SceneMatchVerdict::EmptyDatabase)
      .export_values();

  py::class_<jihad::gnc::SceneMatcherSpec>(mgnc, "SceneMatcherSpec")
      .def(py::init<>())
      .def_readwrite("correlation_threshold",
                     &jihad::gnc::SceneMatcherSpec::correlation_threshold)
      .def_readwrite("search_window_pixels",
                     &jihad::gnc::SceneMatcherSpec::search_window_pixels)
      .def_readwrite("grid_size_m", &jihad::gnc::SceneMatcherSpec::grid_size_m)
      .def_readwrite("min_template_size_pixels",
                     &jihad::gnc::SceneMatcherSpec::min_template_size_pixels)
      .def_readwrite("max_template_size_pixels",
                     &jihad::gnc::SceneMatcherSpec::max_template_size_pixels)
      .def_readwrite("enable_multiscale",
                     &jihad::gnc::SceneMatcherSpec::enable_multiscale)
      .def_readwrite("multiscale_levels",
                     &jihad::gnc::SceneMatcherSpec::multiscale_levels);

  py::class_<jihad::gnc::ReferenceTemplate>(mgnc, "ReferenceTemplate")
      .def(py::init<>())
      .def_property(
          "image",
          [](const jihad::gnc::ReferenceTemplate &t) -> Eigen::MatrixXd {
            return t.image;
          },
          [](jihad::gnc::ReferenceTemplate &t,
             const Eigen::Ref<const Eigen::MatrixXd> &m) { t.image = m; })
      .def_property(
          "world_position_m",
          [](const jihad::gnc::ReferenceTemplate &t) -> Eigen::Vector2d {
            return t.world_position_m;
          },
          [](jihad::gnc::ReferenceTemplate &t,
             const Eigen::Ref<const Eigen::Vector2d> &v) {
            t.world_position_m = v;
          })
      .def_readwrite("pixels_per_meter",
                     &jihad::gnc::ReferenceTemplate::pixels_per_meter);

  py::class_<jihad::gnc::SceneMatcherQuery>(mgnc, "SceneMatcherQuery")
      .def(py::init<>())
      .def_property(
          "live_image",
          [](const jihad::gnc::SceneMatcherQuery &q) -> Eigen::MatrixXd {
            return q.live_image;
          },
          [](jihad::gnc::SceneMatcherQuery &q,
             const Eigen::Ref<const Eigen::MatrixXd> &m) { q.live_image = m; })
      .def_property(
          "expected_position_m",
          [](const jihad::gnc::SceneMatcherQuery &q) -> Eigen::Vector2d {
            return q.expected_position_m;
          },
          [](jihad::gnc::SceneMatcherQuery &q,
             const Eigen::Ref<const Eigen::Vector2d> &v) {
            q.expected_position_m = v;
          })
      .def_readwrite("expected_pixels_per_meter",
                     &jihad::gnc::SceneMatcherQuery::expected_pixels_per_meter);

  py::class_<jihad::gnc::SceneMatchResult>(mgnc, "SceneMatchResult")
      .def(py::init<>())
      .def_property_readonly(
          "position_fix_m",
          [](const jihad::gnc::SceneMatchResult &r) -> Eigen::Vector2d {
            return r.position_fix_m;
          })
      .def_readonly("peak_correlation",
                    &jihad::gnc::SceneMatchResult::peak_correlation)
      .def_readonly("runner_up_correlation",
                    &jihad::gnc::SceneMatchResult::runner_up_correlation)
      .def_readonly("best_template_index",
                    &jihad::gnc::SceneMatchResult::best_template_index)
      .def_readonly("best_scale", &jihad::gnc::SceneMatchResult::best_scale)
      .def_readonly("verdict", &jihad::gnc::SceneMatchResult::verdict)
      .def_readonly("position_error_estimate_m",
                    &jihad::gnc::SceneMatchResult::position_error_estimate_m);

  py::class_<jihad::gnc::TemplateMatchResult>(mgnc, "TemplateMatchResult")
      .def(py::init<>())
      .def_readonly("best_offset_x",
                    &jihad::gnc::TemplateMatchResult::best_offset_x)
      .def_readonly("best_offset_y",
                    &jihad::gnc::TemplateMatchResult::best_offset_y)
      .def_readonly("best_ncc", &jihad::gnc::TemplateMatchResult::best_ncc)
      .def_readonly("runner_up_ncc",
                    &jihad::gnc::TemplateMatchResult::runner_up_ncc);

  mgnc.def("validate_scene_matcher_spec",
           &jihad::gnc::validate_scene_matcher_spec, py::arg("spec"));

  mgnc.def(
      "normalised_cross_correlation",
      [](const Eigen::Ref<const Eigen::MatrixXd> &a,
         const Eigen::Ref<const Eigen::MatrixXd> &b) {
        return jihad::gnc::normalised_cross_correlation(a, b);
      },
      py::arg("a"), py::arg("b"),
      "Lewis (1995) NCC of two equal-size images, "
      "mean-subtracted and variance-normalised.");

  mgnc.def(
      "slide_template",
      [](const Eigen::Ref<const Eigen::MatrixXd> &live,
         const Eigen::Ref<const Eigen::MatrixXd> &templ,
         int search_window_pixels) {
        return jihad::gnc::slide_template(live, templ, search_window_pixels);
      },
      py::arg("live"), py::arg("templ"), py::arg("search_window_pixels"),
      "Scan `templ` across `live` within ± search_window in "
      "integer pixel offsets; return best + runner-up NCC.");

  mgnc.def("match_scene", &jihad::gnc::match_scene, py::arg("spec"),
           py::arg("database"), py::arg("query"),
           "Top-level DSMAC entry point: best-template + multi-scale "
           "sweep + world-frame position fix + verdict cascade.");

  // -----------------------------------------------------------------------
  // SDRE — State-Dependent Riccati Equation autopilot
  // J-SDRE Phase 4: pybind export
  // -----------------------------------------------------------------------
  // SdreError enum (mirrors LqrError pattern, Rule #23).
  py::enum_<jihad::gnc::SdreError>(mgnc, "SdreError")
      .value("Ok", jihad::gnc::SdreError::Ok)
      .value("NullOutput", jihad::gnc::SdreError::NullOutput)
      .value("NullTableHeader", jihad::gnc::SdreError::NullTableHeader)
      .value("NullTableAnchors", jihad::gnc::SdreError::NullTableAnchors)
      .value("TableEmpty", jihad::gnc::SdreError::TableEmpty)
      .value("AnchorIndexOutOfRange",
             jihad::gnc::SdreError::AnchorIndexOutOfRange)
      .value("BadStateDim", jihad::gnc::SdreError::BadStateDim)
      .value("BadInputDim", jihad::gnc::SdreError::BadInputDim)
      .value("NonFiniteAnchor", jihad::gnc::SdreError::NonFiniteAnchor);

  mgnc.def("sdre_error_name", &jihad::gnc::sdre_error_name, py::arg("e"),
           "Diagnostic string for an SdreError value.");

  // SdreControllerParams — all scalar fields via def_readwrite; Vector3
  // fields (Q_attitude, Q_rate, R_control, …, moment_max) via def_property
  // to dodge the Eigen alignment foot-gun (Rule #23 — same pattern as
  // LqrControllerParams). DareOptions via def_readwrite (plain scalar POD).
  py::class_<jihad::gnc::SdreControllerParams>(mgnc, "SdreControllerParams")
      .def(py::init<>())
      .def_property(
          "Q_attitude",
          [](const jihad::gnc::SdreControllerParams &p) {
            return p.Q_attitude;
          },
          [](jihad::gnc::SdreControllerParams &p,
             const Eigen::Ref<const jihad::Vector3> &v) {
            p.Q_attitude = jihad::Vector3(v);
          })
      .def_property(
          "Q_rate",
          [](const jihad::gnc::SdreControllerParams &p) { return p.Q_rate; },
          [](jihad::gnc::SdreControllerParams &p,
             const Eigen::Ref<const jihad::Vector3> &v) {
            p.Q_rate = jihad::Vector3(v);
          })
      .def_property(
          "R_control",
          [](const jihad::gnc::SdreControllerParams &p) { return p.R_control; },
          [](jihad::gnc::SdreControllerParams &p,
             const Eigen::Ref<const jihad::Vector3> &v) {
            p.R_control = jihad::Vector3(v);
          })
      .def_readwrite("per_phase_weights",
                     &jihad::gnc::SdreControllerParams::per_phase_weights)
      .def_property(
          "Q_attitude_terminal",
          [](const jihad::gnc::SdreControllerParams &p) {
            return p.Q_attitude_terminal;
          },
          [](jihad::gnc::SdreControllerParams &p,
             const Eigen::Ref<const jihad::Vector3> &v) {
            p.Q_attitude_terminal = jihad::Vector3(v);
          })
      .def_property(
          "Q_rate_terminal",
          [](const jihad::gnc::SdreControllerParams &p) {
            return p.Q_rate_terminal;
          },
          [](jihad::gnc::SdreControllerParams &p,
             const Eigen::Ref<const jihad::Vector3> &v) {
            p.Q_rate_terminal = jihad::Vector3(v);
          })
      .def_property(
          "R_control_terminal",
          [](const jihad::gnc::SdreControllerParams &p) {
            return p.R_control_terminal;
          },
          [](jihad::gnc::SdreControllerParams &p,
             const Eigen::Ref<const jihad::Vector3> &v) {
            p.R_control_terminal = jihad::Vector3(v);
          })
      .def_readwrite("cm_alpha_per_rad",
                     &jihad::gnc::SdreControllerParams::cm_alpha_per_rad)
      .def_readwrite("cm_delta_per_rad",
                     &jihad::gnc::SdreControllerParams::cm_delta_per_rad)
      .def_readwrite("cm_q", &jihad::gnc::SdreControllerParams::cm_q)
      .def_readwrite("cn_beta_per_rad",
                     &jihad::gnc::SdreControllerParams::cn_beta_per_rad)
      .def_readwrite("cn_delta_per_rad",
                     &jihad::gnc::SdreControllerParams::cn_delta_per_rad)
      .def_readwrite("cn_r", &jihad::gnc::SdreControllerParams::cn_r)
      .def_readwrite("cl_delta_per_rad",
                     &jihad::gnc::SdreControllerParams::cl_delta_per_rad)
      .def_readwrite("cl_p", &jihad::gnc::SdreControllerParams::cl_p)
      .def_readwrite("ref_area_m2",
                     &jihad::gnc::SdreControllerParams::ref_area_m2)
      .def_readwrite("ref_length_m",
                     &jihad::gnc::SdreControllerParams::ref_length_m)
      .def_readwrite("Ixx", &jihad::gnc::SdreControllerParams::Ixx)
      .def_readwrite("Iyy", &jihad::gnc::SdreControllerParams::Iyy)
      .def_readwrite("Izz", &jihad::gnc::SdreControllerParams::Izz)
      .def_readwrite("online_solve",
                     &jihad::gnc::SdreControllerParams::online_solve)
      .def_readwrite(
          "riccati_update_decimation",
          &jihad::gnc::SdreControllerParams::riccati_update_decimation)
      .def_readwrite("kleinman_max_iterations",
                     &jihad::gnc::SdreControllerParams::kleinman_max_iterations)
      .def_readwrite("q_bar_floor_pa",
                     &jihad::gnc::SdreControllerParams::q_bar_floor_pa)
      .def_property(
          "moment_max",
          [](const jihad::gnc::SdreControllerParams &p) {
            return p.moment_max;
          },
          [](jihad::gnc::SdreControllerParams &p,
             const Eigen::Ref<const jihad::Vector3> &v) {
            p.moment_max = jihad::Vector3(v);
          })
      .def_readwrite("default_dt",
                     &jihad::gnc::SdreControllerParams::default_dt)
      .def_readwrite("dare_opts", &jihad::gnc::SdreControllerParams::dare_opts)
      .def_static("make_default",
                  &jihad::gnc::SdreControllerParams::make_default,
                  py::arg("dt") = 0.01,
                  "Build a mcu-safe default SDRE params (tabulated, zero "
                  "airframe, all weights = 1, moment_max = {0.5,5,5}).");

  // SdreController — same AutopilotBackend interface as LqrController.
  py::class_<jihad::gnc::SdreController, jihad::gnc::AutopilotBackend,
             std::shared_ptr<jihad::gnc::SdreController>>(mgnc,
                                                          "SdreController")
      .def(py::init<jihad::gnc::SdreControllerParams>(), py::arg("params"))
      .def(py::init<>(),
           "Default-construct — safe passthrough until load_from_table or "
           "set_schedule installs a gain.")
      .def_property_readonly("has_valid_gain",
                             &jihad::gnc::SdreController::has_valid_gain)
      .def_property_readonly(
          "last_gain",
          [](const jihad::gnc::SdreController &c) -> Eigen::MatrixXd {
            return c.last_gain();
          })
      .def_property_readonly(
          "last_riccati",
          [](const jihad::gnc::SdreController &c) -> Eigen::MatrixXd {
            return c.last_riccati();
          })
      .def_property_readonly("params", &jihad::gnc::SdreController::params,
                             py::return_value_policy::reference_internal)
      .def(
          "set_schedule",
          [](jihad::gnc::SdreController &c,
             jihad::gnc::LqrScheduler2D schedule) {
            c.set_schedule(std::move(schedule));
          },
          py::arg("schedule"),
          "Install a 2-D (Mach × altitude) gain schedule. Pass a default-\n"
          "constructed LqrScheduler2D() to revert to the static K path.")
      .def_property_readonly("scheduling_active",
                             &jihad::gnc::SdreController::scheduling_active)
      // load_from_table: (bytes, anchor_index) → (SdreError, controller|None)
      // Mirrors the LqrController factory pattern (Rule #23).
      .def_static(
          "load_from_table",
          [](py::bytes table_bytes, std::uint32_t anchor_index)
              -> std::pair<jihad::gnc::SdreError,
                           std::shared_ptr<jihad::gnc::SdreController>> {
            std::string raw = table_bytes;
            ::jihad::control::GainTableView view;
            const auto rc = ::jihad::control::load_gain_table(
                reinterpret_cast<const std::uint8_t *>(raw.data()), raw.size(),
                &view);
            if (rc != ::jihad::control::GainTableLoadResult::Ok) {
              jihad::gnc::SdreError mapped;
              switch (rc) {
              case ::jihad::control::GainTableLoadResult::BadDimensions:
                // Could be either state/input mismatch; map to the
                // generic state-dim status (same compromise as the
                // LQR pybind helper — Rule #23 parity).
                mapped = jihad::gnc::SdreError::BadStateDim;
                break;
              default:
                // All other parser failures (bad magic/version/CRC,
                // too small, length mismatch, bad anchor count/size)
                // mean no usable table/view reached the loader.
                mapped = jihad::gnc::SdreError::NullTableHeader;
              }
              return {mapped, nullptr};
            }
            auto ctrl = std::make_shared<jihad::gnc::SdreController>();
            auto err = jihad::gnc::SdreController::load_from_table(
                view, anchor_index, ctrl.get());
            if (err != jihad::gnc::SdreError::Ok) {
              return {err, nullptr};
            }
            return {err, ctrl};
          },
          py::arg("table_bytes"), py::arg("anchor_index"),
          "Load an SdreController from a packed gain-table blob. "
          "Returns (SdreError, controller). controller is None on any "
          "failure.");
}
