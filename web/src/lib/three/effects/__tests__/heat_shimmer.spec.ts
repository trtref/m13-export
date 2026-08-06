// SPDX-License-Identifier: Apache-2.0
// web/src/lib/three/effects/__tests__/heat_shimmer.spec.ts
//
// @req SR-UX-073 — Heat shimmer post-processing intensity SHALL be
//   proportional to dynamic pressure (Pa), invisible below 1 kPa and
//   maximum at Q_max. The shimmer SHALL apply only around the rocket
//   (handled at the composer level by the consumer; this module is the
//   ShaderPass + intensity mapping primitive).
//
// Tests cover:
//   - Constructor builds a ShaderPass with the 6 expected uniforms.
//   - Q = 0 / below qMinPa / NaN / negative → intensity = 0 (Rule #12 adversarial).
//   - Q at boundaries + midpoint → intensity ramps linearly.
//   - Q above qMaxPa → clamped to 1.0.
//   - update() advances uTime when time_s is finite, preserves on NaN.
//   - setEnabled(false) → pass.enabled = false.
//   - Constructor with qMaxPa ≤ qMinPa warns + clamps denominator (Rule #13 fail-loud).

import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { HeatShimmer } from '../HeatShimmer'

describe('HeatShimmer (R7.35 F38, SR-UX-073)', () => {
  // -- Constructor surface ----------------------------------------------
  it('constructs a ShaderPass with the 6 expected uniforms', () => {
    const shimmer = new HeatShimmer()
    expect(shimmer.pass).toBeDefined()
    const u = shimmer.pass.uniforms
    expect(u.tDiffuse).toBeDefined()
    expect(u.uIntensity).toBeDefined()
    expect(u.uTime).toBeDefined()
    expect(u.uAmplitudeUV).toBeDefined()
    expect(u.uFrequencyUV).toBeDefined()
    expect(u.uTimeFreqHz).toBeDefined()
  })

  it('starts with zero intensity (no shimmer before first update)', () => {
    const shimmer = new HeatShimmer()
    expect(shimmer.currentIntensity).toBe(0)
    expect(shimmer.pass.uniforms.uIntensity.value).toBe(0)
  })

  it('enables the pass by default', () => {
    const shimmer = new HeatShimmer()
    expect(shimmer.pass.enabled).toBe(true)
  })

  // -- Intensity mapping (default qMinPa = 1000, qMaxPa = 60000) -------
  it('intensity = 0 when Q = 0', () => {
    const shimmer = new HeatShimmer()
    shimmer.update(0, 1.0)
    expect(shimmer.currentIntensity).toBe(0)
  })

  it('intensity = 0 when Q below qMinPa', () => {
    const shimmer = new HeatShimmer()
    shimmer.update(500, 1.0)
    expect(shimmer.currentIntensity).toBe(0)
  })

  it('intensity ≈ 0 at the qMinPa boundary', () => {
    const shimmer = new HeatShimmer({ qMinPa: 1000, qMaxPa: 60000 })
    shimmer.update(1000, 1.0)
    expect(shimmer.currentIntensity).toBeLessThan(0.001)
  })

  it('intensity ≈ 0.5 at the midpoint between qMinPa and qMaxPa', () => {
    const shimmer = new HeatShimmer({ qMinPa: 1000, qMaxPa: 61000 })
    shimmer.update(31000, 1.0)
    expect(shimmer.currentIntensity).toBeGreaterThanOrEqual(0.499)
    expect(shimmer.currentIntensity).toBeLessThanOrEqual(0.501)
  })

  it('intensity = 1.0 at qMaxPa', () => {
    const shimmer = new HeatShimmer({ qMinPa: 1000, qMaxPa: 60000 })
    shimmer.update(60000, 1.0)
    expect(shimmer.currentIntensity).toBe(1.0)
  })

  it('intensity clamps to 1.0 above qMaxPa', () => {
    const shimmer = new HeatShimmer({ qMinPa: 1000, qMaxPa: 60000 })
    shimmer.update(200000, 1.0)
    expect(shimmer.currentIntensity).toBe(1.0)
  })

  // -- Rule #12 adversarial inputs --------------------------------------
  it('survives NaN dynamic pressure (intensity = 0, no crash)', () => {
    const shimmer = new HeatShimmer()
    expect(() => shimmer.update(NaN, 1.0)).not.toThrow()
    expect(shimmer.currentIntensity).toBe(0)
  })

  it('survives Infinity dynamic pressure (rejected as non-finite per Rule #12)', () => {
    // Rule #12: Infinity is treated as malformed input (non-finite),
    // not as "max thrust". The guard `Number.isFinite(Q)` rejects it,
    // intensity stays at 0. Preferable to silently mapping to 1.0 —
    // that would let an upstream NaN-poisoned Q snap the shimmer to
    // full strength without any operator visibility.
    const shimmer = new HeatShimmer()
    expect(() => shimmer.update(Infinity, 1.0)).not.toThrow()
    expect(shimmer.currentIntensity).toBe(0)
  })

  it('survives negative dynamic pressure (intensity = 0)', () => {
    const shimmer = new HeatShimmer()
    shimmer.update(-1000, 1.0)
    expect(shimmer.currentIntensity).toBe(0)
  })

  // -- Time uniform behaviour -------------------------------------------
  it('updates uTime uniform from the time_s argument', () => {
    const shimmer = new HeatShimmer()
    shimmer.update(30000, 4.25)
    expect(shimmer.pass.uniforms.uTime.value).toBeCloseTo(4.25, 5)
  })

  it('preserves uTime when time_s is NaN (no NaN leak into shader)', () => {
    const shimmer = new HeatShimmer()
    shimmer.update(30000, 1.5)
    const prev = shimmer.pass.uniforms.uTime.value
    shimmer.update(30000, NaN)
    expect(shimmer.pass.uniforms.uTime.value).toBe(prev)
    expect(Number.isFinite(shimmer.pass.uniforms.uTime.value)).toBe(true)
  })

  // -- Master toggle ----------------------------------------------------
  it('setEnabled(false) disables the pass', () => {
    const shimmer = new HeatShimmer()
    shimmer.setEnabled(false)
    expect(shimmer.pass.enabled).toBe(false)
  })

  it('setEnabled(true) re-enables the pass', () => {
    const shimmer = new HeatShimmer()
    shimmer.setEnabled(false)
    shimmer.setEnabled(true)
    expect(shimmer.pass.enabled).toBe(true)
  })

  // -- Rule #13 fail-loud on misconfigured qMax ≤ qMin -----------------
  describe('invalid configuration (qMaxPa ≤ qMinPa)', () => {
    let warnSpy: ReturnType<typeof vi.spyOn>
    beforeEach(() => {
      warnSpy = vi.spyOn(console, 'warn').mockImplementation(() => {})
    })
    afterEach(() => {
      warnSpy.mockRestore()
    })

    it('emits a console.warn instead of silently NaN-poisoning the shader', () => {
      // Rule #13 — fail-loud, do not silently divide by zero.
      void new HeatShimmer({ qMinPa: 1000, qMaxPa: 1000 })
      expect(warnSpy).toHaveBeenCalledTimes(1)
      expect(warnSpy.mock.calls[0][0]).toContain('qMaxPa')
    })

    it('still produces valid intensity after invalid config (intensity saturates at 1.0 above qMinPa)', () => {
      const shimmer = new HeatShimmer({ qMinPa: 1000, qMaxPa: 1000 })
      shimmer.update(5000, 1.0)
      expect(Number.isFinite(shimmer.currentIntensity)).toBe(true)
      // The clamped denominator (1 Pa) means intensity saturates almost immediately
      // above qMinPa. Within [0, 1] is the post-condition; that the shader receives
      // a finite value is the actual safety property here.
      expect(shimmer.currentIntensity).toBeGreaterThanOrEqual(0)
      expect(shimmer.currentIntensity).toBeLessThanOrEqual(1)
    })

    it('warns once on construction; later updates do not warn', () => {
      const shimmer = new HeatShimmer({ qMinPa: 1000, qMaxPa: 1000 })
      expect(warnSpy).toHaveBeenCalledTimes(1)
      shimmer.update(5000, 1.0)
      shimmer.update(0, 2.0)
      expect(warnSpy).toHaveBeenCalledTimes(1)
    })
  })

  // -- Custom amplitudes ------------------------------------------------
  it('honours maxAmplitudeUV override in the uniforms', () => {
    const shimmer = new HeatShimmer({ maxAmplitudeUV: 0.012 })
    expect(shimmer.pass.uniforms.uAmplitudeUV.value).toBeCloseTo(0.012, 5)
  })

  it('honours frequencyUV override in the uniforms', () => {
    const shimmer = new HeatShimmer({ frequencyUV: 50 })
    expect(shimmer.pass.uniforms.uFrequencyUV.value).toBe(50)
  })

  it('honours timeFrequencyHz override in the uniforms', () => {
    const shimmer = new HeatShimmer({ timeFrequencyHz: 4.5 })
    expect(shimmer.pass.uniforms.uTimeFreqHz.value).toBe(4.5)
  })
})
