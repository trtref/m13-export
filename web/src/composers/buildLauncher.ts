import * as THREE from 'three'

import {
  aircraftPalette,
  disposeAircraftPalette,
  disposeGantryPalette,
  disposeTacticalPalette,
  gantryPalette,
  tacticalPalette,
  type LauncherAircraftPalette,
  type LauncherGantryPalette,
  type LauncherTacticalPalette,
} from '@/lib/three/materials/launcherMaterials'
import { LAUNCHER_ARCHETYPES, type LauncherArchetype } from '@/types/rocket'

import { tagLauncherPartSlot } from './applyLauncherParts'
import {
  launcherManifestFor,
  type LauncherPartEntry,
} from './launcherPartsManifest'

/**
 * J-R7.21.16 + J-R7.21.23 — Pure builder for the 10 launcher archetypes.
 *
 * Mirrors the `buildRocket.ts` API: takes a `LauncherArchetype` plus a
 * permissive `launcher_config` bag and returns a `THREE.Group`
 * positioned so that **the rocket attachment point sits at the origin**
 * with the launcher's vertical axis along **+Y** (matches
 * RocketComposer's existing camera framing). The returned group
 * disposes its own geometries via `disposeLauncher(group)` — the
 * shared palettes are reused across rebuilds and freed by
 * `disposeLauncherPalettes()` at app teardown.
 *
 * Coordinate convention — every builder produces a launcher in its
 * canonical (un-articulated) pose:
 *
 *   * Y axis points up. Ground launchers (rail, tube, silo, tower,
 *     TEL) sit on the y = 0 plane; the rocket attaches at
 *     `metadata.rocket_attachment_point`.
 *   * Aircraft launchers place the carrier silhouette around the
 *     attachment point so the `RocketComposer` (J-R7.21.16b) can drop
 *     the rocket inside without per-archetype re-positioning.
 *   * 1 unit = 1 metre. Dimensions are taken from the C++
 *     `PHYSICAL_ENVELOPE.yaml` bounds when present in
 *     `launcher_config`, falling back to representative defaults
 *     (AIM-9 / Falcon 9 / etc.) so the wizard's empty-config preview
 *     still renders a recognisable shape.
 *
 * Style — J-R7.21.23 raised the fidelity bar. Cylinders use 96
 * segments (matches `buildRocket.ts`), boxes use chamfered
 * `ExtrudeGeometry` for machined-edge reading, and every archetype
 * carries domain-specific greebles (Javelin CLU sight, RPG iron
 * sights, Falcon catwalks, TEL hydraulic ram, silo blast door) so
 * the operator preview matches a studio render rather than a
 * blueprint-toy.
 *
 * @req SR-LAUNCH-3D-001 SR-LAUNCH-3D-PARITY-001
 */

// ---------------------------------------------------------------------------
// Geometry density + greeble helpers (J-R7.21.23)
// ---------------------------------------------------------------------------

/**
 * Cylinder segment count for hero meshes (tubes, body sections, bores).
 * Matches `buildRocket.ts`'s body-cylinder segment count so the rocket
 * + launcher silhouettes read with the same fidelity when composited.
 */
const CYL_SEG = 96

/**
 * Lower-fidelity segment count for thin / occluded cylinders (bipod
 * legs, rivets, antenna stubs). Saves ~15% triangle budget without
 * visible silhouette change.
 */
const CYL_SEG_LOW = 32

/** Mid-fidelity ring count for raised mounting bands. */
const RING_SEG = 64

/**
 * Build a chamfered-edge box via `ExtrudeGeometry`. Reads as a
 * machined-aluminum part instead of a Minecraft cube. Bevel size is
 * floored at `1 mm` so even a 5-cm sight rail keeps a visible chamfer.
 *
 * @param w  width  (X)
 * @param h  height (Y)
 * @param d  depth  (Z)
 * @param bevel  chamfer size in metres (default 4 mm)
 */
function beveledBox(w: number, h: number, d: number, bevel = 0.004): THREE.BufferGeometry {
  const safeBevel = Math.min(
    Math.max(0.001, bevel),
    Math.min(w, h, d) * 0.45,
  )
  const shape = new THREE.Shape()
  const x = w / 2
  const y = h / 2
  shape.moveTo(-x, -y)
  shape.lineTo(x, -y)
  shape.lineTo(x, y)
  shape.lineTo(-x, y)
  shape.lineTo(-x, -y)
  const geom = new THREE.ExtrudeGeometry(shape, {
    depth: d,
    bevelEnabled: true,
    bevelThickness: safeBevel,
    bevelSize: safeBevel,
    bevelSegments: 2,
  })
  // Centre on Z so the box's geometric centre sits at the origin
  // (matches `BoxGeometry` semantics so callers can swap directly).
  geom.translate(0, 0, -d / 2)
  return geom
}

/**
 * Build a raised mounting band (annular ring) used for tube rings,
 * weld seams, accent bands. Outer radius = `r + thickness`, inner =
 * `r`, height along +Y.
 */
function raisedBand(r: number, thickness: number, height: number): THREE.BufferGeometry {
  return new THREE.CylinderGeometry(
    r + thickness,
    r + thickness,
    height,
    RING_SEG,
    1,
    false,
  )
}

/**
 * Build a hex-shaped bolt head. Used as a row decoration on flange
 * plates. Outer-radius across-corners convention.
 */
function hexBolt(radius: number, height: number): THREE.BufferGeometry {
  return new THREE.CylinderGeometry(radius, radius, height, 6, 1, false)
}

/**
 * Build a thin disc (used for instrument bezels, end-cap accents,
 * sight lenses). Negligible thickness keeps the silhouette crisp.
 */
function lensDisc(radius: number): THREE.BufferGeometry {
  return new THREE.CylinderGeometry(radius, radius, 0.004, RING_SEG)
}

/**
 * Sphere segment used for shoulder pads, dome covers, ergonomic
 * grips. Half-sphere when `phi = Math.PI/2`.
 */
function halfSphere(radius: number, segH = 24, segV = 16): THREE.BufferGeometry {
  return new THREE.SphereGeometry(
    radius, segH, segV,
    0, Math.PI * 2,
    0, Math.PI / 2,
  )
}

/**
 * Build a load-bearing cylindrical member between two exact endpoints.
 *
 * Three.js cylinders are authored on +Y, so the helper owns the otherwise
 * error-prone midpoint/quaternion calculation.  The endpoint pair is also
 * stamped onto `userData` so geometry-contract tests can prove that feet,
 * pivots and brackets share the same physical nodes instead of merely looking
 * close from one camera angle.
 */
function strutBetween(
  start: THREE.Vector3,
  end: THREE.Vector3,
  radius: number,
  material: THREE.Material,
  name: string,
  radialSegments = CYL_SEG_LOW,
): THREE.Mesh {
  const direction = end.clone().sub(start)
  const length = direction.length()
  const strut = new THREE.Mesh(
    new THREE.CylinderGeometry(radius, radius, length, radialSegments),
    material,
  )
  strut.name = name
  strut.position.copy(start).add(end).multiplyScalar(0.5)
  strut.quaternion.setFromUnitVectors(
    new THREE.Vector3(0, 1, 0),
    direction.normalize(),
  )
  strut.userData.connectionStart = start.toArray()
  strut.userData.connectionEnd = end.toArray()
  return strut
}

/** A compact joint collar centred on a structural node. */
function jointCollar(
  center: THREE.Vector3,
  axis: THREE.Vector3,
  radius: number,
  length: number,
  material: THREE.Material,
  name: string,
): THREE.Mesh {
  const collar = strutBetween(
    center.clone().addScaledVector(axis, -length / 2),
    center.clone().addScaledVector(axis, length / 2),
    radius,
    material,
    name,
    RING_SEG,
  )
  collar.userData.jointCenter = center.toArray()
  return collar
}

/** A connected flexible lead whose first and last tube vertices are fixtures. */
function cableBetween(
  points: readonly THREE.Vector3[],
  radius: number,
  material: THREE.Material,
  name: string,
): THREE.Mesh {
  const curve = new THREE.CatmullRomCurve3(
    points.map((point) => point.clone()),
    false,
    'centripetal',
  )
  const cable = new THREE.Mesh(
    new THREE.TubeGeometry(curve, 48, radius, 10, false),
    material,
  )
  cable.name = name
  cable.userData.connectionStart = points[0]?.toArray()
  cable.userData.connectionEnd = points[points.length - 1]?.toArray()
  return cable
}

/**
 * Build an emissive lens material (sight optics, cap LEDs, nav
 * lights, warning beacons). Tagged `userData.disposable = true` so
 * `disposeLauncher` frees it on rebuild — shared palette materials
 * stay alive across rebuilds, but per-instance accents need to be
 * disposed to avoid leaking GPU resources.
 *
 * The cyan default matches `RocketComposer`'s rim light + the bloom
 * threshold so the lens picks up `UnrealBloomPass` glow without
 * needing per-archetype tuning.
 */
function emissiveLens(
  color: THREE.ColorRepresentation = 0x4fb8d6,
  intensity = 0.85,
): THREE.MeshPhysicalMaterial {
  const mat = new THREE.MeshPhysicalMaterial({
    color,
    emissive: color,
    emissiveIntensity: intensity,
    metalness: 0.55,
    roughness: 0.22,
    clearcoat: 0.6,
    clearcoatRoughness: 0.08,
  })
  mat.userData.disposable = true
  return mat
}

/**
 * Build a glass material for canopies / sight covers. Dark tint with
 * high clearcoat so it reads as glass and not paint. Tagged
 * `userData.disposable = true` so it gets freed on rebuild.
 */
function darkGlass(): THREE.MeshPhysicalMaterial {
  const mat = new THREE.MeshPhysicalMaterial({
    color: 0x10141a,
    metalness: 0.05,
    roughness: 0.05,
    clearcoat: 1.0,
    clearcoatRoughness: 0.02,
    transmission: 0.0,
  })
  mat.userData.disposable = true
  return mat
}

// ---------------------------------------------------------------------------
// Public surface
// ---------------------------------------------------------------------------

/**
 * Where on the rocket the attachment point lands. Drives the
 * `LauncherComposer` rocket-positioning logic — without this, the
 * composer would have to maintain a hard-coded `TAIL_ANCHORED` set
 * that grows with every new archetype (Rule #24 OCP violation) and
 * defaults the missing archetypes to `center`-anchored, which buries
 * half the rocket below the ground plane for ground archetypes
 * (`tube`, `silo`, `tower`, ...) and makes the launcher invisible
 * behind the rocket's bisected silhouette.
 *
 * `buildRocket` returns a rocket whose **geometric centre** sits at
 * the local origin and whose nose points along `+Y`. To anchor by
 * tail, the composer shifts by `+axis * (length / 2)` so the tail
 * lands on `rocket_attachment_point`. To anchor by nose, it shifts
 * by `-axis * (length / 2)`. `center` keeps the default copy.
 *
 *   - `tail`   — rocket sits with its bottom (nozzle end) on the
 *                attachment point. Use for tube / silo / canister /
 *                tower / rail / TEL / aircraft_rail. The rocket
 *                extends upward (or along `rocket_axis`) from there.
 *   - `center` — rocket's geometric centre lands on the attachment
 *                point. Use for `aircraft_pylon` (the pylon clamps
 *                the rocket mid-body) and `free_body` (no real
 *                attachment, but mid-air placement reads naturally).
 *   - `nose`   — rocket's nose tip lands on the attachment point.
 *                Reserved for future archetypes (e.g. nose-down
 *                vertical-landing test stands); no archetype uses
 *                this today.
 */
export type RocketAnchor = 'tail' | 'center' | 'nose'

export interface BuiltLauncher {
  /** The full launcher hierarchy. Add to a scene with `scene.add(group)`. */
  group: THREE.Group
  /** Geometric metadata — used by RocketComposer for camera framing. */
  metadata: {
    archetype: LauncherArchetype
    /** Canonical height of the launcher silhouette [m]. */
    total_height_m: number
    /** Canonical horizontal extent (radius) of the footprint [m]. */
    footprint_radius_m: number
    /**
     * World-frame point where the rocket sits inside the launcher.
     * Written into `BuiltLauncher.metadata` so the embedding
     * `<RocketComposer>` (J-R7.21.16b) can position the rocket without
     * per-archetype branching.
     */
    rocket_attachment_point: THREE.Vector3
    /**
     * Initial rocket axis in launcher-local frame. For ground
     * launchers this is +Y; for aircraft launchers it follows the
     * carrier's flight direction (typically +Z when pointed forward).
     * The `<RocketComposer>` aligns the rocket's nose along this axis.
     */
    rocket_axis: THREE.Vector3
    /**
     * Which point on the rocket lands on `rocket_attachment_point`.
     * See `RocketAnchor` for semantics. Every builder MUST declare
     * its anchor explicitly — the composer no longer maintains a
     * hard-coded list (Rule #24 OCP).
     */
    rocket_anchor: RocketAnchor
  }
}

/**
 * Permissive config bag — every field is optional so the wizard can
 * call `buildLauncher('rail', {})` while the user still has half-empty
 * forms. Builders fall back to representative defaults when fields are
 * absent, so the empty preview shows a recognisable AIM-9 / Falcon 9 /
 * Iskander silhouette right out of the gate.
 *
 * Field names mirror the C++ Config structs registered with
 * `JIHAD_REGISTER_LAUNCHER` so the wizard's per-archetype form generator
 * (J-R7.21.16b) can pass the same JSON shape used by
 * `jihad_py.launchers.create()`.
 */
export interface LauncherConfig {
  // ── Universal pose (J-LAUNCH-PREVIEW-ATTITUDE 2026-06-05) ─────────
  //
  // Rule #41 Quantity Handoff closure: the user's launch elevation
  // entered on Stage 2.3 (`mission.draft.launchSetup.elevation_deg` =
  // "° from HORIZONTAL") feeds the 3D launcher preview so the visual
  // matches the form input. Convention: `pose_elevation_deg` is "°
  // above horizontal" (90 = vertical = the canonical pose, 0 =
  // horizontal) — IDENTICAL to the form field, so the relationship is
  // now a straight pass-through (J-LAUNCH-ELEVATION-UNIFY 2026-06-12):
  //
  //   pose_elevation_deg = elevation_deg
  //
  // Used by tube / soft_tube / aircraft_rail / aircraft_pylon builders
  // (the archetypes whose mount canonically tilts with the rocket).
  // `free_body` is deliberately excluded: it has no physical mount to
  // tilt, only an inertial 6-DOF origin glyph while the WASM launchState
  // owns the rocket attitude. The `rail` / `tel` archetypes have their own
  // legacy per-archetype elevation fields (`rail_elevation_deg`,
  // `target_erection_angle_deg`) — the wire layer
  // (`LaunchPlatformPreviewRail.vue::launcherConfig`) routes the form
  // value to whichever field the active archetype consumes.
  //
  // Vertical-only archetypes (canister_vls / silo / tower) silently
  // ignore both pose fields — they are vertical by physical design
  // (VLS bay, ICBM silo, Saturn-V gantry).
  pose_elevation_deg?: number
  pose_azimuth_deg?: number

  // ── Rail ──────────────────────────────────────────────────────────
  rail_length_m?: number
  rail_effective_length_m?: number
  rail_friction_coefficient?: number
  tip_off_time_constant_s?: number
  rail_elevation_deg?: number
  rail_azimuth_deg?: number

  // ── Tube / soft_tube ──────────────────────────────────────────────
  tube_length_m?: number
  tube_inner_diameter_m?: number
  // Legacy visual alias kept for old callers; the launcher registry
  // canonical key is `tube_inner_diameter_m`.
  bore_diameter_m?: number
  barrel_length_m?: number

