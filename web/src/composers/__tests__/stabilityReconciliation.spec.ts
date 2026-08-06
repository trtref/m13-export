// SPDX-License-Identifier: Apache-2.0
//
// J-STAGE1-STABILITY-RECONCILIATION — tests for the shared stability
// reconciliation logic. Verifies that Page 1.9 and Page 3.4 always
// agree on the stability verdict by feeding the same inputs through
// `reconcileStability`.
//
// @req SR-DSN-STABILITY-RECONCILIATION-001
import { describe, expect, it } from 'vitest'

import {
  reconcileStability,
  classifyFromLiveMargin,
  frameMatchesCatalog,
  type StabilityReconciliationInput,
} from '@/composers/stabilityReconciliation'
import type { VehicleDraft } from '@/types/vehicle'
import { freshVehicleDraft } from '@/types/vehicle'

function _makeDraft(overrides?: Partial<VehicleDraft>): VehicleDraft {
  const d = freshVehicleDraft()
  if (overrides) Object.assign(d, overrides)
  return d
}

function _makeInput(
  overrides?: Partial<StabilityReconciliationInput>,
): StabilityReconciliationInput {
  return {
    draft: _makeDraft(),
    presetId: null,
    catalogClassification: null,
    liveStaticMarginCal: null,
    catalogLengthM: null,
    catalogDiameterM: null,
    ...overrides,
  }
}

describe('frameMatchesCatalog', () => {
  it('returns true when frame length + diameter match catalog', () => {
    const draft = _makeDraft({
      frame: { length_m: 3.0, diameter_m: 0.3, finenessRatio: 10, wallThicknessMm: 2 },
    })
    expect(frameMatchesCatalog(draft, 3.0, 0.3)).toBe(true)
  })

  it('returns false when length differs beyond tolerance', () => {
    const draft = _makeDraft({
      frame: { length_m: 3.5, diameter_m: 0.3, finenessRatio: 10, wallThicknessMm: 2 },
    })
    expect(frameMatchesCatalog(draft, 3.0, 0.3)).toBe(false)
  })

  it('returns false when diameter differs beyond tolerance', () => {
    const draft = _makeDraft({
      frame: { length_m: 3.0, diameter_m: 0.5, finenessRatio: 6, wallThicknessMm: 2 },
    })
    expect(frameMatchesCatalog(draft, 3.0, 0.3)).toBe(false)
  })

  it('returns false when catalog values are null', () => {
    const draft = _makeDraft()
    expect(frameMatchesCatalog(draft, null, null)).toBe(false)
  })
})

describe('classifyFromLiveMargin', () => {
  it('returns unstable for negative static margin', () => {
    expect(classifyFromLiveMargin(-0.5)).toBe('unstable')
  })

  it('returns marginal for 0 ≤ SM < 1', () => {
    expect(classifyFromLiveMargin(0.0)).toBe('marginal')
    expect(classifyFromLiveMargin(0.5)).toBe('marginal')
    expect(classifyFromLiveMargin(0.99)).toBe('marginal')
  })

  it('returns stable for SM ≥ 1', () => {
    expect(classifyFromLiveMargin(1.0)).toBe('stable')
    expect(classifyFromLiveMargin(2.5)).toBe('stable')
    expect(classifyFromLiveMargin(5.0)).toBe('stable')
  })

  it('returns null for non-finite values', () => {
    expect(classifyFromLiveMargin(null)).toBeNull()
    expect(classifyFromLiveMargin(NaN)).toBeNull()
    expect(classifyFromLiveMargin(Infinity)).toBeNull()
  })
})

