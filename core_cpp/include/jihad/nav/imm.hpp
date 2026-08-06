// SPDX-License-Identifier: Apache-2.0
// @req SR-NAV-005 @req SR-PER-005
// CATEGORY: flight_optional

// jihad/nav/imm.hpp — Interacting Multiple Model (IMM) filter.
//
// Port of legacy `gnc::IMM` (see H/oc_p/.../gnc/navigation/imm.hpp).
//
// Overview
// --------
// The IMM filter runs N parallel Ekf15 instances (one per "mode" — typically
// one per flight stage), with a Markov transition matrix Π that captures the
// expected probability of switching between modes per cycle.
//
// Each cycle has four steps:
//   1. **Interact**          — mix the modes' nominal states using mixing
//                              probabilities derived from Π and the current
//                              mode probabilities, then re-initialize each
//                              filter with its mixed initial condition.
//   2. **Predict / Update**  — each filter runs its own Ekf15 predict + GPS
//                              + baro updates with a per-mode noise scale.
//   3. **Update probabilities** — likelihoods of the latest GPS measurement
//                                 under each model are combined with Π and
//                                 the prior probabilities to give the new
//                                 posterior probabilities.
//   4. **Combine**           — probability-weighted mean state for output.
//
// Two configurations are typical:
//   * SA (single-stage)  — 2 modes  : BOOST → GLIDE
//   * GH (two-stage)     — 3 modes  : BOOST_STG1 → BOOST_STG2 → GLIDE
//
// Integration with JIHAD
// ----------------------
//   * Per-mode filter is `Ekf15` (full strapdown + 15-state error EKF).
//   * State exchange uses `NavStateInternal` (same struct as Ekf15).
//   * Quaternion mixing is done in scalar-first [w,x,y,z] storage with sign
//     continuity (flip negative-dot quats before averaging).
//   * Each mode keeps its **own covariance** during the interaction step
//     (matches the legacy algorithm — mean-only mixing).
//
// Real-time properties
// --------------------
//   * Allocation only happens at construction / `add_mode()`.
//   * Inner predict/update loops are O(N) over modes; each mode's Ekf15 is
//     fixed-size Eigen — no allocation on the hot path.
//   * The transition matrix Π is `Eigen::MatrixXd` (small n×n, sized once).
//
// ⚠️ Scope note: this layer does **not** detect stage transitions per se —
// it only reports the most-likely mode and its probability. Whether the
// stage actually switches is a downstream decision (e.g. EstimatorChain in
// J-12.5).

#pragma once

#include <memory>
#include <string>
#include <vector>

#include "jihad/common/types.hpp"
#include "jihad/nav/ekf_state.hpp"
#include "jihad/nav/ekf15.hpp"

namespace jihad::nav {

// ---------------------------------------------------------------------------
// Per-mode descriptor.
// ---------------------------------------------------------------------------
//
// A mode is a tagged Ekf15 instance with a name + an opaque integer phase tag
// that the caller can use to map back to whatever phase enum they prefer
// (e.g. `dynamics::FlightPhase`). The IMM core never interprets this tag —
// it only reports it back through `most_likely_phase_tag()`.
struct ImmMode {
    EIGEN_MAKE_ALIGNED_OPERATOR_NEW
    std::string             name;
    int                     phase_tag = 0;
    std::unique_ptr<Ekf15>  filter;
    Scalar                  probability = 0.0;
};

// ---------------------------------------------------------------------------
// IMM configuration.
// ---------------------------------------------------------------------------
struct ImmConfig {
    // GPS measurement-noise sigma defaults used for the likelihood
    // computation when `GpsMeas::pos_sigma_m` / `vel_sigma_m_s` are not set
    // by the caller. (Likelihood always uses the meas-supplied sigma if it
    // is > 0.)
    Scalar gps_pos_sigma_default = 2.0;     // m
    Scalar gps_vel_sigma_default = 0.5;     // m/s

