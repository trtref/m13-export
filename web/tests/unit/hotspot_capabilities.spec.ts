/**
 * `buildHotspotEnrichment` composer — unit coverage.
 *
 * Pure-function tests of the per-hotspot enrichment that feeds the
 * `<GuidedTourInfoCard>` (eyebrow + title + specs + capability bullets).
 * Fixtures cover every canonical hotspot id plus the template-literal
 * `stage:*` / `separation:*` cases the multi-stage path emits.
 *
 * Coverage map (≥ 12 tests per the J-R7.21-TOUR acceptance gate):
 *
 *   Per-hotspot dispatch:
 *     1. `nose` → eyebrow names the nose type, specs include length +
 *        base diameter + fineness, capabilities mention the shape.
 *     2. Ogive nose mentions ~15% drag advantage.
 *     3. Haack nose mentions supersonic optimisation.
 *     4. Conical nose mentions Cd / manufacturability trade.
 *     5. `avionics` → eyebrow `AVIONICS BAY`, 3 spec rows, 2 capabilities.
 *     6. `motor` → eyebrow + 4 specs + capabilities (with/without card).
 *     7. `motor` enrichment uses curated card rows when available.
 *     8. `fins` → eyebrow names the fin config + count + dimensions.
 *     9. `canards` → eyebrow + canard count + capabilities about terminal
 *        guidance.
 *    10. `stage:<name>` → eyebrow surfaces the stage name.
 *    11. `separation:<a>-><b>` → eyebrow `STAGE SEPARATION`.
 *    12. Unknown id falls through to the generic enricher.
 *
 *   Format contract (Rule #25 — units always explicit):
 *    13. Every spec value carries a unit suffix or `×`/`°`/numeric ratio.
 *    14. Length values use `.toFixed(3)` for metres, `.toFixed(0)` for mm.
 *    15. Capability bullets always non-empty arrays (no `0` bullets).
 *
 * @req SR-DSN-TOUR-004
 */
import { describe, expect, it } from 'vitest'
import { Vector3 } from 'three'

import {
  buildHotspotEnrichment,
} from '@/composers/hotspotCapabilities'
import type { RocketHotspot } from '@/composables/useRocketHotspots'
import type { FinSet, NoseType, RocketSpec } from '@/types/rocket'
import type { ProductCard, SpecRow } from '@/api/rocketProduct'

// ──────────────────────────────────────────────────────────────────────────
// Fixtures
// ──────────────────────────────────────────────────────────────────────────

function makeFinSet(overrides: Partial<FinSet> = {}): FinSet {
  return {
    count: 4,
    root_chord_m: 0.10,
    tip_chord_m: 0.05,
    span_m: 0.06,
    sweep_deg: 30,
    thickness_m: 0.003,
    position_from_tail_m: 0.05,
    roll_phase_rad: 0,
    ...overrides,
  }
}

function makeSpec(overrides: Partial<RocketSpec> = {}): RocketSpec {
  return {
    id: 'fixture_rocket',
    name: 'Fixture Rocket',
    mass_dry_kg: 12,
    propellant_mass_kg: 6.5,
    cg_dry_body_m: [0, 0, 0],
    cg_propellant_body_m: [0, 0, 0],
    inertia_dry_kgm2: [1, 1, 1],
    inertia_full_kgm2: [1.5, 1.5, 1.5],
    ref_diameter_m: 0.10,
    ref_length_m: 1.80,
    ref_area_m2: 0.00785,
    nozzle_exit_area_m2: 0.0050,
    wall_thickness_m: 0.002,
    config_type: 'X',
    fin_location: 'tail',
    num_stages: 1,
    nose: { type: 'ogive', length_m: 0.285, base_radius_m: 0.060 },
    body: { length_m: 1.515, radius_m: 0.050 },
    tailFins: makeFinSet(),
    canardFins: null,
    midBodyFins: null,
    motor: {
      case_length_m: 0.80,
      case_radius_m: 0.045,
      exit_radius_m: 0.040,
      throat_radius_m: 0.015,
      length_m: 0.10,
    },
    ...overrides,
  }
}

function makeHotspot(id: string, axial_m = 0): RocketHotspot {
  return {
    id,
    title: `${id} title`,
    detail: `${id} detail`,
    anchorAxialOffset_m: axial_m,
    anchorWorld: new Vector3(0, 0, 0),
  }
}

function makeSpecRow(
  group: SpecRow['group'],
  label: string,
  value: string,
): SpecRow {
  return { group, label, value }
}

function makeCard(rows: SpecRow[] = []): ProductCard {
  return {
    id: 'fixture_rocket',
    display_name: 'Fixture Rocket',
    family: null,
    nation: null,
    operator_class: null,
    classification: 'sounding',
    summary: '',
    mission_capabilities: [],
    potential_targets: [],
    technical_specs: rows,
    envelope: null,
    validation_spec: null,
  }
}

// ──────────────────────────────────────────────────────────────────────────
// Per-hotspot dispatch
// ──────────────────────────────────────────────────────────────────────────

