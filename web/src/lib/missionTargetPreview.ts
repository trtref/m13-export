// SPDX-License-Identifier: Apache-2.0
//
// Mission-target VIEW model for the Stage 2 globe rail (J-MIS.TARGET-PREVIEW.1).
//
// The Stage 2.4 ("Target type") page picks the target *kind* (stationary /
// moving / area / none); coordinates aren't authored until Stage 2.5. Pre-fix
// the globe rail's `target` prop was a single `{lat, lon, alt}` point computed
// from `mission.draft.target` — so on Page 2.4 (where `mission.draft.target`
// is still `null` for the typical flow) the operator picked "moving" or
// "area" and saw nothing change on the map. The kind selection had no
// visual feedback.
//
// `computeMissionTargetView()` is the single source of truth that turns
//   (targetType, target, launchSite, launchSetup) → a richer `MissionTargetView`
// the map can render with a kind-aware icon (point / chevron + heading
// vector / translucent circle / polygon outline) and an honest variant tag:
//
//   * 'authored'  → the operator wrote real coordinates on Page 2.5; render
//                   solid, full-opacity, with the proper sub-kind icon.
//   * 'schematic' → no authored coordinates yet, but the type is picked +
//                   we have a launch anchor → render at a default downrange
//                   offset, with dashed outline + lower opacity + a
//                   "(preview)" label suffix so the operator knows this is
//                   the *type* visualisation, not the real aim point
//                   (Rule #34 + Rule #36 honesty contract; the map MUST NOT
//                   look like an authored target before coords are entered).
//
// Honesty matrix (Rule #36 — never fabricate, never launder):
//   * targetType=null OR targetType='none' → null (no marker, the page hint
//                                                   copy already says "test
//                                                   flight — no target").
//   * targetType set, NO authored target,
//     NO launch site                       → null (no anchor to project
//                                                   against — never invent a
//                                                   lat/lon out of thin air).
//   * targetType set, NO authored target,
//     launch site present                  → schematic view at default
//                                                   downrange offset.
//   * authored target with valid coords    → authored view, full fidelity.
//
// Default schematic placement
// ─────────────────────────────────────────────────────────────────────
// Position: launch site projected 30 km along `launchSetup.azimuth_deg`
// (0° / due-north when no azimuth is set yet). Far enough off the launch
// pin to read clearly on the globe; close enough to remain visible at
// the default Cesium camera distance (80 km).
//
// Altitude per sub-kind (matches the operator's mental model of what
// each target archetype looks like in 3D — Rule #25 self-documenting):
//   * stationary             → 0 m AMSL (ground target — building / base)
//   * moving + aircraft      → 5 000 m  (typical low-altitude aircraft)
//   * moving + missile       → 2 000 m  (typical cruise missile cruise alt)
//   * moving + ship          → 0 m      (surface vessel)
//   * moving + ground        → 0 m      (ground vehicle)
//   * area + circle/polygon  → 0 m      (ground footprint)
//
// Sub-kind defaults when the operator hasn't picked one yet
// (Page 2.5 is where the moving.vehicle and area.shape get authored;
// on Page 2.4 the operator only picked the main type):
//   * moving → 'aircraft' (the most-common engagement archetype + the
//                          one whose icon reads most distinctly on the map)
//   * area   → 'circle'   (the most visual area shape — a ring around
//                          the centre)
//
// The visual differentiation between sub-kinds matters because (per the
// operator request that founded this work) picking "moving" should
// already look different from picking "stationary", and the sub-type
// refinement on Page 2.5 (aircraft vs ship vs ground vs missile) should
// be visible on the same map without re-mounting.
//
// @req Rule #13 Rule #14 Rule #16 Rule #20 Rule #23 Rule #25 Rule #34 Rule #36
import { D2R, destinationLla, R2D } from '@/lib/cesium-projection'
import type {
  AreaTargetSpec,
  LaunchSetupSpec,
  LaunchSiteSpec,
  MovingTargetSpec,
  StationaryTargetSpec,
  TargetSpec,
  TargetType,
} from '@/types/simulationScenario'

// ── Schematic placement constants — Rule #25 named bounds ────────────────────

/** Default downrange offset for the schematic preview, metres. */
export const SCHEMATIC_RANGE_M = 30_000

/** Default altitude per moving sub-kind, metres AMSL (see header rationale). */
export const SCHEMATIC_MOVING_ALT_M: Readonly<
  Record<MovingTargetSpec['vehicle'], number>
