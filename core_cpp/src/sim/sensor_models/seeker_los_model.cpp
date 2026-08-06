// SPDX-License-Identifier: Apache-2.0
// jihad/sim/sensor_models/seeker_los_model.cpp — seeker LOS-rate chain.
//
// CATEGORY: design_only
//
// J-R7.CH7.1 — the LOS-rate estimator is the Zarchan Ch.7 TWO-STATE
// fading-memory filter (Table 7.1): the noisy LOS direction drives a recursive
// (û, û̇) estimator and the LOS rate is ω = û_est × û̇_est. There is NO explicit
// finite difference of the noisy measurement (the previous design) — the rate
// is built from the residual via the H gain, so its noise is bounded by β.
//
// IEEE 754 audit (Rule #12):
// - All scalar comparisons handle NaN: rejection on NaN, not acceptance.
// - The only division (the filter's H/dt) is gated by the filter's dt envelope;
//   the seeker also floors the range before the 1/|R| normalisation.
// - All sigma inputs floored implicitly by `gauss` (sigma <= 0 ⇒ 0, no draw).
// - Inline assertion density ≥ 1 per function (Holzmann Rule 5).

#include "jihad/sim/sensor_models/seeker_los_model.hpp"

#include "jihad/common/no_exceptions.hpp"
#include "jihad/gnc/seeker_snr.hpp"

#include <cmath>
#include <stdexcept>

namespace jihad::sim::sensor_models {

gnc::FadingMemoryFilter2<Vector3> SeekerLosModel::make_filter_(
    const SeekerLosConfig& cfg) {
    // β ∈ [0, 1): β = 0 is the legal finite-difference corner (no smoothing);
    // β → 1 freezes the estimate. Out-of-range is a config error — fail loud at
    // the gate (Rule #13), not a silent clamp.
    if (!std::isfinite(cfg.los_rate_filter_beta) ||
        cfg.los_rate_filter_beta < gnc::kFadingMemoryBetaMin ||
        cfg.los_rate_filter_beta >= gnc::kFadingMemoryBetaMax) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "SeekerLosConfig.los_rate_filter_beta out of envelope [0, 1) "
            "(0 = finite-difference corner, Zarchan Ch.7 memory factor)"));
    }
    return gnc::FadingMemoryFilter2<Vector3>::from_beta(cfg.los_rate_filter_beta);
}