describe('reconcileStability', () => {
  it('uses catalog classification when frame matches catalog', () => {
    const draft = _makeDraft({
      frame: { length_m: 3.0, diameter_m: 0.3, finenessRatio: 10, wallThicknessMm: 2 },
      cloneSource: 'iskander_lite',
    })
    const result = reconcileStability(_makeInput({
      draft,
      presetId: 'iskander_lite',
      catalogClassification: 'stable',
      liveStaticMarginCal: 0.5, // live says marginal — but catalog wins
      catalogLengthM: 3.0,
      catalogDiameterM: 0.3,
    }))
    expect(result.classification).toBe('stable')
    expect(result.source).toBe('catalog')
    expect(result.frameMatchesCatalog).toBe(true)
  })

  it('uses live WASM when frame was edited (length changed)', () => {
    const draft = _makeDraft({
      frame: { length_m: 5.0, diameter_m: 0.3, finenessRatio: 16.7, wallThicknessMm: 2 },
      cloneSource: 'iskander_lite',
    })
    const result = reconcileStability(_makeInput({
      draft,
      presetId: 'iskander_lite',
      catalogClassification: 'stable',
      liveStaticMarginCal: -0.5, // live says unstable — catalog is stale
      catalogLengthM: 3.0,
      catalogDiameterM: 0.3,
    }))
    expect(result.classification).toBe('unstable')
    expect(result.source).toBe('live-wasm')
    expect(result.frameMatchesCatalog).toBe(false)
  })

  it('uses live WASM when frame was edited (diameter changed)', () => {
    const draft = _makeDraft({
      frame: { length_m: 3.0, diameter_m: 0.6, finenessRatio: 5, wallThicknessMm: 2 },
      cloneSource: 'iskander_lite',
    })
    const result = reconcileStability(_makeInput({
      draft,
      presetId: 'iskander_lite',
      catalogClassification: 'stable',
      liveStaticMarginCal: 0.5,
      catalogLengthM: 3.0,
      catalogDiameterM: 0.3,
    }))
    expect(result.classification).toBe('marginal')
    expect(result.source).toBe('live-wasm')
  })

  it('uses live WASM for scratch drafts (no cloneSource)', () => {
    const draft = _makeDraft()
    const result = reconcileStability(_makeInput({
      draft,
      presetId: null,
      catalogClassification: null,
      liveStaticMarginCal: 2.0,
    }))
    expect(result.classification).toBe('stable')
    expect(result.source).toBe('live-wasm')
  })

  it('returns none when neither catalog nor live margin available', () => {
    const draft = _makeDraft()
    const result = reconcileStability(_makeInput({
      draft,
      presetId: null,
      catalogClassification: null,
      liveStaticMarginCal: null,
    }))
    expect(result.classification).toBeNull()
    expect(result.source).toBe('none')
  })

  it('falls back to live WASM when catalog classification is null but frame matches', () => {
    const draft = _makeDraft({
      frame: { length_m: 3.0, diameter_m: 0.3, finenessRatio: 10, wallThicknessMm: 2 },
      cloneSource: 'some_rocket',
    })
    const result = reconcileStability(_makeInput({
      draft,
      presetId: 'some_rocket',
      catalogClassification: null, // catalog hasn't loaded yet
      liveStaticMarginCal: 1.5,
      catalogLengthM: 3.0,
      catalogDiameterM: 0.3,
    }))
    expect(result.classification).toBe('stable')
    expect(result.source).toBe('live-wasm')
  })

  // Cross-page agreement: the key invariant is that Page 1.9 and
  // Page 3.4 feed the same inputs and get the same output.
  it('produces identical results for the same inputs (cross-page agreement)', () => {
    const draft = _makeDraft({
      frame: { length_m: 3.0, diameter_m: 0.3, finenessRatio: 10, wallThicknessMm: 2 },
      cloneSource: 'iskander_lite',
    })
    const input = _makeInput({
      draft,
      presetId: 'iskander_lite',
      catalogClassification: 'marginal',
      liveStaticMarginCal: 1.2,
      catalogLengthM: 3.0,
      catalogDiameterM: 0.3,
    })
    const r1 = reconcileStability(input)
    const r2 = reconcileStability(input)
    expect(r1).toEqual(r2)
    expect(r1.classification).toBe('marginal')
    expect(r1.source).toBe('catalog')
  })

  // F-FE-5 safety fallback (Rule #18 F14) — when the catalog published an
  // explicit classification but there is NO geometry to confirm the frame
  // matches AND NO live margin to derive from, defer to the catalog verdict
  // instead of returning null. Returning null disabled the
  // controller-compatibility filter, which showed PID for a catalog-unstable
  // airframe (the physics-blind picker). This pins the fail-safe direction.
  it('defers to the catalog verdict when geometry + live margin are both absent (Rule #18 fail-safe)', () => {
    const draft = _makeDraft({ cloneSource: 'fake-unstable-rocket' })
    const result = reconcileStability(_makeInput({
      draft,
      presetId: 'fake-unstable-rocket',
      catalogClassification: 'unstable',
      liveStaticMarginCal: null, // WASM not loaded yet
      catalogLengthM: null, // catalog entry carries no geometry
      catalogDiameterM: null,
    }))
    // Pre-fix this returned { classification: null, source: 'none' } → the
    // picker showed PID for an unstable airframe. Now it trusts the catalog.
    expect(result.classification).toBe('unstable')
    expect(result.source).toBe('catalog')
    expect(result.frameMatchesCatalog).toBe(false)
  })

  it('still returns none when there is NO catalog verdict and NO live margin', () => {
    // The genuinely-blind case is unchanged: a preset id alone (no published
    // classification, no live margin) yields null — the filter stays open
    // because there is no signal to narrow it (not a fail-safe regression:
    // there is simply nothing to defer to).
    const draft = _makeDraft({ cloneSource: 'some_rocket' })
    const result = reconcileStability(_makeInput({
      draft,
      presetId: 'some_rocket',
      catalogClassification: null,
      liveStaticMarginCal: null,
      catalogLengthM: null,
      catalogDiameterM: null,
    }))
    expect(result.classification).toBeNull()
    expect(result.source).toBe('none')
  })
})
