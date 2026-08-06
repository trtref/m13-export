/**
 * Vitest unit tests for the /api/mcap client (R5.13).
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { api } from '../client'
import {
  computeParity,
  extractHeader,
  extractMessages,
  fetchAllRecords,
  getArchive,
  indexChannels,
  listArchives,
  parseJsonl,
  type ArchiveMessageRecord,
  type ArchiveSummary,
  type ParityReport,
} from '../mcap'

beforeEach(() => {
  vi.restoreAllMocks()
})

function _summary(overrides: Partial<ArchiveSummary> = {}): ArchiveSummary {
  return {
    archive_id: 'a1b2c3',
    label: 'demo',
    profile: 'jihad-r5.13',
    library: 'jihad-py/test',
    created_at: '2026-01-01T00:00:00Z',
    finalized_at: '2026-01-01T00:01:00Z',
    is_open: false,
    message_count: 10,
    schema_count: 1,
    channel_count: 1,
    duration_ns: 1_000_000_000,
    bytes_on_disk: 4096,
    ...overrides,
  }
}

// ---------------------------------------------------------------------------
// Endpoints
// ---------------------------------------------------------------------------

describe('mcap — listArchives', () => {
  it('GETs /mcap and returns the archive list', async () => {
    const body = { archives: [_summary()] }
    const spy = vi.spyOn(api, 'get').mockResolvedValue({ data: body } as never)
    const out = await listArchives()
    expect(spy).toHaveBeenCalledWith('/mcap')
    expect(out.archives).toHaveLength(1)
    expect(out.archives[0].archive_id).toBe('a1b2c3')
  })
})

describe('mcap — getArchive', () => {
  it('GETs /mcap/{id} with URI-encoded archive_id', async () => {
    const spy = vi
      .spyOn(api, 'get')
      .mockResolvedValue({ data: _summary({ archive_id: 'wxyz' }) } as never)
    await getArchive('wxyz')
    expect(spy).toHaveBeenCalledWith('/mcap/wxyz')
  })
})

describe('mcap — computeParity', () => {
  it('POSTs both archive ids + threshold to /mcap/parity', async () => {
    const fake: ParityReport = {
      archive_a: 'a',
      archive_b: 'b',
      threshold: 1e-6,
      overall_rms: 0.0,
      overall_max_abs: 0.0,
      matched_messages: 4,
      unmatched_a: 0,
      unmatched_b: 0,
      unmatched_topics: [],
      topics: [],
      is_within_threshold: true,
    }
    const spy = vi
      .spyOn(api, 'post')
      .mockResolvedValue({ data: fake } as never)
    const out = await computeParity('a', 'b', 1e-6)
    expect(spy).toHaveBeenCalledWith('/mcap/parity', {
      archive_a: 'a',
      archive_b: 'b',
      threshold: 1e-6,
    })
    expect(out.is_within_threshold).toBe(true)
  })
})

describe('mcap — fetchAllRecords', () => {
  it('GETs /mcap/{id}/messages with text response and parses JSONL', async () => {
    const blob = [
      '{"type":"header","library":"x","profile":"y","label":"z","created_at":"t"}',
      '{"type":"channel","channel_id":1,"schema_id":1,"topic":"/t","message_encoding":"json"}',
      '{"type":"message","channel_id":1,"publish_time_ns":100,"log_time_ns":100,"sequence":0,"data":{"v":1}}',
    ].join('\n')
    const spy = vi
      .spyOn(api, 'get')
      .mockResolvedValue({ data: blob } as never)
    const records = await fetchAllRecords('zzzz')
    expect(spy).toHaveBeenCalledWith('/mcap/zzzz/messages', expect.objectContaining({
      responseType: 'text',
    }))
    expect(records).toHaveLength(3)
    expect(records[0].type).toBe('header')
  })
})

// ---------------------------------------------------------------------------
// Pure helpers
// ---------------------------------------------------------------------------

describe('mcap — parseJsonl', () => {
  it('skips blank lines + malformed JSON', () => {
    const input =
      '{"type":"header","library":"x","profile":"y","label":"z","created_at":"t"}\n' +
      '\n' +
      '<not-json>\n' +
      '{"type":"channel","channel_id":1,"schema_id":1,"topic":"/t","message_encoding":"json"}\n'
    const out = parseJsonl(input)
    expect(out).toHaveLength(2)
    expect(out[0].type).toBe('header')
    expect(out[1].type).toBe('channel')
  })
})

describe('mcap — indexChannels', () => {
  it('keys channels by channel_id', () => {
    const records = parseJsonl(
      [
        '{"type":"channel","channel_id":1,"schema_id":1,"topic":"/state","message_encoding":"json"}',
        '{"type":"channel","channel_id":2,"schema_id":1,"topic":"/cmd","message_encoding":"json"}',
        '{"type":"message","channel_id":1,"publish_time_ns":1,"log_time_ns":1,"sequence":0,"data":{}}',
      ].join('\n'),
    )
    const idx = indexChannels(records)
    expect(idx[1].topic).toBe('/state')
    expect(idx[2].topic).toBe('/cmd')
    expect(Object.keys(idx)).toHaveLength(2)
  })
})

describe('mcap — extractMessages', () => {
  it('returns messages sorted by publish_time_ns ascending', () => {
    const records = parseJsonl(
      [
        '{"type":"channel","channel_id":1,"schema_id":1,"topic":"/t","message_encoding":"json"}',
        '{"type":"message","channel_id":1,"publish_time_ns":300,"log_time_ns":300,"sequence":2,"data":{}}',
        '{"type":"message","channel_id":1,"publish_time_ns":100,"log_time_ns":100,"sequence":0,"data":{}}',
        '{"type":"message","channel_id":1,"publish_time_ns":200,"log_time_ns":200,"sequence":1,"data":{}}',
      ].join('\n'),
    )
    const msgs: ArchiveMessageRecord[] = extractMessages(records)
    expect(msgs.map((m) => m.publish_time_ns)).toEqual([100, 200, 300])
  })
})

describe('mcap — extractHeader', () => {
  it('returns the first header record', () => {
    const records = parseJsonl(
      '{"type":"header","library":"x","profile":"y","label":"z","created_at":"t"}',
    )
    const h = extractHeader(records)
    expect(h).not.toBeNull()
    expect(h?.label).toBe('z')
  })

  it('returns null when no header is present', () => {
    expect(extractHeader([])).toBeNull()
  })
})
