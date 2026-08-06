/**
 * Validate draft — hardware test gate (DESIGN_VISION §9).
 *
 * Phase 14 J-14.2 rewired this to mirror the real orchestrator at
 * ``py_glue/m13_py/server/validate.py``. The wizard now drives four HW
 * probes (sensor calibration, actuator latency, power budget,
 * telemetry link) instead of the legacy 7-suite PX4 plan. Each probe
 * carries its backend-emitted ``measurements`` (scalar readings with
 * units + thresholds) plus ``issues`` so Stage 7.5 Review can render
 * the real report instead of fabricating PASS/FAIL counters.
 *
 * Migration: pre-J-14.2 drafts had a 7-suite ``suites`` map keyed by
 * ``direct``/``ground``/``lab``/etc. The store's ``load()`` discards
 * those entries and starts fresh — they were mock-only and have no
 * server anchor to preserve.
 */

/** SuiteId (kept for backwards compat — alias of ProbeId now). */
export type HwSuiteId = ProbeId
export type HwSuiteStatus = ProbeStatus

export type ProbeId =
  | 'sensor_calibration'
  | 'actuator_latency'
  | 'power_budget'
  | 'telemetry_link'

// Source: shared/schemas/enums/status.yaml via tools/enum_codegen.py.
import type { ProbeStatus as _ProbeStatus } from './enums/status.generated'
export type ProbeStatus = _ProbeStatus
export { PROBE_STATUSES } from './enums/status.generated'

/** Raw backend issue as it appears over the wire. */
export interface ValidateIssue {
  severity: 'error' | 'warning' | 'info'
  code: string
  message: string
  artifact: string | null
}

export type MeasurementComparator = 'lt' | 'gt' | 'none'

/** Scalar reading produced by a probe. */
export interface ValidateMeasurement {
  name: string
  value: number
  unit: string
  threshold: number | null
  comparator: MeasurementComparator
  passed: boolean
}

export interface ProbeResult {
  status: ProbeStatus
  /**
   * Counters carried for legacy UI chrome — backend doesn't send them
   * directly. PASS → 1/1; FAIL → ``failed`` = error count.
   */
  total: number
  passed: number
  failed: number
  durationSec: number
  startedAt: string | null
  endedAt: string | null
  note: string | null
  /** Probe-specific scalar readings. */
  measurements: ValidateMeasurement[]
  /** Backend issues — surfaced in the Review page as a findings list. */
  issues: ValidateIssue[]
  /** Probe-level metrics (free-form, e.g. ``imu_id``, ``range_km``). */
  metrics: Record<string, unknown>
  /** Id of the last validate job that wrote into this slot. */
  jobId: string | null
}

/** Backwards-compat alias for the SuiteRunnerPage. */
export type HwSuiteResult = ProbeResult

export function freshProbeResult(): ProbeResult {
  return {
    status: 'idle',
    total: 0,
    passed: 0,
    failed: 0,
    durationSec: 0,
    startedAt: null,
    endedAt: null,
    note: null,
    measurements: [],
    issues: [],
    metrics: {},
    jobId: null,
  }
}

export const freshHwSuiteResult = freshProbeResult

export interface ValidateDraft {
  suites: Record<ProbeId, ProbeResult>
  createdAt: string | null
  lastEditedAt: string | null
  /**
   * Id of the most recent *aggregated* validate job. Used by Page 7.5
   * Review to pull the audit id and the overall verdict.
   */
  lastAggregateJobId: string | null
  /** Last overall verdict, cached so Review doesn't need to refetch. */
  lastOverallStatus: ProbeStatus | null
  /** Audit chain id stamped when the aggregate job finished. */
  lastAuditId: string | null
}

export function freshValidateDraft(): ValidateDraft {
  return {
    suites: {
      sensor_calibration: freshProbeResult(),
      actuator_latency: freshProbeResult(),
      power_budget: freshProbeResult(),
      telemetry_link: freshProbeResult(),
    },
    createdAt: null,
    lastEditedAt: null,
    lastAggregateJobId: null,
    lastOverallStatus: null,
    lastAuditId: null,
  }
}

// ── Wizard pages ────────────────────────────────────────────────────────────

export interface ValidatePageMeta {
  slug: string
  routeName: string
  number: string
  title: string
  shortLabel: string
  hint: string
  suiteId: HwSuiteId | null
  alwaysAccessible?: boolean
}

export const VALIDATE_PAGES: readonly ValidatePageMeta[] = Object.freeze([
  {
    slug: 'sensor-calibration',
    routeName: 'stage.validate.sensor-calibration',
    number: '7.1',
    title: 'Sensor calibration',
    shortLabel: 'Sensors',
    hint: 'IMU bias, accel/gyro noise floor, against the signed components.',
    suiteId: 'sensor_calibration',
    alwaysAccessible: true,
  },
  {
    slug: 'actuator-latency',
    routeName: 'stage.validate.actuator-latency',
    number: '7.2',
    title: 'Actuator latency',
    shortLabel: 'Actuators',
    hint: 'Round-trip command → encoder time per fin actuator.',
    suiteId: 'actuator_latency',
  },
  {
    slug: 'power-budget',
    routeName: 'stage.validate.power-budget',
    number: '7.3',
    title: 'Power budget',
    shortLabel: 'Power',
    hint: 'Estimated burn-time charge vs. battery capacity + 30 % margin.',
    suiteId: 'power_budget',
  },
  {
    slug: 'telemetry-link',
    routeName: 'stage.validate.telemetry-link',
    number: '7.4',
    title: 'Telemetry link',
    shortLabel: 'Link',
    hint: 'Site → target range against radio horizon (50 km stub).',
    suiteId: 'telemetry_link',
  },
  {
    slug: 'review',
    routeName: 'stage.validate.review',
    number: '7.5',
    title: 'Review & sign',
    shortLabel: 'Review',
    hint: 'Hardware probe report — saves validate.yaml + audit anchor.',
    suiteId: null,
  },
] as const)

export const VALIDATE_PAGE_BY_SLUG: Readonly<Record<string, ValidatePageMeta>> =
  Object.freeze(
    Object.fromEntries(VALIDATE_PAGES.map((p) => [p.slug, p])) as Record<
      string,
      ValidatePageMeta
    >,
  )
