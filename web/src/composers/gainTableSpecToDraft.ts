/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
/**
 * Catalog `GainTableRef` (snake_case wire shape) → wizard `GainTableDraft`
 * (camelCase, wizard-editable view). Forward converter for the
 * Page 3.4b heatmap (J-GS.3.x) — the same composer idiom as
 * `gncSpecToDraft.ts` / `specToDraft.ts`: pure, exported, unit-tested
 * (Rule #22 / Rule #23).
 *
 * Mapping contract — J-GS.2.2 v1 (no per-cell edits)
 * ─────────────────────────────────────────────────────────────────────────
 * The v1 draft is intentionally MINIMAL: it surfaces the four fields the
 * heatmap needs to render the (Mach × altitude) grid + the provenance bar
 * the wizard shows in the header ("Derived 2026-06-02T12:00:00Z, sha256
 * abc…"). The K / P matrices themselves are NOT in the draft — Page 3.4b
 * fetches them on demand from
 * `GET /api/rockets/{id}/gain-table[.bin]` (J-GS.2.3) when the operator
 * clicks a cell. Per-cell edits land in J-GS.3.3 (`GainCellEditor.vue`).
 *
 * Fields the draft DROPS in v1 (kept on the spec):
 *  - `schema_version`     — owned by the catalog format, not the operator
 *  - `json_sidecar_path`  — read-only path provenance
 *  - `mach_count`/`altitude_count`/`anchor_count`/`success_count`/
 *    `failure_count` — catalog/build metadata, not heatmap draft state
 *  - `design_params` / `derived_by` / `derived_from` — meta that lives
 *    outside the heatmap
 *  - `runtime_default` / `runtime_default_reason` — run-policy provenance,
 *    not heatmap geometry
 *
 * @req Rule #14 Rule #18 Rule #20 Rule #22 Rule #23 Rule #36 Rule #38
 */
import type { GainTableRef } from '@/types/gnc'

/**
 * Wizard-editable view of a gain table. camelCase (UI convention); the
 * inverse composer re-emits snake_case for the wire (Rule #14 — snake_case
 * only crosses the API boundary).
 */
export interface GainTableDraft {
  controllerKind: GainTableRef['controller_kind']
  /** Binary path, relative to the rocket folder. */
  path: string
  /** Anchor grid Mach axis (sorted ascending, same order as the binary). */
  machAxis: number[]
  /** Anchor grid altitude axis (m, sorted ascending). */
  altitudeAxisM: number[]
  /** `derived: true` ⇒ the block came from the batch design tool, not a hand-edit. */
  derived: boolean
  /** ISO-8601 with `Z` UTC suffix. `null` when the spec did not supply one. */
  derivedAt: string | null
  /** SHA-256 of the binary content. `null` when the spec did not supply one. */
  sha256: string | null
}

/**
 * Convert a catalog `GainTableRef` (snake_case wire shape) into the wizard's
 * camelCase `GainTableDraft`. Pure: no store access, deterministic given the
 * same input (Rule #20).
 *
 * Permissive on `null` / `undefined` — a rocket whose `recommended_gnc` has
 * NO `control_gain_table` (the legacy single-point path) returns `null` so
 * the caller can short-circuit (the Page 3.4b tab renders a "generate first"
 * tooltip + the Stage-3 footer disables the tab — J-GS.3.5).
 */
export function gainTableSpecToDraft(
  spec: GainTableRef | null | undefined,
): GainTableDraft | null {
  if (!spec) return null
  return {
    controllerKind: spec.controller_kind,
    path: spec.path,
    machAxis: spec.mach_axis,
    altitudeAxisM: spec.altitude_axis_m,
    derived: spec.derived,
    derivedAt: spec.derived_at ?? null,
    sha256: spec.sha256 ?? null,
  }
}
