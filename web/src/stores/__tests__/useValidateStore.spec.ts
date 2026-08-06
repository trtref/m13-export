/**
 * Vitest unit tests for ``useValidateStore`` — Phase 14 J-14.2.
 *
 * Mirrors ``useVerifyStore.spec.ts``. Covers the contract Stage 7
 * relies on:
 *
 *   * Migration: pre-J-14.2 drafts that stored seven legacy suites
 *     (``direct``/``ground``/``lab``/...) load into a fresh four-probe
 *     draft with no leakage.
 *   * ``runProbes`` eagerly flips targeted probes to ``running`` for
 *     instant UI feedback before the POST roundtrip resolves.
 *   * Transport errors flip the probes to ``error`` and surface the
 *     detail in ``lastError``.
 *   * Single-probe runs do NOT stamp the aggregate job id (used by
 *     Page 7.5 to fetch the consolidated report).
 *   * The legacy ``startMockSuite`` shim still routes to the real
 *     backend so unmodified callers keep working.
 *
 * The WebSocket streaming path is exercised end-to-end via the Python
 * backend tests; here we assert the store's own state projection.
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { setActivePinia, createPinia } from 'pinia'

import { api } from '../../api/client'
import { useValidateStore } from '../useValidateStore'
import { freshProbeResult } from '../../types/validate'

function installLocalStorageShim(): void {
  const store = new Map<string, string>()
  const shim: Storage = {
    get length(): number { return store.size },
    clear: () => store.clear(),
    getItem: (k: string) => store.get(k) ?? null,
    key: (i: number) => Array.from(store.keys())[i] ?? null,
    removeItem: (k: string) => { store.delete(k) },
    setItem: (k: string, v: string) => { store.set(k, String(v)) },
  }
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  ;(globalThis as any).localStorage = shim
}

beforeEach(() => {
  vi.restoreAllMocks()
  setActivePinia(createPinia())
  installLocalStorageShim()
  localStorage.removeItem('jihad.validate.draft.v1')
})

describe('useValidateStore — draft shape + migration', () => {
  it('starts with four idle probes and no aggregate metadata', () => {
    const store = useValidateStore()
    expect(Object.keys(store.draft.suites).sort()).toEqual([
      'actuator_latency',
      'power_budget',
      'sensor_calibration',
      'telemetry_link',
    ])
    for (const s of Object.values(store.draft.suites)) {
      expect(s.status).toBe('idle')
      expect(s.measurements).toEqual([])
      expect(s.issues).toEqual([])
      expect(s.metrics).toEqual({})
    }
    expect(store.draft.lastAggregateJobId).toBeNull()
    expect(store.draft.lastOverallStatus).toBeNull()
    expect(store.draft.lastAuditId).toBeNull()
  })

  it('drops legacy 7-suite keys when loading an old draft', () => {
    const legacy = {
      createdAt: '2026-04-01T00:00:00Z',
      suites: {
        direct: { ...freshProbeResult(), status: 'pass' },
        ground: { ...freshProbeResult(), status: 'pass' },
        lab: freshProbeResult(),
        'e2e-latency': freshProbeResult(),
        'scheduler-jitter': freshProbeResult(),
        'thermal-stress': freshProbeResult(),
        watchdog: freshProbeResult(),
      },
    }
    localStorage.setItem('jihad.validate.draft.v1', JSON.stringify(legacy))

    const store = useValidateStore()
    // Old keys vanish, only the four real probes remain.
    expect(Object.keys(store.draft.suites)).toHaveLength(4)
    expect('direct' in store.draft.suites).toBe(false)
    expect('watchdog' in store.draft.suites).toBe(false)
    // The createdAt string still survives.
    expect(store.draft.createdAt).toBe('2026-04-01T00:00:00Z')
    // All real probes start fresh.
    for (const s of Object.values(store.draft.suites)) {
      expect(s.status).toBe('idle')
    }
  })

  it('preserves a partially-populated four-probe draft', () => {
    const stored = {
      createdAt: '2026-05-01T00:00:00Z',
      lastOverallStatus: 'pass',
      lastAuditId: 'audit-1',
      suites: {
        sensor_calibration: { ...freshProbeResult(), status: 'pass', durationSec: 0.4 },
        actuator_latency: freshProbeResult(),
        power_budget: freshProbeResult(),
        telemetry_link: freshProbeResult(),
      },
    }
    localStorage.setItem('jihad.validate.draft.v1', JSON.stringify(stored))

    const store = useValidateStore()
    expect(store.draft.suites.sensor_calibration.status).toBe('pass')
    expect(store.draft.suites.sensor_calibration.durationSec).toBe(0.4)
    expect(store.draft.lastOverallStatus).toBe('pass')
    expect(store.draft.lastAuditId).toBe('audit-1')
  })
})

describe('useValidateStore — runProbes backend wiring', () => {
  it('eagerly flips targeted probes to running + stamps aggregate job id', async () => {
    const post = vi.spyOn(api, 'post').mockResolvedValue({
      data: { job_id: 'job-xyz', status: 'queued', probes_total: 4 },
    } as never)

    // No WebSocket in node — make construction throw so the store
    // falls through to the polling path which we don't exercise here.
    const origWs = globalThis.WebSocket
    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    ;(globalThis as any).WebSocket = class {
      constructor() {
        throw new Error('no ws in test env')
      }
    }

    const store = useValidateStore()
    try {
      const p = store.runProbes([
        'sensor_calibration',
        'actuator_latency',
        'power_budget',
        'telemetry_link',
      ])
      // Pre-resolve the store should already display the running state.
      expect(store.draft.suites.sensor_calibration.status).toBe('running')
      expect(store.draft.suites.telemetry_link.status).toBe('running')
      const jobId = await p
      expect(jobId).toBe('job-xyz')
      expect(store.draft.lastAggregateJobId).toBe('job-xyz')
      expect(post).toHaveBeenCalledWith(
        '/validate/run',
        expect.objectContaining({
          probes: [
            'sensor_calibration',
            'actuator_latency',
            'power_budget',
            'telemetry_link',
          ],
        }),
      )
    } finally {
      ;(globalThis as any).WebSocket = origWs
    }
  })

  it('captures transport failures into lastError and flips probes to error', async () => {
    vi.spyOn(api, 'post').mockRejectedValue(new Error('network down'))
    const store = useValidateStore()

    const jobId = await store.runProbes(['sensor_calibration'])
    expect(jobId).toBeNull()
    expect(store.lastError).toContain('network down')
    expect(store.draft.suites.sensor_calibration.status).toBe('error')
    expect(store.draft.suites.sensor_calibration.note).toContain('network down')
    // No aggregate stamping on a failed enqueue.
    expect(store.draft.lastAggregateJobId).toBeNull()
  })

  it('single-probe runs leave the aggregate job id alone', async () => {
    vi.spyOn(api, 'post').mockResolvedValue({
      data: { job_id: 'solo', status: 'queued', probes_total: 1 },
    } as never)
    const origWs = globalThis.WebSocket
    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    ;(globalThis as any).WebSocket = class {
      constructor() {
        throw new Error('no ws')
      }
    }
    const store = useValidateStore()
    try {
      await store.runProbe('sensor_calibration')
      expect(store.activeJobId).toBe('solo')
      expect(store.draft.lastAggregateJobId).toBeNull()
    } finally {
      ;(globalThis as any).WebSocket = origWs
    }
  })

  it('startMockSuite shim still routes to the real backend', async () => {
    const post = vi.spyOn(api, 'post').mockResolvedValue({
      data: { job_id: 'shim-1', status: 'queued', probes_total: 1 },
    } as never)
    const origWs = globalThis.WebSocket
    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    ;(globalThis as any).WebSocket = class {
      constructor() {
        throw new Error('no ws')
      }
    }
    const store = useValidateStore()
    try {
      const jobId = await store.startMockSuite('power_budget')
      expect(jobId).toBe('shim-1')
      // The legacy alias must hit the same endpoint with one probe.
      expect(post).toHaveBeenCalledWith(
        '/validate/run',
        expect.objectContaining({ probes: ['power_budget'] }),
      )
      // Single-probe semantics — no aggregate stamping.
      expect(store.draft.lastAggregateJobId).toBeNull()
    } finally {
      ;(globalThis as any).WebSocket = origWs
    }
  })
})

describe('useValidateStore — derived state', () => {
  it('passedCount + allPass reflect status updates', () => {
    const store = useValidateStore()
    expect(store.passedCount).toBe(0)
    expect(store.allPass).toBe(false)
    store.draft.suites.sensor_calibration.status = 'pass'
    store.draft.suites.actuator_latency.status = 'pass'
    expect(store.passedCount).toBe(2)
    expect(store.allPass).toBe(false)
    store.draft.suites.power_budget.status = 'pass'
    store.draft.suites.telemetry_link.status = 'pass'
    expect(store.passedCount).toBe(4)
    expect(store.allPass).toBe(true)
  })

  it('anyFail flips when any probe reports fail or error', () => {
    const store = useValidateStore()
    expect(store.anyFail).toBe(false)
    store.draft.suites.actuator_latency.status = 'fail'
    expect(store.anyFail).toBe(true)
    store.draft.suites.actuator_latency.status = 'pass'
    store.draft.suites.power_budget.status = 'error'
    expect(store.anyFail).toBe(true)
  })
})
