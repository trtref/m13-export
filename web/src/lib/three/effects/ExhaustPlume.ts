// SPDX-License-Identifier: Apache-2.0
// web/src/lib/three/effects/ExhaustPlume.ts
//
// @req SR-UX-070 — New exhaust is emitted only while SnapshotJs.thrust > 0.
//   The attached hot flame cuts off immediately; cooled smoke remains in the
//   launch/world frame long enough to preserve the flown trail and pad cloud.
//   Emission density is proportional to thrust / thrust_ref and width expands
//   at low ambient pressure (high altitude).
//
// CATEGORY: design_only (DAL D visual effect — no flight code path).
//
// Phase R7.35 Phase B (Core Effects). Replaces the simpler
// `web/src/components/playground/particleSystem.ts::PlumeEmitter` with a
// physics-coupled implementation that reads `SnapshotJs.{thrust, altitude,
// mass, flightPhase}` directly. The legacy emitter stays available for
// backward compatibility until Page44Cinema integration cuts over.
//
// IEEE 754 audit (Rule #12 — adversarial input):
//   - `thrust < 0` or NaN/Inf → treated as 0 (no emission).
//   - `altitude` NaN/Inf → treated as 0.
//   - `mass < dryMassRef_kg` → propellantFraction = 0 (no coupling, no crash).
//   - `thrustRef_N = 0` → emit rate equals baseEmitRate flat (no coupling).
//   - `dryMassRef_kg = 0` → propellantFraction defaults to 1 (no shift coupling).
//   - All divisions guarded with `Math.max(denom, 1e-6)`.
//
// Determinism note (Rule #20): the plume uses `Math.random()` for spread
// jitter. This is acceptable for DAL D visual effects — the rocket
// trajectory itself is deterministic (driven by the C++ Simulator); only
// the *visual* particle scatter is non-seeded. Do NOT promote this code
// to flight CATEGORY.

import * as THREE from 'three'
import type { SnapshotJs } from '@/lib/wasm/sim-types'

// ---------------------------------------------------------------------------
// Constants
// ---------------------------------------------------------------------------

/** Thrust below this is treated as no emission (numerical floor, Rule #12). */
const kThrustEmitThreshold_N = 1.0

/** Generic denominator floor for divisions (Rule #12). */
const kSafeDenominator = 1e-6

/** Altitude that saturates the low-pressure expansion factor (m). */
const kAltitudeSaturation_m = 50_000

/**
 * Phase int → "definitely no thrust" lookup.
 *
 * Matches `core_cpp/include/jihad/dynamics/flight_phase.hpp`:
 *   0 Init / 1 Loaded / 2 Armed / 3 Ignite / 4 Liftoff / 5 Boost /
 *   6 Coast / 7 Apogee / 8 Descent / 9 Stage / 10 Drogue /
 *   11 Terminal / 12 Impact / 13 Crashed / 14 Recovery
 *
 * We block emission unconditionally in Coast/Apogee/Descent/Drogue/Impact/
 * Crashed/Recovery — even if the C++ Simulator briefly carries residual
 * `thrust > 0` from the last tick (defensive: spec says "no emission in
 * Coast/Apogee"). Boost/Ignite/Liftoff/Stage gate on the thrust value.
 */
const kNoThrustPhases = new Set<number>([
  6,   // Coast
  7,   // Apogee
  8,   // Descent
  10,  // Drogue
  12,  // Impact
  13,  // Crashed
  14,  // Recovery
])

/** Point-sprite sizing bounds in screen pixels. */
const kPlumeStartDiameterNozzleRadii = 0.75
const kPlumeEndDiameterNozzleRadii = 8.5
const kPlumePerspectiveScalePx = 520
const kPlumeMaxPointSize_px = 38
const kPlumeMaxAltitudePointScale = 1.35

// ---------------------------------------------------------------------------
// Shaders
// ---------------------------------------------------------------------------

