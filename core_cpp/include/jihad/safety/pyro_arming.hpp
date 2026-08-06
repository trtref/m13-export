// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential

// core_cpp/include/jihad/safety/pyro_arming.hpp
// @req SR-PYR-ARM-001 @req SR-PYR-ARM-002 @req SR-PYR-ARM-003 @req SR-PYR-ARM-004
//
// J-R2.5.3 — Pyro Arming Controller (JIHAD side, DAL-B clean-room).
//
// Layered ABOVE `pyro_controller.hpp`. The controller asks
// `pyro_controller.fire()` for an actual pulse; the arming controller
// produces the *launch-authority token* that pyro_controller requires
// to leave `Armed → ReadyToFire`. Without this token, fire() refuses.
//
// Three orthogonal interlocks must ALL be satisfied (AND-gate):
//
//   1. Physical arming key inserted (hardware GPIO sample, debounced
//      by the IArmingKey driver before reaching us).
//   2. Countdown active and at T-0 within the fire window.
//   3. Two-person signature satisfied — operators A and B have signed,
//      both signatures fresh, operator_ids distinct (SR-OPS-001).
//
// SCOPE NOTE — this arming controller runs on the flight computer before
// launch and is driven by the operator console + range-safety panel. It has
// no in-flight termination path or authority.
//
// MIRRORS the architecture of `pyro_controller.hpp`:
//   * pure-LOGIC layer (host-testable, no MMIO, all `noexcept`):
//       - validate_arming_config()
//       - is_signature_fresh()
//       - evaluate_two_person()
//       - classify_countdown()
//       - evaluate_arming()
//   * MANAGER class (PyroArmingController) wraps the pluggable key
//     driver + audit sink and tracks countdown / signature state.

#pragma once

#include <atomic>
#include <cstdint>

