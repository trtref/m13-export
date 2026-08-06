/**
 * /api/template/validate client — Phase 10 C1..C14 clauses.
 *
 * The DTO mirrors the C++ ``jihad::templates::TemplateInput`` struct.
 * Used by Stage 1 wizard pages to render live PASS/WARN/FAIL badges.
 */
import { api } from './client'

export interface TemplateInputDTO {
  name: string
  family: string
  stages: number

  mass_dry: number
  mass_propellant: number

  Ixx_full: number
  Iyy_full: number
  Izz_full: number
  Ixy_full?: number
  Ixz_full?: number
  Iyz_full?: number
  Ixx_empty: number
  Iyy_empty: number
  Izz_empty: number

  xcg_full: number
  xcg_empty: number

  S_ref: number
  L_ref: number
  D_body: number

  xcp_full?: number
  xcp_empty?: number

  thrust_times_s: number[]
  thrust_newton: number[]
  burn_time_s: number

  fin_count: number
  actuator_count: number

  loop_rate_hz: number
  dt_sim_s: number
  duration_s: number

  frame_ned_declared?: boolean
  frame_body_declared?: boolean

  seeker_enabled?: boolean
  seeker_kind?: string
}

export type ClauseSeverity = 'info' | 'warning' | 'error'

export interface ClauseResult {
  clause_id: number
  severity: ClauseSeverity
  code: string
  message: string
}

export interface TemplateValidationReport {
  valid: boolean
  error_count: number
  warning_count: number
  info_count: number
  results: ClauseResult[]
}

/** Validate a vehicle template against the 14 clauses (C1..C14). */
export async function validateTemplate(
  dto: TemplateInputDTO,
): Promise<TemplateValidationReport> {
  const res = await api.post<TemplateValidationReport>(
    '/template/validate',
    dto,
  )
  return res.data
}
