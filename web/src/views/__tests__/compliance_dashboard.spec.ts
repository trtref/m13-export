/**
 * J-R3.10.6 — ComplianceDashboardView source-shape + API contract tests.
 *
 * The component is purely a renderer over `/api/compliance/*`; the
 * server-side test (`test_compliance_aiaa_endpoint.py`) already locks
 * the wire shape. This spec locks the *consumer* side:
 *
 *   1. The view imports the API client + helpers (no parallel fetch
 *      paths that could drift from the locked contract).
 *   2. The canonical block-name order is replicated client-side so
 *      the heatmap columns stay deterministic.
 *   3. The view ships the canonical testids that the Playwright e2e
 *      will key off.
 *   4. The pure helpers (`statusClass`, `statusSymbol`, `BLOCK_LABELS`)
 *      cover every status / block.
 *
 * Pattern matches `ablation_report_panel.spec.ts` — source-text checks
 * because `@vue/test-utils` is not installed.
 *
 * @req SR-CMP-DASH-001
 */
import { describe, expect, it } from 'vitest'
import { readFileSync } from 'node:fs'
import { resolve, dirname } from 'node:path'
import { fileURLToPath } from 'node:url'

import {
  BLOCK_LABELS,
  statusClass,
  statusSymbol,
} from '@/api/compliance'

const __filename = fileURLToPath(import.meta.url)
const __dirname = dirname(__filename)
const VIEW = resolve(__dirname, '..', 'ComplianceDashboardView.vue')
const MESSAGES = resolve(__dirname, '..', '..', 'i18n', 'messages.ts')

function readView(): string {
  return readFileSync(VIEW, 'utf-8')
}

function readMessages(): string {
  return readFileSync(MESSAGES, 'utf-8')
}

describe('ComplianceDashboardView — API client imports', () => {
  it('imports fetchAiaaSummary from the API client (not a parallel path)', () => {
    const src = readView()
    expect(src).toMatch(/from '@\/api\/compliance'/)
    expect(src).toContain('fetchAiaaSummary')
    expect(src).toContain('fetchStandardsIndex')
  })

  it('imports the shared helpers — no client-side classification', () => {
    const src = readView()
    expect(src).toContain('statusClass')
    expect(src).toContain('statusSymbol')
    expect(src).toContain('BLOCK_LABELS')
  })
})

describe('ComplianceDashboardView — canonical block order', () => {
  it('renders blocks in the AIAA-G-077 canonical order', () => {
    const src = readView()
    // The view declares BLOCK_ORDER once and uses it for both header
    // and per-row cells. Locking the literal here means a re-order
    // (which would shuffle the heatmap columns) lights up CI.
    const idx = (block: string) => src.indexOf(`'${block}'`)
    const code = idx('code_verification')
    const sol = idx('solution_verification')
    const val = idx('validation')
    const uq = idx('uncertainty_quantification')
    expect(code).toBeGreaterThan(0)
    expect(sol).toBeGreaterThan(code)
    expect(val).toBeGreaterThan(sol)
    expect(uq).toBeGreaterThan(val)
  })
})

describe('ComplianceDashboardView — Playwright testids', () => {
  const REQUIRED_TESTIDS = [
    'compliance-dashboard',
    'compliance-loading',
    'compliance-strip',
    'compliance-standards',
    'compliance-heatmap',
    'freshness',
  ] as const

  it.each(REQUIRED_TESTIDS)('ships data-test="%s"', (testid) => {
    expect(readView()).toContain(`data-test="${testid}"`)
  })

  it('emits per-rocket row testids', () => {
    // Template-driven dynamic testid of the form
    //   :data-test="`row-${rec.rocket_id}`"
    // — we lock the binding source, not a specific rocket id.
    expect(readView()).toContain(':data-test="`row-${rec.rocket_id}`"')
  })

  it('emits per-cell testids for the heatmap', () => {
    expect(readView()).toContain(
      ':data-test="`cell-${rec.rocket_id}-${block}`"',
    )
  })
})

