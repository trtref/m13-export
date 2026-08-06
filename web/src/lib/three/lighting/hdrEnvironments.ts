/**
 * R-PBR.A2 — HDR environment loader + presets.
 *
 * Loads an `.hdr` equirectangular file (RGBE format) as the scene's
 * `environment` (PBR lighting) + optional `background`. Falls back to
 * the procedural `RoomEnvironment` if the asset is missing — so the
 * library works out-of-the-box without HDRIs.
 *
 * **Asset placement** (one-time download from Polyhaven, MIT-licensed):
 *
 *   web/public/envs/studio.hdr        ← studio.envmap (default)
 *   web/public/envs/outdoor.hdr       ← clear sky + ground
 *   web/public/envs/space.hdr         ← orbit (low ambient)
 *
 * Recommended sources:
 *   https://polyhaven.com/a/studio_small_03  (studio)
 *   https://polyhaven.com/a/kloppenheim_06    (outdoor)
 *   https://polyhaven.com/a/HDRI_Sky_Cloudy   (space alt)
 *
 * Once placed, every component that calls `applyEnvironment(scene, 'studio')`
 * picks them up. No re-bundle needed (Vite serves /envs/ from public/).
 *
 * J-R7.31.32 (2026-05-25) — two changes:
 *
 *   1. `RGBELoader` → `HDRLoader` migration (Three.js r180 deprecation).
 *      The loader is a drop-in replacement; `RGBELoader` was a thin
 *      `console.warn` wrapper around the same `HDRLoader` parse path.
 *
 *   2. `probeAssetExists()` HEAD-check before invoking the loader. The
 *      Vite SPA fallback returns `index.html` (HTTP 200, `text/html`)
 *      for any missing `/envs/*.hdr` URL — the loader then parses HTML
 *      as binary RGBE and throws "Bad File Format: bad initial token",
 *      caught by our error handler and surfaced as a `console.warn`.
 *      The HEAD probe converts the missing-asset path to a clean
 *      `console.info` skip + fallback (no parse-error noise), closing
 *      `MOCK_DEBT::page10-hdr-env-asset-missing`.
 *
 * @see https://threejs.org/docs/#examples/en/loaders/HDRLoader
 */
import * as THREE from 'three'
import { HDRLoader } from 'three/examples/jsm/loaders/HDRLoader.js'
import { RoomEnvironment } from 'three/examples/jsm/environments/RoomEnvironment.js'
import { probeAssetExists } from '@/lib/probeAsset'

// ---------------------------------------------------------------------------
// Presets
// ---------------------------------------------------------------------------

export type EnvironmentPreset = 'studio' | 'outdoor' | 'space' | 'room'

interface PresetSpec {
  /** URL relative to `web/public/`. `null` means use procedural fallback. */
  url: string | null
  /** Default ambient intensity multiplier — tone presets to taste. */
  intensity: number
  /** Whether this preset typically renders with a sky background. */
  background: boolean
}

const PRESETS: Record<EnvironmentPreset, PresetSpec> = {
  studio: { url: '/envs/studio.hdr', intensity: 1.0, background: false },
  outdoor: { url: '/envs/outdoor.hdr', intensity: 0.9, background: true },
  space: { url: '/envs/space.hdr', intensity: 0.4, background: true },
  // Procedural — always available, no HDR needed.
  room: { url: null, intensity: 1.0, background: false },
}

export interface ApplyEnvironmentResult {
  /** Final environment texture installed on the scene. */
  texture: THREE.Texture
  /** True iff this preset's HDR was successfully loaded; false on fallback. */
  hdrLoaded: boolean
  /** Cleanup callback — call before discarding the scene to free GPU memory. */
  dispose: () => void
}

// ---------------------------------------------------------------------------
// Application
// ---------------------------------------------------------------------------

