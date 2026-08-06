import { describe, expect, it } from 'vitest'

import {
  buildAllocationSnapshot,
  buildClosedLoopSnapshot,
} from '@/lib/gncControlAllocationVisuals'
import type { GncTraceSample, TelemetryDataset } from '@/lib/mock-telemetry'

function trace(overrides: Partial<GncTraceSample> = {}): GncTraceSample {
  return {
    t: 2,
    guidance: {
      controller_selected_output_domains: ['body_rate'],
      has_omega_cmd: true,
      omega_cmd: [1, 2, 3],
      has_quat_cmd: false,
      has_accel_cmd: false,
      has_angular_accel_cmd: false,
      has_thrust_cmd: false,
      has_fin_cmd_direct: false,
    },
    control: { moment_body: [3, 4, 0], saturated: false },
    actuator: { fin_cmd: [0.1, -0.2, 0.05, 0], tvc_gimbal: [0.02, 0.01], rcs_pulse_count: 3, rcs_pulse_l1: 2.5 },
    actual: {
      fin_deflections: [0.08, -0.16, 0.04, 0],
      fin_pos_saturated: [false, true, false, false],
      fin_rate_saturated: [false, false, true, false],
      dynamic_pressure: 550,
    },
    ...overrides,
  } as unknown as GncTraceSample
}

function dataset(row: GncTraceSample, omega: [number, number, number] = [0.5, 1, 1.5]): TelemetryDataset {
  return {
    gncTrace: [row],
    samples: [{ t: 2.01, omega_body: omega, quat_body_to_launch_ned: [1, 0, 0, 0] }],
    meta: {},
  } as unknown as TelemetryDataset
}

describe('gncControlAllocationVisuals', () => {
  it('keeps the full diagram unavailable when there is no retained trace', () => {
    const result = buildClosedLoopSnapshot(null, null, 'fins')
    expect(result.source).toBe('none')
    expect(result.command.available).toBe(false)
    expect(result.error.available).toBe(false)
    expect(result.margins.gainPass).toBeNull()
  })

  it('derives exact body-rate error only from a matched retained response', () => {
    const result = buildClosedLoopSnapshot(dataset(trace()), null, 'fins')
    expect(result.domain).toBe('body_rate')
    expect(result.error.available).toBe(true)
    expect(result.error.value).toBeCloseTo(Math.hypot(0.5, 1, 1.5))
    expect(result.response.source).toBe('samples.omega_body')
  })

  it('marks mismatched acceleration response as contextual and error as unobserved', () => {
    const row = trace({
      guidance: {
        ...trace().guidance,
        controller_selected_output_domains: ['acceleration_ned'],
        has_accel_cmd: true,
        accel_cmd_ned: [0, 0, 10],
      },
    })
    const result = buildClosedLoopSnapshot(dataset(row), null, 'fins')
    expect(result.command.available).toBe(true)
    expect(result.error.available).toBe(false)
    expect(result.response.contextual).toBe(true)
  })

  it('pins controller and fin saturation separately and applies run acceptance thresholds', () => {
    const row = trace({
      control: { ...trace().control, saturated: true },
    })
    const result = buildClosedLoopSnapshot(dataset(row), {
      gain_margin_db: 5.9,
      phase_margin_deg: 31,
      margin_source: 'vehicle_trajectory',
    } as never, 'fins')
    expect(result.controllerSaturated).toBe(true)
    expect(result.finPositionSaturationCount).toBe(1)
    expect(result.finRateSaturationCount).toBe(1)
    expect(result.margins.gainPass).toBe(false)
    expect(result.margins.phasePass).toBe(true)
    expect(result.margins.source).toContain('vehicle trajectory')
  })

  it('reports fin travel and qbar from trace without calling it body-moment authority', () => {
    const result = buildAllocationSnapshot(dataset(trace()), 'fins', { finMaxDeg: 20 })
    expect(result.source).toBe('run-trace')
    expect(result.finTravelUsage).toBeCloseTo((0.2 * 180 / Math.PI) / 20)
    expect(result.qbarPa).toBe(550)
    expect(result.finPositionSaturated).toEqual([false, true, false, false])
  })

  it('keeps TVC command and RCS aggregate data distinct', () => {
    const tvc = buildAllocationSnapshot(dataset(trace()), 'tvc', { tvcMaxDeg: 8 })
    const rcs = buildAllocationSnapshot(dataset(trace()), 'rcs')
    expect(tvc.activeChannels).toEqual(['tvc-command'])
    expect(tvc.tvcTravelUsage).toBeGreaterThan(0)
    expect(rcs.activeChannels).toEqual(['rcs'])
    expect(rcs.rcsPulseCount).toBe(3)
  })

  it('marks an observed response as contextual when TVC command is not realized by the plant', () => {
    const result = buildClosedLoopSnapshot(dataset(trace()), null, 'tvc')
    expect(result.response.contextual).toBe(true)
    expect(result.response.source).toContain('not attributable to TVC')
  })

  it('derives only bounded q-crossover position for blended mode and survives non-finite trace values', () => {
    const blended = buildAllocationSnapshot(dataset(trace()), 'blended', { qLowPa: 100, qHighPa: 1000 })
    expect(blended.qCrossoverPosition).toBeCloseTo(0.5)

    const bad = trace({ actual: { ...trace().actual, dynamic_pressure: Number.NaN } })
    const invalid = buildAllocationSnapshot(dataset(bad), 'blended', { qLowPa: 100, qHighPa: 1000 })
    expect(invalid.qbarPa).toBeNull()
    expect(invalid.qCrossoverPosition).toBeNull()
  })

  it('is deterministic for identical inputs', () => {
    const input = dataset(trace())
    expect(buildClosedLoopSnapshot(input, null, 'fins')).toEqual(buildClosedLoopSnapshot(input, null, 'fins'))
    expect(buildAllocationSnapshot(input, 'fins')).toEqual(buildAllocationSnapshot(input, 'fins'))
  })
})
