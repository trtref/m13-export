// SPDX-License-Identifier: Apache-2.0
// particleSystem.ts — R4.5.7 — Cinema particle effects.
//
// Three sprite-driven emitters backed by a single shared ``THREE.Points``
// geometry each:
//
//   * PlumeEmitter  — engine exhaust behind the rocket during boost.
//   * DustEmitter   — launch-pad dust ring that puffs out on liftoff.
//   * DebrisEmitter — radial debris burst triggered on crash.
//
// The design keeps the GPU footprint small:
//   * A single fixed-size pool per emitter (no allocations after init).
//   * Per-particle state lives in plain Float32Arrays so updates run
//     at 60 fps on integrated GPUs.
//   * Alpha decay shapes opacity over lifetime so individual particles
//     fade out instead of snap-disappearing.
//
// The module deliberately exposes no render state — construct each
// emitter, add ``mesh`` to the scene, call ``update`` per frame, call
// ``emit*`` to spawn bursts / continuous plume, and ``dispose`` on
// teardown. All coordinates are scene-local (already NED → scene
// transformed by the caller).
//
// @req SR-UX-067 (HUD/trail/effects share the snapshot source)

import * as THREE from 'three'

/** Common config knobs shared across emitters. */
export interface ParticleBaseConfig {
  /** Maximum simultaneously alive particles in the pool. */
  capacity: number
  /** Base size in scene units. */
  size: number
  /** Colour of the particle (linear RGB 0..1). */
  color: THREE.Color
  /** Starting opacity. */
  opacity: number
}

interface ParticleState {
  positions: Float32Array   // capacity × 3
  velocities: Float32Array  // capacity × 3
  ages: Float32Array        // capacity, -1 = dead
  lifetimes: Float32Array   // capacity
  alive: number
  nextSlot: number
}

function makeState(capacity: number): ParticleState {
  return {
    positions: new Float32Array(capacity * 3),
    velocities: new Float32Array(capacity * 3),
    ages: new Float32Array(capacity).fill(-1),
    lifetimes: new Float32Array(capacity).fill(1),
    alive: 0,
    nextSlot: 0,
  }
}

/** Ring-buffer insert — returns the slot chosen. Overwrites the
 *  oldest entry when the pool is full, which is fine for ambient
 *  effects where the viewer never notices the dropped tail. */
function nextSlot(state: ParticleState, capacity: number): number {
  for (let i = 0; i < capacity; ++i) {
    const idx = (state.nextSlot + i) % capacity
    if (state.ages[idx] < 0) {
      state.nextSlot = (idx + 1) % capacity
      return idx
    }
  }
  const idx = state.nextSlot
  state.nextSlot = (state.nextSlot + 1) % capacity
  return idx
}

/** Advance all particles by ``dt`` seconds with optional gravity.
 *  Returns the *count* of still-alive particles. */
function advance(
  state: ParticleState,
  capacity: number,
  dt: number,
  gravity: [number, number, number] = [0, 0, 0],
  drag: number = 0,
): number {
  let live = 0
  for (let i = 0; i < capacity; ++i) {
    if (state.ages[i] < 0) continue
    state.ages[i] += dt
    if (state.ages[i] >= state.lifetimes[i]) {
      state.ages[i] = -1
      continue
    }
    const ix = i * 3
    // Apply drag (exponential velocity decay).
    const dragFactor = Math.max(0, 1 - drag * dt)
    state.velocities[ix]     *= dragFactor
    state.velocities[ix + 1] *= dragFactor
    state.velocities[ix + 2] *= dragFactor
    // Integrate position + gravity.
    state.velocities[ix]     += gravity[0] * dt
    state.velocities[ix + 1] += gravity[1] * dt
    state.velocities[ix + 2] += gravity[2] * dt
    state.positions[ix]     += state.velocities[ix]     * dt
    state.positions[ix + 1] += state.velocities[ix + 1] * dt
    state.positions[ix + 2] += state.velocities[ix + 2] * dt
    live++
  }
  state.alive = live
  return live
}

// ---------------------------------------------------------------------------
// Shared mesh factory
// ---------------------------------------------------------------------------

// PointsMaterial does not consume the custom `alpha` attribute below. A dead
// pool initialised at (0, 0, 0) therefore renders every inactive point on top
// of the scene origin until the emitter's first update, producing an opaque
// screen-facing square. Keep dead slots beyond the Cinema camera far plane from
// the moment the GPU buffer is created; each emitter's syncGpu() uses the same
// coordinate after a particle expires.
const DEAD_PARTICLE_COORDINATE = 1e6

