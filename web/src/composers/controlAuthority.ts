/**
 * controlAuthority.ts — thin wrapper around the canonical
 * `jihad::design::compute_control_authority` C++ function exposed via WASM
 * Embind (`core_cpp/src/wasm/wasm_bindings.cpp`).
 *
 * **Backend-first** (Rule #1): every number rendered in the wizard MUST come
 * from the C++ engine. This module owns no analytical formulas — it is
 * purely a glue layer that:
 *   1. Builds a `DesignSpec` from the in-progress vehicle draft (via
 *      `vehicleDraftToDesignSpec`).
 *   2. Calls `core.compute_control_authority(spec, opts)` synchronously
 *      once the WASM module is loaded.
 *   3. Hands the typed `ControlAuthorityResult` back to the UI without
 *      touching any of the values.
 *
 * Any "design-time hint" formula must live in C++ next to the canonical
 * physics (see `core_cpp/src/design/control_authority.cpp`). Adding a
 * fallback computation here is a Rule #1 violation — see
 * `MEMORY[3886d12b-154e-49d6-b636-140d86e14454]` for the lesson learned.
 *
 * @req SR-DSN-CTRL-001 SR-DSN-CTRL-002 (added when this header lands)
 */
import { getJihadCore } from '@/lib/wasm/jihad-core'
import type {
  ControlAuthorityOptions,
  ControlAuthorityResult,
  DesignSpec,
  JihadCoreModule,
} from '@/lib/wasm/types'
import { defaultControlAuthorityOptions } from '@/lib/wasm/types'
import type { VehicleDraft } from '@/types/vehicle'
import { vehicleDraftToDesignSpec } from '@/composers/draftToDesignSpec'

// ─── Cached WASM handle ─────────────────────────────────────────────────────
//
// Mirrors the pattern used in `useDesignFeedback.ts` — start the load on
// module import so the first call from a Vue component finds it ready.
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

/**
 * Synchronous variant — returns the result if the WASM module is already
 * loaded, otherwise `null` so the caller can render a loading state.
 *
 * Useful inside Vue `computed()` blocks where the watch fires before the
 * core is available.
 */
export function evaluateControlAuthorityForSpecSync(
  spec: DesignSpec | null,
  q_max_pa: number | null,
  overrides: Partial<ControlAuthorityOptions> = {},
): ControlAuthorityResult | null {
  if (!_core || !spec || q_max_pa == null || !Number.isFinite(q_max_pa) || q_max_pa <= 0) {
    return null
  }
  const opts: ControlAuthorityOptions = { ...defaultControlAuthorityOptions(), ...overrides, q_max_pa }
  return _core.compute_control_authority(spec, opts)
}

/**
 * Async variant — awaits the WASM load if needed.
 */
export async function evaluateControlAuthorityForSpec(
  spec: DesignSpec | null,
  q_max_pa: number | null,
  overrides: Partial<ControlAuthorityOptions> = {},
): Promise<ControlAuthorityResult | null> {
  if (!spec || q_max_pa == null || !Number.isFinite(q_max_pa) || q_max_pa <= 0) {
    return null
  }
  const core = await ensureCore()
  const opts: ControlAuthorityOptions = { ...defaultControlAuthorityOptions(), ...overrides, q_max_pa }
  return core.compute_control_authority(spec, opts)
}

/**
 * Wizard-side convenience: build a `DesignSpec` from the vehicle draft
 * via the existing composer and dispatch the WASM call. Returns `null`
 * until the draft has enough geometry for `vehicleDraftToDesignSpec` to
 * succeed AND the WASM core is loaded.
 */
export function evaluateControlAuthorityForDraftSync(
  draft: VehicleDraft,
  q_max_pa: number | null,
  overrides: Partial<ControlAuthorityOptions> = {},
): ControlAuthorityResult | null {
  const spec = vehicleDraftToDesignSpec(draft)
  return evaluateControlAuthorityForSpecSync(spec, q_max_pa, overrides)
}

/**
 * Eager warm-up — call once from a top-level component to pre-load the
 * WASM module so the first wizard interaction is instant.
 */
export function warmUpControlAuthority(): Promise<void> {
  return ensureCore().then(() => undefined)
}

// Re-export the result type so Vue components can declare it without
// reaching into `@/lib/wasm/types`.
export type { ControlAuthorityOptions, ControlAuthorityResult }
