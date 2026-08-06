/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential

// core_cpp/include/jihad/safety/pyro_controller.hpp
// @req SR-HW-IGNITER-001
//
// Sprint 7 — Pyro Controller (JIHAD side, DAL-B).
//
// JIHAD does NOT implement the pyro hardware. It commands a COTS pyro
// driver (e.g. Featherweight Pyro Computer) over Pixhawk AUX pins.
// The DAL-A no-spurious-ignition guarantee is inherited from the COTS
// vendor cert; JIHAD's responsibility is the LOGIC + sequencing layer:
//
//   1. Refuse `fire` commands unless every interlock is satisfied.
//   2. Implement a 3-of-3 voted GPIO interlock (arm_switch +
//      double_vote + shorting_plug per SR-DRV-007).
//   3. Continuity check before fire.
//   4. Timestamp every arm/fire command for the audit chain.
//
// Architecture mirrors stack_guard / brownout_monitor:
//   * pure-LOGIC layer (host-testable, no MMIO):
//       - validate_pyro_config()
//       - evaluate_interlock_vote()
//       - classify_continuity()
//       - is_fire_authorized()
//       - compute_min_fire_pulse_us()
//   * MANAGER class (PyroController) wraps the pluggable driver.

#pragma once

#include <atomic>
#include <cstdint>

namespace jihad::safety {

// ─────────────────────────────────────────────────────────────────────
// Types
// ─────────────────────────────────────────────────────────────────────

// CLOSED-ENUM (Rule #24): adding PyroState requires:
//   - pyro_controller.cpp state machine transitions (every state pair)
//   - test_pyro_controller.cpp + MC/DC coverage matrix (Rule #29 essential)
//   - pyro_arming.hpp::CountdownState mirroring (related state machine)
//   - DAL A reviewer pass — PYRO IS DAL A (irreversible safety-critical
//     action; mis-fire = launch failure or worse)
//   - audit-log stable values; renumber = breaking change
// Rationale: 7 states cover the canonical pyro lifecycle (Safed →
// Armed → Continuity → ReadyToFire → Firing → Fired + Fault sink).
// State machine is REQ-fixed by SR-PYRO/SR-OPS chain. A new value =
// new safety-state requiring SR + reviewer signoff.
enum class PyroState : uint8_t {
    Safed         = 0,   // power off, GPIO low, fire forbidden
    Armed         = 1,   // arm switch closed + 3-of-3 vote OK
    Continuity    = 2,   // continuity check in progress
    ReadyToFire   = 3,   // armed + continuity OK + auth granted
    Firing        = 4,   // fire pulse active (≤ pulse_max_us)
    Fired         = 5,   // post-fire (sticky until reset)
    Fault         = 6,   // interlock break / continuity fail / vendor fault
};

// CLOSED-ENUM (Rule #24): adding FireRefusalCode requires:
//   - pyro_controller.cpp refusal branch + diagnostic name table
//   - test_pyro_controller.cpp + audit-log telemetry consumer
//   - DAL A reviewer pass — operator-visible refusal reason on a DAL A
//     safety-critical path; audit-log stable values; renumber = breaking
// Rationale: 9 refusal codes cover the complete pyro-firing veto
// taxonomy (NotArmed / interlock-fail / auth-missing / continuity-fail /
// already-fired / vendor-fault / stale-auth / config-invalid / None).
// Each code maps to a specific operator-actionable failure. A new
// value = new safety check with SR + diagnostic copy.
enum class FireRefusalCode : uint8_t {
    None                       = 0,
    NotArmed                   = 1,   // arm_switch open
    InterlockVoteFailed        = 2,   // 3-of-3 GPIO mismatch
    LaunchAuthorityMissing     = 3,   // SR-OPS-001 chain not satisfied
    ContinuityFault            = 4,   // load not detected
    AlreadyFired               = 5,   // sticky guard
    VendorDriverFault          = 6,
    StaleAuthorization         = 7,   // auth expired (> 30 s)
    ConfigInvalid              = 8,
};

// 3-of-3 GPIO interlock vote — captured by the driver each cycle.
struct InterlockVote {
    bool arm_switch     = false;   // physical arm switch
    bool double_vote    = false;   // independent confirmation GPIO
    bool shorting_plug  = false;   // shorting plug removed (line OPEN = true)
};

// Continuity classification result.
struct ContinuityReading {
    uint32_t resistance_milliohms = 0;
    bool     in_range             = false;   // within [low, high]
};

struct PyroConfig {
    // Pulse width window for the COTS driver. Vendor data sheets
    // typically say 50-100 ms; we cap at 250 ms to bound the worst
    // case before the watchdog catches a stuck-on fire pin.
    uint32_t fire_pulse_min_us       = 50'000;
    uint32_t fire_pulse_max_us       = 250'000;
    // Continuity expected resistance — typical e-match: 0.5..2.0 Ω.
    uint32_t continuity_lo_milliohms = 200;
    uint32_t continuity_hi_milliohms = 5000;
    // Authorization staleness window (microseconds).
    uint64_t auth_max_age_us         = 30'000'000;
};

struct PyroStats {
    uint32_t arm_count           = 0;
    uint32_t fire_count          = 0;
    uint32_t fire_refused_count  = 0;
    uint32_t continuity_failures = 0;
    uint32_t interlock_breaks    = 0;
    FireRefusalCode last_refusal = FireRefusalCode::None;
    PyroState       last_state   = PyroState::Safed;
};

// ─────────────────────────────────────────────────────────────────────
// Pluggable driver interfaces
// ─────────────────────────────────────────────────────────────────────

class IPyroDriver {
public:
    virtual ~IPyroDriver() = default;

