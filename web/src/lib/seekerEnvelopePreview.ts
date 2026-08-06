import type { SeekerOverrideRequest } from "@/api/sim";

export type SeekerEnvelopeValueSource = "authored" | "server-default";

export interface SourcedSeekerValue {
  value: number;
  source: SeekerEnvelopeValueSource;
}

export type SeekerEnvelopeLimitingGate = "range" | "snr" | "coincident";

export interface SeekerEnvelopePreview {
  fovHalfAngleRad: SourcedSeekerValue;
  minimumRangeM: SourcedSeekerValue;
  maximumRangeM: SourcedSeekerValue;
  snrThresholdDb: SourcedSeekerValue;
  referenceRangeM: SourcedSeekerValue;
  nominalSnrDb: SourcedSeekerValue;
  rangeSnrExponent: SourcedSeekerValue;
  snrThresholdRangeM: number;
  effectiveAcquisitionRangeM: number;
  limitingGate: SeekerEnvelopeLimitingGate;
  isGimballed: boolean;
  gimbalAzLimitRad: SourcedSeekerValue | null;
  gimbalElLimitRad: SourcedSeekerValue | null;
}

export interface SeekerSnrProfilePoint {
  rangeM: number;
  snrDb: number;
}

/**
 * Exact defaults of `py_glue.m13_py.server.schemas.SeekerOverride`.
 *
 * Keep these explicit and tested: omitted optional wire fields are resolved by
 * the server to these values. The preview labels every such value as a server
 * default instead of presenting it as authored data (Rules #23/#36/#88).
 */
export const SEEKER_ENVELOPE_SERVER_DEFAULTS = Object.freeze({
  fovHalfAngleRad: 0.087,
  minimumRangeM: 50,
  maximumRangeM: 30_000,
  snrThresholdDb: 8,
  referenceRangeM: 1_000,
  nominalSnrDb: 20,
  rangeSnrExponent: 4,
  gimbalAzLimitRad: Math.PI,
  gimbalElLimitRad: Math.PI / 2,
});

function sourced(
  authored: number | null | undefined,
  fallback: number,
): SourcedSeekerValue {
  return authored == null
    ? { value: fallback, source: "server-default" }
    : { value: authored, source: "authored" };
}

function finiteInRange(
  value: number,
  minimum: number,
  maximum: number,
): boolean {
  return Number.isFinite(value) && value >= minimum && value <= maximum;
}

/**
 * Pure, deterministic clean-path seeker envelope calculation.
 *
 * This mirrors the runtime range law exactly:
 * `R_snr = R_ref * 10^((SNR_nominal - SNR_threshold) / (10*n))`.
 * It intentionally does not infer lock success and does not apply atmosphere,
 * obscurants, illumination or countermeasures; those belong to run evidence.
 */
