/**
 * couplingRules.ts — thin wrapper around the canonical C++
 * `jihad::design::check_couplings` function (Embind-exported in
 * `core_cpp/src/wasm/wasm_bindings.cpp`).
 *
 * Backend-first per Rule #1: every coupling rule lives in
 * `core_cpp/src/design/cross_stage_coupling.cpp`. The wizard merely:
 *   1. Builds `MissionSummary` + `GncSummary` from the active stores
 *   2. Calls `core.check_couplings(spec, mission, gnc)` synchronously
 *   3. Adapts the returned C++ violations to the existing UI shape
 *
 * The pre-fix version of this file used to host R-COUP-001/002/003 as
 * pure-TypeScript truth tables. That was a Rule #1 violation —
 * MEMORY[3886d12b-...] documents the lesson. The C++ side now ships:
 *   - `R13` — blended allocation requires canard surfaces (GAPS §1.6)
 *   - `R14` — unstable + passive guidance (GAPS §5.4)
 *   - `R15` — guidance saturation (GAPS §7.2)
 *
 * @req SR-DSN-COUPLING-013 SR-DSN-COUPLING-014 SR-DSN-COUPLING-015
 */
import { getJihadCore } from '@/lib/wasm/jihad-core'
import type {
  CouplingViolation as WasmCouplingViolation,
  DesignSpec,
  GncSummary,
  JihadCoreModule,
  MissionSummary,
} from '@/lib/wasm/types'
import { defaultGncSummary, defaultMissionSummary } from '@/lib/wasm/types'

// ─────────────────────────────────────────────────────────────────────────────
// UI-facing shape — unchanged signature so the existing Page19Review template
// continues to render without churn.
// ─────────────────────────────────────────────────────────────────────────────

export type CouplingSeverity = 'error' | 'warning' | 'info'

export interface Violation {
  rule_id: string
  severity: CouplingSeverity
  title: string
  rationale: string
  action: string | null
}

// ─────────────────────────────────────────────────────────────────────────────
// Cached WASM handle (mirrors controlAuthority.ts pattern).
// ─────────────────────────────────────────────────────────────────────────────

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

export function warmUpCouplingRules(): Promise<void> {
  return ensureCore().then(() => undefined)
}

// ─────────────────────────────────────────────────────────────────────────────
// Severity translation
// ─────────────────────────────────────────────────────────────────────────────

function severityFromCpp(s: number): CouplingSeverity {
  // Mirrors `jihad::design::Severity` — Info=0, Warn=1, Error=2.
  if (s >= 2) return 'error'
  if (s === 1) return 'warning'
  return 'info'
}

/**
 * Adapt a single C++ `CouplingViolation` to the UI's `Violation` shape.
 * Splits the C++ description into a `title` + `rationale` on the first " — "
 * separator (the C++ messages already follow this convention) so the UI
 * can render the title bold and the rationale in muted body text.
 */
function adaptViolation(cv: WasmCouplingViolation): Violation {
  const desc = cv.description ?? ''
  const idxSep = desc.indexOf(' — ')
  const title = idxSep > 0 ? desc.slice(0, idxSep) : (cv.rule_id || 'Coupling violation')
  const rationale = idxSep > 0 ? desc.slice(idxSep + 3) : desc
  return {
    rule_id: cv.rule_id,
    severity: severityFromCpp(cv.severity),
    title,
    rationale,
    // Action hints are baked into the C++ message tail per rule. We expose
    // the whole rationale for now; downstream pages can split further if
    // they need a separate "Action:" callout.
    action: null,
  }
}

// ─────────────────────────────────────────────────────────────────────────────
// Public API
// ─────────────────────────────────────────────────────────────────────────────

export interface CouplingContext {
  /** Vehicle DesignSpec (already built via `vehicleDraftToDesignSpec`). */
  spec: DesignSpec | null
  /** Optional mission summary; defaults applied when omitted. */
  mission?: Partial<MissionSummary>
  /** Optional GNC summary; defaults applied when omitted. */
  gnc?: Partial<GncSummary>
}

/**
 * Synchronous evaluator — returns `[]` until the WASM core is loaded so
 * Vue `computed()` blocks can call it eagerly without `await`.
 */
export function evaluateCouplingsSync(ctx: CouplingContext): Violation[] {
  if (!_core || !ctx.spec) return []
  const mission: MissionSummary = { ...defaultMissionSummary(), ...ctx.mission }
  const gnc: GncSummary = { ...defaultGncSummary(), ...ctx.gnc }
  const raw = _core.check_couplings(ctx.spec, mission, gnc)
  return raw.map(adaptViolation)
}

/**
 * Async evaluator — awaits the WASM load if needed.
 */
export async function evaluateCouplings(ctx: CouplingContext): Promise<Violation[]> {
  if (!ctx.spec) return []
  const core = await ensureCore()
  const mission: MissionSummary = { ...defaultMissionSummary(), ...ctx.mission }
  const gnc: GncSummary = { ...defaultGncSummary(), ...ctx.gnc }
  const raw = core.check_couplings(ctx.spec, mission, gnc)
  return raw.map(adaptViolation)
}
