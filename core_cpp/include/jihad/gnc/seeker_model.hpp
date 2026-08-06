/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional

// jihad/gnc/seeker_model.hpp — Tactical seeker simulation (R3.6.3).
//
// Purpose
// -------
// Provides a deterministic seeker measurement model that converts a "truth"
// `TargetState` into a noise-corrupted `SeekerMeasurement` carrying:
//   * a body-frame line-of-sight (LOS) unit vector,
//   * a body-frame LOS rate (deg/s),
//   * a range estimate (active/semi-active seekers only),
//   * a signal-to-noise ratio (dB) and lock flag.
//
// The seeker fuses three independent failure modes:
//   1. **Field of view (FOV)** — half-angle gate (in radians).
//   2. **Range** — minimum / maximum effective range per seeker class.
//   3. **Acquisition probability** — Marcum-Q approximation: P_lock decays
//      smoothly from 1.0 at high SNR to 0.0 at low SNR.
//
// LOS noise model: angle-random-walk (ARW) on each axis plus a slowly
// drifting bias.  Both are deterministic per-call (no internal RNG):
// the caller seeds two independent Gaussians and the model applies them.
// This keeps the parity with Python bit-exact and matches the FP
// determinism rules (`-ffp-contract=off`, no `std::pow(x, 2)`).
//
// Variants (`SeekerKind`):
//   * **IR** — passive infrared, no range, narrow FOV.
//   * **RFActive** — onboard radar; range available.
//   * **RFSemiActive** — illuminator-dependent; range available but jam-prone.
//   * **Optical** — visible-band, no range, day-only (sun_zenith gate).
//   * **Multispectral** — combines IR + visible bands; no range.
//
// References
// ----------
//   * Zarchan, "Tactical and Strategic Missile Guidance", 6th ed., ch. 16.
//   * Skolnik, "Radar Handbook", 3rd ed., ch. 2 (Marcum's Q).
//   * MIL-STD-1797 §4.5 for FOV definitions.
//
// Determinism
// -----------
//   * No internal RNG.  The caller supplies the two Gaussian samples per
//     measurement (`noise_arw_body`, `noise_bias_body`) — Python parity
//     therefore reduces to exact arithmetic.
//   * No transcendentals on the hot path beyond `sqrt` / `acos` (both
//     guaranteed bit-exact under `-ffp-contract=off`).
//
// @req SR-SEE-001, SR-SEE-002, SR-SEE-003, SR-SEE-004

#pragma once

#include "jihad/common/types.hpp"
#include "jihad/gnc/gimbal_control.hpp"
#include "jihad/gnc/scene_matcher.hpp"
#include "jihad/gnc/smoke_obscuration.hpp"
#include "jihad/gnc/types.hpp"

#include <Eigen/Dense>

#include <string>
#include <vector>

namespace jihad::gnc {

// ---------------------------------------------------------------------------
// Seeker variant
// ---------------------------------------------------------------------------
// CLOSED-ENUM (Rule #24): adding SeekerKind requires:
//   - 5 switch/case sites (grep "case SeekerKind" — 13 files reference it)
//   - seeker_model.cpp, gnc_factories.py, wizard Page33, hal/i_seeker.hpp
//   - DAL B reviewer pass (seeker drives terminal guidance mode selection)
// Rationale: 5 modalities cover tactical/strategic seeker families.
enum class SeekerKind {
    IR,             // passive IR — angle-only, no range
    RFActive,       // onboard radar — angle + range
    RFSemiActive,   // illuminator-cued — angle + range, jam-prone
    Optical,        // visible-band — angle-only, daylight gated
    Multispectral,  // IR + visible — angle-only, day/night robust
};

const char* seeker_kind_name(SeekerKind k) noexcept;

// ---------------------------------------------------------------------------
// Per-seeker static parameters
// ---------------------------------------------------------------------------
struct SeekerSpec {
    SeekerKind kind = SeekerKind::IR;

    // Geometry
    Scalar fov_half_angle_rad = 0.087;   // ±5° default
    Scalar boresight_az_rad   = 0.0;     // body-frame azimuth offset
    Scalar boresight_el_rad   = 0.0;     // body-frame elevation offset

    // Range (RFActive/RFSemiActive use these; passive seekers ignore)
    Scalar min_range_m = 50.0;
    Scalar max_range_m = 30000.0;

