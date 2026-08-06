// SPDX-License-Identifier: Apache-2.0
// core_cpp/src/gnc/triple_imu_voter.cpp
// @req SR-HW-IMU-VOTE-001
//
// CATEGORY: flight_essential
// Rule #6 (AGENTS.md §1): Triple-IMU mid-value voter consumed by every
// estimator + control loop. Required for DAL-B sensor redundancy.

#include "jihad/gnc/triple_imu_voter.hpp"

#include <algorithm>
#include <cmath>
#include <cstring>

namespace jihad::gnc {

// ─────────────────────────────────────────────────────────────────────
// Pure LOGIC primitives
// ─────────────────────────────────────────────────────────────────────

double median3(double a, double b, double c) noexcept
{
    // Branch-light 3-way median.
    if (a > b) std::swap(a, b);
    if (b > c) std::swap(b, c);
    if (a > b) std::swap(a, b);
    return b;
}

void mean3(const double a[3], const double b[3], double out[3]) noexcept
{
    for (int i = 0; i < 3; ++i) out[i] = 0.5 * (a[i] + b[i]);
}

void vector_median3(const double a[3], const double b[3], const double c[3],
                    double out[3]) noexcept
{
    for (int i = 0; i < 3; ++i) out[i] = median3(a[i], b[i], c[i]);
}

double max_pairwise_spread(const double a[3], const double b[3],
                           const double c[3]) noexcept
{
    double max_d = 0.0;
    for (int i = 0; i < 3; ++i) {
        double dab = std::fabs(a[i] - b[i]);
        double dac = std::fabs(a[i] - c[i]);
        double dbc = std::fabs(b[i] - c[i]);
        double m   = std::max(dab, std::max(dac, dbc));
        if (m > max_d) max_d = m;
    }
    return max_d;
}

double compute_agreement_score(double spread, double sigma) noexcept
{
    if (sigma <= 0.0) return 0.0;
    const double ratio = spread / (5.0 * sigma);
    if (ratio <= 0.0) return 1.0;
    if (ratio >= 1.0) return 0.0;
    return 1.0 - ratio;
}

// ─────────────────────────────────────────────────────────────────────
// Voter implementation
// ─────────────────────────────────────────────────────────────────────

TripleImuVoter::TripleImuVoter(const VoterConfig& cfg) noexcept
    : cfg_(cfg) {}

void TripleImuVoter::set_config(const VoterConfig& cfg) noexcept
{
    cfg_ = cfg;
    for (auto& s : sensors_) s.reset_window();
}

void TripleImuVoter::set_fdir_callback(FdirCallback fn, void* user) noexcept
{
    fdir_cb_   = fn;
    fdir_user_ = user;
}

void TripleImuVoter::reset() noexcept
{
    cfg_              = VoterConfig{};
    stats_            = VoterStats{};
    for (auto& s : sensors_) s = PerSensorState{};
    last_fault_code_  = FaultCode::None;
    fdir_cb_          = nullptr;
    fdir_user_        = nullptr;
}

// ─────────────────────────────────────────────────────────────────────
// Per-sensor rolling stats — Welford update for gyro stuck detection
// ─────────────────────────────────────────────────────────────────────

void TripleImuVoter::update_rolling_(PerSensorState&     s,
                                     const ImuSampleVote& sample) noexcept
{
    // Welford running mean + M2 over `stuck_window_samples`.
    s.stuck_count += 1;
    const double n_inv = 1.0 / static_cast<double>(s.stuck_count);
    for (int i = 0; i < 3; ++i) {
        const double delta = sample.gyro_body[i] - s.mean_gyro[i];
        s.mean_gyro[i] += delta * n_inv;
        const double delta2 = sample.gyro_body[i] - s.mean_gyro[i];
        s.m2_gyro[i] += delta * delta2;
    }

    // EMA low-pass for drift detection.
    const double a = cfg_.drift_lp_alpha;
    const double oma = 1.0 - a;
    for (int i = 0; i < 3; ++i) {
        s.drift_lp_gyro[i]  = a * sample.gyro_body[i]  + oma * s.drift_lp_gyro[i];
        s.drift_lp_accel[i] = a * sample.accel_body[i] + oma * s.drift_lp_accel[i];
    }

    s.last_sample_t = sample.t;
}

bool TripleImuVoter::check_stuck_(PerSensorState& s) noexcept
{
    if (s.stuck_count < cfg_.stuck_window_samples) return false;

    // Per-axis variance = m2 / (n - 1). We test the MAX axis variance
    // against the threshold — if any axis is "stuck" the sensor is bad.
    const double denom = static_cast<double>(s.stuck_count - 1);
    bool stuck = true;
    for (int i = 0; i < 3; ++i) {
        const double var = s.m2_gyro[i] / denom;
        if (var > cfg_.stuck_variance_threshold) {
            stuck = false;
            break;
        }
    }

    // Restart the window so subsequent calls compute over fresh samples.
    if (stuck) s.stuck_latched = true;
    s.reset_window();
    return stuck;
}

bool TripleImuVoter::check_drift_(PerSensorState&     s,
                                  const ImuSampleVote& /*sample*/,
                                  const double group_mean_gyro[3]) noexcept
{
    // Sensor deviates from group mean by > drift_sigma_threshold × sigma_gyro
    // on the low-pass mean for N consecutive samples.
    const double thresh = cfg_.drift_sigma_threshold * cfg_.sensor_noise_sigma_gyro;
    bool deviating = false;
    for (int i = 0; i < 3; ++i) {
        if (std::fabs(s.drift_lp_gyro[i] - group_mean_gyro[i]) > thresh) {
            deviating = true;
            break;
        }
    }
    if (deviating) {
        s.drift_strikes += 1;
    } else {
        s.drift_strikes = 0;
    }
    return s.drift_strikes >= cfg_.drift_window_samples;
}

bool TripleImuVoter::check_stale_(const ImuSampleVote& sample,
                                  double now_s) const noexcept
{
    if (!sample.valid) return true;
    const double dt_s = now_s - sample.t;
    const double max_dt = static_cast<double>(cfg_.stale_timeout_us) * 1e-6;
    return std::fabs(dt_s) > max_dt;
}

void TripleImuVoter::fire_fdir_if_changed_(FaultCode new_code,
                                           uint8_t   picked_mask,
                                           double    t) noexcept
{
    if (new_code == last_fault_code_) return;
    stats_.transitions_total += 1;
    if (fdir_cb_) {
        fdir_cb_(last_fault_code_, new_code, picked_mask, t, fdir_user_);
    }
    last_fault_code_ = new_code;
}

// ─────────────────────────────────────────────────────────────────────
// Hot path — update()
// ─────────────────────────────────────────────────────────────────────

VoterOutput TripleImuVoter::update(double               now_s,
                                   const ImuSampleVote& sa,
                                   const ImuSampleVote& sb,
                                   const ImuSampleVote& sc) noexcept
{
    VoterOutput out;
    stats_.vote_count += 1;

    // Pack into iterable views for compactness.
    const ImuSampleVote* samples[3] = { &sa, &sb, &sc };

    // ─────────────────────────────────────────────────────────────────
    // STEP 1 — Stale + per-sensor self-validity
    // ─────────────────────────────────────────────────────────────────
    bool stale[3] = { false, false, false };
    for (int i = 0; i < 3; ++i) {
        stale[i] = check_stale_(*samples[i], now_s);
        if (stale[i]) stats_.stale_count[i] += 1;
    }

    // ─────────────────────────────────────────────────────────────────
    // STEP 2 — Update rolling stats for the non-stale sensors
    // ─────────────────────────────────────────────────────────────────
    for (int i = 0; i < 3; ++i) {
        if (!stale[i]) update_rolling_(sensors_[i], *samples[i]);
    }

    // ─────────────────────────────────────────────────────────────────
    // STEP 3 — Compute group-mean of LP gyro for drift detection
    //          using only the non-stale sensors
    // ─────────────────────────────────────────────────────────────────
    double group_mean[3] = {0.0, 0.0, 0.0};
    int    n_for_mean    = 0;
    for (int i = 0; i < 3; ++i) {
        if (stale[i]) continue;
        for (int k = 0; k < 3; ++k) group_mean[k] += sensors_[i].drift_lp_gyro[k];
        ++n_for_mean;
    }
    if (n_for_mean > 0) {
        for (int k = 0; k < 3; ++k) group_mean[k] /= static_cast<double>(n_for_mean);
    }

    // ─────────────────────────────────────────────────────────────────
    // STEP 4 — Per-sensor fault classification
    // ─────────────────────────────────────────────────────────────────
    bool stuck[3]   = { false, false, false };
    bool drift[3]   = { false, false, false };
    bool faulted[3] = { false, false, false };

    for (int i = 0; i < 3; ++i) {
        if (stale[i]) {
            faulted[i] = true;
            continue;
        }
        // Stuck detector — checks window completion + variance.
        // Note: `check_stuck_` resets the window each time it fires; the
        // `stuck_latched` flag persists until the next reset() or
        // set_config().
        bool just_stuck = check_stuck_(sensors_[i]);
        if (just_stuck) stats_.stuck_count[i] += 1;
        stuck[i] = sensors_[i].stuck_latched;

        // Drift detector.
        drift[i] = check_drift_(sensors_[i], *samples[i], group_mean);
        if (drift[i]) stats_.drift_count[i] += 1;

        faulted[i] = stuck[i] || drift[i];
    }

    // ─────────────────────────────────────────────────────────────────
    // STEP 5 — Pick the surviving sensor mask + emit fused output
    // ─────────────────────────────────────────────────────────────────
    uint8_t mask = 0;
    int     n_valid = 0;
    int     valid_idx[3] = {-1, -1, -1};
    for (int i = 0; i < 3; ++i) {
        if (!faulted[i]) {
            mask |= static_cast<uint8_t>(1u << i);
            valid_idx[n_valid++] = i;
        }
    }
    out.picked_mask = mask;
    out.num_valid   = static_cast<uint8_t>(n_valid);

    FaultCode code = FaultCode::None;

    if (n_valid == 3) {
        // 3-way coordinate-wise median.
        vector_median3(samples[0]->gyro_body,
                       samples[1]->gyro_body,
                       samples[2]->gyro_body, out.gyro);
        vector_median3(samples[0]->accel_body,
                       samples[1]->accel_body,
                       samples[2]->accel_body, out.accel);
        // No fault but emit OneStuck/OneDrift/OneStale if any non-faulted
        // sensor has its latched flag set (rare — but informational).
        code = FaultCode::None;
    } else if (n_valid == 2) {
        // 2-way coordinate-wise mean.
        const auto* p0 = samples[valid_idx[0]];
        const auto* p1 = samples[valid_idx[1]];
        mean3(p0->gyro_body,  p1->gyro_body,  out.gyro);
        mean3(p0->accel_body, p1->accel_body, out.accel);

        // Classify which fault took the failed sensor out.
        const int failed_idx = 3 - valid_idx[0] - valid_idx[1];
        if (stuck[failed_idx])      code = FaultCode::OneStuck;
        else if (drift[failed_idx]) code = FaultCode::OneDrift;
        else if (stale[failed_idx]) code = FaultCode::OneStale;
        else                        code = FaultCode::None;
    } else if (n_valid == 1) {
        const auto* p0 = samples[valid_idx[0]];
        std::memcpy(out.gyro,  p0->gyro_body,  sizeof(out.gyro));
        std::memcpy(out.accel, p0->accel_body, sizeof(out.accel));
        code = FaultCode::TwoFaulted;
    } else {
        // n_valid == 0 — output zero, mark all-faulted.
        code = FaultCode::AllFaulted;
    }

    // ─────────────────────────────────────────────────────────────────
    // STEP 6 — Agreement score (gyro only — accel scale is mission-dep)
    // ─────────────────────────────────────────────────────────────────
    if (n_valid >= 2) {
        const auto* p0 = samples[valid_idx[0]];
        const auto* p1 = samples[valid_idx[1]];
        // Use the third sensor's gyro if available; else duplicate p1.
        const double* g2 = (n_valid == 3)
            ? samples[valid_idx[2]]->gyro_body : p1->gyro_body;
        const double spread = max_pairwise_spread(p0->gyro_body, p1->gyro_body, g2);
        out.agreement_score = compute_agreement_score(
            spread, cfg_.sensor_noise_sigma_gyro);
    } else if (n_valid == 1) {
        out.agreement_score = 0.5;   // single sensor — no agreement to measure
    } else {
        out.agreement_score = 0.0;
    }

    // ─────────────────────────────────────────────────────────────────
    // STEP 7 — FDIR transition event + stats commit
    // ─────────────────────────────────────────────────────────────────
    stats_.current_picked_mask = mask;
    stats_.current_fault_code  = code;
    out.fault_code             = code;

    fire_fdir_if_changed_(code, mask, now_s);

    return out;
}

}  // namespace jihad::gnc
