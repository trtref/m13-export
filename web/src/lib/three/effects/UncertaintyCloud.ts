// SPDX-License-Identifier: Apache-2.0
// web/src/lib/three/effects/UncertaintyCloud.ts
// @req SR-UX-075 — Trajectory Uncertainty Cloud (Phase D F43).
//
// Renders an "uncertainty cloud" formed by N pre-computed Monte Carlo
// trajectories plus a mean trajectory line. The N individual paths are
// drawn as semi-transparent THREE.Line objects sharing the cloud tint;
// the mean is a separate Line drawn opaquely so it reads through the
// cloud. The actual Monte Carlo computation is a backend concern and
// out-of-scope for this module — it only consumes the resulting paths.
//
// Design notes:
//   * One BufferGeometry + LineBasicMaterial per path. This keeps the
//     "pattern reference" (flightTrail.ts) simple and avoids needing
//     InstancedBufferGeometry just to draw lines. For Phase D budget
//     (≤ 200 paths × ≤ 500 points = 100K verts), N draw calls at 60 fps
//     is comfortable on a mid-range GPU.
//   * Path geometry is read-only after construction. Re-running the
//     cloud (`setPaths`) disposes the previous lot — `clear()` is the
//     single GPU-cleanup chokepoint, also called by `dispose()`.
//   * Mean trajectory uses an explicit `meanPoints_m` override when the
//     caller already has it (e.g. Welford-streamed); otherwise we
//     truncate every surviving path to the shortest length and average
//     index-by-index.
//   * NaN handling (Rule #12): a path containing any non-finite
//     coordinate is dropped with a console.warn (Rule #13 surfaces the
//     fault rather than silently corrupting the mean).

import * as THREE from 'three'

/** A single trajectory = ordered list of points in scene units. */
export interface TrajectoryPath {
  /** Flattened xyz, length = numPoints × 3. */
  points_m: Float32Array
  /** Optional per-path color tint (else uses cloudColor). */
  color?: THREE.Color
}

export interface UncertaintyCloudConfig {
  /** Maximum number of paths the cloud can hold. Default 200. */
  maxPaths?: number
  /** Maximum points per path. Default 500. */
  maxPointsPerPath?: number
  /** Color of individual paths (semi-transparent). Default 0x4FB8D6 (cyan). */
  cloudColor?: THREE.Color
  /** Color of the mean trajectory (thick line). Default 0xFFFFFF. */
  meanColor?: THREE.Color
  /** Opacity per individual path. Default 0.15. */
  pathOpacity?: number
  /**
   * Whether to render 1σ/2σ/3σ envelope surfaces.
   * Default false — Phase D scope ships instanced lines only; envelope
   * surfaces are tracked as a follow-up (PHYSICS_RENDERING_PLAN §9.2).
   */
  renderEnvelopes?: boolean
}

interface ResolvedConfig {
  maxPaths: number
  maxPointsPerPath: number
  cloudColor: THREE.Color
  meanColor: THREE.Color
  pathOpacity: number
  renderEnvelopes: boolean
}

const DEFAULT_CLOUD_COLOR_HEX = 0x4fb8d6
const DEFAULT_MEAN_COLOR_HEX = 0xffffff
const DEFAULT_MAX_PATHS = 200
const DEFAULT_MAX_POINTS_PER_PATH = 500
const DEFAULT_PATH_OPACITY = 0.15
/**
 * Visual-only hint; WebGL ES 2.0 ignores `linewidth > 1` on every major
 * browser. Treating it as a hint matches the spec comment in
 * `flightTrail.ts:88`.
 */
const MEAN_LINEWIDTH_HINT = 2

function resolveConfig(cfg?: UncertaintyCloudConfig): ResolvedConfig {
  return {
    maxPaths: cfg?.maxPaths ?? DEFAULT_MAX_PATHS,
    maxPointsPerPath: cfg?.maxPointsPerPath ?? DEFAULT_MAX_POINTS_PER_PATH,
    cloudColor: cfg?.cloudColor ?? new THREE.Color(DEFAULT_CLOUD_COLOR_HEX),
    meanColor: cfg?.meanColor ?? new THREE.Color(DEFAULT_MEAN_COLOR_HEX),
    pathOpacity: cfg?.pathOpacity ?? DEFAULT_PATH_OPACITY,
    renderEnvelopes: cfg?.renderEnvelopes ?? false,
  }
}

function hasNonFinite(arr: Float32Array): boolean {
  for (let i = 0; i < arr.length; ++i) {
    if (!Number.isFinite(arr[i])) return true
  }
  return false
}

/**
 * Per-step mean across the surviving paths. Paths of unequal lengths are
 * truncated to the shortest. The averaging is plain `sum / count` — a
 * Welford-style streaming mean would be overkill at ≤ 200 paths and
 * would hide off-by-one bugs in tests.
 */
