/**
 * `useLauncherHotspots` — anchor catalogue for the launcher 3D viewport.
 *
 * J-R7.21.18 — mirrors `useRocketHotspots` for the launcher subsystem.
 * Each archetype publishes 1-4 canonical 3D anchors (hot points) that
 * the operator can click in `LauncherHotspots.vue` to see a description
 * of that geometric feature. The anchor positions are derived from the
 * `BuiltLauncher.metadata` block (`total_height_m`,
 * `footprint_radius_m`, `rocket_attachment_point`, `rocket_axis`) so
 * they automatically follow config changes — a longer rail moves its
 * `rail_tip` hotspot, a deeper silo moves its `bore_bottom` hotspot.
 *
 * Factories return anchors in the launcher's local frame. The right-rail
 * overlay multiplies them by `LauncherComposer.getWorldMatrix()` before
 * projection so dots follow pose rotations, ground-clearance lifts, and any
 * future parent transform instead of staying glued to stale metadata
 * coordinates.
 *
 * Anchor count: 1 + 9×4 = 37 hotspots across the 10-archetype taxonomy
 * (free_body has only one — the abstract launch point — because the
 * archetype is "no constraint" by definition).
 *
 * @req SR-LAUNCH-3D-002 SR-LAUNCH-HOTSPOTS-001
 */
import { Vector3 } from 'three'

import type { BuiltLauncher } from '@/composers/buildLauncher'
import type { LauncherArchetype } from '@/types/rocket'

import type { Hotspot3D } from '@/composables/useRocketHotspots'

// ──────────────────────────────────────────────────────────────────────────
// Public types
// ──────────────────────────────────────────────────────────────────────────

export interface LauncherHotspot extends Hotspot3D {
  /** Human-readable title (button tooltip + info-panel header). */
  title: string
  /**
   * Operator-facing description. Phrased so the operator knows what
   * the geometric feature represents physically — not "the top of the
   * tube" but "the muzzle — the bore exit where the rocket clears the
   * launcher and aerodynamic forces become the dominant constraint".
   */
  detail: string
}

type Metadata = BuiltLauncher['metadata']

type AnchorFactory = (metadata: Metadata) => LauncherHotspot[]

// ──────────────────────────────────────────────────────────────────────────
// Geometry helpers (Rule #12 defensive)
// ──────────────────────────────────────────────────────────────────────────

/**
 * Return a unit vector perpendicular to `axis`. Used for "side" anchors
 * — e.g. the apron edge of a rail. Robust against axis-aligned-with-Y
 * cases by switching the reference vector when `|axis · Y| > 0.9`.
 */
function perpendicular(axis: Vector3): Vector3 {
  const refY = new Vector3(0, 1, 0)
  const refZ = new Vector3(0, 0, 1)
  const ref = Math.abs(axis.dot(refY)) > 0.9 ? refZ : refY
  const out = new Vector3().crossVectors(axis, ref)
  // Floor at 1e-6 so a degenerate axis (zero / NaN) lands on a
  // deterministic non-zero vector rather than (0, 0, 0).
  if (out.lengthSq() < 1e-12) return refZ.clone()
  return out.normalize()
}

/**
 * Return a unit copy of `axis`. Falls back to global +Y when `axis` is
 * zero or non-finite — protects every consumer from NaN propagation.
 */
function safeNormalize(axis: Vector3): Vector3 {
  const lenSq = axis.lengthSq()
  if (!Number.isFinite(lenSq) || lenSq < 1e-12) {
    return new Vector3(0, 1, 0)
  }
  return axis.clone().normalize()
}

// ──────────────────────────────────────────────────────────────────────────
// Per-archetype anchor factories
// ──────────────────────────────────────────────────────────────────────────

function freeBodyAnchors(m: Metadata): LauncherHotspot[] {
  return [
    {
      id: 'free_body:launch_point',
      title: 'Launch reference point',
      detail:
        'Abstract launch position for free-body archetypes (training rockets). No physical constraint at t=0 — the rocket is treated as a point mass at this location.',
      anchorWorld: m.rocket_attachment_point.clone(),
    },
  ]
}