namespace jihad::safety {

// ─────────────────────────────────────────────────────────────────────
// Types
// ─────────────────────────────────────────────────────────────────────

// Countdown lifecycle.  Single-shot: once `Aborted` or `Expired`, the
// only escape is `reset()`.
// CLOSED-ENUM (Rule #24): adding CountdownState requires:
//   - to_string() below + pyro_arming.cpp state machine + 8 consuming files
//   - DAL A reviewer pass (countdown drives pyro firing authorization)
// Rationale: 5 states cover full countdown lifecycle (Idle→Active→AtT0→terminal).
enum class CountdownState : uint8_t {
    Idle    = 0,   // not started
    Active  = 1,   // T_remaining > fire_window_us
    AtT0    = 2,   // |now - t_zero| <= fire_window_us  (fire-eligible)
    Aborted = 3,   // operator hit abort (sticky)
    Expired = 4,   // now > t_zero + fire_window_us  (sticky)
};

constexpr const char* to_string(CountdownState s) noexcept {
    switch (s) {
        case CountdownState::Idle:    return "Idle";
        case CountdownState::Active:  return "Active";
        case CountdownState::AtT0:    return "AtT0";
        case CountdownState::Aborted: return "Aborted";
        case CountdownState::Expired: return "Expired";
    }
    return "?";
}

// Refusal codes — every distinct way arming can fail.
// CLOSED-ENUM (Rule #24): adding ArmingRefusalCode requires:
//   - pyro_arming.cpp check_arming_preconditions() + audit log formatting
//   - DAL A reviewer pass (refusal codes are safety-critical audit trail)
// Rationale: 10 codes cover all arming precondition failures per SR-OPS-001.
enum class ArmingRefusalCode : uint8_t {
    None                  = 0,
    KeyNotInserted        = 1,   // physical key OFF
    CountdownIdle         = 2,   // start_countdown() never called
    CountdownAborted      = 3,
    CountdownExpired      = 4,   // past t_zero + fire_window
    NotAtT0               = 5,   // countdown active but not yet at T-0
    OperatorAMissing      = 6,
    OperatorBMissing      = 7,
    OperatorsNotDistinct  = 8,   // same operator_id (SR-OPS-001 violation)
    SignatureStaleA       = 9,
    SignatureStaleB       = 10,
    AlreadyAuthorized     = 11,  // sticky one-shot guard
    ConfigInvalid         = 12,
    ZeroOperatorId        = 13,  // 0 is sentinel for "absent"
};

// One operator signature.  `operator_id == 0` is reserved as "absent".
struct OperatorSignature {
    uint32_t operator_id  = 0;
    uint64_t signed_at_us = 0;
    bool     present      = false;
};

// Configuration.  Sane defaults:
//   * countdown bounded between 5 s (sanity floor) and 10 min (sanity
//     ceiling) — operators outside this range usually mean a bug.
//   * fire window 2 s either side of T-0.
//   * signatures stale after 60 s — long enough for two operators to
//     coordinate, short enough that a stale sig never authorizes.
//   * two-person rule enforced by default; the `allow_same_operator`
//     escape hatch is for unit-tests only and must be FALSE in flight.
struct ArmingConfig {
    uint64_t countdown_min_us       = 5'000'000;       // 5 s
    uint64_t countdown_max_us       = 600'000'000;     // 10 min
    uint64_t fire_window_us         = 2'000'000;       // 2 s either side of T-0
    uint64_t signature_max_age_us   = 60'000'000;      // 60 s
    bool     allow_same_operator    = false;           // DEFAULT: SR-OPS-001
};

struct ArmingStats {
    uint32_t arm_attempts          = 0;
    uint32_t arm_authorized        = 0;
    uint32_t arm_refused           = 0;
    uint32_t countdown_starts      = 0;
    uint32_t countdown_aborts      = 0;
    ArmingRefusalCode last_refusal = ArmingRefusalCode::None;
    CountdownState    last_state   = CountdownState::Idle;
};

// ─────────────────────────────────────────────────────────────────────
// Pluggable interfaces
// ─────────────────────────────────────────────────────────────────────

class IArmingKey {
public:
    virtual ~IArmingKey() = default;
    // True iff the physical arming key is in the ARMED position.
    // The driver is responsible for debouncing; we sample once per
    // try_authorize() call.
    virtual bool is_inserted() noexcept = 0;
};

class IArmingAuditSink {
public:
    virtual ~IArmingAuditSink() = default;
    virtual void on_countdown_start(uint64_t at_us, uint64_t t_zero_us) noexcept = 0;
    virtual void on_countdown_abort(uint64_t at_us) noexcept = 0;
    virtual void on_signature      (uint64_t at_us, uint32_t operator_id,
                                     char which /* 'A' | 'B' */) noexcept = 0;
    virtual void on_arm_attempt    (uint64_t at_us, ArmingRefusalCode result) noexcept = 0;
};

// ─────────────────────────────────────────────────────────────────────
// Pure-LOGIC primitives
// @req SR-PYR-ARM-001
// ─────────────────────────────────────────────────────────────────────

[[nodiscard]] bool validate_arming_config(const ArmingConfig& c) noexcept;

// Signature is fresh iff (present && operator_id != 0 && now - signed_at_us
// <= signature_max_age_us). Past-dated signatures (signed_at_us > now_us)
// are treated as fresh (clock jitter tolerance).
[[nodiscard]] bool is_signature_fresh(const OperatorSignature& sig,
                                       uint64_t                 now_us,
                                       const ArmingConfig&      c) noexcept;

// Two-person rule.  Returns `None` on success; otherwise the most
// specific refusal reason.  Order of checks is fixed:
//   1. A present?
//   2. B present?
//   3. A operator_id != 0?
//   4. B operator_id != 0?
//   5. A fresh?
//   6. B fresh?
//   7. distinct ids? (unless allow_same_operator)
[[nodiscard]] ArmingRefusalCode evaluate_two_person(const OperatorSignature& a,
                                                     const OperatorSignature& b,
                                                     uint64_t                 now_us,
                                                     const ArmingConfig&      c) noexcept;

// Map (started_at, t_zero, aborted, now) → CountdownState.
// `t_zero_us == 0` ⇒ Idle (not started or post-reset).  We do not use
// `started_at_us == 0` as a sentinel because `now_us == 0` is a legal
// wall-clock value (early-boot tests).  start_countdown() validates
// `t_zero_us > now_us` so a stored t_zero is always > 0.
// `aborted` overrides everything except Idle (still produces Aborted).
[[nodiscard]] CountdownState classify_countdown(uint64_t            started_at_us,
                                                  uint64_t            t_zero_us,
                                                  uint64_t            now_us,
                                                  bool                aborted,
                                                  const ArmingConfig& c) noexcept;

// Top-level arming gate aggregates all primitives.
struct ArmingInputs {
    bool                key_inserted              = false;
    OperatorSignature   operator_a                {};
    OperatorSignature   operator_b                {};
    uint64_t            countdown_started_at_us   = 0;
    uint64_t            countdown_t_zero_us       = 0;
    bool                countdown_aborted         = false;
    bool                already_authorized        = false;
    uint64_t            now_us                    = 0;
};

// Returns `None` ⇒ caller may forward `now_us` to
// `PyroController::mark_launch_authority(now_us)`. Otherwise the most
// specific refusal reason.  Order of checks (matters for MCDC):
//   1. AlreadyAuthorized   (sticky one-shot)
//   2. KeyNotInserted
//   3. Countdown classification (Idle/Aborted/Expired/NotAtT0)
//   4. Two-person rule
[[nodiscard]] ArmingRefusalCode evaluate_arming(const ArmingInputs& in,
                                                  const ArmingConfig& c) noexcept;

// ─────────────────────────────────────────────────────────────────────
// MANAGER — PyroArmingController.
// @req SR-PYR-ARM-002 (state machine)
// @req SR-PYR-ARM-003 (countdown lifecycle)
// @req SR-PYR-ARM-004 (two-person rule)
// ─────────────────────────────────────────────────────────────────────

class PyroArmingController {
public:
    PyroArmingController() noexcept = default;

