// SPDX-License-Identifier: Apache-2.0
// flightTrail.ts — R4.5.2 — Smoke-trail visualisation for the Cinema.
//
// Builds a Three.js mesh that traces the rocket's path through the scene.
// The trail grows as new positions arrive and is colour-banded by flight
// phase (orange during burn, light-blue during coast, deep-red after
// crash) so the operator gets immediate visual feedback on what the
// rocket has been doing without reading the HUD numbers.
//
// Design notes:
//   * We use a plain ``BufferGeometry`` with line strip topology because
//     ``TubeGeometry`` reallocates on every length change (would burn
//     the GPU at 60 fps). The line strip resizes by simply growing the
//     buffer attribute count — O(1) per frame.
//   * Per-vertex colours feed a ``LineBasicMaterial`` with
//     ``vertexColors=true``. Phase transitions snap to the new colour
//     at the vertex where the sample lives, so the operator can see
//     burnout / apogee on the trail itself.
//   * The trail is parented to the scene root, *not* the rocket — the
//     points are absolute world positions, the rocket only owns its
//     local rotation.
//
// @req SR-UX-067 (Cinema HUD overlay reads same data source as trail)

import * as THREE from 'three'

/** Maximum point count. 500 vertices ≈ 25 s of trail at the default
 *  0.05 s history-stream rate, 50 s at 0.1 s. */
export const DEFAULT_TRAIL_CAPACITY = 500

/** A point in the trail — XYZ in scene-local NED metres. */
export interface TrailPoint {
  x: number
  y: number
  z: number
  /** Flight-phase int (mirrors `dynamics::FlightPhase`). Used to pick
   *  the per-segment colour. */
  phase: number
}

/** Per-phase colour palette. Order matches `dynamics::FlightPhase`. */
const PHASE_COLOURS: Record<number, [number, number, number]> = {
  0: [0.5, 0.5, 0.5],   // Init       — neutral grey
  1: [0.5, 0.5, 0.5],   // Loaded
  2: [0.7, 0.7, 0.5],   // Armed      — warning yellow
  3: [1.0, 0.6, 0.1],   // Ignite     — vivid orange
  4: [1.0, 0.45, 0.05], // Liftoff
  5: [1.0, 0.35, 0.03], // Boost      — engine plume orange
  6: [0.45, 0.7, 0.95], // Coast      — soft blue
  7: [0.6, 0.85, 1.0],  // Apogee     — pale highlight
  8: [0.45, 0.6, 0.85], // Descent
  9: [0.45, 0.55, 0.75], // Stage
  10: [0.6, 0.6, 0.7],  // Drogue
  11: [0.95, 0.55, 0.3], // Terminal
  12: [0.95, 0.2, 0.15], // Impact     — crash red
  13: [0.85, 0.15, 0.1], // Crashed
  14: [0.4, 0.85, 0.5],  // Recovery   — success green
}

const DEFAULT_COLOUR: [number, number, number] = [0.7, 0.7, 0.7]

/** Returns the [r,g,b] triplet for a given flight-phase int. */
export function colourForPhase(phase: number): [number, number, number] {
  return PHASE_COLOURS[phase] ?? DEFAULT_COLOUR
}

/** Encapsulated trail mesh + push API. Construct once per Cinema scene
 *  and call ``push`` every time a new snapshot arrives. */
export class FlightTrail {
  readonly mesh: THREE.Line
  private readonly positions: Float32Array
  private readonly colours: Float32Array
  private readonly geom: THREE.BufferGeometry
  private head = 0
  private size = 0

  constructor(public readonly capacity: number = DEFAULT_TRAIL_CAPACITY) {
    this.positions = new Float32Array(capacity * 3)
    this.colours   = new Float32Array(capacity * 3)
    this.geom = new THREE.BufferGeometry()
    this.geom.setAttribute('position', new THREE.BufferAttribute(this.positions, 3))
    this.geom.setAttribute('color',    new THREE.BufferAttribute(this.colours, 3))
    this.geom.setDrawRange(0, 0)
    const material = new THREE.LineBasicMaterial({
      vertexColors: true,
      transparent: true,
      opacity: 0.92,
      linewidth: 2,
    })
    this.mesh = new THREE.Line(this.geom, material)
    this.mesh.frustumCulled = false
  }