    // Numerical floors / caps to keep the likelihood computation stable.
    // `prob_floor` is the lower bound enforced by `set_mode_probability` and
    // `normalize_probabilities`: it keeps a mode's posterior above zero so a
    // collapsed mode can still recover when the regime changes (standard IMM
    // regularization — Bar-Shalom, *Estimation with Applications to Tracking*,
    // ch. 11). Default 0.0 preserves bit-exact legacy behaviour (Rule #20);
    // set to 1e-6 for production runs that need mode-resurgence.
    Scalar prob_floor          = 0.0;
    Scalar log_likelihood_clip = 50.0;      // cap log-L into [-clip, +clip]
};

// ---------------------------------------------------------------------------
// Diagnostics (one-tick rolling).
// ---------------------------------------------------------------------------
struct ImmDiagnostics {
    int             num_modes            = 0;
    int             most_likely_index    = -1;
    Scalar          most_likely_prob     = 0.0;
    Scalar          last_total_likelihood = 0.0;   // pre-normalization sum
    bool            interacted_this_cycle = false;
};

// ---------------------------------------------------------------------------
// Imm — main class.
// ---------------------------------------------------------------------------
class Imm {
   public:
    EIGEN_MAKE_ALIGNED_OPERATOR_NEW

    explicit Imm(ImmConfig cfg = {});
    ~Imm() = default;

    // No copies (owns Ekf15s via unique_ptr).
    Imm(const Imm&) = delete;
    Imm& operator=(const Imm&) = delete;
    Imm(Imm&&) = default;
    Imm& operator=(Imm&&) = default;

    // ---- Mode management -------------------------------------------------
    // Adds a new mode with a dedicated Ekf15 instance. After this call all
    // mode probabilities are reset to the uniform distribution 1/N.
    void add_mode(const std::string& name,
                  int                phase_tag,
                  const NavStateInternal& init_state,
                  const Covariance15&     init_cov,
                  const Ekf15Config&      ekf_cfg = {});

    // Sets the n×n Markov transition matrix Π. Π(i,j) is the probability of
    // transitioning from mode i to mode j during one cycle. Rows must sum to
    // ~1 (no enforcement here — caller's responsibility).
    // Silently ignores calls with non-matching dimensions.
    void set_transition_matrix(const Eigen::MatrixXd& Pi);

    // Programmatically override the probability of a single mode. Other
    // modes are left untouched; call `normalize_probabilities()` after if
    // you want them to sum to 1.
    void set_mode_probability(int idx, Scalar prob);

    // Force-renormalize so probabilities sum to 1 (and clamp to [0,1]).
    void normalize_probabilities();

    // ---- Cycle steps -----------------------------------------------------
    // Step 1 — Mixed initial conditions for each filter, then re-initialize
    // each Ekf15's nominal state with its mixed mean. Each filter keeps its
    // own covariance.
    void interact();

    // Step 2a — Predict on every mode. Forwards `imu` to each Ekf15.
    void predict(const ImuSample& imu);

    // Step 2b — GPS update on every mode + posterior probability update
    // based on the per-mode innovation likelihood.
    void update_gps(const GpsMeas& meas);

    // Step 2b bis — Baro update on every mode (does NOT update probabilities;
    // baro is a 1-D measurement and the legacy did not include it in the
    // likelihood — we match that to keep parity).
    void update_baro(const BaroMeas& meas);

    // ---- Output ----------------------------------------------------------
    // Probability-weighted mean of the modes' nominal states. Quaternion is
    // the normalized weighted average with sign continuity (flip-to-q0).
    NavStateInternal combined_state() const;

    // Index of the mode with the highest posterior probability. Returns -1
    // if there are no modes.
    int most_likely_index() const noexcept;

    // Phase tag of the most-likely mode. Returns 0 if there are no modes.
    int most_likely_phase_tag() const noexcept;

    // Posterior probability of mode `idx`. Returns 0 for out-of-range idx.
    Scalar mode_probability(int idx) const noexcept;

    // Read-only access to a mode (for inspection / tests). Returns nullptr
    // for out-of-range idx.
    const ImmMode* mode(int idx) const noexcept;

    // ---- Accessors -------------------------------------------------------
    int                    num_modes()      const noexcept;
    const ImmConfig&       config()         const noexcept { return cfg_; }
    const ImmDiagnostics&  diagnostics()    const noexcept { return diag_; }
    const Eigen::MatrixXd& transition_matrix() const noexcept { return Pi_; }

   private:
    ImmConfig                cfg_;
    std::vector<ImmMode>     modes_;
    Eigen::MatrixXd          Pi_;
    ImmDiagnostics           diag_{};

    // Compute predicted (un-normalized) probabilities cⱼ = Σᵢ Πᵢⱼ μᵢ.
    Eigen::VectorXd predicted_probs_() const;

    // Per-mode multivariate Gaussian likelihood under the GPS measurement.
    // Returns a vector L of length N. Numerically stable via log-domain.
    Eigen::VectorXd compute_likelihoods_(const GpsMeas& gps) const;
};

}  // namespace jihad::nav