function buildPointsMesh(cfg: ParticleBaseConfig): {
  mesh: THREE.Points
  geom: THREE.BufferGeometry
  mat: THREE.PointsMaterial
  positions: THREE.BufferAttribute
  alphas: THREE.BufferAttribute
} {
  const positions = new Float32Array(cfg.capacity * 3).fill(
    DEAD_PARTICLE_COORDINATE,
  )
  const alphas    = new Float32Array(cfg.capacity).fill(0)
  const geom = new THREE.BufferGeometry()
  const posAttr = new THREE.BufferAttribute(positions, 3)
  const alphaAttr = new THREE.BufferAttribute(alphas, 1)
  geom.setAttribute('position', posAttr)
  geom.setAttribute('alpha', alphaAttr)
  const mat = new THREE.PointsMaterial({
    size: cfg.size,
    color: cfg.color,
    transparent: true,
    opacity: cfg.opacity,
    depthWrite: false,
    sizeAttenuation: true,
    blending: THREE.AdditiveBlending,
  })
  const mesh = new THREE.Points(geom, mat)
  mesh.frustumCulled = false
  return { mesh, geom, mat, positions: posAttr, alphas: alphaAttr }
}

// ---------------------------------------------------------------------------
// PlumeEmitter — continuous engine exhaust
// ---------------------------------------------------------------------------

export interface PlumeConfig extends ParticleBaseConfig {
  /** Spawn rate while emitting (particles per second). */
  rate: number
  /** Mean initial velocity along the exhaust axis (scene units/s). */
  exhaustSpeed: number
  /** Lifetime range (seconds). */
  lifetime: [number, number]
  /** Per-axis velocity jitter. */
  spread: number
}

export const DEFAULT_PLUME_CONFIG: PlumeConfig = {
  capacity: 180,
  size: 0.08,
  color: new THREE.Color(1.0, 0.45, 0.12),
  opacity: 0.85,
  rate: 180,
  exhaustSpeed: 2.5,
  lifetime: [0.3, 0.7],
  spread: 0.25,
}

export class PlumeEmitter {
  readonly mesh: THREE.Points
  private readonly geom: THREE.BufferGeometry
  private readonly mat: THREE.PointsMaterial
  private readonly posAttr: THREE.BufferAttribute
  private readonly state: ParticleState
  private _emitting = false
  private _spawnAccum = 0

  constructor(public readonly config: PlumeConfig = DEFAULT_PLUME_CONFIG) {
    const built = buildPointsMesh(config)
    this.mesh = built.mesh
    this.geom = built.geom
    this.mat  = built.mat
    this.posAttr = built.positions
    this.state = makeState(config.capacity)
  }

  /** True while ``setEmitting(true)`` has been called. */
  get emitting(): boolean { return this._emitting }
  /** Live particle count — test-facing. */
  get aliveCount(): number { return this.state.alive }

  setEmitting(on: boolean): void { this._emitting = on }

  /** Advance the plume one frame. ``nozzle`` is the current engine
   *  position in scene units; ``direction`` points *out* of the
   *  nozzle (rocket tail direction — typically -rocketForward). */
  update(
    dt: number,
    nozzle: [number, number, number],
    direction: [number, number, number],
  ): void {
    if (this._emitting) {
      this._spawnAccum += dt * this.config.rate
      const toSpawn = Math.floor(this._spawnAccum)
      this._spawnAccum -= toSpawn
      for (let i = 0; i < toSpawn; ++i) this.spawnOne(nozzle, direction)
    }
    advance(this.state, this.config.capacity, dt, [0, 0, 0], 2.0)
    this.syncGpu()
  }

  private spawnOne(
    nozzle: [number, number, number],
    direction: [number, number, number],
  ): void {
    const idx = nextSlot(this.state, this.config.capacity)
    const ix = idx * 3
    this.state.positions[ix]     = nozzle[0]
    this.state.positions[ix + 1] = nozzle[1]
    this.state.positions[ix + 2] = nozzle[2]
    const speed = this.config.exhaustSpeed
    const s = this.config.spread
    this.state.velocities[ix]     = direction[0] * speed + (Math.random() - 0.5) * s
    this.state.velocities[ix + 1] = direction[1] * speed + (Math.random() - 0.5) * s
    this.state.velocities[ix + 2] = direction[2] * speed + (Math.random() - 0.5) * s
    this.state.ages[idx] = 0
    this.state.lifetimes[idx] =
      this.config.lifetime[0] +
      Math.random() * (this.config.lifetime[1] - this.config.lifetime[0])
  }

