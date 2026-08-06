/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// web/src/stores/useGainScheduleStore.ts
//
// J-GS.3.1 — Pinia store for the Page 3.4b "Gain Schedule" authoring
// surface (Mach × altitude heatmap + per-cell editor + sandbox-mode
// regenerate). The store owns the operator's edit overlay; the
// frozen `baseline` it loads from `/api/rockets/{id}/gain-table` is
// the SoT the diff layer measures against.
//
// Architecture (analogous to `useScenarioStore` + `useGncStore`):
//
//   * `baseline`     — the catalog-derived `GainTableJson` (read-only
//                      reference; consumers MUST NOT mutate).
//   * `cellEdits`    — per-cell sandbox overlay keyed by
//                      `"${i_mach},${i_alt}"`. Per Rule #34 (sandbox
//                      philosophy) every cell stays editable until the
//                      operator opts into a strict-mode lock — this
//                      store does NOT enforce locks.
//   * `effectiveAnchor` — the heatmap's view of cell `(i_mach, i_alt)`:
//                         baseline anchor overlaid with the cell edit
//                         if one exists. This is what the runtime
//                         scheduler (after a future "apply overrides"
//                         action) will consume.
//
// Sibling pattern (Rule #23): the `loadForRocket` / `regenerate` /
// `editCell` / `resetCell` / `resetAll` triplet mirrors the
// `useScenarioStore` `refresh` / `save` / `update` / `remove` /
// `clearError` shape — same lifecycle flags (`isLoading` + `error`),
// same FastAPI 422 detail extraction pattern, same defensive error
// reset before every action.
//
// This store is the canonical gain-schedule state for both inspection and
// authoring surfaces (baseline + overlay + regenerate). It is a Pinia
// singleton, one per session.
//
// @req SR-DSN-GAIN-SCHEDULE-UI-001 Rule #14 Rule #20 Rule #23 Rule #34
import { defineStore } from 'pinia'
import { computed, ref } from 'vue'

import {
  fetchGainTable,
  regenerateGainTable,
  saveGainTableCell,
  type GainTableAnchor,
  type GainTableJson,
  type GainTableRegenerateOverrides,
} from '@/api/gainTable'

/**
 * Pinia store id — used in devtools + the `setActivePinia` test
 * harness. Bumping the id would orphan in-memory state across HMR
 * reloads, so keep it stable once shipped.
 */
const STORE_ID = 'gainSchedule'

/**
 * A single per-cell sandbox-mode override.
 *
 * Field availability mirrors `GainTableAnchor` — an LQR cell edit
 * carries `K` (and optionally `P` if the operator hand-tunes the
 * Riccati solution, which is rare), a three-loop edit carries the
 * `k_*` scalars, and an H∞ edit carries the state-space matrices.
 * Omitted fields fall through to the baseline anchor on
 * `effectiveAnchor` merge.
 */
export interface GainCellEdit {
  /** Index into `mach_axis` (matches the baseline anchor coordinate). */
  i_mach: number
  /** Index into `altitude_axis_m` (matches the baseline anchor coordinate). */
  i_alt: number

  // LQR
  K?: number[][]

  // three-loop
  k_a?: number
  k_q?: number
  k_d?: number
  k_roll?: number

  // H∞
  A_K?: number[][]
  B_K?: number[][]
  C_K?: number[][]
  D_K?: number[][]

  // sliding-mode-control (J-R-CTRL-1-WIRE-smc)
  smc_K?: [number, number, number]
  smc_Phi?: [number, number, number]
  smc_eta?: number

  // pid-cascade (J-R-CTRL-1-WIRE-pid-cascade) — 12 scalar gains
  pid_kp_rate_pitch?: number
  pid_ki_rate_pitch?: number
  pid_kd_rate_pitch?: number
  pid_kp_rate_yaw?: number
  pid_ki_rate_yaw?: number
  pid_kd_rate_yaw?: number
  pid_kp_rate_roll?: number
  pid_ki_rate_roll?: number
  pid_kd_rate_roll?: number
  pid_k_att_pitch?: number
  pid_k_att_yaw?: number
  pid_k_att_roll?: number
}

/**
 * Build the `Map` key for a `(i_mach, i_alt)` coordinate pair.
 *
 * Deterministic + collision-free for the bounded grid sizes
 * declared today (max ≤ 16 indices per axis, so the string keys are
 * trivially unique). The `Map<string, ...>` keyed by this helper
 * gives us O(1) lookup + iteration without paying for a Map<Map<>>.
 */
function cellKey(iMach: number, iAlt: number): string {
  return `${iMach},${iAlt}`
}

/**
 * Pull a human-readable error message off any thrown value.
 *
 * Mirrors `useScenarioStore`'s detail extractor: FastAPI 422 bodies
 * surface as `err.response.data.detail` (string OR validator array);
 * everything else falls back to `Error.message` or `String(err)`.
 */
