// @vitest-environment jsdom
// SPDX-License-Identifier: Apache-2.0
//
// C5 (FleetAcceptancePage dead signing gate) — Rule #99 differential +
// Rule #31 الفِئَة 9 (handler-execution proof) for the fleet acceptance
// writer. The pre-existing `fleet_acceptance_page.spec.ts` is a
// source-text contract (it greps the .vue file). It never mounts +
// drives the WebSocket state, so it could not catch that NOBODY ever
// wrote durable Fleet status — the field
// `workflowGateValidator.isVerifyReportSignable` reads to block the
// verify sign-off unless the backend report has one unified PASS verdict.
//
// This file mounts the real page with mocked external dependencies
// (`useBatchRunWebSocket` + `fetchRockets`) and exercises the writer
// end-to-end:
//
//   1. Batch reaches `done` with N FAIL cells ⇒ the page writes an explicit
//      FAIL state and durable job identity into the verify store, and an
//      otherwise-passing verify draft flips `isVerifyReportSignable`
//      to BLOCKED (the Rule #99 differential — the ONLY input that
//      changes is the fleet count the page wrote).
//   2. A clean batch (`done`, unified PASS) ⇒ gate stays signable.
//   3. A new batch in flight (`queued`/`running`) ⇒ explicit non-PASS state
//      blocks the gate so a stale success never authorizes the next run.
//
// @req SR-VER-011 Rule #50 + Rule #99 + Rule #31 الفِئَة 9
import {
  afterAll,
  afterEach,
  beforeEach,
  describe,
  expect,
  it,
  vi,
} from 'vitest'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'

// ---------------------------------------------------------------------------
// Mock the WebSocket composable with a controllable singleton built from
// real refs (so the page's computeds react to our drives). `vi.hoisted`
// lifts the holder above the hoisted `vi.mock` factory; the factory
// populates it with refs via an async `import('vue')` (refs can't be
// created in `vi.hoisted` itself — it runs before any import).
// ---------------------------------------------------------------------------
const wsHolder = vi.hoisted(() => ({
  ws: null as any,
}))

vi.mock('@/composables/useBatchRunWebSocket', async () => {
  const { ref } = await import('vue')
  const ws = {
    jobId: ref<string | null>(null),
    status: ref<string>('disconnected'),
    nCellsTotal: ref<number>(0),
    cells: ref<any[]>([]),
    report: ref<unknown>(null),
    error: ref<string | null>(null),
    connect: vi.fn(),
    disconnect: vi.fn(),
    restoreJob: vi.fn((snapshot: BatchJobStatusOut) => {
      ws.jobId.value = snapshot.job_id
      ws.status.value = snapshot.status
      ws.nCellsTotal.value = snapshot.n_cells_total
      ws.error.value = snapshot.error
      ws.report.value = snapshot.report
      ws.cells.value = snapshot.report?.cells ?? []
    }),
  }
  wsHolder.ws = ws
  return { useBatchRunWebSocket: () => ws }
})

// Page 5.0 must display only the vehicle's catalog lineage even when the
// catalog contains other rockets.
vi.mock('@/api/rockets', () => ({
  fetchRockets: vi.fn(async () => [
    { id: 'Qabthah1', display_name: 'Qabthah' },
    { id: 'BrahMos', display_name: 'BrahMos' },
  ]),
}))

vi.mock('@/api/vehicles', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/api/vehicles')>()
  return {
    ...actual,
    // The Vehicle store loads a comparison baseline for clone lineages. Its
    // bytes are irrelevant to Page 5.0; isolate that background dependency.
    getCatalogVehicleDraftSeed: vi.fn(async () => ({})),
  }
})

import FleetAcceptancePage from '@/views/stage5/FleetAcceptancePage.vue'
import { useVerifyStore } from '@/stores/useVerifyStore'
import { useVehicleStore } from '@/stores/useVehicleStore'
import { isVerifyReportSignable } from '@/lib/workflowGateValidator'
import { freshSuiteResult } from '@/types/verify'
import { freshVehicleDraft } from '@/types/vehicle'
import { useI18n } from '@/i18n/useI18n'
import type {
  BatchCellResult,
  BatchHarnessReport,
  BatchJobStatusOut,
} from '@/api/batch'
import * as batchApi from '@/api/batch'

