// SPDX-License-Identifier: Apache-2.0
// web/src/lib/__tests__/runSourceTag.spec.ts
//
// Rule #90 — Origin-Stamp Integrity Discipline unit tests.
// Founded J-EXPERT-D6.RULE90 (2026-06-05).
//
// `runSourceTag.ts` is the Rule #23 single source of truth for the
// `verdict.kpis.source` integer. Pre-Rule-90 the stamp was scattered as
// magic numbers (`source: 1`, `source: 0`) across the store + Cinema,
// and the validator treated "missing" as "not mock" → signable. This
// suite locks every public surface of the module:
//
//   1. The SOURCE_TAG enum carries exactly the 4 documented values.
//   2. SIGNABLE_SOURCES is closed-set (REAL_BACKEND only).
//   3. readSourceTag parses { 0, 1, 2, 3 } → strong types, otherwise null.
//   4. sourceTagName returns the canonical UI strings (the operator
//      sees the SAME name on the badge, the toast, and the audit row).
//   5. isSignableSource wraps the allow-list check.

import { describe, expect, it } from 'vitest'
import {
  SIGNABLE_SOURCES,
  SOURCE_TAG,
  isSignableSource,
  readSourceTag,
  sourceTagName,
} from '@/lib/runSourceTag'

describe('Rule #90 — SOURCE_TAG enum', () => {
  it('carries exactly 4 entries including EXTERNAL_REPLAY', () => {
    expect(Object.keys(SOURCE_TAG).sort()).toEqual(
      ['MOCK_PREVIEW', 'REAL_BACKEND', 'WASM_LIVE', 'EXTERNAL_REPLAY'].sort(),
    )
  })

  it('maps to the documented integer values', () => {
    expect(SOURCE_TAG.MOCK_PREVIEW).toBe(0)
    expect(SOURCE_TAG.REAL_BACKEND).toBe(1)
    expect(SOURCE_TAG.WASM_LIVE).toBe(2)
    expect(SOURCE_TAG.EXTERNAL_REPLAY).toBe(3)
  })

  it('values are mutually distinct', () => {
    const vals = Object.values(SOURCE_TAG)
    expect(new Set(vals).size).toBe(vals.length)
  })
})

describe('Rule #90 — SIGNABLE_SOURCES allow-list', () => {
  it('contains exactly REAL_BACKEND (closed-set discipline)', () => {
    expect(SIGNABLE_SOURCES.size).toBe(1)
    expect(SIGNABLE_SOURCES.has(SOURCE_TAG.REAL_BACKEND)).toBe(true)
  })

  it('does NOT contain MOCK_PREVIEW (Rule #51 mock-cannot-sign)', () => {
    expect(SIGNABLE_SOURCES.has(SOURCE_TAG.MOCK_PREVIEW)).toBe(false)
  })

  it('does NOT contain WASM_LIVE (F-EXPERT-D6 catastrophic-class)', () => {
    expect(SIGNABLE_SOURCES.has(SOURCE_TAG.WASM_LIVE)).toBe(false)
  })

  it('does NOT contain EXTERNAL_REPLAY (import is not fresh backend evidence)', () => {
    expect(SIGNABLE_SOURCES.has(SOURCE_TAG.EXTERNAL_REPLAY)).toBe(false)
  })
})

describe('Rule #90 — readSourceTag parser', () => {
  it('returns null for null/undefined kpis (treat-as-untrusted)', () => {
    expect(readSourceTag(null)).toBeNull()
    expect(readSourceTag(undefined)).toBeNull()
  })

  it('returns null when source field is missing entirely', () => {
    expect(readSourceTag({})).toBeNull()
    expect(readSourceTag({ apogee_m: 5000 })).toBeNull()
  })

  it('returns null for non-numeric source values (parse-failure surfaced)', () => {
    expect(readSourceTag({ source: 'live' })).toBeNull()
    expect(readSourceTag({ source: null })).toBeNull()
    expect(readSourceTag({ source: true })).toBeNull()
    expect(readSourceTag({ source: [1] })).toBeNull()
    expect(readSourceTag({ source: { v: 1 } })).toBeNull()
  })

  it('returns null for non-integer numeric values', () => {
    expect(readSourceTag({ source: 1.5 })).toBeNull()
    expect(readSourceTag({ source: Number.NaN })).toBeNull()
    expect(readSourceTag({ source: Infinity })).toBeNull()
  })

  it('returns null for unknown integer values (closed-set)', () => {
    expect(readSourceTag({ source: -1 })).toBeNull()
    expect(readSourceTag({ source: 4 })).toBeNull()
    expect(readSourceTag({ source: 99 })).toBeNull()
  })

  it('returns the typed enum value for known sources', () => {
    expect(readSourceTag({ source: 0 })).toBe(SOURCE_TAG.MOCK_PREVIEW)
    expect(readSourceTag({ source: 1 })).toBe(SOURCE_TAG.REAL_BACKEND)
    expect(readSourceTag({ source: 2 })).toBe(SOURCE_TAG.WASM_LIVE)
    expect(readSourceTag({ source: 3 })).toBe(SOURCE_TAG.EXTERNAL_REPLAY)
  })
})

describe('Rule #90 — sourceTagName labeller', () => {
  it('names the 4 known sources distinctly', () => {
    const a = sourceTagName(SOURCE_TAG.MOCK_PREVIEW)
    const b = sourceTagName(SOURCE_TAG.REAL_BACKEND)
    const c = sourceTagName(SOURCE_TAG.WASM_LIVE)
    const d = sourceTagName(SOURCE_TAG.EXTERNAL_REPLAY)
    expect(a).not.toBe(b)
    expect(b).not.toBe(c)
    expect(a).not.toBe(c)
    expect(c).not.toBe(d)
  })

  it('mock preview name says "mock"', () => {
    expect(sourceTagName(SOURCE_TAG.MOCK_PREVIEW)).toMatch(/mock/i)
  })

  it('real backend name names /api/runs', () => {
    expect(sourceTagName(SOURCE_TAG.REAL_BACKEND)).toMatch(/api\/runs/)
  })

  it('WASM live name names "WASM" + "Cinema"', () => {
    const name = sourceTagName(SOURCE_TAG.WASM_LIVE)
    expect(name).toMatch(/WASM/)
    expect(name).toMatch(/Cinema/)
  })

  it('external replay name identifies an external recording', () => {
    expect(sourceTagName(SOURCE_TAG.EXTERNAL_REPLAY)).toMatch(/external recording/i)
  })

  it('null source gets a generic "unknown / missing" label', () => {
    expect(sourceTagName(null)).toMatch(/unknown/)
    expect(sourceTagName(null)).toMatch(/missing/)
  })
})

describe('Rule #90 — isSignableSource gate', () => {
  it('accepts ONLY REAL_BACKEND', () => {
    expect(isSignableSource(SOURCE_TAG.REAL_BACKEND)).toBe(true)
  })

  it('rejects MOCK_PREVIEW', () => {
    expect(isSignableSource(SOURCE_TAG.MOCK_PREVIEW)).toBe(false)
  })

  it('rejects WASM_LIVE (F-EXPERT-D6)', () => {
    expect(isSignableSource(SOURCE_TAG.WASM_LIVE)).toBe(false)
  })

  it('rejects EXTERNAL_REPLAY', () => {
    expect(isSignableSource(SOURCE_TAG.EXTERNAL_REPLAY)).toBe(false)
  })

  it('rejects null source (treat-as-untrusted)', () => {
    expect(isSignableSource(null)).toBe(false)
  })
})
