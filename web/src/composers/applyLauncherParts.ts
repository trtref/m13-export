// SPDX-License-Identifier: Apache-2.0
// web/src/composers/applyLauncherParts.ts
//
// J-LPL Phase 1 — the launcher parts enhancement engine. Mirror of
// `applyParts.ts` (rocket) for the launcher subsystem.
//
// `buildLauncher` is synchronous and has several callers (Page 2.3 wizard
// preview, Page 4.4 cinema), so we do NOT make it async. Instead this
// module is a progressive-enhancement pass run after the fact: the
// procedural launcher renders immediately, then — if (and only if) a
// matching kitbash part ships — we swap the procedural slot mesh for the
// loaded part, scaled from the same `launcher_config` dimensions so the
// silhouette is preserved.
//
// Load-or-fallback (Rule #36): with no launcher parts shipped (CI +
// today) every `loadLauncherPart` resolves null, nothing is swapped, and
// the render stays byte-identical to the procedural baseline. The swap
// is reversible (`revertLauncherParts`) so a live spec edit can rebuild
// cleanly.
//
// Rule #85 (no visual lie) routing by `partClass`:
//   * 'pure-scale'       — shape is neutral; scaling a baked mesh by
//                          (length, diameter) reproduces it exactly →
//                          safe swap (host pads, tube bands, hardware,
//                          picatinny strips).
//   * 'shape-parametric' — silhouette carries physical meaning. We swap
//                          ONLY when the part id matches the spec's own
//                          family (rail beam, tube body) AND two-axis
//                          scaling reproduces it. Otherwise the part
//                          attaches as a detail overlay (no silhouette
//                          override).

import * as THREE from 'three'

import {
  disposeLauncherPart,
  loadLauncherPart,
  type LauncherPartModule,
} from './launcherPartsLibrary'
import type { LauncherPartCategory } from './launcherPartsManifest'

// ---------------------------------------------------------------------------
// Slot tagging — `buildLauncher` will mark each replaceable mesh with the
// geometry the enhancer needs to place + scale a part into its place.
// ---------------------------------------------------------------------------

export type LauncherPartSlot =
  | 'host' // env base (Addition B)
  | 'beam' // rail / picatinny / launch rail extrusion
  | 'tube' // launch tube / canister / bore
  | 'mast' // umbilical / antenna
  | 'erector' // hydraulic erector / swing arm
  | 'lid' // silo lid / canister cover
  | 'hardware' // bolt rings, bands, accent strips
  | 'detail' // panel etches, hose runs, vents

export type LauncherSlotMode = 'swap' | 'overlay'

export interface LauncherSlotMeta {
  slot: LauncherPartSlot
  /** swap (default) or overlay. */
  mode?: LauncherSlotMode
  /** Candidate part to try (category + id). */
  category: LauncherPartCategory
  partId: string
  /** Group-space Y where the part's local origin sits (its base/mount). */
  axialBase: number
  /** Target axial extent in metres (drives the Y scale via scaleAxes.y). */
  axialLength: number
  /** Target radius in metres (drives the XZ scale via scaleAxes.xz). */
  radius: number
  /**
   * Spec-shape family tag for shape-parametric slots, e.g. the rail
   * profile ('square'|'round'|…). The enhancer only swaps a
   * shape-parametric part whose id matches the family the spec shaper
   * drew (Rule #85).
   */
  shapeFamily?: string
  /** -1 to flip the part along Y. */
  axialSign?: 1 | -1
  /**
   * Overlay only: local offset (in the tagged object's space) where the
   * detail part mounts. Swaps ignore this.
   */
  localOffset?: [number, number, number]
  /**
   * J-LPL Phase 7 body-tagging — swap-mode XZ offset for multi-cell
   * archetypes (e.g. canister_vls has N×M cells laid out on a grid).
   * Defaults to (0, 0) so single-cell archetypes (tube, soft_tube,
   * silo, host) keep the legacy behaviour byte-identical (Rule #20).
   * The Y component is still `axialBase`; this only carries X and Z.
   */
  swapOffsetXZ?: [number, number]
  /**
   * Which launcher palette material the loaded part should adopt
   * (key into the map passed to `enhanceLauncherWithParts`), so a flat
   * glTF part wears the tuned tactical / gantry / aircraft finish.
   * Skipped when the part sets `keepMaterial`.
   */
  materialKey?: string
  /**
   * Only validated-overlay parts may enter the visible scene. A manifest part
   * without an authored mount contract is still runtime-consumed, but remains
   * an explicit procedural fallback rather than receiving a guessed transform.
   */
  assemblyPolicy?: 'validated-overlay' | 'procedural-fallback'
  fallbackReason?: string
}