function meanFromPaths(paths: TrajectoryPath[]): Float32Array | null {
  if (paths.length === 0) return null
  let minPoints = Number.POSITIVE_INFINITY
  for (const p of paths) {
    const n = Math.floor(p.points_m.length / 3)
    if (n < minPoints) minPoints = n
  }
  if (!Number.isFinite(minPoints) || minPoints === 0) return null
  const len = minPoints * 3
  const mean = new Float32Array(len)
  for (let i = 0; i < len; ++i) {
    let sum = 0
    let count = 0
    for (const p of paths) {
      const v = p.points_m[i]
      if (Number.isFinite(v)) {
        sum += v
        count += 1
      }
    }
    mean[i] = count > 0 ? sum / count : 0
  }
  return mean
}

export class UncertaintyCloud {
  /** Add this to your scene via `parent.add(cloud.group)`. */
  readonly group: THREE.Group

  private readonly pathsGroup: THREE.Group
  private readonly meanLine: THREE.Line
  private readonly meanMaterial: THREE.LineBasicMaterial
  private meanCached: Float32Array | null = null
  private readonly cfg: ResolvedConfig

  constructor(config?: UncertaintyCloudConfig) {
    this.cfg = resolveConfig(config)

    this.group = new THREE.Group()
    this.group.name = 'UncertaintyCloud'

    this.pathsGroup = new THREE.Group()
    this.pathsGroup.name = 'UncertaintyCloud:paths'
    this.group.add(this.pathsGroup)

    this.meanMaterial = new THREE.LineBasicMaterial({
      color: this.cfg.meanColor,
      transparent: true,
      opacity: 1.0,
      linewidth: MEAN_LINEWIDTH_HINT,
      depthWrite: false,
    })
    this.meanLine = new THREE.Line(new THREE.BufferGeometry(), this.meanMaterial)
    this.meanLine.name = 'UncertaintyCloud:mean'
    this.meanLine.frustumCulled = false
    this.meanLine.visible = false
    this.group.add(this.meanLine)
  }

  setPaths(paths: TrajectoryPath[], meanPoints_m?: Float32Array | null): void {
    this.clear()
    if (paths.length === 0) return

    let inputs = paths
    if (inputs.length > this.cfg.maxPaths) {
      // eslint-disable-next-line no-console
      console.warn(
        `UncertaintyCloud: ${inputs.length} paths exceeds maxPaths=${this.cfg.maxPaths}; truncating.`,
      )
      inputs = inputs.slice(0, this.cfg.maxPaths)
    }

    const valid: TrajectoryPath[] = []
    for (const p of inputs) {
      if (hasNonFinite(p.points_m)) {
        // eslint-disable-next-line no-console
        console.warn(
          'UncertaintyCloud: skipping path with NaN/Inf coordinates (Rule #12).',
        )
        continue
      }
      const truncated = this.truncatePath(p.points_m)
      if (truncated.length === 0) continue
      const tint = p.color ?? this.cfg.cloudColor
      this.pathsGroup.add(this.buildPathLine(truncated, tint))
      valid.push({ points_m: truncated, color: p.color })
    }

    const mean = meanPoints_m != null ? meanPoints_m : meanFromPaths(valid)
    this.installMean(mean)
  }

  clear(): void {
    for (const child of this.pathsGroup.children) {
      const line = child as THREE.Line
      line.geometry.dispose()
      const mat = line.material as THREE.Material | THREE.Material[]
      if (Array.isArray(mat)) {
        for (const m of mat) m.dispose()
      } else {
        mat.dispose()
      }
    }
    this.pathsGroup.clear()

    this.meanLine.geometry.dispose()
    this.meanLine.geometry = new THREE.BufferGeometry()
    this.meanLine.visible = false
    this.meanCached = null
  }

  get pathCount(): number {
    return this.pathsGroup.children.length
  }

  getMeanTrajectory(): Float32Array | null {
    return this.meanCached ? new Float32Array(this.meanCached) : null
  }

  setEnabled(on: boolean): void {
    this.group.visible = on
  }

  dispose(): void {
    this.clear()
    this.meanMaterial.dispose()
  }

  private truncatePath(points: Float32Array): Float32Array {
    const maxFloats = this.cfg.maxPointsPerPath * 3
    if (points.length <= maxFloats) return points
    return points.slice(0, maxFloats)
  }

  private buildPathLine(points: Float32Array, tint: THREE.Color): THREE.Line {
    const geom = new THREE.BufferGeometry()
    geom.setAttribute('position', new THREE.BufferAttribute(points, 3))
    const mat = new THREE.LineBasicMaterial({
      color: tint,
      transparent: true,
      opacity: this.cfg.pathOpacity,
      depthWrite: false,
    })
    const line = new THREE.Line(geom, mat)
    line.name = 'UncertaintyCloud:path'
    line.frustumCulled = false
    return line
  }

  private installMean(mean: Float32Array | null | undefined): void {
    if (!mean || mean.length === 0) {
      this.meanCached = null
      this.meanLine.visible = false
      return
    }
    this.meanCached = new Float32Array(mean)
    const geom = new THREE.BufferGeometry()
    geom.setAttribute('position', new THREE.BufferAttribute(this.meanCached, 3))
    this.meanLine.geometry.dispose()
    this.meanLine.geometry = geom
    this.meanLine.visible = true
  }
}
