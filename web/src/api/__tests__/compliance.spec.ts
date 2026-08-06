/**
 * J-R3.10.6 — Compliance API client contract tests.
 *
 * Locks the wire contract of `/api/compliance/*` from the TS side so a
 * server-side rename surfaces in CI rather than as a broken heatmap.
 *
 * @req SR-CMP-DASH-001
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { api } from '../client'
import {
  BLOCK_LABELS,
  COMPLIANCE_TAB_LABELS,
  STANAG4404_FAMILY_LABELS,
  do178cObjectiveStatus,
  fetchAiaaSummary,
  fetchDo178cSummary,
  fetchMilStd882eSummary,
  fetchStanag4404Summary,
  fetchStandardsIndex,
  milStd882eRowStatus,
  stanag4404CellStatus,
  statusClass,
  statusSymbol,
  type ComplianceAiaaSummary,
  type ComplianceBlockStatus,
  type ComplianceStandardsIndex,
  type ComplianceTab,
  type Do178cObjectiveStatus,
  type Do178cSummary,
  type MilStd882eRowStatus,
  type MilStd882eSummary,
  type Stanag4404Compliance,
  type Stanag4404Summary,
} from '../compliance'

beforeEach(() => {
  vi.restoreAllMocks()
})

function _emptySummary(): ComplianceAiaaSummary {
  return {
    standard: 'AIAA G-077-1998',
    standard_title: 'V&V Guide',
    fleet_count: 0,
    block_names: [
      'code_verification',
      'solution_verification',
      'validation',
      'uncertainty_quantification',
    ],
    block_status_totals: { closed: 0, partial: 0, deferred: 0 },
    global_inventory: {
      cpp_test_files: 0,
      cpp_test_cases: 0,
      py_test_files: 0,
      py_test_cases: 0,
      vitest_spec_files: 0,
      vitest_test_cases: 0,
      playwright_e2e_files: 0,
    },
    freshness: { generated_utc: null, age_days: null, stale: false },
    rule_1_audit_status: '',
    summaries: [],
  }
}

function _emptyIndex(): ComplianceStandardsIndex {
  return { available: [], pending: [] }
}

describe('fetchAiaaSummary — wire contract', () => {
  it('hits /compliance/aiaa_g077/summary', async () => {
    const spy = vi
      .spyOn(api, 'get')
      .mockResolvedValue({ data: _emptySummary() } as never)
    await fetchAiaaSummary()
    expect(spy).toHaveBeenCalledWith('/compliance/aiaa_g077/summary')
  })

  it('returns the parsed summary as-is', async () => {
    const fake = _emptySummary()
    fake.fleet_count = 3
    vi.spyOn(api, 'get').mockResolvedValue({ data: fake } as never)
    const got = await fetchAiaaSummary()
    expect(got.fleet_count).toBe(3)
  })
})

describe('fetchStandardsIndex — wire contract', () => {
  it('hits /compliance/standards', async () => {
    const spy = vi
      .spyOn(api, 'get')
      .mockResolvedValue({ data: _emptyIndex() } as never)
    await fetchStandardsIndex()
    expect(spy).toHaveBeenCalledWith('/compliance/standards')
  })
})

describe('statusClass — exhaustive mapping', () => {
  const cases: Array<[ComplianceBlockStatus, string]> = [
    ['closed', 'cmp-cell--closed'],
    ['partial', 'cmp-cell--partial'],
    ['deferred', 'cmp-cell--deferred'],
  ]
  it.each(cases)('maps %s → %s', (status, expected) => {
    expect(statusClass(status)).toBe(expected)
  })
})

describe('statusSymbol — exhaustive mapping', () => {
  it('returns a non-empty symbol for every status', () => {
    for (const s of ['closed', 'partial', 'deferred'] as const) {
      expect(statusSymbol(s).length).toBeGreaterThan(0)
    }
  })
})

describe('BLOCK_LABELS — canonical 4 keys', () => {
  it('covers all four AIAA-G-077 evidence blocks', () => {
    expect(Object.keys(BLOCK_LABELS).sort()).toEqual([
      'code_verification',
      'solution_verification',
      'uncertainty_quantification',
      'validation',
    ])
  })
  it('every label is a non-empty string', () => {
    for (const label of Object.values(BLOCK_LABELS)) {
      expect(label.length).toBeGreaterThan(0)
    }
  })
})

// ─── DO-178C client contract ────────────────────────────────────────────────

function _emptyDo178cSummary(): Do178cSummary {
  return {
    standard: 'RTCA DO-178C',
    standard_title: 'SW Cert',
    sr_count_total: 0,
    dal_order: ['A', 'B', 'C', 'D'],
    dal_rows: [],
    dal_status_totals: { closed: 0, partial: 0, deferred: 0 },
    objectives: [],
    objective_status_totals: {},
    objective_rollup_by_dal: {
      A: { closed: 0, partial: 0, deferred_dal_a_reviewer: 0 },
      B: { closed: 0, partial: 0, deferred_dal_a_reviewer: 0 },
      C: { closed: 0, partial: 0, deferred_dal_a_reviewer: 0 },
      D: { closed: 0, partial: 0, deferred_dal_a_reviewer: 0 },
    },
    inherited_test_inventory: {},
    freshness: { generated_utc: null, age_days: null, stale: false },
    rule_1_audit_status: '',
    dependencies: {},
  }
}

describe('fetchDo178cSummary — wire contract', () => {
  it('hits /compliance/do178c/summary', async () => {
    const spy = vi
      .spyOn(api, 'get')
      .mockResolvedValue({ data: _emptyDo178cSummary() } as never)
    await fetchDo178cSummary()
    expect(spy).toHaveBeenCalledWith('/compliance/do178c/summary')
  })

  it('returns the parsed summary as-is', async () => {
    const fake = _emptyDo178cSummary()
    fake.sr_count_total = 387
    vi.spyOn(api, 'get').mockResolvedValue({ data: fake } as never)
    const got = await fetchDo178cSummary()
    expect(got.sr_count_total).toBe(387)
  })
})

describe('do178cObjectiveStatus — maps to tri-state', () => {
  const cases: Array<[Do178cObjectiveStatus, ComplianceBlockStatus]> = [
    ['closed', 'closed'],
    ['partial', 'partial'],
    ['deferred_dal_a_reviewer', 'deferred'],
  ]
  it.each(cases)('%s → %s', (status, expected) => {
    expect(do178cObjectiveStatus(status)).toBe(expected)
  })
})

describe('COMPLIANCE_TAB_LABELS — five tabs today', () => {
  it('covers every tab identifier in the union', () => {
    const tabs: ComplianceTab[] = [
      'aiaa',
      'do178c',
      'milstd882e',
      'stanag4404',
      'traceability',
    ]
    for (const tab of tabs) {
      expect(COMPLIANCE_TAB_LABELS[tab]).toBeTruthy()
    }
  })
  it('maps aiaa → AIAA G-077', () => {
    expect(COMPLIANCE_TAB_LABELS.aiaa).toContain('AIAA')
  })
  it('maps do178c → DO-178C', () => {
    expect(COMPLIANCE_TAB_LABELS.do178c).toContain('DO-178C')
  })
  it('maps milstd882e → MIL-STD-882E', () => {
    expect(COMPLIANCE_TAB_LABELS.milstd882e).toContain('MIL-STD-882E')
  })
  it('maps stanag4404 → STANAG-4404 (R3.10.4)', () => {
    expect(COMPLIANCE_TAB_LABELS.stanag4404).toContain('STANAG')
  })
  it('maps traceability → Traceability', () => {
    expect(COMPLIANCE_TAB_LABELS.traceability).toContain('Traceability')
  })
})

// ─── MIL-STD-882E client contract (J-R3.10.2) ──────────────────────────────

function _emptyMilStd882eSummary(): MilStd882eSummary {
  return {
    standard: 'MIL-STD-882E',
    standard_title: 'System Safety',
    hazard_count_total: 0,
    severity_order: ['I', 'II', 'III', 'IV'],
    severity_rows: [],
    severity_status_totals: {},
    risk_rollup: { high: 0, serious: 0, medium: 0, low: 0 },
    inherited_test_inventory: {},
    freshness: { generated_utc: null, age_days: null, stale: false },
    dependencies: {},
  }
}

describe('fetchMilStd882eSummary — wire contract', () => {
  it('hits /compliance/milstd882e/summary', async () => {
    const spy = vi
      .spyOn(api, 'get')
      .mockResolvedValue({ data: _emptyMilStd882eSummary() } as never)
    await fetchMilStd882eSummary()
    expect(spy).toHaveBeenCalledWith('/compliance/milstd882e/summary')
  })

  it('returns the parsed summary as-is', async () => {
    const fake = _emptyMilStd882eSummary()
    fake.hazard_count_total = 44
    fake.risk_rollup = { high: 31, serious: 11, medium: 2, low: 0 }
    vi.spyOn(api, 'get').mockResolvedValue({ data: fake } as never)
    const got = await fetchMilStd882eSummary()
    expect(got.hazard_count_total).toBe(44)
    expect(got.risk_rollup.high).toBe(31)
  })
})

describe('milStd882eRowStatus — maps to tri-state', () => {
  // ``closed`` passes through; ``deferred`` passes through; every other
  // intermediate status (partial / deferred_milstd_safety_officer /
  // no_hazards) collapses to ``'partial'`` so the heatmap palette stays
  // exactly 3 colours.
  const cases: Array<[MilStd882eRowStatus, ComplianceBlockStatus]> = [
    ['closed', 'closed'],
    ['partial', 'partial'],
    ['deferred', 'deferred'],
    ['deferred_milstd_safety_officer', 'partial'],
    ['no_hazards', 'partial'],
  ]
  it.each(cases)('%s → %s', (status, expected) => {
    expect(milStd882eRowStatus(status)).toBe(expected)
  })
})

// ─── STANAG 4404 client contract (J-R3.10.4) ────────────────────────────────

function _emptyStanag4404Summary(): Stanag4404Summary {
  return {
    standard: 'STANAG-4404',
    standard_title: 'Munitions Safety',
    restricted_distribution_note: 'NATO restricted',
    rule_count_total: 0,
    family_order: ['DM', 'RT', 'FT', 'SR'],
    family_rows: [],
    status_counts: { closed: 0, partial: 0, deferred: 0, na: 0 },
    coverage_totals: {
      sr_pair_total: 0,
      sr_pair_with_code: 0,
      sr_pair_with_test: 0,
    },
    rule_records: [],
    freshness: { generated_utc: null, age_days: null, stale: false },
    dependencies: {},
  }
}

describe('fetchStanag4404Summary — wire contract', () => {
  it('hits /compliance/stanag4404/summary', async () => {
    const spy = vi
      .spyOn(api, 'get')
      .mockResolvedValue({ data: _emptyStanag4404Summary() } as never)
    await fetchStanag4404Summary()
    expect(spy).toHaveBeenCalledWith('/compliance/stanag4404/summary')
  })

  it('returns the parsed summary as-is', async () => {
    const fake = _emptyStanag4404Summary()
    fake.rule_count_total = 28
    fake.status_counts = { closed: 2, partial: 4, deferred: 22, na: 0 }
    vi.spyOn(api, 'get').mockResolvedValue({ data: fake } as never)
    const got = await fetchStanag4404Summary()
    expect(got.rule_count_total).toBe(28)
    expect(got.status_counts.closed).toBe(2)
    expect(got.status_counts.deferred).toBe(22)
  })
})

describe('stanag4404CellStatus — maps to tri-state', () => {
  // ``na`` collapses to ``'closed'`` for colour (not-applicable rows
  // need no action; flagging them red would mislead a reviewer).
  const cases: Array<[Stanag4404Compliance, ComplianceBlockStatus]> = [
    ['closed', 'closed'],
    ['partial', 'partial'],
    ['deferred', 'deferred'],
    ['na', 'closed'],
  ]
  it.each(cases)('%s → %s', (status, expected) => {
    expect(stanag4404CellStatus(status)).toBe(expected)
  })
})

describe('STANAG4404_FAMILY_LABELS — four families covered', () => {
  it('covers DM / RT / FT / SR exactly', () => {
    expect(Object.keys(STANAG4404_FAMILY_LABELS).sort()).toEqual([
      'DM',
      'FT',
      'RT',
      'SR',
    ])
  })
  it('every label is a non-empty string', () => {
    for (const label of Object.values(STANAG4404_FAMILY_LABELS)) {
      expect(label.length).toBeGreaterThan(0)
    }
  })
})
