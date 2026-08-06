/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
/**
 * SonicCone — Mach cone visualisation (R7.35 Phase B, F39).
 *
 * Renders the shock-wave half-angle cone aft of the nose when the rocket
 * exceeds Mach 1. The geometry is pre-built at a 45° baseline and scaled
 * non-uniformly per frame to match the live half-angle, so the GPU only
 * sees one geometry handle for the lifetime of the cone.
 *
 * Physics:
 *
 *   half-angle (rad) = asin(1 / Mach),  Mach > 1
 *
 * The cone is hidden for `Mach ≤ machThreshold` (default 1.0), fades in
 * linearly over `fadeInRange` Mach units, then sits at `maxOpacity`.
 *
 * IEEE 754 audit (Rule #12):
 *   - All scalar comparisons against `mach` are NaN-safe (NaN > x ≡ false
 *     → cone is hidden on NaN).
 *   - Mach = 1.0 exactly → hidden (boundary, `mach > threshold` is false).
 *   - Mach = 1 + ε       → guarded with Math.max(mach, 1.0001) before asin
 *                          to avoid the degenerate 90° edge.
 *   - Mach = +Infinity   → half-angle = asin(0) = 0 (cone collapses safely,
 *                          no crash, geometry scale shrinks to zero).
 *   - Degenerate `axisDir` (zero length) → falls back to local +Y, no NaN
 *     leaks into the quaternion.
 *
 * @req SR-UX-072
 * @see PHYSICS_RENDERING_PLAN.md §5  F39 — Sonic Cone Visualization
 * @see AGENTS.md  Rules #12 (adversarial), #22 (maintainability), #25 (units)
 */
import * as THREE from 'three'

// ---------------------------------------------------------------------------
// Public configuration
// ---------------------------------------------------------------------------

export interface SonicConeConfig {
  /** Cone length in scene units. Default 1.8 (extends back from nose). */
  length_m?: number
  /** Mach threshold below which cone is invisible. Default 1.0. */
  machThreshold?: number
  /** Mach range over which opacity ramps from 0 to maxOpacity. Default 0.5
   *  (so full opacity at Mach 1.5). */
  fadeInRange?: number
  /** Maximum opacity (0..1). Default 0.35. */
  maxOpacity?: number
  /** Cone color (Fresnel edge). Default 0x4FB8D6 (cyan). */
  color?: THREE.ColorRepresentation
}

const DEFAULT_LENGTH_M = 1.8
const DEFAULT_MACH_THRESHOLD = 1.0
const DEFAULT_FADE_IN_RANGE = 0.5
const DEFAULT_MAX_OPACITY = 0.18
const DEFAULT_COLOR = 0x4fb8d6

/** Local Y-axis reference for the cone's default orientation. */
const LOCAL_AXIS_Y = new THREE.Vector3(0, 1, 0)

/** tan(45°) = 1, the baseline angle used when building the geometry. */
const TAN_45 = 1

/** Guard against the degenerate Mach=1.0 edge where asin(1/Mach)=π/2. */
const MACH_EPSILON = 1.0001

// ---------------------------------------------------------------------------
// Class
// ---------------------------------------------------------------------------

export class SonicCone {
  readonly mesh: THREE.Mesh

  private readonly length_m: number
  private readonly machThreshold: number
  private readonly fadeInRange: number
  private readonly maxOpacity: number
  private readonly geometry: THREE.ConeGeometry
  private readonly material: THREE.MeshBasicMaterial
  private readonly tmpAxis = new THREE.Vector3()
  private readonly tmpQuat = new THREE.Quaternion()

  private enabled = true
  private halfAngle_rad = 0
  private opacity = 0

  constructor(config: SonicConeConfig = {}) {
    this.length_m = config.length_m ?? DEFAULT_LENGTH_M
    this.machThreshold = config.machThreshold ?? DEFAULT_MACH_THRESHOLD
    // Guard the fade-in denominator so a 0 / negative range cannot blow up
    // the linear ramp into NaN / Infinity intensity.
    this.fadeInRange = Math.max(1e-6, config.fadeInRange ?? DEFAULT_FADE_IN_RANGE)
    this.maxOpacity = Math.max(0, Math.min(1, config.maxOpacity ?? DEFAULT_MAX_OPACITY))

    // Pre-build geometry at the 45° baseline (base radius = tan(45°) * length
    // = length). At runtime we only deform mesh.scale.x and mesh.scale.z,
    // so the GPU never sees a geometry rebuild between frames.
    // Open-ended so the back face doesn't poke into the camera when looking
    // down the cone axis.
    this.geometry = new THREE.ConeGeometry(
      TAN_45 * this.length_m,
      this.length_m,
      32, // radialSegments — smooth silhouette without breaking the perf budget
      1, // heightSegments
      true, // openEnded
    )

    // TODO(R7.35-polish): MOCK_DEBT::physics-rendering-sonic-cone-shader-polish-pending — replace MeshBasicMaterial with a custom
    // ShaderMaterial that adds a Fresnel edge glow — pow(1 - dot(normal,
    // viewDir), 3) modulating alpha so the cone reads as a translucent
    // shell rather than a flat shade. MVP material is sufficient for
    // Phase B acceptance (SR-UX-072 only constrains angle + visibility).
    this.material = new THREE.MeshBasicMaterial({
      color: config.color ?? DEFAULT_COLOR,
      transparent: true,
      opacity: 0,
      side: THREE.DoubleSide,
      depthWrite: false,
      blending: THREE.AdditiveBlending,
    })

    this.mesh = new THREE.Mesh(this.geometry, this.material)
    this.mesh.name = 'SonicCone'
    this.mesh.visible = false
    // Tiny + always close to the rocket — keep it out of the frustum cull
    // so we don't pay a CPU pass for a degenerate-bounds query.
    this.mesh.frustumCulled = false
    this.mesh.scale.set(1, 1, 1)
  }