describe('buildHotspotEnrichment — nose', () => {
  // 1.
  it('ogive nose → eyebrow names the type + specs include length / base / fineness', () => {
    const spec = makeSpec()
    const out = buildHotspotEnrichment(makeHotspot('nose'), spec)
    expect(out.eyebrow).toMatch(/NOSE CONE/)
    expect(out.eyebrow).toMatch(/OGIVE/)
    expect(out.title).toMatch(/Ogive nose/)
    const labels = out.specs.map((s) => s.label)
    expect(labels).toContain('Length')
    expect(labels).toContain('Base diameter')
    expect(labels).toContain('Fineness ratio')
  })

  // 2.
  it('ogive nose mentions ~15% drag advantage', () => {
    const out = buildHotspotEnrichment(makeHotspot('nose'), makeSpec())
    const joined = out.capabilities.join(' ').toLowerCase()
    expect(joined).toMatch(/15%/)
    expect(joined).toMatch(/transonic/)
  })

  // 3.
  it('haack nose mentions supersonic optimisation', () => {
    const spec = makeSpec({
      nose: { type: 'haack' as NoseType, length_m: 0.285, base_radius_m: 0.06 },
    })
    const out = buildHotspotEnrichment(makeHotspot('nose'), spec)
    const joined = out.capabilities.join(' ').toLowerCase()
    expect(joined).toMatch(/haack/)
    expect(joined).toMatch(/supersonic|hypersonic/)
  })

  // 4.
  it('conical nose mentions Cd / manufacturability trade', () => {
    const spec = makeSpec({
      nose: { type: 'conical', length_m: 0.285, base_radius_m: 0.06 },
    })
    const out = buildHotspotEnrichment(makeHotspot('nose'), spec)
    const joined = out.capabilities.join(' ').toLowerCase()
    expect(joined).toMatch(/conical/)
    expect(joined).toMatch(/cd|drag|manufacture/)
  })
})

describe('buildHotspotEnrichment — avionics', () => {
  // 5.
  it('avionics → eyebrow + 3 spec rows + 2 capability bullets', () => {
    const out = buildHotspotEnrichment(makeHotspot('avionics'), makeSpec())
    expect(out.eyebrow).toBe('AVIONICS BAY')
    expect(out.title).toMatch(/IMU/)
    expect(out.specs.length).toBeGreaterThanOrEqual(3)
    expect(out.capabilities.length).toBeGreaterThanOrEqual(2)
    expect(out.capabilities[0].toLowerCase()).toMatch(/ekf|estimator/)
  })
})

describe('buildHotspotEnrichment — motor', () => {
  // 6.
  it('motor (no card) → 4 specs + at least one capability', () => {
    const out = buildHotspotEnrichment(makeHotspot('motor'), makeSpec())
    expect(out.eyebrow).toMatch(/MOTOR/)
    expect(out.specs.length).toBeGreaterThanOrEqual(4)
    expect(out.specs.find((s) => s.label === 'Propellant mass')).toBeDefined()
    expect(out.specs.find((s) => s.label === 'Throat diameter')).toBeDefined()
    expect(out.specs.find((s) => s.label === 'Exit diameter')).toBeDefined()
    expect(out.specs.find((s) => s.label === 'Expansion ratio')).toBeDefined()
    expect(out.capabilities.length).toBeGreaterThanOrEqual(1)
  })

  // 7.
  it('motor enrichment uses curated card rows when available', () => {
    const card = makeCard([
      makeSpecRow('propulsion', 'Peak thrust', '1.9 kN'),
      makeSpecRow('propulsion', 'Burn time', '6.0 s'),
      makeSpecRow('propulsion', 'Isp', '220 s'),
      makeSpecRow('performance', 'Apogee', '14.2 km'),
    ])
    const out = buildHotspotEnrichment(makeHotspot('motor'), makeSpec(), card)
    const joined = out.capabilities.join(' ')
    expect(joined).toMatch(/1\.9\s*kN/)
    expect(joined).toMatch(/14\.2\s*km/)
    expect(joined).toMatch(/6\.0\s*s/)
    expect(joined).toMatch(/220\s*s/)
  })
})

describe('buildHotspotEnrichment — fins', () => {
  // 8.
  it('fins → eyebrow names config + count + dimensions', () => {
    const spec = makeSpec({
      config_type: '+',
      tailFins: makeFinSet({ count: 3, span_m: 0.07, sweep_deg: 22.5 }),
    })
    const out = buildHotspotEnrichment(makeHotspot('fins'), spec)
    expect(out.eyebrow).toMatch(/TAIL FINS/)
    expect(out.eyebrow).toMatch(/\+/) // config_type
    expect(out.title).toMatch(/3 tail fins/)
    expect(out.specs.find((s) => s.label === 'Count')).toBeDefined()
    expect(out.specs.find((s) => s.label === 'Tip-to-tip span')?.value).toMatch(/140\s*mm/)
    expect(out.specs.find((s) => s.label === 'Sweep angle')?.value).toMatch(/22\.5°/)
  })

  it('fins without tailFins → graceful fallback', () => {
    const spec = makeSpec({ tailFins: null })
    const out = buildHotspotEnrichment(makeHotspot('fins'), spec)
    expect(out.eyebrow).toBe('FIN SET')
    expect(out.capabilities.length).toBeGreaterThanOrEqual(1)
  })
})