// J-CINEMA-REALISM.4 — volumetric-smoke point sprites.
//
// The plume now reads as a billowing exhaust cloud instead of a spray of hard
// additive dots. Three changes carry the look:
//   1. Particles grow over their life (a tight hot puff at the nozzle expands
//      into a soft smoke ball) while staying screen-bounded, so a near-camera
//      puff cannot become a giant circular overlay around the rocket.
//   2. A soft GAUSSIAN falloff (not a hard disk) so heavily-overlapping sprites
//      composite into a continuous volume with no visible sprite edges.
//   3. ALPHA (normal) blending, not additive: smoke OCCLUDES — additive washed
//      out entirely against the new bright daytime sky (additive over white =
//      white). The hot near-nozzle tint stays bright enough to catch bloom.
const PLUME_VERTEX_SHADER = /* glsl */ `
attribute float aAge;        // 0..1 normalized over particle lifetime
attribute float aLifetime;   // seconds (passed for completeness)
attribute float aSize;       // per-particle size multiplier (billow variation)
uniform float uAltitudeFactor;  // 0..1 (low pressure widens the plume)
uniform float uNozzleRadius;    // authored exit radius in current scene units
varying float vAge;
varying float vAgeSeconds;
varying float vSize;
void main() {
  vAge = aAge;
  vAgeSeconds = aAge * aLifetime;
  vSize = aSize;
  vec4 mvPosition = modelViewMatrix * vec4(position, 1.0);
  // Billowing growth: small hot puff → large soft smoke ball. The eased ramp
  // (age^0.6) grows fast early then settles, like real entrained smoke.
  float grow = 1.0 - exp(-vAgeSeconds / 0.75);
  float diameterWorld = max(uNozzleRadius, 0.001) * mix(${kPlumeStartDiameterNozzleRadii.toFixed(2)}, ${kPlumeEndDiameterNozzleRadii.toFixed(2)}, grow);
  float altScale = mix(1.0, ${kPlumeMaxAltitudePointScale.toFixed(2)}, uAltitudeFactor);  // low pressure widens it
  // Convert authored world diameter to screen pixels. This keeps smoke tied to
  // the nozzle instead of creating the old fixed-size camera-facing blocks.
  float pointSize_px = diameterWorld * aSize * altScale * ${kPlumePerspectiveScalePx.toFixed(1)} / max(-mvPosition.z, 0.1);
  gl_PointSize = min(pointSize_px, ${kPlumeMaxPointSize_px.toFixed(1)});
  // Keep lifetime reachable to avoid the attribute being stripped by drivers.
  if (aLifetime < 0.0) gl_PointSize = 0.0;
  gl_Position = projectionMatrix * mvPosition;
}
`

const PLUME_FRAGMENT_SHADER = /* glsl */ `
precision mediump float;
uniform vec3 uBaseColor;
uniform vec3 uTipColor;
uniform float uPropellantFraction;  // 1.0 = full propellant, 0.0 = empty
varying float vAge;
varying float vAgeSeconds;
varying float vSize;
void main() {
  // Soft gaussian puff — density peaks at the centre and falls smoothly to 0
  // at the rim so overlapping sprites blend into a seamless volume.
  vec2 uv = gl_PointCoord - vec2(0.5);
  float r2 = dot(uv, uv);              // 0 at centre … 0.5 at corner
  float density = exp(-r2 * 7.0);      // gaussian falloff
  // Hot exhaust at the nozzle (vAge≈0) cooling to grey smoke (vAge≈1).
  vec3 c = mix(uBaseColor, uTipColor, smoothstep(0.08, 0.9, vAgeSeconds));
  // Opacity envelope: fade IN over the first 12% (no hard pop at spawn), then
  // dissipate as the smoke ages + dilutes. Per-sprite opacity is modest so the
  // accumulated overlap builds the volume rather than any single sprite.
  float fadeIn = smoothstep(0.0, 0.08, vAgeSeconds);
  float fadeOut = 1.0 - smoothstep(0.72, 1.0, vAge);
  float alpha = density * fadeIn * fadeOut * 0.14 * uPropellantFraction;
  if (alpha < 0.003) discard;
  gl_FragColor = vec4(c, alpha);
}
`

