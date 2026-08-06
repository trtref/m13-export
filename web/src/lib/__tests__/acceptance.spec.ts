// SPDX-License-Identifier: Apache-2.0
//
// J-R7.71-ACCEPT — Unit guard for the shared Rule #17 acceptance helpers.
//
// `@/lib/acceptance` is the single source of truth for the 8 Jackson §VII
// metric rows + gate thresholds, consumed by BOTH the Stage 4.6 Compare table
// and the Stage 4.5 single-run AcceptanceReportPanel (Rule #23). This locks:
//   1. exactly 8 canonical rows in Jackson Table-1 order;
//   2. the gate thresholds (overshoot ≤30, SS ≤5, cross ≤10, GM ≥6, PM ≥30);
//   3. the verdict logic (gte / lte / informational / missing-value);
//   4. value pluck returns null for missing report / non-finite (Rule #36).
//
// @req SR-DSN-ACCEPT-001 Rule #17 Rule #23 Rule #36
import { describe, expect, it } from 'vitest'
import type { AcceptanceReport } from '@/api/sim'
import {
  ACCEPTANCE_METRIC_ROWS,
  acceptanceGateLabel,
  acceptanceMetricValue,
  acceptanceMetricVerdict,
  formatAcceptanceValue,
  GM_UNBOUNDED_SENTINEL_THRESHOLD,
} from '@/lib/acceptance'

/** A nominal three-loop report that passes every Jackson §VII gate. */
function passingReport(): AcceptanceReport {
  return {
    command_kind: 'normal_accel',
    rise_time_s: 0.46,
    settling_time_s: 1.1,
    overshoot_pct: 13.1,
    steady_state_error_pct: 0.4,
    cross_coupling_pct: 0,
    gain_margin_db: 9.6,
    phase_margin_deg: 50,
    command_to_motion_lag_ms: 7,
  }
}

describe('ACCEPTANCE_METRIC_ROWS — the 8 project acceptance rows', () => {
  it('declares exactly 8 rows in Table-1 order', () => {
    expect(ACCEPTANCE_METRIC_ROWS).toHaveLength(8)
    expect(ACCEPTANCE_METRIC_ROWS.map((r) => r.key)).toEqual([
      'rise_time_s',
      'settling_time_s',
      'overshoot_pct',
      'steady_state_error_pct',
      'cross_coupling_pct',
      'gain_margin_db',
      'phase_margin_deg',
      'command_to_motion_lag_ms',
    ])
  })

  it('binds the Jackson §VII hard gates (Rule #17 thresholds)', () => {
    const byKey = Object.fromEntries(ACCEPTANCE_METRIC_ROWS.map((r) => [r.key, r.gate]))
    expect(byKey.overshoot_pct).toEqual({ op: 'lte', limit: 30 })
    expect(byKey.steady_state_error_pct).toEqual({ op: 'lte', limit: 5 })
    expect(byKey.cross_coupling_pct).toEqual({ op: 'lte', limit: 10 })
    expect(byKey.gain_margin_db).toEqual({ op: 'gte', limit: 6 })
    expect(byKey.phase_margin_deg).toEqual({ op: 'gte', limit: 30 })
  })

  it('leaves rise / settling / lag informational (no fixed bound)', () => {
    const byKey = Object.fromEntries(ACCEPTANCE_METRIC_ROWS.map((r) => [r.key, r.gate]))
    expect(byKey.rise_time_s).toBeUndefined()
    expect(byKey.settling_time_s).toBeUndefined()
    expect(byKey.command_to_motion_lag_ms).toBeUndefined()
  })
})

describe('acceptanceMetricVerdict — pass/fail vs the gate', () => {
  it('passes a ≥ gate at and above the limit, fails below', () => {
    const gm = { op: 'gte' as const, limit: 6 }
    expect(acceptanceMetricVerdict(9.6, gm)).toBe('pass')
    expect(acceptanceMetricVerdict(6, gm)).toBe('pass')
    expect(acceptanceMetricVerdict(4, gm)).toBe('fail')
  })

  it('passes a ≤ gate at and below the limit, fails above', () => {
    const os = { op: 'lte' as const, limit: 30 }
    expect(acceptanceMetricVerdict(13.1, os)).toBe('pass')
    expect(acceptanceMetricVerdict(30, os)).toBe('pass')
    expect(acceptanceMetricVerdict(42, os)).toBe('fail')
  })

  it('returns none for informational metrics + missing values (Rule #36)', () => {
    expect(acceptanceMetricVerdict(0.46, undefined)).toBe('none')
    expect(acceptanceMetricVerdict(null, { op: 'gte', limit: 6 })).toBe('none')
  })
})

describe('acceptanceMetricValue — pluck (Rule #36 honest null)', () => {
  it('reads a finite metric off the report', () => {
    expect(acceptanceMetricValue(passingReport(), 'gain_margin_db')).toBe(9.6)
  })

  it('returns null for a missing report (legacy / non-three-loop run)', () => {
    expect(acceptanceMetricValue(null, 'gain_margin_db')).toBeNull()
    expect(acceptanceMetricValue(undefined, 'rise_time_s')).toBeNull()
  })

  it('returns null for a non-finite value, never a silent 0', () => {
    const bad = { ...passingReport(), gain_margin_db: Number.NaN }
    expect(acceptanceMetricValue(bad, 'gain_margin_db')).toBeNull()
  })
})

describe('acceptanceGateLabel — compact annotation', () => {
  it('renders ≥/≤ with the limit, empty for informational rows', () => {
    expect(acceptanceGateLabel({ op: 'gte', limit: 6 })).toBe('≥6')
    expect(acceptanceGateLabel({ op: 'lte', limit: 30 })).toBe('≤30')
    expect(acceptanceGateLabel(undefined)).toBe('')
  })
})

describe('formatAcceptanceValue — §E.1 unbounded-GM sentinel (J-MARGINS-MIGRATE)', () => {
  it('renders ∞ for the 1e308 wire sentinel (no -180° crossover)', () => {
    expect(formatAcceptanceValue(1e308, 1)).toBe('∞')
    expect(formatAcceptanceValue(GM_UNBOUNDED_SENTINEL_THRESHOLD, 1)).toBe('∞')
  })

  it('formats ordinary finite values with the row digits', () => {
    expect(formatAcceptanceValue(9.649, 1)).toBe('9.6')
    expect(formatAcceptanceValue(50, 1)).toBe('50.0')
  })

  it('sentinel still PASSES the GM ≥ 6 dB gate (unbounded margin is a pass)', () => {
    expect(acceptanceMetricVerdict(1e308, { op: 'gte', limit: 6 })).toBe('pass')
  })
})
