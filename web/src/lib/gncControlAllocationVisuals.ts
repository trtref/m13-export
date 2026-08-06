import type { AcceptanceReport } from '@/api/sim'
import type {
  GncTraceSample,
  GncTraceVec3,
  GncTraceVec4,
  TelemetryDataset,
  TelemetrySample,
} from '@/lib/mock-telemetry'
import type { AllocationBackend, GuidanceOutputDomainName } from '@/types/gnc'

const RAD_TO_DEG = 180 / Math.PI

export interface VisualValue {
  available: boolean
  value: number | null
  unit: string
  label: string
  source: string
  contextual?: boolean
}

export interface ClosedLoopVisualSnapshot {
  source: 'run-trace' | 'none'
  timeS: number | null
  domain: GuidanceOutputDomainName | null
  command: VisualValue
  error: VisualValue
  controller: VisualValue
  actuator: VisualValue
  response: VisualValue
  directFinBypass: boolean
  controllerSaturated: boolean
  finPositionSaturationCount: number
  finRateSaturationCount: number
  margins: {
    gainDb: number | null
    phaseDeg: number | null
    gainPass: boolean | null
    phasePass: boolean | null
    source: string
  }
}

export interface AllocationVisualSnapshot {
  source: 'run-trace' | 'configuration'
  timeS: number | null
  backend: AllocationBackend | null
  requestedMomentBodyNm: GncTraceVec3 | null
  requestedMomentNormNm: number | null
  qbarPa: number | null
  finCommandDeg: number[]
  finActualDeg: number[]
  finPositionSaturated: boolean[]
  finRateSaturated: boolean[]
  finTravelUsage: number | null
  tvcCommandDeg: number[]
  tvcTravelUsage: number | null
  rcsPulseCount: number | null
  rcsPulseL1: number | null
  qCrossoverPosition: number | null
  activeChannels: Array<'fins' | 'tvc-command' | 'rcs'>
}

function finite(value: unknown): value is number {
  return typeof value === 'number' && Number.isFinite(value)
}

function finiteVector(values: unknown, length?: number): number[] | null {
  if (!Array.isArray(values) || (length !== undefined && values.length < length)) return null
  const result = values.map(Number)
  return result.every(finite) ? result : null
}

function vectorNorm(values: readonly number[] | null): number | null {
  if (!values || !values.length || !values.every(finite)) return null
  return Math.hypot(...values)
}

function maxAbs(values: readonly number[] | null): number | null {
  if (!values || !values.length || !values.every(finite)) return null
  return Math.max(...values.map(Math.abs))
}

function unavailable(label: string, source: string): VisualValue {
  return { available: false, value: null, unit: '', label, source }
}

function value(
  numeric: number | null,
  unit: string,
  label: string,
  source: string,
  contextual = false,
): VisualValue {
  return finite(numeric)
    ? { available: true, value: numeric, unit, label, source, contextual }
    : unavailable(label, source)
}

function latestTrace(dataset: TelemetryDataset | null | undefined): GncTraceSample | null {
  const rows = dataset?.gncTrace
  if (!rows?.length) return null
  for (let index = rows.length - 1; index >= 0; index -= 1) {
    const row = rows[index]
    if (row && finite(row.t)) return row
  }
  return null
}

function nearestSample(
  dataset: TelemetryDataset | null | undefined,
  timeS: number,
): TelemetrySample | null {
  const rows = dataset?.samples ?? []
  let match: TelemetrySample | null = null
  let distance = Number.POSITIVE_INFINITY
  for (const row of rows) {
    if (!finite(row.t)) continue
    const nextDistance = Math.abs(row.t - timeS)
    if (nextDistance < distance) {
      distance = nextDistance
      match = row
    }
  }
  return match
}

function normalizedQuaternion(values: unknown): GncTraceVec4 | null {
  const q = finiteVector(values, 4)
  if (!q) return null
  const norm = Math.hypot(q[0], q[1], q[2], q[3])
  if (!finite(norm) || norm <= Number.EPSILON) return null
  return [q[0] / norm, q[1] / norm, q[2] / norm, q[3] / norm]
}

function quaternionAngleDeg(a: unknown, b?: unknown): number | null {
  const qa = normalizedQuaternion(a)
  if (!qa) return null
  if (b === undefined) {
    return 2 * Math.acos(Math.min(1, Math.abs(qa[0]))) * RAD_TO_DEG
  }
  const qb = normalizedQuaternion(b)
  if (!qb) return null
  const dot = Math.abs(qa[0] * qb[0] + qa[1] * qb[1] + qa[2] * qb[2] + qa[3] * qb[3])
  return 2 * Math.acos(Math.min(1, dot)) * RAD_TO_DEG
}

