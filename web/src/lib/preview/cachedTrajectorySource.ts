// SPDX-License-Identifier: Apache-2.0
//
// J-PMV Phase 2 -- cached trajectory adapter for completed Stage 4 runs.

import type { TelemetryDataset } from '@/lib/mock-telemetry'
import type { TelemetrySample } from '@/lib/mock-telemetry'
import type { LauncherReleaseMetrics } from '@/api/sim'
import type {
  TickState,
  TrajectorySource,
  TrajectorySourceMetadata,
  TrajectoryTimeRange,
} from './trajectoryTypes'
import {
  InvalidTrajectoryError,
  interpolateTrajectoryTick,
  trajectoryTimeRange,
  validateTrajectorySamples,
} from './trajectorySource'

export interface CachedTrajectorySourceOptions {
  label?: string
  launcherReleaseMetrics?: LauncherReleaseMetrics | null
}

export interface CachedTrajectoryFilePayload {
  dataset?: TelemetryDataset
  telemetry?: TelemetryDataset
  launcher_release_metrics?: LauncherReleaseMetrics | null
}

export class CachedTrajectorySource implements TrajectorySource {
  readonly kind = 'cached' as const
  readonly label: string
  readonly samples: readonly TelemetrySample[]
  readonly metadata: TrajectorySourceMetadata
  readonly timeRange: TrajectoryTimeRange
  readonly sampleCount: number

  private constructor(
    private readonly dataset: TelemetryDataset,
    options: CachedTrajectorySourceOptions = {},
  ) {
    validateTrajectorySamples(dataset.samples)
    this.label = options.label ?? 'cached.trajectory'
    this.samples = dataset.samples
    this.metadata = {
      ...dataset.meta,
      launcher_release_metrics: options.launcherReleaseMetrics ?? null,
    }
    this.timeRange = trajectoryTimeRange(dataset.samples)
    this.sampleCount = dataset.samples.length
  }

  static fromDataset(
    dataset: TelemetryDataset,
    options: CachedTrajectorySourceOptions = {},
  ): CachedTrajectorySource {
    return new CachedTrajectorySource(dataset, options)
  }

  static fromText(
    text: string,
    options: CachedTrajectorySourceOptions = {},
  ): CachedTrajectorySource {
    let parsed: unknown
    try {
      parsed = JSON.parse(text)
    } catch (err) {
      throw new InvalidTrajectoryError(
        `invalid cached trajectory JSON: ${(err as Error).message}`,
      )
    }
    return CachedTrajectorySource.fromPayload(parsed, options)
  }

  static fromPayload(
    payload: unknown,
    options: CachedTrajectorySourceOptions = {},
  ): CachedTrajectorySource {
    const file = payload as Partial<CachedTrajectoryFilePayload>
    const dataset = isTelemetryDataset(file.dataset)
      ? file.dataset
      : isTelemetryDataset(file.telemetry)
        ? file.telemetry
        : isTelemetryDataset(payload)
          ? payload
          : null
    if (!dataset) {
      throw new InvalidTrajectoryError(
        'cached trajectory payload must contain a TelemetryDataset',
      )
    }
    return new CachedTrajectorySource(dataset, {
      ...options,
      launcherReleaseMetrics:
        options.launcherReleaseMetrics ?? file.launcher_release_metrics ?? null,
    })
  }

  tickAt(t_s: number): TickState | null {
    return interpolateTrajectoryTick(this.samples, t_s, { validate: false })
  }

  toDataset(): TelemetryDataset {
    return this.dataset
  }
}

function isTelemetryDataset(value: unknown): value is TelemetryDataset {
  if (!value || typeof value !== 'object') return false
  const maybe = value as Partial<TelemetryDataset>
  return Array.isArray(maybe.samples) && Boolean(maybe.meta)
}
