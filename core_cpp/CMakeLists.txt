cmake_minimum_required(VERSION 3.16)
project(jihad_core_cpp
    VERSION 0.1.0
    DESCRIPTION "JIHAD Tactical Rocket GNC Engine — C++ Core"
    LANGUAGES CXX
)

# ---------------------------------------------------------------------------
# Project policies
# ---------------------------------------------------------------------------
set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)

if(NOT CMAKE_BUILD_TYPE)
    set(CMAKE_BUILD_TYPE Release CACHE STRING "Build type" FORCE)
endif()

include("${CMAKE_CURRENT_SOURCE_DIR}/../cmake/InitializationDiscipline.cmake")
jihad_enable_initialization_discipline()
include("${CMAKE_CURRENT_SOURCE_DIR}/../cmake/TypeSafetyDiscipline.cmake")
jihad_enable_type_safety_discipline()

# Warnings
if(CMAKE_CXX_COMPILER_ID MATCHES "GNU|Clang")
    add_compile_options(-Wall -Wextra -Wpedantic -Wno-unused-parameter)
    # J-R7.43 — Rules #27/#39/#40 compiler-level enforcement (build-verified
    # clean 2026-06-01: full core_cpp tests-ON build, 602/602 targets + gtest,
    # zero diagnostics). Promote the highest-confidence, language-level UB
    # warnings to errors so the build itself is the gate (un-bypassable,
    # stronger than a grep gate). Kept narrow on purpose — noisier flags
    # (-Wconversion / -Wfloat-equal / -Wold-style-cast) need their own
    # cleanup campaign before promotion.
    #   -Wreturn-type          missing return in non-void  → UB (Rule #27)
    #   -Wimplicit-fallthrough unmarked switch fall-through (Rule #27 / AV 195)
    #   -Wsequence-point       same object modified twice   → UB (Rule #40 / AV 204.1)
    add_compile_options(
        -Werror=return-type
        -Werror=implicit-fallthrough
        -Werror=sequence-point
    )
endif()

# Bit-exact reproducibility — disable any FMA/optimization that changes order of ops
# These flags are critical for matching Python results exactly across platforms.
# All 4 AGENTS.md §2 determinism flags (J-FIX-AUDIT-2026-06-29, Finding #16 —
# Rule #20 + Rule #21 + R2 4-axis parity): -ffp-contract=off (no FMA fusion),
# -fno-fast-math (no unsafe optimisations), -fno-associative-math (no operand
# reassociation — explicit even though already off under -fno-fast-math, so a
# parent flag can never silently re-enable it), -frounding-math (no compile-time
# FP constant folding that assumes a fixed rounding mode). The aarch64-linux
# toolchain + the firmware_build.py linux toolchain already carry all 4; this
# brings the x86 ground-truth (+ the WASM target below + pybind + embedded host)
# into parity so every axis is built identically.
if(CMAKE_CXX_COMPILER_ID MATCHES "GNU|Clang")
    add_compile_options(-ffp-contract=off -fno-fast-math -fno-associative-math -frounding-math)
endif()

# Position independent code — required for shared libs / Python bindings
set(CMAKE_POSITION_INDEPENDENT_CODE ON)

# Export compile_commands.json for tooling (clangd, cppcheck)
set(CMAKE_EXPORT_COMPILE_COMMANDS ON)

# ---------------------------------------------------------------------------
# Options
# ---------------------------------------------------------------------------
option(JIHAD_BUILD_TESTS "Build unit tests" ON)
option(JIHAD_BUILD_PYBIND "Build pybind11 module (jihad_py)" ON)
option(JIHAD_BUILD_WASM "Build WebAssembly target (jihad_core.wasm) via Emscripten" OFF)
set(JIHAD_SANITIZER_PROFILE "none" CACHE STRING
    "Host sanitizer profile: none, asan-ubsan, or tsan")
set_property(CACHE JIHAD_SANITIZER_PROFILE PROPERTY STRINGS
    none asan-ubsan tsan)
# J-R2.5.5 — DAL-B MCDC coverage gate for the pyro safety chain
# (pyro_controller + pyro_arming).  Enables --coverage on the affected
# translation units, exposes the `coverage_pyro_mcdc` target, and runs
# `tools/check_pyro_mcdc.py` to assert 100% line + branch coverage.
option(JIHAD_PYRO_COVERAGE "Enable gcov instrumentation + MCDC gate for pyro safety chain (J-R2.5.5)" OFF)

# When building WASM via emcmake, CMAKE_SYSTEM_NAME == "Emscripten".
# Force tests OFF and disable Eigen FetchContent (use the in-tree archive
# already cached). Reason: GoogleTest pulls in pthread which needs special
# linker flags under emscripten that we don't want for the design-time
# library.
if(CMAKE_SYSTEM_NAME STREQUAL "Emscripten")
    set(JIHAD_BUILD_TESTS  OFF CACHE BOOL "" FORCE)
    set(JIHAD_BUILD_PYBIND OFF CACHE BOOL "" FORCE)
    set(JIHAD_BUILD_WASM   ON  CACHE BOOL "" FORCE)
    message(STATUS "Detected Emscripten — forcing TESTS=OFF PYBIND=OFF WASM=ON")
endif()

# ---------------------------------------------------------------------------
# Host sanitizer profiles — SR-VER-005 / Rule #20
# ---------------------------------------------------------------------------
# Address/undefined-behaviour sanitizers and ThreadSanitizer are deliberately
# separate profiles: GCC/Clang cannot combine ASan and TSan in one process.
# The project-owned Verify harness configures both trees, checks the resulting
# ELF DT_NEEDED entries, and only then executes the selected production-path
# tests.  Keeping the flags at directory scope instruments both jihad_core
# libraries and the concrete test entry points; instrumenting a tiny wrapper
# alone would provide false evidence about the actual C++ hot paths.
set(_JIHAD_SANITIZER_PROFILES none asan-ubsan tsan)
if(NOT JIHAD_SANITIZER_PROFILE IN_LIST _JIHAD_SANITIZER_PROFILES)
    message(FATAL_ERROR
        "JIHAD_SANITIZER_PROFILE='${JIHAD_SANITIZER_PROFILE}' is invalid; "
        "expected one of: ${_JIHAD_SANITIZER_PROFILES}")
endif()

if(NOT JIHAD_SANITIZER_PROFILE STREQUAL "none")
    if(CMAKE_SYSTEM_NAME STREQUAL "Emscripten" OR
       CMAKE_SYSTEM_NAME STREQUAL "Generic")
        message(FATAL_ERROR
            "JIHAD_SANITIZER_PROFILE is a host-only verification profile")
    endif()
    if(NOT CMAKE_CXX_COMPILER_ID MATCHES "GNU|Clang")
        message(FATAL_ERROR
            "JIHAD_SANITIZER_PROFILE requires a GNU- or Clang-compatible compiler")
    endif()

    if(JIHAD_SANITIZER_PROFILE STREQUAL "asan-ubsan")
        set(_JIHAD_SANITIZER_COMPILE_FLAGS
            -fsanitize=address,undefined
            -fno-sanitize-recover=all
            -fno-omit-frame-pointer
            -O1)
        set(_JIHAD_SANITIZER_LINK_FLAGS
            ${_JIHAD_SANITIZER_COMPILE_FLAGS})
    elseif(JIHAD_SANITIZER_PROFILE STREQUAL "tsan")
        set(_JIHAD_SANITIZER_COMPILE_FLAGS
            -fsanitize=thread
            -fno-omit-frame-pointer
            -fno-pie
            -O1)
        set(_JIHAD_SANITIZER_LINK_FLAGS
            -fsanitize=thread
            -fno-omit-frame-pointer
            -no-pie
            -O1)
    endif()

    add_compile_options(${_JIHAD_SANITIZER_COMPILE_FLAGS})
    add_link_options(${_JIHAD_SANITIZER_LINK_FLAGS})
    # GCC 11's DWARF generation for this Eigen-heavy orchestration TU can
    # exceed 7 GiB. Sanitizer findings do not require per-local debug records,
    # so keep full instrumentation and O1 while suppressing debug info for this
    # one object. This is a verification-build resource bound, not production.
    set_source_files_properties(src/gnc_fused/fused_gnc.cpp PROPERTIES
        COMPILE_OPTIONS "-g0;-O1")
    message(STATUS
        "JIHAD host sanitizer profile enabled: ${JIHAD_SANITIZER_PROFILE}")