// ---------------------------------------------------------------------------
// Helpers
// ---------------------------------------------------------------------------

const RANGE_FRACTIONS = [0.25, 0.5, 0.75, 0.9] as const
const LAUNCH_ALTITUDES_M = [119.008, 2274.004798560012] as const
const ALTITUDE_ENVELOPE_HASH = 'b'.repeat(64)

function makeCell(
  rocketId: string,
  passed: boolean,
  rangeFraction: number,
  launchAltitudeM: number,
): BatchCellResult {
  const isLowSite = launchAltitudeM === LAUNCH_ALTITUDES_M[0]
  const envelopeMaxRangeM = isLowSite ? 4000 : 6000
  return {
    rocket_id: rocketId,
    mode: 'CATALOG_REFERENCE',
    n_runs: 50,
    n_success: passed ? 50 : 20,
    success_rate: passed ? 1.0 : 0.4,
    cep_50_m: 2.0,
    cep_90_m: passed ? 4.0 : 40.0,
    cep_99_m: passed ? 6.0 : 80.0,
    miss_max_m: passed ? 8.0 : 120.0,
    miss_mean_m: passed ? 3.0 : 50.0,
    range_bias_m: null,
    cross_bias_m: null,
    wall_time_s: 0.5,
    passed,
    failure_reasons: passed ? [] : ['cep_90_m exceeds gate'],
    execution_source: 'canonical_run_pipeline',
    request_fingerprint_sha256: 'a'.repeat(64),
    radial_miss_p50_m: 2.0,
    radial_miss_p90_m: passed ? 4.0 : 40.0,
    radial_miss_p99_m: passed ? 6.0 : 80.0,
    target_range_m: rangeFraction * envelopeMaxRangeM,
    target_cross_m: 0,
    target_altitude_m: 0,
    range_fraction: rangeFraction,
    envelope_max_range_m: envelopeMaxRangeM,
    launch_altitude_m: launchAltitudeM,
    launch_altitude_kind: 'ground_site_msl',
    launch_ground_reference_altitude_msl_m: launchAltitudeM,
    altitude_envelope_sha256: ALTITUDE_ENVELOPE_HASH,
    launch_latitude_deg: isLowSite ? 34.57611 : 15.333333,
    launch_longitude_deg: isLowSite ? -120.63222 : 44.183333,
    atmosphere_profile_id: isLowSite
      ? 'midlat_avg_solaravg'
      : 'raj_v4_bl5t1_legacy',
    launch_site_id: isLowSite ? 'vandenberg' : 'bl5',
  }
}

function makeRangeCells(
  failedFraction: number | null = null,
): BatchCellResult[] {
  return LAUNCH_ALTITUDES_M.flatMap((launchAltitude) =>
    RANGE_FRACTIONS.map((fraction) =>
      makeCell(
        'Qabthah1',
        !(
          launchAltitude === LAUNCH_ALTITUDES_M[1] &&
          fraction === failedFraction
        ),
        fraction,
        launchAltitude,
      ),
    ),
  )
}

function makeReport(
  cells: BatchCellResult[],
  overallPass: boolean,
): BatchHarnessReport {
  const ceps = cells
    .map((cell) => cell.radial_miss_p90_m ?? cell.cep_90_m)
    .filter((value): value is number => value !== null)
    .sort((a, b) => a - b)
  const middle = Math.floor(ceps.length / 2)
  const median =
    ceps.length % 2 ? ceps[middle] : (ceps[middle - 1] + ceps[middle]) / 2
  const nFail = cells.filter((cell) => !cell.passed).length
  return {
    seeds: 50,
    base_seed: 42,
    target: null,
    gate: {
      cep_max_m: 15,
      success_rate_min: 0.95,
      fleet_median_cep_max_m: 15,
      fleet_worst_cep_max_m: 15,
    },
    n_rockets: new Set(cells.map((cell) => cell.rocket_id)).size,
    n_modes: 1,
    range_matrix_enabled: true,
    altitude_matrix_enabled: true,
    n_range_scenarios: new Set(cells.map((cell) => cell.range_fraction)).size,
    n_launch_altitude_scenarios: LAUNCH_ALTITUDES_M.length,
    launch_altitudes_m: [...LAUNCH_ALTITUDES_M],
    launch_altitudes_by_rocket: {
      Qabthah1: [...LAUNCH_ALTITUDES_M],
    },
    altitude_envelope_sha256: ALTITUDE_ENVELOPE_HASH,
    n_pass: cells.length - nFail,
    n_fail: nFail,
    fleet_median_cep_90_m: median,
    fleet_worst_cep_90_m: Math.max(...ceps),
    overall_pass: overallPass,
    failure_reasons: overallPass
      ? []
      : [`${nFail} cell(s) failed CEP and/or success-rate gates`],
    wall_time_s: 1,
    cells,
    evidence_version: 5,
    execution_source: 'canonical_run_pipeline',
    fleet_median_radial_p90_m: median,
    fleet_worst_radial_p90_m: Math.max(...ceps),
  }
}

