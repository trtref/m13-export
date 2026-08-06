/**
 * Live Parameter Store — Pinia cache + SSE subscriber (R3.14, J-R3.14.5).
 *
 * Single source of truth for the live tuning values in the UI. Any component
 * that needs to display a gain reads it from here; any component that wants
 * to mutate one calls `apply()` which goes through the backend (audit-first).
 *
 * Per `.windsurfrules` Rule #1 (Backend-First) + Rule #3 (Backend = Single
 * Source of Truth for DAL ≥ B):
 *
 *   - `apply()` does NOT set the local value optimistically. It awaits the
 *     server response, then updates from the returned record. (Audit-first
 *     + signature-verified mutations can't be optimistic.)
 *   - The SSE stream is the canonical notification channel. After any
 *     successful PUT from ANY client, every browser receives a
 *     `param_changed` event and updates its local copy.
 *
 * @req SR-PARAM-001 SR-PARAM-004 SR-PARAM-010
 */
import { defineStore } from 'pinia'
import { computed, ref, type Ref } from 'vue'

import {
  type HistoryEntry,
  type ParamRecord,
  type ParamStreamEvent,
  type ParamSummary,
  type RollbackResponse,
  type SetParamResponse,
  type SetParameterRequest,
  type StoreInfo,
  getParametersInfo,
  listParameters,
  listHistory as apiListHistory,
  openParametersStream,
  rollback as apiRollback,
  setParameter,
} from '@/api/parameters'

// ---------------------------------------------------------------------------
// Local projection — adapter between the wire `ParamSummary` and the UI row.
// We keep an "optimistic edit" field separately so a slider can move
// *visually* while awaiting the server response, without polluting the
// truth-of-record value.
// ---------------------------------------------------------------------------
export interface ParamRow extends ParamSummary {
  /** Value the UI is currently rendering (may temporarily differ from
   * `value` while a PUT is in flight). */
  pendingValue: number | string | boolean | number[] | null
  /** Server round-trip in flight — UI should lock the slider. */
  saving: boolean
  /** Last error surfaced by the server, if any. */
  error: string | null
}

