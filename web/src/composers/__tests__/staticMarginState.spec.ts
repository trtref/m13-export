// SPDX-License-Identifier: Apache-2.0
//
// F4 closure (Rule #13 / #31) — unit guard for the static-margin pending
// reason resolver. Locks the three-way distinction that replaced the single
// misleading "Awaiting frame + mass inputs" label on Page 1.9.
//
// @req SR-UX-WIZARD-REVIEW-001 Rule #13 + Rule #31
import { describe, expect, it } from 'vitest'

import {
  classifyStaticMarginBand,
  formatStaticMarginCal,
  resolveStaticMarginPending,
  worstCaseLoadingIsFull,
} from '../staticMarginState'

describe('classifyStaticMarginBand — physical sign and handling bands', () => {
  it.each([
    [Number.NaN, 'unknown'],
    [Number.POSITIVE_INFINITY, 'unknown'],
    [-0.01, 'unstable'],
    [0, 'marginal'],
    [0.999, 'marginal'],
    [1, 'ok'],
    [2.5, 'ok'],
    [2.5001, 'high'],
    [4, 'high'],
    [4.0001, 'over-stable'],
    [5.84, 'over-stable'],
  ] as const)('maps %s cal to %s', (margin, expected) => {
    expect(classifyStaticMarginBand(margin)).toBe(expected)
  })

  it('does not call a small positive restoring margin unstable', () => {
    expect(classifyStaticMarginBand(0.5)).toBe('marginal')
  })
})

describe('formatStaticMarginCal', () => {
  it('preserves the sign of near-neutral authoritative margins', () => {
    expect(formatStaticMarginCal(-0.004969)).toBe('-0.005')
    expect(formatStaticMarginCal(0.004969)).toBe('0.005')
  })

  it('keeps normal margins compact and never prints negative zero', () => {
    expect(formatStaticMarginCal(1.625231)).toBe('1.63')
    expect(formatStaticMarginCal(-0.0001)).toBe('0.000')
  })
})

describe('resolveStaticMarginPending (F4)', () => {
  it('returns null when a finite result exists (render the number)', () => {
    expect(
      resolveStaticMarginPending({
        hasResult: true,
        hasFrameGeometry: true,
        engineReady: true,
      }),
    ).toBeNull()
    // hasResult wins regardless of the other flags.
    expect(
      resolveStaticMarginPending({
        hasResult: true,
        hasFrameGeometry: false,
        engineReady: false,
      }),
    ).toBeNull()
  })

  it('reports no-frame only when geometry is genuinely absent', () => {
    expect(
      resolveStaticMarginPending({
        hasResult: false,
        hasFrameGeometry: false,
        engineReady: true,
      }),
    ).toBe('no-frame')
    expect(
      resolveStaticMarginPending({
        hasResult: false,
        hasFrameGeometry: false,
        engineReady: false,
      }),
    ).toBe('no-frame')
  })

  it('reports computing when the frame is present but the engine is still loading', () => {
    // The F4 screenshot case BEFORE the engine finishes: a fully-defined
    // frame must NOT show "Awaiting frame + mass inputs".
    expect(
      resolveStaticMarginPending({
        hasResult: false,
        hasFrameGeometry: true,
        engineReady: false,
      }),
    ).toBe('computing')
  })

  it('reports unavailable when the engine is ready but produced no result (fail-loud)', () => {
    // Frame present + engine loaded + still no number ⇒ a real degraded
    // state (degenerate geometry / engine error), surfaced not hidden.
    expect(
      resolveStaticMarginPending({
        hasResult: false,
        hasFrameGeometry: true,
        engineReady: true,
      }),
    ).toBe('unavailable')
  })
})

describe('worstCaseLoadingIsFull (F1 — Rule #31 + #23)', () => {
  it('flags the full tank as worst when its margin is smaller (forward-bias)', () => {
    // The Qabthah1 ATGM screenshot case: full 2.17 < dry 2.39 cal, so the
    // full tank is the binding (tighter) loading. The card must label it
    // "worst case", not the dry column.
    expect(worstCaseLoadingIsFull(2.17, 2.39)).toBe(true)
  })

  it('flags dry/burnout as worst when its margin is smaller (centre-tank)', () => {
    // The typical amateur-HPR case: CG migrates aft → burnout is tighter.
    expect(worstCaseLoadingIsFull(2.5, 1.8)).toBe(false)
  })

  it('breaks ties toward full, matching useCpCgMarkers (full <= dry)', () => {
    // Tie-break MUST equal `full.staticMargin_cal <= dry.staticMargin_cal`
    // in useCpCgMarkers so the card and the 3D overlay can never drift.
    expect(worstCaseLoadingIsFull(2.0, 2.0)).toBe(true)
  })

  it('returns null when either margin is absent so neither column is labelled', () => {
    expect(worstCaseLoadingIsFull(null, 2.0)).toBeNull()
    expect(worstCaseLoadingIsFull(2.0, null)).toBeNull()
    expect(worstCaseLoadingIsFull(undefined, undefined)).toBeNull()
  })

  it('returns null on non-finite inputs (NaN / Inf) — no false "worst case"', () => {
    expect(worstCaseLoadingIsFull(Number.NaN, 2.0)).toBeNull()
    expect(worstCaseLoadingIsFull(2.0, Number.POSITIVE_INFINITY)).toBeNull()
  })
})
