/**
 * R-PBR.A1 — Canonical PBR material library for rockets.
 *
 * Centralises every Three.js `MeshPhysicalMaterial` we use across
 * Rocket Composer, Hardware Twin, and Cinema panes. The same surface
 * archetype always renders the same way so design previews and live
 * twins are visually consistent.
 *
 * Each archetype is a **factory** rather than a singleton — the caller
 * gets a fresh material per call so disposal is straightforward and
 * scenes can override per-instance properties without bleeding into
 * other scenes.
 *
 * Physically plausible values (cross-referenced with Disney BRDF
 * defaults + Substance Designer material library):
 *
 *   Material      | metalness | roughness | clearcoat
 *   -----------------------------------------------------
 *   aluminum      | 0.95      | 0.35      | 0.0
 *   brushed_steel | 0.92      | 0.42      | 0.0
 *   carbon_fiber  | 0.05      | 0.55      | 0.6  (woven sheen)
 *   ceramic       | 0.02      | 0.85      | 0.0
 *   olive_drab    | 0.18      | 0.82      | 0.15 (mil-spec paint)
 *   white_paint   | 0.04      | 0.30      | 0.4  (glossy auto-paint)
 *   nozzle_inco   | 0.55      | 0.62      | 0.0  (oxidised inconel)
 *
 * @see https://blog.selfshadow.com/publications/s2015-shading-course/burley/s2015_pbs_disney_bsdf_notes.pdf
 */
import * as THREE from 'three'

// ---------------------------------------------------------------------------
// Archetypes
// ---------------------------------------------------------------------------

export type MaterialArchetype =
  | 'aluminum'
  | 'brushed_steel'
  | 'carbon_fiber'
  | 'ceramic'
  | 'olive_drab'
  | 'white_paint'
  | 'nozzle_inco'

/** Optional overrides — caller can tweak any individual property. */
export interface MaterialOptions {
  color?: THREE.ColorRepresentation
  emissive?: THREE.ColorRepresentation
  emissiveIntensity?: number
  /** Override metalness in [0..1] (Disney BRDF). */
  metalness?: number
  /** Override base roughness in [0..1]. */
  roughness?: number
  /** Override clearcoat in [0..1]. */
  clearcoat?: number
  /** Override clearcoat roughness in [0..1]. */
  clearcoatRoughness?: number
  /** When true, mark `material.userData.archetype = name` for debugging. */
  tag?: boolean
}

// ---------------------------------------------------------------------------
// Factory
// ---------------------------------------------------------------------------

/**
 * Build a fresh `MeshPhysicalMaterial` for the given archetype.
 *
 * Caller owns disposal. Override defaults via `opts` (color / emissive
 * tweaks for highlights). Defaults are physically grounded — don't
 * randomly bump metalness above 0.95 or roughness above 0.95 unless
 * you know what you're doing.
 */
export function createPBR(
  archetype: MaterialArchetype,
  opts: MaterialOptions = {},
): THREE.MeshPhysicalMaterial {
  const factory = ARCHETYPE_FACTORY[archetype]
  if (!factory) {
    throw new Error(`unknown material archetype: ${archetype}`)
  }
  const mat = factory()
  if (opts.color !== undefined) mat.color.set(opts.color)
  if (opts.emissive !== undefined) mat.emissive.set(opts.emissive)
  if (opts.emissiveIntensity !== undefined) {
    mat.emissiveIntensity = opts.emissiveIntensity
  }
  if (opts.metalness !== undefined) mat.metalness = opts.metalness
  if (opts.roughness !== undefined) mat.roughness = opts.roughness
  if (opts.clearcoat !== undefined) mat.clearcoat = opts.clearcoat
  if (opts.clearcoatRoughness !== undefined) {
    mat.clearcoatRoughness = opts.clearcoatRoughness
  }
  if (opts.tag !== false) {
    ;(mat.userData as Record<string, unknown>).archetype = archetype
  }
  return mat
}