endif()

# ---------------------------------------------------------------------------
# Dependencies
# ---------------------------------------------------------------------------
include(FetchContent)

# Eigen — system first, then FetchContent fallback
find_package(Eigen3 3.3 QUIET NO_MODULE)
if(NOT Eigen3_FOUND)
    message(STATUS "Eigen3 not found via system — fetching")
    FetchContent_Declare(
        Eigen3
        GIT_REPOSITORY https://gitlab.com/libeigen/eigen.git
        GIT_TAG 3.4.0
    )
    set(EIGEN_BUILD_DOC OFF CACHE INTERNAL "")
    set(BUILD_TESTING OFF CACHE INTERNAL "")
    set(EIGEN_BUILD_PKGCONFIG OFF CACHE INTERNAL "")
    FetchContent_MakeAvailable(Eigen3)
endif()

# nlohmann/json — header-only JSON library (used by algorithm registry R3.2)
find_package(nlohmann_json 3.10 QUIET)
if(NOT nlohmann_json_FOUND)
    message(STATUS "nlohmann_json not found — fetching")
    FetchContent_Declare(
        nlohmann_json
        GIT_REPOSITORY https://github.com/nlohmann/json.git
        GIT_TAG v3.11.3
    )
    set(JSON_BuildTests OFF CACHE INTERNAL "")
    FetchContent_MakeAvailable(nlohmann_json)
endif()

# ---------------------------------------------------------------------------
# J-R7.3.4b — Flight/Design Library Split
#
# jihad_core is now split into two STATIC libraries:
#
#   jihad_core_flight  — all flight_essential + flight_optional TUs (~107).
#                        Links ONLY Eigen3 (header-only) + nlohmann_json
#                        (header-only, needed by algorithm registry + fleet
#                        loader). pthread/rt added conditionally for POSIX
#                        RT sources.
#
#   jihad_core_design  — all design_only TUs (~38) + embedded HAL mocks.
#                        Links jihad_core_flight + nlohmann_json.
#
#   jihad_core         — INTERFACE that transitively links both, preserving
#                        backward compatibility for existing tests.
#
# Replaces the R7.3.0→R7.3.4a incremental canary (jihad_core_flight_pilot).
#
# @req SR-FLIGHT-SPLIT-001 — J-R7.3.4b
# ---------------------------------------------------------------------------