function selectedDomain(row: GncTraceSample): GuidanceOutputDomainName | null {
  const domains = row.guidance.controller_selected_output_domains
  return Array.isArray(domains) && domains.length > 0 ? domains[0] ?? null : null
}

function commandValue(row: GncTraceSample, domain: GuidanceOutputDomainName | null): VisualValue {
  if (domain === 'body_rate' && row.guidance.has_omega_cmd) {
    return value(vectorNorm(finiteVector(row.guidance.omega_cmd, 3)), 'rad/s', '|ω cmd|', 'guidance.omega_cmd')
  }
  if (domain === 'attitude_quaternion' && row.guidance.has_quat_cmd) {
    return value(quaternionAngleDeg(row.guidance.quat_cmd), 'deg', 'θ cmd', 'guidance.quat_cmd')
  }
  if (domain === 'direct_fin' && row.guidance.has_fin_cmd_direct) {
    const command = finiteVector(row.guidance.fin_cmd_direct, 4)
    const max = maxAbs(command)
    return value(max == null ? null : max * RAD_TO_DEG, 'deg', 'max δ cmd', 'guidance.fin_cmd_direct')
  }
  if (domain === 'acceleration_ned' && row.guidance.has_accel_cmd) {
    return value(vectorNorm(finiteVector(row.guidance.accel_cmd_ned, 3)), 'm/s²', '|a cmd|', 'guidance.accel_cmd_ned')
  }
  if (domain === 'angular_acceleration_body' && row.guidance.has_angular_accel_cmd) {
    return value(vectorNorm(finiteVector(row.guidance.angular_accel_cmd_body, 3)), 'rad/s²', '|α cmd|', 'guidance.angular_accel_cmd_body')
  }
  if (domain === 'altitude_setpoint' && row.guidance.has_alt_setpoint) {
    return value(row.guidance.alt_setpoint_m ?? null, 'm', 'h setpoint', 'guidance.alt_setpoint_m')
  }
  if (domain === 'thrust' && row.guidance.has_thrust_cmd) {
    return value(row.guidance.thrust_cmd, 'N', 'thrust cmd', 'guidance.thrust_cmd')
  }
  return unavailable('command unavailable', 'controller_selected_output_domains')
}

function responseAndError(
  row: GncTraceSample,
  sample: TelemetrySample | null,
  domain: GuidanceOutputDomainName | null,
): { response: VisualValue; error: VisualValue } {
  if (domain === 'body_rate' && row.guidance.has_omega_cmd) {
    const command = finiteVector(row.guidance.omega_cmd, 3)
    const response = finiteVector(sample?.omega_body, 3)
    const error = command && response
      ? command.map((entry, index) => entry - response[index])
      : null
    return {
      response: value(vectorNorm(response), 'rad/s', '|ω body|', 'samples.omega_body'),
      error: value(vectorNorm(error), 'rad/s', '|ω error|', 'omega_cmd − omega_body'),
    }
  }
  if (domain === 'attitude_quaternion' && row.guidance.has_quat_cmd) {
    const responseQuat = sample?.quat_body_to_launch_ned
    return {
      response: value(quaternionAngleDeg(responseQuat), 'deg', 'θ body', 'samples.quat_body_to_launch_ned'),
      error: value(quaternionAngleDeg(row.guidance.quat_cmd, responseQuat), 'deg', 'attitude error', 'quaternion angular difference'),
    }
  }
  if (domain === 'direct_fin' && row.guidance.has_fin_cmd_direct) {
    const command = finiteVector(row.guidance.fin_cmd_direct, 4)
    const response = finiteVector(sample?.fin_deflections)
    const count = Math.min(command?.length ?? 0, response?.length ?? 0)
    const error = count > 0
      ? Array.from({ length: count }, (_, index) => command![index] - response![index])
      : null
    const responseMax = maxAbs(response)
    const errorMax = maxAbs(error)
    return {
      response: value(responseMax == null ? null : responseMax * RAD_TO_DEG, 'deg', 'max δ actual', 'samples.fin_deflections'),
      error: value(errorMax == null ? null : errorMax * RAD_TO_DEG, 'deg', 'max δ error', 'fin_cmd_direct − fin_deflections'),
    }
  }

  const bodyRate = finiteVector(sample?.omega_body, 3)
  return {
    response: value(vectorNorm(bodyRate), 'rad/s', 'ω observed', 'samples.omega_body · contextual only', true),
    error: unavailable('error not observed', 'command/response domains do not match'),
  }
}

