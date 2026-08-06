/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// @req SR-NAV-MHT-001 SR-NAV-MHT-002 SR-NAV-MHT-003 SR-NAV-MHT-004
// CATEGORY: flight_optional

// jihad/gnc/mht_tracker.hpp — R3.5.4 Multiple-Hypothesis Tracker.
//
// Multi-target tracker that resolves ambiguous measurement-to-track
// assignment by maintaining several alternative hypotheses per step.
// Each hypothesis is a candidate assignment of the current scan's
// measurements to the set of currently-confirmed or tentative tracks
// (plus "new track" and "false alarm" options). Hypotheses are scored
// via their measurement likelihoods, normalised into posterior
// probabilities, and pruned to stay within a configurable budget.
//
// Design notes
// ------------
//   * Track state = constant-velocity 3D point (position + velocity,
//     6 states). Sensor model is position-only (3 observations per
//     detection) for the first cut — matches seeker range/az/el
//     after conversion to Cartesian. Extending to richer state or
//     polar measurements is a followup.
//   * Scoring follows the Log-Likelihood-Ratio form standard in
//     Blackman's text: the innovation gets a Mahalanobis cost, plus
//     log-normalisation terms for clutter density λ and detection
//     probability Pd. A cap on the Mahalanobis gate prevents
//     unlikely associations from being explored at all.
//   * Hypothesis pruning = (i) drop hypotheses below
//     ``prob_prune_threshold``; (ii) if more than ``max_hypotheses``
//     remain, keep only the top N by probability (N-scan pruning).
//   * Track confirmation = M-of-N logic on hits since birth; tracks
//     that fall below the confirmation threshold in a confirmed state
//     are deleted after ``delete_after_misses`` consecutive misses.
//
// Reference: Blackman, "Multiple Hypothesis Tracking for Multiple
//            Target Tracking", IEEE A&E Systems Magazine (2004).

#pragma once

#include "jihad/common/types.hpp"

#include <Eigen/Core>
#include <cstdint>
#include <memory>
#include <vector>

namespace jihad::gnc {

// ---------------------------------------------------------------------------
// Measurement — one Cartesian position observation at time t.
// ---------------------------------------------------------------------------
struct MhtMeasurement {
    Scalar t = 0.0;
    Eigen::Matrix<Scalar, 3, 1> pos = Eigen::Matrix<Scalar, 3, 1>::Zero();
    Eigen::Matrix<Scalar, 3, 3> covariance =
        Eigen::Matrix<Scalar, 3, 3>::Identity();
    int32_t sensor_id = 0;  // optional: caller-defined origin tag
};

// ---------------------------------------------------------------------------
// Track — one constant-velocity 6-state estimate (pos, vel in R³).
// ---------------------------------------------------------------------------
// CLOSED-ENUM (Rule #24): adding TrackStatus requires:
//   - mht_tracker.cpp lifecycle transitions (confirm / delete branches)
//   - test_mht_tracker.cpp + guidance consumer policy (only Confirmed
//     tracks are usable for guidance)
//   - DAL B reviewer pass (track promotion / demotion = guidance-input gate)
// Rationale: 3 states cover the standard MHT track lifecycle (Reid 1979,
// Blackman & Popoli 1999) — Tentative (collecting evidence), Confirmed
// (usable for guidance), Deleted (purge pending). A new value would
// require a new lifecycle stage (e.g. "Suspended") with bespoke
// promotion / demotion rules.
enum class TrackStatus : int {
    Tentative = 0,  // below confirmation threshold
    Confirmed = 1,  // above confirmation threshold (usable for guidance)
    Deleted   = 2,  // scheduled for deletion; kept briefly for logging
};

struct MhtTrack {
    int64_t id = -1;                   // stable identifier across scans
    TrackStatus status = TrackStatus::Tentative;

    // State: [px, py, pz, vx, vy, vz].
    Eigen::Matrix<Scalar, 6, 1> state = Eigen::Matrix<Scalar, 6, 1>::Zero();
    Eigen::Matrix<Scalar, 6, 6> covariance =
        Eigen::Matrix<Scalar, 6, 6>::Identity();