describe('ComplianceDashboardView — render contract', () => {
  it('shows error state with retry button', () => {
    const src = readView()
    expect(src).toContain('compliance-error')
    expect(src).toMatch(/@click="load"/)
  })

  it('shows loading state separate from error state', () => {
    const src = readView()
    expect(src).toContain('compliance-loading')
    expect(src).toContain("t('compliance.loading')")
    expect(readMessages()).toContain('Loading evidence catalog')
  })

  it('renders inventory chips for all 4 harvested test suites', () => {
    const src = readView()
    // The inventoryChips computed maps to four labels — the assertion
    // here is structural, not visual, so we accept either the array
    // form or the v-for pattern.
    expect(src).toContain('cpp_test_cases')
    expect(src).toContain('py_test_cases')
    expect(src).toContain('vitest_test_cases')
    expect(src).toContain('playwright_e2e_files')
  })
})

describe('ComplianceDashboardView — helpers cover every status', () => {
  it('statusClass returns a unique class per status', () => {
    const classes = new Set([
      statusClass('closed'),
      statusClass('partial'),
      statusClass('deferred'),
    ])
    expect(classes.size).toBe(3)
  })
  it('statusSymbol returns a unique symbol per status', () => {
    const syms = new Set([
      statusSymbol('closed'),
      statusSymbol('partial'),
      statusSymbol('deferred'),
    ])
    expect(syms.size).toBe(3)
  })
  it('BLOCK_LABELS covers exactly the four canonical AIAA blocks', () => {
    expect(Object.keys(BLOCK_LABELS).sort()).toEqual([
      'code_verification',
      'solution_verification',
      'uncertainty_quantification',
      'validation',
    ])
  })
})

// ─── DO-178C tab ───────────────────────────────────────────────────────────

