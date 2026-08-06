/**
 * J-R2.8.7 — Manufacturing Traveler API client contract tests.
 *
 * Locks the wire contract of `/api/manufacturing/*` from the TS side so
 * a server-side rename surfaces in CI rather than as a broken view.
 *
 * @req SR-MAN-001
 * @req SR-MAN-003
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { api } from '../client'
import {
  appendEvent,
  EVENT_ACTIONS,
  fetchTravelerHistory,
  fetchTravelersList,
  isAppendable,
  serializeUnit,
  stateClass,
  stateLabel,
  UNIT_KINDS,
  UNIT_KIND_LABELS,
  type EventResponse,
  type SerializeRequest,
  type SerializeResponse,
  type TravelerHistory,
  type TravelerState,
  type TravelersListResponse,
} from '../manufacturing'

beforeEach(() => {
  vi.restoreAllMocks()
})

// ─── Helpers ────────────────────────────────────────────────────────────────

function _emptyList(): TravelersListResponse {
  return { units: [], total: 0 }
}

function _stubHistory(serial = 'JH-PX-2026-0001'): TravelerHistory {
  return {
    jihad_serial: serial,
    unit_kind: 'pixhawk_6x',
    vendor_serial: 'HB-PX6X-VS-1',
    received_by: 'tech-alice',
    received_at: '2026-05-17T00:00:00.000000Z',
    pcb_revision: 'v6X-R4',
    firmware_lock: 'deadbeef',
    bom_csv_sha256: '',
    current_state: 'in_progress',
    in_quarantine: false,
    is_shipped: false,
    is_scrapped: false,
    minor_failure_count: 0,
    last_event_at: '2026-05-17T00:00:00.000000Z',
    last_event_action: 'receive',
    rows: [],
  }
}

function _stubSerialize(): SerializeResponse {
  return {
    jihad_serial: 'JH-PX-2026-0001',
    received_at: '2026-05-17T00:00:00.000000Z',
    entry_hash: 'a'.repeat(64),
    row: {
      jihad_serial: 'JH-PX-2026-0001',
      unit_kind: 'pixhawk_6x',
      action: 'receive',
      actor: 'tech-alice',
      timestamp: '2026-05-17T00:00:00.000000Z',
      notes: 'initial receipt at dock',
      payload: { vendor_serial: 'X' },
      prev_hash: '0'.repeat(64),
      entry_hash: 'a'.repeat(64),
      seq: 0,
    },
  }
}

function _stubEvent(): EventResponse {
  return {
    jihad_serial: 'JH-PX-2026-0001',
    entry_hash: 'b'.repeat(64),
    row: {
      jihad_serial: 'JH-PX-2026-0001',
      unit_kind: 'pixhawk_6x',
      action: 'incoming_qc',
      actor: 'tech-bob',
      timestamp: '2026-05-17T00:05:00.000000Z',
      notes: '',
      payload: { result: 'pass' },
      prev_hash: 'a'.repeat(64),
      entry_hash: 'b'.repeat(64),
      seq: 1,
    },
  }
}

// ─── Wire contract: endpoint URLs ───────────────────────────────────────────

describe('manufacturing API — wire contract', () => {
  it('serializeUnit POSTs /manufacturing/serialize', async () => {
    const spy = vi.spyOn(api, 'post').mockResolvedValue({ data: _stubSerialize() } as never)
    const body: SerializeRequest = {
      unit_kind: 'pixhawk_6x',
      vendor_serial: 'VS',
      received_by: 'tech-alice',
      batch_qc_passed: true,
    }
    await serializeUnit(body)
    expect(spy).toHaveBeenCalledWith('/manufacturing/serialize', body)
  })

  it('appendEvent POSTs /manufacturing/traveler/{serial}/event', async () => {
    const spy = vi.spyOn(api, 'post').mockResolvedValue({ data: _stubEvent() } as never)
    await appendEvent('JH-PX-2026-0001', {
      action: 'incoming_qc',
      actor: 'tech-bob',
      payload: { result: 'pass' },
    })
    expect(spy).toHaveBeenCalledWith(
      '/manufacturing/traveler/JH-PX-2026-0001/event',
      { action: 'incoming_qc', actor: 'tech-bob', payload: { result: 'pass' } },
    )
  })

  it('fetchTravelerHistory GETs /manufacturing/traveler/{serial}', async () => {
    const spy = vi.spyOn(api, 'get').mockResolvedValue({ data: _stubHistory() } as never)
    await fetchTravelerHistory('JH-PX-2026-0001')
    expect(spy).toHaveBeenCalledWith('/manufacturing/traveler/JH-PX-2026-0001')
  })

  it('fetchTravelersList GETs /manufacturing/travelers', async () => {
    const spy = vi.spyOn(api, 'get').mockResolvedValue({ data: _emptyList() } as never)
    await fetchTravelersList()
    expect(spy).toHaveBeenCalledWith('/manufacturing/travelers')
  })
})

// ─── Enum invariants ────────────────────────────────────────────────────────

describe('manufacturing API — enum invariants', () => {
  it('exposes the same 7 unit kinds as the FastAPI module', () => {
    expect(UNIT_KINDS).toEqual([
      'pixhawk_6x',
      'featherweight_pyro',
      'arm_switch',
      'jihad_pyro_shield_v1',
      'pyro_initiator',
      'battery_lipo',
      'integrated_flight_unit',
    ])
  })

  it('exposes the same 10 event actions as the FastAPI module', () => {
    expect(EVENT_ACTIONS).toEqual([
      'receive',
      'incoming_qc',
      'atp_start',
      'atp_step',
      'atp_ship',
      'calibration',
      'quarantine',
      'rca',
      'release',
      'scrap',
    ])
  })

  it('provides a label for every unit kind', () => {
    for (const kind of UNIT_KINDS) {
      const label = UNIT_KIND_LABELS[kind]
      expect(label).toBeTruthy()
      expect(typeof label).toBe('string')
    }
  })
})

// ─── State helpers ──────────────────────────────────────────────────────────

describe('stateClass — exhaustive mapping', () => {
  const cases: Array<[TravelerState, string]> = [
    ['in_progress', 'state-in-progress'],
    ['quarantined', 'state-quarantined'],
    ['shipped',     'state-shipped'],
    ['scrapped',    'state-scrapped'],
  ]
  it.each(cases)('maps %s to a class containing %s', (state, cls) => {
    expect(stateClass(state)).toContain(cls)
  })

  it('returns a unique class per state', () => {
    const classes = new Set(cases.map(([s]) => stateClass(s)))
    expect(classes.size).toBe(cases.length)
  })
})

describe('stateLabel — exhaustive mapping', () => {
  it('returns a human label for every state', () => {
    expect(stateLabel('in_progress')).toMatch(/progress/i)
    expect(stateLabel('quarantined')).toMatch(/quarantine/i)
    expect(stateLabel('shipped')).toMatch(/ship/i)
    expect(stateLabel('scrapped')).toMatch(/scrap/i)
  })
})

describe('isAppendable — terminal states gate', () => {
  it('returns true for non-terminal states', () => {
    expect(isAppendable('in_progress')).toBe(true)
    expect(isAppendable('quarantined')).toBe(true)
  })

  it('returns false for terminal states', () => {
    expect(isAppendable('shipped')).toBe(false)
    expect(isAppendable('scrapped')).toBe(false)
  })
})