    // Bind config + dependencies.  Returns false if config invalid OR
    // key driver is null.  Audit sink may be null (unit tests).
    bool initialize(const ArmingConfig& cfg,
                     IArmingKey*         key,
                     IArmingAuditSink*   audit) noexcept;

    // Begin the countdown.  `t_zero_us` is the absolute wall-clock T-0
    // instant (NOT duration).  Returns false if:
    //   - not initialized
    //   - already authorized (sticky)
    //   - countdown already active and not aborted
    //   - (t_zero_us - now_us) outside [countdown_min_us, countdown_max_us]
    bool start_countdown(uint64_t now_us, uint64_t t_zero_us) noexcept;

    // Operator-issued abort.  Sticky until reset().  Idempotent.
    void abort_countdown(uint64_t now_us) noexcept;

    // Record signature from operator A.  Returns false if:
    //   - not initialized
    //   - operator_id == 0
    //   - already authorized (sticky)
    bool sign_a(uint64_t now_us, uint32_t operator_id) noexcept;

    // Same for operator B.
    bool sign_b(uint64_t now_us, uint32_t operator_id) noexcept;

    // Top-level: try to authorize the launch.  Samples the physical key
    // via driver, evaluates countdown, evaluates two-person rule.
    // Returns `None` on success — sets the sticky `authorized_` latch.
    // Subsequent calls return `AlreadyAuthorized` until reset().
    ArmingRefusalCode try_authorize(uint64_t now_us) noexcept;

    // Telemetry — all `const noexcept`, lock-free.
    CountdownState     countdown_state(uint64_t now_us) const noexcept;
    bool               is_authorized() const noexcept;
    bool               is_countdown_aborted() const noexcept;
    ArmingStats        stats() const noexcept;
    OperatorSignature  signature_a() const noexcept;
    OperatorSignature  signature_b() const noexcept;

    // Reset — clears countdown, signatures, authorized flag, counters.
    // Used after a fired pyro pulse to allow a new arming cycle (test-
    // only path; flight code does not reset post-fire).
    void reset() noexcept;

private:
    void   record_refusal_(ArmingRefusalCode r) noexcept;

    ArmingConfig         cfg_         {};
    IArmingKey*          key_         = nullptr;
    IArmingAuditSink*    audit_       = nullptr;

    std::atomic<bool>    initialized_         {false};
    std::atomic<bool>    authorized_          {false};
    std::atomic<bool>    countdown_aborted_   {false};

    std::atomic<uint64_t> countdown_started_at_us_ {0};
    std::atomic<uint64_t> countdown_t_zero_us_     {0};

    // Operator signatures.  Updated by sign_a / sign_b only — always on
    // the operator-console thread, never from the GNC tick.  Reads in
    // try_authorize() race-free w.r.t. each other (same thread).
    OperatorSignature   sig_a_ {};
    OperatorSignature   sig_b_ {};

    std::atomic<uint32_t> arm_attempts_      {0};
    std::atomic<uint32_t> arm_authorized_    {0};
    std::atomic<uint32_t> arm_refused_       {0};
    std::atomic<uint32_t> countdown_starts_  {0};
    std::atomic<uint32_t> countdown_aborts_  {0};
    std::atomic<uint8_t>  last_refusal_      {0};
    std::atomic<uint8_t>  last_state_        {0};
};

}  // namespace jihad::safety
