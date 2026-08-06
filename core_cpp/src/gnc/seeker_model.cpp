// SPDX-License-Identifier: Apache-2.0
// jihad/gnc/seeker_model.cpp — R3.6.3 implementation.
// @req SR-SEE-001..004
//
// CATEGORY: flight_optional

#include "jihad/common/no_exceptions.hpp"
#include "jihad/gnc/scene_matcher.hpp"
#include "jihad/gnc/seeker_gimbal.hpp"
#include "jihad/gnc/seeker_model.hpp"
#include "jihad/gnc/seeker_snr.hpp"
#include "jihad/gnc/seeker_spectral.hpp"
#include "jihad/gnc/smoke_obscuration.hpp"
#include "jihad/math/quaternion.hpp"

#include <algorithm>
#include <cmath>
#include <stdexcept>
#include <utility>
#include <vector>

namespace jihad::gnc {

// Rule #23 drift guard — the lightweight seeker_spectral.hpp kind indices MUST
// mirror SeekerKind so the shared spectral gate (consumed by both this analyser
// and the LIVE SeekerLosModel) can never diverge from the enum.
static_assert(static_cast<int>(SeekerKind::IR) == kSeekerKindIR);
static_assert(static_cast<int>(SeekerKind::RFActive) == kSeekerKindRFActive);
static_assert(static_cast<int>(SeekerKind::RFSemiActive) ==
              kSeekerKindRFSemiActive);
static_assert(static_cast<int>(SeekerKind::Optical) == kSeekerKindOptical);
static_assert(static_cast<int>(SeekerKind::Multispectral) ==
              kSeekerKindMultispectral);

namespace {

constexpr Scalar kEpsilon = 1.0e-12;

Eigen::Matrix3d quat_to_rot_body_to_ned(
    const Eigen::Matrix<Scalar, 4, 1>& q)
{
    return math::quaternion_to_rotation_matrix(q);
}

}  // namespace

// ---------------------------------------------------------------------------
const char* seeker_kind_name(SeekerKind k) noexcept
{
    switch (k) {
        case SeekerKind::IR:            return "ir";
        case SeekerKind::RFActive:      return "rf_active";
        case SeekerKind::RFSemiActive:  return "rf_semi_active";
        case SeekerKind::Optical:       return "optical";
        case SeekerKind::Multispectral: return "multispectral";
    }
    return "unknown";
}

// ---------------------------------------------------------------------------
const char* fail_reason_label(SeekerMeasurement::FailReason r) noexcept
{
    using FR = SeekerMeasurement::FailReason;
    switch (r) {
        case FR::None:             return "none";
        case FR::OutOfFov:         return "out_of_fov";
        case FR::OutOfRange:       return "out_of_range";
        case FR::SnrTooLow:        return "snr_too_low";
        case FR::IlluminatorOff:   return "illuminator_off";
        case FR::Jammed:                   return "jammed";
        case FR::DaylightFailure:          return "daylight_failure";
        case FR::ObscuredByCountermeasure: return "obscured_by_countermeasure";
    }
    return "unknown";
}

// ---------------------------------------------------------------------------
Eigen::Matrix<Scalar, 3, 1> SeekerModel::ned_to_body(
    const Eigen::Matrix<Scalar, 4, 1>& q_body_to_ned,
    const Eigen::Matrix<Scalar, 3, 1>& v_ned)
{
    const auto R = quat_to_rot_body_to_ned(q_body_to_ned);
    return R.transpose() * v_ned;
}

// ---------------------------------------------------------------------------
bool SeekerModel::in_fov(const Eigen::Matrix<Scalar, 3, 1>& los_body,
                         Scalar boresight_az_rad,
                         Scalar boresight_el_rad,
                         Scalar fov_half_angle_rad) noexcept
{
    if (los_body.norm() < kEpsilon) return false;

    // Boresight unit vector in body frame
    //   azimuth   = rotation about body-Z (yaw)   from +X
    //   elevation = rotation about body-Y (pitch) from horizontal
    // Convention: body +X forward, +Y right, +Z down.
    const Scalar ce = std::cos(boresight_el_rad);
    const Scalar se = std::sin(boresight_el_rad);
    const Scalar ca = std::cos(boresight_az_rad);
    const Scalar sa = std::sin(boresight_az_rad);
    Eigen::Matrix<Scalar, 3, 1> bs;
    bs << ce * ca, ce * sa, -se;            // -se: positive el lifts the nose

    Eigen::Matrix<Scalar, 3, 1> los = los_body.normalized();
    const Scalar dot = std::clamp(bs.dot(los), Scalar(-1.0), Scalar(1.0));
    const Scalar angle = std::acos(dot);
    return angle <= fov_half_angle_rad;
}

// ---------------------------------------------------------------------------
Scalar SeekerModel::snr_db_at_range(Scalar nominal_snr_db,
                                    Scalar reference_range_m,
                                    Scalar range_m,
                                    Scalar exponent) noexcept
{
    // Rule #23 — delegate to the shared range→SNR primitive (the SAME math the
    // LIVE in-the-loop seeker uses, so report and intercept never drift).
    return ::jihad::gnc::snr_db_at_range(nominal_snr_db, reference_range_m,
                                         range_m, exponent);
}

// ---------------------------------------------------------------------------
Scalar SeekerModel::p_lock_from_snr(Scalar snr_db,
                                    Scalar threshold_db,
                                    Scalar saturation_db) noexcept
{
    // Rule #23 — delegate to the shared SNR→lock primitive.
    return ::jihad::gnc::p_lock_from_snr(snr_db, threshold_db, saturation_db);
}

// ---------------------------------------------------------------------------
Eigen::Matrix<Scalar, 3, 1> SeekerModel::los_rate_body(
    const Eigen::Matrix<Scalar, 3, 1>& rel_pos_body,
    const Eigen::Matrix<Scalar, 3, 1>& rel_vel_body) noexcept
{
    const Scalar r2 = rel_pos_body.squaredNorm();
    if (r2 < kEpsilon) return Eigen::Matrix<Scalar, 3, 1>::Zero();
    return rel_pos_body.cross(rel_vel_body) / r2;
}

// ---------------------------------------------------------------------------
SeekerMeasurement SeekerModel::measure(const SeekerSpec& spec,
                                       const SeekerInputs& inputs) const
{
    if (spec.fov_half_angle_rad <= 0.0) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument("SeekerSpec: fov_half_angle_rad must be > 0"));
    }
    if (spec.snr_saturation_db < spec.snr_threshold_db) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "SeekerSpec: snr_saturation_db must be >= snr_threshold_db"));
    }
    if (spec.reference_range_m <= 0.0) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "SeekerSpec: reference_range_m must be > 0"));
    }
    if (spec.min_range_m < 0.0 || spec.max_range_m <= spec.min_range_m) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "SeekerSpec: invalid range bounds"));
    }

    using FR = SeekerMeasurement::FailReason;
    SeekerMeasurement out;

    // ---- Gather positions/velocities in body frame ----------------------
    Eigen::Matrix<Scalar, 3, 1> rel_pos_ned;
    rel_pos_ned[0] = inputs.target.pos_ned_launch[0] - inputs.vehicle.pos_ned[0];
    rel_pos_ned[1] = inputs.target.pos_ned_launch[1] - inputs.vehicle.pos_ned[1];
    rel_pos_ned[2] = inputs.target.pos_ned_launch[2] - inputs.vehicle.pos_ned[2];

    Eigen::Matrix<Scalar, 3, 1> rel_vel_ned;
    rel_vel_ned[0] = inputs.target.vel_ned[0] - inputs.vehicle.vel_ned[0];
    rel_vel_ned[1] = inputs.target.vel_ned[1] - inputs.vehicle.vel_ned[1];
    rel_vel_ned[2] = inputs.target.vel_ned[2] - inputs.vehicle.vel_ned[2];

    const Scalar range = rel_pos_ned.norm();

    Eigen::Matrix<Scalar, 4, 1> q;
    q[0] = inputs.vehicle.quat[0];
    q[1] = inputs.vehicle.quat[1];
    q[2] = inputs.vehicle.quat[2];
    q[3] = inputs.vehicle.quat[3];

    const Eigen::Matrix<Scalar, 3, 1> rel_pos_body = ned_to_body(q, rel_pos_ned);
    const Eigen::Matrix<Scalar, 3, 1> rel_vel_body = ned_to_body(q, rel_vel_ned);

    // ---- Range gating (active/semi-active only) -------------------------
    const bool has_range = (spec.kind == SeekerKind::RFActive
                         || spec.kind == SeekerKind::RFSemiActive);
    if (has_range) {
        out.range_m = range;
        if (range < spec.min_range_m || range > spec.max_range_m) {
            out.fail_reason = FR::OutOfRange;
            return out;
        }
    } else {
        out.range_m = -1.0;
    }

    // ---- Variant-specific (spectral / environment) gates ----------------
    // Rule #23 — delegate to the shared spectral primitive (the SAME gate the
    // LIVE SeekerLosModel uses, so report and intercept never drift).
    switch (seeker_spectral_check(static_cast<int>(spec.kind),
                                  inputs.illuminator_on, inputs.countermeasure,
                                  inputs.sun_zenith_rad,
                                  spec.daylight_zenith_max_rad)) {
        case SeekerSpectralFail::IlluminatorOff:
            out.fail_reason = FR::IlluminatorOff;
            return out;
        case SeekerSpectralFail::Jammed:
            out.fail_reason = FR::Jammed;
            return out;
        case SeekerSpectralFail::DaylightFailure:
            out.fail_reason = FR::DaylightFailure;
            return out;
        case SeekerSpectralFail::None:
            break;
    }

    // ---- LOS unit + noise ----------------------------------------------
    if (range < kEpsilon) {
        out.fail_reason = FR::OutOfFov;        // collocated → no resolution
        return out;
    }
    Eigen::Matrix<Scalar, 3, 1> los_clean = rel_pos_body / range;
    // Add ARW (per-axis Gaussian) + drifting bias.
    Eigen::Matrix<Scalar, 3, 1> los_noisy = los_clean;
    los_noisy[0] += spec.arw_sigma_rad  * inputs.arw_body[0]
                  + spec.bias_sigma_rad * inputs.bias_body[0];
    los_noisy[1] += spec.arw_sigma_rad  * inputs.arw_body[1]
                  + spec.bias_sigma_rad * inputs.bias_body[1];
    los_noisy[2] += spec.arw_sigma_rad  * inputs.arw_body[2]
                  + spec.bias_sigma_rad * inputs.bias_body[2];
    if (los_noisy.norm() < kEpsilon) {
        out.fail_reason = FR::OutOfFov;
        return out;
    }
    los_noisy.normalize();
    out.los_unit_body = los_noisy;

    // ---- FOV gate -------------------------------------------------------
    //
    // J-R11.3.3 — when the operator opts the seeker into gimbal
    // stabilisation (`spec.is_gimballed = true`), the effective
    // FOV widens from the optical half-angle to the gimbal's
    // mechanical envelope. The gimbal is assumed to point the
    // boresight AT the LOS, so the FOV-relative angle becomes
    // ~0 by construction — the binding check is whether the LOS
    // (az, el) lies inside the gimbal travel limits.
    //
    // When `is_gimballed = false` (default), the legacy strap-down
    // FOV gate runs unchanged — every R3.6.3 / R11.5.2 / R11.6.4
    // parity test must remain bit-exact.
    if (spec.is_gimballed) {
        const std::array<Scalar, 2>& glim = spec.gimbal.dynamics.angle_limit_rad;
        // Rule #23 — shared gimbal-envelope gate (the SAME geometry the LIVE
        // SeekerLosModel uses, so report and intercept never drift). The gimbal
        // points the boresight at the LOS, so the optical FOV gate is satisfied
        // by construction; the binding check is the az/el travel envelope.
        if (!gimbal_within_envelope(los_noisy[0], los_noisy[1], los_noisy[2],
                                    glim[0], glim[1])) {
            out.fail_reason = FR::OutOfFov;
            return out;
        }
        // Inside the envelope — fall through to the SNR / smoke / lock pipeline.
    } else {
        if (!in_fov(los_noisy,
                    spec.boresight_az_rad,
                    spec.boresight_el_rad,
                    spec.fov_half_angle_rad)) {
            out.fail_reason = FR::OutOfFov;
            return out;
        }
    }

    // ---- SNR + lock probability ----------------------------------------
    Scalar snr{};
    if (has_range) {
        snr = snr_db_at_range(spec.nominal_snr_db,
                              spec.reference_range_m,
                              range,
                              spec.range_snr_exponent);
    } else {
        // Passive seekers: use radiometric ~R^2 falloff as default unless
        // the caller overrode `range_snr_exponent`.
        const Scalar n = spec.range_snr_exponent > 0.0
                       ? spec.range_snr_exponent
                       : 2.0;
        snr = snr_db_at_range(spec.nominal_snr_db,
                              spec.reference_range_m,
                              range,
                              n);
    }

    // ---- Smoke obscuration (J-R11.5.2) ---------------------------------
    // Beer–Lambert LOS-integrated transmittance from any deployed
    // `SmokeInstance`s. Applied multiplicatively to the linear-SNR
    // (equivalently additive in dB) so a single CS canister
    // (~0.5–0.7 transmittance) shaves a few dB, while a saturated
    // WP screen (~1e-3) collapses SNR by ≥ 30 dB and trips
    // `FailReason::ObscuredByCountermeasure`.
    if (!inputs.smoke_screens.empty()) {
        SmokeObscurationQuery q;
        q.t_now_s = inputs.t_now_s;
        q.observer_position_m << inputs.vehicle.pos_ned[0],
                                 inputs.vehicle.pos_ned[1],
                                 inputs.vehicle.pos_ned[2];
        q.target_position_m   << inputs.target.pos_ned_launch[0],
                                 inputs.target.pos_ned_launch[1],
                                 inputs.target.pos_ned_launch[2];
        q.integration_step_m  = inputs.smoke_integration_step_m > 0.0
                              ? inputs.smoke_integration_step_m
                              : 1.0;

        const SmokeObscurationResult sm =
            evaluate_multiple_instances(inputs.smoke_screens, q);
        out.smoke_transmittance = sm.transmittance;

        if (sm.transmittance < spec.low_transmittance_threshold) {
            // Effectively opaque LOS — skip the SNR/lock computation,
            // surface the dedicated fail reason.  Clamp snr_db so
            // downstream diagnostics never see −inf.
            snr = (sm.transmittance > kEpsilon)
                ? snr + 10.0 * std::log10(sm.transmittance)
                : spec.snr_threshold_db - 100.0;
            out.snr_db = snr;
            out.p_lock = 0.0;
            out.fail_reason = FR::ObscuredByCountermeasure;
            return out;
        }
        // Smoke present but partially transparent: degrade the SNR.
        snr += 10.0 * std::log10(sm.transmittance);
    }

    out.snr_db = snr;
    out.p_lock = p_lock_from_snr(snr,
                                 spec.snr_threshold_db,
                                 spec.snr_saturation_db);
    if (out.p_lock <= 0.0) {
        out.fail_reason = FR::SnrTooLow;
        return out;
    }

    // ---- LOS rate ------------------------------------------------------
    const auto omega = los_rate_body(rel_pos_body, rel_vel_body);
    const Scalar rad_to_dps = 180.0 / 3.14159265358979323846;
    out.los_rate_body_dps[0] = omega[0] * rad_to_dps;
    out.los_rate_body_dps[1] = omega[1] * rad_to_dps;
    out.los_rate_body_dps[2] = omega[2] * rad_to_dps;

    out.locked = true;
    out.fail_reason = FR::None;

    // ---- DSMAC scene-matching position fix (J-R11.6.4) -----------------
    //
    // Runs ALONGSIDE the angle-tracking path above — it is additive,
    // not a replacement for the FOV / SNR / lock pipeline.  A
    // successful fix (`SceneMatchVerdict::Fix`) populates the four
    // `dsmac_*` / position_fix outputs; every other verdict leaves
    // them at their default zero values and the seeker continues on
    // INS dead-reckoning until the next fix opportunity.  This
    // behaviour matches the Tomahawk DSMAC II ground-test envelope
    // (DMA 1992 AIAA-92-1064) where a no-fix tick is the common
    // case along the cruise leg and only a small fraction of
    // pre-planned update points yield a clean correlation.
    //
    // Three guards short-circuit the matcher BEFORE any compute:
    //   1. `enable_dsmac` not requested by the operator.
    //   2. No scene database installed yet (caller has not invoked
    //      `load_scene_database` — typical at boot before the route
    //      preload completes).
    //   3. The current live image is empty (the seeker frame is
    //      either pre-acquisition or the optical chain has not yet
    //      produced a usable frame).
    //
    // Each guard leaves `has_position_fix = false` and skips the
    // matcher entirely, so the DSMAC branch costs zero CPU time in
    // the common case.
    if (spec.enable_dsmac &&
        !scene_db_.empty() &&
        inputs.current_image.size() > 0)
    {
        SceneMatcherSpec ms = scene_matcher_spec_overridden_
            ? scene_matcher_spec_
            : SceneMatcherSpec{};
        ms.correlation_threshold = spec.dsmac_min_correlation;
        ms.search_window_pixels  = spec.dsmac_search_window_px;

        SceneMatcherQuery query;
        query.live_image                = inputs.current_image;
        query.expected_position_m       = inputs.expected_position_m;
        query.expected_pixels_per_meter = inputs.current_image_ppm;

        const SceneMatchResult r = match_scene(ms, scene_db_, query);

        // Always echo the diagnostic fields, even on a non-Fix
        // verdict, so downstream telemetry / plots see the peak NCC
        // and the heuristic error estimate.
        out.dsmac_correlation                 = r.peak_correlation;
        out.dsmac_position_error_estimate_m   = r.position_error_estimate_m;

        // Only verdict `Fix` is a usable INS update.  The other
        // verdicts (NoFix, MultipleStrongMatches, OutOfSearchWindow,
        // EmptyDatabase) all leave `has_position_fix` false — the
        // seeker reports the failure to telemetry via the zero
        // `has_position_fix` flag and INS continues coasting.
        if (r.verdict == SceneMatchVerdict::Fix) {
            out.has_position_fix       = true;
            out.position_fix_world.x() = r.position_fix_m.x();
            out.position_fix_world.y() = r.position_fix_m.y();
            out.position_fix_world.z() = 0.0;
        }
    }

    return out;
}

// ---------------------------------------------------------------------------
// J-R11.6.4 — DSMAC scene-database accessors.  Member-level (not
// global) because callers typically pre-stage the database at
// mission load and keep it alive across thousands of `measure()`
// invocations along the cruise leg.  Moving the vector avoids the
// per-call copy that a `const std::vector&` parameter on
// `measure()` itself would require.
// ---------------------------------------------------------------------------
void SeekerModel::load_scene_database(std::vector<ReferenceTemplate> templates)
{
    scene_db_ = std::move(templates);
}

void SeekerModel::set_scene_matcher_spec(const SceneMatcherSpec& spec)
{
    scene_matcher_spec_            = spec;
    scene_matcher_spec_overridden_ = true;
}

}  // namespace jihad::gnc
