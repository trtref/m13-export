// SPDX-License-Identifier: Apache-2.0
// web/src/lib/__tests__/runErrorMessage.spec.ts
//
// J-GNC-LIVE-LAB.SEEKER-TARGET-BRIDGE (2026-06-08) — unit tests for
// the shared error formatter. Rule #59 compliance: covers each of
// the 5 envelope shapes the helper handles + the `formatRunError`
// wrapper + the founding 422 regression (the screenshot scenario).

import { describe, expect, it } from 'vitest'
import type { AxiosError } from 'axios'

import { formatRunError, formatRunErrorMessage } from '../runErrorMessage'

// ── Axios error fixtures ────────────────────────────────────────────

function makeAxiosError(detail: unknown): AxiosError {
  return {
    isAxiosError: true,
    name: 'AxiosError',
    message: 'Request failed with status code 422',
    response: {
      status: 422,
      data: { detail },
    },
  } as unknown as AxiosError
}

function makeNetworkError(message: string): AxiosError {
  return {
    isAxiosError: true,
    name: 'AxiosError',
    message,
    response: undefined,
  } as unknown as AxiosError
}

// ── formatRunErrorMessage — envelope shapes ────────────────────────

describe('formatRunErrorMessage — FastAPI string detail', () => {
  it('returns the string detail verbatim (the common case)', () => {
    const e = makeAxiosError('target_pose must be supplied when seeker_override is set')
    expect(formatRunErrorMessage(e)).toBe(
      'target_pose must be supplied when seeker_override is set',
    )
  })

  it('REGRESSION (J-GNC-LIVE-LAB.SEEKER-TARGET-BRIDGE): the founding 422 surfaces clearly', () => {
    // The exact pre-fix scenario: Page 3.3b operator enables the seeker,
    // no Stage 2 target authored, /api/runs returns 422 with this detail.
    // Pre-fix the lab showed generic "Request failed with status code 422".
    // Post-fix it surfaces the actual Pydantic message.
    const e = makeAxiosError(
      'Value error, target_pose must be supplied when seeker_override is set',
    )
    expect(formatRunErrorMessage(e)).toMatch(/target_pose/)
    expect(formatRunErrorMessage(e)).toMatch(/seeker_override/)
  })
})

describe('formatRunErrorMessage — Pydantic ValidationError array', () => {
  it('returns the first item formatted as loc.path: msg', () => {
    const e = makeAxiosError([
      {
        type: 'value_error',
        loc: ['body', 'target_pose'],
        msg: 'target_pose must be supplied when seeker_override is set',
        input: null,
      },
    ])
    // The 'body' prefix is stripped (Pydantic always wraps in `body`).
    expect(formatRunErrorMessage(e)).toBe(
      'target_pose: target_pose must be supplied when seeker_override is set',
    )
  })

  it('appends (+N more) when multiple validation errors arrive', () => {
    const e = makeAxiosError([
      { type: 'missing', loc: ['body', 'target_pose'], msg: 'field required' },
      { type: 'value_error', loc: ['body', 'seeker_override', 'kind'], msg: 'invalid' },
      { type: 'missing', loc: ['body', 'preset'], msg: 'field required' },
    ])
    const msg = formatRunErrorMessage(e)
    expect(msg).toMatch(/target_pose/)
    expect(msg).toMatch(/\(\+2 more\)$/)
  })

  it('ignores non-object items in the array (defensive)', () => {
    const e = makeAxiosError([null, undefined, 42, 'string-item'])
    expect(formatRunErrorMessage(e)).toBe('Request failed with status code 422') // fall back to message
  })
})

describe('formatRunErrorMessage — JIHAD structured detail object', () => {
  it('returns the message and reason when both are present', () => {
    const e = makeAxiosError({
      reason: 'physics_incompatible',
      message: 'PID controller is incompatible with unstable airframe',
      requested: 'pid',
      supported: ['lqr', 'hinf', 'indi'],
    })
    expect(formatRunErrorMessage(e)).toBe(
      'PID controller is incompatible with unstable airframe (physics_incompatible)',
    )
  })

  it('surfaces the exact signed-vehicle field rejected by the authority boundary', () => {
    const e = makeAxiosError({
      message: 'signed vehicle cannot be modified at run time',
      reason:
        'Physical request fields differ from the signed artifact: sideslip_angle_policy.',
      vehicle_id: 'vehicle-1',
    })
    expect(formatRunErrorMessage(e)).toContain('sideslip_angle_policy')
  })

  it('falls back to msg field when message is absent (single Pydantic-style)', () => {
    const e = makeAxiosError({
      loc: ['body', 'preset'],
      msg: 'unknown preset',
    })
    expect(formatRunErrorMessage(e)).toBe('preset: unknown preset')
  })

  it('last-resort JSON.stringify when neither message nor msg present', () => {
    const e = makeAxiosError({ foo: 'bar', baz: 42 })
    const msg = formatRunErrorMessage(e)
    expect(msg).toBe('{"foo":"bar","baz":42}')
  })
})

describe('formatRunErrorMessage — fallbacks', () => {
  it('returns message when there is no response (network drop)', () => {
    const e = makeNetworkError('Network Error')
    expect(formatRunErrorMessage(e)).toBe('Network Error')
  })

  it('returns "unknown error" for falsy input', () => {
    expect(formatRunErrorMessage(null)).toBe('unknown error')
    expect(formatRunErrorMessage(undefined)).toBe('unknown error')
  })

  it('coerces non-Error throwable to string', () => {
    expect(formatRunErrorMessage('a string was thrown')).toBe('a string was thrown')
  })
})

// ── formatRunError — Error wrapper ─────────────────────────────────

describe('formatRunError', () => {
  it('wraps Axios errors in a new Error with the formatted message', () => {
    const e = makeAxiosError({ message: 'physics_incompatible' })
    const wrapped = formatRunError(e)
    expect(wrapped).toBeInstanceOf(Error)
    expect(wrapped.message).toBe('physics_incompatible')
  })

  it('preserves plain Error instances verbatim (keeps stack trace)', () => {
    const original = new Error('explicit programming error')
    const wrapped = formatRunError(original)
    expect(wrapped).toBe(original) // same reference
  })

  it('REGRESSION: 422 with detail produces an Error the lab UI can display directly', () => {
    const e = makeAxiosError(
      'Value error, target_pose must be supplied when seeker_override is set',
    )
    const wrapped = formatRunError(e)
    expect(wrapped.message).toMatch(/target_pose/)
    expect(wrapped.message).not.toBe('Request failed with status code 422')
  })
})
