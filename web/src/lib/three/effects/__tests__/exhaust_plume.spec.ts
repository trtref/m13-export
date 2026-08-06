// SPDX-License-Identifier: Apache-2.0
// web/src/lib/three/effects/__tests__/exhaust_plume.spec.ts
//
// @req SR-UX-070 — ExhaustPlume cuts on/off with thrust, expands at altitude.
//
// jsdom-friendly: ShaderMaterial constructor + BufferGeometry + Points all
// run without a WebGL context. We never call renderer.render(), so the
// shader source is just data.

import { describe, it, expect, beforeEach, afterEach } from 'vitest'
import * as THREE from 'three'
import { ExhaustPlume } from '../ExhaustPlume'
import { defaultSnapshotJs, type SnapshotJs } from '@/lib/wasm/sim-types'

/** SnapshotJs helper — fills only the fields the plume reads. */
function snap(overrides: Partial<SnapshotJs> = {}): SnapshotJs {
  return { ...defaultSnapshotJs(), ...overrides }
}

describe('ExhaustPlume (R7.35 F36)', () => {
  let plume: ExhaustPlume

  beforeEach(() => {
    plume = new ExhaustPlume()
  })

  afterEach(() => {
    plume.dispose()
  })

  // ---------------------------------------------------------------------
  // Lifecycle + structural checks
  // ---------------------------------------------------------------------

  it('constructs a THREE.Points with a ShaderMaterial', () => {
    expect(plume.points).toBeInstanceOf(THREE.Points)
    expect(plume.points.material).toBeInstanceOf(THREE.ShaderMaterial)
    const mat = plume.points.material as THREE.ShaderMaterial
    expect(mat.uniforms.uBaseColor.value).toBeInstanceOf(THREE.Color)
    expect(mat.uniforms.uTipColor.value).toBeInstanceOf(THREE.Color)
    expect(mat.uniforms.uAltitudeFactor.value).toBe(0)
    expect(mat.uniforms.uPropellantFraction.value).toBe(1)
    expect(mat.uniforms.uNozzleRadius.value).toBe(0.04)
  })

  it('bounds smoke sprite size so thrust cannot form a giant camera-facing disc', () => {
    const mat = plume.points.material as THREE.ShaderMaterial
    expect(mat.vertexShader).toContain('gl_PointSize = min(pointSize_px, 38.0)')
    expect(mat.vertexShader).toContain('uNozzleRadius')
    expect(mat.vertexShader).not.toContain('110.0')
    expect(mat.vertexShader).not.toContain('300.0 / max')
  })

  it('scales smoke sprites from the authored nozzle radius', () => {
    const s = snap({ thrust: 500, flightPhase: 5 })
    plume.update(0.016, [0, 0, 0], [0, -1, 0], s, 1000, 0, 0.075)
    const mat = plume.points.material as THREE.ShaderMaterial
    expect(mat.uniforms.uNozzleRadius.value).toBeCloseTo(0.075)
  })

  it('dispose() releases geometry + material without throwing', () => {
    const local = new ExhaustPlume()
    expect(() => local.dispose()).not.toThrow()
  })

  it('starts with no live particles', () => {
    expect(plume.aliveCount).toBe(0)
    expect(plume.emitting).toBe(false)
    expect(plume.currentEmitRate_per_s).toBe(0)
  })

  // ---------------------------------------------------------------------
  // Emission gating
  // ---------------------------------------------------------------------

  it('does not emit when thrust = 0', () => {
    const s = snap({ thrust: 0, flightPhase: 5 /* Boost */ })
    plume.update(0.016, [0, 0, 0], [0, -1, 0], s, 1000, 80)
    expect(plume.emitting).toBe(false)
    expect(plume.aliveCount).toBe(0)
    expect(plume.currentEmitRate_per_s).toBe(0)
  })

  it('emits when thrust > kThrustEmitThreshold_N (1.0 N)', () => {
    const s = snap({ thrust: 500, flightPhase: 5 })
    plume.update(0.016, [0, 0, 0], [0, -1, 0], s, 1000, 80)
    expect(plume.emitting).toBe(true)
    expect(plume.currentEmitRate_per_s).toBeGreaterThan(0)
    expect(plume.aliveCount).toBeGreaterThan(0)
  })

  it('stops emission within one update when thrust drops to 0', () => {
    const burning = snap({ thrust: 800, flightPhase: 5 })
    plume.update(0.016, [0, 0, 0], [0, -1, 0], burning, 1000, 80)
    expect(plume.emitting).toBe(true)

    const cutoff = snap({ thrust: 0, flightPhase: 6 /* Coast */ })
    plume.update(0.016, [0, 0, 0], [0, -1, 0], cutoff, 1000, 80)
    expect(plume.emitting).toBe(false)
    expect(plume.currentEmitRate_per_s).toBe(0)
  })

  it('blocks emission in Coast phase even with residual thrust', () => {
    const s = snap({ thrust: 200, flightPhase: 6 /* Coast */ })
    plume.update(0.016, [0, 0, 0], [0, -1, 0], s, 1000, 80)
    expect(plume.emitting).toBe(false)
  })

  // ---------------------------------------------------------------------
  // Adversarial input handling (Rule #12)
  // ---------------------------------------------------------------------

  it('survives NaN thrust without crashing (Rule #12)', () => {
    const s = snap({ thrust: NaN })
    expect(() => {
      plume.update(0.016, [0, 0, 0], [0, -1, 0], s, 1000, 80)
    }).not.toThrow()
    expect(plume.emitting).toBe(false)
  })

  it('survives negative thrust (Rule #12)', () => {
    const s = snap({ thrust: -500 })
    expect(() => {
      plume.update(0.016, [0, 0, 0], [0, -1, 0], s, 1000, 80)
    }).not.toThrow()
    expect(plume.emitting).toBe(false)
  })

  it('survives null snapshot', () => {
    expect(() => plume.update(0.016, [0, 0, 0], [0, -1, 0], null, 1000, 80))
      .not.toThrow()
    expect(plume.emitting).toBe(false)
  })

  it('survives thrustRef = 0 without division crash', () => {
    const s = snap({ thrust: 100, flightPhase: 5 })
    expect(() => plume.update(0.016, [0, 0, 0], [0, -1, 0], s, 0, 80))
      .not.toThrow()
    // With thrustRef=0 we fall back to flat baseEmitRate (no coupling).
    expect(plume.emitting).toBe(true)
    expect(plume.currentEmitRate_per_s).toBeGreaterThan(0)
  })

  it('survives NaN altitude / mass without crashing', () => {
    const s = snap({ thrust: 500, altitude: NaN, mass: NaN, flightPhase: 5 })
    expect(() => plume.update(0.016, [0, 0, 0], [0, -1, 0], s, 1000, 80))
      .not.toThrow()
    const mat = plume.points.material as THREE.ShaderMaterial
    expect(Number.isFinite(mat.uniforms.uAltitudeFactor.value)).toBe(true)
    expect(Number.isFinite(mat.uniforms.uPropellantFraction.value)).toBe(true)
  })

  it('survives zero-length nozzle direction (falls back to -Y)', () => {
    const s = snap({ thrust: 500, flightPhase: 5 })
    expect(() => plume.update(0.016, [0, 0, 0], [0, 0, 0], s, 1000, 80))
      .not.toThrow()
    expect(plume.aliveCount).toBeGreaterThan(0)
  })

  // ---------------------------------------------------------------------
  // Physics coupling
  // ---------------------------------------------------------------------

  it('altitude factor scales with snapshot.altitude (0..1)', () => {
    const sLow = snap({ thrust: 500, altitude: 0, flightPhase: 5 })
    plume.update(0.016, [0, 0, 0], [0, -1, 0], sLow, 1000, 80)
    const mat = plume.points.material as THREE.ShaderMaterial
    const lowFactor = mat.uniforms.uAltitudeFactor.value as number

    const sHigh = snap({ thrust: 500, altitude: 25_000, flightPhase: 5 })
    plume.update(0.016, [0, 0, 0], [0, -1, 0], sHigh, 1000, 80)
    const highFactor = mat.uniforms.uAltitudeFactor.value as number

    expect(lowFactor).toBe(0)
    expect(highFactor).toBeGreaterThan(0)
    expect(highFactor).toBeLessThanOrEqual(1)
    expect(highFactor).toBeGreaterThan(lowFactor)
  })

  it('altitude saturates at 50km', () => {
    const s = snap({ thrust: 500, altitude: 100_000, flightPhase: 5 })
    plume.update(0.016, [0, 0, 0], [0, -1, 0], s, 1000, 80)
    const mat = plume.points.material as THREE.ShaderMaterial
    expect(mat.uniforms.uAltitudeFactor.value).toBe(1)
  })

  it('propellant fraction drops as mass approaches dryMassRef', () => {
    const dryRef_kg = 80
    const full = snap({ thrust: 500, mass: 130 /* 80 dry + 50 prop */, flightPhase: 5 })
    plume.update(0.016, [0, 0, 0], [0, -1, 0], full, 1000, dryRef_kg)
    const mat = plume.points.material as THREE.ShaderMaterial
    const fullFrac = mat.uniforms.uPropellantFraction.value as number

    const empty = snap({ thrust: 500, mass: 80, flightPhase: 5 })
    plume.update(0.016, [0, 0, 0], [0, -1, 0], empty, 1000, dryRef_kg)
    const emptyFrac = mat.uniforms.uPropellantFraction.value as number

    expect(fullFrac).toBeGreaterThan(0)
    expect(fullFrac).toBeLessThanOrEqual(1)
    expect(emptyFrac).toBe(0)
    expect(emptyFrac).toBeLessThan(fullFrac)
  })

  it('propellant fraction = 1 when dryMassRef = 0 (no coupling)', () => {
    const s = snap({ thrust: 500, mass: 50, flightPhase: 5 })
    plume.update(0.016, [0, 0, 0], [0, -1, 0], s, 1000, 0)
    const mat = plume.points.material as THREE.ShaderMaterial
    expect(mat.uniforms.uPropellantFraction.value).toBe(1)
  })

  it('emit rate scales with thrust / thrustRef ratio', () => {
    const low = snap({ thrust: 200, flightPhase: 5 })
    plume.update(0.016, [0, 0, 0], [0, -1, 0], low, 1000, 80)
    const lowRate = plume.currentEmitRate_per_s

    const high = snap({ thrust: 800, flightPhase: 5 })
    plume.update(0.016, [0, 0, 0], [0, -1, 0], high, 1000, 80)
    const highRate = plume.currentEmitRate_per_s

    expect(highRate).toBeGreaterThan(lowRate)
    // Both should be > 0 (above threshold).
    expect(lowRate).toBeGreaterThan(0)
  })

  it('emit rate is clamped at 1.5x baseEmitRate even when thrust > thrustRef', () => {
    const baseRate = 500
    const plumeCustom = new ExhaustPlume({ baseEmitRatePerS: baseRate })
    try {
      const over = snap({ thrust: 10_000, flightPhase: 5 })
      plumeCustom.update(0.016, [0, 0, 0], [0, -1, 0], over, 1000, 80)
      // Should saturate at 1.5 × 500 = 750 (not 10000).
      expect(plumeCustom.currentEmitRate_per_s).toBeLessThanOrEqual(baseRate * 1.5 + 1e-6)
      expect(plumeCustom.currentEmitRate_per_s).toBeGreaterThan(baseRate)
    } finally {
      plumeCustom.dispose()
    }
  })

  // ---------------------------------------------------------------------
  // Particle lifecycle
  // ---------------------------------------------------------------------

  it('particles die after their lifetime expires', () => {
    const s = snap({ thrust: 500, flightPhase: 5 })
    plume.update(0.016, [0, 0, 0], [0, -1, 0], s, 1000, 80)
    const aliveAfterEmit = plume.aliveCount
    expect(aliveAfterEmit).toBeGreaterThan(0)

    // Stop emission and advance well past the persistent trail lifetime.
    const off = snap({ thrust: 0, flightPhase: 6 })
    for (let i = 0; i < 600; ++i) {
      plume.update(0.05, [0, 0, 0], [0, -1, 0], off, 1000, 80)
    }
    expect(plume.aliveCount).toBe(0)
  })

  it('keeps launch smoke alive through a representative short flight', () => {
    const burning = snap({ thrust: 800, flightPhase: 5 })
    plume.update(0.05, [0, 0, 0], [0, -1, 0], burning, 1000, 0)
    const off = snap({ thrust: 0, flightPhase: 6 })
    for (let i = 0; i < 400; ++i) {
      plume.update(0.05, [0, 0, 0], [0, -1, 0], off, 1000, 0)
    }
    expect(plume.aliveCount).toBeGreaterThan(0)
  })

  it('keeps emitted smoke fixed in launch/world space as the rocket moves', () => {
    const burning = snap({ thrust: 800, flightPhase: 5 })
    plume.update(
      0.05,
      [0, -0.5, 0],
      [0, -1, 0],
      burning,
      1000,
      0,
      0.04,
      [0, 0, 0],
    )
    const positions = plume.points.geometry.getAttribute(
      'position',
    ) as THREE.BufferAttribute
    const firstVisibleIndex = Array.from(
      { length: positions.count },
      (_, index) => index,
    ).find((index) => positions.getX(index) < 1e5)
    expect(firstVisibleIndex).toBeDefined()
    const beforeY = positions.getY(firstVisibleIndex!)

    plume.update(
      0,
      [0, -0.5, 0],
      [0, -1, 0],
      snap({ thrust: 0, flightPhase: 6 }),
      1000,
      0,
      0.04,
      [0, 5, 0],
    )
    expect(positions.getY(firstVisibleIndex!)).toBeCloseTo(beforeY - 5)
    expect(plume.aliveCount).toBeGreaterThan(0)
  })

  // ---------------------------------------------------------------------
  // setEnabled toggle
  // ---------------------------------------------------------------------

  it('setEnabled(false) hides the points object', () => {
    const s = snap({ thrust: 500, flightPhase: 5 })
    plume.update(0.016, [0, 0, 0], [0, -1, 0], s, 1000, 80)
    expect(plume.points.visible).toBe(true)

    plume.setEnabled(false)
    expect(plume.points.visible).toBe(false)
    expect(plume.emitting).toBe(false)
  })

  it('setEnabled(false) blocks emission on subsequent updates', () => {
    plume.setEnabled(false)
    const s = snap({ thrust: 500, flightPhase: 5 })
    plume.update(0.016, [0, 0, 0], [0, -1, 0], s, 1000, 80)
    expect(plume.emitting).toBe(false)
    expect(plume.currentEmitRate_per_s).toBe(0)
  })

  it('setEnabled(true) restores emission capability', () => {
    plume.setEnabled(false)
    plume.setEnabled(true)
    const s = snap({ thrust: 500, flightPhase: 5 })
    plume.update(0.016, [0, 0, 0], [0, -1, 0], s, 1000, 80)
    expect(plume.points.visible).toBe(true)
    expect(plume.emitting).toBe(true)
  })

  // ---------------------------------------------------------------------
  // dt edge cases
  // ---------------------------------------------------------------------

  it('handles dt = 0 without spawning particles', () => {
    const s = snap({ thrust: 500, flightPhase: 5 })
    plume.update(0, [0, 0, 0], [0, -1, 0], s, 1000, 80)
    // emit rate is still computed, but no spawning with dt=0.
    expect(plume.currentEmitRate_per_s).toBeGreaterThan(0)
    expect(plume.aliveCount).toBe(0)
  })

  it('handles NaN dt by treating as 0 (no crash)', () => {
    const s = snap({ thrust: 500, flightPhase: 5 })
    expect(() => plume.update(NaN, [0, 0, 0], [0, -1, 0], s, 1000, 80))
      .not.toThrow()
    expect(plume.aliveCount).toBe(0)
  })
})