/** Seed a verify draft that passes EVERY other `isVerifyReportSignable`
 *  check, so the fleet count is the sole remaining gate input. */
function seedOtherwiseSignableDraft(
  verify: ReturnType<typeof useVerifyStore>,
): void {
  verify.draft.lastAggregateJobId = 'agg-job-1'
  verify.draft.lastOverallStatus = 'pass'
  verify.draft.lastSignedHash = 'a'.repeat(64)
  verify.draft.fleetAcceptance = {
    jobId: 'fleet-pass-before-drive',
    status: 'pass',
    failedCells: 0,
    error: null,
  }
  for (const id of [
    'property',
    'differential',
    'sentinel',
    'sanitizer',
  ] as const) {
    verify.draft.suites[id] = { ...freshSuiteResult(), status: 'pass' }
  }
}

function resetWs(): void {
  const ws = wsHolder.ws
  ws.jobId.value = null
  ws.status.value = 'disconnected'
  ws.nCellsTotal.value = 0
  ws.cells.value = []
  ws.report.value = null
  ws.error.value = null
  ws.connect.mockClear?.()
  ws.disconnect.mockClear?.()
  ws.restoreJob.mockClear?.()
}

let wrapper: VueWrapper | null = null

beforeEach(() => {
  vi.useFakeTimers()
  setActivePinia(createPinia())
  useI18n().setLocale('en')
  try {
    localStorage.clear()
  } catch {
    /* jsdom noop */
  }
  resetWs()
  // Seed identity before store construction. Mutating the live Vehicle store
  // would intentionally schedule its debounced backend persistence, which is
  // outside this page test and would leave a misleading jsdom network error.
  const seededVehicle = freshVehicleDraft()
  seededVehicle.source = 'clone'
  seededVehicle.cloneSource = 'Qabthah1'
  seededVehicle.physicsLineage = {
    kind: 'library-clone',
    representativeId: 'Qabthah1',
    recordedAt: '2026-08-01T00:00:00Z',
  }
  localStorage.setItem('jihad.vehicle.draft.v4', JSON.stringify(seededVehicle))
  const vehicle = useVehicleStore()
  expect(vehicle.draft.physicsLineage?.representativeId).toBe('Qabthah1')
  vi.spyOn(batchApi, 'getCatalogReferenceReadiness').mockResolvedValue({
    eligible_rocket_ids: ['Qabthah1'],
    ineligible: [],
  })
})

afterEach(() => {
  wrapper?.unmount()
  wrapper = null
  // Drop unrelated store-persistence debounces before restoring API spies.
  vi.clearAllTimers()
  vi.useRealTimers()
  // Some mounted async hooks settle just after Vue's flushPromises boundary.
  // Keep their API spies installed between cases so late completion cannot
  // escape to jsdom's real network; the next beforeEach resets call history.
  vi.clearAllMocks()
})

afterAll(() => {
  vi.restoreAllMocks()
})

async function mountPage(): Promise<VueWrapper> {
  const w = mount(FleetAcceptancePage, {
    global: { stubs: { CepHeatmap: true } },
  })
  await flushPromises()
  return w
}

// ---------------------------------------------------------------------------
// Tests
// ---------------------------------------------------------------------------

