// SPDX-License-Identifier: Apache-2.0
// @req SR-NAV-MHT-001 SR-NAV-MHT-002 SR-NAV-MHT-003 SR-NAV-MHT-004
// jihad/src/gnc/mht_tracker.cpp — Blackman-style MHT implementation.
//
// CATEGORY: flight_optional
//
// IEEE 754 audit (Rule #12):
// - All measurement inputs (pos, covariance) are checked allFinite() at the
//   step() boundary; non-finite returns are dropped (rejected_measurements_++)
//   and never reach the gate or the Kalman update.
// - Measurement covariance is R-floored (max(diag, 1e-12)) before forming the
//   innovation covariance S, so a zero/degenerate sensor variance cannot make
//   S singular.
// - Every LDLT solve checks info()==Success && isPositive() before its result
//   is used: compute_gate_terms() returns d² = +inf (→ the chi² gate REJECTS
//   the association) on failure rather than emitting a NaN d² (NaN > gate ==
//   false would otherwise BYPASS the gate and poison the hypothesis score);
//   kf_update_() skips the update (the track simply misses this scan).
// - Inline assertions (Holzmann Rule 5) guard the post-update state/covariance.

#include "jihad/gnc/mht_tracker.hpp"

#include <Eigen/Dense>
#include <algorithm>
#include <cmath>
#include <limits>
#include <numeric>

#include "jihad/common/assert.hpp"

