// SPDX-License-Identifier: Apache-2.0
//
// J-PMV Phase 5K -- per-frame effects driver contract.

import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'

import * as THREE from 'three'
import { describe, expect, it, vi } from 'vitest'

import {
  createPreviewCinematicEffectsFrameDriver,
  type PreviewCinematicEffectsFrameHandles,
} from '@/components/preview/usePreviewCinematicEffectsFrame'
import type { SnapshotJs } from '@/lib/wasm/types'

const WEB_ROOT = resolve(__dirname, '..', '..', '..')
const SRC = readFileSync(
  resolve(WEB_ROOT, 'components/preview/usePreviewCinematicEffectsFrame.ts'),
  'utf-8',
)

function snapshot(overrides: Partial<SnapshotJs> = {}): SnapshotJs {
  return {
    t: 0,
    posNed: [0, 0, 0],
    velNed: [0, 0, 0],
    quat: [1, 0, 0, 0],
    omegaBody: [0, 0, 0],
    mass: 100,
    thrust: 1000,
    altitude: 20,
    specificForceBodyMS2: [0, 0, 0],
    dynamicPressurePa: 500,
    machNumber: 1.5,
    flightPhase: 5,
    finDeflections: [0, 0, 0, 0],
    anySaturated: false,
    motorAnomaly: false,
    alpha: 0,
    dragForceN: 0,
    ...overrides,
  }
}

function handles(): PreviewCinematicEffectsFrameHandles {
  return {
    particles: {
      dust: {
        burst: vi.fn(),
        update: vi.fn(),
      },
      debris: {
        update: vi.fn(),
      },
    } as unknown as PreviewCinematicEffectsFrameHandles['particles'],
    exhaustPlume: {
      update: vi.fn(),
    } as unknown as PreviewCinematicEffectsFrameHandles['exhaustPlume'],
    engineGlow: {
      update: vi.fn(),
    } as unknown as PreviewCinematicEffectsFrameHandles['engineGlow'],
    engineThrustSound: {
      update: vi.fn(),
    } as unknown as PreviewCinematicEffectsFrameHandles['engineThrustSound'],
    sonicCone: {
      update: vi.fn(),
    } as unknown as PreviewCinematicEffectsFrameHandles['sonicCone'],
    heatShimmer: {
      update: vi.fn(),
    } as unknown as PreviewCinematicEffectsFrameHandles['heatShimmer'],
  }
}