// ---------------------------------------------------------------------------
// Public surface
// ---------------------------------------------------------------------------

// J-R7.32.x Rule #14 closure (2026-05-24) — 4 half-camelCase outliers
// renamed to full camelCase: baseEmitRate_per_s → baseEmitRatePerS,
// baseLifetime_s → baseLifetimeS, baseExhaustSpeed_m_s → baseExhaustSpeedMS,
// coneAngle_deg → coneAngleDeg. Mirrors the `wallThicknessMm` precedent
// on FrameSpec (web/src/types/vehicle.ts:70). Fields are DAL D — do not
// cross to Python — but Rule #14 fires on any TS interface to keep
// authoring discipline uniform.
export interface ExhaustPlumeConfig {
  /** Maximum simultaneous particles in the pool (fixed pool, no realloc). */
  maxParticles?: number
  /** Particles spawned per second at thrust = thrustRef (full coupling). */
  baseEmitRatePerS?: number
  /** Base particle lifetime (scaled up with altitude). */
  baseLifetimeS?: number
  /** Mean exit velocity along the exhaust axis in scene units/sec. */
  baseExhaustSpeedMS?: number
  /** Half-angle of the divergence cone. */
  coneAngleDeg?: number
  /** Hot tip colour at the nozzle (vAge = 0). */
  baseColor?: THREE.Color
  /** Cool tail colour at end-of-life (vAge = 1). */
  tipColor?: THREE.Color
}

/** Frozen defaults — `Required<ExhaustPlumeConfig>` filled in the ctor. */
const kDefaultPlumeCfg = {
  // J-CINEMA-REALISM.4 — a denser, slower, longer-lived pool reads as a
  // billowing smoke column rather than a thin spark spray. The larger pool
  // (1400) keeps the volume continuous now that each sprite grows ~10×; the
  // lower exit speed + longer life let puffs decelerate, expand, and linger
  // (drag is applied in `advance`).
  maxParticles: 12000,
  baseEmitRatePerS: 420,
  baseLifetimeS: 26,
  baseExhaustSpeedMS: 18,
  coneAngleDeg: 9,
} as const

/**
 * J-CINEMA-REALISM.4 — per-second velocity damping (drag). Exhaust shoots out
 * fast then rapidly entrains air + slows, so the smoke balloons near the nozzle
 * and hangs. ~6 ⇒ velocity halves roughly every 0.12 s.
 */
const kPlumeDragPerS = 3.0

/**
 * Lateral turbulence amplitude (scene units/s of wobble) that grows with age,
 * giving the column its billowing, curling edge instead of a straight cone.
 */
const kPlumeTurbulenceNozzleRadiiPerS = 6.5

/** Slow upward drift of cooled smoke left in the launch/world frame. */
const kSmokeBuoyancyMS = 0.22

// ---------------------------------------------------------------------------
// Particle pool (Float32Arrays — no GC pressure per tick)
// ---------------------------------------------------------------------------

interface ParticlePool {
  positions_m: Float32Array   // capacity * 3
  velocities_m_s: Float32Array  // capacity * 3
  ages_s: Float32Array        // capacity (>= 0 alive, < 0 dead)
  lifetimes_s: Float32Array   // capacity
  normAges: Float32Array      // capacity (aAge attribute, clamped 0..1)
  // J-CINEMA-REALISM.4 — per-particle randomness for the smoke look:
  //   seeds:    phase for the turbulent lateral wobble (curling edge).
  //   sizeMul:  size variation so puffs aren't all the same diameter (aSize).
  seeds: Float32Array         // capacity (0..2π)
  sizeMul: Float32Array       // capacity (aSize attribute, ~0.6..1.4)
  alive: number
  nextSlot: number
}

