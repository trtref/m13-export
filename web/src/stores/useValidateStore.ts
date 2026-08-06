/**
 * Pinia store backing Stage 7 — Validate.
 *
 * Phase 14 J-14.2 swaps the legacy mock 7-suite ``startMockSuite``
 * helper for the real orchestrator at ``/api/validate/*``. The wizard
 * now drives four HW probes (sensor calibration, actuator latency,
 * power budget, telemetry link) — see ``py_glue/m13_py/server/
 * validate.py`` for the backend.
 *
 * The store mirrors the shape + flow of ``useVerifyStore`` (deliberate
 * — the two stages share their orchestrator pattern). Differences:
 *
 *  - Probes carry per-reading ``measurements`` (with ``threshold`` +
 *    ``unit``) in addition to the verify-style ``issues`` list.
 *  - Run requests forward ``vehicle_id`` and ``simulation_scenario_id`` so probes
 *    can exercise the *signed* records (skip for unsigned, fail for
 *    missing fields). Stage 7's runner page resolves those ids from
 *    the vehicle + mission stores at run time.
 */
import { defineStore } from 'pinia'
import { computed, ref, watch } from 'vue'
import type {
  ProbeId,
  ProbeResult,
  ProbeStatus,
  ValidateDraft,
  ValidateIssue,
  ValidateMeasurement,
} from '@/types/validate'
import { freshProbeResult, freshValidateDraft } from '@/types/validate'
import * as validateApi from '@/api/validate'
import { useVehicleStore } from '@/stores/useVehicleStore'
import { useSimulationScenarioStore } from '@/stores/useSimulationScenarioStore'

const STORAGE_KEY = 'jihad.validate.draft.v1'

const ALL_PROBES: readonly ProbeId[] = Object.freeze([
  'sensor_calibration',
  'actuator_latency',
  'power_budget',
  'telemetry_link',
])

/**
 * Load + migrate the persisted draft.
 *
 * Migration: pre-J-14.2 builds stored a 7-suite map keyed by
 * ``direct``/``ground``/``lab``/``e2e-latency``/``scheduler-jitter``/
 * ``thermal-stress``/``watchdog``. Those slots had no server anchor,
 * so we drop them and start fresh with the 4 real probes.
 */
function load(): ValidateDraft {
  try {
    const raw = localStorage.getItem(STORAGE_KEY)
    if (!raw) return freshValidateDraft()
    const parsed = JSON.parse(raw) as {
      createdAt?: string
      lastEditedAt?: string
      lastAggregateJobId?: string | null
      lastOverallStatus?: ProbeStatus | null
      lastAuditId?: string | null
      suites?: Record<string, Partial<ProbeResult> | undefined>
    }
    const out = freshValidateDraft()
    if (parsed.createdAt) out.createdAt = parsed.createdAt
    if (parsed.lastEditedAt) out.lastEditedAt = parsed.lastEditedAt
    if (parsed.lastAggregateJobId) out.lastAggregateJobId = parsed.lastAggregateJobId
    if (parsed.lastOverallStatus) out.lastOverallStatus = parsed.lastOverallStatus
    if (parsed.lastAuditId) out.lastAuditId = parsed.lastAuditId
    const suites = parsed.suites ?? {}
    for (const id of ALL_PROBES) {
      const s = suites[id]
      if (s) out.suites[id] = { ...freshProbeResult(), ...s }
    }
    return out
  } catch {
    return freshValidateDraft()
  }
}

/** Map a backend ``ProbeReport`` to the store's ``ProbeResult`` shape. */
function reportToResult(
  report: validateApi.ProbeReport,
  startedAt: string,
  jobId: string,
): ProbeResult {
  const status = report.status as ProbeStatus
  const issues = (report.issues as ValidateIssue[]) ?? []
  const measurements = (report.measurements as ValidateMeasurement[]) ?? []
  // Derive the count chrome from the measurements where possible — for
  // probes that report none (e.g. SKIP) fall back to a 0/0 row so the
  // existing UI doesn't divide by zero.
  const measCount = measurements.length
  const measPassed = measurements.filter((m) => m.passed).length
  const errorCount = issues.filter((i) => i.severity === 'error').length
  const total = measCount > 0 ? measCount : status === 'pass' ? 1 : 0
  const passed = measCount > 0 ? measPassed : status === 'pass' ? 1 : 0
  const failed = measCount > 0 ? measCount - measPassed : errorCount
  const now = new Date().toISOString()
  return {
    status,
    total,
    passed,
    failed,
    durationSec: Math.round((report.duration_s ?? 0) * 100) / 100,
    startedAt,
    endedAt: now,
    note: report.summary ?? null,
    measurements,
    issues,
    metrics: (report.metrics as Record<string, unknown>) ?? {},
    jobId,
  }
}

