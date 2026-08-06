// SPDX-License-Identifier: Apache-2.0
//
// hotspotCapabilities.ts — Pure composer that enriches a `RocketHotspot`
// with the per-component panel content the Guided Tour info card needs.
//
// CATEGORY: design_only (DAL D — review/showcase UX).
//
// Inputs:
//   - `hotspot: RocketHotspot`   — canonical id + raw title/detail.
//   - `spec: RocketSpec`         — full vehicle spec (the SAME object the
//                                  3D composer renders, so the spec rows
//                                  the card shows match the geometry the
//                                  operator sees).
//   - `card: ProductCard | null` — server-curated product card, used to
//                                  pull high-level performance numbers
//                                  (apogee, range, max-Q) that the spec
//                                  alone does not carry. Optional — the
//                                  composer degrades gracefully when the
//                                  card is unavailable.
//
// Output: `HotspotEnrichment` — eyebrow / title / specs / capabilities,
// laid out exactly as the plan §8.3 storyboard:
//
//     ┌──────────────────────────────────┐
//     │  NOSE CONE · OGIVE                ←  eyebrow
//     │  Ogive nose cone                  ←  title
//     │  ─────────────────────────────    │
//     │  Length         0.285 m           ←  specs[0]
//     │  Base diameter  0.120 m           ←  specs[1]
//     │  ─────────────────────────────    │
//     │  ▸ Ogive reduces drag …           ←  capabilities[0]
//     │  ▸ Anchors forward CP …           ←  capabilities[1]
//     └──────────────────────────────────┘
//
// The composer is INTENTIONALLY a pure function. Tests exercise it with
// fixture specs (no Vue, no Three.js, no fetch) so capability copy can
// be reviewed end-to-end in vitest. The Guided Tour info card consumes
// the output verbatim.
//
// @req SR-DSN-TOUR-004

import type { RocketHotspot } from '@/composables/useRocketHotspots'
import type { ProductCard, SpecRow } from '@/api/rocketProduct'
import type { RocketSpec } from '@/types/rocket'

// ──────────────────────────────────────────────────────────────────────────
// Public types
// ──────────────────────────────────────────────────────────────────────────

export interface SpecBullet {
  /** Field label, e.g. `"Length"`. */
  label: string
  /** Pre-formatted value with unit suffix, e.g. `"0.285 m"`. Rule #25 applies
   *  — every numeric value carries an explicit unit. */
  value: string
}

export interface HotspotEnrichment {
  /** Eyebrow text — short, ALL-CAPS in the UI. */
  eyebrow: string
  /** Title — the main heading shown on the card. */
  title: string
  /** Optional subtitle — short tagline below the title (or `null`). */
  subtitle: string | null
  /** 1–5 numeric facts. */
  specs: SpecBullet[]
  /** 1–3 prose sentences describing what this component enables. */
  capabilities: string[]
}

// ──────────────────────────────────────────────────────────────────────────
// Formatting helpers (Rule #25 — unit suffixes always explicit)
// ──────────────────────────────────────────────────────────────────────────

function formatMetres(m: number, digits = 3): string {
  return `${m.toFixed(digits)} m`
}

function formatMillimetres(m: number, digits = 0): string {
  return `${(m * 1000).toFixed(digits)} mm`
}

function formatKilograms(kg: number, digits = 2): string {
  return `${kg.toFixed(digits)} kg`
}

function capitalize(s: string): string {
  if (!s) return s
  return s[0].toUpperCase() + s.slice(1)
}

/**
 * Hunt for the first `technical_specs` row whose label matches the
 * supplied regex (case-insensitive). Returns the row or `null` when the
 * card is missing the field. Used to fold curated performance numbers
 * (apogee, range, max-Q) into the motor capability bullets without
 * forcing the card to expose them in a fixed schema position.
 */