  /** Number of vertices currently in the trail. */
  get length(): number { return this.size }

  /** Push a single point. Wraps when the capacity is hit, dropping the
   *  oldest entry. The geometry's draw range is updated so Three.js
   *  renders only the live tail. */
  push(p: TrailPoint): void {
    const idx = this.head * 3
    this.positions[idx]     = p.x
    this.positions[idx + 1] = p.y
    this.positions[idx + 2] = p.z
    const [r, g, b] = colourForPhase(p.phase)
    this.colours[idx]     = r
    this.colours[idx + 1] = g
    this.colours[idx + 2] = b

    this.head = (this.head + 1) % this.capacity
    if (this.size < this.capacity) this.size += 1

    // For the line-strip render order to match chronological order,
    // we re-order the buffer when the ring wraps. This is O(N) on
    // wrap but only every ~25 s of trail, so acceptable.
    if (this.size === this.capacity) this.normaliseChronological()

    const posAttr = this.geom.getAttribute('position') as THREE.BufferAttribute
    const colAttr = this.geom.getAttribute('color')    as THREE.BufferAttribute
    posAttr.needsUpdate = true
    colAttr.needsUpdate = true
    this.geom.setDrawRange(0, this.size)
    this.geom.computeBoundingSphere()
  }

  /** Re-order the ring so the visible draw range starts at index 0
   *  with the oldest entry. Only called when the buffer is full. */
  private normaliseChronological(): void {
    if (this.head === 0) return  // already in order
    const reorderedPos = new Float32Array(this.capacity * 3)
    const reorderedCol = new Float32Array(this.capacity * 3)
    for (let i = 0; i < this.capacity; ++i) {
      const src = ((this.head + i) % this.capacity) * 3
      const dst = i * 3
      reorderedPos[dst]     = this.positions[src]
      reorderedPos[dst + 1] = this.positions[src + 1]
      reorderedPos[dst + 2] = this.positions[src + 2]
      reorderedCol[dst]     = this.colours[src]
      reorderedCol[dst + 1] = this.colours[src + 1]
      reorderedCol[dst + 2] = this.colours[src + 2]
    }
    this.positions.set(reorderedPos)
    this.colours.set(reorderedCol)
    this.head = 0
  }

  /** Reset the trail (e.g. on Cinema restart). */
  clear(): void {
    this.head = 0
    this.size = 0
    this.geom.setDrawRange(0, 0)
  }

  /** Drop the GPU resources. Called on Cinema teardown. */
  dispose(): void {
    this.geom.dispose()
    ;(this.mesh.material as THREE.Material).dispose()
  }
}

/** NED → Three.js scene-local mapping. The Cinema renders altitude as
 *  Y-up (north as +X, east as +Z to keep a right-handed frame), and we
 *  scale by ``altitudeScale`` so the rocket stays visible without zoom
 *  tricks (default keeps a 1500 m apogee within ~3 scene units). */
export interface NedToScene {
  altitudeScale: number
  horizontalScale: number
}

export const DEFAULT_NED_TO_SCENE: NedToScene = {
  altitudeScale: 1 / 500,    // 1500 m → 3 units
  horizontalScale: 1 / 500,
}

export function nedToScenePoint(
  posNed: number[],
  scaling: NedToScene = DEFAULT_NED_TO_SCENE,
): { x: number; y: number; z: number } {
  // NED: x=North, y=East, z=Down. Three.js: +Y up, RHS.
  return {
    x: posNed[0] * scaling.horizontalScale,
    y: -posNed[2] * scaling.altitudeScale,   // -down = up
    z: posNed[1] * scaling.horizontalScale,
  }
}
