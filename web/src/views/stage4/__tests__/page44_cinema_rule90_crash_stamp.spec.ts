// SPDX-License-Identifier: Apache-2.0
// web/src/views/stage4/__tests__/page44_cinema_rule90_crash_stamp.spec.ts
//
// Rule #90 (Origin-Stamp Integrity) — Cinema integration source-text
// proof. F-EXPERT-D6 founding-instance regression.
//
// Founded J-EXPERT-D6.RULE90 (2026-06-05).
//
// The full scenario reproduction (operator runs /api/runs → opens
// Cinema Live → WASM crash → handleCrashSave → goes to Page 4.5 Review
// → validator rejects) is exercised end-to-end at the validator level
// in `web/src/lib/__tests__/workflowGateValidator.spec.ts` (the new
// "rejects Cinema crash save (WASM_LIVE) — F-EXPERT-D6" test).
//
// This file pins the Cinema source-text wiring so a future refactor
// CANNOT silently drop the `source: SOURCE_TAG.WASM_LIVE` stamp from
// `handleCrashSave`. The check is intentionally textual (regex over
// the Vue source) because:
//
//   1. Mounting Cinema's full pipeline (Three.js + Cesium + WASM) in
//      vitest is prohibitive; the unit tests would balloon to seconds
//      apiece and the parallel test pool would flake.
//   2. The literal `SOURCE_TAG.WASM_LIVE` import + the override-before-
//      values ordering inside the spread is the structural invariant
//      we want to lock — a regression-grade source grep is the right
//      tool for that.

import { readFileSync } from 'node:fs'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

import { describe, expect, it } from 'vitest'

const __filename = fileURLToPath(import.meta.url)
const __dirname = dirname(__filename)
const CINEMA_PATH = resolve(__dirname, '../Page44Cinema.vue')

function readCinema(): string {
  return readFileSync(CINEMA_PATH, 'utf-8')
}

/**
 * Return only the contents of the SFC `<script>` block. The template
 * block does not contain `handleCrashSave` (it lives in `<script
 * setup>`); restricting the scan to script narrows the false-positive
 * surface and makes the regex behaviour predictable.
 */
function scriptBlock(src: string): string {
  const m = src.match(/<script[^>]*>([\s\S]*?)<\/script>/)
  return m ? m[1] : src
}

describe('Page 4.4 Cinema — Rule #90 SOURCE_TAG.WASM_LIVE stamp wiring', () => {
  it('imports SOURCE_TAG from the canonical runSourceTag module', () => {
    const script = scriptBlock(readCinema())
    expect(script).toMatch(
      /import\s+{\s*SOURCE_TAG\s*}\s+from\s+['"]@\/lib\/runSourceTag['"]/,
    )
  })

  it('handleCrashSave stamps source: SOURCE_TAG.WASM_LIVE on the verdict', () => {
    const script = scriptBlock(readCinema())
    // Locate the handler body and assert the WASM_LIVE stamp lands inside it.
    const handlerStart = script.indexOf('function handleCrashSave')
    expect(handlerStart).toBeGreaterThanOrEqual(0)
    const handlerBody = script.slice(handlerStart, handlerStart + 1500)
    expect(handlerBody).toMatch(/source\s*:\s*SOURCE_TAG\.WASM_LIVE/)
  })

  it('stamps source BEFORE the value overrides (visual pairing)', () => {
    const script = scriptBlock(readCinema())
    const handlerStart = script.indexOf('function handleCrashSave')
    const handlerBody = script.slice(handlerStart, handlerStart + 1500)
    const stampIdx = handlerBody.search(/source\s*:\s*SOURCE_TAG\.WASM_LIVE/)
    const apogeeIdx = handlerBody.search(/apogee_m\s*:\s*Math\.round/)
    expect(stampIdx).toBeGreaterThanOrEqual(0)
    expect(apogeeIdx).toBeGreaterThanOrEqual(0)
    // Rule #90 invariant: the stamp goes FIRST in the object literal
    // so a future skim-reader instantly sees the source the values
    // are paired with. If a refactor moves the apogee_m line above
    // the stamp, this assertion fires.
    expect(stampIdx).toBeLessThan(apogeeIdx)
  })

  it('does NOT preserve the previous stamp via a bare `...v.kpis` without source override', () => {
    const script = scriptBlock(readCinema())
    const handlerStart = script.indexOf('function handleCrashSave')
    const handlerBody = script.slice(handlerStart, handlerStart + 1500)
    // The handler MUST spread `...v.kpis` (we want to keep the
    // unrelated KPI fields like `miss_distance_m`), and it MUST follow
    // that spread with an explicit `source:` override. Locking both
    // halves of that contract here prevents the F-EXPERT-D6 regression.
    const spreadIdx = handlerBody.search(/\.\.\.v\.kpis/)
    expect(spreadIdx).toBeGreaterThanOrEqual(0)
    const afterSpread = handlerBody.slice(spreadIdx)
    expect(afterSpread).toMatch(/source\s*:\s*SOURCE_TAG\.WASM_LIVE/)
  })

  it('cites Rule #90 + F-EXPERT-D6 in the code comment (audit trail)', () => {
    // The comment block makes this fix discoverable to a future
    // maintainer who runs `git blame` on the stamp line. Rule #11
    // (closure discipline) keeps the in-code citation lined up with
    // the AGENTS.md entry.
    const script = scriptBlock(readCinema())
    const handlerStart = script.indexOf('function handleCrashSave')
    const above = script.slice(Math.max(0, handlerStart - 1500), handlerStart)
    expect(above).toMatch(/Rule\s*#90/)
    expect(above).toMatch(/F-EXPERT-D6/)
  })
})
