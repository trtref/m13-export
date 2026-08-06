// =============================================================================
// AUTO-GENERATED FILE — DO NOT EDIT BY HAND
// Source: shared/schemas/vehicle_taxonomy.yaml
// Generator: tools/taxonomy_codegen.py
// =============================================================================
// To regenerate: `python3 tools/taxonomy_codegen.py`
// CI enforces: `python3 tools/taxonomy_codegen.py --check` (exits 1 on drift)
// =============================================================================


export const CANONICAL_FAMILIES = [
  'air_to_air_short_range',
  'air_to_air_medium_range',
  'surface_to_air_atbm',
  'surface_to_air_long_range',
  'surface_to_air_multirole',
  'manpads',
  'anti_tank_atgm',
  'air_to_ground_atgm',
  'anti_ship_missile',
  'anti_radiation_missile',
  'artillery_rocket',
  'loitering_munition',
  'tactical_ballistic_missile',
  'cruise_missile',
  'single_stage_tactical',
  'hypersonic_glide_vehicle',
] as const
export type CanonicalFamily = typeof CANONICAL_FAMILIES[number]

export const DISPLAY_GROUPS = [
  'tactical',
  'interceptor',
  'cruise',
  'glide',
] as const
export type DisplayGroup = typeof DISPLAY_GROUPS[number]

export const MISSION_CLASSES = [
  'single-stage',
  'two-stage',
  'multi-stage',
] as const
export type MissionClass = typeof MISSION_CLASSES[number]

export interface CanonicalFamilyMeta {
  readonly id: CanonicalFamily
  readonly displayGroup: DisplayGroup
  readonly label: string
  readonly description: string
  readonly typicalStaging: MissionClass
}

export const FAMILY_META: Record<CanonicalFamily, CanonicalFamilyMeta> = {
  air_to_air_short_range: {
    id: 'air_to_air_short_range',
    displayGroup: 'tactical',
    label: 'Air-to-Air, Short Range',
    description: 'IR or RF guided, fighter-jet launched, 5-30 km.',
    typicalStaging: 'single-stage',
  },
  air_to_air_medium_range: {
    id: 'air_to_air_medium_range',
    displayGroup: 'tactical',
    label: 'Air-to-Air, Medium Range',
    description: 'Active radar / dual-mode, 30-100 km.',
    typicalStaging: 'single-stage',
  },
  surface_to_air_atbm: {
    id: 'surface_to_air_atbm',
    displayGroup: 'interceptor',
    label: 'Surface-to-Air, ATBM',
    description: 'Anti tactical-ballistic-missile interceptor (Patriot PAC-3 class).',
    typicalStaging: 'two-stage',
  },
  surface_to_air_long_range: {
    id: 'surface_to_air_long_range',
    displayGroup: 'interceptor',
    label: 'Surface-to-Air, Long Range',
    description: 'Long range air defense (S-300/400 class).',
    typicalStaging: 'two-stage',
  },
  surface_to_air_multirole: {
    id: 'surface_to_air_multirole',
    displayGroup: 'interceptor',
    label: 'Surface-to-Air, Multi-role',
    description: 'Multi-target dual-mode interceptor (SM-6 class).',
    typicalStaging: 'two-stage',
  },
  manpads: {
    id: 'manpads',
    displayGroup: 'tactical',
    label: 'MANPADS',
    description: 'Man-portable air-defense, infantry-launched, IR seeker.',
    typicalStaging: 'single-stage',
  },
  anti_tank_atgm: {
    id: 'anti_tank_atgm',
    displayGroup: 'tactical',
    label: 'Anti-Tank ATGM',
    description: 'Wire/laser/optical fiber guided, infantry or vehicle-launched.',
    typicalStaging: 'single-stage',
  },
  air_to_ground_atgm: {
    id: 'air_to_ground_atgm',
    displayGroup: 'tactical',
    label: 'Air-to-Ground ATGM',
    description: 'Helicopter/UCAV-launched ATGM (Hellfire class).',
    typicalStaging: 'single-stage',
  },
  anti_ship_missile: {
    id: 'anti_ship_missile',
    displayGroup: 'tactical',
    label: 'Anti-Ship Missile',
    description: 'Sea-skimming or supersonic anti-ship strike (Exocet, LRASM).',
    typicalStaging: 'single-stage',
  },
  anti_radiation_missile: {
    id: 'anti_radiation_missile',
    displayGroup: 'tactical',
    label: 'Anti-Radiation Missile',
    description: 'Home-on-jam SEAD/DEAD missile (AGM-88 HARM class).',
    typicalStaging: 'single-stage',
  },
  artillery_rocket: {
    id: 'artillery_rocket',
    displayGroup: 'tactical',
    label: 'Artillery Rocket',
    description: 'Unguided or GPS-aided multi-launch rocket artillery (BM-21, GMLRS).',
    typicalStaging: 'single-stage',
  },
  loitering_munition: {
    id: 'loitering_munition',
    displayGroup: 'tactical',
    label: 'Loitering Munition',
    description: 'Endurance suicide drone / one-way attack UAV (Switchblade, Lancet).',
    typicalStaging: 'single-stage',
  },
  tactical_ballistic_missile: {
    id: 'tactical_ballistic_missile',
    displayGroup: 'tactical',
    label: 'Tactical Ballistic Missile',
    description: 'Short-range ballistic missile (Iskander class), 300-500 km.',
    typicalStaging: 'two-stage',
  },
  cruise_missile: {
    id: 'cruise_missile',
    displayGroup: 'cruise',
    label: 'Cruise Missile',
    description: 'Long-endurance subsonic/supersonic cruise (Tomahawk class).',
    typicalStaging: 'single-stage',
  },
  single_stage_tactical: {
    id: 'single_stage_tactical',
    displayGroup: 'tactical',
    label: 'Single-Stage Tactical (Generic)',
    description: 'Generic single-stage solid tactical rocket — template baseline.',
    typicalStaging: 'single-stage',
  },
  hypersonic_glide_vehicle: {
    id: 'hypersonic_glide_vehicle',
    displayGroup: 'glide',
    label: 'Hypersonic Glide Vehicle',
    description: 'Boost-glide hypersonic, extended unpowered phase.',
    typicalStaging: 'two-stage',
  },
}