    // SNR + lock
    Scalar snr_threshold_db    = 8.0;    // below → P(lock)=0
    Scalar snr_saturation_db   = 25.0;   // above → P(lock)=1
    Scalar reference_range_m   = 1000.0; // SNR(R_ref) = nominal_snr_db
    Scalar nominal_snr_db      = 20.0;   // at reference_range_m
    Scalar range_snr_exponent  = 4.0;    // RF: ~R^4, IR: ~R^2 (configurable)

    // Noise (callers supply samples; these are the std-devs the calls
    // expect, used for diagnostics and for σ-aware tests).
    Scalar arw_sigma_rad   = 5.0e-4;     // per-axis ARW std-dev
    Scalar bias_sigma_rad  = 1.0e-3;     // slowly drifting bias std-dev

    // Optical-only: requires sun above horizon AND target lit
    Scalar daylight_zenith_max_rad = 1.5708; // π/2 = horizon

    // ── J-R11.6.4 — DSMAC scene-matching position fix ───────────────────
    //
    // When `enable_dsmac` is true AND a scene database has been loaded
    // via `SeekerModel::load_scene_database`, AND
    // `SeekerInputs::current_image` is non-empty, the seeker's
    // `measure()` runs the DSMAC pipeline (`match_scene` from
    // `scene_matcher.hpp`) on the live downward-looking patch and
    // populates the four `SeekerMeasurement::dsmac_*` /
    // `has_position_fix` / `position_fix_world` outputs alongside the
    // standard angle-only / range / SNR pipeline.  The DSMAC branch is
    // ADDITIVE — the FOV gate, the SNR-driven `p_lock`, and the LOS
    // rate are still computed exactly as before.  A DSMAC failure
    // (verdict `NoFix`, `EmptyDatabase`, or `MultipleStrongMatches`)
    // never breaks the seeker; the missile continues on INS dead
    // reckoning until the next fix opportunity.
    //
    // Default `enable_dsmac == false` preserves strict backward
    // compatibility with the R3.6.3 / R11.5.2 measurement contract.
    //
    // References: Henkel (1982) SPIE 358; DMA (1992) AIAA-92-1064.
    // @req SR-SEE-DSMAC-001
    bool   enable_dsmac           = false;

    // Half-extent (in pixels) of the integer-offset DSMAC scan area
    // centred on the INS-predicted nadir.  Total trials per
    // (template, scale) = (2·W + 1)².  Tomahawk DSMAC II used W ≈ 50
    // for a ± 50 m drift envelope at 1 px/m; 32 is a smaller default
    // sized for the unit-test patches and the bench-trial fixtures.
    int    dsmac_search_window_px = 32;

    // Minimum peak normalised cross-correlation for a DSMAC position
    // fix to be reported as `has_position_fix = true`.  Below this
    // floor the verdict cascade in `scene_matcher` returns `NoFix`
    // and the seeker leaves `has_position_fix` false.  0.6 matches
    // the lower end of the Tomahawk DSMAC II ground-test sweet spot
    // (0.65–0.85) and is the most permissive number that still
    // rejects uncorrelated noise patches at 24×24 templates.
    Scalar dsmac_min_correlation  = 0.6;

    // J-R11.5.2 — Smoke obscuration gate.  When the LOS-integrated
    // transmittance through all `SeekerInputs::smoke_screens` falls
    // below this threshold the seeker reports
    // `FailReason::ObscuredByCountermeasure` and lock is lost.  The
    // default 0.05 (≈ −13 dB) matches the visible-band detection
    // floor used by the atmospheric transmittance primitive
    // (`atmospheric_transmittance.hpp`).
    Scalar low_transmittance_threshold = 0.05;

    // ── J-R11.3.2 / J-R11.3.3 — Gimbal-stabilised seeker switch ────────
    //
    // When `is_gimballed = true`, `SeekerModel::measure()` replaces
    // the strap-down FOV half-angle gate with a check against the
    // gimbal's mechanical envelope (`gimbal.dynamics.angle_limit_rad`).
    // The gimbal is assumed to point the boresight AT the LOS — so
    // as long as the LOS (az, el) sits inside the gimbal travel
    // limits, the seeker locks; beyond the limits the seeker reports
    // `FailReason::OutOfFov` (the gimbal cannot mechanically reach
    // the target).
    //
    // The full stateful per-tick gimbal stepping (using
    // `GimbalControlLoop`) belongs to the offline Stage-4
    // `simulate_seeker_trace` runner — a future session will extend
    // that path. The in-measure hook here is the simple
    // "is the LOS still within the gimbal envelope?" gate.
    //
    // Default `is_gimballed = false` preserves bit-exact backward
    // compatibility with the R3.6.3 / R11.5.2 / R11.6.4 strap-down
    // measurement contract — when false the `gimbal` member is
    // never read.
    //
    // @req SR-DSN-GIMBAL-INTEGRATION-001
    bool is_gimballed = false;

