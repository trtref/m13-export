/**
 * J-R7.11.3 Phase D — Multi-Stage 3D Visualisation contract tests.
 *
 * The repo intentionally has no `@vue/test-utils` dependency, so this
 * suite uses source-text grep contracts (matching the pattern in
 * `seeker_store_wiring.spec.ts`, `rocket_composer_interactive.spec.ts`,
 * etc.) to lock the multi-stage 3D pipeline:
 *
 *   1. `RocketSpec.stage_geometries?` exists with the documented shape.
 *   2. `v2ToV1Flat` / `parseRocketYaml` populate `stage_geometries`
 *      when the YAML declares 2+ stages.
 *   3. `vehicleDraftToSpec` populates `stage_geometries` from the
 *      wizard's `draft.stages.length`.
 *   4. `buildRocket` reads `stage_geometries` and renders per-stage
 *      cylinders + N-1 interstage rings (no legacy single-body code
 *      path when stacked).
 *   5. `useRocketHotspots` emits `stage:*` and `separation:*` ids
 *      whenever the spec has 2+ stages.
 *   6. `Rocket3DHotspots.vue` discriminates the 3 hotspot kinds
 *      (default / stage / separation) with distinct visuals.
 *
 * These contracts run on EVERY commit, so the multi-stage data layer
 * can never silently regress to the pre-Phase D single-body renderer
 * (the exact F12 fault class — UI option exists, runtime ignores).
 *
 * @req SR-DSN-MULTISTAGE-3D-001
 */
import { readFileSync } from 'node:fs'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

import { describe, expect, it } from 'vitest'

const __filename = fileURLToPath(import.meta.url)
const __dirname = dirname(__filename)
const WEB_ROOT = resolve(__dirname, '..', '..')

function readSrc(rel: string): string {
  return readFileSync(resolve(WEB_ROOT, rel), 'utf-8')
}

describe('Phase D — RocketSpec.stage_geometries field (step 33)', () => {
  const src = readSrc('src/types/rocket.ts')

  it('declares optional stage_geometries[] on RocketSpec', () => {
    expect(src).toMatch(/stage_geometries\?\s*:\s*StageGeometrySpec\[\]/)
  })

  it('declares StageGeometrySpec with name + length_m + radius_m + optional motor', () => {
    expect(src).toMatch(/export interface StageGeometrySpec/)
    expect(src).toMatch(/name:\s*string/)
    expect(src).toMatch(/length_m:\s*number/)
    expect(src).toMatch(/radius_m:\s*number/)
    expect(src).toMatch(/motor\?:\s*MotorSpec \| null/)
  })

  it('documents the launch-order convention (booster first)', () => {
    expect(src).toMatch(/booster\s+first/i)
  })
})

describe('Phase D — Catalog path populates stage_geometries (step 34)', () => {
  const src = readSrc('src/api/rockets.ts')

  it('parseRocketYaml calls stageGeometriesFromV2 for v2 payloads', () => {
    expect(src).toMatch(/stage_geometries\s*=\s*stageGeometriesFromV2/)
  })

  it('stageGeometriesFromV2 returns undefined for single-stage', () => {
    expect(src).toMatch(/stages\.length\s*<\s*2[^)]*\)\s*return undefined/)
  })

  it('stageGeometriesFromV2 mass-weights the body-length split', () => {
    expect(src).toMatch(/mass_dry_kg/)
    expect(src).toMatch(/mass_propellant_kg/)
    expect(src).toMatch(/fractions/)
  })
})

describe('Phase D — Wizard draft populates stage_geometries (step 35)', () => {
  const src = readSrc('src/composers/draftToSpec.ts')

  it('vehicleDraftToSpec sets stage_geometries when num_stages >= 2', () => {
    expect(src).toMatch(/stage_geometries:\s*num_stages\s*>=\s*2/)
  })

  it('stage list is built from draft.stages (not a hand-rolled mock)', () => {
    expect(src).toMatch(/draft\.stages/)
  })

  it('mass-weights the split using propulsion.dry_mass_kg + propellant_mass_kg', () => {
    expect(src).toMatch(/dry_mass_kg/)
    expect(src).toMatch(/propellant_mass_kg/)
  })
})

