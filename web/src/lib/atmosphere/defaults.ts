// SPDX-License-Identifier: Apache-2.0
// defaults.ts — J-ENV-MSIS sealed climatology catalog mirror.
//
// Stage 2.6 lets the operator select a committed atmosphere PROFILE. F10.7,
// F10.7a, Ap and the wind model are generation-time facts sealed into that
// profile; they are not runtime knobs. The metadata below mirrors the generated
// `web/public/data/atmosphere_profiles/index.json`, and a catalog-parity test
// fails if the two drift (Rule #16/#36/#64/#99).
//
// This browser mirror is intentionally exhaustive because the public catalog
// is not imported into the production bundle. It is never trusted silently:
// `defaults_catalog_parity.spec.ts` compares every physical/provenance field to
// the generated index. The profile generator remains the authoritative source.
//
// Rule #20 determinism: the defaults are STATIC (no Date.now(), no wall clock);
// the same draft → the same run → bit-exact outputs. The MSIS profiles were
// generated at a fixed spring-equinox date (2020-03-20) so the frozen CSV is
// itself seasonal-neutral + reproducible.
//
// @req SR-ENV-ATM-MSIS-001

// ---------------------------------------------------------------------------
// The committed profile ids (folder names under
// web/public/data/atmosphere_profiles/). Kept as a const tuple so a typo in a
// consumer is a compile error, not a silent fetch-404.
// ---------------------------------------------------------------------------
export const ATMOSPHERE_PROFILE_IDS = [
  'isa_standard',
  'midlat_avg_solaravg',
  'midlat_summer_solarmax',
  'midlat_winter_solarmin',
  'm397_hl2t16_legacy',
  'polar_avg_solaravg',
  'raj_v4_bl5t1_legacy',
  'tropical_avg_solaravg',
] as const

export type AtmosphereProfileId = (typeof ATMOSPHERE_PROFILE_IDS)[number]

/**
 * The default climatological profile for a fresh mission (D8).
 * `midlat_avg_solaravg` = 40°N, spring equinox, F10.7=140, Ap=15 — the
 * long-term solar-cycle mean at the most-common launch band. Zero input
 * required; the operator can Change it or open Advanced.
 */
export const DEFAULT_ATMOSPHERE_PROFILE_ID: AtmosphereProfileId =
  'midlat_avg_solaravg'

// ---------------------------------------------------------------------------
// Latitude → climatological profile auto-derive (D8). Zero-input mapping:
// the profile follows the launch site latitude band automatically.
// ---------------------------------------------------------------------------

/** |lat| below this (deg) is tropical. */
export const TROPICAL_LAT_MAX_DEG = 30
/** |lat| at/above this (deg) is polar. */
export const POLAR_LAT_MIN_DEG = 60

/**
 * Auto-derive the climatological profile id from the launch-site latitude.
 * `|lat| < 30° ⇒ tropical`, `30-60° ⇒ midlat` (the everyday default),
 * `> 60° ⇒ polar`. A missing / non-finite latitude keeps the mid-latitude
 * default (Rule #20 — deterministic fallback, no wall clock, no RNG).
 *
 * NOTE the season/solar axis stays at the `*_avg_solaravg` climatology; the
 * summer/winter/solarmax/solarmin variants are opt-in via the picker, not
 * auto-selected (we have no reliable launch-date default here).
 */
export function deriveAtmosphereProfileId(
  launchLatitudeDeg: number | null | undefined,
): AtmosphereProfileId {
  if (
    typeof launchLatitudeDeg !== 'number' ||
    !Number.isFinite(launchLatitudeDeg)
  ) {
    return DEFAULT_ATMOSPHERE_PROFILE_ID
  }
  const absLat = Math.abs(launchLatitudeDeg)
  if (absLat < TROPICAL_LAT_MAX_DEG) return 'tropical_avg_solaravg'
  if (absLat >= POLAR_LAT_MIN_DEG) return 'polar_avg_solaravg'
  return 'midlat_avg_solaravg'
}

// ---------------------------------------------------------------------------
// Display metadata for the profile picker (Rule #103 domain_fact summary +
// Rule #94 operator decision-support: each row carries a one-line reason).
// The i18n layer holds the translated strings; this table holds the STABLE
// facts (band + solar + a short key) so the picker + provenance row agree.
// ---------------------------------------------------------------------------
export interface AtmosphereProfileMeta {
  readonly id: AtmosphereProfileId
  readonly model:
    | 'us_std_1976'
    | 'nrlmsise00'
    | 'legacy_m397_atmosp'
    | 'legacy_raj_atmosp'
  readonly latBand: 'standard' | 'tropical' | 'midlat' | 'polar' | 'reference'
  readonly solar: 'none' | 'min' | 'avg' | 'max'
  readonly windModel: 'none' | 'simple' | 'hwm14'
  readonly windIsEstimate: boolean
  readonly f107: number | null
  readonly f107a: number | null
  readonly ap: number | null
  readonly altMaxM: number
  /** Bundle seal for every runtime-consumed profile file. */
  readonly bundleSha256: string
  /** i18n key suffix under `environment.atmosphere.profile.<key>`. */
  readonly i18nKey: string
}

