// SPDX-License-Identifier: Apache-2.0
//
// J-R3.7.4-THROTTLE — Source-text contract on PropulsionComposerPane.vue
//
// We don't mount the pane (it pulls Cesium / the wizard store / live API
// hooks); a focussed source-text check is enough to lock the contract
// that the 3-mode throttle picker + per-mode editors stay wired to the
// translator's `LiquidThrottlePolicy` shape and the `data-testid`s that
// downstream Playwright suites grab onto.
//
// Failure here surfaces in CI within milliseconds, well before any
// Playwright run, so we keep the regression-cost low.
//
// @req SR-PROP-THROTTLE-001
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'

import { describe, expect, it } from 'vitest'

const SRC = readFileSync(
  resolve(__dirname, '../PropulsionComposerPane.vue'),
  'utf8',
)

describe('PropulsionComposerPane — J-R3.7.4-THROTTLE wire shape', () => {
  it('imports LiquidThrottlePolicy from the preview API', () => {
    expect(SRC).toMatch(/type LiquidThrottlePolicy/)
  })

  it('declares the 3 throttle modes with explicit hints', () => {
    expect(SRC).toMatch(/THROTTLE_MODE_OPTIONS/)
    expect(SRC).toMatch(/value:\s*['"]constant['"]/)
    expect(SRC).toMatch(/value:\s*['"]linear-ramp['"]/)
    expect(SRC).toMatch(/value:\s*['"]waypoints['"]/)
  })

  it('exposes the throttle policy editor under a stable testid', () => {
    expect(SRC).toMatch(/-throttle-policy/)
    expect(SRC).toMatch(/-throttle-mode/)
  })

  it('linear-ramp editor surfaces start / end / duration testids', () => {
    expect(SRC).toMatch(/-throttle-ramp-start/)
    expect(SRC).toMatch(/-throttle-ramp-end/)
    expect(SRC).toMatch(/-throttle-ramp-duration/)
  })

  it('waypoints editor surfaces per-row testids + interp picker', () => {
    expect(SRC).toMatch(/-throttle-wp-/)
    expect(SRC).toMatch(/-throttle-interp/)
    expect(SRC).toMatch(/-throttle-wp-add/)
  })

  it('disables the first waypoint t-input (it is anchored at 0)', () => {
    expect(SRC).toMatch(/:disabled="wpIdx === 0"/)
  })

  it('caps waypoints at 16 in the UI (server allows 256)', () => {
    expect(SRC).toMatch(/waypoints\.length >= 16/)
  })

  it('exposes setThrottleMode helper that swaps the entire policy object', () => {
    // Mutating discriminated unions in place is a reactivity foot-gun;
    // swapping the whole object is the contract this helper enforces.
    //
    // Post-J-R7.11.0 the helper takes `(idx, mode)` (was `(s, mode)`)
    // and writes through `patchStageKindBlob(idx, 'liquid', { throttle_policy: policy })`
    // so the entire policy object is replaced atomically.  The exact
    // pattern that survives the rewrite: building a fresh policy
    // object with `mode: 'constant'`.
    expect(SRC).toMatch(/function setThrottleMode/)
    expect(SRC).toMatch(/policy\s*=\s*\{\s*mode:\s*['"]constant['"]\s*\}/)
    // Quote-style agnostic: format-on-save can flip the source
    // file's single → double quotes globally (see memory
    // [[source-text-spec-quote-style-trap]]). The contract is the
    // `patchStageKindBlob(…, 'liquid' | "liquid", …)` shape, not the
    // quote choice.
    expect(SRC).toMatch(/patchStageKindBlob\([\s\S]*?["']liquid["'][\s\S]*?throttle_policy:\s*policy/)
  })

  it('seeds the linear-ramp default at start=0.5 (well above min_throttle)', () => {
    expect(SRC).toMatch(/start: 0\.5/)
  })

  it('seeds the waypoints default with 2 rows (server min)', () => {
    expect(SRC).toMatch(/waypoints: \[\s*\{ t: 0\.0/)
  })
})
