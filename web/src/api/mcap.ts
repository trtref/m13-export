/**
 * MCAP archive API client (R5.13).
 *
 * Mirrors `py_glue/m13_py/server/mcap_archive.py` and
 * `py_glue/m13_py/server/mcap_parity.py`.
 *
 * The current backend ships JSONL archives (one record per line); this
 * client streams them back via `fetch()` so the UI can iterate without
 * pulling everything into memory at once.
 *
 * Backend-First (Rule #1): the UI never decides which messages belong
 * to a topic — it asks the server for the channel/schema records and
 * groups by `channel_id`.
 */
import { api } from './client'

// ---------------------------------------------------------------------------
// Wire format — record types (one of)
// ---------------------------------------------------------------------------

export interface ArchiveHeader {
  type: 'header'
  library: string
  profile: string
  label: string
  created_at: string
}

export interface ArchiveSchemaRecord {
  type: 'schema'
  schema_id: number
  name: string
  encoding: string
  schema_text?: string | null
}

export interface ArchiveChannelRecord {
  type: 'channel'
  channel_id: number
  schema_id: number
  topic: string
  message_encoding: string
}

export interface ArchiveMessageRecord {
  type: 'message'
  channel_id: number
  publish_time_ns: number
  log_time_ns: number
  sequence: number
  data: unknown
}

export interface ArchiveFooterRecord {
  type: 'footer'
  message_count: number
  duration_ns: number
  finalized_at: string
}

export type ArchiveRecord =
  | ArchiveHeader
  | ArchiveSchemaRecord
  | ArchiveChannelRecord
  | ArchiveMessageRecord
  | ArchiveFooterRecord

// ---------------------------------------------------------------------------
// Wire format — summary
// ---------------------------------------------------------------------------

export interface ArchiveSummary {
  archive_id: string
  label: string
  profile: string
  library: string
  created_at: string
  finalized_at: string | null
  is_open: boolean
  message_count: number
  schema_count: number
  channel_count: number
  duration_ns: number
  bytes_on_disk: number
}

export interface ArchiveListResponse {
  archives: ArchiveSummary[]
}

// ---------------------------------------------------------------------------
// Wire format — parity
// ---------------------------------------------------------------------------

export interface FieldStat {
  path: string
  samples: number
  rms: number
  max_abs: number
  first_divergence_ns: number | null
}

export interface TopicReport {
  topic: string
  channel_id_a: number
  channel_id_b: number
  matched: number
  unmatched_a: number
  unmatched_b: number
  fields: FieldStat[]
}

export interface ParityReport {
  archive_a: string
  archive_b: string
  threshold: number
  overall_rms: number
  overall_max_abs: number
  matched_messages: number
  unmatched_a: number
  unmatched_b: number
  unmatched_topics: string[]
  topics: TopicReport[]
  is_within_threshold: boolean
}

// ---------------------------------------------------------------------------
// Endpoints
// ---------------------------------------------------------------------------

export async function listArchives(): Promise<ArchiveListResponse> {
  const { data } = await api.get<ArchiveListResponse>('/mcap')
  return data
}

export async function getArchive(
  archiveId: string,
): Promise<ArchiveSummary> {
  const { data } = await api.get<ArchiveSummary>(
    `/mcap/${encodeURIComponent(archiveId)}`,
  )
  return data
}

export async function computeParity(
  archiveA: string,
  archiveB: string,
  threshold = 0.0,
): Promise<ParityReport> {
  const { data } = await api.post<ParityReport>('/mcap/parity', {
    archive_a: archiveA,
    archive_b: archiveB,
    threshold,
  })
  return data
}

/**
 * Upload an external file (CSV or JSONL) as an MCAP archive.
 *
 * CSV files are automatically converted to /sim/state archives on the
 * server. Supports golden CSV format (pos_n/vel_n/qw/…), SnapshotOut
 * format (alt/speed/pitch/…), and generic column aliases.
 */
export async function uploadFile(
  file: File,
  label?: string,
): Promise<ArchiveSummary> {
  const formData = new FormData()
  formData.append('file', file)
  if (label) {
    formData.append('label', label)
  }
  const { data } = await api.post<ArchiveSummary>('/mcap/upload', formData, {
    headers: { 'Content-Type': 'multipart/form-data' },
  })
  return data
}

/**
 * Fetch every record in an archive as a single JSONL string + parse line-by-line.
 *
 * Because the JSONL stream is bounded by `message_count` (typically ≤ 100k
 * messages per archive in our profile), pulling it in one shot is fine
 * for the v0 replay UI. A streaming variant can come later if archives
 * grow beyond memory budgets.
 */
export async function fetchAllRecords(
  archiveId: string,
): Promise<ArchiveRecord[]> {
  const { data } = await api.get<string>(
    `/mcap/${encodeURIComponent(archiveId)}/messages`,
    {
      // Force string body so we can split by newline ourselves; axios
      // would otherwise try to JSON-parse the first line and choke on
      // the rest.
      responseType: 'text',
      transformResponse: (raw: string) => raw,
    },
  )
  return parseJsonl(data)
}

/** Parse a JSONL blob into typed records (ignoring blank or malformed lines). */
export function parseJsonl(blob: string): ArchiveRecord[] {
  const out: ArchiveRecord[] = []
  for (const line of blob.split('\n')) {
    const trimmed = line.trim()
    if (!trimmed) continue
    try {
      const rec = JSON.parse(trimmed) as ArchiveRecord
      if (rec && typeof rec === 'object' && 'type' in rec) {
        out.push(rec)
      }
    } catch {
      // Skip malformed lines silently; the recorder writes complete
      // lines atomically, so anything malformed is a foreign edit.
    }
  }
  return out
}

// ---------------------------------------------------------------------------
// Helpers used by the replay composable
// ---------------------------------------------------------------------------

/**
 * Build a `(channel_id) → topic` lookup so per-topic panes can resolve
 * the human-readable name without a full table walk.
 */
export function indexChannels(
  records: ArchiveRecord[],
): Record<number, ArchiveChannelRecord> {
  const out: Record<number, ArchiveChannelRecord> = {}
  for (const rec of records) {
    if (rec.type === 'channel') out[rec.channel_id] = rec
  }
  return out
}

/** Slice every message record + sort by publish_time_ns ascending. */
export function extractMessages(
  records: ArchiveRecord[],
): ArchiveMessageRecord[] {
  const msgs: ArchiveMessageRecord[] = []
  for (const rec of records) {
    if (rec.type === 'message') msgs.push(rec)
  }
  msgs.sort((a, b) => a.publish_time_ns - b.publish_time_ns)
  return msgs
}

/**
 * Pull the **first** record of `type === 'header'` (or null when missing).
 * The recorder guarantees exactly one header per archive at byte 0.
 */
export function extractHeader(
  records: ArchiveRecord[],
): ArchiveHeader | null {
  for (const rec of records) {
    if (rec.type === 'header') return rec
  }
  return null
}
