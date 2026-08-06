/**
 * Sprint 4 §6.2 — qEnvelope composer tests.
 *
 * Physics lives in C++ (verified by `test_design_q_envelope` +
 * `test_q_envelope.py`); this spec only locks the UI-side presentation
 * helpers + pre-WASM sync branch.
 *
 * @req SR-DSN-Q-ENVELOPE-001
 */
import { describe, expect, it } from 'vitest'

import {
  STRUCTURAL_CLASSES,
  defaultQEnvelopeResult,
  evaluateQEnvelopeSync,
  qClassDescription,
  qClassLabel,
  qVerdictLabel,
  qVerdictTone,
} from '@/composers/qEnvelope'
import { QEnvelopeVerdict, StructuralClass } from '@/lib/wasm/types'

// ─── Defaults ──────────────────────────────────────────────────────────────

describe('defaultQEnvelopeResult', () => {
  it('emits NotEvaluated + Sounding class by default', () => {
    const r = defaultQEnvelopeResult()
    expect(r.verdict).toBe(QEnvelopeVerdict.NotEvaluated)
    expect(r.applied_class).toBe(StructuralClass.Sounding)
    expect(r.max_q_pa).toBe(0)
    expect(r.margin_ratio).toBe(0)
    expect(r.q_threshold_pa).toBe(0)
  })
})

// ─── Presentation helpers ──────────────────────────────────────────────────

describe('qVerdictTone', () => {
  it('maps each verdict to the wizard palette', () => {
    expect(qVerdictTone(QEnvelopeVerdict.Safe)).toBe('success')
    expect(qVerdictTone(QEnvelopeVerdict.Marginal)).toBe('warning')
    expect(qVerdictTone(QEnvelopeVerdict.Danger)).toBe('danger')
    expect(qVerdictTone(QEnvelopeVerdict.NotEvaluated)).toBe('muted')
  })

  it('fails loudly for an unknown runtime representation', () => {
    expect(() => qVerdictTone({ value: 0 } as never)).toThrow(
      /Invalid QEnvelopeVerdict/,
    )
  })
})

describe('qVerdictLabel', () => {
  it('matches the C++ verdict_label table', () => {
    expect(qVerdictLabel(QEnvelopeVerdict.Safe)).toBe('safe')
    expect(qVerdictLabel(QEnvelopeVerdict.Marginal)).toBe('marginal')
    expect(qVerdictLabel(QEnvelopeVerdict.Danger)).toBe('danger')
    expect(qVerdictLabel(QEnvelopeVerdict.NotEvaluated)).toBe('not_evaluated')
  })

  it('fails loudly for an unknown runtime representation', () => {
    expect(() => qVerdictLabel(99 as never)).toThrow(/Invalid QEnvelopeVerdict/)
  })
})

describe('qClassLabel', () => {
  it('matches the C++ class_label table', () => {
    expect(qClassLabel(StructuralClass.Hobby)).toBe('hobby')
    expect(qClassLabel(StructuralClass.Amateur)).toBe('amateur')
    expect(qClassLabel(StructuralClass.Sounding)).toBe('sounding')
    expect(qClassLabel(StructuralClass.Tactical)).toBe('tactical')
    expect(qClassLabel(StructuralClass.Exotic)).toBe('exotic')
  })

  it('fails loudly for an unknown runtime representation', () => {
    expect(() => qClassLabel({ value: 2 } as never)).toThrow(
      /Invalid StructuralClass/,
    )
  })
})

describe('qClassDescription', () => {
  it('returns a non-empty string for every class', () => {
    for (const c of STRUCTURAL_CLASSES) {
      const desc = qClassDescription(c)
      expect(desc.length).toBeGreaterThan(0)
    }
  })

  it('lists the five classes in ascending strength order', () => {
    expect(STRUCTURAL_CLASSES).toEqual([
      StructuralClass.Hobby,
      StructuralClass.Amateur,
      StructuralClass.Sounding,
      StructuralClass.Tactical,
      StructuralClass.Exotic,
    ])
  })
})

// ─── Synchronous dispatcher — pre-WASM branch ──────────────────────────────

describe('evaluateQEnvelopeSync (pre-WASM)', () => {
  it('returns null when the WASM module hasn\'t been loaded yet', () => {
    // Fresh module import → _core is null. The C++ side is not mocked
    // because a real WASM boot in vitest is expensive; the happy path
    // is covered by the Python parity suite + Playwright E2E.
    expect(evaluateQEnvelopeSync(250_000, StructuralClass.Sounding)).toBeNull()
    expect(evaluateQEnvelopeSync(0, StructuralClass.Hobby)).toBeNull()
    expect(evaluateQEnvelopeSync(-1, StructuralClass.Tactical)).toBeNull()
  })

  it('defaults sclass to Sounding when omitted', () => {
    // Pre-WASM → null, but the call must compile without the second arg.
    const r = evaluateQEnvelopeSync(100_000)
    expect(r).toBeNull()
  })
})
