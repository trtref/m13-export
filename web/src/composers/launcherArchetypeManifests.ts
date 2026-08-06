// SPDX-License-Identifier: Apache-2.0
// web/src/composers/launcherArchetypeManifests.ts
//
// J-LPL Phase 2 — per-archetype manifest INTEGRATION.
//
// This module is the SSOT mirror, on the TypeScript side, of the
// per-archetype Blender authoring scripts at
// `web/blender/launchers/<archetype>.py`. Each non-free-body archetype
// declares EXACTLY five parts in a fixed role order:
//
//   * `host`     — the environmental base / chassis the launcher sits on
//                  (Plan §Addition B; tripod / shoulder rest / wing stub /
//                  truck chassis / silo apron / VLS deck / tower pad).
//   * `primary`  — the dominant structural element (rail beam / launch
//                  tube / silo bore lining / TEL erector arm / tower
//                  lattice / aircraft pylon body / aircraft rail launcher).
//   * `hardware` × 2 — kit hardware rings, clamps, sights, lids, hooks,
//                  braces, jacks, and cabs.
//   * `detail`   — a single accent / decal band (picatinny strip / grip
//                  panel / warning stripes / data link / stencils etc.).
//
// `free_body` has no launcher (the rocket is the entire scene); it
// declares an empty manifest with a null host so callers can treat all
// ten archetypes uniformly without a defaulting branch.
//
// Coverage gate: `ARCHETYPE_MANIFEST_COVERAGE` makes the
// "9 authored, 10 expected (free_body intentionally empty)" status
// declarative — the contract test (see
// `web/tests/unit/launcherArchetypeManifests_contract.spec.ts`) asserts
// the badge matches reality so a future archetype lands as a single
// surface change here + a +1 to `expected`.
//
// Integration into `applyLauncherParts.ts` is DEFERRED to a follow-on
// session once Blender has actually emitted the GLBs the manifests
// point at (today every `loadLauncherPart` returns null and the
// procedural primitive is kept — Rule #36 graceful degrade).

import { type LauncherArchetype, LAUNCHER_ARCHETYPES } from '@/types/rocket'

import { type LauncherPartCategory } from './launcherPartsManifest'

// ---------------------------------------------------------------------------
// Manifest shape (kept local to this module so the Phase-1 file
// `launcherPartsManifest.ts` stays untouched per task constraint)
// ---------------------------------------------------------------------------

/**
 * Per-archetype role of a part inside its manifest.
 *
 *   * 'host'     — the environmental base (also surfaces as `host`).
 *   * 'primary'  — the dominant structural element.
 *   * 'hardware' — kit hardware (rings / sights / lids / hooks / arms).
 *   * 'detail'   — a single accent / decal band.
 *
 * Every non-free-body archetype ships EXACTLY one 'host', one 'primary',
 * two 'hardware', and one 'detail' — the Phase-2 acceptance bar.
 */
export type LauncherManifestRole = 'host' | 'primary' | 'hardware' | 'detail'

export interface LauncherManifestPart {
  category: LauncherPartCategory
  id: string
  role: LauncherManifestRole
}

export interface LauncherArchetypeManifest {
  archetype: LauncherArchetype
  /**
   * Environmental host (Plan §Addition B). `null` ⇒ archetype renders
   * without a host (`free_body`). When non-null, mirrors the first
   * entry of `parts` whose role is `'host'`.
   */
  host: { category: LauncherPartCategory; id: string } | null
  parts: Array<LauncherManifestPart>
}

// ---------------------------------------------------------------------------
// Per-archetype manifests — mirror what each
// `web/blender/launchers/<archetype>.py` script emits.
//
// Read order (host → primary → hardware × 2 → detail) matches the
// `_BUILD_ORDER` / `_author_all` ordering in every script, so a
// reviewer can diff this file against the Python authoring scripts
// line-for-line.
// ---------------------------------------------------------------------------

export const ARCHETYPE_MANIFESTS: Readonly<
  Record<LauncherArchetype, LauncherArchetypeManifest>