describe('buildHotspotEnrichment — canards', () => {
  // 9.
  it('canards → eyebrow + canard count + terminal guidance capability', () => {
    const spec = makeSpec({
      config_type: 'X',
      canardFins: makeFinSet({ count: 4, span_m: 0.05 }),
    })
    const out = buildHotspotEnrichment(makeHotspot('canards'), spec)
    expect(out.eyebrow).toMatch(/FORWARD CANARDS/)
    expect(out.title).toMatch(/4 steerable canards/)
    expect(out.capabilities.join(' ').toLowerCase()).toMatch(/terminal|moving-target/)
  })

  it('canards without canardFins → defensive fallback', () => {
    const out = buildHotspotEnrichment(makeHotspot('canards'), makeSpec())
    expect(out.eyebrow).toBe('FORWARD CANARDS')
    expect(out.capabilities[0].toLowerCase()).toMatch(/not present|missing/)
  })
})

describe('buildHotspotEnrichment — multi-stage variants', () => {
  // 10.
  it('stage:<name> → eyebrow surfaces the stage name', () => {
    const h = makeHotspot('stage:booster', 0.5)
    const out = buildHotspotEnrichment(h, makeSpec())
    expect(out.eyebrow).toMatch(/STAGE/)
    expect(out.eyebrow).toMatch(/BOOSTER/)
    expect(out.specs[0].value).toMatch(/0\.50\s*m/)
  })

  // 11.
  it('separation:<a>-><b> → eyebrow STAGE SEPARATION', () => {
    const h = makeHotspot('separation:booster->sustainer', 0.8)
    const out = buildHotspotEnrichment(h, makeSpec())
    expect(out.eyebrow).toBe('STAGE SEPARATION')
    expect(out.title).toMatch(/booster->sustainer/)
    expect(out.capabilities[0].toLowerCase()).toMatch(/cold|hot|fairing|drop-tank/)
  })
})

describe('buildHotspotEnrichment — generic fallback', () => {
  // 12.
  it('unknown id falls through to the generic enricher', () => {
    const h = makeHotspot('unknown_id', 0.25)
    const out = buildHotspotEnrichment(h, makeSpec())
    expect(out.eyebrow).toBe('UNKNOWN_ID')
    expect(out.title).toBe(h.title)
    expect(out.specs[0].value).toMatch(/0\.25\s*m/)
  })
})

// ──────────────────────────────────────────────────────────────────────────
// Format contract — Rule #25 (unit suffixes everywhere)
// ──────────────────────────────────────────────────────────────────────────

describe('buildHotspotEnrichment — format contract (Rule #25)', () => {
  // 13.
  it('every numeric spec value carries a unit suffix', () => {
    const cases: RocketHotspot[] = [
      makeHotspot('nose'),
      makeHotspot('avionics'),
      makeHotspot('motor'),
      makeHotspot('fins'),
      makeHotspot('stage:booster'),
      makeHotspot('separation:booster->sustainer', 0.8),
    ]
    const spec = makeSpec({
      canardFins: makeFinSet(),
    })
    // Unit suffix sentinels. `\b` is dropped because `×` and `°` are not
    // word characters, so the boundary check would falsely reject `7.1×`
    // or `30.0°`. We accept any of:
    //   - "<num> <unit>" optionally followed by qualifier text
    //     (e.g. "0.00 m from tail" → matches " m" segment)
    //   - "<num>°" / "<num>×"
    //   - vendor identifiers (F9P / BMP) / band labels (≥)
    const UNIT_REGEX = /\d\s+(m|mm|km|kg|s|Hz|kN|N|Pa|MPa)(\s|$)|°|×|F9P|BMP|≥/
    for (const h of cases) {
      const out = buildHotspotEnrichment(h, spec)
      for (const s of out.specs) {
        expect(
          UNIT_REGEX.test(s.value) || /^\d+(\.\d+)?$/.test(s.value),
          `${h.id} spec "${s.label}" value "${s.value}" missing unit suffix`,
        ).toBe(true)
      }
    }
  })

  // 14.
  it('nose Length uses 3 decimal places (metres)', () => {
    const out = buildHotspotEnrichment(makeHotspot('nose'), makeSpec())
    const len = out.specs.find((s) => s.label === 'Length')!
    expect(len.value).toMatch(/^\d+\.\d{3}\s+m$/)
  })

  // 15.
  it('all enrichers return ≥ 1 capability bullet (never empty array)', () => {
    const spec = makeSpec({ canardFins: makeFinSet() })
    const ids = ['nose', 'avionics', 'motor', 'fins', 'canards',
                 'stage:booster', 'separation:a->b', 'unknown']
    for (const id of ids) {
      const out = buildHotspotEnrichment(makeHotspot(id), spec)
      expect(out.capabilities.length).toBeGreaterThanOrEqual(1)
      for (const cap of out.capabilities) {
        expect(cap.length).toBeGreaterThan(0)
      }
    }
  })
})