function actuatorValue(row: GncTraceSample, backend: AllocationBackend | null): VisualValue {
  if (backend === 'fins') {
    const command = maxAbs(finiteVector(row.actuator.fin_cmd))
    return value(command == null ? null : command * RAD_TO_DEG, 'deg', 'max fin cmd', 'actuator.fin_cmd')
  }
  if (backend === 'tvc') {
    const command = maxAbs(finiteVector(row.actuator.tvc_gimbal))
    return value(command == null ? null : command * RAD_TO_DEG, 'deg', 'gimbal cmd only', 'actuator.tvc_gimbal · not realized')
  }
  if (backend === 'rcs') {
    return value(row.actuator.rcs_pulse_count, 'pulses', 'RCS aggregate', 'actuator.rcs_pulse_count')
  }
  if (backend === 'blended') {
    const fin = maxAbs(finiteVector(row.actuator.fin_cmd))
    if (fin != null) return value(fin * RAD_TO_DEG, 'deg', 'fin channel', 'actuator.fin_cmd · blended trace')
    if (finite(row.actuator.rcs_pulse_count)) {
      return value(row.actuator.rcs_pulse_count, 'pulses', 'RCS aggregate', 'actuator.rcs_pulse_count · blended trace')
    }
  }
  if (backend === 'ballistic-passthrough') {
    return unavailable('no active allocation', 'allocation backend')
  }
  return unavailable('actuator unavailable', 'no retained actuator channel')
}

export function buildClosedLoopSnapshot(
  dataset: TelemetryDataset | null | undefined,
  acceptance: AcceptanceReport | null | undefined,
  backend: AllocationBackend | null,
): ClosedLoopVisualSnapshot {
  const row = latestTrace(dataset)
  const marginSource = acceptance?.margin_source === 'vehicle_trajectory'
    ? 'run acceptance · vehicle trajectory'
    : acceptance?.margin_source === 'canonical'
      ? 'run acceptance · canonical plant'
      : acceptance
        ? 'run acceptance'
        : 'acceptance unavailable'
  const gainDb = finite(acceptance?.gain_margin_db) ? acceptance!.gain_margin_db : null
  const phaseDeg = finite(acceptance?.phase_margin_deg) ? acceptance!.phase_margin_deg : null

  if (!row) {
    return {
      source: 'none',
      timeS: null,
      domain: null,
      command: unavailable('no retained run telemetry', 'gncTrace'),
      error: unavailable('not observed', 'gncTrace'),
      controller: unavailable('controller unavailable', 'gncTrace'),
      actuator: unavailable('actuator unavailable', 'gncTrace'),
      response: unavailable('response unavailable', 'samples'),
      directFinBypass: false,
      controllerSaturated: false,
      finPositionSaturationCount: 0,
      finRateSaturationCount: 0,
      margins: {
        gainDb,
        phaseDeg,
        gainPass: gainDb == null ? null : gainDb >= 6,
        phasePass: phaseDeg == null ? null : phaseDeg >= 30,
        source: marginSource,
      },
    }
  }

  const domain = selectedDomain(row)
  const sample = nearestSample(dataset, row.t)
  const directFinBypass = domain === 'direct_fin'
  const controllerMoment = vectorNorm(finiteVector(row.control.moment_body, 3))
  const response = responseAndError(row, sample, domain)
  const renderedResponse = backend === 'tvc' && response.response.available
    ? {
        ...response.response,
        contextual: true,
        source: `${response.response.source} · not attributable to TVC`,
      }
    : response.response
  return {
    source: 'run-trace',
    timeS: row.t,
    domain,
    command: commandValue(row, domain),
    error: response.error,
    controller: directFinBypass
      ? unavailable('DIRECT FIN BYPASS', 'guidance.fin_cmd_direct')
      : value(controllerMoment, 'N·m', '|M requested|', 'control.moment_body'),
    actuator: actuatorValue(row, backend),
    response: renderedResponse,
    directFinBypass,
    controllerSaturated: row.control.saturated === true,
    finPositionSaturationCount: (row.actual.fin_pos_saturated ?? []).filter(Boolean).length,
    finRateSaturationCount: (row.actual.fin_rate_saturated ?? []).filter(Boolean).length,
    margins: {
      gainDb,
      phaseDeg,
      gainPass: gainDb == null ? null : gainDb >= 6,
      phasePass: phaseDeg == null ? null : phaseDeg >= 30,
      source: marginSource,
    },
  }
}

