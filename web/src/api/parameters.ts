/**
 * Live parameter API client (R3.14, J-R3.14.5).
 *
 * Wraps the FastAPI router exposed by `py_glue/m13_py/server/parameters.py`.
 * The router itself enforces:
 *   - Ed25519 signature on every PUT (server verifies against the audit key).
 *   - Audit-first ordering (DAL A invariant — see SR-PARAM-002).
 *   - Two-person rule for DAL-A params in flight mode (SR-PARAM-003).
 *   - Rollback ring buffer (SR-PARAM-008).
 *   - SSE `_stream` endpoint (SR-PARAM-010).
 *
 * Per `.windsurfrules` Rule #1 (Backend-First), the UI never computes a
 * parameter value locally; every mutation goes through `setParameter()` and
 * every displayed value comes from `listParameters()` / the SSE stream.
 *
 * @req SR-PARAM-001 SR-PARAM-004 SR-PARAM-008 SR-PARAM-010
 */
import { api } from './client'

export type ParamKind = 'scalar' | 'int' | 'bool' | 'string' | 'vec3'
export type ReloadClass = 'hot' | 'warm' | 'cold'
export type ParamDal = 'A' | 'B' | 'C' | 'D' | '?'

export interface ParamSummary {
  id: string
  kind: ParamKind
  value: number | string | boolean | number[] | null
  version: number
  dal: ParamDal
  reload: ReloadClass
  /** MDB-authored numeric envelope; null for non-numeric parameters. */
  range: [number, number] | null
  /** MDB-authored engineering unit. */
  unit: string
}

export interface ParamRecord extends ParamSummary {
  timestamp_ns: number
  author: string
  signature_b64: string
}

export interface StoreInfo {
  store_version: number
  record_count: number
  flight_mode: boolean
}

export interface SetParamResponse {
  record: ParamRecord
  audit_id: string
  store_version: number
}

export interface HistoryEntry {
  store_version: number
  timestamp_ns: number
  author: string
  param_id: string
  old_value: number | string | boolean | number[] | null
  new_value: number | string | boolean | number[] | null
}

export interface RollbackResponse {
  rolled_back_to: number
  entries_replayed: number
  audit_id: string
}

// ---------------------------------------------------------------------------
// Reads
// ---------------------------------------------------------------------------

export async function getParametersInfo(): Promise<StoreInfo> {
  const r = await api.get<StoreInfo>('/parameters/info')
  return r.data
}

export async function listParameters(): Promise<ParamSummary[]> {
  const r = await api.get<ParamSummary[]>('/parameters/')
  return r.data
}

export async function getParameter(id: string): Promise<ParamRecord> {
  const r = await api.get<ParamRecord>(`/parameters/${encodeURIComponent(id)}`)
  return r.data
}

// ---------------------------------------------------------------------------
// Writes
// ---------------------------------------------------------------------------

export interface SetParameterRequest {
  /** New value. Typed loosely to match the server's ParamValue union. */
  value: number | string | boolean | number[]
  /** Free-text reason recorded in the audit row. */
  reason?: string
  /** Optimistic concurrency gate. 0 = no gate. */
  expected_version?: number
  /** Base64 Ed25519 signature over the canonical bytes. Required. */
  signatureB64: string
  /** Optional second signature for DAL-A flight-mode writes. */
  approverSignatureB64?: string
  /** Optional approver username for DAL-A flight-mode writes. */
  approver?: string
}

/**
 * Apply a new value to a live parameter. Server enforces signature,
 * audit-first ordering, MDB range/type validation, and (if flight mode +
 * DAL A) the two-person rule.
 *
 * @req SR-PARAM-002 SR-PARAM-004
 */