function findSpecRow(
  card: ProductCard | null,
  group: SpecRow['group'],
  labelPattern: RegExp,
): SpecRow | null {
  if (!card) return null
  for (const row of card.technical_specs) {
    if (row.group !== group) continue
    if (labelPattern.test(row.label)) return row
  }
  return null
}

// ──────────────────────────────────────────────────────────────────────────
// Per-hotspot enrichers
//
// Each enricher takes the canonical hotspot + the live spec + the
// (optional) product card and returns a fully-formed enrichment.
// Returning `null` from any enricher means "fall back to the generic
// enrichment" (eyebrow/title/detail straight from the hotspot).
// ──────────────────────────────────────────────────────────────────────────

function enrichNose(
  hotspot: RocketHotspot,
  spec: RocketSpec,
): HotspotEnrichment {
  const noseType = spec.nose.type
  const finenessRatio = spec.ref_length_m / spec.ref_diameter_m
  const capabilities: string[] = []

  // Shape-specific drag commentary (mirrors the Barrowman closed-form
  // findings the design-time `static_margin.cpp` documents).
  if (noseType === 'ogive') {
    capabilities.push(
      'Tangent ogive profile minimises drag in the transonic regime '
      + '(~15% lower Cd than a conical of the same fineness).',
    )
  } else if (noseType === 'haack') {
    capabilities.push(
      'Haack series profile (minimum drag for given length + diameter) '
      + 'optimised for the supersonic-to-hypersonic crossing.',
    )
  } else if (noseType === 'conical') {
    capabilities.push(
      'Conical profile — easy to manufacture; Cd ~15% higher than ogive '
      + 'in the transonic band but more forgiving at extreme α.',
    )
  } else if (noseType === 'parabolic') {
    capabilities.push(
      'Parabolic profile balances volume utilisation against drag — '
      + 'common on amateur-HPR payload bays.',
    )
  } else {
    capabilities.push(
      `${capitalize(noseType)} profile — see fleet datasheet for the `
      + 'drag-vs-Mach trade.',
    )
  }
  capabilities.push(
    `Anchors the forward Centre-of-Pressure at ~${(spec.nose.length_m * 0.466).toFixed(2)} m `
    + 'from the nose tip (Barrowman estimate).',
  )

  return {
    eyebrow: `NOSE CONE · ${noseType.toUpperCase()}`,
    title: `${capitalize(noseType)} nose cone`,
    subtitle: hotspot.detail,
    specs: [
      { label: 'Length', value: formatMetres(spec.nose.length_m) },
      { label: 'Base diameter', value: formatMillimetres(spec.nose.base_radius_m * 2) },
      { label: 'Fineness ratio', value: finenessRatio.toFixed(2) },
    ],
    capabilities,
  }
}

function enrichAvionics(hotspot: RocketHotspot): HotspotEnrichment {
  return {
    eyebrow: 'AVIONICS BAY',
    title: 'IMU · barometer · GPS · telemetry',
    subtitle: hotspot.detail,
    specs: [
      { label: 'IMU rate', value: '≥ 400 Hz' },
      { label: 'GPS', value: 'u-blox ZED-F9P' },
      { label: 'Barometer', value: 'BMP388' },
    ],
    capabilities: [
      'Hosts the EKF state estimator that fuses inertial + GPS + air '
      + 'data into the 15-state navigation solution.',
      'Sealed dry section isolates electronics from propellant venting '
      + 'and re-entry heat soak.',
    ],
  }
}

