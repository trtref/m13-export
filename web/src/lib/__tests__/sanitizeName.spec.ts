// SPDX-License-Identifier: Apache-2.0
//
// J-R7.31.16 — vitest spec for `@/lib/sanitizeName`.
//
// Extracted from `Page10Entry.spec.ts` (Bug #1 closure tests) so the
// helper has a SoT spec independent of any consumer. The Rule #31
// follow-up audit added 4 more invisible categories beyond the
// original Bug #1 set; the new categories live below in their own
// describe blocks so future audits can trace what was added when.
//
// Contracts pinned (16 cases — was 8 inline in Page10Entry):
//
//   1.  whitespace controls (\n \r \t) — legacy
//   2.  ZWSP + BOM + soft hyphen — legacy
//   3.  bidi marks LRM + RLM — Bug #1
//   4.  bidi overrides LRE/RLE/PDF/LRO/RLO — Bug #1
//   5.  PLAIN ASCII + Latin + Arabic preserved verbatim (negative)
//   6.  ZWJ + ZWNJ preserved verbatim (negative — Arabic/emoji)
//   7.  idempotent (sanitize twice = sanitize once)
//   8.  hash-stability across copy vectors
//   9.  LINE SEPARATOR U+2028 — Rule #31 NEW (PDF / Word vector)
//  10.  PARAGRAPH SEPARATOR U+2029 — Rule #31 NEW (PDF / Word vector)
//  11.  WORD JOINER U+2060 — Rule #31 NEW (Notion / Slack vector)
//  12.  MONGOLIAN VOWEL SEPARATOR U+180E — Rule #31 NEW (rare)
//  13.  hash-stability for PDF copy-paste (round-trip)
//  14.  hash-stability for Notion copy-paste (round-trip)
//  15.  determinism — same input twice yields same output (Rule #20)
//  16.  REGEX literal locked — source-shape pin for the audit trail
//
// @req SR-DSN-VEHICLE-SCHEMA-PARITY-001 Rule #15 + Rule #20 + Rule #23
// @req SR-DSN-SCENARIO-PERSIST-006 Rule #29
import { describe, expect, it } from 'vitest'
import { readFileSync } from 'node:fs'
import { resolve, dirname } from 'node:path'
import { fileURLToPath } from 'node:url'

import {
  INVISIBLE_HASH_POISON_REGEX,
  sanitizeName,
} from '../sanitizeName'

const __filename = fileURLToPath(import.meta.url)
const __dirname = dirname(__filename)
const HELPER = resolve(__dirname, '..', 'sanitizeName.ts')

function readHelper(): string {
  return readFileSync(HELPER, 'utf-8')
}

// ───────────────────────────────────────────────────────────────────────
// Legacy coverage (Bug #1 closure, 2026-05-23) — preserved verbatim
// ───────────────────────────────────────────────────────────────────────

describe('sanitizeName — Bug #1 closure coverage (legacy categories)', () => {
  it('1. strips whitespace controls (\\n \\r \\t)', () => {
    expect(sanitizeName('Qabthah\nNext')).toBe('Qabthah Next')
    expect(sanitizeName('Qabthah\rNext')).toBe('Qabthah Next')
    expect(sanitizeName('Qabthah\tNext')).toBe('Qabthah Next')
  })

  it('2. strips legacy zero-width chars (ZWSP, BOM, soft hyphen)', () => {
    expect(sanitizeName('Qabthah\u200BNext')).toBe('Qabthah Next')
    expect(sanitizeName('Qabthah\uFEFFNext')).toBe('Qabthah Next')
    expect(sanitizeName('Qabthah\u00ADNext')).toBe('Qabthah Next')
  })

  it('3. strips bidi marks (LRM U+200E, RLM U+200F)', () => {
    // The bug surfaced when operators copy-pasted "Qabthah" from
    // Arabic-mixed messaging clients (WhatsApp, Telegram, Word).
    expect(sanitizeName('Qabthah\u200E')).toBe('Qabthah ')
    expect(sanitizeName('Qabthah\u200F')).toBe('Qabthah ')
    expect(sanitizeName('Qa\u200Ebthah')).toBe('Qa bthah')
    expect(sanitizeName('Qa\u200Fbthah')).toBe('Qa bthah')
  })

  it('4. strips explicit bidi overrides (LRE / RLE / PDF / LRO / RLO)', () => {
    expect(sanitizeName('A\u202AB')).toBe('A B') // LRE
    expect(sanitizeName('A\u202BB')).toBe('A B') // RLE
    expect(sanitizeName('A\u202CB')).toBe('A B') // PDF
    expect(sanitizeName('A\u202DB')).toBe('A B') // LRO
    expect(sanitizeName('A\u202EB')).toBe('A B') // RLO
  })
})