    // Book-keeping.
    Scalar last_update_t = 0.0;
    int hits = 0;
    int misses = 0;
    int age_scans = 0;  // number of scans since birth
};

// ---------------------------------------------------------------------------
// Hypothesis — one global assignment of the current scan's measurements
// to the track set (+ new-track and false-alarm options).
// ---------------------------------------------------------------------------
struct MhtHypothesis {
    // Log-likelihood score (unnormalised). Higher = more likely.
    Scalar score = 0.0;
    // Posterior probability after normalisation across hypotheses (0..1).
    Scalar probability = 0.0;

    // One track per entry. Deep-copied so hypotheses evolve independently.
    std::vector<MhtTrack> tracks;
};

// ---------------------------------------------------------------------------
// Configuration
// ---------------------------------------------------------------------------
struct MhtConfig {
    // Pruning
    int    max_hypotheses        = 16;     // upper bound per scan (N-scan cap)
    Scalar prob_prune_threshold  = 1e-4;   // drop hypotheses below this prob

    // Gating
    Scalar gate_chi2             = 16.266; // χ²(3, 0.999) = 16.266 for pos-only
    Scalar pd                    = 0.9;    // detection probability
    Scalar clutter_density       = 1e-6;   // λ, false-alarms per unit volume

    // Track management
    int    confirm_hits          = 3;      // hits required to move Tentative→Confirmed
    int    confirm_within_scans  = 5;      // denominator for the M/N rule
    int    delete_after_misses   = 3;      // consecutive misses before delete

    // Dynamics (constant-velocity model)
    Scalar process_accel_sigma   = 1.0;    // m/s² — acceleration white noise

    // Initial covariance for newly-born tracks.
    Scalar init_pos_sigma        = 100.0;  // m
    Scalar init_vel_sigma        = 50.0;   // m/s
};

// ---------------------------------------------------------------------------
// MultipleHypothesisTracker
// ---------------------------------------------------------------------------
class MultipleHypothesisTracker {
   public:
    explicit MultipleHypothesisTracker(MhtConfig cfg = {});

    // Feed a batch of measurements captured at the same timestamp.
    // `t` is the scan timestamp (used to drive track predict).
    void step(Scalar t, const std::vector<MhtMeasurement>& measurements);

    // Accessors — always return the most-probable hypothesis / tracks.
    const MhtHypothesis&           best_hypothesis() const;
    std::vector<MhtTrack>          confirmed_tracks() const;
    const std::vector<MhtHypothesis>& hypotheses() const noexcept {
        return hypotheses_;
    }

    // Diagnostic counters (for telemetry / tests).
    int64_t next_track_id() const noexcept { return next_id_; }
    int    scans_processed() const noexcept { return scans_processed_; }
    int    pruned_last_scan() const noexcept { return pruned_last_scan_; }
    // Rule #12 / Rule #13: count of adversarial measurements dropped at the
    // step() boundary (non-finite position or covariance). A non-zero value
    // means a poisoned radar/seeker return was discarded instead of corrupting
    // the hypothesis scores + track state. Cumulative; reset by reset().
    int64_t rejected_measurements() const noexcept {
        return rejected_measurements_;
    }

    // Reset — drop all tracks and hypotheses.
    void reset();

    const MhtConfig& config() const noexcept { return cfg_; }

   private:
    // Internal steps.
    void predict_all_(Scalar new_t);
    void generate_and_score_hypotheses_(
        Scalar t,
        const std::vector<MhtMeasurement>& meas);
    void prune_hypotheses_();
    void update_track_books_();

    // Single-hypothesis measurement update and birth.
    static void kf_update_(
        MhtTrack& track,
        const MhtMeasurement& z,
        const MhtConfig& cfg);
    static MhtTrack birth_track_(
        int64_t new_id,
        Scalar t,
        const MhtMeasurement& z,
        const MhtConfig& cfg);

    MhtConfig cfg_;
    std::vector<MhtHypothesis> hypotheses_;
    int64_t next_id_ = 1;
    int scans_processed_ = 0;
    int pruned_last_scan_ = 0;
    int64_t rejected_measurements_ = 0;  // Rule #12 — adversarial inputs dropped
    Scalar last_t_ = 0.0;
    bool have_last_t_ = false;
};

}  // namespace jihad::gnc