describe('usePreviewCinematicEffectsFrame', () => {
  it('centralizes per-frame physics effects wiring', () => {
    expect(SRC).toContain("from '@/components/playground/useSimHud'")
    expect(SRC).toContain('NOZZLE_EXIT_CLEARANCE_RADII')
    expect(SRC).toMatch(
      /const nozzleOffsetSceneUnits =\s*authoredNozzleExitOffset \+\s*Math\.max\(0, nozzleRadiusSceneUnits\) \* NOZZLE_EXIT_CLEARANCE_RADII/,
    )
    expect(SRC).toMatch(/computeMachNumber\(activeSnapshot\)/)
    expect(SRC).toMatch(/computeDynamicPressurePa\(activeSnapshot\)/)
    expect(SRC).toMatch(/liveSnapshotOrNull = crashed \? null : activeSnapshot/)
    expect(SRC).toContain('handles.engineThrustSound?.update')
    expect(SRC).not.toContain('impactCircle')
  })

  it('updates dust and returns one-shot dust state', () => {
    const driver = createPreviewCinematicEffectsFrameDriver()
    const h = handles()
    const rocket = new THREE.Group()
    const frame = {
      rocketPosition: rocket.position,
      rocketForward: new THREE.Vector3(0, 1, 0),
    }

    const nextState = driver.applyFrame({
      handles: h,
      rocketGroup: rocket,
      cameraFrame: frame,
      activeSnapshot: snapshot({ thrust: 1000 }),
      dt: 0.016,
      elapsedSec: 2,
      crashed: false,
      lastAltitudeM: 5,
      rocketLengthSceneUnits: 2,
      nozzleExitOffsetSceneUnits: 1,
      nozzleRadiusSceneUnits: 0.04,
      exhaustWorldAnchorSceneUnits: null,
      thrustRefN: 1000,
      massAttenuationDryMassKg: 0,
      soundEnabled: true,
      playbackRate: 1,
      state: { dustBurstFired: false, plumeWasEmitting: false },
    })

    expect(h.particles?.dust.burst).toHaveBeenCalledWith([0, 0, 0])
    expect(h.particles?.dust.update).toHaveBeenCalledWith(0.016)
    expect(h.particles?.debris.update).toHaveBeenCalledWith(0.016)
    expect(nextState).toEqual({ dustBurstFired: true, plumeWasEmitting: true })
  })

  it('drives plume, glow, sound, sonic cone, and shimmer without fabricated impact geometry', () => {
    const driver = createPreviewCinematicEffectsFrameDriver()
    const h = handles()
    const rocket = new THREE.Group()
    rocket.position.set(1, 2, 3)
    const frame = {
      rocketPosition: rocket.position,
      rocketForward: new THREE.Vector3(0, 1, 0),
    }

    driver.applyFrame({
      handles: h,
      rocketGroup: rocket,
      cameraFrame: frame,
      activeSnapshot: snapshot({ thrust: 750, machNumber: 2.2, dynamicPressurePa: 600 }),
      dt: 0.02,
      elapsedSec: 4,
      crashed: false,
      lastAltitudeM: 20,
      rocketLengthSceneUnits: 2,
      nozzleExitOffsetSceneUnits: 1,
      nozzleRadiusSceneUnits: 0.04,
      exhaustWorldAnchorSceneUnits: null,
      thrustRefN: 1000,
      massAttenuationDryMassKg: 0,
      soundEnabled: true,
      playbackRate: 2,
      state: { dustBurstFired: true, plumeWasEmitting: true },
    })

    expect(h.exhaustPlume?.update).toHaveBeenCalledWith(
      0.02,
      [1, expect.closeTo(0.9968, 8), 3],
      [-0, -1, -0],
      expect.objectContaining({ thrust: 750 }),
      1000,
      0,
      0.04,
      null,
    )
    expect(h.engineGlow?.update).toHaveBeenCalledWith(
      [1, expect.closeTo(0.9968, 8), 3],
      [-0, -1, -0],
      expect.objectContaining({ thrust: 750 }),
      1000,
      0.04,
    )
    expect(h.engineThrustSound?.update).toHaveBeenCalledWith(750, 1000, {
      enabled: true,
      playbackRate: 2,
    })
    expect(h.sonicCone?.update).toHaveBeenCalledWith([1, 3, 3], [0, 1, 0], 2.2, 2)
    expect(h.heatShimmer?.update).toHaveBeenCalledWith(600, 4)
  })

  it('keeps metre-sized effect offsets in the same scaled scene units as the rocket', () => {
    const driver = createPreviewCinematicEffectsFrameDriver()
    const h = handles()
    const rocket = new THREE.Group()
    rocket.position.set(1, 2, 3)
    const frame = {
      rocketPosition: rocket.position,
      rocketForward: new THREE.Vector3(0, 1, 0),
    }

    driver.applyFrame({
      handles: h,
      rocketGroup: rocket,
      cameraFrame: frame,
      activeSnapshot: snapshot({ thrust: 750, machNumber: 2.2, dynamicPressurePa: 600 }),
      dt: 0.02,
      elapsedSec: 4,
      crashed: false,
      lastAltitudeM: 20,
      rocketLengthSceneUnits: 0.02,
      nozzleExitOffsetSceneUnits: 0.01,
      nozzleRadiusSceneUnits: 0.0004,
      exhaustWorldAnchorSceneUnits: null,
      thrustRefN: 1000,
      massAttenuationDryMassKg: 0,
      soundEnabled: true,
      playbackRate: 1,
      state: { dustBurstFired: true, plumeWasEmitting: true },
    })

    expect(h.exhaustPlume?.update).toHaveBeenCalledWith(
      0.02,
      [1, expect.closeTo(1.989968, 8), 3],
      [-0, -1, -0],
      expect.objectContaining({ thrust: 750 }),
      1000,
      0,
      0.0004,
      null,
    )
    expect(h.sonicCone?.update).toHaveBeenCalledWith([1, 2.01, 3], [0, 1, 0], 2.2, 0.02)
  })

  it('cuts emission and audio while crashed', () => {
    const driver = createPreviewCinematicEffectsFrameDriver()
    const h = handles()
    const rocket = new THREE.Group()
    rocket.position.set(1, 0.2, 3)
    const frame = {
      rocketPosition: rocket.position,
      rocketForward: new THREE.Vector3(0, 1, 0),
    }

    driver.applyFrame({
      handles: h,
      rocketGroup: rocket,
      cameraFrame: frame,
      activeSnapshot: snapshot({ thrust: 750 }),
      dt: 0.02,
      elapsedSec: 4,
      crashed: true,
      lastAltitudeM: 20,
      rocketLengthSceneUnits: 2,
      nozzleExitOffsetSceneUnits: 1,
      nozzleRadiusSceneUnits: 0.04,
      exhaustWorldAnchorSceneUnits: null,
      thrustRefN: 1000,
      massAttenuationDryMassKg: 0,
      soundEnabled: true,
      playbackRate: 1,
      state: { dustBurstFired: true, plumeWasEmitting: true },
    })

    expect(h.exhaustPlume?.update).toHaveBeenCalledWith(
      expect.any(Number),
      expect.any(Array),
      expect.any(Array),
      null,
      1000,
      0,
      0.04,
      null,
    )
    expect(h.engineGlow?.update).toHaveBeenCalledWith(
      expect.any(Array),
      expect.any(Array),
      null,
      1000,
      0.04,
    )
    expect(h.engineThrustSound?.update).toHaveBeenCalledWith(750, 1000, {
      enabled: false,
      playbackRate: 1,
    })
  })
})
