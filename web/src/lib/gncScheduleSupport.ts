/**
 * SSOT for the per-controller gain-scheduling support bucket (Rule #46,
 * `MDB.yaml::supports_scheduling`). Extracted from `GncGainSchedulePanel.vue`
 * so the panel AND the run-wire builder (`useSimStore`) classify a controller
 * the same way (Rule #23 — one map, no drift).
 *
 * Buckets:
 *   - `'full'`   — the C++ runner consumes the schedule per tick AND the editor
 *                  produces a runnable gain table (lqr / three-loop / h-infinity /
 *                  smc / pid-cascade).
 *   - `'scalar'` — `set_schedule()` accepts a schedule but `compute()` still uses
 *                  scalar baselines; the tick IGNORES it
 *                  (`MOCK_DEBT.yaml::controller-scheduling-*-wire-pending`):
 *                  indi / linear-mpc / l1-adaptive.
 *   - `'none'`   — plant/architecture forbids scheduling (nonlinear-mpc /
 *                  autothrottle / passthrough).
 */
export type ScheduleSupport = 'full' | 'scalar' | 'none'

export const SCHEDULE_SUPPORT: Record<string, ScheduleSupport> = {
  lqr: 'full',
  'three-loop': 'full',
  'h-infinity': 'full',
  smc: 'full',
  'sliding-mode-control': 'full',
  pid: 'full',
  'pid-cascade': 'full',
  indi: 'scalar',
  'linear-mpc': 'scalar',
  'l1-adaptive': 'scalar',
  passthrough: 'none',
  'nonlinear-mpc': 'none',
  autothrottle: 'none',
}

/** The bucket for a backend id (`'none'` for unknown/unset — the safe default:
 *  an unrecognised controller does not get a scheduled-wire promise). */
export function scheduleSupportFor(
  backend: string | null | undefined,
): ScheduleSupport {
  if (!backend) return 'none'
  return SCHEDULE_SUPPORT[backend] ?? 'none'
}

/**
 * True only when the C++ tick body ACTUALLY consumes the schedule for this
 * controller (`'full'`). F-SCHEDENABLE: the run-wire `gain_schedule_enabled`
 * flag must be gated on this — a `'scalar'`/`'none'` controller that carries a
 * stale `gainScheduleEnabled: true` (e.g. the operator enabled a schedule on a
 * full backend, then switched) would otherwise tell the backend "scheduled"
 * while the trajectory is unaffected.
 */
export function controllerConsumesScheduleAtTick(
  backend: string | null | undefined,
): boolean {
  return scheduleSupportFor(backend) === 'full'
}
