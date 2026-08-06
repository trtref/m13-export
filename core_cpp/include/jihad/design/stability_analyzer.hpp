// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only

//
// jihad/design/stability_analyzer.hpp — Frequency-domain stability tools
// (R3.10; Skogestad-Postlethwaite "Multivariable Feedback Control" ch.2-4;
//  Franklin-Powell-Emami-Naeini "Feedback Control of Dynamic Systems").
//
// Built on top of `hinf_weights.hpp` which already provides the
// `frequency_response()` and the logarithmic grid generator.  This
// module adds:
//
//   * `bode_response(s, ω_grid)`     — magnitude (dB) and phase (rad)
//   * `gain_margin(L, ω_grid)`        — gain margin and crossover ω
//   * `phase_margin(L, ω_grid)`       — phase margin and crossover ω
//   * `nyquist_response(L, ω_grid)`   — complex points for Nyquist plot
//
// Conventions
// -----------
// Magnitude in dB:   20 · log₁₀(|H(jω)|)
// Phase: unwrapped, returned in radians
// Loop transfer L(s) = G(s)·K(s)
//
//   Phase margin (PM):
//     1. Find ω_c such that |L(jω_c)| = 1 (gain crossover).
//     2. PM = 180° + arg(L(jω_c)).
//
//   Gain margin (GM):
//     1. Find ω_p such that arg(L(jω_p)) = -180° (phase crossover).
//     2. GM (dB) = -20·log₁₀(|L(jω_p)|).
//
// Stability rule of thumb: PM ≥ 45°, GM ≥ 6 dB (Stevens.G3 conventions).
//
// SISO only — for MIMO use `h_inf_norm` directly on the augmented
// open-loop.
//
// @req SR-DSN-STAB-001, SR-DSN-STAB-002, SR-DSN-STAB-003

#pragma once

#include "jihad/design/hinf_weights.hpp"

#include <complex>
#include <stdexcept>
#include <vector>

namespace jihad::design {

// ---------------------------------------------------------------------------
// Errors.
// ---------------------------------------------------------------------------
class StabilityError : public std::runtime_error {
   public:
    using std::runtime_error::runtime_error;
};

// ---------------------------------------------------------------------------
// Bode response — magnitude (dB) and phase (rad) at each ω in the grid.
// SISO assumption: requires p == m == 1.
// ---------------------------------------------------------------------------
struct BodeResponse {
    Eigen::VectorXd omega;       // (n)
    Eigen::VectorXd magnitude_db;// (n)
    Eigen::VectorXd phase_rad;   // (n) — unwrapped
};

BodeResponse bode_response(const Eigen::MatrixXd& A,
                              const Eigen::MatrixXd& B,
                              const Eigen::MatrixXd& C,
                              const Eigen::MatrixXd& D,
                              const Eigen::VectorXd& omega_grid);

inline BodeResponse bode_response(const StateSpaceLti& s,
                                      const Eigen::VectorXd& grid) {
    return bode_response(s.A, s.B, s.C, s.D, grid);
}

// ---------------------------------------------------------------------------
// Phase margin — for SISO loop transfer L(s).
//
// Returns -1 for `omega_crossover_rad_s` if no gain crossover is found
// in the grid (system is either always above 0 dB or always below).
// ---------------------------------------------------------------------------
struct PhaseMarginResult {
    Scalar phase_margin_deg = 0;          // PM = 180° + arg(L(jω_c))
    Scalar omega_crossover_rad_s = -1;    // gain crossover frequency
    bool found = false;
};

[[nodiscard]] PhaseMarginResult phase_margin(const Eigen::MatrixXd& A,
                                 const Eigen::MatrixXd& B,
                                 const Eigen::MatrixXd& C,
                                 const Eigen::MatrixXd& D,
                                 const Eigen::VectorXd& omega_grid);

[[nodiscard]] inline PhaseMarginResult phase_margin(const StateSpaceLti& s,
                                          const Eigen::VectorXd& grid) {
    return phase_margin(s.A, s.B, s.C, s.D, grid);
}

// ---------------------------------------------------------------------------
// Gain margin — for SISO loop transfer L(s).
//
// Returns -1 for `omega_crossover_rad_s` if no phase crossover is
// found.  GM (dB) is undefined in that case (set to +infinity).
// ---------------------------------------------------------------------------
struct GainMarginResult {
    Scalar gain_margin_db = 0;            // GM = -20·log10(|L(jω_p)|)
    Scalar omega_crossover_rad_s = -1;    // phase crossover frequency
    bool found = false;
};

[[nodiscard]] GainMarginResult gain_margin(const Eigen::MatrixXd& A,
                                 const Eigen::MatrixXd& B,
                                 const Eigen::MatrixXd& C,
                                 const Eigen::MatrixXd& D,
                                 const Eigen::VectorXd& omega_grid);

[[nodiscard]] inline GainMarginResult gain_margin(const StateSpaceLti& s,
                                        const Eigen::VectorXd& grid) {
    return gain_margin(s.A, s.B, s.C, s.D, grid);
}

// ---------------------------------------------------------------------------
// Nyquist response — vector of complex L(jω) values for plotting.
// ---------------------------------------------------------------------------
struct NyquistResponse {
    Eigen::VectorXd omega;
    std::vector<std::complex<Scalar>> values;
};

NyquistResponse nyquist_response(const Eigen::MatrixXd& A,
                                       const Eigen::MatrixXd& B,
                                       const Eigen::MatrixXd& C,
                                       const Eigen::MatrixXd& D,
                                       const Eigen::VectorXd& omega_grid);

inline NyquistResponse nyquist_response(const StateSpaceLti& s,
                                            const Eigen::VectorXd& grid) {
    return nyquist_response(s.A, s.B, s.C, s.D, grid);
}

// ---------------------------------------------------------------------------
// Verdict on PM/GM specs (Stevens.G3 convention: PM ≥ 45°, GM ≥ 6 dB).
// ---------------------------------------------------------------------------
struct StabilityVerdict {
    PhaseMarginResult pm;
    GainMarginResult gm;
    bool meets_spec = false;
    Scalar required_pm_deg = 45.0;
    Scalar required_gm_db = 6.0;
};

StabilityVerdict assess_stability(const Eigen::MatrixXd& A,
                                       const Eigen::MatrixXd& B,
                                       const Eigen::MatrixXd& C,
                                       const Eigen::MatrixXd& D,
                                       const Eigen::VectorXd& omega_grid,
                                       Scalar required_pm_deg = 45.0,
                                       Scalar required_gm_db = 6.0);

inline StabilityVerdict assess_stability(const StateSpaceLti& s,
                                              const Eigen::VectorXd& grid,
                                              Scalar pm_req = 45.0,
                                              Scalar gm_req = 6.0) {
    return assess_stability(s.A, s.B, s.C, s.D, grid, pm_req, gm_req);
}

}  // namespace jihad::design
