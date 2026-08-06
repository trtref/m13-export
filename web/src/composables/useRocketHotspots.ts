/**
 * `useRocketHotspots` — anchor math for interactive 3D rocket hotspots.
 *
 * Provides reusable anchor math for the interactive
 * `Rocket3DHotspots.vue` overlay so every hotspot can render
 * SIMULTANEOUSLY as a clickable dot over the 3D viewer.
 *
 * Two responsibilities:
 *
 *   1. `useRocketHotspots(specRef, options)` — reactive list of
 *      `RocketHotspot` entries derived from a `RocketSpec`. Each entry
 *      carries an `id`, human-readable title/detail, an axial offset from
 *      the tail in metres, and a 3D world-space `Vector3` ready for
 *      `camera.project(...)`.
 *
 *   2. `projectHotspots(hotspots, camera, canvas)` — pure helper that the
 *      overlay calls every rAF tick. Returns screen-pixel positions
 *      (x, y) and a `visible` flag (false when the projected NDC z is at
 *      or beyond the far plane — i.e. behind the camera).
 *
 * The world coordinate convention matches `web/src/composers/buildRocket.ts`:
 *
 *   - 1 unit = 1 metre
 *   - `y = 0` is the CENTRE of the assembly (tail at -total/2, nose tip at +total/2).
 *   - Nose points along +Y; the rocket spins around its Y axis.
 *
 * @req SR-PRODPAGE-005
 */
import { computed, type ComputedRef, type Ref } from 'vue'
import { Vector3, type PerspectiveCamera } from 'three'

import type { RocketSpec } from '@/types/rocket'

// ──────────────────────────────────────────────────────────────────────────
// Public types
// ──────────────────────────────────────────────────────────────────────────

/** Stable identifier for each canonical hotspot the composable emits. */
export type RocketHotspotId =
  | 'nose'
  | 'avionics'
  | 'motor'
  | 'fins'
  | 'canards'
  // J-R7.11.3 Phase D — Per-stage hotspots emitted only when
  // `spec.stage_geometries` has 2+ entries. The composable returns
  // one `stage:<name>` motor dot per stage and one
  // `separation:<from>-><to>` dot per interstage joint (N-1 total).
  | `stage:${string}`
  | `separation:${string}`

export interface RocketHotspot {
  /** Stable id — one of: "nose" | "avionics" | "motor" | "fins" | "canards". */
  id: string
  /** Human-readable title (shown in the badge tooltip + drawer header). */
  title: string
  /** Long-form detail (one sentence, shown in the drawer body). */
  detail: string
  /**
   * Axial position from the tail in metres (0 = tail end, +ref_length_m = nose tip).
   * Used as the SSOT for both percent-based overlay and 3D anchor.
   */
  anchorAxialOffset_m: number
  /**
   * World-space anchor as a `Vector3`, ready for `camera.project(...)`.
   * Matches the coordinate system that `buildRocket()` uses (rocket centred
   * at origin, nose along +Y).
   */
  anchorWorld: Vector3
}

export interface UseRocketHotspotsOptions {
  /** Optional whitelist of hotspot ids. When omitted, every available hotspot is returned. */
  includeIds?: string[]
}

// ──────────────────────────────────────────────────────────────────────────
// Anchor math
// ──────────────────────────────────────────────────────────────────────────

/**
 * Rocket-relative anchor percentages from the NOSE TIP (0 % = nose tip,
 * 100 % = tail end). These constants place the canonical feature dots
 * at stable physical positions for every 3-D hotspot consumer.
 */
function computeAnchorPercents(spec: RocketSpec): Record<RocketHotspotId, number> {
  const noseFrac = (spec.nose.length_m / spec.ref_length_m) * 100
  return {
    nose: Math.max(2, noseFrac * 0.45), // ~mid-nose
    canards: noseFrac + (100 - noseFrac) * 0.10, // top of body (when canards exist)
    avionics: noseFrac + (100 - noseFrac) * 0.18, // 18 % into body
    motor: noseFrac + (100 - noseFrac) * 0.62, // 62 % into body
    fins: noseFrac + (100 - noseFrac) * 0.93, // near tail
  }
}

/** Convert a "percent from nose tip" anchor → axial offset from tail in metres. */
function pctFromNoseToAxialFromTail(spec: RocketSpec, pctFromNose: number): number {
  return spec.ref_length_m * (1 - pctFromNose / 100)
}

