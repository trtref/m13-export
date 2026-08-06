// SPDX-License-Identifier: Apache-2.0
// particleSystem.spec.ts — vitest coverage for R4.5.7 Cinema effects.
//
// Contracts under test:
//   * PlumeEmitter spawns at the configured rate while `emitting=true`
//     and stops growing when `emitting=false`.
//   * DustEmitter.burst() spawns exactly `burstCount` alive particles.
//   * DebrisEmitter.burst() spawns an upward-biased radial burst.
//   * All three emitters converge to 0 alive particles after a long
//     enough simulation.
//   * dispose() is idempotent.
//
// No WebGL is exercised — the tests only read the CPU-side Float32Array
// state and the (auto-stubbed) GPU buffer attributes.
import { describe, expect, it } from 'vitest'
import * as THREE from 'three'

import {
  CinemaParticleSystem,
  DEFAULT_DEBRIS_CONFIG,
  DEFAULT_DUST_CONFIG,
  DEFAULT_PLUME_CONFIG,
  DebrisEmitter,
  DustEmitter,
  PlumeEmitter,
} from '../particleSystem'

// Advance by many tiny steps instead of a single big one — matches how
// requestAnimationFrame would drive the emitters. Each emitter has a
// different ``update`` signature so we type-erase via ``any`` — this is
// strictly test-harness glue.
// eslint-disable-next-line @typescript-eslint/no-explicit-any
function step(emitter: any, dtTotal: number, dtEach: number, ...args: any[]): void {
  let t = 0
  while (t < dtTotal) {
    const dt = Math.min(dtEach, dtTotal - t)
    emitter.update(dt, ...args)
    t += dt
  }
}

function expectDeadPoolParked(emitter: { mesh: { geometry: THREE.BufferGeometry } }): void {
  const positions = emitter.mesh.geometry.getAttribute('position').array as Float32Array
  expect(positions.length).toBeGreaterThan(0)
  expect([...positions].every((coordinate) => coordinate === 1e6)).toBe(true)
}

// ---------------------------------------------------------------------------
// PlumeEmitter
// ---------------------------------------------------------------------------

describe('PlumeEmitter', () => {
  it('does not spawn until setEmitting(true)', () => {
    const p = new PlumeEmitter({ ...DEFAULT_PLUME_CONFIG, capacity: 20, rate: 100 })
    step(p, 0.5, 0.016, [0, 0, 0], [0, -1, 0])
    expect(p.aliveCount).toBe(0)
  })

  it('spawns approximately rate × dt particles while emitting', () => {
    const p = new PlumeEmitter({ ...DEFAULT_PLUME_CONFIG, capacity: 200, rate: 100, lifetime: [10, 10] })
    p.setEmitting(true)
    // 1 s at rate=100 ≈ 100 particles; allow a spawn/advance off-by-one slop.
    step(p, 1.0, 0.02, [0, 0, 0], [0, -1, 0])
    expect(p.aliveCount).toBeGreaterThan(80)
    expect(p.aliveCount).toBeLessThanOrEqual(200)
  })

  it('stops growing once setEmitting(false)', () => {
    const p = new PlumeEmitter({ ...DEFAULT_PLUME_CONFIG, capacity: 200, rate: 100, lifetime: [10, 10] })
    p.setEmitting(true)
    step(p, 0.3, 0.02, [0, 0, 0], [0, -1, 0])
    const before = p.aliveCount
    p.setEmitting(false)
    step(p, 0.3, 0.02, [0, 0, 0], [0, -1, 0])
    expect(p.aliveCount).toBeLessThanOrEqual(before)
  })

  it('drains to zero after particles exceed their lifetime', () => {
    const p = new PlumeEmitter({ ...DEFAULT_PLUME_CONFIG, capacity: 60, rate: 60, lifetime: [0.2, 0.3] })
    p.setEmitting(true)
    step(p, 0.5, 0.02, [0, 0, 0], [0, -1, 0])
    p.setEmitting(false)
    step(p, 3.0, 0.05, [0, 0, 0], [0, -1, 0])
    expect(p.aliveCount).toBe(0)
  })

  it('moves particles along the exhaust direction', () => {
    const p = new PlumeEmitter({
      ...DEFAULT_PLUME_CONFIG,
      capacity: 5, rate: 5, exhaustSpeed: 10, spread: 0, lifetime: [2, 2],
    })
    p.setEmitting(true)
    p.update(0.2, [0, 1, 0], [0, -1, 0])  // one spawn cycle + integrate
    const buf = (p.mesh.geometry.getAttribute('position').array as Float32Array)
    let seenBelow = false
    for (let i = 0; i < 5; ++i) {
      const y = buf[i * 3 + 1]
      // Alive particles should have descended from y=1 toward y<1 after 200 ms.
      if (y < 1 && y > -1e5) seenBelow = true
    }
    expect(seenBelow).toBe(true)
  })

  it('dispose() releases geometry without throwing', () => {
    const p = new PlumeEmitter()
    expect(() => p.dispose()).not.toThrow()
    expect(() => p.dispose()).not.toThrow()
  })
})