  // ── Canister VLS ──────────────────────────────────────────────────
  canister_length_m?: number
  // Legacy visual alias kept for old callers; the registry key is
  // `canister_length_m`.
  canister_height_m?: number
  canister_inner_diameter_m?: number
  // Legacy visual alias kept for old callers; the registry key is
  // `canister_inner_diameter_m`.
  canister_diameter_m?: number
  cells_per_row?: number
  rows?: number

  // ── Silo ──────────────────────────────────────────────────────────
  silo_depth_m?: number
  silo_inner_diameter_m?: number
  // Legacy visual alias kept for old callers; the registry key is
  // `silo_inner_diameter_m`.
  silo_diameter_m?: number
  apron_radius_m?: number

  // ── TEL ───────────────────────────────────────────────────────────
  truck_length_m?: number
  truck_width_m?: number
  // Legacy visual alias for TEL. The launcher registry canonical key
  // is `rail_length_m`; the physical TEL rail and visual erector arm
  // are the same longitudinal launcher member.
  erector_length_m?: number
  /** Erector pitch from horizontal. 0 = stowed, 90 = vertical. */
  target_erection_angle_deg?: number
  start_erection_angle_deg?: number

  // ── Tower ─────────────────────────────────────────────────────────
  tower_height_m?: number
  tower_width_m?: number
  num_engines?: number

  // ── Aircraft (pylon + rail) ───────────────────────────────────────
  carrier_length_m?: number
  carrier_wingspan_m?: number
  /** Carrier attitude only; intentionally independent of launch elevation. */
  carrier_pitch_deg?: number
  carrier_heading_deg?: number
  pylon_drop_m?: number
  rail_offset_m?: number

  /** Pass-through — additional fields allowed for future archetypes. */
  [extra: string]: unknown
}

// ---------------------------------------------------------------------------
// Dispatch — every archetype maps to a concrete builder function.
// ---------------------------------------------------------------------------

type BuilderFn = (cfg: LauncherConfig) => BuiltLauncher

/**
 * Map every `LauncherArchetype` enum value to a builder. The test
 * suite asserts byte-identity between this table's keys and
 * `LAUNCHER_ARCHETYPES`; a missing entry is a compile-time bug.
 */
const BUILDERS: Record<LauncherArchetype, BuilderFn> = {
  free_body: buildFreeBody,
  rail: buildRail,
  tube: buildTube,
  soft_tube: buildSoftTube,
  canister_vls: buildCanisterVLS,
  silo: buildSilo,
  tel: buildTel,
  tower: buildTower,
  aircraft_pylon: buildAircraftPylon,
  aircraft_rail: buildAircraftRail,
}

/**
 * Public entry point. Throws `UnknownLauncherArchetype` on an
 * unrecognised archetype string (matches the Python migration tool's
 * fail-loud policy from J-R7.21.13).
 */
/**
 * Archetypes whose mount canonically tilts with the rocket. The
 * `pose_elevation_deg` / `pose_azimuth_deg` fields in `LauncherConfig`
 * rotate the entire launcher group for these archetypes. `free_body`
 * intentionally ignores both fields because its glyph marks the release
 * origin and must stay coincident with the simulator datum instead of
 * orbiting away as a tilted "platform". The remaining
 * archetypes either have their own legacy elevation field (`rail` →
 * `rail_elevation_deg`, `tel` → `target_erection_angle_deg`) or are
 * vertical-only by physical design (`canister_vls`, `silo`, `tower`).
 *
 * J-LAUNCH-PREVIEW-ATTITUDE 2026-06-05 — Rule #41 closure.
 */
const POSE_TILTABLE_ARCHETYPES: ReadonlySet<LauncherArchetype> = new Set([
  'tube',
  'soft_tube',
])

const AZIMUTH_POSE_ARCHETYPES: ReadonlySet<LauncherArchetype> = new Set([
  'rail',
  'tube',
  'soft_tube',
  'tel',
])

const AIRCRAFT_ARCHETYPES: ReadonlySet<LauncherArchetype> = new Set([
  'aircraft_rail',
  'aircraft_pylon',
])

/**
 * Convert the mission heading convention (clockwise from north) to the
 * Three.js scene yaw used by launchers whose local forward axis is +Z.
 *
 * The preview maps NED to scene coordinates as:
 *
 *   north → +X, up → +Y, east → +Z
 *
 * Therefore heading 0° must point +X and heading 90° must point +Z.
 * A +Z-authored launcher reaches that basis with yaw = 90° - heading.
 *
 * Keep this conversion beside the launcher transform rather than duplicating
 * raw azimuth radians in each builder. The released rocket uses the same NED
 * mapping in `LauncherComposer.vue`; this helper is the pre-release half of
 * that shared direction contract.
 */
function sceneYawFromHeadingDeg(headingDeg: number): number {
  return ((90 - headingDeg) * Math.PI) / 180
}

export function buildLauncher(
  archetype: LauncherArchetype,
  config: LauncherConfig = {},
): BuiltLauncher {
  const builder = BUILDERS[archetype]
  if (!builder) {
    throw new UnknownLauncherArchetype(
      `Unknown launcher archetype: ${String(archetype)}. ` +
        `Expected one of ${LAUNCHER_ARCHETYPES.join(', ')}.`,
    )
  }
  const built = builder(config)
  built.group.name = `launcher:${archetype}`

  // Runtime-consume the authored five-part manifest for every physical
  // archetype. Each part receives its own deterministic mount anchor. The
  // procedural model remains the explicit first-paint/fallback silhouette;
  // authored GLBs add the recognizable host, primary skin, hardware, and
  // detail without changing the physics-derived attachment metadata.
  installAuthoredPartSlots(archetype, config, built)

  // J-LAUNCH-PREVIEW-ATTITUDE — apply universal pose rotation for the
  // tiltable archetypes (Rule #41 closure: Stage 2.3 elevation_deg
  // reaches the 3D mount mesh). Default elevation = 90 (vertical) so
  // omitting the field preserves the legacy canonical pose. Vertical-
  // only archetypes (VLS / silo / tower) and the legacy-elevation
  // archetypes (rail / tel) skip this branch — `rail` consumes
  // `rail_elevation_deg` inside `buildRail`, `tel` consumes
  // `target_erection_angle_deg` inside `buildTel`, the rest stay
  // vertical by physical design.
  if (AIRCRAFT_ARCHETYPES.has(archetype)) {
    // The aircraft is the carrier, not a ground launcher. Generic launch
    // elevation/azimuth describe the weapon trajectory and must never stand
    // the complete carrier on its tail. Only explicit carrier attitude
    // controls this group; absent/malformed values mean level flight.
    const pitchDeg = clamp(config.carrier_pitch_deg, -90, 90, 0)
    const headingDeg = clamp(config.carrier_heading_deg, -360, 720, 0)
    built.group.rotation.set(
      (-pitchDeg * Math.PI) / 180,
      (headingDeg * Math.PI) / 180,
      0,
      'YXZ',
    )
  } else if (POSE_TILTABLE_ARCHETYPES.has(archetype)) {
    const elevDeg = config.pose_elevation_deg ?? 90
    // The procedural tube is authored nose-up (+Y). Tilting it around +X by
    // (90° - elevation) makes its horizontal projection point along local +Z.
    // Mission heading is clockwise from north, while the scene basis is
    // north=+X/east=+Z, so heading 90° is the identity yaw.
    const headingDeg = config.pose_azimuth_deg ?? 90
    // Default pose: elevation=90 → rotation.x = 0 (vertical, +Y up).
    // elevation=0 (horizontal) → rotation.x = +π/2 (tipped forward,
    // muzzle points along +Z). The sign convention mirrors `buildRail`
    // whose declared local rocket axis has the same +Z horizontal projection.
    const tiltRad = ((90 - elevDeg) * Math.PI) / 180
    const yawRad = sceneYawFromHeadingDeg(headingDeg)
    built.group.rotation.set(tiltRad, yawRad, 0, 'YXZ')
  } else if (AZIMUTH_POSE_ARCHETYPES.has(archetype)) {
    const headingDeg =
      config.pose_azimuth_deg ??
      config.rail_azimuth_deg ??
      (archetype === 'tel' ? 270 : 90)
    if (archetype === 'tel') {
      // TEL's erector is authored toward local -Z. Convert it to the same
      // north=+X/east=+Z scene basis without pitching the vehicle chassis.
      built.group.rotation.y = sceneYawFromHeadingDeg(headingDeg) + Math.PI
    } else {
      // Rail's authored horizontal projection is local +Z.
      built.group.rotation.y = sceneYawFromHeadingDeg(headingDeg)
    }
  }

  return built
}

export class UnknownLauncherArchetype extends Error {
  override readonly name = 'UnknownLauncherArchetype'
}

function launcherSlotForPart(part: LauncherPartEntry) {
  if (part.role === 'host') return 'host' as const
  if (part.role === 'primary') {
    switch (part.category) {
      case 'rails':
        return 'beam' as const
      case 'tubes':
        return 'tube' as const
      case 'masts':
        return 'mast' as const
      case 'erectors':
        return 'erector' as const
      case 'lids':
        return 'lid' as const
      default:
        return 'hardware' as const
    }
  }
  return part.role === 'detail' ? ('detail' as const) : ('hardware' as const)
}

function installAuthoredPartSlots(
  archetype: LauncherArchetype,
  _cfg: LauncherConfig,
  built: BuiltLauncher,
): void {
  const manifest = launcherManifestFor(archetype)
  if (archetype === 'free_body') {
    if (manifest.parts.length !== 0) {
      throw new Error(
        'free_body launcher manifest must remain explicitly empty',
      )
    }
    return
  }
  if (manifest.parts.length === 0) {
    throw new Error(`Launcher manifest for ${archetype} has no runtime parts`)
  }

  for (const part of manifest.parts) {
    const anchor = new THREE.Group()
    anchor.name = `manifest:${part.role ?? 'hardware'}:${part.id}`
    const role = part.role ?? 'hardware'
    tagLauncherPartSlot(anchor, {
      slot: launcherSlotForPart(part),
      // The authored catalog is runtime-visible as an explicit fallback
      // classification, but no GLB may enter the scene until its axis + mount
      // transform is semantically authored and browser-verified. Numeric
      // bounds alone accepted a wrong-axis rail, so guessed transforms are
      // deliberately forbidden for every archetype.
      mode: 'overlay',
      category: part.category,
      partId: part.id,
      axialBase: 0,
      axialLength: 0,
      radius: 0,
      localOffset: [0, 0, 0],
      shapeFamily: part.id,
      assemblyPolicy: 'procedural-fallback',
      fallbackReason:
        `unverified ${archetype} GLB axis/mount contract; ` +
        'coherent procedural assembly retained',
      materialKey:
        role === 'host'
          ? 'host'
          : role === 'detail'
            ? 'accent'
            : role === 'primary'
              ? 'body'
              : 'dark',
    })
    built.group.add(anchor)
  }
}

// ---------------------------------------------------------------------------
// Shared palettes — single instance per archetype family, reused
// across rebuilds. Freed by `disposeLauncherPalettes()` at app
// teardown (or by the hot-reload teardown path in dev).
// ---------------------------------------------------------------------------

let _gantry: LauncherGantryPalette | null = null
let _tactical: LauncherTacticalPalette | null = null
let _aircraft: LauncherAircraftPalette | null = null

function gantry(): LauncherGantryPalette {
  if (_gantry === null) _gantry = gantryPalette()
  return _gantry
}

function tactical(): LauncherTacticalPalette {
  if (_tactical === null) _tactical = tacticalPalette()
  return _tactical
}

function aircraft(): LauncherAircraftPalette {
  if (_aircraft === null) _aircraft = aircraftPalette()
  return _aircraft
}

/** Free every shared palette. Idempotent. */
export function disposeLauncherPalettes(): void {
  if (_gantry !== null) {
    disposeGantryPalette(_gantry)
    _gantry = null
  }
  if (_tactical !== null) {
    disposeTacticalPalette(_tactical)
    _tactical = null
  }
  if (_aircraft !== null) {
    disposeAircraftPalette(_aircraft)
    _aircraft = null
  }
}

type LauncherPartMaterialKey =
  | 'host'
  | 'body'
  | 'accent'
  | 'dark'
  | 'ground'
  | 'structure'
  | 'detail'
  | 'fuselage'
  | 'glass'

/**
 * Expose the launcher's tuned PBR palette to the async GLB enhancer,
 * matching `buildRocket.ts::partMaterialMap`. Without this, loaded
 * launcher parts keep flat/generated glTF materials and can render as
 * pale blocks inside the cinematic scene.
 */
export function launcherPartMaterialMap(
  archetype: LauncherArchetype,
): Record<LauncherPartMaterialKey, THREE.Material> {
  if (
    archetype === 'aircraft_pylon' ||
    archetype === 'aircraft_rail' ||
    archetype === 'free_body'
  ) {
    const p = aircraft()
    return {
      host: p.fuselage,
      body: p.fuselage,
      accent: p.accent,
      dark: p.dark,
      ground: p.dark,
      structure: p.fuselage,
      detail: p.accent,
      fuselage: p.fuselage,
      glass: p.glass,
    }
  }

  if (
    archetype === 'rail' ||
    archetype === 'tube' ||
    archetype === 'soft_tube'
  ) {
    const p = tactical()
    return {
      host: p.dark,
      body: p.body,
      accent: p.accent,
      dark: p.dark,
      ground: p.ground,
      structure: p.body,
      detail: p.accent,
      fuselage: p.body,
      glass: p.dark,
    }
  }

  const p = gantry()
  return {
    host: p.dark,
    body: p.structure,
    accent: p.accent,
    dark: p.dark,
    ground: p.dark,
    structure: p.structure,
    detail: p.detail,
    fuselage: p.structure,
    glass: p.dark,
  }
}

/**
 * Walk a launcher group and dispose every geometry. Most materials
 * are shared palette singletons (freed only by `disposeLauncherPalettes()`)
 * but per-archetype accents (emissive lenses, dark glass canopies)
 * carry `userData.disposable = true` and are freed here so they
 * don't leak across rebuilds.
 */
export function disposeLauncher(group: THREE.Group): void {
  group.traverse((obj) => {
    const m = obj as THREE.Mesh
    if (m.geometry) m.geometry.dispose()
    const mat = (m as unknown as { material?: THREE.Material | THREE.Material[] }).material
    if (!mat) return
    const list = Array.isArray(mat) ? mat : [mat]
    for (const x of list) {
      if (x && (x.userData as { disposable?: boolean })?.disposable === true) {
        x.dispose()
      }
    }
  })
}

// ===========================================================================
// 10 archetype builders — one per LAUNCHER_ARCHETYPES entry.
//
// Every builder is a pure function: same inputs ⇒ same outputs (modulo
// the shared palette caches), no globals beyond the palette singletons.
// ===========================================================================

// ---------------------------------------------------------------------------
// 1. Free body — no visible launcher; the rocket leaves unconstrained.
// ---------------------------------------------------------------------------

