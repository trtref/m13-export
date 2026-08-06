// SPDX-License-Identifier: Apache-2.0
//
// GNC Live Lab — Acceleration Saturation card (J-MARGINS-MIGRATE Phase F)
// source-text + structural guards, following the Live Lab convention
// (regex guards over the SFC source — see GncStabilityMarginsCard.spec.ts):
//   * The card seeds N′ + target maneuver from the SAME buildRequest
//     closure the run button uses (Rule #100/#101)
//   * n_available comes from the backend vehicle-authority composition —
//     never a hand-typed capability in the request (Rule #37)
//   * Lineage comes from resolveLineagePresetId (NOT draft.selectedPreset)
//   * Blocked/error states render fail-visible (Rule #13/#36)
//   * Badge thresholds reuse saturationBadge() (Zarchan Ch.5 anchor,
//     Rule #19/#23 — no re-derived client thresholds)
//   * Derived engagement fallbacks (τ, V_c, t_F) show provenance labels
//   * The advisory (Rule #34 linear covariance estimate) is present
//   * GncFlowView mounts it as the `saturation` operational-analysis section
//   * i18n en+ar blocks both carry the gncSaturation namespace

import { readFileSync } from 'node:fs'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

import { describe, expect, it } from 'vitest'

const __filename = fileURLToPath(import.meta.url)
const __dirname = dirname(__filename)
const CARD_PATH = resolve(__dirname, '../GncAccelSaturationCard.vue')
const API_PATH = resolve(__dirname, '../../../api/designStudio.ts')
const FLOW_PATH = resolve(__dirname, '../../../views/stage3/GncFlowView.vue')
const MESSAGES_PATH = resolve(__dirname, '../../../i18n/messages.ts')

const readCard = () => readFileSync(CARD_PATH, 'utf-8')
const readApi = () => readFileSync(API_PATH, 'utf-8')
const readFlow = () => readFileSync(FLOW_PATH, 'utf-8')
const readMessages = () => readFileSync(MESSAGES_PATH, 'utf-8')