# ── jihad_core_flight: flight_essential + flight_optional ──────────────────
add_library(jihad_core_flight STATIC
    # ── flight_essential: math primitives ──
    src/math/quaternion.cpp
    src/math/quaternion_state.cpp
    src/math/geodesy.cpp
    src/math/gravity.cpp
    # ── flight_essential: dynamics core ──
    src/dynamics/atmosphere.cpp
    src/dynamics/propulsion.cpp
    src/dynamics/actuator.cpp
    src/dynamics/mass_properties.cpp
    src/dynamics/aerodynamics.cpp
    src/dynamics/fin_loss.cpp                # J-FAULT.2.3 — permanent fin-loss physics
    src/dynamics/pogo_oscillation.cpp        # J-FAULT.3.4 — permanent Pogo longitudinal oscillation physics
    src/dynamics/tumble_dynamics.cpp         # J-FAULT.4.3 — permanent post-separation tumble physics
    src/dynamics/separated_body_dynamics.cpp # J-FAULT.4.1 — permanent recontact tracking + CPA analysis (Phase 4 D.1)
    src/dynamics/plume_impingement_model.cpp # J-FAULT.4.2 — permanent plume impingement physics (Phase 4 D.2)

    src/dynamics/flight_phase.cpp
    src/dynamics/earth_model.cpp
    src/dynamics/equations_of_motion.cpp
    # ── flight_essential: GNC core ──
    src/gnc/types.cpp
    src/gnc/control.cpp
    src/gnc/navigation.cpp
    src/gnc/guidance.cpp
    src/gnc/flight_pipeline.cpp
    src/gnc/flight_executive.cpp
    src/gnc/allocation.cpp
    src/gnc/triple_imu_voter.cpp
    src/gnc/lqr_error.cpp
    src/control/gain_table.cpp
    # J-AUDIT-GREEN (2026-07-04) — the J-R7.9.5 sim sensor-noise models
    # (imu/gps/mag/baro/pitot_model.cpp) + seeker_los_model.cpp MOVED to
    # jihad_core_design below. After the J-R7.9.7 truth-nav split, their
    # ONLY symbol consumer was closed_loop_runner.cpp (itself demoted). Firmware
    # keeps its scheduler/I/O in embedded/runtime/flight_tasks.cpp; both it and
    # ClosedLoopRunner execute the flight-essential FlightPipeline above.
    # nm on the ARM canary archive confirms no flight TU demands sim sensors.
    # ── flight_essential: safety ──
    src/safety/pyro_controller.cpp
    src/safety/pyro_arming.cpp
    # ── flight_essential: navigation / calibration ──
    src/nav/wmm.cpp
    src/nav/lever_arm.cpp
    src/nav/air_data.cpp
    src/nav/alignment.cpp
    src/calibration/gyro_bias.cpp
    src/calibration/accel_sixpos.cpp
    src/calibration/mag_ellipsoid.cpp
    src/calibration/pitot_zero.cpp
    src/calibration/calibrated_imu.cpp
    # ── flight_essential: IO / command / MDB / parameters ──
    src/io/flight_log_writer.cpp
    src/command/command_verifier.cpp
    src/mdb/registry.cpp
    # ParameterStore uses <filesystem> + <fstream> (host disk I/O). It is
    # flight code for the linux/accelerated profiles only; on the bare-metal
    # `mcu` profile parameters arrive via signed partition blobs
    # (embedded/runtime/params_loader.cpp), so the TU is excluded from the
    # Generic cross build — matching bridge_daemon.cpp above
    # (J-AUDIT-GREEN 2026-07-04, ARM canary host-symbol audit).
    $<$<NOT:$<STREQUAL:${CMAKE_SYSTEM_NAME},Generic>>:src/parameters/store.cpp>
    # ── flight_essential: launcher subsystem (R7.21) ──
    src/sim/launchers/registry.cpp
    src/sim/launchers/launcher_registrations.cpp
    src/sim/launchers/free_body_launcher.cpp
    src/sim/launchers/rail_launcher.cpp
    src/sim/launchers/tube_launcher.cpp
    src/sim/launchers/soft_launch_tube_launcher.cpp
    src/sim/launchers/canister_vls_launcher.cpp
    src/sim/launchers/silo_launcher.cpp
    src/sim/launchers/tel_launcher.cpp
    src/sim/launchers/tower_launcher.cpp
    src/sim/launchers/aircraft_pylon_launcher.cpp
    src/sim/launchers/aircraft_rail_launcher.cpp
    # ── flight_essential: bridge command-link watchdog ──
    # Pure deterministic neutral-on-timeout state machine. No threads, no
    # clock reads inside observe() — cross-compiles for bare-metal
    # Cortex-M, so it stays flight-wide on every target.
    src/bridge/watchdog.cpp
    # ── flight_optional: bridge daemon (HOST-THREADED — linux/accelerated
    #    profile ONLY; excluded from the bare-metal `mcu` profile) ──
    # BridgeDaemon spawns a std::thread tick loop (start/join) + paces it
    # with std::this_thread::sleep_until, so it cannot compile on the
    # bare-metal `mcu` profile (arm-none-eabi has no <thread>). It is
    # flight code for the linux / accelerated profiles (RPi/Jetson
    # companion bridge + the HIL bench), but is excluded from the
    # bare-metal cross build (CMAKE_SYSTEM_NAME==Generic) and from
    # Emscripten here — matching the `src/bridge/*` exclusion in
    # tools/check_arm_canary.sh. Without this guard a fresh firmware CMake
    # configure (which pulls core_cpp via the embedded GNC adapter →
    # add_subdirectory(core_cpp)) tries to cross-compile bridge_daemon.cpp
    # for ARM and fails on `std::thread`
    # (Rule #6 / #8 / #26 — bridge-audit F2 closure). The mock servo HAL
    # + the ground-side WS relay (ws_codec / ws_handshake / ws_relay) are
    # design_only and live in jihad_core_design below (J-R7.39.4 + .6).
    $<$<AND:$<NOT:$<STREQUAL:${CMAKE_SYSTEM_NAME},Generic>>,$<NOT:$<STREQUAL:${CMAKE_SYSTEM_NAME},Emscripten>>>:src/bridge/bridge_daemon.cpp>
    # ── flight_essential: RT ──
    # POSIX clock/scheduler are Linux/Jetson only. Bare-metal Generic
    # targets provide `steady_clock()` through embedded/firmware/rt_stubs.cpp
    # and use the FreeRTOS scheduler backend, so compiling POSIX time APIs
    # into the ARM archive is a profile leak.
    $<$<AND:$<NOT:$<STREQUAL:${CMAKE_SYSTEM_NAME},Generic>>,$<NOT:$<STREQUAL:${CMAKE_SYSTEM_NAME},Emscripten>>>:src/rt/posix_clock.cpp>
    $<$<NOT:$<STREQUAL:${CMAKE_SYSTEM_NAME},Emscripten>>:src/rt/task.cpp>
    $<$<AND:$<NOT:$<STREQUAL:${CMAKE_SYSTEM_NAME},Generic>>,$<NOT:$<STREQUAL:${CMAKE_SYSTEM_NAME},Emscripten>>>:src/rt/posix_scheduler.cpp>
    $<$<NOT:$<STREQUAL:${CMAKE_SYSTEM_NAME},Emscripten>>:src/rt/wcet_monitor.cpp>
    $<$<NOT:$<STREQUAL:${CMAKE_SYSTEM_NAME},Emscripten>>:src/rt/heap_guard.cpp>
    $<$<NOT:$<STREQUAL:${CMAKE_SYSTEM_NAME},Emscripten>>:src/rt/rt_watchdog.cpp>
    $<$<NOT:$<STREQUAL:${CMAKE_SYSTEM_NAME},Emscripten>>:src/rt/rt_logger.cpp>

    # ── flight_optional: controllers ──
    src/gnc/lqr_controller.cpp
    # J-SDRE — State-Dependent Riccati Equation autopilot (nonlinear LQR
    # generalisation, Çimen 2008). flight_optional; ships only on missions
    # that pick the `sdre` controller. Path A (tabulated, mcu-safe) reuses
    # LqrScheduler2D + GainTableView (Rule #23); Path B (online, linux/
    # accelerated) uses the fixed-size jihad::math::sd_dre kernel (6×3).
    # sdre_error.cpp is flight_essential (noexcept status enum, Rule #8),
    # placed here so the SDRE trio builds as a unit.
    src/gnc/sdre_controller.cpp
    src/gnc/sdre_sdc_model.cpp
    src/gnc/sdre_error.cpp
    src/gnc/lqr_scheduler.cpp
    # J-GS.1.1 — 2-D (Mach × altitude) bilinear gain scheduler
    # (GAIN_SCHEDULING_PLAN.md Phase 1). flight_optional sibling of
    # lqr_scheduler.cpp; ships only on missions that pick the LQR
    # autopilot AND request a 2-D gain table.
    src/gnc/lqr_scheduler_2d.cpp
    # J-R-CTRL-1-WIRE-pid-cascade — Mach × altitude bilinear PID-cascade
    # scheduler. flight_optional sibling of lqr_scheduler_2d.cpp; ships only
    # on missions that pick the pid-cascade autopilot AND install a 2-D gain
    # table via `PIDCascadeAutopilot::set_schedule(PidCascadeScheduler2D)`.
    # Reuses `LqrScheduler2D` as its validation + interpolation engine
    # (Rule #23 — one bilinear interp + one validator, two consumers).
    src/gnc/pid_cascade_scheduler_2d.cpp
    src/gnc/linear_mpc_controller.cpp
    # J-R-CTRL-1-WIRE-linear-mpc — Mach × altitude bilinear scheduler
    # for the LMPC integral-output-correction trio (gain + clamp
    # Vector3 + leak_hz). A/B/Q/R deliberately EXCLUDED (would require
    # lazy rebuild_prediction — deferred). Reuses LqrScheduler2D as
    # the inner engine (Rule #23 — same validator + bilinear interp +
    # edge-clamp + NaN-fail-loud).
    src/gnc/linear_mpc_scheduler_2d.cpp
    src/gnc/sliding_mode_controller.cpp
    # J-R-CTRL-1-WIRE-smc — Mach × altitude bilinear SMC scheduler.
    # flight_optional sibling of pid_cascade_scheduler_2d.cpp; ships only
    # on missions that pick the sliding-mode-control autopilot AND install
    # a 2-D gain table via `SlidingModeController::set_schedule(
    # SmcScheduler2D)`. Reuses LqrScheduler2D as the inner engine (Rule
    # #23 — same validator + bilinear interp + edge-clamp + NaN-fail-loud).
    src/gnc/smc_scheduler_2d.cpp
    # J-R-CTRL-1-WIRE-adaptive-l1 — Mach × altitude bilinear scheduler
    # for the L1-Adaptive controller operator-tunable subset (omega
    # projection bounds + adaptation gains + filter bandwidth + sigma_max).
    # A_m/b/c/a_s deliberately EXCLUDED (would invalidate the cached
    # Lyapunov P_ + DC-gain k_g_ — deferred). Reuses LqrScheduler2D
    # as the inner engine (Rule #23).
    src/gnc/l1_adaptive_scheduler_2d.cpp
    # J-R-CTRL-1-WIRE-indi — Mach × altitude bilinear scheduler for
    # the INDI control effectiveness matrix G (3×3) + g_pinv_damping
    # + omega_dot_cutoff_hz (11 scalars per anchor — heaviest payload
    # of the 5 P3.5 controllers). moment_max + default_dt +
    # throw_on_singular_g stay static. Reuses LqrScheduler2D as the
    # inner engine (Rule #23 — same validator + bilinear interp +
    # edge-clamp + NaN-fail-loud).
    src/gnc/indi_scheduler_2d.cpp
    src/gnc/h_infinity_controller.cpp
    # J-PIPELINE.E2E.23.4.LINK-DEBT-CLOSE — baked make_lqg_default(0.01,100)
    # constants so the flight binary builds H∞ without the design_only
    # DARE/LQG-LTR solver (Rule #6). GENERATED by tools/gen_hinf_flight_default.py.
    src/gnc/h_infinity_controller_flight_default.cpp
    # J-GS.1.3 — Mach × altitude bilinear scheduler for h_infinity_controller
    # (GAIN_SCHEDULING_PLAN.md Phase 1). flight_optional sibling of
    # lqr_scheduler_2d.cpp + three_loop_scheduler.cpp; ships only on missions
    # that pick the H∞ autopilot AND request a 2-D gain table. Reuses
    # LqrError as its noexcept return enum (Rule #23 — every failure mode
    # has a 1-D LQR scheduler sibling).
    src/gnc/hinf_scheduler.cpp
    src/gnc/three_loop_autopilot.cpp
    # J-GS.1.2 — Mach × altitude bilinear scheduler for three_loop_autopilot
    # + its JTLS packed binary loader (GAIN_SCHEDULING_PLAN.md Phase 1).
    # flight_optional sibling of lqr_scheduler_2d.cpp + gain_table.cpp;
    # both ship only on missions that pick the three-loop autopilot
    # AND request a 2-D gain table. JTLS loader reuses crc32_ieee from
    # gain_table.cpp (Rule #23 — single source of truth).
    src/gnc/three_loop_scheduler.cpp
    # J-GS.5.2-CRUISE-FOLLOWUP H2 — q-normalised sibling of three_loop_scheduler.
    # Stores anchor gains as `k* = K · q_design` and recovers the physical
    # `K` at runtime by dividing by the current measured `q_dynamic_pa`.
    # POC only: not wired to any controller, not exposed to Python or WASM,
    # not consumed by any rocket today (Phase B–F deferred — see
    # MOCK_DEBT::gain-schedule-q-normalised-scheduler + docs/Q_NORMALISED_SCHEDULER_DESIGN.md).
    src/gnc/q_normalised_three_loop_scheduler.cpp
    # J-GS.QNORM.F (2026-06-02) — Rule #24 deprecation lane helper for the
    # classical three-loop scheduler on wide-envelope archetypes
    # (cruise / SAM / SRBM / HGV). Pure scalar arithmetic; called from
    # ThreeLoopAutopilot::set_schedule at install time (NOT in the tick
    # body — Rule #26). Emits the deprecation warning sink via
    # std::fputs(stderr) until structured_logger lands (J-R7.33.2).
    src/gnc/scheduler_deprecation.cpp
    # J-R-CTRL-1 (Rule #46, 2026-06-02) — uniform set_schedule helper for
    # the 5 declared_but_scalar controllers (pid-cascade, indi, smc,
    # linear-mpc, adaptive-l1) and the 2 supports_scheduling=false
    # controllers (nonlinear-mpc, autothrottle). Emits the stash-and-warn
    # or reject-and-warn message via std::fputs(stderr) at the install
    # boundary (NOT in the tick body — Rule #26). Migrates to
    # structured_logger when J-R7.33.2 lands.
    src/gnc/scheduler_stash.cpp
    src/control/three_loop_gain_table.cpp
    # J-GS.QNORM.C — JTLQ packed binary loader for the q-normalised
    # three-loop autopilot gain table (sibling of JTLS three_loop_gain_table.cpp;
    # 72-byte anchor stores q-invariant `k_*_star` factors instead of `K_*`).
    # flight_optional, ships only on missions that select the q-normalised
    # three-loop autopilot AND request a 2-D gain table. Reuses crc32_ieee
    # from gain_table.cpp (Rule #23 — single source of truth).
    src/control/q_normalised_three_loop_gain_table.cpp
    # J-R-CTRL-1-WIRE-pid-cascade — JPID packed binary loader for the
    # PID-cascade autopilot gain table (sibling of JTLS three_loop_gain_table.cpp;
    # 112-byte anchor stores the 12 PID-cascade scalar gains). flight_optional,
    # ships only on missions that select the PID-cascade autopilot AND request
    # a 2-D gain table. Reuses crc32_ieee from gain_table.cpp (Rule #23 —
    # single source of truth).
    src/control/pid_cascade_gain_table.cpp
    src/gnc/indi_autopilot.cpp
    src/gnc/l1_adaptive_controller.cpp
    src/gnc/nonlinear_mpc_controller.cpp
    # J-ATH.2.1 — speed-hold autothrottle (cruise Mach-hold PI law)
    src/gnc/autothrottle.cpp
    # altitude-hold PD+trim (vertical-plane twin of autothrottle)
    src/gnc/altitude_hold.cpp
    # ── flight_optional: guidance ──
    src/gnc/optimal_pn_guidance.cpp
    src/gnc/pure_pursuit_guidance.cpp
    src/gnc/bang_bang_guidance.cpp
    src/gnc/sliding_mode_guidance.cpp
    src/gnc/impact_angle_guidance.cpp
    src/gnc/clos_guidance.cpp
    src/gnc/igc_guidance.cpp
    # ── flight_optional: Fused Reserve GNC (FRG) ──
    # Independent, opt-in, merged guidance+control core cloning the legacy v4
    # Guidance()+PILOT idea. See PLANS/FUSED_RESERVE_GNC/. Active only when
    # RunRequest.gnc_mode == "fused_reserve"; emits GuidanceCmd::fin_cmd_direct.
    src/gnc_fused/fused_gnc.cpp
    src/gnc_fused/fused_control_profile.cpp
    src/gnc_fused/fused_gain_schedule.cpp
    src/gnc_fused/fused_guidance.cpp
    src/gnc_fused/fused_guidance_boost.cpp
    src/gnc_fused/fused_guidance_gravity_turn.cpp
    src/gnc_fused/fused_guidance_gama_correction.cpp
    src/gnc_fused/fused_guidance_pn_biased.cpp
    src/gnc_fused/fused_guidance_accel_feedback.cpp
    src/gnc_fused/fused_guidance_lateral_deviation.cpp
    src/gnc_fused/fused_guidance_glide_cruise.cpp
    src/gnc_fused/fused_control.cpp
    # ── flight_optional: estimators ──
    src/gnc/unscented_kalman.cpp
    src/gnc/cubature_kalman.cpp
    src/gnc/factor_graph_smoother.cpp
    src/gnc/mht_tracker.cpp
    src/nav/ekf15.cpp
    src/nav/ekf22.cpp
    src/nav/ukf15.cpp
    src/nav/ckf15.cpp
    src/nav/mhe.cpp
    src/nav/imm.cpp
    # ── flight_optional: other GNC ──
    src/gnc/seeker_model.cpp
    src/gnc/scene_matcher.cpp         # J-R11.6.4 — DSMAC, promoted from design_only (consumed by seeker_model)
    src/gnc/smoke_obscuration.cpp     # J-R11.5.2 — visible-light LOS obscuration
    src/gnc/anti_windup.cpp
    # J-AUDIT-GREEN (2026-07-04) — src/gnc/algorithm_registrations.cpp MOVED
    # to jihad_core_design below. Its manual control registrations construct
    # LqrController(LqrControllerParams) + HInfControllerParams::make_lqg_
    # default() — throwing design-only ctors (J-R7.3.4b) — so the TU pulled
    # design symbols into the flight archive. No flight TU consumes the
    # registries (nm-verified); the board dispatches via its own static
    # tables in embedded/firmware/flight_bindings.cpp.
    src/gnc/registry.cpp
    # J-SDRE — fixed-size State-Dependent DARE kernel (6×3) for the SDRE
    # online-solve path. flight_optional; mirrors dare_kernel.cpp's
    # fixed-point recursion (Rule #23) without heap for the bounded
    # Kleinman warm-start (Rule #26). No throwing `solve_dare` reference.
    src/math/sd_dre.cpp
    src/math/box_qp.cpp
    src/math/lyap_eq.cpp
    # J-R7.3.4b (2026-06-02) — `src/design/ltr_recovery.cpp` MOVED to
    # jihad_core_design below: it uses the throwing `solve_dare` wrapper
    # AND uses try/catch + throws LtrDesignError. The CATEGORY was wrong
    # ("flight_optional"); re-tagged as design_only because LTR/LQG-LTR
    # is an offline design procedure.
    # ── flight_optional: dynamics extensions ──
    src/dynamics/thermal_model.cpp
    src/dynamics/structural_model.cpp
    src/dynamics/cold_gas_rcs.cpp
    src/dynamics/liquid_engine.cpp
    src/dynamics/hybrid_engine.cpp
    src/dynamics/air_breathing_deck.cpp
    src/dynamics/high_mach_aero.cpp
    src/dynamics/spin_stabilization.cpp
    # J-AUDIT-GREEN (2026-07-04) — closed_loop_runner.cpp + rate_scheduler.cpp
    # MOVED to jihad_core_design below. The runner references Simulator +
    # SimulatedImu + sensor_models (design symbols) and the firmware never
    # constructs it (embedded/runtime/flight_tasks.cpp runs its own inline
    # twin). RateScheduler's only consumer is the runner (nm-verified).
    # ── flight_optional: fleet (linux/accelerated profiles ONLY) ──
    # CSV catalog loading uses <fstream> + <filesystem> paths. On the
    # bare-metal `mcu` profile rocket data arrives via signed partition
    # blobs (embedded/runtime/catalog_loader.cpp) — the firmware never
    # references jihad::fleet. Excluded from the Generic cross build
    # (J-AUDIT-GREEN 2026-07-04, ARM canary host-symbol audit).
    $<$<NOT:$<STREQUAL:${CMAKE_SYSTEM_NAME},Generic>>:src/fleet/rocket_properties.cpp>
    $<$<NOT:$<STREQUAL:${CMAKE_SYSTEM_NAME},Generic>>:src/fleet/csv_table.cpp>
    $<$<NOT:$<STREQUAL:${CMAKE_SYSTEM_NAME},Generic>>:src/fleet/thrust_curve.cpp>
    $<$<NOT:$<STREQUAL:${CMAKE_SYSTEM_NAME},Generic>>:src/fleet/aero_coeffs.cpp>
    $<$<NOT:$<STREQUAL:${CMAKE_SYSTEM_NAME},Generic>>:src/fleet/damping_coeffs.cpp>
    $<$<NOT:$<STREQUAL:${CMAKE_SYSTEM_NAME},Generic>>:src/fleet/fin_deflection_coeffs.cpp>
    $<$<NOT:$<STREQUAL:${CMAKE_SYSTEM_NAME},Generic>>:src/fleet/fin_deflection_drag.cpp>
    $<$<NOT:$<STREQUAL:${CMAKE_SYSTEM_NAME},Generic>>:src/fleet/ca_3d_coeffs.cpp>
    $<$<NOT:$<STREQUAL:${CMAKE_SYSTEM_NAME},Generic>>:src/fleet/roll_aero_coeffs.cpp>
    $<$<NOT:$<STREQUAL:${CMAKE_SYSTEM_NAME},Generic>>:src/fleet/launcher_support_caa.cpp>
)

