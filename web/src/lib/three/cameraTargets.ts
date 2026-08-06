/**
 * Component-Camera Targets — derived focus offsets for `RocketComposer`.
 *
 * `SHOWCASE_LAYER_PLAN.md` F12 (Component-Camera Targets) — the
 * **derived** implementation. Instead of adding a new `camera` field to
 * a (non-existent) per-visual-component schema, this module computes the
 * camera pose **purely from the hotspot anchor** that
 * `useRocketHotspots` already derives from `RocketSpec`.
 *
 * Two consequences:
 *
 *   1. **Backend-First (Rule #1) compatible** — every number ultimately
 *      traces back to `RocketSpec` (which is the backend-owned YAML
 *      under `web/public/data/rocket_models/`). No new schema, no
 *      migration on the 10+ catalog rockets, no data drift.
 *
 *   2. **Zero coupling to the catalog** — adding a new rocket to the
 *      library inherits the canonical focus poses automatically.
 *
 * Math
 * ----
 *
 *   - `anchorWorld` is on the rocket centreline (`x = 0`, `z = 0`) with
 *     `y = axial_from_tail - ref_length/2` (matches `buildRocket.ts`).
 *   - The camera sits on a sphere around `anchorWorld` parametrised by
 *     `{ azimuth_deg, elevation_deg, distance_mult }`. `distance_mult`
 *     scales `refDistance` (the composer's `baseCameraZ`, derived from
 *     `ref_length_m` during `autoFit`), so the same multipliers work
 *     for a 1 m sounding rocket and a 70 m Falcon-class vehicle.
 *
 * Coordinate convention
 * ---------------------
 *
 *   - World frame: rocket centred at origin, **nose along +Y**.
 *   - Azimuth `0°` = camera in front of the rocket (looking down +Y
 *     onto the side of the cylinder, sitting on the +Z hemisphere).
 *     A positive azimuth swings the camera toward +X (so `+30°` is
 *     a gentle 3/4 view from the right).
 *   - Elevation `0°` = camera level with the anchor's Y. A positive
 *     elevation lifts the camera above the anchor (looking down).
 *
 * Adversarial safety (Rule #12)
 * -----------------------------
 *
 *   - Unknown hotspot id falls back to `_default` (an overview pose).
 *   - All trig inputs are bounded by `DEFAULT_FOCUS_OFFSETS` constants,
 *     so the function never produces NaN / Inf even when `anchorWorld`
 *     contains a finite-but-extreme y-offset (e.g. a stage-stack
 *     several body-lengths above the centre).
 *   - `refDistance` is floored to `MIN_REF_DISTANCE_M` to keep the
 *     camera outside the rocket body when the spec is degenerate
 *     (zero-length placeholder during wizard authoring).
 *
 * @req SR-PRODPAGE-005
 */
import { Vector3 } from 'three'

import type { RocketHotspot, RocketHotspotId } from '@/composables/useRocketHotspots'

// ──────────────────────────────────────────────────────────────────────────
// Types
// ──────────────────────────────────────────────────────────────────────────

/** Tuneable per-hotspot focus pose. Angles in degrees, distance in body-units. */
export interface FocusOffset {
  /**
   * Camera distance from `anchorWorld`, expressed as a multiplier of the
   * composer's `refDistance` (which itself is derived from `ref_length_m`
   * via the `autoFit` pass). 1.0 ≈ "full rocket overview", 0.4 ≈ tight
   * close-up on a single feature.
   */
  distance_mult: number
  /** Yaw around the rocket's Y axis, degrees. 0 = front-on, +30 = gentle 3/4. */
  azimuth_deg: number
  /** Tilt above the horizon plane through `anchorWorld`, degrees. */
  elevation_deg: number
}

/** Result of `computeFocusCamera` — drop-in shape for the composer's tween. */
export interface FocusCameraPose {
  /** World-space camera position (where the lens sits). */
  position: Vector3
  /** World-space lookAt target (= `anchorWorld`, returned for tween symmetry). */
  target: Vector3
}

// ──────────────────────────────────────────────────────────────────────────
// Constants
// ──────────────────────────────────────────────────────────────────────────

/**
 * Floor on `refDistance` (metres). Below this the camera would be
 * inside the rocket body even for tight close-ups (`distance_mult ≈
 * 0.4`). Picked to match the composer's `baseCameraZ = Math.max(2.0,
 * ...)` floor so the math stays consistent across degenerate specs.
 */
export const MIN_REF_DISTANCE_M = 2.0