export function buildSeekerEnvelopePreview(
  config: SeekerOverrideRequest | null | undefined,
): SeekerEnvelopePreview | null {
  if (config == null) return null;

  const fovHalfAngleRad = sourced(
    config.fov_half_angle_rad,
    SEEKER_ENVELOPE_SERVER_DEFAULTS.fovHalfAngleRad,
  );
  const minimumRangeM = sourced(
    config.min_range_m,
    SEEKER_ENVELOPE_SERVER_DEFAULTS.minimumRangeM,
  );
  const maximumRangeM = sourced(
    config.max_range_m,
    SEEKER_ENVELOPE_SERVER_DEFAULTS.maximumRangeM,
  );
  const snrThresholdDb = sourced(
    config.snr_threshold_db,
    SEEKER_ENVELOPE_SERVER_DEFAULTS.snrThresholdDb,
  );
  const referenceRangeM = sourced(
    config.reference_range_m,
    SEEKER_ENVELOPE_SERVER_DEFAULTS.referenceRangeM,
  );
  const nominalSnrDb = sourced(
    config.nominal_snr_db,
    SEEKER_ENVELOPE_SERVER_DEFAULTS.nominalSnrDb,
  );
  const rangeSnrExponent = sourced(
    config.range_snr_exponent,
    SEEKER_ENVELOPE_SERVER_DEFAULTS.rangeSnrExponent,
  );

  // These bounds mirror SeekerOverride, including the contract's π FOV cap.
  if (
    !finiteInRange(fovHalfAngleRad.value, Number.MIN_VALUE, Math.PI) ||
    !finiteInRange(minimumRangeM.value, 0, 100_000) ||
    !finiteInRange(maximumRangeM.value, Number.MIN_VALUE, 1_000_000) ||
    !finiteInRange(snrThresholdDb.value, -30, 60) ||
    !finiteInRange(referenceRangeM.value, Number.MIN_VALUE, 1_000_000) ||
    !finiteInRange(nominalSnrDb.value, -30, 80) ||
    !finiteInRange(rangeSnrExponent.value, 1, 6)
  ) {
    return null;
  }

  const exponent =
    (nominalSnrDb.value - snrThresholdDb.value) / (10 * rangeSnrExponent.value);
  const snrThresholdRangeM = referenceRangeM.value * 10 ** exponent;
  if (!Number.isFinite(snrThresholdRangeM) || snrThresholdRangeM <= 0) {
    return null;
  }

  const coincidenceToleranceM =
    Math.max(1, maximumRangeM.value, snrThresholdRangeM) * 1e-9;
  const separationM = maximumRangeM.value - snrThresholdRangeM;
  const limitingGate: SeekerEnvelopeLimitingGate =
    Math.abs(separationM) <= coincidenceToleranceM
      ? "coincident"
      : separationM < 0
        ? "range"
        : "snr";

  const isGimballed = config.is_gimballed === true;
  const gimbalAzLimitRad = isGimballed
    ? sourced(
        config.gimbal_az_limit_rad,
        SEEKER_ENVELOPE_SERVER_DEFAULTS.gimbalAzLimitRad,
      )
    : null;
  const gimbalElLimitRad = isGimballed
    ? sourced(
        config.gimbal_el_limit_rad,
        SEEKER_ENVELOPE_SERVER_DEFAULTS.gimbalElLimitRad,
      )
    : null;
  if (
    (gimbalAzLimitRad != null &&
      !finiteInRange(gimbalAzLimitRad.value, Number.MIN_VALUE, Math.PI)) ||
    (gimbalElLimitRad != null &&
      !finiteInRange(gimbalElLimitRad.value, Number.MIN_VALUE, Math.PI / 2))
  ) {
    return null;
  }

  return {
    fovHalfAngleRad,
    minimumRangeM,
    maximumRangeM,
    snrThresholdDb,
    referenceRangeM,
    nominalSnrDb,
    rangeSnrExponent,
    snrThresholdRangeM,
    effectiveAcquisitionRangeM: Math.min(
      maximumRangeM.value,
      snrThresholdRangeM,
    ),
    limitingGate,
    isGimballed,
    gimbalAzLimitRad,
    gimbalElLimitRad,
  };
}

export function seekerSnrDbAtRange(
  rangeM: number,
  preview: SeekerEnvelopePreview,
): number | null {
  if (!Number.isFinite(rangeM) || rangeM <= 0) return null;
  const snrDb =
    preview.nominalSnrDb.value -
    10 *
      preview.rangeSnrExponent.value *
      Math.log10(rangeM / preview.referenceRangeM.value);
  return Number.isFinite(snrDb) ? snrDb : null;
}

/** Log-spaced physical samples; only the SVG projection is normalised. */
export function sampleSeekerSnrProfile(
  preview: SeekerEnvelopePreview,
  sampleCount = 48,
): SeekerSnrProfilePoint[] {
  if (!Number.isInteger(sampleCount) || sampleCount < 2) return [];
  const maximumRangeM = Math.max(
    preview.maximumRangeM.value,
    preview.snrThresholdRangeM,
    preview.referenceRangeM.value,
  );
  const minimumRangeM = Math.max(
    Number.MIN_VALUE,
    Math.min(
      preview.minimumRangeM.value || maximumRangeM / 1_000,
      maximumRangeM,
    ),
  );
  const logMin = Math.log10(minimumRangeM);
  const logMax = Math.log10(maximumRangeM);
  const points: SeekerSnrProfilePoint[] = [];
  for (let index = 0; index < sampleCount; index += 1) {
    const ratio = index / (sampleCount - 1);
    const rangeM = 10 ** (logMin + (logMax - logMin) * ratio);
    const snrDb = seekerSnrDbAtRange(rangeM, preview);
    if (snrDb == null) return [];
    points.push({ rangeM, snrDb });
  }
  return points;
}
