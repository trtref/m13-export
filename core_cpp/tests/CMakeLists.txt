# GoogleTest via FetchContent (works offline if cached).
include(FetchContent)
FetchContent_Declare(
    googletest
    GIT_REPOSITORY https://github.com/google/googletest.git
    GIT_TAG        v1.14.0
)
set(gtest_force_shared_crt ON CACHE BOOL "" FORCE)
FetchContent_MakeAvailable(googletest)

include(GoogleTest)

if(JIHAD_SANITIZER_PROFILE STREQUAL "tsan")
    find_program(JIHAD_SETARCH_EXECUTABLE setarch REQUIRED)
    set(_JIHAD_TSAN_TEST_EXECUTOR
        "${JIHAD_SETARCH_EXECUTABLE};${CMAKE_SYSTEM_PROCESSOR};-R")
endif()

add_executable(test_quaternion test_quaternion.cpp)
target_link_libraries(test_quaternion PRIVATE jihad_core gtest_main)
target_include_directories(test_quaternion PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_quaternion)

# Fused Reserve GNC (FRG) — Phase A skeleton (6-phase map + GuidanceLaw
# contract + neutral direct-fin output). See PLANS/FUSED_RESERVE_GNC/.
add_executable(test_fused_gnc test_fused_gnc.cpp)
target_link_libraries(test_fused_gnc PRIVATE jihad_core gtest_main)
target_include_directories(test_fused_gnc PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_fused_gnc)

# Shared scheduler-independent flight executive used by both host simulation
# and embedded flight tasks.
# @req SR-RT-FLIGHT-TASKS-001 SR-PER-005 SR-GUI-REF-CONTRACT-001
add_executable(test_flight_pipeline test_flight_pipeline.cpp)
target_link_libraries(test_flight_pipeline PRIVATE jihad_core_flight gtest_main)
target_include_directories(test_flight_pipeline PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_flight_pipeline)

add_executable(test_flight_executive test_flight_executive.cpp)
target_link_libraries(test_flight_executive PRIVATE jihad_core_flight gtest_main)
target_include_directories(test_flight_executive PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_flight_executive)