function enrichMotor(
  hotspot: RocketHotspot,
  spec: RocketSpec,
  card: ProductCard | null,
): HotspotEnrichment {
  const propMassKg = spec.propellant_mass_kg
  const exitDiameterMm = spec.motor.exit_radius_m * 2 * 1000
  const throatDiameterMm = spec.motor.throat_radius_m * 2 * 1000
  const expansionRatio = (spec.motor.exit_radius_m / spec.motor.throat_radius_m) ** 2

  const capabilities: string[] = []

  // Try to pull curated performance numbers from the card.
  const apogeeRow = findSpecRow(card, 'performance', /apogee/i)
  const thrustRow = findSpecRow(card, 'propulsion', /(peak|max)\s*thrust|thrust\s*(peak|max)|^thrust$/i)
  const burnTimeRow = findSpecRow(card, 'propulsion', /burn\s*time|burn-?time/i)
  const ispRow = findSpecRow(card, 'propulsion', /isp|specific\s*impulse/i)

  if (thrustRow) {
    capabilities.push(`Peak thrust ${thrustRow.value} during boost phase.`)
  } else {
    capabilities.push(
      'Single-burn solid motor — thrust profile follows the catalog '
      + 'thrust-curve CSV (see Technical Specs).',
    )
  }
  if (apogeeRow) {
    capabilities.push(`Provides ${apogeeRow.value} apogee with the nominal payload.`)
  }
  if (burnTimeRow && ispRow) {
    capabilities.push(
      `Burns for ${burnTimeRow.value} at ${ispRow.value} specific impulse.`,
    )
  } else if (burnTimeRow) {
    capabilities.push(`Burns for ${burnTimeRow.value} then enters coast phase.`)
  }

  const specs: SpecBullet[] = [
    { label: 'Propellant mass', value: formatKilograms(propMassKg) },
    { label: 'Throat diameter', value: `${throatDiameterMm.toFixed(0)} mm` },
    { label: 'Exit diameter', value: `${exitDiameterMm.toFixed(0)} mm` },
    { label: 'Expansion ratio', value: `${expansionRatio.toFixed(1)}×` },
  ]

  return {
    eyebrow: 'MOTOR · SOLID PROPELLANT',
    title: 'Solid motor',
    subtitle: hotspot.detail,
    specs,
    capabilities,
  }
}

function enrichFins(
  hotspot: RocketHotspot,
  spec: RocketSpec,
): HotspotEnrichment {
  const tail = spec.tailFins
  if (!tail) {
    return {
      eyebrow: 'FIN SET',
      title: hotspot.title,
      subtitle: hotspot.detail,
      specs: [],
      capabilities: [
        'No tail fins captured in the catalog spec — see datasheet '
        + 'for stability margins.',
      ],
    }
  }
  const tipToTipMm = (tail.span_m * 2) * 1000
  const capabilities: string[] = [
    `${spec.config_type}-config layout — ${tail.count} symmetric fins `
    + 'distribute control authority equally around the roll axis.',
    `Aft-shifted Centre-of-Pressure (Barrowman estimate ${(tail.position_from_tail_m).toFixed(2)} m `
    + 'from tail) keeps the rocket weathercock-stable through transonic.',
  ]
  return {
    eyebrow: `TAIL FINS · ${spec.config_type}-CONFIG`,
    title: `${tail.count} tail fins`,
    subtitle: hotspot.detail,
    specs: [
      { label: 'Count', value: `${tail.count}` },
      { label: 'Tip-to-tip span', value: `${tipToTipMm.toFixed(0)} mm` },
      { label: 'Root chord', value: formatMillimetres(tail.root_chord_m) },
      { label: 'Sweep angle', value: `${tail.sweep_deg.toFixed(1)}°` },
    ],
    capabilities,
  }
}

