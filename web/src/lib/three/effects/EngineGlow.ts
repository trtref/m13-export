// SPDX-License-Identifier: Apache-2.0
// web/src/lib/three/effects/EngineGlow.ts
//
// @req SR-UX-071 — Engine glow SHALL emit at the nozzle exit with
//   intensity proportional to thrust / thrust_max, color shifting from
//   #FF6B00 (low thrust) toward #4FC3F7 (high thrust). The glow SHALL
//   be cut off completely when thrust = 0.
//
// CATEGORY: design_only (DAL D visual effect — no flight code path).
//
// Phase R7.35 Phase B (Core Effects). Provides a self-contained
// `THREE.Group` that contains:
//   1. A thin emissive ring positioned at the nozzle exit (additive,
//      always faces the camera since the ring is broadcast facing
//      `nozzleDir`).
//   2. A `THREE.PointLight` co-located with the ring centre that
//      illuminates the rocket body and any nearby launch-pad assets.
//
// IEEE 754 audit (Rule #12 — adversarial input):
//   - `thrust < 0` or NaN/Inf → intensity = 0 (no glow).
//   - `thrustRef_N = 0` or NaN/Inf → intensity = baseIntensity (flat coupling).
//   - All divisions guarded with `Math.max(denom, 1e-6)`.
//   - Snapshot=null → no glow.

import * as THREE from 'three'
import type { SnapshotJs } from '@/lib/wasm/sim-types'

// ---------------------------------------------------------------------------
// Constants
// ---------------------------------------------------------------------------

/** Generic denominator floor (Rule #12). */
const kSafeDenominator = 1e-6

/** Hide the group entirely when intensity drops below this (cheap skip). */
const kVisibilityCutoff = 0.01

/** Hard cap on the thrust ratio (avoid runaway over-bright glow). */
const kMaxThrustRatio = 1.0

/** Distance the point light reaches in scene metres. */
const kPointLightDistance_m = 1.5

/** Decay exponent for the point light. */
const kPointLightDecay = 1.0

/** Full-thrust flame length in nozzle-radius units. */
const kFlameLengthAtFullThrustRadii = 22

/** Low-thrust flame remains attached instead of collapsing to a flat ring. */
const kFlameLengthFloorRadii = 5

// ---------------------------------------------------------------------------
// Public surface
// ---------------------------------------------------------------------------

// J-R7.32.x Rule #14 closure (2026-05-24) — `baseRadius_m` was a
// half-camelCase outlier ("base_radius_m" snake mixed with "Radius"
// internal cap). Rule #14 demands snake_case OR full camelCase, never
// the half-half hybrid. Renamed to `baseRadiusM` mirroring the
// `wallThicknessMm` pattern on `FrameSpec` (web/src/types/vehicle.ts:70).
// Field is DAL D — does not cross to Python — but Rule #14 fires on
// any TS interface to keep authoring discipline uniform.
export interface EngineGlowConfig {
  /** Outer ring radius at full intensity (scene units = metres). */
  baseRadiusM?: number
  /** Intensity when no thrust is applied (typically 0). */
  baseIntensity?: number
  /** Intensity at thrust = thrustRef (saturation). */
  maxIntensity?: number
  /** Colour at low thrust ratios. Default 0xFF6B00 (orange). */
  coolColor?: THREE.Color
  /** Colour at high thrust ratios. Default 0x4FC3F7 (blue-white). */
  hotColor?: THREE.Color
}

const kDefaultGlowCfg = {
  baseRadiusM: 0.06,
  baseIntensity: 0,
  maxIntensity: 2.5,
} as const

// ---------------------------------------------------------------------------
// Helpers
// ---------------------------------------------------------------------------

function safeNumber(x: number, fallback = 0): number {
  return Number.isFinite(x) ? x : fallback
}

function clamp01(x: number): number {
  if (!Number.isFinite(x)) return 0
  if (x < 0) return 0
  if (x > 1) return 1
  return x
}

// Module-scoped scratch objects keep `update()` allocation-free.
const kScratchPos = new THREE.Vector3()
const kScratchDir = new THREE.Vector3()
const kLocalFlameAxis = new THREE.Vector3(0, 1, 0)

// ---------------------------------------------------------------------------
// EngineGlow — emissive ring + co-located point light
// ---------------------------------------------------------------------------

export class EngineGlow {
  readonly group: THREE.Group
  private readonly ring: THREE.Mesh
  private readonly ringGeom: THREE.RingGeometry
  private readonly ringMat: THREE.MeshBasicMaterial
  private readonly flameGeom: THREE.ConeGeometry
  private readonly outerFlame: THREE.Mesh<THREE.ConeGeometry, THREE.MeshBasicMaterial>
  private readonly midFlame: THREE.Mesh<THREE.ConeGeometry, THREE.MeshBasicMaterial>
  private readonly coreFlame: THREE.Mesh<THREE.ConeGeometry, THREE.MeshBasicMaterial>
  private readonly flameMaterials: readonly THREE.MeshBasicMaterial[]
  private readonly shockGeom: THREE.OctahedronGeometry
  private readonly shockMat: THREE.MeshBasicMaterial
  private readonly shockDiamonds: readonly THREE.Mesh<THREE.OctahedronGeometry, THREE.MeshBasicMaterial>[]
  private readonly light: THREE.PointLight
  private readonly cfg: Required<EngineGlowConfig>
  private readonly mixedColor: THREE.Color
  private _enabled = true
  private _currentIntensity = 0