  /**
   * Compute cone half-angle from `mach` and update geometry + opacity.
   *
   *   half-angle (rad) = asin(1 / max(Mach, 1.0001))
   *
   * The cone sits with its apex at `apexPos_m` and extends `length_m`
   * along `-axisDir_m` (so the open base is behind the nose).
   *
   * @param apexPos_m cone apex (typically the nose-tip world position)
   * @param axisDir_m unit vector along the rocket body axis (nose direction)
   * @param mach      free-stream Mach number (e.g. from `useSimHud.machNumber()`)
   * @param length_m  optional per-frame scene length. Cinema passes the
   *                  physically scaled rocket length so the cone cannot outgrow
   *                  the rendered vehicle after adaptive scene scaling.
   */
  update(
    apexPos_m: [number, number, number],
    axisDir_m: [number, number, number],
    mach: number,
    length_m: number = this.length_m,
  ): void {
    if (!this.enabled || !this.isVisibleForMach_(mach)) {
      this.hide_()
      return
    }

    // Guard the degenerate edge at Mach=1.0 — asin(1/1.0)=π/2 (90°).
    const machEff = Math.max(mach, MACH_EPSILON)
    const halfAngle_rad = Math.asin(1 / machEff)

    // Linear fade-in across the supersonic transition.
    const t = (mach - this.machThreshold) / this.fadeInRange
    const opacityFrac = Math.max(0, Math.min(1, t))
    const opacity = this.maxOpacity * opacityFrac

    // Geometry scale: tan(halfAngle) / tan(45°) = tan(halfAngle).
    // tan(0) = 0 so Mach=+∞ collapses the cone to a degenerate line on axis.
    //
    // J-CINEMA-SONIC-CONE-SCALE — do not keep this at a fixed 1.8 scene-unit
    // length. Cinema adaptively scales the trajectory; a fixed cone length can
    // become a giant glowing ring around small rendered missiles. The optional
    // per-frame length keeps the Mach angle physically correct while binding
    // the visual aid to the vehicle's true displayed size (Rule #85).
    const effectiveLength_m =
      Number.isFinite(length_m) && length_m > 0 ? length_m : this.length_m
    const lengthScale = effectiveLength_m / this.length_m
    const radialScale = (Math.tan(halfAngle_rad) / TAN_45) * lengthScale

    this.halfAngle_rad = halfAngle_rad
    this.opacity = opacity
    this.material.opacity = opacity
    this.mesh.scale.set(radialScale, lengthScale, radialScale)

    // Orient: rotate local +Y → axisDir (rocket nose direction).
    this.tmpAxis.set(axisDir_m[0], axisDir_m[1], axisDir_m[2])
    if (this.tmpAxis.lengthSq() < 1e-12) {
      // Degenerate axis → fall back to +Y so the quaternion math doesn't
      // divide by zero (setFromUnitVectors needs a unit input).
      this.tmpAxis.copy(LOCAL_AXIS_Y)
    } else {
      this.tmpAxis.normalize()
    }
    this.tmpQuat.setFromUnitVectors(LOCAL_AXIS_Y, this.tmpAxis)
    this.mesh.quaternion.copy(this.tmpQuat)

    // Position: apex at apexPos, mesh centre offset back by length/2.
    const halfLen_m = effectiveLength_m * 0.5
    this.mesh.position.set(
      apexPos_m[0] - this.tmpAxis.x * halfLen_m,
      apexPos_m[1] - this.tmpAxis.y * halfLen_m,
      apexPos_m[2] - this.tmpAxis.z * halfLen_m,
    )

    this.mesh.visible = true
  }

  /** Test-facing: current cone half-angle (radians). 0 when hidden. */
  get currentHalfAngle_rad(): number {
    return this.halfAngle_rad
  }

  /** Test-facing: current opacity (0..1). */
  get currentOpacity(): number {
    return this.opacity
  }

  /** Master toggle. `setEnabled(false)` forces the cone hidden regardless
   *  of Mach until `setEnabled(true)` re-enables it. */
  setEnabled(on: boolean): void {
    this.enabled = on
    if (!on) {
      this.hide_()
    }
  }

  /** Free GPU + CPU resources. Call once before discarding the cone. */
  dispose(): void {
    this.geometry.dispose()
    this.material.dispose()
  }

  // -----------------------------------------------------------------------
  // Internals
  // -----------------------------------------------------------------------

  private hide_(): void {
    this.mesh.visible = false
    this.halfAngle_rad = 0
    this.opacity = 0
    this.material.opacity = 0
  }

  private isVisibleForMach_(mach: number): boolean {
    // NaN-safe: any comparison with NaN is false → NaN is hidden.
    // Negative / zero Mach also fails the threshold check.
    // +Infinity passes the threshold; downstream math collapses it to a
    // zero-radius cone instead of a NaN, so it's safe.
    return mach > this.machThreshold
  }
}
