/**
 * Vitest unit tests for the /api/runs/batch client.
 *
 * Phase 11 J-11.5.4 — Fleet acceptance dashboard. The WebSocket helper
 * is exercised in a separate spec for the composable; here we cover the
 * REST surface only.
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { api } from '../client'
import {
  postBatchRun,
  getBatchJob,
  listBatchJobs,
  cancelBatchJob,
  getCatalogReferenceReadiness,
  type BatchJobCreated,
  type BatchJobStatusOut,
  type BatchJobsListOut,
} from '../batch'

beforeEach(() => {
  vi.restoreAllMocks()
})

function mockGet<T>(payload: T) {
  return vi.spyOn(api, 'get').mockResolvedValue({ data: payload } as never)
}

function mockPost<T>(payload: T) {
  return vi.spyOn(api, 'post').mockResolvedValue({ data: payload } as never)
}

// ---------------------------------------------------------------------------
// REST helpers
// ---------------------------------------------------------------------------

describe('batch API client', () => {
  it('postBatchRun POSTs /runs/batch and unwraps the body', async () => {
    const fake: BatchJobCreated = {
      job_id: 'abc123',
      status: 'queued',
      n_cells_total: 4,
    }
    const spy = mockPost(fake)
    const out = await postBatchRun({
      rocket_ids: ['Qabthah1', 'rocket_canard_warhead_ZO_n'],
      modes: ['BALLISTIC'],
      seeds: 5,
      target: { range_m: 2600 },
    })
    expect(spy).toHaveBeenCalledWith('/runs/batch', expect.objectContaining({
      rocket_ids: ['Qabthah1', 'rocket_canard_warhead_ZO_n'],
      modes: ['BALLISTIC'],
      seeds: 5,
    }))
    expect(out).toStrictEqual(fake)
  })

  it('getBatchJob hits /runs/batch/{id} with no params by default', async () => {
    const fake: BatchJobStatusOut = {
      job_id: 'abc',
      status: 'done',
      n_cells_total: 1,
      n_cells_done: 1,
      started_at: 1.0,
      finished_at: 2.0,
      error: null,
      report: null,
    }
    const spy = mockGet(fake)
    const out = await getBatchJob('abc')
    expect(spy).toHaveBeenCalledWith('/runs/batch/abc', { params: {} })
    expect(out.status).toBe('done')
  })

  it('getBatchJob forwards include_report=false when requested', async () => {
    const fake: BatchJobStatusOut = {
      job_id: 'abc',
      status: 'running',
      n_cells_total: 4,
      n_cells_done: 1,
      started_at: 1.0,
      finished_at: null,
      error: null,
      report: null,
    }
    const spy = mockGet(fake)
    await getBatchJob('abc', { includeReport: false })
    expect(spy).toHaveBeenCalledWith('/runs/batch/abc', {
      params: { include_report: false },
    })
  })

  it('getBatchJob URL-encodes the job id', async () => {
    mockGet({} as BatchJobStatusOut)
    const spy = vi.spyOn(api, 'get')
    await getBatchJob('weird id/with slashes').catch(() => undefined)
    expect(spy.mock.calls[0][0]).toBe('/runs/batch/weird%20id%2Fwith%20slashes')
  })

  it('listBatchJobs unwraps the jobs array', async () => {
    const fake: BatchJobsListOut = {
      jobs: [
        {
          job_id: 'a',
          status: 'done',
          n_cells_total: 4,
          n_cells_done: 4,
          started_at: 1, finished_at: 2,
          error: null, report: null,
        },
        {
          job_id: 'b',
          status: 'running',
          n_cells_total: 6,
          n_cells_done: 3,
          started_at: 1, finished_at: null,
          error: null, report: null,
        },
      ],
    }
    mockGet(fake)
    const out = await listBatchJobs()
    expect(out.jobs).toHaveLength(2)
    expect(out.jobs[0].status).toBe('done')
    expect(out.jobs[1].n_cells_done).toBe(3)
  })

  it('preflights catalog-reference readiness without enqueueing', async () => {
    const fake = {
      eligible_rocket_ids: ['Qabthah1'],
      ineligible: [{ rocket_id: 'x', gaps: ['missing mission'] }],
    }
    const spy = mockPost(fake)
    const out = await getCatalogReferenceReadiness(['Qabthah1', 'x'])
    expect(spy).toHaveBeenCalledWith(
      '/runs/batch/catalog-reference/readiness',
      {
        rocket_ids: ['Qabthah1', 'x'],
        range_matrix_enabled: false,
        altitude_matrix_enabled: false,
      },
    )
    expect(out).toStrictEqual(fake)
  })

  it('preflights the selected optional coverage expansions', async () => {
    const spy = mockPost({ eligible_rocket_ids: ['Qabthah1'], ineligible: [] })
    await getCatalogReferenceReadiness(['Qabthah1'], {
      rangeMatrixEnabled: true,
      altitudeMatrixEnabled: true,
    })
    expect(spy).toHaveBeenCalledWith(
      '/runs/batch/catalog-reference/readiness',
      {
        rocket_ids: ['Qabthah1'],
        range_matrix_enabled: true,
        altitude_matrix_enabled: true,
      },
    )
  })

  it('requests server-side cancellation for the encoded job id', async () => {
    const fake = {
      job_id: 'a/b', status: 'running', n_cells_total: 1, n_cells_done: 0,
      started_at: 1, finished_at: null, error: null, report: null,
      cancel_requested: true,
    } as const
    const spy = mockPost(fake)
    const out = await cancelBatchJob('a/b')
    expect(spy).toHaveBeenCalledWith('/runs/batch/a%2Fb/cancel')
    expect(out.cancel_requested).toBe(true)
  })
})
