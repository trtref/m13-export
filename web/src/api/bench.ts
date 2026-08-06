/**
 * Bench API client (R5.0).
 *
 * Mirrors `py_glue/m13_py/server/bench/router.py`.
 *
 * Per `.windsurfrules` Rule #1 (Backend-First) the UI consumes only
 * what the backend exposes — no physics, no inferred status, no
 * client-side bench registry.
 */
import { api } from './client'

export type BenchStatus = 'available' | 'planned' | 'beta' | 'deprecated'
export type BenchVerdict = 'PASS' | 'FAIL' | 'ABORT'

export interface BenchEntry {
  id: string
  name: string
  title: string
  description: string
  phase: string
  dal: 'A' | 'B' | 'C' | 'D'
  status: BenchStatus
  layers: number[]
}

export interface BenchRunSummary {
  run_id: string
  bench: string
  verdict: BenchVerdict
  started_utc: string
  finished_utc: string
  artifact_sha256: string
  signed: boolean
}

export interface BenchRunDetail {
  metadata: {
    schema_version: number
    bench: string
    run_id: string
    unit_serial: string
    firmware_hash: string
    toolchain_version: string
    profile: string
    started_utc: string
    finished_utc: string
    verdict: BenchVerdict
    artifact_sha256: string
    signature: string | null
    public_key: string | null
  }
  data_csv_path: string
  metrics_json_path: string
  verify_ok: boolean
  verify_reason: string
}

export interface BenchMetricsJson {
  bench: string
  verdict: string
  row_count?: number
  thresholds: Array<{
    name: string
    relation: 'lt' | 'le' | 'gt' | 'ge' | 'inside'
    bound_low: number | null
    bound_high: number | null
    measured: number | null
    units: string
    passed: boolean
  }>
}

// ---- Hardware Twin (J-R5.0.10) ---------------------------------------------
// 'fts' REMOVED 2026-05-12 — fire-and-forget tactical scope, no RF
// uplink (HARDWARE_MASTER_PLAN.md v1.15). Mirror of
// `tools/mdb_codegen.py::VALID_COMPONENT_KINDS`.
export type ComponentKind =
  | 'fc' | 'imu' | 'gps' | 'baro' | 'mag' | 'pitot'
  | 'servo' | 'pyro' | 'power' | 'battery'
  | 'storage' | 'comms' | 'bus' | 'unknown'

export type ComponentStatus = 'pending' | 'running' | 'pass' | 'fail' | 'unknown'

export interface TwinComponent {
  id: string
  kind: ComponentKind
  label: string
  /**
   * R3.15.7-ext (SR-MDB-008) — surfaced from MDB.yaml when ``id`` matches
   * an MDB component. ``null`` for legacy slots that pre-date MDB.
   */
  dal?: 'A' | 'B' | 'C' | 'D' | null
  /**
   * Nominal rate in Hz. ``null`` when the slot is not in MDB; ``0``
   * means static / event-driven (pyro, storage).
   */
  rate_hz?: number | null
  /** SR identifiers attached to this slot in MDB.yaml. */
  srs_refs?: string[]
  bus: string | null
  bus_address: string | null
  position: [number, number, number]
  size: [number, number, number]
  status: ComponentStatus
  note: string | null
}

export interface TwinBus {
  id: string
  label: string
  members: string[]
  active: boolean
}

export interface TwinState {
  schema_version: number
  board_id: string
  active_bench: string | null
  components: TwinComponent[]
  buses: TwinBus[]
  last_update_utc: string
}

// ---- Endpoints --------------------------------------------------------------
export async function listBenches(): Promise<BenchEntry[]> {
  const { data } = await api.get<BenchEntry[]>('/bench/list')
  return data
}

export async function listRuns(unitSerial: string): Promise<BenchRunSummary[]> {
  const { data } = await api.get<BenchRunSummary[]>(`/bench/runs/${encodeURIComponent(unitSerial)}`)
  return data
}

export async function getRunDetail(unitSerial: string, runId: string): Promise<BenchRunDetail> {
  const { data } = await api.get<BenchRunDetail>(
    `/bench/run/${encodeURIComponent(unitSerial)}/${encodeURIComponent(runId)}`,
  )
  return data
}

export async function getRunMetrics(unitSerial: string, runId: string): Promise<BenchMetricsJson> {
  const { data } = await api.get<BenchMetricsJson>(
    `/bench/run/${encodeURIComponent(unitSerial)}/${encodeURIComponent(runId)}/metrics`,
  )
  return data
}

export async function getTwinState(opts: { bench?: string; unitSerial?: string } = {}): Promise<TwinState> {
  const params: Record<string, string> = {}
  if (opts.bench) params.bench = opts.bench
  if (opts.unitSerial) params.unit_serial = opts.unitSerial
  const { data } = await api.get<TwinState>('/bench/twin/state', { params })
  return data
}