target_include_directories(jihad_core_flight
    PUBLIC
        $<BUILD_INTERFACE:${CMAKE_CURRENT_SOURCE_DIR}/include>
        $<BUILD_INTERFACE:${CMAKE_CURRENT_SOURCE_DIR}/../embedded>
        $<INSTALL_INTERFACE:include>
)

target_link_libraries(jihad_core_flight
    PUBLIC Eigen3::Eigen nlohmann_json::nlohmann_json)

# Threads + librt are needed only by the host-threaded TU (bridge_daemon's
# tick loop). The bare-metal `mcu` (Generic) + Emscripten targets exclude
# bridge_daemon above, so the flight library carries no std::thread there —
# keep it free of any pthread reference on the flight image (Rule #26).
if(NOT CMAKE_SYSTEM_NAME STREQUAL "Emscripten" AND
   NOT CMAKE_SYSTEM_NAME STREQUAL "Generic")
    find_package(Threads REQUIRED)
    target_link_libraries(jihad_core_flight PUBLIC Threads::Threads)
    if(UNIX AND NOT APPLE)
        target_link_libraries(jihad_core_flight PUBLIC rt)
    endif()
endif()

# ── jihad_core_design: design_only TUs + HAL mocks ────────────────────────
# Design-only TUs use exceptions, POSIX sockets, and std::thread — they
# cannot compile on bare-metal ARM (CMAKE_SYSTEM_NAME = Generic). Skip
# the entire design library when cross-compiling; flight firmware only
# needs jihad_core_flight.
if(NOT CMAKE_SYSTEM_NAME STREQUAL "Generic")
add_library(jihad_core_design STATIC
    src/design/static_margin.cpp
    src/design/wing_lift.cpp
    src/design/tw_ratio.cpp
    src/design/ballistic_estimator.cpp
    # J-F-G.1 (2026-06-05) — trim L/D derivation closing the Rule #37
    # partial violation that escaped CI because the family-constant
    # `LIFT_TO_DRAG_BY_FAMILY[family]` lived in `web/src/composers/`
    # (TS, outside `tools/check_input_derived_physics.py` scope).
    # See trim_ld.hpp founding-instance comment + Rule #58 audit
    # entry in `docs/system/RULE_SYSTEM_AUDIT.yaml`.
    src/design/trim_ld.cpp
    src/design/valid_range.cpp
    src/design/cross_stage_coupling.cpp
    src/design/control_authority.cpp
    src/design/actuator_sizing.cpp
    src/design/q_envelope.cpp
    src/design/eigenstructure_assignment.cpp
    src/design/balanced_truncation.cpp
    src/design/arx_identifier.cpp
    src/design/hinf_weights.cpp
    src/design/word_length_analyzer.cpp
    src/design/stability_analyzer.cpp
    src/design/acceptance_metrics.cpp
    src/design/covariance_homing.cpp
    src/dynamics/ablation_model.cpp
    # R10.0 — Air-breathing propulsion primitives (design_only)
    src/dynamics/air_capture.cpp
    src/dynamics/inlet_diffuser.cpp
    src/dynamics/combustor.cpp
    src/dynamics/variable_nozzle.cpp
    src/dynamics/propulsion_envelope.cpp
    # R11.0 — Seeker image-formation primitives (design_only)
    src/gnc/camera_intrinsics.cpp
    src/gnc/psf_model.cpp
    src/gnc/pixel_noise.cpp
    # R11.1 — Target signature primitives (design_only)
    src/gnc/ir_signature.cpp
    src/gnc/rcs_model.cpp
    src/gnc/visual_signature.cpp
    # R11.2 — Atmospheric propagation + background clutter (design_only)
    src/gnc/atmospheric_transmittance.cpp
    src/gnc/background_clutter.cpp
    # R11.3 — Gimbal dynamics + PI controller (design_only)
    src/gnc/gimbal_dynamics.cpp
    src/gnc/gimbal_control.cpp        # J-R11.3.2 — PI controller wrapping gimbal_dynamics
    # R11.4 — Image processing pipeline (design_only)
    src/gnc/centroid_extractor.cpp
    # R11.5 — Smoke obscuration was here as design_only; promoted
    #         to flight_optional in J-R11.5.2-INTEGRATION (consumed
    #         by seeker_model on the visible-light hot path).  See
    #         the jihad_core_flight block above.
    # R11.6 — DSMAC scene matcher was here as design_only; promoted
    #         to flight_optional in J-R11.6.4 (consumed by
    #         seeker_model on the cruise-missile terminal branch).
    #         See the jihad_core_flight block above.
    # R10.1 — Ramjet engine (design_only)
    src/dynamics/ramjet_engine.cpp
    # R10.2 — Scramjet engine (design_only)
    src/dynamics/scramjet_engine.cpp
    # J-PROP.A.4 — ramjet/scramjet IPropulsionSource adapters (design_only):
    # reference-geometry spec builders + live engine sources for the Simulator.
    src/dynamics/air_breathing_reference.cpp
    # R11.7 — RPi Camera Seeker driver (design_only, mock-only for host)
    ../embedded/drivers/seeker/rpi_camera_v3/rpi_camera_v3_driver.cpp
    # J-R7.9.7 — Truth/NoisyTruth navigation (design_only, split from navigation.cpp)
    src/gnc/truth_navigation.cpp
    src/sim/sensor_models/simulated_imu.cpp
    # J-AUDIT-GREEN (2026-07-04) — registry population is host/UI-discovery
    # infrastructure (pybind /api/algorithms/list). Moved from flight: its
    # manual factories reference throwing design-only ctors (see the flight
    # block note).
    src/gnc/algorithm_registrations.cpp
    # J-AUDIT-GREEN (2026-07-04) — completes the J-R7.9.6/7 demotion debt:
    # sim sensor-noise models + seeker LOS chain + closed-loop runner moved
    # here from jihad_core_flight. Their only consumers are the Simulator
    # stack + NoisyTruthNavigation (both design_only); the ARM flight
    # archive now carries ZERO sim TUs beyond the launcher IC models.
    src/sim/sensor_models/imu_model.cpp
    src/sim/sensor_models/gps_model.cpp
    src/sim/sensor_models/mag_model.cpp
    src/sim/sensor_models/baro_model.cpp
    src/sim/sensor_models/pitot_model.cpp
    src/sim/sensor_models/seeker_los_model.cpp
    src/sim/closed_loop_runner.cpp
    src/sim/rate_scheduler.cpp
    # Exact old-system compatibility kernels used only by trajectory
    # comparison/replay tooling. They are deliberately absent from flight.
    src/sim/legacy_raj_mflag1_replay.cpp
    # ---- design_only: J-FAULT managers (wired only by simulator runtime) ----
    src/sim/fault_injection/actuator_faults/actuator_fault_manager.cpp
    src/sim/fault_injection/comms_faults/comms_fault_manager.cpp
    src/sim/fault_injection/engine_faults/engine_fault_manager.cpp
    src/sim/fault_injection/environment_faults/environment_fault_manager.cpp
    src/sim/fault_injection/fcs_faults/fcs_fault_manager.cpp
    src/sim/fault_injection/power_faults/power_fault_manager.cpp
    src/sim/simulator.cpp
    # J-R7.11.9 Phase F.9 Session 1 — MIRV/PBV multi-trajectory payload state.
    src/sim/payload_trajectory.cpp
    src/estimator/impact_predictor.cpp
    src/mission/types.cpp
    src/mission/lambert_ballistic.cpp
    src/mission/trajectory_designer.cpp
    src/mission/intercept_solver.cpp
    src/mission/cruise_planner.cpp
    src/mission/glide_solver.cpp
    src/mission/area_aim.cpp
    src/mission/data_collection_planner.cpp
    src/mission/boost_cutoff.cpp
    src/mission/energy_manager.cpp
    src/mission/footprint_envelope.cpp
    src/mission/pip_predictor.cpp
    src/mission/targeting_solver.cpp
    src/template/template_validator.cpp
    # DARE is an offline design procedure. Both the noexcept-status kernel and
    # throwing wrapper stay OUT of jihad_core_flight; `try_from_params` lives
    # with the design LQR ctor/recompute surface. Flight links only the signed
    # gain-table loader. The nm gate rejects every DARE symbol from flight.
    src/math/dare_kernel.cpp
    src/math/dare_throwing.cpp
    src/gnc/lqr_controller_design.cpp
    # J-R7.3.4b (2026-06-02) — HInfController LQG/LTR factory (calls
    # design_lqg_ltr → solve_dare). Moved here so the flight library
    # never links the throwing DARE solver via the H∞ default ctor.
    src/gnc/h_infinity_controller_design.cpp
    # J-R7.3.4b (2026-06-02) — ltr_recovery moved here (was flight_optional
    # by mistake). Uses solve_dare + throws LtrDesignError, so it's design.
    src/design/ltr_recovery.cpp
    ../embedded/hal/hal_factory.cpp
    ../embedded/mock/mock_hal_factory.cpp
    # J-R7.39.4 — bridge servo HAL mock (design_only; bench/host only,
    # injected into the daemon by apps + pybind + tests). Moved here from
    # jihad_core_flight to close bridge-audit M2 (Rule #6 + #26).
    src/bridge/mock_servo_hal.cpp
    # J-R7.39.6 — ground-side WebSocket relay support (design_only; DAL C).
    # POSIX sockets + RFC 6455 codec + SHA-1/Base64 handshake — bench/host
    # only, a missile has no TCP/IP stack. Moved here from jihad_core_flight
    # to close bridge-audit H1 (Rule #6); also retires the L1 goto/continue
    # findings (now correctly out of the flight rules' scope).
    src/bridge/ws_codec.cpp
    src/bridge/ws_handshake.cpp
    src/bridge/ws_relay.cpp
)