describe('Phase D — buildRocket renders the stack (steps 36-37)', () => {
  const src = readSrc('src/composers/buildRocket.ts')

  it('detects multi-stage via stage_geometries.length >= 2', () => {
    expect(src).toMatch(/stage_geometries\.length\s*>=\s*2/)
  })

  it('renders the stack via addStackedStageSegments when stacked', () => {
    expect(src).toMatch(/addStackedStageSegments/)
  })

  it('skips the legacy seam-ring + accent-ring decoration on the stacked path', () => {
    // The legacy decoration block is now nested under `else { ... }`
    // following `if (stacked) { addStackedStageSegments(...) }`.
    expect(src).toMatch(/if\s*\(\s*stacked\s*\)\s*\{[\s\S]*?addStackedStageSegments[\s\S]*?\}\s*else\s*\{/)
  })

  it('addStackedStageSegments writes stage:<name> and interstage:<a>-><b> mesh names', () => {
    expect(src).toMatch(/`stage:\$\{stage\.name\}`/)
    expect(src).toMatch(/`interstage:\$\{stage\.name\}->\$\{stages\[i \+ 1\]\.name\}`/)
  })

  it('interstage ring count is N-1 (no ring at top stage)', () => {
    expect(src).toMatch(/i\s*<\s*stages\.length\s*-\s*1/)
  })

  it('metadata.total_length_m uses stackedBodyLength (not spec.body.length_m)', () => {
    expect(src).toMatch(/total_length_m:\s*total/)
    expect(src).toMatch(/total\s*=\s*spec\.nose\.length_m\s*\+\s*stackedBodyLength/)
  })

  it('metadata.body_length_m reflects the stacked sum', () => {
    expect(src).toMatch(/body_length_m:\s*stackedBodyLength/)
  })
})

describe('Phase D — useRocketHotspots emits stage/separation ids (step 38)', () => {
  const src = readSrc('src/composables/useRocketHotspots.ts')

  it('RocketHotspotId union includes stage:* and separation:* template literals', () => {
    expect(src).toMatch(/`stage:\$\{string\}`/)
    expect(src).toMatch(/`separation:\$\{string\}`/)
  })

  it('gated on stage_geometries.length >= 2 (no per-stage hotspots for single-stage)', () => {
    expect(src).toMatch(/s\.stage_geometries\s*&&\s*s\.stage_geometries\.length\s*>=\s*2/)
  })

  it('emits one stage:<name> hotspot per stage (midpoint axial anchor)', () => {
    expect(src).toMatch(/id:\s*`stage:\$\{st\.name\}`/)
    expect(src).toMatch(/midAxial\s*=\s*cursor\s*\+\s*st\.length_m\s*\/\s*2/)
  })

  it('emits N-1 separation:<from>-><to> hotspots at interstage boundaries', () => {
    expect(src).toMatch(/id:\s*`separation:\$\{st\.name\}->\$\{nextSt\.name\}`/)
    expect(src).toMatch(/i\s*<\s*stages\.length\s*-\s*1/)
  })
})

describe('Phase D — Rocket3DHotspots.vue discriminates kinds (step 41)', () => {
  const src = readSrc('src/components/library/Rocket3DHotspots.vue')

  it('exposes a hotspotKind() discriminator returning one of three string literals', () => {
    expect(src).toMatch(/function hotspotKind\(id:\s*string\)\s*:\s*'default'\s*\|\s*'stage'\s*\|\s*'separation'/)
  })

  it('separation kind uses bg-yellow-400 (distinct visual)', () => {
    expect(src).toMatch(/bg-yellow-400/)
  })

  it('stage kind uses bg-cyan-400 (distinct visual)', () => {
    expect(src).toMatch(/bg-cyan-400/)
  })

  it('default kind keeps the accent palette', () => {
    expect(src).toMatch(/bg-accent/)
  })

  it('exposes data-hotspot-kind on the rendered button for selector-based tests', () => {
    expect(src).toMatch(/data-hotspot-kind/)
  })
})

describe('Phase D — Rule #16 acceptance contract (UI option → runtime consumer)', () => {
  // The Page A audit caught the pre-Phase D state: footer says "2
  // stages" but `buildRocket` runs the single-body path. The
  // contract below verifies the UI/runtime gap is closed: when the
  // wizard sets stages.length >= 2, the data flow draft → spec →
  // buildRocket → meshes is complete.

  it('vehicleDraftToSpec emits stage_geometries[] (draft → spec edge)', () => {
    expect(readSrc('src/composers/draftToSpec.ts')).toMatch(/stage_geometries:/)
  })

  it('buildRocket reads stage_geometries (spec → mesh edge)', () => {
    expect(readSrc('src/composers/buildRocket.ts')).toMatch(/spec\.stage_geometries/)
  })

  it('catalog v2 parser populates stage_geometries (catalog → spec edge)', () => {
    expect(readSrc('src/api/rockets.ts')).toMatch(/spec\.stage_geometries\s*=\s*stageGeometriesFromV2/)
  })
})