> = Object.freeze({
  // free_body has no launcher; procedural rocket-only scene.
  free_body: Object.freeze({
    archetype: 'free_body',
    host: null,
    parts: [],
  }) as LauncherArchetypeManifest,

  rail: Object.freeze({
    archetype: 'rail',
    host: { category: 'hosts', id: 'tripod_stand' },
    parts: [
      { category: 'hosts', id: 'tripod_stand', role: 'host' },
      { category: 'rails', id: 'rail_beam', role: 'primary' },
      { category: 'hardware', id: 'rail_clamp_M16', role: 'hardware' },
      { category: 'hardware', id: 'rail_trigger_grip', role: 'hardware' },
      { category: 'detail', id: 'rail_picatinny_strip', role: 'detail' },
    ],
  }) as LauncherArchetypeManifest,

  tube: Object.freeze({
    archetype: 'tube',
    host: { category: 'hosts', id: 'shoulder_rest' },
    parts: [
      { category: 'hosts', id: 'shoulder_rest', role: 'host' },
      { category: 'tubes', id: 'launch_tube_body', role: 'primary' },
      { category: 'hardware', id: 'tube_front_sight', role: 'hardware' },
      { category: 'hardware', id: 'tube_rear_sight', role: 'hardware' },
      { category: 'detail', id: 'tube_grip_panel', role: 'detail' },
    ],
  }) as LauncherArchetypeManifest,

  soft_tube: Object.freeze({
    archetype: 'soft_tube',
    host: { category: 'hosts', id: 'clu_yoke' },
    parts: [
      { category: 'hosts', id: 'clu_yoke', role: 'host' },
      { category: 'tubes', id: 'soft_tube_body', role: 'primary' },
      { category: 'hardware', id: 'clu_optical_box', role: 'hardware' },
      { category: 'hardware', id: 'clu_battery_pack', role: 'hardware' },
      { category: 'detail', id: 'clu_strap_harness', role: 'detail' },
    ],
  }) as LauncherArchetypeManifest,

  canister_vls: Object.freeze({
    archetype: 'canister_vls',
    host: { category: 'hosts', id: 'vls_deck_plate' },
    parts: [
      { category: 'hosts', id: 'vls_deck_plate', role: 'host' },
      { category: 'tubes', id: 'vls_canister_cell', role: 'primary' },
      { category: 'lids', id: 'vls_cell_lid', role: 'hardware' },
      { category: 'hardware', id: 'vls_exhaust_uptake', role: 'hardware' },
      { category: 'detail', id: 'vls_cell_id_plate', role: 'detail' },
    ],
  }) as LauncherArchetypeManifest,

  silo: Object.freeze({
    archetype: 'silo',
    host: { category: 'hosts', id: 'silo_apron' },
    parts: [
      { category: 'hosts', id: 'silo_apron', role: 'host' },
      { category: 'tubes', id: 'silo_bore_lining', role: 'primary' },
      { category: 'lids', id: 'silo_blast_lid', role: 'hardware' },
      { category: 'hardware', id: 'silo_canister_collar', role: 'hardware' },
      { category: 'detail', id: 'silo_warning_stripes', role: 'detail' },
    ],
  }) as LauncherArchetypeManifest,

  tel: Object.freeze({
    archetype: 'tel',
    host: { category: 'hosts', id: 'tel_truck_chassis' },
    parts: [
      { category: 'hosts', id: 'tel_truck_chassis', role: 'host' },
      { category: 'erectors', id: 'tel_erector_arm', role: 'primary' },
      { category: 'hardware', id: 'tel_hydraulic_cylinder', role: 'hardware' },
      { category: 'hardware', id: 'tel_outrigger_jack', role: 'hardware' },
      { category: 'detail', id: 'tel_camo_band', role: 'detail' },
    ],
  }) as LauncherArchetypeManifest,

  tower: Object.freeze({
    archetype: 'tower',
    host: { category: 'hosts', id: 'tower_pad_base' },
    parts: [
      { category: 'hosts', id: 'tower_pad_base', role: 'host' },
      { category: 'masts', id: 'tower_lattice', role: 'primary' },
      { category: 'hardware', id: 'tower_umbilical_arm', role: 'hardware' },
      { category: 'hardware', id: 'tower_elevator_cab', role: 'hardware' },
      { category: 'detail', id: 'tower_lightning_mast', role: 'detail' },
    ],
  }) as LauncherArchetypeManifest,

  aircraft_pylon: Object.freeze({
    archetype: 'aircraft_pylon',
    host: { category: 'hosts', id: 'aircraft_wing_stub' },
    parts: [
      { category: 'hosts', id: 'aircraft_wing_stub', role: 'host' },
      { category: 'rails', id: 'pylon_body', role: 'primary' },
      { category: 'hardware', id: 'pylon_ejector_hooks', role: 'hardware' },
      { category: 'hardware', id: 'pylon_sway_braces', role: 'hardware' },
      { category: 'detail', id: 'pylon_stencils', role: 'detail' },
    ],
  }) as LauncherArchetypeManifest,

  aircraft_rail: Object.freeze({
    archetype: 'aircraft_rail',
    host: { category: 'hosts', id: 'aircraft_wingtip_stub' },
    parts: [
      { category: 'hosts', id: 'aircraft_wingtip_stub', role: 'host' },
      { category: 'rails', id: 'rail_launcher_LAU7', role: 'primary' },
      { category: 'hardware', id: 'rail_forward_lug', role: 'hardware' },
      { category: 'hardware', id: 'rail_rear_lug', role: 'hardware' },
      { category: 'detail', id: 'rail_data_link', role: 'detail' },
    ],
  }) as LauncherArchetypeManifest,
})

// ---------------------------------------------------------------------------
// Accessor — no defaulting; the SSOT enum guarantees coverage.
// ---------------------------------------------------------------------------

/**
 * Resolve the per-archetype manifest. Always returns an entry (the
 * frozen record above is keyed by `LauncherArchetype` and exhaustive
 * by type — TypeScript would have rejected a missing key at compile
 * time). `free_body` returns the empty manifest with `host === null`
 * and `parts.length === 0`.
 */
export function getArchetypeManifest(a: LauncherArchetype): LauncherArchetypeManifest {
  return ARCHETYPE_MANIFESTS[a]
}

// ---------------------------------------------------------------------------
// Coverage badge — declarative "9 of 10 archetypes have a non-empty
// manifest; free_body is intentionally empty". The contract test
// asserts this matches reality so a future archetype either lands here
// (+1 to `authored`) or here AND in `LAUNCHER_ARCHETYPES` (+1 to both).
// ---------------------------------------------------------------------------

export const ARCHETYPE_MANIFEST_COVERAGE: {
  readonly authored: number
  readonly expected: number
} = Object.freeze({ authored: 9, expected: 10 })

// Re-export the SSOT tuple for callers that want to iterate the full
// 10 archetypes alongside the manifest accessor.
export { LAUNCHER_ARCHETYPES }
