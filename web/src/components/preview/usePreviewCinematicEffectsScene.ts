// SPDX-License-Identifier: Apache-2.0
//
// J-PMV Phase 5H -- reusable trail/effects ownership host.

import * as THREE from 'three'

import { EngineThrustSound } from '@/lib/audio/engine-thrust-sound'
import { FlightTrail } from '@/components/playground/flightTrail'
import { CinemaParticleSystem } from '@/components/playground/particleSystem'
import {
  ExhaustPlume,
  EngineGlow,
  SonicCone,
  HeatShimmer,
} from '@/lib/three/effects'

export interface BuildPreviewCinematicEffectsSceneOptions {
  scene: THREE.Scene
}

export interface BuiltPreviewCinematicEffectsScene {
  readonly trail: FlightTrail
  readonly particles: CinemaParticleSystem
  readonly exhaustPlume: ExhaustPlume
  readonly engineGlow: EngineGlow
  readonly engineThrustSound: EngineThrustSound
  readonly sonicCone: SonicCone
  readonly heatShimmer: HeatShimmer
  resetParticles: () => CinemaParticleSystem
  resetExhaustPlume: () => ExhaustPlume
  dispose: () => void
}

function buildDormantParticles(scene: THREE.Scene): CinemaParticleSystem {
  const particles = new CinemaParticleSystem()
  // ExhaustPlume is Cinema's canonical engine plume. Do not mount the legacy
  // particle plume as a second, dormant renderer; only the launch-dust and
  // crash-debris pools belong in this scene.
  scene.add(particles.dust.mesh)
  scene.add(particles.debris.mesh)
  particles.plume.setEmitting(false)
  return particles
}

function buildExhaustPlume(scene: THREE.Scene): ExhaustPlume {
  const exhaustPlume = new ExhaustPlume()
  scene.add(exhaustPlume.points)
  return exhaustPlume
}

export function buildPreviewCinematicEffectsScene(
  options: BuildPreviewCinematicEffectsSceneOptions,
): BuiltPreviewCinematicEffectsScene {
  const { scene } = options

  const trail = new FlightTrail()
  scene.add(trail.mesh)

  let particles = buildDormantParticles(scene)
  let exhaustPlume = buildExhaustPlume(scene)

  const engineGlow = new EngineGlow()
  scene.add(engineGlow.group)

  const engineThrustSound = new EngineThrustSound()

  const sonicCone = new SonicCone()
  scene.add(sonicCone.mesh)

  // HeatShimmer.pass is inserted into and disposed by the composer host.
  const heatShimmer = new HeatShimmer()

  let disposed = false

  function resetParticles(): CinemaParticleSystem {
    if (disposed) return particles
    particles.removeFrom(scene)
    particles.dispose()
    particles = buildDormantParticles(scene)
    return particles
  }

  function resetExhaustPlume(): ExhaustPlume {
    if (disposed) return exhaustPlume
    scene.remove(exhaustPlume.points)
    exhaustPlume.dispose()
    exhaustPlume = buildExhaustPlume(scene)
    return exhaustPlume
  }

  function dispose(): void {
    if (disposed) return
    disposed = true

    scene.remove(trail.mesh)
    trail.dispose()

    particles.removeFrom(scene)
    particles.dispose()

    scene.remove(exhaustPlume.points)
    exhaustPlume.dispose()

    scene.remove(engineGlow.group)
    engineGlow.dispose()

    engineThrustSound.dispose()

    scene.remove(sonicCone.mesh)
    sonicCone.dispose()

  }

  return {
    get trail() {
      return trail
    },
    get particles() {
      return particles
    },
    get exhaustPlume() {
      return exhaustPlume
    },
    engineGlow,
    engineThrustSound,
    sonicCone,
    heatShimmer,
    resetParticles,
    resetExhaustPlume,
    dispose,
  }
}