export interface AllocationVisualConfig {
  finMaxDeg?: number | null
  tvcMaxDeg?: number | null
  qLowPa?: number | null
  qHighPa?: number | null
}

function usage(maxCommand: number | null, limit: number | null): number | null {
  if (!finite(maxCommand) || !finite(limit) || limit <= 0) return null
  return Math.abs(maxCommand) / limit
}

export function buildAllocationSnapshot(
  dataset: TelemetryDataset | null | undefined,
  backend: AllocationBackend | null,
  config: AllocationVisualConfig = {},
): AllocationVisualSnapshot {
  const row = latestTrace(dataset)
  if (!row) {
    return {
      source: 'configuration',
      timeS: null,
      backend,
      requestedMomentBodyNm: null,
      requestedMomentNormNm: null,
      qbarPa: null,
      finCommandDeg: [],
      finActualDeg: [],
      finPositionSaturated: [],
      finRateSaturated: [],
      finTravelUsage: null,
      tvcCommandDeg: [],
      tvcTravelUsage: null,
      rcsPulseCount: null,
      rcsPulseL1: null,
      qCrossoverPosition: null,
      activeChannels: [],
    }
  }

  const moment = finiteVector(row.control.moment_body, 3)
  const finCommandRad = finiteVector(row.actuator.fin_cmd) ?? []
  const finActualRad = finiteVector(row.actual.fin_deflections) ?? []
  const tvcCommandRad = finiteVector(row.actuator.tvc_gimbal) ?? []
  const finCommandDeg = finCommandRad.map((entry) => entry * RAD_TO_DEG)
  const finActualDeg = finActualRad.map((entry) => entry * RAD_TO_DEG)
  const tvcCommandDeg = tvcCommandRad.map((entry) => entry * RAD_TO_DEG)
  const qbarPa = finite(row.actual.dynamic_pressure) ? row.actual.dynamic_pressure : null
  const qLow = finite(config.qLowPa) ? config.qLowPa : null
  const qHigh = finite(config.qHighPa) ? config.qHighPa : null
  const qCrossoverPosition = qbarPa != null && qLow != null && qHigh != null && qHigh > qLow
    ? Math.max(0, Math.min(1, (qbarPa - qLow) / (qHigh - qLow)))
    : null
  const activeChannels: AllocationVisualSnapshot['activeChannels'] = []
  if ((backend === 'fins' || backend === 'blended') && finCommandDeg.length > 0) activeChannels.push('fins')
  if ((backend === 'tvc' || backend === 'blended') && tvcCommandDeg.length > 0) activeChannels.push('tvc-command')
  if ((backend === 'rcs' || backend === 'blended') && finite(row.actuator.rcs_pulse_count)) activeChannels.push('rcs')

  return {
    source: 'run-trace',
    timeS: row.t,
    backend,
    requestedMomentBodyNm: moment as GncTraceVec3 | null,
    requestedMomentNormNm: vectorNorm(moment),
    qbarPa,
    finCommandDeg,
    finActualDeg,
    finPositionSaturated: row.actual.fin_pos_saturated ?? [],
    finRateSaturated: row.actual.fin_rate_saturated ?? [],
    finTravelUsage: usage(maxAbs(finCommandDeg), finite(config.finMaxDeg) ? config.finMaxDeg : null),
    tvcCommandDeg,
    tvcTravelUsage: usage(maxAbs(tvcCommandDeg), finite(config.tvcMaxDeg) ? config.tvcMaxDeg : null),
    rcsPulseCount: finite(row.actuator.rcs_pulse_count) ? row.actuator.rcs_pulse_count : null,
    rcsPulseL1: finite(row.actuator.rcs_pulse_l1) ? row.actuator.rcs_pulse_l1 : null,
    qCrossoverPosition,
    activeChannels,
  }
}

export function formatEngineeringValue(value: number | null, digits = 2): string {
  if (!finite(value)) return '—'
  if (Math.abs(value) >= 1000) return value.toLocaleString('en-US', { maximumFractionDigits: 0 })
  return value.toFixed(digits)
}
