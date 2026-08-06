/**
 * R3.8.9 — Vitest regression guard for the Page17 Stabilization picker.
 *
 * Locks the contract that the wizard:
 *   1. ships the four-mode picker UI (testids present, all four
 *      modes listed);
 *   2. shows the spin-params block only when mode === 'spin';
 *   3. shows a wizard-side hint for tvc / rcs (no extra physics);
 *   4. seeds defaults on `vehicle.draft.aerodynamics` that match the
 *      server's Pydantic contract;
 *   5. clamps the four numeric inputs to the server's ranges so a
 *      stray paste doesn't bounce off Pydantic with a 422.
 *
 * @req SR-AER-SPIN-005
 */
import { describe, expect, it } from 'vitest'
import { readFileSync } from 'node:fs'
import { resolve, dirname } from 'node:path'
import { fileURLToPath } from 'node:url'

import type { AerodynamicsSpec, StabilizationMode } from '@/types/vehicle'
import type { RunRequest, SpinReport } from '@/api/sim'

const __filename = fileURLToPath(import.meta.url)
const __dirname = dirname(__filename)
const PAGE17 = resolve(__dirname, '..', 'Page17Aerodynamics.vue')

function readPage(): string {
  return readFileSync(PAGE17, 'utf-8')
}

describe('R3.8.9 — Page17Aerodynamics stabilization picker', () => {
  it('ships the section with the canonical testid', () => {
    const src = readPage()
    expect(src).toContain('data-testid="stabilization-section"')
  })

  it('defines all four modes in stabilizationCards', () => {
    const src = readPage()
    expect(src).toContain('stabilizationCards')
    for (const mode of ['fin', 'spin', 'tvc', 'rcs'] as const) {
      expect(src).toContain(`value: '${mode}'`)
    }
  })

  it('shows the spin-params block only when mode === spin', () => {
    const src = readPage()
    expect(src).toContain('data-testid="spin-params"')
    // The v-if guard MUST keep the spin-params hidden unless the
    // operator opts in — otherwise the wizard looks busy for fin
    // users (the 99 % case).
    expect(src).toMatch(/v-if="aero\.stabilizationMode === 'spin'"/)
  })

  it('shows a wizard-side hint for tvc / rcs (no extra physics)', () => {
    const src = readPage()
    expect(src).toContain('data-testid="stabilization-hint"')
    expect(src).toMatch(
      /v-if="aero\.stabilizationMode === 'tvc' \|\| aero\.stabilizationMode === 'rcs'"/,
    )
  })

  it('writes the picked mode into the vehicle store via @select', () => {
    const src = readPage()
    expect(src).toMatch(
      /patch\(\s*\{\s*stabilizationMode:\s*\$event\s+as\s+StabilizationMode\s*\}\s*\)/,
    )
  })

  it('renders the four spin numeric inputs with their testids', () => {
    const src = readPage()
    for (const id of ['spin-rate', 'spin-diameter', 'spin-magnus', 'spin-damping']) {
      expect(src).toContain(`data-testid="${id}"`)
    }
  })

  it('seeds defaults that match the server-side RunRequest contract', () => {
    // J-VEHICLE-BASELINE-PARITY closure (2026-05-30) — the aero bootstrap
    // defaults moved into the shared `buildDefaultAerodynamics` factory in
    // vehicle.ts (Rule #23 single source of truth) so the SAME spec is
    // seeded by the page bootstrap, `vehicleDraftFromSpec` (catalog clone),
    // AND `useBaseline` (Sandbox baseline). That parity is what stops an
    // untouched clone reporting a phantom aero "modification" (Rule #34 /
    // #36). The page bootstrap now calls the factory with a pre-derived
    // preset + the frame body diameter.
    const src = readPage()
    expect(src).toContain('buildDefaultAerodynamics(')
    expect(src).toMatch(
      /buildDefaultAerodynamics\(\s*\n?\s*deriveAeroPreset\(/,
    )
    expect(src).toMatch(/vehicle\.draft\.frame\?\.diameter_m\s*\?\?\s*null/)
    // The canonical values now live in the factory; assert them there so
    // the wizard seed, NaN clamp fallbacks, "Reset to frame diameter"
    // button, clone derivation, and Sandbox baseline all agree.
    const types = readFileSync(
      resolve(__dirname, '..', '..', '..', 'types', 'vehicle.ts'),
      'utf-8',
    )
    expect(types).toContain('export function buildDefaultAerodynamics(')
    expect(types).toContain("stabilizationMode: 'fin'")
    expect(types).toContain('initialSpinRateRadS: 0.0')
    expect(types).toContain('spinMagnusCoefficient: SPIN_DEFAULTS.magnusCoefficient')
    expect(types).toContain(
      'spinRollingDampingCoefficient: SPIN_DEFAULTS.rollingDampingCoefficient',
    )
    // SPIN_DEFAULTS values themselves still mirror the server contract.
    expect(types).toMatch(/bodyDiameterM:\s*0\.127/)
    expect(types).toMatch(/magnusCoefficient:\s*0\.30/)
    expect(types).toMatch(/rollingDampingCoefficient:\s*-0\.001/)
  })

  it('imports lucide icons for the four mode cards', () => {
    const src = readPage()
    for (const icon of ['Compass,', 'RotateCcw,', 'Move3D,', 'Wind,']) {
      expect(src).toContain(icon)
    }
  })

  it('defines per-input clamp helpers', () => {
    const src = readPage()
    // Each helper guards a Pydantic-validated bound so a stray paste
    // never reaches the server.
    for (const fn of [
      'clampSpinRate',
      'clampDiameter',
      'clampMagnus',
      'clampDamping',
    ]) {
      expect(src).toContain(`function ${fn}`)
    }
  })
})

// ─────────────────────────────────────────────────────────────────────
// F18-A — Physics-compatible stabilization mode filtering (Rule #18)
// ─────────────────────────────────────────────────────────────────────
describe('F18-A — Stabilization physics compatibility (Rule #18)', () => {
  it('defines STABILIZATION_COMPAT map covering canonical families', () => {
    const src = readPage()
    expect(src).toContain('STABILIZATION_COMPAT')
    expect(src).toContain("artillery_rocket:")
    expect(src).toContain("cruise_missile:")
    expect(src).toContain("hypersonic_glide_vehicle:")
    expect(src).toContain("tactical_ballistic_missile:")
  })

  it('fin is allowed for every family (universal)', () => {
    const src = readPage()
    const compatBlock = src.slice(
      src.indexOf('STABILIZATION_COMPAT'),
      src.indexOf('const disabledStabilizationModes'),
    )
    const lines = compatBlock.split('\n').filter((l) => l.includes("new Set(["))
    for (const line of lines) {
      expect(line).toContain("'fin'")
    }
  })

  it('spin is NOT allowed for cruise_missile', () => {
    const src = readPage()
    const cruiseLine = src
      .split('\n')
      .find((l) => l.includes("cruise_missile:"))
    expect(cruiseLine).toBeDefined()
    expect(cruiseLine).not.toContain("'spin'")
  })

  it('spin is allowed for artillery_rocket', () => {
    const src = readPage()
    const artLine = src
      .split('\n')
      .find((l) => l.includes("artillery_rocket:"))
    expect(artLine).toBeDefined()
    expect(artLine).toContain("'spin'")
  })

  it('wires :disabled and :disabled-tooltip to the CardPicker', () => {
    const src = readPage()
    expect(src).toContain(':disabled="disabledStabilizationModes"')
    expect(src).toContain(':disabled-tooltip="disabledStabilizationTooltip"')
  })

  it('resets to fin when current mode becomes incompatible', () => {
    const src = readPage()
    expect(src).toMatch(/watch\(disabledStabilizationModes/)
    expect(src).toContain("patch({ stabilizationMode: 'fin' })")
  })
})

describe('R3.8.9 — AerodynamicsSpec shape', () => {
  it('AerodynamicsSpec carries all five new R3.8.9 fields', () => {
    const spec: AerodynamicsSpec = {
      preset: 'tactical-tail',
      csvFilename: null,
      csvGrid: null,
      aeroTableOverrides: null,
      caMultiplier: 1.0,
      enableHighMachCorrections: false,
      highMachConeHalfAngleDeg: 12.0,
      stabilizationMode: 'spin',
      initialSpinRateRadS: 600.0,
      spinBodyDiameterM: 0.127,
      spinMagnusCoefficient: 0.30,
      spinRollingDampingCoefficient: -0.001,
    }
    expect(spec.stabilizationMode).toBe('spin')
    expect(spec.initialSpinRateRadS).toBeCloseTo(600.0)
    expect(spec.spinBodyDiameterM).toBeCloseTo(0.127)
    expect(spec.spinMagnusCoefficient).toBeCloseTo(0.30)
    expect(spec.spinRollingDampingCoefficient).toBeCloseTo(-0.001)
  })

  it('StabilizationMode enumerates exactly the four legal modes', () => {
    // Compile-time exhaustiveness check against the Literal type.
    const modes: StabilizationMode[] = ['fin', 'spin', 'tvc', 'rcs']
    expect(modes).toHaveLength(4)
  })
})

describe('R3.8.9 — RunRequest wire contract', () => {
  it('RunRequest type accepts the five new fields', () => {
    const req: RunRequest = {
      stabilization_mode: 'spin',
      initial_spin_rate_rad_s: 600.0,
      spin_body_diameter_m: 0.127,
      spin_magnus_coefficient: 0.30,
      spin_rolling_damping_coefficient: -0.001,
    }
    expect(req.stabilization_mode).toBe('spin')
  })

  it('SpinReport type has the four expected fields', () => {
    const report: SpinReport = {
      initial_spin_rate_rad_s: 600.0,
      final_spin_rate_rad_s: 580.0,
      final_stability_factor_sg: 1.4,
      decay_fraction: 1.0 - 580.0 / 600.0,
    }
    expect(report.decay_fraction).toBeGreaterThan(0)
  })
})