target_include_directories(jihad_core_design
    PUBLIC
        $<BUILD_INTERFACE:${CMAKE_CURRENT_SOURCE_DIR}/include>
        $<BUILD_INTERFACE:${CMAKE_CURRENT_SOURCE_DIR}/../embedded>
        $<INSTALL_INTERFACE:include>
)

target_link_libraries(jihad_core_design
    PUBLIC jihad_core_flight Eigen3::Eigen nlohmann_json::nlohmann_json)

endif()  # NOT CMAKE_SYSTEM_NAME STREQUAL "Generic"

# ── jihad_core: INTERFACE for backward compatibility ──────────────────────
add_library(jihad_core INTERFACE)
if(TARGET jihad_core_design)
    # J-AUDIT-GREEN (2026-07-04) — the --start-group/--end-group wrapper is
    # GONE. It existed to mask flight→design symbol edges (closed_loop_runner
    # → Simulator/SimulatedImu; algorithm_registrations → Truth/NoisyTruth
    # registrations). Those TUs/registrations now live in jihad_core_design,
    # so the dependency is strictly one-way (design PUBLIC-links flight) and
    # plain left-to-right archive order resolves. If a new flight→design
    # edge ever appears, the link MUST fail loudly here instead of being
    # silently absorbed by a group rescan (Rule #13 fail-loud + Rule #15).
    target_link_libraries(jihad_core INTERFACE jihad_core_design)
