// SPDX-License-Identifier: Apache-2.0
//
// J-PMV Phase 5L -- reusable crash/statistics frame driver for PreviewCinematic.

import {
  CrashDetector,
  initFlightStats,
  updateFlightStats,
  type CrashEvent,
  type FlightStats,
} from '@/components/playground/crashDetector'
import { playImpactSound } from '@/lib/audio/impact-sounds'
import type { SnapshotJs } from '@/lib/wasm/types'

export interface PreviewCinematicCrashFrameState {
  readonly event: CrashEvent | null
  readonly flightStats: FlightStats
  readonly shakeStartSec: number
  readonly crashed: boolean
}

export interface ApplyPreviewCinematicCrashFrameOptions {
  activeSnapshot: SnapshotJs | null
  elapsedSec: number
  soundEnabled: boolean
  debrisOrigin?: [number, number, number] | null
  burstDebris?: ((origin: [number, number, number]) => void) | null
}

export interface PreviewCinematicCrashFrameDriver {
  readonly state: PreviewCinematicCrashFrameState
  applyFrame: (
    options: ApplyPreviewCinematicCrashFrameOptions,
  ) => PreviewCinematicCrashFrameState
  reset: () => PreviewCinematicCrashFrameState
  clearEvent: () => PreviewCinematicCrashFrameState
}

export function createPreviewCinematicCrashFrameDriver(): PreviewCinematicCrashFrameDriver {
  const crashDetector = new CrashDetector()
  let event: CrashEvent | null = null
  let flightStats = initFlightStats()
  let shakeStartSec = -Infinity

  function snapshotState(): PreviewCinematicCrashFrameState {
    return {
      event,
      flightStats,
      shakeStartSec,
      crashed: crashDetector.crashed,
    }
  }

  function applyFrame(
    options: ApplyPreviewCinematicCrashFrameOptions,
  ): PreviewCinematicCrashFrameState {
    const {
      activeSnapshot,
      elapsedSec,
      soundEnabled,
      debrisOrigin,
      burstDebris,
    } = options

    if (!activeSnapshot) return snapshotState()

    updateFlightStats(flightStats, activeSnapshot)

    if (!crashDetector.crashed) {
      const ev = crashDetector.update(activeSnapshot)
      if (ev) {
        event = ev
        shakeStartSec = elapsedSec
        playImpactSound(ev.impactSpeedMs, { enabled: soundEnabled })
        if (debrisOrigin && burstDebris) {
          burstDebris(debrisOrigin)
        }
      }
    }

    return snapshotState()
  }

  function reset(): PreviewCinematicCrashFrameState {
    crashDetector.reset()
    event = null
    flightStats = initFlightStats()
    shakeStartSec = -Infinity
    return snapshotState()
  }

  function clearEvent(): PreviewCinematicCrashFrameState {
    event = null
    return snapshotState()
  }

  return {
    get state() {
      return snapshotState()
    },
    applyFrame,
    reset,
    clearEvent,
  }
}