# R3.3.1 — DARE solver underlying LqrController.
add_executable(test_dare test_dare.cpp)
target_link_libraries(test_dare PRIVATE jihad_core gtest_main)
target_include_directories(test_dare PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
target_compile_definitions(test_dare PRIVATE
    JIHAD_BASELINE_DIR="${CMAKE_CURRENT_SOURCE_DIR}/baselines")
gtest_discover_tests(test_dare)

# R7.3.2 — packed binary gain-table loader (CRC32 + POD + no exceptions).
# @req SR-CTL-GAIN-TABLE-002
add_executable(test_gain_table test_gain_table.cpp)
target_link_libraries(test_gain_table PRIVATE jihad_core gtest_main)
target_include_directories(test_gain_table PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_gain_table)

# R7.3.3a — LqrController noexcept factory `load_from_table` + LqrError
# enum. Covers happy path, every rejection branch, parity vs in-process
# DARE at the baseline anchor, and the compile-time noexcept guarantee.
# @req SR-CTL-LQR-LOADER-001
add_executable(test_lqr_load_from_table test_lqr_load_from_table.cpp)
target_link_libraries(test_lqr_load_from_table PRIVATE jihad_core gtest_main)
target_include_directories(test_lqr_load_from_table PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_lqr_load_from_table)

# J-SDRE — State-Dependent Riccati Equation autopilot.
#   * test_sd_dre           — fixed-size SD-DARE kernel (parity w/ dynamic
#                             DARE, Kleinman warm-start, WCET cap, adversarial).
#   * test_sdre_sdc_model   — SDC matrix builder (structure + degradation).
#   * test_sdre_controller  — Path A (tabulated) + Path B (online) + diagnostics.
# @req SR-CTL-SDRE-001..005
add_executable(test_sd_dre test_sd_dre.cpp)
target_link_libraries(test_sd_dre PRIVATE jihad_core gtest_main)
target_include_directories(test_sd_dre PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_sd_dre)

add_executable(test_sdre_sdc_model test_sdre_sdc_model.cpp)
target_link_libraries(test_sdre_sdc_model PRIVATE jihad_core gtest_main)
target_include_directories(test_sdre_sdc_model PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_sdre_sdc_model)

add_executable(test_sdre_controller test_sdre_controller.cpp)
target_link_libraries(test_sdre_controller PRIVATE jihad_core gtest_main)
target_include_directories(test_sdre_controller PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_sdre_controller)

# R7.3.3b — noexcept factories: LqrController::try_from_params + 
# LqrScheduler::try_from_points. Migrates 7 throw sites in lqr_controller.cpp
# and lqr_scheduler.cpp to LqrError returns (legacy throwing path retained
# for backward-compat). Compile-time noexcept guarantees via static_assert.
# @req SR-CTL-LQR-LOADER-002
add_executable(test_lqr_try_factories test_lqr_try_factories.cpp)
target_link_libraries(test_lqr_try_factories PRIVATE jihad_core gtest_main)
target_include_directories(test_lqr_try_factories PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_lqr_try_factories)

# Sprint C — Triple-IMU fault-tolerant voter.
# @req SR-HW-IMU-VOTE-001
add_executable(test_triple_imu_voter test_triple_imu_voter.cpp)
target_link_libraries(test_triple_imu_voter PRIVATE jihad_core gtest_main)
target_include_directories(test_triple_imu_voter PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_triple_imu_voter)

# Sprint 7 — Pyro Controller (DAL-B; DAL-A inherited from COTS vendor).
# @req SR-HW-IGNITER-001
add_executable(test_pyro_controller test_pyro_controller.cpp)
target_link_libraries(test_pyro_controller PRIVATE jihad_core gtest_main)
target_include_directories(test_pyro_controller PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_pyro_controller)

# J-R2.5.3 — Pyro Arming Controller (DAL-B clean-room, two-person + key + countdown).
# @req SR-PYR-ARM-001..004
add_executable(test_pyro_arming test_pyro_arming.cpp)
target_link_libraries(test_pyro_arming PRIVATE jihad_core gtest_main)
target_include_directories(test_pyro_arming PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_pyro_arming)

# R5.14.12 — Impact predictor (ballistic + MC dispersion + ellipses).
# @req SR-IMP-CPP-001, SR-IMP-CPP-002, SR-IMP-CPP-003, SR-IMP-CPP-004
add_executable(test_impact_predictor test_impact_predictor.cpp)
target_link_libraries(test_impact_predictor PRIVATE jihad_core gtest_main)
target_include_directories(test_impact_predictor PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_impact_predictor)

# J-CINEMA.1.1 — DefaultSimOverrides + design_spec_to_overrides (option (د)
# pragmatic-swap). Host-side half of the WASM createSimulatorFromSpec binding.
# @req SR-PER-005
add_executable(test_default_sim_overrides test_default_sim_overrides.cpp)
target_link_libraries(test_default_sim_overrides PRIVATE jihad_core gtest_main)
target_include_directories(test_default_sim_overrides PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_default_sim_overrides)

# J-CINEMA.1.1-AERO-C (Option C closure) — catalog aero + inertia override
# path on the in-browser factory. Host-side half of the WASM
# createSimulatorFromSpecAndAero binding. Sibling to
# test_default_sim_overrides.cpp.
# @req SR-CINEMA-AERO-001 SR-PER-005
add_executable(test_default_sim_aero_overrides test_default_sim_aero_overrides.cpp)
target_link_libraries(test_default_sim_aero_overrides PRIVATE jihad_core gtest_main)
target_include_directories(test_default_sim_aero_overrides PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_default_sim_aero_overrides)

# J-CINEMA.2.1 + 2.3 — specific-force g-load (forces_body/mass, gravity-excluded)
# + airspeed-based dynamic pressure. Pins the physics the Cinema HUD reads.
# @req SR-CONS-GLOAD-001 SR-AER-WIND-001
add_executable(test_gload_specific_force test_gload_specific_force.cpp)
target_link_libraries(test_gload_specific_force PRIVATE jihad_core gtest_main)
target_include_directories(test_gload_specific_force PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_gload_specific_force)

# ---------------------------------------------------------------------------
# J-R2.5.5 — MCDC coverage gate for the pyro safety chain.
#
# Build with `-DJIHAD_PYRO_COVERAGE=ON` then:
#     cmake --build core_cpp/build --target coverage_pyro_mcdc
#
# Steps (pinned by SR-PYR-MCDC-001):
#   1. Run pyro_controller + pyro_arming test executables (gcov writes
#      .gcda files under the build tree).
#   2. Invoke gcovr to produce JSON + HTML reports filtered to the two
#      pyro translation units.
#   3. Call `tools/check_pyro_mcdc.py` which fails if any line- or
#      branch- coverage is < 100 %.
# ---------------------------------------------------------------------------
if(JIHAD_PYRO_COVERAGE)
    find_program(GCOVR_EXECUTABLE gcovr
        HINTS $ENV{HOME}/.local/bin
        DOC "gcovr coverage report generator")
    if(NOT GCOVR_EXECUTABLE)
        message(WARNING "JIHAD_PYRO_COVERAGE=ON but `gcovr` not found in PATH. "
            "Install with `pip install --user gcovr` and re-configure.")
    else()
        set(_pyro_cov_dir   "${CMAKE_BINARY_DIR}/coverage_pyro")
        set(_pyro_cov_json  "${_pyro_cov_dir}/coverage.json")
        set(_pyro_cov_html  "${_pyro_cov_dir}/index.html")
        set(_pyro_cov_check "${CMAKE_SOURCE_DIR}/../tools/check_pyro_mcdc.py")
        add_custom_target(coverage_pyro_mcdc
            COMMAND ${CMAKE_COMMAND} -E make_directory "${_pyro_cov_dir}"
            # Reset gcov counters (delete .gcda files).
            COMMAND ${CMAKE_COMMAND} -E rm -f
                "${CMAKE_BINARY_DIR}/CMakeFiles/jihad_core.dir/src/safety/pyro_controller.cpp.gcda"
                "${CMAKE_BINARY_DIR}/CMakeFiles/jihad_core.dir/src/safety/pyro_arming.cpp.gcda"
            COMMAND $<TARGET_FILE:test_pyro_controller>
            COMMAND $<TARGET_FILE:test_pyro_arming>
            COMMAND ${GCOVR_EXECUTABLE}
                --root "${CMAKE_SOURCE_DIR}"
                --filter "${CMAKE_SOURCE_DIR}/src/safety/pyro_controller\\.cpp"
                --filter "${CMAKE_SOURCE_DIR}/src/safety/pyro_arming\\.cpp"
                --filter "${CMAKE_SOURCE_DIR}/include/jihad/safety/.*"
                --branches
                --decisions
                --json   "${_pyro_cov_json}"
                --html-details "${_pyro_cov_html}"
                "${CMAKE_BINARY_DIR}"
            COMMAND ${CMAKE_COMMAND} -E echo "MCDC report: ${_pyro_cov_html}"
            COMMAND python3 "${_pyro_cov_check}" "${_pyro_cov_json}"
            DEPENDS test_pyro_controller test_pyro_arming
            COMMENT "Pyro MCDC gate (J-R2.5.5) — 100% line+branch required"
            VERBATIM
        )
    endif()
endif()

# R3.3.1 — LqrController inner-loop autopilot.
add_executable(test_lqr_controller test_lqr_controller.cpp)
target_link_libraries(test_lqr_controller PRIVATE jihad_core gtest_main)
target_include_directories(test_lqr_controller PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_lqr_controller)

# R3.3.1 — Mach-scheduled gain selector.
add_executable(test_lqr_scheduler test_lqr_scheduler.cpp)
target_link_libraries(test_lqr_scheduler PRIVATE jihad_core gtest_main)
target_include_directories(test_lqr_scheduler PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_lqr_scheduler)

# J-GS.1.1 — 2-D (Mach × altitude) bilinear gain scheduler.
# Mirrors test_lqr_scheduler (16 cases) + adds 2-D-specific coverage:
# per-axis duplicate/unsorted rejection, row-major self-consistency,
# bilinear at the 4 corners + center, edge clamping on both axes,
# `try_from_points` noexcept factory, and the Rule #12 adversarial
# fixtures (NaN throws, ±Inf clamps, empty anchors).
# @req SR-CTL-LQR-SCHED2D-001 SR-CTL-LQR-SCHED2D-002
add_executable(test_lqr_scheduler_2d test_lqr_scheduler_2d.cpp)
target_link_libraries(test_lqr_scheduler_2d PRIVATE jihad_core gtest_main)
target_include_directories(test_lqr_scheduler_2d PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_lqr_scheduler_2d)

# J-R-CTRL-1-WIRE-pid-cascade (2026-06-03) — wire-through integration
# tests for `PidCascadeScheduler2D` + `PIDCascadeAutopilot::set_schedule
# (PidCascadeScheduler2D)`. Covers BackwardCompat (Rule #20), the
# scheduler-active-path through compute(), edge clamping, NaN
# rejection, the "disable" idiom, encode/decode round-trip, and the
# legacy IGainScheduler stash path coexistence. Closes MOCK_DEBT::
# controller-scheduling-pid-cascade-wire-pending.
add_executable(test_pid_cascade_scheduler_2d_wire test_pid_cascade_scheduler_2d_wire.cpp)
target_link_libraries(test_pid_cascade_scheduler_2d_wire PRIVATE jihad_core gtest_main)
target_include_directories(test_pid_cascade_scheduler_2d_wire PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_pid_cascade_scheduler_2d_wire)

# J-R-CTRL-1-WIRE-smc — SmcScheduler2D wire tests for
# SlidingModeController. 7-test mirror of test_pid_cascade_scheduler_2d_wire.
# Locks the 7-field payload (K_{r,p,y} + Phi_{r,p,y} + eta) + activation
# semantics + Rule #20 bit-exact backward compat + Rule #13 NaN-fail-loud.
add_executable(test_smc_scheduler_2d_wire test_smc_scheduler_2d_wire.cpp)
target_link_libraries(test_smc_scheduler_2d_wire PRIVATE jihad_core gtest_main)
target_include_directories(test_smc_scheduler_2d_wire PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_smc_scheduler_2d_wire)

# J-R-CTRL-1-WIRE-linear-mpc — LinearMpcScheduler2D wire tests for
# LinearMpcController integral-output-correction trio. 7-test mirror of
# test_smc_scheduler_2d_wire. Locks the 5-field payload (gain + clamp
# Vector3 + leak_hz) + Rule #20 bit-exact backward compat + Rule #13
# NaN-fail-loud + smoking-gun on tick 2 integrator activation.
add_executable(test_linear_mpc_scheduler_2d_wire test_linear_mpc_scheduler_2d_wire.cpp)
target_link_libraries(test_linear_mpc_scheduler_2d_wire PRIVATE jihad_core gtest_main)
target_include_directories(test_linear_mpc_scheduler_2d_wire PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_linear_mpc_scheduler_2d_wire)

# J-R-CTRL-1-WIRE-adaptive-l1 — L1AdaptiveScheduler2D wire tests for
# the L1-Adaptive operator-tunable subset. 7-test mirror of
# test_linear_mpc_scheduler_2d_wire. Locks the 6-field payload
# (omega_lo/hi + sigma_max + gamma_{omega,sigma} + omega_c_filter) +
# 3-arg/5-arg update() bit-exact backward compat (Rule #20) +
# Rule #13 NaN-fail-loud + smoking-gun on scheduled sigma_max clamping.
add_executable(test_l1_adaptive_scheduler_2d_wire test_l1_adaptive_scheduler_2d_wire.cpp)
target_link_libraries(test_l1_adaptive_scheduler_2d_wire PRIVATE jihad_core gtest_main)
target_include_directories(test_l1_adaptive_scheduler_2d_wire PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_l1_adaptive_scheduler_2d_wire)

# J-R-CTRL-1-WIRE-indi — IndiScheduler2D wire tests for IndiAutopilot.
# 7-test mirror of test_l1_adaptive_scheduler_2d_wire. Locks the
# HEAVIEST payload of the 5 P3.5 controllers (11 scalars: 3×3 G
# row-major + g_pinv_damping + omega_dot_cutoff_hz) + Rule #20
# bit-exact backward compat + Rule #13 NaN-fail-loud + smoking-gun
# on G·100 vs G=I incremental moment + ScopedRestore params() integrity.
add_executable(test_indi_scheduler_2d_wire test_indi_scheduler_2d_wire.cpp)
target_link_libraries(test_indi_scheduler_2d_wire PRIVATE jihad_core gtest_main)
target_include_directories(test_indi_scheduler_2d_wire PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_indi_scheduler_2d_wire)

# J-GS.1.2 — JTLS packed binary loader for the Garnell three-loop
# autopilot gain table (sibling of test_gain_table; 72-byte anchor
# vs 448-byte JGTB anchor). Covers round-trip, every rejection
# branch (TooSmall / BadMagic / BadVersion / BadAnchorCount /
# BadAnchorSize / BadCrc / LengthMismatch), row-major lookup,
# forward-compat anchor_size_bytes, view-zeroing on failure, and
# the 32 / 72 / 4-byte size budget.
# @req SR-CTL-TLGAIN-TABLE-001
add_executable(test_three_loop_gain_table test_three_loop_gain_table.cpp)
target_link_libraries(test_three_loop_gain_table PRIVATE jihad_core gtest_main)
target_include_directories(test_three_loop_gain_table PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_three_loop_gain_table)

# J-GS.1.2 — 2-D (Mach × altitude) bilinear scheduler for the Garnell
# three-loop autopilot. Mirrors test_lqr_scheduler_2d but for scalar
# gains (k_a / k_q / k_d / k_roll) + the 3-axis moment_max vector.
# Covers validation (empty axes, NaN/Inf, duplicate, unsorted, shape
# mismatch, non-finite gain, non-finite moment_max), single-point
# snap, 4-corner recovery, midpoint average, hand-computed quarter-
# point bilinear, exact-on-axis pass-through, multi-anchor bracket
# selection, edge clamping on each axis (and both at once),
# Lipschitz continuity in Mach + alt, Rule #12 adversarial (NaN/Inf
# query → fail-stop), and the noexcept `try_from_points` factory
# contract.
# @req SR-CTL-TLSCHED-001
add_executable(test_three_loop_scheduler test_three_loop_scheduler.cpp)
target_link_libraries(test_three_loop_scheduler PRIVATE jihad_core gtest_main)
target_include_directories(test_three_loop_scheduler PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_three_loop_scheduler)

# J-GS.QNORM.F — Rule #24 deprecation lane helper (envelope q-ratio
# heuristic). Validates the install-time check that ThreeLoopAutopilot::
# set_schedule consults to decide whether to emit the deprecation warning
# recommending the q-normalised scheduler. Pure scalar-arithmetic helper —
# no Eigen, no allocation, deterministic; tests cover the
# narrow-tactical (no warn) + wide-cruise (warn) branches, the empty /
# single-anchor edge cases, and Rule #12 adversarial NaN/Inf anchor inputs.
# @req SR-CTL-DEPR-QNORM-001 (placeholder)
#
# Phase D guard (J-GS.QNORM.D, 2026-06-02): the Phase F session is the
# one that will land `test_scheduler_deprecation.cpp` together with the
# helper it tests. Until then, this `if(EXISTS …)` block keeps the
# scaffold visible in source order (so Phase F just removes the guard,
# not adds the whole block) while letting Phases B–D / E build cleanly
# without the missing source. Pure CMake hygiene — does NOT modify the
# Phase F deprecation lane logic itself (the helper is yet to be
# authored).
if(EXISTS "${CMAKE_CURRENT_SOURCE_DIR}/test_scheduler_deprecation.cpp")
    add_executable(test_scheduler_deprecation test_scheduler_deprecation.cpp)
    target_link_libraries(test_scheduler_deprecation PRIVATE jihad_core gtest_main)
    target_include_directories(test_scheduler_deprecation PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
    gtest_discover_tests(test_scheduler_deprecation)
endif()

# J-GS.5.2-CRUISE-FOLLOWUP H2 (POC) — q-normalised three-loop scheduler.
# Demonstrates the q-invariant storage + runtime /q recovery property:
#   * round-trip (recover physical gain at q_design),
#   * inverse-q scaling (doubling q halves K),
#   * q_floor clamp at the launch pad,
#   * bilinear interp in the k* domain,
#   * Rule #12 adversarial guards (negative q, NaN/Inf args).
# POC only — no Python wrapper, no CLI, no controller wire-up, no rocket
# consumer (Phases B–F deferred per MOCK_DEBT::gain-schedule-q-normalised-scheduler).
# @req SR-CTL-Q-NORMALISED-SCHED-001
add_executable(test_q_normalised_three_loop_scheduler
    test_q_normalised_three_loop_scheduler.cpp)
target_link_libraries(test_q_normalised_three_loop_scheduler PRIVATE jihad_core gtest_main)
target_include_directories(test_q_normalised_three_loop_scheduler PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_q_normalised_three_loop_scheduler)

# J-GS.QNORM.C — JTLQ packed binary loader for the q-normalised three-loop
# autopilot gain table (sibling of test_three_loop_gain_table; 72-byte
# anchor stores q-invariant `k_*_star` factors instead of `K_*`). Covers
# round-trip, every rejection branch (TooSmall / BadMagic / BadVersion /
# BadAnchorCount / BadAnchorSize / BadCrc / LengthMismatch), row-major
# lookup, forward-compat anchor_size_bytes, view-zeroing on failure, the
# 32 / 72 / 4-byte size budget, and defensive JTLS / JGTB magic-collision
# rejection so a misrouted classical / LQR buffer can never bleed into
# the q-normalised scheduler.
# @req SR-CTL-Q-NORMALISED-TABLE-001
add_executable(test_q_normalised_three_loop_gain_table
    test_q_normalised_three_loop_gain_table.cpp)
target_link_libraries(test_q_normalised_three_loop_gain_table PRIVATE jihad_core gtest_main)
target_include_directories(test_q_normalised_three_loop_gain_table PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_q_normalised_three_loop_gain_table)

# J-R-CTRL-1-WIRE-pid-cascade — JPID packed binary loader for the PID-cascade
# autopilot gain table (sibling of test_three_loop_gain_table; 112-byte anchor
# stores the 12 PID-cascade scalar gains). Covers round-trip, every rejection
# branch (TooSmall / BadMagic / BadVersion / BadAnchorCount / BadAnchorSize /
# BadCrc / LengthMismatch), row-major lookup, forward-compat anchor_size_bytes,
# view-zeroing on failure, the 32 / 112 / 4-byte size budget, and defensive
# JTLS / JGTB magic-collision rejection so a misrouted classical / LQR buffer
# can never bleed into the PID-cascade scheduler.
# @req SR-CTL-PIDGAIN-TABLE-001
add_executable(test_pid_cascade_gain_table test_pid_cascade_gain_table.cpp)
target_link_libraries(test_pid_cascade_gain_table PRIVATE jihad_core gtest_main)
target_include_directories(test_pid_cascade_gain_table PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_pid_cascade_gain_table)

# J-GS.6.1 — Cross-scheduler adversarial sweep (Rule #12) over the
# three Mach × altitude schedulers (LqrScheduler2D, ThreeLoopScheduler,
# HinfScheduler). Complements the per-scheduler unit tests with the
# Rule #12 invariants the GAIN_SCHEDULING_PLAN.md J-GS.6.1 row pins:
# element-wise NaN poisoning, subnormal queries, ±Inf double clamping
# (LQR2D-only contract), per-component moment_max non-finite detection
# (3-loop + H∞), large 50×50 grid stress, mixed NaN/Inf injection,
# and cross-scheduler consistency on the same axis NaN injection.
# @req SR-CTL-LQR-SCHED2D-001 SR-CTL-TLSCHED-001 SR-CTL-HSCHED-001
add_executable(test_gain_schedule_adversarial test_gain_schedule_adversarial.cpp)
target_link_libraries(test_gain_schedule_adversarial PRIVATE jihad_core gtest_main)
target_include_directories(test_gain_schedule_adversarial PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_gain_schedule_adversarial)

# J-GS.6.1 — Hypothesis-style property sweep over the three Mach ×
# altitude schedulers (deterministic-grid exhaustive walk, the C++
# sibling of py_glue/tests/test_gain_schedule_hypothesis.py). Pins
# the 6 properties any valid schedule must honour: anchor recovery
# (bit-exact at grid points), bit-identical repeat (Rule #20
# determinism), clamping idempotence, convex-hull membership
# (bilinear-vs-extrapolation safety property), centre-of-cell as the
# 4-corner average, and Lipschitz independence between axes.
# @req SR-CTL-LQR-SCHED2D-001 SR-CTL-TLSCHED-001 SR-CTL-HSCHED-001
add_executable(test_gain_schedule_property test_gain_schedule_property.cpp)
target_link_libraries(test_gain_schedule_property PRIVATE jihad_core gtest_main)
target_include_directories(test_gain_schedule_property PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_gain_schedule_property)

# R3.3.2 — Box-constrained QP solver (ADMM splitting).
add_executable(test_box_qp test_box_qp.cpp)
target_link_libraries(test_box_qp PRIVATE jihad_core gtest_main)
target_include_directories(test_box_qp PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_box_qp)

# R3.3.2 — Linear MPC autopilot (condensed QP via box-QP + warm start).
add_executable(test_linear_mpc_controller test_linear_mpc_controller.cpp)
target_link_libraries(test_linear_mpc_controller PRIVATE jihad_core gtest_main)
target_include_directories(test_linear_mpc_controller PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_linear_mpc_controller)

# R3.3.3 — Nonlinear MPC autopilot (Sequential Convex Programming).
add_executable(test_nonlinear_mpc_controller test_nonlinear_mpc_controller.cpp)
target_link_libraries(test_nonlinear_mpc_controller PRIVATE jihad_core gtest_main)
target_include_directories(test_nonlinear_mpc_controller PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_nonlinear_mpc_controller)

# R3.3.4 — Sliding-Mode inner-loop autopilot (Slotine-Li 1991).
add_executable(test_sliding_mode_controller test_sliding_mode_controller.cpp)
target_link_libraries(test_sliding_mode_controller PRIVATE jihad_core gtest_main)
target_include_directories(test_sliding_mode_controller PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_sliding_mode_controller)

# R3.3.5 — H∞ mixed-sensitivity inner-loop autopilot (LQG/LTR baseline).
add_executable(test_h_infinity_controller test_h_infinity_controller.cpp)
target_link_libraries(test_h_infinity_controller PRIVATE jihad_core gtest_main)
target_include_directories(test_h_infinity_controller PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_h_infinity_controller)

# J-GS.1.3 — Mach × altitude gain scheduler for the H∞ autopilot.
# Bilinear blend of pre-synthesised LTI realisations (A_K, B_K, C_K, D_K);
# reuses LqrError as the noexcept return enum (Rule #23 — every failure mode
# has a 1-D LQR scheduler sibling). See GAIN_SCHEDULING_PLAN.md §3.
# @req SR-CTL-HSCHED-001
add_executable(test_hinf_scheduler test_hinf_scheduler.cpp)
target_link_libraries(test_hinf_scheduler PRIVATE jihad_core gtest_main)
target_include_directories(test_hinf_scheduler PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_hinf_scheduler)

# R3.3.8 — Garnell three-loop missile autopilot.
add_executable(test_three_loop_autopilot test_three_loop_autopilot.cpp)
target_link_libraries(test_three_loop_autopilot PRIVATE jihad_core gtest_main)
target_include_directories(test_three_loop_autopilot PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_three_loop_autopilot)

# J-GS.QNORM Phase D — runtime integration tests for
# ThreeLoopAutopilot::set_schedule_q_normalised(...). Mirrors
# test_controllers_set_schedule.cpp's classical-path coverage but
# additionally proves the q-normalised branch:
#   * compute() takes the q-normalised path when active (numeric proof
#     via roll-axis algebra, 8-order-of-magnitude separation from the
#     static path).
#   * derive_scheduler_air_data populates q_dynamic_pa from the
#     simplified barometric density (parity with controls_design._isa_density).
#   * Mutual-exclusion contract between q-normalised + classical
#     schedules (the autopilot can hold at most one active schedule).
#   * Backward compat — without any schedule installed, output is
#     bit-exactly the pre-Phase-D static path (Rule #24).
#   * Launch-pad q=0 clamps internally to q_floor=1 Pa, no NaN/Inf
#     reaches the autopilot output (Rule #12 adversarial guard).
# @req SR-CTL-Q-NORMALISED-AUTOPILOT-001 (TODO: register in SRS.yaml)
add_executable(test_three_loop_autopilot_q_normalised
    test_three_loop_autopilot_q_normalised.cpp)
target_link_libraries(test_three_loop_autopilot_q_normalised PRIVATE
    jihad_core gtest_main)
target_include_directories(test_three_loop_autopilot_q_normalised PRIVATE
    ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_three_loop_autopilot_q_normalised)

# J-GS.1.6 — set_schedule(...) integration tests for the three flight
# autopilot controllers (LQR + three-loop + H∞). Covers backward-
# compat (no-schedule path bit-identical to pre-J-GS.1.6 behaviour),
# scheduling activation, scheduled vs static K divergence on a known
# input, and the H∞ n_K mismatch rejection (Rule #38 honest
# disclosure of the controller-order limitation).
# @req SR-CTL-LQR-SCHED2D-RUNTIME-001
# @req SR-CTL-TLP-SCHED-RUNTIME-001
# @req SR-CTL-HINF-SCHED-RUNTIME-001
add_executable(test_controllers_set_schedule test_controllers_set_schedule.cpp)
target_link_libraries(test_controllers_set_schedule PRIVATE jihad_core gtest_main)
target_include_directories(test_controllers_set_schedule PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_controllers_set_schedule)

# Stevens G5 — Runge-Kutta-Merson adaptive integrator (offline only).
add_executable(test_adaptive_integrator test_adaptive_integrator.cpp)
target_link_libraries(test_adaptive_integrator PRIVATE jihad_core gtest_main)
target_include_directories(test_adaptive_integrator PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_adaptive_integrator)

# Stevens G4 — output-feedback eigenstructure assignment.
add_executable(test_eigenstructure_assignment test_eigenstructure_assignment.cpp)
target_link_libraries(test_eigenstructure_assignment PRIVATE jihad_core gtest_main)
target_include_directories(test_eigenstructure_assignment PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_eigenstructure_assignment)

# Stevens G10 — balanced truncation (model reduction) + matrix-equation solver.
add_executable(test_balanced_truncation test_balanced_truncation.cpp)
target_link_libraries(test_balanced_truncation PRIVATE jihad_core gtest_main)
target_include_directories(test_balanced_truncation PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_balanced_truncation)

# Stevens G2 — Doyle-Stein Loop Transfer Recovery.
add_executable(test_ltr_recovery test_ltr_recovery.cpp)
target_link_libraries(test_ltr_recovery PRIVATE jihad_core gtest_main)
target_include_directories(test_ltr_recovery PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_ltr_recovery)

# R3.3.7 — INDI (Incremental Nonlinear Dynamic Inversion).
add_executable(test_indi_autopilot test_indi_autopilot.cpp)
target_link_libraries(test_indi_autopilot PRIVATE jihad_core gtest_main)
target_include_directories(test_indi_autopilot PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_indi_autopilot)

# R3.3.6 — L1 Adaptive Controller (Hovakimyan ch.2).
add_executable(test_l1_adaptive_controller test_l1_adaptive_controller.cpp)
target_link_libraries(test_l1_adaptive_controller PRIVATE jihad_core gtest_main)
target_include_directories(test_l1_adaptive_controller PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_l1_adaptive_controller)

# R3.4.1 — OptimalPN guidance (Bryson 1969).
add_executable(test_optimal_pn_guidance test_optimal_pn_guidance.cpp)
target_link_libraries(test_optimal_pn_guidance PRIVATE jihad_core gtest_main)
target_include_directories(test_optimal_pn_guidance PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_optimal_pn_guidance)

# 2026-06-02 — Reusable engagement-golden harness for the homing guidance
# family (Gap-A guidance fix). Runs each REAL law at the active phase and
# freezes the command, killing the engagement-math + phase-gate mutants the
# phase-4 contract suite leaves untested.
add_executable(test_guidance_engagement_golden test_guidance_engagement_golden.cpp)
target_link_libraries(test_guidance_engagement_golden PRIVATE jihad_core gtest_main)
target_include_directories(test_guidance_engagement_golden PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_guidance_engagement_golden)

# J-R4.8.2 — SPSC lock-free ring buffer (bridge daemon backbone).
# @req SR-BRIDGE-DAEMON-001
add_executable(test_spsc_ring test_spsc_ring.cpp)
if(JIHAD_SANITIZER_PROFILE STREQUAL "tsan")
    # TSan exercises this header-only concurrent primitive directly.  Linking
    # the monolithic physics library would rebuild unrelated Eigen-heavy GNC
    # translation units without adding any concurrency coverage.
    target_link_libraries(test_spsc_ring PRIVATE gtest_main Threads::Threads)
    set_property(TARGET test_spsc_ring PROPERTY CROSSCOMPILING_EMULATOR
        "${_JIHAD_TSAN_TEST_EXECUTOR}")
else()
    target_link_libraries(test_spsc_ring PRIVATE jihad_core gtest_main)
endif()
target_include_directories(test_spsc_ring PRIVATE
    ${CMAKE_CURRENT_SOURCE_DIR}
    ${PROJECT_SOURCE_DIR}/include)
gtest_discover_tests(test_spsc_ring)

# J-R4.8.2 — MockServoHal (software-only servo backend for the daemon).
# @req SR-BRIDGE-DAEMON-004
add_executable(test_mock_servo_hal test_mock_servo_hal.cpp)
target_link_libraries(test_mock_servo_hal PRIVATE jihad_core gtest_main)
target_include_directories(test_mock_servo_hal PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_mock_servo_hal)

# J-MFI Phase 2 — bench servo fault-injection knobs (ServoFaultKnobs).
# Six knob-by-knob behaviours + the Rule #20 default-off bit-exact
# baseline. design_only (the mock never flies).
# @req SR-BRIDGE-DAEMON-004
add_executable(test_mock_servo_hal_faults test_mock_servo_hal_faults.cpp)
target_link_libraries(test_mock_servo_hal_faults PRIVATE jihad_core gtest_main)
target_include_directories(test_mock_servo_hal_faults PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_mock_servo_hal_faults)

# J-R4.8.2 — BridgeDaemon (lifecycle + tick loop + bidirectional rings).
# @req SR-BRIDGE-DAEMON-002 SR-BRIDGE-DAEMON-003
add_executable(test_bridge_daemon test_bridge_daemon.cpp)
if(JIHAD_SANITIZER_PROFILE STREQUAL "tsan")
    # The bridge concurrency boundary consists of these three sources.  Keep
    # the TSan executable minimal so its evidence is about the threaded bridge,
    # not an incidental full rebuild of the flight-physics archive.
    target_sources(test_bridge_daemon PRIVATE
        ${CMAKE_CURRENT_SOURCE_DIR}/../src/bridge/bridge_daemon.cpp
        ${CMAKE_CURRENT_SOURCE_DIR}/../src/bridge/watchdog.cpp
        ${CMAKE_CURRENT_SOURCE_DIR}/../src/bridge/mock_servo_hal.cpp)
    target_link_libraries(test_bridge_daemon PRIVATE gtest_main Threads::Threads)
    set_property(TARGET test_bridge_daemon PROPERTY CROSSCOMPILING_EMULATOR
        "${_JIHAD_TSAN_TEST_EXECUTOR}")
else()
    target_link_libraries(test_bridge_daemon PRIVATE jihad_core gtest_main)
endif()
target_include_directories(test_bridge_daemon PRIVATE
    ${CMAKE_CURRENT_SOURCE_DIR}
    ${PROJECT_SOURCE_DIR}/include
    ${PROJECT_SOURCE_DIR}/../embedded)
gtest_discover_tests(test_bridge_daemon)

# J-MFI Phase 3 — bench servo fault propagation through the daemon tick
# loop into the published ServoFeedbackFrame (the real integration
# boundary; there is no ActuatorVoter — see the test header, Rule #38).
# @req SR-BRIDGE-DAEMON-002 SR-BRIDGE-DAEMON-004
add_executable(test_bridge_daemon_fault_propagation test_bridge_daemon_fault_propagation.cpp)
target_link_libraries(test_bridge_daemon_fault_propagation PRIVATE jihad_core gtest_main)
target_include_directories(test_bridge_daemon_fault_propagation PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_bridge_daemon_fault_propagation)

# J-R4.8.3 — Bridge watchdog (timeout → neutral hold).
# Pattern reference (PROVENANCE.md §3, 2026-05-16): PX4 mixer_module.cpp
# 3-tier output override; JIHAD adopts 2-tier (Forward / Override).
# @req SR-BRIDGE-WATCHDOG-001 SR-BRIDGE-WATCHDOG-002
add_executable(test_watchdog test_watchdog.cpp)
target_link_libraries(test_watchdog PRIVATE jihad_core gtest_main)
target_include_directories(test_watchdog PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_watchdog)

# J-R4.8.4 — WS relay codec (RFC 6455 binary frame encode/decode).
# @req SR-BRIDGE-WS-002
add_executable(test_ws_codec test_ws_codec.cpp)
target_link_libraries(test_ws_codec PRIVATE jihad_core gtest_main)
target_include_directories(test_ws_codec PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_ws_codec)

# J-R4.8.4 — WS handshake (HTTP upgrade + SHA1 + base64 + accept-key).
# @req SR-BRIDGE-WS-001
add_executable(test_ws_handshake test_ws_handshake.cpp)
target_link_libraries(test_ws_handshake PRIVATE jihad_core gtest_main)
target_include_directories(test_ws_handshake PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_ws_handshake)

# J-R4.8.4 — WS relay integration (POSIX socket + bridge daemon round-trip).
# @req SR-BRIDGE-WS-003
add_executable(test_ws_relay test_ws_relay.cpp)
target_link_libraries(test_ws_relay PRIVATE jihad_core gtest_main)
target_include_directories(test_ws_relay PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_ws_relay)

# Stevens G8 — Observer anti-windup + back-calc.
add_executable(test_anti_windup test_anti_windup.cpp)
target_link_libraries(test_anti_windup PRIVATE jihad_core gtest_main)
target_include_directories(test_anti_windup PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_anti_windup)

# Stevens G9 — ARX least-squares identification.
add_executable(test_arx_identifier test_arx_identifier.cpp)
target_link_libraries(test_arx_identifier PRIVATE jihad_core gtest_main)
target_include_directories(test_arx_identifier PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_arx_identifier)

# Stevens G3 — H∞ weights + H∞ norm.
add_executable(test_hinf_weights test_hinf_weights.cpp)
target_link_libraries(test_hinf_weights PRIVATE jihad_core gtest_main)
target_include_directories(test_hinf_weights PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_hinf_weights)

# R3.4.2 — PurePursuit + LeadCollision.
add_executable(test_pure_pursuit_guidance test_pure_pursuit_guidance.cpp)
target_link_libraries(test_pure_pursuit_guidance PRIVATE jihad_core gtest_main)
target_include_directories(test_pure_pursuit_guidance PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_pure_pursuit_guidance)

# R3.4.5 — BangBang RCS.
add_executable(test_bang_bang_guidance test_bang_bang_guidance.cpp)
target_link_libraries(test_bang_bang_guidance PRIVATE jihad_core gtest_main)
target_include_directories(test_bang_bang_guidance PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_bang_bang_guidance)

# R3.4.6 — Sliding-Mode terminal guidance.
add_executable(test_sliding_mode_guidance test_sliding_mode_guidance.cpp)
target_link_libraries(test_sliding_mode_guidance PRIVATE jihad_core gtest_main)
target_include_directories(test_sliding_mode_guidance PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_sliding_mode_guidance)

# R3.4.7 — Impact-Angle-Control guidance.
add_executable(test_impact_angle_guidance test_impact_angle_guidance.cpp)
target_link_libraries(test_impact_angle_guidance PRIVATE jihad_core gtest_main)
target_include_directories(test_impact_angle_guidance PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_impact_angle_guidance)

# R3.4.3 — Command Line of Sight (Beam Rider).
add_executable(test_clos_guidance test_clos_guidance.cpp)
target_link_libraries(test_clos_guidance PRIVATE jihad_core gtest_main)
target_include_directories(test_clos_guidance PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_clos_guidance)

# R3.4.4 — Integrated Guidance & Control.
add_executable(test_igc_guidance test_igc_guidance.cpp)
target_link_libraries(test_igc_guidance PRIVATE jihad_core gtest_main)
target_include_directories(test_igc_guidance PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_igc_guidance)

# Stevens.G6 — Word-length quantization analyzer.
add_executable(test_word_length_analyzer test_word_length_analyzer.cpp)
target_link_libraries(test_word_length_analyzer PRIVATE jihad_core gtest_main)
target_include_directories(test_word_length_analyzer PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_word_length_analyzer)

# R3.10 — Stability analyzer.
add_executable(test_stability_analyzer test_stability_analyzer.cpp)
target_link_libraries(test_stability_analyzer PRIVATE jihad_core gtest_main)
target_include_directories(test_stability_analyzer PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_stability_analyzer)

add_executable(test_acceptance_metrics test_acceptance_metrics.cpp)
target_link_libraries(test_acceptance_metrics PRIVATE jihad_core gtest_main)
target_include_directories(test_acceptance_metrics PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
target_compile_definitions(test_acceptance_metrics PRIVATE
    JIHAD_BASELINE_DIR="${CMAKE_CURRENT_SOURCE_DIR}/baselines")
gtest_discover_tests(test_acceptance_metrics)

add_executable(test_attitude_regulation_signs test_attitude_regulation_signs.cpp)
target_link_libraries(test_attitude_regulation_signs PRIVATE jihad_core gtest_main)
target_include_directories(test_attitude_regulation_signs PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_attitude_regulation_signs)

add_executable(test_covariance_homing test_covariance_homing.cpp)
target_link_libraries(test_covariance_homing PRIVATE jihad_core gtest_main)
target_include_directories(test_covariance_homing PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_covariance_homing)

# R3.5.1 — Unscented Kalman Filter.
add_executable(test_unscented_kalman test_unscented_kalman.cpp)
target_link_libraries(test_unscented_kalman PRIVATE jihad_core gtest_main)
target_include_directories(test_unscented_kalman PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_unscented_kalman)

# R3.5.2 — Cubature Kalman Filter.
add_executable(test_cubature_kalman test_cubature_kalman.cpp)
target_link_libraries(test_cubature_kalman PRIVATE jihad_core gtest_main)
target_include_directories(test_cubature_kalman PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_cubature_kalman)

# R3.5.3 — Factor Graph Smoother (post-flight batch).
add_executable(test_factor_graph_smoother test_factor_graph_smoother.cpp)
target_link_libraries(test_factor_graph_smoother PRIVATE jihad_core gtest_main)
target_include_directories(test_factor_graph_smoother PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_factor_graph_smoother)

# R3.5.4 — Multiple Hypothesis Tracker (Blackman 2004).
add_executable(test_mht_tracker test_mht_tracker.cpp)
target_link_libraries(test_mht_tracker PRIVATE jihad_core gtest_main)
target_include_directories(test_mht_tracker PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_mht_tracker)

# R3.2 — Algorithm Pluginization Registry.
add_executable(test_algorithm_registry test_algorithm_registry.cpp)
# J-AUDIT-GREEN (2026-07-04) — the --start-group wrapper is GONE. The circular
# edge it masked (algorithm_registrations.cpp in flight → Truth/NoisyTruth in
# design) was eliminated by moving the truth/noisy registrations into
# truth_navigation.cpp (design). The dependency is now strictly one-way
# (design PUBLIC-links flight), so plain jihad_core ordering resolves.
target_link_libraries(test_algorithm_registry PRIVATE jihad_core gtest_main)
target_include_directories(test_algorithm_registry PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_algorithm_registry)

# R7.21 — Launch Platform Model interface contract (J-R7.21.2).
# Header-only ILauncherModel + POD types + lifecycle invariants. Activates
# the TYPED_TEST_SUITE skeleton when J-R7.21.3 lands FreeBodyLauncher.
add_executable(test_launcher_interface_contract test_launcher_interface_contract.cpp)
target_link_libraries(test_launcher_interface_contract PRIVATE jihad_core gtest_main)
target_include_directories(test_launcher_interface_contract PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_launcher_interface_contract)

# R7.21.4 — RailLauncher: 1-DOF rail constraint with friction + hold-down +
# tip-off. Adversarial fixture (Rule #12), industry baseline anchor (Rule #19,
# NAVAIR 01-AIM9 §3.4), and Hypothesis-style property sweep.
add_executable(test_rail_launcher test_rail_launcher.cpp)
target_link_libraries(test_rail_launcher PRIVATE jihad_core gtest_main)
target_include_directories(test_rail_launcher PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_rail_launcher)

# Temporary FRG design A/B — exact recovered firing/inertial translation
# transforms and frozen launch samples.
add_executable(test_firing_inertial_translation
               test_firing_inertial_translation.cpp)
target_link_libraries(test_firing_inertial_translation
                      PRIVATE jihad_core gtest_main)
target_include_directories(test_firing_inertial_translation
                           PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_firing_inertial_translation)

# R7.21.5 — TubeLauncher: 1-DOF + chamber-gas barrel pressure pulse +
# friction. Industry baselines: Raytheon Stinger FIM-92 + RPG-7 booster.
# Adversarial fixture (Rule #12), property sweep over barrel pressure.
add_executable(test_tube_launcher test_tube_launcher.cpp)
target_link_libraries(test_tube_launcher PRIVATE jihad_core gtest_main)
target_include_directories(test_tube_launcher PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_tube_launcher)

# R7.21.6 — SoftLaunchTubeLauncher: eject motor → free-fall → main ignition.
# Three-phase lifecycle (Ignition / Releasing / Free). Industry baseline:
# Lockheed Martin Javelin FGM-148 TM 9-1425.
add_executable(test_soft_launch_tube_launcher test_soft_launch_tube_launcher.cpp)
target_link_libraries(test_soft_launch_tube_launcher PRIVATE jihad_core gtest_main)
target_include_directories(test_soft_launch_tube_launcher PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_soft_launch_tube_launcher)

# R7.21.7 — CanisterVlsLauncher: hot launch (Mk 41) + cold launch (Sylver/UVLS).
# First archetype with mode dispatch. Industry baselines: NSWCDD-TR-91/162 +
# SAAB Sylver A70 brochure.
add_executable(test_canister_vls_launcher test_canister_vls_launcher.cpp)
target_link_libraries(test_canister_vls_launcher PRIVATE jihad_core gtest_main)
target_include_directories(test_canister_vls_launcher PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_canister_vls_launcher)

# R7.21.8 — SiloLauncher: strategic / nuclear silo (R-36 / Sarmat / Minuteman).
# First DAL-A launcher. First archetype to use Erecting lifecycle phase.
# First archetype where ExternalCommand is the canonical primary trigger.
# Industry baseline: START-II Annex § III.B (Russian R-36 cold launch).
add_executable(test_silo_launcher test_silo_launcher.cpp)
target_link_libraries(test_silo_launcher PRIVATE jihad_core gtest_main)
target_include_directories(test_silo_launcher PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_silo_launcher)

# R7.21.9 — TelLauncher: transporter-erector-launcher (Iskander / SCUD / HIMARS).
# First archetype to use ALL 6 lifecycle states. First with time-varying body
# orientation during Erecting. First with INS alignment phase modeled in-line.
# Industry baseline: MIL-STD-810G §514.7 + IISS Military Balance 2018.
add_executable(test_tel_launcher test_tel_launcher.cpp)
target_link_libraries(test_tel_launcher PRIVATE jihad_core gtest_main)
target_include_directories(test_tel_launcher PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_tel_launcher)

# R7.21.10 — TowerLauncher: launch tower (Falcon 9 / Saturn V / Starship / SLS).
# Second DAL-A launcher. First archetype with multi-engine count. First with
# combined AND-logic trigger [chamber_pressure AND T/W]. First with swing-arm
# tip-off contribution. Industry baseline: SpaceX Falcon 9 user guide §3.2.
add_executable(test_tower_launcher test_tower_launcher.cpp)
target_link_libraries(test_tower_launcher PRIVATE jihad_core gtest_main)
target_include_directories(test_tower_launcher PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_tower_launcher)

# R7.21.11 — AircraftPylonLauncher: aircraft pylon drop-class
# (AIM-120 / AGM-86 / Hellfire / Mk 80). First AIR-launched archetype.
# First with non-zero initial velocity + carrier-frame ejector impulse +
# carrier-orientation inheritance. Industry baseline: MIL-STD-8591 §5.4 +
# AIAA 2014-1066 (F-18 weapon separation).
add_executable(test_aircraft_pylon_launcher test_aircraft_pylon_launcher.cpp)
target_link_libraries(test_aircraft_pylon_launcher PRIVATE jihad_core gtest_main)
target_include_directories(test_aircraft_pylon_launcher PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_aircraft_pylon_launcher)

# R7.21.12 — AircraftRailLauncher: aircraft rail-launched (AIM-9 / AGM-65 /
# R-73 / ASRAAM). LAST archetype (#10 of 10) — synthesis of AircraftPylon
# carrier inheritance + Rail 1-DOF dynamics with main motor on rail.
# Industry baseline: NAVAIR LAU-7 manual + AIM-9 published.
add_executable(test_aircraft_rail_launcher test_aircraft_rail_launcher.cpp)
target_link_libraries(test_aircraft_rail_launcher PRIVATE jihad_core gtest_main)
target_include_directories(test_aircraft_rail_launcher PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_aircraft_rail_launcher)

# R5.12 — Command Verification 5-stage state machine.
add_executable(test_command_verifier test_command_verifier.cpp)
target_link_libraries(test_command_verifier PRIVATE jihad_core gtest_main)
target_include_directories(test_command_verifier PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_command_verifier)

# R3.15.3 — Mission Database (MDB) C++ runtime registry.
add_executable(test_mdb_registry test_mdb_registry.cpp)
target_link_libraries(test_mdb_registry PRIVATE jihad_core gtest_main)
target_include_directories(test_mdb_registry PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_mdb_registry)

# R3.14.1 — Live ParameterStore.
add_executable(test_parameter_store test_parameter_store.cpp)
target_link_libraries(test_parameter_store PRIVATE jihad_core gtest_main)
target_include_directories(test_parameter_store PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_parameter_store)

# R3.14.3 — Simulator hot-reload entry point.
add_executable(test_simulator_hot_reload test_simulator_hot_reload.cpp)
target_link_libraries(test_simulator_hot_reload PRIVATE jihad_core gtest_main)
target_include_directories(test_simulator_hot_reload PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_simulator_hot_reload)

add_executable(test_geodesy test_geodesy.cpp)
target_link_libraries(test_geodesy PRIVATE jihad_core gtest_main)
target_include_directories(test_geodesy PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_geodesy)

add_executable(test_quaternion_state test_quaternion_state.cpp)
target_link_libraries(test_quaternion_state PRIVATE jihad_core gtest_main)
target_include_directories(test_quaternion_state PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_quaternion_state)

add_executable(test_atmosphere test_atmosphere.cpp)
target_link_libraries(test_atmosphere PRIVATE jihad_core gtest_main)
target_include_directories(test_atmosphere PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_atmosphere)

# F-ENV-3 (J-R-ENV-6) — US Std 1976 layer 6/7 (71→86 km geopotential)
# baseline anchor + opt-in strict_envelope (Rule #13 fail-loud) guard.
# Loads the extended baseline CSV directly to avoid copy-pasting frozen
# rows into a C++ literal — JIHAD_BASELINE_DIR is the canonical CMake
# pattern (mirrors test_second_order_step_response, J-R7.CH7.1).
add_executable(test_atmosphere_isa_layers_6_7 test_atmosphere_isa_layers_6_7.cpp)
target_link_libraries(test_atmosphere_isa_layers_6_7 PRIVATE jihad_core gtest_main)
target_include_directories(test_atmosphere_isa_layers_6_7 PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
target_compile_definitions(test_atmosphere_isa_layers_6_7 PRIVATE
    JIHAD_BASELINE_DIR="${CMAKE_CURRENT_SOURCE_DIR}/baselines")
gtest_discover_tests(test_atmosphere_isa_layers_6_7)

# Accumulated CG-shift physics used by ablation/separation/fault effects.
add_executable(test_mass_properties_cg_shift test_mass_properties_cg_shift.cpp)
target_link_libraries(test_mass_properties_cg_shift PRIVATE jihad_core gtest_main)
target_include_directories(test_mass_properties_cg_shift PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_mass_properties_cg_shift)

# J-R7.11.9 Phase F.9 Session 1 — PayloadTrajectory + MIRV fan-Δv tests.
add_executable(test_payload_trajectory test_payload_trajectory.cpp)
target_link_libraries(test_payload_trajectory PRIVATE jihad_core gtest_main)
target_include_directories(test_payload_trajectory PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_payload_trajectory)

# Fin-jam physics used by the active fault-injection system.
add_executable(test_actuator_jam test_actuator_jam.cpp)
target_link_libraries(test_actuator_jam PRIVATE jihad_core gtest_main)
target_include_directories(test_actuator_jam PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_actuator_jam)

add_executable(test_propulsion test_propulsion.cpp)
target_link_libraries(test_propulsion PRIVATE jihad_core gtest_main)
target_include_directories(test_propulsion PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_propulsion)

# Phase 17 N full — Monte Carlo dispersion multipliers (J-MC.PROPULSION.1).
add_executable(test_propulsion_multipliers test_propulsion_multipliers.cpp)
target_link_libraries(test_propulsion_multipliers PRIVATE jihad_core gtest_main)
target_include_directories(test_propulsion_multipliers PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_propulsion_multipliers)

add_executable(test_actuator test_actuator.cpp)
target_link_libraries(test_actuator PRIVATE jihad_core gtest_main)
target_include_directories(test_actuator PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_actuator)

add_executable(test_legacy_raj_mflag1_replay
               test_legacy_raj_mflag1_replay.cpp)
target_link_libraries(test_legacy_raj_mflag1_replay PRIVATE jihad_core gtest_main)
target_include_directories(test_legacy_raj_mflag1_replay PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_legacy_raj_mflag1_replay)

add_executable(test_mass_properties test_mass_properties.cpp)
target_link_libraries(test_mass_properties PRIVATE jihad_core gtest_main)
target_include_directories(test_mass_properties PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_mass_properties)

add_executable(test_aerodynamics test_aerodynamics.cpp)
target_link_libraries(test_aerodynamics PRIVATE jihad_core gtest_main)
target_include_directories(test_aerodynamics PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_aerodynamics)

# Phase 16 K Tier-2 — 10 new aero MC dispersion multipliers. Covers wiring +
# bit-exact baseline (Rule #20) + per-multiplier scaling + composition. Magnus
# is captured-but-inert in compute_state (wiring deferred to
# J-FAULT.16.K-MAGNUS-WIRE — Rule #36 honest disclosure). See the test file
# header for the per-multiplier scope notes.
add_executable(test_aero_multipliers_tier2 test_aero_multipliers_tier2.cpp)
target_link_libraries(test_aero_multipliers_tier2 PRIVATE jihad_core gtest_main)
target_include_directories(test_aero_multipliers_tier2 PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_aero_multipliers_tier2)

# J-MASS-REACH (2026-06-22) Phase 1c — CG→aero-moment transfer unit test.
# Proves the parity invariant (bit-exact nominal) + correct magnitude
# (+5 cm override produces ΔCM matching the closed-form within tolerance)
# + Rule #12 adversarial handling + the legacy-caller no-transfer
# backward-compat branch.
# @req SR-MASS-MOMENT-REACH-001 Rule #99 Rule #20 Rule #34 Rule #59
add_executable(test_aero_cg_moment_transfer test_aero_cg_moment_transfer.cpp)
target_link_libraries(test_aero_cg_moment_transfer PRIVATE jihad_core gtest_main)
target_include_directories(test_aero_cg_moment_transfer PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_aero_cg_moment_transfer)

# J-CATALOG-WIRE.2.B-CPP — fin Cl_d / CH_d runtime wire.
add_executable(test_fin_cl_ch_runtime test_fin_cl_ch_runtime.cpp)
target_link_libraries(test_fin_cl_ch_runtime PRIVATE jihad_core gtest_main)
target_include_directories(test_fin_cl_ch_runtime PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_fin_cl_ch_runtime)

add_executable(test_per_stage_length_l_ref test_per_stage_length_l_ref.cpp)
target_link_libraries(test_per_stage_length_l_ref PRIVATE jihad_core gtest_main)
target_include_directories(test_per_stage_length_l_ref PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_per_stage_length_l_ref)

add_executable(test_flight_phase test_flight_phase.cpp)
target_link_libraries(test_flight_phase PRIVATE jihad_core gtest_main)
target_include_directories(test_flight_phase PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_flight_phase)

add_executable(test_eom test_eom.cpp)
target_link_libraries(test_eom PRIVATE jihad_core gtest_main)
target_include_directories(test_eom PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_eom)

# F-ENV-1 (J-R-ENV-3): Coriolis + centrifugal apparent acceleration injection.
# Anchored to Stengel "Flight Dynamics" §3.3 closed forms.
add_executable(test_eom_coriolis_centrifugal test_eom_coriolis_centrifugal.cpp)
target_link_libraries(test_eom_coriolis_centrifugal PRIVATE jihad_core gtest_main)
target_include_directories(test_eom_coriolis_centrifugal PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_eom_coriolis_centrifugal)

# True-ECEF translational integrator core (J-GEO-ECEF.TRUE-INTEGRATOR slice 1a).
# Locks frame-honest gravity/body-force evaluation at the true ECEF position.
add_executable(test_eom_ecef test_eom_ecef.cpp)
target_link_libraries(test_eom_ecef PRIVATE jihad_core gtest_main)
target_include_directories(test_eom_ecef PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_eom_ecef)

# J-PHYS.A1 (2026-06-06): unified suite for the three classical rigid-body
# conservation laws (linear momentum, angular momentum, energy) on the
# production RocketDynamics::calculate_derivatives. Closes one of the seven
# physics-coverage gaps identified in the 2026-06-06 deep audit. Citations:
# Newton I (linear momentum); Goldstein 3rd ed Eq. 5.45 (angular momentum
# in inertial frame); any classical text (energy in conservative field).
add_executable(test_physics_conservation_laws test_physics_conservation_laws.cpp)
target_link_libraries(test_physics_conservation_laws PRIVATE jihad_core gtest_main)
target_include_directories(test_physics_conservation_laws PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_physics_conservation_laws)

# J-PHYS.B1 (2026-06-06): time-reversibility of the RK4 integration of
# the production EOM on conservative initial-value problems. Citations:
# Hairer-Nørsett-Wanner "Solving ODEs I" §II.16 (reversibility of one-
# step methods); Hairer-Wanner-Lubich "Geometric Numerical Integration"
# 2nd ed §V.1. Includes a negative control (damping torque) that proves
# the test is sensitive to dissipation.
add_executable(test_physics_reversibility test_physics_reversibility.cpp)
target_link_libraries(test_physics_reversibility PRIVATE jihad_core gtest_main)
target_include_directories(test_physics_reversibility PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_physics_reversibility)

# J-PHYS.C1 (2026-06-06): Galilean invariance — frame translation and
# velocity-boost symmetries of the production EOM under
# GravityModel::Constant (the only model that is exactly Galilean-
# inertial in the launch-fixed NED frame). Includes a J2 negative-
# control that confirms J2 gravity DOES break translation invariance,
# proving the test catches regressions aliasing J2 to Constant.
# Citations: Stengel "Flight Dynamics" 2nd ed §1.3 Eq. 1.3-1; Marion-
# Thornton "Classical Dynamics" 5e §2.3.
add_executable(test_physics_galilean_invariance test_physics_galilean_invariance.cpp)
target_link_libraries(test_physics_galilean_invariance PRIVATE jihad_core gtest_main)
target_include_directories(test_physics_galilean_invariance PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_physics_galilean_invariance)

# J-PHYS.D1 (2026-06-06): End-to-end vacuum ballistic — builds the full
# production Simulator pipeline (atmosphere + propulsion + actuator +
# aero + mass + EOM + flight-phase) configured for vacuum + zero
# thrust + zero fin command, and validates the trajectory against
# Stengel §2.1 closed-form vacuum projectile equations (parabola).
# Includes dt-halving convergence check that catches regression to
# a sub-RK4 integrator. Citations: Stengel "Flight Dynamics" 2nd ed
# §2.1 Eq. 2.1-29/30 + Marion-Thornton §2.4 Eq. 2.96-2.99.
add_executable(test_physics_vacuum_parabola test_physics_vacuum_parabola.cpp)
target_link_libraries(test_physics_vacuum_parabola PRIVATE jihad_core gtest_main)
target_include_directories(test_physics_vacuum_parabola PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_physics_vacuum_parabola)

# J-PHYS.E1 (2026-06-06): Rigid-body Euler equations — torque-free
# symmetric top body-frame precession (Goldstein 3rd ed Eq. 5.49) +
# Poinsot construction invariants on asymmetric bodies (kinetic
# energy + body-frame angular momentum magnitude conserved) +
# quaternion unit-norm drift bound over 5000 ticks + zero-state
# stays-at-rest sanity. Citations: Goldstein "Classical Mechanics"
# 3rd ed §5.6-§5.7 + Marion-Thornton 5e §11.7.
add_executable(test_physics_rigid_body_euler test_physics_rigid_body_euler.cpp)
target_link_libraries(test_physics_rigid_body_euler PRIVATE jihad_core gtest_main)
target_include_directories(test_physics_rigid_body_euler PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_physics_rigid_body_euler)

# J-PHYS.H13 (2026-06-06): Multi-stage Tsiolkovsky + hot-staging — 6 tests:
# Stage start times track separation events + propellant fraction
# respects stage-local time + 2-stage Tsiolkovsky mass profile +
# hot-staging via early stage-start + stage local time resets on
# separation + stage index monotonicity. Tests the compound multi-stage
# behaviour the per-event J-PHYS.H6 test exercises individually.
add_executable(test_physics_multistage_tsiolkovsky test_physics_multistage_tsiolkovsky.cpp)
target_link_libraries(test_physics_multistage_tsiolkovsky PRIVATE jihad_core gtest_main)
target_include_directories(test_physics_multistage_tsiolkovsky PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_physics_multistage_tsiolkovsky)

# J-PHYS.H12 (2026-06-06): Controller acceptance metrics — 6 tests:
# Internal canonical linear-plant response + common robustness margins
# (GM ≥ 6 dB, PM ≥ 30°) + NMP dip exists +
# integrator drives SS-error to zero + linearity (doubling command
# doubles SS response) + Rule #12 fail-loud on malformed gains. Tests
# the Rule #17 synthetic acceptance pipeline (compute_three_loop_acceptance).
# Published Jackson Eq. 19 parity is tested separately in
# test_acceptance_metrics::JacksonPublishedBenchmark.
add_executable(test_physics_controller_acceptance test_physics_controller_acceptance.cpp)
target_link_libraries(test_physics_controller_acceptance PRIVATE jihad_core gtest_main)
target_include_directories(test_physics_controller_acceptance PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_physics_controller_acceptance)

# J-PHYS.H11 (2026-06-06): Full Simulator pipeline end-to-end — 5 tests:
# Powered ascent profile (mass decreases monotonically, altitude rises) +
# burnout transition (mass stabilises after burn) + aero drag bounds
# terminal velocity + energy decreases during atmospheric coast +
# independent runs bit-equal (Rule #20 on full pipeline). Tests the
# `build_default_simulator` integrated pipeline (atmosphere + aero +
# propulsion + mass + actuator + EOM all wired together).
add_executable(test_physics_simulator_end_to_end test_physics_simulator_end_to_end.cpp)
target_link_libraries(test_physics_simulator_end_to_end PRIVATE jihad_core gtest_main)
target_include_directories(test_physics_simulator_end_to_end PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_physics_simulator_end_to_end)

# J-PHYS.H9 (2026-06-06): Flight regimes — 5 tests:
# Wingless airframe Mach-independent (Rule #20 bit-exact) +
# winged airframe shows Prandtl-Glauert compressibility +
# transonic Mach 0.85-1.15 finite + envelope variant worst-case +
# fineness-to-Cd correlation matches Hoerner breakpoints. Tests the
# Rule #72 Mach-aware static margin code. References: Anderson §11.3,
# Hoerner §6.18.
add_executable(test_physics_flight_regimes test_physics_flight_regimes.cpp)
target_link_libraries(test_physics_flight_regimes PRIVATE jihad_core_design gtest_main)
target_include_directories(test_physics_flight_regimes PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_physics_flight_regimes)

# J-PHYS.H8 (2026-06-06): Environmental coupling positive — 5 tests:
# Constant gravity exactly 9.80665 + Somigliana matches WGS84 equator/pole +
# J2 differs from Constant + Earth rotation rate matches WGS84 sidereal +
# Coriolis-enabled deflects long-range trajectory. Tests the EOM with
# Earth-rotation forces enabled (previously only NEGATIVE-controlled).
# References: Somigliana 1929, NIMA TR8350.2, Vallado §2.4 + §3.4.
add_executable(test_physics_environmental_coupling test_physics_environmental_coupling.cpp)
target_link_libraries(test_physics_environmental_coupling PRIVATE jihad_core gtest_main)
target_include_directories(test_physics_environmental_coupling PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_physics_environmental_coupling)

# J-PHYS.H7 (2026-06-06): Guidance + control physics responses — 6 tests:
# PN heading-error initial accel matches Zarchan Eq. 2.62 +
# maneuver response starts at 0 (N'=3) + ramps monotonically (N'=4) +
# 2D head-on intercepts with miss < 5 m + higher N' reduces miss
# (Zarchan Fig. 2.10) + N'=2 singularity handled via L'Hôpital limit.
# Tests the production engagement_2d harness directly (the same code
# the Live GNC Lab uses for live trajectory comparison).
add_executable(test_physics_guidance_control_responses test_physics_guidance_control_responses.cpp)
target_link_libraries(test_physics_guidance_control_responses PRIVATE jihad_core_design gtest_main)
target_include_directories(test_physics_guidance_control_responses PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_physics_guidance_control_responses)

# J-PHYS.H6 (2026-06-06): Staging dynamics — 6 tests:
# initial mass = sum of stages + pre-separation mass continuous +
# separation drops lower-stage dry mass exactly + post-separation CG
# is upper-stage only + post-separation inertia upper-stage only +
# premature execute_separation rejected (timing discipline).
# References: Sutton-Biblarz §4.4, Curtis §11.7.
add_executable(test_physics_staging_dynamics test_physics_staging_dynamics.cpp)
target_link_libraries(test_physics_staging_dynamics PRIVATE jihad_core gtest_main)
target_include_directories(test_physics_staging_dynamics PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_physics_staging_dynamics)

# J-PHYS.H5 (2026-06-06): Tsiolkovsky powered ascent — 5 tests:
# burnout velocity matches Tsiolkovsky + gravity loss + burnout altitude
# matches closed-form + zero-thrust gives free-fall (sanity) + higher Isp
# gives higher v_burnout (monotonic) + post-burnout energy conserved.
# Tests the EOM under time-varying mass + constant thrust + gravity in
# vacuum. References: Tsiolkovsky 1903, Sutton-Biblarz §3.3 + §4.2.4.
add_executable(test_physics_tsiolkovsky_powered_ascent test_physics_tsiolkovsky_powered_ascent.cpp)
target_link_libraries(test_physics_tsiolkovsky_powered_ascent PRIVATE jihad_core gtest_main)
target_include_directories(test_physics_tsiolkovsky_powered_ascent PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_physics_tsiolkovsky_powered_ascent)

# J-PHYS.H4 (2026-06-06): MassPropertiesModel time-varying — 5 tests:
# monotonic mass decrease + mass conservation (m0-m_burnout=m_prop) +
# CG monotonic shift from full-tank to empty + inertia endpoint exact
# + post-burnout state constant (no extrapolation). Tests the production
# `MassPropertiesModel` with a single-stage thrust curve.
add_executable(test_physics_mass_time_varying test_physics_mass_time_varying.cpp)
target_link_libraries(test_physics_mass_time_varying PRIVATE jihad_core gtest_main)
target_include_directories(test_physics_mass_time_varying PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_physics_mass_time_varying)

# J-PHYS.H3 (2026-06-06): Propulsion total impulse + interpolation —
# 6 tests against Sutton-Biblarz Eq. 3.31:
# total_impulse = ∫thrust dt + linear interpolation midpoint +
# auto-mass-flow conserves propellant + post-burnout zero + unpowered
# stage zero + altitude correction matches F_alt = F_base + (P_e-P_amb)*A_exit.
add_executable(test_physics_propulsion_impulse test_physics_propulsion_impulse.cpp)
target_link_libraries(test_physics_propulsion_impulse PRIVATE jihad_core gtest_main)
target_include_directories(test_physics_propulsion_impulse PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_physics_propulsion_impulse)

# J-PHYS.H2 (2026-06-06): Aerodynamics Barrowman design primitives —
# 7 tests against Barrowman 1967 NASA TM X-73256 closed-form:
# nose CN_α=2 for all 4 shapes + nose x_cp per shape-fraction +
# fin CN_α ~ (s/d)² aspect ratio + fin count scales linearly +
# baseline tail rocket statically stable + canard reduces SM +
# SM=0 at neutral-point CG. Tests the design-time Barrowman code
# (`core_cpp/src/design/static_margin.cpp`) used by Stage 1.9
# traffic-light, Rule #18 classifier, WASM compute_static_margin_*.
add_executable(test_physics_aero_barrowman test_physics_aero_barrowman.cpp)
target_link_libraries(test_physics_aero_barrowman PRIVATE jihad_core_design gtest_main)
target_include_directories(test_physics_aero_barrowman PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_physics_aero_barrowman)

# J-PHYS.H1 (2026-06-06): AtmosphereModel full-table US-1976 parity —
# every CSV row (0..86 km, 19 rows × 4 properties = 76 anchor values)
# + monotonic pressure decrease + temperature lapse follows US-1976
# §1.2.5 sign pattern + positive density everywhere + ideal-gas
# speed-of-sound relation a=sqrt(gamma R T) + Rule #13 strict-envelope
# rejects above 86 km. Extends existing test_atmosphere_isa_layers_6_7
# from 4 rows (layers 6-7) to 19 rows (full table).
add_executable(test_physics_atmosphere_full_table test_physics_atmosphere_full_table.cpp)
target_link_libraries(test_physics_atmosphere_full_table PRIVATE jihad_core gtest_main)
target_include_directories(test_physics_atmosphere_full_table PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
target_compile_definitions(test_physics_atmosphere_full_table PRIVATE
    JIHAD_BASELINE_DIR="${CMAKE_CURRENT_SOURCE_DIR}/baselines")
gtest_discover_tests(test_physics_atmosphere_full_table)

# J-PHYS.G1 (2026-06-06): Long-duration numerical stability —
# 10,000-tick (100 s @ 100 Hz) integration with five invariants:
# (1) no NaN/Inf at any step, (2) quaternion norm drift < 1e-8,
# (3) state bounded from rest, (4) energy drift < 0.1% over 100 s
# vacuum free-fall, (5) NED angular momentum holds < 1e-4 over
# 10k torque-free ticks. Closes the long-time stability gap left
# by single-step convergence tests. Citations: Hairer-Wanner-Lubich
# "Geometric Numerical Integration" 2nd ed §V.1 + Goldstein §5.6.
add_executable(test_physics_long_duration_stability test_physics_long_duration_stability.cpp)
target_link_libraries(test_physics_long_duration_stability PRIVATE jihad_core gtest_main)
target_include_directories(test_physics_long_duration_stability PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_physics_long_duration_stability)

# F-ENV-2 (J-R-ENV-4): canonical Earth-radius constant parity. Locks the
# wgs84::EARTH_MEAN_RADIUS_M / IGRF_REFERENCE_RADIUS_M routing across
# atmosphere / lambert / guidance / area_aim / wmm so a refactor that
# silently re-introduces a "6371000" literal trips the gate.
add_executable(test_earth_radius_canonical test_earth_radius_canonical.cpp)
target_link_libraries(test_earth_radius_canonical PRIVATE jihad_core gtest_main)
target_include_directories(test_earth_radius_canonical PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_earth_radius_canonical)

# F-AERO-1 (J-R-AERO-1): aerodynamic table out-of-range policy + silent-clamp
# audit counter. Locks the three-tier opt-in escalation (Clamp default = bit-
# exact preservation; ClampAndCount = auditable; Reject = fail-loud) on the
# BoundedGridInterpolator + the AerodynamicsModel::envelope_exceeded_count
# regression for the aerodynamics.cpp Mach-clamp smoking gun. Rules #12 #13
# #15 #16 #20 #32 #36.
add_executable(test_aero_envelope_exceeded test_aero_envelope_exceeded.cpp)
target_link_libraries(test_aero_envelope_exceeded PRIVATE jihad_core gtest_main)
target_include_directories(test_aero_envelope_exceeded PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_aero_envelope_exceeded)

add_executable(test_rk4_integrator test_rk4_integrator.cpp)
target_link_libraries(test_rk4_integrator PRIVATE jihad_core gtest_main)
target_include_directories(test_rk4_integrator PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_rk4_integrator)

# J-R7.36.5 — Richardson / dt-halving convergence audit for the generic
# `rk4_step` template (Zarchan Ch.1 Gap #2 closure). Pairs with
# `test_rk4_integrator.cpp` (single-dt sanity) — this file proves
# 4th-order convergence on analytical ODEs.
add_executable(test_rk4_convergence test_rk4_convergence.cpp)
target_link_libraries(test_rk4_convergence PRIVATE jihad_core gtest_main)
target_include_directories(test_rk4_convergence PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_rk4_convergence)

# J-R7.36.6 — Higher-order EKF state-transition discretization (Zarchan
# Ch.1 Gap #3 closure). Validates `discretize_transition_taylor<N, ORDER>`
# against Eigen's expm() (test-only dependency via unsupported/Eigen/
# MatrixFunctions). Proves: (1) ORDER=1 bit-exact to legacy `I + F_c·dt`,
# (2) ORDER=3 matches expm() to 1e-6 at 1 kHz IMU rate, (3) Richardson
# convergence at the predicted rate, (4) Rule #12 NaN/Inf propagation,
# (5) Rule #20 determinism, (6) operator-facing benefit on aggressive
# manoeuvres.
add_executable(test_discretize_transition test_discretize_transition.cpp)
target_link_libraries(test_discretize_transition PRIVATE jihad_core gtest_main)
target_include_directories(test_discretize_transition PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_discretize_transition)

add_executable(test_gnc_navigation test_gnc_navigation.cpp)
target_link_libraries(test_gnc_navigation PRIVATE jihad_core gtest_main)
target_include_directories(test_gnc_navigation PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_gnc_navigation)

# J-R7.9.5 — Sensor noise models extracted from NoisyTruthNavigation.
# Covers ImuModel + GpsModel + MagModel unit behaviour plus the
# post-refactor parity contract (RNG call order preserved).
# @req SR-SIM-SENSOR-IMU-001 SR-SIM-SENSOR-GPS-001 SR-SIM-SENSOR-MAG-001
add_executable(test_sim_sensor_models test_sim_sensor_models.cpp)
target_link_libraries(test_sim_sensor_models PRIVATE jihad_core gtest_main)
target_include_directories(test_sim_sensor_models PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_sim_sensor_models)

# J-SENSOR-FAULT-INJECTION: adversarial fault hooks on the sensor models
# (Rule #12 + Rule #29 essential test #6). Covers gyro_stuck / imu_saturate /
# gps_dropout / mag_anomaly behaviour + the Rule #20 bit-exact contract
# (default config ⇒ no behavioural change, no extra RNG draws).
# @req SR-SIM-SENSOR-IMU-001 SR-SIM-SENSOR-GPS-001 SR-SIM-SENSOR-MAG-001
add_executable(test_sensor_fault_injection test_sensor_fault_injection.cpp)
target_link_libraries(test_sensor_fault_injection PRIVATE jihad_core gtest_main)
target_include_directories(test_sensor_fault_injection PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_sensor_fault_injection)

# J-ATM-UNIFY.5.2a: the baro noise + rate-gating pipeline (closes the
# J-R7.9.6 deferral). Covers Rule #20 bit-exact passthrough (default config,
# no RNG draw), the single-draw pressure->altitude self-consistent propagation,
# update_hz rate-gating, and determinism.
# @req SR-SIM-SENSOR-BARO-001
add_executable(test_baro_model test_baro_model.cpp)
target_link_libraries(test_baro_model PRIVATE jihad_core gtest_main)
target_include_directories(test_baro_model PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_baro_model)

# J-FAULT.2.1 (Phase 2, taxonomy B.1 servo_stuck + B.2 servo_runaway) —
# actuator fault injection. Dedicated target so the sensor-fault file
# stays focused on the A.1-A.8 sensor suite.
add_executable(test_actuator_fault_injection test_actuator_fault_injection.cpp)
target_link_libraries(test_actuator_fault_injection PRIVATE jihad_core gtest_main)
target_include_directories(test_actuator_fault_injection PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_actuator_fault_injection)

# J-FAULT.2.3 (Phase 2, taxonomy B.5 fin_loss) — PERMANENT physics
# tests for the FinLossModel + AerodynamicsModel integration. NOT an
# injector — fin loss is a structural event that perturbs the aero +
# mass models for the rest of the run.
add_executable(test_fin_loss test_fin_loss.cpp)
target_link_libraries(test_fin_loss PRIVATE jihad_core gtest_main)
target_include_directories(test_fin_loss PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_fin_loss)

# J-FAULT.3.0 + J-FAULT.3.1 (Phase 3 founding, taxonomy C.1 flameout) —
# engine fault injection. Dedicated target so the actuator-fault file
# stays focused on the B.1-B.7 surface; this file holds the engine
# surface so the inventory references one dedicated CMake target.
# Phase 3 follow-up sub-sessions extend it with thrust_anomaly (C.2/3)
# / nozzle_burn_through (C.5) / combustion_instability (C.7) blocks.
# @req SR-FAULT-INJECTOR-ENGINE-001
add_executable(test_engine_fault_injection test_engine_fault_injection.cpp)
target_link_libraries(test_engine_fault_injection PRIVATE jihad_core gtest_main)
target_include_directories(test_engine_fault_injection PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_engine_fault_injection)

# J-FAULT.9 (Phase 9, 2026-06-07) — FCS computer fault injectors
# (H.1 watchdog_timeout + H.2 math_nan + H.3 stack_overflow + H.4
# wcet_violation). H.5 ecc_error deferred to MOCK_DEBT::fcs-ecc-error
# -pending. ~24 GoogleTest cases covering: defaults / activation /
# one-shot / target enum / envelope clamp / reset + FcsFaultManager
# integration dispatch.
# @req SR-FAULT-INJECTOR-FCS-001 + SR-FAULT-INJECTOR-FCS-MANAGER-001
add_executable(test_fcs_fault_injection test_fcs_fault_injection.cpp)
target_link_libraries(test_fcs_fault_injection PRIVATE jihad_core gtest_main)
target_include_directories(test_fcs_fault_injection PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_fcs_fault_injection)

# J-FAULT.7 (Phase 7, 2026-06-07) — Communications fault injectors
# (F.1 can_bus_drop + F.2 uart_corruption + F.3 telemetry_loss + F.4
# gps_spoofing + F.5 gps_jamming). 27 GoogleTest cases: 4-6 per
# injector (defaults / activation / window boundaries / NaN+Inf
# adversarial / RNG determinism for F.2) + 5 manager dispatch tests
# (empty / single / all-5 simultaneous / reset / deterministic seed).
# Callsite-wiring + actual frame mangling deferred to MOCK_DEBT::
# comms-* entries.
# @req SR-FAULT-INJECTOR-COMMS-001 + SR-FAULT-INJECTOR-COMMS-MANAGER-001
add_executable(test_comms_fault_injection test_comms_fault_injection.cpp)
target_link_libraries(test_comms_fault_injection PRIVATE jihad_core gtest_main)
target_include_directories(test_comms_fault_injection PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_comms_fault_injection)

# J-FAULT.7.1-WIRE — CAN bus drop callsite wiring test (resolve_fin_command
# zeros + snapshot flag propagation). 3 tests.
add_executable(test_can_bus_drop_callsite test_can_bus_drop_callsite.cpp)
target_link_libraries(test_can_bus_drop_callsite PRIVATE jihad_core gtest_main)
target_include_directories(test_can_bus_drop_callsite PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_can_bus_drop_callsite)

# J-FAULT.8 (Phase 8, 2026-06-07) — Power fault injectors (G.1
# battery_sag + G.2 bus_undervoltage + G.3 power_surge). 21
# GoogleTest cases: 5 per injector (defaults / activation / window /
# perturbation math / NaN+Inf adversarial) + 6 manager dispatch
# (empty / single / all-3 compounded chaining / reset / nominal
# bus override / is_brownout convenience). Zero RNG — deterministic
# dispatch by design. INA226 driver hook is wider sweep —
# MOCK_DEBT::power-fault-fcs-brownout-wire-pending.
# @req SR-FAULT-INJECTOR-POWER-001 + SR-FAULT-INJECTOR-POWER-MANAGER-001
add_executable(test_power_fault_injection test_power_fault_injection.cpp)
target_link_libraries(test_power_fault_injection PRIVATE jihad_core gtest_main)
target_include_directories(test_power_fault_injection PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_power_fault_injection)

# J-FAULT.10 (Phase 10, 2026-06-07) — Environment fault injectors
# (I.1 wind_gust + I.2 thermal_layer + I.3 emi_interference + I.4
# solar_flare). 25 GoogleTest cases: 5 per injector (defaults /
# activation / window / dispatch math / NaN+Inf adversarial) + 5
# manager dispatch (empty / single / all-4 simultaneous / reset /
# sensor channel routing). Zero RNG — deterministic dispatch by
# design. Aero + atmo + sensor noise wire is wider sweep —
# MOCK_DEBT::env-fault-* entries (6 entries).
# @req SR-FAULT-INJECTOR-ENV-001 + SR-FAULT-INJECTOR-ENV-MANAGER-001
add_executable(test_environment_fault_injection test_environment_fault_injection.cpp)
target_link_libraries(test_environment_fault_injection PRIVATE jihad_core gtest_main)
target_include_directories(test_environment_fault_injection PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_environment_fault_injection)

# J-FAULT.3.4 (Phase 3, taxonomy C.6 pogo) — PERMANENT physics
# tests for the PogoModel + Simulator thrust modulation. Sibling of
# fin_loss: NOT an injector — Pogo is structural-propulsion feedback
# that modulates the thrust scalar via a closed-form damped sine
# (Rule #34 approximation contract; advisory_only until CFD parity).
add_executable(test_pogo_oscillation test_pogo_oscillation.cpp)
target_link_libraries(test_pogo_oscillation PRIVATE jihad_core gtest_main)
target_include_directories(test_pogo_oscillation PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_pogo_oscillation)

# J-FAULT.4.1 (Phase 4, taxonomy D.1 recontact tracking) — PERMANENT
# post-separation physics tests for the SeparatedBodyDynamics +
# Simulator CPA tracking. Sibling of fin_loss + pogo: NOT an injector
# — recontact tracking is a permanent physics class that integrates
# the separated lower stage's ballistic trajectory + computes CPA
# (Closest Point of Approach) vs the upper stage, flagging recontact
# warnings when CPA drops below the operator-authored safety
# threshold. Rule #34 approximation contract; advisory_only until
# 6-DOF parity (Falcon 9 grasshopper / Atlas-V SRB analysis) lands.
add_executable(test_recontact_tracking test_recontact_tracking.cpp)
target_link_libraries(test_recontact_tracking PRIVATE jihad_core gtest_main)
target_include_directories(test_recontact_tracking PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_recontact_tracking)

# J-FAULT.4.2 (Phase 4, taxonomy D.2 plume impingement) — PERMANENT
# post-separation physics tests for the PlumeImpingementModel +
# Simulator integration. Sibling of fin_loss + pogo + recontact: NOT
# an injector — plume impingement is a permanent physics class that
# evaluates the inverse-square law within an operator-authored cone
# half-angle to compute thermal flux + dynamic pressure on the
# separated lower stage. D.1 dependency: when the recontact tracker
# is wired AND active, the Simulator passes its separated-body
# position to the plume model; otherwise the plume model
# short-circuits (Rule #12 NaN-safe). Rule #34 approximation
# contract; advisory_only until Saturn V S-IC retro-rocket plume
# CFD parity lands (J-FAULT.4.2.WIDER-SWEEP).
add_executable(test_plume_impingement test_plume_impingement.cpp)
target_link_libraries(test_plume_impingement PRIVATE jihad_core gtest_main)
target_include_directories(test_plume_impingement PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_plume_impingement)

# J-FAULT.4.3 — TumbleModel: post-separation rigid-body angular dynamics
# permanent physics (Phase 4 D.3). SIBLING test target of test_fin_loss +
# test_pogo_oscillation + test_recontact_tracking + test_plume_impingement.
add_executable(test_tumble_dynamics test_tumble_dynamics.cpp)
target_link_libraries(test_tumble_dynamics PRIVATE jihad_core gtest_main)
target_include_directories(test_tumble_dynamics PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_tumble_dynamics)

# J-FAULT.5 — Phase 5 separation fault injection (D.4-D.7). SIBLING
# target of test_engine_fault_injection (Phase 3) + test_actuator_fault_
# injection (Phase 2). Covers the 4 injector classes + the manager
# dispatch + Rule #12 NaN/Inf adversarial gates + Rule #20 baseline.
add_executable(test_separation_fault_injection test_separation_fault_injection.cpp)
target_link_libraries(test_separation_fault_injection PRIVATE jihad_core gtest_main)
target_include_directories(test_separation_fault_injection PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_separation_fault_injection)

# J-FAULT.0.3 — IFaultInjector base interface smoke test (Phase 0 foundation
# per FAULT_INJECTION_MASTER_PLAN v1.2 §13). Header-only target — does NOT
# link jihad_core because the foundation interface has no library implementation
# yet; per-category derived classes link separately in later phases.
add_executable(test_i_fault_injector test_i_fault_injector.cpp)
target_link_libraries(test_i_fault_injector PRIVATE gtest_main)
# Use the relative path from tests/ to include/ (CMAKE_CURRENT_SOURCE_DIR is
# always core_cpp/tests/ regardless of parent project). The earlier use of
# ${CMAKE_SOURCE_DIR}/include broke in the py_glue add_subdirectory build
# because CMAKE_SOURCE_DIR resolved to py_glue/ there — bug surfaced by
# J-FAULT.1.5 (2026-06-06).
target_include_directories(test_i_fault_injector PRIVATE
    ${CMAKE_CURRENT_SOURCE_DIR}/../include
    ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_i_fault_injector)

# J-R-SENSOR-2: sim sensor model fidelity additions (in-scope subset).
# - GPS lever-arm offset (Stengel §11)
# - IMU one-pole bandwidth low-pass (Bachmann §3)
# - Magnetometer soft-iron + hard-iron distortion (Renaudin et al. 2010)
# Each test file proves the new physics AND locks the Rule #20 bit-exact
# legacy path so seed-pinned regressions / golden CSVs do not regress.
# @req SR-SIM-SENSOR-GPS-001 SR-SIM-SENSOR-IMU-001 SR-SIM-SENSOR-MAG-001
add_executable(test_gps_lever_arm test_gps_lever_arm.cpp)
target_link_libraries(test_gps_lever_arm PRIVATE jihad_core gtest_main)
target_include_directories(test_gps_lever_arm PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_gps_lever_arm)

add_executable(test_imu_bandwidth test_imu_bandwidth.cpp)
target_link_libraries(test_imu_bandwidth PRIVATE jihad_core gtest_main)
target_include_directories(test_imu_bandwidth PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_imu_bandwidth)

add_executable(test_mag_soft_iron test_mag_soft_iron.cpp)
target_link_libraries(test_mag_soft_iron PRIVATE jihad_core gtest_main)
target_include_directories(test_mag_soft_iron PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_mag_soft_iron)

# J-R7.9.6: SimulatedImu + IdealImu — IIMU adapters for unified sim/flight path.
# @req SR-SIM-SENSOR-IMU-002
add_executable(test_simulated_imu test_simulated_imu.cpp)
target_link_libraries(test_simulated_imu PRIVATE jihad_core gtest_main)
target_include_directories(test_simulated_imu PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_simulated_imu)

add_executable(test_gnc_guidance test_gnc_guidance.cpp)
target_link_libraries(test_gnc_guidance PRIVATE jihad_core gtest_main)
target_include_directories(test_gnc_guidance PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_gnc_guidance)

# J-R7.37.4 — CPA terminal-resolution (Zarchan Ch.2 post-CPA behaviour).
add_executable(test_gnc_cpa test_gnc_cpa.cpp)
target_link_libraries(test_gnc_cpa PRIVATE jihad_core gtest_main)
target_include_directories(test_gnc_cpa PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_gnc_cpa)

# J-R7.36.x — Zarchan Ch.1 audit Gap #4 closure: PN LOS-rate fading-memory
# filter + closed-form anchor. Header-only `FirstOrderIir<T>` template;
# Zarchan Listing 1.2  y_n = 1 - (1-G)^n  reproduced to 1e-12; adversarial
# NaN/Inf/subnormal + determinism essential tests (Rule #29).
# @req SR-GUI-LOS-FILTER-001 SR-GUI-LOS-FILTER-002 SR-GUI-LOS-FILTER-003 SR-GUI-LOS-FILTER-004
add_executable(test_first_order_iir test_first_order_iir.cpp)
target_link_libraries(test_first_order_iir PRIVATE jihad_core gtest_main)
target_include_directories(test_first_order_iir PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_first_order_iir)

# J-R7.CH1.C — Zarchan Ch.1 Listing 1.1 + Ogata §5.4 industry-baseline anchor
# for ANY 2nd-order step response in JIHAD. Frozen CSVs (undamped omega=20
# at 1e-12 / Ogata underdamped omega=80 zeta=0.7 at 1e-10) + RK4 dt-halving
# convergence proof (Ch.1 page 5 recipe, Richardson p >= 3.5) + overdamped
# closed-form vs RK4 cross-check. Promotes SecondOrderActuatorModel parity
# from self-referential (Python golden CSV) to industry-anchored (Rule #19
# + Rule #34 + ZARCHAN_CH1_CLOSURE_PLAN.md §J-R7.CH1.C).
# @req SR-DSN-2ND-ORDER-STEP-001
add_executable(test_second_order_step_response test_second_order_step_response.cpp)
target_link_libraries(test_second_order_step_response PRIVATE jihad_core gtest_main)
target_include_directories(test_second_order_step_response PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
target_compile_definitions(test_second_order_step_response PRIVATE
    JIHAD_BASELINE_DIR="${CMAKE_CURRENT_SOURCE_DIR}/baselines")
gtest_discover_tests(test_second_order_step_response)

# J-R7.CH7.1 — Zarchan Ch.7 two-state fading-memory filter (the alpha-beta
# tracker). Replaces the (finite-diff + first-order IIR) seeker LOS-rate chain
# with the Chapter-7 recursion G=1-beta^2 / H=(1-beta)^2. Frozen Table 7.1 ramp
# anchor (Rule #19) + zero-lag + beta=0=finite-diff + noise/lag tradeoff +
# adversarial NaN/Inf/subnormal + determinism essential tests (Rule #29).
# @req SR-GUI-LOS-FILTER-005 SR-GUI-LOS-FILTER-006 SR-GUI-LOS-FILTER-007 SR-GUI-LOS-FILTER-008
add_executable(test_fading_memory_filter test_fading_memory_filter.cpp)
target_link_libraries(test_fading_memory_filter PRIVATE jihad_core gtest_main)
target_include_directories(test_fading_memory_filter PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_fading_memory_filter)

# Zarchan Ch.7 Listing 7.4 three-state target-maneuver estimator (J-R7.CH7.5):
# the known-missile-accel coupling isolates the target maneuver from the
# relative accel. Frozen baseline + adversarial + determinism (Rule #29).
# @req SR-GUI-TGT-MANEUVER-001 SR-GUI-TGT-MANEUVER-002 SR-GUI-TGT-MANEUVER-003 SR-GUI-TGT-MANEUVER-004
add_executable(test_target_maneuver_estimator test_target_maneuver_estimator.cpp)
target_link_libraries(test_target_maneuver_estimator PRIVATE jihad_core gtest_main)
target_include_directories(test_target_maneuver_estimator PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_target_maneuver_estimator)

# Zarchan Ch.2 engagement anchor (Rule #19): drives the flight PN law
# through the textbook 2-D point-mass engagement (Listing 2.1) to CPA and
# checks miss / monotonic accel profile / closed-form solutions. Closes the
# orphan `pn_engagement_2d` baseline + the missing CPA/miss-distance methodology.
# @req SR-DSN-ENGAGEMENT-2D-001 SR-DSN-ENGAGEMENT-2D-002
add_executable(test_engagement_2d test_engagement_2d.cpp)
target_link_libraries(test_engagement_2d PRIVATE jihad_core gtest_main)
target_include_directories(test_engagement_2d PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_engagement_2d)

# J-R7.CH2.SATURATION-PREVIEW — Zarchan Ch.2 PN acceleration-saturation
# pre-run advisory. Reuses pn_heading_error_accel + pn_maneuver_accel from
# engagement_2d.hpp (Rule #23) and surfaces the predicted peak vs the
# airframe acceleration cap so the operator catches saturation before the
# 6-DOF run. Design-only; never flies (Rule #6).
# @req SR-DSN-PN-SATURATION-001 SR-DSN-PN-SATURATION-002
add_executable(test_pn_saturation test_pn_saturation.cpp)
target_link_libraries(test_pn_saturation PRIVATE jihad_core gtest_main)
target_include_directories(test_pn_saturation PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_pn_saturation)

# Rule #19 industry-benchmark anchors for the 7 previously-unanchored guidance
# laws (OPN / pure-pursuit / impact-angle / CLOS / bang-bang / sliding-mode /
# IGC). Each drives the flight law's compute() at a frozen geometry and asserts
# it reproduces the published closed-form computed independently in the test.
# Closes baseline-missing-gnc-{optimal-pn,pure-pursuit,impact-angle,clos,
# bang-bang,sliding-mode,igc}-guidance. @req SR-GUI-OPN-001 SR-GUI-PP-001
# SR-GUI-IAC-001 SR-GUI-CLOS-001 SR-GUI-BB-001 SR-GUI-SMG-001 SR-GUI-IGC-001
add_executable(test_guidance_baselines test_guidance_baselines.cpp)
target_link_libraries(test_guidance_baselines PRIVATE jihad_core gtest_main)
target_include_directories(test_guidance_baselines PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_guidance_baselines)

add_executable(test_gnc_control test_gnc_control.cpp)
target_link_libraries(test_gnc_control PRIVATE jihad_core gtest_main)
target_include_directories(test_gnc_control PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_gnc_control)

add_executable(test_gnc_allocation test_gnc_allocation.cpp)
target_link_libraries(test_gnc_allocation PRIVATE jihad_core gtest_main)
target_include_directories(test_gnc_allocation PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_gnc_allocation)

add_executable(test_simulator test_simulator.cpp)
target_link_libraries(test_simulator PRIVATE jihad_core gtest_main)
target_include_directories(test_simulator PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_simulator)

# J-R7.36.5 — Richardson / dt-halving convergence audit for the production
# `Simulator::step` 6-DOF hot path (Zarchan Ch.1 Gap #2 closure). Pairs
# with `test_simulator.cpp` (functional + single-dt) and
# `test_rk4_convergence.cpp` (analytical RK4 order) — this file proves
# the full production stack (atmosphere + propulsion + actuator + aero +
# mass + EOM with RK4 + ZOH coupling) converges monotonically under
# halving and stays within 0.5% of a 10× refined reference at the
# wizard default dt = 0.01 s.
add_executable(test_simulator_convergence test_simulator_convergence.cpp)
target_link_libraries(test_simulator_convergence PRIVATE jihad_core gtest_main)
target_include_directories(test_simulator_convergence PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_simulator_convergence)

# R4.0 — operator-in-the-loop command channel
add_executable(test_simulator_command_channel test_simulator_command_channel.cpp)
target_link_libraries(test_simulator_command_channel PRIVATE jihad_core gtest_main)
target_include_directories(test_simulator_command_channel PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_simulator_command_channel)

# Track B (J-TB.2) — ClosedLoopRunner C++ unit tests
add_executable(test_closed_loop_runner test_closed_loop_runner.cpp)
target_link_libraries(test_closed_loop_runner PRIVATE jihad_core gtest_main)
target_include_directories(test_closed_loop_runner PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_closed_loop_runner)

# J-R7.RCS-ALLOC-FIX (2026-06-02) — Rule #26 (F22) regression lock for the
# RCS pulse-buffer hot-path allocation. Installs a TU-local `operator new`
# override that counts heap touches under an armed thread-local flag; runs
# 1000 RCS-active ticks and asserts the counter stays at exactly 0.
# Standalone binary on purpose: the global operator-new replacement MUST
# NOT leak into other test executables (the override is link-time scoped
# to this binary only).
add_executable(test_closed_loop_runner_rcs_no_alloc
    test_closed_loop_runner_rcs_no_alloc.cpp)
target_link_libraries(test_closed_loop_runner_rcs_no_alloc PRIVATE jihad_core gtest_main)
target_include_directories(test_closed_loop_runner_rcs_no_alloc PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_closed_loop_runner_rcs_no_alloc)

# J-R7.36.7 — Multi-rate scheduling wiring (Zarchan Ch.1 Gap #5 closure).
# Proves: (1) legacy single-rate mode bit-exact compat, (2) canonical
# 100/200/1000/1000 Hz cadences match strides, (3) ZOH semantics for
# skipped stages, (4) determinism Rule #20, (5) adversarial rate rejection
# Rule #12, (6) cold-start (tick 0) fires every stage, (7) reset counters,
# (8) alternate-dt strides.
add_executable(test_closed_loop_multirate test_closed_loop_multirate.cpp)
target_link_libraries(test_closed_loop_multirate PRIVATE jihad_core gtest_main)
target_include_directories(test_closed_loop_multirate PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_closed_loop_multirate)

# MAJOR-2 (Zarchan Ch.2/Ch.3) — ClosedLoopRunner CPA / miss-distance tracker
add_executable(test_closed_loop_cpa_miss test_closed_loop_cpa_miss.cpp)
target_link_libraries(test_closed_loop_cpa_miss PRIVATE jihad_core gtest_main)
target_include_directories(test_closed_loop_cpa_miss PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_closed_loop_cpa_miss)

# MAJOR-C (Zarchan Ch.3) — sub-step CPA bracket: cubic-Hermite closest-approach
# between two fixed-dt samples (recovers terminal accuracy the coarse per-tick
# min cannot, without sub-stepping the integrator).
add_executable(test_cpa_bracket test_cpa_bracket.cpp)
target_link_libraries(test_cpa_bracket PRIVATE jihad_core gtest_main)
target_include_directories(test_cpa_bracket PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_cpa_bracket)

# MAJOR-A (Zarchan Ch.3 Fig 3.1) — seeker LOS-rate measurement model: noisy
# LOS angle → finite difference → noise filter → measured rate. Standalone
# determinism / adversarial / noise-vs-geometry coverage.
add_executable(test_seeker_los_model test_seeker_los_model.cpp)
target_link_libraries(test_seeker_los_model PRIVATE jihad_core gtest_main)
target_include_directories(test_seeker_los_model PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_seeker_los_model)

# J-R7.CH7.3 — Zarchan Ch.7 SYSTEM-level homing-loop noise/bandwidth coverage.
# Reproduces the Listing 7.1 mixed continuous-discrete 2-D point-mass loop
# (plant @H, seeker+PN @Ts with ZOH) driving the REAL SeekerLosModel +
# FadingMemoryFilter2, so the noise→miss-dispersion (Fig 7.4) + sample/filter
# bandwidth→miss (Figs 7.18/7.21) effects ARE exercised in CI, deterministically.
# Closes audit finding #3 ("Ch.7 noise/bandwidth effects not tested by default").
# @req SR-SIM-SEEKER-LOS-001 SR-GUI-LOS-FILTER-006
add_executable(test_seeker_los_homing_loop test_seeker_los_homing_loop.cpp)
target_link_libraries(test_seeker_los_homing_loop PRIVATE jihad_core gtest_main)
target_include_directories(test_seeker_los_homing_loop PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_seeker_los_homing_loop)

# MAJOR-A — seeker chain wired through the homing loop: proportional navigation
# consumes the measured LOS rate; runner wiring + determinism + parity (off ⇒
# ideal geometric path unchanged).
add_executable(test_closed_loop_seeker_chain test_closed_loop_seeker_chain.cpp)
target_link_libraries(test_closed_loop_seeker_chain PRIVATE jihad_core gtest_main)
target_include_directories(test_closed_loop_seeker_chain PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_closed_loop_seeker_chain)

# MAJOR-B (Zarchan Ch.3 Fig 3.1) — guided 6-DOF intercept on the steerable
# factory: fin-control aero closes the homing loop (the missile actually steers).
add_executable(test_closed_loop_guided_intercept test_closed_loop_guided_intercept.cpp)
target_link_libraries(test_closed_loop_guided_intercept PRIVATE jihad_core gtest_main)
target_include_directories(test_closed_loop_guided_intercept PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_closed_loop_guided_intercept)

# Rule #19 (J-R7.RULE41.2) — PitchProgramGuidance gravity-turn baseline (Zarchan
# Ch.12) + Rule #12 adversarial fixture. Reads the frozen CSV via
# JIHAD_BASELINE_DIR; locks the gravity-turn ODE + the velocity-aligned command.
add_executable(test_pitch_program_baseline test_pitch_program_baseline.cpp)
target_link_libraries(test_pitch_program_baseline PRIVATE jihad_core gtest_main)
target_include_directories(test_pitch_program_baseline PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
target_compile_definitions(test_pitch_program_baseline PRIVATE
    JIHAD_BASELINE_DIR="${CMAKE_CURRENT_SOURCE_DIR}/baselines")
gtest_discover_tests(test_pitch_program_baseline)

# Fifth-order binomial PN homing-loop design analysis (the multi-lag miss
# theory a single-lag model cannot represent). design_only — Rule #19 anchored
# to the reference's published design curves + worked examples.
add_executable(test_binomial_homing_adjoint test_binomial_homing_adjoint.cpp)
target_link_libraries(test_binomial_homing_adjoint PRIVATE jihad_core gtest_main)
target_include_directories(test_binomial_homing_adjoint PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_binomial_homing_adjoint)

add_executable(test_binomial_homing_engagement test_binomial_homing_engagement.cpp)
target_link_libraries(test_binomial_homing_engagement PRIVATE jihad_core gtest_main)
target_include_directories(test_binomial_homing_engagement PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_binomial_homing_engagement)

# Sprint A.7 prep — host-side WCET envelope baseline.
# @req SR-RT-WCET-BASELINE-001
add_executable(test_closed_loop_wcet_baseline test_closed_loop_wcet_baseline.cpp)
target_link_libraries(test_closed_loop_wcet_baseline PRIVATE jihad_core gtest_main)
target_include_directories(test_closed_loop_wcet_baseline PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_closed_loop_wcet_baseline)

# J-R7.7.5.24 — Rule #16 wall_thickness wiring proof.
# @req SR-STR-WIRE-001
add_executable(test_simulator_structural_wire test_simulator_structural_wire.cpp)
target_link_libraries(test_simulator_structural_wire PRIVATE jihad_core gtest_main)
target_include_directories(test_simulator_structural_wire PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_simulator_structural_wire)

# Track B (J-TB.4) — RateScheduler multi-rate stride tests
add_executable(test_rate_scheduler test_rate_scheduler.cpp)
target_link_libraries(test_rate_scheduler PRIVATE jihad_core gtest_main)
target_include_directories(test_rate_scheduler PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_rate_scheduler)

# Design-time analytical estimators (Phase 5.9, Wave 0)
add_executable(test_design_static_margin test_design_static_margin.cpp)
target_link_libraries(test_design_static_margin PRIVATE jihad_core gtest_main)
target_include_directories(test_design_static_margin PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_design_static_margin)

# F-6 closure (J-F6.STATIC-MARGIN-BARROWMAN-PARITY, 2026-06-05) — Qabthah1
# Barrowman baseline anchor (Rule #19 + #43). One of FOUR axes that all
# consume the same frozen `qabthah1.spec.json` + `qabthah1.expected.json`
# pair so any drift between C++ host / pybind / WASM / UI composer
# surfaces with per-field ULP diff. The JIHAD_BASELINE_DIR define pins
# the baseline directory at compile time so the test works from any
# CMake working dir.
add_executable(test_baseline_qabthah1_static_margin
    baselines/static_margin_barrowman/test_baseline_qabthah1_static_margin.cpp)
target_link_libraries(test_baseline_qabthah1_static_margin
    PRIVATE jihad_core gtest_main nlohmann_json::nlohmann_json)
target_include_directories(test_baseline_qabthah1_static_margin
    PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
target_compile_definitions(test_baseline_qabthah1_static_margin
    PRIVATE
        "JIHAD_BASELINE_DIR=\"${CMAKE_CURRENT_SOURCE_DIR}/baselines/static_margin_barrowman\""
)
gtest_discover_tests(test_baseline_qabthah1_static_margin)

# Wing lift (lifting-surface estimator) — WING_LIFTING_SURFACE_MODELING_PLAN.md
add_executable(test_wing_lift test_wing_lift.cpp)
target_link_libraries(test_wing_lift PRIVATE jihad_core gtest_main)
target_include_directories(test_wing_lift PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_wing_lift)

# Trim L/D (J-F-G.1 founding, 2026-06-05) — closes Rule #37 partial
# violation on the wizard's Range badge by deriving L/D from the
# DesignSpec geometry instead of the family-constant lookup table.
add_executable(test_design_trim_ld test_design_trim_ld.cpp)
target_link_libraries(test_design_trim_ld PRIVATE jihad_core gtest_main)
target_include_directories(test_design_trim_ld PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_design_trim_ld)

# Sprint 2 — Control authority (GAPS §3 + §7)
add_executable(test_design_control_authority test_design_control_authority.cpp)
target_link_libraries(test_design_control_authority PRIVATE jihad_core gtest_main)
target_include_directories(test_design_control_authority PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_design_control_authority)

# Sprint 3 — Actuator sizing chain (GAPS §4)
add_executable(test_design_actuator_sizing test_design_actuator_sizing.cpp)
target_link_libraries(test_design_actuator_sizing PRIVATE jihad_core gtest_main)
target_include_directories(test_design_actuator_sizing PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_design_actuator_sizing)

# Sprint 4 — Max-Q envelope check (GAPS §6.2)
add_executable(test_design_q_envelope test_design_q_envelope.cpp)
target_link_libraries(test_design_q_envelope PRIVATE jihad_core gtest_main)
target_include_directories(test_design_q_envelope PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_design_q_envelope)

add_executable(test_design_tw_ratio test_design_tw_ratio.cpp)
target_link_libraries(test_design_tw_ratio PRIVATE jihad_core gtest_main)
target_include_directories(test_design_tw_ratio PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_design_tw_ratio)

add_executable(test_design_ballistic test_design_ballistic.cpp)
target_link_libraries(test_design_ballistic PRIVATE jihad_core gtest_main)
target_include_directories(test_design_ballistic PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_design_ballistic)

# Rule #34 (J-R7.36.4 partial): dt-halving convergence fixture for the
# RK4-refactored ballistic estimator. Pairs with test_design_ballistic.cpp
# (functional/behaviour) — this file checks numerical convergence order.
add_executable(test_design_ballistic_convergence test_design_ballistic_convergence.cpp)
target_link_libraries(test_design_ballistic_convergence PRIVATE jihad_core gtest_main)
target_include_directories(test_design_ballistic_convergence PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_design_ballistic_convergence)

# Rule #34 (J-R7.36.4 follow-up): truth-source parity for the ballistic
# estimator against the full 6-DOF Simulator. Closes the declared
# `parity_test: null` gap — the convergence fixture proves self-consistency
# (dt→0), this file proves the fixed point matches the truth_source.
add_executable(test_design_ballistic_parity test_design_ballistic_parity.cpp)
target_link_libraries(test_design_ballistic_parity PRIVATE jihad_core gtest_main)
target_include_directories(test_design_ballistic_parity PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_design_ballistic_parity)

add_executable(test_design_valid_range test_design_valid_range.cpp)
target_link_libraries(test_design_valid_range PRIVATE jihad_core gtest_main)
target_include_directories(test_design_valid_range PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_design_valid_range)

add_executable(test_design_coupling test_design_coupling.cpp)
target_link_libraries(test_design_coupling PRIVATE jihad_core gtest_main)
target_include_directories(test_design_coupling PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_design_coupling)

# ---------------------------------------------------------------------------
# R3.6 — Domain Models (thermal + structural)
# @req SR-ENV-001 @req SR-ENV-002 @req SR-ENV-003 (thermal)
# @req SR-PER-002 (structural envelope)
# ---------------------------------------------------------------------------
add_executable(test_thermal_model test_thermal_model.cpp)
target_link_libraries(test_thermal_model PRIVATE jihad_core gtest_main)
target_include_directories(test_thermal_model PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_thermal_model)

# Rule #34 + Zarchan Ch.1 §"Numerical Integration" (J-R7.CH1.A.1):
# dt-halving convergence fixture for the Forward-Euler `ThermalModel::step()`.
# Pairs with test_thermal_model.cpp (functional / behaviour) — this file
# checks numerical convergence + Rule #12 adversarial dt inputs.
add_executable(test_thermal_model_convergence test_thermal_model_convergence.cpp)
target_link_libraries(test_thermal_model_convergence PRIVATE jihad_core gtest_main)
target_include_directories(test_thermal_model_convergence PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_thermal_model_convergence)

add_executable(test_structural_model test_structural_model.cpp)
target_link_libraries(test_structural_model PRIVATE jihad_core gtest_main)
target_include_directories(test_structural_model PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_structural_model)

# ---------------------------------------------------------------------------
# R3.6.3 — Seeker dynamics
# @req SR-SEE-001 @req SR-SEE-002 @req SR-SEE-003 @req SR-SEE-004
# ---------------------------------------------------------------------------
add_executable(test_seeker_model test_seeker_model.cpp)
target_link_libraries(test_seeker_model PRIVATE jihad_core gtest_main)
target_include_directories(test_seeker_model PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_seeker_model)

# ---------------------------------------------------------------------------
# R3.6.5 — Cold-gas RCS model
# @req SR-RCS-001 @req SR-RCS-002 @req SR-RCS-003 @req SR-RCS-004
# ---------------------------------------------------------------------------
add_executable(test_cold_gas_rcs test_cold_gas_rcs.cpp)
target_link_libraries(test_cold_gas_rcs PRIVATE jihad_core gtest_main)
target_include_directories(test_cold_gas_rcs PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_cold_gas_rcs)

# ---------------------------------------------------------------------------
# R3.7.1 — Liquid bipropellant engine
# @req SR-LE-001 @req SR-LE-002 @req SR-LE-003 @req SR-LE-004 @req SR-LE-005 @req SR-LE-006
# ---------------------------------------------------------------------------
add_executable(test_liquid_engine test_liquid_engine.cpp)
target_link_libraries(test_liquid_engine PRIVATE jihad_core gtest_main)
target_include_directories(test_liquid_engine PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_liquid_engine)

# ---------------------------------------------------------------------------
# J-PROP.A.3 — Air-breathing deck engine (turbofan / turbojet, IPropulsionSource)
# @req SR-PROP-AIRBREATH-DECK-001 SR-PROP-AIRBREATH-DECK-002 SR-PROP-AIRBREATH-DECK-003
# ---------------------------------------------------------------------------
add_executable(test_air_breathing_deck test_air_breathing_deck.cpp)
target_link_libraries(test_air_breathing_deck PRIVATE jihad_core gtest_main)
target_include_directories(test_air_breathing_deck PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_air_breathing_deck)

# J-PROP.A.4 — ramjet/scramjet IPropulsionSource adapters (live physics engines)
add_executable(test_air_breathing_reference test_air_breathing_reference.cpp)
target_link_libraries(test_air_breathing_reference PRIVATE jihad_core gtest_main)
target_include_directories(test_air_breathing_reference PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_air_breathing_reference)

# J-ATH.2.1 — speed-hold autothrottle (cruise Mach-hold PI law)
add_executable(test_autothrottle test_autothrottle.cpp)
target_link_libraries(test_autothrottle PRIVATE jihad_core gtest_main)
target_include_directories(test_autothrottle PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_autothrottle)

# altitude-hold PD+trim (vertical-plane twin of autothrottle)
add_executable(test_altitude_hold test_altitude_hold.cpp)
target_link_libraries(test_altitude_hold PRIVATE jihad_core gtest_main)
target_include_directories(test_altitude_hold PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_altitude_hold)

# ---------------------------------------------------------------------------
# R3.7.2 — Hybrid rocket engine
# @req SR-HE-001 @req SR-HE-002 @req SR-HE-003 @req SR-HE-004 @req SR-HE-005
# ---------------------------------------------------------------------------
add_executable(test_hybrid_engine test_hybrid_engine.cpp)
target_link_libraries(test_hybrid_engine PRIVATE jihad_core gtest_main)
target_include_directories(test_hybrid_engine PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_hybrid_engine)

# ---------------------------------------------------------------------------
# R3.8.3 — Spin Stabilization
# @req SR-SPN-001 @req SR-SPN-002 @req SR-SPN-003 @req SR-SPN-004 @req SR-SPN-005
# ---------------------------------------------------------------------------
add_executable(test_spin_stabilization test_spin_stabilization.cpp)
target_link_libraries(test_spin_stabilization PRIVATE jihad_core gtest_main)
target_include_directories(test_spin_stabilization PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_spin_stabilization)

# ---------------------------------------------------------------------------
# R3.8.1 — Hypersonic aero corrections (modified-Newtonian + Van Driest II)
# @req SR-AER-HMA-001 @req SR-AER-HMA-002 @req SR-AER-HMA-003 @req SR-AER-HMA-004
# ---------------------------------------------------------------------------
add_executable(test_high_mach_aero test_high_mach_aero.cpp)
target_link_libraries(test_high_mach_aero PRIVATE jihad_core gtest_main)
target_include_directories(test_high_mach_aero PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_high_mach_aero)

# ---------------------------------------------------------------------------
# R3.8.2 — TPS ablation model
# @req SR-AER-ABL-001 @req SR-AER-ABL-002 @req SR-AER-ABL-003 @req SR-AER-ABL-004
# ---------------------------------------------------------------------------
add_executable(test_ablation_model test_ablation_model.cpp)
target_link_libraries(test_ablation_model PRIVATE jihad_core gtest_main)
target_include_directories(test_ablation_model PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_ablation_model)

# ---------------------------------------------------------------------------
# R3.8.4 — AirLaunchInitialCondition (drop from carrier aircraft)
# R3.8.5 — ShipLaunchInitialCondition (vessel motion + canister eject)
# @req SR-AER-AIR-LAUNCH-001 @req SR-AER-SHIP-LAUNCH-001
# ---------------------------------------------------------------------------
add_executable(test_launch_initial_conditions test_launch_initial_conditions.cpp)
target_link_libraries(test_launch_initial_conditions PRIVATE jihad_core gtest_main)
target_include_directories(test_launch_initial_conditions PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_launch_initial_conditions)

# ---------------------------------------------------------------------------
# Phase 7 — Real-Time Infrastructure tests
# @req SR-TIM-001 @req SR-TIM-002 @req SR-TIM-003 @req SR-TIM-004
# @req SR-AVL-003 @req SR-RES-003
# ---------------------------------------------------------------------------
add_executable(test_rt_clock_seqlock test_rt_clock_seqlock.cpp)
if(JIHAD_SANITIZER_PROFILE STREQUAL "tsan")
    target_sources(test_rt_clock_seqlock PRIVATE
        ${CMAKE_CURRENT_SOURCE_DIR}/../src/rt/posix_clock.cpp)
    target_link_libraries(test_rt_clock_seqlock PRIVATE gtest_main Threads::Threads)
    set_property(TARGET test_rt_clock_seqlock PROPERTY CROSSCOMPILING_EMULATOR
        "${_JIHAD_TSAN_TEST_EXECUTOR}")
else()
    target_link_libraries(test_rt_clock_seqlock PRIVATE jihad_core gtest_main)
endif()
target_include_directories(test_rt_clock_seqlock PRIVATE
    ${CMAKE_CURRENT_SOURCE_DIR}
    ${PROJECT_SOURCE_DIR}/include)
gtest_discover_tests(test_rt_clock_seqlock)

add_executable(test_rt_scheduler test_rt_scheduler.cpp)
target_link_libraries(test_rt_scheduler PRIVATE jihad_core gtest_main)
target_include_directories(test_rt_scheduler PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_rt_scheduler PROPERTIES TIMEOUT 30)

add_executable(test_rt_wcet_heap test_rt_wcet_heap.cpp)
target_link_libraries(test_rt_wcet_heap PRIVATE jihad_core gtest_main)
target_include_directories(test_rt_wcet_heap PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_rt_wcet_heap)

add_executable(test_rt_watchdog_logger test_rt_watchdog_logger.cpp)
target_link_libraries(test_rt_watchdog_logger PRIVATE jihad_core gtest_main)
target_include_directories(test_rt_watchdog_logger PRIVATE
    ${CMAKE_CURRENT_SOURCE_DIR}
    ${CMAKE_CURRENT_SOURCE_DIR}/../../embedded
)
gtest_discover_tests(test_rt_watchdog_logger)

# ---------------------------------------------------------------------------
# Phase 8 — Sensor Calibration + EKF Nav tests
# @req SR-TIM-003 @req SR-PER-005 @req SR-FDI-002
# ---------------------------------------------------------------------------
add_executable(test_nav_wmm test_nav_wmm.cpp)
target_link_libraries(test_nav_wmm PRIVATE jihad_core gtest_main)
target_include_directories(test_nav_wmm PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_nav_wmm)

add_executable(test_nav_lever_arm test_nav_lever_arm.cpp)
target_link_libraries(test_nav_lever_arm PRIVATE jihad_core gtest_main)
target_include_directories(test_nav_lever_arm PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_nav_lever_arm)

add_executable(test_nav_air_data test_nav_air_data.cpp)
target_link_libraries(test_nav_air_data PRIVATE jihad_core gtest_main)
target_include_directories(test_nav_air_data PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_nav_air_data)

add_executable(test_nav_alignment test_nav_alignment.cpp)
target_link_libraries(test_nav_alignment PRIVATE jihad_core gtest_main)
target_include_directories(test_nav_alignment PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_nav_alignment)

add_executable(test_calibration test_calibration.cpp)
target_link_libraries(test_calibration PRIVATE jihad_core gtest_main)
target_include_directories(test_calibration PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_calibration)

add_executable(test_calibrated_imu test_calibrated_imu.cpp)
target_link_libraries(test_calibrated_imu PRIVATE jihad_core gtest_main)
target_include_directories(test_calibrated_imu PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_calibrated_imu)

add_executable(test_assert test_assert.cpp)
target_link_libraries(test_assert PRIVATE jihad_core gtest_main)
target_include_directories(test_assert PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_assert)

add_executable(test_ekf15 test_ekf15.cpp)
target_link_libraries(test_ekf15 PRIVATE jihad_core gtest_main)
target_include_directories(test_ekf15 PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_ekf15)

add_executable(test_ekf22 test_ekf22.cpp)
target_link_libraries(test_ekf22 PRIVATE jihad_core gtest_main)
target_include_directories(test_ekf22 PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_ekf22)

# J-R7.6.1 — Rule #12 adversarial fixture for EKF15 / EKF22 / UKF15 / CKF15.
# @req SR-NAV-ROBUST-001..005
add_executable(test_nav_adversarial test_nav_adversarial.cpp)
target_link_libraries(test_nav_adversarial PRIVATE jihad_core gtest_main)
target_include_directories(test_nav_adversarial PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_nav_adversarial)

# J-R7.6.3 — Rule #12 adversarial fixture for GNC hot-path algorithms.
# @req SR-GNC-ROBUST-001
add_executable(test_gnc_adversarial test_gnc_adversarial.cpp)
target_link_libraries(test_gnc_adversarial PRIVATE jihad_core gtest_main)
target_include_directories(test_gnc_adversarial PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_gnc_adversarial)

# J-ATM-UNIFY.1 — AirDataState value type + NavState::air_data member.
add_executable(test_gnc_types_air_data test_gnc_types_air_data.cpp)
target_link_libraries(test_gnc_types_air_data PRIVATE jihad_core gtest_main)
target_include_directories(test_gnc_types_air_data PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_gnc_types_air_data)

# J-ATM-UNIFY.2 — Simulator air-data accessors + runner opt-in fill flag.
add_executable(test_runner_air_data_fill test_runner_air_data_fill.cpp)
target_link_libraries(test_runner_air_data_fill PRIVATE jihad_core gtest_main)
target_include_directories(test_runner_air_data_fill PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_runner_air_data_fill)

# J-ATM-UNIFY.3 — derive_scheduler_air_data reads NavState.air_data (fast path)
# + retained ISA/exp fallback.
add_executable(test_scheduler_air_data test_scheduler_air_data.cpp)
target_link_libraries(test_scheduler_air_data PRIVATE jihad_core gtest_main)
target_include_directories(test_scheduler_air_data PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_scheduler_air_data)

# ---------------------------------------------------------------------------
# Phase 12 — MHE + IMM + EstimatorChain
# @req SR-NAV-004 @req SR-NAV-005 @req SR-NAV-006
# ---------------------------------------------------------------------------
add_executable(test_nav_mhe test_nav_mhe.cpp)
target_link_libraries(test_nav_mhe PRIVATE jihad_core gtest_main)
target_include_directories(test_nav_mhe PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_nav_mhe)

add_executable(test_nav_imm test_nav_imm.cpp)
target_link_libraries(test_nav_imm PRIVATE jihad_core gtest_main)
target_include_directories(test_nav_imm PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_nav_imm)

# ---------------------------------------------------------------------------
# Phase 10 — Mission Contract / Template Validator
# @req SR-MIS-011 @req SR-DES-001
# ---------------------------------------------------------------------------
add_executable(test_template_validator test_template_validator.cpp)
target_link_libraries(test_template_validator PRIVATE jihad_core gtest_main)
target_include_directories(test_template_validator PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_template_validator)

# ---------------------------------------------------------------------------
# Phase 11 — Unified Flight Log (101-col + saturation telemetry)
# @req SR-LOG-001 @req SR-CTRL-007
# ---------------------------------------------------------------------------
add_executable(test_flight_log_writer test_flight_log_writer.cpp)
target_link_libraries(test_flight_log_writer PRIVATE jihad_core gtest_main)
target_include_directories(test_flight_log_writer PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_flight_log_writer)

# ---------------------------------------------------------------------------
# Phase 3.5 — Mission Engagement Layer
# @req SR-MIS-001 @req SR-MIS-002 @req SR-MIS-006 @req SR-MIS-008
# ---------------------------------------------------------------------------
add_executable(test_mission_lambert test_mission_lambert.cpp)
target_link_libraries(test_mission_lambert PRIVATE jihad_core gtest_main)
target_include_directories(test_mission_lambert PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_mission_lambert)

add_executable(test_mission_targeting test_mission_targeting.cpp)
target_link_libraries(test_mission_targeting PRIVATE jihad_core gtest_main)
target_include_directories(test_mission_targeting PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_mission_targeting)

add_executable(test_mission_solvers test_mission_solvers.cpp)
target_link_libraries(test_mission_solvers PRIVATE jihad_core gtest_main)
target_include_directories(test_mission_solvers PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_mission_solvers)

add_executable(test_mission_phase353 test_mission_phase353.cpp)
target_link_libraries(test_mission_phase353 PRIVATE jihad_core gtest_main)
target_include_directories(test_mission_phase353 PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_mission_phase353)

add_executable(test_mission_phase354 test_mission_phase354.cpp)
target_link_libraries(test_mission_phase354 PRIVATE jihad_core gtest_main)
target_include_directories(test_mission_phase354 PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_mission_phase354)

# R3.13 — Fleet rocket loader (JSON sidecar → POD struct).
# @req SR-DSN-FLEET-LOADER-001 @req SR-DSN-FLEET-LOADER-002
add_executable(test_rocket_properties test_rocket_properties.cpp)
target_link_libraries(test_rocket_properties PRIVATE jihad_core gtest_main)
target_include_directories(test_rocket_properties PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
# Pass the repo root via env so the test resolves
# web/public/data/rocket_models/ regardless of where ctest is invoked from.
gtest_discover_tests(test_rocket_properties
    PROPERTIES ENVIRONMENT "JIHAD_PROJECT_ROOT=${CMAKE_CURRENT_SOURCE_DIR}/../..")

# R3.13 — Fleet thrust_curve.csv + shared CSV reader.
# @req SR-DSN-FLEET-CSV-001 @req SR-DSN-FLEET-CSV-002
# @req SR-DSN-FLEET-THRUST-001 @req SR-DSN-FLEET-THRUST-002
add_executable(test_thrust_curve test_thrust_curve.cpp)
target_link_libraries(test_thrust_curve PRIVATE jihad_core gtest_main)
target_include_directories(test_thrust_curve PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_thrust_curve
    PROPERTIES ENVIRONMENT "JIHAD_PROJECT_ROOT=${CMAKE_CURRENT_SOURCE_DIR}/../..")

# R3.13 — Fleet aero_coeffs.csv (Mach × alpha → Cd/Cn/Cm grid).
# @req SR-DSN-FLEET-AERO-001 @req SR-DSN-FLEET-AERO-002
add_executable(test_aero_coeffs test_aero_coeffs.cpp)
target_link_libraries(test_aero_coeffs PRIVATE jihad_core gtest_main)
target_include_directories(test_aero_coeffs PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_aero_coeffs
    PROPERTIES ENVIRONMENT "JIHAD_PROJECT_ROOT=${CMAKE_CURRENT_SOURCE_DIR}/../..")

# R3.13b — Fleet damping_coeffs.csv loader.
# @req SR-DSN-FLEET-DAMPING-001 @req SR-DSN-FLEET-DAMPING-002
add_executable(test_damping_coeffs test_damping_coeffs.cpp)
target_link_libraries(test_damping_coeffs PRIVATE jihad_core gtest_main)
target_include_directories(test_damping_coeffs PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_damping_coeffs
    PROPERTIES ENVIRONMENT "JIHAD_PROJECT_ROOT=${CMAKE_CURRENT_SOURCE_DIR}/../..")

# R3.13b — Fleet fin_deflection_coeffs.csv loader (2D + 3D auto-detect).
# @req SR-DSN-FLEET-FINDEF-001 @req SR-DSN-FLEET-FINDEF-002
add_executable(test_fin_deflection_coeffs test_fin_deflection_coeffs.cpp)
target_link_libraries(test_fin_deflection_coeffs PRIVATE jihad_core gtest_main)
target_include_directories(test_fin_deflection_coeffs PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_fin_deflection_coeffs
    PROPERTIES ENVIRONMENT "JIHAD_PROJECT_ROOT=${CMAKE_CURRENT_SOURCE_DIR}/../..")

# R3.13b — Fleet fin_deflection_drag.csv loader.
# @req SR-DSN-FLEET-FINDRAG-001 @req SR-DSN-FLEET-FINDRAG-002
add_executable(test_fin_deflection_drag test_fin_deflection_drag.cpp)
target_link_libraries(test_fin_deflection_drag PRIVATE jihad_core gtest_main)
target_include_directories(test_fin_deflection_drag PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_fin_deflection_drag
    PROPERTIES ENVIRONMENT "JIHAD_PROJECT_ROOT=${CMAKE_CURRENT_SOURCE_DIR}/../..")

# R3.13b — Fleet ca_3d_coeffs_motor_{on,off}.csv loader (3D Mach × alpha × Re).
# @req SR-DSN-FLEET-CA3D-001 @req SR-DSN-FLEET-CA3D-002
add_executable(test_ca_3d_coeffs test_ca_3d_coeffs.cpp)
target_link_libraries(test_ca_3d_coeffs PRIVATE jihad_core gtest_main)
target_include_directories(test_ca_3d_coeffs PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_ca_3d_coeffs
    PROPERTIES ENVIRONMENT "JIHAD_PROJECT_ROOT=${CMAKE_CURRENT_SOURCE_DIR}/../..")

# R3.13b — Fleet roll_aero_coeffs.csv loader (3D Mach × alpha × def_roll).
# @req SR-DSN-FLEET-ROLLAERO-001 @req SR-DSN-FLEET-ROLLAERO-002
add_executable(test_roll_aero_coeffs test_roll_aero_coeffs.cpp)
target_link_libraries(test_roll_aero_coeffs PRIVATE jihad_core gtest_main)
target_include_directories(test_roll_aero_coeffs PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_roll_aero_coeffs
    PROPERTIES ENVIRONMENT "JIHAD_PROJECT_ROOT=${CMAKE_CURRENT_SOURCE_DIR}/../..")

# Optional launcher-support CAA(Mach, Reynolds_per_m) aero table.
add_executable(test_launcher_support_caa test_launcher_support_caa.cpp)
target_link_libraries(test_launcher_support_caa PRIVATE jihad_core gtest_main)
target_include_directories(test_launcher_support_caa PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_launcher_support_caa
    PROPERTIES ENVIRONMENT "JIHAD_PROJECT_ROOT=${CMAKE_CURRENT_SOURCE_DIR}/../..")

# F-AERO-3 (J-R-AERO-3, 2026-06-02) — Coverage guard for the 9 rockets that
# previously silently fell back to AerodynamicsConfig defaults. Asserts
# every synthetic CSV (damping/roll/fin) loads cleanly + carries the
# F-AERO-3 provenance triple in the header (SPDX + CATEGORY + marker).
# @req SR-DSN-FLEET-DAMPING-001 @req SR-DSN-FLEET-ROLLAERO-001
# @req SR-DSN-FLEET-FINDEF-001 @req SR-DSN-FLEET-FINDEF-002
add_executable(test_aero_csv_coverage test_aero_csv_coverage.cpp)
target_link_libraries(test_aero_csv_coverage PRIVATE jihad_core gtest_main)
target_include_directories(test_aero_csv_coverage PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_aero_csv_coverage
    PROPERTIES ENVIRONMENT "JIHAD_PROJECT_ROOT=${CMAKE_CURRENT_SOURCE_DIR}/../..")

# R3.13 — Fleet simulator factory (rocket_dir → Simulator end-to-end).
# @req SR-DSN-FLEET-FACTORY-001 @req SR-DSN-FLEET-FACTORY-002
add_executable(test_rocket_simulator_factory test_rocket_simulator_factory.cpp)
target_link_libraries(test_rocket_simulator_factory PRIVATE jihad_core gtest_main)
target_include_directories(test_rocket_simulator_factory PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_rocket_simulator_factory
    PROPERTIES ENVIRONMENT "JIHAD_PROJECT_ROOT=${CMAKE_CURRENT_SOURCE_DIR}/../..")

# ---------------------------------------------------------------------------
# J-R10.0.1 — InletDiffuser (supersonic inlet pressure recovery)
# @req SR-DSN-INLET-001 SR-DSN-INLET-002 SR-DSN-INLET-003
# ---------------------------------------------------------------------------
add_executable(test_inlet_diffuser test_inlet_diffuser.cpp)
target_link_libraries(test_inlet_diffuser PRIVATE jihad_core gtest_main)
target_include_directories(test_inlet_diffuser PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_inlet_diffuser)

# ---------------------------------------------------------------------------
# J-R10.0.4 — AirCaptureCalculator (m_dot_air = ρ·V·A·η)
# @req SR-DSN-AIRCAP-001 SR-DSN-AIRCAP-002 SR-DSN-AIRCAP-003
# ---------------------------------------------------------------------------
add_executable(test_air_capture test_air_capture.cpp)
target_link_libraries(test_air_capture PRIVATE jihad_core gtest_main)
target_include_directories(test_air_capture PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_air_capture)

# ---------------------------------------------------------------------------
# J-R11.0.1 — CameraIntrinsics (pinhole + Brown-Conrady distortion)
# @req SR-DSN-CAMERA-001 SR-DSN-CAMERA-002 SR-DSN-CAMERA-003
# ---------------------------------------------------------------------------
add_executable(test_camera_intrinsics test_camera_intrinsics.cpp)
target_link_libraries(test_camera_intrinsics PRIVATE jihad_core gtest_main)
target_include_directories(test_camera_intrinsics PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_camera_intrinsics)

# ---------------------------------------------------------------------------
# J-R10.0.2 — Combustor (Rayleigh subsonic + Brayton-like supersonic)
# @req SR-DSN-COMBUST-001 SR-DSN-COMBUST-002 SR-DSN-COMBUST-003
# ---------------------------------------------------------------------------
add_executable(test_combustor test_combustor.cpp)
target_link_libraries(test_combustor PRIVATE jihad_core gtest_main)
target_include_directories(test_combustor PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_combustor)

# ---------------------------------------------------------------------------
# J-R10.0.3 — VariableNozzle (CD nozzle, fixed + variable throat)
# @req SR-DSN-NOZZLE-001 SR-DSN-NOZZLE-002 SR-DSN-NOZZLE-003
# ---------------------------------------------------------------------------
add_executable(test_variable_nozzle test_variable_nozzle.cpp)
target_link_libraries(test_variable_nozzle PRIVATE jihad_core gtest_main)
target_include_directories(test_variable_nozzle PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_variable_nozzle)

# ---------------------------------------------------------------------------
# J-R10.0.5 — OperatingEnvelopeChecker (Mach/alt/alpha/beta envelope)
# @req SR-DSN-ENVELOPE-001 SR-DSN-ENVELOPE-002 SR-DSN-ENVELOPE-003
# ---------------------------------------------------------------------------
add_executable(test_propulsion_envelope test_propulsion_envelope.cpp)
target_link_libraries(test_propulsion_envelope PRIVATE jihad_core gtest_main)
target_include_directories(test_propulsion_envelope PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_propulsion_envelope)

# ---------------------------------------------------------------------------
# J-R11.0.2 — PointSpreadFunction (Airy disk + Gaussian PSF + Strehl ratio)
# @req SR-DSN-PSF-001 SR-DSN-PSF-002 SR-DSN-PSF-003
# ---------------------------------------------------------------------------
add_executable(test_psf_model test_psf_model.cpp)
target_link_libraries(test_psf_model PRIVATE jihad_core gtest_main)
target_include_directories(test_psf_model PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_psf_model)

# ---------------------------------------------------------------------------
# J-R11.0.3 — PixelDetectorNoise (read/shot/dark/FPN noise model)
# @req SR-DSN-DETNOISE-001 SR-DSN-DETNOISE-002 SR-DSN-DETNOISE-003
# ---------------------------------------------------------------------------
add_executable(test_pixel_noise test_pixel_noise.cpp)
target_link_libraries(test_pixel_noise PRIVATE jihad_core gtest_main)
target_include_directories(test_pixel_noise PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_pixel_noise)

# ---------------------------------------------------------------------------
# J-R11.1.1 — IRSignature (Planck blackbody + band integration + plume)
# @req SR-DSN-IRSIG-001 SR-DSN-IRSIG-002 SR-DSN-IRSIG-003
# ---------------------------------------------------------------------------
add_executable(test_ir_signature test_ir_signature.cpp)
target_link_libraries(test_ir_signature PRIVATE jihad_core gtest_main)
target_include_directories(test_ir_signature PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_ir_signature)

# ---------------------------------------------------------------------------
# J-R11.1.2 — RadarCrossSection (aspect-angle table + polarization + stealth)
# @req SR-DSN-RCS-001 SR-DSN-RCS-002 SR-DSN-RCS-003
# ---------------------------------------------------------------------------
add_executable(test_rcs_model test_rcs_model.cpp)
target_link_libraries(test_rcs_model PRIVATE jihad_core gtest_main)
target_include_directories(test_rcs_model PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_rcs_model)

# ---------------------------------------------------------------------------
# J-R11.1.3 — VisualSignature (Lambertian + Phong specular + sun geometry)
# @req SR-DSN-VISIG-001 SR-DSN-VISIG-002 SR-DSN-VISIG-003
# ---------------------------------------------------------------------------
add_executable(test_visual_signature test_visual_signature.cpp)
target_link_libraries(test_visual_signature PRIVATE jihad_core gtest_main)
target_include_directories(test_visual_signature PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_visual_signature)

# ---------------------------------------------------------------------------
# J-R11.2.1 — AtmosphericTransmittance (MODTRAN-style band + weather + slant)
# @req SR-DSN-ATMOS-001 SR-DSN-ATMOS-002 SR-DSN-ATMOS-003
# ---------------------------------------------------------------------------
add_executable(test_atmospheric_transmittance test_atmospheric_transmittance.cpp)
target_link_libraries(test_atmospheric_transmittance PRIVATE jihad_core gtest_main)
target_include_directories(test_atmospheric_transmittance PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_atmospheric_transmittance)

# ---------------------------------------------------------------------------
# J-R11.2.2 — BackgroundClutter (scene-typed radiance + Schmieder texture)
# @req SR-DSN-CLUTTER-001 SR-DSN-CLUTTER-002 SR-DSN-CLUTTER-003
# ---------------------------------------------------------------------------
add_executable(test_background_clutter test_background_clutter.cpp)
target_link_libraries(test_background_clutter PRIVATE jihad_core gtest_main)
target_include_directories(test_background_clutter PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_background_clutter)

# ---------------------------------------------------------------------------
# J-R11.3.1 — GimbalDynamics (2-axis mass-spring-damper + slew/accel limits)
# @req SR-DSN-GIMBAL-001 SR-DSN-GIMBAL-002 SR-DSN-GIMBAL-003
# ---------------------------------------------------------------------------
add_executable(test_gimbal_dynamics test_gimbal_dynamics.cpp)
target_link_libraries(test_gimbal_dynamics PRIVATE jihad_core gtest_main)
target_include_directories(test_gimbal_dynamics PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_gimbal_dynamics)

# ---------------------------------------------------------------------------
# J-R7.CH1.C.EXPAND.1 — GimbalDynamics industry-baseline anchor (Wave 3
# of ZARCHAN_CH1_CLOSURE_PLAN.md, the 100% push).
#
# Promotes GimbalDynamics from self-referential dt-halving (the existing
# SemiImplicitEulerConvergesUnderStepHalving in test_gimbal_dynamics.cpp)
# to industry-anchored: same Jθ̈ + cθ̇ + kθ = τ ODE as the actuator, so
# the same Listing 1.1 (Zarchan Ch.1) + Ogata §5.4 closed-form CSV
# fixtures (Wave 2) apply. Re-uses JIHAD_BASELINE_DIR so the same
# baseline tree feeds both consumers.
#
# @req SR-DSN-GIMBAL-002
# ---------------------------------------------------------------------------
add_executable(test_gimbal_dynamics_z_anchor test_gimbal_dynamics_z_anchor.cpp)
target_link_libraries(test_gimbal_dynamics_z_anchor PRIVATE jihad_core gtest_main)
target_include_directories(test_gimbal_dynamics_z_anchor PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
target_compile_definitions(test_gimbal_dynamics_z_anchor PRIVATE
    JIHAD_BASELINE_DIR="${CMAKE_CURRENT_SOURCE_DIR}/baselines")
gtest_discover_tests(test_gimbal_dynamics_z_anchor)

# ---------------------------------------------------------------------------
# J-R11.3.2 — GimbalControlLoop (PI controller wrapping GimbalDynamics)
# @req SR-DSN-GIMBAL-CTRL-001
# ---------------------------------------------------------------------------
add_executable(test_gimbal_control test_gimbal_control.cpp)
target_link_libraries(test_gimbal_control PRIVATE jihad_core gtest_main)
target_include_directories(test_gimbal_control PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_gimbal_control)

# ---------------------------------------------------------------------------
# J-R11.3.3 — SeekerModel × GimbalControlLoop integration tests.
# Verifies (a) strap-down path is bit-exact with legacy R3.6.3 behaviour
# when is_gimballed=false, and (b) gimballed path uses the mechanical
# envelope instead of the optical FOV half-angle.
# @req SR-DSN-GIMBAL-INTEGRATION-001
# ---------------------------------------------------------------------------
add_executable(test_seeker_model_gimbal_integration test_seeker_model_gimbal_integration.cpp)
target_link_libraries(test_seeker_model_gimbal_integration PRIVATE jihad_core gtest_main)
target_include_directories(test_seeker_model_gimbal_integration PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_seeker_model_gimbal_integration)

# ---------------------------------------------------------------------------
# J-R11.4.1 — CentroidExtractor (Otsu + sub-pixel centroid)
# @req SR-DSN-CENTROID-001 SR-DSN-CENTROID-002 SR-DSN-CENTROID-003
# ---------------------------------------------------------------------------
add_executable(test_centroid_extractor test_centroid_extractor.cpp)
target_link_libraries(test_centroid_extractor PRIVATE jihad_core gtest_main)
target_include_directories(test_centroid_extractor PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_centroid_extractor)

# ---------------------------------------------------------------------------
# J-R11.5.1-NEW — SmokeObscurationModel (Beer-Lambert smoke screen)
# @req SR-DSN-SMOKE-001 SR-DSN-SMOKE-002 SR-DSN-SMOKE-003
# ---------------------------------------------------------------------------
add_executable(test_smoke_obscuration test_smoke_obscuration.cpp)
target_link_libraries(test_smoke_obscuration PRIVATE jihad_core gtest_main)
target_include_directories(test_smoke_obscuration PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_smoke_obscuration)

# J-R11.5.2-INTEGRATION — Seeker × Smoke end-to-end integration tests.
add_executable(test_seeker_smoke_integration test_seeker_smoke_integration.cpp)
target_link_libraries(test_seeker_smoke_integration PRIVATE jihad_core gtest_main)
target_include_directories(test_seeker_smoke_integration PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_seeker_smoke_integration)

# ---------------------------------------------------------------------------
# J-R11.6.3 — SceneMatcher (DSMAC normalised cross-correlation)
# @req SR-DSN-DSMAC-001 SR-DSN-DSMAC-002 SR-DSN-DSMAC-003
# ---------------------------------------------------------------------------
add_executable(test_scene_matcher test_scene_matcher.cpp)
target_link_libraries(test_scene_matcher PRIVATE jihad_core gtest_main)
target_include_directories(test_scene_matcher PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_scene_matcher)

# ---------------------------------------------------------------------------
# J-R11.6.4 — SeekerModel × DSMAC scene-matcher integration tests.
# @req SR-SEE-DSMAC-001  (DAL B)
# @req SR-DSN-DSMAC-001 SR-DSN-DSMAC-002 SR-DSN-DSMAC-003
# ---------------------------------------------------------------------------
add_executable(test_seeker_dsmac_integration test_seeker_dsmac_integration.cpp)
target_link_libraries(test_seeker_dsmac_integration PRIVATE jihad_core gtest_main)
target_include_directories(test_seeker_dsmac_integration PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_seeker_dsmac_integration)

# ---------------------------------------------------------------------------
# J-R10.1.1 — RamjetEngine (Meteor-class air-breathing engine)
# @req SR-DSN-RAMJET-001 SR-DSN-RAMJET-002 SR-DSN-RAMJET-003
# ---------------------------------------------------------------------------
add_executable(test_ramjet_engine test_ramjet_engine.cpp)
target_link_libraries(test_ramjet_engine PRIVATE jihad_core gtest_main)
target_include_directories(test_ramjet_engine PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_ramjet_engine)

# ---------------------------------------------------------------------------
# J-R10.2.1 — ScramjetEngine (X-43 class supersonic combustion)
# @req SR-DSN-SCRAMJET-001 SR-DSN-SCRAMJET-002 SR-DSN-SCRAMJET-003
# ---------------------------------------------------------------------------
add_executable(test_scramjet_engine test_scramjet_engine.cpp)
target_link_libraries(test_scramjet_engine PRIVATE jihad_core gtest_main)
target_include_directories(test_scramjet_engine PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_scramjet_engine)

# ---------------------------------------------------------------------------
# J-R11.7.2 — RpiCameraSeeker driver (visible-light, mock-frame-source)
# @req SR-DSN-RPI-CAMERA-001 SR-DSN-RPI-CAMERA-002 SR-DSN-RPI-CAMERA-003
# ---------------------------------------------------------------------------
add_executable(test_rpi_camera_seeker test_rpi_camera_seeker.cpp)
target_link_libraries(test_rpi_camera_seeker PRIVATE jihad_core gtest_main)
target_include_directories(test_rpi_camera_seeker PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_rpi_camera_seeker)

# ---------------------------------------------------------------------------
# J-R7.18 — Interface Contract Tests (Rule #30 — Liskov Discipline)
# JSF-AV §5 AV Rule 219 + 220 + 221 — every derived class is auto-tested
# against the base interface contract via TYPED_TEST_SUITE.
# Contracts live in core_cpp/include/jihad/gnc/contracts/ (+dynamics/contracts/).
# ---------------------------------------------------------------------------

# J-R7.18.1 — NavigationBackend (6 derived × ~10 contract tests = 60 cases)
# @req SR-TIM-003 SR-PER-005 SR-FDI-002
add_executable(test_navigation_backend_contract
               interfaces/test_navigation_backend_contract.cpp)
target_link_libraries(test_navigation_backend_contract PRIVATE jihad_core gtest_main)
target_include_directories(test_navigation_backend_contract PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_navigation_backend_contract)

# J-R7.18.2 — AutopilotBackend (9 derived × ~9 contract tests = 81 cases)
# @req SR-TIM-001 SR-PER-005 SR-CTL-LQR
add_executable(test_autopilot_backend_contract
               interfaces/test_autopilot_backend_contract.cpp)
target_link_libraries(test_autopilot_backend_contract PRIVATE jihad_core gtest_main)
target_include_directories(test_autopilot_backend_contract PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_autopilot_backend_contract)

# J-R7.18.3 — GuidanceLaw (13 derived × ~9 contract tests ≈ 117 cases)
# @req SR-PER-001 SR-PER-005
add_executable(test_guidance_law_contract
               interfaces/test_guidance_law_contract.cpp)
target_link_libraries(test_guidance_law_contract PRIVATE jihad_core gtest_main)
target_include_directories(test_guidance_law_contract PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_guidance_law_contract)

# J-M130-FIX2 — BoostAltHoldGuidance dedicated behavioural unit tests
add_executable(test_boost_alt_hold_guidance test_boost_alt_hold_guidance.cpp)
target_link_libraries(test_boost_alt_hold_guidance PRIVATE jihad_core gtest_main)
target_include_directories(test_boost_alt_hold_guidance PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_boost_alt_hold_guidance)

# J-CTRL-ALT-HOLD — guidance↔control shared-PID parity (Rule #30/#59/#15)
add_executable(test_alt_hold_control_parity test_alt_hold_control_parity.cpp)
target_link_libraries(test_alt_hold_control_parity PRIVATE jihad_core gtest_main)
target_include_directories(test_alt_hold_control_parity PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_alt_hold_control_parity)

# J-M130-FIX3 — PnBiasedGuidance dedicated behavioural unit tests
add_executable(test_pn_biased_guidance test_pn_biased_guidance.cpp)
target_link_libraries(test_pn_biased_guidance PRIVATE jihad_core gtest_main)
target_include_directories(test_pn_biased_guidance PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_pn_biased_guidance)

# J-R7.18.4 — ActuatorAllocator (6 derived × ~8 contract tests = 48 cases)
# @req SR-PER-005
add_executable(test_actuator_allocator_contract
               interfaces/test_actuator_allocator_contract.cpp)
target_link_libraries(test_actuator_allocator_contract PRIVATE jihad_core gtest_main)
target_include_directories(test_actuator_allocator_contract PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_actuator_allocator_contract)

# J-R7.18.5 — ActuatorModel (2 derived × ~9 contract tests = 18 cases)
# @req SR-PER-005 SR-TIM-001
add_executable(test_actuator_model_contract
               interfaces/test_actuator_model_contract.cpp)
target_link_libraries(test_actuator_model_contract PRIVATE jihad_core gtest_main)
target_include_directories(test_actuator_model_contract PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_actuator_model_contract)

# J-R7.18.7 — Wire-level integration sweep (Rule #30 + Rule #16)
# 35 parameterized runs: every derived class of every GNC interface
# drives a real ClosedLoopRunner for 50 ticks. Catches virtual-dispatch
# wiring bugs that isolated unit tests miss.
# @req SR-CTL-TB-001 SR-CTL-TB-003 SR-CTL-TB-004
add_executable(test_closed_loop_integration_sweep
               interfaces/test_closed_loop_integration_sweep.cpp)
target_link_libraries(test_closed_loop_integration_sweep PRIVATE jihad_core gtest_main)
target_include_directories(test_closed_loop_integration_sweep PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_closed_loop_integration_sweep)

# J-R7.CH1.A.2 — Zarchan Ch.1 dt-halving + energy-conservation + adversarial
# fixture for `core_cpp/src/sim/payload_trajectory.cpp`. Pairs with
# `test_payload_trajectory.cpp` (functional / behaviour) and provides the
# Rule #34 convergence proof named by
# `APPROXIMATION_REGISTRY.yaml::payload_trajectory_rk4::convergence_test`.
# The Rule #15 root-cause check (registry said Forward Euler; code is RK4)
# is documented in the test file header.
# @req SR-DSN-MULTISTAGE-MIRV-001
add_executable(test_payload_trajectory_convergence test_payload_trajectory_convergence.cpp)
target_link_libraries(test_payload_trajectory_convergence PRIVATE jihad_core gtest_main)
target_include_directories(test_payload_trajectory_convergence PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_payload_trajectory_convergence)

# J-R7.CH1.E.2 — Zarchan Ch.1 §Z Transforms + Ogata DT §3.5 ZOH-on-first-order
# sampled-data anchor. RETIRED J-AUDIT-GREEN (2026-07-04): the host algorithm
# `jihad::sim::RateScheduler` was retagged `design_only` (only consumer is the
# design_only `ClosedLoopRunner`); Rule #19 baseline anchors register
# flight-shipping algorithms only, so this test + its frozen CSV +
# BASELINE_REGISTRY entry were retired together. The scheduler's internal
# contract is still exercised by `test_rate_scheduler.cpp`.
# @req SR-CTL-TB-001 SR-CTL-TB-003 SR-DSN-RULE19-GATE-001

# J-R7.CH1.E.1 — Zarchan Ch.1 §Z-Transforms + Astrom-Murray Ch.11 closed-form
# Z-step anchor for the back-calculation PI integrator (`apply_back_calc`).
# Three tests: (1) unsaturated step matches the frozen ramp baseline at 1e-12,
# (2) saturated step recovers after the clamp clears (Rule #12 adversarial,
# compared against a parallel K_aw=0 path that demonstrably runs away),
# (3) NaN error is rejected at the caller-side gate (the recommended DAL ≥ B
# pattern for the stateless noexcept helper). Baseline CSV + meta.yaml live
# under core_cpp/tests/baselines/anti_windup/; BASELINE_REGISTRY entry
# `anti-windup-back-calc-unsaturated-step-response`. Closes Zarchan Ch.1
# audit GAP E.1 (sibling of J-R7.CH1.E.2 RateScheduler ZOH anchor).
# @req SR-CTL-AW-001
add_executable(test_anti_windup_z_anchor test_anti_windup_z_anchor.cpp)
target_link_libraries(test_anti_windup_z_anchor PRIVATE jihad_core gtest_main)
target_include_directories(test_anti_windup_z_anchor PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})
gtest_discover_tests(test_anti_windup_z_anchor)