else()
    target_link_libraries(jihad_core INTERFACE jihad_core_flight)
endif()

# Optional strict heap-allocation tripwire — opt-in for Debug builds.
option(JIHAD_HEAP_CHECK_STRICT "Abort() on heap allocations inside NoAllocScope" OFF)
if(JIHAD_HEAP_CHECK_STRICT)
    target_compile_definitions(jihad_core_flight PUBLIC JIHAD_HEAP_CHECK_STRICT=1)
endif()

# ---------------------------------------------------------------------------
# J-R2.5.5 — Pyro safety chain MCDC coverage gate (DAL-B).
# ---------------------------------------------------------------------------
if(JIHAD_PYRO_COVERAGE AND CMAKE_CXX_COMPILER_ID MATCHES "GNU|Clang")
    set(_pyro_cov_sources
        ${CMAKE_CURRENT_SOURCE_DIR}/src/safety/pyro_controller.cpp
        ${CMAKE_CURRENT_SOURCE_DIR}/src/safety/pyro_arming.cpp
    )
    set_source_files_properties(${_pyro_cov_sources}
        PROPERTIES COMPILE_OPTIONS "-O0;-g;--coverage"
    )
    target_link_options(jihad_core_flight PUBLIC --coverage)
    message(STATUS "JIHAD_PYRO_COVERAGE=ON — instrumenting pyro_controller.cpp + pyro_arming.cpp")
