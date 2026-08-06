/**
 * R3.11.4 + R3.11.5 — GcsCompareView source-shape tests.
 *
 * Locks the consumer side of the Compare Workbench:
 *
 *   1. API client imports stay routed through @/api/gcs (no parallel
 *      fetch paths that could drift from the locked contract).
 *   2. The Paired Monte Carlo panel ships its expected testids + Vue
 *      directives (v-if gate, the v-for over columns / KPIs).
 *   3. The PDF export button + its loading guard exist.
 *   4. The local p-value formatter exists and handles ``null`` + scientific.
 *
 * Pattern matches `compliance_dashboard.spec.ts` — source-text checks
 * because `@vue/test-utils` is not installed.
 *
 * @req SR-CMP-PMC-001 SR-CMP-PMC-002 SR-CMP-PMC-003 SR-CMP-PDF-001 SR-CMP-PDF-002
 */
import { describe, expect, it } from 'vitest'
import { readFileSync } from 'node:fs'
import { resolve, dirname } from 'node:path'
import { fileURLToPath } from 'node:url'

const __filename = fileURLToPath(import.meta.url)
const __dirname = dirname(__filename)
const VIEW = resolve(__dirname, '..', 'GcsCompareView.vue')

function readView(): string {
  return readFileSync(VIEW, 'utf-8')
}

describe('GcsCompareView — API client imports (R3.11.4 + R3.11.5)', () => {
  it('imports fetchPairedMc + downloadComparisonPdf from the shared client', () => {
    const src = readView()
    expect(src).toMatch(/from '@\/api\/gcs'/)
    expect(src).toContain('fetchPairedMc')
    expect(src).toContain('downloadComparisonPdf')
    expect(src).toContain('fetchComparison')
  })

  it('imports the PairedMcReport type for type-safe state', () => {
    const src = readView()
    expect(src).toContain('PairedMcReport')
  })
})

describe('GcsCompareView — PDF export button (R3.11.5)', () => {
  it('exposes the canonical testid for the export button', () => {
    expect(readView()).toContain('data-testid="compare-export-pdf-btn"')
  })

  it('wires the click handler to exportPdf', () => {
    const src = readView()
    expect(src).toMatch(/@click="exportPdf"/)
  })

  it('disables the button while a download is in flight', () => {
    const src = readView()
    expect(src).toMatch(/:disabled="pdfLoading \|\| !report"/)
  })

  it('declares exportPdf using downloadComparisonPdf + a Blob download', () => {
    const src = readView()
    expect(src).toMatch(/async function exportPdf\(/)
    expect(src).toContain('downloadComparisonPdf')
    expect(src).toContain('URL.createObjectURL')
    expect(src).toContain('a.download = filename')
  })
})

describe('GcsCompareView — Paired Monte Carlo panel (R3.11.4)', () => {
  const src = readView()

  it('renders the panel only when ≥ 4 flights are compared', () => {
    expect(src).toMatch(/v-if="report\.columns\.length >= 4"/)
  })

  it('carries the canonical panel testid', () => {
    expect(src).toContain('data-testid="paired-mc-panel"')
  })

  it('exposes auto-split + compute buttons via testids', () => {
    expect(src).toContain('data-testid="paired-mc-suggest-btn"')
    expect(src).toContain('data-testid="paired-mc-compute-btn"')
  })

  it('disables compute until the split is valid', () => {
    expect(src).toMatch(/:disabled="!pairedSplitValid \|\| pairedLoading"/)
  })

  it('renders one group-assignment chip per column', () => {
    expect(src).toMatch(/v-for="col in report\.columns"/)
    expect(src).toMatch(/`paired-mc-chip-\$\{col\.flightId\}`/)
    expect(src).toMatch(/@click="cyclePairedGroup\(col\.flightId\)"/)
  })

  it('only renders the results table when pairedReport is non-null', () => {
    // The wrapping div with `v-if="pairedReport"` ensures we don't render
    // an empty table when the operator hasn't computed yet.
    expect(src).toMatch(/v-if="pairedReport"/)
    expect(src).toContain('data-testid="paired-mc-results"')
    expect(src).toContain('data-testid="paired-mc-table"')
  })

  it('renders one results row per KPI with a stable testid prefix', () => {
    expect(src).toMatch(/v-for="kpi in pairedReport\.kpis"/)
    expect(src).toMatch(/`paired-mc-row-\$\{kpi\.key\}`/)
  })

  it('surfaces backend warnings', () => {
    expect(src).toMatch(/v-for="warning in pairedReport\.warnings"/)
    expect(src).toContain('data-testid="paired-mc-warning"')
  })

  it('shows the split-validity hint while the split is unbalanced', () => {
    expect(src).toMatch(/v-if="!pairedSplitValid"/)
    expect(src).toContain('data-testid="paired-mc-split-hint"')
  })
})

describe('GcsCompareView — local helpers (R3.11.4)', () => {
  const src = readView()

  it('declares the cycle helper that rotates A → B → null', () => {
    expect(src).toMatch(/function cyclePairedGroup\(/)
    // A → B → null rotation locked in source so the UX is unambiguous.
    expect(src).toMatch(
      /cur === null \? 'A' : cur === 'A' \? 'B' : null/,
    )
  })

  it('declares the auto-split helper with first-half / second-half logic', () => {
    expect(src).toMatch(/function suggestPairedSplit\(/)
    expect(src).toMatch(/const half = Math\.floor\(cols\.length \/ 2\)/)
  })

  it('declares formatPValue with scientific + truncation rules', () => {
    expect(src).toMatch(/function formatPValue\(/)
    expect(src).toContain("'<1e-4'")
    expect(src).toContain('toExponential(1)')
    expect(src).toContain('toFixed(3)')
  })

  it('enforces ≥ 2 pairs on each side + length parity in pairedSplitValid', () => {
    expect(src).toMatch(/groupAIds\.value\.length >= 2/)
    expect(src).toMatch(
      /groupAIds\.value\.length === groupBIds\.value\.length/,
    )
    expect(src).toMatch(/groupAIds\.value\.length <= 50/)
  })

  it('resets the paired state whenever a new comparison loads', () => {
    expect(src).toContain('pairedAssignment.value = {}')
    expect(src).toContain('pairedReport.value = null')
  })
})
