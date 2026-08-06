/**
 * J-PARTS.S8 — procedural surface detail (panel lines + edge wear).
 *
 * Raises the rocket from flat-shaded primitives toward Level-2 hard-surface by
 * overlaying subtle **station seams**, **skin-joint seams**, **micro scratches**,
 * and **edge wear** as shared `DataTexture` maps (albedo + roughness + tangent-
 * space normal). No external texture files, no Blender, no canvas/`document` —
 * the maps are built from deterministic integer hashes so they are byte-
 * identical across runs (Rule #20) and work headless in CI (`DataTexture` is
 * pure JS).
 *
 * The maps are SHARED singletons (`sharedPanelDetail()`): one upload, referenced
 * by every rocket material — the "shared PBR sets per surface" the parts plan
 * calls for, and the cheapest path for the VRAM budget. Because they are shared
 * and persistent they are intentionally NOT disposed per-rocket.
 */
import * as THREE from 'three'

export interface PanelDetailOptions {
  /** Texture resolution (power of two). Default 256. */
  size?: number
  /** Approximate station-seam spacing in texels. Default 42. */
  panelPx?: number
  /** Seam half-width in texels. Default 0.95. */
  grooveWidthPx?: number
  /** Edge-wear / scratch PRNG seed (determinism). Default 0x5eed. */
  wearSeed?: number
  /** Edge-wear strength in [0..1] — how much the wear noise roughens. Default 0.18. */
  wearAmount?: number
  /** Normal-map slope strength. Default 1.35. */
  normalStrength?: number
}

export interface PanelDetailMaps {
  /**
   * Albedo (base-colour) multiplier — white on panel faces, DARKER in the
   * grooves + bolt dimples. This is the clearest visible cue for panel lines on
   * matte paint, where a roughness/normal change alone barely registers. SRGB.
   */
  colorMap: THREE.DataTexture
  /** Greyscale roughness modulation (grooves + wear read rougher). */
  roughnessMap: THREE.DataTexture
  /** Tangent-space normal map derived from the panel-groove height field. */
  normalMap: THREE.DataTexture
  /** The raw height field (for tests / determinism checks). */
  height: Float32Array
}

const REQUIRED_DEFAULTS = {
  size: 256,
  panelPx: 42,
  grooveWidthPx: 0.95,
  wearSeed: 0x5eed,
  wearAmount: 0.18,
  normalStrength: 1.35,
} as const

/** Small mulberry32 PRNG — self-contained, deterministic (no Math.random). */
function mulberry32(seed: number): () => number {
  let a = seed >>> 0
  return () => {
    a = (a + 0x6d2b79f5) >>> 0
    let t = a
    t = Math.imul(t ^ (t >>> 15), t | 1)
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61)
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296
  }
}

/** Cheap deterministic 2D integer hash → [0,1) (matches worldEnvironment style). */
function hash2(x: number, y: number): number {
  let h = (x * 374761393 + y * 668265263) & 0xffffffff
  h = (h ^ (h >> 13)) * 1274126177
  return ((h ^ (h >> 16)) & 0xffff) / 0xffff
}

function clamp01(v: number): number {
  return Math.max(0, Math.min(1, v))
}

function smooth01(v: number): number {
  const t = clamp01(v)
  return t * t * (3 - 2 * t)
}

function wrappedDistancePx(a: number, b: number, size: number): number {
  const d = Math.abs(a - b)
  return Math.min(d, size - d)
}

function seamFalloff(distancePx: number, halfWidthPx: number): number {
  return smooth01(1 - distancePx / Math.max(0.001, halfWidthPx))
}

function seededPositions(size: number, approxStepPx: number, seed: number): number[] {
  const count = Math.max(2, Math.round(size / Math.max(8, approxStepPx)))
  const out: number[] = []
  for (let i = 0; i < count; i += 1) {
    const slot = (i + 0.5) / count
    const jitter = (hash2(i + 17, seed) - 0.5) * (0.42 / count)
    out.push(((slot + jitter + 1) % 1) * size)
  }
  return out.sort((a, b) => a - b)
}

