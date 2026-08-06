// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only

//
// jihad/estimator/impact_predictor.hpp — R5.14.12 closure.
//
// C++17 port of `py_glue/m13_py/server/mission_awareness.py::predict_impact`.
// Single source of truth for ballistic-with-drag impact prediction across
// the JIHAD 4-axis parity stack (native ground server, pybind11, WASM
// browser, and — once promoted — embedded flight FC).
//
// Algorithm
// ---------
// Forward-Euler integrator over the NED frame:
//
//     v_rel = v - wind
//     ρ     = ρ_USStd1976(altitude) · (air_density_kgpm3 / 1.225)
//     F_drag = -0.5 * ρ * C_d * A * |v_rel| * v_rel
//     a = F_drag / m + g_down · ê_z
//     v ← v + a · Δt
//     x ← x + v · Δt
//
// Air density is altitude-varying — sampled every step from the
// canonical US Standard Atmosphere 1976 profile (the same table the
// 6-DOF Simulator flies through), NOT held at the sea-level constant.
// `air_density_kgpm3` is the sea-level anchor that scales the whole
// column (default 1.225 → the profile unscaled). See
// `us_std_1976_density_kgpm3` below. (Pre-fix a constant sea-level
// density over-predicted drag by up to ~13.8× at 20 km.)
//
// Integration stops when the projectile crosses ground level (z ≥ 0
// in NED) or after `max_horizon_s`. A linear sub-step interpolation
// snaps the landing point onto z = 0 for sub-`dt_s` accuracy.
//
// Monte-Carlo dispersion (opt-in)
// -------------------------------
// When `dispersion.enabled = true`, the predictor runs N samples with
// Gaussian-perturbed wind, drag coefficient and mass, then fits a
// 2-D landing covariance ellipse via closed-form eigendecomposition.
// k=1 returns the sigma-1 shell (≈ 39.3 % in 2-D), k=3 the sigma-3
// (≈ 98.9 %). The RNG is a 32-bit Mersenne Twister
// (`std::mt19937`) so two runs against the same `seed` produce
// byte-identical ellipses. The Box-Muller polar variant matches
// Python's `random.Random.gauss` algorithmically — but the
// underlying `random()` distributions differ (CPython packs two
// MT outputs into a 53-bit double; C++ uses a different layout),
// so cross-language MC parity is **statistical** (mean center
// ± 5 m, semi-axes within 10 % relative tolerance) rather than
// bit-exact. The pointwise prediction IS bit-exact across all four
// targets (no RNG dependence).
//
// References
// ----------
// - Anderson, "Fundamentals of Aerodynamics" 6th ed. §1.5 — drag form.
// - Knuth, TAOCP vol. 2, §3.4.1 — Box-Muller polar variant.
// - Strang, "Linear Algebra" §5.5 — closed-form 2×2 symmetric
//   eigendecomposition.
//
// SR backing
// ----------
// @req SR-IMP-CPP-001, SR-IMP-CPP-002, SR-IMP-CPP-003, SR-IMP-CPP-004

#pragma once

#include "jihad/common/simulation_policy.hpp"

#include <array>
#include <cstdint>
#include <optional>
#include <vector>

#include <Eigen/Core>

