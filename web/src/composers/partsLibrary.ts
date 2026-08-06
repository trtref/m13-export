// SPDX-License-Identifier: Apache-2.0
// web/src/composers/partsLibrary.ts
//
// J-PARTS.S1 — Parametric Parts Library foundation
// (see PARAMETRIC_PARTS_LIBRARY_PLAN.md §3, §5).
//
// The kitbash parts library: reusable, detail-rich part *modules* (GLB) that
// `buildRocket` assembles + scales from `RocketSpec` at runtime, instead of raw
// flat primitives. This module is the LOADER + CONTRACT only — it does not yet
// wire into `buildRocket`'s slots (that lands per-archetype in S3+).
//
// Contract (the part "knows how to be placed"):
//   * mountPoints  — named anchors so the assembler snaps the part to the body.
//   * scaleAxes    — which axis stretches with which spec field, which stay
//                    rigid (so baked bolts/bevels don't smear).
//   * detailScale  — keeps baked detail at a constant physical size under scale.
//   * partClass    — 'pure-scale' (safe to scale a baked mesh) vs
//                    'shape-parametric' (silhouette must come from spec; the GLB
//                    only supplies detail/material — see plan §1.3).
//
// Load-or-fallback (Rule #36): a missing / unreadable part resolves to `null`
// so the caller keeps the procedural primitive. With no parts shipped (CI +
// today) every `loadPart` returns null and the render is byte-identical to the
// pre-parts procedural baseline. Mirrors the proven `loadRocketModel` pattern
// (shared `probeAssetExists` range-GET probe, Rule #23).

import * as THREE from 'three'
import { GLTFLoader } from 'three/examples/jsm/loaders/GLTFLoader.js'
import { probeAssetExists } from '@/lib/probeAsset'

// ---------------------------------------------------------------------------
// Contract types (plan §3)
// ---------------------------------------------------------------------------

/** The six part families, matching `buildRocket`'s assembly slots (plan §2). */
export type PartCategory =
  | 'nosecones'
  | 'bodies'
  | 'fins'
  | 'nozzles'
  | 'greebles'
  | 'special'

/**
 * Compatibility class (plan §1.3 — the crux of Rule #85 safety):
 *   * 'pure-scale'       — shape fixed by ≤2 axes; scaling a baked mesh matches
 *                          the spec exactly (bodies, nozzles, bands, greebles).
 *   * 'shape-parametric' — shape carries aerodynamic meaning a fixed mesh cannot
 *                          honor under mere scaling; the silhouette MUST come
 *                          from the spec shaper, the GLB only supplies detail
 *                          (fins, wings, nose fineness).
 */
export type PartClass = 'pure-scale' | 'shape-parametric'

/** Which spec dimension drives an axis, or `'fixed'` to stay rigid under scale. */
export type AxisDriver = 'length' | 'diameter' | 'span' | 'chord' | 'fixed'

export interface MountPoint {
  /** Anchor name, e.g. 'top', 'bottom', 'radialBase'. */
  name: string
  /** Local-space position in metres (pre-scale). */
  position: [number, number, number]
}

export interface ScaleAxes {
  /** Axial (Y) driver — typically 'length'. */
  y: AxisDriver
  /** Radial (X/Z) driver — typically 'diameter'. */
  xz: AxisDriver
}

