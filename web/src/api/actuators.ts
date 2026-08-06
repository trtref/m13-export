/**
 * /api/actuators/* client — Phase 10 Actuator Library.
 *
 * Mirrors the Pydantic schemas in `py_glue/m13_py/server/actuator_library.py`.
 * Consumed by Stage 1.4 (fin-actuator picker) and Stage 6.4 (actuator test).
 */
import { api } from './client'

export type ActuatorInterface = 'CAN' | 'PWM' | 'UART' | 'RS-485'

export interface ActuatorSpec {
  id: string
  name: string
  manufacturer: string
  interface: ActuatorInterface
  protocol: string
  mass_g: number
  dimensions_mm: [number, number, number]
  voltage_v: number
  torque_max_Nm: number

  delta_min_deg: number
  delta_max_deg: number
  rate_max_dps: number

  model_order: 1 | 2
  tau_servo_s: number
  wn_rad_s: number
  zeta_wn: number
  delay_steps: number
  delay_buffer_size: number

  encoder_resolution_deg: number
  backlash_deg: number

  notes?: string | null
}

export interface ActuatorLibraryResponse {
  version: number
  count: number
  actuators: ActuatorSpec[]
}

export interface ValidateReferenceResponse {
  actuator_ref: string
  valid: boolean
  resolved: ActuatorSpec | null
  known_ids: string[]
}

/** Fetch the full registry (cached once per page load). */
export async function fetchLibrary(): Promise<ActuatorLibraryResponse> {
  const res = await api.get<ActuatorLibraryResponse>('/actuators/library')
  return res.data
}

/** Fetch a single actuator spec or throw on 404. */
export async function fetchActuator(id: string): Promise<ActuatorSpec> {
  const res = await api.get<ActuatorSpec>(`/actuators/library/${encodeURIComponent(id)}`)
  return res.data
}

/** Check whether ``actuatorRef`` resolves to a known library entry. */
export async function validateReference(
  actuatorRef: string,
): Promise<ValidateReferenceResponse> {
  const res = await api.post<ValidateReferenceResponse>(
    '/actuators/validate-reference',
    { actuator_ref: actuatorRef },
  )
  return res.data
}
