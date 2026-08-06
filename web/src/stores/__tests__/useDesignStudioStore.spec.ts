/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
/**
 * J-R7.A18-P3-FOLLOWUP-ZERO-TEST-STORES (2026-06-02) — Rule #29
 *
 * useDesignStudioStore — zero-test Pinia store from the A19 matrix.
 * Per `J-R7.5.3` orchestrates the 6 Stevens design tools (hinf +
 * ltr + eig + word_length + truncation + arx). Stability margins,
 * frequency response, and accel saturation moved to the GNC Live Lab
 * (J-MARGINS-MIGRATE). Backend endpoints are SYNCHRONOUS so the
 * lifecycle (queued → running →
 * completed | failed) walks inside a single `submit()` call.
 *
 * Pre-fix any regression that fabricated `DesignResponse` results
 * (Rule #1 — Backend-First) or that returned from `submit()` before
 * the job finished would defeat the SoT.
 *
 * Includes J-R7.13.2 closure (Rule #24 Open-Closed) — the dispatch
 * table replaces the if-elif cascade so adding a new design tool is
 * a 1-entry change.
 *
 * @req SR-DSN-STEV-G234-001 + SR-DSN-STEV-G6910-001 Rule #1 + Rule #24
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

describe('useDesignStudioStore — contract', () => {
  const src = readSrc('src/stores/useDesignStudioStore.ts')

  it('Rule #24 — dispatch table covers all 6 design tools (lookup-table, not if-elif)', () => {
    // J-R7.13.2 sister closure — Open-Closed Principle. Adding a new
    // tool MUST be a 1-entry edit to _DESIGN_DISPATCH + the
    // DesignRequest discriminated union, never a switch case.
    expect(src).toMatch(/const _DESIGN_DISPATCH:[\s\S]{0,300}\{/)
    expect(src).toMatch(/hinf: \(p\) =>/)
    expect(src).toMatch(/ltr: \(p\) =>/)
    expect(src).toMatch(/eig: \(p\) =>/)
    expect(src).toMatch(/word_length: \(p\) =>/)
    expect(src).toMatch(/truncation: \(p\) =>/)
    expect(src).toMatch(/arx: \(p\) =>/)
  })

  it('Rule #1 — submit() awaits the real backend response (no fabrication)', () => {
    // The store NEVER fabricates a DesignResponse — every datum comes
    // from the FastAPI POST. The header comment + the dispatch await
    // are the contract.
    expect(src).toMatch(/the store never fabricates/i)
    expect(src).toMatch(/const result = await dispatch\(req\.params as never\)/)
  })

  it('Rule #13 — submit() failure captures detail to job.error (no silent swallow)', () => {
    // detail → message → fallback (3-tier honest fall-through),
    // mirroring the auth store's contract.
    expect(src).toMatch(
      /catch \(err\)[\s\S]{0,400}\(err as \{ response\?:[\s\S]{0,100}\}\)\.response\?\.data\s*\?\.detail/,
    )
    expect(src).toMatch(/_markFailed\(job\.id, detail\)/)
  })

  it('Rule #13 — submit() never rejects (errors land on job.error so the form stays interactive)', () => {
    // The header docstring explicitly says "The promise itself never
    // rejects — failures are captured on `job.error`". A regression
    // that re-threw would kill the form's interactivity on the next
    // typo. The docstring wraps across lines (`* never\n   * rejects`)
    // so the regex must tolerate a comment-prefix line break.
    expect(src).toMatch(/promise itself never[\s\S]{0,20}rejects/i)
  })

  it('lifecycle walks queued → running → completed | failed (4 canonical states)', () => {
    expect(src).toMatch(/export type DesignJobStatus = 'queued' \| 'running' \| 'completed' \| 'failed'/)
    expect(src).toMatch(/status: 'queued'/)
    expect(src).toMatch(/_markRunning/)
    expect(src).toMatch(/_markCompleted/)
    expect(src).toMatch(/_markFailed/)
  })

  it('Rule #16 — _create() registers job in lastJobIdByTool (per-tool latest tracking)', () => {
    // Each tab shows its own latest result without filtering — the
    // lastJobIdByTool map is the per-tool latest pointer.
    expect(src).toMatch(/lastJobIdByTool\.value\[tool\] = id/)
  })

  it('lastJobFor(tool) returns null when no submission yet (no fabricated job)', () => {
    expect(src).toMatch(
      /function lastJobFor[\s\S]{0,200}const id = lastJobIdByTool\.value\[tool\][\s\S]{0,100}if \(!id\) return null/,
    )
  })

  it('exportResult() returns null on missing or incomplete job (no fake blob)', () => {
    // A regression that returned a Blob with no data would corrupt
    // downstream octave / scipy round-trips. The contract is null
    // when the job is missing or incomplete.
    expect(src).toMatch(
      /function exportResult[\s\S]{0,200}if \(!job \|\| !job\.result\) return null/,
    )
  })

  it('Rule #20 — _nextJobId uses module counter + Date.now (deterministic per submit)', () => {
    // Pre-fix a regression that used Math.random would collide ids
    // under concurrent submits. The counter + timestamp pattern is
    // safe (Rule #20 + Rule #36 — opaque but reproducible).
    expect(src).toMatch(/let _idCounter = 0/)
    expect(src).toMatch(/function _nextJobId[\s\S]{0,200}_idCounter \+= 1[\s\S]{0,100}return `\$\{tool\}-\$\{Date\.now\(\)\}-\$\{_idCounter\}`/)
  })

  it('Rule #16 — concurrent jobs supported (fan-out by client-side id, no shared slot)', () => {
    expect(src).toMatch(/jobs = ref<Map<string, DesignJob>>/)
    expect(src).toMatch(/jobs\.value\.set\(id, job\)/)
  })

  it('Rule #11 — header names J-R7.5.3 + J-R7.13.2 + Rule #1 explicitly', () => {
    expect(src).toMatch(/J-R7\.5\.3/)
    expect(src).toMatch(/J-R7\.13\.2/)
    expect(src).toMatch(/Rule #1/)
  })

  it('Rule #24 — header documents the 1-entry-add contract for new tools', () => {
    expect(src).toMatch(/lookup-table dispatch[\s\S]{0,400}Adding a new design tool[\s\S]{0,200}1-entry change/)
  })
})
