// SPDX-License-Identifier: Apache-2.0
// web/src/lib/revertPatch.ts
/**
 * Sandbox Mode — shared revert-patch helpers (J-R7.34.3).
 *
 * `useDraftDiff::buildRevertPatch` returns a sparse nested patch
 * (e.g. `{ frame: { length_m: 1.094 } }`) but `useVehicleStore.update`
 * performs `Object.assign(draft, patch)` — a shallow merge — so a
 * naive dispatch would overwrite the entire `frame` object and drop
 * every sibling field. The badge / panel / modal consumers therefore
 * deep-merge the patch onto the live draft before dispatching so a
 * one-field revert preserves every other field exactly.
 *
 * Rule #15 root-cause discipline: the same hazard exists in every
 * consumer of `useDraftDiff.buildRevertPatch` (J-R7.34.3 badge,
 * J-R7.34.4 PageDiffPanel + WizardDiffModal). The shared helper here
 * is the one-fix-many-callers Rule #23 closure — adding a new
 * consumer never copy-pastes the merge logic.
 *
 * Pure + deterministic (Rule #20) — no mutation, no hidden state,
 * no wall-clock dependency. Test suite at
 * `web/src/lib/__tests__/revertPatch.spec.ts` covers the merge
 * matrix; consumers can rely on the helper without re-testing it.
 *
 * @req SR-DSN-SANDBOX-DIFF-002 Rule #15 Rule #20 Rule #23
 */

/**
 * Deep-merge a sparse `patch` tree onto the live draft and return a
 * patch object containing only the top-level keys the input patch
 * touches.
 *
 * Why "only top-level keys": `vehicle.update(patch)` Object.assigns
 * the patch onto the draft, so the returned shape is intentionally
 * narrow — passing the entire merged draft back would force every
 * top-level reactive consumer to re-render even when one frame field
 * changed. The merged top-level value is the full, repaired object;
 * the dispatcher just re-assigns the keys the operator actually
 * touched.
 *
 * Flat-key fallback (matches the unit-test stub in
 * `ModifiedBadge.spec.ts` #4): when a caller passes a patch with
 * dot-notation top-level keys (`{ 'frame.length_m': 1.094 }`), the
 * lookup `draft['frame.length_m']` resolves to `undefined`, the merge
 * is a no-op, and the patch passes through verbatim. Preserves the
 * stubbed-handle contract.
 */
export function mergeRevertPatch(
  draft: Record<string, unknown>,
  patch: Record<string, unknown>,
): Record<string, unknown> {
  const merged = mergeNode(draft, patch) as Record<string, unknown>
  const out: Record<string, unknown> = {}
  for (const key of Object.keys(patch)) {
    out[key] = merged[key]
  }
  return out
}

/**
 * Recursive deep-merge of two arbitrary subtrees, mirroring the shape
 * that `useDraftDiff::_buildPatch` produces (sparse arrays for indexed
 * paths, plain objects for keyed paths, scalars at the leaves).
 *
 * Rules:
 *   - `patch === undefined` → keep target (no override).
 *   - `patch === null`      → explicit null revert (patch wins).
 *   - Both arrays           → per-index merge; target indices the
 *                             patch leaves sparse are preserved.
 *   - Mixed array / object  → patch wins (type mismatch is a leaf).
 *   - Both plain objects    → merge keys; patch overrides; target
 *                             keys absent from patch are preserved.
 *   - Either side is scalar → patch wins (leaf assignment).
 */
function mergeNode(target: unknown, patch: unknown): unknown {
  if (patch === undefined) return target
  if (patch === null) return null
  if (target === null || target === undefined) return patch
  if (typeof patch !== 'object') return patch
  if (typeof target !== 'object') return patch
  const targetIsArray = Array.isArray(target)
  const patchIsArray = Array.isArray(patch)
  if (targetIsArray && patchIsArray) {
    const out: unknown[] = (target as unknown[]).slice()
    const patchArr = patch as unknown[]
    for (let i = 0; i < patchArr.length; i++) {
      if (i in patchArr) out[i] = mergeNode(out[i], patchArr[i])
    }
    return out
  }
  if (targetIsArray !== patchIsArray) return patch
  const out: Record<string, unknown> = {
    ...(target as Record<string, unknown>),
  }
  const patchObj = patch as Record<string, unknown>
  for (const key of Object.keys(patchObj)) {
    out[key] = mergeNode(
      (target as Record<string, unknown>)[key],
      patchObj[key],
    )
  }
  return out
}
