// =============================================================================
// AUTO-GENERATED FILE — DO NOT EDIT BY HAND
// Source: shared/schemas/enums/status.yaml
// Generator: tools/enum_codegen.py
// =============================================================================
// To regenerate: `python3 tools/enum_codegen.py`
// CI enforces: `python3 tools/enum_codegen.py --check` (exits 1 on drift)
// =============================================================================


/** Final verdict of a single simulation run. */
export const RUN_STATUSES = [
  'idle',
  'running',
  'pass',
  'fail',
  'cancelled',
] as const
export type RunStatus = typeof RUN_STATUSES[number]

export const RUNSTATUS_META: Readonly<Record<RunStatus, { id: RunStatus; description: string }>> = {
  idle: { id: 'idle', description: 'No run launched yet.' },
  running: { id: 'running', description: 'Simulation in progress.' },
  pass: { id: 'pass', description: 'Run completed and met all KPIs.' },
  fail: { id: 'fail', description: 'Run completed but at least one KPI was violated.' },
  cancelled: { id: 'cancelled', description: 'Run cancelled by operator or watchdog.' },
}

/** Status of an individual validate-probe run. */
export const PROBE_STATUSES = [
  'idle',
  'running',
  'pass',
  'fail',
  'skip',
  'error',
] as const
export type ProbeStatus = typeof PROBE_STATUSES[number]

/** Status of a full verify suite (collection of probes). */
export const SUITE_STATUSES = [
  'idle',
  'running',
  'pass',
  'fail',
  'skip',
  'error',
] as const
export type SuiteStatus = typeof SUITE_STATUSES[number]

/** Embedded build pipeline status. */
export const BUILD_STATUSES = [
  'idle',
  'building',
  'success',
  'failed',
] as const
export type BuildStatus = typeof BUILD_STATUSES[number]

/** Embedded firmware upload status. */
export const UPLOAD_STATUSES = [
  'idle',
  'uploading',
  'success',
  'failed',
] as const
export type UploadStatus = typeof UPLOAD_STATUSES[number]
