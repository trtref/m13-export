// SPDX-License-Identifier: Apache-2.0
// web/src/lib/three/effects/ImpactCircle.ts
// @req SR-UX-076 — Impact Prediction Circle (Phase D F45).
//
// Renders the predicted-impact CEP (Circular Error Probable) circle on
// the ground plane plus an optional crosshair at the predicted impact
// point. The geometry is a unit circle (LineLoop, segments+1 vertices)
// built once in the constructor and uniformly scaled to the actual CEP
// radius per `update()` — avoids re-allocating geometry every second.
//
// Design notes:
//   * The group is rotated `-π/2` about X so the circle lies flat on
//     the XZ plane (scene convention is Y-up). The caller positions the
//     group at the impact point.
//   * Zone status is computed in 3D, but for ballistic estimators the
//     impact and target points are both on `y=0`, so this is effectively
//     horizontal distance. We don't shortcut to XZ-only because callers
//     may pass slightly non-zero Y for visualisation lift.
//   * NaN/Inf coordinates (Rule #12) → mesh hidden; the next clean
//     update re-shows it. `cepRadius_m ≤ 0` is clamped to a small
//     `MIN_VISIBLE_RADIUS_M` so the operator still sees the marker
//     instead of a degenerate dot (Rule #13: surface the degenerate
//     case visually rather than silently disappear).

import * as THREE from 'three'

// J-R7.32.x Rule #14 closure (2026-05-24) — `crosshairHalfLen_m` was a
// half-camelCase outlier; renamed to `crosshairHalfLenM` mirroring the
// `wallThicknessMm` precedent on FrameSpec (web/src/types/vehicle.ts:70).
// Field is DAL D — does not cross to Python — but Rule #14 fires on
// any TS interface to keep authoring discipline uniform.
export interface ImpactCircleConfig {
  /** Circle segment count. Default 64. */
  segments?: number
  /** Color when impact is WITHIN target zone (green-ish). Default 0x44E03B. */
  inZoneColor?: THREE.Color
  /** Color when impact is OUTSIDE target zone (red-ish). Default 0xE0413B. */
  outOfZoneColor?: THREE.Color
  /** Line opacity. Default 0.75. */
  opacity?: number
  /** Show a center crosshair at the predicted impact point. Default true. */
  showCrosshair?: boolean
  /** Crosshair half-length in scene units. Default 0.5. */
  crosshairHalfLenM?: number
}

interface ResolvedConfig {
  segments: number
  inZoneColor: THREE.Color
  outOfZoneColor: THREE.Color
  opacity: number
  showCrosshair: boolean
  crosshairHalfLenM: number
}

export type ZoneStatus = 'in_zone' | 'out_of_zone' | 'no_target'

const DEFAULT_SEGMENTS = 64
const DEFAULT_IN_ZONE_HEX = 0x44e03b
const DEFAULT_OUT_OF_ZONE_HEX = 0xe0413b
const DEFAULT_OPACITY = 0.75
const DEFAULT_SHOW_CROSSHAIR = true
const DEFAULT_CROSSHAIR_HALF_M = 0.5
const MIN_VISIBLE_RADIUS_M = 0.01

function resolveConfig(cfg?: ImpactCircleConfig): ResolvedConfig {
  return {
    segments: cfg?.segments ?? DEFAULT_SEGMENTS,
    inZoneColor: cfg?.inZoneColor ?? new THREE.Color(DEFAULT_IN_ZONE_HEX),
    outOfZoneColor: cfg?.outOfZoneColor ?? new THREE.Color(DEFAULT_OUT_OF_ZONE_HEX),
    opacity: cfg?.opacity ?? DEFAULT_OPACITY,
    showCrosshair: cfg?.showCrosshair ?? DEFAULT_SHOW_CROSSHAIR,
    crosshairHalfLenM: cfg?.crosshairHalfLenM ?? DEFAULT_CROSSHAIR_HALF_M,
  }
}

/** Build a unit-radius LineLoop on the local XY plane. */
function buildUnitCircleGeometry(segments: number): THREE.BufferGeometry {
  const verts = new Float32Array((segments + 1) * 3)
  for (let i = 0; i <= segments; ++i) {
    const angle_rad = (i / segments) * Math.PI * 2
    const j = i * 3
    verts[j] = Math.cos(angle_rad)
    verts[j + 1] = Math.sin(angle_rad)
    verts[j + 2] = 0
  }
  const geom = new THREE.BufferGeometry()
  geom.setAttribute('position', new THREE.BufferAttribute(verts, 3))
  return geom
}

/**
 * Crosshair = 4 vertices on the local XY plane (post-rotation = XZ in
 * scene coords). Two segments: horizontal `[-h, 0]→[h, 0]` and vertical
 * `[0, -h]→[0, h]`. We keep half-length=1 in geometry and rely on the
 * group scale, identical to the circle.
 */
