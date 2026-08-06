// SPDX-License-Identifier: Apache-2.0
//
// J-PMV Phase 5K -- reusable per-frame effects driver for PreviewCinematic.

import type * as THREE from 'three'

import {
  dynamicPressurePa as computeDynamicPressurePa,
  machNumber as computeMachNumber,
} from '@/components/playground/useSimHud'
import type { SnapshotJs } from '@/lib/wasm/types'
import type { BuiltPreviewCinematicEffectsScene } from '@/components/preview/usePreviewCinematicEffectsScene'
import type { PreviewCinematicCameraFrameGeometry } from '@/components/preview/usePreviewCinematicCameraFrame'

export interface PreviewCinematicEffectsFrameHandles {
  readonly particles: BuiltPreviewCinematicEffectsScene['particles'] | null
  readonly exhaustPlume: BuiltPreviewCinematicEffectsScene['exhaustPlume'] | null
  readonly engineGlow: BuiltPreviewCinematicEffectsScene['engineGlow'] | null
  readonly engineThrustSound: BuiltPreviewCinematicEffectsScene['engineThrustSound'] | null
  readonly sonicCone: BuiltPreviewCinematicEffectsScene['sonicCone'] | null
  readonly heatShimmer: BuiltPreviewCinematicEffectsScene['heatShimmer'] | null
}

export interface PreviewCinematicEffectsFrameState {
  dustBurstFired: boolean
  plumeWasEmitting: boolean
}

export interface ApplyPreviewCinematicEffectsFrameOptions {
  handles: PreviewCinematicEffectsFrameHandles
  rocketGroup: THREE.Object3D | null
  cameraFrame: PreviewCinematicCameraFrameGeometry | null
  activeSnapshot: SnapshotJs | null
  dt: number
  elapsedSec: number
  crashed: boolean
  lastAltitudeM: number
  rocketLengthSceneUnits: number
  nozzleExitOffsetSceneUnits: number
  nozzleRadiusSceneUnits: number
  exhaustWorldAnchorSceneUnits: [number, number, number] | null
  thrustRefN: number
  massAttenuationDryMassKg: number
  soundEnabled: boolean
  playbackRate: number
  state: PreviewCinematicEffectsFrameState
}

export interface PreviewCinematicEffectsFrameDriver {
  applyFrame: (
    options: ApplyPreviewCinematicEffectsFrameOptions,
  ) => PreviewCinematicEffectsFrameState
}

const NOZZLE_EXIT_CLEARANCE_RADII = 0.08
function hasPhysicsEffect(handles: PreviewCinematicEffectsFrameHandles): boolean {
  return Boolean(
    handles.exhaustPlume ||
    handles.engineGlow ||
    handles.engineThrustSound ||
    handles.sonicCone ||
    handles.heatShimmer,
  )
}

export function createPreviewCinematicEffectsFrameDriver(): PreviewCinematicEffectsFrameDriver {
  function applyFrame(
    options: ApplyPreviewCinematicEffectsFrameOptions,
  ): PreviewCinematicEffectsFrameState {
    const {
      handles,
      rocketGroup,
      cameraFrame,
      activeSnapshot,
      dt,
      elapsedSec,
      crashed,
      lastAltitudeM,
      rocketLengthSceneUnits,
      nozzleExitOffsetSceneUnits,
      nozzleRadiusSceneUnits,
      exhaustWorldAnchorSceneUnits,
      thrustRefN,
      massAttenuationDryMassKg,
      soundEnabled,
      playbackRate,
    } = options
    const state = { ...options.state }

    if (handles.particles && rocketGroup && activeSnapshot) {
      const plumeOn = activeSnapshot.thrust > 10 && !crashed
      if (plumeOn !== state.plumeWasEmitting) {
        state.plumeWasEmitting = plumeOn
      }
      if (!state.dustBurstFired && plumeOn && lastAltitudeM < 10) {
        handles.particles.dust.burst([0, 0, 0])
        state.dustBurstFired = true
      }
      handles.particles.dust.update(dt)
      handles.particles.debris.update(dt)
    }

    if (!rocketGroup || !cameraFrame || !hasPhysicsEffect(handles)) {
      return state
    }

    const rocketForward = cameraFrame.rocketForward
    const nozzleDir: [number, number, number] = [
      -rocketForward.x,
      -rocketForward.y,
      -rocketForward.z,
    ]
    const authoredNozzleExitOffset =
      Number.isFinite(nozzleExitOffsetSceneUnits) &&
      nozzleExitOffsetSceneUnits > 0
        ? nozzleExitOffsetSceneUnits
        : rocketLengthSceneUnits * 0.5
    const nozzleOffsetSceneUnits =
      authoredNozzleExitOffset +
      Math.max(0, nozzleRadiusSceneUnits) * NOZZLE_EXIT_CLEARANCE_RADII
    const nozzlePos: [number, number, number] = [
      rocketGroup.position.x + nozzleDir[0] * nozzleOffsetSceneUnits,
      rocketGroup.position.y + nozzleDir[1] * nozzleOffsetSceneUnits,
      rocketGroup.position.z + nozzleDir[2] * nozzleOffsetSceneUnits,
    ]
    const noseTip: [number, number, number] = [
      rocketGroup.position.x + rocketForward.x * (rocketLengthSceneUnits * 0.5),
      rocketGroup.position.y + rocketForward.y * (rocketLengthSceneUnits * 0.5),
      rocketGroup.position.z + rocketForward.z * (rocketLengthSceneUnits * 0.5),
    ]
    const rocketAxis: [number, number, number] = [
      rocketForward.x,
      rocketForward.y,
      rocketForward.z,
    ]

    const mach = computeMachNumber(activeSnapshot)
    const dynamicPressurePa = computeDynamicPressurePa(activeSnapshot)
    const liveSnapshotOrNull = crashed ? null : activeSnapshot

    handles.exhaustPlume?.update(
      dt,
      nozzlePos,
      nozzleDir,
      liveSnapshotOrNull,
      thrustRefN,
      massAttenuationDryMassKg,
      nozzleRadiusSceneUnits,
      exhaustWorldAnchorSceneUnits,
    )
    handles.engineGlow?.update(
      nozzlePos,
      nozzleDir,
      liveSnapshotOrNull,
      thrustRefN,
      nozzleRadiusSceneUnits,
    )
    handles.engineThrustSound?.update(activeSnapshot?.thrust ?? 0, thrustRefN, {
      enabled: soundEnabled && !crashed,
      playbackRate,
    })
    handles.sonicCone?.update(noseTip, rocketAxis, mach, rocketLengthSceneUnits)
    handles.heatShimmer?.update(dynamicPressurePa, elapsedSec)

    return state
  }

  return {
    applyFrame,
  }
}
