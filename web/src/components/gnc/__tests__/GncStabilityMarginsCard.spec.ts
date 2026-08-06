// SPDX-License-Identifier: Apache-2.0
//
// GNC Live Lab — Stability Margins card (J-MARGINS-MIGRATE Phase B)
// source-text + structural guards, following the Live Lab convention
// (regex guards over the SFC source — see GncSensitivityCard.spec.ts):
//   * The card sweeps the LIVE request via the shared buildRequest closure
//     (Rule #100/#101 — the margins judge exactly what the run would fly)
//   * Lineage comes from resolveLineagePresetId (NOT draft.selectedPreset)
//   * Blocked reasons render fail-visible (Rule #13/#36): no-lineage,
//     passthrough, no-run-request — never a silent canonical substitute
//   * Jackson §VII floors come from the RESPONSE echo (required_gm_db /
//     required_pm_deg), not a client-side hardcode drifting from the server
//   * No-crossover points render as "∞" markers, never fake numbers
//   * The advisory (Rule #34 fixed-altitude estimate) disclosure is present
//   * Drill-down (§9.4) uses fetchVehicleFrequencyResponse
//   * The composable is a module-singleton (shared with the comparison
//     panel GM/PM band) with stale-response dropping
//   * GncFlowView mounts it as the `margins` operational-analysis section
//   * The comparison panel band interpolates GM/PM onto Mach(t) and
//     re-sweeps on the trajectory's (Mach, alt) pairs post-run (E.1)

import { readFileSync } from 'node:fs'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

import { describe, expect, it } from 'vitest'

const __filename = fileURLToPath(import.meta.url)
const __dirname = dirname(__filename)
const CARD_PATH = resolve(__dirname, '../GncStabilityMarginsCard.vue')
const COMPOSABLE_PATH = resolve(
  __dirname,
  '../../../composables/useStabilityMarginsSweep.ts',
)
const API_PATH = resolve(__dirname, '../../../api/designStudio.ts')
const FLOW_PATH = resolve(__dirname, '../../../views/stage3/GncFlowView.vue')
const PANEL_PATH = resolve(__dirname, '../GncLiveComparisonPanel.vue')
const MESSAGES_PATH = resolve(__dirname, '../../../i18n/messages.ts')

const readCard = () => readFileSync(CARD_PATH, 'utf-8')
const readComposable = () => readFileSync(COMPOSABLE_PATH, 'utf-8')
const readApi = () => readFileSync(API_PATH, 'utf-8')
const readFlow = () => readFileSync(FLOW_PATH, 'utf-8')
const readPanel = () => readFileSync(PANEL_PATH, 'utf-8')
const readMessages = () => readFileSync(MESSAGES_PATH, 'utf-8')

