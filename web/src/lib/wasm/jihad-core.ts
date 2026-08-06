// SPDX-License-Identifier: Apache-2.0
// jihad-core.ts — Singleton loader for the jihad_core WASM module.
//
// Usage:
//   import { getJihadCore } from '@/lib/wasm/jihad-core'
//
//   const core = await getJihadCore()
//   const sm = core.compute_static_margin_calibers_full_tank(spec)
//
// The WASM module is loaded exactly once (lazy singleton). Subsequent calls
// to getJihadCore() return the same promise. The .wasm file is served from
// /wasm/jihad_core.wasm via Vite's public/ directory.
//
// Bundle impact: jihad_core.wasm = 18 KB raw / 7.5 KB gzipped.
// This is well under the SR-UX-036 budget of 800 KB.

import type { JihadCoreModule } from './types'
import { EXPECTED_WASM_SOURCE_FINGERPRINT } from './wasm-build-fingerprint.generated'

let modulePromise: Promise<JihadCoreModule> | null = null

/**
 * Returns a promise that resolves to the initialized WASM module.
 * Safe to call from any component — the module is loaded once and cached.
 */
export function getJihadCore(): Promise<JihadCoreModule> {
  if (!modulePromise) {
    modulePromise = loadModule()
  }
  return modulePromise
}

// Native ES dynamic import wrapped through ``new Function`` so Vite's
// import-analysis pass never sees the call. We have to evade analysis
// entirely because Vite 5+ refuses to load ``/public/*.js`` as a module
// even with a runtime URL — its plugin pipeline rejects the file at
// resolve-time before our ``@vite-ignore`` hint takes effect.
const nativeDynamicImport = new Function(
  'url',
  'return import(/* webpackIgnore: true */ url)',
) as (url: string) => Promise<{ default: () => Promise<JihadCoreModule> }>

async function loadModule(): Promise<JihadCoreModule> {
  // The Emscripten-generated ES module is shipped verbatim under
  // ``web/public/wasm/``. Resolving via ``BASE_URL`` keeps the path correct
  // when the app is mounted under a sub-path in production.
  const url = `${import.meta.env.BASE_URL}wasm/jihad_core.js?v=${EXPECTED_WASM_SOURCE_FINGERPRINT}`.replace(
    /\/{2,}/g,
    '/',
  )
  const factory = await nativeDynamicImport(url)
  const module = await factory.default()
  assertWasmBuildFingerprint(module)
  return module
}

/**
 * Fail closed when the tracked browser module was not rebuilt from the current
 * C++ physics source.  This is intentionally checked before any estimator or
 * Simulator is exposed to callers: stale physics must never look "live".
 */
export function assertWasmBuildFingerprint(module: JihadCoreModule): void {
  if (typeof module.physicsBuildFingerprint !== 'function') {
    throw new Error(
      'Browser physics module is stale: physicsBuildFingerprint() is missing. ' +
        'Run python3 tools/deploy_wasm.py.',
    )
  }
  const actual = module.physicsBuildFingerprint()
  if (actual !== EXPECTED_WASM_SOURCE_FINGERPRINT) {
    throw new Error(
      'Browser physics module/source mismatch: ' +
        `expected ${EXPECTED_WASM_SOURCE_FINGERPRINT}, loaded ${actual}. ` +
        'Run python3 tools/deploy_wasm.py and reload.',
    )
  }
}

/**
 * Check if the WASM module is already loaded (non-blocking).
 * Useful for conditional rendering (show spinner vs live values).
 */
export function isJihadCoreReady(): boolean {
  return modulePromise !== null
}

// Re-export types for convenience
export type { JihadCoreModule } from './types'
export {
  type DesignSpec,
  type StaticMarginResult,
  type AeroContribution,
  type BallisticOptions,
  type BallisticResult,
  type FieldRange,
  type MissionSummary,
  type GncSummary,
  type CouplingViolation,
  Severity,
  defaultMissionSummary,
  defaultGncSummary,
  type NoseConeGeom,
  type BodyTubeGeom,
  type FinSetGeom,
  NoseShape,
  defaultDesignSpec,
  defaultFinSetGeom,
  defaultBallisticOptions,
} from './types'