/**
 * Build the panel-line + edge-wear maps. Pure + deterministic for a given
 * options set. Returns fresh `DataTexture`s — the caller owns disposal (or uses
 * the shared singleton below).
 */
export function buildPanelDetailMaps(opts: PanelDetailOptions = {}): PanelDetailMaps {
  const o = { ...REQUIRED_DEFAULTS, ...opts }
  const size = o.size
  const n = size * size

  // 1. Height field: restrained seams, not a square tile grid.
  // Real airframes show occasional body-station rings plus a few skin-joint
  // seams. The positions are intentionally non-uniform; the texture should read
  // as manufactured metal/TPS skin, not kitchen tile.
  const height = new Float32Array(n)
  const seamMask = new Float32Array(n)
  const fastenerMask = new Float32Array(n)
  const scratchMask = new Float32Array(n)
  const half = Math.max(0.35, o.grooveWidthPx)
  const longitudinalSeams = seededPositions(size, o.panelPx * 1.65, o.wearSeed ^ 0x91)
  const stationRings = seededPositions(size, o.panelPx * 0.62, o.wearSeed ^ 0x5a)
  for (let y = 0; y < size; y++) {
    for (let x = 0; x < size; x++) {
      const u = x / size
      const v = y / size
      let seam = 0

      for (let i = 0; i < stationRings.length; i += 1) {
        const wobble = Math.sin(u * Math.PI * 2 * (1.5 + i * 0.13) + i * 1.7) * 0.28
        const d = wrappedDistancePx(y + wobble, stationRings[i], size)
        seam = Math.max(seam, seamFalloff(d, half * 1.05) * 0.72)
      }

      for (let i = 0; i < longitudinalSeams.length; i += 1) {
        const wander = Math.sin(v * Math.PI * 2 * (1.0 + i * 0.21) + i * 0.9) * 0.55
        const d = wrappedDistancePx(x + wander, longitudinalSeams[i], size)
        seam = Math.max(seam, seamFalloff(d, half * 0.82) * 0.46)
      }

      // Sparse fastener/dimple hints along station rings. They are shallow and
      // irregular so they never form dark panel-corner dots.
      let fastener = 0
      if (seam > 0.2) {
        const pitch = Math.max(9, o.panelPx * 0.38)
        const local = (x + hash2(Math.floor(y / pitch), o.wearSeed) * pitch) % pitch
        const boltD = Math.min(local, pitch - local)
        fastener = seamFalloff(boltD, 0.72) * 0.26 * seam
      }

      const longScratchCell = hash2(
        Math.floor((x + o.wearSeed) / 2),
        Math.floor((y + o.wearSeed) / 19),
      )
      const crossScratchCell = hash2(
        Math.floor((x + o.wearSeed) / 17),
        Math.floor((y + o.wearSeed) / 2),
      )
      const scratch =
        (longScratchCell > 0.955 ? (longScratchCell - 0.955) / 0.045 : 0) * 0.85 +
        (crossScratchCell > 0.982 ? (crossScratchCell - 0.982) / 0.018 : 0) * 0.35

      const i = y * size + x
      seamMask[i] = seam
      fastenerMask[i] = fastener
      scratchMask[i] = Math.min(1, scratch)
      height[i] = clamp01(1.0 - seam * 0.18 - fastener * 0.08 - scratch * 0.025)
    }
  }

  // 2. Edge wear: deterministic two-octave noise field.
  const rand = mulberry32(o.wearSeed)
  // A per-call jitter table keeps the wear distinct from the raw hash grid while
  // staying fully deterministic for a fixed seed.
  const jitter = rand() * 1000
  const wear = new Float32Array(n)
  for (let y = 0; y < size; y++) {
    for (let x = 0; x < size; x++) {
      const coarse = hash2(Math.floor((x + jitter) / 12), Math.floor((y + jitter) / 12))
      const fine = hash2(x, y)
      wear[y * size + x] = 0.65 * coarse + 0.35 * fine
    }
  }

  // 3a. Albedo map (RGBA, SRGB): restrained grime, not dark grout lines.
  const color = new Uint8Array(n * 4)
  for (let i = 0; i < n; i++) {
    const shade =
      0.94 +
      (wear[i] - 0.5) * 0.035 -
      seamMask[i] * 0.08 -
      fastenerMask[i] * 0.035 -
      scratchMask[i] * 0.025
    const v = Math.round(Math.max(0, Math.min(1, shade)) * 255)
    color[i * 4] = v
    color[i * 4 + 1] = v
    color[i * 4 + 2] = v
    color[i * 4 + 3] = 255
  }
  const colorMap = new THREE.DataTexture(color, size, size, THREE.RGBAFormat)
  colorMap.colorSpace = THREE.SRGBColorSpace // albedo is colour data, not linear
  colorMap.wrapS = THREE.RepeatWrapping
  colorMap.wrapT = THREE.RepeatWrapping
  colorMap.needsUpdate = true

  // 3b. Roughness map (RGBA, greyscale): seams and worn streaks catch light.
  const rough = new Uint8Array(n * 4)
  for (let i = 0; i < n; i++) {
    const r = clamp01(
      0.82 +
        seamMask[i] * 0.13 +
        fastenerMask[i] * 0.05 +
        scratchMask[i] * 0.10 +
        wear[i] * o.wearAmount * 0.12,
    )
    const v = Math.round(r * 255)
    rough[i * 4] = v
    rough[i * 4 + 1] = v
    rough[i * 4 + 2] = v
    rough[i * 4 + 3] = 255
  }
  const roughnessMap = new THREE.DataTexture(rough, size, size, THREE.RGBAFormat)
  roughnessMap.wrapS = THREE.RepeatWrapping
  roughnessMap.wrapT = THREE.RepeatWrapping
  roughnessMap.needsUpdate = true

  // 4. Normal map from the height-field gradient (tangent space).
  const normal = new Uint8Array(n * 4)
  const at = (x: number, y: number): number =>
    height[((y + size) % size) * size + ((x + size) % size)]
  for (let y = 0; y < size; y++) {
    for (let x = 0; x < size; x++) {
      const dhx = (at(x + 1, y) - at(x - 1, y)) * o.normalStrength
      const dhy = (at(x, y + 1) - at(x, y - 1)) * o.normalStrength
      // Tangent-space normal = normalize(-dhx, -dhy, 1).
      const nx = -dhx
      const ny = -dhy
      const nz = 1
      const inv = 1 / Math.hypot(nx, ny, nz)
      const i = (y * size + x) * 4
      normal[i] = Math.round((nx * inv * 0.5 + 0.5) * 255)
      normal[i + 1] = Math.round((ny * inv * 0.5 + 0.5) * 255)
      normal[i + 2] = Math.round((nz * inv * 0.5 + 0.5) * 255)
      normal[i + 3] = 255
    }
  }
  const normalMap = new THREE.DataTexture(normal, size, size, THREE.RGBAFormat)
  normalMap.wrapS = THREE.RepeatWrapping
  normalMap.wrapT = THREE.RepeatWrapping
  normalMap.needsUpdate = true

  return { colorMap, roughnessMap, normalMap, height }
}

// ---------------------------------------------------------------------------
// Shared singleton (one upload for the whole roster)
// ---------------------------------------------------------------------------

let _shared: PanelDetailMaps | null = null

/**
 * The process-wide shared detail maps. Built lazily on first use with the
 * default options, then reused by every rocket material so the GPU holds a
 * single copy (VRAM budget, S8). Persistent by design — not disposed per-rocket.
 */
export function sharedPanelDetail(): PanelDetailMaps {
  if (!_shared) {
    _shared = buildPanelDetailMaps()
    // Keep the map close to one physical skin over the UV island. Heavy repeat
    // was what made the body read as square wall tiles; the baked map already
    // contains enough seams and scratches for close-up inspection.
    for (const tex of [_shared.colorMap, _shared.roughnessMap, _shared.normalMap]) {
      tex.repeat.set(1, 1)
      tex.anisotropy = 4
      tex.needsUpdate = true
    }
  }
  return _shared
}

/** Test seam: drop the shared singleton so a test can rebuild it. */
export function _resetSharedPanelDetailForTest(): void {
  _shared = null
}