    // Per-spec gimbal configuration. Read ONLY when
    // `is_gimballed = true`; otherwise zero-/default-initialised
    // garbage in `gimbal.dynamics` is intentionally ignored
    // (validation only happens inside the gimbal step which the
    // strap-down branch never invokes).
    GimbalControlSpec gimbal{};
};

// ---------------------------------------------------------------------------
// Per-call dynamic inputs (separated from spec so callers can vary noise
// samples without copying the whole spec)
// ---------------------------------------------------------------------------
struct SeekerInputs {
    NavState     vehicle;          // own state (NED + body quat)
    TargetState  target;           // truth target (NED-launch frame)

    // Caller-supplied Gaussian samples — deterministic noise injection.
    Eigen::Matrix<Scalar, 3, 1, Eigen::DontAlign> arw_body =
        Eigen::Matrix<Scalar, 3, 1, Eigen::DontAlign>::Zero();
    Eigen::Matrix<Scalar, 3, 1, Eigen::DontAlign> bias_body =
        Eigen::Matrix<Scalar, 3, 1, Eigen::DontAlign>::Zero();

    // Environment (Optical seeker uses sun zenith)
    Scalar sun_zenith_rad   = 0.0;       // 0 = sun overhead, π = back side
    bool   illuminator_on   = true;      // RFSemiActive only

    // Legacy RF jamming shortcut.  When `smoke_screens` is empty this
    // flag preserves the pre-J-R11.5.2 behaviour: RF/RFSemiActive
    // seekers report `FailReason::Jammed` and lock immediately.
    // When `smoke_screens` is non-empty the physics-based smoke
    // pipeline below is authoritative and this flag is ignored — the
    // operator is expected to model smoke as `SmokeInstance`s instead
    // of via the boolean shortcut.
    bool   countermeasure   = false;

    // Optional smoke clouds intersecting the LOS.  Empty by default
    // (backward-compat: pre-J-R11.5.2 seekers see no smoke).  When
    // non-empty the seeker runs `evaluate_multiple_instances` against
    // the missile→target LOS, multiplies the resulting transmittance
    // into the linear SNR, and trips
    // `FailReason::ObscuredByCountermeasure` if the LOS-integrated
    // transmittance falls below `SeekerSpec::low_transmittance_threshold`.
    std::vector<SmokeInstance> smoke_screens{};

    // Current simulation time (seconds since the SmokeInstance
    // `deploy_time_s` reference).  Only consumed by the smoke
    // pipeline; ignored when `smoke_screens` is empty.
    Scalar t_now_s          = 0.0;

    // LOS discretisation for the smoke integral.  1 m is adequate
    // for cloud radii of tens of metres; use 0.5 m for grazing
    // geometries.  See `SmokeObscurationQuery::integration_step_m`.
    Scalar smoke_integration_step_m = 1.0;

    // ── J-R11.6.4 — DSMAC live image ────────────────────────────────────
    //
    // Downward-looking grayscale patch supplied by the seeker's
    // visible/IR sensor at fix time.  Pixel encoding is free as long
    // as it matches the encoding used when the reference templates
    // were captured (NCC is invariant to affine intensity
    // transforms — see `scene_matcher.hpp`).  Empty by default so
    // pre-J-R11.6.4 callers that never touch DSMAC remain bit-exact
    // with the historical measurement contract.
    Eigen::MatrixXd current_image{};

    // Live-image scale in pixels per metre on the ground.  Used by
    // `match_scene` to convert the best-match pixel offset into a
    // metre-domain world delta.  Typically equal to the reference
    // template's `pixels_per_meter`; when they differ the multi-scale
    // sweep absorbs the mismatch up to ± 10 %.
    Scalar          current_image_ppm = 1.0;