function buildFreeBody(_cfg: LauncherConfig): BuiltLauncher {
  const group = new THREE.Group()
  group.name = 'free-body-launcher'
  const pal = aircraft()
  const originY = 0.38
  const axisLen = 0.32
  const axisRadius = 0.006
  const coneH = 0.045

  const ringMat = new THREE.MeshBasicMaterial({
    color: 0x6e7a8f,
    transparent: true,
    opacity: 0.42,
    depthWrite: false,
  })
  ringMat.userData.disposable = true
  const ringGeom = new THREE.TorusGeometry(0.18, 0.0025, 8, 48)
  for (const rot of [
    new THREE.Euler(Math.PI / 2, 0, 0),
    new THREE.Euler(0, Math.PI / 2, 0),
    new THREE.Euler(0, 0, Math.PI / 2),
  ]) {
    const ring = new THREE.Mesh(ringGeom, ringMat)
    ring.position.y = originY
    ring.rotation.copy(rot)
    group.add(ring)
  }

  const hub = new THREE.Mesh(
    new THREE.SphereGeometry(0.035, 24, 16),
    emissiveLens(0x4fb8d6, 0.75),
  )
  hub.position.y = originY
  group.add(hub)

  const axisMat = new THREE.MeshPhysicalMaterial({
    color: 0xa8b5c6,
    emissive: 0x2e90a8,
    emissiveIntensity: 0.18,
    metalness: 0.35,
    roughness: 0.38,
  })
  axisMat.userData.disposable = true

  const makeAxis = (dir: THREE.Vector3): void => {
    const axis = dir.clone().normalize()
    const quat = new THREE.Quaternion().setFromUnitVectors(
      new THREE.Vector3(0, 1, 0),
      axis,
    )
    const shaft = new THREE.Mesh(
      new THREE.CylinderGeometry(axisRadius, axisRadius, axisLen, CYL_SEG_LOW),
      axisMat,
    )
    shaft.quaternion.copy(quat)
    shaft.position
      .set(0, originY, 0)
      .addScaledVector(axis, axisLen / 2)
    group.add(shaft)

    const cone = new THREE.Mesh(
      new THREE.ConeGeometry(axisRadius * 2.8, coneH, CYL_SEG_LOW),
      axisMat,
    )
    cone.quaternion.copy(quat)
    cone.position
      .set(0, originY, 0)
      .addScaledVector(axis, axisLen + coneH / 2)
    group.add(cone)
  }

  makeAxis(new THREE.Vector3(1, 0, 0))
  makeAxis(new THREE.Vector3(0, 1, 0))
  makeAxis(new THREE.Vector3(0, 0, 1))

  const datum = new THREE.Mesh(
    new THREE.SphereGeometry(0.018, 16, 10),
    pal.accent,
  )
  datum.position.set(-0.16, originY - 0.12, 0.12)
  group.add(datum)

  return {
    group,
    metadata: {
      archetype: 'free_body',
      total_height_m: originY + axisLen + coneH,
      footprint_radius_m: axisLen + coneH,
      rocket_attachment_point: new THREE.Vector3(0, originY, 0),
      rocket_axis: new THREE.Vector3(0, 1, 0),
      // Free body — no real attachment. The visible geometry is only a
      // 6-DOF origin glyph, not a physical launcher or platform.
      rocket_anchor: 'center',
    },
  }
}

// ---------------------------------------------------------------------------
// 2. Rail — portable/light ground rail on a tripod support.
// ---------------------------------------------------------------------------

function buildRail(cfg: LauncherConfig): BuiltLauncher {
  const group = new THREE.Group()
  group.name = 'rail-launcher'
  const pal = tactical()

  // The backend envelope permits long instrumented rails, but an absent
  // config is an inspection reference rather than permission to imply a
  // 9.5 m test track. Use the authored portable-rail native length.
  const length = clamp(cfg.rail_length_m, 0.1, 50.0, 1.6)
  const effectiveLength = clamp(
    cfg.rail_effective_length_m,
    0.001,
    length,
    Math.min(0.82, length),
  )
  const effectiveOverflow =
    typeof cfg.rail_effective_length_m === 'number' &&
    Number.isFinite(cfg.rail_effective_length_m) &&
    cfg.rail_effective_length_m > length
  const frictionMu = clamp(cfg.rail_friction_coefficient, 0.0, 1.0, 0.1)
  const tipOffTau = clamp(cfg.tip_off_time_constant_s, 0.0, 1.0, 0.05)
  const elev = (clamp(cfg.rail_elevation_deg, -90, 90, 8) * Math.PI) / 180
  const beamThickness = 0.072
  const beamWidth = 0.1
  const baseY = 0.46
  const padTopY = 0.03
  const beamDirection = new THREE.Vector3(0, Math.sin(elev), Math.cos(elev))
  const beamNormal = new THREE.Vector3(0, Math.cos(elev), -Math.sin(elev))
  const railPoint = (axialM: number, normalM = 0): THREE.Vector3 =>
    new THREE.Vector3(0, baseY, 0)
      .addScaledVector(beamDirection, axialM)
      .addScaledVector(beamNormal, normalM)

  // The rail gets a slightly harder, phosphate-coated steel finish while
  // retaining the tactical palette's colour language.
  const railSteel = pal.body.clone()
  railSteel.metalness = 0.42
  railSteel.roughness = 0.58
  railSteel.clearcoat = 0.08
  railSteel.userData.disposable = true
  const hardwareSteel = pal.dark.clone()
  hardwareSteel.metalness = 0.72
  hardwareSteel.roughness = 0.42
  hardwareSteel.userData.disposable = true

  // ────────── Continuous rail / cradle / elevation pivot ──────────
  const beam = new THREE.Mesh(
    beveledBox(beamWidth, beamThickness, length, 0.005),
    railSteel,
  )
  beam.name = 'rail:beam'
  beam.position.copy(railPoint(0))
  beam.rotation.x = -elev
  group.add(beam)

  // A rigid saddle touches the beam underside and transfers load into the
  // transverse pivot shaft; cheek plates overlap both members.
  const cradleTop = railPoint(0, -beamThickness / 2)
  const cradleHeight = 0.09
  const cradle = new THREE.Mesh(
    beveledBox(0.38, cradleHeight, 0.2, 0.008),
    railSteel,
  )
  cradle.name = 'rail:central-cradle'
  cradle.position.copy(cradleTop).addScaledVector(beamNormal, -cradleHeight / 2)
  cradle.rotation.x = -elev
  group.add(cradle)

  const pivotCenter = new THREE.Vector3(0, baseY - 0.085, 0)
  group.add(
    jointCollar(
      pivotCenter,
      new THREE.Vector3(1, 0, 0),
      0.048,
      0.44,
      hardwareSteel,
      'rail:elevation-pivot-shaft',
    ),
  )
  for (const sign of [-1, 1]) {
    const cheek = new THREE.Mesh(
      beveledBox(0.028, 0.17, 0.18, 0.004),
      railSteel,
    )
    cheek.name = `rail:pivot-cheek:${sign < 0 ? 'left' : 'right'}`
    cheek.position.set(sign * 0.155, baseY - 0.025, 0)
    cheek.rotation.x = -elev
    group.add(cheek)
  }

  // Mounting shoes are clamp assemblies: each shoe sits flush on the beam
  // top and its two jaws overlap the side faces. No detached friction blocks.
  const shoeHeight = 0.026
  const jawThickness = 0.01 + frictionMu * 0.014
  for (const [index, tNorm] of [0.18, 0.5, 0.82].entries()) {
    const axial = (tNorm - 0.5) * length
    const shoe = new THREE.Mesh(
      beveledBox(beamWidth * 1.42, shoeHeight, 0.072, 0.003),
      hardwareSteel,
    )
    shoe.name = `rail:mount-shoe:${index}`
    shoe.position.copy(railPoint(axial, beamThickness / 2 + shoeHeight / 2))
    shoe.rotation.x = -elev
    group.add(shoe)

    for (const sign of [-1, 1]) {
      const jaw = new THREE.Mesh(
        beveledBox(jawThickness, beamThickness + shoeHeight, 0.064, 0.002),
        hardwareSteel,
      )
      jaw.name = `rail:mount-clamp:${index}:${sign < 0 ? 'left' : 'right'}`
      jaw.position.copy(railPoint(axial, shoeHeight / 2))
      jaw.position.x = sign * (beamWidth / 2 + jawThickness / 2)
      jaw.rotation.x = -elev
      group.add(jaw)
    }
  }

  // Effective travel is encoded as an inset wear strip physically bonded to
  // the beam; the exit stop is an attached clamp, never a floating marker.
  const travelCenter = -length / 2 + effectiveLength / 2
  const travel = new THREE.Mesh(
    beveledBox(beamWidth * 0.34, 0.006, effectiveLength, 0.001),
    hardwareSteel,
  )
  travel.name = 'rail:effective-travel'
  travel.position.copy(railPoint(travelCenter, beamThickness / 2 + 0.003))
  travel.rotation.x = -elev
  group.add(travel)

  const exitAxial = Math.min(-length / 2 + effectiveLength, length / 2 - 0.025)
  const exitMarker = new THREE.Mesh(
    beveledBox(beamWidth * 1.52, 0.048, 0.045, 0.003),
    effectiveOverflow ? pal.accent : pal.dark,
  )
  exitMarker.name = 'rail:effective-exit-stop'
  exitMarker.position.copy(railPoint(exitAxial, beamThickness / 2 + 0.024))
  exitMarker.rotation.x = -elev
  group.add(exitMarker)

  // The tip-off constant changes the diameter of a real nose damper bolted
  // through the exit-stop bracket; it is no longer represented by a torus.
  const damperStart = railPoint(length / 2 - 0.16, -beamThickness / 2 - 0.018)
  const damperEnd = railPoint(
    length / 2 - 0.055,
    -beamThickness / 2 - 0.018 - tipOffTau * 0.035,
  )
  group.add(
    strutBetween(
      damperStart,
      damperEnd,
      0.012 + tipOffTau * 0.008,
      hardwareSteel,
      'rail:tip-off-damper',
    ),
  )

  // Front stop / blast guard overlaps the beam nose.
  const blastPlate = new THREE.Mesh(
    beveledBox(beamWidth * 2.2, 0.1, 0.045, 0.004),
    hardwareSteel,
  )
  blastPlate.name = 'rail:nose-stop'
  blastPlate.position.copy(railPoint(length / 2 - 0.012, 0.018))
  blastPlate.rotation.x = -elev
  group.add(blastPlate)

  // ────────── Tripod with exact shared endpoints ──────────
  const footHeight = 0.018
  const feet = [
    {
      id: 'front-left',
      center: new THREE.Vector3(-0.34, padTopY + footHeight / 2, 0.34),
      top: new THREE.Vector3(-0.13, pivotCenter.y, 0.055),
    },
    {
      id: 'front-right',
      center: new THREE.Vector3(0.34, padTopY + footHeight / 2, 0.34),
      top: new THREE.Vector3(0.13, pivotCenter.y, 0.055),
    },
    {
      id: 'rear',
      center: new THREE.Vector3(0, padTopY + footHeight / 2, -0.52),
      top: new THREE.Vector3(0, pivotCenter.y - 0.015, -0.075),
    },
  ] as const
  for (const fixture of feet) {
    const foot = new THREE.Mesh(
      new THREE.CylinderGeometry(0.065, 0.072, footHeight, CYL_SEG_LOW),
      hardwareSteel,
    )
    foot.name = `rail:foot:${fixture.id}`
    foot.position.copy(fixture.center)
    foot.userData.contactY = padTopY
    group.add(foot)

    const legStart = fixture.center.clone()
    legStart.y += footHeight / 2
    group.add(
      strutBetween(
        legStart,
        fixture.top,
        fixture.id === 'rear' ? 0.027 : 0.024,
        hardwareSteel,
        `rail:leg:${fixture.id}`,
      ),
    )
    group.add(
      jointCollar(
        fixture.top,
        new THREE.Vector3(1, 0, 0),
        0.035,
        0.075,
        railSteel,
        `rail:leg-joint:${fixture.id}`,
      ),
    )
  }

  // Rear elevation screw forms a second connected load path from the rear
  // leg into the underside of the rail cradle.
  const rearLegStart = feet[2].center.clone()
  rearLegStart.y += footHeight / 2
  const screwStart = rearLegStart
    .clone()
    .lerp(
      feet[2].top,
      (0.24 - rearLegStart.y) / (feet[2].top.y - rearLegStart.y),
    )
  const screwEnd = railPoint(-0.2, -beamThickness / 2)
  group.add(
    strutBetween(
      screwStart,
      screwEnd,
      0.018,
      railSteel,
      'rail:elevation-screw',
    ),
  )
  group.add(
    jointCollar(
      screwStart,
      new THREE.Vector3(0, 1, 0),
      0.029,
      0.055,
      hardwareSteel,
      'rail:elevation-screw-collar',
    ),
  )

  // ────────── Bracketed control box + endpoint-connected cable ──────────
  const bracketRoot = railPoint(-length * 0.28, -beamThickness / 2)
  const bracketEnd = bracketRoot.clone().add(new THREE.Vector3(0.14, -0.09, 0))
  group.add(
    strutBetween(
      bracketRoot,
      bracketEnd,
      0.014,
      hardwareSteel,
      'rail:junction-bracket',
    ),
  )
  const junction = new THREE.Mesh(
    beveledBox(0.13, 0.09, 0.09, 0.006),
    railSteel,
  )
  junction.name = 'rail:junction-box'
  junction.position.copy(bracketEnd).add(new THREE.Vector3(0.035, 0, 0))
  group.add(junction)

  const cableStart = junction.position
    .clone()
    .add(new THREE.Vector3(0.03, -0.035, -0.02))
  const cableEnd = screwStart.clone()
  group.add(
    cableBetween(
      [
        cableStart,
        cableStart.clone().add(new THREE.Vector3(0.02, -0.08, -0.06)),
        cableEnd.clone().add(new THREE.Vector3(0.035, -0.025, 0.04)),
        cableEnd,
      ],
      0.006,
      hardwareSteel,
      'rail:junction-cable',
    ),
  )

  // Junction box LED (warning indicator — emissive amber).
  const led = new THREE.Mesh(lensDisc(0.006), emissiveLens(0xffa726, 0.85))
  led.name = 'rail:junction-led'
  led.position.copy(junction.position).add(new THREE.Vector3(0, 0, 0.047))
  led.rotation.x = Math.PI / 2
  group.add(led)

  // ────────── Compact field pad; every foot's bottom equals padTopY ─────
  const apron = new THREE.Mesh(
    beveledBox(1.02, padTopY, Math.max(1.55, length + 0.28), 0.006),
    pal.ground,
  )
  apron.name = 'rail:field-pad'
  apron.userData.cameraBoundsExclude = true
  apron.position.y = padTopY / 2
  group.add(apron)

  const lane = new THREE.Mesh(
    new THREE.BoxGeometry(0.045, 0.0015, Math.max(1.45, length + 0.18)),
    pal.accent,
  )
  lane.name = 'rail:pad-centerline'
  lane.userData.cameraBoundsExclude = true
  lane.position.y = padTopY + 0.00075
  group.add(lane)

  const attachmentPoint = railPoint(0, beamThickness / 2 + shoeHeight)
  return {
    group,
    metadata: {
      archetype: 'rail',
      total_height_m: railPoint(length / 2, beamThickness / 2 + shoeHeight).y,
      footprint_radius_m: Math.max(0.6, length / 2 + 0.3),
      rocket_attachment_point: attachmentPoint,
      // The rail beam lies along +Z and is tilted up by `elev` around X
      // via `beam.rotation.x = -elev`. The rocket must lie along the
      // beam, NOT perpendicular to it. `rotateAxis(π/2 - elev, 'X')`
      // rotates +Y by (π/2 - elev) about X, giving (0, sin elev, cos elev)
      // — almost +Z for low elevations, +Y at elev = 90°. Matches the
      // beam's world-space direction and the TEL pattern.
      rocket_axis: rotateAxis(Math.PI / 2 - elev, 'X'),
      // Rail — rocket tail sits on the rear mounting shoe, nose
      // extends forward along the beam. Anchoring by center would
      // bisect the rocket through the middle shoe.
      rocket_anchor: 'tail',
    },
  }
}

