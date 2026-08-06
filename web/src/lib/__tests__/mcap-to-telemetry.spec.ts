/**
 * Unit tests for the MCAP → TelemetryDataset adapter
 * (`J-GNC-LIVE-LAB.TELEM-REF`).
 *
 * Coverage matrix (Rule #59 — gate-the-tester):
 *
 *   * happy path                — well-formed /sim/state stream
 *                                 → fully-populated dataset + meta
 *   * topic missing             → McapNotSimStateError, lists available
 *   * topic duplicated          → McapNotSimStateError (ambiguous)
 *   * empty message stream      → McapNotSimStateError
 *   * payload not an object     → McapNotSimStateError with type info
 *   * required field missing    → message #N + field name
 *   * NaN / Infinity in field   → same error path (not silent NaN)
 *   * invalid phase value       → message #N + valid-set hint
 *   * optional fields kept      → north_m / mach / omega_body forwarded
 *   * optional fields dropped   → bad shape (NaN, wrong length) → field
 *                                 absent in sample, NOT a throw
 *   * meta roll-up              → apogee / max-Q / dt / launch+impact
 *   * misordered timestamps     → samples re-sorted by `t`
 *   * default label             → "{label} · {created_at}"
 */
import { describe, expect, it } from 'vitest'

import type {
  ArchiveMessageRecord,
  ArchiveRecord,
  ArchiveSummary,
} from '@/api/mcap'

import {
  McapNotSimStateError,
  SIM_STATE_TOPIC,
  mcapToTelemetryDataset,
} from '../mcap-to-telemetry'

// ---------------------------------------------------------------------------
// Test fixture builders
// ---------------------------------------------------------------------------

function _summary(overrides: Partial<ArchiveSummary> = {}): ArchiveSummary {
  return {
    archive_id: 'arc-test-1',
    label: 'Test run',
    profile: 'jihad-test',
    library: 'jihad-py/test',
    created_at: '2026-06-06T10:30:00Z',
    finalized_at: '2026-06-06T10:35:00Z',
    is_open: false,
    message_count: 0,
    schema_count: 1,
    channel_count: 1,
    duration_ns: 0,
    bytes_on_disk: 0,
    ...overrides,
  }
}

function _sampleData(overrides: Partial<Record<string, unknown>> = {}): Record<string, unknown> {
  return {
    t: 0.0,
    alt: 0.0,
    speed: 0.0,
    vz: 0.0,
    g: 1.0,
    q: 0.0,
    thrust: 0.0,
    pitch: 88.0,
    roll: 0.0,
    yaw: 90.0,
    lat: 28.6,
    lon: -80.6,
    phase: 'preflight',
    ...overrides,
  }
}

function _records(opts: {
  topic?: string
  extraChannels?: { channel_id: number; topic: string }[]
  messages?: Array<{ t: number; alt?: number; q?: number; phase?: string; extra?: Record<string, unknown> }>
}): ArchiveRecord[] {
  const topic = opts.topic ?? SIM_STATE_TOPIC
  const recs: ArchiveRecord[] = [
    {
      type: 'header',
      library: 'jihad-py/test',
      profile: 'jihad-test',
      label: 'Test run',
      created_at: '2026-06-06T10:30:00Z',
    },
    {
      type: 'schema',
      schema_id: 1,
      name: 'TelemetrySample',
      encoding: 'json',
    },
    {
      type: 'channel',
      channel_id: 1,
      schema_id: 1,
      topic,
      message_encoding: 'json',
    },
  ]
  for (const extra of opts.extraChannels ?? []) {
    recs.push({
      type: 'channel',
      channel_id: extra.channel_id,
      schema_id: 1,
      topic: extra.topic,
      message_encoding: 'json',
    })
  }
  for (let i = 0; i < (opts.messages ?? []).length; i++) {
    const m = opts.messages![i]
    recs.push({
      type: 'message',
      channel_id: 1,
      publish_time_ns: Math.round(m.t * 1e9),
      log_time_ns: Math.round(m.t * 1e9),
      sequence: i + 1,
      data: _sampleData({
        t: m.t,
        alt: m.alt ?? 0,
        q: m.q ?? 0,
        phase: m.phase ?? 'preflight',
        ...m.extra,
      }),
    } satisfies ArchiveMessageRecord)
  }
  return recs
}

// ---------------------------------------------------------------------------
// Tests
// ---------------------------------------------------------------------------

