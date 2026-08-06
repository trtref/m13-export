// SPDX-License-Identifier: Apache-2.0
//
// J-PMV Phase 5H -- source-level contract for cinematic trail/effects host.

import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'

import { describe, expect, it } from 'vitest'

const WEB_ROOT = resolve(__dirname, '..', '..', '..')
const SRC = readFileSync(
  resolve(WEB_ROOT, 'components/preview/usePreviewCinematicEffectsScene.ts'),
  'utf-8',
)

describe('usePreviewCinematicEffectsScene', () => {
  it('centralizes trail, particles, physics effects, and engine audio construction', () => {
    expect(SRC).toMatch(/const trail = new FlightTrail\(\)/)
    expect(SRC).toMatch(/scene\.add\(trail\.mesh\)/)
    expect(SRC).toMatch(/new CinemaParticleSystem\(\)/)
    expect(SRC).not.toMatch(/particles\.addTo\(scene\)/)
    expect(SRC).toMatch(/scene\.add\(particles\.dust\.mesh\)/)
    expect(SRC).toMatch(/scene\.add\(particles\.debris\.mesh\)/)
    expect(SRC).toMatch(/particles\.plume\.setEmitting\(false\)/)
    expect(SRC).toMatch(/const exhaustPlume = new ExhaustPlume\(\)/)
    expect(SRC).toMatch(/scene\.add\(exhaustPlume\.points\)/)
    expect(SRC).toMatch(/const engineGlow = new EngineGlow\(\)/)
    expect(SRC).toMatch(/scene\.add\(engineGlow\.group\)/)
    expect(SRC).toMatch(/const engineThrustSound = new EngineThrustSound\(\)/)
    expect(SRC).toMatch(/const sonicCone = new SonicCone\(\)/)
    expect(SRC).toMatch(/scene\.add\(sonicCone\.mesh\)/)
    expect(SRC).toMatch(/const heatShimmer = new HeatShimmer\(\)/)
    expect(SRC).not.toContain('ImpactCircle')
  })

  it('owns crash-replay reset for particle pools that need a clean run state', () => {
    expect(SRC).toMatch(/function resetParticles\(\): CinemaParticleSystem \{/)
    expect(SRC).toMatch(/particles\.removeFrom\(scene\)/)
    expect(SRC).toMatch(/particles\.dispose\(\)/)
    expect(SRC).toMatch(/particles = buildDormantParticles\(scene\)/)
    expect(SRC).toMatch(/function resetExhaustPlume\(\): ExhaustPlume \{/)
    expect(SRC).toMatch(/scene\.remove\(exhaustPlume\.points\)/)
    expect(SRC).toMatch(/exhaustPlume\.dispose\(\)/)
    expect(SRC).toMatch(/exhaustPlume = buildExhaustPlume\(scene\)/)
  })

  it('returns one idempotent dispose hook for all non-composer-owned resources', () => {
    expect(SRC).toMatch(/let disposed = false/)
    expect(SRC).toMatch(/if \(disposed\) return/)
    expect(SRC).toMatch(/scene\.remove\(trail\.mesh\)/)
    expect(SRC).toMatch(/trail\.dispose\(\)/)
    expect(SRC).toMatch(/particles\.removeFrom\(scene\)/)
    expect(SRC).toMatch(/particles\.dispose\(\)/)
    expect(SRC).toMatch(/scene\.remove\(engineGlow\.group\)/)
    expect(SRC).toMatch(/engineGlow\.dispose\(\)/)
    expect(SRC).toMatch(/engineThrustSound\.dispose\(\)/)
    expect(SRC).toMatch(/scene\.remove\(sonicCone\.mesh\)/)
    expect(SRC).toMatch(/sonicCone\.dispose\(\)/)
  })
})
