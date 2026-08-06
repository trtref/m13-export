// =============================================================================
// AUTO-GENERATED FILE — DO NOT EDIT BY HAND
// Source: shared/schemas/enums/vehicle.yaml
// Generator: tools/enum_codegen.py
// =============================================================================
// To regenerate: `python3 tools/enum_codegen.py`
// CI enforces: `python3 tools/enum_codegen.py --check` (exits 1 on drift)
// =============================================================================


/** Authoring origin of a draft (Page 1.0). */
export const VEHICLE_SOURCES = [
  'new',
  'clone',
  'import',
] as const
export type VehicleSource = typeof VEHICLE_SOURCES[number]

export const VEHICLESOURCE_META: Readonly<Record<VehicleSource, { id: VehicleSource; description: string }>> = {
  new: { id: 'new', description: 'Blank wizard with sensible defaults.' },
  clone: { id: 'clone', description: 'Pre-fill from an existing rocket in the library.' },
  import: { id: 'import', description: 'Upload an existing vehicle.yaml.' },
}

/** Tail fin layout — affects roll coupling and aero coefficients. */
export const FIN_CONFIGS = [
  'X',
  '+',
] as const
export type FinConfig = typeof FIN_CONFIGS[number]

export const FINCONFIG_META: Readonly<Record<FinConfig, { id: FinConfig; description: string }>> = {
  X: { id: 'X', description: 'X-config (45° offset). Lower roll coupling, harder to mount.' },
  '+': { id: '+', description: 'Plus-config (axis-aligned). Simpler mounting, more roll coupling.' },
}

/** Where control fins are mounted on the airframe. Drives Barrowman CP and control authority. */
export const FIN_LOCATIONS = [
  'tail',
  'canard',
  'both',
] as const
export type FinLocation = typeof FIN_LOCATIONS[number]

export const FINLOCATION_META: Readonly<Record<FinLocation, { id: FinLocation; description: string }>> = {
  tail: { id: 'tail', description: 'Tail-only fins. Passive stability via aft CP; classic ballistic-rocket layout.' },
  canard: { id: 'canard', description: 'Forward (canard) control surfaces. Faster pitch response but moves CP forward — needs LQR/LQG-class controller.' },
  both: { id: 'both', description: 'Tail fins for stability + canard fins for control. Required for blended-allocation guidance.' },
}

/** Aerodynamic database preset shipped with the wizard. */
export const AERO_PRESETS = [
  'tactical-canard',
  'tactical-tail',
  'glide',
  'empty',
  'custom-csv',
] as const
export type AeroPreset = typeof AERO_PRESETS[number]

export const AEROPRESET_META: Readonly<Record<AeroPreset, { id: AeroPreset; description: string }>> = {
  'tactical-canard': { id: 'tactical-canard', description: 'Tactical missile with canard control surfaces.' },
  'tactical-tail': { id: 'tactical-tail', description: 'Tactical missile with tail-mounted fins.' },
  glide: { id: 'glide', description: 'Boost-glide vehicle — high L/D after burnout.' },
  empty: { id: 'empty', description: 'No aero database — for unit testing.' },
  'custom-csv': { id: 'custom-csv', description: 'User-supplied aero CSV (uploaded via Page 17).' },
}

/** Functional role of a stage in the flight profile (J-R7.11.1). */
export const STAGE_ROLES = [
  'boost',
  'sustain',
  'cruise',
  'terminal',
  'coast',
  'payload_bus',
  'spacer',
  'kick_motor',
] as const
export type StageRole = typeof STAGE_ROLES[number]

export const STAGEROLE_META: Readonly<Record<StageRole, { id: StageRole; description: string }>> = {
  boost: { id: 'boost', description: 'High-T/W launch stage that lifts the vehicle off the rail (e.g. SRM booster, Falcon-9 S1).' },
  sustain: { id: 'sustain', description: 'Low-T/W cruise stage that maintains velocity after boost (e.g. AIM-9 sustainer, Spike LR mid-flight).' },
  cruise: { id: 'cruise', description: 'Air-breathing level-flight stage (e.g. Meteor ramjet, Tomahawk turbofan).' },
  terminal: { id: 'terminal', description: 'Final maneuvering stage with seeker / warhead (e.g. AAM endgame kick motor).' },
  coast: { id: 'coast', description: 'Unpowered ballistic stage (e.g. HGV boost-glide phase, RV midcourse, MIRV pre-deployment).' },
  payload_bus: { id: 'payload_bus', description: 'RCS-only orbital/deployment bus (e.g. MIRV PBV, hypergolic ACS kick).' },
  spacer: { id: 'spacer', description: 'Structural-only interstage (no propulsion, mass-only event at separation).' },
  kick_motor: { id: 'kick_motor', description: 'Small impulse stage (e.g. apogee kick, station-keep). Distinct from main sustainer.' },
}

/** Runtime separation behaviour at stage burnout / timer / event (J-R7.11.1). */
export const STAGE_SEPARATION_MODES = [
  'hot',
  'cold',
  'fairing',
  'mirv',
  'parallel',
] as const
export type StageSeparationMode = typeof STAGE_SEPARATION_MODES[number]

export const STAGESEPARATIONMODE_META: Readonly<Record<StageSeparationMode, { id: StageSeparationMode; description: string }>> = {
  hot: { id: 'hot', description: 'Upper stage ignites before lower drops (overlap_thrust_duration_s > 0). Used by Sidewinder, R-77.' },
  cold: { id: 'cold', description: 'Lower stage burns out, coast gap, upper ignites. Default for tactical 2-stage stacks.' },
  fairing: { id: 'fairing', description: 'Mass-only event: payload fairing jettison (no stage drop, just mass loss).' },
  mirv: { id: 'mirv', description: 'Bus separation deploys N independent RVs (multi-target follow-up sim).' },
  parallel: { id: 'parallel', description: 'Parallel boosters drop simultaneously (Atlas SLV-3, Falcon Heavy side cores).' },
}
