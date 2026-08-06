/**
 * R7.35 Physics Rendering — barrel for /lib/three/effects/.
 *
 * Each effect is a self-contained module that consumes `SnapshotJs`
 * fields (thrust, altitude, mass, velNed, flightPhase) and renders
 * a physics-coupled visual via Three.js primitives.
 *
 * Effects added in J-R7.35.1 (PHYSICS_RENDERING_PLAN.md Phase A-D):
 *   - ExhaustPlume — GPU-instanced particle plume.
 *   - EngineGlow — emissive ring + masked bloom.
 *   - SonicCone — asin(1/Mach) half-angle cone.
 *   - HeatShimmer — post-processing distortion pass.
 *   - UncertaintyCloud — Monte Carlo trajectory bundle.
 *   - ImpactCircle — ground-plane CEP marker.
 *
 * @req SR-UX-070..077
 */

export { UncertaintyCloud } from './UncertaintyCloud'
export type {
  UncertaintyCloudConfig,
  TrajectoryPath,
} from './UncertaintyCloud'

export { ImpactCircle } from './ImpactCircle'
export type { ImpactCircleConfig, ZoneStatus } from './ImpactCircle'

export { ExhaustPlume } from './ExhaustPlume'
export type { ExhaustPlumeConfig } from './ExhaustPlume'

export { EngineGlow } from './EngineGlow'
export type { EngineGlowConfig } from './EngineGlow'

export { SonicCone } from './SonicCone'
export type { SonicConeConfig } from './SonicCone'

export { HeatShimmer } from './HeatShimmer'
export type { HeatShimmerConfig } from './HeatShimmer'