function makePool(capacity: number): ParticlePool {
  return {
    positions_m: new Float32Array(capacity * 3),
    velocities_m_s: new Float32Array(capacity * 3),
    ages_s: new Float32Array(capacity).fill(-1),
    lifetimes_s: new Float32Array(capacity).fill(1),
    normAges: new Float32Array(capacity),
    seeds: new Float32Array(capacity),
    sizeMul: new Float32Array(capacity).fill(1),
    alive: 0,
    nextSlot: 0,
  }
}

/** Ring-buffer slot allocator. Mirrors particleSystem.ts::nextSlot(). */
function takeSlot(pool: ParticlePool, capacity: number): number {
  for (let i = 0; i < capacity; ++i) {
    const idx = (pool.nextSlot + i) % capacity
    if (pool.ages_s[idx] < 0) {
      pool.nextSlot = (idx + 1) % capacity
      return idx
    }
  }
  // Pool full — overwrite the oldest slot.
  const idx = pool.nextSlot
  pool.nextSlot = (pool.nextSlot + 1) % capacity
  return idx
}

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

function vec3Length(x: number, y: number, z: number): number {
  return Math.sqrt(x * x + y * y + z * z)
}

// ---------------------------------------------------------------------------
// ExhaustPlume — physics-coupled plume effect
// ---------------------------------------------------------------------------

export class ExhaustPlume {
  readonly points: THREE.Points
  private readonly geom: THREE.BufferGeometry
  private readonly mat: THREE.ShaderMaterial
  private readonly pool: ParticlePool
  private readonly cfg: Required<ExhaustPlumeConfig>
  private readonly coneHalfSin: number
  private readonly posAttr: THREE.BufferAttribute
  private readonly ageAttr: THREE.BufferAttribute
  private readonly lifetimeAttr: THREE.BufferAttribute
  private readonly sizeAttr: THREE.BufferAttribute

  private _enabled = true
  private _emitting = false
  private _currentEmitRate_per_s = 0
  private _spawnAccum = 0
  private _currentNozzleRadiusSceneUnits = 0.04
  private _worldAnchored = false
  private _renderOriginSceneUnits: [number, number, number] = [0, 0, 0]

  constructor(config: ExhaustPlumeConfig = {}) {
    this.cfg = {
      maxParticles: config.maxParticles ?? kDefaultPlumeCfg.maxParticles,
      baseEmitRatePerS: config.baseEmitRatePerS ?? kDefaultPlumeCfg.baseEmitRatePerS,
      baseLifetimeS: config.baseLifetimeS ?? kDefaultPlumeCfg.baseLifetimeS,
      baseExhaustSpeedMS: config.baseExhaustSpeedMS ?? kDefaultPlumeCfg.baseExhaustSpeedMS,
      coneAngleDeg: config.coneAngleDeg ?? kDefaultPlumeCfg.coneAngleDeg,
      // J-CINEMA-REALISM.4 — hot orange exhaust at the nozzle cooling to a
      // light warm-grey smoke (was a dark blue-grey that read as soot dots).
      baseColor: config.baseColor ?? new THREE.Color(0.92, 0.78, 0.56),
      tipColor: config.tipColor ?? new THREE.Color(0.48, 0.47, 0.46),
    }

    const coneHalfRad = (Math.max(0, this.cfg.coneAngleDeg) * Math.PI) / 360.0
    this.coneHalfSin = Math.sin(coneHalfRad)

    this.pool = makePool(this.cfg.maxParticles)

    this.geom = new THREE.BufferGeometry()
    this.posAttr = new THREE.BufferAttribute(this.pool.positions_m, 3)
    this.ageAttr = new THREE.BufferAttribute(this.pool.normAges, 1)
    this.lifetimeAttr = new THREE.BufferAttribute(this.pool.lifetimes_s, 1)
    this.sizeAttr = new THREE.BufferAttribute(this.pool.sizeMul, 1)
    this.posAttr.setUsage(THREE.DynamicDrawUsage)
    this.ageAttr.setUsage(THREE.DynamicDrawUsage)
    this.sizeAttr.setUsage(THREE.DynamicDrawUsage)
    this.geom.setAttribute('position', this.posAttr)
    this.geom.setAttribute('aAge', this.ageAttr)
    this.geom.setAttribute('aLifetime', this.lifetimeAttr)
    this.geom.setAttribute('aSize', this.sizeAttr)

    this.mat = new THREE.ShaderMaterial({
      uniforms: {
        uBaseColor: { value: this.cfg.baseColor.clone() },
        uTipColor: { value: this.cfg.tipColor.clone() },
        uAltitudeFactor: { value: 0 },
        uPropellantFraction: { value: 1 },
        uNozzleRadius: { value: this._currentNozzleRadiusSceneUnits },
      },
      vertexShader: PLUME_VERTEX_SHADER,
      fragmentShader: PLUME_FRAGMENT_SHADER,
      transparent: true,
      depthWrite: false,
      // J-CINEMA-REALISM.4 — NormalBlending so smoke occludes (additive washed
      // out against the new bright sky). The hot-core tint stays bright enough
      // for the bloom pass to halo the nozzle.
      blending: THREE.NormalBlending,
    })

    this.points = new THREE.Points(this.geom, this.mat)
    this.points.frustumCulled = false
    // Park every slot at the "dead" sentinel so they don't render before
    // the first update (Float32Array zero-init would put them at the origin).
    this.parkAllDead()
  }