/** A lookup from material key → launcher material (per-palette map). */
export type LauncherPartMaterialMap = { [key: string]: THREE.Material }

const SLOT_KEY = '__launcherPartSlot'
const ENHANCED_KEY = '__launcherPartEnhanced'
const OCCLUDED_BY_SLOT_KEY = '__launcherPartOccludedBySlot'
const HIDDEN_BY_ENHANCEMENT_KEY = '__launcherPartHiddenByEnhancement'

/** Tag a procedural mesh as a replaceable slot (no render effect — userData). */
export function tagLauncherPartSlot(obj: THREE.Object3D, meta: LauncherSlotMeta): void {
  obj.userData[SLOT_KEY] = meta
}

/** Tag decorative procedural detail that should vanish when its slot is swapped. */
export function tagOccludedByLauncherPartSlot(
  obj: THREE.Object3D,
  slot: LauncherPartSlot,
): void {
  obj.userData[OCCLUDED_BY_SLOT_KEY] = slot
}

function slotMeta(obj: THREE.Object3D): LauncherSlotMeta | null {
  return (obj.userData?.[SLOT_KEY] as LauncherSlotMeta | undefined) ?? null
}

// ---------------------------------------------------------------------------
// Enhancement
// ---------------------------------------------------------------------------

export interface LauncherEnhanceResult {
  /** Number of slots replaced by a loaded part. */
  enhanced: number
  /** Number of tagged slots considered. */
  slots: number
  /** Explicit procedural fallbacks because an authored asset was unavailable. */
  fallbacks: Array<{
    category: LauncherPartCategory
    partId: string
    reason: string
  }>
}

/**
 * For each tagged launcher slot, try to load its part and swap it in.
 * Never throws; resolves with how many slots were enhanced (0 today →
 * byte-identical procedural render — Rule #20).
 */
export async function enhanceLauncherWithParts(
  group: THREE.Group,
  materials?: LauncherPartMaterialMap,
  signal?: AbortSignal,
): Promise<LauncherEnhanceResult> {
  const slots: { obj: THREE.Object3D; meta: LauncherSlotMeta }[] = []
  group.traverse((o) => {
    const meta = slotMeta(o)
    if (meta) slots.push({ obj: o, meta })
  })
  group.updateMatrixWorld(true)
  const proceduralBounds = new THREE.Box3().setFromObject(group)

  const fallbacks: LauncherEnhanceResult['fallbacks'] = []
  const candidates = slots.filter(({ meta }) => {
    if (meta.assemblyPolicy === 'validated-overlay') return true
    fallbacks.push({
      category: meta.category,
      partId: meta.partId,
      reason: meta.fallbackReason ?? 'authored mount contract unavailable',
    })
    return false
  })
  const loaded: Array<{
    obj: THREE.Object3D
    meta: LauncherSlotMeta
    part: LauncherPartModule
  }> = []

  for (const { obj, meta } of candidates) {
    if (signal?.aborted) break
    const part = await loadLauncherPart(meta.category, meta.partId, signal)
    if (!part) {
      detachAndDisposeLoadedParts(loaded)
      return {
        enhanced: 0,
        slots: slots.length,
        fallbacks: [
          ...fallbacks,
          ...candidates.map(({ meta: candidate }) => ({
            category: candidate.category,
            partId: candidate.partId,
            reason:
              candidate === meta
                ? 'required detailed asset unavailable'
                : 'atomic assembly withheld because a required peer asset failed',
          })),
        ],
      }
    }
    if (signal?.aborted) {
      disposeLauncherPart(part)
      detachAndDisposeLoadedParts(loaded)
      break
    }
    applyPartMaterial(part, meta, materials)
    placeOverlay(part, meta)
    part.group.visible = false
    obj.add(part.group)
    loaded.push({ obj, meta, part })
  }

  if (signal?.aborted || loaded.length !== candidates.length) {
    detachAndDisposeLoadedParts(loaded)
    return { enhanced: 0, slots: slots.length, fallbacks }
  }

  const validationError = validateStagedAssembly(group, proceduralBounds, loaded)
  if (validationError) {
    detachAndDisposeLoadedParts(loaded)
    return {
      enhanced: 0,
      slots: slots.length,
      fallbacks: [
        ...fallbacks,
        ...candidates.map(({ meta }) => ({
          category: meta.category,
          partId: meta.partId,
          reason: `atomic assembly rejected: ${validationError}`,
        })),
      ],
    }
  }

  // Atomic reveal: only after every required part loaded and the complete
  // transformed assembly passed finite/coherence bounds validation.
  for (const { obj, part } of loaded) {
    obj.userData[ENHANCED_KEY] = part
    part.group.visible = true
  }
  return { enhanced: loaded.length, slots: slots.length, fallbacks }
}