// ---------------------------------------------------------------------------
// 3. Tube — closed barrel + chamber-pressure pulse (Stinger / RPG-7 / BM-21).
// ---------------------------------------------------------------------------

function buildTube(cfg: LauncherConfig): BuiltLauncher {
  const group = new THREE.Group()
  const pal = tactical()

  const length = clamp(cfg.tube_length_m, 0.3, 25.0, 1.5)
  const bore = clamp(
    cfg.tube_inner_diameter_m ?? cfg.bore_diameter_m,
    0.05,
    2.5,
    0.07,
  )
  const wall = bore * 0.15
  const tubeR = bore / 2 + wall
  const yBase = 0.10
  const yMuzzle = yBase + length
  const yMid = yBase + length / 2

  // ────────── Barrel (high-segment cylinder) ──────────
  const barrel = new THREE.Mesh(
    new THREE.CylinderGeometry(tubeR, tubeR, length, CYL_SEG, 4, false),
    pal.body,
  )
  barrel.position.y = yMid
  // Keep the hot-launch tube procedural in runtime. In Stage 2.3 the
  // authored `launch_tube_body` GLB lands after the first paint and can
  // introduce off-axis support geometry under the ground line. Re-enable
  // only after the body GLB is reauthored against the same Y-up tube axis
  // and pinned by a browser golden.
  group.add(barrel)

  // Inner liner — visible at the muzzle.
  const liner = new THREE.Mesh(
    new THREE.CylinderGeometry(bore / 2, bore / 2, length - 0.02, CYL_SEG, 1, true),
    pal.dark,
  )
  liner.position.y = yMid
  group.add(liner)

  // Muzzle ring (raised collar at the front).
  const muzzleRing = new THREE.Mesh(
    raisedBand(tubeR, 0.012, 0.026),
    pal.dark,
  )
  muzzleRing.position.y = yMuzzle - 0.013
  group.add(muzzleRing)

  // ────────── Reinforcement bands (3 along the barrel) ──────────
  for (const tNorm of [0.20, 0.55, 0.85]) {
    const band = new THREE.Mesh(
      raisedBand(tubeR, 0.008, 0.020),
      pal.dark,
    )
    band.position.y = yBase + length * tNorm
    group.add(band)
  }

  // ────────── Closed breech with retention pin ──────────
  const breech = new THREE.Mesh(
    new THREE.CylinderGeometry(tubeR + wall * 0.5, tubeR + wall * 0.5, 0.06, CYL_SEG),
    pal.dark,
  )
  breech.position.y = yBase + 0.03
  group.add(breech)

  // Retention pin (cylindrical bolt sticking out radially).
  const pin = new THREE.Mesh(
    new THREE.CylinderGeometry(0.012, 0.012, 0.05, CYL_SEG_LOW),
    pal.body,
  )
  pin.position.set(tubeR + 0.03, yBase + 0.03, 0)
  pin.rotation.z = Math.PI / 2
  group.add(pin)
  // Pin head (hex bolt).
  const pinHead = new THREE.Mesh(
    hexBolt(0.018, 0.012),
    pal.dark,
  )
  pinHead.position.set(tubeR + 0.06, yBase + 0.03, 0)
  pinHead.rotation.z = Math.PI / 2
  group.add(pinHead)

  // ────────── Front iron sight (folding post) ──────────
  const frontSightBase = new THREE.Mesh(
    beveledBox(0.04, 0.012, 0.025, 0.002),
    pal.dark,
  )
  frontSightBase.position.set(0, yBase + length * 0.85, tubeR + 0.013)
  group.add(frontSightBase)
  const frontSightPost = new THREE.Mesh(
    new THREE.CylinderGeometry(0.0035, 0.0035, 0.04, 8),
    pal.body,
  )
  frontSightPost.position.set(0, yBase + length * 0.85 + 0.024, tubeR + 0.013)
  group.add(frontSightPost)

  // ────────── Rear iron sight (aperture peep) ──────────
  const rearSightBase = new THREE.Mesh(
    beveledBox(0.06, 0.022, 0.030, 0.002),
    pal.dark,
  )
  rearSightBase.position.set(0, yBase + length * 0.18, tubeR + 0.016)
  group.add(rearSightBase)
  // Aperture ring.
  const aperture = new THREE.Mesh(
    new THREE.TorusGeometry(0.013, 0.003, 6, 16),
    pal.body,
  )
  aperture.position.set(0, yBase + length * 0.18 + 0.020, tubeR + 0.022)
  aperture.rotation.x = Math.PI / 2
  group.add(aperture)

  // ────────── Carry handle on top ──────────
  const carryHandle = new THREE.Mesh(
    new THREE.TorusGeometry(0.05, 0.008, 8, 24, Math.PI),
    pal.body,
  )
  carryHandle.position.set(-tubeR - 0.005, yMid, 0)
  carryHandle.rotation.z = Math.PI / 2
  carryHandle.scale.set(1.0, 1.0, 0.45)
  group.add(carryHandle)

  // ────────── Trigger group (pistol grip + trigger guard) ──────────
  const trigger = new THREE.Mesh(
    beveledBox(0.045, 0.10, 0.045, 0.004),
    pal.dark,
  )
  trigger.position.set(0, yBase + 0.12, tubeR + 0.05)
  trigger.rotation.x = -0.18
  group.add(trigger)
  const trigGuard = new THREE.Mesh(
    new THREE.TorusGeometry(0.022, 0.0035, 6, 16, Math.PI * 1.2),
    pal.body,
  )
  trigGuard.position.set(0, yBase + 0.08, tubeR + 0.06)
  trigGuard.rotation.x = Math.PI / 2
  group.add(trigGuard)

  // No ground apron / bipod here: `tube` is a handheld/shoulder launcher.
  // Ground furniture belongs to rail/TEL/VLS/silo/tower. If we put an
  // "apron" inside this tiltable group, Stage 2.3 rotates it with the tube
  // and the operator sees a vertical black disk instead of a launcher body.

  return {
    group,
    metadata: {
      archetype: 'tube',
      total_height_m: length + yBase + 0.05,
      footprint_radius_m: Math.max(0.18, tubeR + 0.14),
      rocket_attachment_point: new THREE.Vector3(0, yBase + 0.06, 0),
      rocket_axis: new THREE.Vector3(0, 1, 0),
      // Tube — rocket tail rests on the closed breech (just above
      // `yBase + 0.06`). The body extends up through the barrel; if
      // the rocket is shorter than the tube it sits fully inside,
      // longer rockets extend past the muzzle (physically the case
      // for AT-4 / RPG-7 where the warhead protrudes from the front).
      rocket_anchor: 'tail',
    },
  }
}

// ---------------------------------------------------------------------------
// 4. Soft launch tube — eject motor + standoff (Javelin FGM-148 / Spike).
// ---------------------------------------------------------------------------

function buildSoftTube(cfg: LauncherConfig): BuiltLauncher {
  const group = new THREE.Group()
  const pal = tactical()

  const length = clamp(cfg.tube_length_m, 0.3, 5.0, 1.1)
  const bore = clamp(
    cfg.tube_inner_diameter_m ?? cfg.bore_diameter_m,
    0.04,
    0.30,
    0.127,
  )
  const standoffH = 0.45

  const tubeR = bore / 2 + 0.012   // outer tube radius
  const yBreech = standoffH + 0.05 // tube starts here
  const yMuzzle = yBreech + length // tube ends here
  const yMid = yBreech + length / 2

  // ────────── Pistol grip + trigger group (operator's hand) ──────────
  // Sits below the breech on the +Z (operator-facing) side.
  const grip = new THREE.Mesh(
    beveledBox(0.08, 0.16, 0.05, 0.012),
    pal.dark,
  )
  grip.position.set(0, standoffH - 0.06, 0.02)
  // Tilt the grip back ~15° ergonomically (top toward +Z, bottom toward 0).
  grip.rotation.x = -0.26
  group.add(grip)

  const triggerGuard = new THREE.Mesh(
    new THREE.TorusGeometry(0.035, 0.005, 8, 24, Math.PI * 1.2),
    pal.dark,
  )
  triggerGuard.position.set(0, standoffH - 0.10, 0.06)
  triggerGuard.rotation.x = Math.PI / 2
  group.add(triggerGuard)

  // ────────── Shoulder pad (curved rubber, operator-rear) ──────────
  const shoulderPad = new THREE.Mesh(
    halfSphere(0.055, 24, 12),
    pal.dark,
  )
  shoulderPad.position.set(0, yBreech - 0.035, tubeR + 0.045)
  shoulderPad.rotation.x = Math.PI / 2
  shoulderPad.scale.set(1.15, 0.45, 0.80)
  group.add(shoulderPad)

  const shoulderArm = new THREE.Mesh(
    beveledBox(0.05, 0.08, 0.055, 0.004),
    pal.body,
  )
  shoulderArm.position.set(0, yBreech + 0.030, tubeR + 0.028)
  group.add(shoulderArm)

  // ────────── Outer tube body ──────────
  const tube = new THREE.Mesh(
    new THREE.CylinderGeometry(tubeR, tubeR, length, CYL_SEG, 4, false),
    pal.body,
  )
  tube.position.y = yMid
  // Keep the soft tube procedural in runtime. The authored soft_tube_body GLB
  // currently fails visual QA in low-elevation Stage 2.3 preview: the first
  // frame is correct, then the async enhancement swap loads the GLB and the
  // launcher appears to drop below the ground plane. Re-enable only after the
  // GLB origin/mount contract is reauthored and pinned by a browser golden.
  group.add(tube)

  // ────────── 3 raised mounting bands (front / mid / rear) ──────────
  for (const tNorm of [0.12, 0.50, 0.88]) {
    const band = new THREE.Mesh(
      raisedBand(tubeR, 0.008, 0.022),
      pal.dark,
    )
    band.position.y = yBreech + length * tNorm
    group.add(band)
  }

  // ────────── Front frangible cap with cross-stamped marking ──────────
  const capFront = new THREE.Mesh(
    new THREE.CylinderGeometry(tubeR + 0.004, tubeR + 0.004, 0.022, CYL_SEG),
    pal.accent,
  )
  capFront.position.y = yMuzzle + 0.011
  group.add(capFront)

  // The cross-stamped frangibility weakener (2 thin bars across the cap)
  for (const ang of [0, Math.PI / 2]) {
    const bar = new THREE.Mesh(
      new THREE.BoxGeometry(tubeR * 1.7, 0.005, 0.014),
      pal.dark,
    )
    bar.position.y = yMuzzle + 0.024
    bar.rotation.y = ang
    group.add(bar)
  }

  // ────────── Rear breech plug + 4 eject-motor vent slits ──────────
  const capRear = new THREE.Mesh(
    new THREE.CylinderGeometry(tubeR + 0.004, tubeR + 0.004, 0.026, CYL_SEG),
    pal.dark,
  )
  capRear.position.y = yBreech - 0.013
  group.add(capRear)
  for (let i = 0; i < 4; i++) {
    const vent = new THREE.Mesh(
      new THREE.BoxGeometry(0.002, 0.014, 0.012),
      pal.body,
    )
    const a = (i / 4) * Math.PI * 2
    vent.position.set(
      Math.cos(a) * (tubeR + 0.005),
      yBreech - 0.013,
      Math.sin(a) * (tubeR + 0.005),
    )
    vent.lookAt(0, vent.position.y, 0)
    group.add(vent)
  }

  // ────────── CLU optical sight assembly (Day/Night sight box) ──────────
  // Compact module running along the tube axis. Earlier this box used
  // its long dimension on Z, which read as a black cross-bar through
  // the launcher once the whole soft tube was tilted in the preview.
  const cluLen = Math.min(0.26, Math.max(0.12, length * 0.08))
  const cluH = 0.026
  const cluW = 0.050
  const cluZ = tubeR + 0.012
  const cluY = yBreech + length * 0.45

  const cluBody = new THREE.Mesh(
    beveledBox(cluW, cluLen, cluH, 0.004),
    pal.dark,
  )
  cluBody.position.set(0, cluY, cluZ)
  group.add(cluBody)

  // One tiny day-sight lens on the front face; keep it subtle so it
  // does not compete with hotspot markers.
  const dayLens = new THREE.Mesh(
    lensDisc(0.010),
    emissiveLens(0x4fb8d6, 0.45),
  )
  dayLens.position.set(0, cluY + cluLen / 2 + 0.003, cluZ + 0.006)
  group.add(dayLens)

  return {
    group,
    metadata: {
      archetype: 'soft_tube',
      total_height_m: standoffH + length + 0.06,
      footprint_radius_m: Math.max(0.22, tubeR + 0.16),
      rocket_attachment_point: new THREE.Vector3(0, yBreech + 0.10, 0),
      rocket_axis: new THREE.Vector3(0, 1, 0),
      // Soft tube — rocket tail sits on the eject-motor plug at the
      // breech end. The eject motor pushes the rocket out the front
      // cap before main ignition (Javelin / Spike pattern).
      rocket_anchor: 'tail',
    },
  }
}

// ---------------------------------------------------------------------------
// 5. Canister VLS — Mk 41 / Sylver / Patriot ground canister.
// ---------------------------------------------------------------------------

