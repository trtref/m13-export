// SPDX-License-Identifier: Apache-2.0
//
// J-R7.RULE57.D7 — Stage 4 render-limit regression guards.
//
// Source-text contracts that pin the D7 fixes. Originally covered
// Page42Charts (Plotly), Page43Map (Cesium), and Page44Cinema (Three.js).
//
// J-STAGE4-LIVE.PHASE-2 (2026-06-06) — Stage 4 collapsed to Cinema.
// Page42/43 retired (the live visualisations moved into the GNC Live
// Lab comparison panel which uses its own downsampler — Rule #91
// + Rule #57 still apply there but via different test paths). Cinema
// keeps the catch-up bound guard below + the `sim.ts` consolidation
// stays because the helper is still consumed by the Live Lab.
//
// J-PMV Phase 5I (2026-06-30) — the bounded catch-up/rewind loop moved
// from Page44Cinema.vue into the shared replay-frame driver
// `usePreviewCinematicReplayFrame.ts` (Rule #23).
//
// J-CINEMA.REPLAY-RENDER-BUDGET (2026-07-28) — Cesium now owns the live
// track/pose while Page44 retains the shared driver only for trail resets.
// The D7-D contract pins both the legacy driver's bounded algorithm and
// the live Cesium path's bounded down-sampling.
//
// @req SR-IMP-002 SR-DSN-DOWNSAMPLE-001 J-R7.RULE57.D7
import { readFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import { dirname, resolve } from 'node:path'

import { describe, expect, it } from 'vitest'

const __dirname = dirname(fileURLToPath(import.meta.url))
const PAGE44 = readFileSync(resolve(__dirname, '..', 'Page44Cinema.vue'), 'utf-8')
const REPLAY_FRAME_DRIVER = readFileSync(
  resolve(
    __dirname,
    '..', '..', '..',
    'components', 'preview', 'usePreviewCinematicReplayFrame.ts',
  ),
  'utf-8',
)
const PREVIEW_CINEMATIC_CESIUM = readFileSync(
  resolve(
    __dirname,
    '..', '..', '..',
    'components', 'preview', 'PreviewCinematicCesium.vue',
  ),
  'utf-8',
)

// Strip block comments (slash-star ... star-slash) and line comments
// so the regression grep only inspects LIVE code (mirrors the helper
// used by the Finding #9 + Finding #10 scrubber/download tests —
// Rule #23 reuse).
function stripComments(src: string): string {
  return src
    .replace(/\/\*[\s\S]*?\*\//g, '')
    .replace(/^[ \t]*\/\/.*$/gm, '')
}

describe('Replay-frame driver D7-D catch-up bound (J-R7.RULE57.D7-D + Rule #26)', () => {
  it('caps the catch-up loop at the trail capacity', () => {
    const live = stripComments(REPLAY_FRAME_DRIVER)
    // The forward catch-up must clamp to a window of at most `trail.capacity`.
    expect(live).toMatch(/maxTrailCatchUp\s*=\s*trail\.capacity/)
    expect(live).toMatch(/idx\s*\+\s*1\s*-\s*maxTrailCatchUp/)
  })

  it('bounds the rewind path with the same capacity window', () => {
    // Pre-fix rewind ran `for (let i = 0; i <= idx; ++i)` over the
    // FULL sample stream (potentially 200 000 iterations). Post-fix
    // it must clamp to the most recent `capacity` samples.
    const live = stripComments(REPLAY_FRAME_DRIVER)
    expect(live).toMatch(/trail\.clear\(\)[\s\S]{0,300}?const\s+startInclusive\s*=\s*Math\.max\(0,\s*idx\s*\+\s*1\s*-\s*maxTrailCatchUp\)/)
  })

  it('keeps Page44 free of per-frame catch-up and bounds the Cesium track', () => {
    const pageLive = stripComments(PAGE44)
    const cesiumLive = stripComments(PREVIEW_CINEMATIC_CESIUM)
    expect(pageLive).toMatch(/createPreviewCinematicReplayFrameDriver/)
    expect(pageLive).toMatch(/replayFrame\.resetTrail\(trail\)/)
    expect(pageLive).not.toMatch(/replayFrame\.applyFrame\(/)
    expect(cesiumLive).toMatch(
      /downsampleSamples\(props\.samples,\s*RENDER_CAPS\.cesiumPolyline/,
    )
  })
})

describe('sim.ts D7-A/B/C consolidation (J-R7.RULE57.D7)', () => {
  // Loaded once here so the contract pins the consolidation even if a
  // future refactor moves the local helper to a different sim path.
  const SIM = readFileSync(
    resolve(__dirname, '..', '..', '..', 'api', 'sim.ts'),
    'utf-8',
  )

  it('imports `nedToGeographic` from geo-projection (Rule #23 reusability)', () => {
    expect(SIM).toMatch(
      /import\s*\{\s*nedToGeographic\s*\}\s*from\s*['"]@\/lib\/geo-projection['"]/,
    )
  })

  it('the local `nedToLatLon` shim delegates to nedToGeographic instead of re-implementing the projection', () => {
    const live = stripComments(SIM)
    // Pre-fix the local helper had `R * Math.cos((origin.lat * Math.PI) / 180)` inline.
    // Post-fix it must defer to `nedToGeographic({ north_m, east_m, ... })`.
    expect(live).toMatch(/nedToGeographic\(origin,\s*\{[\s\S]*?north_m:[\s\S]*?east_m:/)
    // And the pre-fix divide-by-cos-lat expression no longer appears
    // as live arithmetic inside `nedToLatLon` (the inline computation
    // moved into `geo-projection.ts` where the auto-switch lives).
    const stripped = live
    const nedToLatLonBlock = stripped.match(/function\s+nedToLatLon[\s\S]+?\n\}/)
    if (nedToLatLonBlock) {
      expect(nedToLatLonBlock[0]).not.toMatch(/Math\.cos\([^)]+lat[\s\S]*?\)\s*\)/)
    }
  })
})
