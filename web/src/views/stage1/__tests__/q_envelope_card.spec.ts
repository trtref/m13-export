/**
 * Sprint 4 §6.2 — Vitest regression guard for the Page19 max-Q
 * envelope card. Same source-grep pattern as the canard / actuator
 * specs — locks the contract that:
 *
 *   1. The card imports the qEnvelope composer (no in-place physics).
 *   2. It surfaces a verdict via stable testids (q-envelope-verdict-{
 *      safe|marginal|danger|not_evaluated}).
 *   3. The class picker is rendered with the canonical STRUCTURAL_CLASSES
 *      enum + class labels (hobby / amateur / sounding / tactical / exotic).
 *   4. The C++ entry point is cited in the hint footer (Rule #1 attribution).
 *
 * @req SR-DSN-Q-ENVELOPE-001
 */
import { describe, expect, it } from 'vitest'
import { readFileSync } from 'node:fs'
import { resolve, dirname } from 'node:path'
import { fileURLToPath } from 'node:url'

const __filename = fileURLToPath(import.meta.url)
const __dirname = dirname(__filename)
const PAGE19 = resolve(__dirname, '..', 'Page19Review.vue')
// J-I18N.PAGE-BODIES-2c — the Q-envelope footer prose (standards
// attributions) migrated to the i18n catalogue (`reviewBody.qFooterBody2`).
const MESSAGES = resolve(__dirname, '..', '..', '..', 'i18n', 'messages.ts')

function readPage(): string {
  return readFileSync(PAGE19, 'utf-8')
}

function readMessages(): string {
  return readFileSync(MESSAGES, 'utf-8')
}

describe('Sprint 4 §6.2 — Page19 max-Q envelope card', () => {
  it('imports the qEnvelope composer (Rule #1 enforcement)', () => {
    const src = readPage()
    expect(src).toMatch(/from\s*["']@\/composers\/qEnvelope["']/)
    expect(src).toContain('evaluateQEnvelopeSync')
    expect(src).toContain('warmUpQEnvelope')
    expect(src).toContain('QEnvelopeVerdict')
    expect(src).toContain('StructuralClass')
    expect(src).toContain('STRUCTURAL_CLASSES')
  })

  it('ships the section with the canonical testid', () => {
    const src = readPage()
    expect(src).toContain('data-testid="q-envelope-card"')
  })

  it('only renders when the engine returned a result', () => {
    const src = readPage()
    expect(src).toMatch(/<section[^>]*v-if="qEnvelope"/)
  })

  it('renders the dynamic verdict testid', () => {
    const src = readPage()
    expect(src).toContain('`q-envelope-verdict-${qVerdictLabel(qEnvelope.verdict)}`')
  })

  it('renders the class picker with all five classes', () => {
    const src = readPage()
    expect(src).toContain('data-testid="q-envelope-class-picker"')
    expect(src).toContain('v-for="c in STRUCTURAL_CLASSES"')
    // Each picker option must show the class label + description.
    expect(src).toContain('qClassLabel(c)')
    expect(src).toContain('qClassDescription(c)')
  })

  it('feeds max_q_pa from the ballistic estimator', () => {
    const src = readPage()
    // The verdict input MUST come from the same source the rest of
    // Page 19 uses for design feedback — anything else would create
    // a second source of truth.
    expect(src).toMatch(/feedback\.ballistic\.value\?\.max_q_pa/)
  })

  it('routes verdict styling through the Q_VERDICT_META map', () => {
    const src = readPage()
    expect(src).toContain('Q_VERDICT_META[qEnvelope.verdict]')
  })

  it('persists the structural class via the dedicated composable', () => {
    const src = readPage()
    // Page-internal F-3 closure (Rule #16): the class used to be a
    // page-local `ref<StructuralClass>(StructuralClass.Sounding)` that
    // reset on every navigation. It now lives in
    // `useStructuralClassPreference` (localStorage-backed) which owns the
    // `Sounding` default — so the page must DELEGATE to the composable, not
    // re-seed a local ref. (Assertion refreshed 2026-05-29 — the old grep
    // matched a removed implementation detail and had gone stale/red.)
    expect(src).toMatch(
      /from\s*["']@\/composables\/useStructuralClassPreference["']/,
    )
    expect(src).toContain('useStructuralClassPreference()')
    expect(src).toContain('@change="onStructuralClassChange"')
    expect(src).toContain('structuralClass.value = selected')
    expect(src).toContain('const qEnvelopeReady = _ref(false)')
    expect(src).toContain('qEnvelopeReady.value = true')
    expect(src).toContain('if (!qEnvelopeReady.value) return null')
    expect(src).toContain('const controlAuthorityReady = _ref(false)')
    expect(src).toContain('controlAuthorityReady.value = true')
    expect(src).toContain('if (!controlAuthorityReady.value) return null')
  })

  it('cites the canonical engine entry in the hint footer', () => {
    const src = readPage()
    // The engine entry stays a verbatim <code> literal in the template.
    expect(src).toContain('jihad::design::evaluate_q_envelope')
    // The MIL-HDBK-310 + NASA STD-5001A attributions moved into the
    // catalogue footer copy (`reviewBody.qFooterBody2`).
    const messages = readMessages()
    expect(messages).toContain('MIL-HDBK-310')
    expect(messages).toContain('NASA STD-5001A')
  })

  it('does NOT re-implement thresholds in TypeScript', () => {
    const src = readPage()
    // No locally-hard-coded threshold table — only the published kPa
    // list in the operator-visible footer.
    expect(src).not.toContain('Q_THRESHOLD_HOBBY_PA')
    expect(src).not.toContain('Q_MARGIN_WARNING_RATIO')
    // No locally-computed verdict either.
    expect(src).not.toMatch(/margin_ratio\s*=\s*\(/)
    expect(src).not.toMatch(/q_threshold_pa\s*=\s*\d/)
  })
})
