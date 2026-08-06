/**
 * useBatchRunWebSocket — Phase 11.5 J-11.5.4.
 *
 * Vue composable wrapping ``openBatchWebSocket`` with reactive state:
 *
 *   * ``status`` mirrors the job lifecycle (queued → running → terminal)
 *   * ``cells`` accumulates ``BatchCellResult`` events as they arrive
 *   * ``report`` is populated when the ``done`` event fires
 *   * ``error``  is set when the connection drops or the job fails
 *
 * The composable is responsible for:
 *   - Lazy connect on ``connect(jobId)`` and clean disconnect via
 *     ``disconnect()`` or ``onUnmounted``.
 *   - Translating the discriminated ``BatchWsEvent`` union into mutations
 *     on the reactive state.
 *   - Survival of the late-subscriber replay path: we treat the same
 *     event types regardless of whether they arrived live or replayed.
 */
import { ref, shallowRef, onUnmounted } from 'vue'
import {
  openBatchWebSocket,
  type BatchCellResult,
  type BatchHarnessReport,
  type BatchJobStatus,
  type BatchJobStatusOut,
  type BatchWsEvent,
} from '@/api/batch'

export interface UseBatchRunWebSocketOptions {
  /** Maximum number of cells to keep in memory. Defaults to ``1024`` —
   *  big enough for any realistic fleet × mode × seed configuration. */
  maxCells?: number
}

export function useBatchRunWebSocket(
  options: UseBatchRunWebSocketOptions = {},
) {
  const maxCells = options.maxCells ?? 1024

  const jobId = ref<string | null>(null)
  const status = ref<BatchJobStatus | 'disconnected'>('disconnected')
  const nCellsTotal = ref<number>(0)
  const cells = ref<BatchCellResult[]>([])
  const report = shallowRef<BatchHarnessReport | null>(null)
  const error = ref<string | null>(null)

  let socket: WebSocket | null = null

  function _reset() {
    cells.value = []
    report.value = null
    error.value = null
    nCellsTotal.value = 0
  }

  function _handleEvent(ev: BatchWsEvent) {
    switch (ev.type) {
      case 'started':
        status.value = 'running'
        nCellsTotal.value = ev.n_cells_total
        break
      case 'cell':
        if (cells.value.length < maxCells) {
          cells.value = [...cells.value, ev.cell]
        }
        break
      case 'done':
        report.value = ev.report
        status.value = 'done'
        break
      case 'failed':
        error.value = ev.error
        status.value = 'failed'
        break
      case 'cancelled':
        status.value = 'cancelled'
        break
    }
  }

  function disconnect() {
    const current = socket
    socket = null
    if (current) {
      current.onmessage = null
      current.onerror = null
      current.onclose = null
    }
    if (current && current.readyState !== WebSocket.CLOSED) {
      try {
        current.close()
      } catch {
        /* ignore */
      }
    }
  }

  /** Restore a durable REST snapshot before deciding whether live streaming is needed. */
  function restoreJob(snapshot: BatchJobStatusOut) {
    disconnect()
    _reset()
    jobId.value = snapshot.job_id
    nCellsTotal.value = snapshot.n_cells_total
    error.value = snapshot.error
    if (snapshot.status === 'done') {
      if (snapshot.report === null) {
        error.value = `Fleet job ${snapshot.job_id} is done but its durable report is missing.`
        status.value = 'failed'
        return
      }
      report.value = snapshot.report
      cells.value = snapshot.report.cells.slice(0, maxCells)
    }
    status.value = snapshot.status
  }

  function connect(newJobId: string) {
    disconnect()
    _reset()
    jobId.value = newJobId
    status.value = 'queued'

    const ws = openBatchWebSocket(newJobId)
    socket = ws

    ws.onmessage = (msgEvent: MessageEvent) => {
      try {
        const data = JSON.parse(msgEvent.data) as BatchWsEvent
        _handleEvent(data)
      } catch (e) {
        // Malformed payload — surface as a connection error and bail.
        error.value = `bad ws payload: ${(e as Error).message}`
        status.value = 'failed'
      }
    }

    ws.onerror = () => {
      error.value = 'websocket error'
      // Don't override a terminal status — onerror often fires alongside
      // onclose with code 1006 on transient network blips.
      if (status.value === 'queued' || status.value === 'running') {
        status.value = 'failed'
      }
    }

    ws.onclose = (closeEvent: CloseEvent) => {
      // 1000 (normal) and 1001 (going away) are clean closes; 4404 is
      // our own application-level "unknown job" code.
      if (closeEvent.code === 4404) {
        error.value = closeEvent.reason || 'unknown job_id'
        status.value = 'failed'
      } else if (
        status.value === 'queued' ||
        status.value === 'running'
      ) {
        // Server closed before terminal — treat as disconnected.
        status.value = 'disconnected'
      }
    }
  }

  onUnmounted(disconnect)

  return {
    jobId,
    status,
    nCellsTotal,
    cells,
    report,
    error,
    connect,
    disconnect,
    restoreJob,
  }
}