describe('GncStabilityMarginsCard — Live Lab structure', () => {
  it('sweeps the LIVE request via the shared buildRequest closure (Rule #100/#101)', () => {
    const src = readCard()
    expect(src).toMatch(/buildRequest:\s*\(\)\s*=>\s*RunRequest\s*\|\s*null/)
    expect(src).toMatch(/sweepInputsFromRun\(props\.buildRequest\(\)/)
  })

  it('resolves lineage via resolveLineagePresetId (not draft.selectedPreset)', () => {
    const src = readCard()
    expect(src).toMatch(
      /import\s+{\s*resolveLineagePresetId\s*}\s+from\s+['"]@\/composers\/lineage['"]/,
    )
    expect(src).toMatch(/resolveLineagePresetId\(vehicle\.draft\)/)
    expect(src).not.toMatch(/selectedPreset/)
  })

  it('uses the shared designStudio API client (no direct fetch/axios bypass)', () => {
    const src = readCard()
    expect(src).toMatch(/from\s+['"]@\/api\/designStudio['"]/)
    expect(src).toMatch(/fetchVehicleFrequencyResponse/)
    expect(src).not.toMatch(/axios/)
    expect(src).not.toMatch(/\bfetch\s*\(/)
  })

  it('renders fail-visible blocked reasons (Rule #13/#36)', () => {
    const src = readCard()
    expect(src).toMatch(/gnc-margins-blocked/)
    expect(src).toMatch(/gncMargins\.noLineage/)
    expect(src).toMatch(/gncMargins\.passthrough/)
    expect(src).toMatch(/gncMargins\.noRequest/)
  })

  it('takes the Jackson floors from the response echo, not a hardcode', () => {
    const src = readCard()
    expect(src).toMatch(/required_gm_db/)
    expect(src).toMatch(/required_pm_deg/)
  })

  it('renders ∞ markers for no-crossover points (Rule #36 — never fake numbers)', () => {
    const src = readCard()
    expect(src).toMatch(/infPts/)
    expect(src).toMatch(/∞/)
  })

  it('discloses the fixed-altitude advisory nature (Rule #34)', () => {
    const src = readCard()
    expect(src).toMatch(/gnc-margins-advisory/)
    expect(src).toMatch(/gncMargins\.advisory/)
  })

  it('exposes the operator verdict + worst-margin readouts', () => {
    const src = readCard()
    expect(src).toMatch(/gnc-margins-verdict/)
    expect(src).toMatch(/gnc-margins-worst-gm/)
    expect(src).toMatch(/gnc-margins-worst-pm/)
    expect(src).toMatch(/meets_jackson/)
  })

  it('drill-down (§9.4) fetches the vehicle open-loop Bode per sweep point', () => {
    const src = readCard()
    expect(src).toMatch(/gnc-margins-drilldown/)
    expect(src).toMatch(/gnc-margins-bode-mag/)
    expect(src).toMatch(/gnc-margins-bode-phase/)
    expect(src).toMatch(/fetchVehicleFrequencyResponse\(/)
  })

  it('surfaces server 422 detail verbatim (dynamic-inversion mock-debt honesty)', () => {
    const src = readCard()
    expect(src).toMatch(/gnc-margins-error/)
  })
})

describe('useStabilityMarginsSweep — shared module-singleton composable', () => {
  it('keeps state at module scope (one sweep, two consumers — Rule #23)', () => {
    const src = readComposable()
    // state declared OUTSIDE the exported function so card + canvas share it
    const stateIdx = src.indexOf('const result = shallowRef')
    const fnIdx = src.indexOf('export function useStabilityMarginsSweep')
    expect(stateIdx).toBeGreaterThan(-1)
    expect(fnIdx).toBeGreaterThan(-1)
    expect(stateIdx).toBeLessThan(fnIdx)
  })

  it('drops stale responses via a fetch sequence guard (Rule #20)', () => {
    const src = readComposable()
    expect(src).toMatch(/fetchSeq/)
    expect(src).toMatch(/seq !== fetchSeq/)
  })

  it('blocks passthrough with a reason, not a failing POST', () => {
    const src = readComposable()
    expect(src).toMatch(/passthrough/)
    expect(src).toMatch(/'no-catalog-lineage'/)
    expect(src).toMatch(/'no-run-request'/)
  })

  it('exposes lastInputs for the post-run trajectory-derived re-sweep (E.1)', () => {
    const src = readComposable()
    expect(src).toMatch(/lastInputs/)
    expect(src).toMatch(/flightPoints/)
  })
})

describe('designStudio API — vehicle sweep wire types (Rule #14)', () => {
  it('mirrors the wire sentinel + sweep response fields', () => {
    const src = readApi()
    expect(src).toMatch(/MARGIN_INF_SENTINEL\s*=\s*1e308/)
    expect(src).toMatch(/sweepVehicleStability/)
    expect(src).toMatch(/required_gm_db:\s*number/)
    expect(src).toMatch(/required_pm_deg:\s*number/)
    expect(src).toMatch(/decision_class:\s*['"]advisory_only['"]/)
  })

  it('badge helpers distinguish pass/fail/no_crossover (never fake a margin)', () => {
    const src = readApi()
    expect(src).toMatch(/sweepPointGmBadge/)
    expect(src).toMatch(/sweepPointPmBadge/)
    expect(src).toMatch(/no_crossover/)
  })
})

describe('GncFlowView — margins section wiring (Phase C)', () => {
  it('registers margins as a LabSection with the shared buildCurrentRequest', () => {
    const src = readFlow()
    expect(src).toMatch(/\|\s*"margins"/)
    expect(src).toMatch(/id:\s*"margins"\s+as\s+const/)
    expect(src).toMatch(
      /GncStabilityMarginsCard[\s\S]{0,200}section\.id === 'margins'[\s\S]{0,200}:build-request="buildCurrentRequest"/,
    )
  })

  it('classes margins as operational analysis (usable under catalog-reference lock, Rule #103)', () => {
    const src = readFlow()
    const setBlock = src.match(
      /OPERATIONAL_ANALYSIS_SECTIONS = new Set<LabSectionId>\(\[[\s\S]*?\]\)/,
    )
    expect(setBlock).not.toBeNull()
    expect(setBlock![0]).toContain('"margins"')
  })

  it('does NOT map margins to an authoring slug (analysis, not authoring)', () => {
    const src = readFlow()
    const slugBlock = src.match(/_SECTION_TO_AUTHORING_SLUG[\s\S]*?\}/)
    expect(slugBlock).not.toBeNull()
    expect(slugBlock![0]).not.toContain('margins')
  })
})

describe('GncLiveComparisonPanel — GM/PM band (B.1b)', () => {
  it('hosts the margins band and reads the SHARED sweep result', () => {
    const src = readPanel()
    expect(src).toMatch(/data-plotly-host="gnc-live-margins"/)
    expect(src).toMatch(/useStabilityMarginsSweep\(\)/)
  })

  it('interpolates GM/PM onto Mach(t) without extrapolating (Rule #36)', () => {
    const src = readPanel()
    expect(src).toMatch(/marginSeriesOverTime/)
    // out-of-range Mach yields null → Plotly gap, not an extrapolated margin
    expect(src).toMatch(/connectgaps:\s*false/)
  })

  it('labels provenance: fixed-altitude estimate vs trajectory-derived (Rule #34)', () => {
    const src = readPanel()
    expect(src).toMatch(/marginsFixedAlt/)
    expect(src).toMatch(/marginsTrajectoryDerived/)
  })

  it('re-sweeps on the trajectory (Mach, alt) pairs after a run (E.1 client path)', () => {
    const src = readPanel()
    expect(src).toMatch(/lab\.currentTrajectory/)
    expect(src).toMatch(/lastInputs/)
    expect(src).toMatch(/flightPoints:\s*pts/)
  })
})

describe('i18n — gncMargins keys in both locales', () => {
  it('declares the gncMargins block twice (en + ar)', () => {
    const src = readMessages()
    const count = (src.match(/gncMargins:\s*\{/g) ?? []).length
    expect(count).toBe(2)
  })

  it('declares sectionMargins + band keys in both locales', () => {
    const src = readMessages()
    expect((src.match(/sectionMargins:/g) ?? []).length).toBe(2)
    expect((src.match(/miniMarginsTitle:/g) ?? []).length).toBe(2)
    expect((src.match(/marginsFixedAlt:/g) ?? []).length).toBe(2)
    expect((src.match(/marginsTrajectoryDerived:/g) ?? []).length).toBe(2)
  })
})