function buildCanisterVLS(cfg: LauncherConfig): BuiltLauncher {
  const group = new THREE.Group()
  const pal = gantry()

  const height = clamp(
    cfg.canister_length_m ?? cfg.canister_height_m,
    1.0,
    15.0,
    7.93,
  )
  const diameter = clamp(
    cfg.canister_inner_diameter_m ?? cfg.canister_diameter_m,
    0.3,
    1.0,
    0.635,
  )
  const cells = clamp(cfg.cells_per_row, 1, 8, 3)
  const rows = clamp(cfg.rows, 1, 8, 3)
  // Cell pitch vs. cell width (`diameter * 1.06`): at 1.15 the ~6 cm
  // inter-cell gap vanished over a 6 m cell height and the array read as
  // one solid monolith instead of a cluster of distinct launch tubes.
  // 1.45 opens a clear gap so each canister is individually legible.
  // (J-LAUNCH-VLS-PITCH-FIX 2026-06-22)
  const cellPitch = diameter * 1.45
  const deckHeight = 0.42
  const deckTopY = deckHeight

  const deckModule = new THREE.Mesh(
    beveledBox(
      cells * cellPitch + 0.72,
      deckHeight,
      rows * cellPitch + 0.72,
      0.035,
    ),
    pal.structure,
  )
  deckModule.name = 'vls:deck-module'
  deckModule.position.y = deckHeight / 2
  group.add(deckModule)

  const ci = Math.floor(cells / 2)
  const cj = Math.floor(rows / 2)

  for (let i = 0; i < cells; i++) {
    for (let j = 0; j < rows; j++) {
      const isCenter = i === ci && j === cj
      const px = (i - (cells - 1) / 2) * cellPitch
      const pz = (j - (rows - 1) / 2) * cellPitch

      // ────────── Canister body (chamfered cube) ──────────
      const can = new THREE.Mesh(
        beveledBox(diameter * 1.06, height, diameter * 1.06, 0.008),
        isCenter ? pal.detail : pal.structure,
      )
      can.name = `vls:embedded-canister:${i}:${j}`
      can.position.set(px, deckTopY - height / 2, pz)
      can.userData.cameraBoundsExclude = true
      // Keep VLS cells procedural until the cell + lid + band stack can be
      // swapped as one aligned assembly. Swapping only `vls_canister_cell`
      // hides the body while the procedural lids/bands remain, which reads
      // as two disconnected decks in the Stage 2.3 preview after async load.
      group.add(can)

      // Reinforcement bands (top + middle + bottom of each cell).
      for (const tNorm of [0.10, 0.50, 0.90]) {
        const band = new THREE.Mesh(
          beveledBox(diameter * 1.10, 0.04, diameter * 1.10, 0.002),
          pal.dark,
        )
        band.position.set(px, deckTopY - height * (1 - tNorm), pz)
        band.userData.cameraBoundsExclude = true
        group.add(band)
      }

      const rim = new THREE.Mesh(
        beveledBox(diameter * 1.15, 0.07, diameter * 1.15, 0.012),
        pal.dark,
      )
      rim.name = `vls:cell-rim:${i}:${j}`
      rim.position.set(px, deckTopY + 0.035, pz)
      group.add(rim)

      // ────────── Hatch lid (closed for inactive cells) ──────────
      if (!isCenter) {
        const lid = new THREE.Mesh(
          beveledBox(diameter * 1.02, 0.06, diameter * 1.02, 0.003),
          pal.accent,
        )
        lid.name = `vls:cell-lid:${i}:${j}`
        lid.position.set(px, deckTopY + 0.075, pz)
        group.add(lid)
        // Hatch hinges (2 along the back edge of the lid).
        for (const hSign of [-1, 1]) {
          const hinge = new THREE.Mesh(
            new THREE.CylinderGeometry(0.018, 0.018, 0.06, CYL_SEG_LOW),
            pal.dark,
          )
          hinge.rotation.z = Math.PI / 2
          hinge.position.set(
            px + hSign * diameter * 0.30,
            deckTopY + 0.105,
            pz - diameter * 0.50,
          )
          group.add(hinge)
        }
        // Status LED on the lid corner (red = closed/safe).
        const led = new THREE.Mesh(
          lensDisc(0.008),
          emissiveLens(0xff4757, 0.85),
        )
        led.position.set(px - diameter * 0.32, deckTopY + 0.108, pz + diameter * 0.32)
        group.add(led)
      } else {
        const openWell = new THREE.Mesh(
          beveledBox(diameter * 0.92, 0.05, diameter * 0.92, 0.01),
          pal.dark,
        )
        openWell.name = 'vls:active-cell-well'
        openWell.position.set(px, deckTopY + 0.075, pz)
        group.add(openWell)
        // Active cell — open well and green ready indication.
        const led = new THREE.Mesh(
          lensDisc(0.012),
          emissiveLens(0x4fb8d6, 0.95),
        )
        led.position.set(px - diameter * 0.32, deckTopY + 0.11, pz + diameter * 0.32)
        group.add(led)
      }
    }
  }

  // ────────── Cable trunk run along the back of the array ──────────
  const trunkLen = cells * cellPitch + 0.4
  const trunk = new THREE.Mesh(
    beveledBox(trunkLen, 0.10, 0.16, 0.005),
    pal.dark,
  )
  trunk.name = 'vls:cable-trunk'
  trunk.position.set(0, 0.26, -((rows - 1) / 2) * cellPitch - diameter * 0.85)
  group.add(trunk)
  // Cable conduits dropping into the trunk (one per column).
  for (let i = 0; i < cells; i++) {
    const conduit = new THREE.Mesh(
      new THREE.CylinderGeometry(0.022, 0.022, 0.30, CYL_SEG_LOW),
      pal.dark,
    )
    conduit.position.set(
      (i - (cells - 1) / 2) * cellPitch,
      0.32,
      -((rows - 1) / 2) * cellPitch - diameter * 0.65,
    )
    group.add(conduit)
  }

  // ────────── Concrete apron with painted lane markings ──────────
  const apronW = cells * cellPitch + 1.2
  const apronD = rows * cellPitch + 1.2
  const apron = new THREE.Mesh(
    beveledBox(apronW, 0.12, apronD, 0.01),
    pal.dark,
  )
  apron.name = 'vls:concrete-apron'
  apron.position.y = 0.06
  group.add(apron)
  // Yellow caution stripe on the front edge.
  const stripe = new THREE.Mesh(
    new THREE.BoxGeometry(apronW * 0.95, 0.001, 0.10),
    pal.accent,
  )
  stripe.position.set(0, 0.125, apronD / 2 - 0.20)
  group.add(stripe)

  for (const sign of [-1, 1]) {
    const servicePanel = new THREE.Mesh(
      beveledBox(0.08, 0.24, apronD * 0.62, 0.018),
      pal.detail,
    )
    servicePanel.name = `vls:service-panel:${sign}`
    servicePanel.position.set(sign * (apronW / 2 - 0.42), 0.28, 0)
    group.add(servicePanel)
  }
  const exhaustPlenum = new THREE.Mesh(
    beveledBox(apronW * 0.7, 0.22, 0.38, 0.025),
    pal.dark,
  )
  exhaustPlenum.name = 'vls:exhaust-plenum'
  exhaustPlenum.position.set(0, 0.2, -apronD / 2 + 0.22)
  group.add(exhaustPlenum)

  return {
    group,
    metadata: {
      archetype: 'canister_vls',
      // Physical canister length remains part of the launcher contract even
      // though the buried body is excluded from inspection-camera bounds.
      total_height_m: height + deckTopY,
      footprint_radius_m: Math.max(apronW, apronD) / 2,
      rocket_attachment_point: new THREE.Vector3(0, deckTopY - height + 0.1, 0),
      rocket_axis: new THREE.Vector3(0, 1, 0),
      // Canister VLS — rocket tail sits on the canister floor; the
      // body extends up through the open hatch lid. Mk 41 / Sylver
      // / Patriot pattern: rocket only emerges fully after launch.
      rocket_anchor: 'tail',
    },
  }
}

// ---------------------------------------------------------------------------
// 6. Silo — recessed cylinder + lid + apron (R-36 / Minuteman class).
// ---------------------------------------------------------------------------

function buildSilo(cfg: LauncherConfig): BuiltLauncher {
  const group = new THREE.Group()
  const pal = gantry()

  const depth = clamp(cfg.silo_depth_m, 5.0, 40.0, 25.0)
  const diameter = clamp(
    cfg.silo_inner_diameter_m ?? cfg.silo_diameter_m,
    1.0,
    6.0,
    3.5,
  )
  const apronR = clamp(cfg.apron_radius_m, 3.0, 15.0, 6.0)
  const boreR = diameter / 2

  // ────────── Recessed bore (open-top cylinder, dark interior) ──────────
  const bore = new THREE.Mesh(
    new THREE.CylinderGeometry(boreR, boreR, depth, CYL_SEG, 4, true),
    pal.dark,
  )
  bore.position.y = -depth / 2
  bore.name = 'silo:embedded-bore'
  bore.userData.cameraBoundsExclude = true
  // Keep the bore procedural until launcher GLB placement honors mountPoints.
  // `silo_bore_lining` declares base at local Y=-25 and tip at Y=0, but the
  // current async placer only sets the group origin to axialBase. In preview
  // this turns the silo into a horizontal pipe/dish composite after load.
  group.add(bore)

  // Reinforcement rings inside the bore (every 5 m).
  for (let dY = -depth + 2; dY < -1; dY += 5) {
    const ring = new THREE.Mesh(
      new THREE.TorusGeometry(boreR - 0.06, 0.05, 6, RING_SEG),
      pal.structure,
    )
    ring.position.y = dY
    ring.rotation.x = Math.PI / 2
    ring.userData.cameraBoundsExclude = true
    group.add(ring)
  }

  // ────────── Bore-rim collar (raised concrete coping) ──────────
  const collar = new THREE.Mesh(
    new THREE.CylinderGeometry(boreR + 0.20, boreR + 0.20, 0.20, CYL_SEG, 1, false),
    pal.structure,
  )
  collar.position.y = 0.10
  collar.name = 'silo:bore-collar'
  group.add(collar)
  // Inner cut-out (negative space achieved by stacking dark cylinder).
  const collarInner = new THREE.Mesh(
    new THREE.CylinderGeometry(boreR + 0.005, boreR + 0.005, 0.21, CYL_SEG),
    pal.dark,
  )
  collarInner.position.y = 0.10
  collarInner.name = 'silo:open-bore'
  group.add(collarInner)

  // ────────── Concrete apron (ring around the bore) ──────────
  const apron = new THREE.Mesh(
    new THREE.RingGeometry(boreR + 0.20, apronR, RING_SEG),
    pal.dark,
  )
  apron.rotation.x = -Math.PI / 2
  apron.name = 'silo:concrete-apron'
  apron.position.y = 0.05
  group.add(apron)

  // Hex bolts around the bore-rim collar (visual hint of the fastening flange).
  for (let i = 0; i < 16; i++) {
    const bolt = new THREE.Mesh(
      hexBolt(0.025, 0.018),
      pal.dark,
    )
    const a = (i / 16) * Math.PI * 2
    bolt.position.set(
      Math.cos(a) * (boreR + 0.14),
      0.211,
      Math.sin(a) * (boreR + 0.14),
    )
    group.add(bolt)
  }

  // ────────── Sliding blast-door panels (two halves slid sideways) ──────────
  for (const sign of [-1, 1]) {
    // Each half is offset sideways by ~70 % of the bore radius so the
    // bore reads as fully open.
    const door = new THREE.Mesh(
      beveledBox(diameter + 0.30, 0.40, diameter * 0.55, 0.01),
      pal.structure,
    )
    door.position.set(sign * (diameter * 0.85), 0.20, 0)
    door.name = `silo:blast-door:${sign}`
    group.add(door)
    // Door rails on the apron — thin raised tracks.
    const track = new THREE.Mesh(
      beveledBox(apronR * 1.6, 0.04, 0.10, 0.002),
      pal.dark,
    )
    track.position.set(0, 0.012, sign * (diameter * 0.55))
    track.name = `silo:door-rail:${sign}`
    group.add(track)
  }

  // ────────── Lighting towers (4 around the apron) ──────────
  for (let i = 0; i < 4; i++) {
    const a = (i / 4) * Math.PI * 2 + Math.PI / 4
    const px = Math.cos(a) * apronR * 0.85
    const pz = Math.sin(a) * apronR * 0.85
    // Tower mast.
    const mast = new THREE.Mesh(
      new THREE.CylinderGeometry(0.05, 0.06, 2.4, CYL_SEG_LOW),
      pal.structure,
    )
    mast.position.set(px, 1.20, pz)
    mast.name = `silo:light-mast:${i}`
    group.add(mast)
    // Tower base.
    const base = new THREE.Mesh(
      beveledBox(0.20, 0.10, 0.20, 0.005),
      pal.dark,
    )
    base.position.set(px, 0.05, pz)
    group.add(base)
    // Floodlight head (emissive amber).
    const flood = new THREE.Mesh(
      beveledBox(0.18, 0.10, 0.10, 0.004),
      pal.dark,
    )
    flood.position.set(px, 2.30, pz)
    flood.lookAt(0, 0.5, 0)
    group.add(flood)
    const lampLens = new THREE.Mesh(
      lensDisc(0.040),
      emissiveLens(0xffa726, 0.85),
    )
    lampLens.position.set(px, 2.30, pz)
    lampLens.lookAt(0, 0.5, 0)
    lampLens.translateZ(0.052)
    group.add(lampLens)
  }

  // ────────── Vent silos (2 small mushroom caps near the apron edge) ──────────
  for (const sign of [-1, 1]) {
    const ventStack = new THREE.Mesh(
      new THREE.CylinderGeometry(0.18, 0.18, 0.45, CYL_SEG_LOW),
      pal.dark,
    )
    ventStack.position.set(sign * apronR * 0.55, 0.225, -apronR * 0.50)
    ventStack.name = `silo:vent-stack:${sign}`
    group.add(ventStack)
    const ventCap = new THREE.Mesh(
      new THREE.CylinderGeometry(0.24, 0.24, 0.06, CYL_SEG_LOW),
      pal.structure,
    )
    ventCap.position.set(sign * apronR * 0.55, 0.48, -apronR * 0.50)
    group.add(ventCap)
  }

  return {
    group,
    metadata: {
      archetype: 'silo',
      total_height_m: 2.5,
      footprint_radius_m: apronR,
      rocket_attachment_point: new THREE.Vector3(0, -depth + 0.5, 0),
      rocket_axis: new THREE.Vector3(0, 1, 0),
      // Silo — rocket tail rests on the silo floor, body extends
      // upward inside the bore. R-36 / Minuteman pattern: rocket
      // typically fully recessed below the apron until ignition.
      rocket_anchor: 'tail',
    },
  }
}

// ---------------------------------------------------------------------------
// 7. TEL — Transporter-Erector-Launcher (Iskander 9P78-1 / SCUD / HIMARS).
// ---------------------------------------------------------------------------