// ---------------------------------------------------------------------------
// Per-archetype factories
// ---------------------------------------------------------------------------

const ARCHETYPE_FACTORY: Record<MaterialArchetype, () => THREE.MeshPhysicalMaterial> = {
  aluminum: () =>
    new THREE.MeshPhysicalMaterial({
      color: 0x8b9097,
      metalness: 0.95,
      roughness: 0.35,
      clearcoat: 0.0,
    }),

  brushed_steel: () =>
    new THREE.MeshPhysicalMaterial({
      color: 0x6e6f73,
      metalness: 0.92,
      roughness: 0.42,
      clearcoat: 0.0,
    }),

  carbon_fiber: () =>
    new THREE.MeshPhysicalMaterial({
      color: 0x1a1d24,
      metalness: 0.05,
      roughness: 0.55,
      clearcoat: 0.6,
      clearcoatRoughness: 0.3,
    }),

  ceramic: () =>
    new THREE.MeshPhysicalMaterial({
      color: 0xe8e0d0,
      metalness: 0.02,
      roughness: 0.85,
      clearcoat: 0.0,
    }),

  olive_drab: () =>
    new THREE.MeshPhysicalMaterial({
      color: 0x4a5240,
      metalness: 0.18,
      roughness: 0.82,
      clearcoat: 0.15,
      clearcoatRoughness: 0.7,
    }),

  white_paint: () =>
    new THREE.MeshPhysicalMaterial({
      color: 0xeef0f3,
      metalness: 0.04,
      roughness: 0.30,
      clearcoat: 0.4,
      clearcoatRoughness: 0.2,
    }),

  nozzle_inco: () =>
    new THREE.MeshPhysicalMaterial({
      color: 0x2a2620,
      metalness: 0.55,
      roughness: 0.62,
      clearcoat: 0.0,
      emissive: 0x000000,
    }),
}

// ---------------------------------------------------------------------------
// Reusable named slots for `buildRocket.ts`-style consumers
// ---------------------------------------------------------------------------

export interface RocketMaterialSet {
  body: THREE.MeshPhysicalMaterial
  accent: THREE.MeshPhysicalMaterial
  dark: THREE.MeshPhysicalMaterial
  noseTip: THREE.MeshPhysicalMaterial
}

/**
 * Default 4-slot palette: aluminum body, sky-glow accent ring, dark
 * inco nozzle, polished aluminum nose tip. Mirrors the legacy
 * `defaultRocketMaterials()` defaults from `composers/buildRocket.ts`
 * but routed through the canonical archetypes so updates propagate.
 */
export function defaultRocketMaterialSet(): RocketMaterialSet {
  return {
    body: createPBR('aluminum', { color: 0xd4dde8 }),
    accent: createPBR('aluminum', {
      color: 0x4fb8d6,
      emissive: 0x4fb8d6,
      emissiveIntensity: 0.85,
    }),
    dark: createPBR('nozzle_inco', { color: 0x141821 }),
    noseTip: createPBR('aluminum', { color: 0xeef2f8 }),
  }
}

/**
 * Olive-drab tactical palette (Qabthah-class). Same slot names as
 * `defaultRocketMaterialSet` so the consumer can swap palettes by
 * function reference without touching the build code.
 */
export function tacticalODGreenMaterialSet(): RocketMaterialSet {
  return {
    body: createPBR('olive_drab'),
    accent: createPBR('olive_drab'),
    dark: createPBR('nozzle_inco', { color: 0x1d1f1c }),
    noseTip: createPBR('olive_drab', { color: 0x383c30 }),
  }
}

/**
 * FGM-148 Javelin reference finish — dark gunmetal launch-tube body with
 * polished brass-gold accent bands (separation joint + control surface
 * ring). Same slot names as the other palettes so the consumer can swap
 * by function reference.
 */
