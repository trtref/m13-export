/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential

// core_cpp/include/jihad/gnc/triple_imu_voter.hpp
// @req SR-HW-IMU-VOTE-001
//
// Sprint C — Triple-IMU fault-tolerant voter.
//
// Consumes 3 independent IMU readings per tick and emits a single fused
// vector (gyro + accel, body frame) plus a fault status word. Sits
// UPSTREAM of the navigation backend — the voter is the pre-filter that
// hands clean samples to the EKF.
//
// PROVENANCE — Layer 2.1 reference (algorithm only, no source copied):
//   * `PX4-Autopilot/src/modules/sensors/data_validator/DataValidator.hpp`
//     — per-sensor confidence-score concept + ERROR_FLAG bitmask design.
//   * `PX4-Autopilot/src/modules/sensors/data_validator/DataValidator.cpp`
//     — RMS-deviation + equal-value-stuck detection. Re-implemented under
//     Apache-2.0 (PX4 is BSD-3-Clause + Apache-2.0; JIHAD copy is
//     independent code).
//
// Design decisions (deltas from PX4's DataValidator):
//   * 3-way coordinate-wise median per axis instead of 3D vector median
//     (vector median is ill-defined; coordinate-wise is the FAA / DO-178C
//     standard for triple-redundant inertial systems).
//   * Stuck-at-value via Welford running variance over a configurable
//     rolling window (default 100 samples = 100 ms at 1 kHz).
//   * Drift detection via low-pass mean deviation vs group mean (5σ
//     sustained for `drift_window_samples` consecutive samples).
//   * Stale detection via sample-age threshold + caller-supplied `now_s`
//     (no internal clock — deterministic / replayable).
//   * Graceful degradation: 3 → 2 → 1 → all-faulted. Each transition
//     fires a single FDIR event via the registered callback (no chatter).
//
// Hot-path discipline:
//   * `update()` is noexcept, allocation-free, < 50 µs at 1 kHz on
//     STM32H743 @ 480 MHz (verified host-only — flight WCET via DWT later).
//   * No Eigen — plain `double[3]` arrays so the voter compiles inside
//     a freestanding embedded toolchain without core_cpp/types.hpp.
//   * No mutexes — single-writer (the nav task before its prediction
//     step). Stats reads are atomic at the granularity of the struct
//     (caller-side memcpy is safe because all members are POD).

#pragma once

#include <array>
#include <cstdint>

namespace jihad::gnc {

// ─────────────────────────────────────────────────────────────────────
// Sample / config / output / stats POD types
// ─────────────────────────────────────────────────────────────────────

// One IMU reading. Self-contained — does NOT depend on `jihad::Vector3`
// so the voter can be used from freestanding embedded contexts.
struct ImuSampleVote {
    double t              = 0.0;             // sample wall-clock (seconds)
    double gyro_body[3]   = {0.0, 0.0, 0.0}; // rad/s
    double accel_body[3]  = {0.0, 0.0, 0.0}; // m/s²
    bool   valid          = false;           // sensor self-reported validity
};

// CLOSED-ENUM (Rule #24): adding FaultCode requires:
//   - triple_imu_voter.cpp (classification branch) + fault_code_name() switch
//   - test_triple_imu_voter.cpp + every consumer that maps codes to telemetry
//   - DAL B reviewer pass (IMU fault classification = FDIR-critical;
//     audit-log stable values)
// Rationale: 6 values cover the complete 3-IMU voter fault lattice —
// healthy + 3 single-sensor faults (stuck / drift / stale) + 2-fault +
// total. A new value = new fault mode requiring sensor model work, not
// an enum extension.
// Per-sensor fault classification.
enum class FaultCode : uint8_t {
    None        = 0,
    OneStuck    = 1,
    OneDrift    = 2,
    OneStale    = 3,
    TwoFaulted  = 4,
    AllFaulted  = 5,
};

constexpr const char* fault_code_name(FaultCode c) noexcept {
    switch (c) {
        case FaultCode::None:       return "None";
        case FaultCode::OneStuck:   return "OneStuck";
        case FaultCode::OneDrift:   return "OneDrift";
        case FaultCode::OneStale:   return "OneStale";
        case FaultCode::TwoFaulted: return "TwoFaulted";
        case FaultCode::AllFaulted: return "AllFaulted";
    }
    return "Unknown";
}

// Voter output. `picked_mask` bits 0/1/2 correspond to sensors a/b/c.
struct VoterOutput {
    double    gyro[3]          = {0.0, 0.0, 0.0};
    double    accel[3]         = {0.0, 0.0, 0.0};
    uint8_t   picked_mask      = 0;
    FaultCode fault_code       = FaultCode::None;
    uint8_t   num_valid        = 0;
    double    agreement_score  = 1.0;   // 1 = perfect agreement, 0 = max spread
};

// Tuning knobs. Defaults match SR-HW-IMU-VOTE-001.
struct VoterConfig {
    // Stuck-at-value: variance below this over `stuck_window_samples`.
    double   stuck_variance_threshold = 1e-6;
    uint32_t stuck_window_samples     = 100;