  // -------------------------------------------------------------------------
  // Accessors (test-facing)
  // -------------------------------------------------------------------------

  get aliveCount(): number {
    return this.pool.alive
  }

  get currentEmitRate_per_s(): number {
    return this._currentEmitRate_per_s
  }

  get emitting(): boolean {
    return this._emitting
  }

  // -------------------------------------------------------------------------
  // Controls
  // -------------------------------------------------------------------------

  setEnabled(on: boolean): void {
    this._enabled = on
    this.points.visible = on
    if (!on) {
      this._emitting = false
      this._currentEmitRate_per_s = 0
    }
  }

  dispose(): void {
    this.geom.dispose()
    this.mat.dispose()
  }

  // -------------------------------------------------------------------------
  // Update — called every frame from the render loop.
  // -------------------------------------------------------------------------

  update(
    dt_s: number,
    nozzlePos_m: [number, number, number],
    nozzleDir_m: [number, number, number],
    snapshot: SnapshotJs | null,
    thrustRef_N: number,
    dryMassRef_kg: number,
    nozzleRadiusSceneUnits = this._currentNozzleRadiusSceneUnits,
    worldAnchorSceneUnits: [number, number, number] | null = null,
  ): void {
    const safeDt_s = Math.max(0, safeNumber(dt_s))

    // ---- Sanitise inputs (Rule #12 adversarial guard) -------------------
    const thrust_N = snapshot && Number.isFinite(snapshot.thrust)
      ? Math.max(0, snapshot.thrust)
      : 0
    const altitude_m = snapshot && Number.isFinite(snapshot.altitude)
      ? Math.max(0, snapshot.altitude)
      : 0
    const mass_kg = snapshot && Number.isFinite(snapshot.mass)
      ? Math.max(0, snapshot.mass)
      : 0
    const phase = snapshot && Number.isFinite(snapshot.flightPhase)
      ? snapshot.flightPhase | 0
      : -1

    // Block emission in coast / apogee / descent / crashed / recovery
    // regardless of residual thrust value. Otherwise gate on thrust.
    const phaseBlocksThrust = phase >= 0 && kNoThrustPhases.has(phase)
    const thrustAboveThreshold = thrust_N >= kThrustEmitThreshold_N
    const shouldEmit = this._enabled
      && snapshot != null
      && thrustAboveThreshold
      && !phaseBlocksThrust

    // Emit rate ∝ thrust/thrustRef, clamped to [0, 1.5].
    let emitRate_per_s = 0
    if (shouldEmit) {
      if (thrustRef_N > 0 && Number.isFinite(thrustRef_N)) {
        const ratio = thrust_N / Math.max(thrustRef_N, kSafeDenominator)
        emitRate_per_s = this.cfg.baseEmitRatePerS * Math.min(1.5, Math.max(0, ratio))
      } else {
        // thrustRef = 0 → flat coupling (no scaling).
        emitRate_per_s = this.cfg.baseEmitRatePerS
      }
    }

    this._emitting = shouldEmit && emitRate_per_s > 0
    this._currentEmitRate_per_s = emitRate_per_s

    // Altitude expansion factor (0..1).
    const altitudeFactor = clamp01(altitude_m / kAltitudeSaturation_m)
    this.mat.uniforms.uAltitudeFactor.value = altitudeFactor
    this._currentNozzleRadiusSceneUnits =
      Number.isFinite(nozzleRadiusSceneUnits) && nozzleRadiusSceneUnits > 0
        ? nozzleRadiusSceneUnits
        : 0.04
    this.mat.uniforms.uNozzleRadius.value = this._currentNozzleRadiusSceneUnits

    const nextWorldAnchored =
      worldAnchorSceneUnits !== null &&
      worldAnchorSceneUnits.every(Number.isFinite)
    if (nextWorldAnchored !== this._worldAnchored) {
      // Coordinate systems cannot be mixed in one pool. A World/3D toggle is
      // an explicit render-mode transition, so discard only the old visual
      // particles while preserving the source replay state.
      this.clearPool()
      this._worldAnchored = nextWorldAnchored
    }
    this._renderOriginSceneUnits = nextWorldAnchored
      ? [
          worldAnchorSceneUnits[0],
          worldAnchorSceneUnits[1],
          worldAnchorSceneUnits[2],
        ]
      : [0, 0, 0]

    // Lifetime stretches with altitude (low pressure = longer plume).
    const lifetime_s = this.cfg.baseLifetimeS * (1.0 + altitudeFactor * 0.8)

    // Propellant fraction: (mass - dryMassRef) / dryMassRef, clamped [0, 1].
    let propellantFraction = 1
    if (dryMassRef_kg > 0 && Number.isFinite(dryMassRef_kg)) {
      const propMass = mass_kg - dryMassRef_kg
      propellantFraction = clamp01(propMass / Math.max(dryMassRef_kg, kSafeDenominator))
    }
    this.mat.uniforms.uPropellantFraction.value = propellantFraction

    // ---- Spawn new particles --------------------------------------------
    if (this._emitting && safeDt_s > 0) {
      this._spawnAccum += safeDt_s * emitRate_per_s
      const toSpawn = Math.floor(this._spawnAccum)
      this._spawnAccum -= toSpawn
      for (let i = 0; i < toSpawn; ++i) {
        this.spawnOne(
          nozzlePos_m,
          nozzleDir_m,
          lifetime_s,
          this._currentNozzleRadiusSceneUnits,
          this._renderOriginSceneUnits,
        )
      }
    }

    // ---- Advance live particles -----------------------------------------
    this.advance(safeDt_s)

    // ---- Push to GPU ----------------------------------------------------
    this.syncGpuAttributes()
  }