    // INS-predicted world (x, y) position at fix time.  The DSMAC
    // search window is centred on this estimate so the matcher only
    // has to absorb post-last-fix INS drift, not the entire mission
    // range.  Default zero matches the unit-test patches that live
    // in a local launch-centred tangent plane.
    Eigen::Matrix<Scalar, 2, 1, Eigen::DontAlign> expected_position_m =
        Eigen::Matrix<Scalar, 2, 1, Eigen::DontAlign>::Zero();
};

// ---------------------------------------------------------------------------
// Output measurement
// ---------------------------------------------------------------------------
struct SeekerMeasurement {
    bool locked = false;

    // body-frame LOS unit vector (only valid when locked=true)
    Eigen::Matrix<Scalar, 3, 1, Eigen::DontAlign> los_unit_body =
        Eigen::Matrix<Scalar, 3, 1, Eigen::DontAlign>::UnitX();

    // body-frame LOS rate (deg/s) — finite-diff free; computed analytically
    // from relative kinematics.  Zero when first measurement (no history).
    Eigen::Matrix<Scalar, 3, 1, Eigen::DontAlign> los_rate_body_dps =
        Eigen::Matrix<Scalar, 3, 1, Eigen::DontAlign>::Zero();

    Scalar range_m = -1.0;          // -1 → unavailable (passive seekers)
    Scalar snr_db  = 0.0;
    Scalar p_lock  = 0.0;           // probability of lock (diagnostic)

    // CLOSED-ENUM (Rule #24): adding SeekerOutput::FailReason requires:
    //   - seeker_model.cpp (measure() branch that sets the new reason)
    //   - test_seeker_model.cpp + downstream guidance fail-loud handlers
    //   - DAL B reviewer pass (drives lock-loss and re-engage logic)
    // Rationale: 7 reasons cover the complete seeker lock-failure taxonomy
    // (geometric: FOV / range / SNR; modality: illuminator / jam / daylight;
    // R11.5.2: smoke obscuration). A new value = new physics gate, not
    // an enum extension.
    // Reason why lock failed, populated when locked=false.
    enum class FailReason {
        None = 0,
        OutOfFov,
        OutOfRange,
        SnrTooLow,
        IlluminatorOff,
        Jammed,
        DaylightFailure,
        // J-R11.5.2 — LOS-integrated smoke transmittance fell below
        // `SeekerSpec::low_transmittance_threshold`.  Distinct from
        // `Jammed` because the upstream physics is Beer–Lambert
        // visible-band extinction (CS / WP / HC / DieselFog), not
        // RF jamming, and the recovery action is different
        // (re-engage from a different aspect angle, not anti-jam
        // pulse strategies).
        ObscuredByCountermeasure,
    } fail_reason = FailReason::None;

    // J-R11.5.2 — LOS-integrated transmittance from the smoke
    // pipeline.  1.0 means no smoke contribution (default / empty
    // `SeekerInputs::smoke_screens`).  Lower values indicate the
    // missile→target ray traversed one or more cloud spheres.
    Scalar smoke_transmittance = 1.0;

    // ── J-R11.6.4 — DSMAC position-fix outputs ──────────────────────────
    //
    // Populated only when the DSMAC pipeline ran AND returned verdict
    // `Fix`.  In every other case (DSMAC disabled, empty database,
    // empty live image, NoFix / MultipleStrongMatches / EmptyDatabase
    // / OutOfSearchWindow), `has_position_fix` stays `false` and the
    // remaining DSMAC fields stay at their default zero values.  The
    // missile is expected to continue dead-reckoning on INS until the
    // next fix opportunity — a DSMAC failure is not a lock loss.
    //
    // @req SR-SEE-DSMAC-001
    bool has_position_fix = false;

    // World-frame (x, y, z) position fix derived from the best
    // (template, scale, offset) triple, with `z = 0` because DSMAC
    // operates in the local horizontal ground plane.  Meaningful only
    // when `has_position_fix == true`.
    Eigen::Matrix<Scalar, 3, 1, Eigen::DontAlign> position_fix_world =
        Eigen::Matrix<Scalar, 3, 1, Eigen::DontAlign>::Zero();

    // Peak normalised cross-correlation reported by DSMAC.  Higher is
    // better; the verdict cascade uses `SeekerSpec::dsmac_min_correlation`
    // as the floor for a valid `Fix`.  Reported on every DSMAC
    // invocation (even when the verdict is not `Fix`) for downstream
    // diagnostics and quick-look plots; defaults to 0 when DSMAC did
    // not run.
    Scalar dsmac_correlation = 0.0;