export const useValidateStore = defineStore('validate', () => {
  const draft = ref<ValidateDraft>(load())

  /** Last fetched aggregate report — used by Page 7.5 Review. */
  const lastReport = ref<validateApi.ValidateJobReport | null>(null)
  const lastError = ref<string | null>(null)
  const activeJobId = ref<string | null>(null)

  function persist() {
    try {
      localStorage.setItem(STORAGE_KEY, JSON.stringify(draft.value))
    } catch {
      /* ignore */
    }
  }

  watch(
    draft,
    (next) => {
      next.lastEditedAt = new Date().toISOString()
      persist()
    },
    { deep: true },
  )

  /**
   * Shallow-merge a partial patch into the validate draft.
   *
   * J-R7.FINDING11-SIBLING (Rule #34 sandbox philosophy) — DELIBERATELY
   * no signed-draft guard. The validate draft does NOT carry its own
   * `signed_at` field; per Rule #34 only mission + vehicle stores
   * (which carry their OWN `signed_at`) freeze on sign. Validate,
   * sim, gnc, hardware, and verify drafts all stay editable for
   * sandbox experimentation. UI surfaces that visually disable
   * controls based on an upstream sign do so as a UX cue ONLY — the
   * store layer never rejects the mutation. Mirrors the same pattern
   * documented in useSimStore.ts + useGncStore.ts (Rule #23 — one
   * sandbox contract, every non-locked store follows it).
   */
  function update(patch: Partial<ValidateDraft>): void {
    Object.assign(draft.value, patch)
  }

  function ensureCreated(): void {
    if (!draft.value.createdAt) {
      draft.value.createdAt = new Date().toISOString()
      persist()
    }
  }

  // ---------------------------------------------------------------------
  // Real-backend runners
  // ---------------------------------------------------------------------

  /** Pull the possibly-null signed vehicle and simulation-scenario ids. */
  function defaultLinkedIds(): { vehicle_id: string | null; simulation_scenario_id: string | null } {
    let vehicle_id: string | null = null
    let simulation_scenario_id: string | null = null
    try {
      vehicle_id = useVehicleStore().serverId ?? null
    } catch {
      /* store may not be active in tests */
    }
    try {
      simulation_scenario_id = useSimulationScenarioStore().serverId ?? null
    } catch {
      /* idem */
    }
    return { vehicle_id, simulation_scenario_id }
  }

  /**
   * Launch a validate job covering ``probes`` and stream updates as
   * WebSocket events arrive. Single-probe runs treat the job id as a
   * per-suite anchor; multi-probe runs additionally stamp
   * ``lastAggregateJobId`` so Page 7.5 can fetch the consolidated
   * report.
   */
  async function runProbes(
    probes: readonly ProbeId[],
    extra: validateApi.ValidateRunRequest = {},
  ): Promise<string | null> {
    lastError.value = null
    const startedAt = new Date().toISOString()

    for (const id of probes) {
      draft.value.suites[id] = {
        ...freshProbeResult(),
        status: 'running',
        startedAt,
        note: 'queued…',
      }
    }

    const linked = defaultLinkedIds()
    let created: validateApi.ValidateJobCreated
    try {
      created = await validateApi.startValidateJob({
        vehicle_id: extra.vehicle_id ?? linked.vehicle_id,
        simulation_scenario_id: extra.simulation_scenario_id ?? linked.simulation_scenario_id,
        probes: [...probes],
      })
    } catch (e) {
      lastError.value = e instanceof Error ? e.message : String(e)
      for (const id of probes) {
        draft.value.suites[id] = {
          ...freshProbeResult(),
          status: 'error',
          startedAt,
          endedAt: new Date().toISOString(),
          note: `Failed to enqueue: ${lastError.value}`,
        }
      }
      return null
    }

    activeJobId.value = created.job_id
    if (probes.length > 1) {
      draft.value.lastAggregateJobId = created.job_id
    }

    streamJob(created.job_id, startedAt).catch((err: unknown) => {
      lastError.value = err instanceof Error ? err.message : String(err)
    })
    return created.job_id
  }

  function runProbe(id: ProbeId): Promise<string | null> {
    return runProbes([id])
  }

  function runAllProbes(): Promise<string | null> {
    return runProbes(ALL_PROBES)
  }

  /**
   * Consume the WebSocket for a running job. Falls back to polling the
   * REST endpoints if the socket can't be opened (e.g. proxy-less dev
   * server). Idempotent: safe to call twice on the same job.
   */
  async function streamJob(jobId: string, startedAt: string): Promise<void> {
    let ws: WebSocket | null = null
    try {
      ws = new WebSocket(validateApi.validateJobWsUrl(jobId))
    } catch {
      ws = null
    }
    if (ws) {
      await new Promise<void>((resolve) => {
        const closeAndResolve = () => {
          try { ws?.close() } catch { /* noop */ }
          resolve()
        }
        ws!.onmessage = (ev) => {
          let msg: validateApi.ValidateEvent
          try {
            msg = JSON.parse(ev.data) as validateApi.ValidateEvent
          } catch {
            return
          }
          handleEvent(msg, startedAt, jobId)
          if (msg.type === 'done' || msg.type === 'failed') {
            closeAndResolve()
          }
        }
        ws!.onerror = () => closeAndResolve()
        ws!.onclose = () => resolve()
      })
    } else {
      const deadline = performance.now() + 120_000
      while (performance.now() < deadline) {
        await new Promise((r) => setTimeout(r, 250))
        try {
          const s = await validateApi.getValidateJob(jobId)
          if (s.status === 'done' || s.status === 'failed') {
            try {
              const r = await validateApi.getValidateReport(jobId)
              handleEvent({ type: 'done', report: r }, startedAt, jobId)
            } catch {
              handleEvent({ type: 'failed', error: s.error ?? 'unknown' }, startedAt, jobId)
            }
            return
          }
        } catch {
          /* keep polling */
        }
      }
    }
  }

  function handleEvent(
    ev: validateApi.ValidateEvent,
    startedAt: string,
    jobId: string,
  ): void {
    switch (ev.type) {
      case 'started':
        break
      case 'probe': {
        const id = ev.report.probe as ProbeId
        draft.value.suites[id] = reportToResult(ev.report, startedAt, jobId)
        break
      }
      case 'done': {
        lastReport.value = ev.report
        draft.value.lastOverallStatus = ev.report.overall_status as ProbeStatus
        draft.value.lastAuditId = ev.report.audit_id
        for (const pr of ev.report.probes) {
          const id = pr.probe as ProbeId
          draft.value.suites[id] = reportToResult(pr, startedAt, jobId)
        }
        activeJobId.value = null
        break
      }
      case 'failed':
        lastError.value = ev.error
        activeJobId.value = null
        break
    }
  }

  // ---------------------------------------------------------------------
  // Derived state
  // ---------------------------------------------------------------------

  const allPass = computed(() =>
    ALL_PROBES.every((k) => draft.value.suites[k].status === 'pass'),
  )
  const passedCount = computed(
    () => ALL_PROBES.filter((k) => draft.value.suites[k].status === 'pass').length,
  )
  const anyFail = computed(() =>
    ALL_PROBES.some((k) => {
      const s = draft.value.suites[k].status
      return s === 'fail' || s === 'error'
    }),
  )

  // ---------------------------------------------------------------------
  // Backwards-compat shim — the old SuiteRunnerPage still calls
  // ``startMockSuite``. Forward it to the real backend so we don't have
  // to touch every page in this commit.
  // ---------------------------------------------------------------------

  function startMockSuite(id: ProbeId): Promise<string | null> {
    return runProbe(id)
  }

  return {
    draft,
    update,
    ensureCreated,
    runProbe,
    runProbes,
    runAllProbes,
    startMockSuite, // legacy alias
    lastReport,
    lastError,
    activeJobId,
    allPass,
    anyFail,
    passedCount,
  }
})