  // -------------------------------------------------------------------------
  // Internals
  // -------------------------------------------------------------------------

  private spawnOne(
    nozzle_m: [number, number, number],
    direction_m: [number, number, number],
    lifetime_s: number,
    nozzleRadiusSceneUnits: number,
    worldAnchorSceneUnits: [number, number, number],
  ): void {
    const cap = this.cfg.maxParticles
    const idx = takeSlot(this.pool, cap)
    const ix = idx * 3

    const sanePos: [number, number, number] = [
      safeNumber(nozzle_m[0]) + worldAnchorSceneUnits[0],
      safeNumber(nozzle_m[1]) + worldAnchorSceneUnits[1],
      safeNumber(nozzle_m[2]) + worldAnchorSceneUnits[2],
    ]

    // Normalise direction; if zero-length, default to -Y (downward).
    let dx = safeNumber(direction_m[0])
    let dy = safeNumber(direction_m[1])
    let dz = safeNumber(direction_m[2])
    const dMag = vec3Length(dx, dy, dz)
    if (dMag < kSafeDenominator) {
      dx = 0
      dy = -1
      dz = 0
    } else {
      dx /= dMag
      dy /= dMag
      dz /= dMag
    }

    // Add a small lateral jitter inside the divergence cone. We pick a
    // random unit vector in the plane perpendicular to the exhaust axis
    // and tilt by the cone half-angle.
    const theta = Math.random() * Math.PI * 2
    const r = Math.random() * this.coneHalfSin  // radial in cone

    // Build an orthonormal frame around the exhaust axis.
    // Pick an arbitrary up vector that is not parallel to (dx,dy,dz).
    const upx = Math.abs(dy) < 0.99 ? 0 : 1
    const upy = Math.abs(dy) < 0.99 ? 1 : 0
    const upz = 0
    // tangent = normalise(up × dir)
    let tx = upy * dz - upz * dy
    let ty = upz * dx - upx * dz
    let tz = upx * dy - upy * dx
    const tMag = vec3Length(tx, ty, tz)
    if (tMag > kSafeDenominator) {
      tx /= tMag
      ty /= tMag
      tz /= tMag
    } else {
      tx = 1
      ty = 0
      tz = 0
    }
    // bitangent = dir × tangent
    const bx = dy * tz - dz * ty
    const by = dz * tx - dx * tz
    const bz = dx * ty - dy * tx

    const offsetX = Math.cos(theta) * tx + Math.sin(theta) * bx
    const offsetY = Math.cos(theta) * ty + Math.sin(theta) * by
    const offsetZ = Math.cos(theta) * tz + Math.sin(theta) * bz

    // Spawn across the physical exit disk so the smoke column begins at the
    // nozzle area rather than from a mathematical point/laser line.
    const diskRadius =
      Math.sqrt(Math.random()) * nozzleRadiusSceneUnits * 0.72
    const diskTheta = Math.random() * Math.PI * 2
    this.pool.positions_m[ix] =
      sanePos[0] +
      (Math.cos(diskTheta) * tx + Math.sin(diskTheta) * bx) * diskRadius
    this.pool.positions_m[ix + 1] =
      sanePos[1] +
      (Math.cos(diskTheta) * ty + Math.sin(diskTheta) * by) * diskRadius
    this.pool.positions_m[ix + 2] =
      sanePos[2] +
      (Math.cos(diskTheta) * tz + Math.sin(diskTheta) * bz) * diskRadius

    const speed = this.cfg.baseExhaustSpeedMS
    const vx = dx * speed + offsetX * speed * r
    const vy = dy * speed + offsetY * speed * r
    const vz = dz * speed + offsetZ * speed * r

    this.pool.velocities_m_s[ix] = vx
    this.pool.velocities_m_s[ix + 1] = vy
    this.pool.velocities_m_s[ix + 2] = vz
    this.pool.ages_s[idx] = 0
    this.pool.lifetimes_s[idx] = Math.max(0.05, lifetime_s)
    this.pool.normAges[idx] = 0
    // J-CINEMA-REALISM.4 — per-particle turbulence phase + size variation so
    // the column billows and the puffs vary in diameter (no clone-stamp look).
    this.pool.seeds[idx] = Math.random() * Math.PI * 2
    this.pool.sizeMul[idx] = 0.6 + Math.random() * 0.8
  }