describe('mcap-to-telemetry — happy path', () => {
  it('converts a well-formed /sim/state stream into a TelemetryDataset', () => {
    const records = _records({
      messages: [
        { t: 0.0, alt: 10.0, q: 0.0, phase: 'preflight' },
        { t: 0.5, alt: 250.0, q: 12000.0, phase: 'boost' },
        { t: 1.0, alt: 1200.0, q: 28000.0, phase: 'boost' },
        { t: 2.0, alt: 2300.0, q: 24000.0, phase: 'coast' },
      ],
    })
    const { dataset, label } = mcapToTelemetryDataset(records, _summary())

    expect(dataset.samples).toHaveLength(4)
    expect(dataset.samples[0].t).toBe(0.0)
    expect(dataset.samples[3].alt).toBe(2300.0)
    expect(dataset.samples[3].phase).toBe('coast')

    // Meta roll-up
    expect(dataset.meta.durationSec).toBeCloseTo(2.0, 6)
    expect(dataset.meta.apogee_m).toBe(2300.0)
    expect(dataset.meta.apogeeIndex).toBe(3)
    expect(dataset.meta.max_q_pa).toBe(28000.0)
    expect(dataset.meta.maxQIndex).toBe(2)
    expect(dataset.meta.dtHistorySec).toBeCloseTo(0.5, 6)
    expect(dataset.meta.flight_time_s).toBeCloseTo(2.0, 6)
    expect(dataset.meta.launchSite.lat).toBe(28.6)
    expect(dataset.meta.launchSite.lon).toBe(-80.6)

    // Rule #36 — never fabricate a target / impactEvent / miss in a
    // generic recording.
    expect(dataset.meta.impactEvent).toBeNull()
    expect(dataset.meta.missDistanceM).toBeNull()
    expect(dataset.meta.terminalVelocityMps).toBeNull()
    expect(dataset.meta.stageEventIndices).toEqual([])

    // Default label uses archive label + truncated timestamp.
    expect(label).toBe('Test run · 2026-06-06 10:30')
  })

  it('forwards optional fields (north_m, mach, omega_body, vel_ned, fin_deflections) when valid', () => {
    const records = _records({
      messages: [
        {
          t: 0.0,
          alt: 100.0,
          q: 1000.0,
          phase: 'boost',
          extra: {
            north_m: 50.5,
            east_m: -12.3,
            mach: 0.45,
            omega_body: [0.01, 0.02, -0.005],
            vel_ned: [120, 5, -80],
            fin_deflections: [0.01, -0.01, 0.005, -0.005],
          },
        },
      ],
    })
    const { dataset } = mcapToTelemetryDataset(records, _summary())
    const s = dataset.samples[0]
    expect(s.north_m).toBe(50.5)
    expect(s.east_m).toBe(-12.3)
    expect(s.mach).toBe(0.45)
    expect(s.omega_body).toEqual([0.01, 0.02, -0.005])
    expect(s.vel_ned).toEqual([120, 5, -80])
    expect(s.fin_deflections).toEqual([0.01, -0.01, 0.005, -0.005])
  })

  it('silently drops optional fields with bad shape (NaN, wrong length) — not a throw', () => {
    const records = _records({
      messages: [
        {
          t: 0.0,
          extra: {
            north_m: 'nope',           // string → dropped
            mach: NaN,                  // non-finite → dropped
            omega_body: [1, 2],         // wrong length → dropped
            fin_deflections: [1, 'bad'],// non-numeric element → dropped
            vel_ned: [1, 2, Infinity],  // non-finite → dropped
          },
        },
      ],
    })
    const { dataset } = mcapToTelemetryDataset(records, _summary())
    const s = dataset.samples[0]
    expect(s.north_m).toBeUndefined()
    expect(s.mach).toBeUndefined()
    expect(s.omega_body).toBeUndefined()
    expect(s.fin_deflections).toBeUndefined()
    expect(s.vel_ned).toBeUndefined()
  })

  it('re-sorts samples by sample-time `t` even when records arrive out of order', () => {
    const records = _records({
      messages: [
        { t: 2.0, alt: 2000 },
        { t: 0.0, alt: 0 },
        { t: 1.0, alt: 1000 },
      ],
    })
    const { dataset } = mcapToTelemetryDataset(records, _summary())
    expect(dataset.samples.map((s) => s.t)).toEqual([0.0, 1.0, 2.0])
    expect(dataset.samples[0].alt).toBe(0)
    expect(dataset.samples[2].alt).toBe(2000)
  })
})