function buildTel(cfg: LauncherConfig): BuiltLauncher {
  const group = new THREE.Group()
  group.name = 'tel-launcher'
  const pal = gantry()

  const truckLen = clamp(cfg.truck_length_m, 4.0, 12.0, 8.5)
  const truckW = clamp(cfg.truck_width_m, 1.5, 3.5, 2.5)
  const erectorLen = clamp(cfg.erector_length_m ?? cfg.rail_length_m, 0.1, 50.0, 7.0)
  const bore = clamp(cfg.bore_diameter_m, 0.05, 2.5, 0.92)
  const erection = (clamp(cfg.target_erection_angle_deg, 0, 90, 80) * Math.PI) / 180
  const wheelR = Math.max(0.36, truckW * 0.18)
  const wheelWidth = Math.max(0.20, truckW * 0.09)
  const chassisY = wheelR + 0.34
  const deckY = chassisY + 0.28
  const cabFrontZ = -truckLen / 2 + 0.08
  const cabLen = truckLen * 0.25
  const cabCenterZ = cabFrontZ + cabLen / 2

  // ────────── Ladder chassis: twin rails + crossmembers ──────────
  for (const sign of [-1, 1]) {
    const rail = new THREE.Mesh(
      beveledBox(0.18, 0.28, truckLen * 0.92, 0.018),
      pal.structure,
    )
    rail.name = `tel:chassis-rail:${sign < 0 ? 'left' : 'right'}`
    rail.position.set(sign * truckW * 0.28, chassisY, 0.05)
    group.add(rail)
  }
  for (let index = 0; index < 7; index++) {
    const z = -truckLen * 0.39 + index * (truckLen * 0.13)
    const member = new THREE.Mesh(
      beveledBox(truckW * 0.66, 0.16, 0.16, 0.012),
      pal.dark,
    )
    member.name = `tel:chassis-crossmember:${index}`
    member.position.set(0, chassisY, z)
    group.add(member)
  }
  const deck = new THREE.Mesh(
    beveledBox(truckW * 0.88, 0.16, truckLen * 0.68, 0.012),
    pal.structure,
  )
  deck.name = 'tel:equipment-deck'
  deck.position.set(0, deckY, truckLen * 0.11)
  group.add(deck)

  // ────────── Four driven axles, tires, rims, hubs and deterministic tread ──
  const axleZ = [-0.31, -0.08, 0.16, 0.37].map((ratio) => truckLen * ratio)
  for (const [axleIndex, z] of axleZ.entries()) {
    group.add(
      jointCollar(
        new THREE.Vector3(0, wheelR, z),
        new THREE.Vector3(1, 0, 0),
        0.075,
        truckW * 0.86,
        pal.dark,
        `tel:axle:${axleIndex}`,
      ),
    )
    for (const sign of [-1, 1]) {
      const side = sign < 0 ? 'left' : 'right'
      const wheelX = sign * (truckW / 2 + wheelWidth * 0.22)
      const tire = new THREE.Mesh(
        new THREE.CylinderGeometry(wheelR, wheelR, wheelWidth, CYL_SEG, 2),
        pal.dark,
      )
      tire.name = `tel:tire:${axleIndex}:${side}`
      tire.rotation.z = Math.PI / 2
      tire.position.set(wheelX, wheelR, z)
      tire.userData.contactY = 0
      group.add(tire)

      const rim = new THREE.Mesh(
        new THREE.CylinderGeometry(wheelR * 0.54, wheelR * 0.54, wheelWidth + 0.012, RING_SEG),
        pal.structure,
      )
      rim.name = `tel:rim:${axleIndex}:${side}`
      rim.rotation.z = Math.PI / 2
      rim.position.copy(tire.position)
      group.add(rim)
      const hub = new THREE.Mesh(
        new THREE.CylinderGeometry(wheelR * 0.19, wheelR * 0.19, wheelWidth + 0.025, CYL_SEG_LOW),
        pal.detail,
      )
      hub.name = `tel:hub:${axleIndex}:${side}`
      hub.rotation.z = Math.PI / 2
      hub.position.copy(tire.position)
      group.add(hub)

      for (let treadIndex = 0; treadIndex < 12; treadIndex++) {
        const angle = (treadIndex / 12) * Math.PI * 2
        const tread = new THREE.Mesh(
          beveledBox(wheelWidth + 0.025, 0.055, 0.13, 0.008),
          pal.dark,
        )
        tread.name = `tel:tread:${axleIndex}:${side}:${treadIndex}`
        tread.position.set(
          wheelX,
          wheelR + Math.cos(angle) * (wheelR + 0.018),
          z + Math.sin(angle) * (wheelR + 0.018),
        )
        tread.rotation.x = angle
        group.add(tread)
      }

      const spring = new THREE.Mesh(
        beveledBox(0.10, 0.07, wheelR * 1.45, 0.008),
        pal.dark,
      )
      spring.name = `tel:leaf-spring:${axleIndex}:${side}`
      spring.position.set(sign * truckW * 0.34, wheelR + 0.39, z)
      group.add(spring)
    }
  }

  // ────────── Armoured cab with framed glazing and service details ─────────
  const cabLower = new THREE.Mesh(
    beveledBox(truckW * 0.91, 0.84, cabLen, 0.035),
    pal.structure,
  )
  cabLower.name = 'tel:cab-lower'
  cabLower.position.set(0, deckY + 0.42, cabCenterZ)
  group.add(cabLower)
  const cabUpper = new THREE.Mesh(
    beveledBox(truckW * 0.82, 0.64, cabLen * 0.72, 0.035),
    pal.structure,
  )
  cabUpper.name = 'tel:cab-upper'
  cabUpper.position.set(0, deckY + 1.05, cabCenterZ + cabLen * 0.06)
  cabUpper.rotation.x = -0.055
  group.add(cabUpper)

  for (const sign of [-1, 1]) {
    const windshield = new THREE.Mesh(
      beveledBox(truckW * 0.34, 0.42, 0.035, 0.006),
      darkGlass(),
    )
    windshield.name = `tel:windshield:${sign < 0 ? 'left' : 'right'}`
    windshield.position.set(
      sign * truckW * 0.205,
      deckY + 1.10,
      cabFrontZ - 0.018,
    )
    windshield.rotation.x = -0.15
    group.add(windshield)

    const door = new THREE.Mesh(
      beveledBox(0.028, 0.78, cabLen * 0.54, 0.004),
      pal.structure,
    )
    door.name = `tel:cab-door:${sign < 0 ? 'left' : 'right'}`
    door.position.set(
      sign * truckW * 0.457,
      deckY + 0.65,
      cabCenterZ + cabLen * 0.08,
    )
    group.add(door)
    const sideWindow = new THREE.Mesh(
      beveledBox(0.032, 0.31, cabLen * 0.40, 0.004),
      darkGlass(),
    )
    sideWindow.name = `tel:side-window:${sign < 0 ? 'left' : 'right'}`
    sideWindow.position.set(
      sign * truckW * 0.465,
      deckY + 1.06,
      cabCenterZ + cabLen * 0.06,
    )
    group.add(sideWindow)

    const mirrorRoot = new THREE.Vector3(
      sign * truckW * 0.45,
      deckY + 1.18,
      cabFrontZ + 0.22,
    )
    const mirrorEnd = mirrorRoot.clone().add(new THREE.Vector3(sign * 0.24, 0.04, -0.03))
    group.add(
      strutBetween(
        mirrorRoot,
        mirrorEnd,
        0.018,
        pal.dark,
        `tel:mirror-arm:${sign < 0 ? 'left' : 'right'}`,
      ),
    )
    const mirror = new THREE.Mesh(
      beveledBox(0.045, 0.19, 0.12, 0.01),
      pal.dark,
    )
    mirror.name = `tel:mirror:${sign < 0 ? 'left' : 'right'}`
    mirror.position.copy(mirrorEnd).add(new THREE.Vector3(sign * 0.02, 0, 0))
    group.add(mirror)
  }

  const grille = new THREE.Mesh(
    beveledBox(truckW * 0.52, 0.34, 0.045, 0.008),
    pal.dark,
  )
  grille.name = 'tel:front-grille'
  grille.position.set(0, deckY + 0.43, cabFrontZ - 0.055)
  group.add(grille)
  for (const sign of [-1, 1]) {
    const headlight = new THREE.Mesh(lensDisc(0.105), emissiveLens(0xfff3cf, 0.48))
    headlight.name = `tel:headlight:${sign < 0 ? 'left' : 'right'}`
    headlight.position.set(sign * truckW * 0.34, deckY + 0.44, cabFrontZ - 0.082)
    headlight.rotation.x = Math.PI / 2
    group.add(headlight)
  }
  const bumper = new THREE.Mesh(
    beveledBox(truckW * 0.96, 0.16, 0.18, 0.012),
    pal.dark,
  )
  bumper.name = 'tel:front-bumper'
  bumper.position.set(0, deckY + 0.13, cabFrontZ - 0.08)
  group.add(bumper)

  // Deck toolboxes and exhaust are supported by the deck, not floating.
  for (const sign of [-1, 1]) {
    for (const [index, z] of [0.03, 0.22].entries()) {
      const toolBox = new THREE.Mesh(
        beveledBox(0.34, 0.42, truckLen * 0.15, 0.015),
        pal.dark,
      )
      toolBox.name = `tel:toolbox:${sign < 0 ? 'left' : 'right'}:${index}`
      toolBox.position.set(sign * truckW * 0.36, deckY + 0.28, truckLen * z)
      group.add(toolBox)
    }
  }
  const exhaustRoot = new THREE.Vector3(-truckW * 0.36, deckY + 0.16, -truckLen * 0.19)
  const exhaustTop = exhaustRoot.clone().add(new THREE.Vector3(0, 1.05, 0))
  group.add(strutBetween(exhaustRoot, exhaustTop, 0.052, pal.dark, 'tel:exhaust-stack'))
  const exhaustCap = new THREE.Mesh(
    new THREE.CylinderGeometry(0.065, 0.052, 0.08, CYL_SEG_LOW),
    pal.detail,
  )
  exhaustCap.name = 'tel:exhaust-cap'
  exhaustCap.position.copy(exhaustTop).add(new THREE.Vector3(0, 0.04, 0))
  group.add(exhaustCap)

  // ────────── Four exact-endpoint deployed outriggers + ground pads ────────
  const outriggerPadH = 0.08
  const outriggerFixtures = [
    { id: 'front-left', sign: -1, z: -truckLen * 0.20 },
    { id: 'front-right', sign: 1, z: -truckLen * 0.20 },
    { id: 'rear-left', sign: -1, z: truckLen * 0.33 },
    { id: 'rear-right', sign: 1, z: truckLen * 0.33 },
  ] as const
  for (const fixture of outriggerFixtures) {
    const root = new THREE.Vector3(
      fixture.sign * truckW * 0.38,
      chassisY + 0.04,
      fixture.z,
    )
    const knee = new THREE.Vector3(
      fixture.sign * (truckW / 2 + 0.58),
      chassisY - 0.03,
      fixture.z,
    )
    const padCenter = new THREE.Vector3(knee.x, outriggerPadH / 2, fixture.z)
    const padTop = padCenter.clone().add(new THREE.Vector3(0, outriggerPadH / 2, 0))
    group.add(
      strutBetween(root, knee, 0.075, pal.structure, `tel:outrigger-beam:${fixture.id}`),
    )
    group.add(
      strutBetween(knee, padTop, 0.058, pal.detail, `tel:outrigger-jack:${fixture.id}`),
    )
    const pad = new THREE.Mesh(
      new THREE.CylinderGeometry(0.24, 0.28, outriggerPadH, CYL_SEG_LOW),
      pal.dark,
    )
    pad.name = `tel:outrigger-pad:${fixture.id}`
    pad.position.copy(padCenter)
    pad.userData.contactY = 0
    group.add(pad)
  }

  // ────────── Rear hinge, twin cradle rails and substantial launch tube ────
  const pivot = new THREE.Vector3(0, deckY + 0.36, truckLen * 0.37)
  const axis = new THREE.Vector3(0, Math.sin(erection), -Math.cos(erection))
  const tip = pivot.clone().addScaledVector(axis, erectorLen)
  group.add(
    jointCollar(
      pivot,
      new THREE.Vector3(1, 0, 0),
      0.19,
      truckW * 0.78,
      pal.dark,
      'tel:erector-hinge',
    ),
  )
  const cradleOffsetX = Math.max(0.34, bore * 0.42)
  for (const sign of [-1, 1]) {
    const cradleStart = pivot.clone().add(new THREE.Vector3(sign * cradleOffsetX, 0, 0))
    const cradleEnd = tip.clone().add(new THREE.Vector3(sign * cradleOffsetX, 0, 0))
    group.add(
      strutBetween(
        cradleStart,
        cradleEnd,
        Math.max(0.07, bore * 0.085),
        pal.structure,
        `tel:erector-cradle:${sign < 0 ? 'left' : 'right'}`,
        RING_SEG,
      ),
    )
  }

  const canisterR = Math.max(0.28, bore * 0.60)
  const canister = new THREE.Mesh(
    new THREE.CylinderGeometry(canisterR, canisterR, erectorLen * 0.94, CYL_SEG, 4),
    pal.structure,
  )
  canister.name = 'tel:launch-canister'
  canister.position.copy(pivot).addScaledVector(axis, erectorLen * 0.50)
  canister.quaternion.setFromUnitVectors(new THREE.Vector3(0, 1, 0), axis)
  group.add(canister)
  for (const [index, tNorm] of [0.08, 0.28, 0.52, 0.76, 0.93].entries()) {
    const band = new THREE.Mesh(
      new THREE.CylinderGeometry(canisterR + 0.035, canisterR + 0.035, 0.11, RING_SEG),
      pal.dark,
    )
    band.name = `tel:canister-band:${index}`
    band.position.copy(pivot).addScaledVector(axis, erectorLen * tNorm)
    band.quaternion.copy(canister.quaternion)
    group.add(band)
  }
  for (const [id, tNorm] of [['base', 0.03], ['nose', 0.97]] as const) {
    const cap = new THREE.Mesh(
      new THREE.CylinderGeometry(canisterR + 0.02, canisterR + 0.02, 0.16, RING_SEG),
      pal.dark,
    )
    cap.name = `tel:canister-end-cap:${id}`
    cap.position.copy(pivot).addScaledVector(axis, erectorLen * tNorm)
    cap.quaternion.copy(canister.quaternion)
    group.add(cap)
  }

  // Paired hydraulic cylinders share exact chassis and cradle endpoints.
  for (const sign of [-1, 1]) {
    const side = sign < 0 ? 'left' : 'right'
    const ramBase = new THREE.Vector3(
      sign * truckW * 0.25,
      deckY + 0.12,
      truckLen * 0.10,
    )
    const ramTarget = pivot
      .clone()
      .addScaledVector(axis, erectorLen * 0.34)
      .add(new THREE.Vector3(sign * cradleOffsetX, 0, 0))
    const ramSplit = ramBase.clone().lerp(ramTarget, 0.62)
    group.add(
      strutBetween(
        ramBase,
        ramSplit,
        0.105,
        pal.dark,
        `tel:hydraulic-cylinder:${side}`,
      ),
    )
    group.add(
      strutBetween(
        ramSplit,
        ramTarget,
        0.052,
        pal.detail,
        `tel:hydraulic-rod:${side}`,
      ),
    )
    group.add(
      jointCollar(
        ramTarget,
        new THREE.Vector3(1, 0, 0),
        0.085,
        0.18,
        pal.dark,
        `tel:hydraulic-top-joint:${side}`,
      ),
    )
  }

  const tipY = tip.y
  return {
    group,
    metadata: {
      archetype: 'tel',
      total_height_m: tipY,
      footprint_radius_m: truckLen / 2 + 0.5,
      rocket_attachment_point: tip.clone(),
      // Match the arm's pivot→tip direction `(0, sin e, -cos e)` (up and
      // forward over the bed). The previous `+(π/2 - e)` produced
      // `(0, sin e, +cos e)` — leaning toward the rear, opposite the arm
      // and the tip Z (which use `-cos e`), so a mounted rocket splayed
      // away from the erector. (J-LAUNCH-TEL-ERECTOR-FIX 2026-06-22)
      rocket_axis: axis.clone(),
      // TEL — rocket tail sits at the erector-arm tip (the pivot
      // end is at the truck bed; the tip swings up to vertical
      // during erection). Iskander / SCUD / HIMARS pattern.
      rocket_anchor: 'tail',
    },
  }
}

// ---------------------------------------------------------------------------
// 8. Tower — Falcon 9 / Saturn V / Atlas V class lattice + swing arms.
// ---------------------------------------------------------------------------

