// =============================================================================
// AUTO-GENERATED FILE — DO NOT EDIT BY HAND
// Source: shared/schemas/enums/mission.yaml
// Generator: tools/enum_codegen.py
// =============================================================================
// To regenerate: `python3 tools/enum_codegen.py`
// CI enforces: `python3 tools/enum_codegen.py --check` (exits 1 on drift)
// =============================================================================


/** Trajectory profile selected on Stage 2.1 — orthogonal to vehicle.family. */
export const MISSION_TYPES = [
  'ballistic',
  'glide',
  'cruise',
  'intercept',
  'data-collection',
] as const
export type MissionType = typeof MISSION_TYPES[number]

export const MISSIONTYPE_META: Readonly<Record<MissionType, { id: MissionType; description: string }>> = {
  ballistic: { id: 'ballistic', description: 'Boost + coast + ballistic descent (no terminal homing).' },
  glide: { id: 'glide', description: 'Boost + extended unpowered glide phase.' },
  cruise: { id: 'cruise', description: 'Sustained-thrust cruise at constant altitude/speed.' },
  intercept: { id: 'intercept', description: 'Closed-loop intercept against a moving target (terminal homing).' },
  'data-collection': { id: 'data-collection', description: 'Atmospheric science / instrumented free-flight test.' },
}

/** Target classification on Stage 2.4 — drives downstream pages. */
export const TARGET_TYPES = [
  'stationary',
  'moving',
  'area',
  'none',
] as const
export type TargetType = typeof TARGET_TYPES[number]

export const TARGETTYPE_META: Readonly<Record<TargetType, { id: TargetType; description: string }>> = {
  stationary: { id: 'stationary', description: 'Fixed point on the ground (city, building, structure).' },
  moving: { id: 'moving', description: 'Moving platform (aircraft, vehicle, ship).' },
  area: { id: 'area', description: 'Spatial region (circle / polygon / no-fly zone).' },
  none: { id: 'none', description: 'No target — test flight or environmental sortie.' },
}

/** Earth model for trajectory integration, selected by the operator on Stage 2.5 (GEODETIC_TARGET_ECEF_MASTER_PLAN §5.1). A PURE operator choice — there is no `auto` member, no range threshold, and no curvature warning (DECISION 2026-06-19, §5.2). `ecef` is the system-owned default; `flat_ned` remains an explicit legacy- compatibility choice. Rocket catalogs do not author this policy. */
export const INTEGRATION_FRAMES = [
  'flat_ned',
  'ecef',
] as const
export type IntegrationFrame = typeof INTEGRATION_FRAMES[number]

export const INTEGRATIONFRAME_META: Readonly<Record<IntegrationFrame, { id: IntegrationFrame; description: string }>> = {
  flat_ned: { id: 'flat_ned', description: 'Flat local tangent (NED) frame — the legacy bit-exact integrator.' },
  ecef: { id: 'ecef', description: 'Round-earth ECEF frame with Earth rotation + J2 (Phase 3).' },
}

/** Stage 2.1 regime → admissible Stage 2.4 target types (+ preferred default). */
export const MISSION_TYPE_ALLOWED_TARGETS: Readonly<Record<MissionType, readonly TargetType[]>> = Object.freeze({
  ballistic: Object.freeze(['stationary', 'area'] as const),
  glide: Object.freeze(['stationary', 'area'] as const),
  cruise: Object.freeze(['stationary', 'moving', 'area'] as const),
  intercept: Object.freeze(['moving', 'stationary'] as const),
  'data-collection': Object.freeze(['none'] as const),
})

/** Preferred default TargetType per MissionType (always a member of the allowed set). */
export const MISSION_TYPE_DEFAULT_TARGET: Readonly<Record<MissionType, TargetType>> = Object.freeze({
  ballistic: 'stationary',
  glide: 'stationary',
  cruise: 'stationary',
  intercept: 'moving',
  'data-collection': 'none',
})
