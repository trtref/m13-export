// SPDX-License-Identifier: Apache-2.0
// web/src/composers/applyParts.ts
//
// J-PARTS.S3 — the parts enhancement engine.
//
// `buildRocket` is synchronous and has six callers, so we do NOT make it async.
// Instead this module is a *progressive-enhancement* pass run after the fact:
// the procedural rocket renders immediately, then — if (and only if) a matching
// detail part ships — we swap the procedural slot mesh for the loaded part,
// scaled from the same `RocketSpec` dimensions so the silhouette is preserved.
//
// Load-or-fallback (Rule #36): with no parts shipped (CI + today) every
// `loadPart` resolves null, nothing is swapped, and the render stays
// byte-identical to the procedural baseline. The swap is also reversible
// (`revertParts`) so a live spec edit can rebuild cleanly.
//
// Rule #85 (no visual lie) routing by `partClass`:
//   * 'pure-scale'       — shape is physically neutral; scaling a baked mesh by
//                          (length, diameter) reproduces it exactly → safe swap
//                          (body, nozzle, bands, greebles).
//   * 'shape-parametric' — silhouette carries aerodynamic meaning. We swap ONLY
//                          when the part's baked profile is the SAME family the
//                          spec shaper would draw AND two-axis scaling reproduces
//                          it (e.g. an ogive nose ↔ ogive spec). A fin (4 free
//                          silhouette params: root/tip/span/sweep) is NOT
//                          reproducible by 2-axis scale, so it stays procedural
//                          and the part may later contribute detail only.

import * as THREE from 'three'
import { loadPart, disposePart, type PartCategory, type PartModule } from './partsLibrary'

// ---------------------------------------------------------------------------
// Slot tagging — buildRocket marks each replaceable mesh with the geometry the
// enhancer needs to place + scale a part into its place.
// ---------------------------------------------------------------------------

export type PartSlot =
  | 'nose'
  | 'body'
  | 'nozzle'
  | 'tailFins'
  | 'canardFins'
  | 'midBodyFins'

/**
 * How a part attaches to its slot:
 *   * 'swap'    — REPLACES the procedural mesh (hidden); the part IS the
 *                 silhouette. Used for swap-safe slots (pure-scale, or a
 *                 family-matched shape-parametric).
 *   * 'overlay' — ADDS a physics-neutral detail part as a CHILD of the tagged
 *                 object, leaving the procedural silhouette visible and intact.
 *                 The only Rule #85-safe way to enrich a shape-parametric part
 *                 (fins): the spec still owns the aerodynamic shape.
 */
export type SlotMode = 'swap' | 'overlay'

export interface SlotMeta {
  slot: PartSlot
  /** swap (default) or overlay. */
  mode?: SlotMode
  /** Candidate part to try (category + id). */
  category: PartCategory
  partId: string
  /** Group-space Y where the part's local origin sits (its base/mount). */
  axialBase: number
  /** Target axial extent in metres (drives the Y scale via scaleAxes.y). */
  axialLength: number
  /** Target radius in metres (drives the XZ scale via scaleAxes.xz). */
  radius: number
  /**
   * Spec-shape family tag for shape-parametric slots, e.g. the nose `type`
   * ('ogive'|'conical'|…). The enhancer only swaps a shape-parametric part
   * whose id matches the family the spec shaper drew (Rule #85).
   */
  shapeFamily?: string
  /** -1 to flip the part along Y (e.g. a nozzle whose exit points −Y). */
  axialSign?: 1 | -1
  /**
   * Overlay only: local offset (in the tagged object's space) where the detail
   * part mounts. Swaps ignore this (they centre on the axis at axialBase).
   */
  localOffset?: [number, number, number]
  /**
   * Which rocket material the loaded part should adopt (key into the map passed
   * to `enhanceRocketWithParts`), so a flat-GLB part wears the tuned
   * `MeshPhysicalMaterial` + IBL finish instead of its embedded flat material.
   * Skipped when the part sets `keepMaterial` (it brought its own textures).
   */
  materialKey?: string
}