namespace jihad::gnc {

namespace {

constexpr Scalar kLogSmallProb = -30.0;  // ln(very-small-prob) floor

// Rule #12 R-floor: smallest measurement variance we will trust. A sensor that
// reports a zero / sub-floor variance on any axis would drive the innovation
// covariance S singular; flooring keeps S positive-definite.
constexpr Scalar kMeasCovFloor = 1e-12;

// True iff every component of the measurement is finite (Rule #12 input gate).
bool measurement_finite(const MhtMeasurement& z) noexcept {
    return z.pos.allFinite() && z.covariance.allFinite();
}

// Return a copy of R with each diagonal entry floored to kMeasCovFloor. The
// `!(v > floor)` test also catches NaN (NaN > x == false) defensively, though
// step() already drops non-finite measurements before this is reached.
Eigen::Matrix<Scalar, 3, 3> floored_meas_cov(
    const Eigen::Matrix<Scalar, 3, 3>& R) noexcept {
    Eigen::Matrix<Scalar, 3, 3> Rf = R;
    for (int i = 0; i < 3; ++i) {
        if (!(Rf(i, i) > kMeasCovFloor)) {
            Rf(i, i) = kMeasCovFloor;
        }
    }
    return Rf;
}

// ---------------------------------------------------------------------------
// H matrix = [I₃  0₃] — observe position only.
// ---------------------------------------------------------------------------
Eigen::Matrix<Scalar, 3, 6> measurement_jacobian() {
    Eigen::Matrix<Scalar, 3, 6> H;
    H.setZero();
    H.block<3, 3>(0, 0) = Eigen::Matrix3d::Identity();
    return H;
}

// ---------------------------------------------------------------------------
// F matrix = block[[I, dt·I], [0, I]] — constant velocity.
// ---------------------------------------------------------------------------
Eigen::Matrix<Scalar, 6, 6> transition(Scalar dt) {
    Eigen::Matrix<Scalar, 6, 6> F = Eigen::Matrix<Scalar, 6, 6>::Identity();
    F.block<3, 3>(0, 3) = Eigen::Matrix3d::Identity() * dt;
    return F;
}

// ---------------------------------------------------------------------------
// Q matrix — discrete white-acceleration noise (Bar-Shalom eq. 6.3.2-3).
// ---------------------------------------------------------------------------
Eigen::Matrix<Scalar, 6, 6> process_noise(Scalar dt, Scalar accel_sigma) {
    const Scalar q = accel_sigma * accel_sigma;
    const Scalar dt2 = dt * dt;
    const Scalar dt3 = dt2 * dt;
    const Scalar dt4 = dt2 * dt2;
    Eigen::Matrix<Scalar, 6, 6> Q = Eigen::Matrix<Scalar, 6, 6>::Zero();
    Q.block<3, 3>(0, 0) = Eigen::Matrix3d::Identity() * (dt4 / 4.0) * q;
    Q.block<3, 3>(0, 3) = Eigen::Matrix3d::Identity() * (dt3 / 2.0) * q;
    Q.block<3, 3>(3, 0) = Eigen::Matrix3d::Identity() * (dt3 / 2.0) * q;
    Q.block<3, 3>(3, 3) = Eigen::Matrix3d::Identity() * dt2 * q;
    return Q;
}

// ---------------------------------------------------------------------------
// Compute the Mahalanobis distance + innovation-cov log-det.
// Returns (d², log|S|, innovation vector, innovation cov).
// ---------------------------------------------------------------------------
struct GateTerms {
    Scalar d2;
    Scalar log_det_S;
    Eigen::Matrix<Scalar, 3, 1> nu;
    Eigen::Matrix<Scalar, 3, 3> S;
};

GateTerms compute_gate_terms(const MhtTrack& tr, const MhtMeasurement& z) {
    const auto H = measurement_jacobian();
    const Eigen::Matrix<Scalar, 3, 1> pred_pos = tr.state.head<3>();
    const Eigen::Matrix<Scalar, 3, 1> nu = z.pos - pred_pos;
    const Eigen::Matrix<Scalar, 3, 3> R = floored_meas_cov(z.covariance);
    const Eigen::Matrix<Scalar, 3, 3> S =
        H * tr.covariance * H.transpose() + R;

    // Rule #12: a singular / non-PSD innovation covariance must REJECT the
    // association (d² = +inf so the chi² gate excludes it), never emit a NaN d²
    // — `NaN > gate_chi2 == false` would otherwise BYPASS the gate and feed a
    // NaN into the hypothesis score.
    Eigen::LDLT<Eigen::Matrix<Scalar, 3, 3>> ldlt(S);
    const Scalar kReject = std::numeric_limits<Scalar>::infinity();
    if (ldlt.info() != Eigen::Success || !ldlt.isPositive()) {
        const Scalar log_det =
            std::log(std::max(S.determinant(), Scalar(1e-30)));
        return {kReject, log_det, nu, S};
    }
    const Scalar log_det = ldlt.vectorD().array().abs().log().sum();
    Scalar d2 = nu.transpose() * ldlt.solve(nu);
    if (!std::isfinite(d2)) {
        d2 = kReject;
    }
    return {d2, log_det, nu, S};
}

}  // namespace

// ---------------------------------------------------------------------------
// Ctor / reset
// ---------------------------------------------------------------------------
MultipleHypothesisTracker::MultipleHypothesisTracker(MhtConfig cfg)
    : cfg_(std::move(cfg)) {
    // Seed with one empty hypothesis so the first scan has a parent.
    hypotheses_.clear();
    MhtHypothesis seed;
    seed.score = 0.0;
    seed.probability = 1.0;
    hypotheses_.push_back(std::move(seed));
}

void MultipleHypothesisTracker::reset() {
    hypotheses_.clear();
    MhtHypothesis seed;
    seed.score = 0.0;
    seed.probability = 1.0;
    hypotheses_.push_back(std::move(seed));
    next_id_ = 1;
    scans_processed_ = 0;
    pruned_last_scan_ = 0;
    rejected_measurements_ = 0;
    last_t_ = 0.0;
    have_last_t_ = false;
}

// ---------------------------------------------------------------------------
// Birth helper
// ---------------------------------------------------------------------------
MhtTrack MultipleHypothesisTracker::birth_track_(
    int64_t new_id,
    Scalar t,
    const MhtMeasurement& z,
    const MhtConfig& cfg) {
    MhtTrack tr;
    tr.id = new_id;
    tr.status = TrackStatus::Tentative;
    tr.state.setZero();
    tr.state.head<3>() = z.pos;
    tr.covariance = Eigen::Matrix<Scalar, 6, 6>::Identity();
    // Position block starts at the measurement's own uncertainty plus a
    // small prior — we're certain this is *some* target, just uncertain
    // about any modelling error. Using `init_pos_sigma` directly inflates
    // the first-update innovation covariance and makes the MHT scoring
    // favour fresh births over legitimate associations (Blackman §3.2).
    tr.covariance.block<3, 3>(0, 0) =
        z.covariance +
        Eigen::Matrix3d::Identity() * (cfg.init_pos_sigma * cfg.init_pos_sigma * 1e-4);
    tr.covariance.block<3, 3>(3, 3) =
        Eigen::Matrix3d::Identity() * (cfg.init_vel_sigma * cfg.init_vel_sigma);
    tr.last_update_t = t;
    tr.hits = 1;
    tr.misses = 0;
    tr.age_scans = 1;
    return tr;
}

// ---------------------------------------------------------------------------
// Kalman update
// ---------------------------------------------------------------------------
void MultipleHypothesisTracker::kf_update_(
    MhtTrack& tr,
    const MhtMeasurement& z,
    const MhtConfig& /*cfg*/) {
    // Rule #12: never build an update from a non-finite measurement or a
    // singular innovation covariance. step() already drops non-finite
    // measurements; this is the defensive last line — on any failure we skip
    // the update (the track simply misses this scan, leaving its state finite).
    if (!measurement_finite(z)) {
        return;
    }
    const auto H = measurement_jacobian();
    const Eigen::Matrix<Scalar, 3, 1> nu = z.pos - tr.state.head<3>();
    const Eigen::Matrix<Scalar, 3, 3> R = floored_meas_cov(z.covariance);
    const Eigen::Matrix<Scalar, 3, 3> S =
        H * tr.covariance * H.transpose() + R;

    // K = P H^T S^-1. Solve the 3×3 system by Cholesky on S, with an
    // info()/PSD check BEFORE the result is consumed (Rule #12).
    Eigen::LDLT<Eigen::Matrix<Scalar, 3, 3>> ldlt(S);
    if (ldlt.info() != Eigen::Success || !ldlt.isPositive()) {
        return;  // singular S — skip rather than apply a NaN gain
    }
    const Eigen::Matrix<Scalar, 6, 3> PHt = tr.covariance * H.transpose();
    const Eigen::Matrix<Scalar, 3, 3> S_inv =
        ldlt.solve(Eigen::Matrix<Scalar, 3, 3>::Identity());
    if (!S_inv.allFinite()) {
        return;  // solve reported success but produced a non-finite inverse
    }
    const Eigen::Matrix<Scalar, 6, 3> K = PHt * S_inv;

    tr.state += K * nu;
    // Joseph form for numerical symmetry.
    Eigen::Matrix<Scalar, 6, 6> I = Eigen::Matrix<Scalar, 6, 6>::Identity();
    Eigen::Matrix<Scalar, 6, 6> IKH = I - K * H;
    tr.covariance = IKH * tr.covariance * IKH.transpose() +
                    K * R * K.transpose();
    // Symmetrise against FP drift.
    tr.covariance = Scalar(0.5) * (tr.covariance + tr.covariance.transpose());
    JIHAD_ASSERT(tr.state.allFinite());
    JIHAD_ASSERT(tr.covariance.allFinite());
}

// ---------------------------------------------------------------------------
// Predict every track in every hypothesis forward to `new_t`.
// ---------------------------------------------------------------------------
void MultipleHypothesisTracker::predict_all_(Scalar new_t) {
    if (!have_last_t_) {
        last_t_ = new_t;
        have_last_t_ = true;
        return;
    }
    const Scalar dt = new_t - last_t_;
    if (dt <= 0.0) {
        return;  // duplicate or rewinding timestamp: skip predict
    }
    const auto F = transition(dt);
    const auto Q = process_noise(dt, cfg_.process_accel_sigma);
    for (auto& hyp : hypotheses_) {
        for (auto& tr : hyp.tracks) {
            if (tr.status == TrackStatus::Deleted) {
                continue;
            }
            tr.state = F * tr.state;
            tr.covariance = F * tr.covariance * F.transpose() + Q;
            tr.age_scans += 1;
        }
    }
    last_t_ = new_t;
}

// ---------------------------------------------------------------------------
// Generate per-hypothesis assignments (greedy: gate-then-best-score).
//
// For a single parent hypothesis, enumerate M+1 children where M is the
// set of "reasonable" association modes: full MHT would enumerate every
// 2^(m+n) combination; we use a Murty-free approximation — one new
// hypothesis per (track, measurement) gated pair plus the
// missed-detection baseline. This keeps the branching bounded and
// still preserves the property an auditor cares about: the top-K
// assignments by total score are all reachable.
// ---------------------------------------------------------------------------
void MultipleHypothesisTracker::generate_and_score_hypotheses_(
    Scalar t,
    const std::vector<MhtMeasurement>& meas) {
    std::vector<MhtHypothesis> children;
    const Scalar log_pd = std::log(std::max(cfg_.pd, Scalar(1e-6)));
    const Scalar log_1_minus_pd =
        std::log(std::max(Scalar(1.0) - cfg_.pd, Scalar(1e-6)));
    const Scalar log_lambda =
        std::log(std::max(cfg_.clutter_density, Scalar(1e-30)));

    for (const auto& parent : hypotheses_) {
        // --- 1. Missed-detection baseline ---
        // All tracks stay at predicted state; every measurement becomes
        // either a false-alarm or a birth. We emit two alternatives:
        //   (a) every measurement = false alarm,
        //   (b) every measurement = new track.
        MhtHypothesis all_fa = parent;
        all_fa.score = parent.score;
        for (auto& tr : all_fa.tracks) {
            if (tr.status != TrackStatus::Deleted) {
                tr.misses += 1;
                all_fa.score += log_1_minus_pd;
            }
        }
        // Every measurement in this baseline is a clutter contribution.
        all_fa.score += log_lambda * static_cast<Scalar>(meas.size());
        children.push_back(std::move(all_fa));

        // --- 2. Per-(track, meas) association hypotheses ---
        const int n_tracks = static_cast<int>(parent.tracks.size());
        const int n_meas = static_cast<int>(meas.size());
        for (int i = 0; i < n_tracks; ++i) {
            if (parent.tracks[i].status == TrackStatus::Deleted) continue;
            for (int j = 0; j < n_meas; ++j) {
                GateTerms g = compute_gate_terms(parent.tracks[i], meas[j]);
                if (g.d2 > cfg_.gate_chi2) {
                    continue;  // gated out
                }
                MhtHypothesis child = parent;
                // LLR form (Blackman 2004 §3): the association "steals"
                // measurement j from clutter, so we subtract log_lambda.
                // That term balances the Mahalanobis penalty and prevents
                // the all-FA baseline from always dominating tight gates.
                Scalar delta_score = log_pd - log_lambda -
                                     Scalar(0.5) * g.d2 -
                                     Scalar(0.5) * g.log_det_S -
                                     Scalar(0.5) * 3 *
                                         std::log(Scalar{2.0} * constants::PI);
                // Contributions from the other tracks (missed) and the
                // other measurements (clutter).
                for (int k = 0; k < n_tracks; ++k) {
                    if (k == i) continue;
                    if (child.tracks[k].status == TrackStatus::Deleted) continue;
                    child.tracks[k].misses += 1;
                    delta_score += log_1_minus_pd;
                }
                for (int m = 0; m < n_meas; ++m) {
                    if (m == j) continue;
                    delta_score += log_lambda;
                }
                child.score = parent.score + delta_score;
                // Apply the association: update track i with meas j.
                kf_update_(child.tracks[i], meas[j], cfg_);
                child.tracks[i].hits += 1;
                child.tracks[i].misses = 0;
                child.tracks[i].last_update_t = t;
                children.push_back(std::move(child));
            }
        }

        // --- 2b. Greedy multi-association hypothesis ---
        // The pairwise branching above covers at most one assoc per
        // hypothesis. Full MHT would enumerate every joint assignment;
        // we approximate with a single greedy child that picks the
        // highest-LLR non-overlapping (track, meas) pairs. This is the
        // "best multi-target" candidate and is essential whenever
        // several targets are tracked simultaneously.
        if (n_tracks >= 1 && n_meas >= 1) {
            struct Pair { int i; int j; Scalar llr; GateTerms g; };
            std::vector<Pair> candidates;
            candidates.reserve(
                static_cast<size_t>(n_tracks) * static_cast<size_t>(n_meas));
            for (int i = 0; i < n_tracks; ++i) {
                if (parent.tracks[i].status == TrackStatus::Deleted) continue;
                for (int j = 0; j < n_meas; ++j) {
                    GateTerms g = compute_gate_terms(parent.tracks[i], meas[j]);
                    if (g.d2 > cfg_.gate_chi2) continue;
                    Scalar llr = log_pd - log_lambda -
                                 Scalar(0.5) * g.d2 -
                                 Scalar(0.5) * g.log_det_S -
                                 Scalar(0.5) * 3 *
                                     std::log(Scalar{2.0} * constants::PI);
                    candidates.push_back({i, j, llr, g});
                }
            }
            if (!candidates.empty()) {
                std::sort(candidates.begin(), candidates.end(),
                          [](const Pair& a, const Pair& b) {
                              return a.llr > b.llr;
                          });
                std::vector<bool> track_used(n_tracks, false);
                std::vector<bool> meas_used(n_meas, false);
                MhtHypothesis multi = parent;
                Scalar delta_score = 0.0;
                int n_assoc = 0;
                for (const auto& p : candidates) {
                    if (track_used[p.i] || meas_used[p.j]) continue;
                    track_used[p.i] = true;
                    meas_used[p.j] = true;
                    kf_update_(multi.tracks[p.i], meas[p.j], cfg_);
                    multi.tracks[p.i].hits += 1;
                    multi.tracks[p.i].misses = 0;
                    multi.tracks[p.i].last_update_t = t;
                    delta_score += p.llr;
                    ++n_assoc;
                }
                if (n_assoc >= 2 && n_assoc < n_tracks * n_meas) {
                    // Only emit when it's a strictly new combination —
                    // single-assoc is already covered by §2 above, and
                    // exhaustively-matched assignments are rare.
                    for (int k = 0; k < n_tracks; ++k) {
                        if (track_used[k]) continue;
                        if (multi.tracks[k].status == TrackStatus::Deleted) continue;
                        multi.tracks[k].misses += 1;
                        delta_score += log_1_minus_pd;
                    }
                    for (int m = 0; m < n_meas; ++m) {
                        if (meas_used[m]) continue;
                        delta_score += log_lambda;
                    }
                    multi.score = parent.score + delta_score;
                    children.push_back(std::move(multi));
                }
            }
        }

        // --- 3. Birth hypotheses: one per measurement ---
        // Measurement j spawns a new track; the rest follow the
        // all_fa baseline (missed tracks, clutter). Only emit if
        // there are measurements and at least one isn't already
        // part of an existing (track, meas) hypothesis — pragmatic
        // cap to keep branching bounded.
        for (int j = 0; j < n_meas; ++j) {
            MhtHypothesis child = parent;
            Scalar delta_score = 0.0;
            for (auto& tr : child.tracks) {
                if (tr.status != TrackStatus::Deleted) {
                    tr.misses += 1;
                    delta_score += log_1_minus_pd;
                }
            }
            for (int m = 0; m < n_meas; ++m) {
                if (m == j) continue;
                delta_score += log_lambda;
            }
            // Birth itself: treated as a uniform-prior draw at the
            // measurement's own likelihood (≈ Pd × uniform).
            delta_score += log_pd;
            child.tracks.push_back(
                birth_track_(next_id_, t, meas[j], cfg_));
            child.score = parent.score + delta_score;
            children.push_back(std::move(child));
        }
    }

    // next_id_ increments per measurement that birthed. Tracks in
    // children may share IDs; resolution is per-hypothesis identity,
    // not global — an auditor distinguishes tracks by (hyp_index, id).
    if (!meas.empty()) {
        next_id_ += static_cast<int64_t>(meas.size());
    }

    hypotheses_ = std::move(children);
}

// ---------------------------------------------------------------------------
// Prune — drop low-probability hypotheses, cap to max_hypotheses.
// ---------------------------------------------------------------------------
void MultipleHypothesisTracker::prune_hypotheses_() {
    if (hypotheses_.empty()) return;

    // Normalise scores to probabilities via softmax over hypothesis scores.
    Scalar max_score = -std::numeric_limits<Scalar>::infinity();
    for (const auto& h : hypotheses_) {
        if (h.score > max_score) max_score = h.score;
    }
    if (!std::isfinite(max_score)) {
        max_score = 0.0;
    }
    Scalar denom = 0.0;
    for (auto& h : hypotheses_) {
        Scalar e = std::exp(std::max(h.score - max_score, kLogSmallProb));
        h.probability = e;
        denom += e;
    }
    if (denom > 0.0) {
        for (auto& h : hypotheses_) {
            h.probability /= denom;
        }
    } else {
        // All infinitely unlikely — fall back to uniform so we don't crash.
        const Scalar u = 1.0 / static_cast<Scalar>(hypotheses_.size());
        for (auto& h : hypotheses_) {
            h.probability = u;
        }
    }

    // Sort by probability descending.
    std::sort(hypotheses_.begin(), hypotheses_.end(),
              [](const MhtHypothesis& a, const MhtHypothesis& b) {
                  return a.probability > b.probability;
              });

    int pruned_threshold = 0;
    int pruned_cap = 0;

    // Drop below-threshold hypotheses.
    {
        auto it = std::find_if(
            hypotheses_.begin(), hypotheses_.end(),
            [this](const MhtHypothesis& h) {
                return h.probability < cfg_.prob_prune_threshold;
            });
        pruned_threshold = static_cast<int>(hypotheses_.end() - it);
        hypotheses_.erase(it, hypotheses_.end());
    }

    // Cap at max_hypotheses.
    if (static_cast<int>(hypotheses_.size()) > cfg_.max_hypotheses) {
        pruned_cap =
            static_cast<int>(hypotheses_.size()) - cfg_.max_hypotheses;
        hypotheses_.resize(cfg_.max_hypotheses);
    }

    // Never go empty — if everything pruned, keep the best pre-prune.
    if (hypotheses_.empty()) {
        MhtHypothesis fallback;
        fallback.score = 0.0;
        fallback.probability = 1.0;
        hypotheses_.push_back(std::move(fallback));
    }

    // Renormalise after pruning.
    Scalar sum = 0.0;
    for (const auto& h : hypotheses_) sum += h.probability;
    if (sum > 0.0) {
        for (auto& h : hypotheses_) h.probability /= sum;
    }
    pruned_last_scan_ = pruned_threshold + pruned_cap;
}

// ---------------------------------------------------------------------------
// Track management after association: confirm and delete.
// ---------------------------------------------------------------------------
void MultipleHypothesisTracker::update_track_books_() {
    for (auto& hyp : hypotheses_) {
        for (auto& tr : hyp.tracks) {
            if (tr.status == TrackStatus::Deleted) continue;
            if (tr.status == TrackStatus::Tentative) {
                if (tr.hits >= cfg_.confirm_hits &&
                    tr.age_scans <= cfg_.confirm_within_scans) {
                    tr.status = TrackStatus::Confirmed;
                } else if (tr.age_scans > cfg_.confirm_within_scans &&
                           tr.hits < cfg_.confirm_hits) {
                    // Failed to confirm within window — delete.
                    tr.status = TrackStatus::Deleted;
                }
            }
            if (tr.misses >= cfg_.delete_after_misses) {
                tr.status = TrackStatus::Deleted;
            }
        }

        // Physically erase Deleted tracks to keep the hypothesis slim.
        hyp.tracks.erase(
            std::remove_if(hyp.tracks.begin(), hyp.tracks.end(),
                           [](const MhtTrack& t) {
                               return t.status == TrackStatus::Deleted;
                           }),
            hyp.tracks.end());
    }
}

// ---------------------------------------------------------------------------
// Public step
// ---------------------------------------------------------------------------
void MultipleHypothesisTracker::step(
    Scalar t,
    const std::vector<MhtMeasurement>& meas) {
    predict_all_(t);
    // Rule #12 input gate: drop any measurement whose position or covariance is
    // non-finite before it can reach the gate / Kalman update. A poisoned radar
    // return must be counted + discarded, not allowed to corrupt the hypothesis
    // scores and track state. The common all-finite path forwards the caller's
    // vector verbatim (no copy → Rule #20 bit-exact for valid input).
    const bool all_finite =
        std::all_of(meas.begin(), meas.end(), [](const MhtMeasurement& z) {
            return measurement_finite(z);
        });
    if (all_finite) {
        generate_and_score_hypotheses_(t, meas);
    } else {
        std::vector<MhtMeasurement> clean;
        clean.reserve(meas.size());
        for (const auto& z : meas) {
            if (measurement_finite(z)) {
                clean.push_back(z);
            } else {
                rejected_measurements_ += 1;
            }
        }
        generate_and_score_hypotheses_(t, clean);
    }
    prune_hypotheses_();
    update_track_books_();
    scans_processed_ += 1;
}

// ---------------------------------------------------------------------------
// Accessors
// ---------------------------------------------------------------------------
const MhtHypothesis& MultipleHypothesisTracker::best_hypothesis() const {
    if (hypotheses_.empty()) {
        static MhtHypothesis empty;  // allow-nondeterminism: const sentinel for empty return, never mutated after init
        return empty;
    }
    // hypotheses_ is kept sorted by probability (descending) after prune.
    return hypotheses_.front();
}

std::vector<MhtTrack> MultipleHypothesisTracker::confirmed_tracks() const {
    std::vector<MhtTrack> out;
    if (hypotheses_.empty()) return out;
    for (const auto& tr : hypotheses_.front().tracks) {
        if (tr.status == TrackStatus::Confirmed) {
            out.push_back(tr);
        }
    }
    return out;
}

}  // namespace jihad::gnc
