/**
 * The 10-stage design-to-release pipeline.
 * See DESIGN_VISION.md §1 (pipeline) and §12 (top nav).
 */

export const STAGE_IDS = [
  'vehicle',
  'mission',
  'gnc',
  'execution',
  'simulate',
  'verify',
  'hardware',
  'validate',
  'burn',
  'calibration',
] as const

export type StageId = (typeof STAGE_IDS)[number]

export type StageStatus =
  | 'locked' // ○ — previous stage not approved yet
  | 'pending' // upcoming, accessible but not started
  | 'active' // ● — currently editing
  | 'invalidated' // ⚠️ — was approved, an upstream changed
  | 'approved' // ✓ — locked artifact, signed

export interface StageMeta {
  id: StageId
  index: number
  number: number // 1-based for display
  icon: string // emoji per design vision
  title: string
  shortLabel: string // top nav label
  description: string
  routeName: string // vue-router name
}

export const STAGES: readonly StageMeta[] = Object.freeze([
  {
    id: 'vehicle',
    index: 0,
    number: 1,
    icon: '📦',
    title: 'Vehicle Design',
    shortLabel: 'Vehicle',
    description:
      'Define the ground-side vehicle design — frame, stages, components, mass, aerodynamics.',
    routeName: 'stage.vehicle',
  },
  {
    id: 'mission',
    index: 1,
    number: 2,
    icon: '🎯',
    title: 'Simulation Scenario',
    shortLabel: 'Scenario',
    description:
      'Author a ground-only simulation scenario; it never becomes an operational mission.',
    routeName: 'stage.mission',
  },
  {
    id: 'gnc',
    index: 2,
    number: 3,
    icon: '🧭',
    title: 'GNC Design & Tuning',
    shortLabel: 'GNC',
    description: 'Navigation, Guidance, Control, Allocation backends + tuning',
    routeName: 'stage.gnc',
  },
  {
    id: 'execution',
    index: 3,
    number: 4,
    icon: '⎈',
    title: 'Flight Execution',
    shortLabel: 'Execution',
    description: 'Contained FlightExecution v2 history; signed GNC remains the active authority.',
    routeName: 'stage.execution',
  },
  {
    id: 'simulate',
    index: 4,
    number: 5,
    icon: '🧪',
    title: 'Simulate',
    shortLabel: 'Simulate',
    description: 'Run the simulation — charts, Cesium globe, cinematic 3D replay.',
    routeName: 'stage.simulate',
  },
  {
    id: 'verify',
    index: 5,
    number: 6,
    icon: '🔬',
    title: 'Verify',
    shortLabel: 'Verify',
    description: 'Software test gate — property, differential, sentinel, TSan.',
    routeName: 'stage.verify',
  },
  {
    id: 'hardware',
    index: 6,
    number: 7,
    icon: '🔧',
    title: 'Hardware',
    shortLabel: 'HW',
    description: 'Physical readiness — inventory, wiring, calibration, comms.',
    routeName: 'stage.hardware',
  },
  {
    id: 'validate',
    index: 7,
    number: 8,
    icon: '🛡️',
    title: 'Validate',
    shortLabel: 'Validate',
    description:
      'Hardware test gate — sensor calibration, actuator latency, power budget, telemetry link.',
    routeName: 'stage.validate',
  },
  {
    id: 'burn',
    index: 8,
    number: 9,
    icon: '🚀',
    title: 'Burn',
    shortLabel: 'Burn',
    description: 'Inspect future hardware context; build, sign, upload, and certification are contained.',
    routeName: 'stage.burn',
  },
  {
    id: 'calibration',
    index: 9,
    number: 10,
    icon: '🎚️',
    title: 'Calibration',
    shortLabel: 'Cal',
    description: 'Push post-flash CAL records with the independent calibration key.',
    routeName: 'stage.calibration',
  },
] as const)

export const STAGE_BY_ID: Readonly<Record<StageId, StageMeta>> = Object.freeze(
  Object.fromEntries(STAGES.map((s) => [s.id, s])) as Record<StageId, StageMeta>,
)

/**
 * Stages that are "test gates" — DESIGN_VISION.md §12:
 * Failure here halts the entire pipeline.
 */
export const TEST_GATE_STAGES: ReadonlySet<StageId> = new Set(['verify', 'validate'])
