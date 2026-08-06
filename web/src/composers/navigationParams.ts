import type { NavigationParamsRequest } from "@/api/sim";
import type { GncDraft } from "@/types/gnc";

const finite = (value: unknown): value is number =>
  typeof value === "number" && Number.isFinite(value);

const validDiag = (
  arr: readonly (number | null | undefined)[] | null | undefined,
): number[] | undefined => {
  if (!arr || arr.length === 0) return undefined;
  if (!arr.every((value) => finite(value) && value > 0)) return undefined;
  return arr.map((value) => value as number);
};

/**
 * Canonical Stage-3 draft -> run/lock navigation wire projection.
 *
 * The Live Lab, Stage-4 run store, and mission-lock payload must use this
 * single projection.  In particular, the sensor card's class-level keys are
 * expanded to the estimator/noisy-backend channels consumed by Python:
 * IMU -> accel+gyro and GPS -> position+velocity.
 *
 * @req SR-NAV-WIRE-PARAMS-001 Rule #16 Rule #23 Rule #55 Rule #83
 */
export function buildNavigationParams(
  draft: GncDraft,
): NavigationParamsRequest | null {
  const navigationParams: NavigationParamsRequest | null = (() => {
    const noise: Record<string, number> = {};
    const multipliers = draft.sensors?.noiseMultipliers;
    if (multipliers) {
      if (finite(multipliers.imu)) {
        noise.imu_accel = multipliers.imu;
        noise.imu_gyro = multipliers.imu;
      }
      if (finite(multipliers.gps)) {
        noise.gps_pos = multipliers.gps;
        noise.gps_vel = multipliers.gps;
      }
      if (finite(multipliers.baro)) noise.baro = multipliers.baro;
      if (finite(multipliers.mag)) noise.mag = multipliers.mag;
    }

    const nav = draft.navigation;
    const out: NavigationParamsRequest = {};
    if (nav?.backend === "chain" && nav.chain) {
      out.chain = {
        stages: nav.chain.stages.map((stage) => ({
          backend: stage.backend,
          phase: stage.phase,
          enabled: stage.enabled,
        })),
      };
    }
    const q = validDiag(nav?.ekfQDiag);
    const r = validDiag(nav?.ekfRDiag);
    if (Object.keys(noise).length > 0) out.sensor_noise_multipliers = noise;
    if (q) out.ekf_q_diag = q;
    if (r) out.ekf_r_diag = r;

    if (nav?.backend === "ukf15") {
      if (finite(nav.ukfAlpha) && nav.ukfAlpha > 0)
        out.ukf15_alpha = nav.ukfAlpha;
      if (finite(nav.ukfBeta) && nav.ukfBeta >= 0) out.ukf15_beta = nav.ukfBeta;
      if (finite(nav.ukfKappa)) out.ukf15_kappa = nav.ukfKappa;
    }

    if (nav?.backend === "ekf15") {
      if (finite(nav.ekf15CovFloorAttRad) && nav.ekf15CovFloorAttRad > 0)
        out.ekf15_cov_floor_att_rad = nav.ekf15CovFloorAttRad;
      if (
        finite(nav.ekf15CovFloorGyroBiasRadS) &&
        nav.ekf15CovFloorGyroBiasRadS > 0
      )
        out.ekf15_cov_floor_gyro_bias_rad_s = nav.ekf15CovFloorGyroBiasRadS;
      if (
        finite(nav.ekf15CovFloorAccelBiasMS2) &&
        nav.ekf15CovFloorAccelBiasMS2 > 0
      )
        out.ekf15_cov_floor_accel_bias_m_s2 = nav.ekf15CovFloorAccelBiasMS2;
      if (
        finite(nav.ekf15VelocityAttitudeAoaTolRad) &&
        nav.ekf15VelocityAttitudeAoaTolRad >= 0
      )
        out.ekf15_velocity_attitude_aoa_tol_rad =
          nav.ekf15VelocityAttitudeAoaTolRad;
      if (
        finite(nav.ekf15VelocityAttitudeMinSpeedMS) &&
        nav.ekf15VelocityAttitudeMinSpeedMS >= 5
      )
        out.ekf15_velocity_attitude_min_speed_m_s =
          nav.ekf15VelocityAttitudeMinSpeedMS;
      if (
        finite(nav.ekf15GravityLevelingAccelTolMS2) &&
        nav.ekf15GravityLevelingAccelTolMS2 >= 0
      )
        out.ekf15_gravity_leveling_accel_tol_m_s2 =
          nav.ekf15GravityLevelingAccelTolMS2;
      if (
        finite(nav.ekf15GravityLevelingSigmaMS2) &&
        nav.ekf15GravityLevelingSigmaMS2 > 0
      )
        out.ekf15_gravity_leveling_sigma_m_s2 =
          nav.ekf15GravityLevelingSigmaMS2;
      if (
        finite(nav.ekf15ReacquireAttSigmaRad) &&
        nav.ekf15ReacquireAttSigmaRad >= 0
      )
        out.ekf15_reacquire_att_sigma_rad = nav.ekf15ReacquireAttSigmaRad;
      if (
        finite(nav.ekf15ReacquireGyroBiasSigmaRadS) &&
        nav.ekf15ReacquireGyroBiasSigmaRadS >= 0
      )
        out.ekf15_reacquire_gyro_bias_sigma_rad_s =
          nav.ekf15ReacquireGyroBiasSigmaRadS;
      if (
        finite(nav.ekf15ReacquireRejectionAccumThreshold) &&
        nav.ekf15ReacquireRejectionAccumThreshold >= 1
      )
        out.ekf15_reacquire_rejection_accum_threshold =
          nav.ekf15ReacquireRejectionAccumThreshold;
      if (
        finite(nav.ekf15ReacquireRejectionDecay) &&
        nav.ekf15ReacquireRejectionDecay >= 0 &&
        nav.ekf15ReacquireRejectionDecay < 1
      )
        out.ekf15_reacquire_rejection_decay = nav.ekf15ReacquireRejectionDecay;
    }

    return Object.keys(out).length > 0 ? out : null;
  })();
  return navigationParams;
}