function detachAndDisposeLoadedParts(
  loaded: Array<{ obj: THREE.Object3D; part: LauncherPartModule }>,
): void {
  for (const { obj, part } of loaded) {
    obj.remove(part.group)
    disposeLauncherPart(part)
  }
}

function finiteBox(box: THREE.Box3): boolean {
  return [box.min.x, box.min.y, box.min.z, box.max.x, box.max.y, box.max.z].every(
    Number.isFinite,
  )
}

function validateStagedAssembly(
  group: THREE.Group,
  proceduralBox: THREE.Box3,
  loaded: Array<{ part: LauncherPartModule }>,
): string | null {
  group.updateMatrixWorld(true)
  if (proceduralBox.isEmpty() || !finiteBox(proceduralBox)) {
    return 'procedural launcher bounds are invalid'
  }
  const proceduralSize = proceduralBox.getSize(new THREE.Vector3())
  const proceduralDiagonal = Math.max(proceduralSize.length(), 0.25)
  const proceduralCenter = proceduralBox.getCenter(new THREE.Vector3())
  const combined = proceduralBox.clone()

  for (const { part } of loaded) {
    const box = new THREE.Box3().setFromObject(part.group)
    if (box.isEmpty() || !finiteBox(box)) return `${part.category}/${part.id} has invalid bounds`
    const size = box.getSize(new THREE.Vector3())
    const center = box.getCenter(new THREE.Vector3())
    if (size.length() > proceduralDiagonal * 2.5) {
      return `${part.category}/${part.id} exceeds the launcher envelope`
    }
    if (center.distanceTo(proceduralCenter) > proceduralDiagonal * 1.75) {
      return `${part.category}/${part.id} is detached from the launcher`
    }
    combined.union(box)
  }

  const combinedDiagonal = combined.getSize(new THREE.Vector3()).length()
  if (!Number.isFinite(combinedDiagonal) || combinedDiagonal > proceduralDiagonal * 3) {
    return 'combined detailed assembly exceeds the coherent launcher envelope'
  }
  return null
}

/** Pure geometry gate exposed for deterministic regression coverage. */
export const _validateStagedLauncherAssemblyForTest = validateStagedAssembly

function applyPartMaterial(
  part: LauncherPartModule,
  meta: LauncherSlotMeta,
  materials?: LauncherPartMaterialMap,
): void {
  if (part.keepMaterial || !materials || !meta.materialKey) return
  const mat = materials[meta.materialKey]
  if (!mat) return
  part.group.traverse((o) => {
    const m = o as THREE.Mesh
    if (m.isMesh) m.material = mat
  })
}

function placeOverlay(part: LauncherPartModule, meta: LauncherSlotMeta): void {
  const bbox = nativeSize(part.group)
  const nativeAxial = part.nativeAxial ?? bbox.axial
  const nativeRadial = part.nativeRadius ?? bbox.radial
  const g = part.group
  const sy = meta.axialLength > 0 && nativeAxial > 1e-6 ? meta.axialLength / nativeAxial : 1
  const sxz = meta.radius > 0 && nativeRadial > 1e-6 ? meta.radius / nativeRadial : 1
  g.scale.set(sxz, sy, sxz)
  const [x, y, z] = meta.localOffset ?? [0, meta.axialBase, 0]
  g.position.set(x, y, z)
}

function nativeSize(group: THREE.Group): { axial: number; radial: number } {
  const box = new THREE.Box3().setFromObject(group)
  if (!isFinite(box.min.y) || !isFinite(box.max.y)) return { axial: 1, radial: 1 }
  const axial = box.max.y - box.min.y
  const radial = Math.max(
    Math.abs(box.min.x),
    Math.abs(box.max.x),
    Math.abs(box.min.z),
    Math.abs(box.max.z),
  )
  return { axial: axial || 1, radial: radial || 1 }
}

/**
 * Undo a prior enhancement: remove mounted parts, dispose them, and
 * re-show the procedural slot meshes. Safe to call when nothing was
 * enhanced.
 */
export function revertLauncherParts(group: THREE.Group): void {
  const toRemove: LauncherPartModule[] = []
  group.traverse((o) => {
    const part = o.userData?.[ENHANCED_KEY] as LauncherPartModule | undefined
    if (part) {
      o.visible = true
      const hidden = o.userData?.[HIDDEN_BY_ENHANCEMENT_KEY] as
        | THREE.Object3D[]
        | undefined
      hidden?.forEach((x) => {
        x.visible = true
      })
      delete o.userData[HIDDEN_BY_ENHANCEMENT_KEY]
      delete o.userData[ENHANCED_KEY]
      toRemove.push(part)
    }
  })
  for (const part of toRemove) {
    part.group.parent?.remove(part.group)
    disposeLauncherPart(part)
  }
}
