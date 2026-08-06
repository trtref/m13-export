// SPDX-License-Identifier: Apache-2.0
//
// jihad/estimator/impact_predictor.cpp — R5.14.12 closure.
//
// CATEGORY: design_only
//
// Implementation of the forward-Euler ballistic-with-drag impact
// predictor + Monte-Carlo dispersion pass. See the header for the
// public API contract and the parity rationale.
//
// Implementation notes
// --------------------
// * Hot loop allocates nothing — `simulate_one` uses three stack-
//   resident `Eigen::Vector3d` aliases (Eigen stores them inline).
// * Box-Muller polar variant (cos/sin form) matches Python's
//   `random.Random.gauss` algorithmically. The Python `gauss` caches
//   the second of the pair across calls; we replicate that here via
//   `BoxMullerCache` so the wind/drag/mass triplet consumed per
//   sample is interleaved identically to the Python reference.
// * RNG is `std::mt19937` seeded directly from `DispersionConfig.seed`.
//   Cross-language MC parity is statistical (see header) — the bit-
//   exact contract is the pointwise (no-RNG) path only.
//
// @req SR-IMP-CPP-001, SR-IMP-CPP-002, SR-IMP-CPP-003, SR-IMP-CPP-004

#include "jihad/estimator/impact_predictor.hpp"

#include <algorithm>
#include <cmath>
#include <random>
#include <vector>

namespace jihad::estimator {

namespace {

// ---------------------------------------------------------------------------
// Box-Muller polar variant — matches the algorithm in CPython's
// `random.Random.gauss`. Each call yields a `mu + z * sigma` sample;
// pairs are cached so two consecutive draws cost one log + one sqrt
// + one (cos, sin) — identical to the Python reference.
// ---------------------------------------------------------------------------
class BoxMullerCache {
 public:
    BoxMullerCache() = default;

    /// Draw a single Gaussian sample from the supplied uniform PRNG.
    /// The uniform values must be in [0, 1).
    template <typename Uniform>
    double draw(Uniform& uniform, double mu, double sigma) {
        if (cached_) {
            cached_ = false;
            return mu + cached_z_ * sigma;
        }
        // Two independent U(0,1) draws → two independent N(0,1) values.
        constexpr double kTwoPi = 6.283185307179586476925286766559;  // 2π
        const double u1 = uniform();
        const double u2 = uniform();
        const double x2pi  = u1 * kTwoPi;
        const double g2rad = std::sqrt(-2.0 * std::log(1.0 - u2));
        const double z1 = std::cos(x2pi) * g2rad;
        const double z2 = std::sin(x2pi) * g2rad;
        cached_z_ = z2;
        cached_   = true;
        return mu + z1 * sigma;
    }

    /// Drop any cached value — used between MC samples to keep the
    /// stream alignment deterministic if a caller wants per-sample
    /// reseeding semantics. The default predictor does NOT reset
    /// between samples (matches Python).
    void reset() { cached_ = false; }

 private:
    bool   cached_  = false;
    double cached_z_ = 0.0;
};

/// Uniform-real generator wrapping `std::mt19937`. Emits U(0, 1)
/// doubles by packing two MT32 outputs into a 53-bit mantissa — the
/// same word layout CPython uses, so the *uniform* stream is
/// reproducible across the two languages once seeded identically.
/// (Cross-language seed equivalence is a separate question we deal
/// with at the API boundary; see header for the statistical-parity
/// rationale.)
class UniformReal {
 public:
    explicit UniformReal(std::uint32_t seed) : mt_(seed) {}

    double operator()() {
        constexpr double k2_53 = 9007199254740992.0;          // 2^53
        const std::uint32_t a = mt_() >> 5;  // top 27 bits
        const std::uint32_t b = mt_() >> 6;  // top 26 bits
        // ((a * 2^26) + b) / 2^53 → uniform on [0, 1).
        return (static_cast<double>(a) * 67108864.0
                + static_cast<double>(b)) / k2_53;
    }