namespace jihad::estimator {

// ---------------------------------------------------------------------------
// Inputs
// ---------------------------------------------------------------------------

/// Vehicle 6-DOF subset that drives the integrator.
///
/// Frame: NED (north-east-down). `pos.z()` increases downward, so
/// altitude is `-pos.z()`. Mass is in kilograms; velocity in m/s.
///
/// `EIGEN_MAKE_ALIGNED_OPERATOR_NEW` ensures any dynamically
/// allocated instance honours Eigen's 16-byte alignment for
/// fixed-size vectorizable members (Vector3d here is unaligned but
/// the macro is harmless and a single-source idiom across JIHAD).
/// The pybind11 layer additionally uses `def_property` rather than
/// `def_readwrite` for the Eigen members so getting/setting from
/// Python copies through, never aliasing into a misaligned slot.
struct ImpactState {
    EIGEN_MAKE_ALIGNED_OPERATOR_NEW
    Eigen::Vector3d pos_ned_m   = Eigen::Vector3d::Zero();
    Eigen::Vector3d vel_ned_mps = Eigen::Vector3d::Zero();
    double mass_kg              = 1.0;  ///< Must be > 0.
};

/// Integrator tuning + environment knobs.
///
/// Defaults mirror `py_glue/m13_py/server/mission_awareness.py::ImpactRequest`
/// so the Python shim becomes a thin wrapper.
struct ImpactConfig {
    double drag_coeff        = 0.3;
    double ref_area_m2       = 0.05;
    /// Sea-level density anchor (kg/m³). Scales the altitude-varying
    /// US-Std-1976 profile by `air_density_kgpm3 / 1.225`; the default
    /// 1.225 leaves the canonical profile unscaled. (Was a constant
    /// applied at every altitude — the drag-at-altitude bug fixed by
    /// sampling density per step; see `us_std_1976_density_kgpm3`.)
    double air_density_kgpm3 = 1.225;
    double gravity_mps2      = 9.80665;
    double max_horizon_s     = 300.0;
    double dt_s              = simulation_policy::kDefaultDtS;
};

/// Monte-Carlo dispersion knobs. Disabled by default — single-shot
/// callers pay zero RNG cost. All sigmas are 1-σ Gaussian, matching
/// `mc_runner.DispersionConfig` and the existing Python predictor.
struct DispersionConfig {
    bool enabled                 = false;
    // Zarchan Ch.4 (Noise Analysis): the sample standard deviation has its
    // own scatter ≈ σ/√(2(n-1)); n=50 ⇒ ±10.1 % on the ellipse semi-axes,
    // and Ch.4 explicitly endorses "50 runs sufficient in the tradeoff
    // between running time and numerical accuracy" (n<20 = large errors;
    // >100 for ≤5 %). Raised from 32 (which was ±12.7 %, below the
    // reference) to the endorsed 50. Cost is negligible (forward-Euler,
    // even at a 1 Hz live poll).
    std::uint32_t n_samples      = 50;     ///< Clamped to [4, 256] by predict().
    std::uint32_t seed           = 42;     ///< Same seed + same context → same ellipse.
    double wind_sigma_mps        = 3.0;
    double drag_coeff_sigma_pct  = 10.0;   ///< Percent (e.g. 10.0 = ±10 %).
    double mass_sigma_pct        = 3.0;
};

// ---------------------------------------------------------------------------
// Outputs
// ---------------------------------------------------------------------------

/// 2-D landing dispersion ellipse expressed in the NED ground plane.
///
/// `rotation_rad` is the angle from +North to the semi-major axis,
/// CCW positive, in (-π/2, π/2]. The 2-D shell coverages are 39.3 %
/// at k=1 and 98.9 % at k=3 (NOT the 1-D 68 % / 99.7 %).
struct Ellipse2D {
    double center_north_m = 0.0;
    double center_east_m  = 0.0;
    double semi_major_m   = 0.0;   ///< k * sqrt(λ_max), λ from sample covariance.
    double semi_minor_m   = 0.0;   ///< k * sqrt(λ_min).
    double rotation_rad   = 0.0;
};

/// Result of `ImpactPredictor::predict`.
///
/// `predicted_impact_pos_ned_m` is the *nominal* (zero wind, zero
/// perturbation) landing point — populated unconditionally. The
/// sigma1/sigma3 ellipses + `dispersion_samples_converged` are only
/// populated when `DispersionConfig.enabled` was true and at least
/// 2 MC samples reached the ground within `max_horizon_s`.
struct ImpactPrediction {
    EIGEN_MAKE_ALIGNED_OPERATOR_NEW
    Eigen::Vector3d predicted_impact_pos_ned_m = Eigen::Vector3d::Zero();
    double time_to_impact_s   = 0.0;
    double horizontal_range_m = 0.0;
    /// L2 ground-plane distance from the nominal impact to
    /// `target_pos_ned_m`; only populated when a target was supplied
    /// to `predict()` (via the optional argument).
    std::optional<double> miss_distance_m = std::nullopt;
    std::int32_t integration_steps = 0;
    /// True iff the nominal trajectory crossed z=0 within
    /// `max_horizon_s`. False means the prediction was truncated.
    bool converged = false;
    std::optional<Ellipse2D> sigma1_ellipse = std::nullopt;
    std::optional<Ellipse2D> sigma3_ellipse = std::nullopt;
    /// Number of MC samples that actually reached the ground (i.e.
    /// the same `converged` invariant as the nominal). Zero when no
    /// MC pass ran.
    std::uint32_t dispersion_samples_converged = 0;
};

// ---------------------------------------------------------------------------
// Primitives — exposed so unit tests can exercise each layer in isolation
// without standing up a full Monte-Carlo.
// ---------------------------------------------------------------------------

/// Sea-level density of the canonical US Standard Atmosphere 1976 profile
/// (kg/m³) — the first row of the table `us_std_1976_density_kgpm3`
/// interpolates over. `ImpactConfig.air_density_kgpm3` scales the whole
/// column relative to this value.
inline constexpr double kUsStd1976SeaLevelDensityKgpm3 = 1.225;

/// US Standard Atmosphere 1976 air density at a geometric altitude (m).
///
/// Linear interpolation over the canonical 7-point US-Std-1976 grid
/// (0–100 km) — a bit-exact MIRROR of the default table built by
/// `jihad/fleet/rocket_simulator_factory.hpp::make_default_atmosphere`
/// and mirrored again in `py_glue/.../presets.py::_STD_DENSITY_KG_M3`,
/// i.e. the same profile the 6-DOF `Simulator` (this predictor's declared
/// `truth_source`) flies through. Below 0 m returns the sea-level value;
/// above 100 km returns the 100-km (near-vacuum) value — matching
/// `AtmosphereModel::get_properties` clamp semantics exactly.
///
/// Rule #108 (single physical-truth source) escape: this is an independent
/// mirror of the plant's atmosphere, permitted because it is (a) declared in
/// `APPROXIMATION_REGISTRY.yaml::mission_awareness_impact`, (b) bounded by the
/// Rule #109 budget-validation test
/// `test_mission_awareness_convergence.py::test_density_model_matches_truth_source_atmosphere`
/// (which asserts it tracks `AtmosphereModel::get_properties(h).density`
/// across [0, 100] km), and (c) input-reproducible — a ground-side advisory
/// predictor knows altitude at every step (no sensor, cf. Rule #101).
///
/// Interpolation uses only +,−,*,/ (no libm) so the C++ and the pure-Python
/// mirror (`mission_awareness.py::_us_std_1976_density_kgpm3`) stay bit-exact,
/// which the `integration_steps`-exact parity assertion requires (Rule #20).
[[nodiscard]] double us_std_1976_density_kgpm3(double altitude_m) noexcept;

/// Result of a single forward-Euler trajectory simulation.
struct SimResult {
    EIGEN_MAKE_ALIGNED_OPERATOR_NEW
    Eigen::Vector3d pos_ned_m = Eigen::Vector3d::Zero();
    double time_s             = 0.0;
    std::int32_t steps        = 0;
    bool converged            = false;
};

/// Run a single forward-Euler trajectory with the supplied wind.
///
/// Setting `wind_ned_mps = Vector3::Zero()` recovers the nominal
/// pointwise prediction; the Monte-Carlo pass calls this function
/// once per sample with a Gaussian-perturbed wind vector (and
/// per-sample drag-coefficient / mass overrides supplied via the
/// config object).
///
/// Pure function — no I/O, no shared state, no allocation in the
/// hot loop. Safe to call from any thread.
[[nodiscard]] SimResult simulate_one(
    const ImpactState&   state,
    const ImpactConfig&  cfg,
    const Eigen::Vector3d& wind_ned_mps);

/// Closed-form k-σ landing ellipse from a sample cloud (NE plane).
///
/// Returns `std::nullopt` when fewer than 2 samples are supplied
/// (covariance is undefined). Eigenvalues are clamped to ≥ 0 to
/// swallow tiny numerical negatives so `semi_major_m` / `semi_minor_m`
/// stay non-negative.
std::optional<Ellipse2D> covariance_ellipse(
    const std::vector<double>& north_samples,
    const std::vector<double>& east_samples,
    double k);

// ---------------------------------------------------------------------------
// Top-level predictor
// ---------------------------------------------------------------------------

class ImpactPredictor {
 public:
    /// Predict the impact for a vehicle state under the given config.
    ///
    /// When `dispersion.enabled = false` (the default) the call is
    /// pure-deterministic — no RNG, no allocation in the hot loop.
    /// When enabled, the predictor seeds a `std::mt19937` from
    /// `dispersion.seed` and runs `dispersion.n_samples` perturbed
    /// trajectories.
    ///
    /// The optional `target_pos_ned_m` populates
    /// `ImpactPrediction::miss_distance_m`; pass `std::nullopt` when
    /// no target is set (no impact-vs-target distance is computed).
    static ImpactPrediction predict(
        const ImpactState&  state,
        const ImpactConfig& cfg,
        const DispersionConfig& dispersion = DispersionConfig{},
        std::optional<Eigen::Vector3d> target_pos_ned_m = std::nullopt);
};

}  // namespace jihad::estimator
