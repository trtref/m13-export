// SPDX-License-Identifier: Apache-2.0
//
// J-PMV Phase 1 -- shared trajectory contract for the future PreviewMultiView.

import type {
  TelemetryDataset,
  TelemetrySample,
} from '@/lib/mock-telemetry'
import type { LauncherReleaseMetrics } from '@/api/sim'

export type TrajectorySourceKind = 'cached' | 'wasm-ballistic' | 'mock'

export interface TrajectoryTimeRange {
  start_s: number
  end_s: number
}

export type TrajectorySourceMetadata = TelemetryDataset['meta'] & {
  /**
   * Optional launcher release sidecar. The current Stage 4 cached dataset
   * keeps launcher metrics on the run verdict, so Phase 2 can leave this null.
   * Phase 7 map overlays consume it when the caller provides the sidecar.
   */
  launcher_release_metrics?: LauncherReleaseMetrics | null
}

export interface TickState {
  t: number
  sampleIndex0: number
  sampleIndex1: number
  interpolationFraction: number
  pos_ned?: [number, number, number]
  quat?: [number, number, number, number]
  alt: number
  speed: number
  vz?: number
  g: number
  pitch: number
  roll: number
  yaw: number
  phase: TelemetrySample['phase']
  q: number
  thrust: number
  mass?: number
  lat?: number
  lon?: number
  north_m?: number
  east_m?: number
  mach?: number
  alpha?: number
  beta?: number
  omega_body?: [number, number, number]
  vel_ned?: [number, number, number]
  finDeflections: number[]
  anySaturated?: boolean
}

export interface TrajectorySource {
  readonly kind: TrajectorySourceKind
  readonly label: string
  readonly samples: readonly TelemetrySample[]
  readonly metadata: TrajectorySourceMetadata
  readonly timeRange: TrajectoryTimeRange
  readonly sampleCount: number
  tickAt(t_s: number): TickState | null
}