/** Contract metadata sidecar (`part.json`) accompanying each `model.glb`. */
export interface PartContract {
  partClass: PartClass
  mountPoints: MountPoint[]
  scaleAxes: ScaleAxes
  /** Constant physical size (m) baked detail represents; used to counter-scale. */
  detailScale: number
  /**
   * Declared nominal axial extent (m) — the silhouette length BEFORE any
   * raised detail (bolt rings / stiffeners). The enhancer scales by this rather
   * than the bounding box so proud greebles don't shrink the part. Optional;
   * falls back to the measured bbox when absent (e.g. raw downloads).
   */
  nativeAxial?: number
  /** Declared nominal radius (m), as `nativeAxial` but for the XZ scale. */
  nativeRadius?: number
  /**
   * Keep the part's own embedded material instead of adopting the rocket's
   * tuned `MeshPhysicalMaterial`. Default false: our generated parts ship flat
   * glTF materials and look best wearing the rocket's PBR finish (+ IBL). Set
   * true for a downloaded part that brings its own albedo/normal/ORM textures.
   */
  keepMaterial?: boolean
  /**
   * Optional import transform for THIRD-PARTY / downloaded parts (plan §3.1).
   * A raw CC0/CC-BY GLB may be Z-up, in cm/inches, pivoted arbitrarily. These
   * bake a one-time normalization so the part matches the library convention
   * (Y-up, nose/axis along +Y, metres, base mount at the origin). Our own
   * generated parts ship normalized and omit this (identity).
   */
  import?: PartImportTransform
}

/** One-time normalization applied to a downloaded part at load (plan §3.1). */
export interface PartImportTransform {
  /** Degrees to rotate about X/Y/Z (applied in that order) to reach Y-up. */
  rotateDeg?: [number, number, number]
  /** Uniform scale to metres (e.g. 0.01 for a cm-authored asset). */
  scale?: number
  /** Recenter so the part is axis-centred (X/Z) with its base at y=0. */
  recenter?: boolean
}

/** A loaded, ready-to-assemble part. */
export interface PartModule extends PartContract {
  category: PartCategory
  id: string
  /** The part's Object3D tree (already normalized + PBR materials embedded). */
  group: THREE.Group
}

// ---------------------------------------------------------------------------
// Defaults — used when a part ships no `part.json` (keeps loading lenient)
// ---------------------------------------------------------------------------

/** Conservative contract: pure-scale body-like, axial along Y, radial along XZ. */
export function defaultContract(): PartContract {
  return {
    partClass: 'pure-scale',
    mountPoints: [
      { name: 'bottom', position: [0, 0, 0] },
      { name: 'top', position: [0, 1, 0] },
    ],
    scaleAxes: { y: 'length', xz: 'diameter' },
    detailScale: 1,
  }
}

// ---------------------------------------------------------------------------
// Loader
// ---------------------------------------------------------------------------

const _loader = new GLTFLoader()
const _cache = new Map<string, THREE.Group>()

function partUrl(category: PartCategory, id: string): string {
  return `/data/parts/${category}/${id}/model.glb`
}
function contractUrl(category: PartCategory, id: string): string {
  return `/data/parts/${category}/${id}/part.json`
}

/**
 * Load a part module, or `null` when the asset is absent / unreadable so the
 * caller falls back to its procedural primitive (Rule #36). Never throws.
 *
 * @param category  Part family (matches the on-disk folder).
 * @param id        Part id (folder name).
 * @param signal    Optional AbortSignal — bail cleanly on unmount.
 */
export async function loadPart(
  category: PartCategory,
  id: string,
  signal?: AbortSignal,
): Promise<PartModule | null> {
  const key = `${category}/${id}`
  const cached = _cache.get(key)
  if (cached) {
    return finalize(cached.clone(), category, id, await loadContract(category, id, signal))
  }

  try {
    if (signal?.aborted) return null
    // Range-GET probe first (shared helper) — a missing part is the common
    // case and must be a clean null, not a loader parse error.
    if (!(await probeAssetExists(partUrl(category, id)))) return null
    if (signal?.aborted) return null

    const gltf = await new Promise<{ scene: THREE.Group }>((resolve, reject) => {
      _loader.load(partUrl(category, id), resolve as never, undefined, reject)
    })
    if (signal?.aborted) return null

    const root = gltf.scene
    _cache.set(key, root.clone())
    return finalize(root, category, id, await loadContract(category, id, signal))
  } catch {
    return null // missing / corrupt / aborted ⇒ procedural fallback
  }
}