/** A lookup from material key → rocket material (a `RocketMaterials`-like map). */
export type PartMaterialMap = { [key: string]: THREE.Material }

const SLOT_KEY = '__partSlot'
const ENHANCED_KEY = '__partEnhanced'
const OCCLUDED_BY_SLOT_KEY = '__partOccludedBySlot'
const HIDDEN_BY_ENHANCEMENT_KEY = '__partHiddenByEnhancement'

/** Tag a procedural mesh as a replaceable slot (no render effect — userData). */
export function tagPartSlot(obj: THREE.Object3D, meta: SlotMeta): void {
  obj.userData[SLOT_KEY] = meta
}

/** Tag decorative procedural detail that should vanish when its slot is swapped. */
export function tagOccludedByPartSlot(obj: THREE.Object3D, slot: PartSlot): void {
  obj.userData[OCCLUDED_BY_SLOT_KEY] = slot
}

function slotMeta(obj: THREE.Object3D): SlotMeta | null {
  return (obj.userData?.[SLOT_KEY] as SlotMeta | undefined) ?? null
}

// ---------------------------------------------------------------------------
// Enhancement
// ---------------------------------------------------------------------------

export interface EnhanceResult {
  /** Number of slots replaced by a loaded part. */
  enhanced: number
  /** Number of tagged slots considered. */
  slots: number
}

/**
 * For each tagged slot, try to load its part and swap it in. Never throws;
 * resolves with how many slots were enhanced (0 today → byte-identical render).
 *
 * @param group      The BuiltRocket group from `buildRocket`.
 * @param materials  Optional key→material map (the rocket's tuned finish); a
 *                   loaded flat-GLB part adopts the slot's material so it
 *                   matches the procedural look + IBL. Omit to keep embedded.
 * @param signal     Optional AbortSignal — bail cleanly on unmount / re-edit.
 */
export async function enhanceRocketWithParts(
  group: THREE.Group,
  materials?: PartMaterialMap,
  signal?: AbortSignal,
): Promise<EnhanceResult> {
  const slots: { obj: THREE.Object3D; meta: SlotMeta }[] = []
  group.traverse((o) => {
    const meta = slotMeta(o)
    if (meta) slots.push({ obj: o, meta })
  })

  let enhanced = 0
  for (const { obj, meta } of slots) {
    if (signal?.aborted) break
    const part = await loadPart(meta.category, meta.partId, signal)
    if (!part) continue // no part ships → keep procedural mesh (fallback)
    if (signal?.aborted) {
      disposePart(part)
      break
    }
    applyPartMaterial(part, meta, materials)
    if ((meta.mode ?? 'swap') === 'overlay') {
      // Detail overlay: mount as a CHILD of the tagged object (inherits its
      // pivot/rotation — e.g. each radial fin), procedural silhouette untouched.
      placeOverlay(part, meta)
      obj.add(part.group)
      obj.userData[ENHANCED_KEY] = part
      enhanced++
      continue
    }
    if (!isSwapSafe(part, meta)) {
      // shape-parametric mismatch — would lie about physics; keep procedural.
      disposePart(part)
      continue
    }
    placePart(part, meta)
    // Swap: hide the procedural mesh (kept for clean revert) and mount the part
    // as a sibling so its transform is independent of the hidden original.
    // Also hide procedural decoration tied to this slot; otherwise a detailed
    // GLB body/nose lands under old seam rings/tip spheres and reads as two
    // stacked skins.
    obj.visible = false
    obj.userData[HIDDEN_BY_ENHANCEMENT_KEY] = hideOccludedSlotDetails(group, meta.slot)
    obj.userData[ENHANCED_KEY] = part
    group.add(part.group)
    enhanced++
  }

  return { enhanced, slots: slots.length }
}