  constructor(config: EngineGlowConfig = {}) {
    this.cfg = {
      baseRadiusM: config.baseRadiusM ?? kDefaultGlowCfg.baseRadiusM,
      baseIntensity: config.baseIntensity ?? kDefaultGlowCfg.baseIntensity,
      maxIntensity: config.maxIntensity ?? kDefaultGlowCfg.maxIntensity,
      coolColor: config.coolColor ?? new THREE.Color(0xFF6B00),
      hotColor: config.hotColor ?? new THREE.Color(0x4FC3F7),
    }

    this.mixedColor = this.cfg.coolColor.clone()

    const innerRadius_m = this.cfg.baseRadiusM * 0.6
    const outerRadius_m = this.cfg.baseRadiusM
    this.ringGeom = new THREE.RingGeometry(innerRadius_m, outerRadius_m, 32)

    this.ringMat = new THREE.MeshBasicMaterial({
      color: this.mixedColor.clone(),
      transparent: true,
      opacity: 1.0,
      blending: THREE.AdditiveBlending,
      side: THREE.DoubleSide,
      depthWrite: false,
    })

    this.ring = new THREE.Mesh(this.ringGeom, this.ringMat)
    // RingGeometry faces local +Z; rotate its normal onto the flame's +Y axis.
    this.ring.rotation.x = -Math.PI / 2

    // Unit open cone: base at local Y=0 (the nozzle plane), tip at +Y=1.
    // The whole group later maps local +Y onto the live exhaust direction.
    this.flameGeom = new THREE.ConeGeometry(1, 1, 40, 1, true)
    this.flameGeom.translate(0, 0.5, 0)
    const flameMaterial = (color: number, opacity: number) =>
      new THREE.MeshBasicMaterial({
        color,
        transparent: true,
        opacity,
        blending: THREE.AdditiveBlending,
        side: THREE.DoubleSide,
        depthWrite: false,
        toneMapped: false,
      })
    const outerMat = flameMaterial(0xff5a12, 0.38)
    const midMat = flameMaterial(0xffc45c, 0.58)
    const coreMat = flameMaterial(0xe8fbff, 0.9)
    this.flameMaterials = [outerMat, midMat, coreMat]
    this.outerFlame = new THREE.Mesh(this.flameGeom, outerMat)
    this.midFlame = new THREE.Mesh(this.flameGeom, midMat)
    this.coreFlame = new THREE.Mesh(this.flameGeom, coreMat)

    // Three compact shock cells break the flame into a coherent supersonic
    // exhaust structure instead of the former single laser-like line.
    this.shockGeom = new THREE.OctahedronGeometry(1, 1)
    this.shockMat = flameMaterial(0xfff2c2, 0.62)
    this.shockDiamonds = Array.from({ length: 3 }, () =>
      new THREE.Mesh(this.shockGeom, this.shockMat),
    )

    this.light = new THREE.PointLight(
      this.mixedColor.clone(),
      0,
      kPointLightDistance_m,
      kPointLightDecay,
    )

    this.group = new THREE.Group()
    this.group.add(this.ring)
    this.group.add(this.outerFlame)
    this.group.add(this.midFlame)
    this.group.add(this.coreFlame)
    this.group.add(...this.shockDiamonds)
    this.group.add(this.light)

    // Start hidden — no thrust yet.
    this.group.visible = false
    this._currentIntensity = 0
  }

  // -------------------------------------------------------------------------
  // Accessors
  // -------------------------------------------------------------------------

  get currentIntensity(): number {
    return this._currentIntensity
  }

  // -------------------------------------------------------------------------
  // Controls
  // -------------------------------------------------------------------------

  setEnabled(on: boolean): void {
    this._enabled = on
    if (!on) {
      this.group.visible = false
      this.light.intensity = 0
      this.ringMat.opacity = 0
      this._currentIntensity = 0
    }
  }

  dispose(): void {
    this.ringGeom.dispose()
    this.ringMat.dispose()
    this.flameGeom.dispose()
    for (const material of this.flameMaterials) material.dispose()
    this.shockGeom.dispose()
    this.shockMat.dispose()
    // PointLight has no resources to free (no shadow map allocated).
  }

  // -------------------------------------------------------------------------
  // Update — called every frame from the render loop.
  // -------------------------------------------------------------------------