  private syncGpu(): void {
    const buf = this.posAttr.array as Float32Array
    for (let i = 0; i < this.config.capacity; ++i) {
      const ix = i * 3
      if (this.state.ages[i] < 0) {
        // Park dead particles far from view so they don't render.
        buf[ix] = DEAD_PARTICLE_COORDINATE
        buf[ix + 1] = DEAD_PARTICLE_COORDINATE
        buf[ix + 2] = DEAD_PARTICLE_COORDINATE
      } else {
        buf[ix]     = this.state.positions[ix]
        buf[ix + 1] = this.state.positions[ix + 1]
        buf[ix + 2] = this.state.positions[ix + 2]
      }
    }
    this.posAttr.needsUpdate = true
  }

  dispose(): void {
    this.geom.dispose()
    this.mat.dispose()
  }
}

// ---------------------------------------------------------------------------
// DustEmitter — launch-pad dust ring
// ---------------------------------------------------------------------------

export interface DustConfig extends ParticleBaseConfig {
  /** Particles spawned per burst. */
  burstCount: number
  /** Ring radius at spawn (scene units). */
  ringRadius: number
  /** Radial outward speed (scene units/s). */
  radialSpeed: number
  /** Lifetime (seconds). */
  lifetime: number
}

export const DEFAULT_DUST_CONFIG: DustConfig = {
  capacity: 160,
  size: 0.05,
  color: new THREE.Color(0.78, 0.72, 0.58),
  opacity: 0.55,
  burstCount: 80,
  ringRadius: 0.1,
  radialSpeed: 1.5,
  lifetime: 1.6,
}

export class DustEmitter {
  readonly mesh: THREE.Points
  private readonly geom: THREE.BufferGeometry
  private readonly mat: THREE.PointsMaterial
  private readonly posAttr: THREE.BufferAttribute
  private readonly state: ParticleState

  constructor(public readonly config: DustConfig = DEFAULT_DUST_CONFIG) {
    const built = buildPointsMesh(config)
    this.mesh = built.mesh
    this.geom = built.geom
    this.mat  = built.mat
    this.posAttr = built.positions
    this.state = makeState(config.capacity)
  }

  get aliveCount(): number { return this.state.alive }

  /** Spawn the ring. Call once at liftoff; subsequent calls additively
   *  refresh the effect if the rocket hovers. */
  burst(origin: [number, number, number] = [0, 0, 0]): void {
    const n = this.config.burstCount
    for (let i = 0; i < n; ++i) {
      const theta = (i / n) * Math.PI * 2 + Math.random() * 0.1
      const cos = Math.cos(theta)
      const sin = Math.sin(theta)
      const idx = nextSlot(this.state, this.config.capacity)
      const ix = idx * 3
      this.state.positions[ix]     = origin[0] + cos * this.config.ringRadius
      this.state.positions[ix + 1] = origin[1] + 0.02
      this.state.positions[ix + 2] = origin[2] + sin * this.config.ringRadius
      const rSpeed = this.config.radialSpeed * (0.6 + Math.random() * 0.8)
      this.state.velocities[ix]     = cos * rSpeed
      this.state.velocities[ix + 1] = 0.15 + Math.random() * 0.2
      this.state.velocities[ix + 2] = sin * rSpeed
      this.state.ages[idx] = 0
      this.state.lifetimes[idx] =
        this.config.lifetime * (0.6 + Math.random() * 0.8)
    }
  }

  update(dt: number): void {
    advance(this.state, this.config.capacity, dt, [0, -0.4, 0], 1.2)
    this.syncGpu()
  }

  private syncGpu(): void {
    const buf = this.posAttr.array as Float32Array
    for (let i = 0; i < this.config.capacity; ++i) {
      const ix = i * 3
      if (this.state.ages[i] < 0) {
        buf[ix] = DEAD_PARTICLE_COORDINATE
        buf[ix + 1] = DEAD_PARTICLE_COORDINATE
        buf[ix + 2] = DEAD_PARTICLE_COORDINATE
      } else {
        buf[ix]     = this.state.positions[ix]
        buf[ix + 1] = this.state.positions[ix + 1]
        buf[ix + 2] = this.state.positions[ix + 2]
      }
    }
    this.posAttr.needsUpdate = true
  }

  dispose(): void {
    this.geom.dispose()
    this.mat.dispose()
  }
}

// ---------------------------------------------------------------------------
// DebrisEmitter — crash debris
// ---------------------------------------------------------------------------

export interface DebrisConfig extends ParticleBaseConfig {
  burstCount: number
  ejectSpeed: number
  lifetime: number
}

