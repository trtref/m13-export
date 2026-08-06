// SPDX-License-Identifier: Apache-2.0
//
// GNC Live Lab — Sensitivity card (J-GNC-LIVE-LAB.SENSITIVITY) source-text
// + structural guards. Re-homes the retired Page 4.8 orphan into the Live
// Lab as the sibling of the Monte Carlo panel.
//
// Mounting the full card (Vue + i18n + runtime store + API mocks) is
// possible but adds maintenance overhead. Per the Live Lab convention we
// use regex guards over the SFC source to pin structural invariants:
//   * The form binds all 38 server-authoritative MC dimensions
//   * The card analyses the LIVE request via the shared buildRequest closure
//     (NOT the retired page's hardcoded preset roster) — Rule #23 SSOT
//   * The Tornado chart consumes `report.dimensions`
//   * The advisory note path renders `report.note`
//   * Null cep/baseline render "—" (Rule #36 honest disclosure, not 0)
//   * The trial-cap + no-active gates fire client-side (Rule #13 fail-loud)
//   * The API client is imported (no direct fetch/axios bypass)
//   * The Live Lab wiring mounts it as the `sensitivity` inspector section

import { readFileSync } from 'node:fs'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

import { describe, expect, it } from 'vitest'

const __filename = fileURLToPath(import.meta.url)
const __dirname = dirname(__filename)
const CARD_PATH = resolve(__dirname, '../GncSensitivityCard.vue')
const API_PATH = resolve(__dirname, '../../../api/sensitivity.ts')
const FLOW_PATH = resolve(__dirname, '../../../views/stage3/GncFlowView.vue')
const MESSAGES_PATH = resolve(__dirname, '../../../i18n/messages.ts')

function readCard(): string {
  return readFileSync(CARD_PATH, 'utf-8')
}
function readApi(): string {
  return readFileSync(API_PATH, 'utf-8')
}