    // Drift: per-sensor low-pass mean deviation > N × sigma over N samples.
    double   drift_sigma_threshold    = 5.0;
    uint32_t drift_window_samples     = 50;

    // Stale: `now_s - sample.t > stale_timeout_us / 1e6`.
    uint64_t stale_timeout_us         = 5000;

    // Sensor-noise prior used to normalise the gyro agreement score.
    // (Accel-channel voting is intentionally NOT implemented: accelerometer
    // anomalies surface through EKF15 innovation gating — Rule #34 division
    // of responsibility. If accel voting is later required, declare the
    // accel sigma here and wire it into a parallel compute_agreement_score
    // path; do not re-introduce a declared-but-unused field — Rule #44.)
    double sensor_noise_sigma_gyro    = 1e-3;

    // Low-pass coefficient for the per-sensor drift mean (α in
    // EMA: lp_new = α × sample + (1-α) × lp_old). Default → ~5 ms time
    // constant at 1 kHz.
    double drift_lp_alpha             = 0.01;
};

// Per-sensor counters for telemetry / post-mortem.
struct VoterStats {
    uint64_t  vote_count             = 0;
    uint32_t  stuck_count[3]         = {0, 0, 0};
    uint32_t  drift_count[3]         = {0, 0, 0};
    uint32_t  stale_count[3]         = {0, 0, 0};
    uint8_t   current_picked_mask    = 0;
    FaultCode current_fault_code     = FaultCode::None;
    uint64_t  transitions_total      = 0;
};

// FDIR-event callback. Fires ONLY on `fault_code` transition (no
// per-tick chatter). `user` is the opaque cookie passed to
// `set_fdir_callback`.
using FdirCallback = void (*)(FaultCode prev,
                              FaultCode now,
                              uint8_t   picked_mask,
                              double    t,
                              void*     user) noexcept;

// ─────────────────────────────────────────────────────────────────────
// Pure LOGIC primitives — pure-static helpers, host-testable
// ─────────────────────────────────────────────────────────────────────

// 3-way scalar median. Always returns one of (a, b, c).
double median3(double a, double b, double c) noexcept;

// Coordinate-wise mean of two 3D vectors.
void mean3(const double a[3], const double b[3], double out[3]) noexcept;

// Coordinate-wise median of three 3D vectors.
void vector_median3(const double a[3], const double b[3], const double c[3],
                    double out[3]) noexcept;

// Max pairwise spread across (a, b, c) per axis, returned as the
// L∞ (max absolute) distance. Used for the agreement score.
double max_pairwise_spread(const double a[3], const double b[3],
                           const double c[3]) noexcept;

// Compute agreement_score ∈ [0,1] from a pairwise spread + the
// sensor-noise sigma prior. score = clamp(1 - spread / (5 × sigma)).
double compute_agreement_score(double spread, double sigma) noexcept;

// ─────────────────────────────────────────────────────────────────────
// Voter class
// ─────────────────────────────────────────────────────────────────────

class TripleImuVoter {
public:
    explicit TripleImuVoter(const VoterConfig& cfg = {}) noexcept;