SeekerLosModel::SeekerLosModel(SeekerLosConfig cfg, std::mt19937_64& rng)
    : cfg_(cfg), filter_(make_filter_(cfg)) {
    // Rule #32 envelope: reject unphysical noise sigmas at the gate (Rule #13).
    if (!std::isfinite(cfg_.angle_noise_sigma_rad) ||
        cfg_.angle_noise_sigma_rad < Scalar{0} ||
        cfg_.angle_noise_sigma_rad > kSeekerLosAngleSigmaMaxRad) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "SeekerLosConfig.angle_noise_sigma_rad out of envelope [0, 0.1]"));
    }
    if (!std::isfinite(cfg_.angle_bias_sigma_rad) ||
        cfg_.angle_bias_sigma_rad < Scalar{0} ||
        cfg_.angle_bias_sigma_rad > kSeekerLosAngleSigmaMaxRad) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "SeekerLosConfig.angle_bias_sigma_rad out of envelope [0, 0.1]"));
    }
    // Rule #32 envelope: the seeker sample interval Ts is the FIXED rate the
    // seeker samples the LOS (Zarchan Ch.7, decoupled from the integration step
    // H). 0 is the legacy "sample every tick" sentinel; any positive Ts must be
    // finite and within (0, kSeekerLosSampleIntervalMaxS]. The Ts/H integer
    // relation needs H, so it is enforced by the runner (Rule #13 fail loud at
    // the gate, not a silent clamp). NaN-safe: NaN fails every comparison.
    if (cfg_.sample_interval_s != Scalar{0} &&
        (!std::isfinite(cfg_.sample_interval_s) ||
         cfg_.sample_interval_s <= Scalar{0} ||
         cfg_.sample_interval_s > kSeekerLosSampleIntervalMaxS)) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "SeekerLosConfig.sample_interval_s out of envelope (0, 0.1] s "
            "(0 = sample-every-tick sentinel; Zarchan Ch.7 seeker sample "
            "interval Ts, must be an integer multiple of the sim dt)"));
    }
    // J-R7.CH8.1 — acquisition-gate envelope (Rule #32 / Rule #13). 0 = off for
    // every gate; any positive value must be finite + physical. NaN-safe.
    if (cfg_.fov_half_angle_rad != Scalar{0} &&
        (!std::isfinite(cfg_.fov_half_angle_rad) ||
         cfg_.fov_half_angle_rad < Scalar{0} ||
         cfg_.fov_half_angle_rad > kSeekerLosFovHalfAngleMaxRad)) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "SeekerLosConfig.fov_half_angle_rad out of envelope [0, pi/2] "
            "(0 = unlimited-FOV sentinel)"));
    }
    if (cfg_.min_range_m < Scalar{0} || !std::isfinite(cfg_.min_range_m) ||
        cfg_.max_range_m < Scalar{0} || !std::isfinite(cfg_.max_range_m)) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "SeekerLosConfig.{min,max}_range_m must be finite and >= 0 "
            "(0 = that-bound-off sentinel)"));
    }
    if (cfg_.min_range_m > Scalar{0} && cfg_.max_range_m > Scalar{0} &&
        cfg_.min_range_m >= cfg_.max_range_m) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "SeekerLosConfig: min_range_m must be < max_range_m when both set"));
    }
    // J-R7.CH8.2 — SNR-detection-gate envelope (Rule #32 / Rule #13). The SNR
    // gate is OFF when reference_range_m == 0 (the sentinel); a positive
    // calibration point requires the full SNR spec to be finite + physical.
    // NaN-safe: NaN fails every comparison ⇒ rejected at the gate, never a
    // silent clamp.
    if (cfg_.reference_range_m != Scalar{0}) {
        if (!std::isfinite(cfg_.reference_range_m) ||
            cfg_.reference_range_m < Scalar{0} ||
            cfg_.reference_range_m > kSeekerLosReferenceRangeMaxM) {
            JIHAD_THROW_OR_TRAP(std::invalid_argument(
                "SeekerLosConfig.reference_range_m out of envelope (0, 1e6] m "
                "(0 = SNR-gate-off sentinel)"));
        }
        if (!std::isfinite(cfg_.nominal_snr_db) ||
            cfg_.nominal_snr_db < kSeekerLosSnrDbMin ||
            cfg_.nominal_snr_db > kSeekerLosSnrDbMax) {
            JIHAD_THROW_OR_TRAP(std::invalid_argument(
                "SeekerLosConfig.nominal_snr_db out of envelope [-30, 80] dB"));
        }
        if (!std::isfinite(cfg_.snr_threshold_db) ||
            cfg_.snr_threshold_db < kSeekerLosSnrDbMin ||
            cfg_.snr_threshold_db > kSeekerLosSnrThresholdMaxDb) {
            JIHAD_THROW_OR_TRAP(std::invalid_argument(
                "SeekerLosConfig.snr_threshold_db out of envelope [-30, 60] dB"));
        }
        if (!std::isfinite(cfg_.range_snr_exponent) ||
            cfg_.range_snr_exponent < kSeekerLosSnrExponentMin ||
            cfg_.range_snr_exponent > kSeekerLosSnrExponentMax) {
            JIHAD_THROW_OR_TRAP(std::invalid_argument(
                "SeekerLosConfig.range_snr_exponent out of envelope [1, 6]"));
        }
    }
    // J-R7.CH8.4 — gimbal-envelope envelope (Rule #32 / Rule #13). Only when
    // gimballed; az ∈ (0, π], el ∈ (0, π/2]. NaN-safe.
    if (cfg_.is_gimballed) {
        if (!std::isfinite(cfg_.gimbal_az_limit_rad) ||
            cfg_.gimbal_az_limit_rad <= Scalar{0} ||
            cfg_.gimbal_az_limit_rad > kSeekerLosGimbalAzMaxRad) {
            JIHAD_THROW_OR_TRAP(std::invalid_argument(
                "SeekerLosConfig.gimbal_az_limit_rad out of envelope (0, pi]"));
        }
        if (!std::isfinite(cfg_.gimbal_el_limit_rad) ||
            cfg_.gimbal_el_limit_rad <= Scalar{0} ||
            cfg_.gimbal_el_limit_rad > kSeekerLosGimbalElMaxRad) {
            JIHAD_THROW_OR_TRAP(std::invalid_argument(
                "SeekerLosConfig.gimbal_el_limit_rad out of envelope (0, pi/2]"));
        }
    }
    // J-R7.CH8.5 — smoke gate envelope (Rule #32 / Rule #13). Only when smoke is
    // deployed; the threshold is a transmittance fraction in (0, 1] and the LOS
    // integration step must be positive. Each SmokeInstance is validated by
    // evaluate_multiple_instances (it calls validate_smoke_spec) — we floor
    // the integration step here. NaN-safe.
    if (!cfg_.smoke_screens.empty()) {
        if (!std::isfinite(cfg_.low_transmittance_threshold) ||
            cfg_.low_transmittance_threshold <= kSeekerLosTransmittanceMin ||
            cfg_.low_transmittance_threshold > kSeekerLosTransmittanceMax) {
            JIHAD_THROW_OR_TRAP(std::invalid_argument(
                "SeekerLosConfig.low_transmittance_threshold out of envelope "
                "(0, 1]"));
        }
        if (!std::isfinite(cfg_.smoke_integration_step_m) ||
            cfg_.smoke_integration_step_m <= Scalar{0}) {
            JIHAD_THROW_OR_TRAP(std::invalid_argument(
                "SeekerLosConfig.smoke_integration_step_m must be > 0"));
        }
    }
    // Sample the per-engagement constant bias ONCE (3 draws: x, y, z). A real
    // seeker boresight bias is fixed for the flight; only the white noise
    // varies per sample.
    bias_ = gauss_vec3(rng, cfg_.angle_bias_sigma_rad);
}