function buildUnitCrosshairGeometry(): THREE.BufferGeometry {
  const verts = new Float32Array([
    -1, 0, 0,
    1, 0, 0,
    0, -1, 0,
    0, 1, 0,
  ])
  const geom = new THREE.BufferGeometry()
  geom.setAttribute('position', new THREE.BufferAttribute(verts, 3))
  return geom
}

function isFiniteVec3(v: [number, number, number]): boolean {
  return Number.isFinite(v[0]) && Number.isFinite(v[1]) && Number.isFinite(v[2])
}

function distance(
  a: [number, number, number],
  b: [number, number, number],
): number {
  const dx = a[0] - b[0]
  const dy = a[1] - b[1]
  const dz = a[2] - b[2]
  return Math.sqrt(dx * dx + dy * dy + dz * dz)
}

export class ImpactCircle {
  readonly group: THREE.Group

  private readonly cfg: ResolvedConfig
  private readonly circleLine: THREE.LineLoop
  private readonly circleMaterial: THREE.LineBasicMaterial
  private readonly crosshairLine: THREE.LineSegments | null
  private readonly crosshairMaterial: THREE.LineBasicMaterial | null
  private radiusCached_m = 0
  private zoneCached: ZoneStatus = 'no_target'

  constructor(config?: ImpactCircleConfig) {
    this.cfg = resolveConfig(config)

    this.group = new THREE.Group()
    this.group.name = 'ImpactCircle'
    // Rotate so the local XY plane becomes scene-XZ (ground plane).
    this.group.rotation.x = -Math.PI / 2

    this.circleMaterial = new THREE.LineBasicMaterial({
      color: this.cfg.inZoneColor,
      transparent: true,
      opacity: this.cfg.opacity,
      depthWrite: false,
    })
    this.circleLine = new THREE.LineLoop(
      buildUnitCircleGeometry(this.cfg.segments),
      this.circleMaterial,
    )
    this.circleLine.name = 'ImpactCircle:cep'
    this.circleLine.frustumCulled = false
    this.group.add(this.circleLine)

    if (this.cfg.showCrosshair) {
      this.crosshairMaterial = new THREE.LineBasicMaterial({
        color: this.cfg.inZoneColor,
        transparent: true,
        opacity: this.cfg.opacity,
        depthWrite: false,
      })
      this.crosshairLine = new THREE.LineSegments(
        buildUnitCrosshairGeometry(),
        this.crosshairMaterial,
      )
      this.crosshairLine.name = 'ImpactCircle:crosshair'
      this.crosshairLine.frustumCulled = false
      this.crosshairLine.scale.setScalar(this.cfg.crosshairHalfLenM)
      this.group.add(this.crosshairLine)
    } else {
      this.crosshairLine = null
      this.crosshairMaterial = null
    }
  }

  update(
    impactPoint_m: [number, number, number],
    cepRadius_m: number,
    targetPoint_m?: [number, number, number] | null,
    targetZoneRadius_m?: number,
  ): void {
    if (!isFiniteVec3(impactPoint_m) || !Number.isFinite(cepRadius_m)) {
      // Rule #13: surface the bad input by hiding the marker — caller's
      // next clean update re-shows it. No silent clamp on NaN coords.
      this.circleLine.visible = false
      if (this.crosshairLine) this.crosshairLine.visible = false
      return
    }
    this.circleLine.visible = true
    if (this.crosshairLine) this.crosshairLine.visible = true

    this.group.position.set(impactPoint_m[0], impactPoint_m[1], impactPoint_m[2])

    const effectiveRadius_m = Math.max(cepRadius_m, MIN_VISIBLE_RADIUS_M)
    this.circleLine.scale.set(effectiveRadius_m, effectiveRadius_m, 1)
    this.radiusCached_m = effectiveRadius_m

    this.zoneCached = this.classifyZone(impactPoint_m, targetPoint_m, targetZoneRadius_m)
    this.applyZoneColor(this.zoneCached)
  }

  get currentRadius_m(): number {
    return this.radiusCached_m
  }

  get currentZoneStatus(): ZoneStatus {
    return this.zoneCached
  }

  setEnabled(on: boolean): void {
    this.group.visible = on
  }

  dispose(): void {
    this.circleLine.geometry.dispose()
    this.circleMaterial.dispose()
    if (this.crosshairLine) this.crosshairLine.geometry.dispose()
    if (this.crosshairMaterial) this.crosshairMaterial.dispose()
  }

  private classifyZone(
    impact: [number, number, number],
    target: [number, number, number] | null | undefined,
    targetZoneRadius_m: number | undefined,
  ): ZoneStatus {
    if (target == null) return 'no_target'
    if (!isFiniteVec3(target)) return 'no_target'
    const zone_m = targetZoneRadius_m ?? 0
    const dist_m = distance(impact, target)
    return dist_m <= zone_m ? 'in_zone' : 'out_of_zone'
  }

  private applyZoneColor(status: ZoneStatus): void {
    const color =
      status === 'out_of_zone' ? this.cfg.outOfZoneColor : this.cfg.inZoneColor
    this.circleMaterial.color.copy(color)
    if (this.crosshairMaterial) this.crosshairMaterial.color.copy(color)
  }
}