> = Object.freeze({
  aircraft: 5_000,
  missile: 2_000,
  ship: 0,
  ground: 0,
})

/** Default sub-kind picks (operator hasn't refined on Page 2.5 yet). */
export const SCHEMATIC_DEFAULT_MOVING_VEHICLE: MovingTargetSpec['vehicle'] =
  'aircraft'
export const SCHEMATIC_DEFAULT_AREA_SHAPE: AreaTargetSpec['shape'] = 'circle'

/** Default schematic radius for an area preview, metres. */
export const SCHEMATIC_AREA_RADIUS_M = 2_000

// ── Public view model ────────────────────────────────────────────────────────

/**
 * Visual model for the mission target marker on the globe rail. The map
 * branches on `kind` to pick the icon family + on `subKind` to refine
 * the icon within that family; `variant` controls styling (schematic =
 * dashed + low-opacity + "(preview)" suffix).
 */
export interface MissionTargetView {
  /** Main target family — drives icon shape (point / chevron / footprint). */
  kind: 'stationary' | 'moving' | 'area'
  /**
   * Sub-kind refinement (drives icon variation within the family):
   *   * moving: 'aircraft' | 'missile' | 'ground' | 'ship'
   *   * area:   'circle' | 'polygon' | 'rectangle'
   *   * stationary: omitted (one icon)
   */
  subKind?:
    | MovingTargetSpec['vehicle']
    | AreaTargetSpec['shape']
  /** Marker anchor / footprint centre, degrees + MSL metres. */
  lat_deg: number
  lon_deg: number
  alt_m: number
  /** Authoritative WGS84 ellipsoidal height for 3D placement, when resolved. */
  worldAltitudeHaeM?: number
  /** Whether the stored altitude is a terrain lock or an absolute MSL value. */
  heightMode?: 'ground' | 'absolute' | 'schematic'
  /**
   * Moving-target overlay extras. `heading_deg` drives the heading arrow
   * polyline direction (0 = north, +clockwise); `speed_mps` is rendered
   * as part of the label so the operator sees speed at a glance.
   */
  heading_deg?: number
  speed_mps?: number
  /** Authored stationary-target operational extent, metres. Omitted when invalid. */
  targetRadiusM?: number
  /** Authored stationary required-accuracy CEP gate, metres; not measured dispersion. */
  cepM?: number
  /** Area-target circle radius, metres (only set for kind='area' subKind='circle'). */
  radius_m?: number
  /**
   * Area-target polygon vertices as a flat `[lat, lon, lat, lon, …]`
   * degree list (only set for kind='area' subKind='polygon'|'rectangle').
   */
  polygon_deg?: readonly number[]
  /**
   * Honesty tag (Rule #36):
   *   * 'authored'  → the operator's Page 2.5 entry; solid styling.
   *   * 'schematic' → preview placed at a default downrange offset; dashed
   *                   styling + "(preview)" label suffix.
   */
  variant: 'authored' | 'schematic'
}

// ── Internal helpers ─────────────────────────────────────────────────────────

/** True when a finite scalar coordinate is "actually entered" (not the 0-default). */
function _isAuthoredCoord(v: number): boolean {
  return Number.isFinite(v) && v !== 0
}

/** Preserve a physically meaningful authored distance; never invent a fallback. */
function _positiveFiniteMetres(v: number): number | undefined {
  return Number.isFinite(v) && v > 0 ? v : undefined
}

/**
 * Project a launch-anchored downrange offset onto a geodetic lat/lon.
 * Bearing is taken from `launchSetup.azimuth_deg` (0 / due-north when
 * the setup is missing or the azimuth isn't authored yet).
 */
function _schematicAnchor(
  launchSite: LaunchSiteSpec,
  launchSetup: LaunchSetupSpec | null,
  rangeM: number,
): { lat_deg: number; lon_deg: number } {
  const azimuth_deg =
    launchSetup !== null && Number.isFinite(launchSetup.azimuth_deg)
      ? launchSetup.azimuth_deg
      : 0
  const dst = destinationLla(
    launchSite.lat_deg * D2R,
    launchSite.lon_deg * D2R,
    azimuth_deg * D2R,
    rangeM,
  )
  return {
    lat_deg: dst.lat * R2D,
    lon_deg: dst.lon * R2D,
  }
}

// ── Authored views (operator has real coordinates on Page 2.5) ──────────────

