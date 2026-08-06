/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
/**
 * J-R7.5.3 — Design Reviewer Studio Pinia store.
 *
 * Tracks one "job" per Stevens design tool. The backend endpoints in
 * `design_tools.py` are **synchronous** (they return the full result
 * inside the POST) so there is no SSE / WebSocket here — `status`
 * walks `queued → running → completed | failed` inside a single
 * `submit()` call and the promise resolves with the final job id.
 *
 * The `jobs` map is keyed by an opaque client-side id so the wizard can
 * fan out concurrent requests across tabs (e.g. the operator tweaks ARX
 * orders while H∞ is still running) without races on a shared slot.
 *
 * Per `AGENTS.md` Rule #1 (Backend-First) the store never fabricates
 * results — every datum comes from the FastAPI POST response.
 *
 * @req SR-DSN-STEV-G234-001 SR-DSN-STEV-G6910-001
 */
import { defineStore } from 'pinia'
import { computed, ref } from 'vue'

import {
  type ArxRequest,
  type ArxResponse,
  type BalancedTruncRequest,
  type BalancedTruncResponse,
  type DesignResponse,
  type DesignTool,
  type EigRequest,
  type EigResponse,
  type HinfRequest,
  type HinfResponse,
  type LtrRequest,
  type LtrResponse,
  type WordLengthRequest,
  type WordLengthResponse,
  analyzeWordLength,
  assignEig,
  identifyArx,
  reduceBalancedTrunc,
  recoverLtr,
  resultToJsonBlob,
  synthesizeHinf,
} from '@/api/designStudio'

export type DesignJobStatus = 'queued' | 'running' | 'completed' | 'failed'

export interface DesignJob {
  id: string
  tool: DesignTool
  status: DesignJobStatus
  progress: number
  result: DesignResponse | null
  error: string | null
  startedAt: number | null
  finishedAt: number | null
}

/** Discriminated payload — keeps the per-tool request type intact at the call site. */
export type DesignRequest =
  | { tool: 'hinf'; params: HinfRequest }
  | { tool: 'ltr'; params: LtrRequest }
  | { tool: 'eig'; params: EigRequest }
  | { tool: 'word_length'; params: WordLengthRequest }
  | { tool: 'truncation'; params: BalancedTruncRequest }
  | { tool: 'arx'; params: ArxRequest }

let _idCounter = 0
function _nextJobId(tool: DesignTool): string {
  _idCounter += 1
  return `${tool}-${Date.now()}-${_idCounter}`
}

export const useDesignStudioStore = defineStore('designStudio', () => {
  // ── State ────────────────────────────────────────────────────────────
  const jobs = ref<Map<string, DesignJob>>(new Map())

  /** Last submitted job per tool — lets each tab show its own latest result without filtering. */
  const lastJobIdByTool = ref<Partial<Record<DesignTool, string>>>({})

  // ── Derived ──────────────────────────────────────────────────────────
  const allJobs = computed<DesignJob[]>(() =>
    Array.from(jobs.value.values()).sort(
      (a, b) => (b.startedAt ?? 0) - (a.startedAt ?? 0),
    ),
  )

  function lastJobFor(tool: DesignTool): DesignJob | null {
    const id = lastJobIdByTool.value[tool]
    if (!id) return null
    return jobs.value.get(id) ?? null
  }

  function jobById(id: string): DesignJob | null {
    return jobs.value.get(id) ?? null
  }

  // ── Mutations ────────────────────────────────────────────────────────
  function _create(tool: DesignTool): DesignJob {
    const id = _nextJobId(tool)
    const job: DesignJob = {
      id,
      tool,
      status: 'queued',
      progress: 0,
      result: null,
      error: null,
      startedAt: Date.now(),
      finishedAt: null,
    }
    jobs.value.set(id, job)
    lastJobIdByTool.value[tool] = id
    return job
  }

  function _markRunning(id: string): void {
    const job = jobs.value.get(id)
    if (!job) return
    job.status = 'running'
    job.progress = 50
  }

  function _markCompleted(id: string, result: DesignResponse): void {
    const job = jobs.value.get(id)
    if (!job) return
    job.status = 'completed'
    job.progress = 100
    job.result = result
    job.finishedAt = Date.now()
  }

  function _markFailed(id: string, error: string): void {
    const job = jobs.value.get(id)
    if (!job) return
    job.status = 'failed'
    job.progress = 100
    job.error = error
    job.finishedAt = Date.now()
  }

  // J-R7.13.2 sister closure (2026-06-02) — lookup-table dispatch
  // replaces the if-elif cascade pattern (AGENTS.md Rule #24
  // extensibility / Open-Closed Principle). Adding a new design tool
  // is now a 1-entry change here + 1-entry change in the DesignRequest
  // discriminated union above + the corresponding api/designStudio
  // export — no switch case to extend, no risk of forgetting a branch.
  //
  // The Record type binds Each tool kind to a closure that consumes
  // ONLY the matching params type (TS narrows via the discriminated
  // request below before dispatching), so the lookup table stays type-
  // safe in exactly the same way the original switch was.
  //
  // @req SR-DSN-STEV-G234-001 SR-DSN-STEV-G6910-001
  const _DESIGN_DISPATCH: {
    readonly [K in DesignTool]: (req: Extract<DesignRequest, { tool: K }>['params']) => Promise<DesignResponse>
  } = {
    hinf: (p) => synthesizeHinf(p) as Promise<HinfResponse>,
    ltr: (p) => recoverLtr(p) as Promise<LtrResponse>,
    eig: (p) => assignEig(p) as Promise<EigResponse>,
    word_length: (p) => analyzeWordLength(p) as Promise<WordLengthResponse>,
    truncation: (p) => reduceBalancedTrunc(p) as Promise<BalancedTruncResponse>,
    arx: (p) => identifyArx(p) as Promise<ArxResponse>,
  }

  /**
   * Fire the matching POST endpoint, track the lifecycle on the
   * created job, and resolve with the job id. The promise itself never
   * rejects — failures are captured on `job.error` so the UI can keep
   * the form interactive.
   */
  async function submit(req: DesignRequest): Promise<string> {
    const job = _create(req.tool)
    _markRunning(job.id)
    try {
      // Lookup-table dispatch (J-R7.13.2 sister closure). The cast on
      // params is safe because TS narrows the DesignRequest union by
      // `req.tool` literal before we index into _DESIGN_DISPATCH; the
      // dispatcher's Extract<...>['params'] type binds the matching
      // params type to the matching tool kind at compile time.
      const dispatch = _DESIGN_DISPATCH[req.tool]
      const result = await dispatch(req.params as never)
      _markCompleted(job.id, result)
    } catch (err) {
      const detail =
        (err as { response?: { data?: { detail?: string } } }).response?.data
          ?.detail ??
        (err instanceof Error ? err.message : String(err))
      _markFailed(job.id, detail)
    }
    return job.id
  }

  /**
   * Build a downloadable JSON blob for a completed job. The actual
   * `gain_table.bin` binary format ships in J-R7.6; for now the blob
   * is the raw server JSON so offline tools (octave / scipy) can
   * round-trip without loss.
   */
  function exportResult(jobId: string): Blob | null {
    const job = jobs.value.get(jobId)
    if (!job || !job.result) return null
    return resultToJsonBlob(job.result)
  }

  /** Test/debug helper — wipes every job. Not used in production paths. */
  function reset(): void {
    jobs.value.clear()
    lastJobIdByTool.value = {}
  }

  return {
    jobs,
    lastJobIdByTool,
    allJobs,
    lastJobFor,
    jobById,
    submit,
    exportResult,
    reset,
  }
})