/**
 * Rule #85 gate: may we replace this slot's silhouette with the baked part?
 *   * pure-scale       → always (shape is neutral).
 *   * shape-parametric → only when the part id matches the spec shape family,
 *                        so 2-axis scaling reproduces the same silhouette.
 */
function isSwapSafe(part: PartModule, meta: SlotMeta): boolean {
  if (part.partClass === 'pure-scale') return true
  // shape-parametric: require the baked profile to be the spec's own family.
  if (!meta.shapeFamily) return false
  return part.id === meta.shapeFamily
}

function hideOccludedSlotDetails(group: THREE.Group, slot: PartSlot): THREE.Object3D[] {
  const hidden: THREE.Object3D[] = []
  group.traverse((o) => {
    if (o.userData?.[OCCLUDED_BY_SLOT_KEY] !== slot) return
    if (!o.visible) return
    o.visible = false
    hidden.push(o)
  })
  return hidden
}

/**
 * Make a loaded part wear the rocket's tuned material for its slot, so a flat
 * glTF part picks up the `MeshPhysicalMaterial` + IBL finish of the procedural
 * rocket. Skipped when the part declares `keepMaterial` (it has its own
 * textures) or when no material map / key is supplied.
 */
function applyPartMaterial(part: PartModule, meta: SlotMeta, materials?: PartMaterialMap): void {
  if (part.keepMaterial || !materials || !meta.materialKey) return
  const mat = materials[meta.materialKey]
  if (!mat) return
  part.group.traverse((o) => {
    const m = o as THREE.Mesh
    if (m.isMesh) {
      // Flat GLB body/nose parts can ship without TEXCOORD_0; restore the
      // procedural surface UVs so the existing panel/detail maps remain visible
      // after the async part swap.
      if ((meta.slot === 'body' || meta.slot === 'nose') && materialUsesUvMaps(mat)) {
        ensureCylindricalUvs(m)
      }
      m.material = mat
    }
  })
}

function materialUsesUvMaps(mat: THREE.Material): boolean {
  const mapped = mat as THREE.MeshStandardMaterial
  return Boolean(mapped.map || mapped.roughnessMap || mapped.normalMap || mapped.metalnessMap || mapped.aoMap)
}

function ensureCylindricalUvs(mesh: THREE.Mesh): void {
  const geom = mesh.geometry
  if (!geom || geom.getAttribute('uv')) return
  const pos = geom.getAttribute('position') as THREE.BufferAttribute | undefined
  if (!pos) return

  const box = new THREE.Box3().setFromBufferAttribute(pos)
  const height = box.max.y - box.min.y
  const uv = new Float32Array(pos.count * 2)
  for (let i = 0; i < pos.count; i++) {
    const x = pos.getX(i)
    const y = pos.getY(i)
    const z = pos.getZ(i)
    uv[i * 2] = Math.atan2(z, x) / (Math.PI * 2) + 0.5
    uv[i * 2 + 1] = height > 1e-6 ? (y - box.min.y) / height : 0
  }
  geom.setAttribute('uv', new THREE.BufferAttribute(uv, 2))
}

/** Scale + position a loaded part to fill its slot's target dimensions. */
function placePart(part: PartModule, meta: SlotMeta): void {
  // Prefer the contract's declared nominal size — it excludes raised detail
  // (bolt rings, stiffeners) so the silhouette scales true. Fall back to the
  // measured bounding box for parts that don't declare it (raw downloads).
  const bbox = nativeSize(part.group)
  const native = {
    axial: part.nativeAxial ?? bbox.axial,
    radial: part.nativeRadius ?? bbox.radial,
  }
  const g = part.group

  // Axial (Y) scale from the spec-driven length; radial (XZ) from the radius.
  const sy = meta.axialLength > 0 && native.axial > 1e-6 ? meta.axialLength / native.axial : 1
  const sxz = meta.radius > 0 && native.radial > 1e-6 ? meta.radius / native.radial : 1
  const authoredNoseUpsideDown = meta.slot === 'nose' && isNosePartUpsideDown(g)
  const sign = authoredNoseUpsideDown ? -1 : (meta.axialSign ?? 1)

  g.scale.set(sxz, sy * sign, sxz)
  const y = authoredNoseUpsideDown ? meta.axialBase + meta.axialLength : meta.axialBase
  g.position.set(0, y, 0)
  g.updateMatrixWorld(true)
}