// ---------------------------------------------------------------------------
// DustEmitter
// ---------------------------------------------------------------------------

describe('DustEmitter', () => {
  it('spawns exactly burstCount particles', () => {
    const d = new DustEmitter({ ...DEFAULT_DUST_CONFIG, capacity: 100, burstCount: 40 })
    d.burst([0, 0, 0])
    // ``alive`` is populated by advance(); run one tiny frame to fill it.
    d.update(0.001)
    expect(d.aliveCount).toBe(40)
  })

  it('places the ring around the spawn origin', () => {
    const d = new DustEmitter({
      ...DEFAULT_DUST_CONFIG, capacity: 20, burstCount: 20,
      ringRadius: 0.5, radialSpeed: 0,  // freeze spread so test is stable
    })
    d.burst([1, 0, 2])
    d.update(0.001)
    const buf = d.mesh.geometry.getAttribute('position').array as Float32Array
    for (let i = 0; i < 20; ++i) {
      const dx = buf[i * 3] - 1
      const dz = buf[i * 3 + 2] - 2
      const r = Math.sqrt(dx * dx + dz * dz)
      expect(r).toBeCloseTo(0.5, 5)
    }
  })

  it('dust particles decay to zero over their lifetime', () => {
    const d = new DustEmitter({ ...DEFAULT_DUST_CONFIG, capacity: 40, burstCount: 40, lifetime: 0.4 })
    d.burst([0, 0, 0])
    step(d, 3.0, 0.05)
    expect(d.aliveCount).toBe(0)
  })

  it('dispose() is idempotent', () => {
    const d = new DustEmitter()
    expect(() => d.dispose()).not.toThrow()
    expect(() => d.dispose()).not.toThrow()
  })
})

// ---------------------------------------------------------------------------
// DebrisEmitter
// ---------------------------------------------------------------------------

describe('DebrisEmitter', () => {
  it('spawns burstCount particles on burst()', () => {
    const d = new DebrisEmitter({ ...DEFAULT_DEBRIS_CONFIG, capacity: 80, burstCount: 48 })
    d.burst([0, 0, 0])
    d.update(0.001)
    expect(d.aliveCount).toBe(48)
  })

  it('biases debris upward at spawn', () => {
    const d = new DebrisEmitter({ ...DEFAULT_DEBRIS_CONFIG, capacity: 40, burstCount: 40 })
    d.burst([0, 0, 0])
    d.update(0.01)  // tiny advance so positions are integrated
    const buf = d.mesh.geometry.getAttribute('position').array as Float32Array
    let positives = 0
    let negatives = 0
    for (let i = 0; i < 40; ++i) {
      const y = buf[i * 3 + 1]
      if (y > 0) positives++
      else if (y < 0) negatives++
    }
    // Upward-biased: majority should be non-negative after a single
    // tiny step (gravity hasn't pulled them down yet).
    expect(positives).toBeGreaterThan(negatives)
  })

  it('caps at capacity when burstCount > capacity', () => {
    const d = new DebrisEmitter({ ...DEFAULT_DEBRIS_CONFIG, capacity: 10, burstCount: 100 })
    d.burst([0, 0, 0])
    d.update(0.001)
    expect(d.aliveCount).toBeLessThanOrEqual(10)
  })

  it('drains to zero under gravity + lifetime expiry', () => {
    const d = new DebrisEmitter({ ...DEFAULT_DEBRIS_CONFIG, capacity: 40, burstCount: 40, lifetime: 0.5 })
    d.burst([0, 0, 0])
    step(d, 3.0, 0.05)
    expect(d.aliveCount).toBe(0)
  })

  it('dispose() is idempotent', () => {
    const d = new DebrisEmitter()
    expect(() => d.dispose()).not.toThrow()
    expect(() => d.dispose()).not.toThrow()
  })
})

// ---------------------------------------------------------------------------
// CinemaParticleSystem (aggregate)
// ---------------------------------------------------------------------------

describe('CinemaParticleSystem', () => {
  it('constructs all three emitters', () => {
    const sys = new CinemaParticleSystem()
    expect(sys.plume).toBeInstanceOf(PlumeEmitter)
    expect(sys.dust).toBeInstanceOf(DustEmitter)
    expect(sys.debris).toBeInstanceOf(DebrisEmitter)
  })

  it('parks every inactive GPU point outside the camera frustum at construction', () => {
    const sys = new CinemaParticleSystem()
    expectDeadPoolParked(sys.plume)
    expectDeadPoolParked(sys.dust)
    expectDeadPoolParked(sys.debris)
  })

  it('dispose() cleans up without throwing', () => {
    const sys = new CinemaParticleSystem()
    expect(() => sys.dispose()).not.toThrow()
    expect(() => sys.dispose()).not.toThrow()
  })
})