describe('ComplianceDashboardView — tab switcher imports', () => {
  const src = readView()

  it('imports tab + DO-178C API symbols', () => {
    expect(src).toContain('COMPLIANCE_TAB_LABELS')
    expect(src).toContain('fetchDo178cSummary')
    expect(src).toContain('do178cObjectiveStatus')
    expect(src).toContain('type ComplianceTab')
    expect(src).toContain('type Do178cSummary')
  })

  it('declares TAB_ORDER with aiaa + do178c', () => {
    expect(src).toContain("TAB_ORDER")
    expect(src).toMatch(/'aiaa',\s*'do178c'/)
  })

  it('has an activeTab ref defaulting to aiaa', () => {
    expect(src).toMatch(/activeTab\s*=\s*ref<ComplianceTab>\(['"]aiaa['"]\)/)
  })

  it('Promise.all fetches both standards + the index in parallel', () => {
    expect(src).toContain('fetchAiaaSummary()')
    expect(src).toContain('fetchDo178cSummary()')
    expect(src).toContain('fetchStandardsIndex()')
  })
})

describe('ComplianceDashboardView — DO-178C testids', () => {
  const STATIC_TESTIDS = [
    'compliance-tabs',
    'do178c-freshness',
    'do178c-dal-heatmap',
    'do178c-objectives-heatmap',
    'dal-a-reviewer-warn',
  ] as const

  it.each(STATIC_TESTIDS)('ships data-test="%s"', (testid) => {
    expect(readView()).toContain(`data-test="${testid}"`)
  })

  it('emits per-tab dynamic testids (tab-aiaa + tab-do178c)', () => {
    // Dynamic Vue binding: :data-test="`tab-${tab}`" over TAB_ORDER
    expect(readView()).toContain(':data-test="`tab-${tab}`"')
  })

  it('emits per-DAL row testids', () => {
    expect(readView()).toContain(':data-test="`dal-row-${row.dal}`"')
  })

  it('emits per-objective row testids', () => {
    expect(readView()).toContain(
      ':data-test="`obj-row-${obj.objective_id}`"',
    )
  })

  it('emits per-DAL × per-objective cell testids', () => {
    expect(readView()).toContain(
      ':data-test="`obj-cell-${obj.objective_id}-${dal}`"',
    )
  })
})

describe('ComplianceDashboardView — tab isolation', () => {
  const src = readView()

  it('AIAA content is wrapped in activeTab === aiaa guard', () => {
    expect(src).toMatch(/v-if="activeTab === 'aiaa'"/)
  })

  it('DO-178C content is wrapped in activeTab === do178c guard', () => {
    expect(src).toMatch(/v-if="activeTab === 'do178c'"/)
  })

  it('switchTab resets the expanded row', () => {
    expect(src).toMatch(/function switchTab[\s\S]*?expanded\.value\s*=\s*null/)
  })

  it('DO-178C DAL A reviewer warning text is visible', () => {
    expect(src).toContain('DAL A reviewer')
    expect(src).toContain('sign-off required')
  })
})

describe('ComplianceDashboardView — DAL + objective render contract', () => {
  const src = readView()

  it('renders the DAL rows from dal_rows[]', () => {
    expect(src).toContain('v-for="row in do178cSummary.dal_rows"')
  })

  it('renders the objective rows from objectives[]', () => {
    expect(src).toContain('v-for="obj in do178cSummary.objectives"')
  })

  it('uses the server-classified status directly for DAL cells', () => {
    expect(src).toContain('statusClass(row.classification.status)')
    expect(src).toContain('statusSymbol(row.classification.status)')
  })

  it('uses do178cObjectiveStatus to map to tri-state for objective cells', () => {
    expect(src).toContain('do178cStatus(obj.status)')
  })

  it('marks N/A objectives (not mandatory for a DAL) visually', () => {
    expect(src).toContain("'cmp-cell--na'")
    expect(src).toContain('objectiveAppliesToDal')
  })
})

// ─── MIL-STD-882E tab (J-R3.10.2) ──────────────────────────────────────────

describe('ComplianceDashboardView — MIL-STD-882E imports + loading', () => {
  const src = readView()

  it('imports the MIL-STD-882E API surface', () => {
    expect(src).toContain('fetchMilStd882eSummary')
    expect(src).toContain('milStd882eRowStatus')
    expect(src).toContain('type MilStd882eSummary')
  })

  it('Promise.all fetches MIL-STD-882E alongside the other standards', () => {
    expect(src).toContain('fetchMilStd882eSummary()')
  })

  it('declares TAB_ORDER with all five tabs in the canonical order', () => {
    expect(src).toMatch(
      /'aiaa',\s*'do178c',\s*'milstd882e',\s*'stanag4404',\s*'traceability'/,
    )
  })

  it('blocks the main template until every summary resolves', () => {
    // Loads-all-or-errors pattern — the `v-else-if` guard must include
    // every summary ref. If any standard is missing we want the retry
    // card, not a half-rendered dashboard.
    expect(src).toMatch(
      /v-else-if="aiaaSummary\s*&&\s*do178cSummary\s*&&\s*milStd882eSummary\s*&&\s*stanag4404Summary"/,
    )
  })
})

describe('ComplianceDashboardView — Environment models (J-ENV-MSIS Phase 5G)', () => {
  it('ships the environment-models evidence section on the AIAA tab', () => {
    const src = readView()
    expect(src).toContain('data-test="compliance-environment-models"')
    // Per-profile badge testid (keyed off the profile id).
    expect(src).toContain(':data-test="`env-profile-${p.id}`"')
    // Reads the summary payload field the server exposes (Rule #14 —
    // no parallel fetch path).
    expect(src).toMatch(/aiaaSummary\.environment_models/)
  })

  it('badges climatology_msis distinctly from standard_isa (Rule #95)', () => {
    const src = readView()
    expect(src).toMatch(
      /physical_validation_level === 'climatology_msis'/,
    )
  })

  it('i18n key environmentModels exists in EN + AR', () => {
    const msgs = readMessages()
    expect(msgs).toMatch(/environmentModels: "Environment models"/)
    expect(msgs).toMatch(/environmentModels: "نماذج البيئة"/)
  })
})

describe('ComplianceDashboardView — MIL-STD-882E testids', () => {
  const STATIC_TESTIDS = [
    'milstd882e-freshness',
    'milstd882e-severity-heatmap',
    'safety-officer-warn',
  ] as const

  it.each(STATIC_TESTIDS)('ships data-test="%s"', (testid) => {
    expect(readView()).toContain(`data-test="${testid}"`)
  })

  it('emits per-severity row testids', () => {
    expect(readView()).toContain(':data-test="`sev-row-${row.severity}`"')
  })

  it('emits per-severity cell testids', () => {
    expect(readView()).toContain(':data-test="`sev-cell-${row.severity}`"')
  })

  it('emits per-risk-level chip testids for the risk rollup', () => {
    expect(readView()).toContain(':data-test="`risk-${chip.label}`"')
  })
})

describe('ComplianceDashboardView — MIL-STD-882E tab isolation + classification', () => {
  const src = readView()

  it('MIL-STD-882E content is wrapped in activeTab === milstd882e guard', () => {
    expect(src).toMatch(/v-if="activeTab === 'milstd882e'"/)
  })

  it('uses milStd882eRowStatus to map extended severity statuses to tri-state', () => {
    // The server emits five possible row statuses (closed / partial /
    // deferred / deferred_milstd_safety_officer / no_hazards); the
    // view must collapse them to the same 3-colour palette via the
    // shared helper — never with a bespoke client-side if/else.
    expect(src).toContain('milStd882eRowStatus(row.status)')
  })

  it('renders severity rows from severity_rows[]', () => {
    expect(src).toContain('v-for="row in milStd882eSummary.severity_rows"')
  })

  it('surfaces the system-safety-officer sign-off caveat', () => {
    expect(src).toContain('system-safety officer')
    expect(src).toContain('sign-off required')
  })

  it('renders the conservative §4.3.5 Table V risk rollup', () => {
    expect(src).toContain('risk_rollup')
    expect(src).toContain("t('compliance.riskRollup')")
    expect(readMessages()).toContain('§4.3.5 Table V')
  })
})

// ─── STANAG 4404 tab (J-R3.10.4) ───────────────────────────────────────────

describe('ComplianceDashboardView — STANAG 4404 imports + loading', () => {
  const src = readView()

  it('imports the STANAG 4404 API surface', () => {
    expect(src).toContain('fetchStanag4404Summary')
    expect(src).toContain('stanag4404CellStatus')
    expect(src).toContain('STANAG4404_FAMILY_LABELS')
    expect(src).toContain('type Stanag4404Summary')
  })

  it('Promise.all fetches STANAG 4404 alongside the other standards', () => {
    expect(src).toContain('fetchStanag4404Summary()')
  })
})

describe('ComplianceDashboardView — STANAG 4404 testids', () => {
  const STATIC_TESTIDS = [
    'stanag4404-strip',
    'stanag4404-freshness',
    'stanag4404-family-heatmap',
    'stanag4404-rule-heatmap',
    'nato-restricted-warn',
  ] as const

  it.each(STATIC_TESTIDS)('ships data-test="%s"', (testid) => {
    expect(readView()).toContain(`data-test="${testid}"`)
  })

  it('emits per-family chip testids', () => {
    expect(readView()).toContain(':data-test="`stanag-fam-${chip.label}`"')
  })

  it('emits per-family row testids', () => {
    expect(readView()).toContain(
      ':data-test="`stanag-fam-row-${row.family}`"',
    )
  })

  it('emits per-rule row testids', () => {
    expect(readView()).toContain(':data-test="`stanag-rule-row-${row.id}`"')
  })

  it('emits per-rule compliance cell testids', () => {
    expect(readView()).toContain(
      ':data-test="`stanag-rule-status-${row.id}`"',
    )
  })

  it('emits per-rule expanded-detail testids', () => {
    expect(readView()).toContain(
      ':data-test="`stanag-rule-detail-${row.id}`"',
    )
  })
})

describe('ComplianceDashboardView — STANAG 4404 tab isolation + classification', () => {
  const src = readView()

  it('STANAG 4404 content is wrapped in activeTab === stanag4404 guard', () => {
    expect(src).toMatch(/v-if="activeTab === 'stanag4404'"/)
  })

  it('uses stanag4404CellStatus to map compliance status to tri-state', () => {
    expect(src).toContain('stanag4404CellStatus(row.compliance)')
  })

  it('surfaces the NATO restricted-distribution caveat', () => {
    expect(src).toContain('NATO-restricted')
    expect(src).toContain('rule text')
  })

  it('renders the per-family rollup with status counts', () => {
    expect(src).toContain('v-for="row in stanag4404Summary.family_rows"')
    expect(src).toContain('status_counts.closed')
    expect(src).toContain('status_counts.partial')
    expect(src).toContain('status_counts.deferred')
  })

  it('renders the per-rule heatmap with compliance status', () => {
    expect(src).toContain('v-for="row in stanag4404Summary.rule_records"')
  })

  it('renders coverage chips (SR pairs / with code / with test)', () => {
    expect(src).toContain('stanag4404CoverageChips')
  })
})
