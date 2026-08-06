/**
 * qEnvelope.ts — thin WASM wrapper around `jihad::design::evaluate_q_envelope`
 * (Sprint 4 §6.2 closure). Backend-first per Rule #1: every threshold +
 * verdict lives in C++ at `core_cpp/src/design/q_envelope.cpp`. The vehicle
 * review and signature gate consume only the normalized result from this
 * wrapper.
 *
 * Usage:
 *   warmUpQEnvelope()
 *   const res = evaluateQEnvelopeSync(max_q_pa, StructuralClass.Sounding)
 *
 * @req SR-DSN-Q-ENVELOPE-001
 */
import { getJihadCore } from '@/lib/wasm/jihad-core'
import type {
  EmbindEnumValue,
  JihadCoreModule,
  QEnvelopeResult,
  QEnvelopeWireResult,
} from '@/lib/wasm/types'
import {
  QEnvelopeVerdict,
  StructuralClass,
  defaultQEnvelopeResult,
} from '@/lib/wasm/types'

// ─── Cached WASM handle ────────────────────────────────────────────────────

let _core: JihadCoreModule | null = null
let _coreReady: Promise<JihadCoreModule> | null = null

function ensureCore(): Promise<JihadCoreModule> {
  if (_core) return Promise.resolve(_core)
  if (_coreReady) return _coreReady
  _coreReady = getJihadCore().then((m) => {
    _core = m
    return m
  })
  return _coreReady
}

// ─── Engine dispatchers ────────────────────────────────────────────────────

/**
 * Synchronous variant. Returns `null` when the WASM module hasn't loaded
 * yet so the caller can render a loading state; otherwise returns the
 * normalized engine verdict. Note that non-positive max_q values are
 * handled by the C++ side (emits `NotEvaluated`) — we don't short-circuit
 * them here, so the wrapper stays pass-through thin.
 */
export function evaluateQEnvelopeSync(
  max_q_pa: number,
  sclass: StructuralClass = StructuralClass.Sounding,
): QEnvelopeResult | null {
  if (!_core) return null
  return normalizeQEnvelopeResult(
    _core.evaluate_q_envelope(max_q_pa, toWasmStructuralClass(_core, sclass)),
  )
}

/** Async variant — awaits the WASM load if needed. */
export async function evaluateQEnvelope(
  max_q_pa: number,
  sclass: StructuralClass = StructuralClass.Sounding,
): Promise<QEnvelopeResult> {
  const core = await ensureCore()
  return normalizeQEnvelopeResult(
    core.evaluate_q_envelope(max_q_pa, toWasmStructuralClass(core, sclass)),
  )
}

/** Eager warm-up — pre-loads the WASM module. */
export function warmUpQEnvelope(): Promise<void> {
  return ensureCore().then(() => undefined)
}

/**
 * Collapse Embind enum handles at the WASM boundary and validate the complete
 * result before it can reach operator-facing cards or the signature gate.
 * This is the single application-side authority for the wire conversion.
 */
function normalizeQEnvelopeResult(raw: QEnvelopeWireResult): QEnvelopeResult {
  if (raw === null || typeof raw !== 'object') {
    throw new TypeError('Invalid QEnvelopeResult from WASM: expected an object')
  }

  return {
    max_q_pa: requireFiniteNumber(raw.max_q_pa, 'max_q_pa'),
    q_threshold_pa: requireFiniteNumber(raw.q_threshold_pa, 'q_threshold_pa'),
    margin_ratio: requireFiniteNumber(raw.margin_ratio, 'margin_ratio'),
    verdict: normalizeQEnvelopeVerdict(raw.verdict),
    applied_class: normalizeStructuralClass(raw.applied_class),
  }
}

/**
 * Embind enum arguments require the generated module's enum handle. Passing
 * the TypeScript numeric mirror directly is silently coerced to the first
 * enum value by affected generated builds, which previously made every
 * structural-class selection evaluate as Hobby.
 */
function toWasmStructuralClass(
  core: JihadCoreModule,
  value: StructuralClass,
): EmbindEnumValue<StructuralClass> {
  switch (value) {
    case StructuralClass.Hobby:
      return core.StructuralClass.Hobby
    case StructuralClass.Amateur:
      return core.StructuralClass.Amateur
    case StructuralClass.Sounding:
      return core.StructuralClass.Sounding
    case StructuralClass.Tactical:
      return core.StructuralClass.Tactical
    case StructuralClass.Exotic:
      return core.StructuralClass.Exotic
    default:
      throw new TypeError(`Invalid StructuralClass input: ${String(value)}`)
  }
}