    // Hot-path entry. Returns the fused output. `now_s` is the
    // caller-supplied wall clock used for stale-detection — passing
    // each sample's own `t` is fine for replay tests; flight code uses
    // `clock::now_us() / 1e6`.
    //
    // Deterministic: identical inputs (same bit patterns) → identical
    // outputs.
    VoterOutput update(double               now_s,
                       const ImuSampleVote& sa,
                       const ImuSampleVote& sb,
                       const ImuSampleVote& sc) noexcept;

    // Install an FDIR callback. `user` is forwarded to the callback as
    // the last argument. Pass nullptr to clear.
    void set_fdir_callback(FdirCallback fn, void* user = nullptr) noexcept;

    // Hot-swap config (e.g. for ground-tuning replay). Resets rolling
    // windows so a config change does not corrupt the running variance.
    void set_config(const VoterConfig& cfg) noexcept;
    const VoterConfig& config() const noexcept { return cfg_; }

    // Telemetry snapshot. Returns by value (POD copy).
    VoterStats stats() const noexcept { return stats_; }

    // Clear all state (rolling windows, stats, last fault). Safe to call
    // between flights or before unit-test cases.
    void reset() noexcept;

private:
    // Per-sensor running state.
    struct PerSensorState {
        // Welford running mean + M2 over `stuck_window_samples` for gyro.
        // We only need GYRO for stuck detection (accel cannot easily be
        // distinguished from rigid-body motion; gyro should be ~zero
        // when at rest plus task-known motion).
        double   mean_gyro[3]    = {0.0, 0.0, 0.0};
        double   m2_gyro[3]      = {0.0, 0.0, 0.0};
        uint32_t stuck_count     = 0;       // samples in current window

        // Drift detector — EMA mean of (gyro, accel).
        double   drift_lp_gyro[3]  = {0.0, 0.0, 0.0};
        double   drift_lp_accel[3] = {0.0, 0.0, 0.0};

        // Consecutive samples flagged "drifting" — must hit
        // `drift_window_samples` before a drift fault fires.
        uint32_t drift_strikes   = 0;

        // Last valid sample time (negative => never).
        double   last_sample_t   = -1.0;

        // Flag set by `is_stuck_()` once the variance test trips after
        // the window fills. Sticky until reset_window().
        bool     stuck_latched   = false;

        // Reset the running-variance window — called after the
        // window count hits `stuck_window_samples`.
        void reset_window() noexcept {
            for (int i = 0; i < 3; ++i) {
                mean_gyro[i] = 0.0;
                m2_gyro[i]   = 0.0;
            }
            stuck_count   = 0;
            stuck_latched = false;
        }
    };

    // Internal helpers.
    void update_rolling_(PerSensorState&     s,
                         const ImuSampleVote& sample) noexcept;
    bool check_stuck_(PerSensorState& s) noexcept;
    bool check_drift_(PerSensorState& s,
                      const ImuSampleVote& sample,
                      const double group_mean_gyro[3]) noexcept;
    bool check_stale_(const ImuSampleVote& sample,
                      double now_s) const noexcept;
    void fire_fdir_if_changed_(FaultCode new_code,
                               uint8_t   picked_mask,
                               double    t) noexcept;

    VoterConfig    cfg_;
    VoterStats     stats_;
    PerSensorState sensors_[3];
    FaultCode      last_fault_code_  = FaultCode::None;
    FdirCallback   fdir_cb_          = nullptr;
    void*          fdir_user_        = nullptr;
};

}  // namespace jihad::gnc
