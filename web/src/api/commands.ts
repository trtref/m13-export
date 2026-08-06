/**
 * Read-only command-verifier history client (Phase 0B containment).
 *
 * Mirrors `py_glue/m13_py/server/command_verifier.py` and the underlying
 * C++ ``jihad::command::CommandVerifier`` 5-stage state machine.
 *
 * Backend-First (Rule #1) + Backend-as-Truth for DAL ≥ B (Rule #3) — the
 * The UI may inspect recorded snapshots, but exposes no command-loading or
 * state-transition mutation. Operational command issuance is outside the
 * contained FlightExecutionPackage v2 authority chain.
 */
import { api } from './client'

// ---------------------------------------------------------------------------
// Stage enum + predicates
// ---------------------------------------------------------------------------

export type CommandStage =
  | 'Loaded'
  | 'Uplinked'
  | 'AckedByFc'
  | 'Executing'
  | 'Completed'
  // Terminal failure states.
  | 'Timeout'
  | 'Nack'
  | 'Rejected'
  | 'Failed'

export const FORWARD_STAGES: CommandStage[] = [
  'Loaded',
  'Uplinked',
  'AckedByFc',
  'Executing',
  'Completed',
]

export const TERMINAL_FAILURE_STAGES: CommandStage[] = [
  'Timeout',
  'Nack',
  'Rejected',
  'Failed',
]

export function isTerminalFailure(s: CommandStage): boolean {
  return TERMINAL_FAILURE_STAGES.includes(s)
}

export function isTerminalSuccess(s: CommandStage): boolean {
  return s === 'Completed'
}

export function isTerminal(s: CommandStage): boolean {
  return isTerminalSuccess(s) || isTerminalFailure(s)
}

/** 0..4 ranking for the linear progress bar (terminal failures map back to last forward stage). */
export function stageProgressIndex(s: CommandStage): number {
  const idx = FORWARD_STAGES.indexOf(s)
  if (idx >= 0) return idx
  // Terminal failures keep the bar at the last forward index reached.
  // We don't know which one without more context; default to 0 so the UI
  // shows a stub bar with the failure badge alongside.
  return 0
}

// ---------------------------------------------------------------------------
// Wire types (1:1 with Pydantic models)
// ---------------------------------------------------------------------------

export interface CommandTimeoutsDTO {
  uplink_to_ack_ms: number
  ack_to_executing_ms: number
  executing_to_done_ms: number
}

export interface CommandTransitionEventDTO {
  seq_id: number
  from_stage: CommandStage
  to_stage: CommandStage
  /**
   * Monotonic microseconds since the server's boot.
   *
   * NOT nanoseconds (J-R7.RULE14.COMMAND-VERIFIER.TIMESTAMP-FIX, 2026-06-06).
   * JS `Number` loses precision above 2^53-1 (~9.007e15); nanoseconds overflow
   * after ~104 days of server uptime. Microseconds give ~285 years of headroom
   * while preserving every bit of resolution the 500 / 1000 / 30000 ms protocol
   * thresholds (Yamcs PUS-1) need. The C++ `CommandVerifier` is unchanged
   * internally — only the wire boundary uses µs.
   */
  timestamp_us: number
  reason: string | null
}

export interface CommandSnapshot {
  seq_id: number
  kind: string
  stage: CommandStage
  payload: Record<string, unknown>
  timeouts_ms: CommandTimeoutsDTO
  /** Microseconds since boot — see `CommandTransitionEventDTO.timestamp_us`. */
  last_transition_us: number
  last_event: CommandTransitionEventDTO | null
  is_terminal: boolean
  is_terminal_success: boolean
  is_terminal_failure: boolean
  created_at: string
  created_by: string
}

export interface CommandsResponse {
  commands: CommandSnapshot[]
}

// ---------------------------------------------------------------------------
// Endpoints
// ---------------------------------------------------------------------------

export async function listCommands(): Promise<CommandsResponse> {
  const { data } = await api.get<CommandsResponse>('/commands')
  return data
}

export async function getCommand(
  seqId: number,
): Promise<CommandSnapshot> {
  const { data } = await api.get<CommandSnapshot>(`/commands/${seqId}`)
  return data
}