function extractErrorMessage(err: unknown): string {
  const candidate = err as {
    response?: { data?: { detail?: unknown } }
    message?: string
  }
  const detail = candidate?.response?.data?.detail
  if (typeof detail === 'string' && detail.length > 0) return detail
  if (Array.isArray(detail) && detail.length > 0) {
    const first = detail[0] as { loc?: unknown[]; msg?: string }
    const fieldPath = Array.isArray(first.loc)
      ? first.loc.filter((p) => typeof p === 'string').join('.')
      : ''
    const msg = first.msg ?? 'invalid'
    return fieldPath !== '' ? `${fieldPath}: ${msg}` : String(msg)
  }
  if (candidate.message) return candidate.message
  return String(err)
}

export const useGainScheduleStore = defineStore(STORE_ID, () => {
  // ── Reactive state ────────────────────────────────────────────────
  /**
   * The catalog-derived table for the active rocket (read-only
   * reference). `null` before the first `loadForRocket()` AND after
   * a real fetch failure — the UI MUST hide the heatmap while null.
   */
  const baseline = ref<GainTableJson | null>(null)
  /**
   * Rocket identity bound to `baseline`. A table without this identity is not
   * runnable: otherwise a fast rocket switch can briefly pair rocket B with
   * rocket A's still-resident schedule (Rule #73).
   */
  const loadedRocketId = ref<string | null>(null)
  /**
   * Per-cell sandbox edits, keyed by `cellKey(i_mach, i_alt)`. A
   * `ref<Map>` (not a plain `Map`) so Vue's reactivity tracks
   * additions / deletions for the `modifiedCount` / `modifiedCells`
   * computeds.
   */
  const cellEdits = ref<Map<string, GainCellEdit>>(new Map())

  /** True while `loadForRocket()` OR `regenerate()` is mid-flight. */
  const isLoading = ref(false)
  /** Last error message — surfaced by the wizard banner + modal. */
  const error = ref<string | null>(null)

  // ── Computed surfaces ─────────────────────────────────────────────
  /** Total cell-edit count — drives the "N modified" badge in the UI. */
  const modifiedCount = computed(() => cellEdits.value.size)
  /** All currently-staged edits (for serialisation / diff overlays). */
  const modifiedCells = computed<GainCellEdit[]>(() =>
    Array.from(cellEdits.value.values()),
  )

  // ── Actions ───────────────────────────────────────────────────────

  /**
   * Load the rocket's gain table into `baseline` and clear any stale
   * `cellEdits`. A subsequent rocket switch (the operator clones a
   * different airframe) MUST always call this so the overlay never
   * floats over the wrong baseline.
   *
   * An empty / `null` `rocketId` clears the baseline + edits without
   * a network call (the UI surfaces an empty state).
   */
  async function loadForRocket(rocketId: string): Promise<void> {
    if (!rocketId) {
      baseline.value = null
      loadedRocketId.value = null
      cellEdits.value = new Map()
      isLoading.value = false
      error.value = null
      return
    }
    isLoading.value = true
    error.value = null
    // Invalidate the old authority before the request starts. The UI may
    // render it for inspection only after the new rocket identity is bound.
    baseline.value = null
    loadedRocketId.value = null
    try {
      baseline.value = await fetchGainTable(rocketId)
      loadedRocketId.value = rocketId
      // Switching rockets discards any prior edits — they were
      // measured against the OLD baseline and would render as bogus
      // diffs against the new one.
      cellEdits.value = new Map()
    } catch (e) {
      baseline.value = null
      loadedRocketId.value = null
      cellEdits.value = new Map()
      error.value = extractErrorMessage(e)
    } finally {
      isLoading.value = false
    }
  }

  /**
   * Stage a per-cell override. Replaces any existing edit at the
   * same `(i_mach, i_alt)` (last-write-wins — the modal's "Save"
   * button is the canonical commit, the operator can re-open the
   * modal and re-edit at will until they hit `resetCell`).
   *
   * The store does NOT validate the edit against the baseline's
   * controller kind — the modal upstream is responsible for showing
   * the operator only the relevant fields (LQR vs three-loop vs H∞).
   * That keeps the store agnostic to controller-specific shape.
   */
  function editCell(edit: GainCellEdit): void {
    // Re-assign the Map so Vue's reactivity tracks the mutation —
    // an in-place `.set()` would NOT trigger watchers on plain
    // `ref<Map>`. (Pinia's reactive-shallow-ref-of-Map is the
    // recommended pattern; see `useScenarioStore.list`.)
    const next = new Map(cellEdits.value)
    next.set(cellKey(edit.i_mach, edit.i_alt), edit)
    cellEdits.value = next
  }

  /**
   * Drop the override at `(i_mach, i_alt)` — the cell reverts to its
   * baseline value on the next `effectiveAnchor` lookup. No-op if
   * the cell was already pristine.
   */
  function resetCell(iMach: number, iAlt: number): void {
    const key = cellKey(iMach, iAlt)
    if (!cellEdits.value.has(key)) return
    const next = new Map(cellEdits.value)
    next.delete(key)
    cellEdits.value = next
  }

  /**
   * Drop EVERY override — the heatmap renders the pure baseline.
   * Mirrors the per-wizard "Reset all" CTA from the Sandbox Mode
   * philosophy (`AGENTS.md §3` — every change visible + reversible).
   */
  function resetAll(): void {
    if (cellEdits.value.size === 0) return
    cellEdits.value = new Map()
  }

  /**
   * Re-run the per-cell design pass with optional Q / R / grid
   * overrides — `POST /api/rockets/{id}/gain-table/regenerate`.
   *
   * On success the new `baseline` replaces the prior one AND every
   * stale `cellEdits` entry is dropped (they were measured against
   * the OLD baseline; a re-derivation invalidates them by
   * definition). Strict-mode validation failures (HTTP 422 from
   * `PHYSICAL_ENVELOPE.yaml` violations) PROPAGATE so the caller can
   * keep the prior overrides while surfacing the rejection.
   */
  async function regenerate(
    rocketId: string,
    overrides: GainTableRegenerateOverrides,
  ): Promise<void> {
    if (!rocketId) {
      error.value = 'regenerate requires a rocket id'
      throw new Error(error.value)
    }
    isLoading.value = true
    error.value = null
    try {
      baseline.value = await regenerateGainTable(rocketId, overrides)
      loadedRocketId.value = rocketId
      // The fresh derive supersedes any in-flight overrides — they
      // were keyed to the prior baseline's anchors.
      cellEdits.value = new Map()
    } catch (e) {
      error.value = extractErrorMessage(e)
      // Keep `baseline` + `cellEdits` intact on a regenerate failure
      // so the operator's prior work isn't lost.
      throw e
    } finally {
      isLoading.value = false
    }
  }

  /**
   * Is the cell at `(i_mach, i_alt)` currently overridden?
   *
   * Cheap O(1) lookup — used by the heatmap to paint the modified
   * cells (the amber dot overlay analogous to `<ModifiedBadge>`).
   */
  function isCellModified(iMach: number, iAlt: number): boolean {
    return cellEdits.value.has(cellKey(iMach, iAlt))
  }

  /**
   * True only when an explicitly authored table is loaded for this exact
   * rocket/controller pair. `Schedule=true` may cross the run wire only under
   * this predicate; missing tables stay a visible authoring state, never an
   * implicit static fallback.
   */
  function isRunnableFor(rocketId: string, controllerKind: string): boolean {
    return (
      rocketId.length > 0 &&
      loadedRocketId.value === rocketId &&
      baseline.value !== null &&
      baseline.value.controller_kind === controllerKind
    )
  }

  /**
   * Return the operator-effective view of `(i_mach, i_alt)`:
   * baseline anchor with the cell edit overlaid (if one exists).
   *
   * `null` when no baseline is loaded OR when the coordinates fall
   * outside the grid. The merge uses an object spread so the
   * returned anchor is a FRESH object every call — consumers MUST
   * NOT mutate it (the baseline anchor lives in the catalog cache
   * and a mutation would bleed across components).
   */
  function effectiveAnchor(
    iMach: number,
    iAlt: number,
  ): GainTableAnchor | null {
    const table = baseline.value
    if (table === null) return null
    let base: GainTableAnchor | null = null
    for (const a of table.anchors) {
      if (a.i_mach === iMach && a.i_alt === iAlt) {
        base = a
        break
      }
    }
    if (base === null) return null
    const edit = cellEdits.value.get(cellKey(iMach, iAlt))
    if (edit === undefined) return base
    // Object spread merge — every populated key on the edit wins.
    // The `i_mach` / `i_alt` / `mach` / `altitude_m` echo from the
    // baseline (the edit doesn't carry them as duplicates).
    return { ...base, ...edit }
  }

  /** Clear the last error banner — used by the dialog dismiss CTA. */
  function clearError(): void {
    error.value = null
  }

  /**
   * Stage a per-cell override AND persist it to the backend.
   *
   * J-GS.3.4 — the edit is staged in-memory (for immediate heatmap
   * feedback) AND sent to `PUT /api/rockets/{id}/gain-table/cell` so
   * it persists to the gain_table.json sidecar + binary. The backend
   * response becomes the new `baseline` so the store stays in sync.
   *
   * If the PUT fails, the in-memory edit is still kept (sandbox
   * philosophy — the operator can retry or reset).
   */
  async function persistCellEdit(
    rocketId: string,
    edit: GainCellEdit,
  ): Promise<void> {
    // Stage in-memory first (immediate heatmap feedback).
    editCell(edit)
    if (!rocketId) return
    isLoading.value = true
    error.value = null
    try {
      const updated = await saveGainTableCell(rocketId, edit)
      baseline.value = updated
      loadedRocketId.value = rocketId
    } catch (e) {
      error.value = extractErrorMessage(e)
      // Keep the in-memory edit so the operator can retry.
    } finally {
      isLoading.value = false
    }
  }

  return {
    baseline,
    loadedRocketId,
    cellEdits,
    isLoading,
    error,
    modifiedCount,
    modifiedCells,
    loadForRocket,
    editCell,
    persistCellEdit,
    resetCell,
    resetAll,
    regenerate,
    isCellModified,
    isRunnableFor,
    effectiveAnchor,
    clearError,
  }
})