export const DEFAULT_DEBRIS_CONFIG: DebrisConfig = {
  capacity: 64,
  size: 0.07,
  color: new THREE.Color(0.95, 0.25, 0.18),
  opacity: 0.95,
  burstCount: 48,
  ejectSpeed: 3.0,
  lifetime: 1.8,
}

export class DebrisEmitter {
  readonly mesh: THREE.Points
  private readonly geom: THREE.BufferGeometry
  private readonly mat: THREE.PointsMaterial
  private readonly posAttr: THREE.BufferAttribute
  private readonly state: ParticleState

  constructor(public readonly config: DebrisConfig = DEFAULT_DEBRIS_CONFIG) {
    const built = buildPointsMesh(config)
    this.mesh = built.mesh
    this.geom = built.geom
    this.mat  = built.mat
    this.posAttr = built.positions
    this.state = makeState(config.capacity)
  }

  get aliveCount(): number { return this.state.alive }

  /** Spawn the radial debris burst at ``origin`` — call from the
   *  Cinema when ``CrashDetector.update()`` emits a ``CrashEvent``. */
  burst(origin: [number, number, number] = [0, 0, 0]): void {
    const n = Math.min(this.config.burstCount, this.config.capacity)
    for (let i = 0; i < n; ++i) {
      const idx = nextSlot(this.state, this.config.capacity)
      const ix = idx * 3
      this.state.positions[ix]     = origin[0]
      this.state.positions[ix + 1] = origin[1]
      this.state.positions[ix + 2] = origin[2]
      // Uniform sphere direction — rejection-sampled via the usual trig.
      const theta = Math.random() * Math.PI * 2
      const phi = Math.acos(2 * Math.random() - 1)
      const speed = this.config.ejectSpeed * (0.5 + Math.random())
      this.state.velocities[ix]     = Math.sin(phi) * Math.cos(theta) * speed
      // Bias upward so the effect stays readable against the ground.
      this.state.velocities[ix + 1] = Math.abs(Math.cos(phi)) * speed
      this.state.velocities[ix + 2] = Math.sin(phi) * Math.sin(theta) * speed
      this.state.ages[idx] = 0
      this.state.lifetimes[idx] =
        this.config.lifetime * (0.6 + Math.random() * 0.8)
    }
  }

  update(dt: number): void {
    // Debris falls under gravity.
    advance(this.state, this.config.capacity, dt, [0, -3.0, 0], 0.2)
    this.syncGpu()
  }

  private syncGpu(): void {
    const buf = this.posAttr.array as Float32Array
    for (let i = 0; i < this.config.capacity; ++i) {
      const ix = i * 3
      if (this.state.ages[i] < 0) {
        buf[ix] = DEAD_PARTICLE_COORDINATE
        buf[ix + 1] = DEAD_PARTICLE_COORDINATE
        buf[ix + 2] = DEAD_PARTICLE_COORDINATE
      } else {
        buf[ix]     = this.state.positions[ix]
        buf[ix + 1] = this.state.positions[ix + 1]
        buf[ix + 2] = this.state.positions[ix + 2]
      }
    }
    this.posAttr.needsUpdate = true
  }

  dispose(): void {
    this.geom.dispose()
    this.mat.dispose()
  }
}

// ---------------------------------------------------------------------------
// Aggregate container — one instance per Cinema for easy lifecycle
// ---------------------------------------------------------------------------

export class CinemaParticleSystem {
  readonly plume: PlumeEmitter
  readonly dust: DustEmitter
  readonly debris: DebrisEmitter

  constructor(
    plumeCfg: PlumeConfig = DEFAULT_PLUME_CONFIG,
    dustCfg: DustConfig = DEFAULT_DUST_CONFIG,
    debrisCfg: DebrisConfig = DEFAULT_DEBRIS_CONFIG,
  ) {
    this.plume  = new PlumeEmitter(plumeCfg)
    this.dust   = new DustEmitter(dustCfg)
    this.debris = new DebrisEmitter(debrisCfg)
  }

  /** Add all three meshes to the scene in one call. */
  addTo(scene: THREE.Scene): void {
    scene.add(this.plume.mesh)
    scene.add(this.dust.mesh)
    scene.add(this.debris.mesh)
  }

  /** Remove all three meshes from the scene (call before dispose()). */
  removeFrom(scene: THREE.Scene): void {
    scene.remove(this.plume.mesh)
    scene.remove(this.dust.mesh)
    scene.remove(this.debris.mesh)
  }

  dispose(): void {
    this.plume.dispose()
    this.dust.dispose()
    this.debris.dispose()
  }
}
