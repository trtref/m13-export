// SPDX-License-Identifier: Apache-2.0
// web/src/composers/launcherPartsLibrary.ts
//
// J-LPL Phase 1 — Launcher Parametric Parts Library foundation.
// Mirrors `partsLibrary.ts` (rocket) for the launcher subsystem so
// `buildLauncher` can progressively enhance its Level-1 procedural
// primitives with kitbash Level-2 hard-surface GLB parts authored under
// `web/blender/launchers/<archetype>/`.
//
// Contract (the part "knows how to be placed"):
//   * mountPoints   — named anchors so the assembler snaps the part to the
//                     launcher chassis at fixed local-frame positions
//                     (e.g. `rail_tail`, `bore_mouth`, `pad_origin`).
//   * scaleAxes     — which axis stretches with which spec field (rail
//                     length / tube bore / silo depth), which stay rigid
//                     (so baked bolts/bands/panels don't smear).
//   * detailScale   — keeps baked detail at a constant physical size
//                     under scale.
//   * partClass     — 'pure-scale' (≤2 axes; safe to bake) vs
//                     'shape-parametric' (silhouette must come from spec).
//
// Load-or-fallback (Rule #36): a missing / unreadable part resolves to
// `null` so the caller keeps the procedural primitive from `buildLauncher`.
// With no parts shipped (today + CI) every `loadLauncherPart` returns
// null and the render stays byte-identical to the pre-parts procedural
// baseline. Mirrors `loadPart` from `partsLibrary.ts` (Rule #23 — same
// `probeAssetExists` shared helper).

import * as THREE from 'three'
import { GLTFLoader } from 'three/examples/jsm/loaders/GLTFLoader.js'

import { probeAssetExists } from '@/lib/probeAsset'

import type { LauncherPartCategory, LauncherPartClass } from './launcherPartsManifest'

// ---------------------------------------------------------------------------
// Defaults — used when a part ships no `part.json` (keeps loading lenient)
// ---------------------------------------------------------------------------

export interface LauncherMountPoint {
  /** Anchor name, e.g. 'pad_origin', 'rail_tail', 'bore_mouth'. */
  name: string
  /** Local-space position in metres (pre-scale). */
  position: [number, number, number]
}

/** Which spec dimension drives an axis, or `'fixed'` to stay rigid under scale. */
export type LauncherAxisDriver =
  | 'rail_length'
  | 'tube_length'
  | 'bore_diameter'
  | 'silo_depth'
  | 'tower_height'
  | 'erector_length'
  | 'fixed'

export interface LauncherScaleAxes {
  /** Axial (Y) driver — typically a length-class dimension. */
  y: LauncherAxisDriver
  /** Radial (X/Z) driver — typically a bore/diameter-class dimension. */
  xz: LauncherAxisDriver
}

/** Contract metadata sidecar (`part.json`) accompanying each `model.glb`. */
export interface LauncherPartContract {
  partClass: LauncherPartClass
  mountPoints: LauncherMountPoint[]
  scaleAxes: LauncherScaleAxes
  /** Constant physical size (m) baked detail represents; used to counter-scale. */
  detailScale: number
  /**
   * Declared nominal axial extent (m) — the silhouette length BEFORE any
   * raised detail (bolt rings / stiffeners). The enhancer scales by this
   * rather than the bounding box so proud greebles don't shrink the part.
   * Optional; falls back to the measured bbox when absent.
   */
  nativeAxial?: number
  /** Declared nominal radius (m), as `nativeAxial` but for the XZ scale. */
  nativeRadius?: number
  /**
   * Keep the part's own embedded material instead of adopting the
   * launcher's archetype palette. Default false — our generated launcher
   * parts ship flat glTF materials and look best wearing the tactical /
   * gantry / aircraft palette per `launcherMaterials.ts`.
   */
  keepMaterial?: boolean
  /** Optional import transform for THIRD-PARTY / downloaded launcher parts. */
  import?: LauncherPartImportTransform
}