    // Heuristic 1-σ position-error estimate (metres) reported by
    // DSMAC's `position_error_estimate_m` field.  Falls back to
    // `SceneMatcherSpec::grid_size_m` when NCC is too low to support
    // a tighter estimate.  Reported on every DSMAC invocation,
    // defaults to 0 when DSMAC did not run.
    Scalar dsmac_position_error_estimate_m = 0.0;
};

const char* fail_reason_label(SeekerMeasurement::FailReason r) noexcept;

// ---------------------------------------------------------------------------
// Stateless seeker model — the same instance can serve multiple seekers
// because all parameters live on the call site (`spec` + `inputs`).
// ---------------------------------------------------------------------------
class SeekerModel {
   public:
    SeekerModel() = default;

    // Single measurement.  Throws std::invalid_argument on bad spec.
    SeekerMeasurement measure(const SeekerSpec& spec,
                              const SeekerInputs& inputs) const;

    // ── J-R11.6.4 — DSMAC scene-database loader ────────────────────────
    //
    // Install the FlightGncPackage DSMAC reference-template database that
    // `measure()` will correlate against when `SeekerSpec::enable_dsmac`
    // is true.  The vector is copied so the caller can free its source
    // immediately.  Passing an empty vector clears the database
    // (subsequent `measure()` calls leave `has_position_fix` false
    // even when DSMAC is enabled).
    //
    // The seeker uses the algorithmic defaults from `SceneMatcherSpec`
    // for everything except `correlation_threshold` and
    // `search_window_pixels`, which are taken from
    // `SeekerSpec::dsmac_min_correlation` and
    // `SeekerSpec::dsmac_search_window_px` respectively.  Callers
    // wanting finer-grained control (multiscale toggle, template-size
    // guards) can install `templates` here and additionally supply a
    // custom `SceneMatcherSpec` via `set_scene_matcher_spec(...)`.
    //
    // @req SR-SEE-DSMAC-001
    void load_scene_database(std::vector<ReferenceTemplate> templates);

    // Override the algorithmic configuration applied during the DSMAC
    // sweep.  Optional — when not called, `SceneMatcherSpec{}` defaults
    // are used (with `correlation_threshold` /
    // `search_window_pixels` overlaid from the active `SeekerSpec`).
    void set_scene_matcher_spec(const SceneMatcherSpec& spec);

    // Read-only access to the currently installed template count.
    // Zero when no database has been loaded.
    std::size_t scene_database_size() const noexcept
    {
        return scene_db_.size();
    }

    // ---- Helpers (pure, free-function semantics) ----------------------

    // Convert a NED-launch position into the vehicle body frame using
    // the vehicle's quaternion (scalar-first).
    static Eigen::Matrix<Scalar, 3, 1>
    ned_to_body(const Eigen::Matrix<Scalar, 4, 1>& quat_body_to_ned,
                const Eigen::Matrix<Scalar, 3, 1>& v_ned);

    // Half-angle FOV gate — true when |angle(boresight, los)| ≤ fov/2.
    static bool in_fov(const Eigen::Matrix<Scalar, 3, 1>& los_body,
                       Scalar boresight_az_rad,
                       Scalar boresight_el_rad,
                       Scalar fov_half_angle_rad) noexcept;

    // Range-based SNR: snr_db = nominal + 10*n*log10(R_ref/R)
    static Scalar snr_db_at_range(Scalar nominal_snr_db,
                                  Scalar reference_range_m,
                                  Scalar range_m,
                                  Scalar exponent) noexcept;

    // Smooth probability ramp: 0 below threshold, 1 above saturation,
    // cubic in-between (Hermite smoothstep).
    static Scalar p_lock_from_snr(Scalar snr_db,
                                  Scalar threshold_db,
                                  Scalar saturation_db) noexcept;

    // Body-frame LOS rate from relative kinematics.
    // omega_los = (r × v) / |r|^2 (in body frame, both vectors body-frame)
    static Eigen::Matrix<Scalar, 3, 1>
    los_rate_body(const Eigen::Matrix<Scalar, 3, 1>& rel_pos_body,
                  const Eigen::Matrix<Scalar, 3, 1>& rel_vel_body) noexcept;

   private:
    // J-R11.6.4 — DSMAC state held across `measure()` invocations.
    // Empty by default so the legacy stateless behaviour is preserved
    // until `load_scene_database` is called.
    std::vector<ReferenceTemplate> scene_db_{};
    SceneMatcherSpec               scene_matcher_spec_{};
    bool                           scene_matcher_spec_overridden_ = false;
};

}  // namespace jihad::gnc