describe('GncSensitivityCard — Live Lab structure', () => {
  it('imports the sensitivity API client (no direct axios bypass)', () => {
    expect(readCard()).toMatch(
      /import\s+{[^}]*runSensitivity[^}]*}\s+from\s+['"]@\/api\/sensitivity['"]/,
    )
  })

  it('imports the i18n t helper (operator labels go through i18n)', () => {
    expect(readCard()).toMatch(/import\s+{\s*t\s*}\s+from\s+['"]@\/i18n\/useI18n['"]/)
  })

  it('analyses the LIVE request via the shared buildRequest closure (Rule #23 SSOT)', () => {
    const src = readCard()
    // The card consumes a buildRequest prop + evaluates it at click-time —
    // it must NOT carry the retired page's hardcoded preset roster.
    expect(src).toMatch(/buildRequest:\s*\(\)\s*=>\s*RunRequest\s*\|\s*null/)
    expect(src).toMatch(/const\s+run\s*=\s*props\.buildRequest\(\)/)
    expect(src).not.toMatch(/availablePresets/)
    expect(src).not.toMatch(/aim9_lite/)
  })

  it('binds all 38 server-authoritative MC dispersion dimensions in the form', () => {
    const src = readCard()
    const expectedDims = [
      'wind_sigma_mps',
      'launch_pitch_sigma_deg',
      'launch_heading_sigma_deg',
      'mass_sigma_pct',
      'cg_sigma_m',
      'aero_drag_pct',
      'inertia_sigma_pct',
      'propellant_mass_sigma_pct',
      'launch_altitude_sigma_m',
      'initial_velocity_sigma_mps',
      'thrust_magnitude_sigma_pct',
      'isp_sigma_pct',
      'burn_duration_sigma_pct',
      'surface_temperature_sigma_c',
      'surface_pressure_sigma_hpa',
      'cg_offset_lateral_sigma_m',
      'cg_offset_vertical_sigma_m',
      'thrust_misalignment_pitch_sigma_deg',
      'thrust_misalignment_yaw_sigma_deg',
      'cn_alpha_sigma_pct',
      'cm_q_sigma_pct',
      'cy_beta_sigma_pct',
      'cl_p_sigma_pct',
      'cn_r_sigma_pct',
      'cn_delta_sigma_pct',
      'cm_delta_sigma_pct',
      'cp_shift_sigma_m',
      'magnus_sigma_pct',
      'base_drag_sigma_pct',
      'compressibility_sigma_pct',
      'fin_effectiveness_sigma_pct',
      'wind_direction_sigma_deg',
      'wind_vertical_sigma_mps',
      'headwind_bias_sigma_mps',
      'wind_profile_magnitude_sigma_pct',
      'wind_profile_direction_sigma_deg',
      'wind_shear_sigma_pct',
      'launch_latitude_sigma_deg',
    ]
    for (const dim of expectedDims) {
      expect(src, `Missing dimension binding: ${dim}`).toMatch(
        new RegExp(`${dim}\\s*:\\s*0`),
      )
    }
    expect(expectedDims).toHaveLength(38)
  })

  it('pins the 12 added dimensions to the server envelopes and sends a typed payload', () => {
    const src = readCard()
    const expectedMaxima: Record<string, number> = {
      isp_sigma_pct: 20,
      burn_duration_sigma_pct: 15,
      cy_beta_sigma_pct: 50,
      cl_p_sigma_pct: 50,
      cn_r_sigma_pct: 50,
      cn_delta_sigma_pct: 50,
      cm_delta_sigma_pct: 50,
      cp_shift_sigma_m: 0.5,
      magnus_sigma_pct: 50,
      base_drag_sigma_pct: 50,
      compressibility_sigma_pct: 50,
      fin_effectiveness_sigma_pct: 50,
    }
    for (const [dimension, maximum] of Object.entries(expectedMaxima)) {
      expect(src, `Missing exact cap for ${dimension}`).toMatch(
        new RegExp(`${dimension}\\s*:\\s*${String(maximum).replace('.', '\\.')}`),
      )
    }
    expect(src).toContain('Record<DispersionName, number>')
    expect(src).toContain('dispersions: { ...dispersions.value }')
    expect(src).not.toContain('dispersions.value as never')
  })

  it('Tornado chart consumes report.dimensions (rank + contribution_pct)', () => {
    const src = readCard()
    expect(src).toMatch(/v-for\s*=\s*['"]entry\s+in\s+report\.dimensions['"]/)
    expect(src).toMatch(/entry\.rank/)
    expect(src).toMatch(/entry\.contribution_pct/)
    expect(src).toMatch(/entry\.dimension_name/)
  })

  it('renders the advisory note path (Rule #36 honest disclosure)', () => {
    const src = readCard()
    expect(src).toMatch(/v-if\s*=\s*['"]report\.note['"]/)
    expect(src).toMatch(/\{\{\s*report\.note\s*\}\}/)
  })

  it('handles null cep_isolated_m + baseline with "—" fallback (Rule #36, not 0)', () => {
    const src = readCard()
    expect(src).toMatch(/baseline_miss_m\s*!==\s*null\s*\?[^:]+:\s*['"]—['"]/)
    expect(src).toMatch(/cep_isolated_m\s*!==\s*null\s*\?[^:]+:\s*['"]—['"]/)
  })

  it('gates the run on the trial-cap + active-dim count (Rule #13 fail-loud)', () => {
    const src = readCard()
    expect(src).toMatch(/estimatedTrials\.value\s*>\s*maxTotalTrials\.value/)
    expect(src).toMatch(/stage4\.sensitivity\.controls\.tooManyTrials/)
    expect(src).toMatch(/activeDimCount\s*===\s*0/)
  })

  it('catches HTTP 422 and surfaces the rule + message (not a JSON dump)', () => {
    const src = readCard()
    expect(src).toMatch(/response\?\.status\s*===\s*422/)
    expect(src).toMatch(/d\.message/)
  })
})

describe('GncSensitivityCard — Live Lab wiring (no orphan route)', () => {
  it('is hosted as the `sensitivity` inspector section beside Monte Carlo', () => {
    const flow = readFileSync(FLOW_PATH, 'utf-8')
    expect(flow).toContain(
      'import GncSensitivityCard from "@/components/gnc/GncSensitivityCard.vue"',
    )
    expect(flow).toContain("section.id === 'sensitivity'")
    expect(flow).toContain(':build-request="buildCurrentRequest"')
    expect(flow).toContain('t("gncFlowView.sectionSensitivity")')
  })

  it('the i18n section label exists in both locales', () => {
    const messages = readFileSync(MESSAGES_PATH, 'utf-8')
    expect(messages).toContain('sectionSensitivity: "Sensitivity"')
    expect(messages).toContain('sectionSensitivity: "الحَساسيَّة"')
  })
})

describe('Phase 19 API client — TS schema parity (Rule #14)', () => {
  it('exports SensitivityRequest, SensitivityReport, SensitivityEntry', () => {
    const src = readApi()
    expect(src).toMatch(/export\s+interface\s+SensitivityRequest\b/)
    expect(src).toMatch(/export\s+interface\s+SensitivityReport\b/)
    expect(src).toMatch(/export\s+interface\s+SensitivityEntry\b/)
  })

  it('SensitivityReport has all advertised fields (Rule #14 wire shape)', () => {
    const src = readApi()
    const requiredFields = [
      'baseline_miss_m',
      'n_dims_tested',
      'n_runs_per_dim',
      'total_trials',
      'dimensions',
      'note',
      'base_seed',
    ]
    for (const field of requiredFields) {
      expect(src, `Missing SensitivityReport.${field}`).toMatch(
        new RegExp(`${field}\\s*:`),
      )
    }
  })

  it('SensitivityEntry has rank + contribution_pct (Tornado chart inputs)', () => {
    const src = readApi()
    const requiredFields = [
      'dimension_name',
      'sigma_value',
      'cep_isolated_m',
      'cep_delta_m',
      'contribution_pct',
      'n_valid',
      'rank',
    ]
    for (const field of requiredFields) {
      expect(src, `Missing SensitivityEntry.${field}`).toMatch(
        new RegExp(`${field}\\s*:`),
      )
    }
  })

  it('runSensitivity calls POST /runs/sensitivity (matches Pydantic endpoint)', () => {
    expect(readApi()).toMatch(/api\.post[^(]*\(\s*['"]\/runs\/sensitivity['"]/)
  })

  it('dimensionLabel + formatSigmaWithUnit exported (Tornado chart helpers)', () => {
    const src = readApi()
    expect(src).toMatch(/export\s+function\s+dimensionLabel\b/)
    expect(src).toMatch(/export\s+function\s+formatSigmaWithUnit\b/)
  })

  it('dimensionLabel covers all 38 dimensions', () => {
    const src = readApi()
    const labelEntries = (src.match(/^\s*[a-z_]+:\s+'[^']+',?\s*$/gm) || []).length
    expect(labelEntries).toBeGreaterThanOrEqual(38)
  })
})
