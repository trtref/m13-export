// SPDX-License-Identifier: Apache-2.0
// Vitest unit tests for UncertaintyCloud (Phase D F43).
//
// Three.js BufferGeometry + Line constructors don't need a WebGL
// context — they only validate sizes — so we exercise the full public
// API in plain Node. The focus is on:
//   * structural invariants (pathCount, mean cached vs null)
//   * GPU cleanup discipline (no orphan geometries / materials after
//     repeated setPaths / clear / dispose cycles)
//   * Rule #12 NaN/Inf survival + Rule #13 console.warn surfacing
//   * Capacity truncation (Rule #15 — surface the band-aid via warn,
//     don't silently swallow).
//
// @req SR-UX-075

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import * as THREE from 'three'

import {
  UncertaintyCloud,
  type TrajectoryPath,
} from '../UncertaintyCloud'

function path(values: number[]): TrajectoryPath {
  return { points_m: new Float32Array(values) }
}

const PATH_A_ZEROS = path([0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0])
const PATH_B_ONES = path([1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1])

describe('UncertaintyCloud — construction', () => {
  it('builds an empty named group with zero paths and no mean', () => {
    const cloud = new UncertaintyCloud()
    expect(cloud.group).toBeInstanceOf(THREE.Group)
    expect(cloud.group.name).toBe('UncertaintyCloud')
    expect(cloud.pathCount).toBe(0)
    expect(cloud.getMeanTrajectory()).toBeNull()
    // Group should hold pathsGroup + meanLine even when empty.
    expect(cloud.group.children).toHaveLength(2)
    cloud.dispose()
  })

  it('honours custom config without mutating shared defaults', () => {
    const c1 = new UncertaintyCloud({ maxPaths: 10, pathOpacity: 0.5 })
    const c2 = new UncertaintyCloud({ maxPaths: 50, pathOpacity: 0.9 })
    c1.setPaths([PATH_A_ZEROS, PATH_B_ONES])
    expect(c1.pathCount).toBe(2)
    const line = c1.group.children[0].children[0] as THREE.Line
    const mat = line.material as THREE.LineBasicMaterial
    expect(mat.opacity).toBeCloseTo(0.5)
    c1.dispose()
    c2.dispose()
  })
})

describe('UncertaintyCloud — setPaths basics', () => {
  let cloud: UncertaintyCloud
  beforeEach(() => {
    cloud = new UncertaintyCloud()
  })
  afterEach(() => {
    cloud.dispose()
  })

  it('appends N paths and tracks pathCount = N', () => {
    cloud.setPaths([PATH_A_ZEROS, PATH_B_ONES, PATH_A_ZEROS])
    expect(cloud.pathCount).toBe(3)
  })

  it('computed mean of [0...] and [1...] = [0.5, 0.5, 0.5, ...]', () => {
    cloud.setPaths([PATH_A_ZEROS, PATH_B_ONES])
    const mean = cloud.getMeanTrajectory()
    expect(mean).not.toBeNull()
    expect(mean!.length).toBe(12)
    for (let i = 0; i < mean!.length; ++i) {
      expect(mean![i]).toBeCloseTo(0.5)
    }
  })

  it('explicit meanPoints_m overrides computed mean', () => {
    const customMean = new Float32Array([2, 2, 2, 3, 3, 3])
    cloud.setPaths([PATH_A_ZEROS, PATH_B_ONES], customMean)
    const mean = cloud.getMeanTrajectory()
    expect(mean).not.toBeNull()
    expect(Array.from(mean!)).toEqual([2, 2, 2, 3, 3, 3])
  })

  it('getMeanTrajectory returns a defensive copy (not a live buffer)', () => {
    cloud.setPaths([PATH_A_ZEROS, PATH_B_ONES])
    const m1 = cloud.getMeanTrajectory()!
    m1[0] = 999
    const m2 = cloud.getMeanTrajectory()!
    expect(m2[0]).toBeCloseTo(0.5)
  })

  it('truncates paths to the shortest length when computing mean', () => {
    const long = path([0, 0, 0, 0, 0, 0, 0, 0, 0])
    const short = path([2, 2, 2, 2, 2, 2])
    cloud.setPaths([long, short])
    const mean = cloud.getMeanTrajectory()
    expect(mean).not.toBeNull()
    // Mean truncated to shortest (2 points = 6 floats), all = (0+2)/2 = 1.
    expect(mean!.length).toBe(6)
    for (const v of mean!) expect(v).toBeCloseTo(1.0)
  })
})