/**
 * Map an axial offset (from tail, metres) into the world-space frame that
 * `buildRocket()` uses. The rocket assembly is centred on origin with the
 * nose along +Y, so y_world = axial_from_tail - ref_length_m / 2.
 *
 * GLB models are normalised to the same real-metre scale by
 * `_normalizeGltfScene`, so this single mapping works for both paths.
 */
function axialToWorld(spec: RocketSpec, axialFromTail_m: number): Vector3 {
  const yWorld = axialFromTail_m - spec.ref_length_m / 2
  return new Vector3(0, yWorld, 0)
}

// ──────────────────────────────────────────────────────────────────────────
// Composable
// ──────────────────────────────────────────────────────────────────────────

export function useRocketHotspots(
  specRef: Ref<RocketSpec | null>,
  options: UseRocketHotspotsOptions = {},
): { hotspots: ComputedRef<RocketHotspot[]> } {
  const hotspots = computed<RocketHotspot[]>(() => {
    const s = specRef.value
    if (!s) return []

    const pct = computeAnchorPercents(s)
    const noseType = s.nose.type
    const propMass = s.propellant_mass_kg.toFixed(2)
    const exitR = (s.motor.exit_radius_m * 1000).toFixed(0)
    const finCount =
      (s.canardFins?.count ?? 0) + (s.tailFins?.count ?? 0) || 4

    const noseAxial = pctFromNoseToAxialFromTail(s, pct.nose)
    const avionicsAxial = pctFromNoseToAxialFromTail(s, pct.avionics)
    const motorAxial = pctFromNoseToAxialFromTail(s, pct.motor)
    const finsAxial = pctFromNoseToAxialFromTail(s, pct.fins)

    const list: RocketHotspot[] = [
      {
        id: 'nose',
        title: `${noseType[0].toUpperCase()}${noseType.slice(1)} nose cone`,
        detail:
          'Ablative composite. Low-drag profile tuned for transonic flight.',
        anchorAxialOffset_m: noseAxial,
        anchorWorld: axialToWorld(s, noseAxial),
      },
      {
        id: 'avionics',
        title: 'Avionics bay',
        detail:
          'IMU · barometer · GPS · telemetry radio in a sealed dry section.',
        anchorAxialOffset_m: avionicsAxial,
        anchorWorld: axialToWorld(s, avionicsAxial),
      },
      {
        id: 'motor',
        title: 'Solid motor',
        detail: `${propMass} kg propellant · ${exitR} mm nozzle exit · single-burn.`,
        anchorAxialOffset_m: motorAxial,
        anchorWorld: axialToWorld(s, motorAxial),
      },
      {
        id: 'fins',
        title: `${s.config_type}-config fins`,
        detail: `${s.fin_location} location · ${finCount} fins total · carbon composite skin.`,
        anchorAxialOffset_m: finsAxial,
        anchorWorld: axialToWorld(s, finsAxial),
      },
    ]

    if (s.canardFins != null) {
      const canardAxial = pctFromNoseToAxialFromTail(s, pct.canards)
      list.splice(1, 0, {
        id: 'canards',
        title: 'Forward canards',
        detail: `${s.canardFins.count} steerable canards · ${s.config_type}-config control surfaces.`,
        anchorAxialOffset_m: canardAxial,
        anchorWorld: axialToWorld(s, canardAxial),
      })
    }

    // J-R7.11.3 Phase D — Per-stage hotspots for multi-stage rockets.
    //
    // When `spec.stage_geometries.length >= 2` the canonical `motor`
    // hotspot is augmented with one `stage:<name>` dot per stage
    // (centred on each stage's visual span) and one `separation:<a-b>`
    // dot per interstage joint (at the boundary between consecutive
    // stages). The final stage span includes the nose/payload section,
    // matching the 3D render where the top stage owns the nose.
    //
    // Anchor maths uses axial-from-tail metres (same convention as the
    // other hotspots) so the overlay's projection helper handles the
    // 3D math without per-callsite branching.
    //
    // The canonical `motor` entry stays for single-stage downstream consumers.
    if (s.stage_geometries && s.stage_geometries.length >= 2) {
      const stages = s.stage_geometries
      // Stack cylinders bottom-up from the tail. `cursor` is "axial
      // metres from tail" — same coordinate the other hotspots use
      // so `axialToWorld` keeps working unchanged.
      let cursor = 0
      for (let i = 0; i < stages.length; i++) {
        const st = stages[i]
        const visualLength =
          st.length_m + (i === stages.length - 1 ? s.nose.length_m : 0)
        const midAxial = cursor + visualLength / 2
        list.push({
          id: `stage:${st.name}`,
          title: `${st.name} motor`,
          detail: `Stage ${i + 1} of ${stages.length} · ${visualLength.toFixed(
            2,
          )} m length · ${(st.radius_m * 2 * 1000).toFixed(0)} mm diameter.`,
          anchorAxialOffset_m: midAxial,
          anchorWorld: axialToWorld(s, midAxial),
        })
        cursor += st.length_m
        // Add a separation hotspot at the joint between this stage
        // and the next (N-1 total — no separation at the nose).
        if (i < stages.length - 1) {
          const nextSt = stages[i + 1]
          list.push({
            id: `separation:${st.name}->${nextSt.name}`,
            title: `Separation: ${st.name} → ${nextSt.name}`,
            detail: `Stage boundary at ${cursor.toFixed(2)} m from tail. Trigger fires here per the per-stage separation_mode.`,
            anchorAxialOffset_m: cursor,
            anchorWorld: axialToWorld(s, cursor),
          })
        }
      }
    }

    const includeIds = options.includeIds
    return includeIds
      ? list.filter((h) => includeIds.includes(h.id))
      : list
  })

  return { hotspots }
}

