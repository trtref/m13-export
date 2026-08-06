// SPDX-License-Identifier: Apache-2.0
//
// Implementation of stability analyzer (R3.10).
//
// CATEGORY: design_only
// Rule #6 (AGENTS.md §1): Closed-loop stability margins (GM / PM / DM)
// computed offline during gain tuning. NEVER ships to the flight binary —
// the results are baked into a `<algo>.deps.yaml` tuning artifact instead.
//
// @req SR-DSN-STAB-001, SR-DSN-STAB-002, SR-DSN-STAB-003

#include "jihad/design/stability_analyzer.hpp"

#include <algorithm>
#include <cmath>
#include <sstream>

namespace jihad::design {

namespace {

constexpr Scalar PI = 3.14159265358979323846;
constexpr Scalar RAD_TO_DEG = 180.0 / PI;

// SISO check (p == 1, m == 1).
inline void require_siso(const Eigen::MatrixXd& B, const Eigen::MatrixXd& C) {
    if (B.cols() != 1 || C.rows() != 1) {
        std::ostringstream oss;
        oss << "stability_analyzer: SISO required (B.cols=" << B.cols()
            << ", C.rows=" << C.rows() << ")";
        throw StabilityError(oss.str());
    }
}

// Unwrap a phase sequence (rad) by adding/subtracting 2π whenever
// consecutive samples jump more than π.
void unwrap_in_place(Eigen::VectorXd& phase) {
    for (Eigen::Index i = 1; i < phase.size(); ++i) {
        Scalar diff = phase(i) - phase(i - 1);
        while (diff > PI) {
            phase(i) -= 2 * PI;
            diff = phase(i) - phase(i - 1);
        }
        while (diff < -PI) {
            phase(i) += 2 * PI;
            diff = phase(i) - phase(i - 1);
        }
    }
}

// Linear-interpolation root finder: given y_lo at x_lo and y_hi at x_hi
// straddling 0, return x where y crosses 0.
inline Scalar interp_zero(Scalar x_lo, Scalar y_lo, Scalar x_hi, Scalar y_hi) {
    return x_lo - y_lo * (x_hi - x_lo) / (y_hi - y_lo);
}

// Linear interpolation in log10(omega) — better when grid is geometric.
inline Scalar interp_zero_log_omega(Scalar omega_lo, Scalar y_lo,
                                       Scalar omega_hi, Scalar y_hi) {
    const Scalar log_lo = std::log10(omega_lo);
    const Scalar log_hi = std::log10(omega_hi);
    const Scalar log_zero = log_lo - y_lo * (log_hi - log_lo) / (y_hi - y_lo);
    return std::pow(Scalar{10}, log_zero);
}

}  // namespace

BodeResponse bode_response(const Eigen::MatrixXd& A,
                              const Eigen::MatrixXd& B,
                              const Eigen::MatrixXd& C,
                              const Eigen::MatrixXd& D,
                              const Eigen::VectorXd& omega_grid) {
    require_siso(B, C);
    if (omega_grid.size() < 2) {
        throw StabilityError("bode_response: omega_grid must have ≥ 2 points");
    }

    BodeResponse r;
    r.omega = omega_grid;
    r.magnitude_db.resize(omega_grid.size());
    r.phase_rad.resize(omega_grid.size());

    for (Eigen::Index i = 0; i < omega_grid.size(); ++i) {
        Eigen::MatrixXcd H = frequency_response(A, B, C, D, omega_grid(i));
        const std::complex<Scalar> h11 = H(0, 0);
        const Scalar mag = std::abs(h11);
        r.magnitude_db(i) = (mag > 0) ? 20.0 * std::log10(mag)
                                          : -1e9;   // floor at -infinity
        r.phase_rad(i) = std::arg(h11);
    }
    unwrap_in_place(r.phase_rad);
    return r;
}

PhaseMarginResult phase_margin(const Eigen::MatrixXd& A,
                                 const Eigen::MatrixXd& B,
                                 const Eigen::MatrixXd& C,
                                 const Eigen::MatrixXd& D,
                                 const Eigen::VectorXd& omega_grid) {
    auto bode = bode_response(A, B, C, D, omega_grid);
    PhaseMarginResult r;

    // Walk the grid, detect first sign change of magnitude_db.
    for (Eigen::Index i = 1; i < bode.magnitude_db.size(); ++i) {
        const Scalar y_lo = bode.magnitude_db(i - 1);
        const Scalar y_hi = bode.magnitude_db(i);
        if ((y_lo > 0 && y_hi < 0) || (y_lo < 0 && y_hi > 0)) {
            // Interpolate ω at gain crossover.
            const Scalar w_c =
                interp_zero_log_omega(bode.omega(i - 1), y_lo,
                                       bode.omega(i),     y_hi);
            // Phase at crossover by linear interp on phase.
            const Scalar p_lo = bode.phase_rad(i - 1);
            const Scalar p_hi = bode.phase_rad(i);
            const Scalar log_lo = std::log10(bode.omega(i - 1));
            const Scalar log_hi = std::log10(bode.omega(i));
            const Scalar log_c  = std::log10(w_c);
            const Scalar t = (log_c - log_lo) / (log_hi - log_lo);
            const Scalar p_c = p_lo + t * (p_hi - p_lo);

            r.phase_margin_deg = (PI + p_c) * RAD_TO_DEG;
            // Wrap to (-180, +180].
            while (r.phase_margin_deg <= -180) r.phase_margin_deg += 360;
            while (r.phase_margin_deg >   180) r.phase_margin_deg -= 360;
            r.omega_crossover_rad_s = w_c;
            r.found = true;
            return r;
        }
    }
    r.found = false;
    return r;
}

GainMarginResult gain_margin(const Eigen::MatrixXd& A,
                                 const Eigen::MatrixXd& B,
                                 const Eigen::MatrixXd& C,
                                 const Eigen::MatrixXd& D,
                                 const Eigen::VectorXd& omega_grid) {
    auto bode = bode_response(A, B, C, D, omega_grid);
    GainMarginResult r;

    // Phase crossover: arg(L) = -π (mod 2π).  After unwrapping the
    // phase, the first crossing of -π is the relevant one for stability.
    for (Eigen::Index i = 1; i < bode.phase_rad.size(); ++i) {
        const Scalar p_lo = bode.phase_rad(i - 1);
        const Scalar p_hi = bode.phase_rad(i);
        const Scalar shift = -PI;        // target: p = -π
        // Detect a sign change of (p − -π).
        const Scalar f_lo = p_lo - shift;
        const Scalar f_hi = p_hi - shift;
        if ((f_lo > 0 && f_hi < 0) || (f_lo < 0 && f_hi > 0)) {
            const Scalar w_p =
                interp_zero_log_omega(bode.omega(i - 1), f_lo,
                                        bode.omega(i),     f_hi);
            // Magnitude (dB) at phase crossover.
            const Scalar log_lo = std::log10(bode.omega(i - 1));
            const Scalar log_hi = std::log10(bode.omega(i));
            const Scalar log_p  = std::log10(w_p);
            const Scalar t = (log_p - log_lo) / (log_hi - log_lo);
            const Scalar mag_db_lo = bode.magnitude_db(i - 1);
            const Scalar mag_db_hi = bode.magnitude_db(i);
            const Scalar mag_db_p = mag_db_lo + t * (mag_db_hi - mag_db_lo);

            r.gain_margin_db = -mag_db_p;
            r.omega_crossover_rad_s = w_p;
            r.found = true;
            return r;
        }
    }
    r.found = false;
    r.gain_margin_db = std::numeric_limits<Scalar>::infinity();
    return r;
}

NyquistResponse nyquist_response(const Eigen::MatrixXd& A,
                                       const Eigen::MatrixXd& B,
                                       const Eigen::MatrixXd& C,
                                       const Eigen::MatrixXd& D,
                                       const Eigen::VectorXd& omega_grid) {
    require_siso(B, C);
    if (omega_grid.size() == 0) {
        throw StabilityError(
            "nyquist_response: omega_grid must be non-empty");
    }
    NyquistResponse r;
    r.omega = omega_grid;
    r.values.reserve(static_cast<size_t>(omega_grid.size()));
    for (Eigen::Index i = 0; i < omega_grid.size(); ++i) {
        Eigen::MatrixXcd H = frequency_response(A, B, C, D, omega_grid(i));
        r.values.push_back(H(0, 0));
    }
    return r;
}

StabilityVerdict assess_stability(const Eigen::MatrixXd& A,
                                       const Eigen::MatrixXd& B,
                                       const Eigen::MatrixXd& C,
                                       const Eigen::MatrixXd& D,
                                       const Eigen::VectorXd& omega_grid,
                                       Scalar required_pm_deg,
                                       Scalar required_gm_db) {
    StabilityVerdict v;
    v.required_pm_deg = required_pm_deg;
    v.required_gm_db = required_gm_db;
    v.pm = phase_margin(A, B, C, D, omega_grid);
    v.gm = gain_margin(A, B, C, D, omega_grid);
    const bool pm_ok = v.pm.found && (v.pm.phase_margin_deg >= required_pm_deg);
    // Gain margin: if no phase crossover at all, system is stable (no
    // -180° encirclement of -1) — counts as meeting the spec.
    const bool gm_ok = (!v.gm.found) ||
                          (v.gm.gain_margin_db >= required_gm_db);
    v.meets_spec = pm_ok && gm_ok;
    return v;
}

}  // namespace jihad::design