// ───────────────────────────────────────────────────────────────────────
// Negative coverage — chars the sanitizer MUST NOT touch
// ───────────────────────────────────────────────────────────────────────

describe('sanitizeName — preserves legitimate text (negative coverage)', () => {
  it('5. preserves plain ASCII + Latin-extended + Arabic letters verbatim', () => {
    expect(sanitizeName('Qabthah-2')).toBe('Qabthah-2')
    expect(sanitizeName('SM-3 Block IIA')).toBe('SM-3 Block IIA')
    expect(sanitizeName('قبضة')).toBe('قبضة')
    expect(sanitizeName('Qabthah قبضة')).toBe('Qabthah قبضة')
  })

  it('6. preserves ZWNJ U+200C + ZWJ U+200D (Arabic + emoji legitimacy)', () => {
    // ZWNJ + ZWJ are *legitimate* invisible chars — they control
    // Arabic ligatures + emoji sequences. The "too aggressive"
    // regression guard: if a future contributor widens the regex to
    // include all of \p{Cf}, these would get eaten and break
    // Arabic / emoji rendering.
    expect(sanitizeName('Qa\u200Cbthah')).toBe('Qa\u200Cbthah') // ZWNJ
    expect(sanitizeName('Qa\u200Dbthah')).toBe('Qa\u200Dbthah') // ZWJ
    // Emoji sequence: 👨‍👩‍👧 (man+ZWJ+woman+ZWJ+girl) must round-trip.
    const family = '\u{1F468}\u200D\u{1F469}\u200D\u{1F467}'
    expect(sanitizeName(family)).toBe(family)
  })
})

// ───────────────────────────────────────────────────────────────────────
// Contracts — idempotency, hash-stability, determinism
// ───────────────────────────────────────────────────────────────────────

describe('sanitizeName — Rule #15 idempotency + Rule #20 determinism', () => {
  it('7. idempotent — sanitizing twice yields the same result as once', () => {
    const dirty = 'Q\u200Eab\u202Ath\u200Bah\u2028\u2060'
    const once = sanitizeName(dirty)
    const twice = sanitizeName(once)
    expect(twice).toBe(once)
  })

  it('8. hash-stable — visually identical inputs produce identical output', () => {
    // The Rule #15 root-cause closure — the whole point. A name
    // pasted with hidden LRMs from WhatsApp must sanitize to the
    // SAME string a user typed by hand, so the Page 1.9 SHA-256
    // signed-draft hash collides instead of forking.
    const pasted = 'Qabthah\u200E'
    const typed = 'Qabthah '
    expect(sanitizeName(pasted)).toBe(sanitizeName(typed))
  })

  it('15. deterministic — same input twice yields the same output', () => {
    // Pure function contract (Rule #20). No RNG, no wall-clock, no
    // global state. The same input string sanitized at any point in
    // any run produces the same output.
    const input = 'X\u200E\u2028\u2060Y'
    const a = sanitizeName(input)
    const b = sanitizeName(input)
    expect(a).toBe(b)
  })
})

// ───────────────────────────────────────────────────────────────────────
// Rule #31 audit (2026-05-24) — NEW categories
// ───────────────────────────────────────────────────────────────────────

describe('sanitizeName — Rule #31 NEW: PDF / Word copy vectors', () => {
  it('9. strips LINE SEPARATOR U+2028 (PDF + macOS TextEdit)', () => {
    // PDF and macOS TextEdit emit U+2028 as a "soft" line break when
    // copying multi-line spec sheets. Operators see one line; the
    // binary carries a hidden \u2028 that pre-fix made it through to
    // the audit hash unchanged.
    expect(sanitizeName('Falcon-9\u2028Block-5')).toBe('Falcon-9 Block-5')
    expect(sanitizeName('A\u2028')).toBe('A ')
    expect(sanitizeName('\u2028A')).toBe(' A')
  })

  it('10. strips PARAGRAPH SEPARATOR U+2029 (PDF + Word)', () => {
    // U+2029 is U+2028's paragraph-scoped sibling — same vector,
    // same fix, different code point. Word docs emit it between
    // paragraphs; copying spans a paragraph break and the paste
    // smuggles \u2029 in.
    expect(sanitizeName('Falcon-9\u2029Block-5')).toBe('Falcon-9 Block-5')
    expect(sanitizeName('A\u2029')).toBe('A ')
    expect(sanitizeName('\u2029A')).toBe(' A')
  })
})

describe('sanitizeName — Rule #31 NEW: Notion / Slack copy vectors', () => {
  it('11. strips WORD JOINER U+2060 (Notion + Slack rich-text fields)', () => {
    // U+2060 (WJ) was originally added to Unicode to prevent line
    // breaks at a specific position — invisible by design. Notion,
    // Slack rich-text, and some templating systems emit it when a
    // word boundary would otherwise occur. Copying a "Falcon\u2060-9"
    // round-trip silently poisons the hash.
    expect(sanitizeName('Falcon\u2060-9')).toBe('Falcon -9')
    expect(sanitizeName('A\u2060')).toBe('A ')
    expect(sanitizeName('\u2060A')).toBe(' A')
  })
})

