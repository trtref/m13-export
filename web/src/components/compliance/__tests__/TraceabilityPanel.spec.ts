/**
 * Tier 1.9 — TraceabilityPanel + dashboard tab regression.
 *
 * Locks the contract that:
 *   1. The panel exists at the expected path with the canonical
 *      data-testid hooks.
 *   2. The dashboard view embeds the panel under the new
 *      `traceability` tab AND lists it in TAB_ORDER.
 *   3. The api/compliance.ts module exports the four new helpers
 *      (fetchTraceabilitySummary, fetchTraceabilityFull,
 *      traceabilityCellStatus, type TraceabilitySummary).
 *   4. traceabilityCellStatus() maps statuses correctly to the
 *      tri-state shared with AIAA + DO-178C heatmaps.
 *
 * @req SR-TRACEABILITY-001
 */
import { describe, expect, it } from 'vitest'
import { readFileSync } from 'node:fs'
import { resolve, dirname } from 'node:path'
import { fileURLToPath } from 'node:url'

import { traceabilityCellStatus } from '@/api/compliance'

const here = dirname(fileURLToPath(import.meta.url))
const panelSrc = readFileSync(
  resolve(here, '..', 'TraceabilityPanel.vue'),
  'utf8',
)
const apiSrc = readFileSync(
  resolve(here, '..', '..', '..', 'api', 'compliance.ts'),
  'utf8',
)
const dashSrc = readFileSync(
  resolve(here, '..', '..', '..', 'views', 'ComplianceDashboardView.vue'),
  'utf8',
)

describe('TraceabilityPanel — DOM contract', () => {
  it('mounts under data-testid="traceability-panel"', () => {
    expect(panelSrc).toMatch(/data-testid="traceability-panel"/)
  })

  it('exposes data-testid="traceability-kpis" for the KPI ribbon', () => {
    expect(panelSrc).toMatch(/data-testid="traceability-kpis"/)
  })

  it('exposes data-testid="traceability-heatmap" for the DAL × status grid', () => {
    expect(panelSrc).toMatch(/data-testid="traceability-heatmap"/)
  })

  it('exposes data-testid="traceability-gaps" for the top-gaps table', () => {
    expect(panelSrc).toMatch(/data-testid="traceability-gaps"/)
  })

  it('renders the orphan-refs panel only when count > 0', () => {
    expect(panelSrc).toMatch(/orphan_refs\.length > 0/)
    expect(panelSrc).toMatch(/data-testid="traceability-orphan-refs"/)
  })

  it('refresh button calls load()', () => {
    expect(panelSrc).toMatch(/@click="load"/)
  })
})

describe('api/compliance.ts — traceability surface', () => {
  it('exports fetchTraceabilitySummary + fetchTraceabilityFull', () => {
    expect(apiSrc).toMatch(/export async function fetchTraceabilitySummary/)
    expect(apiSrc).toMatch(/export async function fetchTraceabilityFull/)
  })

  it('declares TraceabilitySummary with required fields', () => {
    expect(apiSrc).toMatch(/export interface TraceabilitySummary[\s\S]*?total_srs[\s\S]*?traced_pct[\s\S]*?status_totals[\s\S]*?dal_status_grid[\s\S]*?top_gaps[\s\S]*?orphan_refs/)
  })

  it('TraceabilityStatus is a 4-element union', () => {
    expect(apiSrc).toMatch(/'traced'\s*\|\s*'test_missing'\s*\|\s*'component_missing'\s*\|\s*'orphan'/)
  })

  it('extends ComplianceTab with traceability', () => {
    // Tolerate additional standards (e.g. ``milstd882e``) slotted
    // between ``do178c`` and ``traceability`` — the contract being
    // guarded here is simply "traceability is in the union and sits
    // after do178c".
    expect(apiSrc).toMatch(
      /'aiaa'\s*\|\s*'do178c'(?:\s*\|\s*'[a-z0-9_]+')*\s*\|\s*'traceability'/,
    )
    expect(apiSrc).toMatch(/traceability:\s*'Traceability/)
  })
})

describe('traceabilityCellStatus() — tri-state mapping', () => {
  it('maps traced → closed', () => {
    expect(traceabilityCellStatus('traced')).toBe('closed')
  })
  it('maps orphan → deferred', () => {
    expect(traceabilityCellStatus('orphan')).toBe('deferred')
  })
  it('maps test_missing → partial', () => {
    expect(traceabilityCellStatus('test_missing')).toBe('partial')
  })
  it('maps component_missing → partial', () => {
    expect(traceabilityCellStatus('component_missing')).toBe('partial')
  })
})

describe('ComplianceDashboardView — traceability tab wiring', () => {
  it('imports TraceabilityPanel', () => {
    expect(dashSrc).toMatch(
      /import\s+TraceabilityPanel\s+from\s+'@\/components\/compliance\/TraceabilityPanel\.vue'/,
    )
  })

  it('lists "traceability" in TAB_ORDER', () => {
    // Same tolerance as the `ComplianceTab` union test above — the
    // order invariant we lock is "aiaa first, do178c second,
    // traceability last"; new standards are free to slot in between.
    expect(dashSrc).toMatch(
      /TAB_ORDER:\s*ComplianceTab\[\]\s*=\s*\[\s*'aiaa'\s*,\s*'do178c'(?:\s*,\s*'[a-z0-9_]+')*\s*,\s*'traceability'\s*\]/,
    )
  })

  it('renders the panel under the traceability tab', () => {
    expect(dashSrc).toMatch(/v-if="activeTab === 'traceability'"/)
    expect(dashSrc).toMatch(/<TraceabilityPanel/)
    expect(dashSrc).toMatch(/data-test="traceability-tab"/)
  })
})