  private advance(dt_s: number): void {
    if (dt_s <= 0) {
      // Even with no time-step, recount live particles in case the pool
      // changed externally (defensive — keeps `aliveCount` honest).
      this.recountAlive()
      return
    }
    const cap = this.cfg.maxParticles
    let alive = 0
    for (let i = 0; i < cap; ++i) {
      const age = this.pool.ages_s[i]
      if (age < 0) continue
      const lifetime = this.pool.lifetimes_s[i]
      const newAge = age + dt_s
      if (newAge >= lifetime) {
        this.pool.ages_s[i] = -1
        this.pool.normAges[i] = 1
        continue
      }
      this.pool.ages_s[i] = newAge
      const normAge = newAge / Math.max(lifetime, kSafeDenominator)
      const nAge = normAge < 0 ? 0 : (normAge > 1 ? 1 : normAge)
      this.pool.normAges[i] = nAge

      // J-CINEMA-REALISM.4 — drag: exhaust entrains air and decelerates fast,
      // so the smoke balloons near the nozzle and hangs instead of streaking
      // away in a straight line. Exponential-ish damping per frame.
      const damp = Math.max(0, 1 - kPlumeDragPerS * dt_s)
      const ix = i * 3
      this.pool.velocities_m_s[ix] *= damp
      this.pool.velocities_m_s[ix + 1] *= damp
      this.pool.velocities_m_s[ix + 2] *= damp

      // Lateral turbulent wobble that grows with age → the curling smoke edge.
      const seed = this.pool.seeds[i]
      const turb =
        kPlumeTurbulenceNozzleRadiiPerS *
        this._currentNozzleRadiusSceneUnits *
        nAge *
        dt_s
      const wobX = Math.sin(seed + newAge * 5.0) * turb
      const wobZ = Math.cos(seed * 1.3 + newAge * 4.3) * turb

      this.pool.positions_m[ix] += this.pool.velocities_m_s[ix] * dt_s + wobX
      this.pool.positions_m[ix + 1] +=
        this.pool.velocities_m_s[ix + 1] * dt_s +
        kSmokeBuoyancyMS * nAge * dt_s
      this.pool.positions_m[ix + 2] += this.pool.velocities_m_s[ix + 2] * dt_s + wobZ
      alive++
    }
    this.pool.alive = alive
  }

