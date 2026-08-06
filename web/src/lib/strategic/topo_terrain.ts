/**
 * Procedural topographic terrain utilities for the strategic multi-domain
 * hero scene. Generates a deterministic value-noise heightfield + extracts
 * iso-elevation contour line segments suitable for rendering as a
 * `THREE.LineSegments` group with a translucent cyan material.
 *
 * Design notes:
 * - Self-contained: no external noise libraries (we ship a small mulberry32
 *   PRNG + bilinear value-noise so the visual is reproducible across reloads).
 * - Deterministic: same seed → identical mesh + contour set. Important for
 *   visual regression testing later.
 * - Cheap: 64 × 64 height samples + 12 contour bands renders comfortably on
 *   integrated GPUs (Iris Xe baseline: ~0.6 ms/frame for the static lines
 *   once buffered).
 */

/** Deterministic 32-bit PRNG. */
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

function smootherstep(t: number): number {
  // Quintic smoothing — smoother than the classic 3t² − 2t³.
  return t * t * t * (t * (t * 6 - 15) + 10)
}

/** Lattice-based value noise. Stable + cheap; no gradient computation needed. */
class ValueNoise2D {
  private readonly grid: Float32Array
  private readonly size: number

  constructor(size: number, seed: number) {
    this.size = size
    this.grid = new Float32Array(size * size)
    const rand = mulberry32(seed)
    for (let i = 0; i < this.grid.length; i++) {
      this.grid[i] = rand() * 2 - 1 // [-1, 1]
    }
  }

  private at(ix: number, iy: number): number {
    const wrap = (n: number) => ((n % this.size) + this.size) % this.size
    return this.grid[wrap(iy) * this.size + wrap(ix)]
  }

  /** Sample the noise at (x, y) where x,y ∈ ℝ (lattice spacing = 1). */
  sample(x: number, y: number): number {
    const ix = Math.floor(x)
    const iy = Math.floor(y)
    const fx = smootherstep(x - ix)
    const fy = smootherstep(y - iy)

    const a = this.at(ix, iy)
    const b = this.at(ix + 1, iy)
    const c = this.at(ix, iy + 1)
    const d = this.at(ix + 1, iy + 1)

    return (
      a * (1 - fx) * (1 - fy) +
      b * fx * (1 - fy) +
      c * (1 - fx) * fy +
      d * fx * fy
    )
  }
}

export interface TerrainOptions {
  /** Width and depth of the terrain in world units. */
  size: number
  /** Sampling resolution per side (default 96). */
  resolution?: number
  /** Maximum elevation amplitude (default 4). */
  amplitude?: number
  /** Octave count for fractional Brownian motion (default 4). */
  octaves?: number
  /** Lattice scale of the lowest octave (default 1.4). */
  baseFrequency?: number
  /** Deterministic seed (default 1337). */
  seed?: number
}

export interface TerrainHeightField {
  /** Resolution per side (cells = resolution × resolution). */
  resolution: number
  /** Width in world units. */
  size: number
  /** Heights in row-major order, row index runs along Z. */
  heights: Float32Array
  /** Min/max elevation, useful for normalising contours. */
  minHeight: number
  maxHeight: number
}

/**
 * Build a deterministic fBM heightfield with edge falloff so the terrain
 * settles to z = 0 at its borders (avoids visual cliffs).
 */
export function buildHeightField(opts: TerrainOptions): TerrainHeightField {
  const resolution = opts.resolution ?? 96
  const size = opts.size
  const amplitude = opts.amplitude ?? 4
  const octaves = opts.octaves ?? 4
  const baseFreq = opts.baseFrequency ?? 1.4
  const seed = opts.seed ?? 1337

  const noise = new ValueNoise2D(64, seed)
  const heights = new Float32Array(resolution * resolution)
  let minH = Number.POSITIVE_INFINITY
  let maxH = Number.NEGATIVE_INFINITY

  for (let iy = 0; iy < resolution; iy++) {
    for (let ix = 0; ix < resolution; ix++) {
      // Normalized coordinates in [0, 1].
      const u = ix / (resolution - 1)
      const v = iy / (resolution - 1)

      // Sum octaves (fBM) — multi-frequency value noise that gives the
      // contour set its richly turbulent flavour.
      let h = 0
      let freq = baseFreq
      let amp = 1
      let normalisation = 0
      for (let o = 0; o < octaves; o++) {
        h += noise.sample(u * freq * 8, v * freq * 8) * amp
        normalisation += amp
        freq *= 2
        amp *= 0.5
      }
      const noiseValue = h / normalisation // [-1, 1]

      // Distance from canvas centre (0 at centre → 1 at frame mid-edge).
      const cx = u - 0.5
      const cy = v - 0.5
      const r = Math.sqrt(cx * cx + cy * cy) * 2

      // Mesa shape: a wide central plateau (Gaussian-ish bump) carved by
      // the noise. Outer ring fades smoothly to zero so the terrain reads
      // like an island floating in deep space.
      const mesa = Math.exp(-(r * r) * 1.6) // central plateau
      const turbulence = noiseValue * 0.55 + 0.45 // remap into [-0.10, +1]

      let elevation = mesa * turbulence * amplitude

      // Outer fade to zero so the contours die into the void at the edges
      // instead of cutting off at the frame.
      const outerFade = 1 - smootherstep(Math.min(1, Math.max(0, (r - 0.55) / 0.42)))
      elevation *= outerFade

      heights[iy * resolution + ix] = elevation
      if (elevation < minH) minH = elevation
      if (elevation > maxH) maxH = elevation
    }
  }

  return { resolution, size, heights, minHeight: minH, maxHeight: maxH }
}