/** One-time normalization applied to a downloaded part at load. */
export interface LauncherPartImportTransform {
  /** Degrees to rotate about X/Y/Z (applied in that order) to reach Y-up. */
  rotateDeg?: [number, number, number]
  /** Uniform scale to metres (e.g. 0.01 for a cm-authored asset). */
  scale?: number
  /** Recenter so the part is axis-centred (X/Z) with its base at y=0. */
  recenter?: boolean
}

/** A loaded, ready-to-assemble launcher part. */
export interface LauncherPartModule extends LauncherPartContract {
  category: LauncherPartCategory
  id: string
  /** The part's Object3D tree (normalized + palette materials embedded). */
  group: THREE.Group
}

/** Conservative contract: pure-scale rail-like, axial along Y. */
export function defaultLauncherContract(): LauncherPartContract {
  return {
    partClass: 'pure-scale',
    mountPoints: [
      { name: 'pad_origin', position: [0, 0, 0] },
      { name: 'top', position: [0, 1, 0] },
    ],
    scaleAxes: { y: 'rail_length', xz: 'bore_diameter' },
    detailScale: 1,
  }
}

// ---------------------------------------------------------------------------
// Loader
// ---------------------------------------------------------------------------

const _loader = new GLTFLoader()
const _cache = new Map<string, THREE.Group>()

function partUrl(category: LauncherPartCategory, id: string): string {
  return `/data/launchers/${category}/${id}/model.glb`
}
function contractUrl(category: LauncherPartCategory, id: string): string {
  return `/data/launchers/${category}/${id}/part.json`
}

/**
 * Load a launcher part module, or `null` when the asset is absent /
 * unreadable so the caller falls back to its procedural primitive
 * (Rule #36 graceful degrade). Never throws.
 *
 * @param category  Part family (matches the on-disk folder under
 *                  `web/public/data/launchers/`).
 * @param id        Part id (folder name).
 * @param signal    Optional AbortSignal — bail cleanly on unmount.
 */
export async function loadLauncherPart(
  category: LauncherPartCategory,
  id: string,
  signal?: AbortSignal,
): Promise<LauncherPartModule | null> {
  const key = `${category}/${id}`
  const cached = _cache.get(key)
  if (cached) {
    return finalize(
      cached.clone(),
      category,
      id,
      await loadContract(category, id, signal),
    )
  }

  try {
    if (signal?.aborted) return null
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
    return null
  }
}

async function loadContract(
  category: LauncherPartCategory,
  id: string,
  signal?: AbortSignal,
): Promise<LauncherPartContract> {
  try {
    if (!(await probeAssetExists(contractUrl(category, id)))) {
      return defaultLauncherContract()
    }
    const resp = await fetch(contractUrl(category, id), { signal })
    if (!resp.ok) return defaultLauncherContract()
    const raw = (await resp.json()) as Partial<LauncherPartContract>
    const d = defaultLauncherContract()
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
    return defaultLauncherContract()
  }
}

function parseImport(raw: unknown): LauncherPartImportTransform | undefined {
  if (!raw || typeof raw !== 'object') return undefined
  const r = raw as Record<string, unknown>
  const out: LauncherPartImportTransform = {}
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

function normalize(
  scene: THREE.Group,
  imp?: LauncherPartImportTransform,
): THREE.Group {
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
      scene.position.set(
        scene.position.x - cx,
        scene.position.y - box.min.y,
        scene.position.z - cz,
      )
    }
  }
  const wrapper = new THREE.Group()
  wrapper.add(scene)
  wrapper.updateMatrixWorld(true)
  return wrapper
}

function finalize(
  group: THREE.Group,
  category: LauncherPartCategory,
  id: string,
  contract: LauncherPartContract,
): LauncherPartModule {
  return { group: normalize(group, contract.import), category, id, ...contract }
}

/** Free a loaded part's GPU resources (geometries + materials). */
export function disposeLauncherPart(part: LauncherPartModule): void {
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
export function _clearLauncherPartCache(): void {
  _cache.clear()
}

/** Test hooks for the normalization + import-parser branches. */
export const _normalizeForTest = normalize
export const _parseImportForTest = parseImport
