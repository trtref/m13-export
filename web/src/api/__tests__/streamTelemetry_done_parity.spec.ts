/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
/**
 * J-R7.RULE53.1 — D4-A + D4-B TS-side interface tests.
 *
 * Founded **2026-06-04**. Pins the `TelemetryDoneInfo` extended shape
 * so the `streamTelemetry` consumer can read `info.data.*` (the full
 * RunResponse shape) alongside the legacy 3 top-level fields.
 *
 * The wire-level server test (`py_glue/tests/test_ws_done_parity.py`)
 * proves the SERVER ships the extended payload. THIS test proves the
 * TS interface accepts the extended payload without breaking pre-fix
 * 3-field consumers — the `TelemetryDoneInfo.data` field is OPTIONAL
 * so a fallback (legacy) payload still type-checks.
 *
 * Source-text contract: the interface MUST carry `data?: RunResponse`
 * + the 3 legacy fields. A regression that drops `data` from the
 * interface trips this test.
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

describe('streamTelemetry done payload — D4-A/B interface (Rule #53)', () => {
  const src = readSrc('src/api/sim.ts')

  it('TelemetryDoneInfo interface carries the legacy 3 fields', () => {
    // Pre-J-R7.RULE53 consumers read msg.final_time + msg.max_altitude
    // directly. The interface MUST keep these typed so the existing
    // call sites don't break.
    expect(src).toMatch(/export interface TelemetryDoneInfo/)
    expect(src).toMatch(/final_time: number/)
    expect(src).toMatch(/max_altitude: number/)
    expect(src).toMatch(/flight_phase\?: number/)
  })

  it('TelemetryDoneInfo carries the new `data?: RunResponse` field', () => {
    // The Rule #53 closure: full RunResponse shape under `data` so a
    // TS consumer can pipe through `mapRunResponse` 1:1. Optional so
    // a server fallback (legacy 3-field shape) still type-checks.
    expect(src).toMatch(/data\?: RunResponse/)
  })

  it('streamTelemetry handlers accept the extended `TelemetryDoneInfo`', () => {
    // The handler signature MUST reference `TelemetryDoneInfo` (not
    // the pre-fix anonymous `{ final_time: number; max_altitude: number }`).
    expect(src).toMatch(/onDone\?:\s*\(info:\s*TelemetryDoneInfo\)\s*=>\s*void/)
  })
})