function _authoredStationary(t: StationaryTargetSpec): MissionTargetView {
  return {
    kind: 'stationary',
    lat_deg: t.lat_deg,
    lon_deg: t.lon_deg,
    alt_m: t.alt_m,
    worldAltitudeHaeM:
      t.altitudeMode === 'ground' &&
      t.elevationProvenance?.geoidUndulationM != null
        ? t.alt_m + t.elevationProvenance.geoidUndulationM
        : undefined,
    heightMode: t.altitudeMode ?? 'absolute',
    targetRadiusM: _positiveFiniteMetres(t.radius_m),
    cepM: _positiveFiniteMetres(t.cep_m),
    variant: 'authored',
  }
}

function _authoredMoving(t: MovingTargetSpec): MissionTargetView {
  return {
    kind: 'moving',
    subKind: t.vehicle,
    lat_deg: t.initial_lat_deg,
    lon_deg: t.initial_lon_deg,
    alt_m: t.initial_alt_m,
    worldAltitudeHaeM:
      t.altitudeMode === 'ground' &&
      t.elevationProvenance?.geoidUndulationM != null
        ? t.initial_alt_m + t.elevationProvenance.geoidUndulationM
        : undefined,
    heightMode: t.altitudeMode ?? 'absolute',
    heading_deg: t.heading_deg,
    speed_mps: t.speed_mps,
    variant: 'authored',
  }
}

function _authoredArea(t: AreaTargetSpec): MissionTargetView | null {
  if (t.shape === 'circle') {
    // circle geometry: [center_lat, center_lon, radius_m]
    if (t.geometry.length < 3) return null
    return {
      kind: 'area',
      subKind: 'circle',
      lat_deg: t.geometry[0],
      lon_deg: t.geometry[1],
      alt_m: t.centerAltM ?? 0,
      worldAltitudeHaeM:
        t.altitudeMode === 'ground' &&
        t.elevationProvenance?.geoidUndulationM != null
          ? (t.centerAltM ?? 0) + t.elevationProvenance.geoidUndulationM
          : undefined,
      heightMode: t.altitudeMode ?? 'absolute',
      radius_m: Math.max(0, t.geometry[2]),
      variant: 'authored',
    }
  }
  // polygon / rectangle geometry: flat [lat, lon, lat, lon, …]; need >= 2 pairs.
  if (t.geometry.length < 4 || t.geometry.length % 2 !== 0) return null
  // Anchor the label at the first vertex; the polygon overlay carries the
  // shape itself (centroid is fine too but first-vertex matches what
  // `polygonCentroidDeg` would lose for sparse outlines).
  return {
    kind: 'area',
    subKind: t.shape,
    lat_deg: t.geometry[0],
    lon_deg: t.geometry[1],
    alt_m: t.centerAltM ?? 0,
    worldAltitudeHaeM:
      t.altitudeMode === 'ground' &&
      t.elevationProvenance?.geoidUndulationM != null
        ? (t.centerAltM ?? 0) + t.elevationProvenance.geoidUndulationM
        : undefined,
    heightMode: t.altitudeMode ?? 'absolute',
    polygon_deg: t.geometry,
    variant: 'authored',
  }
}

/**
 * Map an authored target spec to a view. Returns null for 'none' or when
 * the authored target carries no usable coordinates (e.g. an area target
 * with an empty geometry list — Rule #13 no fabricated centre).
 *
 * For stationary + moving we treat (0, 0, 0) coords as "not yet authored"
 * (those are the seed values `missionSpecToDraft` writes when the catalog
 * has no projection to lat/lon — see that file's "Target placement — honest
 * limitation" header). The schematic preview takes over in that case so the
 * map still differentiates the type pick instead of showing a marker on the
 * Atlantic at the equator.
 */
function _authoredView(t: TargetSpec): MissionTargetView | null {
  switch (t.type) {
    case 'none':
      return null
    case 'stationary':
      if (!_isAuthoredCoord(t.lat_deg) && !_isAuthoredCoord(t.lon_deg)) {
        return null
      }
      return _authoredStationary(t)
    case 'moving':
      if (
        !_isAuthoredCoord(t.initial_lat_deg) &&
        !_isAuthoredCoord(t.initial_lon_deg)
      ) {
        return null
      }
      return _authoredMoving(t)
    case 'area':
      return _authoredArea(t)
  }
}

// ── Schematic views (Page 2.4: type picked, coords not entered yet) ─────────

