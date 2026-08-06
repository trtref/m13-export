/**
 * Shared Rule #17 acceptance-metric descriptors + verdict helpers.
 *
 * Single source of truth for the 8 project acceptance-metric rows, their hard
 * pass/fail gates, and the value/verdict pluck logic. Consumed by BOTH
 * the Stage 4.6 Compare table (`Page46Compare.vue`) and the Stage 4.5 single-
 * run review panel (`AcceptanceReportPanel.vue`) so the gate thresholds and
 * field-name bindings never drift between the two surfaces (Rule #23 — extract
 * once, no copy-paste).
 *
 * Rule #14 — `key` matches the wire field on `AcceptanceReport` verbatim.
 * Rule #17 — the 8 metric names + the gain/phase-margin gates (≥ 6 dB,
 *            ≥ 30°, common minima cited by Jackson §VII) + project-defined
 *            overshoot/SS-error/cross-coupling caps.
 * Rule #25 — every label carries its unit suffix.
 * Rule #36 — value pluck returns `null` (never a fabricated 0) for a missing
 *            sidecar / non-finite value; callers render '—'.
 *
 * @req SR-DSN-ACCEPT-001 Rule #17 Rule #23
 */
import type { AcceptanceReport } from '@/api/sim'

/** Project acceptance gate. `op`/`limit` define the pass condition. */
export interface AcceptanceMetricGate {
  op: 'lte' | 'gte'
  limit: number
}

/**
 * One acceptance-table row. `gate` absent ⇒ informational metric (rise /
 * settling / lag are "≤ per-vehicle design target", no fixed numeric bound).
 */
export interface AcceptanceMetricRow {
  key: keyof AcceptanceReport
  label: string
  /**
   * i18n catalogue key (`acceptanceMetrics.*`) for the localised row label.
   * `label` stays as the EN fallback / source-of-truth; consumers render
   * `t(i18nKey)` so the Compare table + the single-run panel share one
   * translation (Rule #23). This module stays pure (no Vue/t import).
   */
  i18nKey: string
  digits: number
  gate?: AcceptanceMetricGate
}

/**
 * The 8 project acceptance-metric rows in Python declaration order. Frozen so
 * neither consumer can mutate the shared descriptor.
 */
export const ACCEPTANCE_METRIC_ROWS: readonly AcceptanceMetricRow[] = Object.freeze([
  { key: 'rise_time_s', label: 'Rise time (s)', i18nKey: 'acceptanceMetrics.riseTime', digits: 3 },
  { key: 'settling_time_s', label: 'Settling time (s)', i18nKey: 'acceptanceMetrics.settlingTime', digits: 3 },
  { key: 'overshoot_pct', label: 'Overshoot (%)', i18nKey: 'acceptanceMetrics.overshoot', digits: 1, gate: { op: 'lte', limit: 30 } },
  { key: 'steady_state_error_pct', label: 'SS error (%)', i18nKey: 'acceptanceMetrics.ssError', digits: 2, gate: { op: 'lte', limit: 5 } },
  { key: 'cross_coupling_pct', label: 'Cross-coupling (%)', i18nKey: 'acceptanceMetrics.crossCoupling', digits: 1, gate: { op: 'lte', limit: 10 } },
  { key: 'gain_margin_db', label: 'Gain margin (dB)', i18nKey: 'acceptanceMetrics.gainMargin', digits: 1, gate: { op: 'gte', limit: 6 } },
  { key: 'phase_margin_deg', label: 'Phase margin (°)', i18nKey: 'acceptanceMetrics.phaseMargin', digits: 1, gate: { op: 'gte', limit: 30 } },
  { key: 'command_to_motion_lag_ms', label: 'Cmd→motion lag (ms)', i18nKey: 'acceptanceMetrics.cmdMotionLag', digits: 0 },
])

/** 'pass' | 'fail' for a gated finite value; 'none' otherwise. */
export type AcceptanceVerdict = 'pass' | 'fail' | 'none'

/**
 * J-MARGINS-MIGRATE §E.1 — wire sentinel threshold for an UNBOUNDED gain
 * margin (no -180° phase crossover on the linearised vehicle loop). The
 * Python side sends 1e308 (RFC 8259 JSON cannot carry +inf — same
 * convention as design_tools.py::_GM_INF_SENTINEL); anything ≥ this
 * threshold renders '∞'.
 */
export const GM_UNBOUNDED_SENTINEL_THRESHOLD = 1e300

/**
 * Format an acceptance metric value for display: '∞' for the unbounded-GM
 * sentinel, otherwise `toFixed(digits)`. Callers pass a non-null finite
 * number (pluck via `acceptanceMetricValue` first).
 */
export function formatAcceptanceValue(v: number, digits: number): string {
  return v >= GM_UNBOUNDED_SENTINEL_THRESHOLD ? '∞' : v.toFixed(digits)
}

/**
 * Pluck a metric value from a report. Returns `null` for a missing report
 * (legacy / non-three-loop run) or a non-finite value — callers render '—'
 * (Rule #36, never a silent 0).
 */
export function acceptanceMetricValue(
  report: AcceptanceReport | null | undefined,
  key: keyof AcceptanceReport,
): number | null {
  if (report == null) return null
  const v = report[key]
  return typeof v === 'number' && Number.isFinite(v) ? v : null
}

/**
 * Project pass/fail verdict for a metric cell. `'none'` for an
 * informational metric (no gate) or a missing value — never a fabricated
 * verdict (Rule #36).
 */
export function acceptanceMetricVerdict(
  value: number | null,
  gate: AcceptanceMetricGate | undefined,
): AcceptanceVerdict {
  if (!gate || value === null) return 'none'
  const ok = gate.op === 'gte' ? value >= gate.limit : value <= gate.limit
  return ok ? 'pass' : 'fail'
}

/** Compact gate annotation, e.g. "≥6" / "≤30". Empty for informational rows. */
export function acceptanceGateLabel(gate: AcceptanceMetricGate | undefined): string {
  if (!gate) return ''
  return `${gate.op === 'gte' ? '≥' : '≤'}${gate.limit}`
}