/**
 * Per-hotspot focus poses.
 *
 * Distances tuned so each feature occupies ~60 % of the 28°-FOV
 * viewport at the composer's `autoFit` baseline. Azimuth + elevation
 * keep a consistent "3/4 from the right, slight tilt" framing which
 * matches the existing `'3q'` preset (0.74/0.20/0.74 normalised
 * direction → azimuth ~42°, elevation ~12°). For features near the
 * tail (motor, fins) the elevation flips negative so the operator
 * sees the nozzle bell from below; for features near the nose
 * (nose cone, canards) the elevation lifts to show the ogive sweep.
 *
 * Adding a new canonical hotspot id requires a matching row here AND
 * a matching id in `useRocketHotspots`'s `RocketHotspotId` union; the
 * `_default` fallback covers any unknown id (defensive — keeps the
 * tween alive while the developer chases the gap).
 */
export const DEFAULT_FOCUS_OFFSETS: Record<string, FocusOffset> = Object.freeze({
  // ── Canonical canard / nose / mid-body / tail anchors ──
  nose: {
    distance_mult: 0.45,
    azimuth_deg: 25,
    elevation_deg: 12,
  },
  canards: {
    distance_mult: 0.40,
    azimuth_deg: 30,
    elevation_deg: 8,
  },
  avionics: {
    distance_mult: 0.50,
    azimuth_deg: 35,
    elevation_deg: 5,
  },
  motor: {
    distance_mult: 0.55,
    azimuth_deg: 35,
    elevation_deg: -5,
  },
  fins: {
    distance_mult: 0.45,
    azimuth_deg: 35,
    elevation_deg: -8,
  },
  // ── Multi-stage prefix anchors (matched via `_stage` / `_separation`) ──
  _stage: {
    distance_mult: 0.55,
    azimuth_deg: 35,
    elevation_deg: 0,
  },
  _separation: {
    distance_mult: 0.40,
    azimuth_deg: 35,
    elevation_deg: 0,
  },
  // ── Defensive fallback for unknown ids ──
  _default: {
    distance_mult: 1.00,
    azimuth_deg: 35,
    elevation_deg: 12,
  },
})

// ──────────────────────────────────────────────────────────────────────────
// Pure functions
// ──────────────────────────────────────────────────────────────────────────

/**
 * Resolve a hotspot id to its `FocusOffset` row. Exact ids win first;
 * template-literal ids (`stage:<name>`, `separation:<a>-><b>`) fall
 * through to the `_stage` / `_separation` prefix rows so adding a new
 * per-stage hotspot in `useRocketHotspots` does not require touching
 * this map.
 */
export function resolveFocusOffset(id: string | null | undefined): FocusOffset {
  if (id && id in DEFAULT_FOCUS_OFFSETS && !id.startsWith('_')) {
    return DEFAULT_FOCUS_OFFSETS[id]
  }
  if (id?.startsWith('stage:')) return DEFAULT_FOCUS_OFFSETS._stage
  if (id?.startsWith('separation:')) return DEFAULT_FOCUS_OFFSETS._separation
  return DEFAULT_FOCUS_OFFSETS._default
}

/**
 * Compute the camera pose for a focus tween onto a given hotspot.
 *
 * Output shape (`{ position, target }`) is intentionally the same as
 * `RocketComposer`'s existing geometric-preset tween so the consumer
 * can swap one for the other without touching the tween loop.
 *
 * The math:
 *
 *   1. Look up the per-hotspot `FocusOffset` row (or fall back).
 *   2. Convert spherical (azimuth + elevation + radius) → cartesian
 *      offset vector.
 *   3. `position = anchorWorld + offset`, `target = anchorWorld`.
 *
 * Rule #12 hardening: `refDistance` is floored to `MIN_REF_DISTANCE_M`
 * so degenerate specs (zero-length placeholder, NaN) cannot collapse
 * the camera onto the anchor.
 */
export function computeFocusCamera(
  hotspot: Pick<RocketHotspot, 'id' | 'anchorWorld'>,
  refDistance: number,
): FocusCameraPose {
  const offset = resolveFocusOffset(hotspot.id)
  const safeRef = Number.isFinite(refDistance) && refDistance > MIN_REF_DISTANCE_M
    ? refDistance
    : MIN_REF_DISTANCE_M
  const dist = safeRef * offset.distance_mult
  const azRad = (offset.azimuth_deg * Math.PI) / 180
  const elRad = (offset.elevation_deg * Math.PI) / 180
  // Spherical → cartesian. Front-on (azimuth 0) puts the camera on +Z
  // so the rocket's +Y nose stays "up" on the screen.
  const cosEl = Math.cos(elRad)
  const dx = Math.sin(azRad) * cosEl * dist
  const dy = Math.sin(elRad) * dist
  const dz = Math.cos(azRad) * cosEl * dist
  const target = hotspot.anchorWorld.clone()
  const position = target.clone().add(new Vector3(dx, dy, dz))
  return { position, target }
}

/**
 * Type-narrowing helper — keeps callers honest when they whitelist a
 * subset of the canonical hotspot taxonomy (e.g. the `RocketComposer`
 * focus prop accepts the same union `useRocketHotspots` emits).
 */
export type FocusableHotspotId = RocketHotspotId | string