describe('GncAccelSaturationCard — Live Lab structure', () => {
  it('seeds engagement inputs from the LIVE request closure (Rule #100/#101)', () => {
    const src = readCard()
    expect(src).toMatch(/buildRequest:\s*\(\)\s*=>\s*RunRequest\s*\|\s*null/)
    expect(src).toMatch(/guidance_params\?\.pn_gain/)
    expect(src).toMatch(/target_pose\?\.acceleration_ned/)
    expect(src).toMatch(/target_geodetic\?\.acceleration_ned/)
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
    expect(src).toMatch(/analyzeVehicleSaturation/)
    expect(src).toMatch(/from\s+['"]@\/api\/designStudio['"]/)
    expect(src).not.toMatch(/axios/)
    expect(src).not.toMatch(/\bfetch\s*\(/)
  })

  it('never carries a hand-typed n_available in the request (Rule #37)', () => {
    const src = readCard()
    // Request payload keys: preset_id/mach/altitude_m/nav_ratio/target_maneuver_g
    // only — the vehicle capability is composed server-side.
    expect(src).not.toMatch(/n_available_g\s*:/)
    // …but the RESPONSE readout of the backend value is displayed:
    expect(src).toMatch(/authority\.n_available_g/)
  })

  it('reuses saturationBadge() thresholds (Rule #19/#23 — no client re-derive)', () => {
    const src = readCard()
    expect(src).toMatch(/saturationBadge\(/)
    // No re-derived threshold comparisons in the card (CSS em values excluded)
    expect(src).not.toMatch(/0\.32/)
    expect(src).not.toMatch(/0\.05(?!em)/)
  })

  it('renders fail-visible blocked + error states (Rule #13/#36)', () => {
    const src = readCard()
    expect(src).toMatch(/gnc-satur-blocked/)
    expect(src).toMatch(/gncSaturation\.noLineage/)
    expect(src).toMatch(/gnc-satur-error/)
  })

  it('shows the binding constraint + authority breakdown honestly', () => {
    const src = readCard()
    expect(src).toMatch(/binding_constraint/)
    expect(src).toMatch(/n_aero_g/)
    expect(src).toMatch(/n_actuator_g/)
    expect(src).toMatch(/mission_g_gate/)
    expect(src).toMatch(/trim_deflection_deg/)
  })

  it('surfaces derived-engagement provenance labels (Rule #36)', () => {
    const src = readCard()
    expect(src).toMatch(/derived\.tau_s\.source/)
    expect(src).toMatch(/derived\.closing_velocity_mps\.source/)
    expect(src).toMatch(/derived\.flight_time_s\.source/)
  })

  it('carries the Rule #34 advisory disclosure', () => {
    const src = readCard()
    expect(src).toMatch(/gnc-satur-advisory/)
    expect(src).toMatch(/gncSaturation\.advisory/)
  })

  it('renders the σ_nL(t) growth chart with the n_available threshold line', () => {
    const src = readCard()
    expect(src).toMatch(/gnc-satur-chart/)
    expect(src).toMatch(/saturation\.time_s/)
    expect(src).toMatch(/saturation\.sigma_nl_g/)
    expect(src).toMatch(/availY/)
  })

  it('offers fail-path suggestions (plan §10.5)', () => {
    const src = readCard()
    expect(src).toMatch(/gnc-satur-suggest/)
    expect(src).toMatch(/gncSaturation\.suggestNavRatio/)
    expect(src).toMatch(/gncSaturation\.suggestVehicle/)
    expect(src).toMatch(/gncSaturation\.suggestTarget/)
  })

  it('drops stale responses (sequence guard) and debounces input edits', () => {
    const src = readCard()
    expect(src).toMatch(/fetchSeq/)
    expect(src).toMatch(/debounceTimer/)
  })
})

describe('designStudio API — vehicle saturation client', () => {
  it('POSTs /design/vehicle-acceleration-saturation with typed request', () => {
    const src = readApi()
    expect(src).toMatch(/vehicle-acceleration-saturation/)
    expect(src).toMatch(/export interface VehicleSaturationRequest/)
    expect(src).toMatch(/export interface VehicleSaturationResponse/)
    expect(src).toMatch(/export async function analyzeVehicleSaturation/)
  })

  it('response type carries authority + derived provenance + inner Ch.5 payload', () => {
    const src = readApi()
    expect(src).toMatch(/VehicleAuthorityWire/)
    expect(src).toMatch(/binding_constraint/)
    expect(src).toMatch(/DerivedProvenance/)
    expect(src).toMatch(/saturation:\s*AccelerationSaturationResponse/)
  })
})

describe('GncFlowView — saturation section wiring', () => {
  it('registers "saturation" as an operational-analysis Lab section', () => {
    const src = readFlow()
    expect(src).toMatch(/\|\s*"saturation"/)
    expect(src).toMatch(/"saturation",\s*\n\s*"faults",/)
    expect(src).toMatch(/id:\s*"saturation"\s+as\s+const/)
  })

  it('mounts GncAccelSaturationCard with the shared buildCurrentRequest closure', () => {
    const src = readFlow()
    expect(src).toMatch(
      /import\s+GncAccelSaturationCard\s+from\s+"@\/components\/gnc\/GncAccelSaturationCard\.vue"/,
    )
    expect(src).toMatch(
      /GncAccelSaturationCard[\s\S]{0,200}section\.id === 'saturation'[\s\S]{0,200}buildCurrentRequest/,
    )
  })
})

describe('i18n — gncSaturation namespace', () => {
  it('exists in BOTH locales (en + ar) with the section label', () => {
    const src = readMessages()
    const hits = src.match(/gncSaturation:\s*{/g) ?? []
    expect(hits.length).toBe(2)
    const sectionHits = src.match(/sectionSaturation:/g) ?? []
    expect(sectionHits.length).toBe(2)
  })
})

describe('§F.canvas — |a_cmd| vs n_available band (plan §10.7)', () => {
  const PANEL_PATH = resolve(__dirname, '../GncLiveComparisonPanel.vue')
  const COMPOSABLE_PATH = resolve(
    __dirname,
    '../../../composables/useSaturationAuthority.ts',
  )
  const readPanel = () => readFileSync(PANEL_PATH, 'utf-8')
  const readComposable = () => readFileSync(COMPOSABLE_PATH, 'utf-8')

  it('card PUBLISHES the aero-derived authority to the shared composable', () => {
    const src = readCard()
    expect(src).toMatch(
      /import\s+{\s*useSaturationAuthority\s*}\s+from\s+['"]@\/composables\/useSaturationAuthority['"]/,
    )
    expect(src).toMatch(
      /saturationAuthority\.set\(r\.authority\.n_available_g,\s*machInput\.value\)/,
    )
  })

  it('composable is a module singleton guarding non-finite/≤0 authority', () => {
    const src = readComposable()
    expect(src).toMatch(/const nAvailableG = shallowRef<number \| null>\(null\)/)
    expect(src).toMatch(/if \(!Number\.isFinite\(nG\) \|\| nG <= 0\) return/)
  })

  it('Flight Canvas guidance chart draws the authority line + saturation zone + |a_cmd|', () => {
    const src = readPanel()
    expect(src).toMatch(
      /import\s+{\s*useSaturationAuthority\s*}\s+from\s+["']@\/composables\/useSaturationAuthority["']/,
    )
    expect(src).toMatch(/nAvailG \* G0_MPS2/) // authority in m/s² (Rule #25 unit)
    expect(src).toMatch(/name:\s*"n_avail"/)
    expect(src).toMatch(/name:\s*"saturation zone"/)
    expect(src).toMatch(/name:\s*"\|a_cmd\|"/)
    expect(src).toMatch(/fillcolor:\s*"rgba\(220, 38, 38, 0\.08\)"/)
  })

  it('repaints the guidance chart when the authority lands (no run required)', () => {
    const src = readPanel()
    expect(src).toMatch(
      /watch\(\s*\(\) => saturationAuthority\.nAvailableG\.value,\s*\(\) => {\s*if \(displayMode\.value === "charts"\) void drawVisibleCharts\(\);/,
    )
  })
})