describe('mcap-to-telemetry — fail-loud (Rule #13)', () => {
  it('throws McapNotSimStateError when no channel has the /sim/state topic', () => {
    const records = _records({
      topic: '/imu/raw',
      messages: [{ t: 0.0 }],
    })
    expect(() => mcapToTelemetryDataset(records, _summary())).toThrow(McapNotSimStateError)
    try {
      mcapToTelemetryDataset(records, _summary())
    } catch (e) {
      expect((e as Error).message).toContain(SIM_STATE_TOPIC)
      expect((e as Error).message).toContain('/imu/raw') // lists available
    }
  })

  it('throws McapNotSimStateError when /sim/state is declared on multiple channels (ambiguous)', () => {
    const records = _records({
      messages: [{ t: 0.0 }],
      extraChannels: [{ channel_id: 7, topic: SIM_STATE_TOPIC }],
    })
    expect(() => mcapToTelemetryDataset(records, _summary())).toThrow(/multiple channels/)
  })

  it('throws McapNotSimStateError when the channel exists but carries no messages', () => {
    const records = _records({ messages: [] })
    expect(() => mcapToTelemetryDataset(records, _summary())).toThrow(/0 messages/)
  })

  it('throws when no channel records exist at all (empty archive)', () => {
    const recs: ArchiveRecord[] = [
      {
        type: 'header',
        library: 'jihad-py/test',
        profile: 'jihad-test',
        label: 'Empty',
        created_at: '2026-06-06T10:30:00Z',
      },
    ]
    expect(() => mcapToTelemetryDataset(recs, _summary())).toThrow(/no channels declared/)
  })

  it('reports the offending message index when a required field is missing', () => {
    const records = _records({
      messages: [
        { t: 0.0 },
        { t: 0.5 },
        { t: 1.0 }, // 3rd message — we'll drop a field here
      ],
    })
    // Drop `alt` from message #3 by mutating the record in place.
    const msgRecords = records.filter((r) => r.type === 'message') as ArchiveMessageRecord[]
    const data3 = msgRecords[2].data as Record<string, unknown>
    delete data3.alt

    expect(() => mcapToTelemetryDataset(records, _summary())).toThrow(/message #3\/3/)
  })

  it('reports a missing required NUMERIC field with its name', () => {
    const records = _records({
      messages: [{ t: 0.0 }],
    })
    const msgRecords = records.filter((r) => r.type === 'message') as ArchiveMessageRecord[]
    const data = msgRecords[0].data as Record<string, unknown>
    delete data.speed
    expect(() => mcapToTelemetryDataset(records, _summary())).toThrow(/"speed"/)
  })

  it('rejects NaN / Infinity in required fields (silent NaN would lie about the data — Rule #36)', () => {
    const recordsNan = _records({ messages: [{ t: 0.0 }] })
    const m1 = (recordsNan.filter((r) => r.type === 'message') as ArchiveMessageRecord[])[0]
    ;(m1.data as Record<string, unknown>).alt = NaN
    expect(() => mcapToTelemetryDataset(recordsNan, _summary())).toThrow(/"alt"/)

    const recordsInf = _records({ messages: [{ t: 0.0 }] })
    const m2 = (recordsInf.filter((r) => r.type === 'message') as ArchiveMessageRecord[])[0]
    ;(m2.data as Record<string, unknown>).q = Infinity
    expect(() => mcapToTelemetryDataset(recordsInf, _summary())).toThrow(/"q"/)
  })

  it('rejects payloads that are not JSON objects', () => {
    const records = _records({ messages: [{ t: 0.0 }] })
    const msg = (records.filter((r) => r.type === 'message') as ArchiveMessageRecord[])[0]
    msg.data = [1, 2, 3] // array — not a record
    expect(() => mcapToTelemetryDataset(records, _summary())).toThrow(/not a JSON object/)
  })

  it('rejects an invalid `phase` value with the valid-set hint', () => {
    const records = _records({ messages: [{ t: 0.0 }] })
    const msg = (records.filter((r) => r.type === 'message') as ArchiveMessageRecord[])[0]
    ;(msg.data as Record<string, unknown>).phase = 'launching' // not in enum
    expect(() => mcapToTelemetryDataset(records, _summary())).toThrow(/preflight\|boost\|coast/)
  })
})

describe('mcap-to-telemetry — label fallbacks', () => {
  it('falls back to the archive id when label + header label + timestamps are all empty', () => {
    const records = _records({ messages: [{ t: 0.0 }] })
    // Strip both header label AND header created_at so the fallback is
    // forced to land on the archive id with no timestamp suffix.
    const hdr = records.find((r) => r.type === 'header') as { label?: string; created_at?: string }
    if (hdr) {
      hdr.label = ''
      hdr.created_at = ''
    }
    const { label } = mcapToTelemetryDataset(records, _summary({ label: '', created_at: '' }))
    expect(label).toBe('arc-test-1')
  })

  it('trims and falls back when summary label is whitespace only — uses header label + timestamp', () => {
    const records = _records({ messages: [{ t: 0.0 }] })
    // Summary label is whitespace → falls through to the header label
    // ('Test run' from the default fixture), and the header's
    // `created_at` provides the timestamp suffix.
    const { label } = mcapToTelemetryDataset(
      records,
      _summary({ label: '   ', created_at: '' }),
    )
    expect(label).toBe('Test run · 2026-06-06 10:30')
  })
})

describe('mcap-to-telemetry — meta corner cases', () => {
  it('uses 0.05 s default dt when only one sample is present', () => {
    const records = _records({ messages: [{ t: 0.0 }] })
    const { dataset } = mcapToTelemetryDataset(records, _summary())
    expect(dataset.samples).toHaveLength(1)
    expect(dataset.meta.dtHistorySec).toBe(0.05)
    expect(dataset.meta.durationSec).toBe(0)
  })

  it('tracks the minimum altitude (preserves negative dips, Rule #51 D1-E)', () => {
    const records = _records({
      messages: [
        { t: 0.0, alt: 5.0 },
        { t: 1.0, alt: -12.0 }, // sea-skim dip
        { t: 2.0, alt: 100.0 },
      ],
    })
    const { dataset } = mcapToTelemetryDataset(records, _summary())
    expect(dataset.meta.minAltitudeM).toBe(-12.0)
    // Apogee stays the max.
    expect(dataset.meta.apogee_m).toBe(100.0)
  })
})
