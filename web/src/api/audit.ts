/**
 * /api/audit/* client.
 *
 * Append-only ledger of approval-gate events. Schemas mirror
 * `m13_py/server/audit.py`. Every Stage-N Review page calls `append()`
 * on sign-off; the Audit view fetches via `list()`.
 */
import { api } from './client'
import type { AuditAction } from '@/types/enums/workflow.generated'

export type { AuditAction } from '@/types/enums/workflow.generated'

// Mirrors `StageId` in `m13_py/server/audit.py`. `system` namespaces the
// non-stage events (auth, HIL mode switches, GCS arm/launch/command).
export type StageId =
  | 'vehicle'
  | 'mission'
  | 'gnc'
  | 'simulate'
  | 'verify'
  | 'hardware'
  | 'validate'
  | 'burn'
  | 'calibration'
  | 'diagnostic'
  | 'design'
  | 'system'

export interface AuditEntry {
  id: string
  ts: string
  actor: string
  stageId: StageId
  pageNumber: string
  action: AuditAction
  summary: string
  artifactHash?: string | null
  notes?: string | null
}

export interface AuditCreate {
  stageId: StageId
  pageNumber: string
  action: AuditAction
  summary: string
  artifactHash?: string | null
  notes?: string | null
}

export async function append(entry: AuditCreate): Promise<AuditEntry> {
  const res = await api.post<AuditEntry>('/audit', entry)
  return res.data
}

export async function list(opts?: { stageId?: StageId; limit?: number }): Promise<AuditEntry[]> {
  const params: Record<string, string> = {}
  if (opts?.stageId) params.stageId = opts.stageId
  if (opts?.limit) params.limit = String(opts.limit)
  const res = await api.get<AuditEntry[]>('/audit', { params })
  return res.data
}

export async function remove(entryId: string): Promise<void> {
  await api.delete(`/audit/${entryId}`)
}