export function javelinMaterialSet(): RocketMaterialSet {
  return {
    body: createPBR('aluminum', {
      color: 0x3a3d40,
      metalness: 0.55,
      roughness: 0.65,
    }),
    accent: createPBR('aluminum', {
      color: 0xc9a14a,
      metalness: 0.85,
      roughness: 0.35,
    }),
    dark: createPBR('nozzle_inco', { color: 0x111114 }),
    noseTip: createPBR('aluminum', {
      color: 0x2b2d2f,
      metalness: 0.45,
      roughness: 0.55,
    }),
  }
}

// ---------------------------------------------------------------------------
// J-PARTS.S8 — procedural surface detail (panel lines + edge wear)
// ---------------------------------------------------------------------------

import {
  sharedPanelDetail,
  type PanelDetailMaps,
} from './proceduralDetail'

interface PanelDetailApplyOptions {
  albedo?: boolean
  normal?: boolean
  normalScale?: number
}

/**
 * Attach the shared skin-detail + edge-wear maps to a single material. The maps
 * are shared singletons — one GPU upload referenced by every decorated surface
 * (the VRAM win, S8), so `repeat` is baked once on the shared texture and not
 * mutated per material here. Maps only affect surface SHADING (albedo / rough /
 * normal) — never geometry — so the silhouette the physics reads is untouched
 * (Rule #85: detail only, never shape). Idempotent + null-safe.
 */
export function applyPanelDetail(
  mat: THREE.MeshPhysicalMaterial,
  maps: PanelDetailMaps = sharedPanelDetail(),
  opts: PanelDetailApplyOptions = {},
): void {
  const useAlbedo = opts.albedo ?? true
  const useNormal = opts.normal ?? true
  const normalScale = opts.normalScale ?? 0.42
  // Keep albedo subtle and let roughness/normal do most of the close-up work:
  // a realistic missile skin catches light; it should not look painted with
  // dark tile grout.
  mat.map = useAlbedo ? maps.colorMap : null
  mat.roughnessMap = maps.roughnessMap
  mat.normalMap = useNormal ? maps.normalMap : null
  mat.normalScale = new THREE.Vector2(useNormal ? normalScale : 0, useNormal ? normalScale : 0)
  mat.needsUpdate = true
}

/**
 * Decorate a whole 4-slot rocket palette with procedural skin detail.
 * This is the S8 default-on path: PBR + detail is the standard look, with the
 * flat (mapless) materials surviving as the fallback when detail is disabled.
 * Returns the same set (mutated in place) for chaining.
 */
export function decorateRocketMaterialSet(set: RocketMaterialSet): RocketMaterialSet {
  const maps = sharedPanelDetail()
  for (const key of Object.keys(set) as (keyof RocketMaterialSet)[]) {
    if (key === 'dark') {
      // Nozzle / motor-case materials should read as oxidised hardware, not
      // painted body skin. Drop all skin maps so dark hardware avoids striping.
      set[key].map = null
      set[key].roughnessMap = null
      set[key].normalMap = null
      set[key].normalScale = new THREE.Vector2(0, 0)
      set[key].needsUpdate = true
    } else {
      applyPanelDetail(set[key], maps)
    }
  }
  return set
}

// ---------------------------------------------------------------------------
// Helpers
// ---------------------------------------------------------------------------

/**
 * Dispose every material in a set. Three.js requires explicit dispose
 * calls for `MeshPhysicalMaterial` — leaking these eats GPU memory.
 */
export function disposeRocketMaterialSet(set: RocketMaterialSet): void {
  for (const key of Object.keys(set) as (keyof RocketMaterialSet)[]) {
    set[key]?.dispose?.()
  }
}

/** Read the archetype tag set by `createPBR({tag: true})`. */
export function archetypeOf(mat: THREE.Material): MaterialArchetype | null {
  const tag = (mat.userData as Record<string, unknown>)?.archetype
  return typeof tag === 'string' ? (tag as MaterialArchetype) : null
}
