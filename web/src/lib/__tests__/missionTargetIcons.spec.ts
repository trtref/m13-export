// @vitest-environment jsdom
// SPDX-License-Identifier: Apache-2.0
//
// J-MIS.TARGET-PREVIEW.1 — Tests for `lib/missionTargetIcons.ts`. The icon
// dispatcher is a small but critical seam: each moving sub-kind MUST map to
// a distinct icon canvas so the operator's pick on Page 2.5 is visually
// differentiated on the globe (founding request).
//
// We can't assert pixel content reliably in JSDOM (no real canvas raster),
// but we CAN assert:
//   * each kind/variant tuple returns a HTMLCanvasElement instance
//   * the dispatcher caches per (kind, variant) — same call returns same ref
//   * different variants (authored vs schematic) yield distinct canvas refs
//   * the moving-vehicle → icon-kind map is total (all 4 vehicles covered)
//
// @req Rule #20 Rule #23
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import {
  _resetMissionTargetIconCache,
  getMissionTargetIcon,
  movingIconKindFor,
  type IconKind,
} from '../missionTargetIcons'

// JSDOM ships a stubbed HTMLCanvasElement whose getContext('2d') returns null
// (no real raster backend — vitest's default jsdom mode doesn't pull in the
// `canvas` native dep). The dispatcher correctly returns null in that case
// (Rule #13 — never invent a context), so we install a minimal fake context
// for the rendering tests below to assert the dispatch + cache behaviour.
// We are NOT asserting pixel content (JSDOM can't raster anyway); we're
// asserting the dispatcher's bookkeeping reaches its CanvasRenderingContext2D
// method calls without throwing.
function _makeFakeCanvasContext(): CanvasRenderingContext2D {
  // Every method we call in the drawers is stubbed as a no-op; the
  // properties we set (fillStyle, strokeStyle, lineWidth) accept any value.
  const noop = vi.fn()
  return {
    beginPath: noop,
    moveTo: noop,
    lineTo: noop,
    closePath: noop,
    fill: noop,
    stroke: noop,
    arc: noop,
    rect: noop,
    setLineDash: noop,
    // Property setters — fillStyle etc. just accept assignments in real
    // browsers; we model that as a plain mutable property.
    fillStyle: '',
    strokeStyle: '',
    lineWidth: 0,
  } as unknown as CanvasRenderingContext2D
}

beforeEach(() => {
  _resetMissionTargetIconCache()
  // Patch the HTMLCanvasElement.getContext to hand back our fake. Restored
  // by vi.restoreAllMocks() in afterEach.
  vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockImplementation(
    function (this: HTMLCanvasElement, contextId: string) {
      if (contextId === '2d') return _makeFakeCanvasContext()
      return null
    } as never,
  )
})

afterEach(() => {
  vi.restoreAllMocks()
  _resetMissionTargetIconCache()
})

describe('getMissionTargetIcon', () => {
  it.each<IconKind>([
    'moving-aircraft',
    'moving-missile',
    'moving-ship',
    'moving-ground',
    'area-ring',
  ])('returns a canvas for kind "%s" (authored variant)', (kind) => {
    const c = getMissionTargetIcon(kind, 'authored')
    expect(c).not.toBeNull()
    expect(c!.width).toBe(32)
    expect(c!.height).toBe(32)
  })

  it('caches per (kind, variant) — same tuple returns same canvas reference (Rule #20)', () => {
    const a = getMissionTargetIcon('moving-aircraft', 'authored')
    const b = getMissionTargetIcon('moving-aircraft', 'authored')
    expect(a).toBe(b)
  })

  it('authored and schematic variants yield DISTINCT canvases (no cross-contamination)', () => {
    const auth = getMissionTargetIcon('moving-aircraft', 'authored')
    const schm = getMissionTargetIcon('moving-aircraft', 'schematic')
    expect(auth).not.toBe(schm)
    // Both should exist (just different cache entries).
    expect(auth).not.toBeNull()
    expect(schm).not.toBeNull()
  })

  it('different sub-kinds yield DISTINCT canvases (aircraft ≠ ship — the visual differentiation)', () => {
    const air = getMissionTargetIcon('moving-aircraft', 'authored')
    const ship = getMissionTargetIcon('moving-ship', 'authored')
    expect(air).not.toBe(ship)
  })

  it('_resetMissionTargetIconCache clears the cache (test/HMR isolation)', () => {
    const before = getMissionTargetIcon('moving-aircraft', 'authored')
    _resetMissionTargetIconCache()
    const after = getMissionTargetIcon('moving-aircraft', 'authored')
    // After a reset, the cache is empty so a new canvas instance is created.
    expect(after).not.toBe(before)
    expect(after).not.toBeNull()
  })
})

describe('movingIconKindFor', () => {
  it.each<
    [
      'aircraft' | 'missile' | 'ship' | 'ground',
      IconKind,
    ]
  >([
    ['aircraft', 'moving-aircraft'],
    ['missile', 'moving-missile'],
    ['ship', 'moving-ship'],
    ['ground', 'moving-ground'],
  ])('maps vehicle "%s" → icon kind "%s"', (vehicle, expectedKind) => {
    expect(movingIconKindFor(vehicle)).toBe(expectedKind)
  })

  it('the map is total (TypeScript exhaustiveness check at compile time)', () => {
    // This test exists so the next person who adds a vehicle to
    // MovingTargetSpec.vehicle gets a hard reminder to add an icon kind
    // for it. The compiler will refuse to compile the switch in
    // movingIconKindFor() with a missing case; this test is the
    // belt-and-suspenders runtime check.
    const all: Array<'aircraft' | 'missile' | 'ship' | 'ground'> = [
      'aircraft',
      'missile',
      'ship',
      'ground',
    ]
    for (const v of all) {
      expect(movingIconKindFor(v)).toBeDefined()
    }
  })
})