describe('sanitizeName — Rule #31 NEW: Unicode completeness', () => {
  it('12. strips MONGOLIAN VOWEL SEPARATOR U+180E (rare but invisible)', () => {
    // U+180E is invisible by spec. Rarely seen in operator paste
    // (almost no Mongolian text in the rocket domain), but the
    // hash-poisoning class is identical to the other invisible
    // marks — including it keeps the allow-list complete so the
    // failure mode "weird-Unicode input from an unexpected source"
    // does not re-arm Bug #1 with a different code point.
    expect(sanitizeName('A\u180EB')).toBe('A B')
    expect(sanitizeName('A\u180E')).toBe('A ')
    expect(sanitizeName('\u180EA')).toBe(' A')
  })
})

// ───────────────────────────────────────────────────────────────────────
// Hash-stability — the actual user-facing failure mode
// ───────────────────────────────────────────────────────────────────────

describe('sanitizeName — hash-stability across copy-paste vectors', () => {
  it('13. PDF copy-paste vector — pasted vs typed produce identical output', () => {
    // The "Layla finds her saved rocket missing from search" story
    // (Rule #31 audit narrative): operator pastes a name from a
    // procurement PDF, U+2028 sneaks in; later types the name fresh
    // to search → mismatch unless BOTH paths sanitize to the same
    // canonical form. Locks the equivalence at the helper boundary.
    const pasted = 'Falcon-9 Block-5\u2028'
    const typed = 'Falcon-9 Block-5 '
    expect(sanitizeName(pasted)).toBe(sanitizeName(typed))
  })

  it('14. Notion copy-paste vector — pasted vs typed produce identical output', () => {
    // Notion + Slack rich-text inject U+2060 around word boundaries.
    // Same hash-stability contract as PDF.
    const pasted = 'My\u2060Mission\u2060Plan'
    const typed = 'My Mission Plan'
    expect(sanitizeName(pasted)).toBe(sanitizeName(typed))
  })
})

// ───────────────────────────────────────────────────────────────────────
// Source-shape lock — pins the exported regex literal
// ───────────────────────────────────────────────────────────────────────

describe('sanitizeName — source-shape lock', () => {
  it('16. INVISIBLE_HASH_POISON_REGEX literal covers all 12 categories', () => {
    // Locks the exact literal we wrote so the audit trail is
    // grep-able. If a future contributor shrinks the regex (e.g.
    // drops one of the bidi overrides) the test trips immediately.
    // ORDER inside [...] does not matter to the regex; we lock the
    // canonical order chosen here so the diff stays readable.
    const src = readHelper()
    expect(src).toContain(
      '/[\\n\\r\\t\\u00AD\\u180E\\u200B\\u200E\\u200F\\u202A-\\u202E\\u2028\\u2029\\u2060\\uFEFF]/g',
    )
  })

  it('regex is exported as a const + sanitizeName is exported as a function', () => {
    // Consumer integration contract — both symbols MUST stay
    // exported so Page10 + SaveScenarioDialog + future callers can
    // import them.
    expect(INVISIBLE_HASH_POISON_REGEX).toBeInstanceOf(RegExp)
    expect(INVISIBLE_HASH_POISON_REGEX.global).toBe(true)
    expect(typeof sanitizeName).toBe('function')
  })

  it('comment block enumerates every category for grep auditability', () => {
    // Rule #15 fix-description discipline — every category is
    // mentioned by NAME in the docblock so a future reader can
    // grep `LRM`, `WORD JOINER`, `LINE SEPARATOR`, etc. and land
    // on the canonical list. The behavioral tests above pin the
    // semantics; this test pins the documentation.
    const src = readHelper()
    expect(src).toMatch(/LRM/i)
    expect(src).toMatch(/RLM/i)
    expect(src).toMatch(/bidi/i)
    expect(src).toMatch(/LINE SEPARATOR/i)
    expect(src).toMatch(/PARAGRAPH SEPARATOR/i)
    expect(src).toMatch(/WORD JOINER/i)
    expect(src).toMatch(/MONGOLIAN/i)
    expect(src).toMatch(/ZWSP/i)
    expect(src).toMatch(/BOM/i)
    expect(src).toMatch(/soft hyphen/i)
    // Negative-coverage section MUST mention ZWJ + ZWNJ so future
    // contributors know NOT to add them to the regex.
    expect(src).toMatch(/ZWNJ/i)
    expect(src).toMatch(/ZWJ/i)
  })
})