endif()

# ---------------------------------------------------------------------------
# WebAssembly target — design-time estimators + R4.1 runtime simulator
#
# Build: emcmake cmake -B build-wasm -DJIHAD_BUILD_WASM=ON
#        cmake --build build-wasm
# Output: build-wasm/jihad_core.{wasm,js,d.ts}
#
# Embind translation units:
#   * src/wasm/wasm_bindings.cpp      — design-time (Barrowman, T/W, …)
#   * src/wasm/wasm_sim_bindings.cpp  — R4.1 runtime Simulator + R4.0 commands
#
# R4.1 (Sim Embind) brings the full Simulator into the browser. Source list
# below mirrors the minimum subset of jihad_core that the Simulator
# constructor + its physics models need to run end-to-end. Everything is
# header-friendly Eigen + POD; we deliberately avoid pulling in the
# Phase 7 RT logger / FDIR / GNC plugin registry, which would inflate the
# bundle past the 150 KB gzipped budget without serving the playground.
# ---------------------------------------------------------------------------
if(JIHAD_BUILD_WASM)
    if(NOT EMSCRIPTEN)
        message(FATAL_ERROR
            "JIHAD_BUILD_WASM requires the Emscripten toolchain. "
            "Use:  emcmake cmake -B build-wasm -DJIHAD_BUILD_WASM=ON .")
    endif()

    # J-WASM-FRESHNESS — embed a deterministic fingerprint of every C++ source
    # that can affect browser physics.  The generated header depends on the
    # full src/include trees, so changing launcher/dynamics code makes the WASM
    # target dirty even when CMake itself did not change.  The browser loader
    # and CI gate compare this embedded value with the generated TS contract.
    find_package(Python3 REQUIRED COMPONENTS Interpreter)
    file(GLOB_RECURSE JIHAD_WASM_FINGERPRINT_INPUTS CONFIGURE_DEPENDS
        "${CMAKE_CURRENT_SOURCE_DIR}/include/*.h"
        "${CMAKE_CURRENT_SOURCE_DIR}/include/*.hh"
        "${CMAKE_CURRENT_SOURCE_DIR}/include/*.hpp"
        "${CMAKE_CURRENT_SOURCE_DIR}/src/*.c"
        "${CMAKE_CURRENT_SOURCE_DIR}/src/*.cc"
        "${CMAKE_CURRENT_SOURCE_DIR}/src/*.cpp"
        "${CMAKE_CURRENT_SOURCE_DIR}/src/*.h"
        "${CMAKE_CURRENT_SOURCE_DIR}/src/*.hh"
        "${CMAKE_CURRENT_SOURCE_DIR}/src/*.hpp"
    )
    set(JIHAD_WASM_FINGERPRINT_HEADER
        "${CMAKE_CURRENT_BINARY_DIR}/generated/wasm_source_fingerprint.hpp")
    add_custom_command(
        OUTPUT "${JIHAD_WASM_FINGERPRINT_HEADER}"
        COMMAND
            "${Python3_EXECUTABLE}"
            "${CMAKE_CURRENT_SOURCE_DIR}/../tools/wasm_source_fingerprint.py"
            --root "${CMAKE_CURRENT_SOURCE_DIR}/.."
            --write-header "${JIHAD_WASM_FINGERPRINT_HEADER}"
        DEPENDS
            "${CMAKE_CURRENT_SOURCE_DIR}/CMakeLists.txt"
            "${CMAKE_CURRENT_SOURCE_DIR}/../tools/wasm_source_fingerprint.py"
            ${JIHAD_WASM_FINGERPRINT_INPUTS}
        COMMENT "Computing browser-physics source fingerprint"
        VERBATIM
    )

    add_executable(jihad_core_wasm
        "${JIHAD_WASM_FINGERPRINT_HEADER}"
        # ---- Embind translation units -----------------------------------
        src/wasm/wasm_bindings.cpp
        src/wasm/wasm_sim_bindings.cpp
        # ---- Design-time estimators (Wave 0) ----------------------------
        src/design/static_margin.cpp
        src/design/wing_lift.cpp
        src/design/tw_ratio.cpp
        src/design/ballistic_estimator.cpp
        # J-F-G.1 (2026-06-05) — wizard's Range badge consumes this via
        # the WASM binding `core.derive_trim_ld(spec, mach)` instead of
        # the pre-J-F-G family-constant `LIFT_TO_DRAG_BY_FAMILY[family]`
        # lookup table (closes Rule #37 partial violation).
        src/design/trim_ld.cpp
        src/design/valid_range.cpp
        src/design/cross_stage_coupling.cpp
        # Sprint 2 — Control authority (GAPS §3 + §7)
        src/design/control_authority.cpp
        # Sprint 3 — Actuator sizing chain (GAPS §4)
        src/design/actuator_sizing.cpp
        # Sprint 4 — Max-Q envelope check (GAPS §6.2)
        src/design/q_envelope.cpp
        # ---- R4.1 — Runtime Simulator + physics models ------------------
        src/sim/simulator.cpp
        # J-R7.11.9 Phase F.9 Session 1 — MIRV/PBV multi-trajectory.
        src/sim/payload_trajectory.cpp
        # J-WEP Phase 2 / J-PMV — launcher constraint registry + 10 archetype
        # models. Required so the WASM `attachLauncher` binding's
        # `launcher_registry().create(id, cfg)` resolves (kept in sync with
        # the jihad_core_flight launcher source list).
        src/sim/launchers/registry.cpp
        src/sim/launchers/launcher_registrations.cpp
        src/sim/launchers/free_body_launcher.cpp
        src/sim/launchers/rail_launcher.cpp
        src/sim/launchers/tube_launcher.cpp
        src/sim/launchers/soft_launch_tube_launcher.cpp
        src/sim/launchers/canister_vls_launcher.cpp
        src/sim/launchers/silo_launcher.cpp
        src/sim/launchers/tel_launcher.cpp
        src/sim/launchers/tower_launcher.cpp
        src/sim/launchers/aircraft_pylon_launcher.cpp
        src/sim/launchers/aircraft_rail_launcher.cpp
        src/dynamics/atmosphere.cpp
        src/dynamics/propulsion.cpp
        src/dynamics/actuator.cpp
        src/dynamics/mass_properties.cpp
        src/dynamics/aerodynamics.cpp
        src/dynamics/flight_phase.cpp
        src/dynamics/earth_model.cpp
        src/dynamics/equations_of_motion.cpp
        # Dynamics models the Simulator + AerodynamicsModel pull in transitively
        # (added since the last WASM build — kept in sync with simulator.cpp deps).
        src/dynamics/high_mach_aero.cpp
        src/dynamics/thermal_model.cpp
        src/dynamics/ablation_model.cpp
        src/dynamics/structural_model.cpp
        src/dynamics/spin_stabilization.cpp
        src/dynamics/cold_gas_rcs.cpp
        # J-R7.35.7 — dynamics models simulator.cpp gained deps on since the
        # last WASM build (kept in sync with simulator.cpp's link set).
        src/dynamics/pogo_oscillation.cpp
        src/dynamics/fin_loss.cpp
        src/dynamics/separated_body_dynamics.cpp
        src/dynamics/plume_impingement_model.cpp
        src/dynamics/tumble_dynamics.cpp

        # ---- Fault-injection managers (J-FAULT.* — wired into simulator) -
        src/sim/fault_injection/actuator_faults/actuator_fault_manager.cpp
        src/sim/fault_injection/comms_faults/comms_fault_manager.cpp
        src/sim/fault_injection/engine_faults/engine_fault_manager.cpp
        src/sim/fault_injection/environment_faults/environment_fault_manager.cpp
        src/sim/fault_injection/fcs_faults/fcs_fault_manager.cpp
        src/sim/fault_injection/power_faults/power_fault_manager.cpp

        # ---- Math primitives the runtime depends on ---------------------
        src/math/quaternion.cpp
        src/math/quaternion_state.cpp
        src/math/geodesy.cpp
        src/math/gravity.cpp

        # ---- J-GS.1.8 scaffold — 2-D Mach × altitude gain schedulers ----
        # Embind block in wasm_bindings.cpp links these in via
        # `EMSCRIPTEN_BINDINGS(jihad_gain_schedule)`. The actual emcmake
        # compile step is deferred (see MOCK_DEBT::gain-schedule-wasm-binding-deferred);
        # listing the sources here keeps the future close-the-loop session a
        # single `emcmake cmake -B build-wasm -DJIHAD_BUILD_WASM=ON` step.
        src/gnc/lqr_error.cpp
        src/gnc/lqr_scheduler_2d.cpp
        src/gnc/three_loop_scheduler.cpp
        src/gnc/hinf_scheduler.cpp
    )
    target_include_directories(jihad_core_wasm PRIVATE
        ${CMAKE_CURRENT_SOURCE_DIR}/include
        ${CMAKE_CURRENT_BINARY_DIR}/generated
    )
    # Keep DAL project warnings fatal without applying them to vendored
    # header-only dependencies.  Emscripten's FetchContent targets otherwise
    # expose Eigen/nlohmann via ordinary -I paths, so -Werror=old-style-cast
    # diagnoses third-party implementation details and prevents a clean WASM
    # rebuild after a source-fingerprint mismatch.
    target_include_directories(jihad_core_wasm SYSTEM PRIVATE
        $<TARGET_PROPERTY:Eigen3::Eigen,INTERFACE_INCLUDE_DIRECTORIES>
        $<TARGET_PROPERTY:nlohmann_json::nlohmann_json,INTERFACE_INCLUDE_DIRECTORIES>
    )
    # Eigen is header-only — only the include path matters; no link needed.
    # nlohmann_json is likewise header-only but its include path must be
    # propagated for wasm_sim_bindings.cpp's attachLauncher cfg-JSON parse
    # (J-WEP Phase 2) to find <nlohmann/json.hpp> under Emscripten.
    target_link_libraries(jihad_core_wasm PRIVATE Eigen3::Eigen nlohmann_json::nlohmann_json)
    set_target_properties(jihad_core_wasm PROPERTIES
        OUTPUT_NAME "jihad_core"
    )
    target_compile_options(jihad_core_wasm PRIVATE
        -O3
        # All 4 AGENTS.md §2 determinism flags — match the x86 ground-truth +
        # aarch64 + firmware so the WASM axis is bit-identical (R2 4-axis parity).
        # J-FIX-AUDIT-2026-06-29 (Finding #16). Emscripten is Clang-based; all 4
        # are honoured. Belt-and-suspenders with the global add_compile_options
        # above (this PRIVATE block re-states them on the WASM target so the
        # parity contract is visible at the target definition).
        -ffp-contract=off
        -fno-fast-math
        -fno-associative-math
        -frounding-math
    )
    target_link_options(jihad_core_wasm PRIVATE
        "-O3"
        "--bind"                                # Embind
        "-sMODULARIZE=1"                        # ES module wrapper
        "-sEXPORT_ES6=1"
        "-sENVIRONMENT=web,node"               # web: composer UI; node: parity tests
        "-sALLOW_MEMORY_GROWTH=1"
        "-sINITIAL_MEMORY=16777216"             # 16 MB initial heap
        "-sMAXIMUM_MEMORY=134217728"            # 128 MB hard cap
        "-sEXPORT_NAME=jihadCore"
        "-sFILESYSTEM=0"                        # no fs shim → smaller bundle
        "-sNO_EXIT_RUNTIME=1"
        "-sASSERTIONS=0"
        "--no-entry"
    )

    message(STATUS "WASM target: jihad_core.{wasm,js} → ${CMAKE_BINARY_DIR}")