describe('FleetAcceptancePage — C5 fleet-acceptance gate writer', () => {
  it('writes durable Fleet FAIL on batch done and BLOCKS the verify gate', async () => {
    wrapper = await mountPage()
    const verify = useVerifyStore()
    seedOtherwiseSignableDraft(verify)
    // Sanity: with no fleet failures recorded, the draft is signable.
    expect(isVerifyReportSignable(verify.draft).ok).toBe(true)

    // Drive the selected rocket to a failed completion.
    const cells = makeRangeCells(0.9)
    wsHolder.ws.jobId.value = 'fleet-fail-1'
    wsHolder.ws.cells.value = cells
    wsHolder.ws.report.value = makeReport(cells, false)
    wsHolder.ws.status.value = 'done'
    await flushPromises()

    // The page is the writer (C5) — it must record the FAIL count…
    expect(verify.draft.fleetAcceptance).toMatchObject({
      jobId: 'fleet-fail-1',
      status: 'fail',
      failedCells: 1,
    })
    // …and that count must flip the OTHERWISE-passing gate to blocked
    // (Rule #99 differential — the only changed input is the count).
    const gate = isVerifyReportSignable(verify.draft)
    expect(gate.ok).toBe(false)
    expect(gate.reason).toContain('1 failed cell(s)')
  })

  it('writes 0 on a clean batch and leaves the gate signable', async () => {
    wrapper = await mountPage()
    const verify = useVerifyStore()
    seedOtherwiseSignableDraft(verify)

    const cells = makeRangeCells()
    wsHolder.ws.jobId.value = 'fleet-pass-1'
    wsHolder.ws.cells.value = cells
    wsHolder.ws.report.value = makeReport(cells, true)
    wsHolder.ws.status.value = 'done'
    await flushPromises()

    expect(verify.draft.fleetAcceptance).toMatchObject({
      jobId: 'fleet-pass-1',
      status: 'pass',
      failedCells: 0,
    })
    expect(isVerifyReportSignable(verify.draft).ok).toBe(true)
  })

  it('blocks while a replacement batch is queued/running', async () => {
    wrapper = await mountPage()
    const verify = useVerifyStore()
    seedOtherwiseSignableDraft(verify)

    // First batch fails → count = 1, gate blocked.
    const failedCells = makeRangeCells(0.9)
    wsHolder.ws.jobId.value = 'fleet-fail-2'
    wsHolder.ws.cells.value = failedCells
    wsHolder.ws.report.value = makeReport(failedCells, false)
    wsHolder.ws.status.value = 'done'
    await flushPromises()
    expect(verify.draft.fleetAcceptance.failedCells).toBe(1)
    expect(isVerifyReportSignable(verify.draft).ok).toBe(false)

    // Operator launches a NEW batch — the stale count must not keep
    // blocking the sign-off while the fresh run is in flight.
    wsHolder.ws.cells.value = []
    wsHolder.ws.report.value = null
    wsHolder.ws.jobId.value = 'fleet-running-2'
    wsHolder.ws.status.value = 'queued'
    await flushPromises()
    expect(verify.draft.fleetAcceptance.status).toBe('queued')
    expect(isVerifyReportSignable(verify.draft).ok).toBe(false)
  })

  it('turns Fleet execution failure into an explicit blocking error', async () => {
    wrapper = await mountPage()
    const verify = useVerifyStore()
    seedOtherwiseSignableDraft(verify)
    wsHolder.ws.jobId.value = 'fleet-error-1'
    wsHolder.ws.error.value = 'worker crashed'
    wsHolder.ws.status.value = 'failed'
    await flushPromises()
    expect(verify.draft.fleetAcceptance).toMatchObject({
      jobId: 'fleet-error-1',
      status: 'error',
      error: 'worker crashed',
    })
    expect(isVerifyReportSignable(verify.draft).ok).toBe(false)
  })

  it('shows unified FAIL when CEP is green but success-rate fails', async () => {
    wrapper = await mountPage()
    const verify = useVerifyStore()
    seedOtherwiseSignableDraft(verify)
    const cells = makeRangeCells()
    const rateFailure: BatchCellResult = {
      ...cells[cells.length - 1]!,
      n_success: 20,
      success_rate: 0.4,
      cep_90_m: 4.0,
      passed: false,
      failure_reasons: ['success_rate 0.400 < 0.950'],
    }
    wsHolder.ws.jobId.value = 'fleet-rate-fail'
    cells[cells.length - 1] = rateFailure
    wsHolder.ws.cells.value = cells
    wsHolder.ws.report.value = makeReport(cells, false)
    wsHolder.ws.status.value = 'done'
    await flushPromises()

    expect(wsHolder.ws.report.value.fleet_median_cep_90_m).toBeLessThanOrEqual(
      5,
    )
    expect(verify.draft.fleetAcceptance.status).toBe('fail')
    expect(isVerifyReportSignable(verify.draft).ok).toBe(false)
  })

  it('defaults range and altitude expansions to optional/off', async () => {
    vi.spyOn(batchApi, 'postBatchRun').mockResolvedValue({
      job_id: 'selected-rocket-job',
      status: 'queued',
      n_cells_total: 1,
    })
    wrapper = await mountPage()

    expect(wrapper.get('[data-testid="selected-rocket-id"]').text()).toBe(
      'Qabthah1',
    )
    expect(wrapper.text()).not.toContain('BrahMos')
    expect(
      (wrapper.get('[data-testid="fleet-range-matrix-toggle"]')
        .element as HTMLInputElement).checked,
    ).toBe(false)
    expect(
      (wrapper.get('[data-testid="fleet-altitude-matrix-toggle"]')
        .element as HTMLInputElement).checked,
    ).toBe(false)
    expect(wrapper.get('[data-testid="selected-rocket-range-gate"]').text())
      .toContain('1 launch condition(s) × 1 target range(s)')
    await wrapper
      .get('[data-testid="fleet-acceptance-submit"]')
      .trigger('click')
    await flushPromises()

    expect(batchApi.postBatchRun).toHaveBeenCalledWith(
      expect.objectContaining({
        rocket_ids: ['Qabthah1'],
        seeds: 50,
        range_matrix_enabled: false,
        altitude_matrix_enabled: false,
        range_fractions: undefined,
      }),
    )
    expect(wsHolder.ws.connect).toHaveBeenCalledWith('selected-rocket-job')
  })

  it('submits the ordered 2×4 matrix only after both options are enabled', async () => {
    vi.spyOn(batchApi, 'postBatchRun').mockResolvedValue({
      job_id: 'expanded-selected-rocket-job',
      status: 'queued',
      n_cells_total: 8,
    })
    wrapper = await mountPage()

    await wrapper.get('[data-testid="fleet-range-matrix-toggle"]').setValue(true)
    await flushPromises()
    await wrapper
      .get('[data-testid="fleet-altitude-matrix-toggle"]')
      .setValue(true)
    await flushPromises()
    await wrapper.get('[data-testid="fleet-acceptance-submit"]').trigger('click')
    await flushPromises()

    expect(batchApi.postBatchRun).toHaveBeenCalledWith(
      expect.objectContaining({
        rocket_ids: ['Qabthah1'],
        range_matrix_enabled: true,
        altitude_matrix_enabled: true,
        range_fractions: [0.25, 0.5, 0.75, 0.9],
      }),
    )
  })

  it('restores a durable failed Fleet report after a page reload', async () => {
    const cells = makeRangeCells(0.9)
    const report = makeReport(cells, false)
    localStorage.setItem(
      'jihad.verify.draft.v1',
      JSON.stringify({
        fleetAcceptance: {
          jobId: 'fleet-reload-fail',
          status: 'fail',
          failedCells: 1,
          error: report.failure_reasons[0],
        },
        suites: {},
      }),
    )
    vi.spyOn(batchApi, 'getBatchJob').mockResolvedValue({
      job_id: 'fleet-reload-fail',
      status: 'done',
      n_cells_total: 8,
      n_cells_done: 4,
      started_at: 1,
      finished_at: 2,
      error: null,
      report,
    })

    wrapper = await mountPage()
    const verify = useVerifyStore()

    expect(batchApi.getBatchJob).toHaveBeenCalledWith('fleet-reload-fail')
    expect(wsHolder.ws.restoreJob).toHaveBeenCalledWith(
      expect.objectContaining({ job_id: 'fleet-reload-fail', status: 'done' }),
    )
    expect(verify.draft.fleetAcceptance).toMatchObject({
      jobId: 'fleet-reload-fail',
      status: 'fail',
      failedCells: 1,
    })
    expect(
      wrapper.get('[data-testid="fleet-acceptance-verdict-reasons"]').text(),
    ).toContain('1 cell(s) failed')
  })
})