export const useParametersStore = defineStore('parameters', () => {
  // --- Catalog state -------------------------------------------------------
  const rows: Ref<ParamRow[]> = ref([])
  const storeVersion = ref(0)
  const flightMode = ref(false)
  const loading = ref(false)
  const initError = ref<string | null>(null)
  const loaded = ref(false)

  // --- SSE state -----------------------------------------------------------
  let eventSource: EventSource | null = null
  const streamConnected = ref(false)
  const lastStreamEvent = ref<ParamStreamEvent | null>(null)

  // --- History -------------------------------------------------------------
  const history: Ref<HistoryEntry[]> = ref([])

  // --- Derived lookups -----------------------------------------------------
  const byId = computed<Map<string, ParamRow>>(() => {
    const m = new Map<string, ParamRow>()
    for (const row of rows.value) m.set(row.id, row)
    return m
  })

  function get(id: string): ParamRow | undefined {
    return byId.value.get(id)
  }

  // --- Fetch ---------------------------------------------------------------
  async function refresh(force = false): Promise<void> {
    if (loading.value) return
    if (loaded.value && !force) return
    loading.value = true
    initError.value = null
    try {
      const [info, live] = await Promise.all([
        getParametersInfo(),
        listParameters(),
      ])
      storeVersion.value = info.store_version
      flightMode.value = info.flight_mode
      rows.value = live.map((p) => ({
        ...p,
        pendingValue: p.value,
        saving: false,
        error: null,
      }))
      loaded.value = true
    } catch (err) {
      initError.value = (err as Error).message ?? String(err)
      loaded.value = false
    } finally {
      loading.value = false
    }
  }

  // --- Local helpers ------------------------------------------------------
  function _upsertFromRecord(rec: ParamRecord): void {
    const idx = rows.value.findIndex((r) => r.id === rec.id)
    if (idx === -1) {
      rows.value = [
        ...rows.value,
        {
          id: rec.id,
          kind: rec.kind,
          value: rec.value,
          version: rec.version,
          dal: rec.dal,
          reload: rec.reload,
          range: rec.range,
          unit: rec.unit,
          pendingValue: rec.value,
          saving: false,
          error: null,
        },
      ]
      return
    }
    const curr = rows.value[idx]
    rows.value[idx] = {
      ...curr,
      value: rec.value,
      pendingValue: rec.value,
      version: rec.version,
      saving: false,
      error: null,
    }
  }

  function _applyStreamEvent(ev: ParamStreamEvent): void {
    lastStreamEvent.value = ev
    switch (ev.type) {
      case 'store_version':
        if (ev.version > storeVersion.value) storeVersion.value = ev.version
        break
      case 'param_changed': {
        storeVersion.value = Math.max(storeVersion.value, ev.store_version)
        const idx = rows.value.findIndex((r) => r.id === ev.id)
        if (idx !== -1) {
          const curr = rows.value[idx]
          rows.value[idx] = {
            ...curr,
            value: ev.value,
            pendingValue: ev.value,
            version: ev.version,
            saving: false,
            error: null,
          }
        }
        break
      }
      case 'rollback':
        storeVersion.value = Math.max(storeVersion.value, ev.store_version)
        // After a rollback the local snapshot is stale — force a refresh.
        void refresh(true)
        break
    }
  }

  // --- Stream lifecycle ---------------------------------------------------
  function subscribeStream(): void {
    if (eventSource) return
    eventSource = openParametersStream(
      (ev) => {
        streamConnected.value = true
        _applyStreamEvent(ev)
      },
      () => {
        // EventSource retries on its own; just mirror the status flag.
        streamConnected.value = false
      },
    )
  }

  function unsubscribeStream(): void {
    if (!eventSource) return
    eventSource.close()
    eventSource = null
    streamConnected.value = false
  }

  // --- Mutations ----------------------------------------------------------
  /**
   * Set the pending (visual) value for a row without touching the server.
   * Used by sliders that update on `input` at 60 Hz — the actual PUT only
   * fires on `change` (commit on release). Never modifies `value`.
   */
  function stagePending(id: string, pending: number | string | boolean | number[]): void {
    const idx = rows.value.findIndex((r) => r.id === id)
    if (idx === -1) return
    rows.value[idx] = {
      ...rows.value[idx],
      pendingValue: pending,
      error: null,
    }
  }

  /**
   * Send a signed PUT to the backend. The caller must have already obtained
   * the Ed25519 signature over the canonical record bytes — signing
   * happens server-side in dev (shared audit key), but a real flight
   * deployment signs in a hardened signing box and passes the base64 here.
   */
  async function apply(
    id: string,
    req: SetParameterRequest,
  ): Promise<SetParamResponse> {
    const idx = rows.value.findIndex((r) => r.id === id)
    if (idx !== -1) {
      rows.value[idx] = { ...rows.value[idx], saving: true, error: null }
    }
    try {
      const resp = await setParameter(id, req)
      _upsertFromRecord(resp.record)
      storeVersion.value = Math.max(storeVersion.value, resp.store_version)
      return resp
    } catch (err) {
      const msg =
        (err as { response?: { data?: { detail?: string } }; message?: string })
          .response?.data?.detail ??
        (err as Error).message ??
        String(err)
      if (idx !== -1) {
        rows.value[idx] = {
          ...rows.value[idx],
          saving: false,
          pendingValue: rows.value[idx].value,  // revert to truth
          error: msg,
        }
      }
      throw err
    }
  }

  /**
   * Revert a row's pending edit without talking to the server.
   * (Used by "cancel" button on the slider row.)
   */
  function revertPending(id: string): void {
    const idx = rows.value.findIndex((r) => r.id === id)
    if (idx === -1) return
    rows.value[idx] = {
      ...rows.value[idx],
      pendingValue: rows.value[idx].value,
      error: null,
    }
  }

  // --- History + rollback -------------------------------------------------
  async function refreshHistory(): Promise<void> {
    history.value = await apiListHistory(100)
  }

  async function rollback(
    targetVersion: number,
    reason?: string,
  ): Promise<RollbackResponse> {
    const resp = await apiRollback(targetVersion, reason)
    // Server will also broadcast a `rollback` event that triggers a refresh;
    // but we refresh here too so the caller sees fresh data immediately.
    await refresh(true)
    await refreshHistory()
    return resp
  }

  // --- Teardown helper (tests + HMR) --------------------------------------
  function _resetForTests(): void {
    unsubscribeStream()
    rows.value = []
    storeVersion.value = 0
    flightMode.value = false
    loaded.value = false
    loading.value = false
    initError.value = null
    lastStreamEvent.value = null
    history.value = []
  }

  return {
    // state
    rows,
    storeVersion,
    flightMode,
    loading,
    initError,
    loaded,
    streamConnected,
    lastStreamEvent,
    history,
    // derived
    byId,
    // ops
    refresh,
    subscribeStream,
    unsubscribeStream,
    get,
    stagePending,
    revertPending,
    apply,
    refreshHistory,
    rollback,
    _applyStreamEvent,
    _upsertFromRecord,
    _resetForTests,
  }
})

export type UseParametersStore = ReturnType<typeof useParametersStore>
export type { StoreInfo, ParamSummary, ParamRecord, HistoryEntry }