function buildTower(cfg: LauncherConfig): BuiltLauncher {
  const group = new THREE.Group()
  group.name = 'tower-launcher'
  const pal = gantry()

  const height = clamp(cfg.tower_height_m, 10.0, 200.0, 70.0)
  const width = clamp(cfg.tower_width_m, 5.0, 25.0, 12.0)
  const numEngines = clamp(cfg.num_engines, 1, 33, 9)
  const nozzleD = clamp(cfg.bore_diameter_m, 0.1, 3.0, 0.335)
  const nozzleExitR = nozzleD * 1.64
  const colSize = 0.55

  // ────────── Four corner columns (chamfered I-beams) ──────────
  for (const sx of [-1, 1]) {
    for (const sz of [-1, 1]) {
      const col = new THREE.Mesh(
        beveledBox(colSize, height, colSize, 0.012),
        pal.structure,
      )
      col.name = `tower:leg:${sx < 0 ? 'west' : 'east'}:${sz < 0 ? 'south' : 'north'}`
      col.userData.cameraBoundsExclude = true
      col.position.set(sx * width / 2, height / 2, sz * width / 2)
      group.add(col)
    }
  }

  // ────────── Horizontal cross-bracing (5 levels for taller towers) ──────────
  const numLevels = 5
  for (let lvl = 1; lvl <= numLevels; lvl++) {
    const t = lvl / (numLevels + 1)
    for (const axis of ['X', 'Z'] as const) {
      for (const sign of [-1, 1]) {
        const brace = new THREE.Mesh(
          beveledBox(
            axis === 'X' ? width : 0.32,
            0.32,
            axis === 'Z' ? width : 0.32,
            0.005,
          ),
          pal.structure,
        )
        if (axis === 'X') {
          brace.position.set(0, height * t, sign * width / 2)
        } else {
          brace.position.set(sign * width / 2, height * t, 0)
        }
        if (lvl >= 4) brace.userData.cameraBoundsExclude = true
        group.add(brace)
      }
    }
  }

  // Exact-node X bracing: every diagonal terminates on a tower leg at
  // consecutive level nodes, so the lattice remains coherent from ground to top.
  const bayHeight = height / (numLevels + 1)
  for (let bay = 0; bay <= numLevels; bay++) {
    const y0 = bay * bayHeight
    const y1 = (bay + 1) * bayHeight
    for (const faceZ of [-1, 1]) {
      const zRise = strutBetween(
          new THREE.Vector3(-width / 2, y0, faceZ * width / 2),
          new THREE.Vector3(width / 2, y1, faceZ * width / 2),
          0.13,
          pal.dark,
          `tower:x-brace:z${faceZ}:bay${bay}:rise`,
      )
      const zFall = strutBetween(
          new THREE.Vector3(width / 2, y0, faceZ * width / 2),
          new THREE.Vector3(-width / 2, y1, faceZ * width / 2),
          0.13,
          pal.dark,
          `tower:x-brace:z${faceZ}:bay${bay}:fall`,
      )
      if (bay >= 4) {
        zRise.userData.cameraBoundsExclude = true
        zFall.userData.cameraBoundsExclude = true
      }
      group.add(zRise, zFall)
    }
    for (const faceX of [-1, 1]) {
      const xRise = strutBetween(
          new THREE.Vector3(faceX * width / 2, y0, -width / 2),
          new THREE.Vector3(faceX * width / 2, y1, width / 2),
          0.13,
          pal.dark,
          `tower:x-brace:x${faceX}:bay${bay}:rise`,
      )
      const xFall = strutBetween(
          new THREE.Vector3(faceX * width / 2, y0, width / 2),
          new THREE.Vector3(faceX * width / 2, y1, -width / 2),
          0.13,
          pal.dark,
          `tower:x-brace:x${faceX}:bay${bay}:fall`,
      )
      if (bay >= 4) {
        xRise.userData.cameraBoundsExclude = true
        xFall.userData.cameraBoundsExclude = true
      }
      group.add(xRise, xFall)
    }
  }

  // ────────── Catwalks at each cross-brace level (open grating walkways) ──────────
  for (let lvl = 1; lvl <= numLevels; lvl++) {
    const t = lvl / (numLevels + 1)
    const platformY = height * t + 0.15
    const walkwayDepth = Math.max(0.8, width * 0.12)
    for (const sign of [-1, 1]) {
      const xWalk = new THREE.Mesh(
        beveledBox(width + 0.3, 0.08, walkwayDepth, 0.004),
        pal.dark,
      )
      xWalk.name = `tower:catwalk:${lvl}:z${sign}`
      if (lvl >= 4) xWalk.userData.cameraBoundsExclude = true
      xWalk.position.set(0, platformY, sign * (width / 2 - walkwayDepth / 2))
      group.add(xWalk)
      const zWalk = new THREE.Mesh(
        beveledBox(walkwayDepth, 0.08, width - walkwayDepth * 2, 0.004),
        pal.dark,
      )
      zWalk.name = `tower:catwalk:${lvl}:x${sign}`
      if (lvl >= 4) zWalk.userData.cameraBoundsExclude = true
      zWalk.position.set(sign * (width / 2 - walkwayDepth / 2), platformY, 0)
      group.add(zWalk)
    }
    // Hand rail (thin rim around the outer edge).
    for (const sign of [-1, 1]) {
      for (const axis of ['X', 'Z'] as const) {
        const rail = new THREE.Mesh(
          beveledBox(
            axis === 'X' ? width + 0.2 : 0.04,
            0.08,
            axis === 'Z' ? width + 0.2 : 0.04,
            0.002,
          ),
          pal.detail,
        )
        if (axis === 'X') {
          rail.position.set(0, platformY + 0.55, sign * (width / 2 + 0.10))
        } else {
          rail.position.set(sign * (width / 2 + 0.10), platformY + 0.55, 0)
        }
        rail.name = `tower:catwalk-rail:${lvl}:${axis}:${sign}`
        if (lvl >= 4) rail.userData.cameraBoundsExclude = true
        group.add(rail)
      }
    }
  }

  // ────────── Service arms (3 swing arms with quick-disconnects) ──────────
  const armReachX = width * 0.4
  const rocketCenterX = width / 2 + 4
  for (const [index, tNorm] of [0.40, 0.62, 0.84].entries()) {
    const armRoot = new THREE.Vector3(width / 2, height * tNorm, 0)
    const armEnd = new THREE.Vector3(rocketCenterX - 0.45, height * tNorm, 0)
    const serviceArm = strutBetween(
        armRoot,
        armEnd,
        0.22,
        pal.detail,
        `tower:service-arm:${index}`,
    )
    const serviceArmBrace = strutBetween(
        new THREE.Vector3(width / 2, height * tNorm - 1.2, 0),
        armEnd,
        0.12,
        pal.dark,
        `tower:service-arm-brace:${index}`,
    )
    if (index >= 2) {
      serviceArm.userData.cameraBoundsExclude = true
      serviceArmBrace.userData.cameraBoundsExclude = true
    }
    group.add(serviceArm, serviceArmBrace)
    const qd = new THREE.Mesh(
      new THREE.CylinderGeometry(0.18, 0.18, 0.45, CYL_SEG_LOW),
      pal.dark,
    )
    qd.name = `tower:quick-disconnect:${index}`
    if (index >= 2) qd.userData.cameraBoundsExclude = true
    qd.position.copy(armEnd)
    qd.rotation.z = Math.PI / 2
    group.add(qd)
    const serviceHose = cableBetween(
        [
          armRoot.clone().add(new THREE.Vector3(0, -0.35, 0.16)),
          armRoot.clone().lerp(armEnd, 0.55).add(new THREE.Vector3(0, -0.65, 0.20)),
          armEnd.clone().add(new THREE.Vector3(0, -0.12, 0.12)),
        ],
        0.045,
        pal.dark,
        `tower:service-hose:${index}`,
    )
    if (index >= 2) serviceHose.userData.cameraBoundsExclude = true
    group.add(serviceHose)
  }

  // ────────── Crew access bridge (lower, thicker, with railing) ──────────
  const bridge = new THREE.Mesh(
    beveledBox(armReachX * 1.5, 0.6, 0.7, 0.008),
    pal.accent,
  )
  bridge.position.set(width * 0.40, height * 0.30, 0)
  group.add(bridge)
  // Bridge handrails.
  for (const sign of [-1, 1]) {
    const rail = new THREE.Mesh(
      beveledBox(armReachX * 1.5, 0.06, 0.05, 0.002),
      pal.detail,
    )
    rail.position.set(width * 0.40, height * 0.30 + 0.40, sign * 0.36)
    group.add(rail)
  }

  // Attached service/elevator shaft and alternating stair flights give the
  // tower a credible personnel path instead of decorative floating ladders.
  const serviceShaft = new THREE.Mesh(
    beveledBox(1.25, height * 0.94, 1.45, 0.025),
    pal.structure,
  )
  serviceShaft.name = 'tower:service-shaft'
  serviceShaft.userData.cameraBoundsExclude = true
  serviceShaft.position.set(-width / 2 - 0.58, height * 0.47, 0)
  group.add(serviceShaft)
  for (let level = 1; level <= numLevels; level++) {
    const landingY = (level / (numLevels + 1)) * height
    const landing = new THREE.Mesh(
      beveledBox(1.55, 0.12, 1.85, 0.008),
      pal.dark,
    )
    landing.name = `tower:service-landing:${level}`
    if (level >= 4) landing.userData.cameraBoundsExclude = true
    landing.position.set(-width / 2 - 0.18, landingY, 0)
    group.add(landing)
  }
  for (let bay = 0; bay < numLevels; bay++) {
    const y0 = bay * bayHeight + 0.6
    const y1 = (bay + 1) * bayHeight - 0.6
    const z0 = bay % 2 === 0 ? -width / 2 - 0.38 : width / 2 + 0.38
    const z1 = -z0
    const stairStringer = strutBetween(
        new THREE.Vector3(-width / 2 - 0.74, y0, z0),
        new THREE.Vector3(-width / 2 - 0.74, y1, z1),
        0.09,
        pal.detail,
        `tower:stair-stringer:${bay}`,
    )
    if (bay >= 3) stairStringer.userData.cameraBoundsExclude = true
    group.add(stairStringer)
  }

  // ────────── Lightning rod at the very top ──────────
  const rod = new THREE.Mesh(
    new THREE.CylinderGeometry(0.04, 0.06, 4.0, CYL_SEG_LOW),
    pal.detail,
  )
  rod.position.set(0, height + 2.0, 0)
  rod.userData.cameraBoundsExclude = true
  group.add(rod)
  // Tip beacon (emissive red).
  const beacon = new THREE.Mesh(
    new THREE.SphereGeometry(0.10, 16, 12),
    emissiveLens(0xff4757, 0.95),
  )
  beacon.position.set(0, height + 4.10, 0)
  beacon.userData.cameraBoundsExclude = true
  group.add(beacon)

  // ────────── FAA corner-marker red beacons (4 per level on tall towers) ──────────
  for (const tNorm of [0.50, 1.00]) {
    for (const sx of [-1, 1]) {
      for (const sz of [-1, 1]) {
        const corner = new THREE.Mesh(
          new THREE.SphereGeometry(0.06, 12, 8),
          emissiveLens(0xff4757, 0.85),
        )
        corner.position.set(
          sx * (width / 2 + 0.10),
          height * tNorm,
          sz * (width / 2 + 0.10),
        )
        corner.userData.cameraBoundsExclude = true
        group.add(corner)
      }
    }
  }

  // ────────── Concrete pad with hold-down anchors ──────────
  const pad = new THREE.Mesh(
    beveledBox(width + 10, 0.34, width + 10, 0.02),
    pal.dark,
  )
  pad.name = 'tower:foundation'
  pad.position.set(width * 0.2, 0.17, 0)
  group.add(pad)

  // The launcher owns a connected mount ring and hold-downs, not a fake
  // detached rocket engine cluster. Engine count influences anchor density.
  const mountRadius = Math.max(1.25, nozzleExitR * 2.4)
  const mountRing = new THREE.Mesh(
    new THREE.CylinderGeometry(mountRadius, mountRadius, 0.28, CYL_SEG),
    pal.structure,
  )
  mountRing.name = 'tower:launch-mount-ring'
  mountRing.position.set(rocketCenterX, 0.48, 0)
  group.add(mountRing)
  const anchorCount = Math.max(4, Math.min(12, Math.round(numEngines)))
  for (let i = 0; i < anchorCount; i++) {
    const a = (i / anchorCount) * Math.PI * 2
    const clamp_ = new THREE.Mesh(
      beveledBox(0.34, 0.56, 0.34, 0.005),
      pal.structure,
    )
    clamp_.name = `tower:hold-down:${i}`
    clamp_.position.set(
      rocketCenterX + Math.cos(a) * (mountRadius + 0.08),
      0.48,
      Math.sin(a) * (mountRadius + 0.08),
    )
    group.add(clamp_)
  }

  return {
    group,
    metadata: {
      archetype: 'tower',
      // The lightning rod adds ~4.5 m above this in world-space, but
      // we expose the configured `tower_height_m` here so callers
      // (build_launcher.spec, hotspot positions) can predict the value.
      // `Box3.setFromObject` in `LauncherComposer.autoFitCamera` still
      // picks up the rod for proper framing.
      total_height_m: height,
      footprint_radius_m: (width + 10) / 2,
      rocket_attachment_point: new THREE.Vector3(rocketCenterX, 0.62, 0),
      rocket_axis: new THREE.Vector3(0, 1, 0),
      // Tower — rocket tail sits on the hold-down clamps at the pad
      // (`y=0`); body extends up beside the lattice with the swing
      // arms attaching mid-body. Falcon 9 / Saturn V pattern.
      rocket_anchor: 'tail',
    },
  }
}

// ---------------------------------------------------------------------------
// 9. Aircraft pylon — fighter / bomber pylon-drop (AIM-120 / AGM-86).
// ---------------------------------------------------------------------------

interface AircraftWingSection {
  undersideY: number
  span: number
  chord: number
  length: number
  stationX: number
}

function horizontalPlanform(
  points: readonly THREE.Vector2[],
  thickness: number,
): THREE.BufferGeometry {
  const shape = new THREE.Shape()
  points.forEach((point, index) => {
    if (index === 0) shape.moveTo(point.x, -point.y)
    else shape.lineTo(point.x, -point.y)
  })
  shape.closePath()
  const geometry = new THREE.ExtrudeGeometry(shape, {
    depth: thickness,
    bevelEnabled: false,
  })
  geometry.translate(0, 0, -thickness / 2)
  geometry.rotateX(-Math.PI / 2)
  return geometry
}

function verticalProfile(
  points: readonly THREE.Vector2[],
  thickness: number,
): THREE.BufferGeometry {
  const shape = new THREE.Shape()
  points.forEach((point, index) => {
    if (index === 0) shape.moveTo(-point.x, point.y)
    else shape.lineTo(-point.x, point.y)
  })
  shape.closePath()
  const geometry = new THREE.ExtrudeGeometry(shape, {
    depth: thickness,
    bevelEnabled: false,
  })
  geometry.translate(0, 0, -thickness / 2)
  geometry.rotateY(Math.PI / 2)
  return geometry
}

/**
 * Complete, representative airborne carrier shared by pylon and rail.
 * It deliberately claims no exact airframe identity, but preserves the
 * perceptual aircraft contract: fuselage, swept wing, stabilisers, vertical
 * tail, canopy, nose, intakes, exhaust and navigation lights.
 */