  update(
    nozzlePos_m: [number, number, number],
    nozzleDir_m: [number, number, number],
    snapshot: SnapshotJs | null,
    thrustRef_N: number,
    nozzleRadiusSceneUnits = this.cfg.baseRadiusM,
  ): void {
    if (!this._enabled) {
      this.group.visible = false
      this._currentIntensity = 0
      return
    }

    // ---- Sanitise inputs (Rule #12) ------------------------------------
    const thrust_N = snapshot && Number.isFinite(snapshot.thrust)
      ? Math.max(0, snapshot.thrust)
      : 0

    // ---- Derive intensity ratio ----------------------------------------
    let intensityRatio: number
    if (snapshot == null || thrust_N <= 0) {
      intensityRatio = 0
    } else if (!Number.isFinite(thrustRef_N) || thrustRef_N <= 0) {
      // No coupling — fall back to the base intensity (flat).
      intensityRatio = clamp01(this.cfg.baseIntensity / Math.max(this.cfg.maxIntensity, kSafeDenominator))
    } else {
      const ratio = thrust_N / Math.max(thrustRef_N, kSafeDenominator)
      intensityRatio = Math.min(kMaxThrustRatio, Math.max(0, ratio))
    }

    this._currentIntensity = intensityRatio

    // ---- Hide the group when below the cutoff --------------------------
    if (intensityRatio < kVisibilityCutoff) {
      this.group.visible = false
      this.light.intensity = 0
      this.ringMat.opacity = 0
      for (const material of this.flameMaterials) material.opacity = 0
      this.shockMat.opacity = 0
      return
    }

    this.group.visible = true

    // ---- Position & orient the ring ------------------------------------
    const sanePosX = safeNumber(nozzlePos_m[0])
    const sanePosY = safeNumber(nozzlePos_m[1])
    const sanePosZ = safeNumber(nozzlePos_m[2])
    kScratchPos.set(sanePosX, sanePosY, sanePosZ)
    this.group.position.copy(kScratchPos)

    let dx = safeNumber(nozzleDir_m[0])
    let dy = safeNumber(nozzleDir_m[1])
    let dz = safeNumber(nozzleDir_m[2])
    const dMag = Math.sqrt(dx * dx + dy * dy + dz * dz)
    if (dMag < kSafeDenominator) {
      // Default to -Y if direction is zero.
      dx = 0; dy = -1; dz = 0
    } else {
      dx /= dMag; dy /= dMag; dz /= dMag
    }
    kScratchDir.set(dx, dy, dz)
    this.group.quaternion.setFromUnitVectors(kLocalFlameAxis, kScratchDir)
    const nozzleRadius =
      Number.isFinite(nozzleRadiusSceneUnits) && nozzleRadiusSceneUnits > 0
        ? nozzleRadiusSceneUnits
        : this.cfg.baseRadiusM
    const thrustShape = Math.sqrt(intensityRatio)
    const flameLength =
      nozzleRadius *
      (kFlameLengthFloorRadii +
        (kFlameLengthAtFullThrustRadii - kFlameLengthFloorRadii) *
          thrustShape)
    this.ring.scale.setScalar(nozzleRadius / this.cfg.baseRadiusM)
    this.outerFlame.scale.set(nozzleRadius * 1.18, flameLength, nozzleRadius * 1.18)
    this.midFlame.scale.set(
      nozzleRadius * 0.76,
      flameLength * 0.72,
      nozzleRadius * 0.76,
    )
    this.coreFlame.scale.set(
      nozzleRadius * 0.38,
      flameLength * 0.48,
      nozzleRadius * 0.38,
    )
    for (let index = 0; index < this.shockDiamonds.length; index += 1) {
      const diamond = this.shockDiamonds[index]
      const station = 0.22 + index * 0.2
      const cellRadius = nozzleRadius * (0.34 - index * 0.055)
      diamond.position.set(0, flameLength * station, 0)
      diamond.scale.set(cellRadius, cellRadius * 1.9, cellRadius)
    }
    // Light sits at the ring centre.
    this.light.position.set(0, 0, 0)

    // ---- Colour interpolation: cool → hot via thrust ratio --------------
    this.mixedColor.copy(this.cfg.coolColor).lerp(this.cfg.hotColor, intensityRatio)
    this.ringMat.color.copy(this.mixedColor)
    this.light.color.copy(this.mixedColor)

    // ---- Intensity application -----------------------------------------
    this.ringMat.opacity = intensityRatio
    this.flameMaterials[0].opacity = 0.2 + intensityRatio * 0.24
    this.flameMaterials[1].opacity = 0.3 + intensityRatio * 0.34
    this.flameMaterials[2].opacity = 0.48 + intensityRatio * 0.46
    this.shockMat.opacity = 0.18 + intensityRatio * 0.5
    this.light.intensity = intensityRatio * this.cfg.maxIntensity
    this.light.distance = Math.max(kPointLightDistance_m, flameLength * 2.5)
  }
}
