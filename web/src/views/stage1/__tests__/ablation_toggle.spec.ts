/**
 * R3.8.8 — Vitest regression guard for the Page18 TPS Ablation toggle.
 *
 * Locks the contract that the wizard:
 *   1. ships the toggle UI (testid + label) and the material picker;
 *   2. stores the new fields in `vehicle.draft.thermal`;
 *   3. clamps the thickness + nose-radius inputs to the server's
 *      accepted range so a stray paste of "1000" doesn't bounce off
 *      Pydantic with a cryptic 422;
 *   4. defaults match the server-side `RunRequest` defaults so a
 *      missing field on either side never flips the toggle silently.
 *
 * @req SR-AER-ABL-003
 */
import { describe, expect, it } from 'vitest'
import { readFileSync } from 'node:fs'
import { resolve, dirname } from 'node:path'
import { fileURLToPath } from 'node:url'

import type { AblationMaterial, ThermalSpec } from '@/types/vehicle'
import type { RunRequest } from '@/api/sim'

const __filename = fileURLToPath(import.meta.url)
const __dirname = dirname(__filename)
const PAGE18 = resolve(__dirname, '..', 'Page18Thermal.vue')

function readPage(): string {
  return readFileSync(PAGE18, 'utf-8')
}

describe('R3.8.8 — Page18Thermal Ablation toggle', () => {
  it('ships the master ablation toggle with the canonical testid', () => {
    const src = readPage()
    expect(src).toContain('data-testid="ablation-toggle"')
  })

  it('renders the material + geometry picker only when the toggle is on', () => {
    const src = readPage()
    expect(src).toContain('data-testid="ablation-config"')
    // The v-if guard keeps the picker hidden so subsonic vehicles
    // don't see five fields they will never use.
    expect(src).toMatch(/v-if="t\.enableAblation"/)
  })

  it('exposes a radio for every server-side material literal', () => {
    const src = readPage()
    // The page emits the testid via a dynamic binding
    // (`:data-testid="\`material-${m.key}\`"`) so the rendered DOM
    // carries one row per material in the ABLATION_MATERIALS array.
    // We assert (a) the binding is present and (b) every expected key
    // appears in the inline material list.
    expect(src).toMatch(/:data-testid="`material-\$\{m\.key\}`"/)
    // J-I18N.PAGE-BODIES — the materials moved to an ABLATION_KEYS
    // string tuple (labels/hints now resolve via tt('thermalBody.mat*'));
    // every canonical key still appears verbatim in the page source.
    const expected: AblationMaterial[] = [
      'carbon-carbon',
      'pica',
      'silica-phenolic',
      'cork',
    ]
    for (const k of expected) {
      expect(src).toContain(`'${k}'`)
    }
  })

  it('ships testids on the thickness and nose-radius numeric inputs', () => {
    const src = readPage()
    expect(src).toContain('data-testid="tps-thickness"')
    expect(src).toContain('data-testid="nose-radius"')
  })

  it('writes the toggle into the vehicle store via `enableAblation`', () => {
    const src = readPage()
    expect(src).toMatch(/patch\(\s*\{\s*enableAblation:/)
  })

  it('writes the material via `ablationMaterial: m.key`', () => {
    const src = readPage()
    expect(src).toMatch(/patch\(\s*\{\s*ablationMaterial:\s*m\.key\s*\}\)/)
  })

  it('clamps thickness + nose-radius before patching the store', () => {
    const src = readPage()
    // The clamp helpers exist and are referenced inside @input handlers.
    expect(src).toContain('function clampThickness')
    expect(src).toContain('function clampNoseRadius')
    expect(src).toContain('clampThickness(')
    expect(src).toContain('clampNoseRadius(')
  })

  it('sources defaults that match the server-side RunRequest contract', () => {
    // J-VEHICLE-BASELINE-PARITY (2026-05-30) — the thermal defaults moved
    // into the shared `buildDefaultThermal` factory (vehicle.ts) so the
    // page bootstrap, `vehicleDraftFromSpec`, and `useBaseline` all seed
    // the SAME spec (Rule #23) — that parity stops an untouched clone
    // reporting a phantom thermal "modification" (Rule #34 / #36).
    const src = readPage()
    expect(src).toContain('buildDefaultThermal()')
    // Toggle off, carbon-carbon, 5 mm, 0.05 m — exactly what Pydantic
    // hands back if the field is omitted. Drift would silently flip the
    // toggle on a fresh vehicle on either side. The canonical values now
    // live in the factory.
    const types = readFileSync(
      resolve(__dirname, '..', '..', '..', 'types', 'vehicle.ts'),
      'utf-8',
    )
    expect(types).toContain('export function buildDefaultThermal(')
    expect(types).toContain('enableAblation: false')
    expect(types).toContain("ablationMaterial: 'carbon-carbon'")
    expect(types).toContain('tpsThicknessMm: 5.0')
    expect(types).toContain('noseRadiusM: 0.05')
  })
})

describe('R3.8.8 — ThermalSpec shape', () => {
  it('ThermalSpec carries the four new ablation fields', () => {
    // Type-only via value-level shape — typeof errors here would mean
    // the interface drifted from what Page18 expects.
    const spec: ThermalSpec = {
      enableAblation: false,
      ablationMaterial: 'carbon-carbon',
      tpsThicknessMm: 5.0,
      noseRadiusM: 0.05,
    }
    expect(spec.enableAblation).toBe(false)
    expect(spec.ablationMaterial).toBe('carbon-carbon')
    expect(spec.tpsThicknessMm).toBeCloseTo(5.0)
    expect(spec.noseRadiusM).toBeCloseTo(0.05)
  })

  it('AblationMaterial union admits all four catalog keys', () => {
    const all: AblationMaterial[] = [
      'carbon-carbon',
      'pica',
      'silica-phenolic',
      'cork',
    ]
    expect(all).toHaveLength(4)
  })
})

describe('R3.8.8 — RunRequest API surface', () => {
  it('RunRequest exposes the four new ablation fields', () => {
    // Type-only smoke test: a body with every R3.8.8 field must
    // type-check. If the wire contract drifts (e.g., the server adds a
    // 5th field) this won't fail, but it locks down the existing four.
    const body: RunRequest = {
      enable_ablation: true,
      ablation_material: 'carbon-carbon',
      tps_thickness_mm: 5.0,
      nose_radius_m: 0.05,
    }
    expect(body.enable_ablation).toBe(true)
    expect(body.ablation_material).toBe('carbon-carbon')
  })
})
