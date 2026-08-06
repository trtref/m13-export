// SPDX-License-Identifier: Apache-2.0
// web/src/lib/sanitizeName.ts
/**
 * Hash-poisoning prevention — strip invisible / control characters
 * from user-typed names before they are persisted, hashed, or compared.
 *
 * Background
 * ----------
 * Operator-facing text inputs that flow into SHA-256 audit hashes
 * (`VehicleDraft.name` on Page 1.0, `Scenario.name` on the Save dialog,
 * future stage names + mission names) MUST collapse invisible Unicode
 * to a single space. Two visually identical strings that differ by one
 * invisible code point (e.g. a stray bidi mark from a WhatsApp paste,
 * or a `LINE SEPARATOR` from a PDF copy) hash to different values —
 * breaking:
 *
 *   * the Page 1.9 SHA-256 signed-draft hash (different signatures for
 *     the same visible name → certification chain fork → DAL-A
 *     reviewer rejects the release)
 *   * library lookups (search for "Falcon-9 Block-5" misses the saved
 *     record because the saved name carries `U+2028` from a PDF paste)
 *   * cross-page consistency (Page 1.0 name + Page 1.9 sign-off both
 *     normalize, but Page 1.3 stage name does not → mismatched audit
 *     trails)
 *
 * History
 * -------
 *   * 2026-05-23 — Bug #1 closure (Rule #15 root-cause). Original
 *     sanitizer added covering whitespace controls + ZWSP + BOM + soft
 *     hyphen + LRM/RLM + LRE/RLE/PDF/LRO/RLO (the bidi family). Locked
 *     by behavioral tests in `Page10Entry.spec.ts`. Inline regex on
 *     `Page10Entry.vue::setName`.
 *
 *   * 2026-05-24 — Rule #31 audit (THIS module). The inline regex
 *     missed two more invisible categories that ship through other
 *     copy-paste vectors:
 *       - `U+2028` LINE SEPARATOR / `U+2029` PARAGRAPH SEPARATOR
 *         (PDF, Word, TextEdit on macOS — operators copying spec
 *         names from procurement PDFs)
 *       - `U+2060` WORD JOINER (Notion, Slack rich-text fields,
 *         some templating systems)
 *       - `U+180E` MONGOLIAN VOWEL SEPARATOR (rare Unicode-completeness
 *         case — invisible by spec)
 *     Same bug class, different vectors. The fix extracts the regex
 *     into THIS shared helper so:
 *       1. Adding a new invisible code point is one edit, not N
 *          (Rule #24 extensibility).
 *       2. The (previously unprotected) `SaveScenarioDialog` name
 *          input gets the same protection (Rule #15 converse-fix).
 *       3. Future text-input pages reuse the helper instead of
 *          re-deriving the regex (Rule #23 reusability).
 *
 * Negative coverage (intentional — DO NOT add to the regex)
 * ----------------------------------------------------------
 *   * `\u200C` ZWNJ — used legitimately in Arabic / Persian / Hindi
 *     for ligature control; folding it to a space would break
 *     `قبضة` rendering.
 *   * `\u200D` ZWJ — used in modern emoji sequences (e.g. family +
 *     skin-tone) and Arabic ligatures; folding it would corrupt
 *     emoji + RTL text.
 *   * `\u2061..\u2064` — invisible mathematical operators (rare but
 *     legitimate when present).
 *   * All `\p{Cf}` Format characters as a class — TOO BROAD. Eating
 *     the whole class would catch ZWJ + ZWNJ + math operators along
 *     with the actually-poisonous chars. Enumerated allow-list is
 *     the right call here.
 *
 * @req SR-DSN-VEHICLE-SCHEMA-PARITY-001 Rule #15 + Rule #23 + Rule #24
 */

/**
 * The poison set: every invisible / control code point this module
 * collapses to a single space. Exported so tests can lock the literal
 * content + so a future contributor sees the canonical list in one
 * place (rather than scattered grep across N consumers).
 *
 * Categories (12 entries, growing list — add new categories ALONG
 * WITH a regression test in `sanitizeName.spec.ts`):
 *
 *   Whitespace controls     \n \r \t
 *   Soft hyphen             \u00AD
 *   Mongolian vowel sep     \u180E
 *   Zero-width space        \u200B
 *   Bidi marks              \u200E (LRM) \u200F (RLM)
 *   Bidi overrides          \u202A..\u202E (LRE/RLE/PDF/LRO/RLO)
 *   Line / paragraph sep    \u2028 \u2029
 *   Word joiner             \u2060
 *   BOM                     \uFEFF
 *
 * IMPORTANT: when adding a code point, also add it to the comment
 * above + write a behavioural test in `sanitizeName.spec.ts` that
 * pins the new category by name and by hex.
 */
export const INVISIBLE_HASH_POISON_REGEX =
  /[\n\r\t\u00AD\u180E\u200B\u200E\u200F\u202A-\u202E\u2028\u2029\u2060\uFEFF]/g

/**
 * Replace every invisible / hash-poisoning code point in `value` with
 * a single space. Pure, deterministic (Rule #20), idempotent — running
 * twice yields the same string as running once. NEVER trims; the
 * caller decides when to trim (typing in mid-flow MUST preserve the
 * trailing space the operator just typed).
 *
 * Determinism contract (Rule #20):
 *   `sanitizeName(x) === sanitizeName(x)` for every input — no
 *   wall-clock, no RNG, no global state.
 *
 * Convergence contract (Rule #15 idempotency):
 *   `sanitizeName(sanitizeName(x)) === sanitizeName(x)` — calling the
 *   sanitizer twice in a row is a no-op. Critical because some call
 *   sites (Page 1.0 input handler) wire it on every keystroke; if it
 *   were not idempotent the operator's text would drift on each
 *   render.
 *
 * Hash-stability contract (the whole point):
 *   `sanitizeName('Qabthah\u200E') === sanitizeName('Qabthah ')`.
 *   Two visually identical strings whose only difference is an
 *   invisible code point produce the SAME sanitized output, so their
 *   SHA-256 hashes collide instead of forking the audit chain.
 *
 * @param value raw user input (typed, pasted, or programmatically set)
 * @returns the same string with every invisible / control code point
 *   from `INVISIBLE_HASH_POISON_REGEX` replaced by a single space
 */
export function sanitizeName(value: string): string {
  return value.replace(INVISIBLE_HASH_POISON_REGEX, ' ')
}