// J-R7.CH8.4 — gimbal envelope gate (Rule #23 shared seeker_gimbal.hpp).
bool SeekerLosModel::gimbal_acquires(
    const Vector3& los_body_unit) const noexcept {
    if (!cfg_.is_gimballed) {
        return true;  // strap-down — the FOV cone in acquires() governs instead
    }
    return gnc::gimbal_within_envelope(
        los_body_unit.x(), los_body_unit.y(), los_body_unit.z(),
        cfg_.gimbal_az_limit_rad, cfg_.gimbal_el_limit_rad);
}

// J-R7.CH8.5 — smoke transmittance gate (Rule #23 shared smoke_obscuration.hpp).
bool SeekerLosModel::transmits(const Vector3& missile_pos_ned,
                               const Vector3& target_pos_ned,
                               Scalar t_s) const noexcept {
    if (cfg_.smoke_screens.empty()) {
        return true;  // no smoke deployed → no obscuration
    }
    gnc::SmokeObscurationQuery q;
    q.t_now_s = t_s;
    q.observer_position_m << missile_pos_ned.x(), missile_pos_ned.y(),
        missile_pos_ned.z();
    q.target_position_m << target_pos_ned.x(), target_pos_ned.y(),
        target_pos_ned.z();
    q.integration_step_m = cfg_.smoke_integration_step_m;
    // Beer-Lambert LOS integral across all deployed screens. The specs were
    // validated at construction; evaluate re-validates (no throw on valid).
    const gnc::SmokeObscurationResult sm =
        gnc::evaluate_multiple_instances(cfg_.smoke_screens, q);
    // NaN-safe (Rule #12): a non-finite transmittance rejects (no lock).
    return std::isfinite(sm.transmittance) &&
           sm.transmittance >= cfg_.low_transmittance_threshold;
}

bool SeekerLosModel::acquires(const Vector3& R_ned,
                              const Vector3& boresight_ned_unit) const noexcept {
    // No gate configured ⇒ always-measures seeker (legacy bit-exact path).
    if (!cfg_.gates_active()) {
        return true;
    }
    // J-R7.CH8.3 — SPECTRAL / ENVIRONMENT gate (per-engagement constant). A
    // spectrally-blind seeker (RFSemiActive with no illuminator, RF under
    // jamming, Optical at night) cannot detect regardless of geometry — the
    // live analogue of the report's IlluminatorOff / Jammed / DaylightFailure
    // (shared jihad/gnc/seeker_spectral.hpp, Rule #23). Checked first since it
    // is the cheapest + most fundamental denial.
    if (!cfg_.spectral_available()) {
        return false;
    }
    const Scalar range_m = R_ned.norm();
    // NaN-safe (Rule #12): a non-finite range can never acquire.
    if (!std::isfinite(range_m)) {
        return false;
    }
    // Range lock bracket (SNR-limited max + near blanking floor). 0 = off.
    if (cfg_.max_range_m > Scalar{0} && range_m > cfg_.max_range_m) {
        return false;
    }
    if (cfg_.min_range_m > Scalar{0} && range_m < cfg_.min_range_m) {
        return false;
    }
    // Field-of-view cone (off body +x boresight). At contact range the LOS
    // direction is undefined; treat it as acquired (the range bracket already
    // passed). 0 = unlimited FOV. J-R7.CH8.4 — a GIMBALLED seeker SUPERSEDES the
    // strap-down FOV cone (the gimbal points the boresight at the LOS); the
    // gimbal travel envelope is checked separately via gimbal_acquires(), so the
    // cone is skipped here when cfg_.is_gimballed.
    if (!cfg_.is_gimballed && cfg_.fov_half_angle_rad > Scalar{0} &&
        range_m > kSeekerLosRangeFloorM) {
        const Vector3 los_hat = R_ned / range_m;
        // cos of the off-boresight angle (both vectors unit; clamp for acos).
        Scalar cos_off = los_hat.dot(boresight_ned_unit);
        if (!std::isfinite(cos_off)) {
            return false;
        }
        if (cos_off > Scalar{1}) cos_off = Scalar{1};
        if (cos_off < Scalar{-1}) cos_off = Scalar{-1};
        const Scalar off_angle_rad = std::acos(cos_off);
        // NaN-safe: a non-finite angle or one outside the FOV cone rejects.
        if (!std::isfinite(off_angle_rad) ||
            off_angle_rad > cfg_.fov_half_angle_rad) {
            return false;
        }
    }
    // J-R7.CH8.2 — SNR detection gate (= the lock gate; lock is SNR-driven, the
    // live analogue of the report's FailReason::SnrTooLow). When a calibration
    // point exists (reference_range_m > 0) the seeker locks only while its
    // range-dependent SNR meets the threshold (Skolnik radar range equation,
    // shared jihad/gnc/seeker_snr.hpp — SAME math as the post-run report).
    // NaN-safe via gnc::snr_locks (a non-finite SNR rejects).
    if (cfg_.reference_range_m > Scalar{0} &&
        !gnc::snr_locks(cfg_.nominal_snr_db, cfg_.reference_range_m, range_m,
                        cfg_.range_snr_exponent, cfg_.snr_threshold_db)) {
        return false;
    }
    return true;
}