function isNosePartUpsideDown(group: THREE.Group): boolean {
  group.updateMatrixWorld(true)
  const rootInv = new THREE.Matrix4().copy(group.matrixWorld).invert()
  const vertices: THREE.Vector3[] = []
  const p = new THREE.Vector3()
  group.traverse((o) => {
    const mesh = o as THREE.Mesh
    const pos = mesh.isMesh
      ? (mesh.geometry?.getAttribute('position') as THREE.BufferAttribute | undefined)
      : undefined
    if (!pos) return
    for (let i = 0; i < pos.count; i++) {
      p.fromBufferAttribute(pos, i).applyMatrix4(mesh.matrixWorld).applyMatrix4(rootInv)
      vertices.push(p.clone())
    }
  })
  if (vertices.length === 0) return false

  let minY = Infinity
  let maxY = -Infinity
  for (const v of vertices) {
    minY = Math.min(minY, v.y)
    maxY = Math.max(maxY, v.y)
  }
  const span = maxY - minY
  if (span <= 1e-6) return false
  const slice = span * 0.18
  let lowerR = 0
  let upperR = 0
  for (const v of vertices) {
    const r = Math.hypot(v.x, v.z)
    if (v.y <= minY + slice) lowerR = Math.max(lowerR, r)
    if (v.y >= maxY - slice) upperR = Math.max(upperR, r)
  }
  return upperR > lowerR * 1.25
}

/** Position a detail-overlay part at its local mount, scaled to the slot. The
 *  radial axis may be 'fixed' (greebles keep a constant cross-section); in that
 *  case meta.radius is the absolute target radius, not a body-diameter driver. */
function placeOverlay(part: PartModule, meta: SlotMeta): void {
  const bbox = nativeSize(part.group)
  const nativeAxial = part.nativeAxial ?? bbox.axial
  const nativeRadial = part.nativeRadius ?? bbox.radial
  const g = part.group
  const sy = meta.axialLength > 0 && nativeAxial > 1e-6 ? meta.axialLength / nativeAxial : 1
  // Overlay radial: keep the greeble's native cross-section unless the slot
  // explicitly drives it (radius > 0 → scale to it).
  const sxz = meta.radius > 0 && nativeRadial > 1e-6 ? meta.radius / nativeRadial : 1
  g.scale.set(sxz, sy, sxz)
  const [x, y, z] = meta.localOffset ?? [0, meta.axialBase, 0]
  g.position.set(x, y, z)
}

/** Native axial extent (Y span) + radial extent (max |x|,|z|) of a part group. */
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
 * Undo a prior enhancement: remove mounted parts, dispose them, and re-show the
 * procedural slot meshes. Safe to call when nothing was enhanced.
 */
export function revertParts(group: THREE.Group): void {
  const toRemove: PartModule[] = []
  group.traverse((o) => {
    const part = o.userData?.[ENHANCED_KEY] as PartModule | undefined
    if (part) {
      o.visible = true
      const hidden = o.userData?.[HIDDEN_BY_ENHANCEMENT_KEY] as THREE.Object3D[] | undefined
      hidden?.forEach((x) => { x.visible = true })
      delete o.userData[HIDDEN_BY_ENHANCEMENT_KEY]
      delete o.userData[ENHANCED_KEY]
      toRemove.push(part)
    }
  })
  for (const part of toRemove) {
    // Swaps mount on `group`; overlays mount on the tagged child — remove from
    // the actual parent either way.
    part.group.parent?.remove(part.group)
    disposePart(part)
  }
}