// ──────────────────────────────────────────────────────────────────────────
// Pure projection helper (used by Rocket3DHotspots.vue, LauncherHotspots.vue
// J-R7.21.18, and the overlay tests).
//
// Generalised in J-R7.21.18 so the launcher overlay can reuse this exact
// math without copying it. Any callee that exposes `{id, anchorWorld}` is
// projectable — see `LauncherHotspot` in `useLauncherHotspots.ts`.
// ──────────────────────────────────────────────────────────────────────────

/**
 * Structural shape every projectable hotspot must satisfy. Both
 * `RocketHotspot` and `LauncherHotspot` extend this, so the projection
 * helper does not care which subsystem the anchors come from.
 */
export interface Hotspot3D {
  id: string
  anchorWorld: Vector3
}

export interface HotspotScreenPosition {
  /** Screen-pixel x coordinate of the dot centre. */
  x: number
  /** Screen-pixel y coordinate of the dot centre. */
  y: number
  /**
   * Whether the hotspot should be drawn this frame.
   *
   * Currently `true` whenever the projected NDC z is strictly less than
   * 1.0 (i.e. in front of the far plane → projects into the visible
   * frustum). Mesh-raycasting occlusion — hiding hotspots that fall
   * BEHIND the rocket body — is deferred to a follow-up session; the
   * current rule only filters out points behind the camera.
   */
  visible: boolean
}

/**
 * Project every hotspot's `anchorWorld` to screen-pixel coordinates.
 *
 * - Returns an empty map (no throw) when `camera` or `canvas` is `null`,
 *   so the overlay can mount before the parent viewer is ready.
 * - Mutates a local clone of each `anchorWorld` (never the source) so the
 *   composable's `Vector3` instances stay stable across frames.
 * - The NDC → pixel conversion uses `clientWidth` / `clientHeight` so the
 *   overlay tracks CSS resizes without an explicit resize handler.
 *
 * Exposed (not internal to the .vue file) so the overlay test suite can
 * exercise the maths without booting `@vue/test-utils` (this project
 * intentionally has no test-utils dep — see existing pattern in
 * `tests/unit/seeker_report_panel_extensions.spec.ts`).
 */
export function projectHotspots(
  hotspots: readonly Hotspot3D[],
  camera: PerspectiveCamera | null,
  canvas: { clientWidth: number; clientHeight: number } | null,
): Record<string, HotspotScreenPosition> {
  const out: Record<string, HotspotScreenPosition> = {}
  if (!camera || !canvas) return out
  const w = canvas.clientWidth
  const h = canvas.clientHeight
  for (const hs of hotspots) {
    const v = hs.anchorWorld.clone().project(camera)
    out[hs.id] = {
      x: ((v.x + 1) / 2) * w,
      y: ((1 - v.y) / 2) * h,
      visible: v.z < 1.0,
    }
  }
  return out
}
