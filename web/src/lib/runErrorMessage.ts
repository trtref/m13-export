// SPDX-License-Identifier: Apache-2.0
// web/src/lib/runErrorMessage.ts
//
// J-GNC-LIVE-LAB.SEEKER-TARGET-BRIDGE (2026-06-08) — shared error
// formatter extracted from `useSimStore.simErrorMessage` so the GNC
// Live Comparison Lab (`useGncLiveComparison`) surfaces the same
// detail-aware message as the legacy run path.
//
// M4 (2026-06-29) — `formatRunErrorDetail` extends the envelope
// unwrapping to also extract the Pydantic `loc` field path so the
// UI can point the operator to the exact inspector section + field
// that caused the 422, instead of displacing the chart with a
// generic alert (Rule #13 + #94).
//
// FOUNDING incident: the lab's `runCurrent` catch block previously
// stored `e.message` only (`"Request failed with status code 422"`).
// The detailed Pydantic ValidationError shipping on
// `e.response.data.detail` — which says exactly which field was
// invalid (`"target_pose must be supplied when seeker_override is
// set"`) — was discarded, so the operator saw a generic toast and
// had to open DevTools / Network to diagnose. Rule #13 fail-loud
// applies at DAL D the moment a 4xx surfaces to the operator.
//
// Why a SHARED helper (Rule #23): the same logic existed in
// `useSimStore.ts:75-136` (~60 LOC) as a private function. The
// new lab path needed the same envelope-unwrapping treatment;
// copy-pasting it would have created the divergence the helper
// is here to prevent.
//
// Surfaces this helper handles:
//
//   1. FastAPI/Pydantic string detail:
//        { detail: "target_pose must be supplied when seeker_override is set" }
//      → returns the string verbatim.
//
//   2. Pydantic ValidationError array:
//        { detail: [{ type, loc, msg, input }, ...] }
//      → returns the FIRST item formatted as `loc.path: msg`, with
//        `(+N more)` when there are siblings (operator sees one line;
//        DevTools shows the rest).
//
//   3. JIHAD structured detail object (the bulk of `/api/runs` 422s):
//        { detail: { reason, message, requested, supported } }
//      → returns `message` when present (the human-readable summary).
//
//   4. Network errors (no `response`): returns `e.message`.
//
//   5. Unknown shapes: returns `JSON.stringify(detail)` so the
//      operator sees the structure, not `[object Object]`.
//
// @req SR-GUI-WIRE-001 Rule #13 Rule #23 Rule #36
import type { AxiosError } from 'axios'

/**
 * M4 — Structured error detail carrying both the human-readable
 * message and the Pydantic `loc` field path (when available) so the
 * UI can highlight the offending inspector section + field.
 */
export interface RunErrorDetail {
  message: string
  /** Pydantic `loc` path segments (e.g. `["control_params","pid_kp"]`). `null` when the error has no field-level detail. */
  loc: string[] | null
}

/**
 * Format any thrown value from an Axios `runSim` call into the most
 * informative single-line message available.
 *
 * Always returns a `string` (never `null`/`undefined`/`unknown`) so
 * the caller can pass it straight to `new Error(...)` or to a toast
 * without nullish checks.
 */
export function formatRunErrorMessage(e: unknown): string {
  if (!e) return 'unknown error'
  const err = e as AxiosError<{ detail?: unknown }>
  const detail = err?.response?.data?.detail
  const fromDetail = formatDetail(detail)
  if (fromDetail) return fromDetail
  if (err?.message) return err.message
  return String(e)
}

/**
 * M4 — Like `formatRunErrorMessage` but also extracts the Pydantic
 * `loc` field path so the UI can point the operator to the exact
 * field that caused the 422.
 */
export function formatRunErrorDetail(e: unknown): RunErrorDetail {
  if (!e) return { message: 'unknown error', loc: null }
  const err = e as AxiosError<{ detail?: unknown }>
  const detail = err?.response?.data?.detail
  const loc = extractLoc(detail)
  const fromDetail = formatDetail(detail)
  if (fromDetail) return { message: fromDetail, loc }
  if (err?.message) return { message: err.message, loc }
  return { message: String(e), loc: null }
}

/**
 * Convenience wrapper: returns a proper `Error` instance with the
 * formatted message. Useful for `store.error.value = formatRunError(e)`
 * patterns where the caller stores `Error` references.
 */
export function formatRunError(e: unknown): Error {
  if (e instanceof Error && !(e as AxiosError).response) {
    // Plain JS Error (network drop, programming error) — keep verbatim
    // so the stack trace survives. Only AxiosError gets re-wrapped so
    // we can lift the FastAPI detail out of the response.
    return e
  }
  return new Error(formatRunErrorMessage(e))
}

// ── Internals (mirror of useSimStore.formatDetail / formatValidationItem) ──

/** Extract the `loc` array from the first Pydantic ValidationError item. */
function extractLoc(detail: unknown): string[] | null {
  if (!Array.isArray(detail)) return null
  const first = detail.find((x) => x != null && typeof x === 'object') as
    | Record<string, unknown>
    | undefined
  if (!first || !Array.isArray(first.loc)) return null
  return first.loc
    .filter((x) => x !== 'body' && x !== '__root__')
    .map((x) => String(x))
}

/** Unpack a FastAPI `{detail: ...}` envelope into a human-readable string. */
function formatDetail(detail: unknown): string {
  if (detail == null || detail === '') return ''
  if (typeof detail === 'string') return detail
  if (Array.isArray(detail)) {
    // Pydantic ValidationError envelope: `[{type, loc, msg, input}, ...]`.
    // Multiple field failures land in a single response; surface the first
    // (the toast/banner is one line) and append `(+N more)` so the
    // operator knows DevTools will reveal the rest.
    const items = detail.filter(
      (x) => x != null && typeof x === 'object',
    ) as Record<string, unknown>[]
    if (items.length === 0) return ''
    const head = formatValidationItem(items[0])
    if (items.length === 1) return head
    return `${head} (+${items.length - 1} more)`
  }
  if (typeof detail === 'object') {
    const obj = detail as Record<string, unknown>
    // JIHAD structured detail: `{reason, message, requested, supported}`.
    if (typeof obj.message === 'string' && obj.message.length > 0) {
      const reason =
        typeof obj.reason === 'string' && obj.reason.length > 0
          ? obj.reason
          : ''
      return reason && reason !== obj.message
        ? `${obj.message} (${reason})`
        : obj.message
    }
    // Single Pydantic error escaped from a manual `HTTPException(detail={...})`.
    if (typeof obj.msg === 'string' && obj.msg.length > 0) {
      return formatValidationItem(obj)
    }
    // Last-resort: stable JSON so the operator sees the shape, not
    // `[object Object]`. Guarded against circular refs.
    try {
      return JSON.stringify(detail)
    } catch {
      return 'unrecognised error shape'
    }
  }
  return String(detail)
}

/** Format a single Pydantic ValidationError item as `loc.path: msg`. */
function formatValidationItem(item: Record<string, unknown>): string {
  const msg = typeof item.msg === 'string' ? item.msg : ''
  const locParts = Array.isArray(item.loc)
    ? item.loc
        .filter((x) => x !== 'body' && x !== '__root__')
        .map((x) => String(x))
    : []
  const locPath = locParts.join('.')
  if (locPath && msg) return `${locPath}: ${msg}`
  return msg || locPath || 'request failed'
}
