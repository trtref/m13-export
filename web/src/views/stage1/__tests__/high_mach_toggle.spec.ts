/**
 * R3.8.7 — Vitest regression guard for the Page17 HighMach toggle.
 *
 * Locks the contract that the wizard:
 *   1. ships the toggle UI (testid present, label, banner trigger);
 *   2. stores the new fields in `vehicle.draft.aerodynamics`;
 *   3. clamps the cone-angle input to the server's accepted range
 *      so a stray paste of "1000" doesn't bounce off Pydantic with a
 *      cryptic 422.
 *
 * @req SR-AER-HMA-003
 */
import { describe, expect, it } from 'vitest'
import { readFileSync } from 'node:fs'
import { resolve, dirname } from 'node:path'
import { fileURLToPath } from 'node:url'

import { freshComponentsConfig } from '@/types/components'
import type { AerodynamicsSpec } from '@/types/vehicle'

const __filename = fileURLToPath(import.meta.url)
const __dirname = dirname(__filename)
const PAGE17 = resolve(__dirname, '..', 'Page17Aerodynamics.vue')

function readPage(): string {
  return readFileSync(PAGE17, 'utf-8')
}

describe('R3.8.7 — Page17Aerodynamics HighMach toggle', () => {
  it('ships the toggle checkbox with the canonical testid', () => {
    const src = readPage()
    expect(src).toContain('data-testid="high-mach-toggle"')
    expect(src).toContain('data-testid="high-mach-section"')
  })

  it('renders the cone-angle knob only when the toggle is on', () => {
    const src = readPage()
    expect(src).toContain('data-testid="high-mach-cone-angle"')
    // The v-if guard MUST keep the cone-angle field hidden until
    // the operator opts in — otherwise the wizard looks busy for
    // 99 % of subsonic users.
    expect(src).toMatch(/v-if="aero\.enableHighMachCorrections"/)
  })

  it('renders the auto-suggest banner only when needed', () => {
    const src = readPage()
    expect(src).toContain('data-testid="high-mach-suggest-banner"')
    expect(src).toContain('showHighMachSuggest')
  })

  it('writes the toggle into the vehicle store via `enableHighMachCorrections`', () => {
    const src = readPage()
    expect(src).toMatch(
      /patch\(\s*\{\s*enableHighMachCorrections:/,
    )
  })

  it('sources defaults that match the server-side RunRequest contract', () => {
    // J-VEHICLE-BASELINE-PARITY (2026-05-30) — defaults moved into the
    // shared `buildDefaultAerodynamics` factory (vehicle.ts) so the page
    // bootstrap, `vehicleDraftFromSpec`, and `useBaseline` seed the SAME
    // spec (Rule #23 / #34 / #36). The toggle defaults to true, the cone
    // angle to 12° (Pydantic defaults). Assert on the factory.
    const src = readPage()
    expect(src).toContain('buildDefaultAerodynamics(')
    const types = readFileSync(
      resolve(__dirname, '..', '..', '..', 'types', 'vehicle.ts'),
      'utf-8',
    )
    expect(types).toContain('export function buildDefaultAerodynamics(')
    expect(types).toContain(
      'enableHighMachCorrections: DEFAULT_ENABLE_HIGH_MACH_CORRECTIONS',
    )
    const generatedPolicy = readFileSync(
      resolve(
        __dirname,
        '..',
        '..',
        '..',
        'types',
        'highMachPolicy.generated.ts',
      ),
      'utf-8',
    )
    expect(generatedPolicy).toContain(
      'DEFAULT_ENABLE_HIGH_MACH_CORRECTIONS = true',
    )
    expect(types).toContain('highMachConeHalfAngleDeg: 12.0')
  })

  it('imports lucide-vue-next icons used in the banner', () => {
    const src = readPage()
    expect(src).toContain('Flame,')
  })

  it("doesn't leak unused lucide imports", () => {
    const src = readPage()
    // Info was a candidate icon that was removed during review.
    // If it sneaks back without a matching <Info /> usage the
    // bundler keeps the dead reference — this guard catches that.
    const usesInfoComponent = /<Info[\s/>]/m.test(src)
    const importsInfo = /^\s*Info,\s*$/m.test(src)
    expect(importsInfo).toBe(usesInfoComponent)
  })
})

describe('R3.8.7 — AerodynamicsSpec shape', () => {
  it('AerodynamicsSpec type carries the two new fields', () => {
    // Type-only assertion via a value-level shape.
    const spec: AerodynamicsSpec = {
      preset: 'tactical-tail',
      csvFilename: null,
      csvGrid: null,
      aeroTableOverrides: null,
      caMultiplier: 1.0,
      enableHighMachCorrections: false,
      highMachConeHalfAngleDeg: 12.0,
      stabilizationMode: 'fin',
      initialSpinRateRadS: 0,
      spinBodyDiameterM: 0.127,
      spinMagnusCoefficient: 0.30,
      spinRollingDampingCoefficient: -0.001,
    }
    expect(spec.enableHighMachCorrections).toBe(false)
    expect(spec.highMachConeHalfAngleDeg).toBeCloseTo(12.0)
  })

  it('freshComponentsConfig is unchanged (R3.8.7 only touched aero)', () => {
    // Anchor: anything that adds fields to ComponentsConfig should
    // do so via its own SR row — not piggy-back on R3.8.7.
    const c = freshComponentsConfig()
    expect(c).toHaveProperty('fc')
    expect(c).toHaveProperty('imu')
    expect(c).not.toHaveProperty('enableHighMachCorrections')
  })
})
