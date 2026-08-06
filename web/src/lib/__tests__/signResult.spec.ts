// SPDX-License-Identifier: Apache-2.0
//
// Unit tests for the shared sign-error formatter (Rule #13 + #15 + #23).
//
// The bug these lock against: `ApprovalGate.serverSign` used to collapse
// every failure mode into a single `null`, so an incomplete-draft 400
// (which the backend returns with a precise `{message, gaps[]}` envelope)
// was rendered to the operator as a blanket "check connectivity". The
// fix routes the real reason through `formatSignError` → store `lastError`
// → `ServerSignResult.reason`. These tests pin every FastAPI error shape
// the formatter must decode, including the completeness envelope that
// previously fell through to axios's opaque status string.
//
// @req SR-UX-WIZARD-REVIEW-001 Rule #13 + Rule #15 + Rule #23
import { describe, expect, it } from 'vitest'
import { formatSignError } from '../signResult'

/** Build an axios-shaped error with a given `response.data.detail`. */
function axiosError(status: number, detail: unknown): unknown {
  return {
    message: `Request failed with status code ${status}`,
    response: { status, data: { detail } },
  }
}

describe('formatSignError', () => {
  it('decodes the 400 completeness envelope into the missing field names', () => {
    // vehicles.py / missions.py `sign_*` reject shape.
    const e = axiosError(400, {
      message: 'vehicle draft is incomplete',
      gaps: [
        { field: 'frame', detail: 'frame geometry must be filled' },
        { field: 'stages[1].propulsion', detail: 'Sustainer: propulsion must be authored' },
      ],
    })
    const reason = formatSignError(e)
    expect(reason).toContain('vehicle draft is incomplete')
    expect(reason).toContain('frame')
    expect(reason).toContain('stages[1].propulsion')
    // The whole point: the opaque axios message must NOT be what surfaces.
    expect(reason).not.toContain('status code 400')
  })

  it('passes a plain string detail through (409 already-signed)', () => {
    expect(formatSignError(axiosError(409, 'already signed'))).toBe('already signed')
  })

  it('joins the first Pydantic 422 errors (field: msg)', () => {
    const e = axiosError(422, [
      { loc: ['body', 'name'], msg: 'field required', type: 'missing' },
      { loc: ['body', 'frame', 'length_m'], msg: 'must be > 0', type: 'value_error' },
    ])
    const reason = formatSignError(e)
    expect(reason).toContain('name: field required')
    expect(reason).toContain('frame.length_m: must be > 0')
  })

  it('preserves provenance cause and remediation from a structured 409', () => {
    const reason = formatSignError(
      axiosError(409, {
        message:
          'cannot sign: pinned vehicle provenance is not authoritative',
        reason: "server_version changed: 'old' -> 'current'",
        remediation:
          'investigate and fork/re-sign the vehicle; do not mutate its historical signed manifest',
        rule: 'Rule #67/#76 — provenance authority chain',
      }),
    )

    expect(reason).toContain(
      'cannot sign: pinned vehicle provenance is not authoritative',
    )
    expect(reason).toContain("server_version changed: 'old' -> 'current'")
    expect(reason).toContain('fork/re-sign the vehicle')
    expect(reason).toContain('Rule #67/#76')
  })

  it('returns "" for a pure network drop (no response) so callers fall back', () => {
    // Network error: axios sets `.message` but never `.response`.
    expect(formatSignError({ message: 'Network Error' })).toBe('')
    expect(formatSignError(new Error('boom'))).toBe('')
    expect(formatSignError(null)).toBe('')
    expect(formatSignError(undefined)).toBe('')
  })

  it('returns "" for an empty / unstructured detail', () => {
    expect(formatSignError(axiosError(500, {}))).toBe('')
    expect(formatSignError(axiosError(400, { gaps: [] }))).toBe('')
  })
})
