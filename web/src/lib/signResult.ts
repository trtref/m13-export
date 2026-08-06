// SPDX-License-Identifier: Apache-2.0
//
// signResult.ts — the ApprovalGate ↔ review-page sign contract plus the
// single canonical formatter for FastAPI sign-error responses.
//
// Root-cause closure (Rule #13 + #15 + #23). The `ApprovalGate.serverSign`
// hook used to return `Promise<string | null>`, collapsing EVERY failure
// mode — a real network drop, a 400 "draft incomplete" carrying a precise
// `gaps[]` list, a 409 "already signed", a 422 validation error — into a
// single `null`. ApprovalGate then hard-coded a "Server-side seal failed.
// Check connectivity and retry" message for that null, so an operator
// whose multi-stage draft was rejected for a KNOWN missing field (e.g.
// `stages[1].propulsion`) was misdirected to a non-existent network
// problem while the backend's actual reason sat unused in the store's
// `lastError`.
//
// `ServerSignResult` is the lossless replacement: success carries the
// canonical hash, failure carries the human-readable reason verbatim.
// `formatSignError` is the ONE parser that turns the FastAPI error
// envelope into that reason — previously this logic was a store-private
// `extractDetail` in `useVehicleStore` (toast-only), and the mission
// store had no equivalent at all (so its `lastError` stayed at axios's
// opaque "Request failed with status code 400"). Both stores now share
// this helper (Rule #23).
//
// @req SR-UX-WIZARD-REVIEW-001 Rule #13 + Rule #15 + Rule #23

/**
 * Outcome of a server-side seal (`ApprovalGate.serverSign`).
 *
 *   * `{ ok: true,  hash }`  — the backend froze the record; `hash` is the
 *     canonical artifact id the gate pins into the dependency store.
 *   * `{ ok: false, reason }` — the seal was refused; `reason` is the exact,
 *     operator-facing cause (incomplete draft + missing fields, already
 *     signed, validation error, or a network message) the gate renders
 *     verbatim instead of a blanket "check connectivity".
 */
export type ServerSignResult =
  | { ok: true; hash: string }
  | { ok: false; reason: string }

interface PydanticErrorLike {
  loc?: unknown
  msg?: unknown
}

/**
 * Turn an axios / fetch error from a sign (or any FastAPI) call into a
 * human-readable reason string. Returns `''` when nothing useful is
 * parseable — a pure network drop has no `response.data.detail`, so the
 * caller falls back to its generic offline message.
 *
 * Handles the three FastAPI `detail` shapes:
 *
 *   * string  → passed through ("already signed").
 *   * array   → Pydantic 422 `[{loc, msg, type}]` → "field.name: msg · …"
 *               (first 3 errors).
 *   * object  → completeness 400 `{message, gaps: [{field, detail}]}` or a
 *               structured authority error `{message, reason, remediation,
 *               rule}`. The formatter preserves the server's cause and
 *               recovery instruction; dropping them would turn a precise
 *               provenance refusal into an unactionable headline.
 *
 * The output format intentionally matches the legacy `useVehicleStore`
 * `extractDetail` so the existing completeness toast copy is unchanged.
 */
export function formatSignError(e: unknown): string {
  if (!e || typeof e !== 'object') return ''
  const data = (e as { response?: { data?: unknown } }).response?.data
  if (!data || typeof data !== 'object') return ''
  const detail = (data as { detail?: unknown }).detail

  if (typeof detail === 'string') return detail

  if (Array.isArray(detail)) {
    return detail
      .slice(0, 3)
      .map((d: PydanticErrorLike) => {
        const loc = Array.isArray(d?.loc)
          ? d.loc.filter((s: unknown) => s !== '__root__' && s !== 'body').join('.')
          : ''
        const msg = typeof d?.msg === 'string' ? d.msg : ''
        return loc ? `${loc}: ${msg}` : msg
      })
      .filter(Boolean)
      .join(' · ')
  }

  if (detail && typeof detail === 'object') {
    const d = detail as {
      message?: unknown
      gaps?: unknown
      reason?: unknown
      remediation?: unknown
      rule?: unknown
    }
    const message = typeof d.message === 'string' ? d.message : ''
    const fields = Array.isArray(d.gaps)
      ? d.gaps
          .map((g) =>
            g && typeof g === 'object' ? (g as { field?: unknown }).field : null,
          )
          .filter((f): f is string => typeof f === 'string')
      : []
    const summary = fields.length > 0 ? `missing: ${fields.join(', ')}` : ''
    const reason = typeof d.reason === 'string' ? d.reason : ''
    const remediation =
      typeof d.remediation === 'string' ? d.remediation : ''
    const rule = typeof d.rule === 'string' ? d.rule : ''
    const combined = [message, summary, reason, remediation, rule]
      .filter(Boolean)
      .join(' — ')
    if (combined) return combined
  }

  return ''
}
