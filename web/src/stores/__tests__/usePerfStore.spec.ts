/**
 * J-R7.A18-P3-FOLLOWUP-ZERO-TEST-STORES (2026-06-02) — Rule #29
 *
 * usePerfStore — zero-test Pinia store from the A19 matrix. DESIGN_VISION
 * §15.3 perf budget monitor: FPS / heap / WebGL contexts with 3-band
 * verdict (ok / warn / breach). Powers the header status pill so the
 * operator sees the worst-of-three in one colour.
 *
 * Pre-fix any regression that softened the budget thresholds (e.g.
 * raised heap from 200 MB to 500 MB silently) would let the cockpit
 * UI ship with a degraded performance profile.
 *
 * @req SR-PERF-BUDGET-001 Rule #36 (real measurement, not fabrication)
 */
import { readFileSync } from 'node:fs'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

import { describe, expect, it } from 'vitest'

const __filename = fileURLToPath(import.meta.url)
const __dirname = dirname(__filename)
const WEB_ROOT = resolve(__dirname, '..', '..', '..')

function readSrc(rel: string): string {
  return readFileSync(resolve(WEB_ROOT, rel), 'utf-8')
}

describe('usePerfStore — contract (DESIGN_VISION §15.3 budgets)', () => {
  const src = readSrc('src/stores/usePerfStore.ts')

  it('DESIGN_VISION §15.3 — FPS budgets: ok ≥ 55, warn ≥ 30, breach < 30', () => {
    // Canonical budgets from the design doc. A regression that raised
    // FPS_WARN to 20 would silently degrade what the badge calls "warn".
    expect(src).toMatch(/const FPS_OK = 55/)
    expect(src).toMatch(/const FPS_WARN = 30/)
  })

  it('DESIGN_VISION §15.3 — Heap budgets: ok ≤ 200 MB, warn ≤ 350 MB, breach > 350 MB', () => {
    expect(src).toMatch(/const HEAP_OK_BYTES = 200 \* 1024 \* 1024/)
    expect(src).toMatch(/const HEAP_WARN_BYTES = 350 \* 1024 \* 1024/)
  })

  it('DESIGN_VISION §15.3 — WebGL context budgets: ok ≤ 2, warn ≤ 4, breach > 4', () => {
    expect(src).toMatch(/const CTX_OK = 2/)
    expect(src).toMatch(/const CTX_WARN = 4/)
  })

  it('Rule #36 — fpsBand is "na" when fps not yet sampled (not "ok" by default)', () => {
    // A regression that defaulted to 'ok' would let the badge show a
    // healthy green before any measurement landed — Rule #36 violation
    // (fabricated state).
    expect(src).toMatch(/if \(fps\.value === null\) return 'na'/)
  })

  it('Rule #36 — heapBand is "na" when heap not yet sampled', () => {
    expect(src).toMatch(/if \(heapBytes\.value === null\) return 'na'/)
  })

  it('Rule #36 — overallBand is worst-of-three (not min-of-three or arbitrary)', () => {
    // The header pill summarises everything — operator expects the
    // WORST band. A regression that picked the best would hide breaches.
    // The order ['breach', 'warn', 'ok', 'na'] iterates from worst to best
    // and returns the FIRST hit across the 3 bands.
    expect(src).toMatch(
      /const order: Band\[\] = \['breach', 'warn', 'ok', 'na'\]/,
    )
  })

  it('Rule #20 — rAF loop bails when !enabled (no leaked frames after stop)', () => {
    // Pre-fix a stop() that didn't break the loop would leak frames
    // until tab close. The guard `if (!enabled.value) return` is the
    // contract.
    expect(src).toMatch(/function loop[\s\S]{0,200}if \(!enabled\.value\) return/)
  })

  it('Rule #20 — start() is idempotent (double-call does not double-loop)', () => {
    expect(src).toMatch(/function start[\s\S]{0,100}if \(enabled\.value\) return/)
  })

  it('Rule #20 — stop() cancels the rAF id + resets it to 0', () => {
    expect(src).toMatch(/function stop[\s\S]{0,200}cancelAnimationFrame\(rafId\)[\s\S]{0,80}rafId = 0/)
  })

  it('FPS_WINDOW_MS = 1_000 (1 s sampling cadence per design doc)', () => {
    expect(src).toMatch(/const FPS_WINDOW_MS = 1_000/)
  })

  it('Rule #36 — heap sampled only on FPS tick (avoids Chrome throttle on hot read)', () => {
    // The comment + code MUST tie heap reads to the FPS tick (1 Hz) so
    // we don't hit Chrome's performance.memory throttle. A regression
    // that read heap every frame would degrade the perf budget the
    // store is supposed to measure.
    expect(src).toMatch(
      /Heap snapshot only on the FPS sample tick to avoid hammering[\s\S]{0,400}mem\.usedJSHeapSize/,
    )
  })

  it('PERF_BUDGETS exported + frozen (read-only thresholds for UI / tests)', () => {
    expect(src).toMatch(/export const PERF_BUDGETS = Object\.freeze\(\{/)
    expect(src).toMatch(/fpsOk: FPS_OK/)
    expect(src).toMatch(/heapOkMB: HEAP_OK_BYTES \/ 1024 \/ 1024/)
    expect(src).toMatch(/ctxOk: CTX_OK/)
  })

  it('Rule #16 — countContexts() uses canvas data-webgl marker (no implicit getContext)', () => {
    // Calling getContext('webgl') would allocate a fresh context on
    // every canvas WITHOUT one — exactly the resource we're trying to
    // budget. The data-webgl marker pattern is the canonical safe scan.
    expect(src).toMatch(/el\.dataset\.webgl === '1'/)
    expect(src).toMatch(/Don't actually invoke getContext here/)
  })

  it('exports Band type with 4 canonical states', () => {
    expect(src).toMatch(/export type Band = 'ok' \| 'warn' \| 'breach' \| 'na'/)
  })
})