function railAnchors(m: Metadata): LauncherHotspot[] {
  const axis = safeNormalize(m.rocket_axis)
  const attachment = m.rocket_attachment_point.clone()
  const halfLen = Math.max(0.4, m.footprint_radius_m * 0.9)
  const sideAxis = perpendicular(axis)
  return [
    {
      id: 'rail:tip',
      title: 'Rail tip',
      detail:
        'Forward end of the launch beam. The rocket leaves the rail with non-zero translational + rotational state; J-R7.21.6 RailLauncher transitions to free-flight when the rocket centre crosses this anchor.',
      anchorWorld: attachment.clone().add(axis.clone().multiplyScalar(halfLen)),
    },
    {
      id: 'rail:pivot',
      title: 'Bipod / rear pivot',
      detail:
        'Anchored end of the rail — sets the elevation angle (`rail_elevation_deg`). The rail rotates about this pivot during pre-launch alignment.',
      anchorWorld: attachment.clone().add(axis.clone().multiplyScalar(-halfLen * 0.5)),
    },
    {
      id: 'rail:apron',
      title: 'Ground apron',
      detail:
        'Concrete pad / tactical apron the bipod sits on. Defines the local "level" reference used by the rail elevation angle.',
      anchorWorld: new Vector3(
        sideAxis.x * m.footprint_radius_m * 0.6,
        Math.min(0, m.rocket_attachment_point.y) - 0.05,
        sideAxis.z * m.footprint_radius_m * 0.6,
      ),
    },
    attachmentHotspot(m, 'rail'),
  ]
}

function tubeAnchors(m: Metadata): LauncherHotspot[] {
  const axis = safeNormalize(m.rocket_axis)
  const attachment = m.rocket_attachment_point.clone()
  const length = Math.max(0.4, m.total_height_m - 0.2)
  return [
    {
      id: 'tube:muzzle',
      title: 'Muzzle (bore exit)',
      detail:
        'Forward end of the closed barrel. The rocket clears the bore at this point and chamber-pressure thrust drops to zero in the simulator (J-R7.21.5 TubeLauncher).',
      anchorWorld: attachment.clone().add(axis.clone().multiplyScalar(length)),
    },
    {
      id: 'tube:breech',
      title: 'Breech',
      detail:
        'Sealed rear end of the tube. Holds the chamber pressure during launch — sets the pressure-time curve the rocket sees as muzzle velocity.',
      anchorWorld: attachment.clone().add(axis.clone().multiplyScalar(-0.05)),
    },
    {
      id: 'tube:centre',
      title: 'Bore centre',
      detail:
        'Mid-bore reference. The chamber-pressure pulse peaks while the rocket is here in the simulator timeline.',
      anchorWorld: attachment.clone().add(axis.clone().multiplyScalar(length * 0.5)),
    },
    attachmentHotspot(m, 'tube'),
  ]
}

function softTubeAnchors(m: Metadata): LauncherHotspot[] {
  const axis = safeNormalize(m.rocket_axis)
  const attachment = m.rocket_attachment_point.clone()
  const standoff = Math.max(0.3, attachment.y - 0.15)
  const tubeLen = Math.max(0.4, m.total_height_m - standoff - 0.1)
  return [
    {
      id: 'soft_tube:muzzle',
      title: 'Muzzle',
      detail:
        'Forward end of the cold-launch tube. The eject motor cuts off here — the rocket coasts a safe-separation distance before the main motor ignites (Javelin-style).',
      anchorWorld: attachment.clone().add(axis.clone().multiplyScalar(tubeLen)),
    },
    {
      id: 'soft_tube:breech',
      title: 'Eject motor breech',
      detail:
        'Cold-gas / low-pressure eject motor sits in the breech. Generates a controlled exit velocity (~25 m/s) without the IR signature of a hot-launch.',
      anchorWorld: attachment.clone().add(axis.clone().multiplyScalar(-0.05)),
    },
    {
      id: 'soft_tube:gas_vent',
      title: 'Counter-mass vent',
      detail:
        'Rear gas-vent that ejects a counter-mass to balance the eject motor recoil — operator-safe shoulder-launch with near-zero recoil signature.',
      anchorWorld: new Vector3(0, Math.max(0.1, standoff * 0.3), 0),
    },
    attachmentHotspot(m, 'soft_tube'),
  ]
}

function canisterVlsAnchors(m: Metadata): LauncherHotspot[] {
  const axis = safeNormalize(m.rocket_axis)
  const attachment = m.rocket_attachment_point.clone()
  const lid = attachment.clone().add(axis.clone().multiplyScalar(m.total_height_m))
  return [
    {
      id: 'canister_vls:lid',
      title: 'Canister lid',
      detail:
        'Frangible / explosive lid at the top of the canister. Removed (or ruptured) at t=0 by the lid-removal squib; rocket egresses through this opening.',
      anchorWorld: lid,
    },
    {
      id: 'canister_vls:base',
      title: 'Canister base',
      detail:
        'Sealed base + thermal coupon. Holds the rocket via shock-isolation pads and breaks the connection on egress.',
      anchorWorld: attachment.clone().add(axis.clone().multiplyScalar(0.05)),
    },
    {
      id: 'canister_vls:exhaust_port',
      title: 'Exhaust port',
      detail:
        'Side exhaust port for the cold-launch eject gas (Mk-41 style). Routes the eject plume to safety while the rocket clears the lid.',
      anchorWorld: new Vector3(
        m.footprint_radius_m * 0.6,
        attachment.y + m.total_height_m * 0.25,
        0,
      ),
    },
    attachmentHotspot(m, 'canister_vls'),
  ]
}