 private:
    std::mt19937 mt_;
};

// ---------------------------------------------------------------------------
// US Standard Atmosphere 1976 density profile — canonical 7-point grid.
//
// Byte-identical to make_default_atmosphere() in
// jihad/fleet/rocket_simulator_factory.hpp and _STD_* in
// py_glue/.../presets.py — the same profile the 6-DOF Simulator (the
// declared truth_source) flies through (Rule #108 single-source; the
// mirror is bounded by the Rule #109 budget-validation test
// test_mission_awareness_convergence.py::
//   test_density_model_matches_truth_source_atmosphere).
// ---------------------------------------------------------------------------
constexpr int kUsStdRows = 7;
constexpr double kUsStdAltitudeM[kUsStdRows] =
    {0.0, 1000.0, 5000.0, 10000.0, 20000.0, 50000.0, 100000.0};
constexpr double kUsStdDensityKgpm3[kUsStdRows] =
    {1.225, 1.1117, 0.7364, 0.4135, 0.0889, 0.001027, 5.6e-7};

}  // namespace

// ---------------------------------------------------------------------------
// us_std_1976_density_kgpm3 — altitude-varying density (linear interpolation)
//
// Replicates AtmosphereModel::linear_interp clamp + interpolation semantics
// exactly (only +,−,*,/ — no libm) so the pure-Python mirror stays bit-exact
// (Rule #20 / the integration_steps parity assertion). Below the first knot
// returns the sea-level value, above the last returns the 100-km value.
// ---------------------------------------------------------------------------
double us_std_1976_density_kgpm3(double altitude_m) noexcept {
    if (altitude_m <= kUsStdAltitudeM[0]) {
        return kUsStdDensityKgpm3[0];
    }
    if (altitude_m >= kUsStdAltitudeM[kUsStdRows - 1]) {
        return kUsStdDensityKgpm3[kUsStdRows - 1];
    }
    // First grid point strictly greater than altitude (std::upper_bound).
    int i_upper = 1;
    while (i_upper < kUsStdRows && kUsStdAltitudeM[i_upper] <= altitude_m) {
        ++i_upper;
    }
    const int i_lower = i_upper - 1;
    const double x0 = kUsStdAltitudeM[i_lower];
    const double x1 = kUsStdAltitudeM[i_upper];
    const double y0 = kUsStdDensityKgpm3[i_lower];
    const double y1 = kUsStdDensityKgpm3[i_upper];
    const double t = (altitude_m - x0) / (x1 - x0);
    return y0 + t * (y1 - y0);
}

// ---------------------------------------------------------------------------
// simulate_one — forward-Euler integrator
// ---------------------------------------------------------------------------
SimResult simulate_one(
    const ImpactState&     state,
    const ImpactConfig&    cfg,
    const Eigen::Vector3d& wind_ned_mps)
{
    // Stack-resident — Eigen stores 3-vectors inline (no heap allocation).
    Eigen::Vector3d pos = state.pos_ned_m;
    Eigen::Vector3d vel = state.vel_ned_mps;

    const double inv_mass = 1.0 / state.mass_kg;
    // Density is altitude-varying (US-Std-1976 profile), sampled each step
    // from the projectile's current altitude. `air_density_kgpm3` is the
    // sea-level anchor that scales the whole column (default 1.225 → the
    // canonical profile unscaled; x*1.0 is bit-exact — Rule #20).
    const double sea_level_scale =
        cfg.air_density_kgpm3 / kUsStd1976SeaLevelDensityKgpm3;
    const double g_down   = cfg.gravity_mps2;
    const double dt       = cfg.dt_s;

    const std::int32_t n_steps_max =
        std::max<std::int32_t>(1,
            static_cast<std::int32_t>(cfg.max_horizon_s / cfg.dt_s));

    double t = 0.0;
    std::int32_t steps = 0;
    bool converged = false;

    for (std::int32_t i = 0; i < n_steps_max; ++i) {
        // Air-relative velocity (so wind drift accumulates over time).
        const Eigen::Vector3d v_rel = vel - wind_ned_mps;
        const double speed_rel = v_rel.norm();

        Eigen::Vector3d a = Eigen::Vector3d::Zero();
        if (speed_rel > 0.0) {
            // Altitude = -pos.z() in NED (down is +z). Density sampled here
            // so drag thins correctly with altitude (was a sea-level constant
            // → up to ~13.8× over-drag at 20 km).
            const double altitude_m = -pos.z();
            const double rho =
                us_std_1976_density_kgpm3(altitude_m) * sea_level_scale;
            const double drag_pre =
                0.5 * rho * cfg.drag_coeff * cfg.ref_area_m2;
            const double drag_mag = drag_pre * speed_rel;
            // Drag opposes air-relative velocity, scaled by 1/mass.
            a = -drag_mag * inv_mass * v_rel;
        }
        // Gravity is +z in NED (down).
        a.z() += g_down;

        vel += a * dt;

        const double pos_z_prev = pos.z();
        pos += vel * dt;

        t += dt;
        ++steps;

        // Ground crossing detection (z went from negative to ≥ 0).
        if (pos_z_prev < 0.0 && pos.z() >= 0.0) {
            // Linear sub-step interp to z = 0.
            const double frac = -pos_z_prev / (pos.z() - pos_z_prev);
            t -= dt * (1.0 - frac);
            pos.x() -= vel.x() * dt * (1.0 - frac);
            pos.y() -= vel.y() * dt * (1.0 - frac);
            pos.z()  = 0.0;
            converged = true;
            break;
        }
    }

    SimResult out;
    out.pos_ned_m = pos;
    out.time_s    = t;
    out.steps     = steps;
    out.converged = converged;
    return out;
}

// ---------------------------------------------------------------------------
// covariance_ellipse — closed-form 2×2 symmetric eigendecomposition
// ---------------------------------------------------------------------------
std::optional<Ellipse2D> covariance_ellipse(
    const std::vector<double>& north,
    const std::vector<double>& east,
    double k)
{
    const std::size_t n = north.size();
    if (n < 2 || east.size() != n) {
        return std::nullopt;
    }

    double mean_n = 0.0;
    double mean_e = 0.0;
    for (std::size_t i = 0; i < n; ++i) {
        mean_n += north[i];
        mean_e += east[i];
    }
    mean_n /= static_cast<double>(n);
    mean_e /= static_cast<double>(n);

    // Sample (Bessel-corrected) covariance: divide by (n - 1).
    const double inv = 1.0 / static_cast<double>(n - 1);
    double cov_nn = 0.0;
    double cov_ee = 0.0;
    double cov_ne = 0.0;
    for (std::size_t i = 0; i < n; ++i) {
        const double dn = north[i] - mean_n;
        const double de = east[i]  - mean_e;
        cov_nn += dn * dn;
        cov_ee += de * de;
        cov_ne += dn * de;
    }
    cov_nn *= inv;
    cov_ee *= inv;
    cov_ne *= inv;

    // Closed-form 2×2 symmetric eigendecomp.
    const double tr  = cov_nn + cov_ee;
    const double det = cov_nn * cov_ee - cov_ne * cov_ne;
    const double disc = std::max(0.0, 0.25 * tr * tr - det);
    const double sqrt_disc = std::sqrt(disc);
    const double lam_major = std::max(0.0, 0.5 * tr + sqrt_disc);
    const double lam_minor = std::max(0.0, 0.5 * tr - sqrt_disc);

    Ellipse2D out;
    out.center_north_m = mean_n;
    out.center_east_m  = mean_e;
    out.semi_major_m   = k * std::sqrt(lam_major);
    out.semi_minor_m   = k * std::sqrt(lam_minor);

    // Rotation: angle from +N to semi-major, CCW positive,
    // in (-π/2, π/2]. Diagonal case (cov_ne ≈ 0 AND cov_nn ≈ cov_ee)
    // is ambiguous → fall back to 0 so the result stays deterministic.
    if (std::abs(cov_ne) < 1e-12 && std::abs(cov_nn - cov_ee) < 1e-12) {
        out.rotation_rad = 0.0;
    } else {
        out.rotation_rad = 0.5 * std::atan2(2.0 * cov_ne, cov_nn - cov_ee);
    }
    return out;
}

// ---------------------------------------------------------------------------
// ImpactPredictor::predict — top-level dispatcher
// ---------------------------------------------------------------------------
ImpactPrediction ImpactPredictor::predict(
    const ImpactState&  state,
    const ImpactConfig& cfg,
    const DispersionConfig& dispersion,
    std::optional<Eigen::Vector3d> target_pos_ned_m)
{
    ImpactPrediction out;

    // ── 1. Nominal pointwise prediction (no wind, no perturbations) ──
    const SimResult nom = simulate_one(
        state, cfg, Eigen::Vector3d::Zero());

    out.predicted_impact_pos_ned_m = nom.pos_ned_m;
    out.time_to_impact_s   = nom.time_s;
    out.integration_steps  = nom.steps;
    out.converged          = nom.converged;

    const Eigen::Vector3d delta = nom.pos_ned_m - state.pos_ned_m;
    out.horizontal_range_m = std::hypot(delta.x(), delta.y());

    if (target_pos_ned_m.has_value()) {
        const Eigen::Vector3d miss_vec = nom.pos_ned_m - *target_pos_ned_m;
        out.miss_distance_m = std::hypot(miss_vec.x(), miss_vec.y());
    }

    // ── 2. Optional Monte-Carlo dispersion pass ──────────────────────
    if (dispersion.enabled) {
        // Clamp sample count to the documented [4, 256] range so an
        // out-of-spec config never wedges the integrator or the UI.
        const std::uint32_t n_samples =
            std::clamp<std::uint32_t>(dispersion.n_samples, 4u, 256u);

        UniformReal uniform(dispersion.seed);
        BoxMullerCache bm;

        const double drag_sigma =
            cfg.drag_coeff * (dispersion.drag_coeff_sigma_pct / 100.0);
        const double mass_sigma =
            state.mass_kg * (dispersion.mass_sigma_pct / 100.0);

        std::vector<double> north_samples;
        std::vector<double> east_samples;
        north_samples.reserve(n_samples);
        east_samples.reserve(n_samples);

        std::uint32_t n_converged = 0;

        for (std::uint32_t i = 0; i < n_samples; ++i) {
            // Three independent N(0, sigma_wind) draws for the wind
            // vector — order matches the Python reference (n, e, d).
            const Eigen::Vector3d wind {
                bm.draw(uniform, 0.0, dispersion.wind_sigma_mps),
                bm.draw(uniform, 0.0, dispersion.wind_sigma_mps),
                bm.draw(uniform, 0.0, dispersion.wind_sigma_mps),
            };
            // Truncate at floor 0 / 1e-3 so we never feed a non-
            // physical input into the integrator.
            const double cd = std::max(
                0.0, bm.draw(uniform, cfg.drag_coeff, drag_sigma));
            const double mk = std::max(
                1e-3, bm.draw(uniform, state.mass_kg, mass_sigma));

            ImpactConfig perturbed = cfg;
            perturbed.drag_coeff   = cd;
            ImpactState  st_perturbed = state;
            st_perturbed.mass_kg   = mk;

            const SimResult res = simulate_one(st_perturbed, perturbed, wind);
            // Mirror the Python reference: only converged samples
            // contribute to the ellipse (the truncated trajectories
            // would skew the centroid wildly).
            if (res.converged) {
                north_samples.push_back(res.pos_ned_m.x());
                east_samples.push_back(res.pos_ned_m.y());
                ++n_converged;
            }
        }

        if (n_converged >= 2) {
            out.sigma1_ellipse = covariance_ellipse(
                north_samples, east_samples, 1.0);
            out.sigma3_ellipse = covariance_ellipse(
                north_samples, east_samples, 3.0);
        }
        out.dispersion_samples_converged = n_converged;
    }

    return out;
}

}  // namespace jihad::estimator