function enumNumber<T extends number>(raw: EmbindEnumValue<T>): number {
  if (typeof raw === 'number') return raw
  if (
    typeof raw === 'object' &&
    raw !== null &&
    'value' in raw &&
    typeof raw.value === 'number'
  ) {
    return raw.value
  }
  return Number.NaN
}

function normalizeQEnvelopeVerdict(
  raw: EmbindEnumValue<QEnvelopeVerdict>,
): QEnvelopeVerdict {
  const value = enumNumber(raw)
  switch (value) {
    case QEnvelopeVerdict.Safe:
    case QEnvelopeVerdict.Marginal:
    case QEnvelopeVerdict.Danger:
    case QEnvelopeVerdict.NotEvaluated:
      return value
    default:
      throw new TypeError(
        `Invalid QEnvelopeVerdict from WASM: ${String(value)}`,
      )
  }
}

function normalizeStructuralClass(
  raw: EmbindEnumValue<StructuralClass>,
): StructuralClass {
  const value = enumNumber(raw)
  switch (value) {
    case StructuralClass.Hobby:
    case StructuralClass.Amateur:
    case StructuralClass.Sounding:
    case StructuralClass.Tactical:
    case StructuralClass.Exotic:
      return value
    default:
      throw new TypeError(
        `Invalid StructuralClass from WASM: ${String(value)}`,
      )
  }
}

function requireFiniteNumber(raw: unknown, field: string): number {
  if (typeof raw !== 'number' || !Number.isFinite(raw)) {
    throw new TypeError(`Invalid QEnvelopeResult.${field} from WASM`)
  }
  return raw
}

// ─── Defaults fallback — for tests + SSR-safe rendering ────────────────────

export { defaultQEnvelopeResult }

// ─── Verdict → presentation hints (UI-only, no physics) ────────────────────

/** Maps a verdict to the wizard's three-colour palette. */
export function qVerdictTone(
  v: QEnvelopeVerdict,
): 'success' | 'warning' | 'danger' | 'muted' {
  switch (v) {
    case QEnvelopeVerdict.Safe:         return 'success'
    case QEnvelopeVerdict.Marginal:     return 'warning'
    case QEnvelopeVerdict.Danger:       return 'danger'
    case QEnvelopeVerdict.NotEvaluated: return 'muted'
    default: throw new TypeError(`Invalid QEnvelopeVerdict: ${String(v)}`)
  }
}

/** Stable string label — mirrors the C++ `verdict_label` table exactly. */
export function qVerdictLabel(v: QEnvelopeVerdict): string {
  switch (v) {
    case QEnvelopeVerdict.Safe:         return 'safe'
    case QEnvelopeVerdict.Marginal:     return 'marginal'
    case QEnvelopeVerdict.Danger:       return 'danger'
    case QEnvelopeVerdict.NotEvaluated: return 'not_evaluated'
    default: throw new TypeError(`Invalid QEnvelopeVerdict: ${String(v)}`)
  }
}

/** Stable string label for structural class — mirrors C++ `class_label`. */
export function qClassLabel(c: StructuralClass): string {
  switch (c) {
    case StructuralClass.Hobby:    return 'hobby'
    case StructuralClass.Amateur:  return 'amateur'
    case StructuralClass.Sounding: return 'sounding'
    case StructuralClass.Tactical: return 'tactical'
    case StructuralClass.Exotic:   return 'exotic'
    default: throw new TypeError(`Invalid StructuralClass: ${String(c)}`)
  }
}

/** UI-facing short description for each structural class. */
export function qClassDescription(c: StructuralClass): string {
  switch (c) {
    case StructuralClass.Hobby:
      return 'PLA / foamboard / plywood (model rocket)'
    case StructuralClass.Amateur:
      return 'Thin aluminum < 2 mm / fiberglass (amateur HPR)'
    case StructuralClass.Sounding:
      return 'Standard aluminum 2–3 mm wall (sounding rocket)'
    case StructuralClass.Tactical:
      return 'Steel / composite / ribbed aluminum (tactical missile)'
    case StructuralClass.Exotic:
      return 'FEA-validated mature design (exotic high-Q)'
    default:
      throw new TypeError(`Invalid StructuralClass: ${String(c)}`)
  }
}

/** All structural classes in display order, for wizard pickers. */
export const STRUCTURAL_CLASSES: readonly StructuralClass[] = Object.freeze([
  StructuralClass.Hobby,
  StructuralClass.Amateur,
  StructuralClass.Sounding,
  StructuralClass.Tactical,
  StructuralClass.Exotic,
])

// Re-exports so the UI imports land in one module.
export { QEnvelopeVerdict, StructuralClass }