function siloAnchors(m: Metadata): LauncherHotspot[] {
  const axis = safeNormalize(m.rocket_axis)
  const attachment = m.rocket_attachment_point.clone()
  // Silos sit BELOW y=0 — `attachment.y` is negative.
  const apronY = 0
  return [
    {
      id: 'silo:bore_top',
      title: 'Bore rim',
      detail:
        'Ground-level rim of the silo. The lid retracts here at t=0 (open phase ~20 s for cold-launch; ~5 s for hot-launch).',
      anchorWorld: new Vector3(0, apronY + 0.1, 0),
    },
    {
      id: 'silo:bore_bottom',
      title: 'Bore floor',
      detail:
        'Bottom of the silo bore. Holds the rocket on shock-isolation pads — depth typical 12-30 m for ICBM-class systems.',
      anchorWorld: attachment.clone().add(axis.clone().multiplyScalar(-0.4)),
    },
    {
      id: 'silo:apron',
      title: 'Ground apron',
      detail:
        'Concrete launch pad surrounding the silo opening. Absorbs the launch plume during cold-launch egress (Patriot/SM-3 style).',
      anchorWorld: new Vector3(m.footprint_radius_m * 0.85, apronY, 0),
    },
    attachmentHotspot(m, 'silo'),
  ]
}

function telAnchors(m: Metadata): LauncherHotspot[] {
  const attachment = m.rocket_attachment_point.clone()
  const tipY = m.total_height_m
  return [
    {
      id: 'tel:cab',
      title: 'Driver cab',
      detail:
        'Forward truck cab. Identifies the TEL chassis (Iskander 9P78-1 / SCUD MAZ-543 / HIMARS M142). The cab orientation defines the truck heading at launch.',
      anchorWorld: new Vector3(-m.footprint_radius_m * 0.65, 1.2, 0),
    },
    {
      id: 'tel:erector_pivot',
      title: 'Erector pivot',
      detail:
        'Hinge where the erector beam rotates from horizontal (transport) to launch elevation (`target_erection_angle_deg`, typically 60-90°).',
      anchorWorld: new Vector3(m.footprint_radius_m * 0.15, 1.5, 0),
    },
    {
      id: 'tel:beam_tip',
      title: 'Erector beam tip',
      detail:
        'Forward end of the erector. Carries the rocket through erection; release happens here when the rocket exits the rail.',
      anchorWorld: new Vector3(attachment.x, tipY + 0.5, attachment.z + 0.5),
    },
    attachmentHotspot(m, 'tel'),
  ]
}

function towerAnchors(m: Metadata): LauncherHotspot[] {
  const attachment = m.rocket_attachment_point.clone()
  return [
    {
      id: 'tower:top',
      title: 'Tower crown',
      detail:
        'Top of the lattice. Carries the lightning rod + crane platform on Falcon-9 / Saturn-V class towers.',
      anchorWorld: new Vector3(0, m.total_height_m, 0),
    },
    {
      id: 'tower:base_struts',
      title: 'Base struts',
      detail:
        'Ground-anchored lattice corners. Transfer the rocket-thrust reaction load into the launch pad foundation.',
      anchorWorld: new Vector3(
        m.footprint_radius_m * 0.7,
        0.5,
        m.footprint_radius_m * 0.7,
      ),
    },
    {
      id: 'tower:swing_arm',
      title: 'Crew / fuelling swing arm',
      detail:
        'Articulated arm that retracts at t-0. Carries crew + cryogenic propellant lines until launch.',
      anchorWorld: new Vector3(
        attachment.x * 0.5,
        m.total_height_m * 0.7,
        0,
      ),
    },
    attachmentHotspot(m, 'tower'),
  ]
}

