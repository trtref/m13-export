// @vitest-environment jsdom
import { defineComponent, h } from 'vue'
import { mount, type VueWrapper } from '@vue/test-utils'
import { afterEach, describe, expect, it } from 'vitest'
import { useBatchRunWebSocket } from '../useBatchRunWebSocket'
import type { BatchHarnessReport, BatchJobStatusOut } from '@/api/batch'

function failedReport(): BatchHarnessReport {
  return {
    evidence_version: 1,
    execution_source: 'core_cpp',
    seeds: 25,
    base_seed: 42,
    target: { range_m: 2600, cross_m: 0, altitude_m: 0 },
    gate: {
      cep_max_m: 15,
      success_rate_min: 0.95,
      fleet_median_cep_max_m: 5,
      fleet_worst_cep_max_m: 15,
    },
    n_rockets: 1,
    n_modes: 1,
    n_pass: 0,
    n_fail: 1,
    fleet_median_cep_90_m: 40,
    fleet_worst_cep_90_m: 40,
    fleet_median_radial_p90_m: 40,
    fleet_worst_radial_p90_m: 40,
    overall_pass: false,
    failure_reasons: ['1 cell failed'],
    wall_time_s: 1,
    cells: [{
      rocket_id: 'rocket-1',
      mode: 'BALLISTIC',
      execution_source: 'core_cpp',
      request_fingerprint_sha256: 'a'.repeat(64),
      n_runs: 25,
      n_success: 10,
      success_rate: 0.4,
      cep_50_m: 20,
      cep_90_m: 40,
      cep_99_m: 60,
      radial_miss_p50_m: 20,
      radial_miss_p90_m: 40,
      radial_miss_p99_m: 60,
      miss_max_m: 80,
      miss_mean_m: 30,
      range_bias_m: 0,
      cross_bias_m: 0,
      wall_time_s: 1,
      passed: false,
      failure_reasons: ['success-rate below gate'],
    }],
  }
}

let wrapper: VueWrapper | null = null

function mountComposable() {
  let state!: ReturnType<typeof useBatchRunWebSocket>
  wrapper = mount(defineComponent({
    setup() {
      state = useBatchRunWebSocket()
      return () => h('div')
    },
  }))
  return state
}

afterEach(() => {
  wrapper?.unmount()
  wrapper = null
})

describe('useBatchRunWebSocket durable restoration', () => {
  it('restores a completed failing report and all visible cells', () => {
    const state = mountComposable()
    const report = failedReport()
    const snapshot: BatchJobStatusOut = {
      job_id: 'fleet-failed',
      status: 'done',
      n_cells_total: 1,
      n_cells_done: 1,
      started_at: 1,
      finished_at: 2,
      error: null,
      report,
    }

    state.restoreJob(snapshot)

    expect(state.jobId.value).toBe('fleet-failed')
    expect(state.status.value).toBe('done')
    expect(state.report.value?.overall_pass).toBe(false)
    expect(state.cells.value).toEqual(report.cells)
  })

  it('fails loudly when a durable done job has no report', () => {
    const state = mountComposable()
    state.restoreJob({
      job_id: 'fleet-missing-report',
      status: 'done',
      n_cells_total: 1,
      n_cells_done: 1,
      started_at: 1,
      finished_at: 2,
      error: null,
      report: null,
    })

    expect(state.status.value).toBe('failed')
    expect(state.error.value).toContain('durable report is missing')
  })
})