/**
 * Marching-squares contour extraction. Returns a flat array of line segment
 * endpoints `[x1, y1, z1, x2, y2, z2, ...]` ready for
 * `BufferGeometry.setAttribute('position', new Float32BufferAttribute(...))`.
 *
 * `iso` is the elevation level. The output is in world coordinates centred on
 * the origin (terrain spans `[-size/2, +size/2]` on X and Z, height on Y).
 */
export function extractContour(
  field: TerrainHeightField,
  iso: number,
): Float32Array {
  const { resolution, size, heights } = field
  const cell = size / (resolution - 1)
  const half = size / 2
  const segments: number[] = []

  // Linear interpolation between two grid corners along an edge.
  const interp = (
    h1: number,
    h2: number,
    x1: number,
    z1: number,
    x2: number,
    z2: number,
  ) => {
    const t = (iso - h1) / (h2 - h1)
    return [x1 + t * (x2 - x1), z1 + t * (z2 - z1)] as const
  }

  for (let iy = 0; iy < resolution - 1; iy++) {
    for (let ix = 0; ix < resolution - 1; ix++) {
      const tl = heights[iy * resolution + ix]
      const tr = heights[iy * resolution + ix + 1]
      const bl = heights[(iy + 1) * resolution + ix]
      const br = heights[(iy + 1) * resolution + ix + 1]

      const x0 = -half + ix * cell
      const x1 = -half + (ix + 1) * cell
      const z0 = -half + iy * cell
      const z1 = -half + (iy + 1) * cell

      // Build classification index (which corners are above iso).
      let code = 0
      if (tl > iso) code |= 1
      if (tr > iso) code |= 2
      if (br > iso) code |= 4
      if (bl > iso) code |= 8

      // Each non-trivial code yields 1 or 2 segments. We hand-roll the lookup
      // rather than an opaque table for clarity; the topology cases are stable.
      const pushSeg = (a: readonly [number, number], b: readonly [number, number]) => {
        segments.push(a[0], iso, a[1], b[0], iso, b[1])
      }

      const top = () => interp(tl, tr, x0, z0, x1, z0)
      const right = () => interp(tr, br, x1, z0, x1, z1)
      const bottom = () => interp(bl, br, x0, z1, x1, z1)
      const left = () => interp(tl, bl, x0, z0, x0, z1)

      switch (code) {
        case 0:
        case 15:
          break
        case 1:
        case 14:
          pushSeg(left(), top())
          break
        case 2:
        case 13:
          pushSeg(top(), right())
          break
        case 3:
        case 12:
          pushSeg(left(), right())
          break
        case 4:
        case 11:
          pushSeg(right(), bottom())
          break
        case 5:
          // Saddle: choose disambiguation based on cell-centre height.
          {
            const centre = (tl + tr + br + bl) * 0.25
            if (centre > iso) {
              pushSeg(left(), top())
              pushSeg(right(), bottom())
            } else {
              pushSeg(left(), bottom())
              pushSeg(top(), right())
            }
          }
          break
        case 6:
        case 9:
          pushSeg(top(), bottom())
          break
        case 7:
        case 8:
          pushSeg(left(), bottom())
          break
        case 10:
          {
            const centre = (tl + tr + br + bl) * 0.25
            if (centre > iso) {
              pushSeg(top(), right())
              pushSeg(left(), bottom())
            } else {
              pushSeg(left(), top())
              pushSeg(right(), bottom())
            }
          }
          break
      }
    }
  }

  return new Float32Array(segments)
}