endif()

# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------
if(JIHAD_BUILD_TESTS)
    enable_testing()
    add_subdirectory(tests)
endif()

# ---------------------------------------------------------------------------
# Host-side apps (apps/) — each owns a local CMakeLists.txt (per §6.1
# "local, not root"). None are part of the flight binary: every entry
# point is `// CATEGORY: design_only`. jihad_core is an INTERFACE target
# that already propagates the public include dirs, so the per-app files
# only add_executable + link. parity_runner / fleet_runner / bridge_daemon
# always build on the host so the native ↔ WASM parity and fleet smoke
# tests can spawn them from ${CMAKE_BINARY_DIR}. The Embind (WASM) tree skips
# all of them.
# ---------------------------------------------------------------------------
# These host executables (CATEGORY: design_only) link jihad_core and use
# host-only facilities (std::thread, iostream, filesystem). They build for
# the host and Emscripten skips them; the bare-metal `mcu` profile
# (Generic) must skip them too — apps/bridge_daemon pulls in BridgeDaemon's
# std::thread which has no arm-none-eabi <thread> (bridge-audit F2).
if(NOT CMAKE_SYSTEM_NAME STREQUAL "Emscripten" AND
   NOT CMAKE_SYSTEM_NAME STREQUAL "Generic")
    add_subdirectory(${CMAKE_CURRENT_SOURCE_DIR}/../apps/parity_runner
                     ${CMAKE_BINARY_DIR}/apps/parity_runner)
    add_subdirectory(${CMAKE_CURRENT_SOURCE_DIR}/../apps/fleet_runner
                     ${CMAKE_BINARY_DIR}/apps/fleet_runner)
    add_subdirectory(${CMAKE_CURRENT_SOURCE_DIR}/../apps/bridge_daemon
                     ${CMAKE_BINARY_DIR}/apps/bridge_daemon)
endif()

# ---------------------------------------------------------------------------
# Status report
# ---------------------------------------------------------------------------
message(STATUS "------------- jihad_core_cpp configuration -------------")
message(STATUS "Build type      : ${CMAKE_BUILD_TYPE}")
message(STATUS "C++ standard    : ${CMAKE_CXX_STANDARD}")
message(STATUS "Tests           : ${JIHAD_BUILD_TESTS}")
message(STATUS "pybind11 module : ${JIHAD_BUILD_PYBIND}")
message(STATUS "WASM target     : ${JIHAD_BUILD_WASM}")
message(STATUS "--------------------------------------------------------")