function buildRepresentativeCarrierAircraft(
  group: THREE.Group,
  pal: LauncherAircraftPalette,
  requestedStationX: number | undefined,
  carrierWingspanM: number | undefined,
  carrierLengthM: number | undefined,
  prefix: string,
): AircraftWingSection {
  const carrier = new THREE.Group()
  carrier.name = `${prefix}:representative-carrier-aircraft`
  carrier.userData.representation = 'representative-carrier-aircraft'
  group.add(carrier)

  const span = clamp(carrierWingspanM, 6, 22, 11)
  const length = clamp(carrierLengthM, 8, 26, 16)
  const chord = length * 0.28
  const undersideY = 1.42
  const centerlineY = undersideY + 0.56
  const stationX = clamp(
    requestedStationX,
    1,
    Math.max(1.05, span * 0.42),
    Math.min(2.7, span * 0.32),
  )
  const centerBodyLength = length * 0.58

  const fuselage = new THREE.Mesh(
    new THREE.CylinderGeometry(
      length * 0.034,
      length * 0.058,
      centerBodyLength,
      12,
    ),
    pal.fuselage,
  )
  fuselage.name = `${prefix}:fuselage`
  fuselage.rotation.x = Math.PI / 2
  // Cylinder axis local-Y becomes world-Z after rotation. Flatten the
  // cross-section in world-Y via local-Z; scaling local-Y shortens the body
  // and opens visible gaps to the nose and tail.
  fuselage.scale.z = 0.72
  fuselage.position.set(0, centerlineY, 0)
  carrier.add(fuselage)

  const noseLength = length * 0.25
  const nose = new THREE.Mesh(
    new THREE.ConeGeometry(length * 0.035, noseLength, 12),
    pal.fuselage,
  )
  nose.name = `${prefix}:nose`
  nose.rotation.x = Math.PI / 2
  nose.scale.z = 0.72
  nose.position.set(0, centerlineY, centerBodyLength / 2 + noseLength / 2)
  carrier.add(nose)

  const tailLength = length * 0.17
  const tailBody = new THREE.Mesh(
    new THREE.CylinderGeometry(
      length * 0.058,
      length * 0.028,
      tailLength,
      12,
    ),
    pal.fuselage,
  )
  tailBody.name = `${prefix}:tail-body`
  tailBody.rotation.x = Math.PI / 2
  tailBody.scale.z = 0.72
  tailBody.position.set(0, centerlineY, -centerBodyLength / 2 - tailLength / 2)
  carrier.add(tailBody)

  const wingSkin = new THREE.Mesh(
    horizontalPlanform(
      [
        new THREE.Vector2(-length * 0.04, length * 0.16),
        new THREE.Vector2(-span / 2, length * 0.025),
        new THREE.Vector2(-span * 0.47, -length * 0.055),
        new THREE.Vector2(-length * 0.075, -length * 0.14),
        new THREE.Vector2(length * 0.075, -length * 0.14),
        new THREE.Vector2(span * 0.47, -length * 0.055),
        new THREE.Vector2(span / 2, length * 0.025),
        new THREE.Vector2(length * 0.04, length * 0.16),
      ],
      0.12,
    ),
    pal.fuselage,
  )
  wingSkin.name = `${prefix}:wing-skin`
  wingSkin.position.y = undersideY + 0.22
  carrier.add(wingSkin)

  // Overlapping centre-section fairing keeps the fuselage + swept wing root
  // reading as one load-bearing airframe mass at compact preview scale. It is
  // generic flight-line geometry, not a claim about a named aircraft type.
  const wingRootFairing = new THREE.Mesh(
    new THREE.SphereGeometry(1, 16, 8),
    pal.fuselage,
  )
  wingRootFairing.name = `${prefix}:wing-root-fairing`
  wingRootFairing.scale.set(length * 0.105, length * 0.035, length * 0.17)
  wingRootFairing.position.set(0, undersideY + 0.31, -length * 0.015)
  carrier.add(wingRootFairing)

  const stabilizer = new THREE.Mesh(
    horizontalPlanform(
      [
        new THREE.Vector2(-length * 0.035, length * 0.045),
        new THREE.Vector2(-span * 0.21, -length * 0.015),
        new THREE.Vector2(-span * 0.19, -length * 0.07),
        new THREE.Vector2(length * 0.035, -length * 0.055),
        new THREE.Vector2(span * 0.19, -length * 0.07),
        new THREE.Vector2(span * 0.21, -length * 0.015),
      ],
      0.09,
    ),
    pal.fuselage,
  )
  stabilizer.name = `${prefix}:horizontal-stabilizer`
  stabilizer.position.set(0, centerlineY + 0.02, -length * 0.37)
  carrier.add(stabilizer)

  const verticalTail = new THREE.Mesh(
    verticalProfile(
      [
        new THREE.Vector2(-length * 0.43, centerlineY + 0.22),
        new THREE.Vector2(-length * 0.34, centerlineY + length * 0.12),
        new THREE.Vector2(-length * 0.22, centerlineY + 0.2),
      ],
      0.12,
    ),
    pal.fuselage,
  )
  verticalTail.name = `${prefix}:vertical-tail`
  carrier.add(verticalTail)

  const canopy = new THREE.Mesh(new THREE.SphereGeometry(1, 16, 8), pal.glass)
  canopy.name = `${prefix}:canopy`
  canopy.scale.set(length * 0.045, length * 0.031, length * 0.11)
  canopy.position.set(0, centerlineY + length * 0.052, length * 0.17)
  carrier.add(canopy)

  for (const sign of [-1, 1]) {
    const intake = new THREE.Mesh(
      beveledBox(length * 0.045, length * 0.035, length * 0.14, 0.03),
      pal.dark,
    )
    intake.name = `${prefix}:intake:${sign}`
    intake.position.set(
      sign * length * 0.055,
      undersideY + length * 0.015,
      length * 0.055,
    )
    carrier.add(intake)
  }

  const exhaust = new THREE.Mesh(
    new THREE.CylinderGeometry(
      length * 0.026,
      length * 0.032,
      length * 0.09,
      16,
      1,
      true,
    ),
    pal.dark,
  )
  exhaust.name = `${prefix}:exhaust`
  exhaust.rotation.x = Math.PI / 2
  exhaust.position.set(0, centerlineY, -length * 0.505)
  carrier.add(exhaust)

  const frontSpar = new THREE.Mesh(
    beveledBox(span * 0.92, 0.11, 0.13, 0.018),
    pal.fuselage,
  )
  frontSpar.name = `${prefix}:front-spar`
  frontSpar.position.set(0, undersideY + 0.13, length * 0.035)
  carrier.add(frontSpar)

  const rearSpar = frontSpar.clone()
  rearSpar.name = `${prefix}:rear-spar`
  rearSpar.position.z = -length * 0.075
  carrier.add(rearSpar)

  for (const [index, sign] of [-1, 1].entries()) {
    const light = new THREE.Mesh(
      new THREE.SphereGeometry(0.07, 10, 6),
      emissiveLens(sign < 0 ? 0xe85c4a : 0x63d98b, 0.65),
    )
    light.name = `${prefix}:navigation-light:${index}`
    light.position.set(
      sign * span * 0.48,
      undersideY + 0.24,
      -length * 0.045,
    )
    carrier.add(light)
  }

  return { undersideY, span, chord, length, stationX }
}

function buildAircraftPylon(cfg: LauncherConfig): BuiltLauncher {
  const group = new THREE.Group()
  group.name = 'aircraft-pylon-launcher'
  const pal = aircraft()
  const pylonDrop = clamp(cfg.pylon_drop_m, 0.1, 1.5, 0.4)
  const wing = buildRepresentativeCarrierAircraft(
    group,
    pal,
    cfg.rail_offset_m,
    cfg.carrier_wingspan_m,
    cfg.carrier_length_m,
    'aircraft-pylon',
  )
  const stationX = wing.stationX
  const pylonBottomY = wing.undersideY - pylonDrop

  const adapter = new THREE.Mesh(
    beveledBox(0.74, 0.16, 1.12, 0.03),
    pal.dark,
  )
  adapter.name = 'aircraft-pylon:adapter-plate'
  adapter.position.set(stationX, wing.undersideY - 0.07, 0)
  group.add(adapter)

  const keel = new THREE.Mesh(
    beveledBox(0.34, pylonDrop, 1.08, 0.05),
    pal.dark,
  )
  keel.name = 'aircraft-pylon:keel'
  keel.position.set(stationX, wing.undersideY - pylonDrop / 2, 0)
  group.add(keel)

  for (const [index, z] of [-0.31, 0.31].entries()) {
    group.add(
      jointCollar(
        new THREE.Vector3(stationX, wing.undersideY - 0.16, z),
        new THREE.Vector3(1, 0, 0),
        0.09,
        0.52,
        pal.fuselage,
        `aircraft-pylon:mount-lug:${index}`,
      ),
    )
  }

  for (const sign of [-1, 1]) {
    const upper = new THREE.Vector3(
      stationX + sign * 0.27,
      wing.undersideY - 0.13,
      0,
    )
    const lower = new THREE.Vector3(
      stationX + sign * 0.13,
      pylonBottomY + 0.12,
      0,
    )
    group.add(
      strutBetween(
        upper,
        lower,
        0.045,
        pal.fuselage,
        `aircraft-pylon:sway-brace:${sign}`,
      ),
    )
    const shoe = new THREE.Mesh(
      beveledBox(0.18, 0.08, 0.28, 0.02),
      pal.fuselage,
    )
    shoe.name = `aircraft-pylon:sway-shoe:${sign}`
    shoe.position.set(stationX + sign * 0.13, pylonBottomY + 0.06, 0)
    group.add(shoe)
  }

  for (const [index, z] of [-0.29, 0.29].entries()) {
    const hook = new THREE.Mesh(
      beveledBox(0.2, 0.12, 0.16, 0.025),
      pal.accent,
    )
    hook.name = `aircraft-pylon:release-hook:${index}`
    hook.position.set(stationX, pylonBottomY - 0.04, z)
    group.add(hook)
  }

  const releaseInterface = new THREE.Mesh(
    beveledBox(0.38, 0.06, 0.76, 0.018),
    pal.accent,
  )
  releaseInterface.name = 'aircraft-pylon:release-interface'
  releaseInterface.position.set(stationX, pylonBottomY - 0.08, 0)
  group.add(releaseInterface)

  const umbilicalBox = new THREE.Mesh(
    beveledBox(0.22, 0.2, 0.28, 0.025),
    pal.accent,
  )
  umbilicalBox.name = 'aircraft-pylon:umbilical-box'
  umbilicalBox.position.set(stationX + 0.24, pylonBottomY + 0.2, -0.23)
  group.add(umbilicalBox)
  group.add(
    cableBetween(
      [
        new THREE.Vector3(stationX + 0.24, pylonBottomY + 0.2, -0.37),
        new THREE.Vector3(stationX + 0.42, pylonBottomY + 0.08, -0.31),
        new THREE.Vector3(stationX + 0.26, pylonBottomY - 0.1, -0.18),
      ],
      0.018,
      pal.dark,
      'aircraft-pylon:umbilical-lead',
    ),
  )

  return {
    group,
    metadata: {
      archetype: 'aircraft_pylon',
      total_height_m: wing.undersideY + wing.length * 0.12,
      footprint_radius_m: Math.max(wing.span, wing.length) / 2,
      rocket_attachment_point: new THREE.Vector3(
        stationX,
        pylonBottomY - 0.11,
        0,
      ),
      rocket_axis: new THREE.Vector3(0, 0, 1),
      rocket_anchor: 'center',
    },
  }
}

// ---------------------------------------------------------------------------
// 10. Aircraft rail — wing-mounted rail (AIM-9 / R-73 / ASRAAM).
// ---------------------------------------------------------------------------

function buildAircraftRail(cfg: LauncherConfig): BuiltLauncher {
  const group = new THREE.Group()
  group.name = 'aircraft-rail-launcher'
  const pal = aircraft()
  const railLen = clamp(cfg.rail_length_m, 0.6, 2.5, 1)
  const wing = buildRepresentativeCarrierAircraft(
    group,
    pal,
    cfg.rail_offset_m,
    cfg.carrier_wingspan_m,
    cfg.carrier_length_m,
    'aircraft-rail',
  )
  const stationX = wing.stationX
  const railY = wing.undersideY - 0.38

  for (const [index, z] of [-railLen * 0.3, railLen * 0.3].entries()) {
    const lugTop = new THREE.Vector3(stationX, wing.undersideY - 0.09, z)
    const lugBottom = new THREE.Vector3(stationX, railY + 0.11, z)
    group.add(
      strutBetween(
        lugTop,
        lugBottom,
        0.075,
        pal.dark,
        `aircraft-rail:mount-lug:${index}`,
      ),
    )
    group.add(
      jointCollar(
        lugTop,
        new THREE.Vector3(1, 0, 0),
        0.095,
        0.38,
        pal.fuselage,
        `aircraft-rail:wing-pin:${index}`,
      ),
    )
  }

  const railBody = new THREE.Mesh(
    beveledBox(0.28, 0.18, railLen, 0.028),
    pal.dark,
  )
  railBody.name = 'aircraft-rail:lau-body'
  railBody.position.set(stationX, railY, 0)
  group.add(railBody)

  const railHighlight = new THREE.Mesh(
    beveledBox(0.3, 0.045, railLen * 0.84, 0.012),
    pal.accent,
  )
  railHighlight.name = 'aircraft-rail:release-interface'
  railHighlight.position.set(stationX, railY - 0.115, 0)
  group.add(railHighlight)

  for (const sign of [-1, 1]) {
    const channel = new THREE.Mesh(
      beveledBox(0.055, 0.09, railLen * 0.92, 0.012),
      pal.fuselage,
    )
    channel.name = `aircraft-rail:channel:${sign}`
    channel.position.set(stationX + sign * 0.135, railY - 0.055, 0)
    group.add(channel)
  }

  for (const [name, z] of [
    ['aft', -railLen * 0.31],
    ['forward', railLen * 0.31],
  ] as const) {
    const hook = new THREE.Mesh(
      beveledBox(0.24, 0.15, 0.12, 0.022),
      pal.accent,
    )
    hook.name = `aircraft-rail:${name}-hook`
    hook.position.set(stationX, railY - 0.13, z)
    group.add(hook)
  }

  const endStop = new THREE.Mesh(
    beveledBox(0.34, 0.24, 0.1, 0.025),
    pal.fuselage,
  )
  endStop.name = 'aircraft-rail:aft-stop'
  endStop.position.set(stationX, railY, -railLen / 2 - 0.025)
  group.add(endStop)

  const umbilicalBox = new THREE.Mesh(
    beveledBox(0.22, 0.2, 0.3, 0.025),
    pal.accent,
  )
  umbilicalBox.name = 'aircraft-rail:umbilical-connector'
  umbilicalBox.position.set(stationX + 0.25, railY + 0.03, -railLen * 0.12)
  group.add(umbilicalBox)
  group.add(
    cableBetween(
      [
        new THREE.Vector3(stationX + 0.25, railY + 0.08, -railLen * 0.26),
        new THREE.Vector3(stationX + 0.45, railY + 0.28, -railLen * 0.2),
        new THREE.Vector3(
          stationX + 0.32,
          wing.undersideY - 0.06,
          -railLen * 0.3,
        ),
      ],
      0.018,
      pal.dark,
      'aircraft-rail:umbilical-lead',
    ),
  )

  return {
    group,
    metadata: {
      archetype: 'aircraft_rail',
      total_height_m: wing.undersideY + wing.length * 0.12,
      footprint_radius_m: Math.max(wing.span, wing.length) / 2,
      rocket_attachment_point: new THREE.Vector3(
        stationX,
        railY - 0.2,
        -railLen / 2,
      ),
      rocket_axis: new THREE.Vector3(0, 0, 1),
      rocket_anchor: 'tail',
    },
  }
}

// ---------------------------------------------------------------------------
// Helpers — Rule #12 input hardening (every numeric config field is
// clamped to its PHYSICAL_ENVELOPE bounds before reaching geometry
// constructors so a bad value never NaN-poisons the buffer attribute).
// ---------------------------------------------------------------------------

/**
 * Clamp a permissive numeric input into [`min`, `max`], falling back to
 * `fallback` for `undefined` / non-finite inputs. Matches the C++
 * `validate_config` JIHAD_ASSERT bounds so a clamped client preview
 * always renders a shape the runtime registry would also accept.
 */
function clamp(
  value: number | undefined,
  min: number,
  max: number,
  fallback: number,
): number {
  if (value === undefined || value === null) return fallback
  if (!Number.isFinite(value)) return fallback
  if (value < min) return min
  if (value > max) return max
  return value
}

/**
 * Build a unit vector representing the rocket axis after rotating the
 * launcher's vertical axis (+Y) by `angle_rad` around the named axis.
 *
 *   rotateAxis(0, 'X')      → (0, 1, 0)   — straight up
 *   rotateAxis(π/2, 'X')    → (0, 0, 1)   — horizontal forward
 *   rotateAxis(π/4, 'X')    → (0, √½, √½) — 45° forward
 */
function rotateAxis(angleRad: number, axis: 'X' | 'Y' | 'Z'): THREE.Vector3 {
  const v = new THREE.Vector3(0, 1, 0)
  const r = new THREE.Euler()
  if (axis === 'X') r.x = angleRad
  if (axis === 'Y') r.y = angleRad
  if (axis === 'Z') r.z = angleRad
  v.applyEuler(r).normalize()
  return v
}
