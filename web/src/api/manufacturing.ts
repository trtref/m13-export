/**
 * J-R2.8.7 — Manufacturing Traveler API client.
 *
 * Wraps the per-unit audit-chain endpoints served by
 * ``py_glue/m13_py/server/manufacturing_traveler.py`` (J-R2.8.5/6).
 *
 * Per User Rule #1 (Backend-First Discipline): every type below mirrors
 * the Pydantic response shape exactly. Adding a column to the
 * TravelerView grid means adding it to the FastAPI rollup first.
 *
 * @req SR-MAN-001
 * @req SR-MAN-003
 */
import { api } from './client'

// ─── Enums (mirror UNIT_KINDS / EVENT_ACTIONS in manufacturing_traveler.py)
// Keep ORDER stable — UI selects render in this sequence.
export const UNIT_KINDS = [
  'pixhawk_6x',
  'featherweight_pyro',
  'arm_switch',
  'jihad_pyro_shield_v1',
  'pyro_initiator',
  'battery_lipo',
  'integrated_flight_unit',
] as const
export type UnitKind = typeof UNIT_KINDS[number]

export const EVENT_ACTIONS = [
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
] as const
export type EventAction = typeof EVENT_ACTIONS[number]

export type TravelerState =
  | 'in_progress'
  | 'quarantined'
  | 'shipped'
  | 'scrapped'

// ─── Types (mirror Pydantic response shapes)

export interface TravelerRow {
  jihad_serial: string
  unit_kind: UnitKind | string  // tolerate forward-compat
  action: EventAction | string
  actor: string
  timestamp: string
  notes: string
  payload: Record<string, unknown>
  prev_hash: string
  entry_hash: string
  seq: number
}

export interface TravelerHistory {
  jihad_serial: string
  unit_kind: UnitKind | string
  vendor_serial: string
  received_by: string
  received_at: string
  pcb_revision: string
  firmware_lock: string
  bom_csv_sha256: string
  current_state: TravelerState
  in_quarantine: boolean
  is_shipped: boolean
  is_scrapped: boolean
  minor_failure_count: number
  last_event_at: string
  last_event_action: EventAction | string
  rows: TravelerRow[]
}

export interface TravelerSummary {
  jihad_serial: string
  unit_kind: UnitKind | string
  vendor_serial: string
  received_at: string
  current_state: TravelerState
  last_event_at: string
  last_event_action: EventAction | string
  event_count: number
}

export interface TravelersListResponse {
  units: TravelerSummary[]
  total: number
}

// ─── Request bodies

export interface SerializeRequest {
  unit_kind: UnitKind
  vendor_serial: string
  pcb_revision?: string
  firmware_lock?: string
  batch_qc_passed: boolean
  batch_qc_notes?: string
  received_by: string
  bom_csv_sha256?: string
}

export interface SerializeResponse {
  jihad_serial: string
  received_at: string
  entry_hash: string
  row: TravelerRow
}

export interface EventRequest {
  action: EventAction
  actor: string
  notes?: string
  payload?: Record<string, unknown>
}

export interface EventResponse {
  jihad_serial: string
  entry_hash: string
  row: TravelerRow
}

// ─── Endpoints

export async function serializeUnit(
  body: SerializeRequest,
): Promise<SerializeResponse> {
  const r = await api.post<SerializeResponse>('/manufacturing/serialize', body)
  return r.data
}

export async function appendEvent(
  jihad_serial: string,
  body: EventRequest,
): Promise<EventResponse> {
  const r = await api.post<EventResponse>(
    `/manufacturing/traveler/${jihad_serial}/event`,
    body,
  )
  return r.data
}

export async function fetchTravelerHistory(
  jihad_serial: string,
): Promise<TravelerHistory> {
  const r = await api.get<TravelerHistory>(
    `/manufacturing/traveler/${jihad_serial}`,
  )
  return r.data
}

export async function fetchTravelersList(): Promise<TravelersListResponse> {
  const r = await api.get<TravelersListResponse>('/manufacturing/travelers')
  return r.data
}

// ─── Presentation helpers (pure functions — directly testable)

/** UI-facing label for a unit kind. Renderer uses this for buttons + grid headers. */
export const UNIT_KIND_LABELS: Record<UnitKind, string> = {
  pixhawk_6x:             'Pixhawk 6X',
  featherweight_pyro:     'Featherweight Pyro',
  arm_switch:             'Arm Switch',
  jihad_pyro_shield_v1:   'JIHAD Pyro Shield v1',
  pyro_initiator:         'Pyro Initiator',
  battery_lipo:           'LiPo Battery',
  integrated_flight_unit: 'Integrated Flight Unit',
}

/** CSS class for the state pill in the TravelerView grid. */
export function stateClass(state: TravelerState): string {
  switch (state) {
    case 'shipped':    return 'state-pill state-shipped'
    case 'quarantined': return 'state-pill state-quarantined'
    case 'scrapped':   return 'state-pill state-scrapped'
    case 'in_progress':
    default:           return 'state-pill state-in-progress'
  }
}

/** Human-friendly label for a state. */
export function stateLabel(state: TravelerState): string {
  switch (state) {
    case 'shipped':     return 'Shipped'
    case 'quarantined': return 'Quarantined'
    case 'scrapped':    return 'Scrapped'
    case 'in_progress': return 'In progress'
  }
}

/** True iff a unit may still accept new events (chain is not terminal). */
export function isAppendable(state: TravelerState): boolean {
  return state === 'in_progress' || state === 'quarantined'
}
