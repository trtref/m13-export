// SPDX-License-Identifier: Apache-2.0
// core_cpp/src/safety/pyro_controller.cpp
// @req SR-HW-IGNITER-001
//
// CATEGORY: flight_essential
// Rule #6 (AGENTS.md §1): DAL-A pyro fire controller — paired with
// pyro_arming.cpp, ships in every flight binary. MCDC-gated (J-R2.5.5).

#include "jihad/safety/pyro_controller.hpp"

namespace jihad::safety {

// ─────────────────────────────────────────────────────────────────────
// Pure-LOGIC primitives.
// ─────────────────────────────────────────────────────────────────────

bool validate_pyro_config(const PyroConfig& c) noexcept {
    if (c.fire_pulse_min_us == 0) return false;
    if (c.fire_pulse_max_us < c.fire_pulse_min_us) return false;
    if (c.fire_pulse_max_us > 1'000'000) return false;       // 1 s ceiling
    if (c.continuity_lo_milliohms == 0) return false;
    if (c.continuity_hi_milliohms <= c.continuity_lo_milliohms) return false;
    if (c.auth_max_age_us == 0) return false;
    return true;
}

bool evaluate_interlock_vote(const InterlockVote& v) noexcept {
    // 3-of-3 — every line must vote TRUE.
    return v.arm_switch && v.double_vote && v.shorting_plug;
}

bool classify_continuity(const ContinuityReading& r,
                         const PyroConfig&        c) noexcept {
    if (!r.in_range) return false;
    return r.resistance_milliohms >= c.continuity_lo_milliohms
        && r.resistance_milliohms <= c.continuity_hi_milliohms;
}

FireRefusalCode is_fire_authorized(const FireAuthInputs& in,
                                   const PyroConfig&     c) noexcept {
    if (!in.armed)              return FireRefusalCode::NotArmed;
    if (!in.interlock_ok)       return FireRefusalCode::InterlockVoteFailed;
    if (!in.launch_auth_ok)     return FireRefusalCode::LaunchAuthorityMissing;
    if (!in.continuity_ok)      return FireRefusalCode::ContinuityFault;
    if (!in.not_already_fired)  return FireRefusalCode::AlreadyFired;
    // Authorization staleness — protects against late-arriving fire.
    if (in.now_us > in.auth_granted_at_us &&
        (in.now_us - in.auth_granted_at_us) > c.auth_max_age_us) {
        return FireRefusalCode::StaleAuthorization;
    }
    return FireRefusalCode::None;
}

uint32_t compute_min_fire_pulse_us(uint32_t          requested_us,
                                   const PyroConfig& c) noexcept {
    if (requested_us < c.fire_pulse_min_us) return c.fire_pulse_min_us;
    if (requested_us > c.fire_pulse_max_us) return c.fire_pulse_max_us;
    return requested_us;
}

// ─────────────────────────────────────────────────────────────────────
// MANAGER.
// ─────────────────────────────────────────────────────────────────────

bool PyroController::initialize(const PyroConfig& cfg,
                                IPyroDriver*      driver,
                                IPyroAuditSink*   audit) noexcept {
    if (driver == nullptr) return false;
    if (!validate_pyro_config(cfg)) return false;
    cfg_     = cfg;
    driver_  = driver;
    audit_   = audit;            // audit may be null in unit tests

    arm_count_.store(0, std::memory_order_relaxed);
    fire_count_.store(0, std::memory_order_relaxed);
    fire_refused_count_.store(0, std::memory_order_relaxed);
    continuity_failures_.store(0, std::memory_order_relaxed);
    interlock_breaks_.store(0, std::memory_order_relaxed);
    last_refusal_.store(static_cast<uint8_t>(FireRefusalCode::None),
                        std::memory_order_relaxed);
    fired_.store(false, std::memory_order_relaxed);
    continuity_ok_.store(false, std::memory_order_relaxed);
    auth_granted_at_us_.store(0, std::memory_order_relaxed);

    driver_->drive_safe();
    set_state_(PyroState::Safed);
    initialized_.store(true, std::memory_order_release);
    return true;
}

bool PyroController::arm(uint64_t now_us) noexcept {
    if (!initialized_.load(std::memory_order_acquire)) return false;
    if (fired_.load(std::memory_order_acquire)) {
        // Cannot re-arm after fire without explicit reset().
        return false;
    }

    const auto vote = driver_->read_interlock();
    if (!evaluate_interlock_vote(vote)) {
        interlock_breaks_.fetch_add(1, std::memory_order_relaxed);
        // Stay Safed.
        if (current_state() == PyroState::Armed) {
            // Lost the vote while armed — drop to Safed.
            set_state_(PyroState::Safed);
        }
        return false;
    }

    set_state_(PyroState::Armed);
    arm_count_.fetch_add(1, std::memory_order_relaxed);
    if (audit_) audit_->on_arm(now_us, vote);
    return true;
}

void PyroController::disarm(uint64_t /*now_us*/) noexcept {
    if (!initialized_.load(std::memory_order_acquire)) return;
    driver_->drive_safe();
    continuity_ok_.store(false, std::memory_order_relaxed);
    set_state_(PyroState::Safed);
}

bool PyroController::check_continuity(uint64_t /*now_us*/) noexcept {
    if (!initialized_.load(std::memory_order_acquire)) return false;
    if (current_state() != PyroState::Armed) return false;
    set_state_(PyroState::Continuity);
    const auto reading = driver_->run_continuity_check();
    const bool ok = classify_continuity(reading, cfg_);
    continuity_ok_.store(ok, std::memory_order_release);
    if (!ok) {
        continuity_failures_.fetch_add(1, std::memory_order_relaxed);
        set_state_(PyroState::Fault);
        return false;
    }
    set_state_(PyroState::Armed);
    return true;
}

void PyroController::mark_launch_authority(uint64_t now_us) noexcept {
    auth_granted_at_us_.store(now_us, std::memory_order_release);
}

FireRefusalCode PyroController::fire(uint64_t now_us,
                                     uint32_t requested_pulse_us) noexcept {
    if (!initialized_.load(std::memory_order_acquire)) {
        return FireRefusalCode::ConfigInvalid;
    }
    if (fired_.load(std::memory_order_acquire)) {
        last_refusal_.store(static_cast<uint8_t>(FireRefusalCode::AlreadyFired),
                            std::memory_order_relaxed);
        fire_refused_count_.fetch_add(1, std::memory_order_relaxed);
        if (audit_) audit_->on_fire_attempt(now_us, FireRefusalCode::AlreadyFired);
        return FireRefusalCode::AlreadyFired;
    }

    const auto vote = driver_->read_interlock();
    const bool armed       = current_state() == PyroState::Armed;
    const bool interlock   = evaluate_interlock_vote(vote);
    const auto auth_at_us  = auth_granted_at_us_.load(std::memory_order_acquire);

    FireAuthInputs in;
    in.armed             = armed;
    in.interlock_ok      = interlock;
    in.launch_auth_ok    = auth_at_us != 0;
    in.continuity_ok     = continuity_ok_.load(std::memory_order_acquire);
    in.not_already_fired = !fired_.load(std::memory_order_acquire);
    in.now_us            = now_us;
    in.auth_granted_at_us = auth_at_us;

    const auto refusal = is_fire_authorized(in, cfg_);
    if (refusal != FireRefusalCode::None) {
        last_refusal_.store(static_cast<uint8_t>(refusal),
                            std::memory_order_relaxed);
        fire_refused_count_.fetch_add(1, std::memory_order_relaxed);
        if (audit_) audit_->on_fire_attempt(now_us, refusal);
        return refusal;
    }

    // Authorized — pulse the COTS driver.
    set_state_(PyroState::Firing);
    const auto pulse_us = compute_min_fire_pulse_us(requested_pulse_us, cfg_);
    const bool ok = driver_->fire_pulse(pulse_us);

    // Always drive safe after fire pulse, regardless of success.
    driver_->drive_safe();

    if (!ok) {
        set_state_(PyroState::Fault);
        last_refusal_.store(static_cast<uint8_t>(FireRefusalCode::VendorDriverFault),
                            std::memory_order_relaxed);
        fire_refused_count_.fetch_add(1, std::memory_order_relaxed);
        if (audit_) audit_->on_fire_attempt(now_us, FireRefusalCode::VendorDriverFault);
        return FireRefusalCode::VendorDriverFault;
    }

    fired_.store(true, std::memory_order_release);
    fire_count_.fetch_add(1, std::memory_order_relaxed);
    set_state_(PyroState::Fired);
    last_refusal_.store(static_cast<uint8_t>(FireRefusalCode::None),
                        std::memory_order_relaxed);
    if (audit_) audit_->on_fire_success(now_us, pulse_us);
    return FireRefusalCode::None;
}

PyroState PyroController::current_state() const noexcept {
    return static_cast<PyroState>(state_.load(std::memory_order_acquire));
}

PyroStats PyroController::stats() const noexcept {
    PyroStats s;
    s.arm_count           = arm_count_.load(std::memory_order_acquire);
    s.fire_count          = fire_count_.load(std::memory_order_acquire);
    s.fire_refused_count  = fire_refused_count_.load(std::memory_order_acquire);
    s.continuity_failures = continuity_failures_.load(std::memory_order_acquire);
    s.interlock_breaks    = interlock_breaks_.load(std::memory_order_acquire);
    s.last_refusal        = static_cast<FireRefusalCode>(
        last_refusal_.load(std::memory_order_acquire));
    s.last_state          = current_state();
    return s;
}

bool PyroController::is_armed() const noexcept {
    return current_state() == PyroState::Armed;
}

bool PyroController::is_fired() const noexcept {
    return fired_.load(std::memory_order_acquire);
}

void PyroController::reset() noexcept {
    if (driver_ != nullptr) driver_->drive_safe();
    fired_.store(false, std::memory_order_relaxed);
    continuity_ok_.store(false, std::memory_order_relaxed);
    auth_granted_at_us_.store(0, std::memory_order_relaxed);
    arm_count_.store(0, std::memory_order_relaxed);
    fire_count_.store(0, std::memory_order_relaxed);
    fire_refused_count_.store(0, std::memory_order_relaxed);
    continuity_failures_.store(0, std::memory_order_relaxed);
    interlock_breaks_.store(0, std::memory_order_relaxed);
    last_refusal_.store(static_cast<uint8_t>(FireRefusalCode::None),
                        std::memory_order_relaxed);
    set_state_(PyroState::Safed);
}

void PyroController::set_state_(PyroState s) noexcept {
    state_.store(static_cast<uint8_t>(s), std::memory_order_release);
}

}  // namespace jihad::safety