/** Sample the height (Y) at a world-space (X, Z) position. */
export function sampleHeight(
  field: TerrainHeightField,
  x: number,
  z: number,
): number {
  const { resolution, size, heights } = field
  const half = size / 2
  // Convert world → grid (continuous index space).
  const gx = ((x + half) / size) * (resolution - 1)
  const gz = ((z + half) / size) * (resolution - 1)
  const ix = Math.max(0, Math.min(resolution - 2, Math.floor(gx)))
  const iz = Math.max(0, Math.min(resolution - 2, Math.floor(gz)))
  const fx = gx - ix
  const fz = gz - iz
  const h00 = heights[iz * resolution + ix]
  const h10 = heights[iz * resolution + ix + 1]
  const h01 = heights[(iz + 1) * resolution + ix]
  const h11 = heights[(iz + 1) * resolution + ix + 1]
  return (
    h00 * (1 - fx) * (1 - fz) +
    h10 * fx * (1 - fz) +
    h01 * (1 - fx) * fz +
    h11 * fx * fz
  )
}

/**
 * Build a triangulated mesh geometry buffer from the heightfield.
 * Returns { positions, normals, uvs, indices } ready for BufferGeometry.
 * The mesh is centred on the origin, Y-up, spanning [-size/2, +size/2] on XZ.
 */
export function buildTerrainMeshData(field: TerrainHeightField): {
  positions: Float32Array
  normals: Float32Array
  uvs: Float32Array
  indices: Uint32Array
} {
  const { resolution, size, heights } = field
  const half = size / 2
  const cell = size / (resolution - 1)
  const vCount = resolution * resolution
  const positions = new Float32Array(vCount * 3)
  const normals = new Float32Array(vCount * 3)
  const uvs = new Float32Array(vCount * 2)

  // Fill vertex positions + UVs
  for (let iz = 0; iz < resolution; iz++) {
    for (let ix = 0; ix < resolution; ix++) {
      const idx = iz * resolution + ix
      const x = -half + ix * cell
      const z = -half + iz * cell
      const y = heights[idx]
      positions[idx * 3] = x
      positions[idx * 3 + 1] = y
      positions[idx * 3 + 2] = z
      uvs[idx * 2] = ix / (resolution - 1)
      uvs[idx * 2 + 1] = iz / (resolution - 1)
    }
  }

  // Compute normals via central differences
  for (let iz = 0; iz < resolution; iz++) {
    for (let ix = 0; ix < resolution; ix++) {
      const idx = iz * resolution + ix
      const ixL = Math.max(0, ix - 1)
      const ixR = Math.min(resolution - 1, ix + 1)
      const izU = Math.max(0, iz - 1)
      const izD = Math.min(resolution - 1, iz + 1)
      const hL = heights[iz * resolution + ixL]
      const hR = heights[iz * resolution + ixR]
      const hU = heights[izU * resolution + ix]
      const hD = heights[izD * resolution + ix]
      const dx = (hR - hL) / ((ixR - ixL) * cell)
      const dz = (hD - hU) / ((izD - izU) * cell)
      // Normal = normalize(-dx, 1, -dz)
      const len = Math.sqrt(dx * dx + 1 + dz * dz)
      normals[idx * 3] = -dx / len
      normals[idx * 3 + 1] = 1 / len
      normals[idx * 3 + 2] = -dz / len
    }
  }

  // Build triangle indices
  const faceCount = (resolution - 1) * (resolution - 1) * 2
  const indices = new Uint32Array(faceCount * 3)
  let ptr = 0
  for (let iz = 0; iz < resolution - 1; iz++) {
    for (let ix = 0; ix < resolution - 1; ix++) {
      const a = iz * resolution + ix
      const b = a + 1
      const c = a + resolution
      const d = c + 1
      indices[ptr++] = a
      indices[ptr++] = c
      indices[ptr++] = b
      indices[ptr++] = b
      indices[ptr++] = c
      indices[ptr++] = d
    }
  }

  return { positions, normals, uvs, indices }
}

/**
 * Build a complete contour set across `count` evenly-spaced iso-levels in
 * `[minHeight + ε, maxHeight − ε]`. Returns a single concatenated buffer that
 * can drive one `LineSegments` for the entire terrain — far cheaper than
 * spawning N geometries.
 */
export function buildContourSet(
  field: TerrainHeightField,
  count: number,
): Float32Array {
  const eps = (field.maxHeight - field.minHeight) * 0.04
  const lo = field.minHeight + eps
  const hi = field.maxHeight - eps
  const buffers: Float32Array[] = []
  let total = 0
  for (let i = 0; i < count; i++) {
    const t = count === 1 ? 0.5 : i / (count - 1)
    const iso = lo + (hi - lo) * t
    const seg = extractContour(field, iso)
    buffers.push(seg)
    total += seg.length
  }
  const merged = new Float32Array(total)
  let offset = 0
  for (const b of buffers) {
    merged.set(b, offset)
    offset += b.length
  }
  return merged
}