export interface DisplayGroupMeta {
  readonly id: DisplayGroup
  readonly label: string
  readonly description: string
  readonly order: number
  readonly defaultFamily: CanonicalFamily
}

export const GROUP_META: Record<DisplayGroup, DisplayGroupMeta> = {
  tactical: {
    id: 'tactical',
    label: 'Tactical',
    description: 'Short to medium range, guided, X or + fin config.',
    order: 1,
    defaultFamily: 'single_stage_tactical',
  },
  interceptor: {
    id: 'interceptor',
    label: 'Interceptor',
    description: 'Manoeuvre-intensive engagement of fast targets.',
    order: 2,
    defaultFamily: 'surface_to_air_atbm',
  },
  cruise: {
    id: 'cruise',
    label: 'Cruise',
    description: 'Long-endurance, air-breathing or sustained-thrust cruise.',
    order: 3,
    defaultFamily: 'cruise_missile',
  },
  glide: {
    id: 'glide',
    label: 'Glide',
    description: 'Boost-glide / hypersonic — extended unpowered phase.',
    order: 4,
    defaultFamily: 'hypersonic_glide_vehicle',
  },
}

export interface MissionClassMeta {
  readonly id: MissionClass
  readonly label: string
  readonly description: string
  readonly numStages: number
}

export const CLASS_META: Record<MissionClass, MissionClassMeta> = {
  'single-stage': {
    id: 'single-stage',
    label: 'Single-stage',
    description: 'One motor, one continuous burn — simplest dynamics.',
    numStages: 1,
  },
  'two-stage': {
    id: 'two-stage',
    label: 'Two-stage',
    description: 'Booster + sustainer, separation event modelled in trajectory.',
    numStages: 2,
  },
  'multi-stage': {
    id: 'multi-stage',
    label: 'Multi-stage',
    description: 'Three or more stages with sequenced separations.',
    numStages: 3,
  },
}

export const FAMILIES_BY_GROUP: Record<DisplayGroup, readonly CanonicalFamily[]> = {
  tactical: ['air_to_air_short_range', 'air_to_air_medium_range', 'manpads', 'anti_tank_atgm', 'air_to_ground_atgm', 'anti_ship_missile', 'anti_radiation_missile', 'artillery_rocket', 'loitering_munition', 'tactical_ballistic_missile', 'single_stage_tactical'] as const,
  interceptor: ['surface_to_air_atbm', 'surface_to_air_long_range', 'surface_to_air_multirole'] as const,
  cruise: ['cruise_missile'] as const,
  glide: ['hypersonic_glide_vehicle'] as const,
}

export const FAMILY_LAUNCHERS: Record<CanonicalFamily, readonly string[]> = {
  air_to_air_short_range: ['free_body', 'aircraft_rail', 'aircraft_pylon'] as const,
  air_to_air_medium_range: ['free_body', 'aircraft_pylon', 'aircraft_rail', 'canister_vls'] as const,
  surface_to_air_atbm: ['free_body', 'canister_vls', 'tel'] as const,
  surface_to_air_long_range: ['free_body', 'canister_vls', 'tel'] as const,
  surface_to_air_multirole: ['free_body', 'canister_vls'] as const,
  manpads: ['free_body', 'tube', 'soft_tube'] as const,
  anti_tank_atgm: ['free_body', 'soft_tube', 'tube', 'rail'] as const,
  air_to_ground_atgm: ['free_body', 'aircraft_rail', 'aircraft_pylon'] as const,
  anti_ship_missile: ['free_body', 'canister_vls', 'aircraft_pylon', 'tel'] as const,
  anti_radiation_missile: ['free_body', 'aircraft_pylon', 'aircraft_rail'] as const,
  artillery_rocket: ['free_body', 'tube', 'tel', 'rail'] as const,
  loitering_munition: ['free_body', 'tube', 'canister_vls', 'rail'] as const,
  tactical_ballistic_missile: ['free_body', 'tel', 'silo', 'canister_vls', 'tower'] as const,
  cruise_missile: ['free_body', 'canister_vls', 'aircraft_pylon', 'tube', 'tel'] as const,
  single_stage_tactical: ['free_body', 'rail', 'tube', 'tel', 'canister_vls'] as const,
  hypersonic_glide_vehicle: ['free_body', 'tel', 'silo', 'canister_vls'] as const,
}