  private recountAlive(): void {
    let alive = 0
    for (let i = 0; i < this.cfg.maxParticles; ++i) {
      if (this.pool.ages_s[i] >= 0) alive++
    }
    this.pool.alive = alive
  }

  private syncGpuAttributes(): void {
    const cap = this.cfg.maxParticles
    const posBuf = this.posAttr.array as Float32Array
    for (let i = 0; i < cap; ++i) {
      const ix = i * 3
      if (this.pool.ages_s[i] < 0) {
        // Park dead particles far from view.
        posBuf[ix] = 1e6
        posBuf[ix + 1] = 1e6
        posBuf[ix + 2] = 1e6
      } else {
        posBuf[ix] =
          this.pool.positions_m[ix] - this._renderOriginSceneUnits[0]
        posBuf[ix + 1] =
          this.pool.positions_m[ix + 1] - this._renderOriginSceneUnits[1]
        posBuf[ix + 2] =
          this.pool.positions_m[ix + 2] - this._renderOriginSceneUnits[2]
      }
    }
    this.posAttr.needsUpdate = true
    this.ageAttr.needsUpdate = true
    // J-CINEMA-REALISM.4 — `aSize` is written at spawn into the same backing
    // array; flag it so the per-particle size variation reaches the GPU.
    this.sizeAttr.needsUpdate = true
  }

  private parkAllDead(): void {
    const cap = this.cfg.maxParticles
    const posBuf = this.posAttr.array as Float32Array
    for (let i = 0; i < cap; ++i) {
      const ix = i * 3
      posBuf[ix] = 1e6
      posBuf[ix + 1] = 1e6
      posBuf[ix + 2] = 1e6
    }
    this.posAttr.needsUpdate = true
  }

  private clearPool(): void {
    this.pool.ages_s.fill(-1)
    this.pool.normAges.fill(1)
    this.pool.alive = 0
    this.pool.nextSlot = 0
    this._spawnAccum = 0
    this.parkAllDead()
  }
}
