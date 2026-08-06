// SPDX-License-Identifier: Apache-2.0
// web/src/composers/launcherPartsManifest.ts
//
// J-LPL Phase 1 — typed manifest for the per-archetype launcher parts
// catalog. Each archetype (`rail`, `tube`, `silo`, `tel`, `tower`,
// `canister_vls`, `soft_tube`, `aircraft_pylon`, `aircraft_rail`,
// `free_body`) ships ONE manifest enumerating:
//
//   * the environmental host, when physically separate (concrete pad /
//     truck chassis / wing stub / deck, etc.) — see Plan §Addition B,
//   * the kitbash parts the assembler may load.
//
// The manifest is data-only — the loader (`launcherPartsLibrary.ts`) and
// the enhancer (`applyLauncherParts.ts`) consume it. Today the launcher
// catalogue ships ZERO GLBs, so every entry resolves to the procedural
// primitive fallback (Rule #36 graceful degrade); the manifest is the
// declarative contract a future Blender pass (J-LPL Phase 2 / 4) will
// satisfy.

import type { LauncherArchetype } from '@/types/rocket'
import { getArchetypeManifest } from './launcherArchetypeManifests'

// ---------------------------------------------------------------------------
// Categories
// ---------------------------------------------------------------------------

/**
 * Launcher kitbash part families. Hosts are the environmental base
 * (per archetype, Plan §Addition B) and render once per scene; the
 * other categories are kit pieces an archetype manifest references.
 */
export type LauncherPartCategory =
  | 'hosts' // pad / chassis / wing-stub / deck / fence (Addition B)
  | 'rails' // beam, rail extrusions, launch rails
  | 'tubes' // launch tubes, canisters, bores
  | 'masts' // umbilical masts, antennas
  | 'erectors' // hydraulic erectors, swing arms
  | 'lids' // silo lids, canister covers
  | 'hardware' // bolt rings, bands, picatinny strips, hex hardware
  | 'detail' // panel etches, hose runs, vents, accent bands

/**
 * Compatibility class (mirrors `partsLibrary.ts::PartClass` — the
 * Rule #85 safety crux):
 *
 *   * 'pure-scale'       — shape fixed by ≤2 axes; scaling a baked mesh
 *                          matches the spec exactly (host pads, tube
 *                          bands, hardware rings, picatinny strips).
 *   * 'shape-parametric' — silhouette carries physical meaning a fixed
 *                          mesh cannot honor under mere scaling (rail
 *                          beam length, tube length, silo bore depth);
 *                          the GLB only supplies detail/material and the
 *                          spec shaper owns the silhouette.
 */
export type LauncherPartClass = 'pure-scale' | 'shape-parametric'

// ---------------------------------------------------------------------------
// Part entry (one item in an archetype's parts list)
// ---------------------------------------------------------------------------

export interface LauncherPartEntry {
  /** Folder name under `web/public/data/launchers/<category>/`. */
  id: string
  category: LauncherPartCategory
  partClass: LauncherPartClass
  /**
   * Where the part snaps onto the assembled launcher (the matching
   * `mountPoint.name` on the kit-base chassis). Stage 3 of the
   * enhancer (J-LPL Phase 5 wiring) consumes this; today the loader
   * only persists it for the manifest contract.
   */
  mount: string
  /** Optional human label for diagnostic / dev-tools surfaces. */
  label?: string
  /** Runtime assembly role from the authored archetype manifest. */
  role?: 'host' | 'primary' | 'hardware' | 'detail'
}

// ---------------------------------------------------------------------------
// Manifest (one per archetype)
// ---------------------------------------------------------------------------

export interface LauncherPartsManifest {
  archetype: LauncherArchetype
  /**
   * Environmental host — the ground/sea/wing the launcher sits on
   * (Addition B). `null` ⇒ archetype renders without a separate host
   * (`free_body`, handheld tube launchers).
   */
  host: { id: string } | null
  parts: readonly LauncherPartEntry[]
}

// ---------------------------------------------------------------------------
// Empty defaults — every archetype gets one slot today (zero GLB ships ⇒
// load-or-fallback path returns null ⇒ procedural primitives render).
//
// Future J-LPL Phase 2 (per-archetype Blender authoring) populates the
// `parts` list and ships matching GLBs under
// `web/public/data/launchers/<category>/<id>/model.glb`.
// ---------------------------------------------------------------------------

/**
 * Public accessor for the authored host identity. This deliberately reads
 * the same manifest used by the runtime assembler so a second hand-written
 * host taxonomy cannot drift from the five shipped part roles.
 */
export function hostIdFor(archetype: LauncherArchetype): string | null {
  return getArchetypeManifest(archetype).host?.id ?? null
}

/**
 * Empty manifest for an archetype — every entry's GLB is absent today,
 * so the enhancer returns immediately and the procedural primitive is
 * kept (byte-identical to pre-J-LPL render).
 */
export function emptyManifest(archetype: LauncherArchetype): LauncherPartsManifest {
  const hostId = hostIdFor(archetype)
  return {
    archetype,
    host: hostId ? { id: hostId } : null,
    parts: [],
  }
}

/**
 * Manifest accessor — Phase 2 will replace this with per-archetype
 * `.ts` modules importing real parts. Today every archetype returns an
 * empty manifest (plus an env host pointer when that archetype owns
 * one) so the loader contract is exercised without forcing any GLB to
 * ship yet.
 */
export function launcherManifestFor(
  archetype: LauncherArchetype,
): LauncherPartsManifest {
  const authored = getArchetypeManifest(archetype)
  return {
    archetype,
    host: authored.host ? { id: authored.host.id } : null,
    parts: authored.parts.map((part) => ({
      id: part.id,
      category: part.category,
      role: part.role,
      // Primary structures define a physical silhouette and therefore stay
      // in overlay mode unless their authored family matches the procedural
      // shaper. Hardware/hosts/details are safe two-axis scale modules.
      partClass: part.role === 'primary' ? 'shape-parametric' : 'pure-scale',
      mount: part.role,
      label: `${archetype}:${part.role}:${part.id}`,
    })),
  }
}