Vector3 SeekerLosModel::analytic_los_rate_(const Vector3& R_ned,
                                           const Vector3& V_rel_ned,
                                           Scalar range_m) {
    if (!(range_m > kSeekerLosRangeFloorM)) {  // NaN-safe (NaN > x == false)
        return Vector3::Zero();
    }
    return R_ned.cross(V_rel_ned) / (range_m * range_m);
}

Vector3 SeekerLosModel::measure(const Vector3& R_ned, const Vector3& V_rel_ned,
                                Scalar dt_s, std::mt19937_64& rng) {
    const Scalar range_m = R_ned.norm();
    // Degenerate geometry (NaN / Inf / contact): no new LOS observable. Hold
    // the last filtered estimate (or zero before warm-up) — never propagate a
    // poisoned value (Rule #12). The RNG is NOT advanced here so an adversarial
    // geometry cannot silently desync the deterministic noise sequence.
    if (!std::isfinite(range_m) || range_m < kSeekerLosRangeFloorM) {
        return filter_.has_state() ? filter_.value().cross(filter_.rate())
                                   : Vector3::Zero();
    }

    const Vector3 los_true = R_ned / range_m;

    // Seeker measurement: true LOS unit + fixed boresight bias + white noise
    // (3 draws x/y/z), then renormalised to a unit direction.
    const Vector3 noise = gauss_vec3(rng, cfg_.angle_noise_sigma_rad);
    Vector3 los_meas = los_true + bias_ + noise;
    const Scalar meas_norm = los_meas.norm();
    if (!std::isfinite(meas_norm) || meas_norm < kSeekerLosRangeFloorM) {
        return filter_.has_state() ? filter_.value().cross(filter_.rate())
                                   : Vector3::Zero();
    }
    los_meas /= meas_norm;
    // Expose the raw noisy LOS unit for the target-maneuver estimator's
    // relative-position pseudo-measurement (range × this unit) — J-R7.CH7.5.
    last_los_unit_meas_ = los_meas;

    if (!filter_.has_state()) {
        // Warm-up (Zarchan Ch.7): seed the two-state filter with the measured
        // LOS direction and an a-priori direction-rate derived from the analytic
        // LOS rate, so proportional navigation gets a sane first command instead
        // of a zero. For a unit vector rotating at angular rate ω, dû/dt = ω × û.
        JIHAD_ASSERT(std::isfinite(los_meas.x()));  // Holzmann Rule 5
        const Vector3 omega0 = analytic_los_rate_(R_ned, V_rel_ned, range_m);
        filter_.seed_rate(omega0.cross(los_meas));  // û̇ seed = ω × û
        filter_.update(los_meas, dt_s);             // seeds value_ = û_meas
        // ω = û × û̇ recovers the perpendicular angular rate (= omega0_perp).
        return los_meas.cross(filter_.rate());
    }

    // Two-state fading-memory update: returns the filtered LOS direction-rate
    // û̇_est. The LOS angular rate is ω = û_est × û̇_est (Zarchan Ch.7); using the
    // FILTERED direction (not the raw measurement) keeps both factors smoothed.
    const Vector3 los_dot = filter_.update(los_meas, dt_s);
    return filter_.value().cross(los_dot);
}

void SeekerLosModel::reset() {
    filter_.reset();
    // bias_ is retained: it is a fixed sensor property, not per-engagement
    // state (a re-flown engagement keeps the same boresight offset).
}

}  // namespace jihad::sim::sensor_models
