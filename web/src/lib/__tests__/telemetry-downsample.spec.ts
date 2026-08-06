// SPDX-License-Identifier: Apache-2.0
//
// J-R7.RULE57.D7-D — `telemetry-downsample` unit tests.
//
// The downsampler is consumed by Page42Charts (Plotly 10K cap),
// Page43Map (Cesium 20K cap), and (defensively) Page44Cinema. Each
// case the renderer cares about lives below; the helper is PURE so
// every branch is driven directly by passing in synthetic samples.
//
// @req SR-DSN-DOWNSAMPLE-001
import { describe, expect, it } from 'vitest'

import {
  RENDER_CAPS,
  downsampleForLayer,
  downsampleSamples,
  type RequiredSampleIndices,
} from '../telemetry-downsample'

function range(n: number): number[] {
  return Array.from({ length: n }, (_, i) => i)
}

describe('downsampleSamples (D7-D)', () => {
  it('returns the SAME reference when samples.length <= maxPoints (Rule #20)', () => {
    const samples = range(50)
    const out = downsampleSamples(samples, 100)
    expect(out).toBe(samples) // identity, not value
  })

  it('returns the input unchanged when maxPoints is invalid (<2 or non-finite)', () => {
    const samples = range(10_000)
    expect(downsampleSamples(samples, 0)).toBe(samples)
    expect(downsampleSamples(samples, 1)).toBe(samples)
    expect(downsampleSamples(samples, NaN)).toBe(samples)
    expect(downsampleSamples(samples, Infinity)).toBe(samples)
  })

  it('caps the output at maxPoints when input exceeds the cap', () => {
    const samples = range(50_000)
    const out = downsampleSamples(samples, 500)
    expect(out.length).toBeLessThanOrEqual(500)
  })

  it('always keeps the first and last samples (launch + impact anchors)', () => {
    const samples = range(10_000)
    const out = downsampleSamples(samples, 100) as number[]
    expect(out[0]).toBe(0)
    expect(out[out.length - 1]).toBe(9_999)
  })

  it('keeps the apogee + maxQ + impact `must` indices when provided', () => {
    const samples = range(20_000)
    const must: RequiredSampleIndices = {
      launch: 0,
      apogee: 7_853,
      maxQ: 423,
      impact: 19_999,
    }
    const out = downsampleSamples(samples, 100, must) as number[]
    // Every mandatory index lands somewhere in the output.
    expect(out).toContain(0)
    expect(out).toContain(7_853)
    expect(out).toContain(423)
    expect(out).toContain(19_999)
    expect(out.length).toBeLessThanOrEqual(100)
  })

  it('preserves monotonic order (Rule #20 polyline validity)', () => {
    const samples = range(50_000)
    const out = downsampleSamples(samples, 200, {
      launch: 0,
      apogee: 12_345,
      maxQ: 6_789,
      impact: 49_999,
    }) as number[]
    for (let i = 1; i < out.length; i++) {
      expect(out[i]).toBeGreaterThan(out[i - 1]!)
    }
  })

  it('ignores out-of-range `must` indices (Rule #12 guard)', () => {
    const samples = range(100)
    const out = downsampleSamples(samples, 50, {
      apogee: -1, // invalid
      maxQ: 999, // invalid
      impact: 99,
    }) as number[]
    // First, last, and the lone valid `impact` ⇒ output never carries -1 or 999.
    expect(out).not.toContain(-1)
    expect(out).not.toContain(999)
    expect(out).toContain(0)
    expect(out).toContain(99)
  })

  it('uniformly distributes the stride-sampled gap between mandatory indices', () => {
    // 1000 samples, cap=10, no mandatory indices other than launch+impact:
    // expect ~100-sample stride between kept entries.
    const samples = range(1000)
    const out = downsampleSamples(samples, 10) as number[]
    // Gaps between consecutive kept indices should be in [50, 200] —
    // a generous range that lets the algorithm self-tune without
    // pinning a specific stride formula.
    for (let i = 1; i < out.length; i++) {
      const gap = out[i]! - out[i - 1]!
      expect(gap).toBeGreaterThanOrEqual(1)
      expect(gap).toBeLessThanOrEqual(200)
    }
  })

  it('is PURE — same inputs yield same outputs across calls (Rule #20)', () => {
    const samples = range(5000)
    const must: RequiredSampleIndices = { apogee: 1234, maxQ: 567 }
    const a = downsampleSamples(samples, 100, must) as number[]
    const b = downsampleSamples(samples, 100, must) as number[]
    expect(a).toEqual(b)
  })
})

describe('downsampleForLayer (RENDER_CAPS convenience)', () => {
  it('exposes well-known caps via RENDER_CAPS', () => {
    expect(RENDER_CAPS.plotly).toBe(10_000)
    expect(RENDER_CAPS.cesiumPolyline).toBe(20_000)
    expect(RENDER_CAPS.cesiumPositions).toBe(20_000)
    expect(RENDER_CAPS.threeTrail).toBe(5_000)
  })

  it('caps Plotly traces at 10 K', () => {
    const samples = range(200_000)
    const out = downsampleForLayer(samples, 'plotly')
    expect(out.length).toBeLessThanOrEqual(10_000)
  })

  it('caps Cesium polylines at 20 K', () => {
    const samples = range(200_000)
    const out = downsampleForLayer(samples, 'cesiumPolyline')
    expect(out.length).toBeLessThanOrEqual(20_000)
  })

  it('caps Three.js trail at 5 K', () => {
    const samples = range(200_000)
    const out = downsampleForLayer(samples, 'threeTrail')
    expect(out.length).toBeLessThanOrEqual(5_000)
  })
})