function _schematicStationary(
  launchSite: LaunchSiteSpec,
  launchSetup: LaunchSetupSpec | null,
): MissionTargetView {
  const a = _schematicAnchor(launchSite, launchSetup, SCHEMATIC_RANGE_M)
  return {
    kind: 'stationary',
    lat_deg: a.lat_deg,
    lon_deg: a.lon_deg,
    alt_m: 0,
    heightMode: 'schematic',
    variant: 'schematic',
  }
}

function _schematicMoving(
  launchSite: LaunchSiteSpec,
  launchSetup: LaunchSetupSpec | null,
  subKind: MovingTargetSpec['vehicle'] = SCHEMATIC_DEFAULT_MOVING_VEHICLE,
): MissionTargetView {
  const a = _schematicAnchor(launchSite, launchSetup, SCHEMATIC_RANGE_M)
  // Schematic heading: face the launch site (incoming target — the operator's
  // natural mental model for a "moving target" is something coming AT the
  // missile, not flying away from it).
  const incoming_heading_deg =
    launchSetup !== null && Number.isFinite(launchSetup.azimuth_deg)
      ? (launchSetup.azimuth_deg + 180) % 360
      : 180
  return {
    kind: 'moving',
    subKind,
    lat_deg: a.lat_deg,
    lon_deg: a.lon_deg,
    alt_m: SCHEMATIC_MOVING_ALT_M[subKind],
    heightMode: 'schematic',
    heading_deg: incoming_heading_deg,
    speed_mps: 0, // schematic — speed isn't authored yet, so don't fabricate a number
    variant: 'schematic',
  }
}

function _schematicArea(
  launchSite: LaunchSiteSpec,
  launchSetup: LaunchSetupSpec | null,
  subKind: AreaTargetSpec['shape'] = SCHEMATIC_DEFAULT_AREA_SHAPE,
): MissionTargetView {
  const a = _schematicAnchor(launchSite, launchSetup, SCHEMATIC_RANGE_M)
  return {
    kind: 'area',
    subKind,
    lat_deg: a.lat_deg,
    lon_deg: a.lon_deg,
    alt_m: 0,
    heightMode: 'schematic',
    radius_m: SCHEMATIC_AREA_RADIUS_M,
    variant: 'schematic',
  }
}

/**
 * Promote a partial / sub-kind hint from the operator's current target draft
 * (set on Page 2.5 even when the coordinate fields are still empty). E.g.
 * the operator could pick "moving" → "ship" before typing the lat/lon —
 * we want the schematic preview to switch to the ship icon immediately.
 */
function _subKindHintFor(
  type: TargetType,
  target: TargetSpec | null,
):
  | MovingTargetSpec['vehicle']
  | AreaTargetSpec['shape']
  | undefined {
  if (target === null) return undefined
  if (type === 'moving' && target.type === 'moving') return target.vehicle
  if (type === 'area' && target.type === 'area') return target.shape
  return undefined
}

// ── Public entry point ──────────────────────────────────────────────────────

/**
 * Compute the map view for the current mission target. See the file header
 * for the honesty matrix + schematic-placement contract.
 *
 * Pure — no side effects, deterministic given inputs (Rule #20). The
 * `MissionWizardLayout` calls this once per draft mutation; the returned
 * value is fed to `MissionMap.vue` via the `targetView` prop.
 */
export function computeMissionTargetView(
  targetType: TargetType | null,
  target: TargetSpec | null,
  launchSite: LaunchSiteSpec | null,
  launchSetup: LaunchSetupSpec | null,
): MissionTargetView | null {
  // No type picked yet OR the operator explicitly picked "no target" → no marker.
  if (targetType === null || targetType === 'none') return null

  // Authored path: the operator entered real coordinates on Page 2.5. Use
  // them verbatim — schematic preview steps aside (Rule #36: never overlay
  // a fabricated preview on top of authored data).
  if (target !== null) {
    const authored = _authoredView(target)
    if (authored !== null) return authored
  }

  // Schematic path: we need a launch site to project against; never invent
  // a lat/lon from thin air (Rule #13).
  if (launchSite === null) return null

  // Promote any sub-kind hint the operator has already picked (Page 2.5
  // can set `target.vehicle` / `target.shape` before lat/lon are entered).
  const hint = _subKindHintFor(targetType, target)

  switch (targetType) {
    case 'stationary':
      return _schematicStationary(launchSite, launchSetup)
    case 'moving':
      return _schematicMoving(
        launchSite,
        launchSetup,
        hint as MovingTargetSpec['vehicle'] | undefined,
      )
    case 'area':
      return _schematicArea(
        launchSite,
        launchSetup,
        hint as AreaTargetSpec['shape'] | undefined,
      )
  }
}