describe('UncertaintyCloud — clear / reset / leak guard', () => {
  it('clear() drops every path and nulls the mean', () => {
    const cloud = new UncertaintyCloud()
    cloud.setPaths([PATH_A_ZEROS, PATH_B_ONES])
    expect(cloud.pathCount).toBe(2)
    expect(cloud.getMeanTrajectory()).not.toBeNull()
    cloud.clear()
    expect(cloud.pathCount).toBe(0)
    expect(cloud.getMeanTrajectory()).toBeNull()
    cloud.dispose()
  })

  it('setPaths twice does not leak children (pathCount = latest only)', () => {
    const cloud = new UncertaintyCloud()
    cloud.setPaths([PATH_A_ZEROS, PATH_B_ONES, PATH_A_ZEROS])
    expect(cloud.pathCount).toBe(3)
    cloud.setPaths([PATH_B_ONES])
    expect(cloud.pathCount).toBe(1)
    cloud.dispose()
  })

  it('setPaths twice calls dispose on previous geometries', () => {
    const cloud = new UncertaintyCloud()
    cloud.setPaths([PATH_A_ZEROS, PATH_B_ONES])
    const firstLine = cloud.group.children[0].children[0] as THREE.Line
    const disposeSpy = vi.spyOn(firstLine.geometry, 'dispose')
    cloud.setPaths([PATH_B_ONES])
    expect(disposeSpy).toHaveBeenCalled()
    cloud.dispose()
  })

  it('empty input clears existing paths', () => {
    const cloud = new UncertaintyCloud()
    cloud.setPaths([PATH_A_ZEROS, PATH_B_ONES])
    expect(cloud.pathCount).toBe(2)
    cloud.setPaths([])
    expect(cloud.pathCount).toBe(0)
    expect(cloud.getMeanTrajectory()).toBeNull()
    cloud.dispose()
  })
})

describe('UncertaintyCloud — Rule #12 / Rule #13 NaN survival', () => {
  let warnSpy: ReturnType<typeof vi.spyOn>
  beforeEach(() => {
    warnSpy = vi.spyOn(console, 'warn').mockImplementation(() => {})
  })
  afterEach(() => {
    warnSpy.mockRestore()
  })

  it('skips a path with NaN coordinates and warns', () => {
    const cloud = new UncertaintyCloud()
    const naughty = path([0, 0, 0, NaN, 1, 2, 0, 0, 0])
    cloud.setPaths([PATH_A_ZEROS, naughty, PATH_B_ONES])
    expect(cloud.pathCount).toBe(2)
    expect(warnSpy).toHaveBeenCalled()
    const msgs = warnSpy.mock.calls.map((c: unknown[]) => String(c[0]))
    expect(msgs.some((m: string) => /NaN\/Inf/.test(m))).toBe(true)
    cloud.dispose()
  })

  it('skips a path with Infinity coordinates and warns', () => {
    const cloud = new UncertaintyCloud()
    const naughty = path([0, 0, 0, Infinity, 0, 0])
    cloud.setPaths([naughty, PATH_A_ZEROS])
    expect(cloud.pathCount).toBe(1)
    expect(warnSpy).toHaveBeenCalled()
    cloud.dispose()
  })

  it('survives mean computation when every path is NaN-poisoned', () => {
    const cloud = new UncertaintyCloud()
    const allBad = path([NaN, NaN, NaN, 0, 0, 0])
    cloud.setPaths([allBad, allBad])
    expect(cloud.pathCount).toBe(0)
    expect(cloud.getMeanTrajectory()).toBeNull()
    cloud.dispose()
  })
})

describe('UncertaintyCloud — capacity truncation', () => {
  it('truncates inputs exceeding maxPaths and warns', () => {
    const warnSpy = vi.spyOn(console, 'warn').mockImplementation(() => {})
    const cloud = new UncertaintyCloud({ maxPaths: 3 })
    const inputs = Array.from({ length: 7 }, () => PATH_A_ZEROS)
    cloud.setPaths(inputs)
    expect(cloud.pathCount).toBe(3)
    expect(warnSpy).toHaveBeenCalled()
    const msgs = warnSpy.mock.calls.map((c) => String(c[0]))
    expect(msgs.some((m) => /maxPaths/.test(m))).toBe(true)
    warnSpy.mockRestore()
    cloud.dispose()
  })

  it('truncates per-path point count to maxPointsPerPath', () => {
    const cloud = new UncertaintyCloud({ maxPointsPerPath: 2 })
    // 4 points × 3 floats = 12, should clamp to 2 × 3 = 6.
    const long = path([1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12])
    cloud.setPaths([long])
    const line = cloud.group.children[0].children[0] as THREE.Line
    const pos = line.geometry.getAttribute('position') as THREE.BufferAttribute
    expect(pos.count).toBe(2)
    cloud.dispose()
  })
})

describe('UncertaintyCloud — toggle & dispose', () => {
  it('setEnabled toggles group.visible', () => {
    const cloud = new UncertaintyCloud()
    cloud.setPaths([PATH_A_ZEROS])
    expect(cloud.group.visible).toBe(true)
    cloud.setEnabled(false)
    expect(cloud.group.visible).toBe(false)
    cloud.setEnabled(true)
    expect(cloud.group.visible).toBe(true)
    cloud.dispose()
  })

  it('dispose() empties children and is idempotent', () => {
    const cloud = new UncertaintyCloud()
    cloud.setPaths([PATH_A_ZEROS, PATH_B_ONES])
    cloud.dispose()
    expect(cloud.pathCount).toBe(0)
    // Calling dispose twice should not throw.
    expect(() => cloud.dispose()).not.toThrow()
  })
})