function enrichCanards(
  hotspot: RocketHotspot,
  spec: RocketSpec,
): HotspotEnrichment {
  const canard = spec.canardFins
  if (!canard) {
    return {
      eyebrow: 'FORWARD CANARDS',
      title: hotspot.title,
      subtitle: hotspot.detail,
      specs: [],
      capabilities: ['Canards not present on this configuration.'],
    }
  }
  const tipToTipMm = (canard.span_m * 2) * 1000
  return {
    eyebrow: `FORWARD CANARDS · ${spec.config_type}-CONFIG`,
    title: `${canard.count} steerable canards`,
    subtitle: hotspot.detail,
    specs: [
      { label: 'Count', value: `${canard.count}` },
      { label: 'Tip-to-tip span', value: `${tipToTipMm.toFixed(0)} mm` },
      { label: 'Root chord', value: formatMillimetres(canard.root_chord_m) },
      { label: 'Sweep angle', value: `${canard.sweep_deg.toFixed(1)}°` },
    ],
    capabilities: [
      'Forward control surfaces deliver high pitch/yaw authority for '
      + 'terminal guidance — required for moving-target intercept.',
      'Forward placement reduces required deflection at high α versus '
      + 'tail-only control (matters for SAM / AAM regimes).',
    ],
  }
}

function enrichStage(hotspot: RocketHotspot): HotspotEnrichment {
  // hotspot.id format: `stage:<name>` — extract the stage name for the title.
  const stageName = hotspot.id.startsWith('stage:')
    ? hotspot.id.slice('stage:'.length)
    : hotspot.title
  return {
    eyebrow: `STAGE · ${stageName.toUpperCase()}`,
    title: hotspot.title,
    subtitle: hotspot.detail,
    specs: [
      { label: 'Anchor', value: `${hotspot.anchorAxialOffset_m.toFixed(2)} m from tail` },
    ],
    capabilities: [
      'Per-stage motor — see this stage\'s `thrust_curve.csv` for the '
      + 'thrust profile and burn time used in flight simulation.',
    ],
  }
}

function enrichSeparation(hotspot: RocketHotspot): HotspotEnrichment {
  // hotspot.id format: `separation:<a>-><b>`
  const arrow = hotspot.id.startsWith('separation:')
    ? hotspot.id.slice('separation:'.length)
    : hotspot.title
  return {
    eyebrow: 'STAGE SEPARATION',
    title: arrow,
    subtitle: hotspot.detail,
    specs: [
      { label: 'Joint position', value: `${hotspot.anchorAxialOffset_m.toFixed(2)} m from tail` },
    ],
    capabilities: [
      'Interstage joint — separation timing follows the per-stage '
      + '`separation_mode` (cold / hot / fairing / drop-tank).',
    ],
  }
}

function enrichGeneric(hotspot: RocketHotspot): HotspotEnrichment {
  return {
    eyebrow: hotspot.id.toUpperCase(),
    title: hotspot.title,
    subtitle: hotspot.detail,
    specs: [
      { label: 'Anchor', value: `${hotspot.anchorAxialOffset_m.toFixed(2)} m from tail` },
    ],
    capabilities: [hotspot.detail],
  }
}

// ──────────────────────────────────────────────────────────────────────────
// Public dispatch
// ──────────────────────────────────────────────────────────────────────────

/**
 * Enrich a hotspot into the layout the Guided Tour info card consumes.
 *
 * Dispatch table — exhaustive over the canonical `useRocketHotspots`
 * taxonomy + the per-stage / per-separation template-literal ids. The
 * `_default` fallback covers any future id (forward-compat: a new
 * hotspot still renders, just with raw title/detail).
 *
 * @req SR-DSN-TOUR-004
 */
export function buildHotspotEnrichment(
  hotspot: RocketHotspot,
  spec: RocketSpec,
  card: ProductCard | null = null,
): HotspotEnrichment {
  const id = hotspot.id
  if (id === 'nose') return enrichNose(hotspot, spec)
  if (id === 'avionics') return enrichAvionics(hotspot)
  if (id === 'motor') return enrichMotor(hotspot, spec, card)
  if (id === 'fins') return enrichFins(hotspot, spec)
  if (id === 'canards') return enrichCanards(hotspot, spec)
  if (id.startsWith('stage:')) return enrichStage(hotspot)
  if (id.startsWith('separation:')) return enrichSeparation(hotspot)
  return enrichGeneric(hotspot)
}