/**
 * Apply an HDR environment to `scene.environment` (and optionally
 * `scene.background`). Returns a result with cleanup metadata.
 *
 * If the HDR file is missing (404 or unsupported preset), falls back
 * to `RoomEnvironment` so the scene still renders correctly.
 *
 * @param scene  Target Three.js scene.
 * @param preset One of: 'studio', 'outdoor', 'space', 'room'.
 * @param renderer Required for PMREMGenerator + RoomEnvironment fallback.
 * @param opts.applyBackground When true, also sets `scene.background`.
 *                              Defaults to the preset's `background` value.
 */
export async function applyEnvironment(
  scene: THREE.Scene,
  preset: EnvironmentPreset,
  renderer: THREE.WebGLRenderer,
  opts: { applyBackground?: boolean } = {},
): Promise<ApplyEnvironmentResult> {
  const spec = PRESETS[preset]
  if (!spec) {
    throw new Error(`unknown environment preset: ${preset}`)
  }

  const pmrem = new THREE.PMREMGenerator(renderer)
  pmrem.compileEquirectangularShader()

  let envTexture: THREE.Texture | null = null
  let hdrLoaded = false
  const ownedTextures: THREE.Texture[] = []

  // Try HDR first (when configured). HEAD-probe first to avoid the
  // Vite-SPA-fallback parse-error path (J-R7.31.32) — if the asset
  // isn't there we log a clean `info` and fall through.
  if (spec.url !== null) {
    const available = await probeAssetExists(spec.url)
    if (!available) {
       
      console.info(
        `[hdrEnvironments] ${spec.url} not present; using procedural RoomEnvironment.`,
      )
    } else {
      try {
        const equi = await loadEquirect(spec.url)
        const target = pmrem.fromEquirectangular(equi)
        envTexture = target.texture
        ownedTextures.push(equi, target.texture)
        hdrLoaded = true
      } catch (err) {
        // The HEAD passed but the parse failed — this is a real
        // problem (corrupt HDR, wrong format), keep it loud.
         
        console.warn(
          `[hdrEnvironments] failed to parse ${spec.url}; falling back to RoomEnvironment.`,
          err,
        )
      }
    }
  }

  // Fallback: procedural studio.
  if (envTexture === null) {
    const roomTarget = pmrem.fromScene(new RoomEnvironment(), 0.04)
    envTexture = roomTarget.texture
    ownedTextures.push(roomTarget.texture)
  }

  scene.environment = envTexture
  if (opts.applyBackground ?? spec.background) {
    scene.background = envTexture
  }

  pmrem.dispose()

  return {
    texture: envTexture,
    hdrLoaded,
    dispose: () => {
      for (const t of ownedTextures) {
        try {
          t.dispose()
        } catch {
          /* tolerate already-disposed */
        }
      }
      if (scene.environment === envTexture) scene.environment = null
      if (scene.background === envTexture) scene.background = null
    },
  }
}

// ---------------------------------------------------------------------------
// Internals
// ---------------------------------------------------------------------------

/** Load an .hdr equirectangular as a Promise. */
function loadEquirect(url: string): Promise<THREE.DataTexture> {
  return new Promise((resolve, reject) => {
    const loader = new HDRLoader()
    loader.load(
      url,
      (texture) => {
        texture.mapping = THREE.EquirectangularReflectionMapping
        resolve(texture)
      },
      undefined,
      (err) => reject(err),
    )
  })
}

// `probeAssetExists` now lives in `@/lib/probeAsset` (Rule #23) so the GLB
// loader in composers/buildRocket.ts reuses the same range-GET probe.

// ---------------------------------------------------------------------------
// Listing helpers (for UI dropdowns)
// ---------------------------------------------------------------------------

/** Return the list of available presets for UI selectors. */
export function listEnvironmentPresets(): EnvironmentPreset[] {
  return Object.keys(PRESETS) as EnvironmentPreset[]
}

/** Read the (immutable) spec for a preset. Used by tests + selectors. */
export function getPresetSpec(preset: EnvironmentPreset): Readonly<PresetSpec> {
  const spec = PRESETS[preset]
  if (!spec) throw new Error(`unknown environment preset: ${preset}`)
  return spec
}