    // Read the 3 interlock GPIO lines. ISR-safe.
    virtual InterlockVote read_interlock() noexcept = 0;

    // Trigger a continuity check. Returns the resistance reading.
    virtual ContinuityReading run_continuity_check() noexcept = 0;

    // Drive the fire pin HIGH for `pulse_us` microseconds, then LOW.
    // Returns true if the COTS pyro driver acknowledged the pulse,
    // false on vendor fault. Blocking (worst case = pulse_max_us).
    virtual bool fire_pulse(uint32_t pulse_us) noexcept = 0;

    // Drive all output pins to safe (LOW) state. Idempotent.
    virtual void drive_safe() noexcept = 0;
};

// Audit chain hook — pure-LOGIC tests use a mock; flight code wires
// the JSONL append. Single-line, no allocations on the hot path.
class IPyroAuditSink {
public:
    virtual ~IPyroAuditSink() = default;
    virtual void on_arm(uint64_t now_us, const InterlockVote& vote) noexcept = 0;
    virtual void on_fire_attempt(uint64_t now_us, FireRefusalCode reason) noexcept = 0;
    virtual void on_fire_success(uint64_t now_us, uint32_t pulse_us) noexcept = 0;
};

// ─────────────────────────────────────────────────────────────────────
// Pure-LOGIC primitives
// @req SR-HW-IGNITER-001 (a-d)
// ─────────────────────────────────────────────────────────────────────

[[nodiscard]] bool validate_pyro_config(const PyroConfig& c) noexcept;

// 3-of-3 vote: ALL three lines must read TRUE for arm. This is the
// SR-DRV-007 interlock; any single faulty line vetoes the arm.
[[nodiscard]] bool evaluate_interlock_vote(const InterlockVote& v) noexcept;

// Resistance window check.
[[nodiscard]] bool classify_continuity(const ContinuityReading& r,
                                       const PyroConfig&        c) noexcept;

// Top-level authorization gate. ANY false → not authorized.
struct FireAuthInputs {
    bool             armed              = false;
    bool             interlock_ok       = false;
    bool             launch_auth_ok     = false;
    bool             continuity_ok      = false;
    bool             not_already_fired  = true;
    uint64_t         now_us             = 0;
    uint64_t         auth_granted_at_us = 0;
};
[[nodiscard]] FireRefusalCode is_fire_authorized(const FireAuthInputs& in,
                                                 const PyroConfig&     c) noexcept;

// Clamp a requested pulse width into [min, max].
[[nodiscard]] uint32_t compute_min_fire_pulse_us(uint32_t requested_us,
                                                 const PyroConfig& c) noexcept;

// ─────────────────────────────────────────────────────────────────────
// MANAGER — PyroController.
// @req SR-HW-IGNITER-001 (e-g)
// ─────────────────────────────────────────────────────────────────────

class PyroController {
public:
    PyroController() noexcept = default;

    // Configure + bind drivers. Returns false if config invalid or
    // driver is null. Drives pyro pins to Safe before returning.
    bool initialize(const PyroConfig& cfg,
                    IPyroDriver*      driver,
                    IPyroAuditSink*   audit) noexcept;

    // Operator pushed the arm switch / GS sent the arm command.
    // Validates the 3-of-3 vote, transitions Safed→Armed if OK.
    // Returns true on successful arm.
    bool arm(uint64_t now_us) noexcept;

    // Disarm — Safed regardless of source. Idempotent.
    void disarm(uint64_t now_us) noexcept;

    // Run the continuity check. State must be Armed.
    bool check_continuity(uint64_t now_us) noexcept;

    // Record that the launch-authority chain (SR-OPS-001) was
    // satisfied at `now_us`. Authorization stales after auth_max_age_us.
    void mark_launch_authority(uint64_t now_us) noexcept;

    // Fire command — returns FireRefusalCode::None on success,
    // otherwise the specific refusal reason. The pulse width is
    // clamped via compute_min_fire_pulse_us().
    FireRefusalCode fire(uint64_t now_us, uint32_t requested_pulse_us) noexcept;

    // Telemetry
    PyroState   current_state() const noexcept;
    PyroStats   stats() const noexcept;
    bool        is_armed() const noexcept;
    bool        is_fired() const noexcept;

    // Reset (test-only) — clears Fired + counters, returns to Safed.
    void reset() noexcept;

private:
    void set_state_(PyroState s) noexcept;

    PyroConfig                   cfg_         {};
    IPyroDriver*                 driver_      = nullptr;
    IPyroAuditSink*              audit_       = nullptr;

    std::atomic<uint8_t>         state_       {static_cast<uint8_t>(PyroState::Safed)};
    std::atomic<bool>            initialized_ {false};
    std::atomic<bool>            fired_       {false};
    std::atomic<bool>            continuity_ok_ {false};
    std::atomic<uint64_t>        auth_granted_at_us_ {0};

    std::atomic<uint32_t>        arm_count_           {0};
    std::atomic<uint32_t>        fire_count_          {0};
    std::atomic<uint32_t>        fire_refused_count_  {0};
    std::atomic<uint32_t>        continuity_failures_ {0};
    std::atomic<uint32_t>        interlock_breaks_    {0};
    std::atomic<uint8_t>         last_refusal_        {0};
};

}  // namespace jihad::safety
