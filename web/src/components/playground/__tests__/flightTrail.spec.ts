// SPDX-License-Identifier: Apache-2.0
// flightTrail.spec.ts — vitest coverage for the R4.5.2 trail builder.
//
// Locks the contracts:
//   * Capacity is finite, push wraps in chronological order.
//   * Per-phase colour palette returns the expected RGB triplets.
//   * NED → scene mapping flips Z to upward Y.
//   * dispose() is idempotent.
import { describe, expect, it } from 'vitest'

import {
  DEFAULT_NED_TO_SCENE,
  DEFAULT_TRAIL_CAPACITY,
  FlightTrail,
  colourForPhase,
  nedToScenePoint,
} from '../flightTrail'

// ---------------------------------------------------------------------------
// colourForPhase
// ---------------------------------------------------------------------------

describe('colourForPhase', () => {
  it('returns the boost-orange triplet for phase 5', () => {
    const [r, g, b] = colourForPhase(5)
    expect(r).toBeGreaterThan(0.9)
    expect(g).toBeLessThan(0.5)
    expect(b).toBeLessThan(0.2)
  })
  it('returns blue-ish for coast (6)', () => {
    const [r, , b] = colourForPhase(6)
    expect(b).toBeGreaterThan(r)  // bluer than red
  })
  it('returns red-ish for crashed (13)', () => {
    const [r, g, b] = colourForPhase(13)
    expect(r).toBeGreaterThan(g)
    expect(r).toBeGreaterThan(b)
  })
  it('falls back to grey for unknown phases', () => {
    const [r, g, b] = colourForPhase(999)
    expect(r).toBeCloseTo(g, 2)
    expect(g).toBeCloseTo(b, 2)
  })
})

// ---------------------------------------------------------------------------
// nedToScenePoint
// ---------------------------------------------------------------------------

describe('nedToScenePoint', () => {
  it('flips NED -Z (down) into scene +Y (up)', () => {
    const p = nedToScenePoint([0, 0, -500])  // 500 m altitude
    expect(p.y).toBeGreaterThan(0)
    expect(p.x).toBe(0)
    expect(p.z).toBe(0)
  })
  it('maps north to +X and east to +Z', () => {
    const p = nedToScenePoint([1000, 500, 0])
    expect(p.x).toBeGreaterThan(0)
    expect(p.z).toBeGreaterThan(0)
  })
  it('respects custom altitude scaling', () => {
    const a = nedToScenePoint([0, 0, -1000])
    const b = nedToScenePoint([0, 0, -1000], {
      altitudeScale:    DEFAULT_NED_TO_SCENE.altitudeScale * 2,
      horizontalScale:  DEFAULT_NED_TO_SCENE.horizontalScale,
    })
    expect(b.y).toBeCloseTo(a.y * 2, 6)
  })
})

// ---------------------------------------------------------------------------
// FlightTrail ring buffer
// ---------------------------------------------------------------------------

describe('FlightTrail', () => {
  it('starts empty with the expected capacity', () => {
    const t = new FlightTrail(8)
    expect(t.length).toBe(0)
    expect(t.capacity).toBe(8)
  })
  it('uses the default capacity when none is given', () => {
    const t = new FlightTrail()
    expect(t.capacity).toBe(DEFAULT_TRAIL_CAPACITY)
  })

  it('grows up to capacity then wraps', () => {
    const t = new FlightTrail(3)
    t.push({ x: 0, y: 0, z: 0, phase: 5 })
    t.push({ x: 1, y: 1, z: 0, phase: 5 })
    t.push({ x: 2, y: 2, z: 0, phase: 5 })
    expect(t.length).toBe(3)
    // Wrap — push a fourth entry, length stays at capacity.
    t.push({ x: 3, y: 3, z: 0, phase: 6 })
    expect(t.length).toBe(3)
  })

  it('updates the geometry draw range as it grows', () => {
    const t = new FlightTrail(5)
    expect(t.mesh.geometry.drawRange.count).toBe(0)
    t.push({ x: 0, y: 0, z: 0, phase: 0 })
    expect(t.mesh.geometry.drawRange.count).toBe(1)
    t.push({ x: 1, y: 0, z: 0, phase: 0 })
    expect(t.mesh.geometry.drawRange.count).toBe(2)
  })

  it('writes the per-phase colour into the buffer', () => {
    const t = new FlightTrail(2)
    t.push({ x: 0, y: 0, z: 0, phase: 5 })
    const colourAttr = t.mesh.geometry.getAttribute('color')
    // First vertex's red channel should match boost-orange (≈ 1.0).
    expect(colourAttr.getX(0)).toBeGreaterThan(0.9)
  })

  it('clear() empties the trail without disposing the buffer', () => {
    const t = new FlightTrail(5)
    t.push({ x: 0, y: 0, z: 0, phase: 5 })
    t.push({ x: 1, y: 1, z: 0, phase: 5 })
    t.clear()
    expect(t.length).toBe(0)
    expect(t.mesh.geometry.drawRange.count).toBe(0)
    // Pushing after clear works again.
    t.push({ x: 0, y: 0, z: 0, phase: 0 })
    expect(t.length).toBe(1)
  })

  it('keeps chronological order across the wrap boundary', () => {
    // Capacity 3 — push 5 points; the visible segment must be the
    // last 3 (2,3,4).
    const t = new FlightTrail(3)
    for (let i = 0; i < 5; ++i) {
      t.push({ x: i, y: 0, z: 0, phase: 5 })
    }
    expect(t.length).toBe(3)
    const posAttr = t.mesh.geometry.getAttribute('position')
    // After wrap normalisation the buffer holds points 2, 3, 4 in order.
    expect(posAttr.getX(0)).toBe(2)
    expect(posAttr.getX(1)).toBe(3)
    expect(posAttr.getX(2)).toBe(4)
  })

  it('dispose() releases the geometry without throwing on second call', () => {
    const t = new FlightTrail(2)
    expect(() => t.dispose()).not.toThrow()
    // Second dispose must not error (Three.js dispose is idempotent).
    expect(() => t.dispose()).not.toThrow()
  })
})
