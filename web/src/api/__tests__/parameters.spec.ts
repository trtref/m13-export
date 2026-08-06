/**
 * Vitest unit tests for the /api/parameters client (R3.14, J-R3.14.5).
 *
 * Contract tests for every endpoint + the SSE helper. We mock the shared
 * axios instance so we don't depend on a live backend.
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { api } from '../client'
import {
  getParametersInfo,
  getParameter,
  listHistory,
  listParameters,
  openParametersStream,
  rollback,
  setParameter,
  signCandidate,
  type ParamRecord,
  type ParamStreamEvent,
  type ParamSummary,
  type StoreInfo,
} from '../parameters'

beforeEach(() => {
  vi.restoreAllMocks()
})

// ---------------------------------------------------------------------------
// Fixtures
// ---------------------------------------------------------------------------

const INFO: StoreInfo = {
  store_version: 3,
  record_count: 2,
  flight_mode: false,
}

const SUMMARY: ParamSummary = {
  id: 'pn_gain_n',
  kind: 'scalar',
  value: 4.0,
  version: 1,
  dal: 'B',
  reload: 'hot',
  range: [2.1, 10.0],
  unit: 'dimensionless',
}

const RECORD: ParamRecord = {
  ...SUMMARY,
  timestamp_ns: 1_700_000_000_000_000_000,
  author: 'operator',
  signature_b64: 'AAAA',
}

// ---------------------------------------------------------------------------
// Reads
// ---------------------------------------------------------------------------

describe('reads', () => {
  it('getParametersInfo hits /parameters/info', async () => {
    const spy = vi.spyOn(api, 'get').mockResolvedValue({ data: INFO })
    const out = await getParametersInfo()
    expect(spy).toHaveBeenCalledWith('/parameters/info')
    expect(out.store_version).toBe(3)
  })

  it('listParameters hits /parameters/', async () => {
    const spy = vi.spyOn(api, 'get').mockResolvedValue({ data: [SUMMARY] })
    const out = await listParameters()
    expect(spy).toHaveBeenCalledWith('/parameters/')
    expect(out).toHaveLength(1)
  })

  it('getParameter URL-encodes the id', async () => {
    const spy = vi.spyOn(api, 'get').mockResolvedValue({ data: RECORD })
    await getParameter('pn gain/n')
    expect(spy).toHaveBeenCalledWith('/parameters/pn%20gain%2Fn')
  })
})

// ---------------------------------------------------------------------------
// setParameter
// ---------------------------------------------------------------------------

describe('setParameter', () => {
  it('sends X-Signature header for a basic PUT', async () => {
    const spy = vi.spyOn(api, 'put').mockResolvedValue({
      data: {
        record: RECORD,
        audit_id: 'audit-1',
        store_version: 2,
      },
    })
    await setParameter('pn_gain_n', {
      value: 5.0,
      signatureB64: 'sig-b64',
    })
    expect(spy).toHaveBeenCalledWith(
      '/parameters/pn_gain_n',
      { value: 5.0, reason: undefined, expected_version: 0 },
      { headers: { 'X-Signature': 'sig-b64' } },
    )
  })

  it('adds X-Approver + X-Approver-Signature when the approver is supplied', async () => {
    const spy = vi.spyOn(api, 'put').mockResolvedValue({
      data: {
        record: RECORD,
        audit_id: 'audit-2',
        store_version: 3,
      },
    })
    await setParameter('pn_gain_n', {
      value: 5.0,
      signatureB64: 'sig-b64',
      approver: 'alice',
      approverSignatureB64: 'app-sig',
    })
    expect(spy.mock.calls[0][2]?.headers).toEqual({
      'X-Signature': 'sig-b64',
      'X-Approver-Signature': 'app-sig',
      'X-Approver': 'alice',
    })
  })

  it('forwards expected_version for CAS optimistic gate', async () => {
    const spy = vi.spyOn(api, 'put').mockResolvedValue({
      data: {
        record: RECORD,
        audit_id: 'audit-3',
        store_version: 4,
      },
    })
    await setParameter('pn_gain_n', {
      value: 5.0,
      signatureB64: 's',
      expected_version: 7,
    })
    expect(spy.mock.calls[0][1]).toEqual({
      value: 5.0,
      reason: undefined,
      expected_version: 7,
    })
  })
})

// ---------------------------------------------------------------------------
// signCandidate (dev-mode helper)
// ---------------------------------------------------------------------------

describe('signCandidate', () => {
  it('POSTs to /_sign/{id} with value + expected_version', async () => {
    const spy = vi.spyOn(api, 'post').mockResolvedValue({
      data: {
        signature_b64: 'S',
        timestamp_ns: 1,
        candidate_version: 2,
      },
    })
    const out = await signCandidate('pn_gain_n', 3.5, 0)
    expect(spy).toHaveBeenCalledWith('/parameters/_sign/pn_gain_n', {
      value: 3.5,
      expected_version: 0,
    })
    expect(out.signature_b64).toBe('S')
  })
})

// ---------------------------------------------------------------------------
// history + rollback
// ---------------------------------------------------------------------------

describe('history + rollback', () => {
  it('listHistory forwards the limit param', async () => {
    const spy = vi.spyOn(api, 'get').mockResolvedValue({ data: [] })
    await listHistory(50)
    expect(spy).toHaveBeenCalledWith('/parameters/_history/list', {
      params: { limit: 50 },
    })
  })

  it('rollback posts to /_rollback/{version}', async () => {
    const spy = vi.spyOn(api, 'post').mockResolvedValue({
      data: {
        rolled_back_to: 2,
        entries_replayed: 3,
        audit_id: 'audit-9',
      },
    })
    const out = await rollback(2, 'ops fix')
    expect(spy).toHaveBeenCalledWith('/parameters/_rollback/2', {
      reason: 'ops fix',
    })
    expect(out.entries_replayed).toBe(3)
  })
})

// ---------------------------------------------------------------------------
// openParametersStream — SSE helper
// ---------------------------------------------------------------------------

describe('openParametersStream', () => {
  class FakeEventSource {
    static last: FakeEventSource
    url: string
    onmessage: ((ev: MessageEvent) => void) | null = null
    onerror: ((ev: Event) => void) | null = null
    closed = false
    constructor(url: string) {
      this.url = url
      FakeEventSource.last = this
    }
    close(): void {
      this.closed = true
    }
  }

  beforeEach(() => {
    ;(globalThis as unknown as { EventSource: typeof FakeEventSource }).EventSource =
      FakeEventSource
  })

  it('invokes the callback with parsed JSON payloads', () => {
    const events: ParamStreamEvent[] = []
    const src = openParametersStream((e) => events.push(e))
    const fake = FakeEventSource.last
    fake.onmessage?.({
      data: JSON.stringify({
        type: 'param_changed',
        id: 'pn_gain_n',
        version: 2,
        store_version: 3,
        timestamp_ns: 0,
        author: 'op',
        value: 5.5,
        reload: 'hot',
      }),
    } as MessageEvent)
    expect(events).toHaveLength(1)
    expect(events[0].type).toBe('param_changed')
    src.close()
  })

  it('swallows malformed payloads', () => {
    const events: ParamStreamEvent[] = []
    const src = openParametersStream((e) => events.push(e))
    const fake = FakeEventSource.last
    fake.onmessage?.({ data: 'not-json' } as MessageEvent)
    expect(events).toHaveLength(0)
    src.close()
  })

  it('forwards errors to onError', () => {
    const errors: Event[] = []
    const src = openParametersStream(
      () => undefined,
      (e) => errors.push(e),
    )
    const fake = FakeEventSource.last
    fake.onerror?.({} as Event)
    expect(errors).toHaveLength(1)
    src.close()
  })
})