export async function setParameter(
  id: string,
  req: SetParameterRequest,
): Promise<SetParamResponse> {
  const headers: Record<string, string> = {
    'X-Signature': req.signatureB64,
  }
  if (req.approverSignatureB64) {
    headers['X-Approver-Signature'] = req.approverSignatureB64
  }
  if (req.approver) {
    headers['X-Approver'] = req.approver
  }
  const r = await api.put<SetParamResponse>(
    `/parameters/${encodeURIComponent(id)}`,
    {
      value: req.value,
      reason: req.reason,
      expected_version: req.expected_version ?? 0,
    },
    { headers },
  )
  return r.data
}

// ---------------------------------------------------------------------------
// Dev-mode sign helper (J-R3.14.5)
//
// In SIL/HIL dev the server exposes `POST /api/parameters/_sign/{id}` which
// returns a base64 Ed25519 signature over the canonical candidate bytes.
// This matches the PUT's ``X-Signature`` header requirement without the UI
// needing to bundle Ed25519 crypto. Production flight deployments replace
// this by a hardened signing box — see server's module docstring.
// ---------------------------------------------------------------------------

export interface SignResponse {
  signature_b64: string
  timestamp_ns: number
  candidate_version: number
}

export async function signCandidate(
  id: string,
  value: number | string | boolean | number[],
  expectedVersion = 0,
): Promise<SignResponse> {
  const r = await api.post<SignResponse>(
    `/parameters/_sign/${encodeURIComponent(id)}`,
    { value, expected_version: expectedVersion },
  )
  return r.data
}

// ---------------------------------------------------------------------------
// Rollback (J-R3.14.4 / SR-PARAM-008)
// ---------------------------------------------------------------------------

export async function listHistory(limit = 100): Promise<HistoryEntry[]> {
  const r = await api.get<HistoryEntry[]>('/parameters/_history/list', {
    params: { limit },
  })
  return r.data
}

export async function rollback(
  targetVersion: number,
  reason?: string,
): Promise<RollbackResponse> {
  const r = await api.post<RollbackResponse>(
    `/parameters/_rollback/${targetVersion}`,
    { reason },
  )
  return r.data
}

// ---------------------------------------------------------------------------
// SSE stream (J-R3.14.5 / SR-PARAM-010)
// ---------------------------------------------------------------------------

export interface ParamChangedEvent {
  type: 'param_changed'
  id: string
  version: number
  store_version: number
  timestamp_ns: number
  author: string
  value: number | string | boolean | number[] | null
  reload: ReloadClass
}

export interface StoreVersionEvent {
  type: 'store_version'
  version: number
}

export interface RollbackEvent {
  type: 'rollback'
  to_version: number
  store_version: number
  entries_replayed: number
  audit_id: string
}

export type ParamStreamEvent =
  | ParamChangedEvent
  | StoreVersionEvent
  | RollbackEvent

/**
 * Open an EventSource on the live parameter stream.
 *
 * The stream is auth-free (read-only broadcast surface) so the EventSource
 * needs no Authorization header — which is convenient, since the native
 * EventSource API can't attach custom headers anyway.
 *
 * Callers own the returned EventSource and must `close()` it when unmounting
 * to avoid leaking connections across component re-renders.
 */
export function openParametersStream(
  onEvent: (ev: ParamStreamEvent) => void,
  onError?: (ev: Event) => void,
): EventSource {
  // Build an absolute URL so the EventSource hits the same origin as the
  // configured `api` instance (respects VITE_API_BASE_URL if set).
  const base =
    (import.meta as unknown as { env?: Record<string, string> }).env
      ?.VITE_API_BASE_URL ?? '/api'
  const url = `${base.replace(/\/$/, '')}/parameters/_stream`
  const src = new EventSource(url)
  src.onmessage = (e) => {
    try {
      const parsed = JSON.parse(e.data) as ParamStreamEvent
      onEvent(parsed)
    } catch {
      // Malformed payload — swallow; the SSE stream is advisory, not
      // canonical (the canonical store is queried via list()).
    }
  }
  if (onError) src.onerror = onError
  return src
}
