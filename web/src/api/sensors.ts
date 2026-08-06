/**
 * /api/sensors/* client (J-R7.9.1).
 *
 * Mirrors Pydantic models in `py_glue/m13_py/server/sensor_library.py`.
 * Consumed by Stage 3.1 (Sensor Suite picker) when mode != 'ideal'.
 */
import { api } from './client'

export type SensorKind = 'imu' | 'baro' | 'mag' | 'gps'

export interface ImuSpec {
  id: string
  name: string
  manufacturer: string
  kind: 'imu'
  gyro_noise_density_dps_rthz: number
  accel_noise_density_ug_rthz: number
  gyro_bias_stability_dph: number
  accel_bias_stability_mg: number
  gyro_dynamic_range_dps: number
  accel_dynamic_range_g: number
  bandwidth_hz: number
  update_rate_hz: number
  notes?: string | null
}

export interface BaroSpec {
  id: string
  name: string
  manufacturer: string
  kind: 'baro'
  noise_rms_pa: number
  bias_drift_pa_per_s?: number | null
  update_rate_hz: number
  notes?: string | null
}

export interface MagSpec {
  id: string
  name: string
  manufacturer: string
  kind: 'mag'
  noise_rms_nt: number
  bias_nt?: number | null
  update_rate_hz: number
  notes?: string | null
}

export interface GpsSpec {
  id: string
  name: string
  manufacturer: string
  kind: 'gps'
  pos_noise_m: number
  vel_noise_mps: number
  update_rate_hz: number
  latency_ms: number
  notes?: string | null
}

export type SensorChipSpec = ImuSpec | BaroSpec | MagSpec | GpsSpec

export interface SensorLibraryResponse {
  version: number
  count: number
  sensors: {
    imu: ImuSpec[]
    baro: BaroSpec[]
    mag: MagSpec[]
    gps: GpsSpec[]
  }
}

export interface ValidateReferenceResponse {
  kind: SensorKind
  chip_ref: string
  valid: boolean
  resolved: SensorChipSpec | null
  known_ids: string[]
}

/** Fetch the full sensor registry (cached once per page load). */
export async function fetchSensorLibrary(): Promise<SensorLibraryResponse> {
  const res = await api.get<SensorLibraryResponse>('/sensors/library')
  return res.data
}

/** Fetch a single chip spec by (kind, id) or throw on 404. */
export async function fetchSensorChip(
  kind: SensorKind,
  id: string,
): Promise<SensorChipSpec> {
  const res = await api.get<SensorChipSpec>(
    `/sensors/library/${encodeURIComponent(kind)}/${encodeURIComponent(id)}`,
  )
  return res.data
}

/** Check whether (kind, chip_ref) resolves to a known library entry. */
export async function validateSensorReference(
  kind: SensorKind,
  chipRef: string,
): Promise<ValidateReferenceResponse> {
  const res = await api.post<ValidateReferenceResponse>(
    '/sensors/validate-reference',
    { kind, chip_ref: chipRef },
  )
  return res.data
}