export const ATMOSPHERE_PROFILE_META: Record<
  AtmosphereProfileId,
  AtmosphereProfileMeta
> = {
  isa_standard: {
    id: 'isa_standard',
    model: 'us_std_1976',
    latBand: 'standard',
    solar: 'none',
    windModel: 'none',
    windIsEstimate: false,
    f107: null,
    f107a: null,
    ap: null,
    altMaxM: 86000,
    bundleSha256:
      'f04b2fd87826a711d62bba41956d4fdf62d7baa5f8d64914a3031dbca54d948e',
    i18nKey: 'isa_standard',
  },
  midlat_avg_solaravg: {
    id: 'midlat_avg_solaravg',
    model: 'nrlmsise00',
    latBand: 'midlat',
    solar: 'avg',
    windModel: 'simple',
    windIsEstimate: true,
    f107: 140,
    f107a: 140,
    ap: 15,
    altMaxM: 400000,
    bundleSha256:
      '45adbedb798a9486736b036db4c79d9630de2fcd5325a8526d251c9cd43a419a',
    i18nKey: 'midlat_avg_solaravg',
  },
  midlat_summer_solarmax: {
    id: 'midlat_summer_solarmax',
    model: 'nrlmsise00',
    latBand: 'midlat',
    solar: 'max',
    windModel: 'simple',
    windIsEstimate: true,
    f107: 200,
    f107a: 200,
    ap: 15,
    altMaxM: 400000,
    bundleSha256:
      '4b5afd09afcc50cab3474c7631ab0523168bc6cac1be96f59aa6dcbda6d25912',
    i18nKey: 'midlat_summer_solarmax',
  },
  midlat_winter_solarmin: {
    id: 'midlat_winter_solarmin',
    model: 'nrlmsise00',
    latBand: 'midlat',
    solar: 'min',
    windModel: 'simple',
    windIsEstimate: true,
    f107: 70,
    f107a: 70,
    ap: 5,
    altMaxM: 400000,
    bundleSha256:
      '66ebf73f0668109bf345615c656ea6ce3b9cb90c8d3f539a89e72a34ff13f37e',
    i18nKey: 'midlat_winter_solarmin',
  },
  m397_hl2t16_legacy: {
    id: 'm397_hl2t16_legacy',
    model: 'legacy_m397_atmosp',
    latBand: 'reference',
    solar: 'none',
    windModel: 'none',
    windIsEstimate: false,
    f107: null,
    f107a: null,
    ap: null,
    altMaxM: 116000,
    bundleSha256:
      'cc78417b6d89bb5b1ebe502eb1eb2595b212d77503b97268f89816e001e25b80',
    i18nKey: 'm397_hl2t16_legacy',
  },
  polar_avg_solaravg: {
    id: 'polar_avg_solaravg',
    model: 'nrlmsise00',
    latBand: 'polar',
    solar: 'avg',
    windModel: 'simple',
    windIsEstimate: true,
    f107: 140,
    f107a: 140,
    ap: 15,
    altMaxM: 400000,
    bundleSha256:
      'a9a0928ac177e6a330b9db3c3ed3890833cfdfad58bd8f49308048ce01627907',
    i18nKey: 'polar_avg_solaravg',
  },
  raj_v4_bl5t1_legacy: {
    id: 'raj_v4_bl5t1_legacy',
    model: 'legacy_raj_atmosp',
    latBand: 'reference',
    solar: 'none',
    windModel: 'none',
    windIsEstimate: false,
    f107: null,
    f107a: null,
    ap: null,
    altMaxM: 116000,
    bundleSha256:
      '60c54a11764eaac241461fb4d3e120e22986a75a1e5728fce387bf4d647ed970',
    i18nKey: 'raj_v4_bl5t1_legacy',
  },
  tropical_avg_solaravg: {
    id: 'tropical_avg_solaravg',
    model: 'nrlmsise00',
    latBand: 'tropical',
    solar: 'avg',
    windModel: 'simple',
    windIsEstimate: true,
    f107: 140,
    f107a: 140,
    ap: 15,
    altMaxM: 400000,
    bundleSha256:
      '2f196c5c85d615178311411a5a81f2e10afd296ea2db19ca612928021c9100ee',
    i18nKey: 'tropical_avg_solaravg',
  },
}

export function atmosphereProfileUsesSpaceWeather(
  id: AtmosphereProfileId,
): boolean {
  return ATMOSPHERE_PROFILE_META[id].model === 'nrlmsise00'
}

export function atmosphereProfileUsesExactLegacyEvaluator(
  id: AtmosphereProfileId,
): boolean {
  const model = ATMOSPHERE_PROFILE_META[id].model
  return model === 'legacy_m397_atmosp' || model === 'legacy_raj_atmosp'
}

export function atmosphereProfileAllowsSurfaceOverride(
  id: AtmosphereProfileId,
): boolean {
  return !atmosphereProfileUsesExactLegacyEvaluator(id)
}

export function atmosphereProfileDefaultWindModel(
  id: AtmosphereProfileId,
): 'none' | 'simple' | 'hwm14' {
  return ATMOSPHERE_PROFILE_META[id].windModel
}