function aircraftPylonAnchors(m: Metadata): LauncherHotspot[] {
  const attachment = m.rocket_attachment_point.clone()
  return [
    {
      id: 'aircraft_pylon:pylon_root',
      title: 'Pylon root',
      detail:
        'Where the pylon attaches to the wing / fuselage hardpoint. Defines the carrier-frame attitude inherited by the rocket at separation.',
      anchorWorld: new Vector3(0, 1.0, 0),
    },
    {
      id: 'aircraft_pylon:ejector_lug',
      title: 'Ejector lug',
      detail:
        'Pyrotechnic ejector cartridge fires here at t=0 — applies the carrier-frame +Z impulse (~1.5 m/s) that pushes the rocket clear of the pylon before main-motor ignition.',
      anchorWorld: attachment.clone().add(new Vector3(0, 0.06, 0)),
    },
    {
      id: 'aircraft_pylon:sway_brace',
      title: 'Sway brace',
      detail:
        'Forward + aft mechanical clamps that prevent rocket pitch during transit. Released at t=0 just before the ejector fires.',
      anchorWorld: attachment.clone().add(new Vector3(0, 0, -0.4)),
    },
    attachmentHotspot(m, 'aircraft_pylon'),
  ]
}

function aircraftRailAnchors(m: Metadata): LauncherHotspot[] {
  const attachment = m.rocket_attachment_point.clone()
  const axis = safeNormalize(m.rocket_axis)
  return [
    {
      id: 'aircraft_rail:rail_root',
      title: 'Rail root',
      detail:
        'Where the rail attaches to the wingtip / pylon. Same carrier-attitude inheritance as the aircraft_pylon archetype.',
      anchorWorld: attachment.clone().sub(axis.clone().multiplyScalar(1.0)),
    },
    {
      id: 'aircraft_rail:rail_tip',
      title: 'Rail tip',
      detail:
        'Forward end of the rail. The rocket exits the rail with carrier velocity + along-rail traversal velocity — sets the initial state at separation.',
      anchorWorld: attachment.clone().add(axis.clone().multiplyScalar(1.2)),
    },
    {
      id: 'aircraft_rail:mounting_lug',
      title: 'Mounting lug',
      detail:
        'Forward + aft lugs that engage the rail. Detect the rail-clear signal that triggers the trigger-condition state machine (default ExitVelocity 15 m/s).',
      anchorWorld: attachment.clone().add(new Vector3(0, 0.05, 0)),
    },
    attachmentHotspot(m, 'aircraft_rail'),
  ]
}

/**
 * Universal "rocket attachment" anchor — the point where the rocket
 * sits inside the launcher. Always present so the operator can verify
 * the rocket position visually before launch.
 */
function attachmentHotspot(m: Metadata, archetype: LauncherArchetype): LauncherHotspot {
  return {
    id: `${archetype}:rocket_attachment`,
    title: 'Rocket attachment point',
    detail:
      'World-frame point where the rocket origin sits in the launcher. The composer mounts the rocket here; the rocket axis aligns with the launcher\'s `rocket_axis` so the missile points in the correct initial direction.',
    anchorWorld: m.rocket_attachment_point.clone(),
  }
}

// ──────────────────────────────────────────────────────────────────────────
// Dispatch table — every archetype maps to a factory.
// ──────────────────────────────────────────────────────────────────────────

const FACTORIES: Record<LauncherArchetype, AnchorFactory> = {
  free_body: freeBodyAnchors,
  rail: railAnchors,
  tube: tubeAnchors,
  soft_tube: softTubeAnchors,
  canister_vls: canisterVlsAnchors,
  silo: siloAnchors,
  tel: telAnchors,
  tower: towerAnchors,
  aircraft_pylon: aircraftPylonAnchors,
  aircraft_rail: aircraftRailAnchors,
}

// ──────────────────────────────────────────────────────────────────────────
// Public API
// ──────────────────────────────────────────────────────────────────────────

/**
 * Compute the hotspot list for one launcher.
 *
 * Pure (same metadata in → same anchors out). Returns an empty array
 * when the archetype is not in the dispatch table — defensive fallback
 * for any future enum widening that lands without a corresponding
 * anchor factory.
 *
 * Tested in `tests/unit/launcher_hotspots.spec.ts` (smoke + per-archetype
 * count + Rule #12 NaN/Infinity defensives + universal attachment
 * anchor invariant).
 */
export function computeLauncherHotspots(
  archetype: LauncherArchetype,
  metadata: Metadata,
): LauncherHotspot[] {
  const factory = FACTORIES[archetype]
  if (!factory) return []
  return factory(metadata)
}

/** SSOT — the 10-archetype set this composable knows about. Used by tests. */
export const LAUNCHER_HOTSPOT_ARCHETYPES = Object.freeze(
  Object.keys(FACTORIES) as LauncherArchetype[],
)