/** Fetch the `part.json` sidecar, or defaults when absent (lenient). */
async function loadContract(
  category: PartCategory,
  id: string,
  signal?: AbortSignal,
): Promise<PartContract> {
  try {
    if (!(await probeAssetExists(contractUrl(category, id)))) return defaultContract()
    const resp = await fetch(contractUrl(category, id), { signal })
    if (!resp.ok) return defaultContract()
    const raw = (await resp.json()) as Partial<PartContract>
    const d = defaultContract()
    const pos = (v: unknown): number | undefined =>
      typeof v === 'number' && Number.isFinite(v) && v > 0 ? v : undefined
    return {
      partClass: raw.partClass ?? d.partClass,
      mountPoints: Array.isArray(raw.mountPoints) ? raw.mountPoints : d.mountPoints,
      scaleAxes: raw.scaleAxes ?? d.scaleAxes,
      detailScale:
        typeof raw.detailScale === 'number' && Number.isFinite(raw.detailScale)
          ? raw.detailScale
          : d.detailScale,
      nativeAxial: pos(raw.nativeAxial),
      nativeRadius: pos(raw.nativeRadius),
      keepMaterial: raw.keepMaterial === true,
      import: parseImport(raw.import),
    }
  } catch {
    return defaultContract()
  }
}

/** Validate the optional import transform, dropping malformed fields. */
function parseImport(raw: unknown): PartImportTransform | undefined {
  if (!raw || typeof raw !== 'object') return undefined
  const r = raw as Record<string, unknown>
  const out: PartImportTransform = {}
  if (
    Array.isArray(r.rotateDeg) &&
    r.rotateDeg.length === 3 &&
    r.rotateDeg.every((n) => typeof n === 'number' && Number.isFinite(n))
  ) {
    out.rotateDeg = r.rotateDeg as [number, number, number]
  }
  if (typeof r.scale === 'number' && Number.isFinite(r.scale) && r.scale > 0) {
    out.scale = r.scale
  }
  if (typeof r.recenter === 'boolean') out.recenter = r.recenter
  return out.rotateDeg || out.scale !== undefined || out.recenter ? out : undefined
}

/**
 * Bake the import normalization (plan §3.1) into a wrapper so the enhancer's
 * later scale/position (applied to the wrapper) composes cleanly on top. A part
 * with no import transform is returned unwrapped (byte-identical to before).
 */
function normalize(scene: THREE.Group, imp?: PartImportTransform): THREE.Group {
  if (!imp) return scene
  if (imp.rotateDeg) {
    const [x, y, z] = imp.rotateDeg
    const d = Math.PI / 180
    scene.rotation.set(x * d, y * d, z * d)
  }
  if (imp.scale !== undefined) scene.scale.setScalar(imp.scale)
  scene.updateMatrixWorld(true)
  if (imp.recenter) {
    const box = new THREE.Box3().setFromObject(scene)
    if (isFinite(box.min.y) && isFinite(box.max.y)) {
      const cx = (box.min.x + box.max.x) / 2
      const cz = (box.min.z + box.max.z) / 2
      // Shift so the part is axis-centred (X/Z) with its base at y=0.
      scene.position.set(scene.position.x - cx, scene.position.y - box.min.y, scene.position.z - cz)
    }
  }
  const wrapper = new THREE.Group()
  wrapper.add(scene)
  wrapper.updateMatrixWorld(true)
  return wrapper
}

function finalize(
  group: THREE.Group,
  category: PartCategory,
  id: string,
  contract: PartContract,
): PartModule {
  return { group: normalize(group, contract.import), category, id, ...contract }
}

/** Free a loaded part's GPU resources (geometries + materials). */
export function disposePart(part: PartModule): void {
  part.group.traverse((o) => {
    const m = o as THREE.Mesh
    if (m.isMesh) {
      m.geometry?.dispose?.()
      const mat = m.material as THREE.Material | THREE.Material[] | undefined
      if (Array.isArray(mat)) mat.forEach((x) => x.dispose?.())
      else mat?.dispose?.()
    }
  })
}

/** Test/diagnostic hook — clear the module clone cache. */
export function _clearPartCache(): void {
  _cache.clear()
}

/** Test hooks for the download-normalization path (plan §3.1). */
export const _normalizeForTest = normalize
export const _parseImportForTest = parseImport
